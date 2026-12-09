"""Synchronous, read-only ML sources. Callers authorize each execution first.

Only original audit input structs are predictors. No result/enrichment recovery,
database initialization, SQLAlchemy session, directory discovery or writes occur.
Payloads and join mappings are private; only catalog() is a public projection.
Attestations are user assertions, not independently authenticated evidence.
"""
from __future__ import annotations
import asyncio
import csv
import io
import re
import sqlite3
import tempfile
import threading
from collections import defaultdict
from collections.abc import Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from app import config_control as cc
from app.core.utils_io import confine
from app.domain.audit_identity import (
    AuditIdentityError,
    BusinessKeyDeclaration,
    PeriodDeclaration,
    occurrence_uid,
    resolve_business_identity,
)
from app.domain.audit_queries import AuditQueryError
from app.domain.categorization_ml_data import (
    FEATURES,
    MAX_BYTES,
    MAX_ROWS,
    MAX_TEXT,
    canonical,
    digest,
    parse_json,
    read_bounded,
    taxonomy_pairs,
)
from app.services import categorization_evaluation_processed_rows as processed_rows
from app.services import categorization_evaluation_source as evaluation_source
from app.services import control_trace
from app.services.audit_publication import AuditPublicationError, _confined, verified_publication_manifest
CONTROL = "manual_entries_categorization"
AUDIT_MODE = "audit"
RUN_OUTPUTS_MODE = "run_outputs"
AUDIT_FEATURE_SOURCE = "audit_original_raw@1"
RUN_FEATURE_SOURCE = "run_ingestion_normalized@1"
INGESTION_SOURCE = "synthese_od"
INGESTION_FILE = re.compile(r"synthese_od_data_ingestion_[A-Za-z0-9_.-]+\.parquet")
DEADLINE_SECONDS = 30.0
IDENTITY = ("period", "entity", "document", "row_id")
INPUT_META = (*IDENTITY, "source", "input_revision", "feature_source", "inputs_attestation")
LABEL_META = (
    "macro",
    "submacro",
    "label_attestation",
    "validated_by",
    "validation_reference",
    "validated_at",
    "review_revision",
    "taxonomy_revision",
)
LABEL_OPTIONAL = ("review_status",)
class SourceError(ValueError):
    """Fixed public code; never expose financial values or paths."""
def _worker() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise SourceError("SYNC_WORKER_REQUIRED")
def _text(value: Any, *, blank: bool = False) -> str:
    if not isinstance(value, str) or len(value) > MAX_TEXT or "\x00" in value or (not blank and not value.strip()):
        raise SourceError("INVALID_SOURCE_RECORD")
    return value
def _bounded(value: Any) -> None:
    if len(canonical(value).encode("utf-8")) > MAX_BYTES:
        raise SourceError("SOURCE_TOO_LARGE")
@dataclass(frozen=True)
class SourceInputs:
    records: list[dict[str, str]]
    mapping: list[dict[str, str]]
    diagnostics: list[dict[str, Any]]
@dataclass(frozen=True)
class PreparedSource:
    payload: dict[str, Any]
    quarantine: list[dict[str, Any]]
    diagnostics: list[dict[str, Any]]
def _publication(ctx: Any, execution: Mapping[str, Any]) -> tuple[Path, dict, dict]:
    _worker()
    try:
        run_id = execution["run_id"]
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
            raise SourceError("INVALID_RUN_ID")
        if execution["control_id"] != CONTROL or execution["status"] != "succeeded":
            raise SourceError("CAMPAIGN_NOT_ELIGIBLE")
        reference = execution["transform_metrics"]["audit_publication"]
        if reference["execution_id"] != run_id or reference["audit_statut"] != "complet":
            raise SourceError("COMPLETE_PUBLICATION_REQUIRED")
        base = Path(ctx.untracked_dir).resolve(strict=True)
        root = _confined(base, f"runs/{CONTROL}/{run_id}")
        manifest = verified_publication_manifest(root, reference)
        snapshot = manifest["execution_snapshot"]
        if manifest["diagnostic"] or snapshot["controle_id"] != CONTROL or snapshot["statut"] != "succeeded":
            raise SourceError("CAMPAIGN_NOT_ELIGIBLE")
        return root, manifest, dict(reference)
    except SourceError:
        raise
    except (AuditPublicationError, OSError, ValueError, KeyError, TypeError):
        raise SourceError("PUBLICATION_UNAVAILABLE") from None
