"""Portée des deux cookies posés à la connexion : le cookie de session et le jeton CSRF.

Le cookie de session n'est utile qu'à l'API. Sans ``SESSION_COOKIE_DOMAIN``, il reste propre à l'hôte de l'API (aucun
attribut ``Domain``) : les autres applications du domaine de la plateforme ne le reçoivent plus. ``SameSite`` vaut
``lax`` par défaut (``SESSION_COOKIE_SAMESITE``) : le cookie ne part plus avec les requêtes venues d'un autre site.

Le jeton CSRF, lui, doit être lu par le front, servi sur un autre hôte : il garde le domaine parent de la plateforme.
Ce n'est pas un secret d'authentification, seulement la moitié d'une vérification par double envoi.
"""

from typing import Any

from starlette.responses import Response

from app.config import settings

# Domaine parent sur lequel les deux cookies étaient posés avant le 22/12/2026.
LEGACY_PARENT_DOMAIN = ".mycaas.intraMyCompany.fr"


def is_local() -> bool:
    """Poste de développement : mode développement, ou front servi depuis la machine elle-même."""
    origins = settings.app_origins or ""
    return settings.is_dev_mode or "localhost" in origins or "127.0.0.1" in origins


def _shared_options() -> dict[str, Any]:
    local = is_local()
    return {"secure": not local, "samesite": "lax" if local else settings.session_cookie_samesite}


def csrf_cookie_options() -> dict[str, Any]:
    """Jeton CSRF : lisible par le front, donc sur le domaine configuré, à défaut le domaine parent de la plateforme."""
    domain = settings.session_cookie_domain or (None if is_local() else LEGACY_PARENT_DOMAIN)
    return {**_shared_options(), "domain": domain}


def session_cookie_options() -> dict[str, Any]:
    """Cookie de session : sur le domaine configuré, à défaut propre à l'hôte de l'API."""
    return {**_shared_options(), "domain": settings.session_cookie_domain or None}


def _retire_parent_domain_cookie(response: Response) -> None:
    """Efface le cookie de session qu'une version précédente a pu laisser sur le domaine parent.

    Sans cela, un navigateur garderait jusqu'à son expiration une session lisible par les autres applications du
    domaine, et encore valide après une déconnexion.
    """
    if settings.session_cookie_domain or is_local():
        return
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        **{**session_cookie_options(), "domain": LEGACY_PARENT_DOMAIN},
    )


def set_session_cookie(response: Response, raw_session: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session,
        httponly=True,
        max_age=settings.session_absolute_timeout_seconds,
        path="/",
        **session_cookie_options(),
    )
    _retire_parent_domain_cookie(response)


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/", httponly=True, **session_cookie_options())
    _retire_parent_domain_cookie(response)
