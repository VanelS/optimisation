"""Deterministic private preparation and explicitly confirmed submission."""
import copy
import csv
import hashlib
import json
import re
import shutil
import threading
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
import pandas as pd
from openpyxl import load_workbook
from app import config_control as cc
from app.api.deps import AppContext
from app.core import admin_settings, control_store, database, repository
from app.core.database import get_connection
from app.core.utils_io import confine, forbid_write_to_code, validate_version
from app.main_pipeline_control.graph.builder import validate_static
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.orchestrator.runner import PoolSubmissionError, check_sources
from app.main_pipeline_control.step1_data_ingestion import excel, sources
from app.main_pipeline_control.step1_data_ingestion.column_aliases import COLUMN_ALIASES_FR_TO_EN
from app.main_pipeline_control.step2_data_transformation import engine
from app.main_pipeline_control.step4_action.postprocess import excel_report
from app.schemas import assistant_api as api
from app.schemas.assistant import OperationConfirmation, OperationDraft, OperationPreparation, SourceSnapshot
from app.services.ai.assistant_settings import AssistantSettings, get_assistant_settings
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import (
    ENGINE_VERSION,
    MAPPING_SOURCE,
    capture_execution_inputs,
    discard_execution_capture,
    load_captured_execution,
    manifest_digest,
    prepare_execution_params,
    read_mapping_source,
)
from app.services.history_store import append_event
from app.services.stores import assistant_operation_store as store
# One process only: bound all preparation parsing and snapshot quota checks.
_preparation_slot = threading.Lock()
_INPUT_SUFFIXES = {".csv", ".xlsx", ".xlsm", ".xlsb", ".dset"}
_TRANSFORMATION_SHA = hashlib.sha256(b"assistant-policy-v1:engine=none;no-custom-params").hexdigest()
class AssistantError(Exception):
    def __init__(self, code: str, status: int = 422):
        self.code = code
        self.status = status
        super().__init__(code)
def require_enabled(settings: AssistantSettings | None = None) -> None:
    if not (settings or get_assistant_settings()).enabled:
        raise AssistantError("assistant_disabled", 503)
def require_confirmation(control_id: str, version: str) -> None:
    settings = get_assistant_settings()
    require_enabled(settings)
    if not settings.confirmation_enabled:
        raise AssistantError("confirmation_disabled", 503)
    if f"{control_id}@{version}" not in settings.audited_controls:
        raise AssistantError("control_not_audited", 422)
def transformation_sha() -> str:
    from app.main_pipeline_control.step2_data_transformation.transform import categorization_mapping_compiler, manual_entries_categorization
    from app.services import execution_manifest
    return digest(
        Path(engine.__file__).read_bytes()
        + _TRANSFORMATION_SHA.encode()
        + Path(execution_manifest.__file__).read_bytes()
        + Path(categorization_mapping_compiler.__file__).read_bytes()
        + Path(manual_entries_categorization.__file__).read_bytes()
    )
def output_template_sha() -> str:
    # The standard XLSX has no external template; its renderer and constants are its template.
    return digest(Path(excel_report.__file__).read_bytes() + Path(cc.__file__).read_bytes())
def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
def input_ref(name: str) -> str:
    return digest(b"hermes-assistant-input-v1\0" + name.encode("utf-8"))
def list_inputs(ctx: AppContext, limit: int = 100, offset: int = 0) -> list[api.InputEntry]:
    entries = []
    if not ctx.inputs_root.is_dir():
        return entries
    for path in ctx.inputs_root.iterdir():
        if path.name.startswith((".", "~$")) or path.suffix.lower() not in _INPUT_SUFFIXES:
            continue
        try:
            confined = confine(ctx.inputs_root, path.name)
            if path.is_symlink() or not confined.is_file():
                continue
            stat = confined.stat()
        except (OSError, ValueError):
            continue
        entries.append(
            api.InputEntry(
                ref=input_ref(path.name), name=path.name, size=stat.st_size, modified_at=datetime.fromtimestamp(stat.st_mtime, UTC)
            )
        )
    entries.sort(key=lambda entry: (entry.modified_at, entry.ref), reverse=True)
    return entries[offset : offset + limit]
