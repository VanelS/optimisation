"""Sécurité et authentification."""
import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any
from fastapi import Depends, Request
from loguru import logger
from app.config import settings
from app.core.database import SessionLocal
from app.services.auth.auth_service import AuthService
from app.services.auth.errors import session_error
from app.services.auth.oauth_client import user_roles
from app.services.auth.session_service import SessionService
from app.services.auth.setup import get_auth_service
IS_DEV_MODE = settings.is_dev_mode
class Role(str, Enum):
    controller = "controller"
    manager = "manager"
    admin = "admin"
@dataclass(frozen=True)
class CurrentUser:
    sub: str
    name: str
    email: str | None
    role: Role
    payload: dict = None  # conserve les claims bruts
    profiles: tuple[str, ...] = ()  # profils metier (ccc, datr) de la table Hermes
    def get(self, key: str, default: Any = None) -> Any:
        """Compatibilité mapping/dict pour le code existant."""
        if key == "sub":
            return self.sub
        if key in ("name", "full_name"):
            return self.name
        if key == "email":
            return self.email
        if key == "role":
            return self.role.value
        if key == "can_switch_view":
            return self.role in (Role.manager, Role.admin)
        if key == "profiles":
            return list(self.profiles)
        if self.payload and key in self.payload:
            return self.payload[key]
        return default
    def __getitem__(self, key: str) -> Any:
        val = self.get(key)
        if val is None and key not in ("email", "sub", "name", "full_name", "role", "can_switch_view"):
            if self.payload and key in self.payload:
                return self.payload[key]
            raise KeyError(key)
        return val
def resolve_role(claims: dict) -> Role:
    """Résout le rôle utilisateur avec priorité admin > manager > controller, sinon default."""
    # HERMES_DEV_ROLE ne vaut qu'en mode développement : oubliée dans un environnement déployé, elle ne donne aucun rôle.
    if settings.is_dev_mode and settings.hermes_dev_role:
        dev_role_str = str(settings.hermes_dev_role).strip().lower()
        if dev_role_str in Role._value2member_map_:
            return Role(dev_role_str)
    role_map_raw = settings.hermes_role_map
    if isinstance(role_map_raw, dict):
        role_map = role_map_raw
    else:
        try:
            role_map = json.loads(role_map_raw) if role_map_raw else {}
        except Exception:
            role_map = {}
    claim_name = settings.hermes_role_claim or "groups"
    raw_groups = claims.get(claim_name)
    if raw_groups is None:
        # Fallback éventuel sur MyCompany-PrflFedrIden ou roles
        raw_groups = claims.get("MyCompany-PrflFedrIden") or claims.get("roles") or []
    if isinstance(raw_groups, str):
        groups = [raw_groups]
    elif isinstance(raw_groups, (list, set, tuple)):
        groups = list(raw_groups)
    else:
        groups = []
    mapped_roles: set[str] = set()
    for g in groups:
        g_str = str(g).strip()
        if g_str in role_map:
            mapped_roles.add(str(role_map[g_str]).lower())
        # Accepter aussi les correspondances exactes directes avec les rôles applicatifs ou rôles MyCompany configurés.
        # Les noms génériques ne valent qu'en mode développement : ailleurs, seuls les groupes configurés donnent un rôle.
        elif settings.is_dev_mode and g_str.lower() in ("admin", "manager", "controller"):
            mapped_roles.add(g_str.lower())
        elif g_str == settings.role_admin:
            mapped_roles.add("admin")
        elif g_str == settings.role_user_manager:
            mapped_roles.add("manager")
        elif g_str == settings.role_user:
            mapped_roles.add("controller")
    if "admin" in mapped_roles:
        return Role.admin
    if "manager" in mapped_roles:
        return Role.manager
    if "controller" in mapped_roles:
        return Role.controller
    default = settings.hermes_default_role
    if default and default.lower() in Role._value2member_map_:
        return Role(default.lower())
    return Role.controller
