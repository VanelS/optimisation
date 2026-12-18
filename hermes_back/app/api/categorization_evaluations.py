"""Run-local business judgments, separate from automated audit and dispositions."""
import asyncio
import io
import json
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Annotated, Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from app.api.categorization_evaluation_models import (
    AnalysisState,
    ApplicationProposal,
    BulkJob,
    CommentOption,
    EvaluationBulk,
    EvaluationBulkByFilter,
    EvaluationBulkResponse,
    EvaluationOperators,
    EvaluationPage,
    EvaluationPatch,
    EvaluationRationale,
    EvaluationRow,
    EvaluationSummary,
    ExportJob,
    ProcessedRowsPage,
    ReopenRequest,
    RevisionItem,
    TaxonomyMacro,
    WorkflowBulkDecision,
    WorkflowDecision,
    WorkflowDecisionByFilter,
    WorkflowDecisionResult,
    WorkflowRow,
)
from app.api.deps import AppContext, context
from app.core import categorization_bulk_jobs as bulk_jobs
from app.core import categorization_evaluations as store
from app.core import categorization_workflow as workflow_store
from app.core import repository
from app.core.scope import Scope, ensure_in_scope, get_scope
from app.core.utils_io import confine, validate_identifier
from app.domain.categorization_evaluations import COMMENTS, EvaluationValidationError
from app.services import categorization_bulk_by_filter as bulk_by_filter
from app.services import categorization_evaluation_excel as excel
from app.services import categorization_evaluation_full_export as full_export
from app.services import categorization_evaluation_processed_rows as processed_rows
from app.services import categorization_evaluation_source as source
from app.services import categorization_evaluations as service
from app.services import categorization_workflow as workflow
from app.services.auth.security import get_current_user
from app.services.categorization_evaluation_taxonomy import TaxonomyUnavailable, run_taxonomy, taxonomy_payload
router = APIRouter(prefix="/{run_id}/categorization-evaluations", tags=["evaluations metier"])
Context = Annotated[AppContext, Depends(context)]
@contextmanager
def _errors():
    from app.api.executions import _audit_errors
    try:
        yield
    except service.EvaluationNotFound as error:
        raise HTTPException(status_code=404, detail={"code": "categorization_occurrence_not_found"}) from error
    except service.EvaluationNotEligible as error:
        raise HTTPException(status_code=422, detail={"code": "categorization_occurrence_not_eligible"}) from error
    except EvaluationValidationError as error:
        raise HTTPException(status_code=422, detail={"code": "categorization_evaluation_invalid", "message": str(error)}) from error
    except TaxonomyUnavailable as error:
        raise HTTPException(status_code=409, detail={"code": "categorization_taxonomy_unavailable"}) from error
    except workflow.AnalysisClosed as error:
        raise HTTPException(status_code=409, detail={"code": "analysis_closed"}) from error
    except workflow.ProfileRequired as error:
        raise HTTPException(status_code=403, detail={"code": "profile_required", "profile": error.profile}) from error
    except workflow.OpenRowsRemain as error:
        raise HTTPException(status_code=409, detail={"code": "analysis_rows_pending", "pending": error.pending}) from error
    except workflow_store.WorkflowConflict as error:
        raise HTTPException(status_code=409, detail={"code": "workflow_state_conflict", "row_uids": json.loads(str(error))}) from error
    except store.BulkEvaluationVersionConflict as error:
        raise HTTPException(
            status_code=409, detail={"code": "categorization_evaluation_version_conflict", "row_uids": error.row_uids}
        ) from error
    except store.EvaluationVersionConflict as error:
        raise HTTPException(status_code=409, detail={"code": "categorization_evaluation_version_conflict"}) from error
    except bulk_by_filter.SelectionChanged as error:
        raise HTTPException(
            status_code=409, detail={"code": "categorization_bulk_selection_changed", "expected": error.expected, "actual": error.actual}
        ) from error
    except bulk_by_filter.SelectionInvalid as error:
        detail = {"code": error.code, "row_uids": error.row_uids, "count": error.count}
        if error.message:
            detail["message"] = error.message
        raise HTTPException(status_code=409 if error.code == "workflow_state_conflict" else 422, detail=detail) from error
    except full_export.ExportJobActive as error:
        raise HTTPException(status_code=409, detail={"code": "categorization_export_job_active", "job_id": error.job["job_id"]}) from error
    except bulk_jobs.BulkJobActive as error:
        raise HTTPException(status_code=409, detail={"code": "categorization_bulk_job_active", "job_id": error.job["job_id"]}) from error
    except Exception:
        with _audit_errors():
            raise
