"""Preparation and preflight for full historical reruns, without MLflow or auth changes."""

import os
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.api.controls import (
    _categorization_rule_columns,
    _required_sheets,
    _sample,
    _validate_source,
    _with_read_options,
    dry_run,
)
from app.api.deps import AppContext
from app.api.schemas import (
    DryRunRequest,
    ExecutionAccepted,
    RerunContextResponse,
    RerunIssue,
    RerunRequest,
    RerunSourceContext,
    SourceReadOptions,
    ValidateSourceRequest,
)
from app.core import control_store, repository
from app.core.database import get_connection
from app.core.utils_hash import fingerprint, sha256_file, sha256_text
from app.core.utils_io import confine
from app.main_pipeline_control.graph.builder import validate_static
from app.main_pipeline_control.multisheet import MULTISHEET_EXPANSIONS
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import PoolSubmissionError, RerunPreflightChangedError
from app.main_pipeline_control.step1_data_ingestion.sources import SourceUnavailableError, StructureChangedError
from app.services.execution_manifest import (
    CONTROL_ID,
    MAPPING_SOURCE,
    captured_categorization_semantics,
    categorization_semantics,
    manifest_digest,
    prepare_execution_params,
    prepare_replay_params,
)
from app.services.history_store import append_event


def business_error(code: str, message: str, status: int = 409, **details: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **details})


def _semantics_warning() -> RerunIssue:
    return RerunIssue(
        code="categorization_semantics_changed",
        message="Categorization now runs Rules 1 > Rules 2 > Q1 > AI. Reevaluation includes all FDI rows and protects reliable rule macros. Historical options are retained, but identical results are not guaranteed.",
        requires_acknowledgement=True,
    )


def principal_scope(user: Any) -> str:
    # Production sessions require sub. Existing dev/test principals have email only.
    if hasattr(user, "sub") and user.sub:
        return "sub:" + str(user.sub)
    if hasattr(user, "email") and user.email:
        return "email:" + str(user.email)
    if isinstance(user, dict):
        if isinstance(user.get("sub"), str) and user["sub"]:
            return "sub:" + user["sub"]
        if isinstance(user.get("email"), str) and user["email"]:
            return "email:" + user["email"]
    raise business_error("PRINCIPAL_MISSING", "Authenticated principal has no stable identity", 401)


def launcher_name(user: Any) -> str | None:
    if hasattr(user, "name") and user.name:
        value = user.name
    elif hasattr(user, "full_name") and user.full_name:
        value = user.full_name
    elif isinstance(user, dict):
        value = user.get("full_name") or user.get("name")
    else:
        value = None
    if not isinstance(value, str):
        return None
    name = value.strip()
    return name if name and name.lower() != "unknown" else None


def _physical_source(control_id: str, name: str) -> str:
    for (control, physical), aliases in MULTISHEET_EXPANSIONS.items():
        if control == control_id and name in aliases:
            return physical
    return name


def _historical_file(ctx: AppContext, run: dict, name: str, source: Any) -> RerunSourceContext:
    physical = _physical_source(run["control_id"], name)
    selected = run["sources"].get(name) or run["sources"].get(physical)
    item = RerunSourceContext(
        source_name=name,
        required=source.required,
        mode=source.mode,
        sheet=source.sheet,
        required_sheets=_required_sheets(run["control_id"], physical, source.model_dump()),
        physical_source=physical,
        historical_selected=bool(selected),
        state="missing",
    )
    if not selected:
        item.reason = "No historical selection"
        return item
    try:
        # Check the actual reference, including absolute paths and symlink targets,
        # before deriving a relative reference. Never redirect to a same-basename file.
        path = confine(ctx.inputs_root, str(selected))
        item.filename = path.relative_to(ctx.inputs_root.resolve()).as_posix()
        if not path.is_file():
            item.reason = "Historical input is missing"
            return item
        item.current_sha256 = sha256_file(path)
    except (ValueError, OSError):
        item.filename = None
        item.reason = "Historical input is inaccessible or outside inputs_root"
        return item
    digests = {digest for key, digest in run["sources_sha"].items() if _physical_source(run["control_id"], key) == physical and digest}
    item.historical_sha256 = next(iter(digests)) if len(digests) == 1 else None
    if not digests:
        item.state = "unverifiable"
        item.reason = "Historical SHA-256 is absent"
    elif digests != {item.current_sha256}:
        item.state = "changed"
        item.reason = "Physical input SHA-256 differs from historical fingerprints"
    else:
        item.state = "available"
    return item