@dataclass(frozen=True)
class RunSelection:
    """Mode of one run and the reference stored with each evaluation (audit publication or run-outputs@1)."""
    mode: str
    root: Path
    reference: dict[str, Any]
def _eligible_run(ctx: Any, execution: Mapping[str, Any]) -> tuple[str, Path]:
    run_id = execution["run_id"]
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
        raise SourceError("INVALID_RUN_ID")
    if execution["control_id"] != CONTROL or execution["status"] != "succeeded":
        raise SourceError("CAMPAIGN_NOT_ELIGIBLE")
    base = Path(ctx.untracked_dir).resolve(strict=True)
    return run_id, _confined(base, f"runs/{CONTROL}/{run_id}")
def select_run(ctx: Any, execution: Mapping[str, Any]) -> RunSelection:
    """Audit first whenever a publication is present, otherwise the run's own verified outputs."""
    _worker()
    try:
        run_id, root = _eligible_run(ctx, execution)
        metrics = execution.get("transform_metrics") or {}
        if metrics.get("audit_publication") is not None:
            return RunSelection(AUDIT_MODE, root, dict(metrics["audit_publication"]))
        selection = evaluation_source.select_mode(execution, root, run_id)
        return RunSelection(selection.mode, root, dict(selection.reference))
    except SourceError:
        raise
    except evaluation_source.EvaluationSourceUnavailable:
        raise SourceError("EVALUATION_SOURCE_UNAVAILABLE") from None
    except (AuditPublicationError, AuditQueryError, OSError, ValueError, KeyError, TypeError):
        raise SourceError("PUBLICATION_UNAVAILABLE") from None
def _reference(ctx: Any, execution: Mapping[str, Any]) -> dict[str, Any]:
    """Reference an evaluation must carry to feed this run, from the same selector as the inputs."""
    selection = select_run(ctx, execution)
    if selection.mode == AUDIT_MODE:
        return _publication(ctx, execution)[2]
    return selection.reference
def _ingestion_path(root: Path, execution: Mapping[str, Any]) -> Path:
    try:
        raw = execution["ingested_paths"][INGESTION_SOURCE]
        path = confine(root, str(raw))
        if not INGESTION_FILE.fullmatch(path.name) or path.parent != root.resolve(strict=True) or not path.is_file():
            raise ValueError("ingestion artifact contract")
    except (KeyError, TypeError, ValueError, OSError):
        raise SourceError("EVALUATION_SOURCE_UNAVAILABLE") from None
    return path
def _declarations(execution: Mapping[str, Any]) -> tuple[BusinessKeyDeclaration, PeriodDeclaration]:
    try:
        declaration = execution["transform_metrics"]["execution_manifest"]["audit"]["settings"]["sources"][INGESTION_SOURCE]
        key, period = declaration["business_key"], declaration["period"]
        return (
            BusinessKeyDeclaration(
                key["version"], tuple(key["columns"]), tuple((name, tuple(aliases)) for name, aliases in key["aliases"])
            ),
            PeriodDeclaration(period["version"], tuple(period["year_columns"]), tuple(period["month_columns"])),
        )
    except (KeyError, TypeError, AuditIdentityError):
        raise SourceError("INPUT_IDENTITY_UNAVAILABLE") from None
def _link_scope(execution: Mapping[str, Any]) -> dict[str, Any]:
    scope = control_trace.unaudited_link_scope(execution["transform_metrics"]["execution_manifest"])
    if scope is None:
        raise SourceError("INPUT_IDENTITY_UNAVAILABLE")
    return scope
