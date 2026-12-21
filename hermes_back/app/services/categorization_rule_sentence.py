"""What a categorization rule does, said in words (rule editor).

The sentence is written from the tree the engine evaluates, never from the text typed: it says what a run will do.
Every phrase is invariable (no agreement in gender or number), so that any column name reads correctly in it.
A negation is moved into the verb only where the engine reads both spellings the same way.
"""

from __future__ import annotations

from typing import Any, Final

from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    _assignment_node,
    parse_formula_strict,
)
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import ExpressionError, parse_expression

LANGUAGES: Final = ("fr", "en")
_CATEGORY: Final = {"macro": "Macro_Category", "submacro": "Submacro_Category"}

_FR: Final[dict[str, str]] = {
    "quote": "« {} »",
    "and": " et ",
    "or": " ou ",
    "not": "non ({})",
    "always": "dans tous les cas",
    "never": "jamais",
    "true": "vrai",
    "false": "faux",
    "empty_value": "vide",
    "=": "{} vaut {}",
    "<>": "{} ne vaut pas {}",
    ">": "{} est au-dessus de {}",
    ">=": "{} vaut au moins {}",
    "<": "{} est en dessous de {}",
    "<=": "{} vaut au plus {}",
    "empty": "{} est vide",
    "not_empty": "{} n'est pas vide",
    "contains": "{} contient {}",
    "not_contains": "{} ne contient pas {}",
    "in": "{} est parmi {}",
    "not_in": "{} n'est pas parmi {}",
    "in_list": "{} est dans la liste {} (séparateur {})",
    "not_in_list": "{} n'est pas dans la liste {} (séparateur {})",
    "starts": "{} commence par {}",
    "not_starts": "{} ne commence pas par {}",
    "ends": "{} se termine par {}",
    "not_ends": "{} ne se termine pas par {}",
    "left": "le début de {} ({} caractères)",
    "left_one": "le premier caractère de {}",
    "right": "la fin de {} ({} caractères)",
    "right_one": "le dernier caractère de {}",
    "len": "la longueur de {}",
    "find": "la position de {1} dans {0}",
    "then": " puis ",
    "if": "({1} si {0}, sinon {2})",
    "macro": "macro {}",
    "submacro": "sous-macro {}",
    "computed": "sous-macro calculée {}",
    "computed_macro": "macro calculée {}",
    "rule": "Si {} : {}.",
    "rule_always": "Dans tous les cas : {}.",
    "part": "{} si {}.",
    "list": ", ",
}
_EN: Final[dict[str, str]] = {
    "quote": '"{}"',
    "and": " and ",
    "or": " or ",
    "not": "not ({})",
    "always": "always",
    "never": "never",
    "true": "true",
    "false": "false",
    "empty_value": "empty",
    "=": "{} equals {}",
    "<>": "{} does not equal {}",
    ">": "{} is above {}",
    ">=": "{} is at least {}",
    "<": "{} is below {}",
    "<=": "{} is at most {}",
    "empty": "{} is empty",
    "not_empty": "{} is not empty",
    "contains": "{} contains {}",
    "not_contains": "{} does not contain {}",
    "in": "{} is one of {}",
    "not_in": "{} is not one of {}",
    "in_list": "{} is in the list {} (separator {})",
    "not_in_list": "{} is not in the list {} (separator {})",
    "starts": "{} starts with {}",
    "not_starts": "{} does not start with {}",
    "ends": "{} ends with {}",
    "not_ends": "{} does not end with {}",
    "left": "the start of {} ({} characters)",
    "left_one": "the first character of {}",
    "right": "the end of {} ({} characters)",
    "right_one": "the last character of {}",
    "len": "the length of {}",
    "find": "the position of {1} in {0}",
    "then": " then ",
    "if": "({1} if {0}, otherwise {2})",
    "macro": "macro {}",
    "submacro": "sub-macro {}",
    "computed": "computed sub-macro {}",
    "computed_macro": "computed macro {}",
    "rule": "If {}: {}.",
    "rule_always": "Always: {}.",
    "part": "{} if {}.",
    "list": ", ",
}
_PHRASES: Final = {"fr": _FR, "en": _EN}
_NEGATED: Final = {"=": "<>", "<>": "=", "!=": "="}


