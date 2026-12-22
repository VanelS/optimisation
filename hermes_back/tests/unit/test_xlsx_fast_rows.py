"""Le chemin rapide des classeurs écrit le même fichier, octet pour octet, que l'écriture cellule par cellule."""

import math
import zipfile
from decimal import Decimal
from io import BytesIO

import numpy as np
import pandas as pd
import pytest
import xlsxwriter

from app.main_pipeline_control.step4_action.postprocess import excel_report, perimeter_outputs, xlsx_fast_rows
from app.main_pipeline_control.step4_action.postprocess.xlsx_fast_rows import write_data_rows


def _members(path) -> dict[str, bytes]:
    """Membres du classeur, sauf la date de création (docProps/core.xml) qui change à chaque écriture."""
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if name != "docProps/core.xml"}


@pytest.fixture
def fast_calls(monkeypatch):
    """Résultats successifs du chemin rapide, pour vérifier qu'il a bien servi (ou qu'il a cédé la main)."""
    calls: list[bool] = []

    def spy(*args, **kwargs):
        calls.append(write_data_rows(*args, **kwargs))
        return calls[-1]

    for module in (perimeter_outputs, excel_report):
        monkeypatch.setattr(module, "write_data_rows", spy)
    return calls


def _cell_by_cell(monkeypatch):
    for module in (perimeter_outputs, excel_report):
        monkeypatch.setattr(module, "write_data_rows", lambda *args, **kwargs: False)


def _tricky_text() -> list[object]:
    return [
        "texte",
        "",
        "  espaces de bord ",
        "\u00a0insécable",
        "fin\t",
        "a & b < c > d \" e ' f",
        "ligne\nsuivante",
        "contrôle\x01\x1f",
        "_x0041_ déjà échappé",
        "=SUM(A1:A2)",
        "{=A1}",
        "x" * 40_000,
        "😀" * 20_000,
        "texte",
        None,
        float("nan"),
        pd.NA,
    ]


def _perimeter_frame() -> pd.DataFrame:
    text = _tricky_text()
    size = len(text)
    return pd.DataFrame(
        {
            "Key": [f"{index}|1" for index in range(size)],
            "Texte": text,
            "Montant": [1.5, -0.0, 0.1, 1e20, 123456789012345678.0, float("nan"), 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0],
            "Entier": list(range(size)),
            "Drapeau": [index % 2 == 0 for index in range(size)],
            "Mixte": [True, np.bool_(False), 3, 2**70, Decimal("1.25"), np.float64(0.5), np.int64(7), pd.Timestamp("2026-12-18"), "x", None]
            + [None] * (size - 10),
        }
    )


def _workbook_bytes(write) -> dict[str, bytes]:
    buffer = BytesIO()
    workbook = xlsxwriter.Workbook(buffer, {"constant_memory": True, "strings_to_urls": False, "nan_inf_to_errors": True})
    try:
        write(workbook)
    finally:
        workbook.close()
    return _members(buffer)


def test_a_perimeter_sheet_is_the_same_file_written_column_by_column(monkeypatch, fast_calls):
    frame = _perimeter_frame()

    fast = _workbook_bytes(lambda workbook: perimeter_outputs._write_sheet(workbook, frame, "APAC_PNL"))
    _cell_by_cell(monkeypatch)
    slow = _workbook_bytes(lambda workbook: perimeter_outputs._write_sheet(workbook, frame, "APAC_PNL"))

    assert fast_calls == [True]
    assert fast == slow


def test_the_perimeter_workbook_is_the_same_file_written_column_by_column(tmp_path, monkeypatch, fast_calls):
    frame = pd.DataFrame(
        {
            "Key": [f"{index}|1" for index in range(9)],
            "Entity": ["NX000", "PA868", "XX001", "NX278", "PA275", "", "NX000", "PA868", None],
            "macro_category": ["Fees", "Missing", "Fees", "Fees", "Fees", "Fees", "Missing", "Fees", "Fees"],
            "submacro_category": ["Brokerage", "Missing", "Brokerage", "Missing", "Brokerage", "Brokerage", "Brokerage", "Missing", "x"],
            "PCI_Classification": ["PnL", "Bilan", "PnL", "Hors bilan", None, "PnL", "Missing", "PnL", "PnL"],
            "Account_Typology": ["STANDARD", "STANDARD", "STANDARD", "Missing", "STANDARD", "STANDARD", "STANDARD", "STANDARD", ""],
            "Operator_Name": ["Opérateur", "Opérateur", None, "Autre", "Opérateur", "Autre", "Autre", "Opérateur", "x"],
            "Montant": [1.0, 2.5, float("nan"), -3.0, 0.0, 4.0, 5.0, 6.0, 7.0],
        }
    )
    tables = perimeter_outputs.split_by_perimeter(frame, ["PA868"])

    fast = _members(perimeter_outputs.write_perimeter_workbook(tables, tmp_path / "rapide.xlsx"))
    _cell_by_cell(monkeypatch)
    slow = _members(perimeter_outputs.write_perimeter_workbook(tables, tmp_path / "lent.xlsx"))

    assert True in fast_calls
    assert fast == slow


