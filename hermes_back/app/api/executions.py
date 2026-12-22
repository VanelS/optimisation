"""Routes des exécutions : historique, détail, artefacts.

La liste et le détail lisent EXCLUSIVEMENT `data/db/hermes.db`.
MLflow n'est interrogé que par `/artifacts`, et c'est la règle qui empêche une page
de liste de déclencher un `mlflow.search_runs()` par ligne — un N+1 sur la base que
les workers sont justement en train d'écrire.
"""

import copy
import io
import json
import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, NamedTuple

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask
from ulid import ULID

from app.api import categorization_evaluations
from app.api.deps import AppContext, context
from app.api.rows_explorer_models import (
    ExplorerColumn,
    ExplorerJudgeRequest,
    ExplorerJudgeResponse,
    ExplorerPageResponse,
    ExplorerRow,
    ExplorerValuesResponse,
)
from app.api.schemas import (
    ArtifactEntry,
    AuditDataResponse,
    CampaignCheck,
    CampaignSummary,
    ExecutionAccepted,
    ExecutionAudit,
    ExecutionDetail,
    ExecutionSummary,
    FdiStats,
    JudgedRow,
    ParquetStages,
    PerimetersRegenerated,
    RerunContextResponse,
    RerunRequest,
    RowsPageResponse,
    RunSourceEntry,
    RuleSummary,
    SectionRuleResult,
    SectionSummary,
    SourceAuditDetail,
    SSColumnMeta,
    SSDataPage,
    SSFamilyMeta,
    SSGroupMeta,
    SSKpi,
    SSReasonCount,
    SSResultsMeta,
    SSRowDiagnostic,
    SSRuleCount,
    SSRuleDiag,
    SSViewMeta,
    StepProgress,
)
from app.core import admin_settings, control_store, progress, repository, tracking
from app.core.database import get_connection
from app.core.scope import Scope, ensure_in_scope, get_scope, get_user_responsible_controls
from app.core.utils_io import PathOutsideScopeError, confine, now_iso, validate_identifier
from app.domain.audit_queries import AuditIncompleteError, AuditQueryError, AuditQueryInputError, AuditQueryIntegrityError, LineSearch
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import PoolSubmissionError
from app.main_pipeline_control.step4_action.postprocess import rows_view
from app.main_pipeline_control.step4_action.postprocess.excel_text_cells import keep_texts_as_texts
from app.main_pipeline_control.step4_action.postprocess.perimeter_outputs import (
    PERIMETER_WRITE_ERRORS,
    PERIMETERS_STEP,
    perimeters_failure,
    write_perimeter_outputs,
)
from app.schemas.ai import (
    ChatContextAreaBreakdown,
    ChatContextKpi,
    ChatContextManagerBreakdown,
    ChatContextRuleBreakdown,
    ChatContextSectionCompact,
    ChatContextServiceBreakdown,
    ChatContextSummary,
)
from app.services import audit_queries, control_trace, row_audit_detail, rows_explorer
from app.services.audit_availability import audit_available
from app.services.auth.security import get_current_user
from app.services.execution_manifest import CONTROL_ID as CATEGORIZATION_CONTROL_ID
from app.services.execution_manifest import prepare_replay_params, verify_execution_capture
from app.services.history_store import append_event, occurrence_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/executions", tags=["exécutions"], dependencies=[Depends(get_current_user)])

# L'étape dont le nœud 3 nomme sa sortie (`output_name(..., "processed", ...)`).
PROCESSED_STEP = "processed"

# Une date seule (2026-08-03) ou un horodatage ISO complet. Les deux se comparent
# correctement en texte à `started_at`, qui est toujours en UTC.
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}([T ].*)?$"

Context = Annotated[AppContext, Depends(context)]

# Phase d'un run fusionné lue par une route (`enrichment` ou `categorization`). Par défaut : la catégorisation si le
# run l'a atteinte, sinon l'enrichissement. 404 pour un run non fusionné ou une phase qu'il n'a pas.
Phase = Annotated[str | None, Query(max_length=20, description="Phase d'un run fusionné : enrichment ou categorization")]


@router.get("/{run_id}/rerun-context", response_model=RerunContextResponse)
def rerun_context(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> RerunContextResponse:
    from app.api.reruns import prepare

    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)
    return prepare(run_id, ctx)


@router.post("/{run_id}/rerun", response_model=ExecutionAccepted, status_code=status.HTTP_202_ACCEPTED)
def rerun_execution(
    run_id: str,
    payload: RerunRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
) -> ExecutionAccepted:
    from app.api.reruns import submit

    found = repository.get_execution(ctx.db_path, run_id)
    if found is not None:
        ensure_in_scope(found, scope, ctx.controls_root)
        # L'historique d'un contrôle désactivé reste lisible ; seul l'administrateur peut le relancer.
        if user.get("role") != "admin" and admin_settings.is_control_disabled(found["control_id"], ctx.controls_root.parent):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"contrôle inconnu : {found['control_id']!r}")
    return submit(run_id, payload, ctx, user)


@router.post(
    "/{run_id}/continue",
    response_model=ExecutionAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"description": "Run introuvable"},
        409: {"description": "Run non arrêté, déjà repris, ou synthèse modifiée"},
        503: {"description": "Reprise non partie : le run reste arrêté et se reprend plus tard"},
    },
)
def continue_execution(
    run_id: str,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    scope: Scope = Depends(get_scope),
) -> ExecutionAccepted:
    """Reprend un run arrêté à l'enrichissement : sa catégorisation part malgré les KO de cohérence.

    Même run, une seule fois : la décision et son auteur sont tracés (`fusion.accepted`, événement
    `enrichment_gaps_accepted`). 409 si le run n'est pas arrêté ou si la synthèse a changé depuis l'arrêt ; 503 si
    la reprise n'a pas pu partir (le run reste arrêté).
    Route synchrone : FastAPI l'exécute hors de la boucle d'événements.
    """
    from app.api.reruns import launcher_name

    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)
    assert found is not None
    # Comme la relance : seul l'administrateur agit sur un contrôle désactivé.
    if user.get("role") != "admin" and admin_settings.is_control_disabled(found["control_id"], ctx.controls_root.parent):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"contrôle inconnu : {found['control_id']!r}")
    try:
        author = user.get("sub") or user.get("email")
        submitted = ctx.runner.resume(
            run_id,
            author_id=author.strip().lower() if isinstance(author, str) and author.strip() else None,
            launched_by=launcher_name(user),
        )
    except fused_run.FusedRunError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except PoolSubmissionError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "POOL_SUBMISSION_FAILED", "message": str(error), "run_id": error.run_id},
        ) from error
    return ExecutionAccepted(**vars(submitted))


@router.get("", response_model=list[ExecutionSummary], status_code=status.HTTP_200_OK)
def list_executions(
    ctx: Context,
    control_id: str | None = None,
    execution_status: Annotated[str | None, Query(alias="status")] = None,
    since: Annotated[str | None, Query(pattern=DATE_PATTERN)] = None,
    until: Annotated[str | None, Query(pattern=DATE_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    scope: Scope = Depends(get_scope),
) -> list[dict[str, Any]]:
    """Historique paginé, filtrable par contrôle, statut et période (§11.2 écran 2).

    Les bornes sont contraintes par motif AVANT d'atteindre SQL. Elles sont bien
    passées en paramètres liés, donc non injectables ; le motif sert à autre chose :
    une chaîne quelconque comparée à des horodatages ISO rend silencieusement zéro
    ligne, et l'utilisateur conclut qu'il n'y a pas d'exécutions.
    """
    launched_by_filter = None
    allowed_controls = None
    if not scope.all:
        launched_by_filter = scope.user_sub or scope.user_name
        allowed_controls = get_user_responsible_controls(ctx.controls_root, scope)

    executions = repository.list_executions(
        ctx.db_path,
        control_id=control_id,
        status=execution_status,
        since=since,
        until=until,
        launched_by=launched_by_filter,
        allowed_control_ids=allowed_controls,
        limit=limit,
        offset=offset,
    )
    return [_public_execution(row) for row in executions]


@router.get(
    "/{run_id}",
    response_model=ExecutionDetail,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Run introuvable"}},
)
def get_execution(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Statut, nœud courant, compteurs, erreur.

    C'est la route que le front interroge toutes les deux secondes — et dont il
    ARRÊTE le polling dès que `status` est terminal (§11.1a).
    """
    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)
    assert found is not None
    # SendSummary forbids extra fields: expose only its shape, `target` being the recipient.
    found["sends"] = [
        {"send_id": send["send_id"], "status": send["status"], "sent_at": send["sent_at"], "recipient": send["target"]}
        for send in repository.list_sends(ctx.db_path, run_id)
    ]
    found["is_terminal"] = found["status"] in repository.TERMINAL_STATUSES
    found["mlflow_trace_url"] = tracking.trace_url(found.get("mlflow_trace_id"))
    found["steps"] = repository.list_steps(ctx.db_path, run_id)
    found.update(progress.summarize(found["steps"], found["status"]))
    return _public_execution(found)


@router.get("/{run_id}/steps", response_model=list[StepProgress], status_code=status.HTTP_200_OK)
def get_execution_steps(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> list[dict[str, Any]]:
    """Étapes et sous-étapes du run, dans l'ordre de déclaration."""
    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)
    return repository.list_steps(ctx.db_path, run_id)


def _public_execution_manifest(manifest: dict[str, Any] | None) -> dict[str, Any] | None:
    """Expose audit evidence, not private filesystem paths or source-cell text."""
    if not isinstance(manifest, dict):
        return None
    public = {
        key: copy.deepcopy(manifest[key])
        for key in (
            "schema_version",
            "compiler_version",
            "engine_version",
            "stage",
            "rules_source",
            "choice_origin",
            "control_id",
            "control_version",
            "control_digest",
            "effective_rules",
            "effective_rules_digest",
            "parent_run_id",
            "control_date",
        )
        if key in manifest
    }
    public["options"] = {
        key: copy.deepcopy(value)
        for key, value in manifest.get("options", {}).items()
        if key not in {"rules_path", "replay_effective_rules"} and "path" not in key.lower()
    }
    public["inputs"] = {
        name: {
            **{key: entry[key] for key in ("original_reference", "size_bytes", "sha256") if key in entry},
            "source_params": {key: entry.get("source_params", {}).get(key) for key in ("mode", "sheet")},
        }
        for name, entry in manifest.get("inputs", {}).items()
    }
    public["diagnostics"] = [
        {key: item[key] for key in ("sheet", "row", "cell", "formula_type", "kind", "position") if key in item}
        for item in manifest.get("diagnostics", [])
    ]
    public["deviations"] = [
        {key: item[key] for key in ("kind", "source_name", "before", "after", "sha256") if key in item}
        for item in manifest.get("deviations", [])
    ]
    return _sanitize_audit_value(public)


def _sanitize_audit_value(value: Any) -> Any:
    """Recursively remove path metadata and absolute path values at public boundaries."""
    if isinstance(value, dict):
        return {
            key: _sanitize_audit_value(item)
            for key, item in value.items()
            if "path" not in str(key).lower() and key not in {"capture_root", "run_params"}
        }
    if isinstance(value, list):
        return [_sanitize_audit_value(item) for item in value]
    if isinstance(value, str):
        from pathlib import PureWindowsPath

        if value.startswith(("/", "\\")) or PureWindowsPath(value).drive:
            return "[redacted]"
    return value


def _public_execution(found: dict[str, Any]) -> dict[str, Any]:
    public = dict(found)
    public["audit_available"] = audit_available(found)
    if isinstance(found.get("transform_metrics"), dict):
        # Run fusionné : ni chemin de fichier ni données de lancement dans les blocs `fusion` et `enrichment`.
        public["transform_metrics"] = fused_run.public_metrics(found["transform_metrics"])
        manifest = found["transform_metrics"].get("execution_manifest")
        if manifest is not None:
            public["transform_metrics"]["execution_manifest"] = _public_execution_manifest(manifest)
    if public.get("control_id") == "manual_entries_categorization":
        public["sources"] = {name: Path(str(raw).replace("\\", "/")).name for name, raw in (public.get("sources") or {}).items()}
        if public.get("error") and (found.get("transform_metrics") or {}).get("execution_manifest"):
            public["error"] = "Categorization execution failed; see audit stage and diagnostics."
    return public


def _replay_available(manifest: dict[str, Any] | None, ctx: AppContext) -> bool:
    if not manifest:
        return False
    try:
        confine(ctx.untracked_dir, manifest["capture_root"])
        prepare_replay_params(manifest)
    except (ValueError, OSError, KeyError, TypeError):
        return False
    return True


def _execution(ctx: AppContext, run_id: str, scope: Scope | None = None) -> dict[str, Any]:
    """La ligne d'exécution telle qu'elle est en base, vérifiée contre le périmètre de l'appelant."""
    found = repository.get_execution(ctx.db_path, run_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"run {run_id} inconnu")
    if scope is not None:
        ensure_in_scope(found, scope, ctx.controls_root)
    return found


def _run_context(ctx: AppContext, run_id: str, scope: Scope | None = None, phase: str | None = None) -> tuple[dict[str, Any], Path]:
    """L'exécution et son répertoire confiné sous `untracked/runs/`.

    `run_id` vient de l'URL sur une API non authentifiée : sans confinement vérifié
    sur le chemin RÉSOLU, un `../../..` sort du périmètre et sert un fichier
    arbitraire du disque.

    Run fusionné : l'exécution est rendue pour une phase (`fused_run.phase_view`), avec l'identifiant de contrôle et
    le répertoire de cette phase. Le périmètre est toujours vérifié sur le contrôle lancé.
    """
    try:
        found = fused_run.phase_view(_execution(ctx, run_id, scope), phase)
    except fused_run.PhaseNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
    control_id = validate_identifier(str(found["control_id"]), field="control_id")
    return found, confine(ctx.untracked_dir, "runs", control_id, run_id)


def _run_directory(ctx: AppContext, run_id: str, scope: Scope | None = None, phase: str | None = None) -> Path:
    """Le seul répertoire de run, sans son enregistrement."""
    return _run_context(ctx, run_id, scope, phase)[1]


def _current_dispositions(ctx: AppContext, control_id: str) -> dict[tuple[str, str], dict[str, Any]]:
    """Les dispositions ACTIVES, indexées par (clé métier, règle).

    C'est ce couple qui identifie un jugement (§5.4e) : une même ligne peut être
    jugée sur une règle et pas sur une autre.

    Cette lecture existe parce que le parquet fige les colonnes de disposition au
    moment du run. C'est ce qu'il faut pour le rapport PDF — il doit montrer ce
    qu'on savait ce jour-là — mais pas pour un écran interactif : sans cette
    surcouche, juger une anomalie ne change rien à l'affichage, et une disposition
    révoquée réapparaîtrait à chaque relecture du même run.
    """
    return {
        (str(row["identity_key"]), str(row["rule_name"])): {
            "judgment": row["judgment"],
            "author": row["author"],
            "date": row["created_at"],
        }
        for row in repository.list_dispositions(ctx.db_path, control_id)
    }


def _processed_parquet(directory: Path) -> Path:
    """Le parquet jugé produit par le nœud 3.

    Trouvé par motif et non par un chemin stocké en base : `executions` ne porte pas
    les chemins de sortie, et les y ajouter voudrait dire qu'une ligne de base peut
    désigner un fichier effacé. Le nom porte l'horodatage au format `%Y%m%d_%H%M%S`,
    qui trie lexicographiquement dans l'ordre chronologique — le `[-1]` est donc
    déterministe sans parser de date, même si un répertoire de run n'en contient
    jamais qu'un.
    """
    matches = sorted(directory.glob(f"*_{PROCESSED_STEP}_*.parquet"))
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "aucune ligne jugée pour ce run : le nœud process_control n'a pas abouti, ou ses fichiers ont été purgés de untracked/"
            ),
        )
    return matches[-1]


