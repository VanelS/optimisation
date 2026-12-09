"""Bounded admin sources and offline comparisons; mount before generic ML routes."""
from __future__ import annotations
import re
from collections import Counter
from collections.abc import Mapping
from typing import Annotated, Any
from fastapi import APIRouter, Depends
from app.api.categorization_ml import Admin, Body, Store, invoke
from app.api.deps import AppContext, context
from app.core import control_store, repository
from app.domain.categorization_ml_data import FEATURES, Snapshot, digest, parse_json, prepare_snapshot, read_bounded, taxonomy_pairs
from app.domain.categorization_ml_evaluation import compare_variants
from app.services.ai.categorization_arbitration_service import CategorizationArbitrationService
from app.services.categorization_ml_registry import RegistryError
from app.services.categorization_ml_sources import (
    CONTROL,
    IDENTITY,
    INPUT_META,
    PreparedSource,
    SourceError,
    SourceInputs,
    campaign_payload,
    catalog,
    labels_payload,
    select_run,
)
from app.services.execution_manifest import validate_inline_rules
router = APIRouter(prefix="/api/admin/categorization-ml", tags=["categorization-ml"])
Context = Annotated[AppContext, Depends(context)]
SOURCE_CODES = frozenset(
    {
        "SYNC_WORKER_REQUIRED",
        "INVALID_SOURCE_RECORD",
        "SOURCE_TOO_LARGE",
        "INVALID_RUN_ID",
        "CAMPAIGN_NOT_ELIGIBLE",
        "COMPLETE_PUBLICATION_REQUIRED",
        "PUBLICATION_UNAVAILABLE",
        "ORIGINAL_CAPTURE_UNAVAILABLE",
        "NONUNIQUE_OCCURRENCE",
        "INPUT_IDENTITY_UNAVAILABLE",
        "NO_COMPLETE_INPUTS",
        "CATALOG_TOO_LARGE",
        "INVALID_LABEL_IMPORT",
        "INCOMPLETE_INPUT_RECORD",
        "INVALID_INPUT_MAPPING",
        "INVALID_LABEL_RECORD",
        "COMPLETE_JOIN_KEY_REQUIRED",
        "INVALID_CAMPAIGN_ATTESTATION",
        "REVIEWS_UNAVAILABLE",
        "EVALUATION_SOURCE_UNAVAILABLE",
        "MIXED_FEATURE_SOURCES",
    }
)
def source_invoke(operation):
    def checked():
        try:
            return operation()
        except SourceError as exc:
            code = str(exc)
            raise RegistryError(code if code in SOURCE_CODES else "SOURCE_UNAVAILABLE") from None
    return invoke(checked)
def payload(content: bytes, required: set[str], optional: set[str] | None = None) -> dict[str, Any]:
    value = parse_json(content)
    if not isinstance(value, dict) or required - set(value) or set(value) - required - (optional or set()):
        raise RegistryError("INVALID_REQUEST")
    return value
def authorized_execution(ctx: AppContext, run_id: str) -> dict[str, Any]:
    # Admin dependency has already authorized access; never resolve an arbitrary path.
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
        raise RegistryError("INVALID_RUN_ID")
    execution = repository.get_execution(ctx.db_path, run_id)
    if execution is None:
        raise RegistryError("NOT_FOUND")
    if execution.get("run_id") != run_id or execution.get("control_id") != CONTROL or execution.get("status") != "succeeded":
        raise RegistryError("CAMPAIGN_NOT_ELIGIBLE")
    publication = (execution.get("transform_metrics") or {}).get("audit_publication")
    if publication is not None:
        if not isinstance(publication, dict) or publication.get("execution_id") != run_id or publication.get("audit_statut") != "complet":
            raise RegistryError("COMPLETE_PUBLICATION_REQUIRED")
        return execution
    try:
        select_run(ctx, execution)
    except SourceError:
        raise RegistryError("COMPLETE_PUBLICATION_REQUIRED") from None
    return execution
