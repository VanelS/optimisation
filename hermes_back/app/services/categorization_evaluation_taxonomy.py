"""Macro/submacro taxonomy of a categorization run, derived from its frozen effective rules.

Synchronous helper: the frozen manifest is only read from the already loaded execution record.
A macro whose submacros are produced dynamically (or that has no declared submacro) accepts a free submacro.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from app.domain.categorization_evaluations import EvaluationValidationError
from app.services.ai.categorization_arbitration_service import CategorizationArbitrationService
from app.services.execution_manifest import manifest_digest
DYNAMIC_SUBMACRO_PREFIXES = ("{dynamic:", "{expression_v1:")
class TaxonomyUnavailable(RuntimeError):
    """The run has no trustworthy frozen rule set to validate categories against."""
@dataclass(frozen=True)
class Taxonomy:
    macros: dict[str, frozenset[str]]
    dynamic: frozenset[str]
def _effective_rules(found: Mapping) -> list[dict[str, Any]]:
    manifest = (found.get("transform_metrics") or {}).get("execution_manifest")
    if not isinstance(manifest, Mapping) or manifest.get("stage") != "rules_compiled":
        raise TaxonomyUnavailable("frozen effective rules unavailable")
    rules = manifest.get("effective_rules")
    if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
        raise TaxonomyUnavailable("frozen effective rules invalid")
    try:
        digest_matches = manifest_digest(rules) == manifest.get("effective_rules_digest")
    except (TypeError, ValueError):
        raise TaxonomyUnavailable("frozen effective rules invalid") from None
    if not digest_matches:
        raise TaxonomyUnavailable("frozen effective rules digest mismatch")
    return rules
def run_taxonomy(found: Mapping) -> Taxonomy:
    """Static macros with their submacros, plus the macros accepting a free submacro."""
    macros: dict[str, set[str]] = {}
    dynamic: set[str] = set()
    try:
        for rule in _effective_rules(found):
            if not rule.get("enabled", True) or rule.get("submacro_only"):
                continue
            macro = CategorizationArbitrationService._static_rule_output(rule, "macro")
            if not isinstance(macro, str) or not macro.strip() or macro == "Missing" or macro.startswith("{"):
                continue
            submacros = macros.setdefault(macro, set())
            if rule.get("macro_only"):
                continue
            submacro = CategorizationArbitrationService._static_rule_output(rule, "submacro")
            if not isinstance(submacro, str) or not submacro.strip() or submacro == "Missing":
                continue
            if submacro.startswith(DYNAMIC_SUBMACRO_PREFIXES):
                dynamic.add(macro)
            else:
                submacros.add(submacro)
    except (AttributeError, TypeError, KeyError):
        raise TaxonomyUnavailable("frozen effective rules invalid") from None
    dynamic.update(macro for macro, submacros in macros.items() if not submacros)
    return Taxonomy({macro: frozenset(submacros) for macro, submacros in macros.items()}, frozenset(dynamic))
def validate_pair(taxonomy: Taxonomy, macro: str, submacro: str | None) -> None:
    if macro not in taxonomy.macros:
        raise EvaluationValidationError(f"macro inconnue : {macro}")
    if submacro is not None and macro not in taxonomy.dynamic and submacro not in taxonomy.macros[macro]:
        raise EvaluationValidationError(f"sous-macro {submacro} non autorisée pour la macro {macro}")
def validate_edit(taxonomy: Taxonomy, state: Mapping, initial_macro: str | None, initial_submacro: str | None) -> None:
    """Validate only what the operator typed: an initial value is never checked against the taxonomy."""
    macro, submacro = state["business_macro"], state["business_submacro"]
    if macro is not None:
        validate_pair(taxonomy, macro, submacro)
    elif submacro is not None and submacro != initial_submacro and initial_macro in taxonomy.macros:
        validate_pair(taxonomy, initial_macro, submacro)
def validate_proposal(taxonomy: Taxonomy, macro: str | None, submacro: str | None) -> None:
    """Validate a DATR proposal pair (datr/final fields): every typed value must belong to the taxonomy."""
    if macro is not None:
        validate_pair(taxonomy, macro, submacro)
    elif submacro is not None:
        raise EvaluationValidationError("sous-macro sans macro")
def taxonomy_payload(taxonomy: Taxonomy) -> list[dict[str, Any]]:
    """Serializable taxonomy: sorted macros, sorted submacros, and whether the submacro is free text."""
    return [
        {"macro": macro, "submacros": sorted(taxonomy.macros[macro]), "dynamic_submacro": macro in taxonomy.dynamic}
        for macro in sorted(taxonomy.macros)
    ]

