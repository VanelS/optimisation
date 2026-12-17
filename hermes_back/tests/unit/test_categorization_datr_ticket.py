"""CC&C and DATR each keep their own KURE ticket link: a DATR save never overwrites the CC&C one."""

import sqlite3
from pathlib import Path

from app.core.migrations import runner
from app.domain.categorization_evaluations import EXTENDED_FIELDS, merge_ccc, merge_datr

NOW = "2026-12-17T17:56:00"


def test_the_datr_ticket_goes_in_its_own_field():
    proposed = merge_ccc(
        None,
        {"business_macro": "Provisions", "business_submacro": "Litigation provision", "ticket_link": "KURE-1"},
        "Accruals",
        "Accrued expenses",
    )
    saved = merge_datr(
        proposed,
        {"macro": "Accruals", "submacro": "Accrued expenses", "ticket_link": " KURE-2 "},
        "Accruals",
        "Accrued expenses",
        author="u2",
        now=NOW,
    )
    assert saved["ticket_link"] == "KURE-1"
    assert saved["datr_ticket_link"] == "KURE-2"


def test_a_datr_save_without_ticket_keeps_both_links():
    current = {"status": "to_follow", "ticket_link": "KURE-1", "datr_ticket_link": "KURE-2"}
    saved = merge_datr(current, {"reason": "checked"}, "Accruals", "Accrued expenses", author="u2", now=NOW)
    assert (saved["ticket_link"], saved["datr_ticket_link"]) == ("KURE-1", "KURE-2")


def test_a_ccc_save_leaves_the_datr_ticket_alone():
    current = {"status": "new", "datr_ticket_link": "KURE-2"}
    saved = merge_ccc(
        current,
        {"business_macro": "Accruals", "business_submacro": "Accrued expenses", "ticket_link": "KURE-1"},
        "Accruals",
        "Accrued expenses",
    )
    assert (saved["ticket_link"], saved["datr_ticket_link"]) == ("KURE-1", "KURE-2")


def test_an_existing_database_gains_the_datr_ticket_column(tmp_path: Path, monkeypatch):
    db = tmp_path / "hermes.db"
    latest = list(runner.MIGRATIONS)
    added = [m for m in latest if "datr_ticket_link" in m[2]]
    assert len(added) == 1, "one migration adds the DATR ticket column"
    monkeypatch.setattr(runner, "MIGRATIONS", [m for m in latest if m[0] < added[0][0]])
    runner.run_migrations(db)
    monkeypatch.setattr(runner, "MIGRATIONS", latest)
    runner.run_migrations(db)
    runner.run_migrations(db)  # idempotent
    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(categorization_evaluations)")}
    assert {"ticket_link", "datr_ticket_link"} <= columns
    assert "datr_ticket_link" in EXTENDED_FIELDS