def _admitted_ingestion(ingestion: Path, processed: Path) -> Iterator[Any]:
    """Ingestion batches restricted to rows that reached the processed output, in ingestion order.

    The semi-join on (_source_name, _source_row) is the run_outputs counterpart of ``admission == "admise"``.
    """
    name, row = cc.COL_SOURCE_NAME, cc.COL_SOURCE_ROW
    names = {str(item) for item in pq.ParquetFile(processed).schema_arrow.names}
    ingested = {str(item) for item in pq.ParquetFile(ingestion).schema_arrow.names}
    if not {name, row} <= names or not {name, row, cc.COL_SOURCE_SHEET} <= ingested:
        raise SourceError("EVALUATION_SOURCE_UNAVAILABLE")
    with (
        tempfile.TemporaryDirectory(prefix="hermes-ml-run-outputs-") as work,
        duckdb.connect(
            ":memory:",
            config={
                "threads": 2,
                "memory_limit": "256MB",
                "max_temp_directory_size": "256MB",
                "temp_directory": work,
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
            },
        ) as connection,
    ):
        timer = threading.Timer(DEADLINE_SECONDS, connection.interrupt)
        timer.daemon = True
        timer.start()
        try:
            connection.from_parquet(str(ingestion)).create_view("ingestion_rows")
            connection.from_parquet(str(processed)).create_view("processed_rows")
            cursor = connection.execute(
                f'SELECT i.* FROM ingestion_rows i WHERE EXISTS (SELECT 1 FROM processed_rows p WHERE p."{name}"=i."{name}" '
                f'AND p."{row}"=i."{row}") ORDER BY i."{row}"'
            )
            reader = cursor.to_arrow_reader(256)
            yield from reader
        finally:
            timer.cancel()
            timer.join()
def _run_outputs_inputs(ctx: Any, execution: Mapping[str, Any], selection: RunSelection) -> SourceInputs:
    """Normalized ingestion rows of the processed population, with the identity of the control-trace link.

    ``row_uid`` is the occurrence uid the verified link carries for the same output row, so evaluations and
    datasets address one occurrence. Features come from the ingestion Parquet read before any decision, which
    is not the raw audit capture: they are tagged ``run_ingestion_normalized@1``.
    """
    run_id = execution["run_id"]
    root = selection.root
    reference = selection.reference
    records: list[dict[str, str]] = []
    mapping, diagnostics = [], []
    try:
        processed = confine(root, str(execution["processed_path"]))
        links = processed_rows._verified_links(root, execution, run_id, processed)
        ingestion = _ingestion_path(root, execution)
        key_declaration, period_declaration = _declarations(execution)
        scope = _link_scope(execution)
        linked = set(links["row_uid"].to_pylist())
        seen = set()
        for batch in _admitted_ingestion(ingestion, processed):
            if batch.nbytes > MAX_BYTES:
                raise SourceError("SOURCE_TOO_LARGE")
            for row in batch.to_pylist():
                ordinal = int(row[cc.COL_SOURCE_ROW]) - scope["header_rows"]
                uid = occurrence_uid(
                    capture_id=scope["capture_id"], source_name=INGESTION_SOURCE, actual_sheet=scope["actual_sheet"], record_ordinal=ordinal
                )
                if uid in seen:
                    raise SourceError("NONUNIQUE_OCCURRENCE")
                seen.add(uid)
                if uid not in linked:
                    continue
                key = resolve_business_identity(row, key_declaration, period_declaration)
                if key.sha256 is None:
                    raise SourceError("INPUT_IDENTITY_UNAVAILABLE")
                values = {part["name"]: _text(part["value"]) for part in parse_json(key.components_json.encode())["components"]}
                features = {feature: _text(row[feature], blank=True) for feature in FEATURES if isinstance(row.get(feature), str)}
                record = {
                    "period": values["periode_metier"],
                    "entity": values["Entity"],
                    "document": values["Document_Nb"],
                    "row_id": canonical([values["Accounting_Application"], values["Writing_Ledger_Row_Nb"]]),
                    "source": f"run:{run_id}:{uid}",
                    "input_revision": digest([reference["processed_sha256"], uid, features]),
                    "feature_source": RUN_FEATURE_SOURCE,
                    "inputs_attestation": "captured_before_decision",
                    **features,
                }
                missing = [feature for feature in FEATURES if feature not in record]
                diagnostics.append({"input": len(records), "missing_raw_features": missing, "enrichment_recovery": False})
                records.append(record)
                mapping.append(
                    {
                        "run_id": run_id,
                        "row_uid": uid,
                        "input_revision": record["input_revision"],
                        **{name: record[name] for name in IDENTITY},
                    }
                )
                if len(records) > MAX_ROWS:
                    raise SourceError("SOURCE_TOO_LARGE")
        if not records:
            raise SourceError("NO_COMPLETE_INPUTS")
        _bounded(records)
        return SourceInputs(records, mapping, diagnostics)
    except SourceError:
        raise
    except duckdb.InterruptException:
        raise SourceError("EVALUATION_SOURCE_UNAVAILABLE") from None
    except (AuditQueryError, duckdb.Error, OSError, ValueError, KeyError, TypeError, pa.ArrowException):
        raise SourceError("EVALUATION_SOURCE_UNAVAILABLE") from None
