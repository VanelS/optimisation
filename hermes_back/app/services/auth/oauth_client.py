"""Client OAuth pour MyCompany."""
from authlib.integrations.starlette_client import OAuth
from loguru import logger
from pydantic_settings import BaseSettings
from app.config import settings
class UserRoles(BaseSettings):
    """User roles for authorization.

    Les valeurs sont lues depuis les variables d'environnement ROLE_ADMIN,
    ROLE_USER, ROLE_USER_MANAGER. Si absentes (CI, tests), des valeurs
    fictives sont utilisées — la sécurité est assurée par get_current_user
    qui vérifie le token JWT, pas uniquement ces constantes de rôle.
    """
    ALL: str = "ALL"
    ADMIN: str = settings.role_admin
    USER: str = settings.role_user
    USER_MANAGER: str = settings.role_user_manager
    model_config = {"env_prefix": "ROLE_", "extra": "ignore"}
user_roles = UserRoles()
oauth = OAuth()
CLIENT_ID = settings.client_id
CLIENT_SECRET = settings.client_secret
TOKEN_URI = settings.token_uri
AUTHORIZATION_URI = settings.authorization_uri
USER_INFO_URI = settings.user_info_uri
JWKS_URI = settings.jwks_uri
SCOPES = settings.scopes
def _ssl_verify() -> bool | str:
    """Retourne la valeur de vérification TLS pour le client OAuth MyCompany.

    Si SSL_CA_BUNDLE est défini dans la config (chemin vers le CA bundle MyCompany/MySecondCompany),
    il est utilisé directement. Sinon, la vérification TLS standard est activée (True).
    Cela évite l'erreur CERTIFICATE_VERIFY_FAILED sur les certificats internes MyCompany.
    """
    ca_bundle = settings.ssl_ca_bundle.strip()
    if ca_bundle:
        logger.info("OAuth SSL verify: using CA bundle at {}", ca_bundle)
        return ca_bundle
    logger.info("OAuth SSL verify: using default system CA bundle")
    return True
def register_oauth_client():
    """Register an OAuth client with the provided configuration parameters."""
    try:
        config = {
            "name": "MyCompany",
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "access_token_url": TOKEN_URI,
            "authorize_url": AUTHORIZATION_URI,
            "userinfo_endpoint": USER_INFO_URI,
            "jwks_uri": JWKS_URI,
            "client_kwargs": {
                "scope": SCOPES,
                "verify": _ssl_verify(),
                "token_endpoint_auth_method": "client_secret_post",
            },
        }
        oauth.register(**config)
        logger.info("OAuth client 'MyCompany' registered successfully")
    except KeyError as e:
        logger.error(f"Missing configuration key: {e}", exc_info=True)
        raise
    except Exception as e:
        logger.critical(f"Error registering OAuth client 'MyCompany': {e}", exc_info=True)
        raise
IS_DEV_MODE = settings.is_dev_mode
if not IS_DEV_MODE:
    register_oauth_client()
else:
    logger.info("DEV MODE: Skipping OAuth client registration")
