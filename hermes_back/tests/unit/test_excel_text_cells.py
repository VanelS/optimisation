"""A text that starts with "=" stays a text in the workbooks Hermes writes.

A value coming from a source file or typed by a user ("=> see ticket", "=cmd|...") used to be written as a formula:
run when the workbook is opened, or reported as a corrupted file by the spreadsheet.
"""

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pandas as pd
import pytest
from openpyxl import load_workbook
from test_section_setting_families import _processed

from app.api import executions
from app.core.migrations.runner import run_migrations
from app.core.scope import Scope
from app.main_pipeline_control.step4_action.postprocess import excel_report
from app.main_pipeline_control.step4_action.postprocess.excel_text_cells import keep_texts_as_texts
from app.main_pipeline_control.step4_action.postprocess.section_setting_excel import write_section_setting_excel
from app.services.auth.security import CurrentUser, Role

PAYLOAD = "=cmd|' /C calc'!A0"
ARROW = "=> see ticket 42"


def _cell(sheet, value):
    """The first cell holding ``value``; fails when no cell holds it as such."""
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value == value:
                return cell
    raise AssertionError(f"{value!r} not found in sheet {sheet.title!r}")


def _formulas(workbook) -> list[str]:
    return [f"{sheet.title}!{cell.coordinate}" for sheet in workbook for row in sheet.iter_rows() for cell in row if cell.data_type == "f"]


# --- the helper, on what pandas and openpyxl write -------------------------------------------------------------------


def _written(frame: pd.DataFrame, *, keep: bool):
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="Data", index=False)
        if keep:
            keep_texts_as_texts(writer.sheets["Data"], frame)
    buffer.seek(0)
    return load_workbook(buffer)["Data"]


def test_pandas_and_openpyxl_write_a_text_starting_with_an_equals_sign_as_a_formula():
    """The behaviour the helper corrects: without it, the cell is a formula."""
    sheet = _written(pd.DataFrame({"Label": [PAYLOAD]}), keep=False)

    assert sheet["A2"].data_type == "f"


def test_the_helper_puts_the_texts_back_as_texts_and_leaves_the_other_cells_alone():
    frame = pd.DataFrame(
        {
            "Label": [PAYLOAD, "plain", ARROW, None],
            "Amount": [1.5, 2.0, 3.25, 4.0],
            "Count": [1, 2, 3, 4],
            "Flag": [True, False, True, False],
            "Mixed": ["=1+1", 7, "=", ""],
        }
    )

    sheet = _written(frame, keep=True)

    assert [(sheet[ref].value, sheet[ref].data_type) for ref in ("A2", "A3", "A4")] == [(PAYLOAD, "s"), ("plain", "s"), (ARROW, "s")]
    assert (sheet["E2"].value, sheet["E2"].data_type) == ("=1+1", "s")
    assert (sheet["E4"].value, sheet["E4"].data_type) == ("=", "s")
    assert [sheet[ref].value for ref in ("B2", "C3", "E3")] == [1.5, 2, 7]
    assert sheet["D2"].value is True
    assert _formulas(sheet.parent) == []


def test_a_column_name_starting_with_an_equals_sign_stays_a_text():
    sheet = _written(pd.DataFrame({"=HYPERLINK(1)": ["x"], "Other": ["y"]}), keep=True)

    assert (sheet["A1"].value, sheet["A1"].data_type) == ("=HYPERLINK(1)", "s")
    assert sheet["B1"].value == "Other"


def test_an_empty_frame_is_left_as_it_is():
    sheet = _written(pd.DataFrame(columns=["Label", "Amount"]), keep=True)

    assert [cell.value for cell in sheet[1]] == ["Label", "Amount"]


# --- the three workbooks that used to turn such a text into a formula --------------------------------------------------


def test_the_main_report_keeps_such_a_text_as_a_text_in_every_sheet(tmp_path):
    frame = pd.DataFrame({"Entity": ["NX001", "NX002"], "Comment": [PAYLOAD, ARROW], "control_status": ["KO", "OK"]})

    path = excel_report.write_excel(
        frame,
        tmp_path / "report.xlsx",
        counts={"ok": 1, "ko": 1, "pending": 0},
        n_new_ko=1,
        rules=[{"name": PAYLOAD, "status": "KO", "all_of": [{"column": "Comment", "op": "eq", "value": ARROW}]}],
        context={"control_id": "ctrl", "control_version": 1, "run_id": "r1", "run_timestamp": "20261222_080000"},
    )

    workbook = load_workbook(path)
    assert _formulas(workbook) == []
    assert _cell(workbook["Donnees"], PAYLOAD).data_type == "s"
    assert _cell(workbook["Donnees"], ARROW).data_type == "s"


def test_the_section_setting_workbook_keeps_such_a_text_as_a_text(tmp_path):
    processed = _processed()
    processed.loc[0, "section_label"] = PAYLOAD

    workbook = load_workbook(write_section_setting_excel(processed, tmp_path / "out.xlsx"))

    assert _formulas(workbook) == []
    assert any(cell.value == PAYLOAD for sheet in workbook for row in sheet.iter_rows() for cell in row)


@pytest.fixture
def export(tmp_path, monkeypatch):
    """The Excel export of an execution, called as the route does, on a parquet written for the test."""
    run_migrations(tmp_path / "hermes.db")
    ctx = SimpleNamespace(db_path=tmp_path / "hermes.db", controls_root=tmp_path / "controls")
    run = {"control_id": "ctrl", "control_version": "v001", "status": "succeeded", "started_at": ARROW, "ended_at": ""}
    monkeypatch.setattr(executions, "_run_context", lambda *_args: (run, tmp_path))
    monkeypatch.setattr(executions, "_processed_parquet", lambda _directory: tmp_path / "processed.parquet")

    def call(frame: pd.DataFrame):
        frame.to_parquet(tmp_path / "processed.parquet")
        user = CurrentUser(sub="u-1", name="Alice Martin", email="alice@example.com", role=Role.controller)
        response = executions.export_excel("run-12345678", ctx, user, Scope(all=True, user_sub=None, user_name=None))

        async def body() -> bytes:
            return b"".join([chunk async for chunk in response.body_iterator])

        return load_workbook(BytesIO(asyncio.run(body())))

    return call


def test_the_execution_export_keeps_such_a_text_as_a_text_in_its_three_sheets(export):
    frame = pd.DataFrame({"control_rule": [PAYLOAD, "R2"], "control_status": ["KO", "OK"], "control_detail": [ARROW, ""]})

    workbook = export(frame)

    assert workbook.sheetnames == ["Résumé exécution", "Résumé par règle", "Détail par section"]
    assert _formulas(workbook) == []
    assert _cell(workbook["Résumé par règle"], PAYLOAD).data_type == "s"
    assert _cell(workbook["Résumé par règle"], ARROW).data_type == "s"
    assert _cell(workbook["Résumé exécution"], ARROW).data_type == "s"