def campaign_inputs(ctx: Any, execution: Mapping[str, Any]) -> SourceInputs:
    """Read one explicitly authorized run; missing original capture fails closed.

    Accounting application remains in row_id's composite identity, not silently
    discarded from the audit business key. Run/row_uid mappings are explicit.
    """
    selection = select_run(ctx, execution)
    if selection.mode == RUN_OUTPUTS_MODE:
        return _run_outputs_inputs(ctx, execution, selection)
    root, manifest, reference = _publication(ctx, execution)
    records: list[dict[str, str]] = []
    mapping, diagnostics = [], []
    seen = set()
    try:
        for entry in manifest["files"]:
            if entry.get("table") != "ligne_donnee":
                continue
            with pq.ParquetFile(_confined(root, entry["path"])) as reader:
                if "valeurs_originales" not in reader.schema_arrow.names:
                    raise SourceError("ORIGINAL_CAPTURE_UNAVAILABLE")
                for batch in reader.iter_batches(batch_size=256):
                    if batch.nbytes > MAX_BYTES:
                        raise SourceError("SOURCE_TOO_LARGE")
                    for row in batch.to_pylist():
                        uid = row["row_uid"]
                        if uid in seen or row["execution_id"] != execution["run_id"]:
                            raise SourceError("NONUNIQUE_OCCURRENCE")
                        seen.add(uid)
                        if row["role"] != "ecriture" or row["source"] != manifest["primary_source"] or row["admission"] != "admise":
                            continue
                        if not row["cle_metier_disponible"]:
                            raise SourceError("INPUT_IDENTITY_UNAVAILABLE")
                        key = parse_json(row["cle_metier_composants_json"].encode())
                        components = key["components"]
                        names = [part["name"] for part in components]
                        if len(names) != len(set(names)) or set(names) != {
                            "periode_metier",
                            "Entity",
                            "Accounting_Application",
                            "Document_Nb",
                            "Writing_Ledger_Row_Nb",
                        }:
                            raise SourceError("INPUT_IDENTITY_UNAVAILABLE")
                        values = {part["name"]: _text(part["value"]) for part in components}
                        original = row["valeurs_originales"]
                        if not isinstance(original, dict):
                            raise SourceError("ORIGINAL_CAPTURE_UNAVAILABLE")
                        record = {
                            "period": values["periode_metier"],
                            "entity": values["Entity"],
                            "document": values["Document_Nb"],
                            "row_id": canonical([values["Accounting_Application"], values["Writing_Ledger_Row_Nb"]]),
                            "source": f"audit:{execution['run_id']}:{uid}",
                            "input_revision": digest([reference["manifest_sha256"], uid, original]),
                            "feature_source": "audit_original_raw@1",
                            "inputs_attestation": "captured_before_decision",
                        }
                        for feature in FEATURES:
                            if feature in original and original[feature] is not None:
                                record[feature] = _text(original[feature], blank=True)
                        missing = [feature for feature in FEATURES if feature not in record]
                        diagnostics.append({"input": len(records), "missing_raw_features": missing, "enrichment_recovery": False})
                        records.append(record)
                        mapping.append(
                            {
                                "run_id": execution["run_id"],
                                "row_uid": uid,
                                "input_revision": record["input_revision"],
                                **{name: record[name] for name in IDENTITY},
                            }
                        )
                        if len(records) > MAX_ROWS:
                            raise SourceError("SOURCE_TOO_LARGE")
        if not records:
            raise SourceError("NO_COMPLETE_INPUTS")
        _bounded(records)
        return SourceInputs(records, mapping, diagnostics)
    except SourceError:
        raise
    except (OSError, ValueError, KeyError, TypeError, pa.ArrowException):
        raise SourceError("ORIGINAL_CAPTURE_UNAVAILABLE") from None
