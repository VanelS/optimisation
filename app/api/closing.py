"""Routes de gestion des jalons d'arrêté / clôture."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import AppContext, context
from app.core import database
from app.schemas.dashboard import MilestoneItem, UpdateMilestoneRequest
from app.services.auth.security import CurrentUser, Role, get_current_user

router = APIRouter(prefix="/api/closing", tags=["closing"])
Context = Annotated[AppContext, Depends(context)]


@router.get("/milestones", response_model=list[MilestoneItem], status_code=status.HTTP_200_OK)
def get_milestones(
    ctx: Context,
    period: str = Query(description="Période YYYY-MM"),
    user: CurrentUser = Depends(get_current_user),
) -> list[MilestoneItem]:
    database.initialize_raw_db(ctx.db_path)
    rows = database.fetch_all(
        ctx.db_path,
        "SELECT id, period, label, due_date, status, sort_order FROM closing_milestones WHERE period = ? ORDER BY sort_order ASC, due_date ASC",
        (period,),
    )
    return [MilestoneItem(**dict(r)) for r in rows]


@router.put("/milestones/{milestone_id}", response_model=MilestoneItem, status_code=status.HTTP_200_OK)
def update_milestone(
    milestone_id: int,
    payload: UpdateMilestoneRequest,
    ctx: Context,
    user: CurrentUser = Depends(get_current_user),
) -> MilestoneItem:
    if user.role not in (Role.manager, Role.admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seuls les managers et administrateurs peuvent modifier les jalons.",
        )
    database.initialize_raw_db(ctx.db_path)
    current = database.fetch_one(
        ctx.db_path,
        "SELECT id, period, label, due_date, status, sort_order FROM closing_milestones WHERE id = ?",
        (milestone_id,),
    )
    if current is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Jalon introuvable")

    data = dict(current)
    if payload.label is not None:
        data["label"] = payload.label
    if payload.due_date is not None:
        data["due_date"] = payload.due_date
    if payload.status is not None:
        data["status"] = payload.status
    if payload.sort_order is not None:
        data["sort_order"] = payload.sort_order

    with database.transaction(ctx.db_path) as conn:
        conn.execute(
            "UPDATE closing_milestones SET label = ?, due_date = ?, status = ?, sort_order = ? WHERE id = ?",
            (data["label"], data["due_date"], data["status"], data["sort_order"], milestone_id),
        )

    return MilestoneItem(**data)
