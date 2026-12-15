"""Répartition des écritures manuelles entre les feuilles APAC et HO du classeur de périmètres."""

import zipfile

import pandas as pd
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


def _classified(pairs: list[tuple[str, object]]) -> pd.DataFrame:
    frame = _entries(*[entity for entity, _ in pairs])
    frame["PCI_Classification"] = [classification for _, classification in pairs]
    return frame


def _sheet_keys(frame: pd.DataFrame) -> dict[str, list[str]]:
    return {name: list(table["Key"]) for name, table in perimeter_sheets(split_by_perimeter(frame, ["PA868"]))}


def test_each_perimeter_is_split_between_pnl_and_balance_sheet():
    frame = _classified([("NX000", "PnL"), ("NX000", "Bilan"), ("PA868", "PnL"), ("PA868", "Hors bilan"), ("NX278", " pnl ")])

    sheets = _sheet_keys(frame)

    assert list(sheets) == ["APAC_PNL", "HO_PNL", "APAC_CRS", "HO_CRS", "Controls"]
    assert sheets["APAC_PNL"] == ["2|1"] and sheets["APAC_CRS"] == ["3|1"]
    assert sheets["HO_PNL"] == ["0|1", "4|1"] and sheets["HO_CRS"] == ["1|1"]
    in_perimeters = [key for name, keys in sheets.items() if name != "Controls" for key in keys]
    assert sorted(in_perimeters) == sorted(frame["Key"])  # chaque écriture dans une feuille et une seule


def test_an_unclassified_account_goes_to_crs_and_is_reported(monkeypatch):
    warnings = []
    monkeypatch.setattr(perimeter_outputs.logger, "warning", lambda message, *args: warnings.append(message.format(*args)))
    frame = _classified([("NX000", "Missing"), ("NX000", None), ("PA868", ""), ("NX000", "PnL"), ("NX000", "Bilan")])

    sheets = _sheet_keys(frame)

    assert sheets["HO_CRS"] == ["0|1", "1|1", "4|1"] and sheets["APAC_CRS"] == ["2|1"]
    assert sheets["HO_PNL"] == ["3|1"] and sheets["APAC_PNL"] == []
    assert warnings == ["périmètres : 3 écriture(s) sans PCI_Classification (vide ou Missing) rangée(s) dans les feuilles CRS"]


def test_without_classification_column_the_two_perimeter_sheets_are_kept_whole(monkeypatch):
    warnings = []
    monkeypatch.setattr(perimeter_outputs.logger, "warning", lambda message, *args: warnings.append(message.format(*args)))

    sheets = _sheet_keys(_entries("NX000", "PA868").drop(columns=["PCI_Classification"]))

    assert sheets == {"APAC": ["1|1"], "HO": ["0|1"], "Controls": []}
    assert any("non séparées en PNL / CRS" in warning for warning in warnings)


def test_the_written_workbook_has_four_perimeter_sheets_and_no_pa_entity_in_ho(tmp_path):
    frame = _classified([("NX000", "PnL"), ("PA868", "PnL"), ("PA275", "Bilan"), ("NX278", "Hors bilan")])
    outputs = write_perimeter_outputs(
        frame.assign(submacro_category=["Brokerage", "Missing", "Missing", "Missing"]),
        apac_entities=["PA868"],
        run_dir=tmp_path,
        control_id="manual_entries_categorization",
        timestamp="20251001_120000",
    )

    workbook = load_workbook(outputs["perimeters_path"], read_only=True)
    assert workbook.sheetnames == ["APAC_PNL", "HO_PNL", "APAC_CRS", "HO_CRS", "Controls"]
    entities = {}
    for name in workbook.sheetnames:
        rows = list(workbook[name].iter_rows(values_only=True))
        entities[name] = sorted(row[rows[0].index("Entity")] for row in rows[1:])
    # PA275 n'est pas dans le paramètre : il est en APAC par son préfixe, jamais dans une feuille HO.
    assert entities == {
        "APAC_PNL": ["PA868"],
        "HO_PNL": ["NX000"],
        "APAC_CRS": ["PA275"],
        "HO_CRS": ["NX278"],
        "Controls": ["NX278", "PA275", "PA868"],
    }
    # La distribution CC&C suit les mêmes périmètres et la même règle PNL / CRS.
    names = zipfile.ZipFile(outputs["cc_c_distribution_path"]).namelist()
    assert sorted(names) == [
        "TO_CATEGORIZE_CRS_Operateur_APAC.xlsx",
        "TO_CATEGORIZE_CRS_Operateur_HO.xlsx",
        "TO_CATEGORIZE_PL_Operateur_APAC.xlsx",
    ]


def test_an_empty_perimeter_still_gets_its_sheet_with_headers(tmp_path):
    outputs = write_perimeter_outputs(
        _classified([("NX000", "PnL")]),
        apac_entities=[],
        run_dir=tmp_path,
        control_id="manual_entries_categorization",
        timestamp="20251001_120000",
    )

    workbook = load_workbook(outputs["perimeters_path"], read_only=True)
    assert workbook.sheetnames == ["APAC_PNL", "HO_PNL", "APAC_CRS", "HO_CRS", "Controls"]
    rows = list(workbook["APAC_CRS"].iter_rows(values_only=True))
    assert len(rows) == 1 and "Entity" in rows[0]