@router.delete(
    "/{run_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"description": "Run introuvable"}, 409: {"description": "Exécution en cours, suppression refusée"}},
)
def delete_execution(
    run_id: str, ctx: Context, user: Annotated[dict, Depends(get_current_user)], scope: Scope = Depends(get_scope)
) -> None:
    """Supprime une exécution terminale (succeeded ou failed) et ses artefacts.

    Refuse la suppression si l'exécution est en cours (queued ou running) pour
    ne pas orpheliner un worker actif. Retourne 204 en cas de succès.
    """
    import shutil

    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)

    try:
        assert found is not None
        repository.guard_audit_deletion(found)
        repository.delete_execution(ctx.db_path, run_id, user=user)
    except repository.AuditRetentionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "audit_publication_retained", "message": "Publication d'audit conservée ; suppression refusée."},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    # Suppression des artefacts sur disque (best-effort : ne bloque pas si absent)
    try:
        control_id = validate_identifier(str(found["control_id"]), field="control_id")
        run_dir = confine(ctx.untracked_dir, "runs", control_id, run_id)
        if run_dir.is_dir():
            shutil.rmtree(run_dir)
            logger.info("delete_execution: artefacts supprimés (%s)", run_dir)
        # Run fusionné : les fichiers de sa phase d'enrichissement vivent sous le contrôle d'enrichissement.
        fusion = fused_run.state(found)
        if fusion is not None:
            enrichment_id = validate_identifier(str(fusion["enrichment_control_id"]), field="control_id")
            enrichment_dir = confine(ctx.untracked_dir, "runs", enrichment_id, run_id)
            if enrichment_dir.is_dir():
                shutil.rmtree(enrichment_dir)
                logger.info("delete_execution: artefacts d'enrichissement supprimés (%s)", enrichment_dir)
    except Exception:  # noqa: BLE001
        logger.warning("delete_execution: impossible de supprimer les artefacts de %s", run_id)


