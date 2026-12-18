"""Répartition des écritures manuelles entre les feuilles APAC et HO du classeur de périmètres."""

import pandas as pd
import pytest
from openpyxl import load_workbook

from app.main_pipeline_control.step4_action.postprocess import perimeter_outputs
from app.main_pipeline_control.step4_action.postprocess.perimeter_outputs import (
    perimeter_sheets,
    split_by_perimeter,
    write_perimeter_outputs,
)


def _entries(*entities: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Key": [f"{position}|1" for position in range(len(entities))],
            "Entity": list(entities),
            "macro_category": ["Fees"] * len(entities),
            "submacro_category": ["Brokerage"] * len(entities),
            "PCI_Classification": ["PnL"] * len(entities),
            "Account_Typology": ["STANDARD"] * len(entities),
            "Operator_Name": ["Opérateur"] * len(entities),
        }
    )


def _entities(frame: pd.DataFrame) -> list[str]:
    return sorted(frame["Entity"])


def test_a_pa_entity_absent_from_the_configured_list_is_not_written_in_ho():
    # PA275 n'est pas dans le paramètre du contrôle : c'est le cas qui envoyait des entités PA dans HO.
    tables = split_by_perimeter(_entries("NX000", "PA868", "PA275", "NX278"), ["PA868"])

    assert _entities(tables.apac) == ["PA275", "PA868"]
    assert _entities(tables.ho) == ["NX000", "NX278"]
    assert set(tables.apac["Location"]) == {"APAC"} and set(tables.ho["Location"]) == {"HO"}


def test_without_any_configured_entity_pa_entities_still_go_to_apac():
    tables = split_by_perimeter(_entries("NX000", "PA868", "PA273"), [])

    assert _entities(tables.apac) == ["PA273", "PA868"]
    assert _entities(tables.ho) == ["NX000"]


def test_case_and_surrounding_spaces_do_not_send_an_apac_entity_to_ho():
    tables = split_by_perimeter(_entries(" pa868 ", "Pa275", "nx000", "XX001"), ["xx001 "])

    assert _entities(tables.apac) == [" pa868 ", "Pa275", "XX001"]
    assert _entities(tables.ho) == ["nx000"]


def test_an_entity_configured_as_apac_stays_in_apac_whatever_its_prefix():
    tables = split_by_perimeter(_entries("NX000", "NX91D", "PA868"), ["NX91D", "PA868"])

    assert _entities(tables.apac) == ["NX91D", "PA868"]
    assert _entities(tables.ho) == ["NX000"]


def test_every_entry_lands_in_exactly_one_perimeter_and_the_input_is_untouched():
    frame = _entries("NX000", "PA868", "", "PA275", "NX278")
    frame.loc[2, "Entity"] = None
    before = frame.copy()

    tables = split_by_perimeter(frame, ["PA868"])

    assert sorted([*tables.apac["Key"], *tables.ho["Key"]]) == sorted(frame["Key"])
    assert list(tables.ho["Key"]) == ["0|1", "2|1", "4|1"]  # une entité vide reste en HO, comme avant
    pd.testing.assert_frame_equal(frame, before)
    assert "Location" not in frame.columns


def test_pa_entities_classified_by_prefix_are_reported(monkeypatch):
    warnings = []
    monkeypatch.setattr(perimeter_outputs.logger, "warning", lambda message, *args: warnings.append(message.format(*args)))

    split_by_perimeter(_entries("NX000", "PA868", "PA275", "PA273"), ["PA868"])
    split_by_perimeter(_entries("NX000", "PA868"), ["PA868"])

    assert len(warnings) == 1
    assert "PA273, PA275" in warnings[0] and "location_apac_entities" in warnings[0]


SHEETS = [
    "APAC_PNL",
    "HO_PNL",
    "APAC_CRS",
    "HO_CRS",
    "Account_Typology_Missing",
    "Other_Entities",
    "PCI_Classification_Missing",
    "Controls",
]


def _rows(rows: list[tuple[str, object, object]]) -> pd.DataFrame:
    """Écritures décrites par (entité, classification du compte, typologie du compte)."""
    frame = _entries(*[entity for entity, _, _ in rows])
    frame["PCI_Classification"] = [classification for _, classification, _ in rows]
    frame["Account_Typology"] = [typology for _, _, typology in rows]
    return frame


