"""POST /session/refresh answers with the session's user, like GET /session."""

import asyncio
import contextlib
import json
from types import SimpleNamespace

from starlette.requests import Request

from app.api import session
from app.services.auth.security import CurrentUser, Role

STORED_USER = {"sub": "u1", "name": "Utilisateur", "email": None, "role": "controller"}


class _Service:
    def refresh_lock(self, raw):
        return contextlib.nullcontext()

    def get_active(self, db, raw):
        return SimpleNamespace(user_json=json.dumps(STORED_USER))

    def token_set(self, row):
        return {}  # no refresh token: the session is only touched

    def touch(self, db, row):
        pass


def test_refresh_returns_the_stored_user(monkeypatch):
    monkeypatch.setattr(session, "_csrf", lambda request: None)
    monkeypatch.setattr(session, "SessionService", _Service)
    monkeypatch.setattr(session, "SessionLocal", contextlib.nullcontext)
    cookie = f"{session.settings.session_cookie_name}=raw".encode()
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [(b"cookie", cookie)]})
    # get_current_user yields a CurrentUser dataclass, which JSONResponse cannot serialize.
    user = CurrentUser(sub="u1", name="Utilisateur", email=None, role=Role.controller)

    response = asyncio.run(session.refresh(request, user=user))

    assert json.loads(response.body) == {"status": "active", "user": STORED_USER}
    assert response.headers["Cache-Control"] == "no-store"
