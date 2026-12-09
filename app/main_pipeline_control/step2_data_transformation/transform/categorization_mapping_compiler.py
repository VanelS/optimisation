"""Strict shared compilation of textual mapping assignments, independent of CLI."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd
from openpyxl.utils import get_column_letter

from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import (
    ExpressionError,
    parse_expression,
    validate_expression,
)

COMPILER_VERSION = 1
FORMULA_COLUMNS = ("Formula_Macro_Category", "Formula_Submacro_Category")


class TranspilationError(ValueError):
    """Cell diagnostics from an atomic compilation; no partial strict result."""

    def __init__(self, diagnostics: list[dict[str, Any]]) -> None:
        self.diagnostics = diagnostics
        details = "; ".join(
            f"{item['sheet']}!{item['cell']} ({item['formula_type']}): {item['kind']} at position {item['position']}: {item['message']}"
            for item in diagnostics
        )
        super().__init__(f"Categorization transpilation failed with {len(diagnostics)} diagnostic(s): {details}")


def _node_is(node: dict, kind: str, value: Any) -> bool:
    return node["type"] == kind and node["value"] == value


def _require_if(node: dict) -> tuple[dict, dict, dict]:
    if node["type"] != "call" or node["name"] != "if":
        raise ExpressionError("Categorization formula must be an IF assignment", node["position"], "unsupported")
    condition, output, fallback = node["args"]
    return condition, output, fallback


def _assignment_node(ast: dict, category: str) -> dict:
    condition, output, fallback = _require_if(ast)
    if condition["type"] == "binary" and condition["op"] in ("<>", "!="):
        left, right = condition["left"], condition["right"]
        if left["type"] == "column" and left["value"] in ("Macro_Category", "Submacro_Category") and _node_is(right, "literal", "Missing"):
            if left["value"] != category or not _node_is(output, "column", category):
                raise ExpressionError(f"Incoherent category guard; expected [{category}]", condition["position"], "unsupported")
            _require_if(fallback)
            return fallback
    return ast


def _require_shape(node: dict, expected: str) -> None:
    kind = node["type"]
    actual = "unknown"
    if kind == "literal":
        actual = "Boolean" if type(node["value"]) is bool else "string" if type(node["value"]) is str else "number"
    elif kind == "binary":
        op = node["op"]
        actual = "Boolean" if op in ("=", "<>", "!=", ">", ">=", "<", "<=", "and", "or") else "string" if op == "&" else "number"
        if op in ("and", "or", "&", "+", "-", "*", "/"):
            _require_shape(node["left"], actual)
            _require_shape(node["right"], actual)
    elif kind == "unary":
        actual = "Boolean" if node["op"] == "not" else "number"
        _require_shape(node["operand"], actual)
    elif kind == "membership":
        actual = "Boolean"
    elif kind == "call":
        name, args = node["name"], node["args"]
        if name == "if":
            _require_shape(args[0], "Boolean")
            _require_shape(args[1], expected)
            _require_shape(args[2], expected)
            return
        actual = "Boolean" if name in ("in", "contains", "isempty") else "number" if name in ("len", "find") else "string"
        if name != "isempty":
            _require_shape(args[0], "string")
        if name in ("left", "right"):
            _require_shape(args[1], "number")
        elif name in ("contains", "find", "in"):
            _require_shape(args[1], "string")
            if name == "in":
                _require_shape(args[2], "string")
    if actual != expected and not (kind == "column" and expected != "Boolean"):
        raise ExpressionError(f"{expected} expression required for categorization", node["position"], "unsupported")


def _legacy_condition(node: dict) -> dict | None:
    kind = node["type"]
    if kind == "binary" and node["op"] in ("=", "<>", "!="):
        left, right = node["left"], node["right"]
        if left["type"] == "column" and right["type"] == "literal" and type(right["value"]) is str:
            return {"column": left["value"], "op": "eq" if node["op"] == "=" else "neq", "value": right["value"]}
        if node["op"] == "=" and left["type"] == "column" and right["type"] == "call" and right["name"] == "if":
            test, yes, no = right["args"]
            if test["type"] == "call" and test["name"] == "contains":
                column, substring = test["args"]
                if (
                    _node_is(column, "column", left["value"])
                    and _node_is(yes, "column", left["value"])
                    and _node_is(no, "literal", "NOK")
                    and substring["type"] == "literal"
                    and type(substring["value"]) is str
                ):
                    return {"column": left["value"], "op": "contains", "value": substring["value"]}
    if kind == "call" and node["name"] == "in":
        column, values, delimiter = node["args"]
        if (
            column["type"] == "column"
            and values["type"] == "literal"
            and type(values["value"]) is str
            and _node_is(delimiter, "literal", ",")
        ):
            return {"column": column["value"], "op": "in", "value": [value.strip() for value in values["value"].split(",")]}
    if kind == "unary" and node["op"] == "not":
        condition = _legacy_condition(node["operand"])
        if condition is not None and condition["op"] == "in":
            return {**condition, "op": "not_in"}
    return None


def _legacy_conditions(node: dict) -> list[dict] | None:
    if node["type"] == "binary" and node["op"] == "and":
        left, right = _legacy_conditions(node["left"]), _legacy_conditions(node["right"])
        return left + right if left is not None and right is not None else None
    condition = _legacy_condition(node)
    return [condition] if condition is not None else None


def _output_source(formula: str, assignment: dict) -> str:
    start = formula.index("(", assignment["position"]) + 1
    cursor, depth, quote = start, 0, ""
    commas = []
    while cursor < len(formula):
        char = formula[cursor]
        if quote:
            if char == "\\":
                cursor += 2
                continue
            if char == quote:
                if cursor + 1 < len(formula) and formula[cursor + 1] == quote:
                    cursor += 2
                    continue
                quote = ""
        elif char in "'\"":
            quote = char
        elif char == "[":
            cursor = formula.index("]", cursor)
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                break
            depth -= 1
        elif char == "," and depth == 0:
            commas.append(cursor)
        cursor += 1
    return formula[commas[0] + 1 : commas[1]].strip()


def _compile_formula(formula: str, formula_type: str) -> tuple[list[dict], str, dict]:
    if formula_type not in ("macro", "submacro"):
        raise ExpressionError("Formula type must be macro or submacro", 0, "unsupported")
    ast = parse_expression(formula)
    validate_expression(ast)
    category = "Macro_Category" if formula_type == "macro" else "Submacro_Category"
    assignment = _assignment_node(ast, category)
    condition, output, fallback = _require_if(assignment)
    if not (_node_is(fallback, "column", category) or _node_is(fallback, "literal", "Missing")):
        raise ExpressionError(
            f"Invalid fallback; expected [{category}] or 'Missing', not another column or ELSE IF", fallback["position"], "unsupported"
        )
    _require_shape(condition, "Boolean")
    if formula_type == "macro" and not (output["type"] == "literal" and type(output["value"]) is str):
        raise ExpressionError(
            "Macro catalogue requires a static string output; expressions, booleans and numbers are unsupported",
            output["position"],
            "unsupported",
        )
    _require_shape(output, "string")
    conditions = _legacy_conditions(condition)
    if conditions is None:
        conditions = [{"expression_version": 1, "expression": condition}]
    if output["type"] == "literal":
        value = output["value"]
    else:
        source = _output_source(formula, assignment)
        simple = all(
            re.fullmatch(r"\[[^\]]+\]|'[^'\\]*'|Left\(\[[^\]]+\]\s*,\s*[1-9]\d*\)", part.strip(), re.IGNORECASE)
            for part in source.split("&")
        )
        value = "{dynamic: " + source + "}" if simple else "{expression_v1: " + json.dumps(output) + "}"
    return conditions, value, ast


def parse_formula_strict(formula: str, formula_type: str = "macro") -> tuple[list[dict], str]:
    """Compatibility projection; complete assignments remain authoritative in rules."""
    conditions, output, _ = _compile_formula(formula, formula_type)
    return conditions, output


def expression_columns(expression: dict) -> list[str]:
    columns = []
    pending = [expression]
    while pending:
        node = pending.pop()
        if node.get("type") == "column":
            columns.append(node["value"])
        for value in node.values():
            if isinstance(value, dict):
                pending.append(value)
            elif isinstance(value, list):
                pending.extend(item for item in value if isinstance(item, dict))
    return columns


def _empty_formula(value: Any) -> bool:
    return value is None or value is pd.NA or isinstance(value, float) and pd.isna(value) or isinstance(value, str) and not value.strip()


def _compile_rule(row: tuple, row_number: int) -> dict:
    parsed = [
        None if _empty_formula(formula) else _compile_formula(formula, dimension)
        for formula, dimension in zip(row, ("macro", "submacro"), strict=True)
    ]
    macro_result, submacro_result = parsed
    rule: dict[str, Any] = {
        "rule_id": row_number,
        "macro_category": "Missing",
        "submacro_category": "Missing",
        "conditions": [],
        "assignment_expression_version": 1,
    }
    for dimension, result in zip(("macro", "submacro"), parsed, strict=True):
        if result is not None:
            conditions, output, ast = result
            rule[f"{dimension}_category"] = output
            rule[f"{dimension}_assignment_expression"] = ast
            rule[f"{dimension}_conditions"] = conditions
    if macro_result is None:
        rule["submacro_only"] = True
        rule["conditions"] = rule.pop("submacro_conditions")
    elif submacro_result is None:
        rule["macro_only"] = True
        rule["conditions"] = rule.pop("macro_conditions")
    else:
        macro_conditions, submacro_conditions = rule.pop("macro_conditions"), rule.pop("submacro_conditions")

        def serialize(item: dict) -> str:
            return json.dumps(item, sort_keys=True)

        sub_keys = {serialize(item) for item in submacro_conditions}
        common = [item for item in macro_conditions if serialize(item) in sub_keys]
        common_keys = {serialize(item) for item in common}
        rule["conditions"] = common
        for dimension, conditions in (("macro", macro_conditions), ("submacro", submacro_conditions)):
            extra = [item for item in conditions if serialize(item) not in common_keys]
            if extra:
                rule[f"{dimension}_conditions"] = extra
    return rule


def compile_mapping(frame: pd.DataFrame, *, sheet_name: str = "Mapping_Categorization_Formula", strict: bool = True) -> dict[str, Any]:
    """Compile ingested rows by unique formula names, never positional metadata."""
    columns = list(frame.columns)
    for column in FORMULA_COLUMNS:
        if columns.count(column) != 1:
            raise ValueError(f"Mapping header {column} must occur exactly once")
    rules, diagnostics = [], []
    for offset, record in enumerate(frame.to_dict("records"), start=2):
        row_number = record.get("_source_row", offset)
        sheet = record.get("_source_sheet", sheet_name)
        formulas = tuple(record[column] for column in FORMULA_COLUMNS)
        if all(_empty_formula(formula) for formula in formulas):
            continue
        row_diagnostics = []
        for formula, dimension, column in zip(formulas, ("macro", "submacro"), FORMULA_COLUMNS, strict=True):
            if _empty_formula(formula):
                continue
            try:
                _compile_formula(formula, dimension)
            except ExpressionError as error:
                cell_column = get_column_letter(columns.index(column) + 1)
                row_diagnostics.append(
                    {
                        "sheet": sheet,
                        "row": row_number,
                        "cell": f"{cell_column}{row_number}",
                        "formula_type": dimension,
                        "kind": error.kind,
                        "position": error.position,
                        "message": error.message,
                    }
                )
        diagnostics.extend(row_diagnostics)
        if not row_diagnostics:
            rules.append(_compile_rule(formulas, int(row_number)))
    if strict and diagnostics:
        raise TranspilationError(diagnostics)
    macros = sorted(
        {rule["macro_category"] for rule in rules if not rule.get("submacro_only") and rule["macro_category"] not in ("", "Missing")}
    )
    catalogue = {
        macro: sorted(
            {
                rule["submacro_category"]
                for rule in rules
                if not rule.get("submacro_only")
                and rule["macro_category"] == macro
                and rule["submacro_category"] not in ("", "Missing")
                and not rule["submacro_category"].startswith(("{dynamic:", "{expression_v1:"))
            }
        )
        for macro in macros
    }
    frequencies: Counter[str] = Counter()
    for rule in rules:
        for dimension in ("macro", "submacro"):
            ast = rule.get(f"{dimension}_assignment_expression")
            if ast is not None:
                frequencies.update(column for column in expression_columns(ast) if column not in ("Macro_Category", "Submacro_Category"))
    return {
        "control_id": "manual_entries_categorization",
        "version": "v002",
        "compiler_version": COMPILER_VERSION,
        "rules": rules,
        "diagnostics": diagnostics,
        "macro_categories": macros,
        "macro_submacro_mapping": catalogue,
        "criteria_columns": [{"column": column, "frequency": frequency} for column, frequency in frequencies.most_common()],
    }


def compile_workbook(path: str | Path, *, sheet_name: str = "Mapping_Categorization_Formula", strict: bool = True) -> dict[str, Any]:
    """Read text formulas (not cached Excel values), closing on every outcome."""
    workbook = openpyxl.load_workbook(str(path), data_only=False, read_only=True)
    try:
        sheet = workbook[sheet_name]
        rows = iter(sheet.iter_rows(values_only=True))
        headers = next(rows, ())
        return compile_mapping(pd.DataFrame(list(rows), columns=headers), sheet_name=sheet_name, strict=strict)
    finally:
        workbook.close()
