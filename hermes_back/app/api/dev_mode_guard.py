"""En mode développement, l'API ne sert que les clients locaux.

Le mode développement (``IS_DEV_MODE=true``) remplace toute authentification par un administrateur fictif. Le garde-fou
du démarrage ne voit que ``API_HOST`` : il ne sait rien d'un ``uvicorn --host 0.0.0.0`` lancé à la main, d'un conteneur
ou d'un environnement déployé par erreur dans ce mode. Ce middleware regarde donc chaque requête : un client qui n'est
pas la machine elle-même est refusé, où que le serveur écoute.

``DEV_MODE_TRUSTED_CLIENTS`` (adresses ou plages, séparées par des virgules) ouvre explicitement d'autres clients, par
exemple la passerelle d'un conteneur local. Tous ces clients sont alors administrateurs sans connexion.
"""

from collections.abc import Sequence

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.local_clients import Network, is_local_client, parse_trusted_clients

__all__ = ["REFUSAL", "DevModeLocalOnlyMiddleware", "is_local_client", "parse_trusted_clients"]

REFUSAL = "Mode développement : seuls les clients locaux sont servis."


class DevModeLocalOnlyMiddleware:
    """Refuse (403) toute requête dont le client n'est pas local. À ne monter qu'en mode développement.

    L'adresse lue est celle de la connexion (``scope["client"]``) : un en-tête ``X-Forwarded-For`` ne la change pas,
    sauf si le serveur a été configuré pour faire confiance à un proxy.
    """

    def __init__(self, app: ASGIApp, trusted: Sequence[Network] = ()) -> None:
        self.app = app
        self.trusted = tuple(trusted)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if is_local_client(client[0] if client else None, self.trusted):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await JSONResponse(status_code=403, content={"detail": REFUSAL})(scope, receive, send)
