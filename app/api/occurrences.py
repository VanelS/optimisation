"""Routes API pour les occurrences de contrôle (control_occurrences)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import AppContext, context
from app.core.scope import Scope, get_scope
from app.domain.scheduling.schedules import OccurrenceRead, WaiveRequest
from app.services.auth.security import CurrentUser, get_current_user
from app.services.occurrence_service import OccurrenceService

router = APIRouter(tags=["occurrences"], dependencies=[Depends(get_current_user)])
Context = Annotated[AppContext, Depends(context)]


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
def get_occurrence(occurrence_id: int, ctx: Context) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    found = service.get_occurrence(occurrence_id)
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Occurrence introuvable")
    return found


@router.post(
    "/api/occurrences/{occurrence_id}/close",
    response_model=OccurrenceRead,
    status_code=status.HTTP_200_OK,
)
def close_occurrence(
    occurrence_id: int,
    ctx: Context,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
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
