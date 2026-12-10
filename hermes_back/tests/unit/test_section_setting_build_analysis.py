"""Section setting: `build_analysis` end to end on a small hand-built dataset.

One section per rule path (section rule, label rule, BU5, BU3, BU2, entity only, no rule,
deactivated, non-eligible type, managers, financing, books), so a change in the transform
shows up as a changed status here. U21 was KO before Ticket-2893: the BU2 rows of the
settings sheet were not read.
"""

from pathlib import Path

import pandas as pd
import pytest

from app.main_pipeline_control.step1_data_ingestion.column_aliases import normalize_columns
from app.main_pipeline_control.step2_data_transformation.transform.section_setting import (
    RULE_COLUMNS,
    SECTION_STATUS,
    build_analysis,
)
from app.main_pipeline_control.step4_action.postprocess.section_setting_excel import build_section_diagnostics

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
    "U21": (_all_ok(financing=PENDING), PENDING, "CMFR"),  # BU2 rule: no BU5 or BU3 rule matches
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


# section -> level of the rule that decided the expected service
LEVELS = {
    "2F1": "section",
    "L01": "section_label",
    "B51": "bu5",
    "B31": "bu3",
    "U21": "bu2",
    "E01": "entity_prefix",
    "N01": "",
    "D01": "desactivated",
    "T01": "section_type",
    "M01": "entity_prefix",
    "F01": "entity",
}


@pytest.mark.parametrize("code", LEVELS)
def test_level_of_the_rule_that_decided_the_service(result, code):
    assert result.loc[code, "service_rule_level"] == LEVELS[code]


def _service_diagnostic(frame: pd.DataFrame, code: str):
    diagnostic = build_section_diagnostics(frame)[code]
    return next(rule for rule in diagnostic.rules if rule.rule_id == "service")


def test_diagnostic_names_the_default_rule_and_its_level(result):
    frame = result.reset_index()
    by_bu3 = _service_diagnostic(frame, "B31")
    assert (by_bu3.is_default, by_bu3.default_level, by_bu3.expected) == (True, "bu3", "CMFR")
    by_section = _service_diagnostic(frame, "2F1")
    assert (by_section.is_default, by_section.default_level, by_section.applied_rule) == (False, "", "CMFR - 2F1")
    # A deactivated section is decided by a specific rule, not by a default one.
    assert _service_diagnostic(frame, "D01").is_default is False


def test_diagnostic_gives_an_expected_value_for_hierarchy(result):
    rules = {rule.rule_id: rule for rule in build_section_diagnostics(result.reset_index())["2F1"].rules}
    assert rules["mgr_hierarchy"].expected == "garnier laurence"
    assert rules["books_coherency"].expected == ""


def test_diagnostic_of_a_run_older_than_the_level_column(result):
    old_run = result.reset_index().drop(columns=["service_rule_level"])
    rule = _service_diagnostic(old_run, "B31")
    assert (rule.is_default, rule.default_level) == (False, "")


def test_one_row_per_section(result):
    assert sorted(result.index) == sorted(EXPECTED)


def test_business_unit_names_from_the_file_win_over_the_derived_ones():
    sources = _sources()
    perimeters = sources["perimeters"]
    perimeters["Business unit 2 name"] = ""
    perimeters["Business unit 3 name"] = ""
    # E01 has no BU3: the BU2 read from the file must decide. U21 loses its derived BU2.
    perimeters.loc[perimeters["Section"] == "E01", "Business unit 2 name"] = "Pole BGC"
    frame, _ = build_analysis(sources)
    frame = frame.set_index("section_code")
    assert frame.loc["E01", "business_unit_2_name"] == "Pole BGC"
    assert frame.loc["E01", "service_expected"] == "CMFR"
    assert frame.loc["U21", "service_expected"] == "CMF"


def test_truncated_business_unit_3_falls_back_to_its_full_name():
    sources = _sources()
    perimeters = sources["perimeters"]
    # The export cuts "Business unit 3" at 20 characters; the settings hold the full label.
    perimeters.loc[perimeters["Section"] == "B31", "Business unit 3"] = "Credit Portfolio & R"
    sources["setting_bu"].loc[1, "eMatch - Business unit 3 - Full name"] = "Credit Portfolio & Resource Management"
    frame, _ = build_analysis(sources)
    assert frame.set_index("section_code").loc["B31", "service_expected"] == "CMFR"


def test_new_perimeter_headers_are_renamed_to_the_columns_the_transform_reads():
    df = pd.DataFrame(columns=["Section", "Bu5 - domain name", "Bu6 - perimeter name", "Bu7 - sub-perimeter name"])
    assert list(normalize_columns(df).columns) == ["Section", "Domain name", "Perimeter name", "Sub-perimeter name"]


def test_book_manager_source_is_ignored():
    sources = _sources() | {"book_manager": pd.DataFrame([{"Section Code": "2F1", "Section Type": "X"}])}
    frame, _ = build_analysis(sources)
    assert not [c for c in frame.columns if c.startswith("bm_")]


REAL_FILES = Path(__file__).resolve().parents[3] / "tets_data"


@pytest.mark.skipif(not (REAL_FILES / "Setting.xlsx").is_file(), reason="local UAT files not present")
def test_real_setting_workbook_has_the_columns_the_transform_reads():
    sheet = pd.read_excel(REAL_FILES / "Setting.xlsx", sheet_name="DefaultService_BU_Section")
    for column in ("eMatch - Business unit 3 - Full name", "eMatch - Business unit 5 - Domain name", "Section", "Service", "Mode"):
        assert column in sheet.columns
