"""Synchronous campaign-local suggestions, never categorization decisions.

The registry is the trust boundary for JSON integrity, compatibility and manual
deployment evidence. No active reference is reread after construction. Historical
comments are untrusted data; only the effective LLM allowlist may leave this module.
"""
from __future__ import annotations
import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import date
from typing import Any
from app.domain.categorization_ml_data import (
    FEATURES,
    MAX_ROWS,
    MAX_TEXT,
    BatchMisalignedError,
    BatchTooLargeError,
    canonical,
    digest,
    taxonomy_pairs,
)
from app.services.categorization_ml_registry import RegistryError
COMMENT = "Accounting_Entry_Comment"
MAX_NEIGHBORS = 3
MAX_CONTEXT_TEXT = 120
MAX_CONTEXT_BYTES = 4096
MAX_DISTRIBUTION_VALUES = 64
RECOVERABLE = (
    RegistryError,
    sqlite3.Error,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    RuntimeError,
    ArithmeticError,
    MemoryError,
    ImportError,
)
# Intersection of the existing OD_CONTEXT_COLUMNS and the before-decision schema.
# Callers may narrow it, never expand it to arbitrary imported fields.
LLM_FEATURES = frozenset(FEATURES) - {"Ledger_Group"}
def _cutoff(period: str | None, predicted: str | date | None) -> date | None:
    try:
        dates = []
        if period is not None:
            if not isinstance(period, str) or not re.fullmatch(r"\d{4}-\d{2}", period):
                return None
            dates.append(date.fromisoformat(period + "-01"))
        if predicted is not None:
            if isinstance(predicted, date):
                dates.append(predicted)
            elif isinstance(predicted, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", predicted):
                dates.append(date.fromisoformat(predicted))
            else:
                return None
        return min(dates) if dates else None
    except ValueError:
        return None
def _tokens(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", text[:MAX_CONTEXT_TEXT].casefold())[:MAX_CONTEXT_TEXT])
class CampaignContext:
    """One synchronous owner per campaign; dictionaries returned are detached.

    rows contain raw before-decision features and optional identity metadata
    (period/entity/document/row_id or Document_Nb/Entity_ShortName). row_ids are
    the original workflow identities, not positional offsets. Unknown temporal
    availability or document identity disables retrieval, not prediction.
    """
    def __init__(
        self,
        run_id: str,
        taxonomy: dict[str, Any],
        features: tuple[str, ...],
        registry: Any,
        *,
        rules_hash: str | None = None,
        llm_context_columns: Sequence[str] | None = None,
    ) -> None:
        taxonomy_pairs(taxonomy)
        if not features or len(set(features)) != len(features) or set(features) - set(FEATURES):
            raise ValueError("Invalid before-decision feature schema")
        self._taxonomy = deepcopy(taxonomy)
        self._features = tuple(features)
        self._allowed = frozenset(taxonomy_pairs(taxonomy)[1])
        self._llm_features = (
            LLM_FEATURES & frozenset(features) & frozenset(LLM_FEATURES if llm_context_columns is None else llm_context_columns)
        )
        self._pin: dict[str, Any] = {"campaign_id": run_id, "mode": "off", "status": "off"}
        self._model: Any = None
        self._registry = registry
        self._index: tuple[Any, ...] = ()
        self._warnings: list[str] = []
        self._counts: Counter[str] = Counter()
        self._unknowns: Counter[str] = Counter()
        self._distributions: dict[str, Counter[str]] = defaultdict(Counter)
        self._cutoffs: set[str | None] = set()
        self._temporal: dict[str, Any] | None = None
        self._scope = {
            "taxonomy_sha256": digest(taxonomy),
            "features": list(features),
            "rules_hash": rules_hash,
            "population": "rules_q1_residual",
            "llm_context_columns": sorted(self._llm_features),
            "temporal_policy": "strict_before_min_period_prediction_v1",
        }
        if registry is None:
            return
        try:
            self._pin = deepcopy(registry.pin_campaign(run_id, deepcopy(taxonomy), list(features), context_scope=deepcopy(self._scope)))
            if self._pin["mode"] == "off":
                return
            if self._pin["mode"] not in {"shadow", "assist"} or self._pin["status"] != "ready":
                self._warnings.append("MODEL_UNAVAILABLE")
                return
            trained = tuple(self._pin["features"])
            if (
                self._pin["taxonomy_sha256"] != digest(taxonomy)
                or not trained
                or len(set(trained)) != len(trained)
                or set(trained) - set(features)
            ):
                raise ValueError("Incompatible pin")
            self._model = deepcopy(registry.load_pinned_model(self._pin, deepcopy(taxonomy)))
            if tuple(self._model.transform.features) != trained:
                raise ValueError("Incompatible model")
            self._features = trained
            self._llm_features &= frozenset(trained)
            self._scope["features"] = list(trained)
        except RECOVERABLE:
            self._model = None
            if self._pin.get("mode") == "off":
                self._pin.update(mode="unavailable", status="unavailable")
            self._warnings.append("MODEL_UNAVAILABLE")
            return
        try:
            snapshot = registry.snapshot(self._pin["dataset_id"])
            if snapshot.sha256 != self._pin["snapshot_sha256"] or snapshot.sha256 != self._pin["index_sha256"]:
                raise ValueError("Incompatible index")
            if snapshot.taxonomy != taxonomy or tuple(snapshot.features) != self._features:
                raise ValueError("Incompatible source")
            indices = tuple(registry.pinned_development_indices(self._pin))
            if len(indices) != len(set(indices)) or any(type(i) is not int or not 0 <= i < len(snapshot.examples) for i in indices):
                raise ValueError("Invalid source indices")
            # Keep original source indices for evaluation exclusions, never renumber.
            self._index = tuple((i, deepcopy(snapshot.examples[i])) for i in indices)
        except RECOVERABLE:
            self._warnings.append("INDEX_UNAVAILABLE")
    @property
    def pin(self) -> dict[str, Any]:
        return deepcopy(self._pin)
    def _neighbors(
        self, row: dict[str, Any], row_id: int | str, macro: str | None, cutoff: date | None, excluded: frozenset[int]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        if cutoff is None:
            return [], ["TEMPORAL_CUTOFF_ABSENT"]
        document = row.get("document", row.get("Document_Nb"))
        entity = row.get("entity", row.get("Entity_ShortName"))
        if any(type(value) not in {str, int} or not str(value).strip() for value in (document, entity)):
            return [], ["TARGET_IDENTITY_ABSENT"]
        document, entity = str(document).strip(), str(entity).strip()
        identity = str(row.get("row_id", row_id))
        matches = []
        target_tokens = _tokens(row.get(COMMENT) or "")
        for index, example in self._index:
            provenance = example.provenance
            if index in excluded or example.label not in self._allowed or (macro is not None and example.label[0] != macro):
                continue
            if (
                provenance.get("label_attestation") != "independent_business_validation"
                or provenance.get("inputs_attestation") != "captured_before_decision"
            ):
                continue
            if provenance["taxonomy_revision"] != self._taxonomy["revision"]:
                continue
            if date.fromisoformat(provenance["period"] + "-01") >= cutoff or date.fromisoformat(provenance["validated_at"]) >= cutoff:
                continue
            if provenance["row_id"] == identity:
                continue
            if provenance["document"].strip() == document and provenance["entity"].strip() == entity:
                continue
            business = tuple(key for key in self._features if key != COMMENT and row.get(key) and row.get(key) == example.features.get(key))
            tokens = _tokens(example.features.get(COMMENT, ""))
            lexical = len(tokens & target_tokens) / len(tokens | target_tokens) if tokens | target_tokens else 0.0
            if not business and not lexical:
                continue
            material = {
                "source_index": index,
                "reference": digest([self._pin.get("index_id"), list(example.identity)]),
                "period": provenance["period"],
                "macro": example.label[0],
                "submacro": example.label[1],
                "matched_features": list(business),
                "lexical_similarity": lexical,
                "data_untrusted": True,
                "features": {
                    key: example.features[key][:MAX_CONTEXT_TEXT] for key in sorted(self._llm_features) if example.features.get(key)
                },
            }
            matches.append((len(business), lexical, material["reference"], material))
        matches.sort(key=lambda item: (-item[0], -item[1], item[2]))
        return [item[3] for item in matches[:MAX_NEIGHBORS]], []
    def contextualize_batch(
        self,
        rows: list[dict[str, Any]],
        row_ids: Sequence[int | str],
        imposed_macros: Mapping[int | str, str | None] | Sequence[str | None] | None = None,
        *,
        prediction_period: str | None = None,
        prediction_date: str | date | None = None,
        excluded_indices: Sequence[int] = (),
    ) -> dict[str, Any]:
        if self._pin.get("mode") == "off" and not self._warnings:
            return {"traces": {}, "contexts": {}}
        if any(type(row_id) not in {str, int} for row_id in row_ids):
            raise ValueError("Row IDs must be strings or integers")
        if len(rows) > MAX_ROWS:
            raise BatchTooLargeError("Batch requires unique original row IDs aligned with rows")
        if len(rows) != len(row_ids) or len(set(row_ids)) != len(row_ids):
            raise BatchMisalignedError("Batch requires unique original row IDs aligned with rows")
        if any(type(index) is not int or index < 0 for index in excluded_indices):
            raise ValueError("Invalid excluded source indices")
        macros: list[str | None]
        if imposed_macros is None:
            macros = [None] * len(rows)
        elif isinstance(imposed_macros, Mapping):
            macros = [imposed_macros.get(row_id) for row_id in row_ids]
        else:
            macros = list(imposed_macros)
            if len(macros) != len(rows):
                raise ValueError("Macro constraints must align with original rows")
        traces: dict[int | str, Any] = {}
        contexts: dict[int | str, Any] = {}
        groups: dict[str | None, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
        for position, (row, row_id, macro) in enumerate(zip(rows, row_ids, macros, strict=True)):
            traces[row_id] = {
                "status": "unavailable",
                "mode": self._pin.get("mode", "off"),
                "model_id": self._pin.get("model_id"),
                "deployment_version": self._pin.get("deployment_version"),
                "index_id": self._pin.get("index_id"),
                "index_sha256": self._pin.get("index_sha256"),
                "candidates": [],
                "unknown_features": [],
                "warnings": list(self._warnings),
                "score_kind": "uncalibrated_conditional" if macro is not None else "uncalibrated_joint",
            }
            try:
                if not isinstance(row, dict) or (macro is not None and not isinstance(macro, str)):
                    raise ValueError("Invalid row")
                cells = {key: row.get(key) for key in self._features}
                if any(
                    value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT or "\x00" in value)
                    for value in cells.values()
                ):
                    raise ValueError("Invalid cells")
                if self._model is not None:
                    groups[macro].append((position, cells))
            except RECOVERABLE:
                traces[row_id]["warnings"].append("INVALID_INPUT")
        for macro, members in groups.items():
            try:
                predictions = self._model.predict([cells for _, cells in members], top_k=3, imposed_macro=macro)
                if len(predictions) != len(members):
                    raise ValueError("Incomplete batch")
            except RECOVERABLE:
                predictions = []
                for _, cells in members:
                    try:
                        predictions.append(self._model.predict([cells], top_k=3, imposed_macro=macro)[0])
                    except RECOVERABLE:
                        predictions.append(None)
            for (position, _), prediction in zip(members, predictions, strict=True):
                trace = traces[row_ids[position]]
                try:
                    if prediction is None:
                        raise ValueError("Prediction unavailable")
                    candidates = prediction["candidates"][:3]
                    if any(
                        (item["macro"], item["submacro"]) not in self._allowed
                        or (macro is not None and item["macro"] != macro)
                        or type(item["score"]) not in {int, float}
                        or not math.isfinite(item["score"])
                        for item in candidates
                    ):
                        raise ValueError("Invalid prediction")
                    trace["candidates"] = [{key: item[key] for key in ("macro", "submacro", "score")} for item in candidates]
                    trace["status"] = "suggested" if candidates else "abstained"
                    trace["unknown_features"] = [key for key in prediction["unknown_features"] if key in self._features]
                except RECOVERABLE:
                    trace["status"] = "unavailable"
                    trace["candidates"] = []
                    trace["unknown_features"] = []
                    trace["warnings"].append("PREDICTION_UNAVAILABLE")
        cutoff = _cutoff(prediction_period, prediction_date)
        temporal = {
            "prediction_period": prediction_period,
            "prediction_date": prediction_date.isoformat() if isinstance(prediction_date, date) else prediction_date,
            "cutoff": cutoff.isoformat() if cutoff is not None else None,
        }
        temporal_warnings = []
        try:
            if self._temporal is None and self._registry is not None:
                self._temporal = deepcopy(self._registry.pin_temporal_context(self._pin["campaign_id"], temporal))
            if self._temporal != temporal:
                temporal_warnings.append("CAMPAIGN_TEMPORAL_CONFLICT")
        except RECOVERABLE:
            temporal_warnings.append("TEMPORAL_CONTEXT_UNAVAILABLE")
        pinned_cutoff = self._temporal.get("cutoff") if self._temporal is not None else None
        self._cutoffs.add(pinned_cutoff)
        for row, row_id, macro in zip(rows, row_ids, macros, strict=True):
            trace = traces[row_id]
            trace["temporal_cutoff"] = pinned_cutoff
            trace["warnings"].extend(temporal_warnings)
            neighbors: list[dict[str, Any]] = []
            if "INVALID_INPUT" not in trace["warnings"] and self._index and not temporal_warnings:
                try:
                    neighbors, warnings = self._neighbors(row, row_id, macro, cutoff, frozenset(excluded_indices))
                    trace["warnings"].extend(warnings)
                except RECOVERABLE:
                    trace["warnings"].append("INDEX_UNAVAILABLE")
            trace["neighbors"] = [{key: value for key, value in item.items() if key != "features"} for item in neighbors]
            if self._pin.get("mode") == "assist" and trace["status"] != "unavailable":
                context = {
                    "suggestions": deepcopy(trace["candidates"]),
                    "score_kind": trace["score_kind"],
                    "neighbors": neighbors,
                    "data_untrusted": True,
                    "non_exclusive": True,
                }
                while len(canonical(context).encode("utf-8")) > MAX_CONTEXT_BYTES and context["neighbors"]:
                    context["neighbors"].pop()
                if len(canonical(context).encode("utf-8")) <= MAX_CONTEXT_BYTES:
                    contexts[row_id] = context
                else:
                    trace["warnings"].append("CONTEXT_BUDGET_EXCEEDED")
            self._counts["rows"] += 1
            self._counts[trace["status"]] += 1
            self._unknowns.update(trace["unknown_features"])
            if trace["candidates"]:
                self._distributions["suggested_couples"][
                    canonical([trace["candidates"][0]["macro"], trace["candidates"][0]["submacro"]])
                ] += 1
            if isinstance(row, dict) and "INVALID_INPUT" not in trace["warnings"]:
                for key in self._features:
                    # Hash values, retaining distributions without raw financial text.
                    value = digest(row.get(key) or "")
                    distribution = self._distributions[key]
                    if value not in distribution and len(distribution) >= MAX_DISTRIBUTION_VALUES:
                        value = "OTHER"
                    distribution[value] += 1
        return {"traces": traces, "contexts": contexts}
    def monitoring_summary(self, reference: dict[str, Any] | None = None) -> dict[str, Any]:
        rows = self._counts["rows"]
        result: dict[str, Any] = {
            "scope": deepcopy(self._scope),
            "model_id": self._pin.get("model_id"),
            "mode": self._pin.get("mode"),
            "status": self._pin.get("status"),
            "deployment_version": self._pin.get("deployment_version"),
            "index_id": self._pin.get("index_id"),
            "index_sha256": self._pin.get("index_sha256"),
            "prediction_cutoffs": sorted(self._cutoffs, key=lambda value: value or ""),
            "residual_count": rows,
            "counts": dict(sorted(self._counts.items())),
            "unknown_counts": dict(sorted(self._unknowns.items())),
            "abstention_rate": self._counts["abstained"] / rows if rows else None,
            "distributions": {key: dict(sorted(values.items())) for key, values in sorted(self._distributions.items())},
            "comparison": None,
            "warnings": list(self._warnings),
        }
        if reference is None:
            result["warnings"].append("REFERENCE_ABSENT")
        elif reference.get("scope") != self._scope:
            result["warnings"].append("REFERENCE_SCOPE_MISMATCH")
        elif not rows or not reference.get("residual_count"):
            result["warnings"].append("REFERENCE_SUPPORT_ABSENT")
        else:
            distances = {}
            for key, current in self._distributions.items():
                previous = reference.get("distributions", {}).get(key, {})
                old_total = sum(previous.values())
                total = sum(current.values())
                if old_total and total:
                    distances[key] = 0.5 * sum(
                        abs(current[value] / total - previous.get(value, 0) / old_total) for value in set(current) | set(previous)
                    )
            result["comparison"] = {"categorical_total_variation": distances, "descriptive_only": True}
        return result
    def persist_observations(self, summary: dict[str, Any] | None = None) -> dict[str, Any]:
        """Persist only internal aggregates, never caller-provided row traces.

        Call once after all residual batches. Registry idempotence/conflict rules
        apply; persistence failure cannot stop existing categorization decisions.
        """
        if self._registry is None or self._pin.get("mode") == "off":
            return {"status": "off", "warnings": []}
        if self._pin.get("status") == "unavailable":
            return {"status": "unavailable", "warnings": ["OBSERVATION_UNAVAILABLE"]}
        rows = self._counts["rows"]
        categories: Counter[str] = Counter()
        for couple, count in self._distributions.get("suggested_couples", {}).items():
            categories[digest(json.loads(couple))] += count
        metrics = {
            "rows": rows,
            "residual_rows": rows,
            "abstained": self._counts["abstained"] + self._counts["unavailable"],
            "unknown_features": dict(self._unknowns),
            "category_counts": dict(categories),
            "scope_sha256": digest(self._scope),
        }
        try:
            self._registry.observe(self._pin["campaign_id"], metrics, "system")
        except RECOVERABLE:
            return {"status": "unavailable", "warnings": ["OBSERVATION_UNAVAILABLE"]}
        return {"status": "persisted", "warnings": []}
def campaign_context(
    run_id: str,
    taxonomy: dict[str, Any],
    features: Sequence[str] | None = None,
    registry: Any = None,
    *,
    rules_hash: str | None = None,
    llm_context_columns: Sequence[str] | None = None,
) -> CampaignContext:
    return CampaignContext(
        run_id,
        taxonomy,
        tuple(features) if features is not None else FEATURES,
        registry,
        rules_hash=rules_hash,
        llm_context_columns=llm_context_columns,
    )
