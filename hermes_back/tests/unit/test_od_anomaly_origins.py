"""Origine des anomalies de l'enrichissement OD : le moteur qui classe une recherche sans résultat.

Un contrôle dit « PCI manquant ». Le métier doit savoir d'où vient le trou pour agir : valeur vide dans le fichier des
écritures, valeur absente du fichier de référence, valeur écrite autrement, colonne vide dans le fichier de référence.
"""

import json

import pandas as pd
import pytest

from app.main_pipeline_control.step2_data_transformation.transform import od_anomaly_origins as origins

REFERENCE = pd.DataFrame({"Code": ["601000", "702000", "SAP", "601"], "Type": ["STANDARD", "", "x", "y"]})


def _lookup(keys: list, reference: pd.DataFrame = REFERENCE, **options) -> pd.DataFrame:
    defaults = {"key_column": "Code", "value_column": "Type", "source": "accounts", "entries_column": "PCI"}
    return origins.lookup_origins(pd.Series(keys, dtype="object"), reference, **(defaults | options))


@pytest.mark.parametrize("empty", ["", "   ", None, float("nan")])
def test_an_empty_key_comes_from_the_entries_file(empty):
    found = _lookup([empty]).iloc[0]

    assert (found["code"], found["source"], found["source_column"]) == (origins.KEY_EMPTY, "entries_od", "PCI")


def test_a_key_missing_from_the_reference_is_absent():
    found = _lookup(["999"]).iloc[0]

    assert found["code"] == origins.KEY_ABSENT
    assert (found["source"], found["source_column"], found["key_column"], found["value"]) == ("accounts", "Code", "PCI", "999")


@pytest.mark.parametrize("written", [" 601000", "sap", "601000.0", "00601"])
def test_a_key_written_differently_is_a_format_gap(written: str):
    found = _lookup([written]).iloc[0]

    assert (found["code"], found["source"], found["source_column"]) == (origins.KEY_FORMAT, "accounts", "Code")


@pytest.mark.parametrize("empty", ["", None])
def test_a_found_key_with_an_empty_value_is_value_empty(empty):
    reference = pd.DataFrame({"Code": ["702000"], "Type": [empty]})

    found = _lookup(["702000"], reference).iloc[0]

    assert (found["code"], found["source"], found["source_column"]) == (origins.VALUE_EMPTY, "accounts", "Type")


def test_a_found_key_with_a_value_is_unexplained():
    assert _lookup(["601000"]).iloc[0]["code"] == origins.UNEXPLAINED


def test_a_lookup_without_a_value_column_only_tells_whether_the_key_is_known():
    found = _lookup(["601000", "999"], value_column=None)

    assert list(found["code"]) == [origins.UNEXPLAINED, origins.KEY_ABSENT]


def test_empty_or_duplicated_reference_keys_are_never_a_match():
    reference = pd.DataFrame({"Code": ["", None, "601000", "601000"], "Type": ["a", "b", "", "c"]})

    found = _lookup(["", "601000"], reference)

    assert list(found["code"]) == [origins.KEY_EMPTY, origins.VALUE_EMPTY]


def test_the_exact_match_follows_the_lookup_of_the_transform():
    """Le département se cherche en minuscules : « JOPE » trouve « jope », ce n'est pas un écart d'écriture."""
    reference = pd.DataFrame({"ID": ["jope"], "Department": [""]})

    found = origins.lookup_origins(
        pd.Series(["JOPE "]),
        reference,
        key_column="ID",
        value_column="Department",
        source="mapping_user_department",
        entries_column="Operator_ID",
        exact=lambda keys: keys.fillna("").astype(str).str.strip().str.lower(),
    ).iloc[0]

    assert found["code"] == origins.VALUE_EMPTY


def test_the_result_keeps_the_index_of_the_entries():
    keys = pd.Series(["999", "601000"], index=[12, 40])

    found = origins.lookup_origins(keys, REFERENCE, key_column="Code", value_column="Type", source="accounts", entries_column="PCI")

    assert list(found.index) == [12, 40]


def _three_origins() -> dict[str, pd.DataFrame]:
    return {"PCI_Classification": _lookup(["999", "999", "999", "888", "", "", " 601000"])}


def test_the_summary_counts_rows_and_values_biggest_first():
    summary = origins.summarize(_three_origins())

    column = summary["columns"]["PCI_Classification"]
    assert summary["version"] == 1 and column["n_rows"] == 7
    assert [(o["code"], o["n_rows"], o["n_values"]) for o in column["origins"]] == [
        (origins.KEY_ABSENT, 4, 2),
        (origins.KEY_EMPTY, 2, 0),
        (origins.KEY_FORMAT, 1, 1),
    ]
    absent = column["origins"][0]
    assert absent["values"] == [{"value": "999", "n_rows": 3}, {"value": "888", "n_rows": 1}]
    assert (absent["source"], absent["source_column"], absent["key_column"]) == ("accounts", "Code", "PCI")
    assert "rule" not in absent
    json.dumps(summary)  # des entiers Python, pas des entiers numpy


def test_the_summary_keeps_ten_values_per_origin():
    found = {"Entry_Type": _lookup([f"APP{i:02d}" for i in range(25)])}

    origin = origins.summarize(found)["columns"]["Entry_Type"]["origins"][0]

    assert (len(origin["values"]), origin["n_values"], origin["n_rows"]) == (origins.MAX_VALUES, 25, 25)


def test_the_summary_names_the_rule_of_the_transform_and_the_value_found():
    frame = _lookup(["601000", "702000"], value_column=None)
    frame.loc[0, ["code", "rule"]] = [origins.PROCESSING_RULE, "pci_566"]
    frame.loc[1, ["code", "found"]] = [origins.BUSINESS_VALUE, "TECHNIQUE"]

    by_code = {o["code"]: o for o in origins.summarize({"X": frame})["columns"]["X"]["origins"]}

    assert by_code[origins.PROCESSING_RULE]["rule"] == "pci_566"
    assert by_code[origins.BUSINESS_VALUE]["values"] == [{"value": "702000", "n_rows": 1, "found": "TECHNIQUE"}]


def test_the_detail_lists_every_value():
    detail = origins.detail({"Entry_Type": _lookup([f"APP{i:02d}" for i in range(25)] + ["APP00"])})

    assert list(detail.columns) == origins.DETAIL_COLUMNS and len(detail) == 25
    first = detail.iloc[0]
    assert (first["Controlled_Column"], first["Origin"], first["Source"], first["Value"], first["Nb_Entries"]) == (
        "Entry_Type",
        origins.KEY_ABSENT,
        "accounts",
        "APP00",
        2,
    )
    assert first["Origin_Label"] == "valeur absente du fichier de référence"
    assert detail["Nb_Entries"].sum() == 26


def test_no_anomaly_gives_an_empty_summary_and_detail():
    assert origins.summarize({}) == {"version": 1, "columns": {}}
    assert origins.summarize({"Entry_Type": _lookup([])}) == {"version": 1, "columns": {}}

    detail = origins.detail({})

    assert list(detail.columns) == origins.DETAIL_COLUMNS and detail.empty