def _phrases(lang: str) -> dict[str, str]:
    return _PHRASES.get(lang, _FR)


def _is_text(node: dict[str, Any]) -> bool:
    return node["type"] == "literal" and type(node["value"]) is str


def _is_call(node: dict[str, Any], name: str) -> bool:
    return node["type"] == "call" and node["name"] == name


def _flat(node: dict[str, Any], op: str) -> list[dict[str, Any]]:
    """Operands of a chain of the same operator, left to right."""
    if node["type"] == "binary" and node["op"] == op:
        return [*_flat(node["left"], op), *_flat(node["right"], op)]
    return [node]


def _items(node: dict[str, Any], p: dict[str, str]) -> str | None:
    """`« a », « b »` for an IN whose list is written in the formula; None when it is computed."""
    if node["type"] == "membership":
        return p["list"].join(_value(item, p) for item in node["items"])
    values, delimiter = node["args"][1], node["args"][2]
    if _is_text(values) and _is_text(delimiter) and delimiter["value"]:
        # Same reading as the engine: entries split on the delimiter, then trimmed.
        return p["list"].join(p["quote"].format(item.strip()) for item in values["value"].split(delimiter["value"]))
    return None


def _membership(node: dict[str, Any], p: dict[str, str], *, negated: bool) -> str:
    subject = _value(node["value"] if node["type"] == "membership" else node["args"][0], p)
    listed = _items(node, p)
    if listed is not None:
        return p["not_in" if negated else "in"].format(subject, listed)
    return p["not_in_list" if negated else "in_list"].format(subject, _value(node["args"][1], p), _value(node["args"][2], p))


def _comparison(node: dict[str, Any], p: dict[str, str], *, negated: bool = False) -> str:
    op = "<>" if node["op"] == "!=" else node["op"]
    if negated:
        op = _NEGATED[op]
    left, right = node["left"], node["right"]
    if op in ("=", "<>"):
        if _is_text(right) and right["value"] == "":
            return p["empty" if op == "=" else "not_empty"].format(_value(left, p))
        for name, key in (("left", "starts"), ("right", "ends")):
            if _is_call(left, name) and _is_text(right):
                length = left["args"][1]
                # A prefix of another length never matches: it must not read as « commence par ».
                if length["type"] == "literal" and type(length["value"]) is int and length["value"] == len(right["value"]):
                    return p[key if op == "=" else f"not_{key}"].format(_value(left["args"][0], p), _value(right, p))
    return p[op].format(_value(left, p), _value(right, p))


def _value(node: dict[str, Any], p: dict[str, str]) -> str:
    """A value (text, number, column, computed text) as it reads inside a sentence."""
    kind = node["type"]
    if kind == "literal":
        value = node["value"]
        if type(value) is bool:
            return p["true" if value else "false"]
        return p["quote"].format(value) if type(value) is str else str(value)
    if kind == "column":
        return str(node["value"])
    if kind == "unary" and node["op"] in ("+", "-"):
        return f"{node['op']}{_value(node['operand'], p)}"
    if kind == "binary":
        if node["op"] == "&":
            return p["then"].join(_value(item, p) for item in _flat(node, "&"))
        if node["op"] in ("+", "-", "*", "/"):
            return f"{_grouped(node['left'], p)} {node['op']} {_grouped(node['right'], p)}"
    if kind == "call":
        name, args = node["name"], node["args"]
        if name in ("left", "right"):
            if args[1]["type"] == "literal" and args[1]["value"] == 1:
                return p[f"{name}_one"].format(_value(args[0], p))
            return p[name].format(_value(args[0], p), _value(args[1], p))
        if name == "len":
            return p["len"].format(_value(args[0], p))
        if name == "find":
            return p["find"].format(_value(args[0], p), _value(args[1], p))
        if name == "if":
            return p["if"].format(_condition(args[0], p), _value(args[1], p), _value(args[2], p))
    # A test used as a value (`[A] = ([B] = 'x')`): said as the test it is.
    return f"({_condition(node, p)})"