@router.get("/{run_id}/sections-summary", response_model=list[SectionSummary], status_code=status.HTTP_200_OK)
def sections_summary(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> list[SectionSummary]:
    """Agrégat par section × règle pour une exécution donnée.

    Pour chaque section (identifiée par ses ``identity_columns``), retourne le
    résultat de chaque règle déclarée dans le contrôle.  Les sections sans aucun
    KO sont incluses : le front peut ainsi filtrer/trier librement.

    Tri : sections avec le plus de KO en premier, puis par ``identity_key``.
    Dégrade silencieusement si le parquet est absent.
    """
    found, directory = _run_context(ctx, run_id, scope)
    control_id = str(found["control_id"])
    control_version = str(found["control_version"])

    # ── Lecture du parquet ──────────────────────────────────────────────
    try:
        df = pd.read_parquet(_processed_parquet(directory))
    except HTTPException:
        return []

    rule_col = "control_rule" if "control_rule" in df.columns else None
    status_col = "control_status" if "control_status" in df.columns else None
    detail_col = "control_detail" if "control_detail" in df.columns else None

    if not rule_col or not status_col:
        return []

    # ── Colonnes d'identité depuis la définition champion ───────────────
    try:
        ctrl = control_store.read_control(ctx.controls_root, f"{control_id}@{control_version}")
        identity_cols: list[str] = list(ctrl.params.process_control.identity_columns)
    except control_store.ControlNotFoundError:
        return []

    if not identity_cols:
        return []

    # ── Règles déclarées (pour garantir une ligne par règle même à 0 KO) ──
    try:
        ctrl_doc = control_store.read_raw(ctx.controls_root, f"{control_id}@{control_version}")
        declared_rules: list[str] = [r["name"] for r in ctrl_doc.get("process_control", {}).get("rules", [])]
        rule_statuses: dict[str, str] = {r["name"]: r.get("status", "ko") for r in ctrl_doc.get("process_control", {}).get("rules", [])}
    except Exception:  # noqa: BLE001
        declared_rules = []
        rule_statuses = {}

    # ── Colonnes manager + périmètre (optionnelles — présentes pour section_setting) ──
    UNIT_MGR_COL = "unit_mgr_actual"
    SEC_MGR_COL = "section_mgr_actual"
    SERVICE_ACT_COL = "service_actual"
    SERVICE_EXP_COL = "service_expected"
    AREA_COL = "area"
    has_unit_mgr = UNIT_MGR_COL in df.columns
    has_sec_mgr = SEC_MGR_COL in df.columns
    has_service_act = SERVICE_ACT_COL in df.columns
    has_service_exp = SERVICE_EXP_COL in df.columns
    has_area = AREA_COL in df.columns

    # ── Pivot : section → règle → {n_ko, details} ───────────────────────
    # identity_key = valeurs des identity_cols jointes par "|"
    def _identity_key(row: "pd.Series[Any]") -> str:
        return "|".join(str(row.get(c, "")) for c in identity_cols)

    def _identity_dict(row: "pd.Series[Any]") -> dict[str, Any]:
        return {c: row.get(c) for c in identity_cols}

    def _str_raw(val: Any) -> str | None:
        """Retourne la valeur brute (y compris <NON AFFECTE> / <HORS PERIMETRE>)."""
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return None
        s = str(val).strip()
        return s if s else None

    # Structure : { identity_key: { "identity": {...}, "rules": {...}, managers, périmètre } }
    sections: dict[str, dict[str, Any]] = {}

    for _, row in df.iterrows():
        ikey = _identity_key(row)
        if ikey not in sections:
            sections[ikey] = {
                "identity": _identity_dict(row),
                "rules": {r: {"n_ko": 0, "details": []} for r in declared_rules},
                "unit_mgr": _str_raw(row.get(UNIT_MGR_COL)) if has_unit_mgr else None,
                "sec_mgr": _str_raw(row.get(SEC_MGR_COL)) if has_sec_mgr else None,
                "service_actual": _str_raw(row.get(SERVICE_ACT_COL)) if has_service_act else None,
                "service_expected": _str_raw(row.get(SERVICE_EXP_COL)) if has_service_exp else None,
                "area": _str_raw(row.get(AREA_COL)) if has_area else None,
            }
        rule = str(row.get(rule_col) or "")
        rstatus = str(row.get(status_col) or "").lower()
        if rule and rule not in sections[ikey]["rules"]:
            sections[ikey]["rules"][rule] = {"n_ko": 0, "details": []}
        if rule:
            if rstatus != "ok":
                sections[ikey]["rules"][rule]["n_ko"] += 1
                if detail_col:
                    d = row.get(detail_col)
                    if d is not None:
                        sections[ikey]["rules"][rule]["details"].append(str(d))

    # ── Construction des SectionSummary ─────────────────────────────────
    def _most_common(lst: list[str]) -> str | None:
        return max(set(lst), key=lst.count) if lst else None

    result: list[SectionSummary] = []
    for ikey, data in sections.items():
        rules_out: list[SectionRuleResult] = []
        n_ko_total = 0
        for rule_name, rdata in data["rules"].items():
            n_ko = rdata["n_ko"]
            n_ko_total += n_ko
            expected_status = rule_statuses.get(rule_name, "ko")
            actual_status = "ko" if n_ko > 0 else expected_status if expected_status == "pending" else "ok"
            rules_out.append(
                SectionRuleResult(
                    rule_name=rule_name,
                    status=actual_status,
                    n_ko=n_ko,
                    detail=_most_common(rdata["details"]),
                )
            )
        result.append(
            SectionSummary(
                identity=data["identity"],
                identity_key=ikey,
                rules=rules_out,
                n_ko_total=n_ko_total,
                unit_manager=data.get("unit_mgr"),
                section_manager=data.get("sec_mgr"),
                service_actual=data.get("service_actual"),
                service_expected=data.get("service_expected"),
                area=data.get("area"),
            )
        )

    # ── Tri : plus de KO en premier, puis par identity_key ──────────────
    result.sort(key=lambda s: (-s.n_ko_total, s.identity_key))
    return result


@router.get("/{run_id}/rows", response_model=RowsPageResponse, status_code=status.HTTP_200_OK)
def list_rows(
    run_id: str,
    ctx: Context,
    row_status: Annotated[str | None, Query(alias="status")] = None,
    rule_name: Annotated[str | None, Query(alias="rule_name")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    scope: Scope = Depends(get_scope),
) -> RowsPageResponse:
    """Les lignes jugées d'une exécution, paginées (page de jugement des anomalies).

    Filtrable par statut (``status``) et par règle (``rule_name``). Les deux filtres
    sont cumulatifs : ``status=ko&rule_name=check_montant`` rend les anomalies
    produites par cette règle uniquement.

    C'est la route qui rend `identity_key` OBTENABLE. Sans elle,
    `POST /rows/{identity_key}/disposition` accepte une clé que rien ne permet de
    connaître, et le front n'a d'autre choix que de télécharger le parquet et de le
    lire lui-même — donc de porter une logique métier que la suite Python ne teste
    pas (CLAUDE.md §7).
    """
    found, directory = _run_context(ctx, run_id, scope)
    reference = f"{found['control_id']}@{found['control_version']}"
    try:
        version = control_store.read_control(ctx.controls_root, reference)
    except control_store.ControlNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error

    identity_columns = tuple(version.params.process_control.identity_columns)
    page = rows_view.select_rows(
        pd.read_parquet(_processed_parquet(directory)),
        identity_columns=identity_columns,
        dispositions=_current_dispositions(ctx, str(found["control_id"])),
        status=row_status,
        rule_name=rule_name,
        limit=limit,
        offset=offset,
    )
    return RowsPageResponse(
        run_id=run_id,
        control_id=str(found["control_id"]),
        control_version=str(found["control_version"]),
        identity_columns=list(identity_columns),
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        rows=[JudgedRow.model_validate(row) for row in page.rows],
    )


def _explorer_query(
    parquet: Path, row_status: str | None, rule_name: str | None, filters: str | None, sort: str | None, desc: bool, columns: str | None
) -> rows_explorer.ExplorerQuery:
    """Paramètres de l'explorateur, vérifiés contre le catalogue de l'exécution (422 sinon)."""
    catalog = rows_explorer.catalog_for(parquet)
    chosen: list[str] | None = None
    if columns is not None and columns.strip():
        try:
            parsed = json.loads(columns)
        except ValueError:
            raise rows_explorer.ExplorerInputError("columns : liste JSON attendue") from None
        if not isinstance(parsed, list) or not all(isinstance(name, str) for name in parsed):
            raise rows_explorer.ExplorerInputError("columns : liste JSON de noms attendue")
        chosen = parsed
    return rows_explorer.ExplorerQuery(
        status=row_status or None,
        rule_name=rule_name or None,
        filters=tuple(rows_explorer.parse_filters(filters, catalog)),
        sort=sort or None,
        desc=desc,
        columns=chosen,
    )


@contextmanager
def _explorer_errors():
    try:
        yield
    except rows_explorer.ExplorerInputError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error


@router.get("/{run_id}/rows-explorer", response_model=ExplorerPageResponse, status_code=status.HTTP_200_OK)
def explore_rows(
    run_id: str,
    ctx: Context,
    row_status: Annotated[str | None, Query(alias="status")] = None,
    rule_name: Annotated[str | None, Query(alias="rule_name")] = None,
    filters: Annotated[str | None, Query(description="Liste JSON de filtres {column, op, values|value|min|max}")] = None,
    sort: Annotated[str | None, Query()] = None,
    desc: Annotated[bool, Query()] = False,
    columns: Annotated[str | None, Query(description="Liste JSON des colonnes à renvoyer ; défaut : colonnes visibles")] = None,
    judgeable: Annotated[bool, Query(description="Seulement les lignes encore à juger (compte du lot)")] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    phase: Phase = None,
    scope: Scope = Depends(get_scope),
) -> ExplorerPageResponse:
    """Toutes les colonnes des lignes jugées, filtrées et triées côté serveur (tableau des lignes).

    Complète `GET /rows` sans le remplacer : mêmes champs de jugement par ligne, plus les valeurs des colonnes
    demandées, le catalogue des colonnes (groupe, nature, visibilité par défaut) et deux totaux, filtré et complet.
    """
    found, directory = _run_context(ctx, run_id, scope, phase)
    reference = f"{found['control_id']}@{found['control_version']}"
    try:
        version = control_store.read_control(ctx.controls_root, reference)
    except control_store.ControlNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
    identity_columns = list(version.params.process_control.identity_columns)
    parquet = _processed_parquet(directory)
    with _explorer_errors():
        query = replace(_explorer_query(parquet, row_status, rule_name, filters, sort, desc, columns), judgeable=judgeable)
        result = rows_explorer.page(
            parquet, _current_dispositions(ctx, str(found["control_id"])), identity_columns, query, limit=limit, offset=offset
        )
    return ExplorerPageResponse(
        run_id=run_id,
        control_id=str(found["control_id"]),
        control_version=str(found["control_version"]),
        identity_columns=identity_columns,
        columns=[
            ExplorerColumn(name=column.name, group=column.group, kind=column.kind, default_visible=column.default_visible)
            for column in result["columns"]
        ],
        selected=result["selected"],
        total=result["total"],
        total_all=result["total_all"],
        limit=limit,
        offset=offset,
        rows=[ExplorerRow.model_validate(row) for row in result["rows"]],
    )


@router.get("/{run_id}/rows-explorer/values", response_model=ExplorerValuesResponse, status_code=status.HTTP_200_OK)
def explore_values(
    run_id: str,
    ctx: Context,
    column: Annotated[str, Query(min_length=1)],
    row_status: Annotated[str | None, Query(alias="status")] = None,
    rule_name: Annotated[str | None, Query(alias="rule_name")] = None,
    filters: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    phase: Phase = None,
    scope: Scope = Depends(get_scope),
) -> ExplorerValuesResponse:
    """Valeurs les plus fréquentes d'une colonne sous les autres filtres actifs (liste à cocher d'un filtre)."""
    found, directory = _run_context(ctx, run_id, scope, phase)
    parquet = _processed_parquet(directory)
    with _explorer_errors():
        query = _explorer_query(parquet, row_status, rule_name, filters, None, False, None)
        result = rows_explorer.values(
            parquet, _current_dispositions(ctx, str(found["control_id"])), query, column, search=search, limit=limit
        )
    return ExplorerValuesResponse.model_validate(result)


@router.get("/{run_id}/rows-explorer/export", status_code=status.HTTP_200_OK)
def export_explored_rows(
    run_id: str,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    row_status: Annotated[str | None, Query(alias="status")] = None,
    rule_name: Annotated[str | None, Query(alias="rule_name")] = None,
    filters: Annotated[str | None, Query()] = None,
    sort: Annotated[str | None, Query()] = None,
    desc: Annotated[bool, Query()] = False,
    columns: Annotated[str | None, Query()] = None,
    phase: Phase = None,
    scope: Scope = Depends(get_scope),
) -> FileResponse:
    """Lignes filtrées au format CSV (UTF-8 avec BOM, séparateur « ; »), tracé dans le suivi du contrôle."""
    found, directory = _run_context(ctx, run_id, scope, phase)
    parquet = _processed_parquet(directory)
    handle, name = tempfile.mkstemp(prefix="hermes_rows_", suffix=".csv")
    os.close(handle)
    target = Path(name)
    try:
        with _explorer_errors():
            query = _explorer_query(parquet, row_status, rule_name, filters, sort, desc, columns)
            count = rows_explorer.export_csv(parquet, _current_dispositions(ctx, str(found["control_id"])), query, target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=str(found["control_id"]),
        action_type="rows_exported",
        description="Lignes filtrées exportées",
        result="succeeded",
        user=user,
        operation_id=f"{run_id}:rows_exported:{ULID()}",
        run_id=run_id,
        control_version=str(found["control_version"]),
        metadata={"rows": count, "filters": len(query.filters), "status": query.status, "rule_name": query.rule_name},
    )
    conn.commit()
    filename = f"{found['control_id']}_{run_id}_lignes.csv"
    return FileResponse(target, filename=filename, media_type="text/csv", background=BackgroundTask(target.unlink, missing_ok=True))


MAX_BATCH_JUDGMENTS = 50_000


def _occurrence_service(ctx: AppContext) -> Any:
    from app.services.occurrence_service import OccurrenceService

    return OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)


@router.post("/{run_id}/rows-explorer/judge", response_model=ExplorerJudgeResponse, status_code=status.HTTP_200_OK)
def judge_explored_rows(
    run_id: str,
    payload: ExplorerJudgeRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    phase: Phase = None,
    scope: Scope = Depends(get_scope),
) -> ExplorerJudgeResponse:
    """Juge en une fois toutes les lignes filtrées encore à juger (mêmes règles que le jugement d'une ligne).

    Une transaction pour le lot, UN recalcul de l'occurrence (il relit le parquet complet : une fois par ligne,
    un lot de milliers de lignes prendrait des heures) et UN événement de suivi qui porte le motif et le nombre ;
    chaque disposition garde son auteur, son motif et sa date dans la table des dispositions.
    """
    found, directory = _run_context(ctx, run_id, scope, phase)
    if found.get("phase") == fused_run.PHASE_ENRICHMENT:
        # Les lignes d'enrichissement d'un run fusionné se lisent ; seules celles de la catégorisation se jugent.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Les lignes d'enrichissement ne se jugent pas.")
    control_id = str(found["control_id"])
    parquet = _processed_parquet(directory)
    with _explorer_errors():
        query = _explorer_query(parquet, payload.status, payload.rule_name, json.dumps(payload.filters), None, False, None)
        keys = rows_explorer.judgeable_keys(parquet, _current_dispositions(ctx, control_id), query)
    if len(keys) != payload.expected_count:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"le lot a changé : {len(keys)} lignes à juger au lieu de {payload.expected_count}. Recompter avant de juger.",
        )
    if len(keys) > MAX_BATCH_JUDGMENTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"lot trop grand : {len(keys)} lignes, au plus {MAX_BATCH_JUDGMENTS}. Affiner les filtres.",
        )
    occurrences = _occurrence_service(ctx)
    period_key = None
    if found.get("occurrence_id"):
        occurrence = occurrences.get_occurrence(found["occurrence_id"])
        if occurrence:
            period_key = occurrence.get("period_key")
    if not period_key and found.get("control_date"):
        period_key = str(found["control_date"])[:7]
    valid_from, valid_until = occurrences.compute_disposition_validity(control_id, period_key)
    created, conflicts = repository.create_dispositions(
        ctx.db_path,
        [
            repository.NewDisposition(
                disposition_id=str(ULID()),
                control_id=control_id,
                identity_key=identity_key,
                rule_name=rule_name,
                judgment=payload.judgment,
                reason=payload.reason,
                author=payload.author,
                control_version=str(found["control_version"]),
                run_id=run_id,
                valid_from_period=valid_from,
                valid_until_period=valid_until,
                reason_category=payload.reason_category,
            )
            for identity_key, rule_name in keys
        ],
    )
    if found.get("occurrence_id"):
        occurrences.refresh(found["occurrence_id"])
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="dispositions_batch_created",
        description="Dispositions créées par lot",
        result="succeeded",
        user=user,
        operation_id=f"{run_id}:dispositions_batch:{ULID()}",
        run_id=run_id,
        control_version=str(found["control_version"]),
        metadata={
            "created": created,
            "conflicts": conflicts,
            "judgment": payload.judgment,
            "reason": payload.reason,
            "reason_category": payload.reason_category,
            "status": query.status,
            "rule_name": query.rule_name,
            "filters": payload.filters,
        },
    )
    conn.commit()
    return ExplorerJudgeResponse(created=created, conflicts=conflicts)


@router.get("/{run_id}/rules-summary", response_model=list[RuleSummary], status_code=status.HTTP_200_OK)
def rules_summary(run_id: str, ctx: Context, phase: Phase = None, scope: Scope = Depends(get_scope)) -> list[RuleSummary]:
    """Agrégat par règle pour la dernière exécution.

    Calcule pour chaque règle : n_ok, n_ko, pct_ko, current_value (valeur la plus
    fréquente parmi les control_detail KO) et expected_value (libellé des conditions
    de la définition champion).

    404 si le run n'a pas de parquet jugé (exécution échouée ou non terminée).
    """
    found, directory = _run_context(ctx, run_id, scope, phase)
    reference = f"{found['control_id']}@{found['control_version']}"

    # ── Lecture du parquet jugé ─────────────────────────────────────────
    parquet_path = _processed_parquet(directory)
    df = pd.read_parquet(parquet_path)

    # ── Calcul des statistiques par règle ───────────────────────────────
    rule_col = "control_rule" if "control_rule" in df.columns else None
    status_col = "control_status" if "control_status" in df.columns else None
    detail_col = "control_detail" if "control_detail" in df.columns else None

    if rule_col is None or status_col is None:
        return []

    rules: dict[str, dict] = {}
    for _, row in df.iterrows():
        name = str(row[rule_col]) if pd.notna(row[rule_col]) else "(sans règle)"
        if name not in rules:
            rules[name] = {"n_ok": 0, "n_ko": 0, "details": []}
        if str(row[status_col]).lower() in ("ok", "pass", "passed"):
            rules[name]["n_ok"] += 1
        else:
            rules[name]["n_ko"] += 1
            if detail_col and pd.notna(row[detail_col]) and row[detail_col]:
                rules[name]["details"].append(str(row[detail_col]))

    # ── expected_value depuis la définition champion ────────────────────
    rule_defs: dict[str, dict] = {}
    try:
        doc = control_store.read_raw(ctx.controls_root, reference)
        pc_rules = doc.get("process_control", {}).get("rules", [])
        rule_defs = {r["name"]: r for r in pc_rules if "name" in r}
    except Exception:  # noqa: BLE001 — dégrade silencieusement
        pass

    result: list[RuleSummary] = []
    for name, data in rules.items():
        n_total = data["n_ok"] + data["n_ko"]
        pct_ko = round(data["n_ko"] / n_total * 100, 1) if n_total else 0.0
        current_value = _most_common(data["details"]) if data["details"] else None
        expected_value = _format_expected(rule_defs.get(name, {}))
        result.append(
            RuleSummary(
                rule_name=name,
                n_ok=data["n_ok"],
                n_ko=data["n_ko"],
                n_total=n_total,
                pct_ko=pct_ko,
                expected_value=expected_value,
                current_value=current_value,
                description=rule_defs.get(name, {}).get("description") or None,
                columns=_rule_columns(rule_defs.get(name, {})),
            )
        )

    return result


def _rule_columns(rule_def: dict) -> list[str]:
    """Colonnes testées par une règle (any_of / all_of / none_of), sans doublon, dans l'ordre de la définition."""
    columns: list[str] = []
    for mode in ("any_of", "all_of", "none_of"):
        for condition in rule_def.get(mode) or []:
            column = condition.get("column") if isinstance(condition, dict) else None
            if isinstance(column, str) and column and column not in columns:
                columns.append(column)
    return columns


def _most_common(values: list[str]) -> str | None:
    """Valeur la plus fréquente dans une liste. `None` si la liste est vide."""
    if not values:
        return None
    freq: dict[str, int] = {}
    for v in values:
        freq[v] = freq.get(v, 0) + 1
    return max(freq, key=lambda k: freq[k])


def _format_expected(rule_def: dict) -> str | None:
    """Construit un libellé humain depuis any_of / all_of / none_of."""
    for mode in ("any_of", "all_of", "none_of"):
        conditions = rule_def.get(mode, [])
        if not conditions:
            continue
        parts = []
        for cond in conditions:
            col = cond.get("column", "?")
            op = cond.get("op", "?")
            val = cond.get("value", "")
            if val == "" or val is None:
                parts.append(f"{col} {op}")
            else:
                parts.append(f"{col} {op} {val}")
        return " ∧ ".join(parts) if mode == "all_of" else f"{mode}({', '.join(parts)})"
    return None


