"""Transpile EasyMorph formulas from Mapping_Categorization_Formula.xlsx to JSON rules.

Reads the Excel mapping file and produces categorization_rules.json automatically,
replacing manual transcription.

Usage:
    python -m tools.transpile_categorization_rules
    # or
    python hermes_back/tools/transpile_categorization_rules.py

Output: hermes_back/data/controls/manual_entries_categorization/categorization_rules.json
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path
from typing import Any
import openpyxl
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    compile_workbook,
)
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    parse_formula_strict as compile_formula_strict,
)
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import (
    ExpressionError,
    parse_expression,
    validate_expression,
)
# ───────────────────────────────────────────────────────────────────────────
# Paths
# ───────────────────────────────────────────────────────────────────────────
_SCRIPT_DIR = Path(__file__).resolve().parent
_HERMES_BACK = _SCRIPT_DIR.parent
_EXCEL_PATH = _HERMES_BACK / "data" / "inputs" / "Mapping_Categorization_Formula.xlsx"
_OUTPUT_PATH = _HERMES_BACK / "data" / "controls" / "manual_entries_categorization" / "categorization_rules.json"
_SHEET_NAME = "Mapping_Categorization_Formula"
# Column indices (1-based, matching Excel)
_COL_MGMT_APP = 1
_COL_ACCT_APP = 2
_COL_TRADE_ID = 3
_COL_PCI = 4
_COL_ACCT_EVT = 5
_COL_RDJ_PROD = 6
_COL_ORIGIN_CCY = 7
_COL_ACCT_COMMENT = 8
_COL_MACRO_CAT_OD = 9
_COL_EMATCH_PROD = 10
_COL_SECTION = 11
_COL_CORRECTION_TYPE = 12
_COL_MACRO_CAT = 13
_COL_SUBMACRO_CAT = 14
_COL_FORMULA_MACRO = 15
_COL_FORMULA_SUBMACRO = 16
# ───────────────────────────────────────────────────────────────────────────
# Formula parsing
# ───────────────────────────────────────────────────────────────────────────
# Pattern for the outer guard:
# if([Macro_Category]<>'Missing',[Macro_Category],if(INNER_CONDITION, 'VALUE', [Macro_Category]))
_RE_OUTER_GUARD = re.compile(
    r"if\(\[(?:Macro_Category|Submacro_Category)\]<>'Missing',"
    r"\[(?:Macro_Category|Submacro_Category)\],"
    r"if\((.+)\)\)$"
)
# Patterns for condition parsing
_RE_EQ = re.compile(r"^\[(\w+)\]='([^']*)'$")
_RE_NEQ = re.compile(r"^\[(\w+)\]<>'([^']*)'$")
_RE_IN = re.compile(r"^in\(\[(\w+)\]\s*,\s*'([^']*)'\s*,\s*','\)$")
_RE_NOT_IN = re.compile(r"^not in\(\[(\w+)\]\s*,\s*'([^']*)'\s*,\s*','\)$")
# contains pattern via [Col]=if(contains([Col],'substr'),[Col],'NOK')
_RE_CONTAINS_VIA_IF = re.compile(r"^\[(\w+)\]=if\(contains\(\[(\w+)\],'([^']*)'\),\[\w+\],'NOK'\)$")
def _strip_outer_guard(formula: str) -> str | None:
    """Strip the if(<>'Missing',...) guard and return the inner expression.

    Returns None if the formula doesn't match the expected pattern.
    """
    formula = formula.strip()
    m = _RE_OUTER_GUARD.match(formula)
    if m:
        return m.group(1)
    return None
def _split_top_level_and(expr: str) -> list[str]:
    """Split an expression on top-level ' and ' tokens.

    Respects parentheses depth and single-quoted strings.
    """
    parts: list[str] = []
    depth = 0
    in_quote = False
    current: list[str] = []
    i = 0
    while i < len(expr):
        ch = expr[i]
        if ch == "'" and not in_quote:
            in_quote = True
            current.append(ch)
            i += 1
        elif ch == "'" and in_quote:
            in_quote = False
            current.append(ch)
            i += 1
        elif in_quote:
            current.append(ch)
            i += 1
        elif ch == "(":
            depth += 1
            current.append(ch)
            i += 1
        elif ch == ")":
            depth -= 1
            current.append(ch)
            i += 1
        elif depth == 0 and expr[i : i + 5] == " and ":
            parts.append("".join(current).strip())
            current = []
            i += 5
        else:
            current.append(ch)
            i += 1
    if current:
        parts.append("".join(current).strip())
    return parts
def _extract_value_from_inner(inner: str) -> tuple[str, str]:
    """Extract (condition_part, output_value) from the inner if expression.

    The inner is like: CONDITION, 'OUTPUT_VALUE', [Macro_Category]
    Or for dynamic submacros: CONDITION, [ColumnRef], [Submacro_Category]
    Or for complex dynamic: CONDITION, expr & expr, [Submacro_Category]
    """
    # We need to find the last comma + [Macro_Category] or [Submacro_Category]
    # and the second-to-last comma separating condition from value.
    # Strategy: find the last occurrence of ", [Macro_Category])" or ", [Submacro_Category])"
    # These have already been stripped of the outer ))
    # The inner looks like: COND, 'VALUE', [Cat]
    # or: COND, [ColRef], [Cat]
    # or: COND, expr & ' ' & expr, [Cat]
    # or: COND, if(...), [Cat]
    # Remove the trailing ", [Macro_Category]" or ", [Submacro_Category]"
    for suffix in (", [Macro_Category]", ", [Submacro_Category]"):
        if inner.endswith(suffix):
            inner = inner[: -len(suffix)]
            break
    # Now find the last top-level comma that separates COND from VALUE
    # Must skip commas inside parentheses AND inside single-quoted strings
    depth = 0
    in_quote = False
    last_comma = -1
    for i, ch in enumerate(inner):
        if ch == "'" and not in_quote:
            in_quote = True
        elif ch == "'" and in_quote:
            in_quote = False
        elif not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                last_comma = i
    if last_comma == -1:
        # No comma found — shouldn't happen
        return inner, ""
    condition_part = inner[:last_comma].strip()
    value_part = inner[last_comma + 1 :].strip()
    return condition_part, value_part
def _parse_condition_atom(atom: str) -> dict[str, Any] | None:
    """Parse a single atomic condition into a JSON condition dict."""
    atom = atom.strip()
    # [Col]='Value'
    m = _RE_EQ.match(atom)
    if m:
        return {"column": m.group(1), "op": "eq", "value": m.group(2)}
    # [Col]<>'Value' → not_eq (we'll use "neq" op)
    m = _RE_NEQ.match(atom)
    if m:
        return {"column": m.group(1), "op": "neq", "value": m.group(2)}
    # in([Col], 'v1,v2,v3', ',')
    m = _RE_IN.match(atom)
    if m:
        col = m.group(1)
        vals = [v.strip() for v in m.group(2).split(",")]
        return {"column": col, "op": "in", "value": vals}
    # not in([Col], 'v1,v2', ',')
    m = _RE_NOT_IN.match(atom)
    if m:
        col = m.group(1)
        vals = [v.strip() for v in m.group(2).split(",")]
        return {"column": col, "op": "not_in", "value": vals}
    # [Col]=if(contains([Col],'substr'),[Col],'NOK') → contains
    m = _RE_CONTAINS_VIA_IF.match(atom)
    if m:
        col1, col2, substr = m.group(1), m.group(2), m.group(3)
        if col1 == col2:
            return {"column": col1, "op": "contains", "value": substr}
    return None
def _parse_submacro_value(value_str: str) -> str:
    """Convert a submacro value expression to our JSON format.

    Static: 'Some Text' → "Some Text"
    Column ref: [BU3_BU5_ShortName] → "{dynamic: [BU3_BU5_ShortName]}"
    Concat: [Col1] & ' ' & [Col2] → "{dynamic: [Col1] & ' ' & [Col2]}"
    Complex: if(isempty(...),...) → "{dynamic: ...}"
    LEFT/RIGHT functions → "{dynamic: ...}"
    """
    value_str = value_str.strip()
    # Static string: 'Value'
    if value_str.startswith("'") and value_str.endswith("'"):
        return value_str[1:-1]
    # It's a dynamic expression (column ref, concat, function, etc.)
    return "{dynamic: " + value_str + "}"
def parse_formula(formula: str, formula_type: str = "macro") -> tuple[list[dict], str] | None:
    """Parse an EasyMorph formula into (conditions, output_value).

    Returns None if the formula cannot be parsed.
    """
    try:
        return parse_formula_strict(formula, formula_type)
    except ExpressionError:
        return None
def _is_node_value(node: dict, node_type: str, value: Any) -> bool:
    return node["type"] == node_type and node["value"] == value
def _require_if(node: dict) -> tuple[dict, dict, dict]:
    if node["type"] != "call" or node["name"] != "if":
        raise ExpressionError("Categorization formula must be an IF assignment", node["position"], "unsupported")
    return tuple(node["args"])
def _assignment_node(ast: dict, category: str) -> dict:
    condition, output, fallback = _require_if(ast)
    guard_column = None
    if condition["type"] == "binary" and condition["op"] in ("<>", "!="):
        left, right = condition["left"], condition["right"]
        if (
            left["type"] == "column"
            and left["value"] in ("Macro_Category", "Submacro_Category")
            and _is_node_value(right, "literal", "Missing")
        ):
            guard_column = left["value"]
    if guard_column is not None:
        if guard_column != category or not _is_node_value(output, "column", category):
            raise ExpressionError(f"Incoherent category guard; expected [{category}]", condition["position"], "unsupported")
        _require_if(fallback)
        return fallback
    return ast
def _require_expression_shape(node: dict, expected: str) -> None:
    """Reject statically incompatible scalar shapes without guessing column types."""
    kind = node["type"]
    actual = "unknown"
    if kind == "literal":
        actual = "Boolean" if type(node["value"]) is bool else "string" if type(node["value"]) is str else "number"
    elif kind == "binary":
        op = node["op"]
        actual = "Boolean" if op in ("=", "<>", "!=", ">", ">=", "<", "<=", "and", "or") else "string" if op == "&" else "number"
        if op in ("and", "or", "&", "+", "-", "*", "/"):
            _require_expression_shape(node["left"], actual)
            _require_expression_shape(node["right"], actual)
    elif kind == "unary":
        actual = "Boolean" if node["op"] == "not" else "number"
        _require_expression_shape(node["operand"], actual)
    elif kind == "membership":
        actual = "Boolean"
    elif kind == "call":
        name, args = node["name"], node["args"]
        if name == "if":
            _require_expression_shape(args[0], "Boolean")
            _require_expression_shape(args[1], expected)
            _require_expression_shape(args[2], expected)
            return
        actual = "Boolean" if name in ("in", "contains", "isempty") else "number" if name in ("len", "find") else "string"
        if name != "isempty":
            _require_expression_shape(args[0], "string")
        if name in ("left", "right"):
            _require_expression_shape(args[1], "number")
        elif name in ("contains", "find", "in"):
            _require_expression_shape(args[1], "string")
            if name == "in":
                _require_expression_shape(args[2], "string")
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
                    _is_node_value(column, "column", left["value"])
                    and _is_node_value(yes, "column", left["value"])
                    and _is_node_value(no, "literal", "NOK")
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
            and _is_node_value(delimiter, "literal", ",")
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
def _legacy_dynamic_shape(node: dict) -> bool:
    if node["type"] == "column":
        return True
    if node["type"] == "literal":
        return type(node["value"]) is str and "'" not in node["value"] and "&" not in node["value"] and "\\" not in node["value"]
    if node["type"] == "binary" and node["op"] == "&":
        return _legacy_dynamic_shape(node["left"]) and _legacy_dynamic_shape(node["right"])
    if node["type"] == "call" and node["name"] == "left":
        column, length = node["args"]
        return column["type"] == "column" and length["type"] == "literal" and type(length["value"]) is int and length["value"] > 0
    return False
def _legacy_dynamic_source(source: str) -> bool:
    for part in source.split("&"):
        part = part.strip()
        if re.fullmatch(r"\[[^\]]+\]|'[^']*'", part):
            continue
        if not re.fullmatch(r"Left\(\[[^\]]+\]\s*,\s*\d+\)", part, re.IGNORECASE):
            return False
    return True
def _assignment_output_source(formula: str, assignment: dict) -> str:
    """Preserve legacy template spelling while respecting escaped literal commas."""
    start = formula.index("(", assignment["position"]) + 1
    depth = 0
    quote = ""
    commas = []
    cursor = start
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
def parse_formula_strict(formula: str, formula_type: str = "macro") -> tuple[list[dict], str]:
    """Parse one assignment or raise ExpressionError with source position.

    Macro outputs must be static strings because the macro catalogue is closed.
    Dynamic submacro AST templates use the exact ``{expression_v1: JSON}`` prefix.
    Multi-assignment ELSE IF branches cannot fit this public single-output contract.
    """
    return compile_formula_strict(formula, formula_type)
def _legacy_parse_formula_strict(formula: str, formula_type: str = "macro") -> tuple[list[dict], str]:
    """Retained historical implementation; active compilation is shared."""
    if formula_type not in ("macro", "submacro"):
        raise ExpressionError("Formula type must be macro or submacro", 0, "unsupported")
    ast = parse_expression(formula)
    validate_expression(ast)
    category = "Macro_Category" if formula_type == "macro" else "Submacro_Category"
    assignment = _assignment_node(ast, category)
    condition, output, fallback = _require_if(assignment)
    if not (_is_node_value(fallback, "column", category) or _is_node_value(fallback, "literal", "Missing")):
        raise ExpressionError(
            f"Invalid fallback; expected [{category}] or 'Missing', not another column or ELSE IF", fallback["position"], "unsupported"
        )
    _require_expression_shape(condition, "Boolean")
    if formula_type == "macro" and not (output["type"] == "literal" and type(output["value"]) is str):
        raise ExpressionError(
            "Macro catalogue requires a static string output; expressions, booleans and numbers are unsupported",
            output["position"],
            "unsupported",
        )
    _require_expression_shape(output, "string")
    conditions = _legacy_conditions(condition)
    if conditions is None:
        conditions = [{"expression_version": 1, "expression": condition}]
    if output["type"] == "literal":
        value = output["value"]
    elif _legacy_dynamic_shape(output):
        source = _assignment_output_source(formula, assignment)
        # Only retain spellings faithfully supported by the old template resolver.
        if _legacy_dynamic_source(source):
            value = "{dynamic: " + source + "}"
        else:
            value = "{expression_v1: " + json.dumps(output) + "}"
    else:
        value = "{expression_v1: " + json.dumps(output) + "}"
    return conditions, value
class TranspilationError(ValueError):
    """Aggregate cell diagnostics; no partial document should be published."""
    def __init__(self, diagnostics: list[dict[str, Any]]) -> None:
        self.diagnostics = diagnostics
        details = "; ".join(
            f"{item['sheet']}!{item['cell']} ({item['formula_type']}): {item['kind']} at position {item['position']}: {item['message']}"
            for item in diagnostics
        )
        super().__init__(f"Categorization transpilation failed with {len(diagnostics)} diagnostic(s): {details}")
def _expression_columns(expression: dict) -> list[str]:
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
def _conditions_differ(conds_a: list[dict], conds_b: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Compare two condition lists and find common + differences.

    Returns (common, only_in_a, only_in_b).
    """
    # Serialize for comparison
    def _serialize(c: dict) -> str:
        return json.dumps(c, sort_keys=True)
    set_a = {_serialize(c) for c in conds_a}
    set_b = {_serialize(c) for c in conds_b}
    common_keys = set_a & set_b
    only_a_keys = set_a - set_b
    only_b_keys = set_b - set_a
    # Reconstruct dicts from keys
    all_conds = {_serialize(c): c for c in conds_a + conds_b}
    common = [all_conds[k] for k in common_keys]
    only_a = [all_conds[k] for k in only_a_keys]
    only_b = [all_conds[k] for k in only_b_keys]
    return common, only_a, only_b
