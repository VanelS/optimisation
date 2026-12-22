"""Droit de passer une version en champion, regle par role dans la console d'administration.

Par defaut les trois roles promeuvent : le metier enregistre et promeut ses regles lui-meme. Un administrateur peut
reserver la promotion a certains roles ; il garde toujours ce droit, pour que le reglage ne verrouille personne dehors.
Le reglage vit avec les autres reglages de la console (`admin_settings.json`), avec ses vingt derniers changements.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import admin_settings

ALL_ROLES = ("controller", "manager", "admin")
ALWAYS_ALLOWED = "admin"
KEPT_CHANGES = 20
FORBIDDEN = "Votre rôle ne permet pas de passer une version en champion."


def role_of(user: Any) -> str | None:
    """Role d'un utilisateur (`CurrentUser` ou dictionnaire), None s'il n'en porte pas."""
    role = getattr(user, "role", None)
    if role is None and hasattr(user, "get"):
        role = user.get("role")
    return getattr(role, "value", role)


def allowed_roles(data_dir: Path | None = None) -> list[str]:
    stored = admin_settings.load(data_dir)["promotion_roles"]
    if stored is None:
        return list(ALL_ROLES)
    return [role for role in ALL_ROLES if role in stored or role == ALWAYS_ALLOWED]


def can_promote(user: Any, data_dir: Path | None = None) -> bool:
    allowed = allowed_roles(data_dir)
    # Tant que rien n'est reserve, personne n'est refuse : un appel interne sans role continue de fonctionner.
    return len(allowed) == len(ALL_ROLES) or role_of(user) in allowed


def state(data_dir: Path | None = None) -> dict[str, Any]:
    return {"roles": allowed_roles(data_dir), "changes": admin_settings.load(data_dir)["promotion_roles_changes"]}


def set_roles(roles: list[str], user: Any, data_dir: Path | None = None) -> dict[str, Any]:
    """Enregistre les roles autorises et garde la trace du changement. `ValueError` si la liste est refusee."""
    if len(set(roles)) != len(roles) or not set(roles) <= set(ALL_ROLES):
        raise ValueError("Rôles attendus : controller, manager, admin, une fois chacun.")
    if ALWAYS_ALLOWED not in roles:
        raise ValueError("Un administrateur garde toujours le droit de promouvoir.")
    ordered = [role for role in ALL_ROLES if role in roles]
    author = (user.get("full_name") or user.get("email") or user.get("sub")) if hasattr(user, "get") else None
    change = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "by": author or "", "roles": ordered}
    changes = [*admin_settings.load(data_dir)["promotion_roles_changes"], change][-KEPT_CHANGES:]
    admin_settings.update(data_dir, promotion_roles=ordered, promotion_roles_changes=changes)
    return state(data_dir)
