"""Synthèse de campagne de catégorisation (calcul pur, sans effet de bord).

Le back calcule les indicateurs ; le front se contente de les afficher.
Toutes les valeurs retournées sont des types natifs sérialisables en JSON.

Blocages : partition exclusive des lignes non OK, dans l'ordre de précédence
du juge ``process_control`` (``data/controls/.../v002.json``). Les catégories
``ko`` (macro ou sous-macro ``Missing``) priment sur les ``pending`` (conflit
de règle, ``Others``), ce qui garantit la réconciliation avec ``status_counts``.
"""
from __future__ import annotations
from collections import Counter
from typing import Any
import pandas as pd
AI_BORDERLINE_MARGIN = 0.05
COL_MACRO = "macro_category"
COL_SUBMACRO = "submacro_category"
COL_SOURCE = "categorization_source"
COL_RULE_CONFLICT = "rule_conflict"
_SOURCE_AI = "AI_FALLBACK"
_SOURCE_AI_UNRESOLVED = "AI_UNRESOLVED"
_OTHERS_CATEGORY = "Others"
ORIGINS = ("PREEXISTING", "Q1", "RULES_1", "RULES_2", "AI", "DISCARDED", "NONE")
ML_ORIGIN = "ML"
def _pct(part: float, total: float) -> float:
    return round(100.0 * float(part) / total, 1) if total else 0.0
def _coverage_block(frame: pd.DataFrame, default_category: str) -> dict[str, float]:
    total = len(frame)
    has_macro = frame[COL_MACRO] != default_category
    has_submacro = frame[COL_SUBMACRO] != default_category
    return {
        "macro_pct": _pct(has_macro.sum(), total),
        "submacro_pct": _pct(has_submacro.sum(), total),
        "pair_pct": _pct((has_macro & has_submacro).sum(), total),
    }
def _coverage_value_block(
    frame: pd.DataFrame,
    amounts: pd.Series | None,
    default_category: str,
) -> dict[str, Any] | None:
    if amounts is None:
        return None
    absolute = pd.to_numeric(amounts, errors="coerce").abs().fillna(0.0)
    total = float(absolute.sum())
    uncovered = float(absolute[frame[COL_MACRO] == default_category].sum())
    others = float(absolute[frame[COL_MACRO] == _OTHERS_CATEGORY].sum())
    return {
        "uncovered_amount_pct": _pct(uncovered, total),
        "others_amount_pct": _pct(others, total),
        "amount_column": "Net_Amount_Base_Ccy",
    }
def _blockers_block(frame: pd.DataFrame, default_category: str) -> dict[str, dict[str, Any]]:
    """Partition exclusive des lignes non OK, alignée sur le juge.

    Le juge applique ``macro_missing`` et ``submacro_missing`` (ko) avant
    ``rule_conflict`` et ``categorized_as_other`` (pending) : toute ligne avec
    une macro ou une sous-macro ``Missing`` est donc ``ko``, même en conflit.
    La source IA provient de ``workflow_source`` lorsqu'elle est présente
    (mode de réévaluation, où la source finale peut valoir ``PREEXISTING``).
    """
    source = _workflow_sources(frame)
    is_ko = (frame[COL_MACRO] == default_category) | (frame[COL_SUBMACRO] == default_category)
    ai_unresolved = source == _SOURCE_AI_UNRESOLVED
    technical = is_ko & ai_unresolved & frame["technical_failure"]
    rejected = is_ko & ai_unresolved & ~frame["technical_failure"]
    ai_pending = is_ko & frame["ai_eligible"] & ~frame["solicited"]
    missing = is_ko & ~(technical | rejected | ai_pending)
    rule_conflict = ~is_ko & frame[COL_RULE_CONFLICT]
    other = ~is_ko & ~frame[COL_RULE_CONFLICT] & (frame[COL_MACRO] == _OTHERS_CATEGORY)
    return {
        "ai_technical_failure": {"count": int(technical.sum()), "judged_status": "ko"},
        "ai_rejected": {"count": int(rejected.sum()), "judged_status": "ko"},
        "ai_pending": {"count": int(ai_pending.sum()), "judged_status": "ko"},
        "missing": {"count": int(missing.sum()), "judged_status": "ko"},
        "rule_conflict": {"count": int(rule_conflict.sum()), "judged_status": "pending"},
        "categorized_as_other": {"count": int(other.sum()), "judged_status": "pending"},
    }
