"""Origine des anomalies, colonne enrichie par colonne enrichie, sur la synthèse que rend le traitement OD.

Chaque test part d'un jeu de sources sans anomalie et y change une seule chose.
"""

import pandas as pd
import pytest
from od_origins_support import ACCOUNTS, ENTRIES, PERIMETERS, diagnosis, frame, only, origins, sources

from app.main_pipeline_control.step2_data_transformation.transform import od_anomaly_origins as codes
from app.main_pipeline_control.step2_data_transformation.transform import od_data_generation


def _entries(**columns: list[str]) -> dict[str, pd.DataFrame]:
    return sources(entries_od=frame(ENTRIES, **columns))


def _facts(origin: dict) -> tuple:
    return origin["code"], origin["source"], origin["source_column"], origin["n_rows"], [value["value"] for value in origin["values"]]


def test_a_clean_run_has_no_origin():
    assert origins(sources()) == {}


# --- type d'entrée, description d'application -------------------------------------------------------------------------


def test_entry_type_an_empty_application_comes_from_the_entries():
    found = origins(_entries(Accounting_Application=["", "SAP"]))

    assert _facts(only(found, "Entry_Type")) == (codes.KEY_EMPTY, "entries_od", "Accounting_Application", 1, [])


def test_entry_type_an_application_missing_from_the_mapping():
    found = origins(_entries(Accounting_Application=["XXX", "SAP"]))

    assert _facts(only(found, "Entry_Type")) == (codes.KEY_ABSENT, "mapping_app_passage", "Accounting_Application", 1, ["XXX"])


def test_entry_type_left_empty_in_the_mapping():
    mapping = pd.DataFrame({"Accounting_Application": ["SAP"], "Writing_Output_Typology": ["W"], "Entry_Type": [""]})

    found = origins(sources(mapping_app_passage=mapping))

    assert _facts(only(found, "Entry_Type")) == (codes.VALUE_EMPTY, "mapping_app_passage", "Entry_Type", 2, ["SAP"])


def test_application_description_an_application_missing_from_the_mapping():
    found = origins(_entries(Management_Application=["ZZZ", "MGT"]))

    origin = only(found, "Management_Application_Description")
    assert _facts(origin) == (codes.KEY_ABSENT, "mapping_app_description", "Management_Application", 1, ["ZZZ"])


# --- département ------------------------------------------------------------------------------------------------------


def test_department_an_operator_missing_from_the_mapping():
    found = origins(_entries(Operator_ID=["zzzz", "jope"]))

    origin = only(found, "Department")
    assert _facts(origin) == (codes.KEY_ABSENT, "mapping_user_department", "ID_Letter", 1, ["zzzz"])
    assert origin["key_column"] == "Operator_ID"


def test_department_left_empty_in_the_mapping():
    users = pd.DataFrame({"ID_Letter": ["jope"], "Operator_Name": ["Jo Pe"], "Department": [""]})

    found = origins(sources(mapping_user_department=users))

    assert _facts(only(found, "Department")) == (codes.VALUE_EMPTY, "mapping_user_department", "Department", 2, ["jope"])


def test_department_is_only_examined_for_manual_entries():
    """Une écriture non manuelle prend son application de gestion pour département : rien à chercher."""
    passage = pd.DataFrame({"Accounting_Application": ["SAP"], "Writing_Output_Typology": ["W"], "Entry_Type": ["Semi"]})

    found = origins(sources(mapping_app_passage=passage, entries_od=frame(ENTRIES, Operator_ID=["zzzz", "yyyy"])))

    assert "Department" not in found


# --- compte (PCI) -----------------------------------------------------------------------------------------------------


def test_pci_an_account_missing_from_both_files_is_absent_from_accounts():
    found = origins(_entries(PCI=["999999", "702000"]))

    for column in ("PCI_Classification", "Is_PCI_Excluded", "Account_Typology"):
        assert _facts(only(found, column)) == (codes.KEY_ABSENT, "accounts", "Code", 1, ["999999"]), column


