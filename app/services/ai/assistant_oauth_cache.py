"""Safe in-memory OAuth2 token cache with monotonic expiry and lock.

Guarantees:
- In-memory only: secrets are NEVER written to disk, DB or logs.
- Thread-safe with threading.Lock.
- Monotonic clock: protected against NTP/system clock jumps.
- Margin adapted to token duration (min 30s or 10% of expiry).
- Explicit invalidation on 401 or configuration change.
- No auto-retries.
"""

from __future__ import annotations

import base64
import threading
import time

import httpx

from app.services.ai.assistant_service import AssistantError


class OAuthTokenCache:
    """Thread-safe monotonic in-memory token cache for client credentials flow."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._access_token: str | None = None
        self._expires_at_monotonic: float = 0.0
        self._cache_key: str | None = None

    def invalidate(self) -> None:
        """Explicitly clear the cached token."""
        with self._lock:
            self._access_token = None
            self._expires_at_monotonic = 0.0
            self._cache_key = None

    def get_token(
        self,
        client: httpx.Client,
        token_url: str,
        client_id: str,
        client_secret: str,
        deadline: float,
    ) -> str:
        """Obtain a valid token, reusing cached one if still valid before deadline."""
        current_time = time.monotonic()
        if current_time >= deadline:
            raise AssistantError("provider_timeout", 503)

        key = f"{token_url}|{client_id}"
        # Fast path without lock
        if self._access_token is not None and self._cache_key == key and current_time < self._expires_at_monotonic:
            return self._access_token

        # Acquire lock respecting deadline
        remaining_lock = deadline - time.monotonic()
        if remaining_lock <= 0:
            raise AssistantError("provider_timeout", 503)

        acquired = self._lock.acquire(timeout=remaining_lock)
        if not acquired:
            raise AssistantError("provider_timeout", 503)

        try:
            current_time = time.monotonic()
            # Double-check inside lock
            if self._access_token is not None and self._cache_key == key and current_time < self._expires_at_monotonic:
                return self._access_token

            # Need refresh
            return self._refresh(
                client=client,
                token_url=token_url,
                client_id=client_id,
                client_secret=client_secret,
                deadline=deadline,
                cache_key=key,
            )
        finally:
            self._lock.release()

    def _refresh(
        self,
        client: httpx.Client,
        token_url: str,
        client_id: str,
        client_secret: str,
        deadline: float,
        cache_key: str,
    ) -> str:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssistantError("provider_timeout", 503)

        credentials = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        try:
            with client.stream(
                "POST",
                token_url,
                timeout=min(remaining, 15.0),
                data={"grant_type": "client_credentials"},
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Authorization": f"Basic {credentials}",
                    "Accept": "application/json",
                },
            ) as response:
                if response.status_code != 200:
                    raise AssistantError("provider_unavailable", 503)
                blob = bytearray()
                for chunk in response.iter_bytes():
                    if time.monotonic() >= deadline:
                        raise AssistantError("provider_timeout", 503)
                    blob.extend(chunk)
                    if len(blob) > 64 * 1024:
                        raise AssistantError("provider_response_limit", 503)
                import json

                body = json.loads(blob)
        except AssistantError:
            raise
        except Exception:
            raise AssistantError("provider_unavailable", 503) from None

        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise AssistantError("provider_unavailable", 503)

        try:
            expires_in_raw = body.get("expires_in")
            expires_in = int(expires_in_raw) if expires_in_raw is not None else 3600
        except (ValueError, TypeError):
            expires_in = 3600

        # Safety: minimum 10 seconds, safe margin
        if expires_in <= 10:
            margin = 2
        else:
            margin = min(30, int(expires_in * 0.1))

        self._expires_at_monotonic = time.monotonic() + max(1, expires_in - margin)
        self._access_token = token
        self._cache_key = cache_key
        return token


# Process-wide token cache singleton
TOKEN_CACHE = OAuthTokenCache()
