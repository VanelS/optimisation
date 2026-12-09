"""Activité et chevauchement des règles de catégorisation. Module PUR.

Calcule, à partir des hits collectés pendant l'évaluation des règles, les
compteurs par règle (hits, exclusifs, multi-hits) et les paires de règles
ayant produit un hit sur une même ligne, en distinguant les paires
compatibles des paires en conflit.

Aucune entrée/sortie : le résultat est un dictionnaire JSON natif, consommé
par ``apply_rules`` (persistance) et par l'endpoint de rejeu.
"""
from __future__ import annotations
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from math import comb
from typing import Any
RULE_ACTIVITY_VERSION = 1
MAX_PERSISTED_OVERLAPS = 500
_DIMENSIONS = ("macro", "submacro")
@dataclass(frozen=True)
class RuleRef:
    """Identité et catégories déclarées d'une règle active."""
    rule_id: int
    pass_no: int
    macro_category: str
    submacro_category: str
@dataclass(frozen=True)
class RuleHit:
    """Résultat d'une règle sur une ligne.

    ``None`` signifie que la règle n'a pas produit de hit sur cette dimension.
    """
    rule_id: int
    macro: str | None = None
    submacro: str | None = None
class RuleHitCollector:
    """Accumule les hits par ``(passe, index de ligne)`` pendant l'évaluation."""
    def __init__(self) -> None:
        self._hits: dict[tuple[int, int], list[RuleHit]] = {}
    def record(self, pass_no: int, line_idx: int, hit: RuleHit) -> None:
        self._hits.setdefault((pass_no, line_idx), []).append(hit)
    def hits_by_line(self) -> dict[tuple[int, int], list[RuleHit]]:
        return self._hits
@dataclass
class _PairStats:
    rows: int = 0
    compatible_rows: int = 0
    conflict_rows: int = 0
    dimensions: set[str] = field(default_factory=set)
def _conflict_dimensions(first: RuleHit, second: RuleHit) -> list[str]:
    """Dimensions produites par les deux règles avec des catégories différentes."""
    pairs = {"macro": (first.macro, second.macro), "submacro": (first.submacro, second.submacro)}
    return [dim for dim in _DIMENSIONS if _differs(*pairs[dim])]
def _differs(left: str | None, right: str | None) -> bool:
    return left is not None and right is not None and left != right
def _is_hit(hit: RuleHit) -> bool:
    return hit.macro is not None or hit.submacro is not None
def _accumulate_line(
    active: Sequence[RuleHit],
    counters: dict[int, dict[str, int]],
    pair_stats: dict[tuple[int, int], _PairStats],
) -> None:
    is_multi = len(active) > 1
    for hit in active:
        bucket = counters.setdefault(hit.rule_id, {"hits": 0, "exclusive": 0, "multi": 0})
        bucket["hits"] += 1
        bucket["multi" if is_multi else "exclusive"] += 1
    for first, second in combinations(sorted(active, key=lambda h: h.rule_id), 2):
        stats = pair_stats.setdefault((first.rule_id, second.rule_id), _PairStats())
        stats.rows += 1
        dimensions = _conflict_dimensions(first, second)
        if dimensions:
            stats.conflict_rows += 1
            stats.dimensions.update(dimensions)
        else:
            stats.compatible_rows += 1
def _partner_counts(
    pair_stats: Mapping[tuple[int, int], _PairStats],
) -> tuple[dict[int, int], dict[int, int]]:
    overlap: dict[int, int] = {}
    conflict: dict[int, int] = {}
    for (rule_a, rule_b), stats in pair_stats.items():
        for rule_id in (rule_a, rule_b):
            overlap[rule_id] = overlap.get(rule_id, 0) + 1
            if stats.conflict_rows:
                conflict[rule_id] = conflict.get(rule_id, 0) + 1
    return overlap, conflict
def _rule_entry(ref: RuleRef, counters: dict[str, int], overlap: int, conflict: int) -> dict[str, Any]:
    return {
        "rule_id": ref.rule_id,
        "pass": ref.pass_no,
        "macro_category": ref.macro_category,
        "submacro_category": ref.submacro_category,
        "hits": counters.get("hits", 0),
        "exclusive_hits": counters.get("exclusive", 0),
        "multi_hits": counters.get("multi", 0),
        "overlap_partners": overlap,
        "conflict_partners": conflict,
    }
