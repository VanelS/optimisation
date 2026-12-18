"""Run-local selection and durable captures. All I/O helpers are synchronous.

API/preflight: call ``prepare_execution_params`` before checking required sources.
Reservation: capture confined inputs, then insert ``capture.manifest`` atomically
with queued; discard the capture on a rejected/duplicate reservation. Workers use
``verify_execution_capture`` and ``freeze_effective_rules`` before transformation.
Async callers must use their existing threadpool without sharing DB sessions.
"""
import copy
import csv
import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from uuid import uuid4
import openpyxl
import pandas as pd
from loguru import logger
from app import config as app_config
from app.config import resolve_manual_entries_reevaluation
from app.core.utils_io import confine
from app.main_pipeline_control.models.control_params import ControlParams, DataTransformationParams, SourceParams
from app.main_pipeline_control.step1_data_ingestion.sources import read_source
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import COMPILER_VERSION, compile_mapping
from app.services.audit_settings import (
    PILOT_ALLOWLIST,
    AuditResourceLimits,
    AuditSettings,
    AuditSettingsError,
    capture_audit_settings,
    load_audit_flag,
    load_audit_settings,
    validate_audit_chat_policy,
)
CONTROL_ID = "manual_entries_categorization"
MAPPING_SOURCE = "mapping_categorization"
SCHEMA_VERSION = 1
ENGINE_VERSION = "manual_entries_categorization.apply_rules@v1"
SEMANTICS_REVISION = "rules-first@2"
CHUNK_SIZE = 1024 * 1024
STAGE_ORDER = {"captured": 0, "compilation_failed": 1, "rules_compiled": 2}
CAPTURE_FIELDS = (
    "schema_version",
    "compiler_version",
    "engine_version",
    "run_id",
    "rules_source",
    "choice_origin",
    "control_id",
    "control_version",
    "control_digest",
    "definition",
    "options",
    "control_date",
    "inputs",
    "parent_run_id",
    "deviations",
    "capture_root",
    "run_params",
    "run_params_digest",
)
class ExecutionCaptureError(ValueError):
    """A capture cannot be trusted; never fall back to mutable uploads."""
@dataclass(frozen=True)
class ExecutionCapture:
    sources: dict[str, str]
    manifest: dict[str, Any]
    directory: Path
