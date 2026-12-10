"""AES-GCM encryption for server-mediated draft envelopes."""

import base64
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import settings


def _key(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def _keys() -> dict[str, bytes]:
    keys = {settings.draft_encryption_key_version: _key(settings.draft_encryption_key)}
    for item in settings.previous_draft_encryption_keys.split(","):
        if "=" not in item:
            continue
        version, value = item.split("=", 1)
        if version.strip() and value.strip():
            keys[version.strip()] = _key(value.strip())
    return keys


def encrypt(owner_sub: str, draft_type: str, schema_version: int, payload: dict) -> dict:
    draft_id = secrets.token_urlsafe(24)
    nonce = secrets.token_bytes(12)
    aad = f"{draft_id}:{owner_sub}:{draft_type}:{schema_version}".encode()
    plaintext = json.dumps(payload, separators=(",", ":")).encode()
    ciphertext = AESGCM(_key(settings.draft_encryption_key)).encrypt(nonce, plaintext, aad)
    now = datetime.now(UTC)
    return {
        "draft_id": draft_id,
        "draft_type": draft_type,
        "schema_version": schema_version,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
        "expires_at": (now + timedelta(days=settings.draft_retention_days)).isoformat(),
        "key_version": settings.draft_encryption_key_version,
        "nonce": base64.b64encode(nonce).decode(),
        "ciphertext": base64.b64encode(ciphertext).decode(),
        "aad": base64.b64encode(aad).decode(),
    }


def decrypt(owner_sub: str, envelope: dict) -> dict:
    required = {"draft_id", "draft_type", "schema_version", "key_version", "nonce", "ciphertext", "aad", "expires_at"}
    if not required.issubset(envelope):
        raise ValueError("Invalid draft envelope")
    expires_at = datetime.fromisoformat(envelope["expires_at"])
    # Stored drafts come back naive (SQLite DateTime); they were written in UTC.
    if (expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)) <= datetime.now(UTC):
        raise ValueError("Draft expired")
    aad = base64.b64decode(envelope["aad"])
    expected = f"{envelope['draft_id']}:{owner_sub}:{envelope['draft_type']}:{envelope['schema_version']}".encode()
    if not secrets.compare_digest(aad, expected):
        raise PermissionError("Draft owner mismatch")
    key = _keys().get(str(envelope["key_version"]))
    if key is None:
        raise ValueError("Unsupported draft key version")
    plaintext = AESGCM(key).decrypt(
        base64.b64decode(envelope["nonce"]),
        base64.b64decode(envelope["ciphertext"]),
        aad,
    )
    return json.loads(plaintext)


def envelope_size(envelope: dict) -> int:
    return len(json.dumps(envelope, separators=(",", ":")).encode())
