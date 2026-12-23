"""Étapes choisies de la catégorisation et priorité entre elles (ticket NXHMD75-3185).

Sans sélection (`steps=None`) le moteur garde son comportement historique. Avec une sélection : seule la passe 1 est
imposée, une étape décochée ne tourne pas, chaque étape retire ses lignes du périmètre de la suivante, et la passe 2
est la seule exception : Q-1, le ML et l'IA ne la voient pas et la remplacent quand ils répondent.
"""

import pandas as pd
import pytest

from app.main_pipeline_control.step2_data_transformation.transform import categorization_steps as steps_module
from app.main_pipeline_control.step2_data_transformation.transform import manual_entries_categorization as M
from app.main_pipeline_control.step2_data_transformation.transform.categorization_steps import (
    DEFAULT,
    ORDER,
    StepSelection,
    StepSelectionError,
    parse,
)

RULES = [
    {"rule_id": 1, "macro_category": "M1", "submacro_category": "S1", "conditions": [{"column": "Journal", "op": "eq", "value": "A"}]},
    {
        "rule_id": 2,
        "macro_category": "P2",
        "submacro_category": "Missing",
        "macro_only": True,
        "conditions": [{"column": "Journal", "op": "eq", "value": "B"}],
    },
    {
        "rule_id": 3,
        "macro_category": "P2c",
        "submacro_category": "Missing",
        "macro_only": True,
        "conditions": [{"column": "Journal", "op": "eq", "value": "C"}],
    },
]


def _frame() -> pd.DataFrame:
    """Quatre écritures : passe 1, passe 2 puis Q-1, passe 2 seule, aucune règle mais une catégorie déjà présente."""
    return pd.DataFrame(
        {
            "Key": ["K0", "K1", "K2", "K3"],
            "Journal": ["A", "B", "C", "D"],
            "AlternativeKey": ["kA", "kB", "kC", "kD"],
            "Macro_Category": ["Missing", "Missing", "Missing", "Old"],
            "Submacro_Category": ["Missing", "Missing", "Missing", "OldS"],
        }
    )


def _history() -> pd.DataFrame:
    """Historique Q-1 : il connaît la ligne de la passe 1 (kA) et une ligne de la passe 2 (kB)."""
    return pd.DataFrame(
        {
            "AlternativeKey": ["kA", "kB"],
            "Macro_Category_Q1": ["QM", "QM"],
            "Submacro_Category_Q1": ["QS", "QS"],
        }
    )


def _run(steps) -> tuple[pd.DataFrame, dict]:
    return M.apply_rules(
        {"synthese_od": _frame(), "synthese_od_q1": _history()},
        categorization_rules=RULES,
        enable_ai_fallback=False,
        enable_ai_submacro_completion=False,
        steps=steps,
    )


def _pairs(out: pd.DataFrame) -> list[tuple[str, str]]:
    return list(zip(out["macro_category"], out["submacro_category"], strict=True))


# ---- la sélection ----


def test_no_selection_means_the_historical_behaviour():
    assert parse(None) is None


def test_an_empty_selection_keeps_pass_one_only():
    assert parse({}) == DEFAULT
    assert DEFAULT.as_dict() == {
        "rules_pass1": True,
        "rules_pass2": False,
        "q1": False,
        "ml": False,
        "ai": False,
        "preexisting": False,
    }
    assert list(DEFAULT.as_dict()) == list(ORDER)


def test_a_selection_is_read_from_its_booleans():
    assert parse({"rules_pass1": True, "rules_pass2": True, "ai": True}) == StepSelection(rules_pass2=True, ai=True)
    assert parse(StepSelection(q1=True)) == StepSelection(q1=True)


def test_pass_one_cannot_be_unchecked():
    with pytest.raises(StepSelectionError, match="passe 1"):
        parse({"rules_pass1": False})


@pytest.mark.parametrize("value", [{"unknown": True}, {"q1": "yes"}, {"ai": 1}, ["q1"], "q1"])
def test_an_invalid_selection_is_refused(value):
    with pytest.raises(StepSelectionError):
        parse(value)


