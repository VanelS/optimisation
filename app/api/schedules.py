"""Routes API pour les calendriers des contrôles (control_schedules)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import AppContext, context
from app.domain.scheduling.schedules import ScheduleRead, ScheduleUpdate
from app.services.auth.security import CurrentUser, Role, get_current_user
from app.services.occurrence_service import OccurrenceService

router = APIRouter(prefix="/api/schedules", tags=["schedules"], dependencies=[Depends(get_current_user)])
Context = Annotated[AppContext, Depends(context)]


@router.get("", response_model=list[ScheduleRead], status_code=status.HTTP_200_OK)
def list_schedules(ctx: Context) -> list[dict[str, Any]]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    return service.list_schedules()


@router.get("/{control_id}", response_model=ScheduleRead, status_code=status.HTTP_200_OK)
def get_schedule(control_id: str, ctx: Context) -> dict[str, Any]:
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    found = service.get_schedule(control_id)
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Calendrier {control_id} introuvable")
    return found


@router.put("/{control_id}", response_model=ScheduleRead, status_code=status.HTTP_200_OK)
def update_schedule(
    control_id: str,
    payload: ScheduleUpdate,
    ctx: Context,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    if user.role != Role.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seuls les administrateurs peuvent modifier les calendriers.",
        )
    service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    user_dict = {"name": user.name, "email": user.email, "role": user.role.value}
    updated = service.upsert_schedule(control_id, payload, user=user_dict)
    return updated