# ───────────────────────────────────────────────────────────────────────────
# Main transpilation
# ───────────────────────────────────────────────────────────────────────────
def _read_formula_rows(excel_path: Path) -> tuple[list[tuple[int, tuple, tuple | None]], list[dict[str, Any]]]:
    wb = openpyxl.load_workbook(str(excel_path), data_only=False, read_only=True)
    parsed_rows = []
    diagnostics = []
    try:
        ws = wb[_SHEET_NAME]
        for row_idx, row in enumerate(ws.iter_rows(min_row=2, max_col=_COL_FORMULA_SUBMACRO, values_only=True), start=2):
            formulas = row[_COL_FORMULA_MACRO - 1 : _COL_FORMULA_SUBMACRO]
            if all(value is None or isinstance(value, str) and not value.strip() for value in row):
                continue
            parsed = []
            invalid = False
            for formula, formula_type, column in zip(formulas, ("macro", "submacro"), ("O", "P"), strict=True):
                try:
                    empty = formula is None or isinstance(formula, str) and not formula.strip()
                    if empty:
                        if formula_type == "macro":
                            raise ExpressionError("Missing macro formula", 0)
                        parsed.append(None)
                    else:
                        parsed.append(parse_formula_strict(formula, formula_type))
                except ExpressionError as error:
                    invalid = True
                    diagnostics.append(
                        {
                            "sheet": _SHEET_NAME,
                            "row": row_idx,
                            "cell": f"{column}{row_idx}",
                            "formula_type": formula_type,
                            "kind": error.kind,
                            "position": error.position,
                            "message": error.message,
                        }
                    )
            if not invalid:
                parsed_rows.append((row_idx, parsed[0], parsed[1]))
    finally:
        wb.close()
    return parsed_rows, diagnostics