def resolve_input(ctx: AppContext, ref: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", ref):
        raise AssistantError("invalid_input_ref")
    if ctx.inputs_root.is_dir():
        for path in ctx.inputs_root.iterdir():
            if input_ref(path.name) == ref and not path.name.startswith((".", "~$")):
                candidate = confine(ctx.inputs_root, path.name)
                if not path.is_symlink() and candidate.is_file() and candidate.suffix.lower() in _INPUT_SUFFIXES:
                    return candidate
    raise AssistantError("input_not_found", 404)
def search_controls(ctx: AppContext, query: str, limit: int) -> list[api.ControlSummary]:
    result = []
    disabled = admin_settings.load(ctx.controls_root.parent)["disabled_controls"]
    for control_id in control_store.list_controls(ctx.controls_root):
        if control_id in disabled:
            continue
        try:
            champion = control_store.champion_version(ctx.controls_root, control_id)
            params = load_definition(ctx, control_id, champion)[1] if champion else None
            item = api.ControlSummary(
                control_id=control_id,
                label=params.label if params else "",
                champion=champion,
                versions=control_store.list_versions(ctx.controls_root, control_id),
                source_names=list(params.source_names) if params else [],
            )
        except (OSError, ValueError, KeyError, AssistantError):
            continue
        if query.casefold() in f"{item.control_id} {item.label}".casefold():
            result.append(item)
        if len(result) >= limit:
            break
    return result
def issue(code: str, source: str | None = None) -> api.Issue:
    return api.Issue(code=code, message=f"assistant.{code}", source=source)
def load_definition(ctx: AppContext, control_id: str, version: str) -> tuple[bytes, ControlParams | None, list[api.Issue]]:
    control_store.control_directory(ctx.controls_root, control_id)
    validate_version(version)
    path = confine(ctx.controls_root, control_id, f"{version}.json")
    # Désactivé par l'administrateur : l'assistant ne le prépare ni ne le lance, quel que soit le rôle.
    if not path.is_file() or admin_settings.is_control_disabled(control_id, ctx.controls_root.parent):
        raise AssistantError("control_not_found", 404)
    with path.open("rb") as stream:
        content = stream.read(1024 * 1024 + 1)
    if len(content) > 1024 * 1024:
        raise AssistantError("definition_too_large")
    blockers = []
    try:
        raw = json.loads(content)
        action = raw.get("action", {})
        if isinstance(action, dict) and action.get("send") not in (None, False):
            blockers.append(issue("external_send_blocked"))
        params = ControlParams.model_validate(raw).with_version(version)
        if params.control_id != control_id:
            blockers.append(issue("control_identity_mismatch"))
        return content, params, blockers
    except (ValueError, TypeError, AttributeError):
        return content, None, [*blockers, issue("invalid_definition")]
def policy(params: ControlParams) -> tuple[list[api.Issue], list[api.Issue], list[api.ExpectedExport]]:
    blockers, warnings = [], []
    if params.action.send or params.action.send_target:
        blockers.append(issue("external_send_blocked"))
    transformation = params.data_transformation
    categorization = (
        params.control_id == CATEGORIZATION_CONTROL_ID
        and transformation.engine == "python"
        and transformation.transform_ref == ENGINE_VERSION
    )
    if not categorization and (transformation.engine != "none" or transformation.params):
        blockers.append(issue("unverified_transformation"))
    exports = [
        api.ExpectedExport(kind="ingestion", format="parquet"),
        api.ExpectedExport(kind="transformation", format="parquet"),
        api.ExpectedExport(kind="processed", format="parquet"),
        api.ExpectedExport(kind="processed", format="xlsx"),
    ]
    if params.control_id == "section_setting":
        exports.append(api.ExpectedExport(kind="control_results", format="xlsx"))
        blockers.append(issue("unverified_specialized_pipeline"))
    if params.control_id == "od_data_generation":
        blockers.append(issue("unverified_business_exports"))
    if params.action.create_report:
        exports.append(api.ExpectedExport(kind="report", format=str(params.action.format)))
        # Report renderers (including HTML resource fetching) are not audited here.
        blockers.append(issue("unverified_report_renderer"))
    for name, source in params.data_ingestion.sources.items():
        if source.mode in {"bdd", "dset"}:
            blockers.append(issue("unverified_source_mode", name))
        if source.resolution and source.resolution.mode == "each_run":
            blockers.append(issue("each_run_blocked", name))
        mapping = categorization and name == MAPPING_SOURCE
        if source.instruction and (not source.resolution or source.resolution.mode != "frozen") and not mapping:
            blockers.append(issue("unresolved_ai_source", name))
        if source.mode == "xlsx" and not source.cell_range and not source.resolution and not mapping:
            blockers.append(issue("unresolved_excel_range", name))
        if source.resolution and source.resolution.end_rule.exclude_rows_matching:
            pattern = source.resolution.end_rule.exclude_rows_matching
            if pattern != cc.TOTAL_ROW_PATTERN:
                blockers.append(issue("unsafe_exclusion_pattern", name))
        if source.degraded_mode:
            warnings.append(issue("degraded_structure_guards", name))
    return blockers, warnings, exports
def get_control(ctx: AppContext, control_id: str, version: str) -> api.ControlDetail:
    content, params, blockers = load_definition(ctx, control_id, version)
    warnings, exports, requirements = [], [], []
    if params is not None:
        denied, warnings, exports = policy(params)
        blockers.extend(denied)
        requirements = [
            api.SourceRequirement(
                name=name,
                mode=s.mode,
                required=s.required,
                sheet=s.resolution.anchor.sheet if s.resolution and s.resolution.anchor else s.sheet,
            )
            for name, s in params.data_ingestion.sources.items()
        ]
    return api.ControlDetail(
        control_id=control_id,
        version=version,
        label=params.label if params else "",
        definition_sha=digest(content),
        sources=requirements,
        blockers=blockers,
        warnings=warnings,
        expected_exports=exports,
    )
def project_operation(operation) -> api.OperationRead:
    settings = get_assistant_settings()
    preparation = None
    if operation.preparation is not None:
        # Select fields, never serialize persistence dictionaries wholesale.
        content = operation.preparation
        preparation = api.PreparationRead(
            fingerprint=operation.preparation_fingerprint,
            definition_sha=operation.definition_sha,
            transformation_sha=content["transformation_sha"],
            template_sha=content.get("template_sha"),
            source_sha={name: snapshot.sha256 for name, snapshot in operation.snapshots.items()},
            row_counts=content["row_counts"],
            expected_exports=content["expected_exports"],
            warnings=content["warnings"],
        )
    return api.OperationRead(
        id=operation.id,
        conversation_id=operation.conversation_id,
        control_id=operation.control_id,
        version=operation.control_version,
        control_date=operation.control_date,
        revision=operation.revision,
        state=operation.state,
        sources=operation.sources,
        preparation=preparation,
        expires_at=operation.expires_at,
        run_id=operation.run_id,
        created_at=operation.created_at,
        updated_at=operation.updated_at,
        can_confirm=(
            operation.state == "prepared"
            and settings.enabled
            and settings.confirmation_enabled
            and f"{operation.control_id}@{operation.control_version}" in settings.audited_controls
        ),
    )
def create_operation(ctx: AppContext, owner: str, body: api.OperationCreate):
    require_enabled()
    content, _, _ = load_definition(ctx, body.control_id, body.version)
    return store.create_operation(
        ctx.db_path,
        owner_id=owner,
        conversation_id=str(body.conversation_id),
        draft=OperationDraft(
            control_id=body.control_id, control_version=body.version, definition_sha=digest(content), control_date=body.control_date
        ),
    )
def select_sources(ctx: AppContext, owner: str, operation_id: str, body: api.SourceSelection):
    require_enabled()
    operation = store.get_operation(ctx.db_path, operation_id, owner)
    _, params, _ = load_definition(ctx, operation.control_id, operation.control_version)
    if params is None:
        raise AssistantError("invalid_definition")
    if set(body.refs) - set(params.source_names):
        raise AssistantError("unknown_source")
    for ref in body.refs.values():
        resolve_input(ctx, ref)
    updated = store.update_operation(
        ctx.db_path,
        operation_id,
        owner_id=owner,
        revision=body.revision,
        draft=OperationDraft(
            control_id=operation.control_id,
            control_version=operation.control_version,
            definition_sha=operation.definition_sha,
            sources=body.refs,
            control_date=operation.control_date,
        ),
    )
    purge_snapshots(ctx)
    return updated
def purge_snapshots(ctx: AppContext) -> None:
    """Reconcile private attempts against committed pins, never submitted run existence."""
    with _preparation_slot:
        root = confine(ctx.db_path.parent, "assistant_private")
        forbid_write_to_code(root)
        shared_roots = (ctx.inputs_root, ctx.untracked_dir, ctx.controls_root, ctx.templates_root, ctx.evidence_root)
        if any(root.is_relative_to(shared.resolve()) for shared in shared_roots):
            raise AssistantError("private_storage_unavailable", 503)
        with database.transaction(ctx.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE assistant_operations SET state = 'expired', updated_at = ? WHERE state = 'prepared' AND expires_at <= ?",
                (datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat()),
            )
            rows = conn.execute(
                "SELECT o.*, EXISTS(SELECT 1 FROM chat_conversations c WHERE c.id = o.conversation_id "
                "AND c.owner_id = o.owner_id AND c.mode = 'assistant') AS attached FROM assistant_operations o"
            ).fetchall()
            retained: dict[str, set[str] | None] = {}
            for row in rows:
                if row["state"] == "submitted":
                    # Durable reservations outlive both conversations and execution rows.
                    retained[row["id"]] = None
                elif row["state"] == "prepared" and row["attached"]:
                    operation_root = confine(root, row["id"])
                    paths = [s["path"] for s in json.loads(row["snapshots_json"]).values()]
                    content = json.loads(row["preparation_json"] or "{}")
                    if content.get("definition_path"):
                        paths.append(content["definition_path"])
                    retained[row["id"]] = {Path(p).resolve().relative_to(operation_root).parts[0] for p in paths}
                else:
                    conn.execute(
                        "UPDATE assistant_operations SET snapshots_json = '{}', preparation_json = NULL, "
                        "state = CASE WHEN state = 'prepared' THEN 'draft' ELSE state END "
                        "WHERE id = ? AND state != 'submitted'",
                        (row["id"],),
                    )
        # Delete only after the reference changes have committed.
        if not root.exists():
            return
        for directory in root.iterdir():
            if directory.is_symlink() or not directory.is_dir():
                continue
            if directory.name not in retained:
                shutil.rmtree(directory)
            elif retained[directory.name] is not None:
                retained_attempts = retained[directory.name]
                assert retained_attempts is not None
                for attempt in directory.iterdir():
                    if attempt.is_dir() and not attempt.is_symlink() and attempt.name not in retained_attempts:
                        shutil.rmtree(attempt)
def check_archive(path: Path, settings: AssistantSettings) -> None:
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 500 or sum(e.file_size for e in entries) > settings.max_unzipped_bytes:
            raise AssistantError("archive_limit")
        remaining = settings.max_unzipped_bytes
        for entry in entries:
            with archive.open(entry) as stream:
                blob = stream.read(remaining + 1)
            remaining -= len(blob)
            if remaining < 0:
                raise AssistantError("archive_limit")
            if entry.filename.lower().endswith((".xml", ".rels")) and b"<!DOCTYPE" in blob.upper():
                raise AssistantError("unsafe_xml")
def validate_snapshot(name: str, source, path: Path, params: ControlParams, settings: AssistantSettings) -> int:
    if params.control_id == CATEGORIZATION_CONTROL_ID and name == MAPPING_SOURCE:
        from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import compile_mapping
        if path.suffix.lower() in {".xlsx", ".xlsm"}:
            check_archive(path, settings)
        frame = read_mapping_source(source, path)
        if len(frame) > settings.max_rows or len(frame.columns) > settings.max_columns:
            raise AssistantError("data_shape_limit")
        compile_mapping(frame, sheet_name=source.sheet or "Mapping_Categorization_Formula", strict=True)
        return len(frame)
    if source.mode in {"csv", "xlsb"}:
        if path.suffix.lower() != ".csv":
            raise AssistantError("source_format_mismatch")
        with path.open(encoding=source.encoding, newline="") as stream:
            reader = csv.reader(stream, delimiter=source.separator)
            header = next(reader, [])
            if not header or len(header) > settings.max_columns:
                raise AssistantError("data_shape_limit")
            for count, row in enumerate(reader, start=1):
                if count > settings.max_rows or len(row) != len(header):
                    raise AssistantError("data_shape_limit")
        if len(header) != len(set(header)):
            raise AssistantError("duplicate_columns")
        if set(header) & set(cc.RESERVED_COLUMNS):
            raise AssistantError("reserved_columns")
        # Prevent the existing normalizer from logging imported column content.
        if any(column in COLUMN_ALIASES_FR_TO_EN for column in header):
            raise AssistantError("unverified_column_normalization")
        data = sources.read_source(name, source, path)
        business = data.drop(columns=["_source_name", "_source_sheet", "_source_row"])
    elif source.mode == "xlsx":
        if path.suffix.lower() not in {".xlsx", ".xlsm"}:
            raise AssistantError("source_format_mismatch")
        check_archive(path, settings)
        resolution = source.resolution
        if source.cell_range:
            first_col, first_row, last_col, last_row = excel.decompose_range(source.cell_range)
            if last_col - first_col + 1 > settings.max_columns or last_row - first_row + 1 > settings.max_rows + 5:
                raise AssistantError("data_shape_limit")
        sheet = resolution.anchor.sheet if resolution and resolution.anchor else source.sheet
        workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            if sheet not in workbook.sheetnames:
                raise AssistantError("sheet_not_found")
            worksheet = workbook[sheet]
            if worksheet.max_column > settings.max_columns or worksheet.max_row > settings.max_rows + 5:
                raise AssistantError("data_shape_limit")
        finally:
            workbook.close()
        if resolution and resolution.anchor:
            anchor = resolution.anchor
            excel.decompose_range(f"{anchor.first_col}{anchor.first_data_row}:{anchor.last_col}{anchor.first_data_row}")
            if anchor.first_data_row <= source.header.rows:
                raise AssistantError("invalid_anchor")
            data, _ = excel.read_anchored(
                path,
                excel.AnchoredReading(
                    sheet=anchor.sheet,
                    first_data_row=anchor.first_data_row,
                    first_col=anchor.first_col,
                    last_col=anchor.last_col,
                    header_rows=source.header.rows,
                    separator=source.header.concat_separator,
                    end=excel.BlockEnd(
                        kind=resolution.end_rule.kind,
                        last_row=resolution.end_rule.last_row,
                        exclude_pattern=resolution.end_rule.exclude_rows_matching,
                    ),
                ),
            )
        else:
            data = excel.read_range(
                path,
                sheet=source.sheet,
                range_str=source.cell_range,
                header_rows=source.header.rows,
                separator=source.header.concat_separator,
            )
        if any(column in COLUMN_ALIASES_FR_TO_EN for column in data.columns):
            raise AssistantError("unverified_column_normalization")
        if set(data.columns) & set(cc.RESERVED_COLUMNS):
            raise AssistantError("reserved_columns")
        sources.check_structure(data, source, source_name=name)
        business = data
    else:
        raise AssistantError("unverified_source_mode")
    if business.empty or not business.replace(r"^\s*$", pd.NA, regex=True).notna().any().any():
        raise AssistantError("empty_source")
    if len(business) > settings.max_rows or len(business.columns) > settings.max_columns:
        raise AssistantError("data_shape_limit")
    needed = set(params.process_control.identity_columns) if params.control_id != CATEGORIZATION_CONTROL_ID else set()
    for rule in params.process_control.rules if params.control_id != CATEGORIZATION_CONTROL_ID else []:
        for condition in rule.conditions:
            needed.add(condition.column)
            if condition.other_column:
                needed.add(condition.other_column)
    if needed - set(business.columns):
        raise AssistantError("required_columns_missing")
    if not business.columns.is_unique:
        raise AssistantError("duplicate_columns")
    return len(business)
def prepare(ctx: AppContext, owner: str, operation_id: str, revision: int) -> api.PreparationResult:
    settings = get_assistant_settings()
    require_enabled(settings)
    if _preparation_slot.locked():
        raise AssistantError("preparation_busy", 503)
    purge_snapshots(ctx)
    operation = store.get_operation(ctx.db_path, operation_id, owner)
    if operation.revision != revision or operation.state in {"expired", "submitted"}:
        raise store.OperationConflictError("Operation is not editable at this revision.")
    content, params, blockers = load_definition(ctx, operation.control_id, operation.control_version)
    if digest(content) != operation.definition_sha:
        raise store.OperationConflictError("Control definition changed.")
    warnings, exports = [], []
    if params is not None:
        params, _ = prepare_execution_params(params, operation.sources)
        denied, warnings, exports = policy(params)
        blockers.extend(denied)
        blockers.extend(issue("required_source_missing", name) for name in params.required_source_names if name not in operation.sources)
        blockers.extend(issue("unknown_source", name) for name in operation.sources if name not in params.source_names)
    if not operation.sources:
        blockers.append(issue("no_sources_selected"))
    if blockers or params is None:
        return api.PreparationResult(
            operation=project_operation(operation), ready=False, blockers=blockers, warnings=warnings, expected_exports=exports
        )
    if not _preparation_slot.acquire(blocking=False):
        raise AssistantError("preparation_busy", 503)
    attempt = None
    committed = False
    try:
        root = confine(ctx.db_path.parent, "assistant_private")
        forbid_write_to_code(root)
        shared_roots = (ctx.inputs_root, ctx.untracked_dir, ctx.controls_root, ctx.templates_root, ctx.evidence_root)
        if any(root.is_relative_to(shared.resolve()) for shared in shared_roots):
            raise AssistantError("private_storage_unavailable", 503)
        used = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) if root.exists() else 0
        if used + len(content) > settings.max_snapshot_bytes:
            raise AssistantError("snapshot_quota", 503)
        attempt = confine(root, str(operation.id), uuid4().hex)
        attempt.mkdir(parents=True, mode=0o700)
        snapshots, row_counts = {}, {}
        total = 0
        validate_static(params, templates_root=ctx.templates_root)
        for name, ref in operation.sources.items():
            try:
                source = resolve_input(ctx, ref)
                limit = (
                    min(settings.max_source_bytes, 3 * 1024 * 1024)
                    if source.suffix.lower() in {".xlsx", ".xlsm"}
                    else settings.max_source_bytes
                )
                destination = confine(attempt, f"{uuid4().hex}{source.suffix.lower()}")
                sha = hashlib.sha256()
                size = 0
                with source.open("rb") as incoming, destination.open("xb") as outgoing:
                    while chunk := incoming.read(256 * 1024):
                        size += len(chunk)
                        total += len(chunk)
                        if size > limit or total > settings.max_total_bytes:
                            raise AssistantError("source_size_limit")
                        if used + len(content) + total > settings.max_snapshot_bytes:
                            raise AssistantError("snapshot_quota", 503)
                        sha.update(chunk)
                        outgoing.write(chunk)
                row_counts[name] = validate_snapshot(name, params.data_ingestion.sources[name], destination, params, settings)
                if digest(destination.read_bytes()) != sha.hexdigest():
                    raise AssistantError("snapshot_changed")
                snapshots[name] = SourceSnapshot(path=str(destination), sha256=sha.hexdigest())
            except AssistantError as exc:
                if exc.code == "snapshot_quota":
                    raise
                blockers.append(issue(exc.code, name))
            except Exception:  # noqa: BLE001 - third-party parsers must not disclose imported data or paths
                # Parser exceptions may include source rows or internal paths.
                blockers.append(issue("source_validation_failed", name))
        if blockers:
            return api.PreparationResult(
                operation=project_operation(operation), ready=False, blockers=blockers, warnings=warnings, expected_exports=exports
            )
        if load_definition(ctx, operation.control_id, operation.control_version)[0] != content:
            raise store.OperationConflictError("Control definition changed.")
        definition_path = confine(attempt, "definition.json")
        definition_path.write_bytes(content)
        public_content = {
            "transformation_sha": transformation_sha(),
            "template_sha": output_template_sha(),
            "row_counts": row_counts,
            "expected_exports": [e.model_dump() for e in exports],
            "warnings": [w.model_dump() for w in warnings],
        }
        if params.control_id == CATEGORIZATION_CONTROL_ID:
            public_content["rules_source"] = params.data_transformation.params["rules_source"]
            public_content["options_digest"] = manifest_digest(params.data_transformation.params)
        fingerprint = digest(
            json.dumps(
                {
                    "operation": str(operation.id),
                    "revision": revision,
                    "definition_sha": operation.definition_sha,
                    "sources": {n: s.sha256 for n, s in snapshots.items()},
                    "control_date": str(operation.control_date),
                    **public_content,
                },
                sort_keys=True,
            ).encode()
        )
        require_enabled()
        prepared = store.prepare_operation(
            ctx.db_path,
            operation_id,
            owner_id=owner,
            revision=revision,
            preparation=OperationPreparation(
                definition_sha=operation.definition_sha,
                fingerprint=fingerprint,
                snapshots=snapshots,
                content={
                    **public_content,
                    "definition_path": str(definition_path),
                    **(
                        {"prepared_options": copy.deepcopy(params.data_transformation.params)}
                        if params.control_id == CATEGORIZATION_CONTROL_ID
                        else {}
                    ),
                },
                capabilities={"can_confirm": False, "business_ai_calls": 0},
                warnings=public_content["warnings"],
                estimation={"business_ai_calls": 0, "business_ai_cost_eur": 0},
            ),
            ttl=timedelta(seconds=settings.preparation_ttl_seconds),
        )
        committed = True
        # A successful re-preparation supersedes only this unsubmitted attempt.
        with database.transaction(ctx.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if store._get(conn, operation_id, owner).state != "submitted":
                for previous in attempt.parent.iterdir():
                    if previous != attempt and previous.is_dir() and not previous.is_symlink():
                        shutil.rmtree(previous)
        return api.PreparationResult(
            operation=project_operation(prepared), ready=True, blockers=[], warnings=warnings, expected_exports=exports
        )
    except (AssistantError, store.OperationConflictError, store.OperationNotFoundError):
        raise
    except Exception:  # noqa: BLE001 - sanitize infrastructure errors at the private service boundary
        raise AssistantError("preparation_unavailable", 503) from None
    finally:
        try:
            if attempt is not None and not committed:
                shutil.rmtree(attempt)
        finally:
            _preparation_slot.release()
def validate_execution(ctx: AppContext, operation, *, worker: bool = False) -> tuple[ControlParams, dict[str, str]]:
    """Verify server-owned pins; workers never resolve shared input references."""
    require_confirmation(operation.control_id, operation.control_version)
    content = operation.preparation
    if worker and operation.run_id:
        execution = repository.get_execution(ctx.db_path, operation.run_id)
        manifest = ((execution or {}).get("transform_metrics") or {}).get("execution_manifest")
        if manifest is not None:
            params, paths = load_captured_execution(manifest)
            if policy(params)[0]:
                raise AssistantError("execution_policy_blocked")
            if (
                content is None
                or content["transformation_sha"] != transformation_sha()
                or content.get("template_sha") != output_template_sha()
            ):
                raise store.OperationConflictError("Transformation or output template changed; prepare again.")
            check_sources(params, paths)
            return params, paths
    if content is None or not operation.snapshots or set(operation.snapshots) != set(operation.sources):
        raise store.OperationConflictError("Preparation is incomplete.")
    root = confine(ctx.db_path.parent, "assistant_private", str(operation.id))
    definition = Path(content["definition_path"])
    definition = confine(root, *definition.resolve().relative_to(root.resolve()).parts)
    frozen = definition.read_bytes()
    if digest(frozen) != operation.definition_sha:
        raise store.OperationConflictError("Frozen definition changed.")
    current, _, blockers = load_definition(ctx, operation.control_id, operation.control_version)
    if digest(current) != operation.definition_sha:
        raise store.OperationConflictError("Control definition changed.")
    params = ControlParams.model_validate_json(frozen).with_version(operation.control_version)
    if params.control_id == CATEGORIZATION_CONTROL_ID and "prepared_options" in content:
        if manifest_digest(content["prepared_options"]) != content.get("options_digest"):
            raise store.OperationConflictError("Categorization choice changed; prepare again.")
        params.data_transformation.params.clear()
        params.data_transformation.params.update(copy.deepcopy(content["prepared_options"]))
    params, _ = prepare_execution_params(params, {name: snapshot.path for name, snapshot in operation.snapshots.items()})
    if blockers or policy(params)[0]:
        raise AssistantError("execution_policy_blocked")
    if content["transformation_sha"] != transformation_sha() or content.get("template_sha") != output_template_sha():
        raise store.OperationConflictError("Transformation or output template changed; prepare again.")
    expected = digest(
        json.dumps(
            {
                "operation": str(operation.id),
                "revision": operation.revision - 1,
                "definition_sha": operation.definition_sha,
                "sources": {name: snapshot.sha256 for name, snapshot in operation.snapshots.items()},
                "control_date": str(operation.control_date),
                **{
                    key: content[key]
                    for key in (
                        "transformation_sha",
                        "template_sha",
                        "row_counts",
                        "expected_exports",
                        "warnings",
                        "rules_source",
                        "options_digest",
                    )
                    if key in content
                },
            },
            sort_keys=True,
        ).encode()
    )
    if expected != operation.preparation_fingerprint:
        raise store.OperationConflictError("Preparation changed.")
    if params.control_id == CATEGORIZATION_CONTROL_ID and (
        content.get("rules_source") != params.data_transformation.params["rules_source"]
        or content.get("options_digest") != manifest_digest(params.data_transformation.params)
    ):
        raise store.OperationConflictError("Categorization choice changed; prepare again.")
    paths = {}
    for name, snapshot in operation.snapshots.items():
        path = Path(snapshot.path)
        path = confine(root, *path.resolve().relative_to(root.resolve()).parts)
        if digest(path.read_bytes()) != snapshot.sha256:
            raise store.OperationConflictError("Snapshot changed.")
        if not worker and digest(resolve_input(ctx, operation.sources[name]).read_bytes()) != snapshot.sha256:
            raise store.OperationConflictError("Selected input changed; prepare again.")
        paths[name] = str(path)
    check_sources(params, paths)
    validate_static(params, templates_root=ctx.templates_root)
    return params, paths
def confirm(
    ctx: AppContext, owner: str, operation_id: str, body: api.ConfirmationRequest, launched_by: str | None = None
) -> api.ConfirmationRead:
    # The client sends only its immutable card and UUID key, never the request hash.
    request_sha = digest(
        json.dumps(
            {
                "operation_id": operation_id,
                "revision": body.revision,
                "preparation_fingerprint": body.preparation_fingerprint,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    )
    confirmation = OperationConfirmation(
        operation_id=operation_id,
        revision=body.revision,
        preparation_fingerprint=body.preparation_fingerprint,
        request_fingerprint=request_sha,
        key=body.key,
    )
    capture = None
    try:
        with database.transaction(ctx.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            operation = store._get(conn, operation_id, owner)
            require_confirmation(operation.control_id, operation.control_version)
            reserved = conn.execute(
                "SELECT 1 FROM assistant_operations WHERE owner_id = ? AND idempotency_key = ?", (owner, str(body.key))
            ).fetchone()
            execution_sources = None
            run_id = None
            if not reserved:
                if operation.state == "submitted":
                    store._require_editable(operation, body.revision)
                store._require_conversation(conn, operation.conversation_id, owner)
                store._require_editable(operation, body.revision)
                if operation.state != "prepared" or operation.preparation_fingerprint != body.preparation_fingerprint:
                    raise store.OperationConflictError("Prepared confirmation does not match.")
                if operation.expires_at is None or operation.expires_at <= datetime.now(UTC):
                    raise store.OperationExpiredError("Preparation expired.")
                params, pinned_sources = validate_execution(ctx, operation)
                execution_sources = {name: resolve_input(ctx, ref).name for name, ref in operation.sources.items()}
                if params.control_id == CATEGORIZATION_CONTROL_ID:
                    if operation.preparation is None:
                        raise store.OperationConflictError("Preparation is incomplete.")
                    run_id = str(uuid4())
                    capture = capture_execution_inputs(
                        params,
                        pinned_sources,
                        run_id=run_id,
                        archive_root=ctx.untracked_dir / "execution_captures",
                        definition_path=Path(operation.preparation["definition_path"]),
                        control_date=operation.control_date.isoformat() if operation.control_date else None,
                        original_references=execution_sources,
                    )
            reservation = store.reserve_operation_on_connection(
                conn,
                owner_id=owner,
                confirmation=confirmation,
                execution_sources=execution_sources,
                execution_manifest=capture.manifest if capture else None,
                run_id=run_id,
                launched_by=(
                    launched_by.strip()
                    if isinstance(launched_by, str) and launched_by.strip() and launched_by.strip().lower() != "unknown"
                    else None
                ),
            )
    except BaseException:
        if capture is not None:
            discard_execution_capture(capture)
        raise
    operation = reservation.operation
    if not reservation.replayed:
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=operation.control_id,
            action_type="assistant_execution_submitted",
            description="Exécution confirmée depuis l'assistant",
            result="submitted",
            user={"sub": owner, "full_name": launched_by or "Auteur non disponible"},
            operation_id=operation_id,
            run_id=operation.run_id,
            control_version=operation.control_version,
        )
        conn.commit()
    if not reservation.replayed:
        try:
            ctx.runner.enqueue_reserved(
                operation.run_id,
                validate=lambda: validate_execution(ctx, operation, worker=True),
                control_date=operation.control_date.isoformat() if operation.control_date else None,
            )
        except PoolSubmissionError:
            with database.transaction(ctx.db_path) as conn:
                conn.execute(
                    "UPDATE assistant_operations SET submission_error = 'pool_unavailable' WHERE id = ? AND owner_id = ?",
                    (operation_id, owner),
                )
            raise AssistantError("pool_unavailable", 503) from None
    run = repository.get_execution(ctx.db_path, operation.run_id)
    if operation.submission_error or (run and run.get("submission_error")):
        raise AssistantError("pool_unavailable", 503)
    return api.ConfirmationRead(operation=project_operation(operation), replayed=reservation.replayed)
def execution_summary(ctx: AppContext, owner: str, operation_id: str) -> api.ExecutionSummary:
    operation = store.get_operation(ctx.db_path, operation_id, owner)
    run = repository.get_execution(ctx.db_path, operation.run_id) if operation.run_id else None
    links = {}
    if run:
        links["execution"] = f"/api/executions/{operation.run_id}"
        if run["status"] == "succeeded":
            links["rows"] = f"/api/executions/{operation.run_id}/rows"
            links["artifacts"] = f"/api/executions/{operation.run_id}/artifacts"
    return api.ExecutionSummary(
        operation=project_operation(operation),
        run_status=run["status"] if run else None,
        is_terminal=bool(run and run["status"] in repository.TERMINAL_STATUSES),
        error_code=("pool_unavailable" if run and run.get("submission_error") else "execution_failed")
        if run and run["status"] == "failed"
        else "run_unavailable"
        if operation.run_id and not run
        else None,
        status_counts=run["status_counts"] if run else {},
        n_rows=run.get("n_rows") if run else None,
        n_new_ko=run.get("n_new_ko") if run else None,
        links=links,
    )