def _grouped(node: dict[str, Any], p: dict[str, str]) -> str:
    text = _value(node, p)
    return f"({text})" if node["type"] == "binary" and node["op"] in ("+", "-", "*", "/", "&") else text


def _condition(node: dict[str, Any], p: dict[str, str]) -> str:
    """A test (true or false for a row) as a clause."""
    kind = node["type"]
    if kind == "literal" and type(node["value"]) is bool:
        return p["always" if node["value"] else "never"]
    if kind == "binary":
        op = node["op"]
        if op in ("and", "or"):
            parts = []
            for item in _flat(node, op):
                text = _condition(item, p)
                nested = item["type"] == "binary" and item["op"] in ("and", "or")
                parts.append(f"({text})" if nested else text)
            return p[op].join(parts)
        if op in ("=", "<>", "!=", ">", ">=", "<", "<="):
            return _comparison(node, p)
    if kind == "membership" or _is_call(node, "in"):
        return _membership(node, p, negated=False)
    if kind == "call":
        if node["name"] == "contains":
            return p["contains"].format(_value(node["args"][0], p), _value(node["args"][1], p))
        if node["name"] == "isempty":
            return p["empty"].format(_value(node["args"][0], p))
    if kind == "unary" and node["op"] == "not":
        return _negation(node["operand"], p)
    return _value(node, p)


def _negation(node: dict[str, Any], p: dict[str, str]) -> str:
    kind = node["type"]
    if kind == "membership" or _is_call(node, "in"):
        return _membership(node, p, negated=True)
    if _is_call(node, "contains"):
        return p["not_contains"].format(_value(node["args"][0], p), _value(node["args"][1], p))
    if _is_call(node, "isempty"):
        return p["not_empty"].format(_value(node["args"][0], p))
    # `not (a = b)` and `a <> b` are the same test for the engine; an ordered comparison is not negated by its
    # opposite (it fails on incompatible values), so it keeps its `non (…)`.
    if kind == "binary" and node["op"] in _NEGATED:
        return _comparison(node, p, negated=True)
    if kind == "unary" and node["op"] == "not":
        return _condition(node["operand"], p)
    return p["not"].format(_condition(node, p))


def condition_sentence(expression: dict[str, Any], lang: str = "fr") -> str:
    """The clause of a test: `PCI vaut « 601000 » et Section n'est pas vide`."""
    return _condition(expression, _phrases(lang))


def _blank(formula: str | None) -> bool:
    return formula is None or not formula.strip()


def rule_sentence(macro_formula: str | None, submacro_formula: str | None, lang: str = "fr") -> str:
    """One or two sentences for the two formulas of a rule; empty when a formula does not compile."""
    p = _phrases(lang)
    parts: list[tuple[str, str]] = []
    try:
        for dimension, formula in (("macro", macro_formula), ("submacro", submacro_formula)):
            if formula is None or _blank(formula):
                continue
            parse_formula_strict(formula, dimension)
            test, output, _ = _assignment_node(parse_expression(formula), _CATEGORY[dimension])["args"]
            if _is_text(output):
                what = p[dimension].format(_value(output, p))
            else:
                what = p["computed" if dimension == "submacro" else "computed_macro"].format(_value(output, p))
            parts.append((_condition(test, p), what))
    except (ExpressionError, RecursionError):
        return ""
    if not parts:
        return ""
    if len({test for test, _ in parts}) > 1:
        return " ".join(p["part"].format(f"{what[0].upper()}{what[1:]}", test) for test, what in parts)
    test, whats = parts[0][0], p["list"].join(what for _, what in parts)
    if test == p["always"]:
        return p["rule_always"].format(whats)
    return p["rule"].format(test, whats)
