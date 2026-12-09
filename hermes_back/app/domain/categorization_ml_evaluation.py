"""Pure offline comparisons of four externally attested, precalculated LLM runs.

Bundle contract (JSON-compatible Python dict): records/taxonomy are M1 complete
imports; seed fixes the M1 partition, which MUST be temporal. expected contains
snapshot_sha256, taxonomy_sha256, protocol_sha256, model_sha256, model_train_ids,
model_frozen_at, baseline_run_id, baseline_config_sha256, llm_config_sha256,
prompt_sha256 (per variant), index_ids and q1_ids. IDs are four-string arrays
[period, entity, document, row_id]. Hashes are SHA256 hex, supplied by a trusted
caller, not authentication. protocol hash is recomputed over the M1 partition.

runs has exactly current/neighbors/ml/combined. Each run contains manifest,
predictions; manifest repeats snapshot/taxonomy/protocol/baseline/LLM hashes,
baseline_run_id, run_id, prompt_sha256, model_sha256 (ML variants else null),
index_sha256 (neighbors variants else null), frozen_at, attestation exactly
'precalculated_without_test_labels', attested_by, evidence_reference. Each
prediction has id, predicted_at, macro/submacro (both null means abstention),
retrieval_ids, and optional calls/tokens/latency_ms. Retrieval must be empty
without neighbors and a subset of expected.index_ids otherwise. Manifest index
hash is digest(sorted(index_ids)). frozen_at precedes the first test period;
predicted_at is inside each target period and precedes independent label review.
Expected model training IDs must exactly equal the M1 development IDs. All
index/Q-1 references belong to development and are available before prediction.

Optional features selects a M1 allowlist subset (default FEATURES).
Optional critical_classes is an array of static [macro,submacro] pairs;
bootstrap_replicates is 0..500 (default 200). This protocol never calls a LLM,
loads a model, promotes, activates, or interprets attestations as proven facts.
Reports contain provenance hashes, not confidential input text.
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict
from datetime import date
from typing import Any

from app.domain.categorization_ml_data import (
    FEATURES,
    MAX_BYTES,
    MAX_ROWS,
    MAX_TEXT,
    canonical,
    digest,
    prepare_snapshot,
    split_snapshot,
    taxonomy_pairs,
)

VARIANTS = ("current", "neighbors", "ml", "combined")
FORMAT = "hermes-offline-comparison-v1"


def _date(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Dates must be YYYY-MM-DD")
    date.fromisoformat(value)
    return value


def _hash(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Expected lowercase SHA256")
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise ValueError("Expected bounded nonempty text")
    return value


def _ids(values: Any) -> list[tuple[str, ...]]:
    if not isinstance(values, list) or len(values) > MAX_ROWS:
        raise ValueError("Expected bounded ID list")
    result = []
    for value in values:
        if not isinstance(value, list) or len(value) != 4:
            raise ValueError("ID must be [period,entity,document,row_id]")
        result.append(tuple(_text(part) for part in value))
    if len(result) != len(set(result)):
        raise ValueError("Duplicate IDs")
    return result


def _measure(
    truth: list[tuple[str, str]],
    predicted: list[tuple[str, str] | None],
    documents: list[tuple[str, ...]],
    classes: tuple[tuple[str, str], ...],
    critical: set[tuple[str, str]],
) -> dict[str, Any]:
    count = len(truth)
    correct = sum(a == b for a, b in zip(truth, predicted, strict=True))
    macro_correct = sum(b is not None and a[0] == b[0] for a, b in zip(truth, predicted, strict=True))
    supports: list[dict[str, Any]] = []
    for label in classes:
        tp = sum(a == label and b == label for a, b in zip(truth, predicted, strict=True))
        support = truth.count(label)
        predicted_count = predicted.count(label)
        supports.append(
            {
                "couple": list(label),
                "rows": support,
                "documents": len({doc for a, doc in zip(truth, documents, strict=True) if a == label}),
                "recall": tp / support if support else None,
                "f1": 2 * tp / (support + predicted_count) if support + predicted_count else None,
                "critical": label in critical,
            }
        )
    macro_f1 = []
    for macro in sorted({label[0] for label in classes}):
        support = sum(a[0] == macro for a in truth)
        predicted_count = sum(b is not None and b[0] == macro for b in predicted)
        tp = sum(a[0] == macro and b is not None and b[0] == macro for a, b in zip(truth, predicted, strict=True))
        if support:
            macro_f1.append(2 * tp / (support + predicted_count))
    learned_f1 = [item["f1"] for item in supports if item["rows"]]
    return {
        "rows": count,
        "documents": len(set(documents)),
        "couple_accuracy": correct / count,
        "couple_macro_f1": sum(learned_f1) / len(learned_f1),
        "macro_f1": sum(macro_f1) / len(macro_f1),
        "coverage": sum(b is not None for b in predicted) / count,
        "abstention": sum(b is None for b in predicted) / count,
        "conditional_submacro_accuracy": correct / macro_correct if macro_correct else None,
        "conditional_macro_correct_rows": macro_correct,
        "end_to_end_submacro_accuracy": correct / count,
        "macro_error_rows": count - macro_correct,
        "submacro_error_given_correct_macro_rows": macro_correct - correct,
        "classes": supports,
    }


def _interval(values: list[float]) -> list[float]:
    ordered = sorted(values)
    return [ordered[math.floor(0.025 * (len(ordered) - 1))], ordered[math.ceil(0.975 * (len(ordered) - 1))]]


def compare_variants(bundle: dict[str, Any]) -> dict[str, Any]:
    """Validate a complete bundle then report paired, descriptive measurements."""
    if not isinstance(bundle, dict) or len(canonical(bundle).encode("utf-8")) > MAX_BYTES:
        raise ValueError("Comparison bundle must be a bounded JSON object")
    required = {"records", "taxonomy", "seed", "expected", "runs"}
    if required - set(bundle) or set(bundle) - required - {"critical_classes", "bootstrap_replicates", "features"}:
        raise ValueError("Invalid comparison bundle schema")
    seed = bundle["seed"]
    replicates = bundle.get("bootstrap_replicates", 200)
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1 or type(replicates) is not int or not 0 <= replicates <= 500:
        raise ValueError("Invalid seed/bootstrap budget")
    features = bundle.get("features", list(FEATURES))
    if not isinstance(features, list) or any(not isinstance(feature, str) for feature in features):
        raise ValueError("Invalid comparison features")
    snapshot = prepare_snapshot(bundle["records"], bundle["taxonomy"], tuple(features))
    partition = split_snapshot(snapshot, seed)
    if not partition.protocol.startswith("temporal"):
        raise ValueError("Independent temporal test required for comparison")
    expected = bundle["expected"]
    common = ("snapshot_sha256", "taxonomy_sha256", "protocol_sha256", "baseline_config_sha256", "llm_config_sha256", "baseline_run_id")
    expected_keys = set(common) | {"model_sha256", "model_train_ids", "model_frozen_at", "prompt_sha256", "index_ids", "q1_ids"}
    if not isinstance(expected, dict) or set(expected) != expected_keys:
        raise ValueError("Invalid expected frozen configuration")
    for key in set(common) - {"baseline_run_id"} | {"model_sha256"}:
        _hash(expected[key])
    _text(expected["baseline_run_id"])
    protocol = {
        "seed": seed,
        "protocol": partition.protocol,
        "development": list(partition.development),
        "test": list(partition.test),
        "embargo": list(partition.embargo),
    }
    if (
        expected["snapshot_sha256"] != snapshot.sha256
        or expected["taxonomy_sha256"] != digest(snapshot.taxonomy)
        or expected["protocol_sha256"] != digest(protocol)
    ):
        raise ValueError("Snapshot/taxonomy/protocol mismatch")
    if not isinstance(expected["prompt_sha256"], dict) or set(expected["prompt_sha256"]) != set(VARIANTS):
        raise ValueError("Expected four explicit prompt hashes")
    for value in expected["prompt_sha256"].values():
        _hash(value)
    by_id = {row.identity: row for row in snapshot.examples}
    development_ids = {snapshot.examples[i].identity for i in partition.development}
    test_ids = sorted(snapshot.examples[i].identity for i in partition.test)
    test_id_set = set(test_ids)
    if set(_ids(expected["model_train_ids"])) != development_ids:
        raise ValueError("Model training IDs must exactly match development; test leakage forbidden")
    index_ids = set(_ids(expected["index_ids"]))
    q1_ids = set(_ids(expected["q1_ids"]))
    if (index_ids | q1_ids) - development_ids:
        raise ValueError("Index/Q-1 contains test, future, embargo or unknown IDs")
    first_test = min(identity[0] for identity in test_ids) + "-01"
    model_frozen = _date(expected["model_frozen_at"])
    if model_frozen >= first_test or any(by_id[identity].provenance["validated_at"] > model_frozen for identity in development_ids):
        raise ValueError("Model frozen before training labels available or after test begins")
    critical = bundle.get("critical_classes", [])
    classes = taxonomy_pairs(snapshot.taxonomy)[1]
    if (
        not isinstance(critical, list)
        or len(critical) > len(classes)
        or any(not isinstance(pair, list) or len(pair) != 2 or tuple(pair) not in classes for pair in critical)
    ):
        raise ValueError("Critical classes must be explicit static taxonomy couples")
    critical_set = {tuple(pair) for pair in critical}
    runs = bundle["runs"]
    if not isinstance(runs, dict) or set(runs) != set(VARIANTS):
        raise ValueError("Exactly four variants required")
    predictions: dict[str, list[tuple[str, str] | None]] = {}
    ordered_rows: dict[str, list[dict[str, Any]]] = {}
    run_ids = set()
    for variant in VARIANTS:
        run = runs[variant]
        if not isinstance(run, dict) or set(run) != {"manifest", "predictions"}:
            raise ValueError("Invalid run schema")
        manifest = run["manifest"]
        manifest_keys = set(common) | {
            "run_id",
            "prompt_sha256",
            "model_sha256",
            "index_sha256",
            "frozen_at",
            "attestation",
            "attested_by",
            "evidence_reference",
        }
        if not isinstance(manifest, dict) or set(manifest) != manifest_keys:
            raise ValueError("Invalid run manifest")
        if any(manifest[key] != expected[key] for key in common) or manifest["prompt_sha256"] != expected["prompt_sha256"][variant]:
            raise ValueError("Run configuration/prompt mismatch")
        run_id = _text(manifest["run_id"])
        if run_id in run_ids or (variant == "current" and run_id != expected["baseline_run_id"]):
            raise ValueError("Duplicate or mismatched baseline run ID")
        run_ids.add(run_id)
        if manifest["attestation"] != "precalculated_without_test_labels":
            raise ValueError("Precalculated predictions require no-test-label attestation")
        _text(manifest["attested_by"])
        _text(manifest["evidence_reference"])
        frozen = _date(manifest["frozen_at"])
        if frozen >= first_test or frozen < model_frozen:
            raise ValueError("Run configuration not frozen before independent test")
        if manifest["model_sha256"] != (expected["model_sha256"] if variant in {"ml", "combined"} else None):
            raise ValueError("Incompatible model hash")
        if manifest["index_sha256"] != (digest(sorted(index_ids)) if variant in {"neighbors", "combined"} else None):
            raise ValueError("Incompatible index hash")
        rows = run["predictions"]
        if not isinstance(rows, list) or len(rows) != len(test_ids):
            raise ValueError("All variants must predict exactly the same test IDs")
        mapped = {}
        for row in rows:
            keys = {"id", "predicted_at", "macro", "submacro", "retrieval_ids"}
            if not isinstance(row, dict) or keys - set(row) or set(row) - keys - {"calls", "tokens", "latency_ms"}:
                raise ValueError("Invalid prediction row schema")
            identity = _ids([row["id"]])[0]
            if identity not in test_id_set or identity in mapped:
                raise ValueError("Mismatched/duplicate test ID")
            predicted_at = _date(row["predicted_at"])
            if predicted_at[:7] != identity[0] or predicted_at < frozen or by_id[identity].provenance["validated_at"] <= predicted_at:
                raise ValueError("Prediction must precede independent label review and belong to target period")
            referenced = set(_ids(row["retrieval_ids"]))
            if referenced - index_ids or (variant not in {"neighbors", "combined"} and referenced):
                raise ValueError("Invalid retrieval references")
            for historical in referenced | q1_ids:
                if (
                    historical[:3] == identity[:3]
                    or by_id[historical].fingerprint == by_id[identity].fingerprint
                    or historical[0] >= identity[0]
                    or by_id[historical].provenance["validated_at"] >= predicted_at
                ):
                    raise ValueError("Retrieval/Q-1 temporal or document/template leakage")
            label = None if row["macro"] is None and row["submacro"] is None else (row["macro"], row["submacro"])
            if label is not None and label not in classes:
                raise ValueError("Unknown/dynamic prediction couple")
            for key in ("calls", "tokens", "latency_ms"):
                value = row.get(key)
                if value is not None and (
                    type(value) not in {int, float}
                    or not math.isfinite(value)
                    or not 0 <= value <= 1e12
                    or (key != "latency_ms" and type(value) is not int)
                ):
                    raise ValueError("Invalid optional telemetry")
            mapped[identity] = row
        ordered_rows[variant] = [mapped[identity] for identity in test_ids]
        predictions[variant] = [None if row["macro"] is None else (row["macro"], row["submacro"]) for row in ordered_rows[variant]]
    if any(
        [row["predicted_at"] for row in ordered_rows[variant]] != [row["predicted_at"] for row in ordered_rows["current"]]
        for variant in VARIANTS
    ):
        raise ValueError("Variants must use identical prediction dates")
    truth = [by_id[identity].label for identity in test_ids]
    documents = [identity[:3] for identity in test_ids]
    results = {variant: _measure(truth, predictions[variant], documents, classes, critical_set) for variant in VARIANTS}
    residual_positions = [i for i, identity in enumerate(test_ids) if by_id[identity].residual is True]
    residual_metrics = (
        {
            variant: _measure(
                [truth[i] for i in residual_positions],
                [predictions[variant][i] for i in residual_positions],
                [documents[i] for i in residual_positions],
                classes,
                critical_set,
            )
            for variant in VARIANTS
        }
        if residual_positions
        else None
    )
    telemetry = {}
    for key in ("calls", "tokens", "latency_ms"):
        available = all(all(row.get(key) is not None for row in ordered_rows[variant]) for variant in VARIANTS)
        telemetry[key] = {variant: sum(row[key] for row in ordered_rows[variant]) for variant in VARIANTS} if available else None
    disagreements = {
        variant: sum(a != b for a, b in zip(predictions["current"], predictions[variant], strict=True)) / len(truth)
        for variant in VARIANTS[1:]
    }
    deltas = {variant: results[variant]["couple_accuracy"] - results["current"]["couple_accuracy"] for variant in VARIANTS[1:]}
    group_by_id = {row.identity: group for row, group in zip(snapshot.examples, snapshot.groups, strict=True)}
    groups: dict[str, list[int]] = defaultdict(list)
    for index, identity in enumerate(test_ids):
        groups[group_by_id[identity]].append(index)
    intervals = None
    if replicates and len(groups) >= 2 and replicates * len(truth) <= 2_000_000:
        rng = random.Random(seed)
        group_list = sorted(groups)
        samples: dict[str, list[float]] = {variant: [] for variant in VARIANTS[1:]}
        for _ in range(replicates):
            indices = [i for _ in group_list for i in groups[rng.choice(group_list)]]
            baseline = sum(predictions["current"][i] == truth[i] for i in indices)
            for variant in VARIANTS[1:]:
                samples[variant].append((sum(predictions[variant][i] == truth[i] for i in indices) - baseline) / len(indices))
        intervals = {variant: _interval(values) for variant, values in samples.items()}
    report = {
        "format": FORMAT,
        "bundle_sha256": digest(bundle),
        "snapshot_sha256": snapshot.sha256,
        "taxonomy_sha256": digest(snapshot.taxonomy),
        "protocol": protocol,
        "protocol_sha256": digest(protocol),
        "matched_ids_sha256": digest(test_ids),
        "matched_ids": [list(identity) for identity in test_ids],
        "source_hashes": {variant: digest(runs[variant]) for variant in VARIANTS},
        "expected_sha256": digest(expected),
        "exclusions": list(snapshot.excluded),
        "embargo_ids": [list(snapshot.examples[i].identity) for i in partition.embargo],
        "metrics": results,
        "residual_metrics": residual_metrics,
        "telemetry_totals": telemetry,
        "disagreement_with_current": disagreements,
        "accuracy_delta_vs_current": deltas,
        "bootstrap": {
            "method": "paired_document_template_cluster_percentile_95_descriptive",
            "independent_groups": len(groups),
            "seed": seed,
            "requested_replicates": replicates,
            "intervals": intervals,
        },
        "recommendation": {"kind": "descriptive_only", "activation_allowed": False, "gain_claim": None},
        "limits": [
            "Attestations and supplied hashes require external provenance audit; hashes are not authentication",
            "No real LLM calls, promotion, calibration, cost conversion or deployment performance claim",
            "Accuracy bootstrap only; small document/class supports are descriptive, not proof of credible gain",
            "Test reuse for model/prompt selection invalidates independence; renew held-out periods",
            "Telemetry omitted unless complete for all four variants; latency totals are not concurrent wall time",
            "Static taxonomy couples only; dynamic formulas not evaluated; critical classes have no fabricated threshold",
            "M1 fingerprint is a conservative heuristic; no universal duplicate-detection guarantee",
        ],
    }
    report["report_sha256"] = digest(report)
    return report


def categorical_drift(current: dict[str, Any], reference: dict[str, Any] | None = None) -> dict[str, Any]:
    """Unlabelled aggregate drift; no truth inference or alert/retraining threshold.

    Each sample is {scope:{taxonomy_sha256,features_sha256,rules_sha256}, rows:
    [{features:{allowlisted string/null cells}, abstained:bool}]}. Reference must
    have identical scope. Counts are exact up to 64 categories per feature;
    excessive cardinality is explicitly unmeasured, not silently bucketed.
    """

    def summarize(sample: dict[str, Any]) -> tuple[dict[str, Any], int, int, dict[str, Counter[str]]]:
        if not isinstance(sample, dict) or set(sample) != {"scope", "rows"} or len(canonical(sample).encode("utf-8")) > MAX_BYTES:
            raise ValueError("Invalid bounded drift sample")
        scope = sample["scope"]
        if not isinstance(scope, dict) or set(scope) != {"taxonomy_sha256", "features_sha256", "rules_sha256"}:
            raise ValueError("Drift requires explicit comparable scope")
        for value in scope.values():
            _hash(value)
        rows = sample["rows"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise ValueError("Drift rows must be 1..20000")
        counts: dict[str, Counter[str]] = defaultdict(Counter)
        abstained = 0
        schema = None
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"features", "abstained"} or type(row["abstained"]) is not bool:
                raise ValueError("Invalid drift row")
            features = row["features"]
            if not isinstance(features, dict) or not features or set(features) - set(FEATURES):
                raise ValueError("Invalid drift feature allowlist")
            if schema is None:
                schema = sorted(features)
            if sorted(features) != schema:
                raise ValueError("Drift feature schema mismatch")
            for key, value in features.items():
                if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT):
                    raise ValueError("Invalid drift cell")
                counts[key][value or ""] += 1
            abstained += row["abstained"]
        if scope["features_sha256"] != digest(schema):
            raise ValueError("Drift feature hash mismatch")
        return scope, len(rows), abstained, counts

    scope, size, abstained, counts = summarize(current)
    previous = summarize(reference) if reference is not None else None
    if previous and (previous[0] != scope or set(previous[3]) != set(counts)):
        raise ValueError("Drift reference scope mismatch")
    features = {}
    for key, distribution in sorted(counts.items()):
        baseline = previous[3][key] if previous else None
        categories = sorted(set(distribution) | (set(baseline) if baseline is not None else set()))
        if len(categories) > 64:
            features[key] = {"status": "cardinality_unmeasured", "categories": len(categories), "unknown_rate": None, "psi": None}
            continue
        psi = None
        unknown_rate = None
        if baseline is not None and previous is not None:
            unknown_rate = sum(value for category, value in distribution.items() if category not in baseline) / size
            # Additive 0.5 smoothing is an explicit numerical convention only.
            psi = 0.0
            for category in categories:
                p = (baseline[category] + 0.5) / (previous[1] + 0.5 * len(categories))
                q = (distribution[category] + 0.5) / (size + 0.5 * len(categories))
                psi += (q - p) * math.log(q / p)
        features[key] = {
            "status": "exploratory" if previous else "reference_absent",
            "counts": dict(sorted(distribution.items())),
            "unknown_rate": unknown_rate,
            "psi": psi,
        }
    report = {
        "scope": scope,
        "rows": size,
        "reference_rows": previous[1] if previous else None,
        "abstention": abstained / size,
        "reference_abstention": previous[2] / previous[1] if previous else None,
        "features": features,
        "current_sha256": digest(current),
        "reference_sha256": digest(reference) if reference else None,
        "limits": [
            "Exploratory smoothed categorical PSI; no universal threshold, alert or automatic retraining",
            "Small row/document support and missing reference prevent robust drift conclusions",
            "Unknown is relative to baseline observed categories, not model OHE vocabulary",
            "Changed taxonomy/features/rules scope requires separate baseline; no quality inference from disagreement",
        ],
    }
    report["report_sha256"] = digest(report)
    return report

