"""GET /me renvoie les profils métier (CC&C, DATR) de l'utilisateur connecté.

L'écran lit ``profiles`` dans la réponse de ``/me`` pour montrer les actions réservées aux profils (import Excel des
évaluations, clôture et réouverture de l'analyse). Sans ce champ, il croyait que personne n'avait de profil, alors que
le serveur, lui, les connaissait et vérifiait les droits.
"""

import asyncio
import json

import pytest
from starlette.requests import Request

from app.api import auth
from app.services.auth.security import CurrentUser, Role


def _me(monkeypatch, user: CurrentUser) -> dict:
    monkeypatch.setattr(auth, "get_current_user", lambda request, auth_service: user)
    request = Request({"type": "http", "method": "GET", "path": "/me", "headers": []})
    response = asyncio.run(auth.me(request, auth_service=None))
    assert response.headers["Cache-Control"] == "no-store"
    return json.loads(response.body)


@pytest.mark.parametrize(
    ("profiles", "expected"),
    [
        pytest.param(("datr",), ["datr"], id="datr"),
        pytest.param(("ccc", "datr"), ["ccc", "datr"], id="ccc-et-datr"),
        pytest.param((), [], id="aucun-profil"),
    ],
)
def test_me_returns_the_business_profiles_of_the_signed_in_user(monkeypatch, profiles, expected):
    user = CurrentUser(sub="u1", name="Vanel Test", email="vanel@example.com", role=Role.controller, payload={}, profiles=profiles)

    body = _me(monkeypatch, user)

    assert body["profiles"] == expected
    assert body["email"] == "vanel@example.com"
    assert body["role"] == "controller"