def prepare(run_id: str, ctx: AppContext) -> RerunContextResponse:
    run = repository.get_execution(ctx.db_path, run_id)
    if run is None:
        raise business_error("RUN_NOT_FOUND", "Origin execution not found", 404)
    if run["status"] not in repository.TERMINAL_STATUSES:
        raise business_error("ORIGIN_NOT_TERMINAL", "Only succeeded or failed executions can be rerun")
    # A fused run (enrichment then categorization) is rerun from the files of its launch, as a fused run:
    # replaying its archived synthesis would skip the enrichment.
    fusion = fused_run.state(run)
    if run["control_id"] == CONTROL_ID and fusion is None:
        return _prepare_captured(run, ctx)
    result = RerunContextResponse(
        parent_run_id=run_id,
        control_id=run["control_id"],
        control_version=run["control_version"],
        control_date=run["control_date"],
        context_token="0" * 64,
        sources=[],
        blockers=[],
        warnings=[
            RerunIssue(
                code="full_execution",
                message="Full ingestion, reports and configured actions will run again.",
                requires_acknowledgement=True,
            ),
            RerunIssue(
                code="dependencies",
                message="Active dispositions, engine and unpinned dependencies may have changed. "
                "Inputs are not copied immutably. The business date is traced, not a data-filter guarantee.",
                requires_acknowledgement=True,
            ),
        ],
    )
    definition_digest = None
    try:
        version = control_store.read_control(ctx.controls_root, f"{run['control_id']}@{run['control_version']}")
        validate_static(version.params)
        definition_digest = fingerprint(version.params.model_dump(mode="json"))
        declared = dict(version.params.data_ingestion.sources)
        if fusion is not None:
            # Sources of the launch, with the enrichment version pinned by the origin; fingerprints of both phases.
            pinned = fusion["enrichment_version"]
            declared = fused_run.launch_sources(ctx.controls_root, version.params, enrichment_version=pinned)
            enrichment = fused_run.enrichment_params(ctx.controls_root, version.params, version=pinned)
            definition_digest = fingerprint({"control": definition_digest, "enrichment": enrichment.model_dump(mode="json")})
            run = {**run, "sources_sha": {**(run.get("sources_sha") or {}), **fused_run.source_shas(run)}}
    except (control_store.ControlNotFoundError, ValueError, OSError, NotImplementedError):
        result.blockers.append(
            RerunIssue(
                code="historical_version_unavailable", message="Historical version is missing or invalid; no champion fallback is allowed."
            )
        )
    else:
        for name, source in declared.items():
            item = _historical_file(ctx, run, name, source)
            result.sources.append(item)
            if item.state in {"missing", "changed"} and (item.required or item.historical_selected):
                result.blockers.append(
                    RerunIssue(
                        code="source_choice_required", source_name=name, message="Replace this input, or explicitly remove it if optional."
                    )
                )
            if item.state == "unverifiable":
                result.warnings.append(
                    RerunIssue(
                        code=f"unverifiable:{name}",
                        source_name=name,
                        message="Reuse has no historical fingerprint to verify.",
                        requires_acknowledgement=True,
                    )
                )
        if version.params.action.create_report or any(
            source.resolution and source.resolution.mode == "each_run" for source in version.params.data_ingestion.sources.values()
        ):
            result.warnings.append(
                RerunIssue(
                    code="llm",
                    message="Configured LLM resolution and report calls may run again and incur costs.",
                    requires_acknowledgement=True,
                )
            )
    result.context_token = fingerprint({"context": result.model_dump(exclude={"context_token"}), "definition": definition_digest})
    return result


