"""Routes d'authentification SSO MyCompany (OAuth2 / OIDC).

Trois routes publiques (pas de get_current_user en dépendance) :
  GET /login   → redirect vers le serveur d'autorisation MyCompany
  GET /openid  → callback OAuth, pose le cookie JWT httponly
  GET /me      → retourne les infos de l'utilisateur connecté
  GET /logout  → supprime le cookie et redirige vers /login
"""

from authlib.integrations.base_client import OAuthError
from fastapi import APIRouter, Depends, HTTPException, status
from loguru import logger
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from app.config import VERSION, settings
from app.core.database import SessionLocal
from app.infrastructure.activity_logger import LogAction, log_service
from app.services.auth.oauth_client import oauth
from app.services.auth.security import get_current_user
from app.services.auth.session_service import SessionService
from app.services.auth.setup import get_auth_service


def _csrf(request: Request) -> None:
    import secrets

    cookie = request.cookies.get(settings.csrf_cookie_name)
    supplied = request.headers.get("X-CSRF-Token")
    if not cookie or not supplied or not secrets.compare_digest(cookie, supplied):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


IS_DEV_MODE = settings.is_dev_mode
APP_ORIGINS = settings.app_origins
REDIRECT_URI = settings.redirect_uri
_APP_NAME = settings.app_name
_APP_VERSION = VERSION


# En haut de auth.py — ajouter après les imports
_is_local = IS_DEV_MODE or "localhost" in (APP_ORIGINS or "") or "127.0.0.1" in (APP_ORIGINS or "")

_COOKIE_DOMAIN = settings.session_cookie_domain or (None if _is_local else ".mycaas.intraMyCompany.fr")
_COOKIE_CONFIG = {
    "secure": not _is_local,
    "samesite": "lax" if _is_local else "none",
    "domain": _COOKIE_DOMAIN,
}

logger.info(
    "Cookie config — local={} secure={} samesite={} domain={}",
    _is_local,
    _COOKIE_CONFIG["secure"],
    _COOKIE_CONFIG["samesite"],
    _COOKIE_CONFIG["domain"],
)


router = APIRouter(tags=["authentification"])


@router.get("/login", name="login", status_code=status.HTTP_200_OK)
async def login(request: Request):
    """Handle user authentication via OAuth."""
    logger.info("Login endpoint called.")
    try:
        if IS_DEV_MODE:
            logger.warning("DEV MODE: Bypassing OAuth, using fake credentials")
            log_service.add_log(
                email="dev@hermes.local",
                full_name="Dev User",
                action=LogAction.Login,
                description={
                    "status": "Success",
                    "details": "DEV MODE login — bypass OAuth",
                    "app_name": _APP_NAME,
                    "version": _APP_VERSION,
                },
                version=_APP_VERSION,
            )
            import secrets as _secrets

            dev_user = {
                "sub": "dev-user",
                "email": "dev@hermes.local",
                "full_name": "Dev User",
                "given_name": "Dev",
                "family_name": "User",
            }
            with SessionLocal() as db:
                raw_session = SessionService().create(db, dev_user, {})
            csrf = _secrets.token_urlsafe(32)
            response = RedirectResponse(url=f"{APP_ORIGINS}/sso")
            response.set_cookie(
                key=settings.csrf_cookie_name,
                value=csrf,
                httponly=False,
                path="/",
                **_COOKIE_CONFIG,
            )
            response.set_cookie(
                key=settings.session_cookie_name,
                value=raw_session,
                httponly=True,
                max_age=settings.session_absolute_timeout_seconds,
                path="/",
                **_COOKIE_CONFIG,
            )
            return response

        return await oauth.MyCompany.authorize_redirect(request, REDIRECT_URI)

    except HTTPException:
        raise
    except OAuthError as error:
        logger.error("OAuth error during authentication redirect: {}", error)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Authentication error.")

    except Exception as error:
        logger.error("Unexpected error during login redirect: {}", error)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Unexpected authentication error.")