def transpile(excel_path: Path = _EXCEL_PATH, *, strict: bool = True) -> dict[str, Any]:
    """Delegate all rule compilation to the application compiler."""
    from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
        TranspilationError as CompilationError,
    )
    try:
        result = compile_workbook(excel_path, sheet_name=_SHEET_NAME, strict=strict)
    except CompilationError as error:
        print(str(error), file=sys.stderr)
        raise TranspilationError(error.diagnostics) from error
    for diagnostic in result["diagnostics"]:
        print(f"{diagnostic['sheet']}!{diagnostic['cell']}: {diagnostic['message']}", file=sys.stderr)
    return result
def _legacy_transpile(excel_path: Path = _EXCEL_PATH, *, strict: bool = True) -> dict[str, Any]:
    """Read rules without writing; strict mode rejects any invalid nonempty row.

    Non-strict mode returns accepted rules plus cell-level ``diagnostics`` and
    skips entire invalid rows, never converting invalid submacros to macro-only.
    """
    parsed_rows, diagnostics = _read_formula_rows(excel_path)
    if diagnostics:
        print(f"\nTRANSPILATION DIAGNOSTICS ({len(diagnostics)}):", file=sys.stderr)
        for diagnostic in diagnostics:
            print(
                f"  {diagnostic['sheet']}!{diagnostic['cell']} ({diagnostic['formula_type']}): "
                f"{diagnostic['kind']} at position {diagnostic['position']}: {diagnostic['message']}",
                file=sys.stderr,
            )
        if strict:
            raise TranspilationError(diagnostics)
    rules: list[dict[str, Any]] = []
    macro_categories: set[str] = set()
    macro_submacro: dict[str, set[str]] = {}
    for row_idx, macro_result, submacro_result in parsed_rows:
        macro_conditions, macro_value = macro_result
        # Determine if macro_only
        is_macro_only = submacro_result is None
        # Parse submacro formula if present
        submacro_conditions = None
        submacro_value = "Missing"
        if submacro_result is not None:
            submacro_conditions, submacro_value = submacro_result
        # Build rule
        rule: dict[str, Any] = {
            "rule_id": row_idx,  # Use Excel row number as stable ID
        }
        if is_macro_only:
            rule["macro_category"] = macro_value
            rule["submacro_category"] = "Missing"
            rule["conditions"] = macro_conditions
            rule["macro_only"] = True
        else:
            # Check for asymmetry between macro and submacro conditions
            assert submacro_conditions is not None
            common, only_macro, only_submacro = _conditions_differ(macro_conditions, submacro_conditions)
            if only_macro or only_submacro:
                # Asymmetric conditions — common conditions shared,
                # dimension-specific extras in macro_conditions/submacro_conditions
                rule["macro_category"] = macro_value
                rule["submacro_category"] = submacro_value
                rule["conditions"] = list(common)  # copy to avoid mutation
                if only_macro:
                    rule["macro_conditions"] = list(only_macro)
                if only_submacro:
                    rule["submacro_conditions"] = list(only_submacro)
            else:
                # Symmetric conditions (normal case)
                rule["macro_category"] = macro_value
                rule["submacro_category"] = submacro_value
                rule["conditions"] = macro_conditions
        rules.append(rule)
        macro_categories.add(macro_value)
        if not is_macro_only and submacro_value != "Missing":
            macro_submacro.setdefault(macro_value, set()).add(submacro_value)
    # Build the complete JSON structure
    # Count passes
    pass1 = [r for r in rules if not r.get("macro_only", False)]
    pass2 = [r for r in rules if r.get("macro_only", False)]
    print(f"Transpiled {len(rules)} rules: {len(pass1)} Pass 1, {len(pass2)} Pass 2 (macro_only)")
    # Build macro_submacro_mapping preserving existing format
    macro_submacro_mapping = {}
    for macro in sorted(macro_categories):
        subs = macro_submacro.get(macro, set())
        macro_submacro_mapping[macro] = sorted(subs)
    # Collect criteria columns with frequencies
    col_freq: dict[str, int] = {}
    for rule in rules:
        all_conds = rule.get("conditions", []) + rule.get("macro_conditions", []) + rule.get("submacro_conditions", [])
        for c in all_conds:
            columns = _expression_columns(c["expression"]) if "expression" in c else [c["column"]]
            for column in columns:
                col_freq[column] = col_freq.get(column, 0) + 1
        output = rule["submacro_category"]
        if output.startswith("{expression_v1: "):
            columns = _expression_columns(json.loads(output[len("{expression_v1: ") : -1]))
        elif output.startswith("{dynamic: "):
            columns = _expression_columns(parse_expression(output[len("{dynamic: ") : -1]))
        else:
            columns = []
        for column in columns:
            col_freq[column] = col_freq.get(column, 0) + 1
    criteria_columns = [{"column": col, "frequency": freq} for col, freq in sorted(col_freq.items(), key=lambda x: -x[1])]
    return {
        "control_id": "manual_entries_categorization",
        "version": "v002",
        "description": (
            "Categorization rules auto-transpiled from Mapping_Categorization_Formula.xlsx. "
            f"{len(pass1)} Pass 1 rules (macro+submacro), {len(pass2)} Pass 2 rules (macro_only). "
            "Evaluation: all rules applied independently, dedup, then unicity check per Key."
        ),
        "macro_categories": sorted(macro_categories),
        "macro_submacro_mapping": macro_submacro_mapping,
        "criteria_columns": criteria_columns,
        "rules": rules,
        "diagnostics": diagnostics,
        "conflict_resolution": {
            "strategy": "all_rules_dedup_unicity",
            "description": (
                "All rules are applied independently to every eligible row "
                "(reproducing EasyMorph IterateAndAppendResults). Results are "
                "deduplicated by (Key, category). If a row matches multiple "
                "rules with the same category, the dedup collapses them. "
                "If a row matches rules with different categories, the row "
                "stays Missing (intra-line unicity). Then a Key-level "
                "unicity check rejects any Key with 2+ distinct categories "
                "across its rows. Macro and submacro unicity are independent."
            ),
            "two_pass": True,
            "two_pass_description": (
                "Pass 1: rules with macro AND submacro (macro_only=false). "
                "Pass 2: macro-only rules (macro_only=true), applied only to "
                "rows still Missing after Pass 1. Pass 2 does not assign submacro."
            ),
        },
        "all_columns": [
            "Key",
            "Books",
            "Account_Typology",
            "Accounting_Application",
            "Accounting_Date",
            "Accounting_Entry_Comment",
            "Accounting_Interpretation_Date",
            "Accounting_Result",
            "Accounting_Type",
            "Accouting_Pnl_Type",
            "Amount_BaseCcy_M_EUR",
            "Area",
            "BU3",
            "BU3_BU5",
            "BU3_BU5_ShortName",
            "BU4",
            "BU5",
            "Contract_End_Date",
            "Contract_Start_Date",
            "Correction_Category",
            "Correction_Status_Label",
            "Correction_Type_Detail",
            "Counterparty_Activity_Code",
            "Department",
            "Department_FullName",
            "Department_SubService",
            "Department_SubService_FullName",
            "Desk",
            "Division_Manager",
            "eMatch_Product",
            "Entity_FullName",
            "Entity_ShortName",
            "Entry_Type",
            "Exception_root_cause",
            "Excluded_Section_Commentary",
            "FX_Rate",
            "GEAC_Value_Date",
            "Imputation_Date",
            "Is_PCI_Excluded",
            "Is_Section_Result_Excluded",
            "Localisation",
            "Macro_Category_OD",
            "Management_Application",
            "Mnemo_External_Party_FM",
            "Origin_Ccy",
            "PCI",
            "RDJ_Product_Code",
            "Section",
            "Section_T_NT",
            "Accounting_Event_Code",
            "TradeID",
            "User",
            "Macro_Category",
            "Submacro_Category",
        ],
        "output_segmentation": {
            "apac_entities": ["PA24F", "PA273", "PA275", "PA77H", "PA79E", "PA866", "PA868", "PA88D", "PA904", "PA80E", "PA98F"],
            "locations": ["HO", "APAC"],
            "pnl_crs_split": {
                "description": (
                    "PNL = comptes 5xx, 6xx (charges/produits) + comptes 566xx (OCI). "
                    "CRS = comptes hors 6 et 7 (evite double comptage avec PNL)."
                ),
                "pnl_account_prefixes": ["5", "6"],
                "oci_accounts_pattern": "566xx",
                "crs_exclude_prefixes": ["6", "7"],
            },
        },
    }
def main() -> None:
    """Transpile and write the JSON output."""
    result = transpile()
    rules = result["rules"]
    pass1 = [r for r in rules if not r.get("macro_only", False)]
    pass2 = [r for r in rules if r.get("macro_only", False)]
    # Validate
    asymmetric = [r for r in rules if r.get("macro_conditions") or r.get("submacro_conditions")]
    print(f"Asymmetric rules: {len(asymmetric)}")
    for r in asymmetric:
        print(f"  Rule {r['rule_id']}: macro_conditions={r.get('macro_conditions')}, submacro_conditions={r.get('submacro_conditions')}")
    # Write output
    _OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(_OUTPUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, ensure_ascii=False)
    print(f"\nWritten {len(rules)} rules to {_OUTPUT_PATH}")
    print(f"  Pass 1: {len(pass1)} rules (macro+submacro)")
    print(f"  Pass 2: {len(pass2)} rules (macro_only)")
if __name__ == "__main__":
    main()

