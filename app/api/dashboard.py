"""Endpoints des tableaux de bord contrôleur et manager (basés sur control_occurrences)."""

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger

from app.api.deps import AppContext, context
from app.core import control_store, database, repository
from app.core.scope import Scope, get_scope
from app.domain.scheduling.periods import Frequency, Period
from app.domain.scheduling.schedules import OccurrenceStatus
from app.schemas.dashboard import (
    AnomalyRuleCount,
    ControllerAnomalies,
    ControllerDashboardResponse,
    ControllerKpis,
    ControlOwner,
    FrequencyBreakdown,
    LastRunInfo,
    ManagerAlert,
    ManagerDashboardResponse,
    ManagerKpis,
    ManagerProgress,
    MilestoneItem,
    OccRow,
    TeamMemberProgress,
)
from app.services.auth.security import CurrentUser, Role, get_current_user
from app.services.occurrence_service import OccurrenceService

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
Context = Annotated[AppContext, Depends(context)]


def _primary_action_for_status(status_val: str, has_run: bool) -> str:
    if status_val == OccurrenceStatus.to_judge.value:
        return "judge"
    elif status_val in (OccurrenceStatus.open.value, OccurrenceStatus.late.value, OccurrenceStatus.planned.value):
        return "run"
    elif status_val == OccurrenceStatus.blocked.value:
        return "rerun"
    elif status_val == OccurrenceStatus.done.value:
        return "validate"
    return "view"


def _row_from_occ(ctx: AppContext, occ: dict[str, Any]) -> OccRow:
    cid = occ["control_id"]
    # Nom du contrôle
    champ = control_store.champion_version(ctx.controls_root, cid)
    name = cid
    if champ:
        try:
            doc = control_store.read_raw(ctx.controls_root, f"{cid}@{champ}")
            name = doc.get("name") or doc.get("title") or doc.get("label") or cid
        except Exception:
            name = cid

    sched_row = database.fetch_one(ctx.db_path, "SELECT frequency FROM control_schedules WHERE control_id = ?", (cid,))
    freq_str = sched_row["frequency"] if sched_row else "monthly"

    # Libellé de période
    p_label = occ["period_key"]
    try:
        if not occ["period_key"].startswith("ADHOC"):
            p_obj = Period.parse(occ["period_key"])
            p_label = p_obj.label("fr")
    except Exception:
        p_label = occ["period_key"]

    last_run = None
    if occ.get("current_run_id"):
        run_dict = repository.get_execution(ctx.db_path, occ["current_run_id"])
        if run_dict:
            last_run = LastRunInfo(
                run_id=run_dict["run_id"],
                at=str(run_dict.get("started_at") or ""),
                status=str(run_dict.get("status") or ""),
            )

    owner = ControlOwner(
        sub=occ.get("owner_sub"),
        name=occ.get("owner_name") or "Non assigné",
    )

    action = _primary_action_for_status(occ["status"], bool(last_run))

    return OccRow(
        occurrence_id=occ["id"],
        control_id=cid,
        name=name,
        version=occ.get("control_version") or champ,
        frequency=freq_str,
        period_key=occ["period_key"],
        period_label=p_label,
        status=occ["status"],
        ko_unjudged=int(occ.get("ko_unjudged") or 0),
        due_at=occ["due_at"],
        owner=owner,
        last_run=last_run,
        primary_action=action,
    )


def _get_selected_closing_dates(period: str) -> tuple[date, date]:
    """Arrêté YYYY-MM = due_at tombe entre le 1er jour du mois suivant et la fin de ce mois."""
    # Ex: period = '2026-09' -> mois suivant = octobre 2026 (2026-10-01 au 2026-10-31)
    parts = period.split("-")
    year, month = int(parts[0]), int(parts[1])
    next_month = month + 1
    next_year = year
    if next_month > 12:
        next_month = 1
        next_year += 1

    import calendar

    last_day = calendar.monthrange(next_year, next_month)[1]
    start_d = date(next_year, next_month, 1)
    end_d = date(next_year, next_month, last_day)
    return start_d, end_d