def _run(ctx: AppContext, run_id: str, scope: Scope):
    # Preserve uppercase runner ULIDs while validating the path identifier.
    validate_identifier(run_id.lower(), field="run_id")
    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root, db_path=ctx.db_path)
    assert found is not None
    if found["control_id"] != "manual_entries_categorization":
        raise HTTPException(status_code=422, detail={"code": "categorization_control_not_eligible"})
    root = confine(ctx.untracked_dir, "runs", "manual_entries_categorization", run_id)
    metrics = found.get("transform_metrics") or {}
    try:
        selection = source.select_mode(found, root, run_id)
    except source.EvaluationSourceUnavailable:
        # Older clients only know audit_unavailable; keep it while no suppression marker explains the absence.
        code = source.UNAVAILABLE_CODE if metrics.get("audit_suppressed") else source.LEGACY_UNAVAILABLE_CODE
        raise HTTPException(status_code=409, detail={"code": code}) from None
    return root, selection.reference
def _found(ctx: AppContext, run_id: str) -> dict:
    """Execution record of an already authorized run."""
    found = repository.get_execution(ctx.db_path, run_id)
    assert found is not None
    return found
def _parameters(request: Request, allowed: set[str]):
    from app.domain.audit_queries import AuditQueryInputError
    pairs = list(request.query_params.multi_items())
    if any(key not in allowed for key, _ in pairs) or len({key for key, _ in pairs}) != len(pairs):
        raise AuditQueryInputError("unknown or repeated evaluation parameter")
@router.get("", response_model=EvaluationPage)
def list_evaluations(
    run_id: str,
    request: Request,
    ctx: Context,
    evaluation_status: Annotated[Literal["new", "accepted", "rejected", "to_follow"] | None, Query(alias="status")] = None,
    categories_modified: bool | None = None,
    origins: Annotated[str | None, Query(max_length=30)] = None,
    operator_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    my_lines: bool = False,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, {"status", "categories_modified", "origins", "operator_id", "my_lines", "limit", "offset"})
        root, reference = _run(ctx, run_id, scope)
        if my_lines:
            raise HTTPException(status_code=422, detail={"code": "categorization_evaluation_my_operator_unavailable"})
        return service.list_page(
            ctx.db_path,
            root,
            reference,
            run_id,
            status=evaluation_status,
            categories_modified=categories_modified,
            origins=origins,
            operator_id=operator_id,
            my_lines=my_lines,
            limit=limit,
            offset=offset,
            found=_found(ctx, run_id),
        )
