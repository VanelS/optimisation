"""Frozen categorization model bundle: one data-only JSON file, no registry.

The bundle is produced offline (``scripts/export_categorization_model.py``) and
shipped as a plain file on a mounted volume. Loading is synchronous and does disk
IO plus JSON validation: call it from a worker thread, never from the event loop.
The optional pinned SHA-256 covers the whole file; ``load_model`` additionally
checks the internal payload digest, library versions and taxonomy fingerprint.
"""
from __future__ import annotations
import hashlib
import math
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from app.domain import categorization_ml_lgbm as lgbm
from app.domain.categorization_ml import Model
from app.domain.categorization_ml_data import (
    MAX_ROWS,
    MAX_TEXT,
    BatchMisalignedError,
    BatchTooLargeError,
    digest,
    parse_json,
    read_bounded,
    taxonomy_pairs,
)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_LOCK = threading.Lock()
_MODELS: dict[tuple[str, str, str], Model | lgbm.LgbmModel] = {}
MAX_BUNDLE_BYTES = lgbm.MAX_ARTIFACT_BYTES
def clear_cache() -> None:
    with _LOCK:
        _MODELS.clear()
def file_sha256(path: str | Path) -> str:
    """SHA-256 of the bundle file, as expected by the pinned deployment setting."""
    target = _resolve(path)
    return hashlib.sha256(read_bounded(target.name, target.parent, MAX_BUNDLE_BYTES)).hexdigest()
def _resolve(path: str | Path) -> Path:
    if not str(path).strip():
        raise ValueError("Bundle path is not configured")
    return Path(path).resolve(strict=True)
def _embedded_taxonomy(target: Path) -> dict[str, Any]:
    """Taxonomy stored in the bundle; ``load_model`` re-validates it against the payload digest and model classes."""
    envelope = parse_json(read_bounded(target.name, target.parent, MAX_BUNDLE_BYTES), MAX_BUNDLE_BYTES)
    taxonomy = envelope["payload"]["taxonomy"] if isinstance(envelope, dict) and isinstance(envelope.get("payload"), dict) else None
    if not isinstance(taxonomy, dict):
        raise TypeError("Bundle has no embedded taxonomy")
    return taxonomy
def load_bundle(
    path: str | Path,
    taxonomy: dict[str, Any] | None,
    expected_sha256: str | None = None,
    *,
    use_bundle_taxonomy: bool = False,
) -> Model | lgbm.LgbmModel:
    """Load and verify a bundle; any mismatch raises ``ValueError`` (fail-closed).

    The loader is chosen from the envelope ``format`` (decision tree or LightGBM); any other format is refused.

    By default the taxonomy given by the caller must equal the bundle's. With ``use_bundle_taxonomy`` (or ``taxonomy=None``)
    the bundle's own taxonomy is used: the model then predicts every couple it learned, whatever rules are active.
    """
    target = _resolve(path)
    actual = hashlib.sha256(read_bounded(target.name, target.parent, MAX_BUNDLE_BYTES)).hexdigest()
    if taxonomy is None or use_bundle_taxonomy:
        taxonomy = _embedded_taxonomy(target)
    if expected_sha256:
        expected = expected_sha256.strip().lower()
        if not _SHA256.fullmatch(expected) or expected != actual:
            raise ValueError("Bundle checksum does not match the pinned value")
    key = (str(target), actual, digest(taxonomy))
    with _LOCK:
        cached = _MODELS.get(key)
    if cached is not None:
        return cached
    model = lgbm.load_artifact(target.name, target.parent, taxonomy)
    with _LOCK:
        return _MODELS.setdefault(key, model)