# Contournement temporaire en attendant les rôles du /me : liste blanche des administrateurs.
ADMINS_FILE = Path(__file__).resolve().parents[3] / "data" / "admins.json"
_admins_cache: tuple[float, frozenset[str]] | None = None
def _admin_emails() -> frozenset[str] | None:
    """Emails admin du fichier (minuscules), relus quand le fichier change ; None si absent, vide si illisible."""
    global _admins_cache
    try:
        mtime = ADMINS_FILE.stat().st_mtime
        if _admins_cache is not None and _admins_cache[0] == mtime:
            return _admins_cache[1]
        data = json.loads(ADMINS_FILE.read_text(encoding="utf-8"))
        emails = frozenset(str(item).strip().lower() for item in data["admins"] if str(item).strip())
    except FileNotFoundError:
        if ADMINS_FILE.is_symlink():
            # Le lien est là, sa cible a disparu : la liste est voulue, elle ne peut pas être lue.
            logger.warning("Liste des administrateurs introuvable derriere son lien : aucun administrateur")
            return frozenset()
        return None
    except Exception:  # noqa: BLE001 - un fichier illisible ne doit jamais bloquer l'authentification
        # Fichier présent mais illisible : la liste est voulue, elle ne peut pas être lue. Personne n'est administrateur.
        logger.warning("Liste des administrateurs illisible : aucun administrateur tant qu'elle n'est pas corrigee")
        return frozenset()
    _admins_cache = (mtime, emails)
    return emails
def apply_admin_allowlist(role: Role, email: str | None) -> Role:
    """Seuls les emails listés sont admin ; un admin non listé devient manager.

    Sans fichier, rôle inchangé. Avec un fichier illisible, personne n'est admin.
    """
    admins = _admin_emails()
    if admins is None:
        return role
    if email and email.strip().lower() in admins:
        return Role.admin
    return Role.manager if role is Role.admin else role
def _profiles_for(email: str | None) -> tuple[str, ...]:
    """Business profiles granted in the Hermes table; a lookup failure never blocks authentication."""
    if not email:
        return ()
    try:
        from app import config
        from app.core import categorization_workflow
        return tuple(categorization_workflow.profiles_of(config.get_db_path(), email))
    except Exception:  # noqa: BLE001 - profiles are additive, never an authentication dependency
        logger.warning("User profiles unavailable")
        return ()
def get_current_user(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
) -> CurrentUser:
    """Resolve the opaque server session and return normalized CurrentUser."""
    if IS_DEV_MODE:
        logger.warning("DEV MODE: Using fake user credentials")
        normalized = _normalize_user(
            {
                "sub": "dev-user-001",
                "given_name": "Rodrigo",
                "family_name": "Gogajeto",
                "email": "test@example.com",
                "MyCompany-PrflFedrIden": [user_roles.ADMIN],
                "groups": ["GRP_HERMES_ADMINS"],
            }
        )
        role = resolve_role(normalized)
        return CurrentUser(
            sub=normalized.get("sub", "dev-user-001"),
            name=normalized.get("full_name", "Rodrigo Gogajeto"),
            email=normalized.get("email"),
            role=role,
            payload=normalized,
            profiles=_profiles_for(normalized.get("email")),
        )
    raw = request.cookies.get(settings.session_cookie_name)
    if not raw:
        raise session_error("SESSION_MISSING", "Session missing")
    with SessionLocal() as db:
        row = SessionService().get_active(db, raw)
        if row is None:
            raise session_error("SESSION_EXPIRED", "Session expired or revoked")
        SessionService().touch(db, row)
        payload = json.loads(row.user_json)
        normalized = _normalize_user(payload)
        role = apply_admin_allowlist(resolve_role(normalized), normalized.get("email"))
        return CurrentUser(
            sub=str(normalized.get("sub") or normalized.get("email") or "unknown"),
            name=normalized.get("full_name", "unknown"),
            email=normalized.get("email"),
            role=role,
            payload=normalized,
            profiles=_profiles_for(normalized.get("email")),
        )
def _normalize_user(payload: dict) -> dict:
    """
    Normalise le payload JWT/session en dict stable.
    Garantit que 'full_name' est toujours présent.
    """
    full_name = (
        # Priorité 1 : déjà construit (session /openid)
        payload.get("full_name")
        # Priorité 2 : claim "name" OAuth standard
        or payload.get("name")
        # Priorité 3 : reconstruction depuis given_name + family_name
        or f"{payload.get('given_name', '')} {payload.get('family_name', '')}".strip()
        # Priorité 4 : fallback
        or "unknown"
    )
    return {
        **payload,  # conserve tous les champs originaux
        "full_name": full_name,  # ✅ toujours présent et normalisé
    }
