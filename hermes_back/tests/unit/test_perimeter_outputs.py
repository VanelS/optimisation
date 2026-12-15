"""Répartition des écritures manuelles entre les feuilles APAC et HO du classeur de périmètres."""

import pandas as pd
from openpyxl import load_workbook

from app.main_pipeline_control.step4_action.postprocess import perimeter_outputs
from app.main_pipeline_control.step4_action.postprocess.perimeter_outputs import split_by_perimeter, write_perimeter_outputs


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


def test_the_written_workbook_has_no_pa_entity_in_the_ho_sheet(tmp_path):
    outputs = write_perimeter_outputs(
        _entries("NX000", "PA868", "PA275", "NX278").assign(submacro_category=["Brokerage", "Missing", "Missing", "Missing"]),
        apac_entities=["PA868"],
        run_dir=tmp_path,
        control_id="manual_entries_categorization",
        timestamp="20251001_120000",
    )

    workbook = load_workbook(outputs["perimeters_path"], read_only=True)
    sheets = {name: [row for row in workbook[name].iter_rows(values_only=True)] for name in ("APAC", "HO")}
    column = sheets["HO"][0].index("Entity")
    assert sorted(row[column] for row in sheets["HO"][1:]) == ["NX000", "NX278"]
    assert sorted(row[sheets["APAC"][0].index("Entity")] for row in sheets["APAC"][1:]) == ["PA275", "PA868"]
    # La distribution CC&C suit le même périmètre : le classeur de PA275 est nommé APAC, pas HO.
    import zipfile

    names = zipfile.ZipFile(outputs["cc_c_distribution_path"]).namelist()
    assert sorted(names) == ["TO_CATEGORIZE_PL_Operateur_APAC.xlsx", "TO_CATEGORIZE_PL_Operateur_HO.xlsx"]
