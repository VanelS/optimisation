"""`control_detail` (why a row is KO) is computed for all the rows of a rule at once, never row by row.

The text must stay exactly what the row-by-row computation wrote: it is shown to controllers, exported and compared
between runs. The row-by-row computation is kept as the reference (and for an index with repeated labels).
"""

import datetime

import numpy as np
import pandas as pd
import pytest

from app.main_pipeline_control.models.control_params import Rule
from app.main_pipeline_control.step3_process_control import rules as R


def _frame() -> pd.DataFrame:
    rows = 60
    return pd.DataFrame(
        {
            "Entity": (["NX001", "PA868", "NX002", None] * 15)[:rows],
            "Amount": np.array([10, -50, 0, 250, 1_000_000, 3] * 10, dtype="int64"),
            "Rate": ([1.5, np.nan, 0.0, 2.25] * 15)[:rows],
            "Label": (["Frais IFT", "En-cours/Emprunt", "", "swap 0", "0", None] * 10)[:rows],
            "Validator": (["alice", "bob", "", None, "carol", "alice"] * 10)[:rows],
            "Operator": (["alice", "carol", "", "dave", "carol", "bob"] * 10)[:rows],
            "Booked": pd.to_datetime(["2026-07-01", "2026-12-31", None, "2026-01-15"] * 15),
            "Flag": ([True, False, True] * 20)[:rows],
        }
    )


RULES = [
    {
        "name": "all_of_mixed",
        "status": "ko",
        "all_of": [
            {"column": "Amount", "op": "lt", "value": 100},
            {"column": "Entity", "op": "ne", "value": "PA868"},
            {"column": "Label", "op": "contains", "value": "IFT"},
        ],
    },
    {
        "name": "any_of_mixed",
        "status": "ko",
        "any_of": [
            {"column": "Validator", "op": "col_eq", "other_column": "Operator"},
            {"column": "Rate", "op": "is_null"},
            {"column": "Label", "op": "starts_with", "value": "En-cours"},
            {"column": "Amount", "op": "between", "value": [0, 3]},
            {"column": "Entity", "op": "in", "value": ["NX002"]},
        ],
    },
    {
        "name": "dates_and_flags",
        "status": "warning",
        "any_of": [
            {"column": "Booked", "op": "ge", "value": "2026-12-01"},
            {"column": "Flag", "op": "eq", "value": True},
            {"column": "Label", "op": "matches", "value": "^swap \\d"},
            {"column": "Validator", "op": "not_null"},
        ],
    },
    {
        "name": "review_flag_absent",
        "status": "pending",
        "any_of": [
            {"column": "categorization_review_required", "op": "eq", "value": True},
            {"column": "Amount", "op": "gt", "value": 200},
        ],
    },
    {"name": "none_of", "status": "ko", "none_of": [{"column": "Amount", "op": "gt", "value": 10_000_000}]},
]


@pytest.mark.parametrize("spec", RULES, ids=[spec["name"] for spec in RULES])
def test_the_detail_is_exactly_the_row_by_row_text(spec: dict):
    df = _frame()
    rule = Rule.model_validate(spec)
    index = df.index[R._rule_mask(df, rule)]
    assert len(index) > 0
    expected = R._row_detail_by_row(df, rule, index)
    actual = R._row_detail(df, rule, index)
    pd.testing.assert_series_equal(actual, expected)


def test_each_condition_is_evaluated_once_for_all_the_rows(monkeypatch: pytest.MonkeyPatch):
    df = pd.concat([_frame()] * 200, ignore_index=True)  # 12,000 rows
    rule = Rule.model_validate(RULES[1])
    index = df.index[R._rule_mask(df, rule)]
    calls: list[int] = []
    original = R._apply_condition
    monkeypatch.setattr(R, "_apply_condition", lambda frame, cond, context: calls.append(len(frame)) or original(frame, cond, context))
    R._row_detail(df, rule, index)
    assert calls == [len(df)] * len(rule.conditions)


def test_repeated_row_labels_keep_the_row_by_row_reading(monkeypatch: pytest.MonkeyPatch):
    df = _frame().iloc[[0, 0, 1, 2]]  # label 0 twice: never produced by the pipeline (parquet → RangeIndex)
    rule = Rule.model_validate(RULES[0] | {"all_of": [{"column": "Amount", "op": "lt", "value": 100}]})
    index = df.index[R._rule_mask(df, rule).to_numpy()]
    sentinel = pd.Series(["row by row"] * len(index), index=index, dtype="object")
    monkeypatch.setattr(R, "_row_detail_by_row", lambda frame, rule_, idx: sentinel)
    assert R._row_detail(df, rule, index) is sentinel


def test_the_whole_control_writes_the_same_details(monkeypatch: pytest.MonkeyPatch):
    df = _frame()
    params = {"identity_columns": ["Entity", "Amount", "Label"], "rules": RULES}
    fast = R.apply_control(df, **params)
    monkeypatch.setattr(R, "_row_detail", R._row_detail_by_row)
    slow = R.apply_control(df, **params)
    pd.testing.assert_frame_equal(fast, slow)
    assert fast["control_detail"].notna().sum() > 0


def test_dates_read_in_iso_form_in_the_detail():
    df = _frame()
    rule = Rule.model_validate(RULES[2])
    details = R._row_detail(df, rule, df.index[R._rule_mask(df, rule)])
    assert f"Booked={datetime.date(2026, 12, 31).isoformat()}" in " ".join(details)
