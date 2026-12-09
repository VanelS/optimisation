"""Setup services."""
from app.services.auth.auth_service import AuthService
def get_auth_service() -> AuthService:
    return AuthService()
