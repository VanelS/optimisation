"""Étapes d'un run fusionné : chaque phase écrit ses étapes sous son préfixe, les nœuds gardent leurs clés."""

from pathlib import Path

import pytest

from app.core import progress, repository
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.orchestrator import fused_run

RUN = "01STEPS"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "hermes.db"
    run_migrations(path)
    repository.create_execution(path, run_id=RUN, control_id="manual_entries_categorization", control_version="v001", sources={})
    return path


def _steps(db: Path) -> dict[str, dict]:
    return {step["step_key"]: step for step in repository.list_steps(db, RUN)}


def test_scoped_steps_are_children_of_their_phase(db: Path):
    reporter = progress.ProgressReporter(db, RUN)
    reporter.plan(fused_run.STEPS)

    reporter.scope("enrichment")
    reporter.start("process_control", total=3, unit="lignes")
    reporter.advance("process_control", 3)
    reporter.finish("process_control")

    step = _steps(db)["enrichment/process_control"]
    assert step["parent_key"] == "enrichment"
    assert (step["status"], step["done"], step["total"], step["label"]) == ("done", 3, 3, "Contrôles de cohérence")
    assert "process_control" not in _steps(db)


def test_sub_steps_keep_their_hierarchy(db: Path):
    reporter = progress.ProgressReporter(db, RUN)
    reporter.scope("categorization")

    reporter.start("data_transformation/pass1", label="Passe 1")
    reporter.fail("data_transformation/pass1", "Règle invalide")

    step = _steps(db)["categorization/data_transformation/pass1"]
    assert step["parent_key"] == "categorization/data_transformation"
    assert (step["status"], step["label"], step["message"]) == ("failed", "Passe 1", "Règle invalide")


def test_the_scope_can_be_changed_and_removed(db: Path):
    reporter = progress.ProgressReporter(db, RUN)

    reporter.scope("enrichment")
    reporter.start("action")
    reporter.scope("categorization")
    reporter.start("action")
    reporter.set_total("action", 7)
    reporter.scope(None)
    reporter.start("categorization")

    steps = _steps(db)
    assert set(steps) == {"enrichment/action", "categorization/action", "categorization"}
    assert steps["categorization/action"]["total"] == 7 and steps["enrichment/action"]["total"] is None


def test_without_scope_keys_are_unchanged(db: Path):
    reporter = progress.ProgressReporter(db, RUN)

    reporter.plan(tuple(progress.NODE_LABELS.items()))
    reporter.start("data_ingestion")
    reporter.finish("data_ingestion")

    steps = _steps(db)
    assert list(steps) == ["data_ingestion", "data_transformation", "process_control", "action"]
    assert steps["data_ingestion"]["parent_key"] is None and steps["data_ingestion"]["label"] == "Ingestion"


def test_the_null_reporter_accepts_a_scope():
    assert progress.NULL_REPORTER.scope("enrichment") is None


def test_the_fused_plan_declares_the_ten_steps_in_order(db: Path):
    assert [key for key, _label in fused_run.STEPS] == [
        "enrichment",
        "enrichment/data_ingestion",
        "enrichment/data_transformation",
        "enrichment/process_control",
        "enrichment/action",
        "categorization",
        "categorization/data_ingestion",
        "categorization/data_transformation",
        "categorization/process_control",
        "categorization/action",
    ]
    assert dict(fused_run.STEPS)["enrichment"] == "Enrichissement"
    assert dict(fused_run.STEPS)["categorization/action"] == "Restitution"

    progress.ProgressReporter(db, RUN).plan(fused_run.STEPS)

    steps = _steps(db)
    assert list(steps) == [key for key, _label in fused_run.STEPS]
    assert all(step["status"] == "pending" for step in steps.values())
    assert steps["categorization/data_ingestion"]["parent_key"] == "categorization" and steps["enrichment"]["parent_key"] is None