@router.get("/processed-rows", response_model=ProcessedRowsPage)
def list_processed_rows(
    run_id: str,
    request: Request,
    ctx: Context,
    evaluation_status: Annotated[Literal["new", "accepted", "rejected", "to_follow"] | None, Query(alias="status")] = None,
    categories_modified: bool | None = None,
    origins: Annotated[str | None, Query(max_length=30)] = None,
    operator_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    my_lines: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
    column_filters: Annotated[str | None, Query(max_length=8000)] = None,
    scope: Scope = Depends(get_scope),
):
    """Lignes traitees avec row_uid, version et statut d'evaluation, memes filtres que la liste d'evaluations.
    ``column_filters`` : JSON des filtres du tableau, combines en ET : objet ``{colonne: texte}`` (contient, sans casse)
    ou liste de filtres de l'explorateur des lignes (``[{column, op, ...}]``).
    """
    with _errors():
        _parameters(request, {"status", "categories_modified", "origins", "operator_id", "my_lines", "limit", "offset", "column_filters"})
        parsed_column_filters = _column_filters_param(column_filters)
        root, reference = _run(ctx, run_id, scope)
        if my_lines:
            raise HTTPException(status_code=422, detail={"code": "categorization_evaluation_my_operator_unavailable"})
        found = _found(ctx, run_id)
        if not found.get("processed_path"):
            raise HTTPException(status_code=404, detail={"code": "audit_run_unavailable"})
        return processed_rows.list_processed_rows(
            ctx.db_path,
            root,
            reference,
            found,
            confine(root, found["processed_path"]),
            run_id,
            status=evaluation_status,
            categories_modified=categories_modified,
            origins=origins,
            operator_id=operator_id,
            my_lines=my_lines,
            limit=limit,
            offset=offset,
            column_filters=parsed_column_filters,
        )
def _require_category_editor(user: dict) -> None:
    """CC&C ou DATR : le DATR fait tout ce que fait le CC&C (modifier le couple, importer), et valide en plus."""
    if not (workflow.has_profile(user, "ccc") or workflow.has_profile(user, "datr")):
        raise workflow.ProfileRequired("ccc")
def _column_filters_param(raw: str | None) -> dict[str, str] | list[dict[str, Any]]:
    from app.domain.audit_queries import AuditQueryInputError
    if raw is None:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        raise AuditQueryInputError("invalid column filters") from None
    return processed_rows.normalize_column_filters(value)
