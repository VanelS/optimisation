"""Appels du modèle ML de catégorisation par lots, et lecture de ses décisions.

Seule responsabilité : découper les lignes à prédire en lots bornés, fusionner les réponses et dire si une décision
est applicable. Sorti de `manual_entries_categorization` sans changement de comportement.
"""

from __future__ import annotations

import math
from typing import Any

#: Rows per `contextualize_batch` call: the model contexts refuse more than MAX_ROWS (20 000).
_ML_BATCH_ROWS = 20_000


def _valid_ml_decision(decision: Any) -> bool:
    """A frozen-model decision is applied only if it is a finite score for a (macro, submacro) pair."""
    return (
        isinstance(decision, dict)
        and isinstance(decision.get("macro"), str)
        and isinstance(decision.get("submacro"), str)
        and bool(decision["macro"])
        and bool(decision["submacro"])
        and type(decision.get("score")) in (int, float)
        and math.isfinite(decision["score"])
        and 0 <= decision["score"] <= 1
    )


_ML_RESULT_KEYS = ("traces", "contexts", "decisions")


def _contextualize_in_batches(
    ml_context: Any, rows: list[dict[str, Any]], row_ids: list[int], imposed_macros: dict[int, str], **kwargs: Any
) -> dict[str, Any]:
    """Call ``contextualize_batch`` on consecutive slices of at most ``_ML_BATCH_ROWS`` rows and merge.

    Exact only because both contexts are row-local: every result key is a row ID, and
    `predict` builds features row by row from a frozen transform (no batch statistic).
    Campaign counters accumulate inside the context across calls.
    """
    from app.domain.categorization_ml_data import BatchMisalignedError, BatchResultIncompleteError

    if len(rows) != len(row_ids) or len(set(row_ids)) != len(row_ids):
        raise BatchMisalignedError("ML rows and row IDs are misaligned")
    merged: dict[str, dict[Any, Any]] = {}
    # An empty residual still makes one call, as before, so every result key is present.
    for start in range(0, max(len(rows), 1), _ML_BATCH_ROWS):
        batch_ids = row_ids[start : start + _ML_BATCH_ROWS]
        allowed = set(batch_ids)
        result = ml_context.contextualize_batch(
            rows[start : start + _ML_BATCH_ROWS],
            batch_ids,
            imposed_macros={idx: imposed_macros[idx] for idx in batch_ids if idx in imposed_macros},
            **kwargs,
        )
        if set(result) - set(_ML_RESULT_KEYS):
            raise BatchResultIncompleteError("Unexpected batch-level ML result key")
        for key, values in result.items():
            if not isinstance(values, dict) or set(values) - allowed:
                raise BatchResultIncompleteError("ML result is not indexed by the batch row IDs")
            merged.setdefault(key, {}).update(values)
    if set(merged.get("traces", {})) != set(row_ids):
        raise BatchResultIncompleteError("ML result misses eligible rows")
    return merged


def _assistance_from_trace(trace: dict[str, Any]) -> dict[str, Any] | None:
    """Top 3 model candidates as LLM assistance (non-exclusive, untrusted), or None when there are none."""
    candidates = [dict(item) for item in trace.get("candidates", [])[:3]]
    if not candidates:
        return None
    return {
        "suggestions": candidates,
        "score_kind": trace.get("score_kind"),
        "neighbors": [],
        "data_untrusted": True,
        "non_exclusive": True,
    }