def _capture_manifest(run: dict, ctx: AppContext) -> dict:
    manifest = (run.get("transform_metrics") or {}).get("execution_manifest")
    if not isinstance(manifest, dict):
        raise TypeError("No verified historical capture")
    confine(ctx.untracked_dir, manifest["capture_root"])
    return manifest


def _prepare_captured(run: dict, ctx: AppContext) -> RerunContextResponse:
    from app.api.executions import _public_execution_manifest

    result = RerunContextResponse(
        parent_run_id=run["run_id"],
        control_id=run["control_id"],
        control_version=run["control_version"],
        control_date=run.get("control_date"),
        context_token="0" * 64,
        sources=[],
        blockers=[],
        warnings=[
            RerunIssue(
                code="full_execution",
                message="Full execution and configured actions will run again; LLM results are not deterministic.",
                requires_acknowledgement=True,
            )
        ],
    )
    manifest = None
    try:
        manifest = _capture_manifest(run, ctx)
        params, sources = prepare_replay_params(manifest)
        if captured_categorization_semantics(manifest) != categorization_semantics(params.data_transformation.params):
            result.warnings.append(_semantics_warning())
        if params.control_id != run["control_id"] or params.version != run["control_version"]:
            raise ValueError("Capture identity mismatch")
        validate_static(params)
        result.rules_source = manifest["rules_source"]
        result.replay_available = True
        for name, source in params.data_ingestion.sources.items():
            entry = manifest["inputs"].get(name, {})
            result.sources.append(
                RerunSourceContext(
                    source_name=name,
                    required=source.required,
                    mode=source.mode,
                    sheet=source.sheet,
                    required_sheets=_required_sheets(params.control_id, name, source.model_dump()),
                    physical_source=name,
                    historical_selected=name in sources,
                    filename=entry.get("original_reference"),
                    state="available" if name in sources else "missing",
                    historical_sha256=entry.get("sha256"),
                    current_sha256=entry.get("sha256"),
                )
            )
        # The archived definition retains an ignored mapping source for explicit deviations.
        if MAPPING_SOURCE not in params.data_ingestion.sources:
            from app.main_pipeline_control.models.control_params import ControlParams

            original = ControlParams.model_validate_json(Path(manifest["definition"]["archived_path"]).read_text(encoding="utf-8"))
            mapping_source = original.data_ingestion.sources.get(MAPPING_SOURCE)
            if mapping_source is not None:
                result.sources.append(
                    RerunSourceContext(
                        source_name=MAPPING_SOURCE,
                        required=False,
                        mode=mapping_source.mode,
                        sheet=mapping_source.sheet,
                        physical_source=MAPPING_SOURCE,
                        historical_selected=False,
                        state="missing",
                        reason="Ignored by the original inline run; replacement required when selecting mapping.",
                    )
                )
    except (ValueError, OSError, KeyError, TypeError):
        result.replay_available = False
        result.blockers.append(
            RerunIssue(
                code="execution_capture_unavailable",
                message="Verified archived inputs and definition are unavailable; no legacy, upload or champion fallback is allowed.",
            )
        )
    result.execution_manifest = _public_execution_manifest(manifest)
    result.context_token = fingerprint(
        {"context": result.model_dump(exclude={"context_token"}), "capture": manifest_digest(manifest) if manifest else None}
    )
    return result