def manifest_digest(value: Any) -> str:
    """Canonical digest for rules, options and preflight fingerprints."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
def _immutable_capture(manifest: dict[str, Any]) -> dict[str, Any]:
    immutable = {key: manifest[key] for key in CAPTURE_FIELDS}
    if "audit" in manifest:
        immutable["audit"] = manifest["audit"]
    return immutable
def captured_audit_settings(manifest: dict[str, Any]) -> dict[str, Any]:
    """Read the frozen decision only; legacy captures never inherit a new flag.

    The caller must verify the execution capture before trusting this projection.
    """
    if "audit" not in manifest:
        return {"enabled": False, "reason": "legacy_capture_without_audit_settings"}
    audit = manifest["audit"]
    if type(audit) is not dict or set(audit) != {"schema_version", "settings", "code_version", "runtime_resources"}:
        raise ExecutionCaptureError("execution capture audit settings invalid")
    _require_exact_audit_value(audit["schema_version"], 1)
    code_version = audit["code_version"]
    if code_version is not None and (type(code_version) is not str or not code_version.strip() or code_version != code_version.strip()):
        raise ExecutionCaptureError("execution capture audit code version invalid")
    _require_exact_audit_value(audit["runtime_resources"], {"status": "not_captured_in_lot1", "prompt": None})
    settings = audit["settings"]
    if type(settings) is not dict:
        raise ExecutionCaptureError("execution capture audit settings invalid")
    source_names = _captured_audit_source_names(manifest)
    limits = settings.get("resource_limits")
    if limits is not None:
        if type(limits) is not dict or set(limits) != {field.name for field in fields(AuditResourceLimits)}:
            raise ExecutionCaptureError("execution capture audit resource limits invalid")
        if any(type(value) is not int or value <= 0 for value in limits.values()):
            raise ExecutionCaptureError("execution capture audit resource limits invalid")
        validated_limits = AuditResourceLimits(**limits)
    else:
        validated_limits = None
    requested_enabled = settings.get("requested_enabled")
    if type(requested_enabled) is not bool:
        raise ExecutionCaptureError("execution capture audit enabled invalid")
    if requested_enabled and validated_limits is None:
        raise ExecutionCaptureError("execution capture audit limits required")
    allowlist = settings.get("allowlist")
    if type(allowlist) is not list or any(type(item) is not str for item in allowlist):
        raise ExecutionCaptureError("execution capture audit allowlist invalid")
    try:
        frozen_settings = AuditSettings(enabled=requested_enabled, allowlist=tuple(allowlist), resource_limits=validated_limits)
    except AuditSettingsError as error:
        raise ExecutionCaptureError("execution capture audit allowlist invalid") from error
    expected = capture_audit_settings(
        manifest["control_id"],
        manifest["control_version"],
        source_names,
        frozen_settings,
    )
    if "chatbot_policy" in settings:
        policy = settings["chatbot_policy"]
        if expected["eligible"] and f"{manifest['control_id']}@{manifest['control_version']}" in PILOT_ALLOWLIST:
            try:
                validate_audit_chat_policy(policy)
            except AuditSettingsError as error:
                raise ExecutionCaptureError("execution capture audit chatbot policy invalid") from error
            if not set(policy["sources"]).issubset(source_names):
                raise ExecutionCaptureError("execution capture audit chatbot sources invalid")
        else:
            _require_exact_audit_value(policy, {})
        expected["chatbot_policy"] = policy
    _require_exact_audit_value(settings, expected)
    return copy.deepcopy(audit["settings"])
def _require_exact_audit_value(actual: Any, expected: Any) -> None:
    """Strict v1 shape and values: bool is not int, tuples are not JSON lists."""
    if type(actual) is not type(expected):
        raise ExecutionCaptureError("execution capture audit contract type invalid")
    if type(expected) is dict:
        if set(actual) != set(expected):
            raise ExecutionCaptureError("execution capture audit contract fields invalid")
        for name, value in expected.items():
            _require_exact_audit_value(actual[name], value)
    elif type(expected) is list:
        if len(actual) != len(expected):
            raise ExecutionCaptureError("execution capture audit contract list invalid")
        for item, value in zip(actual, expected, strict=True):
            _require_exact_audit_value(item, value)
    elif actual != expected:
        raise ExecutionCaptureError("execution capture audit contract value invalid")
def _captured_audit_source_names(manifest: dict[str, Any]) -> tuple[str, ...]:
    """Bind the audit declaration to this control and the captured input subset."""
    control_id, version = manifest.get("control_id"), manifest.get("control_version")
    if type(control_id) is not str or not control_id or type(version) is not str or not version:
        raise ExecutionCaptureError("execution capture audit control invalid")
    params = manifest.get("run_params")
    inputs = manifest.get("inputs")
    if type(params) is not dict or type(inputs) is not dict:
        raise ExecutionCaptureError("execution capture audit sources invalid")
    _require_exact_audit_value(params.get("control_id"), control_id)
    _require_exact_audit_value(params.get("version"), version)
    ingestion = params.get("data_ingestion")
    if type(ingestion) is not dict or type(ingestion.get("sources")) is not dict:
        raise ExecutionCaptureError("execution capture audit declared sources invalid")
    declared = ingestion["sources"]
    if any(type(name) is not str or not name or name != name.strip() for name in (*declared, *inputs)):
        raise ExecutionCaptureError("execution capture audit source names invalid")
    if not set(inputs).issubset(declared):
        raise ExecutionCaptureError("execution capture audit inputs are not declared")
    return tuple(inputs)
def categorization_semantics(options: dict[str, Any]) -> dict[str, Any]:
    """Describe executable semantics separately from the published registry ref."""
    return {
        "revision": SEMANTICS_REVISION,
        "order": ["rules_pass1", "rules_pass2", "q1", "ai"],
        "reevaluation_policy": "all_fdi" if options.get("reevaluate_preexisting", False) else "preserve_existing",
        "reevaluate_preexisting": options.get("reevaluate_preexisting", False),
    }
def captured_categorization_semantics(manifest: dict[str, Any]) -> dict[str, Any]:
    for item in reversed(manifest.get("deviations", [])):
        if item.get("kind") == "categorization_semantics":
            return copy.deepcopy(item["after"])
    return {
        "revision": "q1-first@1",
        "order": ["q1", "rules_pass1", "rules_pass2", "ai"],
        "reevaluation_policy": "preexisting_only" if manifest["options"].get("reevaluate_preexisting", False) else "preserve_existing",
        "reevaluate_preexisting": manifest["options"].get("reevaluate_preexisting", False),
    }
def prepare_execution_params(
    params: ControlParams,
    sources: dict[str, str],
    *,
    rules_source: str | None = None,
    choice_origin: str | None = None,
) -> tuple[ControlParams, dict[str, str]]:
    """Deep-copy selection; inline removes mapping before BOTH source checks.

    An existing run-local selection is retained for repeated preparation. Other
    controls reject an explicit choice. Empty inline lists are valid, null is not.
    """
    prepared = params.model_copy(deep=True)
    selected = dict(sources)
    options = prepared.data_transformation.params
    if params.control_id != CONTROL_ID:
        if rules_source is not None:
            raise ValueError("rules_source is only applicable to manual_entries_categorization")
        return prepared, selected
    options["reevaluate_preexisting"] = resolve_manual_entries_reevaluation(options.get("reevaluate_preexisting"))
    if not app_config.settings.categorization_ai_enabled:
        # Interrupteur global : gelé dans les options du run, donc rejoué à l'identique par un replay.
        options["enable_ai_fallback"] = False
    # Default: the rules stored in the application (champion). The mapping file is imported on the rules page.
    choice = rules_source if rules_source is not None else options.get("rules_source", "inline")
    if choice not in ("mapping", "inline"):
        raise ValueError("rules_source must be mapping or inline")
    options["rules_source"] = choice
    options["rules_choice_origin"] = choice_origin or options.get("rules_choice_origin") or ("explicit" if rules_source else "default")
    options.pop("rules_path", None)
    if choice == "inline":
        rules = options.get("categorization_rules")
        validate_inline_rules(rules)
        selected.pop(MAPPING_SOURCE, None)
        prepared.data_ingestion.sources.pop(MAPPING_SOURCE, None)
    else:
        options.pop("categorization_rules", None)
    for name, raw in selected.items():
        source = prepared.data_ingestion.sources.get(name)
        if source is not None and source.mode in ("xlsx", "xlsb") and Path(raw).suffix.lower() == ".csv":
            prepared.data_ingestion.sources[name] = source.model_copy(update={"mode": "csv", "resolution": None, "cell_range": None})
    return prepared, selected
def _copy_streaming(source: Path, destination: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as reader, destination.open("xb") as writer:
        while chunk := reader.read(CHUNK_SIZE):
            writer.write(chunk)
            digest.update(chunk)
            size += len(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    return {"sha256": digest.hexdigest(), "size_bytes": size}
def discard_execution_capture(capture: ExecutionCapture) -> None:
    """Remove only an unreserved capture owned by the caller (not parent runs)."""
    shutil.rmtree(capture.directory)
AUDIT_ARTIFACT_NAMES = ("audit", ".audit-staging", ".audit-work")
def count_leftover_audit_artifacts(runs_root: Path) -> int:
    """Count audit directories under ``runs/<control>/<run>/`` without walking inside them.

    Two directory levels only (controls, then runs), one ``os.scandir`` each, never recursive and never
    through a symbolic link or junction. Best effort: an unreadable directory is skipped.
    """
    def subdirectories(directory: Path) -> list[os.DirEntry[str]]:
        try:
            with os.scandir(directory) as entries:
                return [entry for entry in entries if entry.is_dir(follow_symlinks=False) and not Path(entry.path).is_junction()]
        except OSError:
            return []
    if runs_root.is_symlink() or runs_root.is_junction():
        return 0
    return sum(
        1
        for control in subdirectories(runs_root)
        for run in subdirectories(Path(control.path))
        for artifact in subdirectories(Path(run.path))
        if artifact.name in AUDIT_ARTIFACT_NAMES
    )
def retained_capture_roots(db_path: Path) -> set[str]:
    """Capture roots referenced by SQLite: the retention authority, independent of any audit inventory."""
    from app.core import repository
    from app.services.audit_reconciliation import AuditReconciliationError
    try:
        return {
            item["execution_manifest"]["capture_root"]
            for item in repository.list_capture_manifests(db_path)
            if isinstance(item, dict)
            and isinstance(item.get("execution_manifest"), dict)
            and isinstance(item["execution_manifest"].get("capture_root"), str)
        }
    except (OSError, ValueError, TypeError, sqlite3.Error):
        raise AuditReconciliationError("audit.reconciliation_references_unavailable") from None
def reconcile_execution_captures(
    archive_root: Path,
    referenced_roots: set[str],
    *,
    db_path: Path | None = None,
    report: Callable[[dict[str, str]], None] | None = None,
) -> int:
    """Reconcile audit retention before legacy cleanup; never purge audit artifacts.

    The existing startup call uses the configured SQLite path. Explicit db_path
    supports isolated startup callers. Reports carry invariant codes only.

    When HERMES_AUDIT_ENABLED is false the audit inventory is skipped (it hashes and walks every
    run); retention by SQLite ``capture_root`` stays, and one warning counts the leftover audit
    directories. An invalid flag value raises instead of skipping.
    """
    from app.config import get_db_path
    from app.services.audit_reconciliation import reconcile_audit_artifacts, report_reconciliation, require_reconciliation_worker
    require_reconciliation_worker()
    removed = 0
    if archive_root.is_symlink() or archive_root.is_junction():
        return removed
    audit_retained: set[str] = set()
    if load_audit_flag():
        selected_db = db_path if db_path is not None else get_db_path()
        audit_retained = reconcile_audit_artifacts(
            archive_root, db_path=selected_db if selected_db.exists() else None, report=report or report_reconciliation
        )
    else:
        selected_db = db_path if db_path is not None else get_db_path()
        audit_retained = retained_capture_roots(selected_db) if selected_db.exists() else set()
        leftover = count_leftover_audit_artifacts(archive_root.parent / "runs")
        if leftover:
            logger.warning(
                "audit désactivé : {} dossier(s) d'audit résiduel(s) non vérifiés au démarrage (voir scripts/purge_audit_artifacts.py)",
                leftover,
            )
    retained = {Path(raw).resolve() for raw in referenced_roots | audit_retained}
    if not archive_root.is_dir():
        return removed
    for control in archive_root.iterdir():
        if not control.is_dir() or control.is_symlink() or control.is_junction():
            continue
        for run in control.iterdir():
            if not run.is_dir() or run.is_symlink() or run.is_junction():
                continue
            for attempt in run.iterdir():
                if attempt.is_dir() and not attempt.is_symlink() and not attempt.is_junction() and attempt.resolve() not in retained:
                    shutil.rmtree(attempt)
                    removed += 1
    return removed
def validate_inline_rules(rules: Any) -> None:
    """Validate executable inline structure before capture or application."""
    from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import validate_expression
    if not isinstance(rules, list):
        raise TypeError("inline requires an explicit valid categorization_rules list")
    identifiers = set()
    for rule in rules:
        if not isinstance(rule, dict) or type(rule.get("rule_id")) is not int or rule["rule_id"] in identifiers:
            raise ValueError("inline requires unique integer rule_id values")
        identifiers.add(rule["rule_id"])
        if not all(isinstance(rule.get(field), str) for field in ("macro_category", "submacro_category")):
            raise ValueError("inline requires string category outputs")
        if rule.get("macro_only") and rule.get("submacro_only"):
            raise ValueError("inline macro_only and submacro_only are mutually exclusive")
        for field in ("enabled", "macro_only", "submacro_only"):
            if field in rule and type(rule[field]) is not bool:
                raise ValueError(f"inline {field} requires a boolean")
        for dimension in ("macro", "submacro"):
            field = f"{dimension}_assignment_expression"
            if field in rule:
                if type(rule.get("assignment_expression_version")) is not int or rule["assignment_expression_version"] != 1:
                    raise ValueError("inline assignment_expression_version must be 1")
                validate_expression(rule[field])
        if (
            rule.get("macro_only")
            and "submacro_assignment_expression" in rule
            or rule.get("submacro_only")
            and "macro_assignment_expression" in rule
        ):
            raise ValueError("inline assignment conflicts with dimension flags")
        for field in ("conditions", "macro_conditions", "submacro_conditions"):
            conditions = rule.get(field, [])
            if not isinstance(conditions, list):
                raise TypeError("inline conditions must be lists")
            for condition in conditions:
                if not isinstance(condition, dict):
                    raise TypeError("inline conditions must be objects")
                if "expression" in condition:
                    if type(condition.get("expression_version")) is not int or condition["expression_version"] != 1:
                        raise ValueError("inline expression_version must be 1")
                    validate_expression(condition["expression"])
                elif not isinstance(condition.get("column"), str) or condition.get("op") not in {
                    "eq",
                    "neq",
                    "in",
                    "not_in",
                    "contains",
                    "starts_with",
                }:
                    raise ValueError("inline condition column/operator invalid")
def capture_execution_inputs(
    params: ControlParams,
    sources: dict[str, str],
    *,
    run_id: str,
    archive_root: Path,
    definition_path: Path,
    parent_run_id: str | None = None,
    deviations: list[dict[str, Any]] | None = None,
    control_date: str | None = None,
    original_references: dict[str, str] | None = None,
) -> ExecutionCapture:
    """Copy/hash identical bytes, publish a unique complete directory, never overwrite.

    On DB failure discard this return value; a process crash in the FS/DB window
    can leave an unreferenced directory, never a runnable partial capture.
    """
    audit_settings = capture_audit_settings(
        params.control_id, params.version, tuple(sources), load_audit_settings(), include_chatbot_policy=True
    )
    root = confine(archive_root, params.control_id, run_id)
    root.mkdir(parents=True, exist_ok=True)
    directory = root / str(uuid4())
    directory.mkdir(exist_ok=False)
    try:
        inputs: dict[str, Any] = {}
        archived_sources = {}
        for index, (name, raw) in enumerate(sources.items()):
            if name == MAPPING_SOURCE and params.data_transformation.params.get("rules_source") == "inline":
                continue
            source = Path(raw)
            destination = directory / f"input-{index}{source.suffix.lower()}"
            entry = _copy_streaming(source, destination)
            source_params = params.data_ingestion.sources[name]
            entry.update(
                original_reference=(original_references or {}).get(name, source.name),
                archived_path=str(destination),
                source_params=source_params.model_dump(mode="json"),
            )
            inputs[name] = entry
            archived_sources[name] = str(destination)
        definition_destination = directory / "definition.json"
        definition = _copy_streaming(definition_path, definition_destination)
        captured_params = ControlParams.model_validate_json(definition_destination.read_text(encoding="utf-8")).with_version(params.version)
        # Compare against the selected definition, not the run-local options.
        selected_params, _ = prepare_execution_params(
            captured_params, sources, rules_source=params.data_transformation.params.get("rules_source")
        )
        # Run options may differ explicitly (API overrides or replay). All other
        # definition blocks must still match the captured historical document.
        expected = selected_params.model_dump(mode="json")
        actual = params.model_dump(mode="json")
        expected["data_transformation"]["params"] = actual["data_transformation"]["params"]
        for name in sources:
            if name in selected_params.data_ingestion.sources:
                expected["data_ingestion"]["sources"][name] = actual["data_ingestion"]["sources"][name]
        if expected != actual:
            raise ExecutionCaptureError("definition changed before capture")
        if captured_params.control_id != params.control_id:
            raise ExecutionCaptureError("captured definition control mismatch")
        definition.update(original_reference=definition_path.name, archived_path=str(definition_destination))
        captured_deviations = copy.deepcopy(deviations or [])
        captured_deviations.append(
            {"kind": "categorization_semantics", "after": categorization_semantics(params.data_transformation.params)}
        )
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "compiler_version": COMPILER_VERSION,
            "engine_version": ENGINE_VERSION,
            "stage": "captured",
            "rules_source": params.data_transformation.params.get("rules_source"),
            "choice_origin": params.data_transformation.params.get("rules_choice_origin"),
            "control_id": params.control_id,
            "control_version": params.version,
            "control_digest": manifest_digest(captured_params.model_dump(mode="json")),
            "definition": definition,
            "options": copy.deepcopy(params.data_transformation.params),
            "control_date": control_date,
            "inputs": inputs,
            "parent_run_id": parent_run_id,
            "deviations": captured_deviations,
            "capture_root": str(directory),
            "run_params": actual,
            "run_params_digest": manifest_digest(actual),
            "audit": {
                "schema_version": 1,
                "settings": audit_settings,
                "code_version": None,
                "runtime_resources": {"status": "not_captured_in_lot1", "prompt": None},
            },
        }
        manifest["capture_digest"] = manifest_digest(_immutable_capture(manifest))
        marker = directory / "capture.json"
        with marker.open("x", encoding="utf-8") as writer:
            json.dump(manifest, writer, ensure_ascii=False, allow_nan=False)
            writer.flush()
            os.fsync(writer.fileno())
        return ExecutionCapture(archived_sources, manifest, directory)
    except BaseException:
        shutil.rmtree(directory)
        raise
def verify_execution_capture(manifest: dict[str, Any]) -> dict[str, str]:
    """Verify all hashes and sizes, including definition, with confined paths."""
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ExecutionCaptureError("unsupported or missing execution capture")
    try:
        immutable = _immutable_capture(manifest)
        root = Path(manifest["capture_root"])
        marker = root / "capture.json"
        if root.is_symlink() or marker.is_symlink():
            raise ExecutionCaptureError("execution capture contains a symbolic link")
        captured = json.loads(marker.read_text(encoding="utf-8"))
        if manifest_digest(immutable) != manifest["capture_digest"] or captured["capture_digest"] != manifest["capture_digest"]:
            raise ExecutionCaptureError("execution capture metadata mismatch")
        if _immutable_capture(captured) != immutable:
            raise ExecutionCaptureError("execution capture metadata mismatch")
        captured_audit_settings(manifest)
        if manifest_digest(manifest["run_params"]) != manifest["run_params_digest"]:
            raise ExecutionCaptureError("execution capture parameters mismatch")
        if manifest.get("stage") not in STAGE_ORDER:
            raise ExecutionCaptureError("execution capture stage invalid")
        if manifest.get("stage") == "rules_compiled" and manifest_digest(manifest["effective_rules"]) != manifest["effective_rules_digest"]:
            raise ExecutionCaptureError("effective rules capture integrity mismatch")
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ExecutionCaptureError("execution capture metadata unavailable or invalid") from error
    sources = {}
    for name, entry in {**manifest["inputs"], "__definition__": manifest["definition"]}.items():
        path = Path(entry["archived_path"])
        try:
            path.resolve().relative_to(root.resolve())
            if path.is_symlink():
                raise ExecutionCaptureError("execution capture contains a symbolic link")
            digest = hashlib.sha256()
            size = 0
            with path.open("rb") as reader:
                while chunk := reader.read(CHUNK_SIZE):
                    digest.update(chunk)
                    size += len(chunk)
        except (OSError, ValueError) as error:
            raise ExecutionCaptureError(f"execution capture unavailable: {name}") from error
        if digest.hexdigest() != entry["sha256"] or size != entry["size_bytes"]:
            raise ExecutionCaptureError(f"execution capture integrity mismatch: {name}")
        if name != "__definition__":
            sources[name] = str(path)
    return sources
def load_captured_execution(manifest: dict[str, Any]) -> tuple[ControlParams, dict[str, str]]:
    """Restore the exact reserved params and inputs, never callback/global state."""
    sources = verify_execution_capture(manifest)
    params = ControlParams.model_validate(manifest["run_params"])
    if params.control_id == CONTROL_ID:
        # Captures predating the global setting used the engine's False default.
        params.data_transformation.params.setdefault("reevaluate_preexisting", False)
    if params.control_id != manifest["control_id"] or params.version != manifest["control_version"]:
        raise ExecutionCaptureError("execution capture control mismatch")
    if params.data_transformation.params.get("rules_source") != manifest["rules_source"]:
        raise ExecutionCaptureError("execution capture choice mismatch")
    if params.control_id == CONTROL_ID and manifest["rules_source"] == "inline":
        validate_inline_rules(params.data_transformation.params.get("categorization_rules"))
    return params, sources
def prepare_replay_params(manifest: dict[str, Any]) -> tuple[ControlParams, dict[str, str]]:
    """Exact replay preparation, blocking legacy/tampered runs without fallback.

    Pass the returned params/paths to capture_execution_inputs for an independent
    child, with parent_run_id and the parent's definition archived_path.
    """
    params, sources = load_captured_execution(manifest)
    params.data_transformation.params["rules_choice_origin"] = "parent_manifest"
    for name, entry in manifest["inputs"].items():
        params.data_ingestion.sources[name] = SourceParams.model_validate(entry["source_params"])
    if manifest.get("stage") == "rules_compiled":
        if manifest_digest(manifest["effective_rules"]) != manifest["effective_rules_digest"]:
            raise ExecutionCaptureError("effective rules capture integrity mismatch")
        params.data_transformation.params["replay_effective_rules"] = copy.deepcopy(manifest["effective_rules"])
    return params, sources
def read_mapping_source(source_params: SourceParams, path: Path) -> pd.DataFrame:
    """Read entire mapping as text; XLSB uploads already contain CSV bytes."""
    if path.suffix.lower() == ".parquet":
        return pd.read_parquet(path)
    if source_params.mode in ("xlsx", "xlsb") and path.suffix.lower() != ".csv":
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
        try:
            sheet_name = source_params.sheet or (
                source_params.resolution.anchor.sheet if source_params.resolution and source_params.resolution.anchor else None
            )
            sheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
            rows = iter(sheet.iter_rows(values_only=True))
            headers = next(rows, ())
            return pd.DataFrame(list(rows), columns=headers)
        finally:
            workbook.close()
    if source_params.mode in ("csv", "xlsb") or path.suffix.lower() == ".csv":
        # csv.reader preserves duplicate headers for strict compiler validation.
        with path.open("r", encoding=source_params.encoding, newline="") as reader:
            csv_rows = csv.reader(reader, delimiter=source_params.separator)
            csv_headers = next(csv_rows, ())
            return pd.DataFrame(list(csv_rows), columns=csv_headers)
    return read_source(MAPPING_SOURCE, source_params, path)
def freeze_effective_rules(
    params: ControlParams,
    sources: dict[str, pd.DataFrame],
    manifest: dict[str, Any],
    *,
    persist: Callable[[dict[str, Any]], None],
) -> tuple[DataTransformationParams, dict[str, Any]]:
    """Compile exclusively selected mapping, persist snapshot BEFORE apply/IA.

    Persistence failures propagate. Invalid compilation preserves safe structured
    diagnostics without claiming a partial effective snapshot.
    """
    transformation = params.data_transformation.model_copy(deep=True)
    options = transformation.params
    choice = options.pop("rules_source")
    options.pop("rules_choice_origin", None)
    replay = options.pop("replay_effective_rules", None)
    updated = copy.deepcopy(manifest)
    try:
        if replay is not None:
            rules = replay
        elif choice == "mapping":
            source = params.data_ingestion.sources[MAPPING_SOURCE]
            rules = compile_mapping(sources[MAPPING_SOURCE], sheet_name=source.sheet or "Mapping_Categorization_Formula", strict=True)[
                "rules"
            ]
        else:
            rules = options["categorization_rules"]
            validate_inline_rules(rules)
        normalized = json.loads(json.dumps(rules, ensure_ascii=False, allow_nan=False))
        updated.update(stage="rules_compiled", effective_rules=normalized, effective_rules_digest=manifest_digest(normalized))
        updated.pop("diagnostics", None)
    except (ValueError, KeyError, TypeError) as error:
        diagnostics = getattr(error, "diagnostics", None)
        updated.update(
            stage="compilation_failed",
            diagnostics=[
                {key: item[key] for key in ("sheet", "row", "cell", "formula_type", "kind", "position") if key in item}
                for item in diagnostics
            ]
            if diagnostics
            else [{"kind": type(error).__name__, "message": "Selected categorization mapping cannot be compiled"}],
        )
        persist(updated)
        raise ExecutionCaptureError("selected categorization mapping compilation failed") from error
    persist(updated)
    options["categorization_rules"] = copy.deepcopy(normalized)
    return transformation, updated