@router.get("/{run_id}/export-excel", status_code=status.HTTP_200_OK, summary="Export Excel des résultats")
def export_excel(
    run_id: str, ctx: Context, user: Annotated[dict, Depends(get_current_user)], scope: Scope = Depends(get_scope)
) -> StreamingResponse:
    """Génère un classeur Excel (.xlsx) avec les résultats de l'exécution.

    Le classeur contient trois onglets :
      - Résumé exécution : métadonnées du run (control_id, version, statuts, date)
      - Résumé par règle : agrégats n_ok / n_ko / pct_ko par règle
      - Détail par section : une ligne par section × règle avec managers et service

    Réutilise exactement les mêmes calculs que rules_summary et sections_summary.
    404 si le parquet n'existe pas (exécution non terminée ou échouée).
    """
    found, directory = _run_context(ctx, run_id, scope)
    control_id = str(found["control_id"])
    control_version = str(found["control_version"])

    # ── Parquet ─────────────────────────────────────────────────────────
    parquet_path = _processed_parquet(directory)
    try:
        df = pd.read_parquet(parquet_path)
    except HTTPException:
        raise

    # ── Onglet 1 : résumé exécution ─────────────────────────────────────
    summary_rows = [
        {"Champ": "Run ID", "Valeur": run_id},
        {"Champ": "Contrôle", "Valeur": control_id},
        {"Champ": "Version", "Valeur": control_version},
        {"Champ": "Statut", "Valeur": str(found.get("status", ""))},
        {"Champ": "Démarrée", "Valeur": str(found.get("started_at", ""))},
        {"Champ": "Terminée", "Valeur": str(found.get("ended_at", ""))},
        {"Champ": "Lignes totales", "Valeur": len(df)},
        {
            "Champ": "Lignes OK",
            "Valeur": int((df.get("control_status", pd.Series(dtype=str)).str.lower().isin({"ok", "pass", "passed"})).sum())
            if "control_status" in df.columns
            else "",
        },
        {
            "Champ": "Lignes KO",
            "Valeur": int((~df.get("control_status", pd.Series(dtype=str)).str.lower().isin({"ok", "pass", "passed"})).sum())
            if "control_status" in df.columns
            else "",
        },
    ]
    df_summary = pd.DataFrame(summary_rows)

    # ── Onglet 2 : résumé par règle ─────────────────────────────────────
    rule_col = "control_rule" if "control_rule" in df.columns else None
    status_col = "control_status" if "control_status" in df.columns else None
    detail_col = "control_detail" if "control_detail" in df.columns else None

    rules_data: dict[str, dict] = {}
    if rule_col and status_col:
        for _, row in df.iterrows():
            name = str(row[rule_col]) if pd.notna(row[rule_col]) else "(sans règle)"
            if name not in rules_data:
                rules_data[name] = {"n_ok": 0, "n_ko": 0, "details": []}
            if str(row[status_col]).lower() in ("ok", "pass", "passed"):
                rules_data[name]["n_ok"] += 1
            else:
                rules_data[name]["n_ko"] += 1
                if detail_col and pd.notna(row.get(detail_col)) and row[detail_col]:
                    rules_data[name]["details"].append(str(row[detail_col]))

    rules_rows = []
    for name, data in rules_data.items():
        n_total = data["n_ok"] + data["n_ko"]
        pct_ko = round(data["n_ko"] / n_total * 100, 1) if n_total else 0.0
        rules_rows.append(
            {
                "Règle": name,
                "Total": n_total,
                "OK": data["n_ok"],
                "KO": data["n_ko"],
                "% KO": pct_ko,
                "Valeur constatée": _most_common(data["details"]) if data["details"] else "",
            }
        )
    df_rules = pd.DataFrame(rules_rows) if rules_rows else pd.DataFrame(columns=["Règle", "Total", "OK", "KO", "% KO", "Valeur constatée"])

    # ── Onglet 3 : détail par section ───────────────────────────────────
    UNIT_MGR_COL = "unit_mgr_actual"
    SEC_MGR_COL = "section_mgr_actual"
    SERVICE_ACT_COL = "service_actual"
    SERVICE_EXP_COL = "service_expected"
    AREA_COL = "area"

    try:
        ctrl = control_store.read_control(ctx.controls_root, f"{control_id}@{control_version}")
        identity_cols: list[str] = list(ctrl.params.process_control.identity_columns)
    except Exception:  # noqa: BLE001
        identity_cols = []

    sections_rows = []
    if rule_col and status_col and identity_cols:

        def _ikey(row: "pd.Series[Any]") -> str:
            return "|".join(str(row.get(c, "")) for c in identity_cols)

        groups: dict[str, dict] = {}
        for _, row in df.iterrows():
            ikey = _ikey(row)
            if ikey not in groups:
                groups[ikey] = {
                    "identity": {c: row.get(c) for c in identity_cols},
                    "unit_mgr": row.get(UNIT_MGR_COL) if UNIT_MGR_COL in df.columns else None,
                    "sec_mgr": row.get(SEC_MGR_COL) if SEC_MGR_COL in df.columns else None,
                    "service_actual": row.get(SERVICE_ACT_COL) if SERVICE_ACT_COL in df.columns else None,
                    "service_expected": row.get(SERVICE_EXP_COL) if SERVICE_EXP_COL in df.columns else None,
                    "area": row.get(AREA_COL) if AREA_COL in df.columns else None,
                    "rules": {},
                }
            rule = str(row[rule_col]) if pd.notna(row.get(rule_col)) else "(sans règle)"
            if rule not in groups[ikey]["rules"]:
                groups[ikey]["rules"][rule] = {"n_ko": 0, "status": "ok"}
            if str(row[status_col]).lower() not in ("ok", "pass", "passed"):
                groups[ikey]["rules"][rule]["n_ko"] += 1
                groups[ikey]["rules"][rule]["status"] = "ko"

        for ikey, sec in groups.items():
            base: dict[str, Any] = {}
            for col in identity_cols:
                base[col] = sec["identity"].get(col, "")
            base["Resp. unité"] = sec["unit_mgr"] or ""
            base["Resp. section"] = sec["sec_mgr"] or ""
            base["Service constaté"] = sec["service_actual"] or ""
            base["Service attendu"] = sec["service_expected"] or ""
            base["Zone"] = sec["area"] or ""
            base["Total KO"] = sum(r["n_ko"] for r in sec["rules"].values())
            for rule_name, rdata in sec["rules"].items():
                base[f"KO {rule_name}"] = rdata["n_ko"]
            sections_rows.append(base)

        sections_rows.sort(key=lambda r: -r.get("Total KO", 0))

    df_sections = pd.DataFrame(sections_rows) if sections_rows else pd.DataFrame()

    # ── Écriture Excel en mémoire ───────────────────────────────────────
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:  # type: ignore[call-overload]
        for sheet_name, frame in (("Résumé exécution", df_summary), ("Résumé par règle", df_rules), ("Détail par section", df_sections)):
            frame.to_excel(writer, sheet_name=sheet_name, index=False)
            keep_texts_as_texts(writer.sheets[sheet_name], frame)

        # Mise en forme : largeur automatique sur chaque onglet
        for sheet in writer.sheets.values():
            for col_cells in sheet.columns:
                max_len = max(
                    (len(str(c.value)) for c in col_cells if c.value is not None),
                    default=8,
                )
                sheet.column_dimensions[col_cells[0].column_letter].width = min(max_len + 2, 50)

    buf.seek(0)
    filename = f"hermes_{control_id}_{run_id[:8]}.xlsx"
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="export_excel",
        description="Export Excel généré",
        result="succeeded",
        user=user,
        operation_id=occurrence_id(run_id, "export_excel"),
        run_id=run_id,
        control_version=control_version,
    )
    conn.commit()
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ════════════════════════════════════════════════════════════════════════
# Section Setting — résultats catégorisés (10 vues métier)
# ════════════════════════════════════════════════════════════════════════


def _ss_validate_run(ctx: AppContext, run_id: str, scope: Scope | None = None) -> tuple[dict[str, Any], Path]:
    """Valide que le run existe, est exploitable ET appartient à section_setting.

    Retourne (execution_dict, run_directory).
    Lève 404 si le run ou le parquet n'existe pas, 409 si non exploitable,
    422 si le contrôle n'est pas section_setting.
    """
    found, directory = _run_context(ctx, run_id, scope)
    control_id = str(found["control_id"])
    run_status = str(found.get("status", ""))
    if run_status not in ("succeeded",):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"run {run_id} n'est pas exploitable (statut : {run_status})",
        )
    if control_id != "section_setting":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"ce endpoint est réservé au contrôle section_setting (reçu : {control_id})",
        )
    return found, directory


def _ss_build_views(directory: Path, found: dict[str, Any]) -> "list":
    """Construit les vues métier depuis le parquet du run.

    Retourne la liste de ``SectionSettingView`` (import local pour éviter un
    import circulaire au chargement du module).
    """
    from app.main_pipeline_control.step4_action.postprocess.section_setting_excel import (
        build_section_setting_views,
        load_books_detail,
        run_timestamp_of,
    )

    parquet_path = _processed_parquet(directory)
    df = pd.read_parquet(parquet_path)
    run_timestamp = str(found.get("started_at", ""))
    return build_section_setting_views(
        df,
        run_timestamp=run_timestamp,
        books_detail=load_books_detail(directory, run_timestamp_of(parquet_path)),
    )


def _ss_build_diagnostics(directory: Path) -> dict:
    """Construit les diagnostics structurés depuis le parquet du run."""
    from app.main_pipeline_control.step4_action.postprocess.section_setting_excel import (
        build_section_diagnostics,
    )

    parquet_path = _processed_parquet(directory)
    df = pd.read_parquet(parquet_path)
    return build_section_diagnostics(df)


def _ss_json_safe(val: Any) -> Any:
    """Convertit une valeur pandas en valeur JSON-safe.

    Gère les booléens nullable pandas (pd.NA) en les sérialisant en null.
    """
    if val is None:
        return None
    # pd.NA (nullable boolean/integer) → null
    if val is pd.NA:
        return None
    if isinstance(val, float):
        if pd.isna(val):
            return None
        return val
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, str)):
        return val
    # numpy/pandas scalar types
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    return str(val)


def _ss_compute_view_kpi(v: Any, global_kpi: SSKpi | None = None) -> SSKpi:
    """Calcule les indicateurs KPI pour une vue spécifique."""
    df = v.df
    sec_col = "Section" if "Section" in df.columns else ("section_code" if "section_code" in df.columns else None)
    total_sec = int(df[sec_col].dropna().nunique()) if sec_col else v.row_count

    if v.summary is not None:
        # Vue famille : compteurs déjà agrégés depuis ses propres lignes.
        n_ok = v.summary["n_ok"]
        return SSKpi(
            total_sections=v.row_count,
            total_anomalies_service=global_kpi.total_anomalies_service if global_kpi else 0,
            total_anomalies_unit_mgr=global_kpi.total_anomalies_unit_mgr if global_kpi else 0,
            total_anomalies_sec_mgr=global_kpi.total_anomalies_sec_mgr if global_kpi else 0,
            conformity_pct=round((n_ok / v.row_count) * 100, 1) if v.row_count > 0 else 100.0,
            n_ok=n_ok,
            n_ko=v.summary["n_ko"],
            n_pending=v.summary["n_pending"],
        )

    if v.group == "overview":
        if "Statut" in df.columns:
            statut_counts = df["Statut"].value_counts()
            n_ok = int(statut_counts.get("OK", 0))
            n_ko = int(statut_counts.get("KO", 0))
            n_pending = int(statut_counts.get("PENDING", 0))
        else:
            n_ko = global_kpi.n_ko if global_kpi else 0
            n_pending = global_kpi.n_pending if global_kpi else 0
            n_ok = max(0, total_sec - n_ko - n_pending)
        conf_pct = round((n_ok / total_sec) * 100, 1) if total_sec > 0 else 100.0
        return SSKpi(
            total_sections=total_sec,
            total_anomalies_service=global_kpi.total_anomalies_service if global_kpi else 0,
            total_anomalies_unit_mgr=global_kpi.total_anomalies_unit_mgr if global_kpi else 0,
            total_anomalies_sec_mgr=global_kpi.total_anomalies_sec_mgr if global_kpi else 0,
            conformity_pct=conf_pct,
            n_ok=n_ok,
            n_ko=n_ko,
            n_pending=n_pending,
        )

    if v.group == "anomalies":
        # Dans les vues anomalies, toutes les lignes sont des anomalies (KO ou PENDING si différencié)
        # Vérifions si une colonne de statut ou de détail existe
        n_pending = 0
        if "Statut" in df.columns:
            statut_counts = df["Statut"].value_counts()
            n_pending = int(statut_counts.get("PENDING", 0))
            n_ko = int(statut_counts.get("KO", 0))
            if n_ko == 0 and n_pending == 0:
                n_ko = total_sec
        else:
            n_ko = total_sec
        return SSKpi(
            total_sections=total_sec,
            total_anomalies_service=total_sec
            if v.key == "anomalies_service"
            else (global_kpi.total_anomalies_service if global_kpi else 0),
            total_anomalies_unit_mgr=total_sec
            if v.key == "anomalies_unit_mgr"
            else (global_kpi.total_anomalies_unit_mgr if global_kpi else 0),
            total_anomalies_sec_mgr=total_sec
            if v.key == "anomalies_sec_mgr"
            else (global_kpi.total_anomalies_sec_mgr if global_kpi else 0),
            conformity_pct=0.0 if total_sec > 0 else 100.0,
            n_ok=0,
            n_ko=n_ko,
            n_pending=n_pending,
        )

    if v.group == "controls":
        # Chercher colonnes Statut ou Check_*
        n_ok = n_ko = n_pending = 0
        check_cols = [c for c in df.columns if str(c).startswith("Check_") and not str(c).endswith("_Detail")]
        if "Statut" in df.columns:
            statut_counts = df["Statut"].value_counts()
            n_ok = int(statut_counts.get("OK", 0))
            n_ko = int(statut_counts.get("KO", 0))
            n_pending = int(statut_counts.get("PENDING", 0))
        elif check_cols:
            primary_check = "Check_Global" if "Check_Global" in check_cols else check_cols[0]
            series = df[primary_check]
            for val in series:
                val_str = str(val).strip().upper()
                if val is True or val_str in ("TRUE", "OK"):
                    n_ok += 1
                elif val_str in ("PENDING", "ATTENTE"):
                    n_pending += 1
                elif val is False or val_str in ("FALSE", "KO"):
                    n_ko += 1
                elif pd.isna(val) or val_str in ("NONE", "NAN", "<NA>"):
                    n_pending += 1
                else:
                    n_ko += 1
        else:
            n_ok = total_sec
        conf_pct = round((n_ok / total_sec) * 100, 1) if total_sec > 0 else 100.0
        return SSKpi(
            total_sections=total_sec,
            total_anomalies_service=global_kpi.total_anomalies_service if global_kpi else 0,
            total_anomalies_unit_mgr=global_kpi.total_anomalies_unit_mgr if global_kpi else 0,
            total_anomalies_sec_mgr=global_kpi.total_anomalies_sec_mgr if global_kpi else 0,
            conformity_pct=conf_pct,
            n_ok=n_ok,
            n_ko=n_ko,
            n_pending=n_pending,
        )

    # Reporting : tableaux de synthèse agrégés sans statut individuel
    return SSKpi(
        total_sections=v.row_count,
        total_anomalies_service=0,
        total_anomalies_unit_mgr=0,
        total_anomalies_sec_mgr=0,
        conformity_pct=0.0,
        n_ok=0,
        n_ko=0,
        n_pending=0,
    )