def test_pci_a_566_account_has_no_default_by_a_rule_of_the_transform():
    data = sources(entries_od=frame(ENTRIES, PCI=["566000", "702000"]), accounts=frame(ACCOUNTS, Code=["566000", "702000"]))

    found = origins(data)

    for column in ("PCI_Classification", "Is_PCI_Excluded"):
        origin = only(found, column)
        assert _facts(origin) == (codes.PROCESSING_RULE, "mapping_pci_exception", column, 1, ["566000"]), column
        assert origin["rule"] == "pci_566"
    assert "Account_Typology" not in found


def test_pci_an_account_that_does_not_start_with_a_digit():
    data = sources(entries_od=frame(ENTRIES, PCI=["A12345", "702000"]), accounts=frame(ACCOUNTS, Code=["A12345", "702000"]))

    found = origins(data)

    origin = only(found, "PCI_Classification")
    assert (origin["code"], origin["rule"], origin["source_column"]) == (codes.PROCESSING_RULE, "pci_not_numeric", "PCI_Classification")
    assert "Is_PCI_Excluded" not in found


def test_pci_an_account_written_differently_is_a_format_gap():
    found = origins(_entries(PCI=[" 601000", "702000"]))

    assert _facts(only(found, "PCI_Classification")) == (codes.KEY_FORMAT, "accounts", "Code", 1, ["601000"])


def test_pci_exclusion_the_ift_rule_of_the_transform():
    found = origins(_entries(PCI_Description=["IFT En-cours/Emprunt 3M", "Autres"]))

    origin = only(found, "Is_PCI_Excluded")
    assert _facts(origin) == (codes.PROCESSING_RULE, "mapping_pci_exception", "Exception_root_cause", 1, ["601000"])
    assert origin["rule"] == "ift_outstanding"
    assert "PCI_Classification" not in found


def test_account_typology_a_non_standard_account_is_a_finding():
    found = origins(sources(accounts=pd.DataFrame({"Code": ["601000", "702000"], "Accounts type": ["TECHNIQUE", "STANDARD"]})))

    origin = only(found, "Account_Typology")
    assert (origin["code"], origin["source"], origin["source_column"]) == (codes.BUSINESS_VALUE, "accounts", "Accounts type")
    assert origin["values"] == [{"value": "601000", "n_rows": 1, "found": "TECHNIQUE"}]


def test_account_typology_left_empty_in_accounts():
    found = origins(sources(accounts=pd.DataFrame({"Code": ["601000", "702000"], "Accounts type": ["", "STANDARD"]})))

    assert _facts(only(found, "Account_Typology")) == (codes.VALUE_EMPTY, "accounts", "Accounts type", 1, ["601000"])


# --- section, BU ------------------------------------------------------------------------------------------------------


def test_section_unknown_of_the_perimeters():
    found = origins(_entries(Activity=["XXZ99", "XXB07"]))

    origin = only(found, "Section_T_NT")
    assert _facts(origin) == (codes.KEY_ABSENT, "perimeters", "Section", 1, ["Z99"])
    assert origin["key_column"] == "Section"
    # Constat sur le traitement : sans section connue, la BU reste vide (pas « Missing »), le contrôle BU ne dit rien.
    assert "BU3_BU5_ShortName" not in found


def test_section_without_a_service_in_the_perimeters():
    found = origins(sources(perimeters=frame(PERIMETERS, Service=["", "CMF"])))

    assert _facts(only(found, "Section_T_NT")) == (codes.VALUE_EMPTY, "perimeters", "Service", 1, ["A12"])


def test_section_an_empty_activity_comes_from_the_entries():
    found = origins(_entries(Activity=["", "XXB07"]))

    origin = only(found, "Section_T_NT")
    assert _facts(origin) == (codes.KEY_EMPTY, "entries_od", "Activity", 1, [])
    assert origin["key_column"] == "Activity"


def test_bu_missing_from_the_aggregation_mapping():
    found = origins(sources(perimeters=frame(PERIMETERS, **{"Bu 5 - domain": ["Credit", "Rates"]})))

    origin = only(found, "BU3_BU5_ShortName")
    assert _facts(origin) == (codes.KEY_ABSENT, "mapping_bu_agr", "BU3_BU5_FullName", 1, ["Credit"])
    assert origin["key_column"] == "BU3_BU5"


