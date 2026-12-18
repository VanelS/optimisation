"""The control description is edited from the main tab: each change is a new version, never a rewrite."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import controls
from app.api.schemas import UpdateDescriptionRequest
from app.core import control_store
from app.core.migrations.runner import run_migrations
from app.services.auth.security import CurrentUser, Role

CONTROLLER = CurrentUser(sub="u2", name="Controller", email="controller@hermes.local", role=Role.controller)


def _definition() -> dict:
    return {
        "control_id": "od_data_generation",
        "label": "Génération et enrichissement des entrées manuelles OD",
        "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
        "data_transformation": {"engine": "python", "transform_ref": "od_data_generation.build"},
        "process_control": {},
        "planning": {"end_date": "2026-12-31", "steps": []},
    }


@pytest.fixture
def ctx(tmp_path: Path):
    control_store.save_version(tmp_path / "controls", "od_data_generation", _definition())
    run_migrations(tmp_path / "hermes.db")
    return SimpleNamespace(controls_root=tmp_path / "controls", db_path=tmp_path / "hermes.db")


def test_a_description_creates_a_new_champion_and_keeps_the_rest(ctx):
    text = "  Génère et enrichit les écritures manuelles OD.\nUne ligne par écriture.  "
    created = controls.update_description("od_data_generation", UpdateDescriptionRequest(description=text), ctx, CONTROLLER)
    assert (created.version, created.is_champion) == ("v002", True)
    champion = control_store.read_raw(ctx.controls_root, "od_data_generation@v002")
    assert champion["description"] == "Génère et enrichit les écritures manuelles OD.\nUne ligne par écriture."
    assert champion["planning"] == _definition()["planning"]
    # v001 is untouched: a run launched on it stays explainable.
    assert "description" not in control_store.read_raw(ctx.controls_root, "od_data_generation@v001")
    with sqlite3.connect(ctx.db_path) as conn:
        actions = [row[0] for row in conn.execute("SELECT action_type FROM history_events WHERE control_id = ?", ("od_data_generation",))]
    assert actions == ["description_updated"]


def test_an_empty_description_clears_it(ctx):
    controls.update_description("od_data_generation", UpdateDescriptionRequest(description="Texte"), ctx, CONTROLLER)
    controls.update_description("od_data_generation", UpdateDescriptionRequest(description="   "), ctx, CONTROLLER)
    assert control_store.read_raw(ctx.controls_root, "od_data_generation@v003")["description"] == ""


def test_an_unknown_control_is_a_404(ctx):
    with pytest.raises(HTTPException) as missing:
        controls.update_description("unknown_control", UpdateDescriptionRequest(description="x"), ctx, CONTROLLER)
    assert missing.value.status_code == 404


def test_a_description_has_a_length_limit():
    with pytest.raises(ValidationError):
        UpdateDescriptionRequest(description="x" * 4001)


def test_the_control_summary_carries_the_description_owner_and_creation_date(ctx):
    assert controls.get_control("od_data_generation", ctx).description is None
    controls.update_description("od_data_generation", UpdateDescriptionRequest(description="Texte métier"), ctx, CONTROLLER)
    doc = control_store.read_raw(ctx.controls_root, "od_data_generation@v002")
    doc |= {"owner": "ccc-team@hermes.local", "created_at": "2026-05-14T09:00:00"}
    control_store.save_version(ctx.controls_root, "od_data_generation", doc)
    summary = controls.get_control("od_data_generation", ctx)
    assert (summary.description, summary.owner, summary.created_at) == ("Texte métier", "ccc-team@hermes.local", "2026-05-14T09:00:00")
