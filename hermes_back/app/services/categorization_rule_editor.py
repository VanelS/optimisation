"""A categorization rule written in the application as the two formulas of a mapping row (rule editor).

The business writes its rules as mapping formulas: the editor keeps that format. The two formulas are compiled by
the compiler of the mapping, as one row, so a rule saved here is the rule the import would give for the same row.
Any rule reopens as formulas (``categorization_rules_export.rule_formulas``), whether it came from a mapping file,
from this editor or from the former condition editor.

Nothing here writes: the routes save the rule list (``app.api.controls``).
"""

from __future__ import annotations

import copy
import re
from typing import Any, Final

import pandas as pd

from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
    FORMULA_COLUMNS,
    compile_mapping,
    expression_columns,
)
from app.services.categorization_rule_sentence import rule_sentence
from app.services.categorization_rules_export import RuleNotExportableError, rule_formulas

#: Columns a formula names without reading the data: the category a rule falls back on.
CATEGORY_COLUMNS: Final = ("Macro_Category", "Submacro_Category")
_CATEGORY: Final = {"macro": "Macro_Category", "submacro": "Submacro_Category"}
_COMPUTED: Final = ("{dynamic:", "{expression_v1:")
_MISSING: Final = {"fr": "Renseignez au moins une des deux formules.", "en": "Fill in at least one of the two formulas."}

# Messages of the compiler, said for the person who writes the formula. A message that is not here is shown as it is.
_FRENCH: Final[tuple[tuple[re.Pattern[str], str], ...]] = tuple(
    (re.compile(pattern), text)
    for pattern, text in (
        (r"Unterminated string", "Texte non fermé : il manque une apostrophe."),
        (r"Unsupported string escape", "Dans un texte, seule l'apostrophe peut être doublée ou précédée de \\."),
        (r"Unterminated or empty column reference", "Nom de colonne non fermé ou vide : une colonne s'écrit [Colonne]."),
        (r"Unsupported character or operator", "Caractère ou opérateur non pris en charge."),
        (r"Expected '(.+)'", "« {0} » attendu."),
        (r"Expected expression", "Une valeur ou une expression est attendue ici."),
        (r"Unexpected trailing token", "Texte en trop après la fin de la formule."),
        (r"IN requires a nonempty list", "IN attend une liste d'au moins une valeur."),
        (r"Unknown identifier '(.+)'", "Mot inconnu : {0}. Une colonne s'écrit entre crochets, un texte entre apostrophes."),
        (r"Unknown function or invalid arity: (.+)", "Fonction inconnue ou nombre d'arguments incorrect : {0}."),
        (r"Categorization formula must be an IF assignment", "La formule doit être de la forme if(condition, catégorie, [{category}])."),
        (r"Incoherent category guard; expected \[(.+)\]", "Garde incohérente : [{0}] attendu."),
        (r"Invalid fallback; expected \[(.+)\] or 'Missing'.*", "Dernier argument invalide : [{0}] ou 'Missing' attendu."),
        (r"Boolean expression required for categorization", "Une condition (vrai ou faux) est attendue ici."),
        (r"string expression required for categorization", "Un texte est attendu ici."),
        (r"number expression required for categorization", "Un nombre est attendu ici."),
        (r"Macro catalogue requires a static string output.*", "La macro doit être un texte fixe, entre apostrophes."),
        (r"(Token|Source size|Number size|Expression depth|AST depth|AST node) limit exceeded", "Formule trop longue ou trop imbriquée."),
    )
)


class RuleNumberTakenError(ValueError):
    """A new rule asks for the number of another rule."""


class RuleMissingError(LookupError):
    """The rule to edit is not in the list."""


def message(text: str, lang: str = "fr", dimension: str = "macro") -> str:
    """A compiler message for the person who writes the formula; unchanged in English or when it has no translation."""
    if lang != "fr":
        return text
    for pattern, french in _FRENCH:
        found = pattern.fullmatch(text)
        if found:
            return french.format(*found.groups(), category=_CATEGORY.get(dimension, _CATEGORY["macro"]))
    return text


def _blank(formula: str | None) -> bool:
    return formula is None or not formula.strip()