def _submit_captured(
    run_id: str, payload: RerunRequest, ctx: AppContext, user: dict, owner: str, key: str, request_fingerprint: str
) -> ExecutionAccepted:
    prepared = prepare(run_id, ctx)
    if not prepared.replay_available:
        raise business_error("EXECUTION_CAPTURE_UNAVAILABLE", "Verified historical captures are required", 422)
    if prepared.context_token != payload.context_token:
        raise business_error("RERUN_CONTEXT_CHANGED", "Historical capture changed; refresh preparation")
    required_warnings = {warning.code for warning in prepared.warnings if warning.requires_acknowledgement}
    if set(payload.acknowledged_warnings) != required_warnings:
        raise business_error("WARNINGS_NOT_ACKNOWLEDGED", "Acknowledge exactly the current required warnings", 422)
    run = repository.get_execution(ctx.db_path, run_id)
    if run is None:
        raise business_error("RUN_NOT_FOUND", "Origin execution not found", 404)
    manifest = _capture_manifest(run, ctx)
    params, archived_sources = prepare_replay_params(manifest)
    choice = payload.rules_source or manifest["rules_source"]
    deviations = []
    if choice != manifest["rules_source"]:
        from app.main_pipeline_control.models.control_params import ControlParams

        original = ControlParams.model_validate_json(Path(manifest["definition"]["archived_path"]).read_text(encoding="utf-8"))
        if choice == "mapping" and MAPPING_SOURCE in original.data_ingestion.sources:
            params.data_ingestion.sources[MAPPING_SOURCE] = original.data_ingestion.sources[MAPPING_SOURCE].model_copy(deep=True)
        if choice == "inline":
            inline_rules = original.data_transformation.params.get("categorization_rules")
            params.data_transformation.params["categorization_rules"] = inline_rules
        params.data_transformation.params.pop("replay_effective_rules", None)
        deviations.append({"kind": "rules_source", "before": manifest["rules_source"], "after": choice})
    expected = {item.source_name for item in prepared.sources}
    provided = set(payload.sources)
    if choice == "inline":
        expected.discard(MAPPING_SOURCE)
        provided.discard(MAPPING_SOURCE)
    if provided != expected:
        raise business_error("INVALID_SOURCE_CHOICES", "Provide one explicit choice for each historical source", 422)
    selected = {}
    for item in prepared.sources:
        if item.source_name == MAPPING_SOURCE and choice == "inline":
            continue
        selection = payload.sources[item.source_name]
        if selection.action == "reuse":
            if item.source_name not in archived_sources:
                raise business_error("SOURCE_NOT_REUSABLE", "No verified archived input for this source", 422, source_name=item.source_name)
            selected[item.source_name] = archived_sources[item.source_name]
        elif selection.action == "replace":
            if selection.filename is None:
                raise business_error("INVALID_INPUT_REFERENCE", "Replacement filename is required", 422)
            if Path(selection.filename).is_absolute():
                raise business_error("INVALID_INPUT_REFERENCE", "Replacement references must be relative", 422)
            selected[item.source_name] = str(confine(ctx.inputs_root, selection.filename))
            deviations.append({"kind": "input_replaced", "source_name": item.source_name})
            if item.source_name == MAPPING_SOURCE:
                params.data_transformation.params.pop("replay_effective_rules", None)
        elif item.required or item.source_name == MAPPING_SOURCE and choice == "mapping":
            raise business_error("REQUIRED_SOURCE", "Required source cannot be removed", 422, source_name=item.source_name)
        elif item.historical_selected:
            deviations.append({"kind": "input_removed", "source_name": item.source_name})
    params, selected = prepare_execution_params(
        params, selected, rules_source=choice, choice_origin="parent_manifest" if not deviations else "explicit_deviation"
    )
    if choice == "inline":
        _categorization_rule_columns(params.data_transformation.params["categorization_rules"])
    from app.main_pipeline_control.orchestrator.runner import check_sources

    check_sources(params, selected)
    validate_static(params)
    digests = {name: sha256_file(Path(path)) for name, path in selected.items()}
    # Both roots have already been independently confined. Relative paths preserve
    # archive identity through the runner's upload-oriented confinement helper.
    trusted_root = Path(os.path.commonpath([ctx.inputs_root.resolve(), ctx.untracked_dir.resolve()]))
    references = {name: Path(path).resolve().relative_to(trusted_root).as_posix() for name, path in selected.items()}
    from dataclasses import replace

    preview_ctx = replace(ctx, inputs_root=trusted_root)
    try:
        frame = _sample(preview_ctx, params, references, 50)
    except (ValueError, OSError, KeyError, StructureChangedError, SourceUnavailableError) as error:
        raise business_error("HISTORICAL_VALIDATION_FAILED", "Selected archived inputs or mapping are invalid", 422) from error
    if set(params.process_control.identity_columns) - set(frame.columns):
        raise business_error("HISTORICAL_VALIDATION_FAILED", "Historical identity columns are missing", 422)
    wanted = {
        column
        for rule in params.process_control.rules
        for condition in rule.conditions
        for column in (condition.column, condition.other_column)
        if column
    }
    if wanted - set(frame.columns):
        raise business_error("HISTORICAL_VALIDATION_FAILED", "Historical rule columns are missing", 422)
    if prepare(run_id, ctx).context_token != payload.context_token:
        raise business_error("RERUN_CONTEXT_CHANGED", "Capture changed during validation")
    if payload.control_date != manifest.get("control_date"):
        deviations.append({"kind": "control_date", "before": manifest.get("control_date"), "after": payload.control_date})
    before_semantics = captured_categorization_semantics(manifest)
    after_semantics = categorization_semantics(params.data_transformation.params)
    if before_semantics != after_semantics:
        deviations.append({"kind": "categorization_semantics_changed", "before": before_semantics, "after": after_semantics})
    effective = fingerprint(
        {
            "parent": run_id,
            "capture": manifest_digest(manifest),
            "rules_source": choice,
            "inputs": digests,
            "deviations": deviations,
            "request": request_fingerprint,
        }
    )
    submitted = ctx.runner.submit(
        f"{prepared.control_id}@{prepared.control_version}",
        references,
        inputs_root=trusted_root,
        control_date=payload.control_date,
        parent_run_id=run_id,
        rerun_key=key,
        rerun_owner=owner,
        rerun_request_fingerprint=request_fingerprint,
        rerun_fingerprint=effective,
        expected_source_shas=digests,
        expected_control_sha256=sha256_text(params.model_dump_json()),
        launched_by=launcher_name(user),
        author_id=owner,
        prepared_params=params,
        definition_path=Path(manifest["definition"]["archived_path"]),
        deviations=deviations,
        rules_source=choice,
        occurrence_id=run.get("occurrence_id"),
    )
    if run.get("occurrence_id"):
        from app.services.occurrence_service import OccurrenceService

        OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir).link_run_to_occurrence(
            run["occurrence_id"], submitted.run_id, submitted.control_version
        )
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=prepared.control_id,
        action_type="rerun_submitted",
        description="Relancement soumis",
        result="submitted",
        user=user,
        operation_id=key,
        run_id=submitted.run_id,
        parent_run_id=run_id,
        control_version=prepared.control_version,
    )
    conn.commit()
    return ExecutionAccepted(**vars(submitted), warnings=prepared.warnings)


