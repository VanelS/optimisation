"""Section setting: `build_analysis` end to end on a small hand-built dataset.

One section per rule path (section rule, label rule, BU5, BU3, BU2, entity only, no rule,
deactivated, non-eligible type, managers, financing, books), so a change in the transform
shows up as a changed status here.
"""

from pathlib import Path

import pandas as pd
import pytest

from app.main_pipeline_control.step2_data_transformation.transform.section_setting import (
    RULE_COLUMNS,
    SECTION_STATUS,
    build_analysis,
)

OK, KO, PENDING = "OK", "KO", "PENDING"
RULES = [rule_id for _, _, _, rule_id in RULE_COLUMNS]
STATUS_COLUMNS = {rule_id: status_col for status_col, _, _, rule_id in RULE_COLUMNS}
PLACEHOLDER = "<HORS PERIMETRE>"


def _section(code: str, **overrides) -> dict:
    row = {
        "Section": code,
        "Sub-section": code,
        "Section label": f"Label {code}",
        "Section type": "Trading",
        "Service": "CMF",
        "Operationnal responsibility": "Paris",
        "Unit manager": "GARNIER, Laurence",
        "Section manager": "DUPONT, Jean",
        "Financing": False,
        "Financing business": "",
        "Business unit 3": "",
        "Business unit 4": "",
        "Bu 5 - domain": "",
        "Accounting entity": "NX001",
        "Area": "FR",
        "Desactivated": False,
        "Comment": "",
        "Reference source": "BOOK MANAGER",
    }
    row.update(overrides)
    return row


def _sources() -> dict[str, pd.DataFrame]:
    no_manager = {"Unit manager": PLACEHOLDER, "Section manager": PLACEHOLDER}
    perimeters = pd.DataFrame(
        [
            _section("2F1", Service="CMFR", **{"Business unit 3": "Global Markets"}),
            _section("L01", Service="HP", **{"Section label": "Titre de PART xyz"}, **no_manager),
            _section("B51", **{"Bu 5 - domain": "Pole Paiements"}),
            _section("B31", Service="CMFR", **{"Business unit 3": "Global Markets"}),
            _section("U21", Service="CMFR", **{"Business unit 3": "M&A"}),
            _section("E01"),
            _section("E01", **{"Sub-section": "E01A", "Area": "US"}),
            _section("N01", Service="XYZ", **{"Accounting entity": "QQ001", "Operationnal responsibility": "Local"}),
            _section("D01", Desactivated=True),
            _section("T01", Service="HP", **{"Section type": "Technique"}, **no_manager),
            _section("M01", **{"Unit manager": "OLD, Bob", "Section manager": "UNKNOWN, Xavier"}),
            _section("F01", Service="HP", Financing=True, **{"Accounting entity": "ZZ999"}, **no_manager),
        ]
    )
    rpg_fdi = pd.DataFrame(
        [
            {"nom": "GARNIER", "prenom": "Laurence", "statut": "1", "codepays2": "FR", "Code_UO": "U1"},
            {
                "nom": "DUPONT",
                "prenom": "Jean",
                "statut": "1",
                "codepays2": "FR",
                "Code_UO": "U1",
                "hierarchiquenom": "GARNIER",
                "hierarchiqueprenom": "Laurence",
            },
            {"nom": "OLD", "prenom": "Bob", "statut": "0", "codepays2": "FR", "Code_UO": "U1"},
        ]
    )
    bu2, bu3, bu5 = (
        "eMatch - Business unit 2 - Full name",
        "eMatch - Business unit 3 - Full name",
        "eMatch - Business unit 5 - Domain name",
    )
    setting_bu = pd.DataFrame(
        [
            {bu2: "Pole BGC", "Service": "CMFR", "Mode": "CMF/CMFR"},
            {bu3: "Global Markets", "Service": "CMFR", "Mode": "CMF/CMFR"},
            {bu5: "Pole Paiements", "Service": "HP", "Comment": "HP - BU5 = Pole Paiements", "Mode": "Force"},
            {"Section": "2F1", "Service": "CMFR", "Comment": "CMFR - 2F1", "Mode": "Force"},
            {"Section label": "Titre de PART", "Service": "HP", "Comment": "HP - Titres de participations", "Mode": "Force"},
        ],
        columns=[bu2, bu3, bu5, "Section", "Section label", "Service", "Comment", "Financing Tick", "Mode"],
    )
    setting_entity = pd.DataFrame(
        [
            {"Entity": "NX", "Followed": True, "Default Comment": "", "Default Service": "CMF", "Mode": "CMF/CMFR"},
            {"Entity": "ZZ999", "Followed": False, "Default Comment": "HP - Entity not followed", "Default Service": "HP", "Mode": "Force"},
        ]
    )
    setting_type = pd.DataFrame(
        [
            {"Section type": "Technique", "Reference source": None, "Eligible": False},
            {"Section type": None, "Reference source": "eMATCH", "Eligible": False},
        ]
    )
    setting_porto = pd.DataFrame([{"Manager": "Bruna FERREIRA", "Code_UO": "SN1"}])
    return {
        "perimeters": perimeters,
        "rpg_fdi": rpg_fdi,
        "setting_bu": setting_bu,
        "setting_entity": setting_entity,
        "setting_type": setting_type,
        "setting_porto": setting_porto,
    }


