"""Excel sources are read with calamine (about 3 times faster than openpyxl), with exactly the same values.

The two readers agree on every cell type (text, numbers, dates and times in both date systems, booleans, formula
results, merged and empty cells) except Excel error cells (#N/A, #DIV/0!…): openpyxl reads them as missing,
calamine as an empty string. A workbook that holds one is therefore read with the old reader.
"""

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
import xlsxwriter

from app.main_pipeline_control.step1_data_ingestion import excel
from app.main_pipeline_control.step1_data_ingestion.excel import AnchoredReading, excel_engine, read_anchored, read_range

SHEET = "Données OD"


def _workbook(path: Path, *, with_error: bool = False) -> Path:
    book = xlsxwriter.Workbook(str(path))
    sheet = book.add_worksheet(SHEET)
    date_format = book.add_format({"num_format": "dd/mm/yyyy"})
    time_format = book.add_format({"num_format": "hh:mm:ss"})
    text_format = book.add_format({"num_format": "@"})
    headers = ["Entity", "Amount", "Rate", "Big", "Booked", "At", "Flag", "Code", "Formula", "Label"]
    for column, header in enumerate(headers):
        sheet.write(0, column, header)
    rows = [
        ("NX001", 42, 0.1, 12345678901234, dt.datetime(2026, 7, 1), dt.time(8, 30), True, "00123", ("=B2*2", 84), "  Écriture été "),
        (
            "PA868",
            -50,
            1234.5678,
            9007199254740993,
            dt.datetime(1999, 1, 1),
            dt.time(23, 59, 59),
            False,
            "0",
            ('=C3&"x"', "1234.5678x"),
            "",
        ),
        ("NX002", 0, 0.30000000000000004, 1e15, dt.datetime(2026, 12, 31), dt.time(0, 0, 1), True, "abc", ("=1", 1), None),
    ]
    for row_number, row in enumerate(rows, start=1):
        for column, value in enumerate(row):
            if value is None:
                continue
            if isinstance(value, tuple):
                sheet.write_formula(row_number, column, value[0], None, value[1])
            elif isinstance(value, dt.datetime):
                sheet.write_datetime(row_number, column, value, date_format)
            elif isinstance(value, dt.time):
                sheet.write_datetime(row_number, column, dt.datetime.combine(dt.date(1899, 12, 31), value), time_format)
            elif column == 7:
                sheet.write_string(row_number, column, value, text_format)
            else:
                sheet.write(row_number, column, value)
    if with_error:
        sheet.write_formula(3, 9, "=NA()", None, "#N/A")
    sheet.merge_range(5, 0, 5, 2, "Fusion")
    book.add_worksheet("Feuille 2").write(0, 0, "a")
    book.close()
    return path


def _both(monkeypatch: pytest.MonkeyPatch, read, path: Path):
    """The same read with calamine, then with the reader used before (pandas default / openpyxl)."""
    fast = read()
    monkeypatch.setattr(excel, "excel_engine", lambda _path: None)
    slow = read()
    monkeypatch.undo()
    return fast, slow


def test_calamine_reads_an_xlsx_without_error_cells(tmp_path: Path):
    assert excel_engine(_workbook(tmp_path / "ok.xlsx")) == "calamine"
    assert excel_engine(_workbook(tmp_path / "ok.xlsm")) == "calamine"


def test_a_workbook_with_an_error_cell_keeps_the_old_reader(tmp_path: Path):
    assert excel_engine(_workbook(tmp_path / "error.xlsx", with_error=True)) is None


def test_other_formats_keep_their_reader(tmp_path: Path):
    for name in ("data.xlsb", "data.xls", "data.csv"):
        assert excel_engine(tmp_path / name) is None
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not a zip")
    assert excel_engine(broken) is None  # the reader reports the problem, as before


@pytest.mark.parametrize("header", [0, None])
def test_a_whole_sheet_reads_the_same_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, header):
    path = _workbook(tmp_path / "ok.xlsx")

    def read() -> pd.DataFrame:
        return excel.read_sheet(path, sheet_name=SHEET, header=header, dtype=str, keep_default_na=False)

    fast, slow = _both(monkeypatch, read, path)
    pd.testing.assert_frame_equal(fast, slow)
    assert excel.sheet_names(path) == [SHEET, "Feuille 2"]


def test_a_range_and_an_anchor_read_the_same_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _workbook(tmp_path / "ok.xlsx")
    fast, slow = _both(monkeypatch, lambda: read_range(path, sheet=SHEET, range_str="A1:J4", header_rows=1, separator=" / "), path)
    pd.testing.assert_frame_equal(fast, slow)
    reading = AnchoredReading(sheet=SHEET, first_data_row=2, first_col="A", last_col="J")
    fast_anchor, slow_anchor = _both(monkeypatch, lambda: read_anchored(path, reading), path)
    pd.testing.assert_frame_equal(fast_anchor[0], slow_anchor[0])
    assert fast_anchor[1] == slow_anchor[1]


def test_an_error_cell_is_still_read_as_missing(tmp_path: Path):
    path = _workbook(tmp_path / "error.xlsx", with_error=True)
    data = excel.read_sheet(path, sheet_name=SHEET, header=0, dtype=str, keep_default_na=False)
    assert pd.isna(data.loc[2, "Label"])