def _workflow_sources(frame: pd.DataFrame) -> pd.Series:
    """Source du workflow (sans repli préexistant), ou source finale à défaut."""
    if "workflow_source" in frame.columns:
        return frame["workflow_source"]
    return frame[COL_SOURCE]
def _ai_block(frame: pd.DataFrame, ai: dict[str, Any]) -> dict[str, Any]:
    source = _workflow_sources(frame)
    solicited = frame["solicited"]
    technical = frame["technical_failure"]
    accepted = source == _SOURCE_AI
    scored = frame.loc[solicited & ~technical, "confidence"].astype(float)
    threshold = float(ai["threshold"])
    block: dict[str, Any] = {
        "enabled": bool(ai["enabled"]),
        "model": ai["model"],
        "threshold": threshold,
        "requested": int(solicited.sum()),
        "accepted": int(accepted.sum()),
        "rejected_incomplete": int((frame["ai_outcome"] == "rejected_incomplete").sum()),
        "rejected_below_threshold": int((frame["ai_outcome"] == "rejected_below_threshold").sum()),
        "technical_failure": int((technical & solicited).sum()),
        "not_solicited": int((frame["ai_eligible"] & ~solicited).sum()),
        "initial_conflicts_resolved": int((accepted & frame["initial_conflict"]).sum()),
        "confidence_mean": round(float(scored.mean()), 3) if not scored.empty else None,
        "confidence_median": round(float(scored.median()), 3) if not scored.empty else None,
        "borderline_accepted": int((accepted & (frame["confidence"] < threshold + AI_BORDERLINE_MARGIN)).sum()),
        "borderline_margin": AI_BORDERLINE_MARGIN,
        "batches": int(ai["batches"]),
        "duration_s": round(float(ai["duration_s"]), 3),
    }
    completion = ai.get("submacro_completion")
    block["submacro_completion"] = None
    if completion is not None:
        block["submacro_completion"] = {
            "enabled": bool(completion["enabled"]),
            "eligible": int(completion["eligible"]),
            "requested": int(completion["requested"]),
            "accepted": int(completion["accepted"]),
            "skipped_no_catalogue": int(completion["skipped_no_catalogue"]),
            "resolved_by_q1": int(completion.get("resolved_by_q1", 0)),
            "resolved_by_rules": int(completion.get("resolved_by_rules", 0)),
        }
    return block
def _step_block(step: dict[str, Any], before: tuple[list[str], list[str]], default_category: str) -> dict[str, Any]:
    macro, submacro = step["snapshot"]
    total = len(macro)
    resolved = {"macro": 0, "submacro": 0, "pair": 0}
    cumulative_counts = {"macro": 0, "submacro": 0, "pair": 0}
    reasons: Counter[str] = Counter()
    rows_in = 0
    for idx, (m, s) in enumerate(zip(macro, submacro, strict=True)):
        has_macro, has_submacro = m != default_category, s != default_category
        has_pair = has_macro and has_submacro
        old_macro, old_submacro = before[0][idx] != default_category, before[1][idx] != default_category
        cumulative_counts["macro"] += int(has_macro)
        cumulative_counts["submacro"] += int(has_submacro)
        cumulative_counts["pair"] += int(has_pair)
        resolved["macro"] += int(has_macro and not old_macro)
        resolved["submacro"] += int(has_submacro and not old_submacro)
        # An AI acceptance also requalifies a complete pair carrying a conflict.
        pair_resolved = has_pair and not (old_macro and old_submacro)
        if step["id"] in ("ai", "q1", "ml", "preexisting"):
            pair_resolved = step["eligible"][idx] and not step["reasons"][idx]
        resolved["pair"] += int(pair_resolved)
        if step["eligible"][idx]:
            rows_in += 1
            if step["reasons"][idx]:
                reasons[step["reasons"][idx]] += 1
    cumulative = {}
    for dimension, count in cumulative_counts.items():
        cumulative[dimension] = {"n": count, "pct": _pct(count, total)}
        cumulative[f"missing_{dimension}"] = {"n": total - count, "pct": _pct(total - count, total)}
    return {
        "id": step["id"],
        "started_at": step["started_at"],
        "ended_at": step["ended_at"],
        "duration_s": round(float(step["duration_s"]), 3),
        "rows_in": rows_in,
        "resolved": resolved,
        "unresolved": {"count": sum(reasons.values()), "reasons": dict(reasons)},
        "cumulative": cumulative,
        "details": step["details"],
    }
