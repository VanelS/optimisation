"""Authenticated encryption for server-side OIDC token sets."""
import base64
import hashlib
import json
import secrets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.config import settings
def _key(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()
def encrypt_token_set(token_set: dict) -> str:
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_key(settings.token_encryption_key)).encrypt(
        nonce,
        json.dumps(token_set, separators=(",", ":")).encode(),
        b"hermes-oidc-token-set-v1",
    )
    return f"{settings.token_encryption_key_version}:" + base64.urlsafe_b64encode(nonce + ciphertext).decode()
def decrypt_token_set(value: str) -> dict:
    if ":" not in value:
        raise ValueError("Legacy unencrypted token set is not accepted")
    version, encoded = value.split(":", 1)
    keys = {settings.token_encryption_key_version: settings.token_encryption_key}
    for item in settings.previous_token_encryption_keys.split(","):
        if "=" in item:
            old_version, old_key = item.split("=", 1)
            keys[old_version.strip()] = old_key.strip()
    key_value = keys.get(version)
    if not key_value:
        raise ValueError("Unknown token key version")
    raw = base64.urlsafe_b64decode(encoded.encode())
    if len(raw) <= 12:
        raise ValueError("Invalid encrypted token set")
    plaintext = AESGCM(_key(key_value)).decrypt(raw[:12], raw[12:], b"hermes-oidc-token-set-v1")
    result = json.loads(plaintext)
    if not isinstance(result, dict):
        raise ValueError("Invalid token set payload")
    return result