def _pair_entry(rule_a: int, rule_b: int, stats: _PairStats) -> dict[str, Any]:
    return {
        "rule_a": rule_a,
        "rule_b": rule_b,
        "rows": stats.rows,
        "compatible_rows": stats.compatible_rows,
        "conflict_rows": stats.conflict_rows,
        "conflict_dimensions": [dim for dim in _DIMENSIONS if dim in stats.dimensions],
    }
def _check(check_id: str, expected: int, actual: int) -> dict[str, Any]:
    return {"id": check_id, "ok": expected == actual, "expected": expected, "actual": actual}
def _build_checks(
    rules: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
    rows_with_hit: int,
    rows_evaluated: int,
    expected_pair_rows: int,
) -> list[dict[str, Any]]:
    total_hits = sum(rule["hits"] for rule in rules)
    total_split = sum(rule["exclusive_hits"] + rule["multi_hits"] for rule in rules)
    pair_rows = sum(pair["rows"] for pair in pairs)
    pair_split = sum(pair["compatible_rows"] + pair["conflict_rows"] for pair in pairs)
    return [
        _check("hits_equal_exclusive_plus_multi", total_hits, total_split),
        {
            "id": "rows_within_evaluated",
            "ok": rows_with_hit <= rows_evaluated,
            "expected": rows_evaluated,
            "actual": rows_with_hit,
        },
        _check("pair_rows_match_line_groups", expected_pair_rows, pair_rows),
        _check("pair_rows_split_compatible_conflict", pair_rows, pair_split),
    ]
def compute_rule_activity(
    refs: Sequence[RuleRef],
    hits_by_line: Mapping[tuple[int, int], Sequence[RuleHit]],
    *,
    rows_evaluated: int,
    max_pairs: int = MAX_PERSISTED_OVERLAPS,
) -> dict[str, Any]:
    """Calcule l'activité des règles et leurs chevauchements.

    Les règles d'une même passe sont seules comparables : deux hits sont en
    overlap uniquement s'ils concernent la même ligne et la même passe.
    """
    counters: dict[int, dict[str, int]] = {}
    pair_stats: dict[tuple[int, int], _PairStats] = {}
    lines_with_hit: set[int] = set()
    expected_pair_rows = 0
    for (_pass_no, line_idx), line_hits in hits_by_line.items():
        active = [hit for hit in line_hits if _is_hit(hit)]
        if not active:
            continue
        lines_with_hit.add(line_idx)
        expected_pair_rows += comb(len(active), 2)
        _accumulate_line(active, counters, pair_stats)
    overlap, conflict = _partner_counts(pair_stats)
    ordered_refs = sorted(refs, key=lambda ref: ref.rule_id)
    rules = [
        _rule_entry(ref, counters.get(ref.rule_id, {}), overlap.get(ref.rule_id, 0), conflict.get(ref.rule_id, 0)) for ref in ordered_refs
    ]
    all_pairs = sorted(
        (_pair_entry(rule_a, rule_b, stats) for (rule_a, rule_b), stats in pair_stats.items()),
        key=lambda pair: (pair["conflict_rows"] == 0, -pair["rows"], pair["rule_a"], pair["rule_b"]),
    )
    persisted_pairs = all_pairs[:max_pairs]
    rows_with_hit = len(lines_with_hit)
    conflicting = sum(1 for pair in all_pairs if pair["conflict_rows"] > 0)
    return {
        "version": RULE_ACTIVITY_VERSION,
        "rows_evaluated": rows_evaluated,
        "rows_with_hit": rows_with_hit,
        "rules": rules,
        "overlaps": persisted_pairs,
        "overlaps_truncated": len(all_pairs) > max_pairs,
        "summary": {
            "active_rules": len(ordered_refs),
            "rules_without_hit": sum(1 for rule in rules if rule["hits"] == 0),
            "rules_with_overlap": sum(1 for rule in rules if rule["overlap_partners"] > 0),
            "rules_in_conflict": sum(1 for rule in rules if rule["conflict_partners"] > 0),
            "overlapping_pairs": len(all_pairs),
            "conflicting_pairs": conflicting,
            "compatible_only_pairs": len(all_pairs) - conflicting,
        },
        "checks": _build_checks(rules, all_pairs, rows_with_hit, rows_evaluated, expected_pair_rows),
    }
