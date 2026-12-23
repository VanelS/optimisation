"""Contrôles de cohérence de l'enrichissement OD (ticket NXHMD75-3185).

Le nom du validateur est ajouté à l'enrichissement, comme celui de l'opérateur. Chaque contrôle est déclaré une fois,
avec son statut : KO quand la donnée manquante peut changer le périmètre ou la catégorisation, « à vérifier » sinon.
Chaque origine d'anomalie dit qui doit agir : le métier sur ses fichiers, ou l'équipe Hermes sur le traitement.
"""

import json

import pandas as pd
import pytest
from od_origins_support import ENTRIES, frame, origins, sources

from app.config_control import COL_CONTROL_RULE, COL_CONTROL_STATUS
from app.main_pipeline_control.models.control_params import Rule
from app.main_pipeline_control.step3_process_control.rules import apply_control
from app.main_pipeline_control.step2_data_transformation.transform import (
    od_anomaly_origins,
    od_coherence_checks,
    od_data_generation,
    od_person_names,
)

#: Fichier des utilisateurs où le validateur des écritures (`vali`) ne figure pas.
WITHOUT_VALIDATOR = pd.DataFrame({"ID_Letter": ["jope"], "Operator_Name": ["Jo Pe"], "Department": ["FDI"]})


def _synthesis(**frames: pd.DataFrame) -> pd.DataFrame:
    return od_data_generation.build(sources(**frames))[0]


# ---- nom du validateur ----


def test_the_validator_name_is_found_like_the_operator_name():
    synthesis = _synthesis()

    assert list(synthesis["Operator_Name"]) == ["Jo Pe", "Jo Pe"]
    assert list(synthesis["Validator_Name"]) == ["Va Li", "Va Li"]


def test_a_validator_unknown_to_the_user_file_has_no_name():
    assert list(_synthesis(mapping_user_department=WITHOUT_VALIDATOR)["Validator_Name"]) == ["Missing", "Missing"]


def test_the_validator_is_matched_whatever_the_case_of_its_identifier():
    synthesis = _synthesis(entries_od=frame(ENTRIES, Validator_ID=["VALI", " vali "]))

    assert list(synthesis["Validator_Name"]) == ["Va Li", "Va Li"]


def test_an_entry_without_validator_has_no_validator_name():
    synthesis = _synthesis(entries_od=frame(ENTRIES, Validator_ID=["", "vali"]))

    assert list(synthesis["Validator_Name"]) == ["Missing", "Va Li"]


def test_the_directory_comes_before_the_user_file():
    directory = pd.DataFrame({"windowsaccount": ["vali"], "displayname": ["Valerie Li"]})
    synthesis = _synthesis(directory_windows=directory)

    expected = od_data_generation._normalize_displayname(pd.Series(["Valerie Li"])).iloc[0]
    assert list(synthesis["Validator_Name"]) == [expected, expected]
    assert expected != "Va Li"


def test_names_keep_the_first_source_that_answers():
    identifiers = pd.Series(["a", "B", "c", ""])
    found = od_person_names.names(identifiers, [{"a": "Ann"}, {"a": "Other", "b": "Bob"}], default="Missing")

    assert list(found) == ["Ann", "Bob", "Missing", "Missing"]


# ---- origine des noms manquants ----


def test_a_missing_validator_name_points_at_the_user_file():
    found = origins(sources(mapping_user_department=WITHOUT_VALIDATOR))["Validator_Name"]

    (origin,) = found["origins"]
    assert (origin["code"], origin["source"], origin["key_column"]) == ("key_absent", "mapping_user_department", "Validator_ID")
    assert origin["values"] == [{"value": "vali", "n_rows": 2}]


def test_a_missing_operator_name_points_at_the_user_file():
    found = origins(
        sources(mapping_user_department=pd.DataFrame({"ID_Letter": ["vali"], "Operator_Name": ["Va Li"], "Department": ["FDI"]}))
    )

    (origin,) = found["Operator_Name"]["origins"]
    assert (origin["code"], origin["source"], origin["values"]) == (
        "key_absent",
        "mapping_user_department",
        [{"value": "jope", "n_rows": 2}],
    )


def test_an_empty_validator_points_at_the_entries_file():
    found = origins(sources(entries_od=frame(ENTRIES, Validator_ID=["", "vali"])))

    (origin,) = found["Validator_Name"]["origins"]
    assert (origin["code"], origin["source"], origin["source_column"]) == ("key_empty", "entries_od", "Validator_ID")


# ---- qui doit agir ----


