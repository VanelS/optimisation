import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select

from app.config import settings
from app.core.database import SessionLocal
from app.models.encrypted_draft import EncryptedDraft
from app.schemas.session import DraftDecryptRequest, DraftEncryptRequest
from app.services.auth.errors import session_error
from app.services.auth.owner_identity import extract_owner_id
from app.services.auth.security import get_current_user
from app.services.auth.session_service import SessionService
from app.services.draft_crypto_service import decrypt, encrypt, envelope_size

router = APIRouter(prefix="/session", tags=["session"])


def _no_store(response: JSONResponse) -> JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    return response


def _csrf(request: Request) -> None:
    supplied = request.headers.get("X-CSRF-Token")
    cookie = request.cookies.get(settings.csrf_cookie_name)
    if not supplied or not cookie or not secrets.compare_digest(supplied, cookie):
        raise HTTPException(403, "CSRF validation failed")


@router.get("")
def session_status(request: Request):
    raw = request.cookies.get(settings.session_cookie_name)
    with SessionLocal() as db:
        service = SessionService()
        row = service.get(db, raw or "")
        if row is None:
            return _no_store(JSONResponse({"status": "absent"}, status_code=401))
        if row.locked_at is not None:
            return _no_store(JSONResponse({"status": "locked"}, status_code=401))
        if row.revoked_at is not None:
            return _no_store(JSONResponse({"status": "revoked"}, status_code=401))
        active = service.get_active(db, raw or "")
        if active is None:
            return _no_store(JSONResponse({"status": "expired"}, status_code=401))
        user = __import__("json").loads(active.user_json)
    return _no_store(
        JSONResponse(
            {
                "status": "active",
                "user": user,
                "idle_expires_at": active.idle_expires_at.isoformat() + "Z",
                "absolute_expires_at": active.absolute_expires_at.isoformat() + "Z",
            }
        )
    )


@router.post("/refresh")
async def refresh(request: Request, user: dict = Depends(get_current_user)):
    _csrf(request)
    raw = request.cookies.get(settings.session_cookie_name)
    if not raw:
        raise session_error("SESSION_MISSING", "Session missing")
    service = SessionService()
    with service.refresh_lock(raw), SessionLocal() as db:
        row = service.get_active(db, raw)
        if row is None:
            raise session_error("SESSION_EXPIRED", "Session expired")
        # Same user shape as GET /session; the injected CurrentUser is not JSON serializable.
        session_user = json.loads(row.user_json)
        try:
            token_set = service.token_set(row)
        except Exception as exc:
            service.revoke(db, raw, "token_decrypt_failed")
            raise HTTPException(401, "Session unavailable") from exc
        refresh_token = token_set.get("refresh_token")
        if not refresh_token:
            service.touch(db, row)
            return _no_store(JSONResponse({"status": "active", "user": session_user}))
        from app.services.auth.oauth_client import oauth

        try:
            rotated = await oauth.MyCompany.fetch_token(
                grant_type="refresh_token",
                refresh_token=refresh_token,
                client_id=settings.client_id,
                client_secret=settings.client_secret,
            )
        except Exception as exc:
            service.revoke(db, raw, "refresh_failed")
            raise HTTPException(401, "Session refresh failed") from exc
        if not rotated.get("access_token"):
            service.revoke(db, raw, "refresh_invalid")
            raise HTTPException(401, "Session refresh failed")
        service.refresh_token_set(db, raw, rotated)
    return _no_store(JSONResponse({"status": "active", "user": session_user}))


@router.post("/lock")
def lock(request: Request):
    _csrf(request)
    raw = request.cookies.get(settings.session_cookie_name)
    if raw:
        with SessionLocal() as db:
            SessionService().lock(db, raw)
    response = JSONResponse({"status": "locked"})
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        domain=settings.session_cookie_domain or (None if settings.is_dev_mode else ".mycaas.intraMyCompany.fr"),
        secure=not settings.is_dev_mode,
        httponly=True,
        samesite="lax" if settings.is_dev_mode else "none",
    )
    return _no_store(response)


