"""Opaque server-side session lifecycle."""
import hashlib
import hmac
import json
import secrets
import threading
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from app.config import settings
from app.models.auth_session import AuthSession
from app.models.encrypted_draft import EncryptedDraft
from app.services.auth.token_cipher import decrypt_token_set, encrypt_token_set
def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)
def session_hash(raw: str) -> str:
    return hmac.new(settings.session_pepper.encode(), raw.encode(), hashlib.sha256).hexdigest()
class SessionService:
    _refresh_locks: dict[str, threading.Lock] = {}
    _refresh_locks_guard = threading.Lock()
    @classmethod
    def refresh_lock(cls, raw: str) -> threading.Lock:
        key = session_hash(raw)
        with cls._refresh_locks_guard:
            return cls._refresh_locks.setdefault(key, threading.Lock())
    def create(self, db: Session, user: dict, token_set: dict) -> str:
        raw = secrets.token_urlsafe(32)
        now = _now()
        row = AuthSession(
            session_id_hash=session_hash(raw),
            user_sub=str(user["sub"]),
            user_email=str(user.get("email", "")),
            user_json=json.dumps(user, separators=(",", ":")),
            encrypted_token_set=encrypt_token_set(token_set),
            created_at=now,
            last_activity_at=now,
            idle_expires_at=now + timedelta(seconds=settings.session_idle_timeout_seconds),
            absolute_expires_at=now + timedelta(seconds=settings.session_absolute_timeout_seconds),
        )
        db.add(row)
        db.commit()
        return raw
    def get_active(self, db: Session, raw: str) -> AuthSession | None:
        row = self.get(db, raw)
        if row is None or row.revoked_at is not None or row.locked_at is not None:
            return None
        now = _now()
        if row.idle_expires_at <= now or row.absolute_expires_at <= now:
            row.revoked_at = now
            row.revocation_reason = "expired"
            db.commit()
            return None
        return row
    def get(self, db: Session, raw: str) -> AuthSession | None:
        if not raw:
            return None
        return db.scalar(select(AuthSession).where(AuthSession.session_id_hash == session_hash(raw)))
    def touch(self, db: Session, row: AuthSession) -> None:
        now = _now()
        if (now - row.last_activity_at).total_seconds() < settings.session_touch_interval_seconds:
            return
        row.last_activity_at = now
        row.idle_expires_at = min(
            now + timedelta(seconds=settings.session_idle_timeout_seconds),
            row.absolute_expires_at,
        )
        db.commit()
    def refresh_token_set(self, db: Session, raw: str, token_set: dict) -> AuthSession | None:
        """Replace the server-side OIDC token set for an active session."""
        row = self.get_active(db, raw)
        if row is None:
            return None
        expected_version = row.version
        now = _now()
        result = db.execute(
            update(AuthSession)
            .where(AuthSession.id == row.id, AuthSession.version == expected_version)
            .values(
                encrypted_token_set=encrypt_token_set(token_set),
                token_key_version=settings.token_encryption_key_version,
                version=expected_version + 1,
                last_activity_at=now,
                idle_expires_at=min(
                    now + timedelta(seconds=settings.session_idle_timeout_seconds),
                    row.absolute_expires_at,
                ),
            )
        )
        if result.rowcount != 1:
            db.rollback()
            return None
        db.commit()
        return self.get_active(db, raw)
    def token_set(self, row: AuthSession) -> dict:
        return decrypt_token_set(row.encrypted_token_set)
    def lock(self, db: Session, raw: str, reason: str = "inactivity") -> None:
        row = db.scalar(select(AuthSession).where(AuthSession.session_id_hash == session_hash(raw)))
        if row is not None and row.revoked_at is None:
            row.locked_at = row.locked_at or _now()
            row.revoked_at = row.revoked_at or _now()
            row.revocation_reason = row.revocation_reason or reason
            db.commit()
    def revoke(self, db: Session, raw: str, reason: str = "logout") -> None:
        self.lock(db, raw, reason)
    def purge_expired(self, db: Session) -> int:
        now = _now()
        sessions = db.execute(delete(AuthSession).where((AuthSession.absolute_expires_at < now) | (AuthSession.revoked_at.is_not(None))))
        drafts = db.execute(delete(EncryptedDraft).where(EncryptedDraft.expires_at < now))
        db.commit()
        return (sessions.rowcount or 0) + (drafts.rowcount or 0)
