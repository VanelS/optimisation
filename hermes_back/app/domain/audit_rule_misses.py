"""Compact evidence for rule evaluations that proposed nothing (``non_applicable``).

A categorization run evaluates every rule on every eligible row and dimension; about
98 % of those evaluations propose nothing. Writing one ``evaluation`` row and one
``evaluation_regle`` row for each of them dominated the cost of an audited run.

Nothing is dropped. Each such evaluation is kept as one small item in the row's
``audit-row-stages@2`` resource (additive ``rule_misses`` key), resolved against one
``audit-rule-miss-dictionary@1`` resource per invocation (stages, rules, test traces).
Readers rebuild the exact ``evaluation`` / ``evaluation_regle`` rows from them, so the
dossier, the path and the chat expose the same proofs as before.

An item is ``[stage_index, rank, rule_index, trace_index, dimension_index]``. The
operands read by the rules are stored once per row and stage, keyed by stage index.
The evaluation identifier is derived from the invocation, the stage and the rank,
which are unique within one run. Pure functions: no I/O, no database.

Validation is split because a publication reads resources in arbitrary order: the row
structure is checked alone (``summarize``), then every distinct summary is checked
against its dictionary (``check_summary``).
"""

import json
import re
from dataclasses import dataclass
from typing import Any

ROW_MISSES_VERSION = "audit-rule-misses@1"
DICTIONARY_VERSION = "audit-rule-miss-dictionary@1"
DIMENSIONS = ("macro", "sous_macro")
ITEM_WIDTH = 5
STRATEGY = "manual_entries_categorization"
STRATEGY_VERSION = "rule-invocation@1"
REASON = "no_candidate"
_DIGEST = re.compile(r"[0-9a-f]{64}")

Signature = tuple[int, frozenset[tuple[int, int]], frozenset[str]]


class RuleMissError(ValueError):
    """Invalid compact evidence; messages never contain row values."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def rule_columns(rule: dict[str, Any], dimension: str) -> list[str]:
    """Columns read by the conditions qualifying ``macro`` or ``submacro``, in rule order, without duplicates."""
    conditions = rule.get("conditions", []) + rule.get(f"{dimension}_conditions", [])
    return list(dict.fromkeys(condition["column"] for condition in conditions if "column" in condition))


def evaluation_id(invocation_id: str, stage: str, rank: int) -> str:
    return f"{invocation_id}.{stage}.{rank}"


def stage_rank(stage: str) -> int:
    return 2 if stage == "rules_pass2" else 1


def _is_index(value: Any) -> bool:
    return type(value) is int and value >= 0


def _require(condition: bool) -> None:
    if not condition:
        raise RuleMissError("invalid rule miss evidence")


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def validate_dictionary(dictionary: Any) -> None:
    _require(isinstance(dictionary, dict) and dictionary.get("schema_version") == DICTIONARY_VERSION)
    _require(_is_text(dictionary.get("execution_id")) and _is_text(dictionary.get("invocation_id")))
    stages, rules, traces = dictionary.get("stages"), dictionary.get("rules"), dictionary.get("traces")
    _require(isinstance(stages, list) and all(_is_text(stage) for stage in stages) and len(set(stages)) == len(stages))
    _require(isinstance(rules, list) and isinstance(traces, list))
    for rule in rules:
        _require(isinstance(rule, dict) and _is_text(rule.get("rule_id")) and _is_text(rule.get("regle_version")))
        _require(isinstance(rule.get("regle_empreinte"), str) and _DIGEST.fullmatch(rule["regle_empreinte"]) is not None)
        _require(rule.get("rule_ref") == f"resources/{rule['regle_empreinte']}.bin")
        columns = rule.get("columns")
        _require(isinstance(columns, dict) and set(columns) == set(DIMENSIONS))
        _require(all(isinstance(columns[name], list) and all(isinstance(column, str) for column in columns[name]) for name in DIMENSIONS))
    _require(all(isinstance(trace, list) and all(isinstance(event, dict) for event in trace) for trace in traces))


@dataclass(frozen=True)
class MissSummary:
    """What a row resource needs from its dictionary, independent of the row's size."""

    dictionary_ref: str
    execution_id: str
    invocation_id: str
    row_uid: str
    count: int
    max_trace: int
    signatures: frozenset[Signature]
    ranks: dict[int, list[int]]


