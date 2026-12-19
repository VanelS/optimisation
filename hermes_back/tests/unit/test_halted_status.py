"""Statut d'exécution `halted` : un run fusionné arrêté à l'enrichissement, qui peut être repris.

Ni réussite, ni échec, ni en cours. Terminal pour la relance, la suppression et le balayage du démarrage ; le
planning et le tableau de bord le montrent « en cours », puisqu'il attend une décision.
"""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fused_run_support import CATEGORIZATION, categorization_definition, save_controls

from app.core import database, repository
from app.core.migrations.runner import run_migrations
from app.core.planning_progress import CampaignFacts, ExecutionFact, compute_auto_status
from app.dashboard.status import compute_status
from app.services.occurrence_service import OccurrenceService

RUN = "01HALTED"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "hermes.db"
    run_migrations(path)
    repository.create_execution(path, run_id=RUN, control_id=CATEGORIZATION, control_version="v001", sources={})
    repository.mark_running(path, RUN)
    return path


def _run(db: Path) -> dict:
    return repository.get_execution(db, RUN) or {}


def _steps(db: Path) -> dict[str, str]:
    return {step["step_key"]: step["status"] for step in repository.list_steps(db, RUN)}


def test_a_running_run_can_be_halted(db: Path):
    repository.mark_halted(db, RUN, duration_s=12.5, node_durations={"enrichment": 12.5})

    run = _run(db)
    assert run["status"] == repository.STATUS_HALTED == "halted"
    assert run["status"] in repository.TERMINAL_STATUSES
    assert run["ended_at"] and run["duration_s"] == 12.5 and run["current_node"] is None
    assert run["node_durations"] == {"enrichment": 12.5}


def test_halting_closes_running_steps_and_keeps_the_pending_ones(db: Path):
    for ordinal, (key, status) in enumerate((("enrichment/action", "running"), ("categorization/data_ingestion", "pending"))):
        database.execute(
            db,
            "INSERT INTO execution_steps (run_id, step_key, ordinal, label, status) VALUES (?, ?, ?, ?, ?)",
            (RUN, key, ordinal, key, status),
        )

    repository.mark_halted(db, RUN, duration_s=1.0)

    assert _steps(db) == {"enrichment/action": "done", "categorization/data_ingestion": "pending"}


def test_only_a_running_run_is_halted(db: Path):
    repository.mark_failed(db, RUN, error="boom")

    repository.mark_halted(db, RUN, duration_s=1.0)

    assert _run(db)["status"] == "failed"


def test_run_metrics_are_merged(db: Path):
    repository.set_run_metrics(db, RUN, {"fusion": {"phase": "enrichment"}})
    repository.set_run_metrics(db, RUN, {"enrichment": {"n_rows": 3}, "fusion": {"enrichment_version": "v002"}})

    assert _run(db)["transform_metrics"] == {"fusion": {"phase": "enrichment", "enrichment_version": "v002"}, "enrichment": {"n_rows": 3}}


def test_reserve_continue_succeeds_once(db: Path):
    repository.mark_halted(db, RUN, duration_s=1.0)

    reserved = repository.reserve_continue(db, RUN)

    assert reserved is not None and reserved["run_id"] == RUN
    assert _run(db)["status"] == "queued" and _run(db)["ended_at"] is None
    assert repository.reserve_continue(db, RUN) is None


def test_reserve_continue_refuses_a_run_that_is_not_halted(db: Path):
    assert repository.reserve_continue(db, RUN) is None
    assert repository.reserve_continue(db, "INCONNU") is None
    assert _run(db)["status"] == "running"


def test_the_startup_sweep_leaves_a_halted_run(db: Path):
    repository.mark_halted(db, RUN, duration_s=1.0)

    assert repository.sweep_interrupted(db) == 0
    assert _run(db)["status"] == "halted"


def test_a_halted_run_can_be_deleted(db: Path):
    repository.mark_halted(db, RUN, duration_s=1.0)

    assert repository.delete_execution(db, RUN)["run_id"] == RUN
    assert repository.get_execution(db, RUN) is None


def test_a_halted_run_can_be_rerun_from(db: Path):
    repository.mark_halted(db, RUN, duration_s=1.0)

    reserved = repository.create_execution(
        db,
        run_id="01RERUN",
        control_id=CATEGORIZATION,
        control_version="v001",
        sources={},
        parent_run_id=RUN,
        rerun_key="k1",
        rerun_owner="sub:u1",
        rerun_request_fingerprint="f1",
        rerun_fingerprint="f2",
    )

    assert reserved == "01RERUN"


def test_a_halted_run_is_in_progress_for_the_dashboard():
    now = datetime(2026, 12, 19, tzinfo=UTC)

    assert compute_status(latest_run={"status": "halted"}, now=now) == "in_progress"


def test_a_halted_run_is_in_progress_for_the_planning():
    facts = CampaignFacts(latest_execution=ExecutionFact(run_id=RUN, status="halted"))

    assert compute_auto_status("data_collection", facts)[0] == "done"
    assert compute_auto_status("execution", facts) == ("in_progress", f"Exécution arrêtée à l'enrichissement ({RUN})")
    assert compute_auto_status("anomaly_review", facts)[0] == "pending"


def test_a_halted_run_puts_its_occurrence_in_progress(db: Path, tmp_path: Path):
    """Une occurrence recalculée à partir d'un run arrêté est « en cours » : il attend une reprise ou une relance."""
    controls = tmp_path / "controls"
    save_controls(controls, categorization=categorization_definition(enrichment=False))
    occurrences = OccurrenceService(db, controls)
    period = date.today().strftime("%Y-%m")
    occurrence = occurrences.resolve_or_create_occurrence_for_run(CATEGORIZATION, period_key=period)
    assert occurrence is not None and occurrence["status"] != "in_progress"
    repository.create_execution(
        db, run_id="01SECOND", control_id=CATEGORIZATION, control_version="v001", sources={}, control_date=f"{period}-15"
    )
    repository.mark_running(db, "01SECOND")
    repository.mark_halted(db, "01SECOND", duration_s=1.0)

    assert (occurrences.refresh(occurrence["id"]) or {})["status"] == "in_progress"