@router.post("/drafts/encrypt")
def encrypt_draft(payload: DraftEncryptRequest, request: Request, user: dict = Depends(get_current_user)):
    _csrf(request)
    if len(payload.model_dump_json().encode()) > settings.draft_max_bytes:
        raise HTTPException(413, "Draft too large")
    envelope = encrypt(extract_owner_id(user), payload.draft_type, payload.schema_version, payload.payload)
    if envelope_size(envelope) > settings.draft_max_bytes:
        raise HTTPException(413, "Draft too large")
    import base64
    from datetime import datetime

    from app.models.encrypted_draft import EncryptedDraft

    owner = extract_owner_id(user)
    with SessionLocal() as db:
        # Delete existing drafts of this type for the user to keep exactly one draft per (owner_sub, draft_type)
        db.execute(delete(EncryptedDraft).where(EncryptedDraft.owner_sub == owner, EncryptedDraft.draft_type == payload.draft_type))
        db.add(
            EncryptedDraft(
                id=envelope["draft_id"],
                owner_sub=owner,
                draft_type=envelope["draft_type"],
                label=payload.label,
                schema_version=envelope["schema_version"],
                nonce=base64.b64decode(envelope["nonce"]),
                ciphertext=base64.b64decode(envelope["ciphertext"]),
                key_version=envelope["key_version"],
                created_at=datetime.fromisoformat(envelope["created_at"]),
                updated_at=datetime.fromisoformat(envelope["updated_at"]),
                expires_at=datetime.fromisoformat(envelope["expires_at"]),
            )
        )
        db.commit()
    if payload.label is not None:
        envelope["label"] = payload.label
    return _no_store(JSONResponse(envelope))


@router.post("/drafts/decrypt")
def decrypt_draft(payload: DraftDecryptRequest, request: Request, user: dict = Depends(get_current_user)):
    _csrf(request)
    try:
        decrypted = decrypt(extract_owner_id(user), payload.envelope)
    except PermissionError as exc:
        raise HTTPException(403, "Draft owner mismatch") from exc
    except Exception as exc:
        raise HTTPException(400, "Draft unavailable") from exc
    return _no_store(JSONResponse({"payload": decrypted}))


@router.get("/drafts")
def list_drafts(user: dict = Depends(get_current_user)):
    owner = extract_owner_id(user)
    with SessionLocal() as db:
        rows = db.scalars(
            select(EncryptedDraft)
            .where(
                EncryptedDraft.owner_sub == owner,
                EncryptedDraft.expires_at > __import__("datetime").datetime.now(__import__("datetime").timezone.utc).replace(tzinfo=None),
            )
            .order_by(EncryptedDraft.updated_at.desc())
        ).all()
    return _no_store(
        JSONResponse(
            {
                "drafts": [
                    {
                        "draft_id": row.id,
                        "draft_type": row.draft_type,
                        "schema_version": row.schema_version,
                        "label": row.label,
                        "created_at": row.created_at.isoformat(),
                        "updated_at": row.updated_at.isoformat(),
                        "expires_at": row.expires_at.isoformat(),
                    }
                    for row in rows
                ]
            }
        )
    )


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, user: dict = Depends(get_current_user)):
    import base64

    owner = extract_owner_id(user)
    with SessionLocal() as db:
        row = db.scalar(select(EncryptedDraft).where(EncryptedDraft.id == draft_id, EncryptedDraft.owner_sub == owner))
    if row is None:
        raise HTTPException(404, "Draft unavailable")
    envelope = {
        "draft_id": row.id,
        "draft_type": row.draft_type,
        "schema_version": row.schema_version,
        "label": row.label,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "key_version": row.key_version,
        "nonce": base64.b64encode(row.nonce).decode(),
        "ciphertext": base64.b64encode(row.ciphertext).decode(),
        "aad": base64.b64encode(f"{row.id}:{owner}:{row.draft_type}:{row.schema_version}".encode()).decode(),
    }
    return _no_store(JSONResponse(envelope))


@router.delete("/drafts/by-type/{draft_type}")
def delete_draft_by_type(draft_type: str, request: Request, user: dict = Depends(get_current_user)):
    _csrf(request)
    with SessionLocal() as db:
        db.execute(
            delete(EncryptedDraft).where(EncryptedDraft.draft_type == draft_type, EncryptedDraft.owner_sub == extract_owner_id(user))
        )
        db.commit()
    return _no_store(JSONResponse({"status": "deleted"}))


@router.delete("/drafts/{draft_id}")
def delete_draft(draft_id: str, request: Request, user: dict = Depends(get_current_user)):
    _csrf(request)
    with SessionLocal() as db:
        db.execute(delete(EncryptedDraft).where(EncryptedDraft.id == draft_id, EncryptedDraft.owner_sub == extract_owner_id(user)))
        db.commit()
    return _no_store(JSONResponse({"status": "deleted"}))