@pytest.fixture(scope="module")
def result() -> pd.DataFrame:
    frame, _ = build_analysis(_sources())
    return frame.set_index("section_code")


def _statuses(result: pd.DataFrame, code: str) -> dict[str, str]:
    return {rule: result.loc[code, STATUS_COLUMNS[rule]] for rule in RULES}


def _all_ok(**overrides) -> dict[str, str]:
    return {rule: OK for rule in RULES} | overrides


# section -> (rule statuses, overall status, expected service)
EXPECTED = {
    "2F1": (_all_ok(), OK, "CMFR"),  # exact section rule
    "L01": (_all_ok(), OK, "HP"),  # section label rule
    "B51": (_all_ok(service=KO), KO, "HP"),  # BU5 rule says HP, the section is CMF
    "B31": (_all_ok(), OK, "CMFR"),  # BU3 rule
    "U21": (_all_ok(service=KO, financing=PENDING), KO, "CMF"),  # BU2 rule not read: entity default wins
    "E01": (_all_ok(books_coherency=KO), KO, "CMF"),  # entity default; one sub-section differs
    "N01": (_all_ok(service=PENDING), PENDING, ""),  # no rule matched
    "D01": (_all_ok(service=KO), KO, "HP"),  # deactivated
    "T01": (_all_ok(), OK, "HP"),  # non-eligible section type
    "M01": (_all_ok(unit_mgr=KO, section_mgr=PENDING, mgr_hierarchy=PENDING, unit_mgr_authorized=KO), KO, "CMF"),
    "F01": (_all_ok(financing=KO), KO, "HP"),  # financing tick on an HP section
}


@pytest.mark.parametrize("code", EXPECTED)
def test_rule_statuses_per_section(result, code):
    statuses, overall, service = EXPECTED[code]
    assert _statuses(result, code) == statuses
    assert result.loc[code, SECTION_STATUS] == overall
    assert result.loc[code, "service_expected"] == service


def test_one_row_per_section(result):
    assert sorted(result.index) == sorted(EXPECTED)


REAL_FILES = Path(__file__).resolve().parents[3] / "tets_data"


@pytest.mark.skipif(not (REAL_FILES / "Setting.xlsx").is_file(), reason="local UAT files not present")
def test_real_setting_workbook_has_the_columns_the_transform_reads():
    sheet = pd.read_excel(REAL_FILES / "Setting.xlsx", sheet_name="DefaultService_BU_Section")
    for column in ("eMatch - Business unit 3 - Full name", "eMatch - Business unit 5 - Domain name", "Section", "Service", "Mode"):
        assert column in sheet.columns