MODES = ("shadow", "decide")
class BundleContext:
    """Campaign context over a frozen bundle (same contract as CampaignContext).

    ``shadow`` only traces. ``decide`` additionally returns, per row, either a
    ``decisions`` entry (top-1 score >= threshold: the caller may apply it) or an
    LLM ``contexts`` entry carrying the top-3 candidates (score below threshold).
    Never raises on a single bad row: that row is traced ``unavailable``. Scores
    are uncalibrated. No observation is persisted (no registry).
    """
    def __init__(
        self, model: Model | lgbm.LgbmModel, model_id: str, taxonomy: dict[str, Any], mode: str = "shadow", threshold: float | None = None
    ) -> None:
        if mode not in MODES:
            raise ValueError("Unsupported ML mode")
        if mode == "decide" and (
            not isinstance(threshold, int | float) or isinstance(threshold, bool) or not math.isfinite(threshold) or not 0 <= threshold <= 1
        ):
            raise ValueError("A confidence threshold in [0, 1] is required in decide mode")
        self._model = model
        self._allowed = frozenset(taxonomy_pairs(taxonomy)[1])
        self._features = tuple(model.transform.features)
        self._counts: Counter[str] = Counter()
        self._decisions: Counter[str] = Counter()
        self._threshold = threshold if mode == "decide" else None
        self.mode = mode
        self.pin: dict[str, Any] = {"mode": mode, "status": "ready", "model_id": model_id}
        # Full file digest and taxonomy fingerprint: recorded in the audit proof, never recomputed from the model.
        self.model_sha256: str | None = None
        self.taxonomy_sha256: str = digest(taxonomy)
        self._scope = {"taxonomy_sha256": digest(taxonomy), "features": list(self._features), "population": "rules_q1_residual"}
    def _trace(self, macro: str | None) -> dict[str, Any]:
        return {
            "status": "unavailable",
            "mode": self.mode,
            "model_id": self.pin["model_id"],
            "candidates": [],
            "unknown_features": [],
            "warnings": [],
            "score_kind": "uncalibrated_conditional" if macro is not None else "uncalibrated_joint",
        }
    def _valid(self, row: Any, macro: Any) -> bool:
        if not isinstance(row, dict) or (macro is not None and not isinstance(macro, str)):
            return False
        return all(
            (value := row.get(key)) is None or (isinstance(value, str) and len(value) <= MAX_TEXT and "\x00" not in value)
            for key in self._features
        )
    def _predict(self, cells: list[dict[str, Any]], macro: str | None) -> list[dict[str, Any] | None]:
        try:
            predictions = self._model.predict(cells, top_k=3, imposed_macro=macro)
            if len(predictions) == len(cells):
                return list(predictions)
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
            pass
        results: list[dict[str, Any] | None] = []
        for cell in cells:
            try:
                results.append(self._model.predict([cell], top_k=3, imposed_macro=macro)[0])
            except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
                results.append(None)
        return results
    def contextualize_batch(
        self,
        rows: list[dict[str, Any]],
        row_ids: Sequence[int | str],
        imposed_macros: Mapping[int | str, str | None] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        if len(rows) > MAX_ROWS:
            raise BatchTooLargeError("Batch requires unique original row IDs aligned with rows")
        if len(rows) != len(row_ids) or len(set(row_ids)) != len(row_ids):
            raise BatchMisalignedError("Batch requires unique original row IDs aligned with rows")
        macros = [(imposed_macros or {}).get(row_id) for row_id in row_ids]
        traces = {row_id: self._trace(macro) for row_id, macro in zip(row_ids, macros, strict=True)}
        groups: dict[str | None, list[int]] = defaultdict(list)
        for position, (row, row_id, macro) in enumerate(zip(rows, row_ids, macros, strict=True)):
            if self._valid(row, macro):
                groups[macro].append(position)
            else:
                traces[row_id]["warnings"].append("INVALID_INPUT")
        for macro, positions in groups.items():
            cells = [{key: rows[p].get(key) for key in self._features} for p in positions]
            for position, prediction in zip(positions, self._predict(cells, macro), strict=True):
                trace = traces[row_ids[position]]
                candidates = (prediction or {}).get("candidates", [])[:3]
                if prediction is None or any(
                    (c["macro"], c["submacro"]) not in self._allowed or (macro is not None and c["macro"] != macro) for c in candidates
                ):
                    trace["warnings"].append("PREDICTION_UNAVAILABLE")
                    continue
                trace["candidates"] = [{key: c[key] for key in ("macro", "submacro", "score")} for c in candidates]
                trace["status"] = "suggested" if candidates else "abstained"
                trace["unknown_features"] = [key for key in prediction["unknown_features"] if key in self._features]
        decisions: dict[int | str, dict[str, Any]] = {}
        contexts: dict[int | str, dict[str, Any]] = {}
        for row_id, trace in traces.items():
            self._counts["rows"] += 1
            self._counts[trace["status"]] += 1
            if self._threshold is None:
                continue
            if not trace["candidates"]:
                self._decisions["none"] += 1
                continue
            top = trace["candidates"][0]
            if top["score"] >= self._threshold:
                trace["decision"] = "accepted"
                decisions[row_id] = {**top, "model_id": self.pin["model_id"], "score_kind": trace["score_kind"]}
            else:
                trace["decision"] = "below_threshold"
                contexts[row_id] = {
                    "suggestions": [dict(candidate) for candidate in trace["candidates"]],
                    "score_kind": trace["score_kind"],
                    "neighbors": [],
                    "data_untrusted": True,
                    "non_exclusive": True,
                }
            self._decisions[trace["decision"]] += 1
        return {"traces": traces, "contexts": contexts, "decisions": decisions}
    def monitoring_summary(self) -> dict[str, Any]:
        rows = self._counts["rows"]
        return {
            "scope": dict(self._scope),
            "model_id": self.pin["model_id"],
            "mode": self.mode,
            "status": "ready",
            "residual_count": rows,
            "counts": dict(sorted(self._counts.items())),
            **(
                {"threshold": self._threshold, "decisions": {key: self._decisions[key] for key in ("accepted", "below_threshold", "none")}}
                if self._threshold is not None
                else {}
            ),
            "abstention_rate": self._counts["abstained"] / rows if rows else None,
            "warnings": [],
        }
    def persist_observations(self, summary: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"status": "off", "warnings": []}
def bundle_context(
    path: str | Path,
    taxonomy: dict[str, Any] | None,
    expected_sha256: str | None = None,
    *,
    mode: str = "shadow",
    threshold: float | None = None,
    use_bundle_taxonomy: bool = False,
) -> BundleContext:
    """Verified context; ``model_id`` is the first 12 hex digits of the file checksum.

    ``taxonomy=None`` or ``use_bundle_taxonomy`` makes the bundle's own taxonomy authoritative for the ML step;
    the LLM keeps its own filter by the active rules (it never sees a couple outside them).
    """
    model = load_bundle(path, taxonomy, expected_sha256, use_bundle_taxonomy=use_bundle_taxonomy)
    taxonomy = model.taxonomy
    file_digest = file_sha256(path)
    context = BundleContext(model, file_digest[:12], taxonomy, mode, threshold)
    context.model_sha256 = file_digest
    return context

