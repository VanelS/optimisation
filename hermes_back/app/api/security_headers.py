"""En-têtes de sécurité posés sur toutes les réponses de l'API.

L'API ne sert pas de page : du JSON, des fichiers à télécharger. La politique de contenu interdit donc tout script et
tout affichage dans un cadre. Les styles et les images en ligne restent permis, pour qu'un rapport HTML ouvert
directement dans le navigateur garde sa mise en forme.

Un en-tête déjà posé par une route est conservé.
"""

from collections.abc import Sequence

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
STRICT_TRANSPORT_SECURITY = "max-age=31536000"
_ALWAYS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class SecurityHeadersMiddleware:
    """Ajoute les en-têtes à chaque réponse HTTP, erreurs comprises.

    ``hsts`` : à activer quand l'API est servie en HTTPS (hors poste de développement).
    ``csp_exempt_paths`` : pages qui chargent leurs propres scripts, comme la documentation interactive.
    """

    def __init__(self, app: ASGIApp, *, hsts: bool, csp_exempt_paths: Sequence[str] = ()) -> None:
        self.app = app
        self.hsts = hsts
        self.csp_exempt_paths = frozenset(csp_exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with_policy = scope["path"] not in self.csp_exempt_paths

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _ALWAYS.items():
                    headers.setdefault(name, value)
                if with_policy:
                    headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
                if self.hsts:
                    headers.setdefault("Strict-Transport-Security", STRICT_TRANSPORT_SECURITY)
            await send(message)

        await self.app(scope, receive, send_with_headers)