_PREEXISTING_STATUSES = ("NO_PREEXISTING", "CONFIRMED", "COMPLETED", "DIVERGED", "WORKFLOW_EMPTY", "WORKFLOW_INCOMPLETE")
_AI_REASONS = ("missing", "partial", "conflict")
def _preexisting_review_block(frame: pd.DataFrame) -> dict[str, Any]:
    """Comptes par statut de comparaison et envois IA ventilés par raison."""
    statuses = Counter(frame["preexisting_status"].tolist())
    reasons = frame["ai_submission_reason"]
    solicited = frame["solicited"]
    by_reason = {name: int((solicited & (reasons == name)).sum()) for name in _AI_REASONS}
    return {
        "status_counts": {name: int(statuses[name]) for name in _PREEXISTING_STATUSES},
        "ai_requested": int(solicited.sum()),
        "ai_requested_by_reason": by_reason,
    }
def build_campaign_summary(
    frame: pd.DataFrame,
    *,
    total_rows: int,
    not_fdi_rows: int,
    filtered: bool,
    default_category: str,
    amounts: pd.Series | None,
    q1: dict[str, Any],
    ai: dict[str, Any],
    steps: list[dict[str, Any]],
    reevaluate_preexisting: bool = False,
    blank_rows: int = 0,
) -> dict[str, Any]:
    """Build the native JSON v2 funnel in O(n) from five copied snapshots.

    ``blank_rows`` compte les lignes FDI sans ``Key``, exclues de ``frame`` :
    ``total_rows = fdi_rows + not_fdi_rows + blank_rows``.

    ``preexisting_review`` n'est renseigné que si ``reevaluate_preexisting`` est
    actif ; sinon il vaut ``None`` (sortie identique à l'existant).
    """
    fdi_rows = len(frame)
    before = ([default_category] * fdi_rows, [default_category] * fdi_rows)
    funnel = []
    for step in steps:
        funnel.append(_step_block(step, before, default_category))
        before = step["snapshot"]
    origin = {}
    for dimension in ("macro", "submacro"):
        counts = Counter(frame[f"{dimension}_resolved_by"].tolist())
        # "ML" is exposed only when the ML decision step ran: every other output stays identical.
        names = (*ORIGINS[:4], ML_ORIGIN, *ORIGINS[4:]) if any(step["id"] == "ml" for step in steps) else ORIGINS
        origin[dimension] = {name: int(counts[name]) for name in names}
    coverage = _coverage_block(frame, default_category)
    checks = []
    def check(identifier: str, expected: float, actual: float) -> None:
        checks.append({"id": identifier, "ok": expected == actual, "expected": expected, "actual": actual})
    check("total_rows", int(total_rows), fdi_rows + int(not_fdi_rows) + int(blank_rows))
    for dimension in ("macro", "submacro"):
        check(f"origin_{dimension}", fdi_rows, sum(origin[dimension].values()))
    for stage in funnel:
        dimension = "macro" if stage["id"] == "rules_pass2" else "pair"
        check(f"step_{stage['id']}", stage["rows_in"], stage["resolved"][dimension] + stage["unresolved"]["count"])
    for dimension in ("macro", "submacro", "pair"):
        check(f"final_{dimension}_pct", coverage[f"{dimension}_pct"], funnel[-1]["cumulative"][dimension]["pct"])
    return {
        "schema_version": 2,
        "volumetry": {
            "total_rows": int(total_rows),
            "fdi_rows": fdi_rows,
            "not_fdi_rows": int(not_fdi_rows),
            "blank_rows": int(blank_rows),
            "filtered": bool(filtered),
        },
        "steps": funnel,
        "final": {"coverage": coverage, "coverage_value": _coverage_value_block(frame, amounts, default_category), "origin": origin},
        "blockers": _blockers_block(frame, default_category),
        "ai": _ai_block(frame, ai),
        "q1": {
            "history_available": bool(q1["history_available"]),
            "mapping_size": int(q1["mapping_size"]),
            "ambiguous_keys_excluded": int(q1["ambiguous_keys_excluded"]),
        },
        "checks": checks,
        "preexisting_review": _preexisting_review_block(frame) if reevaluate_preexisting else None,
    }
