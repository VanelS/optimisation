"""A decision on an anomaly says why: incorrect data, obsolete rule or authorised exception (NXHMD75-3137)."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api import dispositions
from app.api.schemas import DispositionRequest
from app.core import repository
from app.core.migrations import runner
from app.services.auth.security import CurrentUser, Role
from app.services.history_store import list_events

USER = CurrentUser(sub="u1", name="Camille Durand", email="camille.durand@hermes.local", role=Role.controller)


def _new(disposition_id: str, key: str, category: str | None) -> repository.NewDisposition:
    return repository.NewDisposition(
        disposition_id=disposition_id,
        control_id="section_setting",
        identity_key=key,
        rule_name="service",
        judgment="accepted",
        reason="Section en cours de transfert",
        author="Camille Durand",
        control_version="v003",
        run_id="run-1",
        reason_category=category,
    )


def test_a_decision_keeps_its_category_and_an_uncategorised_one_stays_valid(tmp_path: Path):
    db = tmp_path / "hermes.db"
    created = repository.create_disposition(db, _new("d1", "2F1", "authorised_exception"))
    assert created["reason_category"] == "authorised_exception"
    repository.create_disposition(db, _new("d2", "2F2", None))

    by_key = {d["identity_key"]: d["reason_category"] for d in repository.list_dispositions(db, "section_setting")}
    assert by_key == {"2F1": "authorised_exception", "2F2": None}


def test_an_existing_database_gains_the_column_and_keeps_its_decisions(tmp_path: Path, monkeypatch):
    db = tmp_path / "hermes.db"
    latest = list(runner.MIGRATIONS)
    monkeypatch.setattr(runner, "MIGRATIONS", [m for m in latest if m[0] < 50])
    runner.run_migrations(db)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO dispositions (disposition_id, control_id, identity_key, rule_name, judgment, reason, author, "
            "created_at, control_version_at_disposition, run_id_at_disposition) "
            "VALUES ('old', 'section_setting', '2F1', 'service', 'rejected', 'Avant la migration', 'A', '2026-12-01', 'v002', 'run-0')"
        )

    monkeypatch.setattr(runner, "MIGRATIONS", latest)
    runner.run_migrations(db)
    runner.run_migrations(db)  # idempotent

    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT reason, reason_category FROM dispositions").fetchall() == [("Avant la migration", None)]


def test_only_the_three_business_categories_are_accepted():
    base = {"rule_name": "service", "judgment": "rejected", "reason": "x", "author": "A"}
    assert DispositionRequest(**base).reason_category is None
    assert DispositionRequest(**base, reason_category="obsolete_rule").reason_category == "obsolete_rule"
    with pytest.raises(ValidationError):
        DispositionRequest(**base, reason_category="autre")


def test_judging_a_row_records_the_category_on_the_decision_and_in_the_journal(tmp_path: Path, monkeypatch):
    from app.services import occurrence_service

    class NoPlanning:
        def __init__(self, *args):
            pass

        def compute_disposition_validity(self, control_id, period_key):
            return None, None

    execution = {"control_id": "section_setting", "control_version": "v003", "control_date": "2026-11-18"}
    monkeypatch.setattr(dispositions.repository, "get_execution", lambda path, run_id: execution)
    monkeypatch.setattr(dispositions, "ensure_in_scope", lambda *args: None)
    monkeypatch.setattr(occurrence_service, "OccurrenceService", NoPlanning)
    ctx = SimpleNamespace(db_path=tmp_path / "hermes.db", controls_root=tmp_path, untracked_dir=tmp_path)
    payload = DispositionRequest(
        rule_name="service",
        judgment="rejected",
        reason="Section mal paramétrée dans IMAGE",
        author="Camille Durand",
        reason_category="incorrect_data",
    )

    created = dispositions.judge_row("run-1", "2F1", payload, ctx, USER, scope=None)

    assert created.reason_category == "incorrect_data"
    events, _ = list_events(dispositions.get_connection(ctx.db_path), "section_setting", mentions="incorrect_data")
    assert [e["action_type"] for e in events] == ["disposition_created"]
