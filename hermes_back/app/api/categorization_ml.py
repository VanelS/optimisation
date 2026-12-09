"""Admin-only local ML administration; no model training in HTTP requests."""
from __future__ import annotations
import sqlite3
from typing import Annotated, Any
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from app.api.session import _csrf
from app.config import settings
from app.domain.categorization_ml_data import MAX_BYTES, parse_json
from app.services.auth.security import CurrentUser, Role, get_current_user
from app.services.categorization_ml_registry import Registry, RegistryError
router = APIRouter(prefix="/api/admin/categorization-ml", tags=["categorization-ml"])
def admin(request: Request, user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
    if user.role != Role.admin:
        raise HTTPException(403, detail={"code": "ADMIN_REQUIRED"})
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if origin and origin not in settings.cors_origins:
            raise HTTPException(403, detail={"code": "ORIGIN_NOT_ALLOWED"})
        _csrf(request)
    return user
Admin = Annotated[CurrentUser, Depends(admin)]
def registry(user: Admin) -> Registry:
    if not settings.categorization_ml_enabled:
        raise HTTPException(503, detail={"code": "ML_DISABLED"})
    if settings.categorization_ml_storage != "local" or not settings.categorization_ml_root:
        raise HTTPException(503, detail={"code": "LOCAL_ROOT_REQUIRED"})
    return invoke(lambda: Registry(settings.categorization_ml_root))
Store = Annotated[Registry, Depends(registry)]
def invoke(operation):
    try:
        return operation()
    except RegistryError as exc:
        code = exc.code
        status = 409 if code.endswith("CONFLICT") else 404 if code == "NOT_FOUND" else 413 if code == "IMPORT_TOO_LARGE" else 400
        raise HTTPException(status, detail={"code": code}) from exc
    except (ValueError, TypeError, KeyError):
        raise HTTPException(400, detail={"code": "INVALID_REQUEST"}) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, detail={"code": "STORAGE_UNAVAILABLE"}) from None
async def bounded_body(request: Request, user: Admin) -> bytes:
    # Authentication (including existing CSRF/session controls) precedes body consumption.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, detail={"code": "JSON_REQUIRED"})
    size = request.headers.get("content-length")
    if size is not None:
        try:
            if int(size) < 0 or int(size) > MAX_BYTES:
                raise HTTPException(413, detail={"code": "IMPORT_TOO_LARGE"})
        except ValueError:
            raise HTTPException(400, detail={"code": "INVALID_LENGTH"}) from None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BYTES:
            raise HTTPException(413, detail={"code": "IMPORT_TOO_LARGE"})
        if len(chunks) >= 65_536:
            raise HTTPException(413, detail={"code": "IMPORT_TOO_FRAGMENTED"})
        chunks.append(chunk)
    try:
        return await run_in_threadpool(b"".join, chunks)
    except (OSError, MemoryError):
        raise HTTPException(503, detail={"code": "IMPORT_UNAVAILABLE"}) from None
Body = Annotated[bytes, Depends(bounded_body)]
@router.post("/datasets/import", status_code=201)
def import_dataset(user: Admin, store: Store, content: Body) -> dict[str, Any]:
    return invoke(lambda: store.import_dataset(parse_json(content), user.sub))
@router.post("/jobs", status_code=202)
def create_job(user: Admin, store: Store, content: Body) -> dict[str, Any]:
    def operation():
        payload = parse_json(content)
        if not isinstance(payload, dict) or set(payload) - {"dataset_id", "seed"} or not isinstance(payload.get("dataset_id"), str):
            raise RegistryError("INVALID_JOB")
        return store.enqueue(payload["dataset_id"], payload.get("seed", 17), user.sub)
    return invoke(operation)
@router.get("/deployment")
def deployment(store: Store) -> dict[str, Any]:
    return invoke(store.deployment)
@router.get("/deployment/history")
def deployment_history(store: Store, limit: int = 100) -> list[dict[str, Any]]:
    return invoke(lambda: store.history(limit))
@router.post("/deployment/{action}")
def deploy(action: str, user: Admin, store: Store, content: Body) -> dict[str, Any]:
    def operation():
        payload = parse_json(content)
        required = {"expected_version", "model_id", "mode", "taxonomy", "features", "reason"}
        if (
            action not in {"promote", "rollback"}
            or not isinstance(payload, dict)
            or not required <= set(payload)
            or set(payload) - required - {"evidence", "rollback_version"}
            or (action == "rollback") != ("rollback_version" in payload)
        ):
            raise RegistryError("INVALID_DEPLOYMENT")
        return store.promote(**payload, author=user.sub)
    return invoke(operation)
@router.post("/observations", status_code=201)
def observation(user: Admin, store: Store, content: Body) -> dict[str, Any]:
    def operation():
        payload = parse_json(content)
        if not isinstance(payload, dict) or set(payload) != {"campaign_id", "metrics"}:
            raise RegistryError("INVALID_METRICS")
        return store.observe(payload["campaign_id"], payload["metrics"], user.sub)
    return invoke(operation)
@router.get("/observations")
def observations(store: Store, limit: int = 100) -> list[dict[str, Any]]:
    return invoke(lambda: store.observations(limit))
@router.get("/metrics/drift")
def drift(campaign_id: str, store: Store, baseline_campaign_id: str | None = None, min_support: int = 30) -> dict[str, Any]:
    return invoke(lambda: store.drift(campaign_id, baseline_campaign_id, min_support))
@router.get("/{kind}")
def list_entries(kind: str, store: Store, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    return invoke(lambda: store.list(kind, limit, offset))
@router.get("/{kind}/{identifier}")
def detail(kind: str, identifier: str, store: Store) -> dict[str, Any]:
    return invoke(lambda: store.detail(kind, identifier))