def preview(value: dict[str, Any], prepared: PreparedSource | None = None) -> dict[str, Any]:
    features = value.get("features", list(FEATURES))
    if not isinstance(features, list) or any(not isinstance(key, str) for key in features):
        raise RegistryError("INVALID_IMPORT")
    snapshot = prepare_snapshot(value["records"], value["taxonomy"], tuple(features))
    result = {
        "sha256": snapshot.sha256,
        "taxonomy_sha256": digest(snapshot.taxonomy),
        "features": list(snapshot.features),
        "summary": {
            "rows": len(snapshot.examples),
            "documents": len({example.document for example in snapshot.examples}),
            "groups": len(set(snapshot.groups)),
            "excluded": len(snapshot.excluded),
            "duplicates": snapshot.duplicates,
            "exclusion_reasons": dict(Counter(item["reason"] for item in snapshot.excluded)),
        },
    }
    if prepared is not None:
        result["source_quality"] = {
            "quarantined": len(prepared.quarantine),
            "quarantine_reasons": dict(Counter(item["reason"] for item in prepared.quarantine)),
            "inputs_with_missing_features": sum(bool(item.get("missing_raw_features")) for item in prepared.diagnostics),
        }
    return result
@router.get("/campaigns")
def campaigns(user: Admin, store: Store, ctx: Context, limit: int = 25, offset: int = 0) -> list[dict[str, Any]]:
    def operation():
        if not 1 <= limit <= 100 or not 0 <= offset <= 100_000:
            raise RegistryError("INVALID_PAGE")
        executions = repository.list_executions(ctx.db_path, control_id=CONTROL, status="succeeded", limit=limit, offset=offset)
        # Defense in depth if the repository projection ever changes.
        eligible: list[Mapping[str, Any]] = [
            item for item in executions if item.get("control_id") == CONTROL and item.get("status") == "succeeded"
        ]
        return catalog(ctx, eligible)
    return source_invoke(operation)
@router.post("/datasets/campaigns", status_code=201)
def campaign_dataset(user: Admin, store: Store, ctx: Context, content: Body) -> dict[str, Any]:
    def operation():
        value = payload(content, {"run_id", "attestations", "taxonomy"}, {"features"})
        execution = authorized_execution(ctx, value["run_id"])
        prepared = campaign_payload(ctx, execution, value["attestations"], value["taxonomy"])
        data = {**prepared.payload, "features": value.get("features", prepared.payload["features"])}
        quality = preview(data, prepared)
        return {"dataset": store.import_dataset(data, user.sub), "preview": quality}
    return source_invoke(operation)
def snapshot_inputs(snapshot: Snapshot) -> SourceInputs:
    records, mapping = [], []
    for example in snapshot.examples:
        for provenance in example.duplicate_provenance or (example.provenance,):
            record = {**{key: provenance[key] for key in INPUT_META}, **example.features}
            records.append(record)
            source = record["source"]
            if source.startswith("{"):
                decoded = parse_json(source.encode())
                source = decoded.get("input", "") if isinstance(decoded, dict) else ""
            if isinstance(source, str) and source.startswith(("audit:", "run:")):
                parts = source.split(":")
                if len(parts) == 3:
                    mapping.append(
                        {
                            "run_id": parts[1],
                            "row_uid": parts[2],
                            "input_revision": record["input_revision"],
                            **{key: record[key] for key in IDENTITY},
                        }
                    )
    return SourceInputs(records, mapping, [])
@router.post("/datasets/labels", status_code=201)
def label_dataset(user: Admin, store: Store, content: Body) -> dict[str, Any]:
    def operation():
        value = payload(content, {"dataset_id", "labels"})
        if not isinstance(value["dataset_id"], str) or not isinstance(value["labels"], list):
            raise RegistryError("INVALID_REQUEST")
        snapshot = store.snapshot(value["dataset_id"])
        prepared = labels_payload(snapshot_inputs(snapshot), value["labels"], snapshot.taxonomy)
        data = {**prepared.payload, "features": list(snapshot.features)}
        quality = preview(data, prepared)
        return {"dataset": store.import_dataset(data, user.sub), "preview": quality}
    return source_invoke(operation)