def test_bu_left_empty_in_the_perimeters():
    perimeters = frame(PERIMETERS, **{"Business unit 3": ["Global Markets", ""], "Bu 5 - domain": ["", "Rates"]})

    found = origins(sources(perimeters=perimeters))

    by_column = {origin["source_column"]: origin for origin in found["BU3_BU5_ShortName"]["origins"]}
    assert set(by_column) == {"Bu 5 - domain", "Business unit 3"}
    under_global_markets = by_column["Bu 5 - domain"]
    assert (under_global_markets["code"], under_global_markets["source"], under_global_markets["key_column"]) == (
        codes.VALUE_EMPTY,
        "perimeters",
        "Section",
    )
    assert under_global_markets["values"] == [{"value": "A12", "n_rows": 1}]
    assert by_column["Business unit 3"]["values"] == [{"value": "B07", "n_rows": 1}]


def test_bu_short_name_left_empty_in_the_mapping():
    mapping = pd.DataFrame({"BU3_BU5_FullName": ["Rates"], "BU3_BU5_ShortName": [""]})

    found = origins(sources(mapping_bu_agr=mapping))

    assert _facts(only(found, "BU3_BU5_ShortName")) == (codes.VALUE_EMPTY, "mapping_bu_agr", "BU3_BU5_ShortName", 2, ["Rates"])


# --- quatre yeux ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("validator", "code"), [("", codes.VALIDATOR_EMPTY), ("jope", codes.SAME_OPERATOR)])
def test_four_eyes_an_entry_validated_by_nobody_or_by_its_operator(validator: str, code: str):
    found = origins(_entries(Validator_ID=[validator, "vali"]))

    assert _facts(only(found, "Validator_ID")) == (code, "entries_od", "Validator_ID", 1, ["jope"])


# --- fichiers réels incomplets, fichier de détail ---------------------------------------------------------------------


def test_missing_optional_columns_skip_what_cannot_be_read_without_error():
    """Pas de libellé de compte, pas de sous-section, exceptions réduites au compte : le diagnostic tient."""
    data = sources(
        entries_od=frame({name: values for name, values in ENTRIES.items() if name != "PCI_Description"}, PCI=["999999", "702000"]),
        perimeters=frame({name: values for name, values in PERIMETERS.items() if name != "Sub-section"}),
        mapping_pci_exception=pd.DataFrame({"PCI": []}),
    )

    found = origins(data)

    assert only(found, "PCI_Classification")["code"] == codes.KEY_ABSENT


def test_a_source_or_a_column_the_diagnosis_needs_is_missing():
    """Sans le fichier ou la colonne de référence, la colonne contrôlée est sautée : pas d'origine inventée."""
    data = _entries(PCI=["999999", "702000"], Accounting_Application=["XXX", "SAP"])
    synthesis, _stats = od_data_generation.build(data)
    partial = {name: table for name, table in data.items() if name != "accounts"}
    partial["mapping_app_passage"] = partial["mapping_app_passage"].drop(columns="Entry_Type")

    summary, _detail = codes.diagnose(synthesis, partial)

    assert not {"PCI_Classification", "Is_PCI_Excluded", "Account_Typology", "Entry_Type"} & set(summary["columns"])


def test_the_detail_file_lists_what_to_fix_by_source():
    _summary, detail = diagnosis(_entries(PCI=["999999", "702000"], Accounting_Application=["XXX", "SAP"]))

    listed = {(row.Source, row.Controlled_Column, row.Value, row.Nb_Entries) for row in detail.itertuples()}
    assert listed == {
        ("accounts", "Account_Typology", "999999", 1),
        ("accounts", "Is_PCI_Excluded", "999999", 1),
        ("accounts", "PCI_Classification", "999999", 1),
        ("mapping_app_passage", "Entry_Type", "XXX", 1),
    }
    assert list(detail["Source"]) == sorted(detail["Source"])
