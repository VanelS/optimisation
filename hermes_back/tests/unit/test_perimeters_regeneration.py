"""Classeur des périmètres de la catégorisation : un échec est enregistré, puis le classeur se régénère seul.

Le classeur des périmètres est le seul Excel de la catégorisation. S'il ne peut pas être écrit, le run reste
réussi (ses résultats sont dans le parquet jugé) mais l'échec et sa cause sont enregistrés dans ses métriques
(``perimeters_workbook``). ``POST /api/executions/{run_id}/perimeters`` reconstruit alors le classeur depuis le
parquet jugé, sans relancer les règles ni l'IA.
"""

import inspect
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app import config as app_config
from app.api import executions
from app.core import control_store, repository
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.graph import nodes
from app.main_pipeline_control.models.control_params import ControlParams

CONTROL = "manual_entries_categorization"
TIMESTAMP = "20261218_081500"
USER = {"sub": "jdupont", "email": "jean.dupont@example.com", "role": "controller"}
FAILED = {"status": "failed", "error": "OSError: disque plein"}


def _result() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Key": ["0|1", "1|1", "2|1"],
            "Entity": ["NX000", "PA868", "XX001"],
            "macro_category": ["Fees", "Missing", "Fees"],
            "submacro_category": ["Brokerage", "Missing", "Brokerage"],
            "PCI_Classification": ["PnL", "Bilan", "PnL"],
            "Account_Typology": ["STANDARD", "STANDARD", "STANDARD"],
            "Operator_Name": ["Opérateur", "Opérateur", "Opérateur"],
            "control_status": ["ok", "ko", "ok"],
        }
    )


def _definition() -> dict:
    return {
        "control_id": CONTROL,
        "label": CONTROL,
        "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
        "data_transformation": {
            "engine": "python",
            "transform_ref": "passthrough.copy",
            "params": {"location_apac_entities": ["PA868"]},
        },
        "process_control": {},
    }


def _raise(error: Exception):
    def broken(*args, **kwargs):
        raise error

    return broken


# --- pendant le run ------------------------------------------------------------------------------------------------


def test_a_failed_perimeter_workbook_is_recorded_and_the_run_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(app_config, "get_untracked_dir", lambda: tmp_path / "untracked")
    monkeypatch.setattr(nodes, "write_perimeter_outputs", _raise(OSError("disque plein")))
    processed = tmp_path / "processed.parquet"
    _result().to_parquet(processed)
    state = {
        "run_id": "01RUNCAT",
        "control_id": CONTROL,
        "run_timestamp": TIMESTAMP,
        "processed_path": str(processed),
        "status_counts": {"ok": 2, "ko": 1},
        "transform_metrics": {"n_rows": 3},
    }

    output = nodes.node_action(state, {"configurable": {"params": ControlParams.model_validate(_definition())}})

    assert "excel_path" not in output
    assert output["transform_metrics"] == {"n_rows": 3, "perimeters_workbook": FAILED}


# --- régénération --------------------------------------------------------------------------------------------------


def _succeeded(db: Path, run_id: str, control_id: str, metrics: dict | None) -> None:
    repository.create_execution(db, run_id=run_id, control_id=control_id, control_version="v001", sources={})
    repository.mark_succeeded(db, run_id, state={"status_counts": {"ok": 3}, "transform_metrics": metrics}, duration_s=1.0)


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    root = tmp_path / "controls"
    control_store.save_version(root, CONTROL, _definition())
    db = tmp_path / "hermes.db"
    run_migrations(db)
    _succeeded(db, "01RUN", CONTROL, {"n_rows": 3, "perimeters_workbook": FAILED})
    untracked = tmp_path / "untracked"
    run_dir = untracked / "runs" / CONTROL / "01RUN"
    run_dir.mkdir(parents=True)
    _result().to_parquet(run_dir / f"{CONTROL}_processed_{TIMESTAMP}.parquet")
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *args, **kwargs: None)
    return SimpleNamespace(db_path=db, controls_root=root, untracked_dir=untracked, run_dir=run_dir)


def test_the_route_runs_off_the_event_loop():
    # Route synchrone : FastAPI l'exécute dans son pool de threads, jamais sur la boucle d'événements.
    assert not inspect.iscoroutinefunction(executions.regenerate_perimeters)


def test_the_perimeter_workbook_is_rebuilt_from_the_judged_rows(run: SimpleNamespace):
    answer = executions.regenerate_perimeters("01RUN", run, USER, scope=None)

    workbook = run.run_dir / f"{CONTROL}_perimeters_{TIMESTAMP}.xlsx"
    assert answer.file == workbook.name and workbook.is_file()
    rows = list(load_workbook(workbook, read_only=True)["Global"].iter_rows(values_only=True))
    assert [row[rows[0].index("Key")] for row in rows[1:]] == ["0|1", "1|1", "2|1"]
    found = repository.get_execution(run.db_path, "01RUN")
    assert found is not None and found["excel_available"] is True
    metrics = found["transform_metrics"]
    assert metrics["n_rows"] == 3
    assert metrics["perimeters_workbook"]["status"] == "regenerated"
    assert "error" not in metrics["perimeters_workbook"]
    assert metrics["perimeters_workbook"]["file"] == workbook.name
    with sqlite3.connect(run.db_path) as conn:
        events = conn.execute(
            "SELECT result, author_id FROM history_events WHERE run_id = '01RUN' AND action_type = 'perimeters_regenerated'"
        ).fetchall()
    assert events == [("succeeded", "jdupont")]


def test_a_second_regeneration_is_refused_once_the_workbook_exists(run: SimpleNamespace):
    executions.regenerate_perimeters("01RUN", run, USER, scope=None)

    with pytest.raises(HTTPException) as caught:
        executions.regenerate_perimeters("01RUN", run, USER, scope=None)

    assert caught.value.status_code == 409
    assert len(list(run.run_dir.glob("*_perimeters_*.xlsx"))) == 1


def test_a_failed_regeneration_keeps_the_failure_with_its_new_cause(run: SimpleNamespace, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(executions, "write_perimeter_outputs", _raise(ValueError("colonne Entity absente")))

    with pytest.raises(HTTPException) as caught:
        executions.regenerate_perimeters("01RUN", run, USER, scope=None)

    assert caught.value.status_code == 500
    assert caught.value.detail == "ValueError: colonne Entity absente"
    found = repository.get_execution(run.db_path, "01RUN")
    assert found is not None and found["excel_available"] is False
    assert found["transform_metrics"]["perimeters_workbook"] == {"status": "failed", "error": "ValueError: colonne Entity absente"}
    assert not list(run.run_dir.glob("*_perimeters_*.xlsx"))


def test_only_a_succeeded_categorization_run_has_a_perimeter_workbook(run: SimpleNamespace):
    _succeeded(run.db_path, "01OD", "od_data_generation", None)
    repository.create_execution(run.db_path, run_id="01FAILED", control_id=CONTROL, control_version="v001", sources={})
    repository.mark_failed(run.db_path, "01FAILED", error="boom")

    for run_id in ("01OD", "01FAILED"):
        with pytest.raises(HTTPException) as caught:
            executions.regenerate_perimeters(run_id, run, USER, scope=None)
        assert caught.value.status_code == 409