def test_the_module_names_the_six_steps_in_their_order():
    assert steps_module.ORDER == ("rules_pass1", "rules_pass2", "q1", "ml", "ai", "preexisting")


# ---- le moteur ----


def test_by_default_only_pass_one_runs():
    out, metrics = _run({})
    assert _pairs(out) == [("M1", "S1"), ("Missing", "Missing"), ("Missing", "Missing"), ("Missing", "Missing")]
    assert metrics["campaign_summary"]["step_selection"] == DEFAULT.as_dict()


def test_an_unchecked_preexisting_step_leaves_the_row_missing_and_keeps_the_original_readable():
    out, _ = _run({})
    assert _pairs(out)[3] == ("Missing", "Missing")
    assert out["preexisting_macro_category"].iloc[3] == "Old"
    assert out["preexisting_submacro_category"].iloc[3] == "OldS"


def test_a_checked_preexisting_step_takes_the_category_of_the_file_as_a_last_resort():
    out, _ = _run({"preexisting": True})
    assert _pairs(out) == [("M1", "S1"), ("Missing", "Missing"), ("Missing", "Missing"), ("Old", "OldS")]
    assert out["macro_resolved_by"].iloc[3] == "PREEXISTING"


def test_pass_two_runs_only_when_checked():
    out, _ = _run({"rules_pass2": True})
    assert _pairs(out) == [("M1", "S1"), ("P2", "Missing"), ("P2c", "Missing"), ("Missing", "Missing")]
    assert list(out["macro_resolved_by"])[:3] == ["RULES_1", "RULES_2", "RULES_2"]
    assert list(out["rule_id"].astype("Int64"))[:3] == [1, 2, 3]


def test_q1_runs_without_pass_two():
    out, _ = _run({"q1": True})
    assert _pairs(out) == [("M1", "S1"), ("QM", "QS"), ("Missing", "Missing"), ("Missing", "Missing")]


def test_q1_replaces_pass_two_and_the_replacement_is_shown():
    out, metrics = _run({"rules_pass2": True, "q1": True})
    # La passe 1 garde sa ligne alors que l'historique la connaît ; Q-1 reprend la ligne de la passe 2.
    assert _pairs(out) == [("M1", "S1"), ("QM", "QS"), ("P2c", "Missing"), ("Missing", "Missing")]
    assert list(out["pass2_macro"]) == ["Missing", "P2", "P2c", "Missing"]
    assert list(out["pass2_replaced_by"]) == ["", "Q1", "", ""]
    assert list(out["macro_resolved_by"]) == ["RULES_1", "Q1", "RULES_2", "NONE"]
    assert out["categorization_source"].iloc[1] == "Q1"
    pass2 = next(step for step in metrics["campaign_summary"]["steps"] if step["id"] == "rules_pass2")
    assert pass2["details"]["proposed"] == 2
    assert pass2["details"]["kept"] == 1
    assert pass2["details"]["replaced"] == {"Q1": 1}


def test_the_summary_stays_consistent_with_a_selection():
    for selection in ({}, {"rules_pass2": True}, {"rules_pass2": True, "q1": True, "preexisting": True}):
        _, metrics = _run(selection)
        failed = [check for check in metrics["campaign_summary"]["checks"] if not check["ok"]]
        assert failed == [], selection


def test_the_steps_keep_their_order_in_the_summary():
    _, metrics = _run({"rules_pass2": True, "q1": True, "preexisting": True})
    assert [step["id"] for step in metrics["campaign_summary"]["steps"]] == ["rules_pass1", "rules_pass2", "q1", "ai", "preexisting"]


def test_each_step_of_the_summary_says_whether_it_was_selected():
    _, metrics = _run({"q1": True})
    selected = {step["id"]: step["details"]["selected"] for step in metrics["campaign_summary"]["steps"]}
    assert selected == {"rules_pass1": True, "rules_pass2": False, "q1": True, "ai": False, "preexisting": False}


def test_without_a_selection_pass_two_still_wins_over_q1():
    out, metrics = _run(None)
    assert out["macro_category"].iloc[1] == "P2"
    assert "pass2_macro" not in out.columns
    assert "step_selection" not in metrics["campaign_summary"]
