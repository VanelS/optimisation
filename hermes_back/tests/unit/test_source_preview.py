"""Multi-file import: preview the first lines of an uploaded source and choose how a CSV is read."""

from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from app.api import controls
from app.api.schemas import PreviewSourceRequest, SourceReadOptions
from app.core import control_store
from app.core.migrations.runner import run_migrations
from app.services import source_preview


def _definition() -> dict:
    return {
        "control_id": "od_data_generation",
        "label": "OD",
        "data_ingestion": {
            "sources": {
                "entries_od": {"mode": "csv"},
                "accounts": {"mode": "xlsx", "sheet": "Accounts", "cell_range": "A1:C10"},
            }
        },
        "data_transformation": {"engine": "python", "transform_ref": "od_data_generation.build"},
        "process_control": {},
    }


@pytest.fixture
def ctx(tmp_path: Path):
    control_store.save_version(tmp_path / "controls", "od_data_generation", _definition())
    run_migrations(tmp_path / "hermes.db")
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "entries.csv").write_text("Key;Entity;Amount\nK1;NX000;12,5\nK2;PA868;-3\n", encoding="utf-8-sig")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Accounts"
    sheet.append(["Account", "Label"])
    for i in range(30):
        sheet.append([6061000 + i, f"Compte {i}"])
    workbook.save(inputs / "accounts.xlsx")
    return SimpleNamespace(controls_root=tmp_path / "controls", db_path=tmp_path / "hermes.db", inputs_root=inputs)


def test_the_separator_is_detected_from_the_first_lines():
    assert source_preview.detect_separator("a;b;c\n1;2;3\n4;5;6\n") == ";"
    assert source_preview.detect_separator("a,b\n1,2\n") == ","
    assert source_preview.detect_separator("a\tb\n1\t2\n") == "\t"
    assert source_preview.detect_separator("single column\nvalue\n") is None


def test_a_csv_preview_uses_the_detected_separator_unless_one_is_chosen(ctx):
    request = PreviewSourceRequest(source_name="entries_od", filename="entries.csv")
    preview = controls.preview_source("od_data_generation", request, ctx)
    assert (preview.columns, preview.rows[0], preview.detected_separator, preview.separator) == (
        ["Key", "Entity", "Amount"],
        ["K1", "NX000", "12,5"],
        ";",
        ";",
    )
    forced = controls.preview_source("od_data_generation", request.model_copy(update={"separator": ","}), ctx)
    assert forced.columns == ["Key;Entity;Amount"]  # wrong separator: one column, the user sees it at once
    assert forced.rows[0] == ["K1;NX000;12", "5"]


def test_an_excel_preview_reads_the_declared_sheet_and_stops_early(ctx):
    preview = controls.preview_source("od_data_generation", PreviewSourceRequest(source_name="accounts", filename="accounts.xlsx"), ctx)
    assert (preview.mode, preview.sheet, preview.columns) == ("xlsx", "Accounts", ["Account", "Label"])
    assert len(preview.rows) == source_preview.PREVIEW_ROWS and preview.truncated is True
    assert preview.rows[0] == ["6061000", "Compte 0"]


def test_a_preview_refuses_an_unknown_source_or_a_file_outside_the_inputs(ctx):
    for request in (
        PreviewSourceRequest(source_name="nope", filename="entries.csv"),
        PreviewSourceRequest(source_name="entries_od", filename="../hermes.db"),
        PreviewSourceRequest(source_name="entries_od", filename="missing.csv"),
    ):
        with pytest.raises(HTTPException) as refused:
            controls.preview_source("od_data_generation", request, ctx)
        assert refused.value.status_code in (404, 422)


def test_read_options_change_only_the_named_sources(ctx):
    params = control_store.read_control(ctx.controls_root, "od_data_generation").params
    updated = controls._with_read_options(params, {"entries_od": SourceReadOptions(separator=";", encoding="cp1252")})
    assert (updated.data_ingestion.sources["entries_od"].separator, updated.data_ingestion.sources["entries_od"].encoding) == (
        ";",
        "cp1252",
    )
    assert params.data_ingestion.sources["entries_od"].separator == ","  # the stored version is untouched
    assert updated.version == params.version
    with pytest.raises(HTTPException) as refused:
        controls._with_read_options(params, {"unknown": SourceReadOptions(separator=";")})
    assert refused.value.status_code == 422


def test_a_launch_reads_with_the_chosen_separator_and_keeps_a_trace(ctx, monkeypatch):
    import json
    import sqlite3

    from app.api.schemas import ExecutionRequest
    from app.services import occurrence_service

    class NoOccurrence:
        def __init__(self, *args, **kwargs):
            pass

        def resolve_or_create_occurrence_for_run(self, *args, **kwargs):
            return None

    seen: dict = {}

    def submit(reference, sources, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(run_id="R1", control_id="od_data_generation", control_version="v001", status="queued", warnings=[])

    monkeypatch.setattr(occurrence_service, "OccurrenceService", NoOccurrence)
    ctx.runner = SimpleNamespace(submit=submit)
    ctx.untracked_dir = ctx.db_path.parent
    payload = ExecutionRequest(
        sources={"entries_od": "entries.csv", "accounts": "accounts.xlsx"},
        source_options={"entries_od": SourceReadOptions(separator=";")},
    )
    controls.start_execution(control_id="od_data_generation", payload=payload, ctx=ctx, user={"full_name": "Camille Durand", "sub": "u1"})
    assert seen["prepared_params"].data_ingestion.sources["entries_od"].separator == ";"
    with sqlite3.connect(ctx.db_path) as conn:
        events = conn.execute("SELECT action_type, run_id, metadata_json FROM history_events").fetchall()
    assert [(e[0], e[1]) for e in events] == [("source_read_options", "R1")]
    assert json.loads(events[0][2]) == {"source_options": {"entries_od": {"separator": ";"}}}
