"""« Hors bilan » s'écrit d'une seule façon dans les classeurs Excel produits, quelle que soit l'écriture de la source.

Seuls les classeurs sont concernés : le tableau d'entrée (résultat du run) garde ses valeurs d'origine.
"""

import zipfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pytest
from openpyxl import load_workbook

from app import config_control as cc
from app.main_pipeline_control.step4_action.postprocess import excel_report, perimeter_outputs
from app.main_pipeline_control.step4_action.postprocess.excel_labels import excel_label, excel_labels
from app.main_pipeline_control.step4_action.postprocess.perimeter_outputs import write_perimeter_outputs
from app.services import categorization_evaluation_excel as excel
from app.services import categorization_evaluation_full_export as full_export
from app.services import categorization_evaluation_processed_rows as processed_rows

SPELLINGS = ["HORS_BILAN", "Hors Bilan", "hors bilan", "HORS BILAN", "Hors-Bilan", "hors_bilan", " Hors  bilan ", "HorsBilan", "HORS-BILAN"]


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_every_spelling_becomes_hors_bilan(spelling):
    assert excel_label(spelling) == "Hors bilan"


@pytest.mark.parametrize(
    "value",
    [
        "Hors bilan",
        "Bilan",
        "PnL",
        "Missing",
        "",
        "Compte de HORS_BILAN",
        'if([PCI_Classification] = "HORS_BILAN", 1, 0)',
        "HORS_BILAN_X",
        None,
        9,
        1.5,
        True,
    ],
)
def test_any_other_value_is_left_as_it_is(value):
    assert excel_label(value) is value


def test_only_the_cells_holding_the_label_change_and_the_input_is_untouched():
    frame = pd.DataFrame(
        {
            "PCI_Classification": ["HORS_BILAN", "PnL", "Hors Bilan", None, "Bilan"],
            "Montant": [1.0, 2.0, 3.0, 4.0, 5.0],
            "Commentaire": ["voir HORS_BILAN", "", "hors-bilan", "x", None],
            "Listes": [["HORS_BILAN"], [], None, "HORS BILAN", "y"],  # cellules non hachables
            "Categorie": pd.Categorical(["hors_bilan", "PnL", "PnL", None, "hors_bilan"]),
        }
    )
    before = frame.copy(deep=True)

    written = excel_labels(frame)

    assert list(written["PCI_Classification"]) == ["Hors bilan", "PnL", "Hors bilan", None, "Bilan"]
    assert list(written["Commentaire"]) == ["voir HORS_BILAN", "", "Hors bilan", "x", None]
    assert list(written["Listes"]) == [["HORS_BILAN"], [], None, "Hors bilan", "y"]
    assert written["Categorie"].tolist()[:3] == ["Hors bilan", "PnL", "PnL"] and written["Categorie"].isna().tolist()[3]
    assert written["Montant"] is not None and list(written["Montant"]) == [1.0, 2.0, 3.0, 4.0, 5.0]
    pd.testing.assert_frame_equal(frame, before)


def test_a_table_without_any_other_spelling_is_returned_as_it_is():
    frame = pd.DataFrame({"PCI_Classification": ["Hors bilan", "PnL", None], "Montant": [1.0, 2.0, 3.0]})
    assert excel_labels(frame) is frame


def test_columns_with_the_same_name_are_each_harmonized():
    frame = pd.DataFrame([["HORS_BILAN", "PnL"], ["Bilan", "Hors Bilan"]], columns=["Classe", "Classe"])
    assert excel_labels(frame).to_numpy().tolist() == [["Hors bilan", "PnL"], ["Bilan", "Hors bilan"]]


# -- classeur des périmètres ---------------------------------------------------------------------------------------
def _entries() -> pd.DataFrame:
    classifications = ["PnL", "HORS_BILAN", "Hors Bilan", "hors bilan", "Bilan", "HORS BILAN"]
    entities = ["NX000", "NX278", "PA868", "PA275", "NX000", "XX001"]
    return pd.DataFrame(
        {
            "Key": [f"{position}|1" for position in range(len(entities))],
            "Entity": entities,
            "macro_category": ["Fees"] * len(entities),
            "submacro_category": ["Brokerage", "Missing", "Brokerage", "Brokerage", "Brokerage", "Brokerage"],
            "PCI_Classification": classifications,
            "Account_Typology": ["STANDARD"] * len(entities),
            "Operator_Name": ["Opérateur"] * len(entities),
        }
    )


def _sheet_rows(path: str) -> dict[str, list[tuple]]:
    workbook = load_workbook(path, read_only=True)
    return {name: list(workbook[name].iter_rows(values_only=True)) for name in workbook.sheetnames}


def _column(rows: list[tuple], name: str) -> list:
    return [row[rows[0].index(name)] for row in rows[1:]]