def _sheets(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return dict(perimeter_sheets(split_by_perimeter(frame, ["PA868"])))


def _keys(frame: pd.DataFrame) -> dict[str, list[str]]:
    return {name: list(table["Key"]) for name, table in _sheets(frame).items()}


@pytest.fixture
def warnings(monkeypatch):
    captured = []
    monkeypatch.setattr(perimeter_outputs.logger, "warning", lambda message, *args: captured.append(message.format(*args)))
    return captured


def test_each_perimeter_is_split_between_pnl_and_balance_sheet(warnings):
    frame = _rows(
        [
            ("NX000", "PnL", "STANDARD"),
            ("NX000", "Bilan", "STANDARD"),
            ("PA868", "PnL", "STANDARD"),
            ("PA868", "Hors bilan", "STANDARD"),
            ("NX278", " pnl ", "TECHNIQUE"),
        ]
    )

    keys = _keys(frame)

    assert list(keys) == SHEETS
    assert keys["APAC_PNL"] == ["2|1"] and keys["APAC_CRS"] == ["3|1"]
    assert keys["HO_PNL"] == ["0|1", "4|1"] and keys["HO_CRS"] == ["1|1"]
    assert keys["Account_Typology_Missing"] == keys["Other_Entities"] == keys["PCI_Classification_Missing"] == []
    assert warnings == []


def test_entries_that_cannot_be_placed_go_to_a_fallback_sheet_with_their_reason(warnings):
    frame = _rows(
        [
            ("NX000", "PnL", "STANDARD"),  # 0 : HO_PNL
            ("NX000", "PnL", "Missing"),  # 1 : compte absent du référentiel, même en résultat
            ("PA868", "Bilan", " Missing "),  # 2 : idem côté APAC
            ("NX278", "Bilan", None),  # 3 : typologie vide
            ("XX001", "PnL", "STANDARD"),  # 4 : entité ni PA ni NX
            ("", "Bilan", "STANDARD"),  # 5 : entité vide
            ("NX000", "Missing", "STANDARD"),  # 6 : classification inconnue
            ("PA868", None, "STANDARD"),  # 7 : classification vide
            ("PA868", "Hors bilan", "STANDARD"),  # 8 : APAC_CRS
            ("XX001", "Missing", "Missing"),  # 9 : trois motifs, un seul retenu
        ]
    )

    sheets = _sheets(frame)
    keys = {name: list(table["Key"]) for name, table in sheets.items()}

    assert keys["HO_PNL"] == ["0|1"] and keys["APAC_CRS"] == ["8|1"] and keys["APAC_PNL"] == keys["HO_CRS"] == []
    assert keys["Account_Typology_Missing"] == ["2|1", "1|1", "3|1", "9|1"]
    assert keys["Other_Entities"] == ["4|1", "5|1"]
    assert keys["PCI_Classification_Missing"] == ["7|1", "6|1"]
    placed = [key for name, sheet_keys in keys.items() if name != "Controls" for key in sheet_keys]
    assert sorted(placed) == sorted(frame["Key"])  # aucune écriture perdue, aucune en double
    # Chaque feuille de repli s'explique seule : le motif est en première colonne, en clair.
    reasons = {name: sheets[name].iloc[:, 0].unique().tolist() for name in SHEETS[4:7]}
    assert all(sheets[name].columns[0] == "Motif" for name in SHEETS[4:7])
    assert reasons == {
        "Account_Typology_Missing": ["Compte absent du référentiel des comptes : typologie du compte inconnue"],
        "Other_Entities": ["Entité ni APAC (code en PA) ni siège (code en NX), ou entité vide"],
        "PCI_Classification_Missing": ["Classification du compte inconnue : ni résultat, ni bilan, ni hors bilan"],
    }
    assert "Motif" not in sheets["HO_PNL"].columns
    # Une entité inconnue n'est pas présentée comme du siège ; une typologie manquante garde son périmètre d'origine.
    assert set(sheets["Other_Entities"]["Location"]) == {"Other"}
    assert list(sheets["Account_Typology_Missing"]["Location"]) == ["APAC", "HO", "HO", "HO"]
    assert warnings == [
        "périmètres : 4 écriture(s) sans Account_Typology (vide ou Missing) retirée(s) des périmètres et écrite(s) dans la feuille Account_Typology_Missing",
        "périmètres : 2 écriture(s) dont l'entité n'est ni APAC ni HO (préfixe NX) retirée(s) des périmètres et écrite(s) dans la feuille Other_Entities",
        "périmètres : 2 écriture(s) sans PCI_Classification (vide ou Missing) retirée(s) des périmètres et écrite(s) dans la feuille PCI_Classification_Missing",
    ]


def test_fallback_sheets_do_not_change_the_perimeter_tables_used_by_the_cc_c_distribution():
    frame = _rows([("NX000", "PnL", "Missing"), ("XX001", "Bilan", "STANDARD"), ("PA868", "Missing", "STANDARD")])
    tables = split_by_perimeter(frame, ["PA868"])
    before = (tables.apac.copy(), tables.ho.copy())

    perimeter_sheets(tables)

    pd.testing.assert_frame_equal(tables.apac, before[0])
    pd.testing.assert_frame_equal(tables.ho, before[1])
    assert "Motif" not in tables.ho.columns and len(tables.apac) + len(tables.ho) == len(frame)


def test_an_entity_configured_as_apac_is_not_an_unknown_entity():
    keys = {name: list(table["Key"]) for name, table in perimeter_sheets(split_by_perimeter(_entries("XX001", "nx000"), ["xx001"]))}

    assert keys["APAC_PNL"] == ["0|1"] and keys["HO_PNL"] == ["1|1"] and keys["Other_Entities"] == []


def test_without_classification_column_the_two_perimeter_sheets_are_kept_whole(warnings):
    keys = _keys(_entries("NX000", "PA868", "XX001").drop(columns=["PCI_Classification"]))

    assert keys == {"APAC": ["1|1"], "HO": ["0|1"], "Account_Typology_Missing": [], "Other_Entities": ["2|1"], "Controls": []}
    assert any("non séparées en PNL / CRS" in warning for warning in warnings)


def test_a_fallback_sheet_whose_column_is_absent_is_not_produced(warnings):
    keys = _keys(_entries("NX000", "PA868").drop(columns=["Account_Typology"]))

    assert list(keys) == [name for name in SHEETS if name != "Account_Typology_Missing"]
    assert keys["APAC_PNL"] == ["1|1"] and keys["HO_PNL"] == ["0|1"]
    assert warnings == ["périmètres : colonne Account_Typology absente, feuille Account_Typology_Missing non produite"]


def _workbook(tmp_path, frame: pd.DataFrame) -> tuple[dict[str, list[tuple]], dict[str, str]]:
    outputs = write_perimeter_outputs(
        frame, apac_entities=["PA868"], run_dir=tmp_path, control_id="manual_entries_categorization", timestamp="20251001_120000"
    )
    workbook = load_workbook(outputs["perimeters_path"], read_only=True)
    return {name: list(workbook[name].iter_rows(values_only=True)) for name in workbook.sheetnames}, outputs


def _column(rows: list[tuple], name: str) -> list:
    return [row[rows[0].index(name)] for row in rows[1:]]


def test_the_written_workbook_has_no_pa_entity_in_ho_and_keeps_every_entry(tmp_path):
    frame = _rows(
        [
            ("NX000", "PnL", "STANDARD"),
            ("PA868", "PnL", "STANDARD"),
            ("PA275", "Bilan", "STANDARD"),  # absent du paramètre : APAC par son préfixe
            ("NX278", "Hors bilan", "STANDARD"),
            ("NX000", "Bilan", "Missing"),
            ("XX001", "PnL", "STANDARD"),
            ("PA868", "Missing", "STANDARD"),
        ]
    ).assign(submacro_category=["Brokerage", "Missing", "Missing", "Missing", "Brokerage", "Brokerage", "Brokerage"])

    rows, outputs = _workbook(tmp_path, frame)

    assert list(rows) == ["Lisez_moi", "Global", *SHEETS]
    assert {name: sorted(_column(rows[name], "Entity")) for name in SHEETS} == {
        "APAC_PNL": ["PA868"],
        "HO_PNL": ["NX000"],
        "APAC_CRS": ["PA275"],
        "HO_CRS": ["NX278"],
        "Account_Typology_Missing": ["NX000"],
        "Other_Entities": ["XX001"],
        "PCI_Classification_Missing": ["PA868"],
        "Controls": ["NX278", "PA275", "PA868"],
    }
    assert rows["Other_Entities"][0][0] == "Motif" and rows["Other_Entities"][1][0].startswith("Entité ni APAC")
    # Plus d'archive CC&C de petits classeurs : seul le classeur des périmètres est produit.
    assert outputs == {"perimeters_path": str(tmp_path / "manual_entries_categorization_perimeters_20251001_120000.xlsx")}


def test_the_first_sheet_explains_every_sheet_in_plain_words_with_its_count(tmp_path):
    frame = _rows([("NX000", "PnL", "STANDARD"), ("NX000", "Bilan", "Missing"), ("XX001", "PnL", "STANDARD"), ("PA868", None, "STANDARD")])

    rows, _ = _workbook(tmp_path, frame)

    notice = rows["Lisez_moi"]
    assert notice[0] == ("Feuille", "Contenu", "Nombre d'écritures")
    assert [row[0] for row in notice[1:-1]] == ["Global", *SHEETS]
    assert all(row[1] for row in notice[1:])  # aucune feuille sans explication
    counts = {row[0]: row[2] for row in notice[1:-1]}
    assert counts == {name: len(rows[name]) - 1 for name in ["Global", *SHEETS]}
    assert sum(count for name, count in counts.items() if name not in ("Global", "Controls")) == len(frame)
    contents = {row[0]: row[1] for row in notice[1:-1]}
    assert "n'a pas été trouvé dans le référentiel des comptes" in contents["Account_Typology_Missing"]
    assert "ni APAC (code en PA) ni siège (code en NX)" in contents["Other_Entities"]
    assert "on ne sait donc pas si le compte relève du résultat ou du bilan" in contents["PCI_Classification_Missing"]
    assert "ne pas les additionner" in contents["Controls"]
    assert all("À faire :" in contents[name] for name in SHEETS[4:7])
    assert "chaque écriture figure dans une feuille et une seule" in notice[-1][1]


def test_an_empty_sheet_is_still_written_with_its_headers(tmp_path):
    rows, _ = _workbook(tmp_path, _rows([("NX000", "PnL", "STANDARD")]))

    assert list(rows) == ["Lisez_moi", "Global", *SHEETS]
    assert len(rows["APAC_CRS"]) == 1 and "Entity" in rows["APAC_CRS"][0]
    assert rows["Other_Entities"][0][0] == "Motif" and len(rows["Other_Entities"]) == 1


def test_a_global_sheet_holds_every_entry_of_the_result_in_source_order(tmp_path):
    frame = _rows(
        [
            ("NX000", "PnL", "STANDARD"),  # 0 : HO_PNL
            ("PA868", "Bilan", "STANDARD"),  # 1 : APAC_CRS
            ("XX001", "PnL", "STANDARD"),  # 2 : Other_Entities
            ("NX278", "Hors bilan", "STANDARD"),  # 3 : HO_CRS
            ("PA275", "PnL", "STANDARD"),  # 4 : APAC_PNL
            ("NX000", "PnL", "Missing"),  # 5 : Account_Typology_Missing
        ]
    ).assign(macro_category=["Fees", "Missing", "Fees", "Fees", "Fees", "Fees"])

    rows, _ = _workbook(tmp_path, frame)

    # La feuille Global suit la notice : toutes les données avant le détail par périmètre.
    assert list(rows) == ["Lisez_moi", "Global", *SHEETS]
    keys = _column(rows["Global"], "Key")
    assert keys == list(frame["Key"])  # chaque écriture du résultat, une fois, dans l'ordre du résultat
    partition = [key for name in SHEETS if name != "Controls" for key in _column(rows[name], "Key")]
    assert sorted(keys) == sorted(partition)
    # Colonnes des feuilles APAC, puis Motif : vide en périmètre, renseigné pour une écriture mise à part.
    assert rows["Global"][0] == (*rows["APAC_PNL"][0], "Motif")
    by_key = {key: dict(zip(rows["Global"][0], row, strict=True)) for key, row in zip(keys, rows["Global"][1:], strict=True)}
    assert [by_key[key]["Location"] for key in keys] == ["HO", "APAC", "Other", "HO", "APAC", "HO"]
    assert [by_key[key]["Classification_PCI"] for key in keys] == [None, "BS & Off BS", None, None, "P&L", None]
    assert [by_key[key]["Motif"] is None for key in keys] == [True, True, False, True, True, False]
    assert by_key["2|1"]["Motif"].startswith("Entité ni APAC") and by_key["5|1"]["Motif"].startswith("Compte absent")
    assert by_key["1|1"]["macro_category"] == "Missing"


def test_the_notice_counts_the_global_sheet_apart_from_the_partition(tmp_path):
    frame = _rows([("NX000", "PnL", "STANDARD"), ("PA868", "Bilan", "STANDARD"), ("XX001", "PnL", "STANDARD")])

    rows, _ = _workbook(tmp_path, frame)

    notice = {row[0]: row for row in rows["Lisez_moi"][1:-1]}
    assert list(notice) == ["Global", *SHEETS]
    assert notice["Global"][2] == len(frame)
    assert "ne pas" in notice["Global"][1] and "Motif" in notice["Global"][1]
    assert "Global" in rows["Lisez_moi"][-1][1]


def test_without_classification_column_the_global_sheet_still_holds_every_entry(tmp_path, warnings):
    rows, _ = _workbook(tmp_path, _entries("NX000", "PA868", "XX001").drop(columns=["PCI_Classification"]))

    assert list(rows)[:4] == ["Lisez_moi", "Global", "APAC", "HO"]
    assert _column(rows["Global"], "Key") == ["0|1", "1|1", "2|1"]


def test_the_run_no_longer_writes_the_cc_c_archive_of_small_workbooks(tmp_path):
    frame = _rows([("NX000", "PnL", "STANDARD"), ("PA868", "Bilan", "STANDARD")]).assign(submacro_category="Missing")

    outputs = write_perimeter_outputs(
        frame, apac_entities=["PA868"], run_dir=tmp_path, control_id="manual_entries_categorization", timestamp="20251001_120000"
    )

    assert list(outputs) == ["perimeters_path"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["manual_entries_categorization_perimeters_20251001_120000.xlsx"]