@router.get("/openid", name="openid", status_code=status.HTTP_200_OK)
async def auth(
    request: Request,
    auth_service=Depends(get_auth_service),
):
    logger.info("Auth endpoint called.")
    try:
        token = await oauth.MyCompany.authorize_access_token(request)
        logger.info("Access token received.")
        id_token = token.get("id_token")
        user_info = {}

        if id_token:
            user_info = auth_service.parse_and_validate_id_token(id_token)
            logger.info("User info received for user: {}", user_info.get("email", "unknown"))
        else:
            logger.warning("No id_token found in the token response.")

        if not id_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="ID token missing")
        email = user_info.get("email", "unknown")
        full_name = f"{user_info.get('given_name', '')} {user_info.get('family_name', '')}".strip() or user_info.get("name", "unknown")

        sub = user_info.get("sub")
        if not sub:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="OIDC subject missing")
        logger.info("SSO JWT claims keys: {}", list(user_info.keys()))
        logger.info("SSO MyCompany-PrflFedrIden value: {}", user_info.get("MyCompany-PrflFedrIden"))
        user = {
            "sub": sub,
            "email": email,
            "full_name": full_name,  # ← clé stable utilisée par le décorateur
            "given_name": user_info.get("given_name", ""),
            "family_name": user_info.get("family_name", ""),
            "MyCompany-PrflFedrIden": user_info.get("MyCompany-PrflFedrIden", []),
        }

        log_service.add_log(
            email=email,
            full_name=full_name,
            action=LogAction.Login,
            description={
                "status": "Success",
                "details": f"SSO login via MyCompany — {email}",
            },
            version=_APP_VERSION,
        )

        with SessionLocal() as db:
            raw_session = SessionService().create(db, user, token)
        response = RedirectResponse(url=f"{APP_ORIGINS}/sso")
        csrf = __import__("secrets").token_urlsafe(32)
        response.set_cookie(key=settings.csrf_cookie_name, value=csrf, httponly=False, path="/", **_COOKIE_CONFIG)
        response.set_cookie(
            key=settings.session_cookie_name,
            value=raw_session,
            httponly=True,
            max_age=settings.session_absolute_timeout_seconds,
            path="/",
            **_COOKIE_CONFIG,
        )
        logger.info("Cookie set for user: {}", email)
        return response

    except OAuthError as error:
        logger.error("OAuth error in /openid: {}", error)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Authentication error.")
    except HTTPException:
        raise
    except Exception as error:
        logger.error("Unexpected error in /openid: {}", error)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Unexpected authentication error.")


@router.get("/me", name="me", status_code=status.HTTP_200_OK)
async def me(request: Request, auth_service=Depends(get_auth_service)):
    logger.info("Me endpoint called.")
    user = get_current_user(request, auth_service)
    # Récupérer les données brutes sous-jacentes pour rétro-compatibilité totale avec SSO front
    raw_payload = getattr(user, "payload", {}) or {}
    data = {
        **raw_payload,
        "sub": user.sub if hasattr(user, "sub") else user.get("sub"),
        "name": user.name if hasattr(user, "name") else (user.get("full_name") or user.get("name")),
        "full_name": user.name if hasattr(user, "name") else (user.get("full_name") or user.get("name")),
        "given_name": raw_payload.get("given_name") or (user.name.split()[0] if hasattr(user, "name") and user.name else "unknown"),
        "family_name": raw_payload.get("family_name") or (user.name.split()[-1] if hasattr(user, "name") and user.name else "unknown"),
        "email": user.email if hasattr(user, "email") else user.get("email"),
        "role": user.role.value if hasattr(user, "role") and hasattr(user.role, "value") else str(user.get("role", "controller")),
        "can_switch_view": (
            (user.role.value in ("manager", "admin"))
            if hasattr(user, "role") and hasattr(user.role, "value")
            else str(user.get("role", "")).lower() in ("manager", "admin")
        ),
        # Profils métier (ccc, datr) de la table Hermes : l'écran montre les actions qui leur sont réservées.
        "profiles": list(user.get("profiles") or []),
    }
    # Si MyCompany-PrflFedrIden n'est pas présent dans raw_payload, le renseigner depuis le rôle
    if "MyCompany-PrflFedrIden" not in data or not data["MyCompany-PrflFedrIden"]:
        role_val = data["role"]
        if role_val == "admin":
            data["MyCompany-PrflFedrIden"] = [settings.role_admin]
        elif role_val == "manager":
            data["MyCompany-PrflFedrIden"] = [settings.role_user_manager]
        else:
            data["MyCompany-PrflFedrIden"] = [settings.role_user]

    response = JSONResponse(data)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/logout", name="logout", status_code=status.HTTP_200_OK)
async def logout(
    request: Request,
    auth_service=Depends(get_auth_service),
):
    try:
        _csrf(request)
        logger.info("Logout endpoint called.")
        email = "unknown"
        if IS_DEV_MODE:
            logger.warning("DEV MODE: Using fake user for logout")
            email = "dev@hermes.local"
        else:
            raw = request.cookies.get(settings.session_cookie_name)
            if raw:
                with SessionLocal() as db:
                    SessionService().revoke(db, raw)

        log_service.end_action(
            email,
            LogAction.Login,
            {"details": f"Logout — {email}", "status": "Success"},
        )

        redirect_url = f"{APP_ORIGINS}/login"
        response = RedirectResponse(url=redirect_url)
        # Dans /logout — remplacer delete_cookie :
        response.delete_cookie(
            key=settings.session_cookie_name,
            path="/",
            domain=_COOKIE_CONFIG["domain"],
            secure=_COOKIE_CONFIG["secure"],
            httponly=True,
            samesite=_COOKIE_CONFIG["samesite"],
        )
        response.delete_cookie(
            key=settings.csrf_cookie_name,
            path="/",
            domain=_COOKIE_CONFIG["domain"],
            secure=_COOKIE_CONFIG["secure"],
            httponly=False,
            samesite=_COOKIE_CONFIG["samesite"],
        )

        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during logout: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
