"""Passes 1 et 2 de la catégorisation : formules du mapping évaluées par colonne.

Chaque formule est évaluée une fois par combinaison distincte des colonnes qu'elle lit, puis le
résultat est recopié sur les lignes de la combinaison. Le résultat doit rester identique, ligne pour
ligne, à l'évaluation ligne à ligne (types, vides, casse, paresse des if/and/or, erreurs).
"""

import logging
import math

import pandas as pd
import pytest

from app.main_pipeline_control.step2_data_transformation.transform import manual_entries_categorization as M
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import compile_mapping
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import ExpressionError

# Couvre if, and, or, not, =, <>, !=, <, <=, >, >=, IN (liste), &, + - * /, moins unaire,
# contains, find, in(), isempty, left, right, len, littéraux nombre/booléen et repli 'Missing'.
FORMULAS = {
    "Formula_Macro_Category": [
        "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
        "if([Flag]=1 or [Flag]=true,'Flagged',[Macro_Category])",
        "if(contains([Desc],'SWAP') and find([Desc],'s')>0,'Funding',[Macro_Category])",
        None,
        "if(not isempty([Num]) and [Num]*2-1>=19 and [Num]/2<100,'Big',[Macro_Category])",
        "if([Ccy] in ('USD','EUR') and [PCI]<>'','Market',[Macro_Category])",
        "if([PCI]!='512000' and [Entity] <= 'NX000','Low entity','Missing')",
    ],
    "Formula_Submacro_Category": [
        "if([PCI]='601000' and not([Section]<>'A12'),'Brokerage ' & left([Desc],3),[Submacro_Category])",
        None,
        "if(contains([Desc],'swap'),'Swap ' & right([Section],2) & ' ' & [Ccy],[Submacro_Category])",
        "if([Macro_Category]='Fees' and in([Ccy],'USD, GBP',','),'FX fees',[Submacro_Category])",
        "if(not isempty([Num]) and -[Num] < 0 and len([Desc])<=10,'Short',[Submacro_Category])",
        None,
        None,
    ],
}


def _cycle(values: list, size: int, step: int) -> list:
    return [values[(index * step) % len(values)] for index in range(size)]


def _frame(size: int = 600) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Key": [f"K{index % 250}" for index in range(size)],
            "PCI": _cycle(["601000", " 601000 ", "512000", "706100", "", None], size, 1),
            "Section": _cycle(["A12", "B07", "A12 ", None], size, 3),
            "Entity": _cycle(["NX000", "PA868", "NX001", "AB000"], size, 5),
            "Desc": _cycle(["swap rates", "Fees SWAP", "loan", "", None, "  sWaP  long description text"], size, 7),
            "Ccy": _cycle(["USD", "EUR", "GBP", "JPY", ""], size, 2),
            # Types mêlés : 1, 1.0 et True ne sont pas interchangeables pour l'interpréteur.
            "Num": pd.Series(_cycle([5, 10.0, 12.5, None, math.nan, 300, -4], size, 3), dtype=object),
            "Flag": pd.Series(_cycle([True, 1, 1.0, "1", None, False, 0], size, 4), dtype=object),
            "Macro_Category": _cycle(["Missing", "Missing", "", "Fees", "Missing"], size, 1),
            "Submacro_Category": _cycle(["Missing", "", "Old sub"], size, 1),
        }
    )


def _rules() -> list[dict]:
    return compile_mapping(pd.DataFrame(FORMULAS))["rules"]


def _run(monkeypatch: pytest.MonkeyPatch, frame: pd.DataFrame, *, by_column: bool) -> tuple[pd.DataFrame, dict]:
    monkeypatch.setattr(M, "_VECTORIZED_RULES_ENABLED", by_column)
    out, stats = M.apply_rules(
        {"synthese_od": frame.copy()},
        categorization_rules=_rules(),
        enable_ai_fallback=False,
        enable_ai_submacro_completion=False,
    )
    return out, stats


_CLOCK_FIELDS = {"started_at", "ended_at", "duration_s"}


def _without_clock(value):
    """Les statistiques sans horodatages ni durées, seuls champs qui varient d'un run à l'autre."""
    if isinstance(value, dict):
        return {key: _without_clock(item) for key, item in value.items() if key not in _CLOCK_FIELDS}
    if isinstance(value, list):
        return [_without_clock(item) for item in value]
    return value


def _same_result(monkeypatch: pytest.MonkeyPatch, frame: pd.DataFrame) -> pd.DataFrame:
    by_row, by_row_stats = _run(monkeypatch, frame, by_column=False)
    by_column, by_column_stats = _run(monkeypatch, frame, by_column=True)
    pd.testing.assert_frame_equal(by_column, by_row)
    assert _without_clock(by_column_stats) == _without_clock(by_row_stats)
    return by_column


def test_both_passes_give_the_row_by_row_result(monkeypatch: pytest.MonkeyPatch):
    out = _same_result(monkeypatch, _frame())
    # Le jeu exerce vraiment les deux passes, des catégories dynamiques et des conflits.
    assert {"Fees", "Flagged", "Funding", "Big", "Market", "Low entity"} & set(out["macro_category"])
    assert any(str(value).startswith("Swap ") for value in out["submacro_category"])


def test_each_formula_is_evaluated_once_per_distinct_combination(monkeypatch: pytest.MonkeyPatch):
    calls = {"count": 0}
    original = M.evaluate_expression

    def counting(*args, **kwargs):
        calls["count"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(M, "evaluate_expression", counting)
    frame = _frame(3000)
    _run(monkeypatch, frame, by_column=False)
    by_row = calls["count"]
    calls["count"] = 0
    _run(monkeypatch, frame, by_column=True)
    assert calls["count"] * 5 < by_row


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(lambda frame: frame.assign(Desc=pd.Series(["loan"] * 10 + [42] + ["loan"] * 49, dtype=object)), id="number-in-text"),
        pytest.param(lambda frame: frame.drop(columns=["Ccy"]), id="missing-column"),
        # Une cellule non hachable ne peut pas être regroupée : l'erreur reste celle du ligne à ligne.
        pytest.param(lambda frame: frame.assign(Flag=pd.Series([[1]] * 30 + [1] * 30, dtype=object)), id="unhashable-cell"),
    ],
)
def test_an_evaluation_error_is_the_row_by_row_error(monkeypatch: pytest.MonkeyPatch, broken):
    frame = broken(_frame(60))
    frame["PCI"] = "601000"
    frame["Section"] = "A12"
    errors = []
    for by_column in (False, True):
        with pytest.raises(ExpressionError) as caught:
            _run(monkeypatch, frame, by_column=by_column)
        errors.append((str(caught.value), caught.value.kind, caught.value.position))
    assert errors[0] == errors[1]


def test_a_sample_difference_falls_back_to_row_by_row_and_is_logged(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    original = M._assignment_values

    def corrupted(*args, **kwargs):
        values = original(*args, **kwargs)
        values[:] = "Corrupted"
        return values

    frame = _frame()
    expected, _ = _run(monkeypatch, frame, by_column=False)
    monkeypatch.setattr(M, "_assignment_values", corrupted)
    with caplog.at_level(logging.WARNING, logger=M.__name__):
        out, _ = _run(monkeypatch, frame, by_column=True)
    pd.testing.assert_frame_equal(out, expected)
    assert "Corrupted" not in set(out["macro_category"])
    assert any("ligne à ligne" in record.getMessage() for record in caplog.records)