@router.post("/datasets/preview")
def preview_dataset(user: Admin, store: Store, content: Body) -> dict[str, Any]:
    return source_invoke(lambda: preview(payload(content, {"records", "taxonomy"}, {"features"})))
@router.post("/comparisons")
def comparison(user: Admin, store: Store, content: Body) -> dict[str, Any]:
    def operation():
        report = compare_variants(parse_json(content))
        # Explicit projection: no row identities, split indices, trace or review text.
        public = {
            key: report[key]
            for key in (
                "format",
                "bundle_sha256",
                "snapshot_sha256",
                "taxonomy_sha256",
                "protocol_sha256",
                "matched_ids_sha256",
                "source_hashes",
                "expected_sha256",
                "metrics",
                "residual_metrics",
                "telemetry_totals",
                "disagreement_with_current",
                "accuracy_delta_vs_current",
                "bootstrap",
                "recommendation",
                "limits",
            )
        }
        public["protocol"] = {
            "name": report["protocol"]["protocol"],
            "seed": report["protocol"]["seed"],
            **{key + "_rows": len(report["protocol"][key]) for key in ("development", "test", "embargo")},
        }
        public["quality"] = {"excluded": len(report["exclusions"]), "embargoed": len(report["embargo_ids"])}
        public["report_sha256"] = digest(public)
        return public
    return source_invoke(operation)
@router.get("/taxonomy/{control_version}")
def taxonomy(control_version: str, user: Admin, store: Store, ctx: Context) -> dict[str, Any]:
    def operation():
        try:
            version = control_store.read_control(ctx.controls_root, f"{CONTROL}@{control_version}")
        except control_store.ControlNotFoundError:
            raise RegistryError("NOT_FOUND") from None
        options = version.params.data_transformation.params
        if options.get("rules_source") == "mapping":
            # A control version alone cannot identify an approved mapping capture.
            raise RegistryError("FROZEN_EXECUTION_MANIFEST_REQUIRED")
        if options.get("rules_source") == "inline" or "categorization_rules" in options:
            rules = options.get("categorization_rules")
        else:
            directory = control_store.control_directory(ctx.controls_root, CONTROL)
            raw = parse_json(read_bounded("categorization_rules.json", directory))
            rules = raw["rules"]
        validate_inline_rules(rules)
        if not isinstance(rules, list):
            raise RegistryError("INVALID_RULES")
        if len(rules) > 20_000:
            raise RegistryError("SOURCE_TOO_LARGE")
        catalogue: dict[str, set[str]] = {}
        for rule in rules:
            if not rule.get("enabled", True) or rule.get("submacro_only"):
                continue
            macro = CategorizationArbitrationService._static_rule_output(rule, "macro")
            if not isinstance(macro, str) or not macro.strip() or macro == "Missing" or macro.startswith("{"):
                continue
            subs = catalogue.setdefault(macro, set())
            sub = CategorizationArbitrationService._static_rule_output(rule, "submacro")
            if (
                not rule.get("macro_only")
                and isinstance(sub, str)
                and sub.strip()
                and sub != "Missing"
                and not sub.startswith(("{dynamic:", "{expression_v1:"))
            ):
                subs.add(sub)
        effective = {
            "revision": digest(sorted(rules, key=lambda rule: rule["rule_id"])),
            "macro_submacro_mapping": {macro: sorted(subs) or ["{dynamic: unavailable}"] for macro, subs in sorted(catalogue.items())},
        }
        taxonomy_pairs(effective)
        return effective
    return source_invoke(operation)

