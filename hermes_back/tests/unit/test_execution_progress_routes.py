"""Execution detail progress fields, /steps, the anomaly dossier route and the nested evaluation router."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException

from app.api import executions
from app.api.schemas import SendSummary
from app.domain.audit_queries import AuditQueryTimeoutError
from app.services import row_audit_detail

STEP = {
    "step_key": "data_transformation",
    "parent_key": None,
    "ordinal": 1,
    "label": "Transformation",
    "status": "running",
    "done": 10,
    "total": 100,
    "unit": "lignes",
    "started_at": "2026-01-01T00:00:00+00:00",
    "updated_at": "2026-01-01T00:00:01+00:00",
    "ended_at": None,
    "message": None,
}
# A full `sends` row, as repository.list_sends returns it.
SEND = {
    "send_id": "s1",
    "run_id": "run-1",
    "control_id": "ctl",
    "target": "equipe",
    "simulated": True,
    "payload_sha256": "0" * 64,
    "status": "sent",
    "sent_at": "2026-01-01T00:00:02+00:00",
}


@pytest.fixture
def run(monkeypatch):
    found = {
        "run_id": "run-1",
        "control_id": "ctl",
        "status": "running",
        "transform_metrics": {"audit_publication": {"execution_id": "run-1", "audit_statut": "complet"}},
    }
    monkeypatch.setattr(executions.repository, "get_execution", lambda db, run_id: dict(found))
    monkeypatch.setattr(executions.repository, "list_sends", lambda db, run_id: [dict(SEND)])
    monkeypatch.setattr(executions.repository, "list_steps", lambda db, run_id: [dict(STEP)])
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *a, **k: None)
    return SimpleNamespace(db_path=Path("unused.db"), controls_root=Path("."))


def test_detail_reads_progress_and_audit_availability(run):
    detail = executions.get_execution("run-1", run, scope=None)

    assert [step["step_key"] for step in detail["steps"]] == ["data_transformation"]
    # The last heartbeat is months old: the run is reported stalled, never silently "running".
    assert detail["last_heartbeat_at"] == STEP["updated_at"]
    assert detail["is_stalled"] is True
    assert detail["audit_available"] is True


def test_detail_sends_match_the_response_model(run):
    # SendSummary forbids extra fields: a raw row made the polling route answer 500.
    (send,) = executions.get_execution("run-1", run, scope=None)["sends"]

    assert SendSummary.model_validate(send).model_dump() == {
        "send_id": "s1",
        "status": "sent",
        "sent_at": SEND["sent_at"],
        "recipient": "equipe",
    }


def test_steps_route(run):
    assert executions.get_execution_steps("run-1", run, scope=None) == [STEP]


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (row_audit_detail.OccurrenceNotFoundError("absent"), 404, "occurrence_not_found"),
        (row_audit_detail.OccurrenceAmbiguousError("ambiguous"), 409, "occurrence_ambiguous"),
        (AuditQueryTimeoutError("slow"), 504, "audit_query_timeout"),
    ],
)
def test_audit_detail_errors(run, monkeypatch, tmp_path, error, status, code):
    monkeypatch.setattr(executions, "_run_context", lambda ctx, run_id, scope: ({"run_id": run_id}, tmp_path))
    monkeypatch.setattr(executions, "_processed_parquet", lambda root: root / "x_processed_1.parquet")

    def build(*args, **kwargs):
        raise error

    monkeypatch.setattr(executions.row_audit_detail, "build_row_audit_detail", build)
    with pytest.raises(HTTPException) as raised:
        executions.row_audit_detail_route("run-1", "key", run, scope=None)
    assert (raised.value.status_code, raised.value.detail["code"]) == (status, code)


def test_audit_detail_passes_pagination(run, monkeypatch, tmp_path):
    monkeypatch.setattr(executions, "_run_context", lambda ctx, run_id, scope: ({"run_id": run_id}, tmp_path))
    monkeypatch.setattr(executions, "_processed_parquet", lambda root: root / "x_processed_1.parquet")
    calls = []
    monkeypatch.setattr(
        executions.row_audit_detail, "build_row_audit_detail", lambda *args, **kwargs: calls.append((args, kwargs)) or {"run_id": "run-1"}
    )

    body = executions.row_audit_detail_route(
        "run-1", "key", run, rule_name="R1", limit=10, evaluations_offset=20, links_offset=5, scope=None
    )

    assert body == {"run_id": "run-1"}
    ((args, kwargs),) = calls
    assert args[2:] == (tmp_path / "x_processed_1.parquet", "key", "R1")
    assert kwargs == {"limit": 10, "evaluations_offset": 20, "links_offset": 5}


def test_categorization_evaluations_nested_under_executions():
    app = FastAPI()
    app.include_router(executions.router)
    assert "/api/executions/{run_id}/categorization-evaluations/summary" in app.openapi()["paths"]
