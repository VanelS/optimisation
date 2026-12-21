"""Export of the categorization rules as a workbook the import reads back (rules page).

The application keeps the tree of each mapping formula, not its text: the export writes the two formulas of a rule
(macro, sub-macro) back from the rule. A rule entered in the application, which never had a formula, gets the
formulas of its conditions. Read by the import, the workbook gives the same rules.

The two formulas are also what identifies a rule's content (``rule_fingerprint``): the import recognises a rule by
them, whatever its row, its number, its status or the spelling of the file it first came from.

Columns read back by the import: ``Rule_ID``, ``Active`` and the two formula columns. ``Macro_Category``,
``Submacro_Category`` and ``Description`` are there for the reader only.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from functools import reduce
from io import BytesIO
from typing import Any, Final

import xlsxwriter

from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    FORMULA_COLUMNS,
    _assignment_node,
    parse_formula_strict,
)
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import ExpressionError, parse_expression
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_formula import (
    FormulaWriteError,
    same_expression,
    without_positions,
    write_expression,
)

FORMAT: Final = "hermes-categorization-rules@1"
#: Sheet the import reads by default (``categorization_rules_import.DEFAULT_SHEET``).
SHEET: Final = "Mapping_Categorization_Formula"
#: Its presence marks a workbook exported by the application; it says which version the rules come from.
INFO_SHEET: Final = "Hermes_Export"
RULE_ID_COLUMN: Final = "Rule_ID"
ACTIVE_COLUMN: Final = "Active"
MACRO_COLUMN: Final = "Macro_Category"
SUBMACRO_COLUMN: Final = "Submacro_Category"
DESCRIPTION_COLUMN: Final = "Description"
COLUMNS: Final = (RULE_ID_COLUMN, ACTIVE_COLUMN, MACRO_COLUMN, SUBMACRO_COLUMN, DESCRIPTION_COLUMN, *FORMULA_COLUMNS)
YES: Final = "Oui"
NO: Final = "Non"
_INDICATIVE: Final = "Indicatif : cette colonne n'est pas relue à l'import."
_NOTES: Final = (
    f"Colonnes relues à l'import : {RULE_ID_COLUMN}, {ACTIVE_COLUMN}, {FORMULA_COLUMNS[0]}, {FORMULA_COLUMNS[1]}.",
    f"Colonnes indicatives, ignorées à l'import : {MACRO_COLUMN}, {SUBMACRO_COLUMN}, {DESCRIPTION_COLUMN}.",
    f"{RULE_ID_COLUMN} : numéro de la règle dans l'application. Laisser vide pour une nouvelle règle.",
    f"{ACTIVE_COLUMN} : {YES} ou {NO}.",
)
_CATEGORY: Final = {"macro": "Macro_Category", "submacro": "Submacro_Category"}
_OTHER_ONLY: Final = {"macro": "submacro_only", "submacro": "macro_only"}
_LABEL: Final = {"macro": "macro", "submacro": "sous-macro"}
_WIDTHS: Final = (10, 9, 28, 28, 70, 70, 70)


class RuleNotExportableError(ValueError):
    """No mapping formula says what this rule does (unknown operator, template outside the formula language…)."""

    def __init__(self, rule_id: Any, reason: str) -> None:
        self.rule_id = rule_id
        self.reason = reason
        super().__init__(f"Règle {rule_id} : aucune formule ne peut l'écrire ({reason}).")


def _node(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, "position": 0, **fields}


def _text(value: Any) -> dict[str, Any]:
    # The rules compare a cell with the text of the expected value (`_evaluate_condition`).
    return _node("literal", value=str(value))


def _condition_tree(condition: Any, rule_id: Any) -> dict[str, Any]:
    """Tree of one condition: the expression itself, or the formula of a `{column, op, value}` condition."""
    if not isinstance(condition, dict):
        raise RuleNotExportableError(rule_id, "condition illisible")
    if "expression_version" in condition or "expression" in condition:
        expression = condition.get("expression")
        if not isinstance(expression, dict):
            raise RuleNotExportableError(rule_id, "condition sans expression")
        return expression
    try:
        name, op, value = condition["column"], condition["op"], condition["value"]
    except KeyError as error:
        raise RuleNotExportableError(rule_id, f"condition sans {error.args[0]}") from error
    column = _node("column", value=name)
    if op in ("eq", "neq"):
        return _node("binary", op="=" if op == "eq" else "<>", left=column, right=_text(value))
    if op in ("in", "not_in"):
        if not isinstance(value, list | tuple):
            raise RuleNotExportableError(rule_id, f"{op} attend une liste")
        values = [str(item) for item in value]
        if not values:
            return _node("literal", value=op == "not_in")
        if all("," not in item and item == item.strip() for item in values):
            # The spelling of the mapping, which the import reads back as the same list.
            inside = _node("call", name="in", args=[column, _text(",".join(values)), _text(",")])
        else:
            inside = _node("membership", value=column, items=[_text(item) for item in values])
        return inside if op == "in" else _node("unary", op="not", operand=inside)
    if op == "contains":
        return _node("call", name="contains", args=[column, _text(value)])
    if op == "starts_with":
        prefix = str(value)
        if not prefix:
            return _node("literal", value=True)
        return _node(
            "binary", op="=", left=_node("call", name="left", args=[column, _node("literal", value=len(prefix))]), right=_text(prefix)
        )
    raise RuleNotExportableError(rule_id, f"opérateur {op!r} inconnu")


def _output_tree(rule: dict[str, Any], dimension: str) -> dict[str, Any]:
    """What the dimension assigns: a text, or the expression of a `{dynamic: …}` / `{expression_v1: …}` sub-macro."""
    rule_id = rule.get("rule_id")
    value = rule.get(f"{dimension}_category")
    if type(value) is not str:
        raise RuleNotExportableError(rule_id, f"{_LABEL[dimension]} absente")
    if dimension == "submacro" and value.endswith("}"):
        try:
            if value.startswith("{expression_v1:"):
                return json.loads(value[len("{expression_v1:") : -1])
            if value.startswith("{dynamic:"):
                return parse_expression(value[len("{dynamic:") : -1].strip())
        except (ValueError, RecursionError) as error:
            raise RuleNotExportableError(rule_id, f"sous-macro calculée illisible : {error}") from error
    return _node("literal", value=value)


def _dimension_formula(rule: dict[str, Any], dimension: str) -> str | None:
    rule_id = rule.get("rule_id")
    tree = rule.get(f"{dimension}_assignment_expression")
    if tree is None:
        # Same reading as the run (`_dimension_candidate`): without a tree, the conditions decide.
        if rule.get(_OTHER_ONLY[dimension]):
            return None
        conditions = [*(rule.get("conditions") or []), *(rule.get(f"{dimension}_conditions") or [])]
        trees = [_condition_tree(condition, rule_id) for condition in conditions]
        test = (
            reduce(lambda left, right: _node("binary", op="and", left=left, right=right), trees) if trees else _node("literal", value=True)
        )
        tree = _node("call", name="if", args=[test, _output_tree(rule, dimension), _node("column", value=_CATEGORY[dimension])])
    try:
        text = write_expression(tree)
        parse_formula_strict(text, dimension)
        if not same_expression(parse_expression(text), tree):
            raise FormulaWriteError("la formule relue diffère de la règle")
    except (FormulaWriteError, ExpressionError) as error:
        raise RuleNotExportableError(rule_id, str(error)) from error
    return text


def rule_formulas(rule: dict[str, Any]) -> tuple[str | None, str | None]:
    """The macro and sub-macro formulas of a rule (``None`` for a dimension the rule does not assign).

    Compiled as a mapping row, the two formulas give the rule back. Raises ``RuleNotExportableError`` when no
    formula can say what the rule does.
    """
    macro, submacro = _dimension_formula(rule, "macro"), _dimension_formula(rule, "submacro")
    if macro is None and submacro is None:
        raise RuleNotExportableError(rule.get("rule_id"), "ni macro ni sous-macro")
    return macro, submacro


def rule_fingerprint(rule: dict[str, Any]) -> str:
    """Fingerprint of what a rule does: its two formulas, not its number, its status or the source spelling."""
    payload: list[Any]
    try:
        payload = ["formulas", *rule_formulas(rule)]
    except RuleNotExportableError:
        payload = ["raw", without_positions({key: value for key, value in rule.items() if key not in ("rule_id", "enabled")})]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _assignment(formula: str, dimension: str) -> tuple[str, dict[str, Any]]:
    """Condition (as text) and output (as tree) of a formula, past its `[Category] <> 'Missing'` guard."""
    test, output, _ = _assignment_node(parse_expression(formula), _CATEGORY[dimension])["args"]
    return write_expression(test), output


def rule_description(rule: dict[str, Any]) -> str:
    """One sentence computed from the conditions; empty when no formula can say what the rule does."""
    try:
        formulas = dict(zip(("macro", "submacro"), rule_formulas(rule), strict=True))
        parts: list[tuple[str, str]] = []
        for dimension, formula in formulas.items():
            if formula is None:
                continue
            test, output = _assignment(formula, dimension)
            if output["type"] == "literal":
                parts.append((test, f"{_LABEL[dimension]} « {output['value']} »"))
            else:
                parts.append((test, f"{_LABEL[dimension]} calculée {write_expression(output)}"))
    except (RuleNotExportableError, ExpressionError, FormulaWriteError):
        return ""
    if len({test for test, _ in parts}) > 1:
        return " ".join(f"{what[0].upper()}{what[1:]} si {test}." for test, what in parts)
    return f"Si {parts[0][0]} : {', '.join(what for _, what in parts)}."


def _shown_category(formula: str | None, dimension: str) -> str | None:
    if formula is None:
        return None
    output = _assignment(formula, dimension)[1]
    return output["value"] if output["type"] == "literal" else write_expression(output)


def export_workbook(rules: list[dict[str, Any]], *, control_id: str, version: str | None, total_rules: int) -> bytes:
    """Workbook of ``rules`` (by number), with the version they come from. Raises ``RuleNotExportableError``."""
    rows = []
    for rule in sorted(rules, key=lambda item: item["rule_id"]):
        macro, submacro = rule_formulas(rule)
        rows.append(
            (
                rule["rule_id"],
                YES if rule.get("enabled", True) else NO,
                _shown_category(macro, "macro"),
                _shown_category(submacro, "submacro"),
                rule_description(rule),
                macro,
                submacro,
            )
        )
    buffer = BytesIO()
    # Every text is written as a text: a category or a value starting with "=" must never become an Excel formula.
    book = xlsxwriter.Workbook(
        buffer, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False, "strings_to_numbers": False}
    )
    try:
        header = book.add_format({"bold": True, "bg_color": "#EDE7F6", "border": 1})
        wrapped = book.add_format({"text_wrap": True, "valign": "top"})
        top = book.add_format({"valign": "top"})
        sheet = book.add_worksheet(SHEET)
        for index, (name, width) in enumerate(zip(COLUMNS, _WIDTHS, strict=True)):
            sheet.set_column(index, index, width, wrapped if width > 30 else top)
            sheet.write_string(0, index, name, header)
            if name in (MACRO_COLUMN, SUBMACRO_COLUMN, DESCRIPTION_COLUMN):
                sheet.write_comment(0, index, _INDICATIVE)
        for position, (rule_id, *texts) in enumerate(rows, start=1):
            sheet.write_number(position, 0, rule_id, top)
            for index, text in enumerate(texts, start=1):
                if text is not None:
                    sheet.write_string(position, index, text)
        sheet.freeze_panes(1, 0)
        sheet.autofilter(0, 0, len(rows), len(COLUMNS) - 1)
        info = book.add_worksheet(INFO_SHEET)
        info.set_column(0, 0, 18)
        info.set_column(1, 1, 44)
        for position, (key, value) in enumerate(
            (
                ("format", FORMAT),
                ("control_id", control_id),
                ("version", version or ""),
                ("exported_at", datetime.now(UTC).isoformat(timespec="seconds")),
                ("rule_count", len(rows)),
                ("total_rules", total_rules),
            )
        ):
            info.write_string(position, 0, key, header)
            if isinstance(value, int):
                info.write_number(position, 1, value)
            else:
                info.write_string(position, 1, value)
        for offset, note in enumerate(_NOTES, start=7):
            info.write_string(offset, 0, note)
    finally:
        book.close()
    return buffer.getvalue()