@router.get(
    "/{run_id}/section-setting-results",
    response_model=SSResultsMeta,
    status_code=status.HTTP_200_OK,
    responses={
        404: {"description": "Run ou parquet introuvable"},
        409: {"description": "Run non exploitable"},
        422: {"description": "Contrôle non section_setting ou paramètre invalide"},
    },
)
def section_setting_results_meta(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> SSResultsMeta:
    """Navigation, compteurs et KPI pour les résultats catégorisés section_setting.

    Ne renvoie jamais les lignes de données — uniquement les métadonnées des dix
    vues, groupées en quatre onglets de premier niveau.
    """
    found, directory = _ss_validate_run(ctx, run_id, scope)
    views = _ss_build_views(directory, found)

    # Construire les groupes
    groups_map: dict[str, SSGroupMeta] = {}
    groups_sections: dict[str, set[str]] = {}
    group_order = ["families", "overview", "anomalies", "controls", "reporting"]

    for v in views:
        cols = [
            SSColumnMeta(
                name=c,
                sortable=c in v.sortable_columns,
                filterable=c in v.filterable_columns,
                kind=v.column_kinds.get(c),
                source=v.column_sources.get(c),
            )
            for c in (str(col) for col in v.df.columns)
        ]
        # Décompte distinct de sections pour la vue
        sec_col = "Section" if "Section" in v.df.columns else ("section_code" if "section_code" in v.df.columns else None)
        unique_sec_view: int | None = None
        if sec_col is not None:
            non_null_sections = v.df[sec_col].dropna().astype(str)
            unique_sec_view = int(non_null_sections.nunique())
            if v.group not in groups_sections:
                groups_sections[v.group] = set()
            groups_sections[v.group].update(non_null_sections.unique())

        view_meta = SSViewMeta(
            key=v.key,
            label=v.label,
            group=v.group,
            group_label=v.group_label,
            columns=cols,
            pinned_column=v.pinned_column,
            default_sort_column=v.default_sort_column,
            default_sort_direction=v.default_sort_direction,
            row_count=v.row_count,
            unique_sections=unique_sec_view,
        )
        if v.group not in groups_map:
            groups_map[v.group] = SSGroupMeta(
                key=v.group,
                label=v.group_label,
                views=[],
                total_rows=0,
                unique_sections=None,
            )
        groups_map[v.group].views.append(view_meta)
        groups_map[v.group].total_rows += v.row_count

    for g_key, group_meta in groups_map.items():
        if g_key in groups_sections:
            group_meta.unique_sections = len(groups_sections[g_key])

    groups = [groups_map[g] for g in group_order if g in groups_map]

    # KPI
    views_by_key = {v.key: v for v in views}
    ab = views_by_key.get("analysis_base")
    total_sections = ab.row_count if ab else 0
    a_svc = views_by_key.get("anomalies_service")
    a_umg = views_by_key.get("anomalies_unit_mgr")
    a_smg = views_by_key.get("anomalies_sec_mgr")

    total_anom_svc = a_svc.row_count if a_svc else 0
    conformity_pct = round((total_sections - total_anom_svc) / total_sections * 100, 1) if total_sections > 0 else 100.0

    # Tri-state KPI: count OK/KO/PENDING from the Statut column if available
    n_ok = n_ko = n_pending = 0
    if ab and "Statut" in ab.df.columns:
        statut_counts = ab.df["Statut"].value_counts()
        n_ok = int(statut_counts.get("OK", 0))
        n_ko = int(statut_counts.get("KO", 0))
        n_pending = int(statut_counts.get("PENDING", 0))
        # Le taux suit le statut global : il se recoupe avec les lignes OK du détail.
        conformity_pct = round(n_ok / total_sections * 100, 1) if total_sections > 0 else 100.0
    elif ab:
        # Old run: no Statut column, derive from anomaly counts
        n_ko = total_anom_svc
        n_ok = total_sections - n_ko

    kpi = SSKpi(
        total_sections=total_sections,
        total_anomalies_service=total_anom_svc,
        total_anomalies_unit_mgr=a_umg.row_count if a_umg else 0,
        total_anomalies_sec_mgr=a_smg.row_count if a_smg else 0,
        conformity_pct=conformity_pct,
        n_ok=n_ok,
        n_ko=n_ko,
        n_pending=n_pending,
    )

    # Associer le KPI enrichi à chaque vue et chaque groupe
    for v_meta in [vm for g in groups_map.values() for vm in g.views]:
        v_obj = views_by_key.get(v_meta.key)
        if v_obj is not None:
            v_meta.kpi = _ss_compute_view_kpi(v_obj, global_kpi=kpi)

    # Calculer le KPI de chaque groupe
    for g_key, group_meta in groups_map.items():
        if g_key == "overview":
            group_meta.kpi = kpi
        elif g_key == "anomalies":
            g_sec = group_meta.unique_sections if group_meta.unique_sections is not None else group_meta.total_rows
            group_meta.kpi = SSKpi(
                total_sections=g_sec,
                total_anomalies_service=kpi.total_anomalies_service,
                total_anomalies_unit_mgr=kpi.total_anomalies_unit_mgr,
                total_anomalies_sec_mgr=kpi.total_anomalies_sec_mgr,
                conformity_pct=0.0 if g_sec > 0 else 100.0,
                n_ok=0,
                n_ko=g_sec,
                n_pending=0,
            )
        elif g_key == "controls":
            # Le groupe de contrôles porte sur l'ensemble des sections analysées
            group_meta.kpi = kpi
        elif g_key == "reporting":
            group_meta.kpi = SSKpi(
                total_sections=group_meta.total_rows,
                total_anomalies_service=0,
                total_anomalies_unit_mgr=0,
                total_anomalies_sec_mgr=0,
                conformity_pct=0.0,
                n_ok=0,
                n_ko=0,
                n_pending=0,
            )

    families = [
        SSFamilyMeta(
            key=v.key.removeprefix("family_"),
            label=v.label,
            view_key=v.key,
            total=v.row_count,
            n_ok=v.summary["n_ok"],
            n_ko=v.summary["n_ko"],
            n_pending=v.summary["n_pending"],
            reasons=[SSReasonCount(label=label, count=count) for label, count in v.summary["reasons"]],
            rule_counts=[SSRuleCount(rule_id=rule_id, label=label, n_ko=n_ko) for rule_id, label, n_ko in v.summary.get("rules", [])],
        )
        for v in views
        if v.summary is not None
    ]

    return SSResultsMeta(
        groups=groups,
        kpi=kpi,
        default_view=families[0].view_key if families else "anomalies_service",
        families=families,
    )


def _ss_filtered_view(
    views: "list",
    view_key: str,
    *,
    search: str | None,
    sort: str | None,
    direction: str | None,
    filters: str | None,
    ko_rules: str | None = None,
    keys: str | None = None,
    exact: bool = False,
) -> "tuple[Any, pd.DataFrame]":
    """La vue demandée et ses lignes filtrées et triées : même résultat pour la page et l'export."""

    def matches(column: "pd.Series", needle: str) -> "pd.Series":
        # « CMFR » en mode exact ne doit pas ramener « PnL-BS-PA CMFR » (NXHMD75-2923).
        cells = column.astype(str).str.strip().str.lower()
        return cells == needle if exact else cells.str.contains(needle, na=False, regex=False)

    # Trouver la vue demandée
    view = None
    for v in views:
        if v.key == view_key:
            view = v
            break

    if view is None:
        valid_keys = [v.key for v in views]
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"vue {view_key!r} inconnue ; vues disponibles : {valid_keys}",
        )

    df = view.df.copy()

    # ── Filtres par colonne ─────────────────────────────────────────────
    if filters and filters.strip():
        import json as _json

        try:
            col_filters: dict[str, str] = _json.loads(filters)
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="paramètre 'filters' : JSON invalide",
            )
        if not isinstance(col_filters, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="paramètre 'filters' : objet attendu",
            )
        for col_name, col_value in col_filters.items():
            if col_name not in df.columns:
                continue  # ignore silently — column may have been renamed
            if not isinstance(col_value, str) or not col_value.strip():
                continue
            needle = col_value.strip().lower()
            df = df[matches(df[col_name], needle)]

    # ── Règles en échec : au moins une des règles demandées est KO ──────
    if ko_rules and view.summary is not None:
        wanted = {r.strip() for r in ko_rules.split(",")}
        rule_cols = [label for rule_id, label, _ in view.summary.get("rules", []) if rule_id in wanted and label in df.columns]
        if rule_cols:
            df = df[(df[rule_cols] == "KO").any(axis=1)]

    # ── Sélection explicite (clés de la colonne épinglée) ────────────────
    if keys and view.pinned_column in df.columns:
        df = df[df[view.pinned_column].astype(str).isin({k for k in keys.split(",") if k})]

    # ── Recherche globale (insensible à la casse) ───────────────────────
    if search and search.strip():
        needle = search.strip().lower()
        mask = pd.Series(False, index=df.index)
        for col in df.columns:
            mask = mask | matches(df[col], needle)
        df = df[mask]

    # ── Tri ─────────────────────────────────────────────────────────────
    sort_col = sort or view.default_sort_column
    sort_dir = direction or view.default_sort_direction
    if sort_col and sort_col in df.columns:
        if sort_col not in view.sortable_columns:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"colonne de tri {sort_col!r} non autorisée",
            )
        ascending = sort_dir == "asc"
        df = df.sort_values(by=sort_col, ascending=ascending, na_position="last")

    # ── Départage stable (index original) ───────────────────────────────
    # Assure un ordre déterministe même si la colonne de tri a des doublons.
    return view, df.reset_index(drop=True)