def _selected_sources(
    prepared: RerunContextResponse,
    payload: RerunRequest,
    ctx: AppContext,
) -> tuple[dict[str, str], dict[str, str]]:
    expected = {source.source_name for source in prepared.sources}
    if set(payload.sources) != expected:
        raise business_error("INVALID_SOURCE_CHOICES", "Provide exactly one explicit choice for each historical source", 422)
    known_warnings = {warning.code for warning in prepared.warnings}
    acknowledged = set(payload.acknowledged_warnings)
    if acknowledged - known_warnings:
        raise business_error("UNKNOWN_WARNING", "Unknown warning acknowledgement", 422)
    required_warnings = {warning.code for warning in prepared.warnings if warning.requires_acknowledgement and not warning.source_name}
    sources: dict[str, str] = {}
    digests: dict[str, str] = {}
    for item in prepared.sources:
        choice = payload.sources[item.source_name]
        if choice.action == "remove":
            if item.required:
                raise business_error("REQUIRED_SOURCE", "A required source cannot be removed", 422, source_name=item.source_name)
            continue
        if choice.action == "reuse":
            if item.state not in {"available", "unverifiable"} or not item.filename:
                raise business_error(
                    "SOURCE_NOT_REUSABLE", "Refresh context and replace or remove this source", source_name=item.source_name
                )
            if item.state == "unverifiable":
                required_warnings.add(f"unverifiable:{item.source_name}")
            reference = item.filename
        else:
            if choice.filename is None:
                raise business_error("INVALID_INPUT_REFERENCE", "Replacement filename is required", 422)
            reference = choice.filename
            if Path(reference).is_absolute():
                raise business_error("INVALID_INPUT_REFERENCE", "Replacement references must be relative", 422)
        try:
            path = confine(ctx.inputs_root, reference)
            if not path.is_file():
                raise FileNotFoundError
        except (ValueError, OSError) as error:
            raise business_error(
                "INPUT_UNAVAILABLE", "Input is missing or outside inputs_root", 422, source_name=item.source_name
            ) from error
        sources[item.source_name] = path.relative_to(ctx.inputs_root.resolve()).as_posix()
        digests[item.source_name] = sha256_file(path)
        if choice.action == "reuse" and digests[item.source_name] != item.current_sha256:
            raise business_error("RERUN_CONTEXT_CHANGED", "Input changed before validation; refresh preparation")
        try:
            validation = _validate_source(
                prepared.control_id,
                ValidateSourceRequest(source_name=item.source_name, filename=sources[item.source_name], version=prepared.control_version),
                ctx,
                {"full_name": "System"},
                record_history=False,
            )
        except (ValueError, OSError, HTTPException) as error:
            raise business_error(
                "SOURCE_VALIDATION_FAILED", "Historical source validation failed", 422, source_name=item.source_name
            ) from error
        if not validation.ok:
            raise business_error(
                "SOURCE_VALIDATION_FAILED", "Input does not match the historical source", 422, source_name=item.source_name
            )
    if required_warnings - acknowledged:
        raise business_error(
            "WARNINGS_NOT_ACKNOWLEDGED",
            "Acknowledge required warnings before confirming",
            422,
            warnings=sorted(required_warnings - acknowledged),
        )
    return sources, digests