def catalog(ctx: Any, executions: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Only authorized runs supplied by caller; no examples, paths or reviewers."""
    _worker()
    if len(executions) > 100:
        raise SourceError("CATALOG_TOO_LARGE")
    result = []
    for execution in executions:
        try:
            inputs = campaign_inputs(ctx, execution)
            result.append({"run_id": execution["run_id"], "available": True, "input_rows": len(inputs.records)})
        except SourceError as error:
            result.append({"run_id": execution["run_id"], "available": False, "code": str(error)})
    return result
def import_labels(path: str | Path, root: str | Path) -> list[dict[str, Any]]:
    """Bounded local JSON/CSV labels; root must be chosen by an authorized caller."""
    _worker()
    try:
        content = read_bounded(path, root)
        if Path(path).suffix.lower() == ".json":
            rows = parse_json(content)
        elif Path(path).suffix.lower() == ".csv":
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")), strict=True)
            headers = reader.fieldnames or []
            if len(headers) != len(set(headers)):
                raise SourceError("INVALID_LABEL_IMPORT")
            rows = []
            for row in reader:
                if None in row or any(value is None for value in row.values()) or len(rows) >= MAX_ROWS:
                    raise SourceError("INVALID_LABEL_IMPORT")
                rows.append(row)
        else:
            raise SourceError("INVALID_LABEL_IMPORT")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS or any(not isinstance(row, dict) for row in rows):
            raise SourceError("INVALID_LABEL_IMPORT")
        return rows
    except (OSError, ValueError, UnicodeError, csv.Error):
        raise SourceError("INVALID_LABEL_IMPORT") from None
def labels_payload(inputs: SourceInputs, labels: list[dict[str, Any]], taxonomy: dict[str, Any]) -> PreparedSource:
    """Join labels to preexisting complete inputs, never Document_Nb alone.

    Quarantine holds indices/reasons only. Conflicting or unknown labels poison
    every label for that input, including a valid duplicate of an unknown label.
    """
    _worker()
    revision, pairs = taxonomy_pairs(taxonomy)
    if not 1 <= len(inputs.records) <= MAX_ROWS or not 1 <= len(labels) <= MAX_ROWS:
        raise SourceError("SOURCE_TOO_LARGE")
    by_identity: dict[tuple, list[int]] = defaultdict(list)
    feature_sources = {record.get("feature_source") for record in inputs.records}
    if len(feature_sources) > 1:
        raise SourceError("MIXED_FEATURE_SOURCES")
    for index, record in enumerate(inputs.records):
        if set(record) - set(INPUT_META + FEATURES) or set(INPUT_META) - set(record):
            raise SourceError("INCOMPLETE_INPUT_RECORD")
        for value in record.values():
            _text(value, blank=True)
        if record["inputs_attestation"] != "captured_before_decision" or any(not record[key].strip() for key in INPUT_META):
            raise SourceError("INCOMPLETE_INPUT_RECORD")
        by_identity[tuple(record[key] for key in IDENTITY)].append(index)
    by_occurrence: dict[tuple, list[int]] = defaultdict(list)
    for link in inputs.mapping:
        if set(link) - {*IDENTITY, "run_id", "row_uid", "input_revision"} or {*IDENTITY, "run_id", "row_uid"} - set(link):
            raise SourceError("INVALID_INPUT_MAPPING")
        for value in link.values():
            _text(value)
        matches = by_identity[tuple(link[key] for key in IDENTITY)]
        if "input_revision" in link:
            matches = [index for index in matches if inputs.records[index]["input_revision"] == link["input_revision"]]
        if not matches:
            raise SourceError("INVALID_INPUT_MAPPING")
        by_occurrence[(link["run_id"], link["row_uid"])].extend(matches)
    candidates: dict[int, list[tuple[int, dict, str | None]]] = defaultdict(list)
    quarantine = []
    for number, label in enumerate(labels):
        allowed = {*IDENTITY, "run_id", "row_uid", "source", *LABEL_META, *LABEL_OPTIONAL}
        if not isinstance(label, dict) or set(label) - allowed or {"source", *LABEL_META} - set(label):
            raise SourceError("INVALID_LABEL_RECORD")
        for key, value in label.items():
            _text(value, blank=key == "submacro")
        composite = set(IDENTITY) <= set(label)
        occurrence = {"run_id", "row_uid"} <= set(label)
        if (
            not composite
            and not occurrence
            or (set(label) & set(IDENTITY) and not composite)
            or (set(label) & {"run_id", "row_uid"} and not occurrence)
        ):
            raise SourceError("COMPLETE_JOIN_KEY_REQUIRED")
        targets = by_identity[tuple(label[key] for key in IDENTITY)] if composite else by_occurrence[(label["run_id"], label["row_uid"])]
        if occurrence and composite and targets != by_occurrence[(label["run_id"], label["row_uid"])]:
            targets = []
        if len(targets) != 1:
            quarantine.append({"label": number, "reason": "unmatched_or_ambiguous_input"})
            continue
        target = targets[0]
        reason = None
        try:
            period = date.fromisoformat(inputs.records[target]["period"] + "-01")
            validated = date.fromisoformat(label["validated_at"])
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", label["validated_at"]):
                raise ValueError
            if validated < period:
                reason = "validation_precedes_input_period"
        except ValueError:
            reason = "invalid_validation_date"
        if label["label_attestation"] != "independent_business_validation":
            reason = "label_not_independently_attested"
        elif not re.fullmatch(r"[a-f0-9]{64}", label["review_revision"]):
            reason = "review_revision_hash_required"
        elif label["taxonomy_revision"] != revision:
            reason = "taxonomy_revision_mismatch"
        elif (label["macro"], label["submacro"]) not in pairs:
            reason = "unknown_or_dynamic_label"
        candidates[target].append((number, label, reason))
    records = []
    for target, rows in sorted(candidates.items()):
        conflict = len({(label["macro"], label["submacro"]) for _, label, _ in rows}) > 1
        if conflict or any(reason for _, _, reason in rows):
            quarantine.extend(
                {"label": number, "input": target, "reason": reason or "conflicting_or_invalid_duplicate_label"}
                for number, _, reason in rows
            )
            continue
        for _, label, _ in rows:
            record = {**inputs.records[target], **{key: label[key] for key in (*LABEL_META, *LABEL_OPTIONAL) if key in label}}
            record["source"] = canonical({"input": record["source"], "label": label["source"]})
            _text(record["source"])
            records.append(record)
    payload = {"records": records, "taxonomy": taxonomy, "features": list(FEATURES)}
    _bounded(payload)
    return PreparedSource(payload, quarantine, inputs.diagnostics)
def campaign_payload(
    ctx: Any, execution: Mapping[str, Any], attestations: list[dict[str, Any]], taxonomy: dict[str, Any]
) -> PreparedSource:
    """Require complete business_* pair and user attestation of exact revision.

    One read-only SQLite connection belongs to this calling worker. Persisted
    accepted/initial/effective automated categories never supply a missing label.
    Attestation keys: run_id, row_uid, source and LABEL_META except macro/submacro.
    """
    inputs = campaign_inputs(ctx, execution)
    reference = _reference(ctx, execution)
    if not isinstance(attestations, list) or not 1 <= len(attestations) <= MAX_ROWS:
        raise SourceError("INVALID_CAMPAIGN_ATTESTATION")
    labels, quarantine, label_indices = [], [], []
    blocked = set()
    try:
        uri = Path(ctx.db_path).resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            for number, attestation in enumerate(attestations):
                if not isinstance(attestation, dict) or set(attestation) != {
                    "run_id",
                    "row_uid",
                    "source",
                    *set(LABEL_META) - {"macro", "submacro"},
                }:
                    raise SourceError("INVALID_CAMPAIGN_ATTESTATION")
                for value in attestation.values():
                    _text(value)
                if attestation["run_id"] != execution["run_id"]:
                    quarantine.append({"label": number, "reason": "campaign_mismatch"})
                    continue
                row = db.execute(
                    "SELECT r.state_json FROM categorization_evaluation_revisions r JOIN categorization_evaluations e "
                    "ON r.run_id=e.run_id AND r.row_uid=e.row_uid AND r.version=e.version WHERE r.run_id=? AND r.row_uid=? LIMIT 2",
                    (attestation["run_id"], attestation["row_uid"]),
                ).fetchall()
                state = parse_json(row[0]["state_json"].encode()) if len(row) == 1 else None
                if (
                    state is None
                    or state.get("publication") != reference
                    or state.get("run_id") != attestation["run_id"]
                    or state.get("row_uid") != attestation["row_uid"]
                    or digest(state) != attestation["review_revision"]
                ):
                    quarantine.append({"label": number, "reason": "review_revision_unavailable_or_mismatch"})
                    blocked.add((attestation["run_id"], attestation["row_uid"]))
                    continue
                if (
                    not isinstance(state.get("business_macro"), str)
                    or not isinstance(state.get("business_submacro"), str)
                    or not state["business_macro"].strip()
                ):
                    quarantine.append({"label": number, "reason": "complete_business_pair_required"})
                    blocked.add((attestation["run_id"], attestation["row_uid"]))
                    continue
                if date.fromisoformat(attestation["validated_at"]) < date.fromisoformat(state["updated_at"][:10]):
                    quarantine.append({"label": number, "reason": "attestation_precedes_review"})
                    blocked.add((attestation["run_id"], attestation["row_uid"]))
                    continue
                labels.append(
                    {
                        **attestation,
                        "macro": state["business_macro"],
                        "submacro": state["business_submacro"],
                        "review_status": state["status"],
                    }
                )
                label_indices.append(number)
    except SourceError:
        raise
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        raise SourceError("REVIEWS_UNAVAILABLE") from None
    kept, kept_indices = [], []
    for number, label in zip(label_indices, labels, strict=True):
        if (label["run_id"], label["row_uid"]) in blocked:
            quarantine.append({"label": number, "reason": "conflicting_or_invalid_duplicate_label"})
        else:
            kept.append(label)
            kept_indices.append(number)
    if not kept:
        return PreparedSource({"records": [], "taxonomy": taxonomy, "features": list(FEATURES)}, quarantine, inputs.diagnostics)
    prepared = labels_payload(inputs, kept, taxonomy)
    remapped = [{**item, "label": kept_indices[item["label"]]} for item in prepared.quarantine]
    return PreparedSource(prepared.payload, quarantine + remapped, prepared.diagnostics)

