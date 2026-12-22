"""En mode développement, l'API ne sert que les clients locaux.

Le mode développement (``IS_DEV_MODE=true``) remplace toute authentification par un administrateur fictif. Le garde-fou
du démarrage ne voit que ``API_HOST`` : il ne sait rien d'un ``uvicorn --host 0.0.0.0`` lancé à la main, d'un conteneur
ou d'un environnement déployé par erreur dans ce mode. Ce middleware regarde donc chaque requête. Elle n'est servie que
si les trois conditions tiennent :

1. la connexion vient de la machine elle-même (boucle locale) ou d'une adresse de ``DEV_MODE_TRUSTED_CLIENTS`` ;
2. elle n'a pas été relayée : aucun en-tête ``X-Forwarded-For``, ``Forwarded``, ``X-Real-IP`` ou
   ``X-Forwarded-Host``. Derrière un proxy inverse, un tunnel ou une route, la connexion est locale mais l'appelant ne
   l'est pas ; et un serveur réglé pour croire ces en-têtes (``FORWARDED_ALLOW_IPS=*``) y lit l'adresse du client ;
3. une connexion locale demande l'API sous un nom local (``localhost``, ``127.0.0.1``, ``[::1]``) : un autre nom trahit
   un relais, ou une page web qui a fait pointer son propre nom de domaine vers la machine.

``DEV_MODE_TRUSTED_HOSTS`` (noms d'hôte, séparés par des virgules) lève les conditions 2 et 3 pour les requêtes
adressées à ces noms. Tout client ainsi servi est administrateur sans connexion.
"""

from collections.abc import Sequence

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.local_clients import TEST_CLIENT, Network, host_name, is_local_client, is_loopback_host, parse_trusted_clients

__all__ = ["REFUSAL", "DevModeLocalOnlyMiddleware", "is_local_client", "parse_trusted_clients"]

REFUSAL = "Mode développement : seuls les clients locaux sont servis."
REFUSAL_RELAYED = "Mode développement : une requête relayée par un proxy n'est pas servie."
REFUSAL_HOST = "Mode développement : l'API se joint par localhost ou 127.0.0.1, pas par un autre nom."
_RELAY_HEADERS = frozenset({b"x-forwarded-for", b"forwarded", b"x-real-ip", b"x-forwarded-host"})


class DevModeLocalOnlyMiddleware:
    """Refuse (403) toute requête qui n'est pas locale. À ne monter qu'en mode développement."""

    def __init__(self, app: ASGIApp, trusted: Sequence[Network] = (), trusted_hosts: Sequence[str] = ()) -> None:
        self.app = app
        self.trusted = tuple(trusted)
        self.trusted_hosts = frozenset(host.strip().lower() for host in trusted_hosts if host.strip())

    def refusal(self, scope: Scope) -> str | None:
        """Le motif du refus, ou None si la requête est servie."""
        client = scope.get("client")
        peer = client[0] if client else None
        if not is_local_client(peer, self.trusted):
            return REFUSAL
        headers = dict(scope.get("headers") or ())
        host = host_name(headers.get(b"host", b"").decode("latin-1"))
        if host in self.trusted_hosts:
            return None
        if not _RELAY_HEADERS.isdisjoint(headers):
            return REFUSAL_RELAYED
        # Le client de test en mémoire s'adresse à « testserver » : il ne passe par aucun nom de domaine.
        if peer != TEST_CLIENT and is_loopback_host(peer) and not is_loopback_host(host):
            return REFUSAL_HOST
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        refusal = self.refusal(scope)
        if refusal is None:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await JSONResponse(status_code=403, content={"detail": refusal})(scope, receive, send)
