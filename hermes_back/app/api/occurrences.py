"""Routes API pour les occurrences de contrôle (control_occurrences)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import AppContext, context
from app.core import database
from app.core.scope import Scope, get_scope
from app.domain.scheduling.schedules import OccurrenceRead, WaiveRequest
from app.services.auth.security import CurrentUser, get_current_user
from app.services.occurrence_service import OccurrenceService

router = APIRouter(tags=["occurrences"], dependencies=[Depends(get_current_user)])
Context = Annotated[AppContext, Depends(context)]


def _reachable(ctx: AppContext, occurrence: dict[str, Any] | None, scope: Scope) -> dict[str, Any]:
    """L'occurrence, ou 404 si elle n'existe pas ou n'est pas à la portée de l'utilisateur.

    Un manager ou un administrateur atteint toutes les occurrences. Un contrôleur atteint celles dont il est le
    porteur (identifiant ou nom, comme dans la liste) ou le porteur d'une étape (comme pour les exécutions).
    """
    missing = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Occurrence introuvable")
    if not occurrence:
        raise missing
    if scope.all:
        return occurrence
    user_sub = (scope.user_sub or "").strip().lower()
    user_name = (scope.user_name or "").strip().lower()
    owner_sub = str(occurrence.get("owner_sub") or "").strip().lower()
    owner_name = str(occurrence.get("owner_name") or "").strip().lower()
    if (user_sub and owner_sub == user_sub) or (user_name and owner_name == user_name):
        return occurrence
    if user_sub and database.fetch_one(
        ctx.db_path,
        "SELECT id FROM occurrence_steps WHERE occurrence_id = ? AND lower(trim(owner_sub)) = ?",
        (occurrence["id"], user_sub),
    ):
        return occurrence
    raise missing


@router.get(
    "/api/controls/{control_id}/occurrences",
    response_model=list[OccurrenceRead],
    status_code=status.HTTP_200_OK,
)
def list_occurrences(
    control_id: str,
    ctx: Context,
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    scope: Scope = Depends(get_scope),
) -> list[dict[str, Any]]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    occs = service.list_occurrences_for_control(control_id, limit=limit)
    if scope.all:
        return occs

    user_sub = (scope.user_sub or "").strip().lower()
    user_name = (scope.user_name or "").strip().lower()
    filtered = []
    for o in occs:
        o_sub = str(o.get("owner_sub") or "").strip().lower()
        o_name = str(o.get("owner_name") or "").strip().lower()
        if (user_sub and o_sub == user_sub) or (user_name and o_name == user_name):
            filtered.append(o)
    return filtered


@router.get(
    "/api/occurrences/{occurrence_id}",
    response_model=OccurrenceRead,
    status_code=status.HTTP_200_OK,
)
def get_occurrence(occurrence_id: int, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    return _reachable(ctx, service.get_occurrence(occurrence_id), scope)


@router.post(
    "/api/occurrences/{occurrence_id}/close",
    response_model=OccurrenceRead,
    status_code=status.HTTP_200_OK,
)
def close_occurrence(
    occurrence_id: int,
    ctx: Context,
    user: CurrentUser = Depends(get_current_user),
    scope: Scope = Depends(get_scope),
) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    _reachable(ctx, service.get_occurrence(occurrence_id), scope)
    user_dict = {"name": user.name, "email": user.email, "role": user.role.value}
    return service.close(occurrence_id, user=user_dict)


@router.post(
    "/api/occurrences/{occurrence_id}/validate",
    response_model=OccurrenceRead,
    status_code=status.HTTP_200_OK,
)
def validate_occurrence(
    occurrence_id: int,
    ctx: Context,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    user_dict = {"name": user.name, "email": user.email, "role": user.role.value}
    return service.validate(occurrence_id, user=user_dict)


@router.post(
    "/api/occurrences/{occurrence_id}/waive",
    response_model=OccurrenceRead,
    status_code=status.HTTP_200_OK,
)
def waive_occurrence(
    occurrence_id: int,
    payload: WaiveRequest,
    ctx: Context,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    user_dict = {"name": user.name, "email": user.email, "role": user.role.value}
    return service.waive(occurrence_id, reason=payload.reason, user=user_dict)