def test_every_origin_names_who_acts():
    assert set(od_anomaly_origins.ACTORS) == set(od_anomaly_origins.ORIGIN_LABELS)
    # Un fichier à compléter : le métier. Un manque né du traitement : l'équipe Hermes. Une donnée présente : à vérifier.
    assert od_anomaly_origins.ACTORS[od_anomaly_origins.KEY_ABSENT] == "business"
    assert od_anomaly_origins.ACTORS[od_anomaly_origins.KEY_FORMAT] == "pipeline"
    assert od_anomaly_origins.ACTORS[od_anomaly_origins.PROCESSING_RULE] == "pipeline"
    assert od_anomaly_origins.ACTORS[od_anomaly_origins.UNEXPLAINED] == "pipeline"
    assert od_anomaly_origins.ACTORS[od_anomaly_origins.BUSINESS_VALUE] == "review"
    assert od_anomaly_origins.ACTORS[od_anomaly_origins.SAME_OPERATOR] == "review"


def test_the_summary_and_the_detail_carry_who_acts():
    data = sources(mapping_user_department=WITHOUT_VALIDATOR)
    summary, detail = od_anomaly_origins.diagnose(od_data_generation.build(data)[0], data)

    assert summary["columns"]["Validator_Name"]["origins"][0]["actor"] == "business"
    assert "Actor" in od_anomaly_origins.DETAIL_COLUMNS
    assert set(detail["Actor"]) == {"métier"}


# ---- les contrôles déclarés ----

BLOCKING = {
    "pci_missing",
    "typology_missing",
    "department_missing",
    "bu_missing",
    "section_not_t",
    "entry_type_missing",
    "pci_exclusion_missing",
}
TO_REVIEW = {"typology_not_standard", "operator_name_missing", "validator_name_missing", "four_eyes", "app_description_missing"}


def test_the_checks_are_classified_as_decided():
    by_status = {status: {check.key for check in od_coherence_checks.CHECKS if check.status == status} for status in ("ko", "pending")}

    assert by_status == {"ko": BLOCKING, "pending": TO_REVIEW}


def test_a_clean_run_has_no_blocking_check():
    summary = od_coherence_checks.summary(_synthesis())

    assert {row["key"] for row in summary} == BLOCKING | TO_REVIEW
    assert [row for row in summary if row["n_rows"]] == []
    json.dumps(summary)


def test_the_summary_counts_the_rows_of_each_check():
    counts = {row["key"]: row["n_rows"] for row in od_coherence_checks.summary(_synthesis(mapping_user_department=WITHOUT_VALIDATOR))}

    # Le validateur ne figure pas dans le fichier des utilisateurs : il n'a pas de nom sur les deux écritures.
    assert counts["validator_name_missing"] == 2
    assert counts["operator_name_missing"] == 0
    assert counts["pci_missing"] == 0


def test_a_known_typology_that_is_not_standard_is_to_review_and_a_missing_one_blocks():
    known = pd.DataFrame({"Account_Typology": ["STANDARD", "OTHER", "Missing", " other "]})
    by_key = {check.key: check for check in od_coherence_checks.CHECKS}

    assert list(od_coherence_checks.mask(by_key["typology_not_standard"], known)) == [False, True, False, True]
    assert list(od_coherence_checks.mask(by_key["typology_missing"], known)) == [False, False, True, False]


def test_four_eyes_flags_an_entry_validated_by_nobody_or_by_its_operator():
    rows = pd.DataFrame({"Operator_ID": ["jope", "jope", "jope", "batch", ""], "Validator_ID": ["vali", "", "jope", "", ""]})
    by_key = {check.key: check for check in od_coherence_checks.CHECKS}

    assert list(od_coherence_checks.mask(by_key["four_eyes"], rows)) == [False, True, True, False, False]


def test_a_check_whose_column_is_absent_is_skipped():
    by_key = {check.key: check for check in od_coherence_checks.CHECKS}

    assert od_coherence_checks.mask(by_key["bu_missing"], pd.DataFrame({"Other": ["x"]})) is None
    assert od_coherence_checks.summary(pd.DataFrame({"Other": ["x"]})) == []


def test_the_recommended_rules_are_valid_rules_of_a_control_with_blocking_ones_first():
    rules = od_coherence_checks.recommended_rules()

    names = [Rule(**rule).name for rule in rules]
    assert len(set(names)) == len(names)
    # Les règles d'un contrôle se suivent et portent sa clé ; les contrôles gardent leur ordre.
    keys = [check.key for check in od_coherence_checks.CHECKS]
    owners = [next(key for key in sorted(keys, key=len, reverse=True) if name.startswith(key)) for name in names]
    assert list(dict.fromkeys(owners)) == keys
    statuses = [rule["status"] for rule in rules]
    assert statuses == sorted(statuses, key=lambda status: status != "ko"), "le premier statut qui matche gagne : les KO d'abord"


