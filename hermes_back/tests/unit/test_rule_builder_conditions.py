"""The rule builder of the rules page and the engine agree on every condition the builder writes.

`hermes_front/src/app/core/rule-builder.ts` stores a condition either as a plain `{column, op, value}` (at the top of a
rule) or as an expression tree (in a group, with a transformation of the column, or for "does not contain" and "does
not start with"). For each shape written here as the builder writes it: the rule is valid, a run categorises exactly
the rows the sentence of the rule announces, and the rule exports as mapping formulas that categorise the same rows.

Columns are read as text and the engine converts nothing, so a number is only compared with a length or a position:
the last test pins that fact, which is why the builder offers no "greater than" on a column itself.
"""

import pandas as pd
import pytest

from app.main_pipeline_control.step2_data_transformation.transform import manual_entries_categorization as M
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import _compile_rule
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import ExpressionError
from app.services import categorization_rules_export as rules_export
from app.services.execution_manifest import validate_inline_rules

JOURNALS = ["POOL", "pool", " POOL", "POOLING", "OD", "", "POOL"]
ACCOUNTS = ["512100", "512200", "601000", "512", "", "706-10", "51"]
LABELS = ["ab", "abcd", "x-y", "", "Cash Pooling", "abc", "-z"]


def _frame() -> pd.DataFrame:
    return pd.DataFrame({"Journal": JOURNALS, "Account": ACCOUNTS, "Label": LABELS})


# ---- the trees, as `rule-builder.ts` writes them (every position is 0) ----


def lit(value) -> dict:
    return {"type": "literal", "position": 0, "value": value}


def col(name: str) -> dict:
    return {"type": "column", "position": 0, "value": name}


def call(name: str, *args: dict) -> dict:
    return {"type": "call", "position": 0, "name": name, "args": list(args)}


def no(operand: dict) -> dict:
    return {"type": "unary", "position": 0, "op": "not", "operand": operand}


def binary(op: str, left: dict, right: dict) -> dict:
    return {"type": "binary", "position": 0, "op": op, "left": left, "right": right}


def among(value: dict, *items: str) -> dict:
    return {"type": "membership", "position": 0, "value": value, "items": [lit(item) for item in items]}


def tree(expression: dict) -> dict:
    return {"expression_version": 1, "expression": expression}


def plain(column: str, op: str, value) -> dict:
    return {"column": column, "op": op, "value": value}


def _rule(conditions: list[dict], **extra) -> dict:
    return {"rule_id": 1, "macro_category": "CRS", "submacro_category": "Cash pooling", "conditions": conditions, **extra}


def _categorised(rule: dict) -> list[int]:
    """Rows of the frame a run gives the macro of the rule to."""
    out, _ = M.apply_rules(
        {"synthese_od": _frame()},
        categorization_rules=[rule],
        enable_ai_fallback=False,
        enable_ai_submacro_completion=False,
    )
    return [index for index, macro in enumerate(out["macro_category"]) if macro == rule["macro_category"]]


#: operator of the builder -> (the plain condition, the same condition as a tree, rows of `Journal` it keeps)
TEXT_OPERATORS = {
    "eq": (plain("Journal", "eq", "POOL"), binary("=", col("Journal"), lit("POOL")), [0, 2, 6]),
    "neq": (plain("Journal", "neq", "POOL"), binary("<>", col("Journal"), lit("POOL")), [1, 3, 4, 5]),
    # Spaces around a cell do not count (row 2). "contains" ignores the case, like the CONTAINS of the mapping; the
    # other comparisons do not (row 1).
    "contains": (plain("Journal", "contains", "POOL"), call("contains", col("Journal"), lit("POOL")), [0, 1, 2, 3, 6]),
    "starts_with": (
        plain("Journal", "starts_with", "POOL"),
        binary("=", call("left", col("Journal"), lit(4)), lit("POOL")),
        [0, 2, 3, 6],
    ),
    "in": (plain("Journal", "in", ["POOL", "OD"]), among(col("Journal"), "POOL", "OD"), [0, 2, 4, 6]),
    "not_in": (plain("Journal", "not_in", ["POOL", "OD"]), no(among(col("Journal"), "POOL", "OD")), [1, 3, 5]),
    "empty": (plain("Journal", "eq", ""), call("isempty", col("Journal")), [5]),
    "not_empty": (plain("Journal", "neq", ""), no(call("isempty", col("Journal"))), [0, 1, 2, 3, 4, 6]),
}


@pytest.mark.parametrize("operator", TEXT_OPERATORS)
def test_an_operator_keeps_the_same_rows_at_the_top_of_a_rule_and_in_a_group(operator: str):
    as_plain, as_tree, rows = TEXT_OPERATORS[operator]
    assert _categorised(_rule([as_plain])) == rows
    assert _categorised(_rule([tree(as_tree)])) == rows