@router.get(
    "/{run_id}/section-setting-results/{view_key}",
    response_model=SSDataPage,
    status_code=status.HTTP_200_OK,
    responses={
        404: {"description": "Run, parquet ou vue introuvable"},
        409: {"description": "Run non exploitable"},
        422: {"description": "Contrôle non section_setting ou paramètre invalide"},
    },
)
def section_setting_results_data(
    run_id: str,
    view_key: str,
    ctx: Context,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    search: Annotated[str | None, Query(max_length=200)] = None,
    sort: str | None = None,
    direction: Annotated[str | None, Query(pattern="^(asc|desc)$")] = None,
    filters: Annotated[str | None, Query(max_length=2000)] = None,
    ko_rules: Annotated[str | None, Query(max_length=300)] = None,
    exact: bool = False,
    scope: Scope = Depends(get_scope),
) -> SSDataPage:
    """Page de données pour une vue section_setting.

    Applique filtres par colonne, recherche globale, tri et pagination.
    Les filtres par colonne sont passés via le paramètre ``filters`` sous
    forme de chaîne JSON : ``{"Section":"SEC","Service":"CMF"}``.
    Chaque filtre effectue un *contains* insensible à la casse ; avec ``exact``,
    les filtres et la recherche ne gardent que les cellules égales au terme.
    ``ko_rules`` (identifiants de règle séparés par des virgules, vues famille)
    ne garde que les sections où au moins une de ces règles est KO.
    """
    found, directory = _ss_validate_run(ctx, run_id, scope)
    views = _ss_build_views(directory, found)
    view, df = _ss_filtered_view(
        views, view_key, search=search, sort=sort, direction=direction, filters=filters, ko_rules=ko_rules, exact=exact
    )

    # ── Pagination ──────────────────────────────────────────────────────
    total = len(df)
    page_df = df.iloc[offset : offset + limit]

    # ── Sérialisation JSON-safe ─────────────────────────────────────────
    rows: list[dict[str, Any]] = []
    columns = [str(c) for c in page_df.columns]
    for _, row in page_df.iterrows():
        rows.append({col: _ss_json_safe(row[col]) for col in columns})

    # ── Diagnostics structurés pour les sections de la page ─────────────
    diagnostics: dict[str, SSRowDiagnostic] = {}
    # Only compute diagnostics for views that have a Section column
    # (not for reporting views which have Service = Total etc.)
    section_col = view.pinned_column  # Usually "Section"
    if section_col == "Section" and view.group != "reporting":
        try:
            all_diags = _ss_build_diagnostics(directory)
            for row_data in rows:
                sec_code = str(row_data.get(section_col, ""))
                if sec_code and sec_code in all_diags:
                    diag = all_diags[sec_code]
                    diagnostics[sec_code] = SSRowDiagnostic(
                        section_code=diag.section_code,
                        section_status=diag.section_status,
                        rules=[
                            SSRuleDiag(
                                rule_id=r.rule_id,
                                label=r.label,
                                status=r.status,
                                detail=r.detail,
                                actual=r.actual,
                                expected=r.expected,
                                applied_rule=r.applied_rule,
                                is_default=r.is_default,
                                default_level=r.default_level,
                            )
                            for r in diag.rules
                        ],
                        n_ko=diag.n_ko,
                        n_pending=diag.n_pending,
                        n_ok=diag.n_ok,
                    )
        except Exception:  # noqa: BLE001
            # Degrade silently if diagnostic build fails (e.g., old run)
            pass

    return SSDataPage(
        view_key=view_key,
        columns=columns,
        pinned_column=view.pinned_column,
        total=total,
        limit=limit,
        offset=offset,
        rows=rows,
        diagnostics=diagnostics,
    )


@router.get(
    "/{run_id}/section-setting-results/{view_key}/export",
    responses={
        404: {"description": "Run, parquet ou vue introuvable"},
        409: {"description": "Run non exploitable"},
        422: {"description": "Contrôle non section_setting ou paramètre invalide"},
    },
)
def section_setting_results_export(
    run_id: str,
    view_key: str,
    ctx: Context,
    search: Annotated[str | None, Query(max_length=200)] = None,
    sort: str | None = None,
    direction: Annotated[str | None, Query(pattern="^(asc|desc)$")] = None,
    filters: Annotated[str | None, Query(max_length=2000)] = None,
    ko_rules: Annotated[str | None, Query(max_length=300)] = None,
    keys: Annotated[str | None, Query(max_length=6000)] = None,
    exact: bool = False,
    scope: Scope = Depends(get_scope),
) -> StreamingResponse:
    """Export CSV des lignes d'une vue : mêmes filtres que la page, sans pagination.

    ``keys`` (codes section séparés par des virgules) restreint l'export à une sélection.
    """
    found, directory = _ss_validate_run(ctx, run_id, scope)
    _, df = _ss_filtered_view(
        _ss_build_views(directory, found),
        view_key,
        search=search,
        sort=sort,
        direction=direction,
        filters=filters,
        ko_rules=ko_rules,
        keys=keys,
        exact=exact,
    )
    # Séparateur « ; » et BOM : le fichier s'ouvre tel quel dans Excel en locale française.
    content = df.to_csv(index=False, sep=";").encode("utf-8-sig")
    return StreamingResponse(
        io.BytesIO(content),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{view_key}_{run_id}.csv"'},
    )


@router.get(
    "/{run_id}/section-setting-reporting",
    status_code=status.HTTP_200_OK,
    responses={
        404: {"description": "Run ou parquet introuvable"},
        409: {"description": "Run non exploitable"},
        422: {"description": "Contrôle non section_setting"},
    },
)
def section_setting_reporting(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> dict:
    """Données de reporting pour les graphiques Tendances & Analyses.

    Retourne les vues reporting_service et reporting_carto_ccc complètes
    (sans pagination) pour alimenter les graphiques Angular.

    Construit toutes les vues via _ss_build_views (coût acceptable pour un
    appel unique au chargement de page — pas de polling).
    """
    # TODO: si perf insuffisante, créer build_reporting_views_only()
    found, directory = _ss_validate_run(ctx, run_id, scope)
    views = _ss_build_views(directory, found)
    views_by_key = {v.key: v for v in views}

    def _df_to_records(view_key: str) -> list[dict]:
        v = views_by_key.get(view_key)
        if v is None or v.df.empty:
            return []
        cols = [str(c) for c in v.df.columns]
        return [{col: _ss_json_safe(row[col]) for col in cols} for _, row in v.df.iterrows()]

    run_date = str(found.get("started_at", ""))[:10]
    return {
        "run_id": run_id,
        "run_date": run_date,
        "reporting_service": _df_to_records("reporting_service"),
        "reporting_carto_ccc": _df_to_records("reporting_carto_ccc"),
    }


@router.get("/{run_id}/artifacts", response_model=list[ArtifactEntry], status_code=status.HTTP_200_OK)
def list_artifacts(run_id: str, ctx: Context, phase: Phase = None, scope: Scope = Depends(get_scope)) -> list[ArtifactEntry]:
    """Les fichiers produits par l'exécution, tels qu'ils sont sur disque.

    Lus depuis `untracked/runs/` et non depuis MLflow : le magasin d'artefacts peut
    être distant, et une liste de fichiers ne vaut pas un aller-retour réseau. Le
    lien vers le run MLflow est rendu séparément par `GET /executions/{run_id}`.
    """
    directory = _run_directory(ctx, run_id, scope, phase)
    if not directory.is_dir():
        return []
    return [
        ArtifactEntry(
            name=path.name,
            path=str(path.relative_to(directory)),
            size=path.stat().st_size,
            is_dir=path.is_dir(),
        )
        for path in sorted(directory.iterdir())
    ]


@router.get("/{run_id}/artifacts/{name}", status_code=status.HTTP_200_OK)
def download_artifact(
    run_id: str,
    name: str,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    phase: Phase = None,
    scope: Scope = Depends(get_scope),
) -> FileResponse:
    """Téléchargement d'un artefact. Le nom est confiné, jamais concaténé tel quel."""
    directory = _run_directory(ctx, run_id, scope, phase)
    try:
        target = confine(directory, name)
    except PathOutsideScopeError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    if not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{name} absent")
    found = repository.get_execution(ctx.db_path, run_id)
    if found:
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=str(found["control_id"]),
            action_type="artifact_downloaded",
            description="Artefact fourni",
            result="succeeded",
            user=user,
            operation_id=occurrence_id(run_id, "artifact", target.name),
            run_id=run_id,
            control_version=str(found["control_version"]),
            metadata={"filename": target.name},
        )
        conn.commit()
    return FileResponse(target, filename=target.name)


class _RunSource(NamedTuple):
    name: str
    path: Path
    filename: str
    sha256: str | None
    size_bytes: int | None
    root: Path


def _run_sources(ctx: AppContext, found: dict[str, Any]) -> dict[str, _RunSource]:
    """Les fichiers sources d'une exécution, tels qu'elle les a lus.

    Un run de catégorisation a copié ses entrées à son lancement (capture) : c'est cette copie qui est servie, sous
    le nom du fichier d'origine. Pour les autres, c'est le fichier du dépôt des entrées, avec l'empreinte lue par
    le run : il peut avoir été remplacé depuis, `_source_available` le vérifie.
    """
    sources: dict[str, _RunSource] = {}
    manifest = (found.get("transform_metrics") or {}).get("execution_manifest")
    # Run fusionné : la synthèse est un produit du run, pas un fichier fourni ; ses sources propres (Q-1) sont servies
    # depuis leur copie figée au lancement, celles de l'enrichissement depuis le dépôt, avec l'empreinte qu'il a lue.
    fusion = fused_run.state(found)
    if isinstance(manifest, dict) and isinstance(manifest.get("inputs"), dict) and isinstance(manifest.get("capture_root"), str):
        capture_root = Path(manifest["capture_root"])
        for name, entry in manifest["inputs"].items():
            if fusion is not None and name == fused_run.SYNTHESIS_SOURCE:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("archived_path"), str):
                path = Path(entry["archived_path"])
                filename = str(entry.get("original_reference") or path.name)
                sources[str(name)] = _RunSource(
                    str(name), path, Path(filename).name, entry.get("sha256"), entry.get("size_bytes"), capture_root
                )
    shas = found.get("sources_sha") or {}
    if fusion is not None:
        run_root = confine(ctx.untracked_dir, "runs", validate_identifier(str(found["control_id"]), field="control_id"), str(found["run_id"]))
        for name, entry in (fusion.get("frozen_sources") or {}).items():
            if str(name) not in sources and isinstance(entry, dict) and isinstance(entry.get("path"), str):
                path = Path(entry["path"])
                filename = Path(str(entry.get("original_reference") or path.name)).name
                sources[str(name)] = _RunSource(str(name), path, filename, entry.get("sha256"), None, run_root)
        shas = {**shas, **fused_run.source_shas(found)}
    for name, raw in (found.get("sources") or {}).items():
        if str(name) not in sources and isinstance(raw, str):
            path = Path(raw)
            sources[str(name)] = _RunSource(str(name), path, path.name, shas.get(name), None, ctx.inputs_root)
    return sources


def _source_available(source: _RunSource) -> bool:
    """Le fichier existe, sous son dossier, et a encore l'empreinte (et la taille) que le run a lue."""
    try:
        if source.path.is_symlink():
            return False
        resolved = source.path.resolve(strict=True)
        resolved.relative_to(source.root.resolve())
        if not resolved.is_file():
            return False
        if source.size_bytes is not None and resolved.stat().st_size != source.size_bytes:
            return False
        # Empreinte gardée en cache par fichier (taille, date) : un même fichier n'est relu qu'une fois.
        return source.sha256 is None or control_trace.file_matches_digest(resolved, source.sha256)
    except (OSError, ValueError):
        return False


@router.get("/{run_id}/sources", response_model=list[RunSourceEntry], status_code=status.HTTP_200_OK)
def list_run_sources(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> list[RunSourceEntry]:
    """Les sources de l'exécution, avec leur fichier d'origine, leur taille et leur empreinte SHA-256 : deux runs qui
    ont la même empreinte pour une source ont lu le même fichier. Route synchrone : hors de la boucle d'événements."""
    found = _execution(ctx, run_id, scope)
    entries = []
    for source in _run_sources(ctx, found).values():
        available = _source_available(source)
        size = source.size_bytes
        if size is None and available:
            size = source.path.resolve().stat().st_size
        entries.append(
            RunSourceEntry(name=source.name, filename=source.filename, size_bytes=size, sha256=source.sha256, available=available)
        )
    return entries


@router.get("/{run_id}/sources/{name}", status_code=status.HTTP_200_OK)
def download_run_source(
    run_id: str, name: str, ctx: Context, user: Annotated[dict, Depends(get_current_user)], scope: Scope = Depends(get_scope)
) -> FileResponse:
    """Le fichier source `name` tel que l'exécution l'a lu, sous son nom d'origine.

    404 si l'exécution n'a pas cette source ; 410 si le fichier a été supprimé ou remplacé depuis (empreinte
    différente) : il n'est jamais servi à la place de celui que le run a lu.
    """
    found = _execution(ctx, run_id, scope)
    source = _run_sources(ctx, found).get(name)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"source {name} inconnue pour ce run")
    if not _source_available(source):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Le fichier source de cette exécution n'est plus disponible : il a été supprimé ou remplacé depuis.",
        )
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=str(found["control_id"]),
        action_type="source_downloaded",
        description="Fichier source fourni",
        result="succeeded",
        user=user,
        operation_id=occurrence_id(run_id, "source", name),
        run_id=run_id,
        control_version=str(found["control_version"]),
        metadata={"source": name, "filename": source.filename},
    )
    conn.commit()
    return FileResponse(source.path.resolve(), filename=source.filename)


# Deux clics simultanés n'écrivent pas deux classeurs : la vérification « absent » et l'écriture vont ensemble.
_PERIMETERS_LOCK = threading.Lock()