@router.get("/controller", response_model=ControllerDashboardResponse, status_code=status.HTTP_200_OK)
def get_controller_dashboard(
    ctx: Context,
    period: str = Query(description="Période sélectionnée (YYYY-MM)", default="2026-09"),
    scope: Scope = Depends(get_scope),
) -> ControllerDashboardResponse:
    database.initialize_raw_db(ctx.db_path)
    occ_service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)

    start_d, end_d = _get_selected_closing_dates(period)
    start_str, end_str = start_d.isoformat(), end_d.isoformat()

    # 1. Lire toutes les occurrences dont due_at est dans la fenêtre
    query = """
        SELECT * FROM control_occurrences
        WHERE due_at >= ? AND due_at <= ?
        ORDER BY due_at ASC, id ASC
    """
    rows = database.fetch_all(ctx.db_path, query, (start_str, end_str))
    all_occs = [dict(r) for r in rows]

    # Filtrer par scope utilisateur si non admin/manager
    user_sub = (scope.user_sub or "").strip().lower()
    user_name = (scope.user_name or "").strip().lower()

    filtered_occs = []
    for o in all_occs:
        if scope.all:
            filtered_occs.append(o)
            continue
        o_sub = str(o.get("owner_sub") or "").strip().lower()
        o_name = str(o.get("owner_name") or "").strip().lower()
        if (user_sub and o_sub == user_sub) or (user_name and o_name == user_name):
            filtered_occs.append(o)
        else:
            # Vérifier si l'utilisateur est owner d'une étape de l'occurrence
            step = database.fetch_one(
                ctx.db_path,
                "SELECT id FROM occurrence_steps WHERE occurrence_id = ? AND lower(trim(owner_sub)) = ?",
                (o["id"], user_sub),
            )
            if step:
                filtered_occs.append(o)

    # Séparer hebdomadaires (this_week) vs arrêté
    this_week_occs: list[OccRow] = []
    closing_occs: list[OccRow] = []

    today_d = date.today()
    limit_48h = today_d + timedelta(days=2)

    for o in filtered_occs:
        sched = occ_service.get_schedule(o["control_id"])
        row_item = _row_from_occ(ctx, o)
        if sched and sched.get("frequency") == Frequency.weekly.value:
            this_week_occs.append(row_item)
        else:
            closing_occs.append(row_item)

    # today = statuts open|to_judge|blocked|late ou due_at <= 48h
    today_rows: list[OccRow] = []
    for r in closing_occs:
        due = date.fromisoformat(r.due_at)
        if r.status in ("open", "to_judge", "blocked", "late") or due <= limit_48h:
            today_rows.append(r)

    # Calcul KPIs
    assigned_count = len(closing_occs)
    ko_to_judge_count = sum(r.ko_unjudged for r in closing_occs)
    due_48h_count = sum(1 for r in closing_occs if date.fromisoformat(r.due_at) <= limit_48h and r.status != "done")

    # runs_30d
    since_30d = (today_d - timedelta(days=30)).isoformat()
    if scope.all:
        exec_rows = database.fetch_all(
            ctx.db_path,
            "SELECT COUNT(*) AS c FROM executions WHERE started_at >= ?",
            (since_30d,),
        )
    else:
        exec_rows = database.fetch_all(
            ctx.db_path,
            "SELECT COUNT(*) AS c FROM executions WHERE started_at >= ? AND (lower(trim(launched_by)) = ? OR lower(trim(launched_by_name)) = ?)",
            (since_30d, user_sub, user_name),
        )
    runs_30d_count = exec_rows[0]["c"] if exec_rows else 0

    kpis = ControllerKpis(
        assigned=assigned_count,
        ko_to_judge=ko_to_judge_count,
        due_48h=due_48h_count,
        runs_30d=runs_30d_count,
    )

    # Anomalies pour l'occurrence prioritaire avec KO
    anomalies = None
    occ_with_ko = next((r for r in closing_occs if r.ko_unjudged > 0 and r.last_run), None)
    if occ_with_ko and occ_with_ko.last_run:
        # Lire les règles KO depuis le parquet du run si possible
        by_rule: list[AnomalyRuleCount] = []
        try:
            import pandas as pd

            run_dir = ctx.untracked_dir / "runs" / occ_with_ko.control_id / occ_with_ko.last_run.run_id
            if not run_dir.exists():
                run_dir = ctx.untracked_dir / "runs" / occ_with_ko.last_run.run_id
            if run_dir.exists():
                pq_files = sorted(run_dir.glob("*_step4_process_control_*.parquet"))
                if pq_files:
                    df = pd.read_parquet(pq_files[-1])
                    if "control_status" in df.columns and "control_rule" in df.columns:
                        ko_sub = df[df["control_status"] == "ko"]
                        counts = ko_sub["control_rule"].value_counts()
                        for rname, cval in counts.items():
                            by_rule.append(AnomalyRuleCount(rule=str(rname), count=int(cval)))
        except Exception as exc:
            logger.debug("Erreur chargement anomalies: {}", exc)

        if not by_rule:
            by_rule = [AnomalyRuleCount(rule="Anomalies détectées", count=occ_with_ko.ko_unjudged)]

        anomalies = ControllerAnomalies(
            occurrence_id=occ_with_ko.occurrence_id,
            run_id=occ_with_ko.last_run.run_id,
            control_id=occ_with_ko.control_id,
            by_rule=by_rule,
        )

    return ControllerDashboardResponse(
        period=period,
        kpis=kpis,
        today=today_rows,
        all=closing_occs,
        this_week=this_week_occs,
        anomalies=anomalies,
    )