def compile_rule(
    macro_formula: str | None, submacro_formula: str | None, *, rule_id: int = 1, enabled: bool = True, lang: str = "fr"
) -> dict[str, Any]:
    """The rule of the two formulas, compiled as a mapping row: ``{"rule": dict | None, "diagnostics": [...]}``.

    A diagnostic names its formula (``dimension``), the zero-based ``position`` of the problem in the text typed,
    its ``kind`` and a ``message``. With a diagnostic there is no rule.
    """
    if _blank(macro_formula) and _blank(submacro_formula):
        diagnostic = {"dimension": "macro", "kind": "missing", "position": 0, "message": _MISSING.get(lang, _MISSING["fr"])}
        return {"rule": None, "diagnostics": [diagnostic]}
    row = {FORMULA_COLUMNS[0]: macro_formula, FORMULA_COLUMNS[1]: submacro_formula, "_source_row": rule_id}
    compiled = compile_mapping(pd.DataFrame([row], dtype=object), strict=False)
    diagnostics = [
        {
            "dimension": item["formula_type"],
            "kind": item["kind"],
            "position": item["position"],
            "message": message(item["message"], lang, item["formula_type"]),
        }
        for item in compiled["diagnostics"]
    ]
    if diagnostics:
        return {"rule": None, "diagnostics": diagnostics}
    return {"rule": {**compiled["rules"][0], "enabled": enabled}, "diagnostics": []}


def _shown_category(rule: dict[str, Any], dimension: str) -> str | None:
    """The category a dimension assigns, when it is a fixed text."""
    other = "submacro_only" if dimension == "macro" else "macro_only"
    value = rule[f"{dimension}_category"]
    return None if rule.get(other) or value.startswith(_COMPUTED) else value


def check(
    macro_formula: str | None, submacro_formula: str | None, *, rule_id: int = 1, enabled: bool = True, lang: str = "fr"
) -> dict[str, Any]:
    """What the editor shows while the formulas are typed: diagnostics, or the rule and what it does."""
    compiled = compile_rule(macro_formula, submacro_formula, rule_id=rule_id, enabled=enabled, lang=lang)
    rule = compiled["rule"]
    if rule is None:
        return {
            "valid": False,
            "diagnostics": compiled["diagnostics"],
            "rule": None,
            "description": "",
            "macro_category": None,
            "submacro_category": None,
            "submacro_computed": False,
            "columns": [],
        }
    columns: set[str] = set()
    for dimension in ("macro", "submacro"):
        tree = rule.get(f"{dimension}_assignment_expression")
        if tree is not None:
            columns.update(expression_columns(tree))
    return {
        "valid": True,
        "diagnostics": [],
        "rule": rule,
        "description": rule_sentence(macro_formula, submacro_formula, lang),
        "macro_category": _shown_category(rule, "macro"),
        "submacro_category": _shown_category(rule, "submacro"),
        "submacro_computed": not rule.get("macro_only") and rule["submacro_category"].startswith(_COMPUTED),
        "columns": sorted(columns.difference(CATEGORY_COLUMNS)),
    }


def open_rule(rule: dict[str, Any], lang: str = "fr") -> dict[str, Any]:
    """A rule as the editor shows it: its two formulas and what it does.

    A rule no formula can write (``editable`` false, with the ``reason``) opens with empty formulas: writing them
    replaces it.
    """
    opened: dict[str, Any] = {
        "rule_id": rule.get("rule_id"),
        "enabled": rule.get("enabled", True) is not False,
        "macro_formula": None,
        "submacro_formula": None,
        "description": "",
        "editable": True,
        "reason": None,
    }
    try:
        opened["macro_formula"], opened["submacro_formula"] = rule_formulas(rule)
    except RuleNotExportableError as error:
        opened.update(editable=False, reason=error.reason)
        return opened
    opened["description"] = rule_sentence(opened["macro_formula"], opened["submacro_formula"], lang)
    return opened


def next_rule_id(rules: list[dict[str, Any]]) -> int:
    """The number a new rule takes when none is asked: one past the highest in use."""
    return max((rule["rule_id"] for rule in rules if type(rule.get("rule_id")) is int), default=0) + 1


def put_rule(rules: list[dict[str, Any]], rule: dict[str, Any], *, create: bool) -> list[dict[str, Any]]:
    """The list with the rule added last (``create``) or replacing, in place, the rule of the same number."""
    place = next((index for index, existing in enumerate(rules) if existing.get("rule_id") == rule["rule_id"]), None)
    result = copy.deepcopy(rules)
    if create:
        if place is not None:
            raise RuleNumberTakenError(f"Le numéro {rule['rule_id']} est déjà celui d'une autre règle.")
        result.append(copy.deepcopy(rule))
    elif place is None:
        raise RuleMissingError(f"Règle de catégorisation {rule['rule_id']} introuvable.")
    else:
        result[place] = copy.deepcopy(rule)
    return result