def submit(run_id: str, payload: RerunRequest, ctx: AppContext, user: dict) -> ExecutionAccepted:
    owner = principal_scope(user)
    key = str(payload.idempotency_key)
    request_data = payload.model_dump(mode="json", exclude={"idempotency_key"})
    request_data["acknowledged_warnings"] = sorted(set(payload.acknowledged_warnings))
    request_fingerprint = fingerprint({"parent": run_id, "request": request_data})
    try:
        replay = repository.find_rerun(ctx.db_path, owner, key, request_fingerprint)
        if replay:
            if replay["submission_error"]:
                raise PoolSubmissionError(replay["run_id"])
            warnings = []
            if replay["control_id"] == CONTROL_ID:
                warnings.append(
                    RerunIssue(
                        code="full_execution",
                        message="Full execution and configured actions will run again; LLM results are not deterministic.",
                        requires_acknowledgement=True,
                    )
                )
                manifest = (replay.get("transform_metrics") or {}).get("execution_manifest") or {}
                if any(item.get("kind") == "categorization_semantics_changed" for item in manifest.get("deviations", [])):
                    warnings.append(_semantics_warning())
            return ExecutionAccepted(
                **{field: replay[field] for field in ("run_id", "control_id", "control_version", "status")}, warnings=warnings
            )
        parent = repository.get_execution(ctx.db_path, run_id)
        fused_parent = fused_run.state(parent)
        if parent is not None and parent["control_id"] == CONTROL_ID and fused_parent is None:
            return _submit_captured(run_id, payload, ctx, user, owner, key, request_fingerprint)
        if payload.rules_source is not None and fused_parent is None:
            raise business_error("RULES_SOURCE_NOT_APPLICABLE", "rules_source is only applicable to categorization", 422)
        prepared = prepare(run_id, ctx)
        if any(issue.code == "historical_version_unavailable" for issue in prepared.blockers):
            raise business_error("HISTORICAL_VERSION_UNAVAILABLE", "Historical version is missing or invalid", 422)
        if prepared.context_token != payload.context_token:
            raise business_error("RERUN_CONTEXT_CHANGED", "Origin inputs or historical version changed; refresh preparation")
        version = control_store.read_control(ctx.controls_root, f"{prepared.control_id}@{prepared.control_version}")
        params = version.params
        read_options: dict[str, SourceReadOptions] = {}
        fused_launch: dict[str, Any] = {}
        if fused_parent is not None:
            # Fused origin: a fused run again, with the enrichment version of the origin, its files read as the
            # origin read them (separator or encoding chosen at its launch, for either phase).
            own_options, enrichment_options = fused_run.launch_read_options(fused_parent, version.params)
            read_options = {name: SourceReadOptions(**option) for name, option in (own_options | enrichment_options).items()}
            fused_launch = {"rules_source": payload.rules_source, "enrichment_version": fused_parent["enrichment_version"]}
            if enrichment_options:
                fused_launch["enrichment_read_options"] = enrichment_options
            if own_options:
                params = _with_read_options(version.params, {name: read_options[name] for name in own_options})
                fused_launch |= {"prepared_params": params, "definition_path": version.path}
        control_sha256 = sha256_text(params.model_dump_json())
        sources, digests = _selected_sources(prepared, payload, ctx)
        try:
            validation = dry_run(
                prepared.control_id,
                DryRunRequest(sources=sources, version=prepared.control_version, source_options=read_options),
                ctx,
            )
        except (ValueError, OSError, KeyError, HTTPException, StructureChangedError, SourceUnavailableError) as error:
            raise business_error("HISTORICAL_VALIDATION_FAILED", "Historical dry-run failed; check input compatibility", 422) from error
        if not validation.ok:
            raise business_error("HISTORICAL_VALIDATION_FAILED", "Historical rule or identity columns are missing", 422)
        current_digests = {name: sha256_file(confine(ctx.inputs_root, reference)) for name, reference in sources.items()}
        if current_digests != digests:
            raise business_error("RERUN_CONTEXT_CHANGED", "Selected inputs changed during validation; refresh preparation")
        if prepare(run_id, ctx).context_token != payload.context_token:
            raise business_error("RERUN_CONTEXT_CHANGED", "Inputs changed during validation; refresh preparation")
        effective = fingerprint(
            {
                "parent": run_id,
                "control": prepared.control_id,
                "version": prepared.control_version,
                "date": payload.control_date,
                "sources": sources,
                "sha256": digests,
                "request": request_fingerprint,
            }
        )
        from app.services.occurrence_service import OccurrenceService

        occ_service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
        parent_exec = repository.get_execution(ctx.db_path, run_id)
        parent_occ_id = parent_exec.get("occurrence_id") if parent_exec else None

        submitted = ctx.runner.submit(
            f"{prepared.control_id}@{prepared.control_version}",
            sources,
            inputs_root=ctx.inputs_root,
            control_date=payload.control_date,
            parent_run_id=run_id,
            rerun_key=key,
            rerun_owner=owner,
            rerun_request_fingerprint=request_fingerprint,
            rerun_fingerprint=effective,
            expected_source_shas=digests,
            expected_control_sha256=control_sha256,
            launched_by=launcher_name(user),
            author_id=owner,
            occurrence_id=parent_occ_id,
            **fused_launch,
        )
        if parent_occ_id:
            occ_service.link_run_to_occurrence(parent_occ_id, submitted.run_id, submitted.control_version)
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=prepared.control_id,
            action_type="rerun_submitted",
            description="Relancement soumis",
            result="submitted",
            user=user,
            operation_id=key,
            run_id=submitted.run_id,
            parent_run_id=run_id,
            control_version=prepared.control_version,
        )
        conn.commit()
        return ExecutionAccepted(**vars(submitted))
    except repository.RerunConflictError as error:
        raise business_error("IDEMPOTENCY_CONFLICT", "Confirmation key already used with different parameters") from error
    except repository.RerunOriginUnavailableError as error:
        raise business_error("RUN_NOT_FOUND", "Origin execution no longer exists or is not terminal", 404) from error
    except RerunPreflightChangedError as error:
        raise business_error("RERUN_CONTEXT_CHANGED", "Historical definition or selected inputs changed; refresh preparation") from error
    except PoolSubmissionError as error:
        raise business_error("POOL_SUBMISSION_FAILED", str(error), 503, run_id=error.run_id) from error
    except (control_store.ControlNotFoundError, ValueError, OSError, NotImplementedError, KeyError, TypeError) as error:
        raise business_error(
            "RERUN_PREFLIGHT_FAILED", "Historical version or input became unavailable; refresh preparation", 422
        ) from error