@pytest.mark.parametrize("fast_writer", [True, False])
def test_the_perimeter_workbook_writes_hors_bilan_one_way_in_every_sheet(tmp_path, monkeypatch, fast_writer):
    if not fast_writer:
        monkeypatch.setattr(perimeter_outputs, "write_data_rows", lambda *args, **kwargs: False)
    frame = _entries()
    before = frame.copy(deep=True)

    outputs = write_perimeter_outputs(
        frame, apac_entities=["PA868"], run_dir=tmp_path, control_id="manual_entries_categorization", timestamp="20251001_120000"
    )
    rows = _sheet_rows(outputs["perimeters_path"])

    data_sheets = [name for name in rows if name != "Lisez_moi"]
    written = {value for name in data_sheets for value in _column(rows[name], "PCI_Classification")}
    assert written == {"PnL", "Bilan", "Hors bilan"}
    assert _column(rows["Global"], "PCI_Classification") == ["PnL", "Hors bilan", "Hors bilan", "Hors bilan", "Bilan", "Hors bilan"]
    # La répartition ne change pas : hors bilan reste en CRS, les lignes restent dans leur feuille.
    assert _column(rows["HO_CRS"], "Key") == ["1|1", "4|1"] and _column(rows["HO_CRS"], "PCI_Classification") == ["Hors bilan", "Bilan"]
    assert _column(rows["APAC_CRS"], "PCI_Classification") == ["Hors bilan", "Hors bilan"]
    assert _column(rows["Other_Entities"], "PCI_Classification") == ["Hors bilan"]
    assert _column(rows["Controls"], "PCI_Classification") == ["Hors bilan"]
    pd.testing.assert_frame_equal(frame, before)


# -- classeur de restitution -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("fast_writer", [True, False])
def test_the_data_sheet_of_the_main_workbook_writes_hors_bilan_one_way(tmp_path, monkeypatch, fast_writer):
    if not fast_writer:
        monkeypatch.setattr(excel_report, "write_data_rows", lambda *args, **kwargs: False)
    frame = pd.DataFrame(
        {"Compte": ["901", "601", "902"], "PCI_Classification": ["HORS_BILAN", "PnL", "Hors Bilan"], "Montant": [1.0, 2.0, 3.0]}
    )

    path = excel_report.write_excel(
        frame,
        tmp_path / "restitution.xlsx",
        counts={"ok": 3, "ko": 0, "pending": 0},
        n_new_ko=0,
        rules=[],
        context={"control_id": "od_data_generation", "control_version": 2, "run_id": "r1", "run_timestamp": "20261221_080000"},
    )

    assert _column(_sheet_rows(str(path))["Donnees"], "PCI_Classification") == ["Hors bilan", "PnL", "Hors bilan"]
    assert list(frame["PCI_Classification"]) == ["HORS_BILAN", "PnL", "Hors Bilan"]


# -- exports des évaluations -----------------------------------------------------------------------------------------
def test_a_result_cell_of_the_evaluation_exports_is_harmonized_and_an_exchange_cell_is_not():
    assert excel._result_cell("HORS_BILAN") == "Hors bilan"
    assert excel._result_cell("texte\x01") == excel._cell_value("texte\x01")
    assert excel._result_cell(float("nan")) is None
    assert excel._cell_value("HORS_BILAN") == "HORS_BILAN"


def _members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if name != "docProps/core.xml"}


def test_the_full_export_harmonizes_the_result_columns_only_the_same_way_on_both_writers(tmp_path, monkeypatch):
    count = 5
    classifications = ["HORS_BILAN", "PnL", "Hors Bilan", None, "hors-bilan"]
    processed = tmp_path / "run_processed.parquet"
    pd.DataFrame(
        {
            cc.COL_IDENTITY_KEY: [f"K{index}" for index in range(count)],
            "PCI_Classification": classifications,
            "Montant": [1.0, 2.0, 3.0, 4.0, 5.0],
        }
    ).to_parquet(processed)
    links = pa.table({"identity_key": [f"K{index}" for index in range(count)], "row_uid": [f"u{index}" for index in range(count)]}).cast(
        processed_rows.LINK_SCHEMA
    )
    fields = [field for field in excel.COLUMNS if field not in ("run_id", "operator_label")]
    population = []
    for index in range(count):
        values = dict.fromkeys(fields)
        # Colonne d'échange : la valeur saisie reste celle de la base, quelle que soit son écriture.
        values.update(row_uid=f"u{index}", version=index, status="a_traiter", source_name="saisies.xlsx", initial_macro="HORS_BILAN")
        population.append((*(values[field] for field in fields), "Opérateur", False))
    monkeypatch.setattr(full_export, "_population", lambda *args, **kwargs: population)
    monkeypatch.setattr(processed_rows, "_verified_links", lambda *args, **kwargs: links)
    monkeypatch.setattr(full_export, "CHUNK_ROWS", 2)

    def export(name: str) -> Path:
        target = tmp_path / name
        assert (
            full_export.build(tmp_path / "hermes.db", tmp_path, {}, "RUN-1", {}, processed, {}, target, lambda done, total: None) == count
        )
        return target

    fast = export("colonne-par-colonne.xlsx")
    monkeypatch.setattr(full_export, "write_data_rows", lambda *args, **kwargs: False)
    slow = export("cellule-par-cellule.xlsx")

    rows = _sheet_rows(str(fast))["evaluations"]
    assert _column(rows, "PCI_Classification") == ["Hors bilan", "PnL", "Hors bilan", None, "Hors bilan"]
    assert _column(rows, "initial_macro") == ["HORS_BILAN"] * count
    assert _members(fast) == _members(slow)
