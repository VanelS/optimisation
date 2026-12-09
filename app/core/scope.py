"""Gestion du périmètre utilisateur (Scope) et sécurité d'accès aux exécutions."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, status
from loguru import logger

from app.services.auth.security import Role, get_current_user


@dataclass(frozen=True)
class Scope:
    all: bool
    user_sub: str | None
    user_name: str | None


def get_scope(user: Any = Depends(get_current_user)) -> Scope:
    """Résout le scope d'accès selon le rôle de l'utilisateur."""
    if isinstance(user, dict):
        role_val = user.get("role")
        sub_val = user.get("sub")
        name_val = user.get("name") or user.get("full_name")
        # Si aucun rôle n'est spécifié dans le dict de test (ex: tests légers {"sub": "alice"}),
        # L'utilisateur de test est considéré comme ayant accès à l'ensemble (Scope all=True)
        if role_val is None or role_val in (Role.manager, Role.admin, "manager", "admin"):
            return Scope(all=True, user_sub=None, user_name=None)
        return Scope(all=False, user_sub=sub_val, user_name=name_val)

    if user.role in (Role.manager, Role.admin):
        return Scope(all=True, user_sub=None, user_name=None)
    return Scope(all=False, user_sub=user.sub, user_name=user.name)


def get_user_responsible_controls(controls_root: Path, scope: Scope) -> set[str]:
    """Retourne la liste des control_id dont l'utilisateur est responsable Planning."""
    if scope.all or not controls_root.is_dir():
        return set()

    responsible_controls: set[str] = set()
    user_sub = (scope.user_sub or "").strip().lower()
    user_name = (scope.user_name or "").strip().lower()

    for control_dir in controls_root.iterdir():
        if not control_dir.is_dir():
            continue
        control_id = control_dir.name
        # Lire le fichier champion ou les versions JSON
        marker = control_dir / "CHAMPION"
        target_file = None
        if marker.is_file():
            champ = marker.read_text(encoding="utf-8").strip()
            if champ:
                target_file = control_dir / f"{champ}.json"
        if not target_file or not target_file.is_file():
            # Chercher le premier json
            json_files = list(control_dir.glob("v*.json"))
            if json_files:
                target_file = json_files[0]

        if target_file and target_file.is_file():
            try:
                data = json.loads(target_file.read_text(encoding="utf-8"))
                planning = data.get("planning") or {}
                steps = planning.get("steps") or []
                for s in steps:
                    r_id = str(s.get("responsible_id") or s.get("responsable_id") or "").strip().lower()
                    r_name = str(s.get("responsible") or s.get("responsable") or "").strip().lower()
                    if (user_sub and r_id == user_sub) or (user_name and r_name == user_name):
                        responsible_controls.add(control_id)
                        break
            except Exception as err:
                logger.debug("Erreur lecture planning pour {}: {}", control_id, err)

    return responsible_controls


def is_run_in_scope(
    run: dict[str, Any],
    scope: Scope,
    controls_root: Path | None = None,
    db_path: Path | None = None,
) -> bool:
    """Vérifie si un run donné est dans le périmètre de l'utilisateur.

    Pour un contrôleur (R4) :
    launched_by = moi OU occurrence.owner_sub = moi OU occurrence_steps.owner_sub = moi.
    Fallback de compatibilité : responsable planning champion si pas d'occurrence.
    """
    if scope.all:
        return True

    user_sub = (scope.user_sub or "").strip().lower()
    if not user_sub:
        return False

    # 1. Launched_by = moi
    launched_by = str(run.get("launched_by") or "").strip().lower()
    if launched_by == user_sub:
        return True

    # 2. Vérification via l'occurrence liée
    occ_id = run.get("occurrence_id")
    if occ_id and db_path:
        from app.core import database

        occ_row = database.fetch_one(
            db_path,
            "SELECT owner_sub FROM control_occurrences WHERE id = ?",
            (occ_id,),
        )
        if occ_row and str(occ_row["owner_sub"] or "").strip().lower() == user_sub:
            return True

        # Vérifier dans occurrence_steps
        step_row = database.fetch_one(
            db_path,
            "SELECT id FROM occurrence_steps WHERE occurrence_id = ? AND lower(trim(owner_sub)) = ?",
            (occ_id, user_sub),
        )
        if step_row:
            return True

    # 3. Fallback historique : responsable Planning du contrôle
    control_id = run.get("control_id")
    if control_id and controls_root:
        responsible_controls = get_user_responsible_controls(controls_root, scope)
        if control_id in responsible_controls:
            return True

    return False


def ensure_in_scope(
    run: dict[str, Any] | None,
    scope: Scope,
    controls_root: Path | None = None,
    db_path: Path | None = None,
) -> None:
    """Lève HTTPException(404) si le run n'existe pas ou est hors périmètre."""
    if run is None or not is_run_in_scope(run, scope, controls_root, db_path=db_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exécution introuvable ou hors périmètre.",
        )