def test_an_infinite_amount_falls_back_to_cell_by_cell_writing(monkeypatch, fast_calls):
    frame = pd.DataFrame({"Key": ["0|1", "1|1"], "Montant": [1.0, math.inf]})

    fast = _workbook_bytes(lambda workbook: perimeter_outputs._write_sheet(workbook, frame, "HO_PNL"))
    _cell_by_cell(monkeypatch)
    slow = _workbook_bytes(lambda workbook: perimeter_outputs._write_sheet(workbook, frame, "HO_PNL"))

    assert fast_calls == [False]
    assert fast == slow


def _categorization_frame(rows: int = 12) -> pd.DataFrame:
    # Les textes « =… » sont écrits comme des formules par Worksheet.write : cas traité à part ci-dessous.
    safe = [value for value in _tricky_text() if not (isinstance(value, str) and value.startswith(("=", "{=")))]
    text = (safe * 2)[:rows]
    return pd.DataFrame(
        {
            "identity_key": [f"id{index}" for index in range(rows)],
            "Key": [f"{index}|1" for index in range(rows)],
            "control_status": (["ok", "ko", "pending"] * rows)[:rows],
            "macro_category": (["Fees", "Missing"] * rows)[:rows],
            "submacro_category": (["Brokerage", "Missing", None] * rows)[:rows],
            "categorization_source": (["RULE", "ML", "AI_FALLBACK", ""] * rows)[:rows],
            "categorization_rationale": [None if index % 3 == 0 else f"motif {index % 2}" for index in range(rows)],
            "categorization_confidence_detail": [""] * rows,
            "Net_Amount_Base_Ccy": [f"{index * 1.5:.2f}" for index in range(rows)],
            "Texte": text,
            "Score": [index / 7 if index % 4 else float("nan") for index in range(rows)],
            "Nombre": list(range(rows)),
            "Drapeau": [index % 3 == 0 for index in range(rows)],
        }
    )


def _write_excel(path, frame: pd.DataFrame):
    return excel_report.write_excel(
        frame,
        path,
        counts={"ok": 4, "ko": 4, "pending": 4},
        n_new_ko=1,
        rules=[],
        context={"control_id": "manual_entries_categorization", "control_version": 3, "run_id": "r1", "run_timestamp": "20261218_080000"},
    )


def test_the_data_sheet_of_the_main_workbook_is_the_same_file_written_column_by_column(tmp_path, monkeypatch, fast_calls):
    frame = _categorization_frame()

    fast = _members(_write_excel(tmp_path / "rapide.xlsx", frame))
    _cell_by_cell(monkeypatch)
    slow = _members(_write_excel(tmp_path / "lent.xlsx", frame))

    assert fast_calls == [True]
    assert fast == slow


def test_a_text_starting_with_an_equals_sign_is_a_text_whichever_way_it_is_written(tmp_path, monkeypatch, fast_calls):
    """Le classeur principal n'écrit plus un tel texte comme une formule : le chemin rapide le prend donc aussi."""
    frame = _categorization_frame().assign(Texte="=1+1")

    fast = _members(_write_excel(tmp_path / "rapide.xlsx", frame))
    _cell_by_cell(monkeypatch)
    slow = _members(_write_excel(tmp_path / "lent.xlsx", frame))

    assert fast_calls == [True]
    assert fast == slow


def test_an_infinite_value_in_the_data_sheet_still_fails_as_before(tmp_path, fast_calls):
    frame = _categorization_frame().assign(Score=math.inf)

    with pytest.raises(TypeError, match="NAN/INF"):
        _write_excel(tmp_path / "rapide.xlsx", frame)
    assert fast_calls == [False]


def test_an_empty_result_is_the_same_file(tmp_path, monkeypatch, fast_calls):
    frame = _categorization_frame().iloc[0:0]

    fast = _members(_write_excel(tmp_path / "rapide.xlsx", frame))
    _cell_by_cell(monkeypatch)
    slow = _members(_write_excel(tmp_path / "lent.xlsx", frame))

    assert fast_calls == [False]
    assert fast == slow


def test_a_sheet_not_in_constant_memory_mode_is_left_to_the_cell_by_cell_writing():
    workbook = xlsxwriter.Workbook(BytesIO())
    sheet = workbook.add_worksheet("S")
    sheet.write_string(0, 0, "Key")

    assert write_data_rows(sheet, pd.DataFrame({"Key": ["a"]}), semantics="typed") is False
    workbook.close()


def test_rows_are_written_in_several_chunks_in_order(monkeypatch):
    monkeypatch.setattr(xlsx_fast_rows, "_CHUNK_ROWS", 3)
    frame = pd.DataFrame({"Key": [f"{index}|1" for index in range(10)], "Valeur": [float(index) for index in range(10)]})

    fast = _workbook_bytes(lambda workbook: perimeter_outputs._write_sheet(workbook, frame, "HO_CRS"))
    _cell_by_cell(monkeypatch)
    slow = _workbook_bytes(lambda workbook: perimeter_outputs._write_sheet(workbook, frame, "HO_CRS"))

    assert fast == slow