@router.get("/manager", response_model=ManagerDashboardResponse, status_code=status.HTTP_200_OK)
def get_manager_dashboard(
    ctx: Context,
    period: str = Query(description="Période sélectionnée (YYYY-MM)", default="2026-09"),
    user: CurrentUser = Depends(get_current_user),
) -> ManagerDashboardResponse:
    if user.role not in (Role.manager, Role.admin):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Le tableau de bord Manager est réservé aux managers et administrateurs.",
        )

    database.initialize_raw_db(ctx.db_path)
    occ_service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)

    start_d, end_d = _get_selected_closing_dates(period)
    start_str, end_str = start_d.isoformat(), end_d.isoformat()

    rows_db = database.fetch_all(
        ctx.db_path,
        "SELECT * FROM control_occurrences WHERE due_at >= ? AND due_at <= ? ORDER BY due_at ASC, id ASC",
        (start_str, end_str),
    )
    all_occs = [dict(r) for r in rows_db]

    closing_occs: list[OccRow] = []
    this_week_occs: list[OccRow] = []
    freq_map: dict[str, dict[str, int]] = {}

    for o in all_occs:
        sched = occ_service.get_schedule(o["control_id"])
        row_item = _row_from_occ(ctx, o)
        freq_val = row_item.frequency

        if sched and sched.get("frequency") == Frequency.weekly.value:
            this_week_occs.append(row_item)
        else:
            closing_occs.append(row_item)
            if freq_val not in freq_map:
                freq_map[freq_val] = {"planned": 0, "done": 0}
            freq_map[freq_val]["planned"] += 1
            if row_item.status in ("done", "validated"):
                freq_map[freq_val]["done"] += 1

    by_freq_list = [FrequencyBreakdown(frequency=f, planned=cnt["planned"], done=cnt["done"]) for f, cnt in freq_map.items()]

    total_planned = len(closing_occs)
    # done compte done + validated
    done_count = sum(1 for r in closing_occs if r.status in ("done", "validated"))
    in_progress_count = sum(1 for r in closing_occs if r.status == "in_progress")
    blocked_or_late_count = sum(1 for r in closing_occs if r.status in ("blocked", "late"))
    todo_count = sum(1 for r in closing_occs if r.status in ("open", "planned", "to_run"))
    ko_to_judge_total = sum(r.ko_unjudged for r in closing_occs)
    progress_pct = int(round(done_count / total_planned * 100)) if total_planned > 0 else 0

    # to_validate = done avec validation requise (requires_validation = 1)
    to_validate_count = 0
    for r in closing_occs:
        if r.status == "done":
            sc = occ_service.get_schedule(r.control_id)
            if sc and sc.get("requires_validation"):
                to_validate_count += 1

    kpis = ManagerKpis(
        planned=total_planned,
        done=done_count,
        in_progress=in_progress_count,
        blocked_or_late=blocked_or_late_count,
        ko_to_judge=ko_to_judge_total,
        progress_pct=progress_pct,
        to_validate=to_validate_count,
    )

    progress = ManagerProgress(
        done=done_count,
        in_progress=in_progress_count,
        blocked=blocked_or_late_count,
        todo=todo_count,
    )

    # Jalons de clôture
    milestone_rows = database.fetch_all(
        ctx.db_path,
        "SELECT id, period, label, due_date, status, sort_order FROM closing_milestones WHERE period = ? ORDER BY sort_order ASC, due_date ASC",
        (period,),
    )
    milestones = [MilestoneItem(**dict(m)) for m in milestone_rows]

    # Alertes
    alerts: list[ManagerAlert] = []
    for r in closing_occs:
        if r.status == "late":
            alerts.append(
                ManagerAlert(
                    kind="late",
                    control_id=r.control_id,
                    owner=r.owner,
                    message=f"Échéance dépassée pour le contrôle {r.name}",
                    action="rerun" if r.last_run else "open",
                )
            )
        elif r.status == "blocked":
            alerts.append(
                ManagerAlert(
                    kind="blocked",
                    control_id=r.control_id,
                    owner=r.owner,
                    message=f"Dernière exécution en échec sur le contrôle {r.name}",
                    action="rerun",
                )
            )
        elif r.ko_unjudged > 0:
            alerts.append(
                ManagerAlert(
                    kind="ko_unjudged",
                    control_id=r.control_id,
                    owner=r.owner,
                    message=f"{r.ko_unjudged} KO à juger sur le contrôle {r.name}",
                    action="judge",
                )
            )

    # Équipe
    team_map: dict[str, TeamMemberProgress] = {}
    for r in closing_occs:
        owner_key = r.owner.sub or r.owner.name
        if owner_key not in team_map:
            team_map[owner_key] = TeamMemberProgress(
                owner=r.owner,
                assigned=0,
                done=0,
                ko_to_judge=0,
                late=0,
            )
        entry = team_map[owner_key]
        entry.assigned += 1
        if r.status in ("done", "validated"):
            entry.done += 1
        entry.ko_to_judge += r.ko_unjudged
        if r.status == "late":
            entry.late += 1

    return ManagerDashboardResponse(
        period=period,
        kpis=kpis,
        progress=progress,
        by_frequency=by_freq_list,
        milestones=milestones,
        alerts=alerts,
        team=list(team_map.values()),
        rows=closing_occs,
        this_week=this_week_occs,
    )