@router.post("/{run_id}/perimeters", response_model=PerimetersRegenerated, status_code=status.HTTP_200_OK)
def regenerate_perimeters(
    run_id: str, ctx: Context, user: Annotated[dict, Depends(get_current_user)], scope: Scope = Depends(get_scope)
) -> PerimetersRegenerated:
    """Réécrit le classeur des périmètres d'un run de catégorisation réussi, depuis son parquet jugé.

    Ni les règles ni l'IA ne sont relancées : le classeur est reconstruit avec les lignes du run et le paramètre
    `location_apac_entities` de sa version de contrôle, sous le nom que le run lui aurait donné. 409 si le run n'est
    pas une catégorisation réussie ou si son classeur existe déjà ; 500 avec la cause si l'écriture échoue encore
    (l'échec reste enregistré). Route synchrone : FastAPI l'exécute hors de la boucle d'événements.
    """
    found, directory = _run_context(ctx, run_id, scope)
    if found["control_id"] != CATEGORIZATION_CONTROL_ID or found["status"] != repository.STATUS_SUCCEEDED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="seul un run de catégorisation réussi a un classeur des périmètres"
        )
    processed = _processed_parquet(directory)
    try:
        control = control_store.read_control(ctx.controls_root, f"{found['control_id']}@{found['control_version']}")
    except control_store.ControlNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
    apac_entities = [str(entity) for entity in control.params.data_transformation.params.get("location_apac_entities") or []]
    with _PERIMETERS_LOCK:
        if any(directory.glob(f"*_{PERIMETERS_STEP}_*.xlsx")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="le classeur des périmètres de ce run existe déjà")
        try:
            outputs = write_perimeter_outputs(
                pd.read_parquet(processed),
                apac_entities=apac_entities,
                run_dir=directory,
                control_id=str(found["control_id"]),
                timestamp=processed.stem.rsplit(f"_{PROCESSED_STEP}_", 1)[-1],
            )
        except PERIMETER_WRITE_ERRORS as error:
            failure = perimeters_failure(error)
            logger.error("classeur des périmètres du run %s non régénéré : %s", run_id, failure["error"], exc_info=True)
            repository.set_perimeters_workbook(ctx.db_path, run_id, workbook=failure)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=failure["error"]) from error
    name = Path(outputs["perimeters_path"]).name
    repository.set_perimeters_workbook(
        ctx.db_path,
        run_id,
        workbook={"status": "regenerated", "error": None, "file": name, "regenerated_at": now_iso(), "regenerated_by": user.get("sub")},
        excel_available=True,
    )
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=str(found["control_id"]),
        action_type="perimeters_regenerated",
        description="Classeur des périmètres régénéré",
        result="succeeded",
        user=user,
        operation_id=occurrence_id(run_id, "perimeters", name),
        run_id=run_id,
        control_version=str(found["control_version"]),
        metadata={"filename": name},
    )
    conn.commit()
    return PerimetersRegenerated(file=name)


@contextmanager
def _audit_errors():
    """Translate only audit boundary failures, never their source values or paths."""
    try:
        yield
    except AuditQueryError as error:
        code = error.code
        http_status = {
            "audit_query_invalid": 422,
            "audit_query_timeout": 504,
            "audit_query_budget_exceeded": 413,
            "audit_query_failed": 503,
        }.get(code, 409)
        raise HTTPException(
            status_code=http_status, detail={"code": code, "message": "Consultation d'audit indisponible ou invalide."}
        ) from error
    except HTTPException as error:
        if error.status_code != 404:
            raise
        raise HTTPException(
            status_code=404, detail={"code": "audit_run_unavailable", "message": "Exécution introuvable ou hors périmètre."}
        ) from error
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise HTTPException(
            status_code=409,
            detail={"code": "audit_query_integrity", "message": "Preuve d'audit indisponible ou invalide."},
        ) from error


def _audit_parameters(request: Request, allowed: set[str]) -> dict[str, Any]:
    """Reject unknown/repeated parameters and sanitize pagination before any I/O."""
    pairs = list(request.query_params.multi_items())
    if any(key not in allowed for key, _ in pairs) or len({key for key, _ in pairs}) != len(pairs):
        raise AuditQueryInputError("unknown or repeated audit parameter")
    values: dict[str, Any] = dict(pairs)
    if any(len(value) > 200 for value in values.values()):
        raise AuditQueryInputError("audit parameter too long")
    for key in ("limit", "offset", "links_offset", "ordinal", "physical_line"):
        if key in values:
            raw = values[key]
            if not raw.isascii() or not raw.isdigit():
                raise AuditQueryInputError("invalid pagination or coordinate")
            values[key] = int(raw)
            minimum = 1 if key in {"limit", "ordinal", "physical_line"} else 0
            if values[key] < minimum or (key == "limit" and values[key] > 500):
                raise AuditQueryInputError("invalid pagination or coordinate")
    if "descending" in values:
        if values["descending"] not in {"true", "false"}:
            raise AuditQueryInputError("invalid sort direction")
        values["descending"] = values["descending"] == "true"
    return values


def _audit_run(ctx: AppContext, run_id: str, scope: Scope) -> tuple[dict[str, Any], Path, dict[str, Any] | None]:
    validate_identifier(run_id, field="run_id")
    found, root = _run_context(ctx, run_id, scope)
    metrics = found.get("transform_metrics") or {}
    if "audit_publication" not in metrics:
        return found, root, None
    reference = metrics["audit_publication"]
    if not isinstance(reference, dict) or reference.get("execution_id") != run_id:
        raise AuditQueryIntegrityError("publication execution mismatch")
    if reference.get("audit_statut") == "incomplet":
        raise AuditIncompleteError("standard consultation requires complete audit")
    return found, root, reference


def _audit_capture(ctx: AppContext, found: dict[str, Any]) -> dict[str, Any]:
    capture = (found.get("transform_metrics") or {}).get("execution_manifest")
    if not isinstance(capture, dict) or any(capture.get(key) != found.get(key) for key in ("run_id", "control_id", "control_version")):
        raise AuditQueryIntegrityError("capture execution mismatch")
    confine(ctx.untracked_dir, capture["capture_root"])
    verify_execution_capture(capture)
    return capture


_AUDIT_PAGE_PARAMETERS = {"limit", "offset"}