#: what only a tree can say: the two negations without a plain form, a transformation of the column, groups
TREES = {
    "does not contain": (no(call("contains", col("Journal"), lit("POOL"))), [4, 5]),
    "does not start with": (binary("<>", call("left", col("Account"), lit(3)), lit("512")), [2, 4, 5, 6]),
    "first characters equal": (binary("=", call("left", col("Account"), lit(2)), lit("51")), [0, 1, 3, 6]),
    "last characters equal": (binary("=", call("right", col("Account"), lit(2)), lit("00")), [0, 1, 2]),
    "last characters among": (among(call("right", col("Account"), lit(2)), "00", "10"), [0, 1, 2, 5]),
    "first characters contain": (call("contains", call("left", col("Label"), lit(4)), lit("cash")), [4]),
    "first characters empty": (call("isempty", call("left", col("Label"), lit(2))), [3]),
    "length greater than": (binary(">", call("len", col("Label")), lit(3)), [1, 4]),
    "length at least": (binary(">=", call("len", col("Label")), lit(3)), [1, 2, 4, 5]),
    "length less than": (binary("<", call("len", col("Label")), lit(2)), [3]),
    "length at most": (binary("<=", call("len", col("Label")), lit(2)), [0, 3, 6]),
    "length equal": (binary("=", call("len", col("Account")), lit(6)), [0, 1, 2, 5]),
    "length different": (binary("<>", call("len", col("Account")), lit(6)), [3, 4, 6]),
    "position found": (binary(">", call("find", col("Label"), lit("-")), lit(0)), [2, 6]),
    "position not found": (binary("=", call("find", col("Label"), lit("-")), lit(0)), [0, 1, 3, 4, 5]),
    "at least one": (binary("or", binary("=", col("Journal"), lit("OD")), binary("=", col("Account"), lit("512"))), [3, 4]),
    "none": (no(binary("or", binary("=", col("Journal"), lit("POOL")), call("isempty", col("Journal")))), [1, 3, 4]),
    "all in a group": (
        binary("and", binary("=", col("Journal"), lit("POOL")), binary("=", call("left", col("Account"), lit(3)), lit("512"))),
        [0],
    ),
    # journal is POOL and (account starts with 512 or the label is longer than 3): the example of the framing note
    "a group in a group": (
        binary(
            "and",
            binary("=", col("Journal"), lit("POOL")),
            binary(
                "or",
                binary("=", call("left", col("Account"), lit(3)), lit("512")),
                binary(">", call("len", col("Label")), lit(3)),
            ),
        ),
        [0],
    ),
}


@pytest.mark.parametrize("shape", TREES)
def test_a_tree_of_the_builder_keeps_the_rows_its_sentence_announces(shape: str):
    expression, rows = TREES[shape]
    assert _categorised(_rule([tree(expression)])) == rows


def test_the_conditions_at_the_top_of_a_rule_must_all_hold():
    # "all of these": one stored condition per line, plain where it can be, a tree for the group.
    conditions = [
        plain("Journal", "eq", "POOL"),
        tree(binary("or", binary("=", call("left", col("Account"), lit(3)), lit("512")), binary(">", call("len", col("Label")), lit(3)))),
    ]
    assert _categorised(_rule(conditions)) == [0]
    assert _categorised(_rule([plain("Journal", "eq", "POOL"), plain("Account", "starts_with", "51")])) == [0, 6]


def _every_rule() -> dict[str, dict]:
    rules = {f"plain {name}": _rule([shape[0]]) for name, shape in TEXT_OPERATORS.items()}
    rules.update({f"tree {name}": _rule([tree(shape[1])]) for name, shape in TEXT_OPERATORS.items()})
    rules.update({name: _rule([tree(shape[0])]) for name, shape in TREES.items()})
    return rules


@pytest.mark.parametrize("name", _every_rule())
def test_a_rule_of_the_builder_is_valid_and_exports_as_formulas_that_keep_the_same_rows(name: str):
    rule = _every_rule()[name]
    validate_inline_rules([rule])
    formulas = rules_export.rule_formulas(rule)
    assert all(formulas)
    # The exported row, imported again, is a rule of its own that decides as the first one did.
    imported = _compile_rule(formulas, 1)
    assert _categorised(imported) == _categorised(rule)


def test_a_rule_without_a_sub_macro_only_gives_the_macro():
    # Second pass: the builder stores `macro_only` and the default category as the sub-macro.
    rule = _rule([plain("Journal", "eq", "POOL")], submacro_category="Missing", macro_only=True)
    validate_inline_rules([rule])
    macro, submacro = rules_export.rule_formulas(rule)
    assert macro and submacro is None
    out, _ = M.apply_rules(
        {"synthese_od": _frame()},
        categorization_rules=[rule],
        enable_ai_fallback=False,
        enable_ai_submacro_completion=False,
    )
    assert list(out["macro_category"]) == ["CRS", "Missing", "CRS", "Missing", "Missing", "Missing", "CRS"]
    assert set(out["submacro_category"]) == {"Missing"}


def test_a_column_is_text_and_is_not_compared_with_a_number():
    # Why the builder offers "greater than" on a length or a position only. The day the engine converts, this test
    # goes and the builder can offer the comparison on the column itself.
    rule = _rule([tree(binary(">", col("Account"), lit(0)))])
    with pytest.raises(ExpressionError, match="Ordered comparison"):
        _categorised(rule)
