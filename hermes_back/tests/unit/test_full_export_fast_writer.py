"""Export complet des évaluations : l'écriture rapide colonne par colonne donne le même fichier que cellule par cellule.

L'export complet écrivait chaque cellule par ``write_row`` (environ 3,5 µs par cellule : 2 minutes pour 100 000 lignes
× 300 colonnes, dont 90 % d'écriture). Il passe par ``xlsx_fast_rows.write_data_rows`` bloc par bloc ; les tests
comparent le classeur, membre par membre, à celui de l'écriture cellule par cellule.
"""

import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pytest
import xlsxwriter

from app import config_control as cc
from app.main_pipeline_control.step4_action.postprocess import xlsx_fast_rows
from app.main_pipeline_control.step4_action.postprocess.xlsx_fast_rows import write_data_rows
from app.services import categorization_evaluation_excel as excel
from app.services import categorization_evaluation_full_export as full_export
from app.services import categorization_evaluation_processed_rows as processed_rows

ROWS = 11
#: Ordre de l'export (celui de la liste des évaluations), différent de l'ordre du fichier traité.
EXPORT_ORDER = [7, 2, 9, 0, 10, 4, 1, 8, 3, 6, 5]
TEXTS = [
    "texte",
    "",
    "  espaces de bord ",
    "a & b < c > d",
    "contrôle\x01\x1f",
    "_x0041_ déjà échappé",
    "=SUM(A1:A2)",
    "x" * 40_000,
    None,
    "texte",
    "ligne\nsuivante",
]


def _members(path: Path) -> dict[str, bytes]:
    """Membres du classeur, sauf la date de création (docProps/core.xml) qui change à chaque écriture."""
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if name != "docProps/core.xml"}


@pytest.fixture
def run(tmp_path: Path, monkeypatch):
    """Un run traité de ``ROWS`` lignes, sa trace vérifiée et la population à exporter."""
    frame = pd.DataFrame(
        {
            cc.COL_IDENTITY_KEY: [f"K{index}" for index in range(ROWS)],
            "Libelle": TEXTS,
            "Montant": [1.5, -2.0, None, 0.0, 1e20, 3.25, float("nan"), float("inf"), -0.1, -0.0, 1 / 3],
            "Quantite": pd.array([1, None, 3, 2**53 + 1, 0, -4, 5, None, 8, 9, 10], dtype="Int64"),
            "Actif": pd.array([True, False, None, True, True, False, None, True, False, True, False], dtype="boolean"),
            "Date": [datetime(2026, 12, 1 + index) for index in range(ROWS)],
            "Entity": ["PA01", "NX02", "PA01", None, "PA01", "NX02", "", "PA01", "NX02", "PA01", "ZZ"],
        }
    )
    processed = tmp_path / "run_processed.parquet"
    frame.to_parquet(processed)
    links = pa.table({"identity_key": [f"K{index}" for index in range(ROWS)], "row_uid": [f"u{index}" for index in range(ROWS)]}).cast(
        processed_rows.LINK_SCHEMA
    )
    fields = [field for field in excel.COLUMNS if field not in ("run_id", "operator_label")]
    population = []
    for index in EXPORT_ORDER:
        values = {
            field: (f"{field}-{index % 3}" if index % 2 else None) if position % 2 else (index if index % 3 else None)
            for position, field in enumerate(fields)
        }
        values.update(row_uid=f"u{index}", version=index, status="a_traiter", source_name="saisies.xlsx")
        values["reason"] = TEXTS[index]
        population.append((*(values[field] for field in fields), f"Opérateur {index % 2}", bool(index % 2)))
    monkeypatch.setattr(full_export, "_population", lambda *args, **kwargs: population)
    monkeypatch.setattr(processed_rows, "_verified_links", lambda *args, **kwargs: links)
    monkeypatch.setattr(full_export, "CHUNK_ROWS", 4)
    return tmp_path, processed


def _export(run, name: str) -> tuple[Path, list[tuple[int, int]]]:
    root, processed = run
    target = root / name
    progress: list[tuple[int, int]] = []
    written = full_export.build(
        root / "hermes.db", root, {}, "RUN-1", {}, processed, {}, target, lambda done, total: progress.append((done, total))
    )
    assert written == ROWS
    return target, progress


def test_the_full_export_is_written_column_by_column_and_is_the_same_file(run, monkeypatch):
    monkeypatch.setattr(full_export, "write_data_rows", lambda *args, **kwargs: False)
    reference, reference_progress = _export(run, "cellule-par-cellule.xlsx")
    calls: list[bool] = []

    def spy(*args, **kwargs):
        calls.append(write_data_rows(*args, **kwargs))
        return calls[-1]

    monkeypatch.setattr(full_export, "write_data_rows", spy)
    fast, progress = _export(run, "colonne-par-colonne.xlsx")
    assert calls == [True, True, True]  # 11 lignes, blocs de 4
    assert _members(fast) == _members(reference)
    assert progress == reference_progress == [(0, ROWS), (4, ROWS), (8, ROWS), (11, ROWS)]


def test_a_block_the_fast_writer_declines_is_written_cell_by_cell_in_place(run, monkeypatch):
    monkeypatch.setattr(full_export, "write_data_rows", lambda *args, **kwargs: False)
    reference, _ = _export(run, "cellule-par-cellule.xlsx")
    calls: list[bool] = []

    def declines_the_second_block(*args, **kwargs):
        calls.append(len(calls) != 1 and write_data_rows(*args, **kwargs))
        return calls[-1]

    monkeypatch.setattr(full_export, "write_data_rows", declines_the_second_block)
    mixed, _ = _export(run, "mixte.xlsx")
    assert calls == [True, False, True]
    assert _members(mixed) == _members(reference)


def test_a_column_of_amounts_is_encoded_once_per_distinct_value(monkeypatch):
    encoded_values: list[object] = []
    encode = xlsx_fast_rows._Encoder.value

    def counting(self, value):
        encoded_values.append(value)
        return encode(self, value)

    monkeypatch.setattr(xlsx_fast_rows._Encoder, "value", counting)
    amounts = full_export._cleaned((1.5, None, -0.0, 0.0, 1.5, float("inf"), float("nan"), 2.25) * 250)
    workbook = xlsxwriter.Workbook(BytesIO(), {"constant_memory": True})
    sheet = workbook.add_worksheet("evaluations")
    cells = xlsx_fast_rows._encode_column(amounts, xlsx_fast_rows._Encoder(sheet, "generic", None))
    workbook.close()

    assert len(encoded_values) == 5  # 1.5, vide, -0.0, 0.0, 2.25 : l'infini est vide comme dans l'export cellule par cellule
    assert cells[:8] == ['"><v>1.5</v></c>', None, '"><v>-0</v></c>', '"><v>0</v></c>', '"><v>1.5</v></c>', None, None, '"><v>2.25</v></c>']


def test_a_full_export_over_4_gb_is_written_with_zip64_instead_of_failing_at_the_end(run, monkeypatch):
    # Au-delà de 4 Go de XML (environ 200 000 lignes × 300 colonnes), xlsxwriter refusait de fermer le classeur sans
    # ZIP64 : l'export échouait après toute l'écriture. La limite est abaissée ici pour simuler un très gros export.
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 1024)
    target, _ = _export(run, "zip64.xlsx")
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert b"<sheetData>" in archive.read("xl/worksheets/sheet1.xml")
