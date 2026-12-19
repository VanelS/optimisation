"""Calcul de statut d'un contrôle (fonction pure)."""

from datetime import UTC, datetime
from typing import Any, Literal

ControlStatus = Literal["late", "done", "blocked", "in_progress", "to_judge", "to_run"]


def compute_status(
    *,
    latest_run: dict[str, Any] | None,
    planning_step_status: str | None = None,
    due_at: str | datetime | None = None,
    unjudged_ko: int = 0,
    now: datetime | None = None,
) -> ControlStatus:
    """Calcule le statut synthétique d'un contrôle pour une période selon les règles du kit L3.

    Priorité de haut en bas :
    1. late        : due_at < maintenant et pas done
    2. done        : étape Planning done, ou dernier run succeeded et 0 KO non jugé
    3. blocked     : dernier run failed
    4. in_progress : run en cours (queued/running), run arrêté à l'enrichissement (halted, il attend une
                     décision) ou étape Planning in_progress
    5. to_judge    : dernier run succeeded et KO non jugés > 0
    6. to_run      : aucun run sur la période
    """
    if now is None:
        now = datetime.now(UTC)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=UTC)

    # Convertir due_at en datetime timezone-aware si présent
    due_dt: datetime | None = None
    if isinstance(due_at, str) and due_at.strip():
        try:
            # Gérer format ISO
            clean = due_at.strip().replace("Z", "+00:00")
            due_dt = datetime.fromisoformat(clean)
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=UTC)
        except Exception:
            due_dt = None
    elif isinstance(due_at, datetime):
        due_dt = due_at if due_at.tzinfo is not None else due_at.replace(tzinfo=UTC)

    run_status = latest_run.get("status") if latest_run else None

    # Condition 2 : done
    is_done = False
    if planning_step_status == "done" or run_status == "succeeded" and unjudged_ko == 0:
        is_done = True

    # Condition 1 : late (due_at < maintenant et pas done)
    if due_dt is not None and due_dt < now and not is_done:
        return "late"

    if is_done:
        return "done"

    # Condition 3 : blocked (dernier run failed)
    if run_status == "failed":
        return "blocked"

    # Condition 4 : in_progress (run en cours ou planning in_progress)
    if run_status in ("queued", "running", "halted") or planning_step_status == "in_progress":
        return "in_progress"

    # Condition 5 : to_judge (dernier run succeeded et KO non jugés > 0)
    if run_status == "succeeded" and unjudged_ko > 0:
        return "to_judge"

    # Condition 6 : to_run (aucun run sur la période)
    return "to_run"