#: Une écriture saine, puis ce qu'il faut y changer pour qu'un seul contrôle la retienne.
_HEALTHY = {
    "PCI_Classification": "PnL",
    "Account_Typology": "STANDARD",
    "Department": "FDI",
    "BU3_BU5_ShortName": "BU3",
    "Section_T_NT": "T",
    "Entry_Type": "Manu.",
    "Is_PCI_Excluded": "False",
    "Operator_Name": "Jo Pe",
    "Validator_Name": "Va Li",
    "Operator_ID": "jope",
    "Validator_ID": "vali",
    "Management_Application_Description": "Appli",
}
_ONE_GAP = {
    "pci_missing": {"PCI_Classification": "Missing"},
    "typology_missing": {"Account_Typology": "Missing"},
    "department_missing": {"Department": "Missing"},
    "bu_missing": {"BU3_BU5_ShortName": "Missing"},
    "section_not_t": {"Section_T_NT": "Missing"},
    "entry_type_missing": {"Entry_Type": "Missing"},
    "pci_exclusion_missing": {"Is_PCI_Excluded": "Missing"},
    "typology_not_standard": {"Account_Typology": "TECHNIQUE"},
    "operator_name_missing": {"Operator_Name": "Missing"},
    "validator_name_missing": {"Validator_Name": "Missing"},
    "four_eyes": {"Validator_ID": "jope"},
    "app_description_missing": {"Management_Application_Description": "Missing"},
}


def _judged(rows: pd.DataFrame) -> pd.DataFrame:
    """Les écritures jugées par le vrai juge, avec les règles recommandées pour la définition du contrôle."""
    return apply_control(rows, identity_columns=["Key"], rules=od_coherence_checks.recommended_rules())


def test_every_check_has_a_case_that_fires_it_alone():
    assert set(_ONE_GAP) == {check.key for check in od_coherence_checks.CHECKS}


@pytest.mark.parametrize("check", od_coherence_checks.CHECKS, ids=lambda check: check.key)
def test_the_judge_gives_each_check_its_status_with_the_recommended_rules(check):
    """Critère du ticket : un KO sur chaque contrôle bloquant, jamais de KO pour un contrôle « à vérifier » seul."""
    rows = pd.DataFrame([{"Key": "sain", **_HEALTHY}, {"Key": "ecart", **_HEALTHY, **_ONE_GAP[check.key]}])

    judged = _judged(rows)

    assert list(judged[COL_CONTROL_STATUS]) == ["ok", check.status]
    assert judged[COL_CONTROL_RULE].iloc[1].startswith(check.key)
    # Le décompte annoncé par l'enrichissement est celui que le juge trouve.
    counted = {row["key"]: row["n_rows"] for row in od_coherence_checks.summary(rows)}
    assert counted == {other.key: int(other.key == check.key) for other in od_coherence_checks.CHECKS}


@pytest.mark.parametrize(
    ("column", "values"),
    [
        ("Account_Typology", ["STANDARD", "standard", " Standard ", "TECHNIQUE", "Missing", "", None]),
        ("Validator_ID", ["vali", "", None, "jope", " JOPE "]),
        ("Section_T_NT", ["T", "NT", "Missing", "", " T "]),
        ("PCI_Classification", ["PnL", "Missing", " Missing ", "", None]),
    ],
)
def test_the_checks_and_the_recommended_rules_agree_on_untidy_values(column, values):
    """Casse, espaces, vide : le décompte annoncé et le statut jugé ne doivent pas diverger sur une même écriture."""
    rows = pd.DataFrame([{"Key": f"k{i}", **_HEALTHY, column: value} for i, value in enumerate(values)])
    judged = _judged(rows)

    for check in od_coherence_checks.CHECKS:
        if column not in check.columns:
            continue
        announced = list(od_coherence_checks.mask(check, rows))
        found = [str(rule).startswith(check.key) for rule in judged[COL_CONTROL_RULE]]
        assert announced == found, (check.key, values)


def test_four_eyes_leaves_out_the_entries_without_a_human_operator_for_the_judge_too():
    """Le juge, avec les règles recommandées, ne retient pas un traitement automatique sans validateur."""
    cases = [("jope", "vali"), ("jope", ""), ("jope", None), ("jope", "jope"), ("batch", ""), ("", ""), (None, None), (" ", "")]
    rows = pd.DataFrame(
        [{"Key": f"k{i}", **_HEALTHY, "Operator_ID": operator, "Validator_ID": validator} for i, (operator, validator) in enumerate(cases)]
    )

    judged = _judged(rows)

    assert list(judged[COL_CONTROL_STATUS]) == ["ok", "pending", "pending", "pending", "ok", "ok", "ok", "ok"]
    assert list(judged[COL_CONTROL_RULE])[1:4] == ["four_eyes_empty_validator", "four_eyes_no_validator", "four_eyes_same_person"]


def test_build_reports_its_coherence_checks():
    _synthesis_frame, stats = od_data_generation.build(sources())

    assert {row["key"] for row in stats["coherence_checks"]} == BLOCKING | TO_REVIEW


@pytest.mark.parametrize("column", ["Operator_Name", "Validator_Name"])
def test_a_name_column_never_changes_the_perimeter(column):
    with_names = _synthesis()
    without = _synthesis(mapping_user_department=WITHOUT_VALIDATOR)

    assert len(with_names) == len(without) and column in without.columns