def summarize(document: Any) -> MissSummary:
    """Validate the structure of one row resource's ``rule_misses``; no dictionary needed."""
    _require(isinstance(document, dict))
    _require(all(_is_text(document.get(key)) for key in ("execution_id", "invocation_id", "row_uid")))
    misses = document.get("rule_misses")
    _require(isinstance(misses, dict) and misses.get("version") == ROW_MISSES_VERSION)
    dictionary_ref = misses.get("dictionary_ref")
    _require(isinstance(dictionary_ref, str) and dictionary_ref.startswith("resources/"))
    items, operands = misses.get("items"), misses.get("operands")
    _require(isinstance(items, list) and isinstance(operands, dict))
    used: dict[int, set[tuple[int, int]]] = {}
    ranks: dict[int, list[int]] = {}
    seen: set[tuple[int, int]] = set()
    max_trace = -1
    for item in items:
        _require(isinstance(item, list) and len(item) == ITEM_WIDTH and all(_is_index(value) for value in item))
        stage_index, rank, rule_index, trace_index, dimension_index = item
        _require(dimension_index < len(DIMENSIONS) and (stage_index, rank) not in seen)
        seen.add((stage_index, rank))
        used.setdefault(stage_index, set()).add((rule_index, dimension_index))
        ranks.setdefault(stage_index, []).append(rank)
        max_trace = max(max_trace, trace_index)
    _require(set(operands) == {str(stage_index) for stage_index in used})
    signatures = set()
    for stage_index, pairs in used.items():
        stage_operands = operands[str(stage_index)]
        _require(isinstance(stage_operands, dict))
        for operand in stage_operands.values():
            _require(isinstance(operand, dict) and set(operand) == {"present", "value"})
            _require(type(operand["present"]) is bool and isinstance(operand["value"], str))
        signatures.add((stage_index, frozenset(pairs), frozenset(stage_operands)))
    return MissSummary(
        dictionary_ref=dictionary_ref,
        execution_id=document["execution_id"],
        invocation_id=document["invocation_id"],
        row_uid=document["row_uid"],
        count=len(items),
        max_trace=max_trace,
        signatures=frozenset(signatures),
        ranks=ranks,
    )


def check_summary(
    execution_id: str, invocation_id: str, max_trace: int, signatures: frozenset[Signature] | set[Signature], dictionary: dict
) -> None:
    """Check summarized rows against a dictionary already accepted by ``validate_dictionary``."""
    _require(dictionary["execution_id"] == execution_id and dictionary["invocation_id"] == invocation_id)
    _require(max_trace < len(dictionary["traces"]))
    stages, rules = dictionary["stages"], dictionary["rules"]
    for stage_index, pairs, columns in signatures:
        _require(stage_index < len(stages))
        for rule_index, dimension_index in pairs:
            _require(rule_index < len(rules) and set(rules[rule_index]["columns"][DIMENSIONS[dimension_index]]) <= columns)


def materialize(document: dict, dictionary: dict) -> list[tuple[dict, dict]]:
    """Rebuild ``(evaluation, evaluation_regle)`` rows, ordered by stage rank, rank and identifier.

    ``dictionary`` must already have passed ``validate_dictionary``.
    """
    summary = summarize(document)
    check_summary(summary.execution_id, summary.invocation_id, summary.max_trace, summary.signatures, dictionary)
    misses = document["rule_misses"]
    stages, rules, traces = dictionary["stages"], dictionary["rules"], dictionary["traces"]
    rebuilt = []
    for stage_index, rank, rule_index, trace_index, dimension_index in misses["items"]:
        stage, rule, dimension = stages[stage_index], rules[rule_index], DIMENSIONS[dimension_index]
        identifier = evaluation_id(summary.invocation_id, stage, rank)
        stage_operands = misses["operands"][str(stage_index)]
        columns = {column: stage_operands[column] for column in rule["columns"][dimension]}
        evaluation = {
            "schema_version": 1,
            "execution_id": summary.execution_id,
            "evaluation_id": identifier,
            "row_uid": summary.row_uid,
            "etape_id": stage,
            "etape_rang": stage_rank(stage),
            "etape_type": "regles",
            "strategie": STRATEGY,
            "strategie_version": STRATEGY_VERSION,
            "rang": rank,
            "dimension": dimension,
            "statut": "non_applicable",
            "champs_proposes": [],
            "champs_attribues": [],
            "macro_proposee": None,
            "sous_macro_proposee": None,
            "raison": REASON,
            "contexte_ref": rule["rule_ref"],
        }
        child = {
            "schema_version": 1,
            "execution_id": summary.execution_id,
            "evaluation_id": identifier,
            "regle_id": rule["rule_id"],
            "regle_version": rule["regle_version"],
            "regle_empreinte": rule["regle_empreinte"],
            "passe": stage,
            "dimension": dimension,
            "condition_echouee": None,
            "condition_ref": rule["rule_ref"],
            "tests_executes_json": canonical_json({"schema_version": "rule-trace@1", "events": traces[trace_index]}).decode(),
            "valeurs_avant_json": canonical_json({"schema_version": "audit-rule-operands@1", "columns": columns}).decode(),
            "valeurs_apres_json": None,
        }
        rebuilt.append((evaluation, child))
    rebuilt.sort(key=lambda pair: (pair[0]["etape_rang"], pair[0]["rang"], pair[0]["evaluation_id"]))
    return rebuilt