@router.get("/{run_id}/audit/bilan-execution", summary="Bilan automatique de l'exécution")
def audit_bilan_execution(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Compteurs des occurrences et preuves finales. Aucun paramètre de requête.

    Toutes les consultations /audit/* sont synchrones dans le worker FastAPI,
    sans droit implicite aux valeurs sources (même admin). Un ancien run renvoie
    trace_available=false ; une publication diagnostique renvoie audit_incomplete (409).
    """
    with _audit_errors():
        _audit_parameters(request, set())
        _, root, reference = _audit_run(ctx, run_id, scope)
        return audit_queries.bilan_execution(root, reference, include_sensitive=False)


@router.get("/{run_id}/audit/trouver-ligne", summary="Recherche paginée des occurrences")
def audit_trouver_ligne(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Un seul mode : business_key_hash ; source/sheet/ordinal/physical_line ; source/column/value.

    limit (1..500, budget publié prioritaire), offset (>=0), sort_by et descending
    (true/false) sont facultatifs. Colonnes déclarées dans la capture vérifiée,
    valeurs liées littéralement ; les candidats multiples ne sont pas départagés.
    """
    with _audit_errors():
        search_fields = {"business_key_hash", "source", "sheet", "ordinal", "physical_line", "column", "value"}
        params = _audit_parameters(request, search_fields | _AUDIT_PAGE_PARAMETERS | {"sort_by", "descending"})
        search = LineSearch(**{key: params.pop(key) for key in search_fields if key in params})
        found, root, reference = _audit_run(ctx, run_id, scope)
        if reference is None:
            return {"trace_available": False}
        capture = _audit_capture(ctx, found)
        return audit_queries.trouver_ligne(root, reference, search, capture=capture, include_sensitive=False, **params)


@router.get("/{run_id}/audit/parcours-ligne/{row_uid}", summary="Parcours et preuves d'une occurrence")
def audit_parcours_ligne(run_id: str, row_uid: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Évaluations ordonnées, preuves finales et lignage ; limit, offset, links_offset (>=0)."""
    with _audit_errors():
        params = _audit_parameters(request, _AUDIT_PAGE_PARAMETERS | {"links_offset"})
        validate_identifier(row_uid, field="row_uid")
        _, root, reference = _audit_run(ctx, run_id, scope)
        return audit_queries.parcours_ligne(root, reference, row_uid, include_sensitive=False, **params)


@router.get("/{run_id}/rows/{identity_key}/audit-detail", summary="Dossier d'anomalie d'une occurrence jugée")
def row_audit_detail_route(
    run_id: str,
    identity_key: str,
    ctx: Context,
    rule_name: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    evaluations_offset: Annotated[int, Query(ge=0)] = 0,
    links_offset: Annotated[int, Query(ge=0)] = 0,
    scope: Scope = Depends(get_scope),
) -> dict[str, Any]:
    """Valeurs, trace de contrôle et dossier de catégorisation liés ; 404 occurrence absente, 409 ambiguë."""
    with _audit_errors():
        found, root = _run_context(ctx, run_id, scope)
        processed = Path(found["processed_path"]) if found.get("processed_path") else _processed_parquet(root)
        try:
            return row_audit_detail.build_row_audit_detail(
                root,
                found,
                processed,
                identity_key,
                rule_name,
                limit=limit,
                evaluations_offset=evaluations_offset,
                links_offset=links_offset,
            )
        except row_audit_detail.OccurrenceAmbiguousError as error:
            raise HTTPException(
                status_code=409, detail={"code": "occurrence_ambiguous", "message": "Occurrence ambiguë pour cette règle."}
            ) from error
        except row_audit_detail.OccurrenceNotFoundError:
            pass
    # Raised outside _audit_errors, which would relabel any 404 as an unavailable run.
    raise HTTPException(status_code=404, detail={"code": "occurrence_not_found", "message": "Occurrence introuvable pour cette règle."})


@router.get("/{run_id}/audit/lignes-par-regle/{regle_id}", summary="Attributions effectives d'une règle")
def audit_lignes_par_regle(run_id: str, regle_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Producteurs/bénéficiaires ; dimension (macro/sous_macro), limit, offset. Pas les simples propositions."""
    with _audit_errors():
        params = _audit_parameters(request, _AUDIT_PAGE_PARAMETERS | {"dimension"})
        validate_identifier(regle_id, field="regle_id")
        _, root, reference = _audit_run(ctx, run_id, scope)
        return audit_queries.lignes_par_regle(root, reference, regle_id, include_sensitive=False, **params)


@router.get("/{run_id}/audit/decisions-ia", summary="Décisions IA et preuves finales")
def audit_decisions_ia(run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Filtres dimension, decision (acceptee/rejetee/erreur), issue_technique (succes/erreur/invalide), limit, offset."""
    with _audit_errors():
        params = _audit_parameters(request, _AUDIT_PAGE_PARAMETERS | {"dimension", "decision", "issue_technique"})
        _, root, reference = _audit_run(ctx, run_id, scope)
        return audit_queries.decisions_ia(root, reference, include_sensitive=False, **params)


@router.get("/{run_id}/audit/comparer-executions/{other_run_id}", summary="Comparaison de deux audits autorisés")
def audit_comparer_executions(
    run_id: str, other_run_id: str, request: Request, ctx: Context, scope: Scope = Depends(get_scope)
) -> dict[str, Any]:
    """Même contrôle et clés compatibles, sans rapprochement ordinal ; limit, offset.

    Les deux scopes sont vérifiés avant les captures et les fichiers publiés.
    """
    with _audit_errors():
        params = _audit_parameters(request, _AUDIT_PAGE_PARAMETERS)
        found, root, reference = _audit_run(ctx, run_id, scope)
        other, other_root, other_reference = _audit_run(ctx, other_run_id, scope)
        if reference is None or other_reference is None:
            return {"trace_available": False}
        if found["control_id"] != other["control_id"]:
            raise audit_queries.AuditComparisonError("same control required")
        capture = _audit_capture(ctx, found)
        other_capture = _audit_capture(ctx, other)
        return audit_queries.comparer_executions(
            root,
            reference,
            other_root,
            other_reference,
            capture=capture,
            other_capture=other_capture,
            include_sensitive=False,
            **params,
        )


def _extract_fdi_stats(transform_metrics: dict[str, Any] | None) -> dict[str, Any]:
    """Reconstruit fdi_stats depuis transform_metrics (persisté en SQLite).

    Pour les contrôles manual_entries_categorization, transform_metrics contient
    les clés total_rows, fdi_rows, not_fdi_rows, filtered — produites par le
    nœud de transformation. Pour les autres contrôles, retourne un dict vide.
    """
    if not transform_metrics or "filtered" not in transform_metrics:
        return {}
    return {
        "total_rows": transform_metrics.get("total_rows", 0),
        "fdi_rows": transform_metrics.get("fdi_rows", 0),
        "not_fdi_rows": transform_metrics.get("not_fdi_rows", 0),
        "blank_rows": transform_metrics.get("blank_rows", 0),
        "filtered": transform_metrics.get("filtered", False),
    }


@router.get(
    "/{run_id}/audit",
    response_model=ExecutionAudit,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Run introuvable"}},
)
def get_audit(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> dict[str, Any]:
    """Synthèse d'audit d'une exécution : sources, transformation, règles, résultats.

    Ne lit JAMAIS les fichiers parquet — uniquement la base SQLite. Performant même
    pour des historiques longs ou des requêtes de monitoring fréquentes.

    `parquet_stages` indique si les fichiers intermédiaires sont encore présents sur
    disque (ils peuvent avoir été purgés) : le front peut ainsi afficher un message
    explicatif plutôt qu'une erreur 404 sur /audit/data.
    """
    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)
    assert found is not None

    control_id = validate_identifier(str(found["control_id"]), field="control_id")
    run_dir = confine(ctx.untracked_dir, "runs", control_id, run_id)

    ingested_paths: dict[str, str] = found.get("ingested_paths") or {}
    transformed_path_str: str | None = found.get("transformed_path")
    processed_path_str: str | None = found.get("processed_path")

    # Fallback pour les runs antérieurs à la migration : recherche par glob
    if not processed_path_str and run_dir.is_dir():
        fallback = sorted(run_dir.glob(f"*_{PROCESSED_STEP}_*.parquet"))
        if fallback:
            processed_path_str = str(fallback[-1])

    parquet_stages = {
        "ingested": any(Path(p).exists() for p in ingested_paths.values()) if ingested_paths else False,
        "transformed": bool(transformed_path_str and Path(transformed_path_str).exists()),
        "processed": bool(processed_path_str and Path(processed_path_str).exists()),
    }

    sources_sha: dict[str, str] = found.get("sources_sha") or {}
    sources_detail = {
        name: {
            "sha256": sources_sha.get(name),
            "available": bool(ingested_paths.get(name) and Path(ingested_paths[name]).exists()),
        }
        for name in (found.get("sources") or {}).keys()
    }

    transform_metrics = _public_execution(found).get("transform_metrics")
    manifest = (found.get("transform_metrics") or {}).get("execution_manifest")
    fdi_stats_raw = _extract_fdi_stats(transform_metrics)
    campaign_raw = (transform_metrics or {}).get("campaign_summary")
    campaign_summary = None
    status_counts = found.get("status_counts") or {}
    if isinstance(campaign_raw, dict) and campaign_raw.get("schema_version") == 2:
        campaign_summary = CampaignSummary(**campaign_raw)
        ko_actual = sum(block["count"] for block in campaign_summary.blockers.model_dump().values() if block["judged_status"] == "ko")
        ko_expected = status_counts.get("ko", 0)
        campaign_summary.checks.append(
            CampaignCheck(id="ko_status_counts", ok=ko_actual == ko_expected, expected=ko_expected, actual=ko_actual)
        )
    return {
        "run_id": run_id,
        "control_id": found["control_id"],
        "control_version": found["control_version"],
        "started_at": found.get("started_at"),
        "ended_at": found.get("ended_at"),
        "status": found.get("status"),
        "sources": {name: SourceAuditDetail(**detail) for name, detail in sources_detail.items()},
        "transform_metrics": transform_metrics,
        "fdi_stats": FdiStats(**fdi_stats_raw) if fdi_stats_raw else None,
        "campaign_summary": campaign_summary,
        "node_durations": found.get("node_durations"),
        "rules_snapshot": found.get("rules_snapshot") or [],
        "status_counts": status_counts,
        "parquet_stages": ParquetStages(**parquet_stages),
        "n_rows": found.get("n_rows"),
        "duration_s": found.get("duration_s"),
        "execution_manifest": _public_execution_manifest(manifest),
        "replay_available": _replay_available(manifest, ctx),
    }


@router.get(
    "/{run_id}/audit/data",
    response_model=AuditDataResponse,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Run ou parquet introuvable"}, 403: {"description": "Chemin hors périmètre"}},
)
def get_audit_data(
    run_id: str,
    ctx: Context,
    stage: Annotated[str, Query(pattern="^(raw|transformed|processed)$")],
    source: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    scope: Scope = Depends(get_scope),
) -> dict[str, Any]:
    """Aperçu paginé des données à une étape du pipeline.

    - stage=raw         → données brutes d'une source (paramètre `source` obligatoire)
    - stage=transformed → données après jointure/agrégation/filtre (nœud 2)
    - stage=processed   → données jugées avec _control_status, _control_rule (nœud 3)

    Toutes les colonnes techniques (_source_name, _source_row, _control_status, etc.)
    sont incluses : elles portent la traçabilité ligne à ligne.

    Le confinement est double : le chemin indexé en base est vérifié contre
    `untracked_dir` pour prévenir toute injection de chemin corrompu.
    """
    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root)
    assert found is not None

    control_id = validate_identifier(str(found["control_id"]), field="control_id")
    run_dir = confine(ctx.untracked_dir, "runs", control_id, run_id)

    if stage == "raw":
        if not source:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="le paramètre 'source' est obligatoire pour stage=raw",
            )
        ingested_paths: dict[str, str] = found.get("ingested_paths") or {}
        parquet_path_str = ingested_paths.get(source)
        if not parquet_path_str:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"source {source!r} inconnue pour ce run ou parquet non indexé",
            )
        parquet_path = Path(parquet_path_str)

    elif stage == "transformed":
        tp = found.get("transformed_path")
        if not tp:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="transformed_path absent — le nœud data_transformation n'a pas abouti",
            )
        parquet_path = Path(tp)

    else:  # processed
        pp = found.get("processed_path")
        if not pp:
            # Fallback : compatibilité avec les runs antérieurs à la migration
            matches = sorted(run_dir.glob(f"*_{PROCESSED_STEP}_*.parquet"))
            if not matches:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="aucun parquet jugé pour ce run : process_control n'a pas abouti",
                )
            parquet_path = matches[-1]
        else:
            parquet_path = Path(pp)

    # Confinement de sécurité : le chemin stocké en base doit rester sous untracked/
    try:
        parquet_path.resolve().relative_to(ctx.untracked_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="chemin hors périmètre") from exc

    if not parquet_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"fichier parquet absent du disque : {parquet_path.name}",
        )

    # Lecture paginée via PyArrow : ne lit que les row groups nécessaires
    # au lieu de matérialiser l'intégralité du fichier en mémoire.
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(parquet_path)
    total_rows = pf.metadata.num_rows
    columns = [str(c) for c in pf.schema.names]

    # Lire uniquement le slice demandé via read_row_groups puis slicing
    table = pf.read()  # PyArrow Table — mémoire column-oriented, bien plus efficace que pandas
    page_table = table.slice(offset, limit)
    page_df = page_table.to_pandas()

    # Sérialisation JSON-safe ligne par ligne
    rows: list[dict[str, Any]] = []
    for _, row in page_df.iterrows():
        record: dict[str, Any] = {}
        for col, val in row.items():
            col_str = str(col)
            if isinstance(val, float) and pd.isna(val):
                record[col_str] = None
            elif isinstance(val, (str, int, float, bool, type(None))):
                record[col_str] = val
            else:
                record[col_str] = str(val)
        rows.append(record)

    return {
        "stage": stage,
        "source_name": source if stage == "raw" else None,
        "columns": columns,
        "total_rows": total_rows,
        "limit": limit,
        "offset": offset,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Chat context — résumé structuré du parquet section_setting pour le LLM
# ---------------------------------------------------------------------------

_CTRL_RULES: list[tuple[str, str]] = [
    ("ctrl_service_ok", "service"),
    ("ctrl_unit_mgr_ok", "unit_mgr"),
    ("ctrl_unit_mgr_authorized_ok", "unit_mgr_authorized"),
    ("ctrl_section_mgr_ok", "section_mgr"),
    ("ctrl_mgr_hierarchy_ok", "mgr_hierarchy"),
    ("ctrl_financing_ok", "financing"),
    ("ctrl_books_coherency_ok", "books_coherency"),
]

_MAX_COMPACT_SECTIONS = 500


def _build_chat_context(directory: Path) -> ChatContextSummary:
    """Construit le résumé structuré du parquet pour le contexte LLM.

    Lit le parquet brut (colonnes internes) pour ne pas dépendre du renommage
    d'affichage de ``_build_analysis_base``.
    """
    from app.services.ai.chat_tool_service import prepare_chat_dataframe

    parquet_path = _processed_parquet(directory)
    df = prepare_chat_dataframe(pd.read_parquet(parquet_path))
    if "section_status" not in df.columns:
        df["section_status"] = "OK"
        df.loc[df["n_pending"] > 0, "section_status"] = "PENDING"
        df.loc[df["n_ko"] > 0, "section_status"] = "KO"

    total = len(df)

    # ── KPI ─────────────────────────────────────────────────────────────
    vc = df["section_status"].value_counts()
    n_ok = int(vc.get("OK", 0))
    n_ko = int(vc.get("KO", 0))
    n_pending = int(vc.get("PENDING", 0))

    conformity_pct = round((n_ok / total) * 100, 1) if total > 0 else 100.0
    kpi = ChatContextKpi(
        total_sections=total,
        n_ok=n_ok,
        n_ko=n_ko,
        n_pending=n_pending,
        conformity_pct=conformity_pct,
    )

    # ── Par zone (area) ─────────────────────────────────────────────────
    by_area: list[ChatContextAreaBreakdown] = []
    if "area" in df.columns:
        for area_val, grp in df.groupby("area", dropna=False):
            area_str = str(area_val) if pd.notna(area_val) else "(vide)"
            grp_total = len(grp)
            vc_a = grp["section_status"].value_counts()
            a_ok = int(vc_a.get("OK", 0))
            a_ko = int(vc_a.get("KO", 0))
            a_pend = int(vc_a.get("PENDING", 0))
            by_area.append(
                ChatContextAreaBreakdown(
                    area=area_str,
                    total=grp_total,
                    n_ko=a_ko,
                    n_ok=a_ok,
                    n_pending=a_pend,
                )
            )
        by_area.sort(key=lambda x: x.n_ko, reverse=True)

    # ── Par service ─────────────────────────────────────────────────────
    by_service: list[ChatContextServiceBreakdown] = []
    if "service_actual" in df.columns and "ctrl_service_ok" in df.columns:
        for svc, grp in df.groupby("service_actual", dropna=False):
            svc_str = str(svc) if pd.notna(svc) else "(vide)"
            s_ko = int(grp["ctrl_service_ok"].eq(False).fillna(False).sum())
            by_service.append(
                ChatContextServiceBreakdown(
                    service=svc_str,
                    total=len(grp),
                    n_ko=s_ko,
                )
            )
        by_service.sort(key=lambda x: x.n_ko, reverse=True)

    # ── Par responsable d'unité ─────────────────────────────────────────
    by_unit_mgr: list[ChatContextManagerBreakdown] = []
    if "unit_mgr_actual" in df.columns and "ctrl_unit_mgr_ok" in df.columns:
        for mgr, grp in df.groupby("unit_mgr_actual", dropna=False):
            mgr_str = str(mgr) if pd.notna(mgr) else "(vide)"
            m_ko = int(grp["ctrl_unit_mgr_ok"].eq(False).fillna(False).sum())
            by_unit_mgr.append(
                ChatContextManagerBreakdown(
                    manager=mgr_str,
                    total=len(grp),
                    n_ko=m_ko,
                )
            )
        by_unit_mgr.sort(key=lambda x: x.n_ko, reverse=True)

    # ── Par règle ───────────────────────────────────────────────────────
    by_rule: list[ChatContextRuleBreakdown] = []
    for col, label in _CTRL_RULES:
        if col in df.columns:
            r_ko = int(df[col].eq(False).fillna(False).sum())
            pct = round((r_ko / total) * 100, 1) if total > 0 else 0.0
            by_rule.append(ChatContextRuleBreakdown(rule=label, n_ko=r_ko, pct_ko=pct))
    by_rule.sort(key=lambda x: x.n_ko, reverse=True)

    # ── Sections compactes (tronquées si > _MAX_COMPACT_SECTIONS) ───────
    sections_compact: list[ChatContextSectionCompact] = []
    sect_df = df.head(_MAX_COMPACT_SECTIONS)
    for _, row in sect_df.iterrows():
        code = str(row.get("section_code", ""))
        s_status = str(row.get("section_status", "")) if "section_status" in df.columns else ""
        area_s = str(row.get("area", "")) if pd.notna(row.get("area")) else ""
        svc_s = str(row.get("service_actual", "")) if pd.notna(row.get("service_actual")) else ""
        umgr_s = str(row.get("unit_mgr_actual", "")) if pd.notna(row.get("unit_mgr_actual")) else ""
        smgr_s = str(row.get("section_mgr_actual", "")) if pd.notna(row.get("section_mgr_actual")) else ""

        ko_rules: list[str] = []
        for col, label in _CTRL_RULES:
            if col in df.columns:
                val = row.get(col)
                if pd.notna(val) and val is False:
                    ko_rules.append(label)

        sections_compact.append(
            ChatContextSectionCompact(
                code=code,
                status=s_status,
                n_ko=int(row["n_ko"]),
                n_pending=int(row["n_pending"]),
                area=area_s,
                service=svc_s,
                unit_mgr=umgr_s,
                section_mgr=smgr_s,
                ko_rules=ko_rules,
            )
        )

    return ChatContextSummary(
        kpi=kpi,
        by_area=by_area,
        by_service=by_service,
        by_unit_manager=by_unit_mgr,
        by_rule=by_rule,
        sections_compact=sections_compact,
        sections_total=total,
        sections_truncated=total > _MAX_COMPACT_SECTIONS,
    )


@router.get(
    "/{run_id}/chat-context",
    response_model=ChatContextSummary,
    status_code=status.HTTP_200_OK,
    responses={
        404: {"description": "Run ou parquet introuvable"},
        409: {"description": "Run non exploitable"},
        422: {"description": "Contrôle non section_setting"},
    },
)
def get_chat_context(run_id: str, ctx: Context, scope: Scope = Depends(get_scope)) -> ChatContextSummary:
    """Résumé structuré du jeu de données section_setting pour le contexte LLM.

    Retourne les KPI globaux, les ventilations par zone/service/manager/règle
    et une liste compacte de sections (tronquée à 500).
    """
    _found, directory = _ss_validate_run(ctx, run_id, scope)
    return _build_chat_context(directory)


# Nested last: inherits this router's prefix and authentication dependency.
router.include_router(categorization_evaluations.router)