@router.get("/taxonomy", response_model=list[TaxonomyMacro])
def get_taxonomy(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    """Macros of the run's frozen rules with their sorted submacros and whether the submacro is free text."""
    with _errors():
        _parameters(request, set())
        _run(ctx, run_id, scope)
        return taxonomy_payload(run_taxonomy(_found(ctx, run_id)))
@router.get("/analysis", response_model=AnalysisState)
def get_analysis(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        total = workflow.population_total(ctx.db_path, root, reference, run_id, _found(ctx, run_id))
        return workflow.analysis_view(ctx.db_path, run_id, total)
@router.post("/close", response_model=AnalysisState)
def close_analysis(
    run_id: str, request: Request, ctx: Context, user: Annotated[dict, Depends(get_current_user)], scope: Scope = Depends(get_scope)
):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        workflow.require_profile(user, "datr")
        total = workflow.population_total(ctx.db_path, root, reference, run_id, _found(ctx, run_id))
        return workflow.close(ctx.db_path, run_id, user, total)
@router.post("/reopen", response_model=AnalysisState)
def reopen_analysis(
    run_id: str,
    request: Request,
    payload: ReopenRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        total = workflow.population_total(ctx.db_path, root, reference, run_id, _found(ctx, run_id))
        return workflow.reopen(ctx.db_path, run_id, user, payload.reason, total)
@router.post("/decisions/bulk", response_model=WorkflowDecisionResult)
def decide_bulk(
    run_id: str,
    request: Request,
    payload: WorkflowBulkDecision,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        uids = [target.row_uid for target in payload.targets]
        if len(set(uids)) != len(uids):
            raise EvaluationValidationError("duplicate bulk target")
        for uid in uids:
            validate_identifier(uid, field="row_uid")
        initials = service.ensure_eligible(root, reference, run_id, uids, _found(ctx, run_id))
        return workflow.decide(ctx.db_path, run_id, user, uids, payload.decision, payload.reason, initials, reference)
@router.get("/{row_uid}/workflow", response_model=WorkflowRow)
def get_workflow(run_id: str, row_uid: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        _run(ctx, run_id, scope)
        validate_identifier(row_uid, field="row_uid")
        return workflow.row_workflow(ctx.db_path, run_id, row_uid)
@router.get("/{row_uid}/revisions", response_model=list[RevisionItem])
def get_revisions(run_id: str, row_uid: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        _run(ctx, run_id, scope)
        validate_identifier(row_uid, field="row_uid")
        return workflow.revisions(ctx.db_path, run_id, row_uid)
@router.post("/{row_uid}/decision", response_model=WorkflowDecisionResult)
def decide_row(
    run_id: str,
    row_uid: str,
    request: Request,
    payload: WorkflowDecision,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        validate_identifier(row_uid, field="row_uid")
        initials = service.ensure_eligible(root, reference, run_id, [row_uid], _found(ctx, run_id))
        return workflow.decide(ctx.db_path, run_id, user, [row_uid], payload.decision, payload.reason, initials, reference)
@router.get("/summary", response_model=EvaluationSummary)
def summary(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        return service.summary(ctx.db_path, root, reference, run_id, _found(ctx, run_id))
@router.get("/comments", response_model=list[CommentOption])
def comments(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        # Authorization and publication availability come from _run; fixed labels need no audit read.
        _run(ctx, run_id, scope)
        return [{"code": code, "label": label} for code, label in COMMENTS.items()]
@router.get("/operators", response_model=EvaluationOperators)
def operator_options(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        return service.operator_options(ctx.db_path, root, reference, run_id, _found(ctx, run_id))
@router.post("/bulk", response_model=EvaluationBulkResponse)
def bulk_evaluations(
    run_id: str,
    request: Request,
    payload: EvaluationBulk,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        author = user.get("sub")
        if not isinstance(author, str) or not author.strip():
            raise HTTPException(status_code=401, detail="Authenticated principal required")
        root, reference = _run(ctx, run_id, scope)
        _require_category_editor(user)
        workflow.ensure_open(ctx.db_path, run_id)
        for target in payload.targets:
            validate_identifier(target.row_uid, field="row_uid")
        found = _found(ctx, run_id)
        result = service.bulk_evaluations(
            ctx.db_path,
            root,
            reference,
            run_id,
            payload.model_dump(exclude_unset=True),
            author,
            taxonomy=lambda: run_taxonomy(found),
            found=found,
        )
        workflow.after_ccc_write(ctx.db_path, run_id, result["rows"], user)
        return result
def _bulk_job(job: dict) -> dict:
    return {name: job[name] for name in BulkJob.model_fields}
def _filters(filters) -> dict:
    return {**filters.model_dump(exclude={"column_filters"}), "my_lines": False}
def _bulk_population(ctx: AppContext, root, reference, run_id: str, filters, found) -> list[dict]:
    """Evaluations matching the list filters, narrowed by the data table column filters when there are any."""
    rows = bulk_by_filter.resolve_population(ctx.db_path, root, reference, run_id, _filters(filters), found)
    column_filters = processed_rows.normalize_column_filters(filters.model_dump(exclude_none=True).get("column_filters"))
    if not column_filters or not rows:
        return rows
    if not found.get("processed_path"):
        raise HTTPException(status_code=404, detail={"code": "audit_run_unavailable"})
    population = bulk_by_filter.population_table(rows)
    kept = processed_rows.matching_row_uids(root, found, confine(root, found["processed_path"]), run_id, population, column_filters)
    return [row for row in rows if row["row_uid"] in kept]
@router.post("/bulk-by-filter", response_model=BulkJob, status_code=202)
def bulk_by_filter_evaluations(
    run_id: str,
    request: Request,
    payload: EvaluationBulkByFilter,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    """CC&C edit of every evaluation matching the filters, validated now and written by a tracked background job."""
    with _errors():
        _parameters(request, set())
        author = _exchange_author(user)
        root, reference = _run(ctx, run_id, scope)
        _require_category_editor(user)
        workflow.ensure_open(ctx.db_path, run_id)
        found = _found(ctx, run_id)
        rows = _bulk_population(ctx, root, reference, run_id, payload.filters, found)
        patch = bulk_by_filter.ccc_patch(payload.model_dump(exclude={"filters", "expected_count"}, exclude_unset=True))
        prepared = bulk_by_filter.prepare_ccc(rows, payload.expected_count, patch, lambda: run_taxonomy(found))
        return _bulk_job(bulk_by_filter.start_ccc(ctx.db_path, run_id, reference, author, user, prepared))
@router.post("/decisions/bulk-by-filter", response_model=BulkJob, status_code=202)
def decide_by_filter(
    run_id: str,
    request: Request,
    payload: WorkflowDecisionByFilter,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    """DATR decision on every evaluation matching the filters, validated now and written by a tracked background job."""
    with _errors():
        _parameters(request, set())
        _exchange_author(user)
        root, reference = _run(ctx, run_id, scope)
        workflow.require_profile(user, "datr")
        workflow.ensure_open(ctx.db_path, run_id)
        found = _found(ctx, run_id)
        rows = _bulk_population(ctx, root, reference, run_id, payload.filters, found)
        uids, initials = bulk_by_filter.prepare_decision(rows, payload.expected_count, payload.decision, payload.reason, user)
        job = bulk_by_filter.start_decision(ctx.db_path, run_id, reference, user, uids, initials, payload.decision, payload.reason)
        return _bulk_job(job)
@router.get("/bulk-jobs/{job_id}", response_model=BulkJob)
def get_bulk_job(run_id: str, job_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    """Progress of a bulk-by-filter job of this run (polled by the client)."""
    with _errors():
        _parameters(request, set())
        validate_identifier(run_id.lower(), field="run_id")
        found = repository.get_execution(ctx.db_path, run_id)
        ensure_in_scope(found, scope, ctx.controls_root, db_path=ctx.db_path)
        validate_identifier(job_id, field="job_id")
        job = bulk_jobs.get_job(ctx.db_path, run_id, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail={"code": "categorization_bulk_job_not_found"})
        return _bulk_job(job)
def _export_job(job: dict) -> dict:
    return {name: job[name] for name in ExportJob.model_fields}
@router.post("/full-export", response_model=ExportJob, status_code=202)
def start_full_export(
    run_id: str,
    request: Request,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    evaluation_status: Annotated[Literal["new", "accepted", "rejected", "to_follow"] | None, Query(alias="status")] = None,
    categories_modified: bool | None = None,
    origins: Annotated[str | None, Query(max_length=30)] = None,
    operator_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    scope: Scope = Depends(get_scope),
):
    """Read-only Excel export of every evaluation matching the filters, built by a tracked background job."""
    with _errors():
        _parameters(request, {"status", "categories_modified", "origins", "operator_id"})
        author = _exchange_author(user)
        root, reference = _run(ctx, run_id, scope)
        found = _found(ctx, run_id)
        if not found.get("processed_path"):
            raise HTTPException(status_code=404, detail={"code": "audit_run_unavailable"})
        filters = {
            "status": evaluation_status,
            "categories_modified": categories_modified,
            "origins": origins,
            "operator_id": operator_id,
            "my_lines": False,
        }
        processed = confine(root, found["processed_path"])
        return _export_job(full_export.start(ctx.db_path, root, reference, run_id, found, processed, filters, author))
def _owned_export(ctx: AppContext, run_id: str, job_id: str, user: dict, scope: Scope) -> tuple[dict, Path]:
    validate_identifier(run_id.lower(), field="run_id")
    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root, db_path=ctx.db_path)
    validate_identifier(job_id, field="job_id")
    job = full_export.get_job(ctx.db_path, run_id, job_id, _exchange_author(user))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "categorization_export_job_not_found"})
    return job, confine(ctx.untracked_dir, "runs", "manual_entries_categorization", run_id)
@router.get("/full-export/{job_id}", response_model=ExportJob)
def get_full_export(
    run_id: str,
    job_id: str,
    request: Request,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        job, _ = _owned_export(ctx, run_id, job_id, user, scope)
        return _export_job(job)
@router.get("/full-export/{job_id}/file")
def download_full_export(
    run_id: str,
    job_id: str,
    request: Request,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    """Serve the finished file by chunks (never loaded in memory)."""
    with _errors():
        _parameters(request, set())
        job, root = _owned_export(ctx, run_id, job_id, user, scope)
        path = full_export.file_path(root, job_id)
        if job["status"] != "succeeded" or not path.is_file():
            raise HTTPException(status_code=404, detail={"code": "categorization_export_file_unavailable"})
        return FileResponse(
            path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="evaluations-complet.xlsx",
            headers={"Cache-Control": "no-store"},
        )
def _exchange_author(user):
    author = user.get("sub")
    if not isinstance(author, str) or not author.strip():
        raise HTTPException(status_code=401, detail="Authenticated principal required")
    return author
@router.get("/export")
def export_evaluations(
    run_id: str,
    request: Request,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    evaluation_status: Annotated[Literal["new", "accepted", "rejected", "to_follow"] | None, Query(alias="status")] = None,
    categories_modified: bool | None = None,
    origins: Annotated[str | None, Query(max_length=30)] = None,
    operator_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    my_lines: bool = False,
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, {"status", "categories_modified", "origins", "operator_id", "my_lines"})
        author = _exchange_author(user)
        root, reference = _run(ctx, run_id, scope)
        if my_lines:
            raise HTTPException(status_code=422, detail={"code": "categorization_evaluation_my_operator_unavailable"})
        found = _found(ctx, run_id)
        if not found.get("processed_path"):
            raise HTTPException(status_code=404, detail={"code": "audit_run_unavailable"})
        content, identifier = excel.export_excel(
            ctx.db_path,
            root,
            reference,
            run_id,
            author,
            found,
            confine(root, found["processed_path"]),
            status=evaluation_status,
            categories_modified=categories_modified,
            origins=origins,
            operator_id=operator_id,
            my_lines=my_lines,
        )
        return Response(
            content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": 'attachment; filename="evaluations.xlsx"',
                "X-Evaluation-Export-Id": identifier,
                "Cache-Control": "no-store",
            },
        )
def _preview_multipart(ctx, root, reference, run_id, author, content_type, body, found):
    # The entire MIME/XLSX parser and all persistence run in the same worker.
    if (
        not content_type.lower().startswith("multipart/form-data;")
        or len(content_type) > 500
        or "\r" in content_type
        or "\n" in content_type
    ):
        raise EvaluationValidationError("multipart workbook required")
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    parts = list(message.iter_parts())
    if message.defects or len(parts) != 1 or parts[0].get_param("name", header="content-disposition") != "file":
        raise EvaluationValidationError("exactly one workbook file required")
    content = parts[0].get_payload(decode=True)
    if not isinstance(content, bytes):
        raise EvaluationValidationError("invalid workbook upload")
    with io.BytesIO(content) as stream:
        return excel.preview_excel(ctx.db_path, root, reference, run_id, author, stream, found)
@router.post("/import/preview")
async def preview_evaluations(
    run_id: str,
    request: Request,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    from app.domain.audit_queries import AuditQueryBudgetError, AuditQueryTimeoutError
    with _errors():
        _parameters(request, set())
        author = _exchange_author(user)
        root, reference = await run_in_threadpool(_run, ctx, run_id, scope)
        _require_category_editor(user)
        await run_in_threadpool(workflow.ensure_open, ctx.db_path, run_id)
        # Only the frozen manifest is needed to validate categories: the processed file is not read on import.
        found = await run_in_threadpool(repository.get_execution, ctx.db_path, run_id)
        maximum = excel.MAX_UPLOAD_BYTES + 64 * 1024
        body = bytearray()
        try:
            async with asyncio.timeout(excel.UPLOAD_SECONDS):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > maximum:
                        raise AuditQueryBudgetError("evaluation multipart byte budget exceeded")
                    body.extend(chunk)
        except TimeoutError:
            raise AuditQueryTimeoutError("evaluation upload deadline exceeded") from None
        return await run_in_threadpool(
            _preview_multipart, ctx, root, reference, run_id, author, request.headers.get("content-type", ""), body, found
        )
@router.post("/import/{preview_id}/commit")
def commit_evaluations(
    run_id: str,
    preview_id: str,
    request: Request,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        author = _exchange_author(user)
        root, reference = _run(ctx, run_id, scope)
        _require_category_editor(user)
        workflow.ensure_open(ctx.db_path, run_id)
        started = workflow.import_marker(ctx.db_path, run_id)
        result = excel.commit_excel(ctx.db_path, root, reference, run_id, author, preview_id, _found(ctx, run_id))
        workflow.after_excel_import(ctx.db_path, run_id, user, started)
        return result
@router.get(
    "/{row_uid}",
    response_model=EvaluationRow,
    responses={
        404: {"description": "Occurrence inconnue ou run hors scope"},
        409: {"description": "Audit indisponible ou invalide"},
        422: {"description": "Occurrence non eligible"},
    },
)
def get_evaluation(run_id: str, row_uid: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        validate_identifier(row_uid, field="row_uid")
        row = service.get_evaluation(ctx.db_path, root, reference, run_id, row_uid, _found(ctx, run_id))
        return workflow.with_ccc_proposer(ctx.db_path, run_id, row)
@router.get("/{row_uid}/application-proposal", response_model=ApplicationProposal)
def get_application_proposal(run_id: str, row_uid: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    """Entry key and application rationale of one occurrence; unavailable (never an error) without a verified link."""
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        print(f"---> reference : {reference}")
        validate_identifier(row_uid, field="row_uid")
        found = _found(ctx, run_id)
        if not found.get("processed_path"):
            return {
                "entry_key": None,
                "rationale": None,
                "macro_category": None,
                "submacro_category": None,
                "macro_resolved_by": None,
                "submacro_resolved_by": None,
                "available": False,
            }
        service.ensure_eligible(root, reference, run_id, [row_uid], found)
        return processed_rows.application_proposal(root, found, confine(root, found["processed_path"]), run_id, row_uid)
@router.get(
    "/{row_uid}/rationale",
    response_model=EvaluationRationale,
    responses={
        404: {"description": "Occurrence inconnue ou run hors scope"},
        409: {"description": "Audit indisponible ou invalide"},
        422: {"description": "Occurrence non eligible"},
    },
)
def get_rationale(run_id: str, row_uid: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        validate_identifier(row_uid, field="row_uid")
        return service.get_rationale(ctx.db_path, root, reference, run_id, row_uid, _found(ctx, run_id))
@router.patch(
    "/{row_uid}",
    response_model=EvaluationRow,
    responses={
        404: {"description": "Occurrence inconnue ou run hors scope"},
        409: {"description": "Version depassee ou audit indisponible"},
        422: {"description": "Occurrence non eligible ou etat metier invalide"},
    },
)
def patch_evaluation(
    run_id: str,
    row_uid: str,
    request: Request,
    payload: EvaluationPatch,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
):
    with _errors():
        _parameters(request, set())
        root, reference = _run(ctx, run_id, scope)
        validate_identifier(row_uid, field="row_uid")
        author = user.get("sub")
        if not isinstance(author, str) or not author.strip():
            raise HTTPException(status_code=401, detail="Authenticated principal required")
        data = payload.model_dump(exclude_unset=True)
        role = workflow.resolve_write_role(user, data.pop("as_profile", None))
        workflow.ensure_open(ctx.db_path, run_id)
        found = _found(ctx, run_id)
        result = service.patch_evaluation(
            ctx.db_path,
            root,
            reference,
            run_id,
            row_uid,
            data,
            author,
            role=role,
            taxonomy=lambda: run_taxonomy(found),
            found=found,
        )
        if role == "ccc":
            workflow.after_ccc_write(ctx.db_path, run_id, [result], user)
        elif result["status"] == "accepted":
            workflow.after_datr_validation(ctx.db_path, run_id, result, user)
        return workflow.with_ccc_proposer(ctx.db_path, run_id, result)

