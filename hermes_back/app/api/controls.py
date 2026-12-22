"""
[Lignes 1 à 5 non visibles dans la vidéo — début de la docstring du module]
...
...
...
terminal** — sinon un onglet oublié interroge indéfiniment (§11.1a).
"""

import json
import logging
import re
from dataclasses import dataclass
from dataclasses import field as dc_field
from datetime import datetime
from difflib import get_close_matches
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response

from app.api.deps import AppContext, context
from app.api.mapping_assistance import register_mapping_routes
from app.api.schemas import (
    CategorizationDryRunStats,
    CategorizationExpressionCondition,
    CategorizationImportPreview,
    CategorizationRule,
    CategorizationRuleActivityRequest,
    CategorizationRuleActivityResponse,
    ColumnsValidationResponse,
    ControlCreateRequest,
    ControlSummary,
    ControlVersionRequest,
    ControlVersionResponse,
    DryRunRequest,
    DryRunResponse,
    ExecutionAccepted,
    ExecutionRequest,
    ExportCategorizationRulesRequest,
    HistoryEventResponse,
    HistoryResponse,
    ImportCategorizationMappingRequest,
    PreviewSourceRequest,
    ReferenceTablesPreview,
    ReferenceTablesResponse,
    ReferenceTablesSaveRequest,
    ResolveRequest,
    ResolveResponse,
    RuleFormulaAssistance,
    RuleFormulaAssistRequest,
    RuleFormulaCheck,
    RuleFormulaColumns,
    RuleFormulaOpened,
    RuleFormulaRequest,
    RuleFormulaSaved,
    SaveRuleFormulaRequest,
    SetChampionRequest,
    SourcePreviewResponse,
    SourceReadOptions,
    SuggestRulesResponse,
    ToggleCategorizationRulesRequest,
    ToggleRulesRequest,
    UpdateDescriptionRequest,
    UpdatePlanningRequest,
    UpsertCategorizationRuleRequest,
    ValidateSourceRequest,
    ValidateSourceResponse,
)
from app.api.user_profiles import admin
from app.config import VERSION, resolve_manual_entries_reevaluation, settings
from app.core import admin_settings, control_store, repository
from app.core.budget import BudgetExceededError
from app.core.database import get_connection
from app.core.error_reformulator import reformulate_sync
from app.core.llm import build_chat_model
from app.core.scope import Scope, ensure_in_scope, get_scope, is_run_in_scope
from app.core.utils_hash import fingerprint
from app.core.utils_io import InvalidIdentifierError, PathOutsideScopeError, confine, validate_identifier
from app.infrastructure.activity_decorator import log_action
from app.infrastructure.activity_logger import LogAction
from app.main_pipeline_control.graph.builder import FeatureNotInV1Error, InvalidDefinitionError, validate_static
from app.main_pipeline_control.models.control_params import ControlParams, SourceParams
from app.main_pipeline_control.multisheet import MULTISHEET_EXPANSIONS, SHEET_FALLBACKS, covered_sources
from app.main_pipeline_control.optional_sources import optional_by_design
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import PoolSubmissionError, SourceMappingError, check_sources, confine_sources
from app.main_pipeline_control.step1_data_ingestion.sources import read_source
from app.main_pipeline_control.step2_data_transformation.engine import transform
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_expression import validate_expression
from app.services import (
    categorization_rule_editor,
    categorization_rules_export,
    categorization_rules_import,
    reference_tables,
    source_preview,
)
from app.services.ai.mapping_assistance import MappingAssistance
from app.services.auth.security import Role, get_current_user
from app.services.execution_manifest import (
    CONTROL_ID,
    MAPPING_SOURCE,
    freeze_effective_rules,
    prepare_execution_params,
    read_mapping_source,
)
from app.services.history_store import append_event, list_events, occurrence_id

logger = logging.getLogger(__name__)

_APP_NAME = settings.app_name
_APP_VERSION = VERSION

def _hidden_controls(ctx: AppContext, user: Any) -> list[str]:
    """Contrôles désactivés par l'administrateur : absents pour tous les rôles sauf admin."""
    return [] if user.get("role") == Role.admin.value else admin_settings.load(ctx.controls_root.parent)["disabled_controls"]


def _visible_control(request: Request, ctx: Annotated[AppContext, Depends(context)], user: Annotated[Any, Depends(get_current_user)]) -> None:
    """Une seule garde pour toutes les routes `/{control_id}/...` : lecture, lancement, règles, versions."""
    control_id = request.path_params.get("control_id")
    if control_id in _hidden_controls(ctx, user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"contrôle inconnu : {control_id!r}")


router = APIRouter(prefix="/api/controls", tags=["contrôles"], dependencies=[Depends(get_current_user), Depends(_visible_control)])
register_mapping_routes(router)


def _maquette_fields(controls_root: Path, control_id: str, champion: str | None) -> dict:
    """Lit le document champion pour extraire les champs maquette.

    Ces champs ne vivent que dans le document JSON du contrôle : ils n'ont
    pas de colonne propre dans la base SQLite, et les recalculer en base serait
    dupliquer une source de vérité qui ne change qu'avec le document.
    """
    if not champion:
        return {}
    try:
        doc = control_store.read_raw(controls_root, f"{control_id}@{champion}")
    except control_store.ControlNotFoundError:
        return {}
    # source_modes : {nom_source: mode} — guide l'UI pour savoir quel type de
    # fichier proposer à l'upload (xlsx, csv, dset…)
    sources = (doc.get("data_ingestion") or {}).get("sources") or {}
    source_modes = {name: (cfg.get("mode") or "xlsx") for name, cfg in sources.items()}
    source_sheets = {name: cfg.get("sheet") for name, cfg in sources.items()}
    covered = covered_sources(control_id, doc.get("reference_tables")) | optional_by_design(control_id)
    optional_source_names = [name for name, cfg in sources.items() if cfg.get("required", True) is False or name in covered]
    return {
        "manager": doc.get("manager"),
        "section_code": doc.get("section_code"),
        "kure_status": doc.get("kure_status"),
        "periodicity": doc.get("periodicity"),
        "source_modes": source_modes,
        "source_sheets": source_sheets,
        "optional_source_names": optional_source_names,
        "risk_level": doc.get("risk_level"),
        "planning": doc.get("planning"),
        # Chaînes vides du document (valeur par défaut de ControlParams) rendues None : « non renseigné ».
        "description": doc.get("description") or None,
        "owner": doc.get("owner") or None,
        "created_at": doc.get("created_at") or None,
    }


def _fused_launch_fields(controls_root: Path, control_id: str, champion: str | None) -> dict[str, Any]:
    """Sources à demander au lancement d'un contrôle fusionné (bloc `enrichment`).

    Celles de l'enrichissement puis les siennes, sans la synthèse que l'enrichissement fournit : le tiroir de
    lancement les lit comme pour tout contrôle. Vide pour un contrôle sans enrichissement, ou si l'enrichissement
    est illisible (le contrôle reste affichable ; le lancement dira pourquoi il refuse).
    """
    if not champion:
        return {}
    try:
        params = control_store.read_control(controls_root, f"{control_id}@{champion}").params
        if params.enrichment is None:
            return {}
        merged = fused_run.launch_sources(controls_root, params)
    except (control_store.ControlNotFoundError, ValueError):
        return {}
    return {
        "source_names": list(merged),
        "optional_source_names": [name for name, source in merged.items() if not source.required],
        "source_modes": {name: source.mode for name, source in merged.items()},
        "source_sheets": {name: source.sheet for name, source in merged.items()},
    }


def _enrichment_of(ctx: AppContext, params: ControlParams) -> ControlParams | None:
    """Définition d'enrichissement d'un contrôle fusionné, ou None s'il n'en a pas (ou si elle est illisible)."""
    if params.enrichment is None:
        return None
    try:
        return fused_run.enrichment_params(ctx.controls_root, params)
    except fused_run.FusedRunError:
        return None


TRANSFORM_ROOT = Path(__file__).resolve().parents[1] / "main_pipeline_control" / "step2_data_transformation" / "transform"

Context = Annotated[AppContext, Depends(context)]

# Les erreurs de FORME viennent toutes de l'appelant : elles valent 4xx, jamais 500.
# Les confondre ferait passer une faute de frappe d'utilisateur pour une panne du
# backend, et on chercherait le bug du mauvais côté.
CLIENT_ERRORS = (
    InvalidIdentifierError,
    PathOutsideScopeError,
    InvalidDefinitionError,
    FeatureNotInV1Error,
    SourceMappingError,
    ValueError,
)


def _reference(control_id: str, version: str | None) -> str:
    return f"{control_id}@{version}" if version else control_id


def _not_found(error: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))


def _last_execution(ctx: AppContext, control_id: str) -> dict[str, Any] | None:
    """Dernière exécution du contrôle. Run fusionné : sans ses données de lancement ni chemin de fichier, comme son détail."""
    found = repository.last_execution(ctx.db_path, control_id)
    if found is not None and fused_run.state(found) is not None:
        found = {**found, "transform_metrics": fused_run.public_metrics(found["transform_metrics"])}
    return found


@router.get("", response_model=list[ControlSummary], status_code=status.HTTP_200_OK)
def list_controls(ctx: Context, user: Annotated[Any, Depends(get_current_user)]) -> list[ControlSummary]:
    """Liste des contrôles avec leur champion et leur dernière exécution.

    La dernière exécution vient de SQLite, jamais de MLflow : une recherche MLflow
    par ligne serait un N+1 sur la base que les workers écrivent (§11.1b).
    """
    result = []
    hidden = _hidden_controls(ctx, user)
    for control_id in control_store.list_controls(ctx.controls_root):
        if control_id in hidden:
            continue
        described = control_store.describe(ctx.controls_root, control_id)
        extra = _maquette_fields(ctx.controls_root, control_id, described.get("champion"))
        fields = {**described, **extra, **_fused_launch_fields(ctx.controls_root, control_id, described.get("champion"))}
        result.append(ControlSummary(**fields, last_execution=_last_execution(ctx, control_id)))
    return result


@router.get("/{control_id}", response_model=ControlSummary, status_code=status.HTTP_200_OK)
def get_control(control_id: str, ctx: Context) -> ControlSummary:
    """Détail d'un contrôle et toutes ses versions."""
    try:
        described = control_store.describe(ctx.controls_root, control_id)
    except (InvalidIdentifierError, PathOutsideScopeError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    if not described["versions"]:
        raise _not_found(KeyError(f"contrôle inconnu : {control_id!r}"))
    extra = _maquette_fields(ctx.controls_root, control_id, described.get("champion"))
    fields = {**described, **extra, **_fused_launch_fields(ctx.controls_root, control_id, described.get("champion"))}
    return ControlSummary(**fields, last_execution=_last_execution(ctx, control_id))


@router.get("/{control_id}/history", response_model=HistoryResponse, status_code=status.HTTP_200_OK)
def get_history(
    control_id: str,
    ctx: Context,
    limit: int = Query(default=50, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=512),
    section: str | None = Query(default=None, max_length=100),
    actions: str | None = Query(default=None, max_length=500),
) -> HistoryResponse:
    """Return the durable business history for one control.

    ``section`` keeps the changes and decisions that concern that section code; ``actions``
    (comma-separated action types) keeps those kinds of event.
    """
    try:
        described = control_store.describe(ctx.controls_root, control_id)
    except (InvalidIdentifierError, PathOutsideScopeError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    if not described["versions"]:
        raise _not_found(KeyError(f"contrôle inconnu : {control_id!r}"))
    try:
        rows, next_cursor = list_events(
            get_connection(ctx.db_path),
            control_id,
            limit=limit,
            cursor=cursor,
            mentions=(section or "").strip() or None,
            actions=tuple(a.strip() for a in (actions or "").split(",") if a.strip()),
        )
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    events = []
    for row in rows:
        events.append(
            HistoryEventResponse(
                event_id=row["event_id"],
                correlation_id=row["correlation_id"],
                control_id=row["control_id"],
                run_id=row["run_id"],
                parent_run_id=row["parent_run_id"],
                control_version=row["control_version"],
                action_type=row["action_type"],
                occurred_at=row["occurred_at"],
                author=row["author_label"] or "Auteur non disponible",
                origin=row["origin"],
                result=row["result"],
                description=row["description"],
                metadata=_safe_history_metadata(row["metadata_json"]),
                provenance=row["provenance"],
            )
        )
    return HistoryResponse(
        events=events,
        next_cursor=next_cursor,
        coverage_start=None,
        coverage_warning="PARTIAL_COVERAGE",
    )


def _safe_history_metadata(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


@router.get("/{control_id}/versions/{version}", status_code=status.HTTP_200_OK)
def get_version(control_id: str, version: str, ctx: Context) -> dict[str, Any]:
    """Le JSON BRUT d'une version — c'est lui qui fait foi pour l'audit."""
    try:
        return control_store.read_raw(ctx.controls_root, f"{control_id}@{version}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error


# Écran « Nouveau contrôle », réservé aux administrateurs dans le front.
@router.post("", response_model=ControlVersionResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(admin)])
def create_control(payload: ControlCreateRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]) -> ControlVersionResponse:
    """Création → `v001`. Refuse si le contrôle existe déjà."""
    if control_store.list_versions(ctx.controls_root, payload.control_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{payload.control_id} existe déjà : passer par POST /versions.",
        )
    return _save(ctx, payload.control_id, payload.definition, make_champion=True, action="control_created", user=user)


@router.post("/{control_id}/versions", response_model=ControlVersionResponse, status_code=status.HTTP_201_CREATED)
def create_version(
    control_id: str, payload: ControlVersionRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ControlVersionResponse:
    """Nouvelle version. Une version publiée ne se modifie JAMAIS (§6.2).

    Le motif est l'auditabilité : une exécution journalise `control_version`. Si
    `v002` pouvait être réécrit après coup, ce numéro ne désignerait plus rien de
    stable.
    """
    try:
        known = control_store.list_versions(ctx.controls_root, control_id)
    except CLIENT_ERRORS as error:  # identifiant invalide : une erreur du client, pas une panne
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    # Un contrôle sans aucune version n'existe pas encore : sa première version est une création, réservée aux
    # administrateurs comme POST /api/controls.
    if not known and getattr(user, "role", None) != Role.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "ADMIN_REQUIRED"})
    _settings_admin_only(ctx, control_id, user, payload.definition.get("reference_tables"))
    if payload.make_champion:
        _rules_promotion_reserved(ctx, control_id, user, payload.definition)
    return _save(ctx, control_id, payload.definition, make_champion=payload.make_champion, action="version_created", user=user)


def _save(
    ctx: AppContext,
    control_id: str,
    definition: dict[str, Any],
    *,
    make_champion: bool,
    user: dict,
    action: str = "version_created",
    description: str = "Version de contrôle créée",
    metadata: dict[str, Any] | None = None,
) -> ControlVersionResponse:
    logger.debug("_save  control_id=%s  make_champion=%s", control_id, make_champion)
    try:
        # Bloc `enrichment` : enrichissement lisible et noms de sources disjoints, sinon rien n'est enregistré.
        fused_run.check_document(ctx.controls_root, definition)
        created = control_store.save_version(ctx.controls_root, control_id, definition, make_champion=make_champion)
    except CLIENT_ERRORS as error:
        logger.warning("_save 422  control_id=%s  error=%s", control_id, error)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    from app.core.migrations.runner import run_migrations

    run_migrations(ctx.db_path)
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type=action,
        description=description,
        result="succeeded",
        user=user,
        operation_id=f"{control_id}:{created.version}:{action}",
        control_version=created.version,
        metadata=metadata,
    )
    conn.commit()
    return ControlVersionResponse(
        control_id=created.control_id,
        version=created.version,
        is_champion=created.is_champion,
    )


@router.put("/{control_id}/champion", response_model=ControlVersionResponse, status_code=status.HTTP_200_OK)
def set_champion(
    control_id: str, payload: SetChampionRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ControlVersionResponse:
    """Promeut une version existante en champion."""
    try:
        target = control_store.read_raw(ctx.controls_root, f"{control_id}@{payload.version}")
    except (control_store.ControlNotFoundError, *CLIENT_ERRORS):
        target = None  # la promotion ci-dessous répond 404 ou 422
    if target is not None:
        _settings_admin_only(ctx, control_id, user, target.get("reference_tables"))
        _rules_promotion_reserved(ctx, control_id, user, target)
    try:
        version = control_store.promote(ctx.controls_root, control_id, payload.version)
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="champion_changed",
        description="Champion modifié",
        result="succeeded",
        user=user,
        operation_id=occurrence_id(control_id, "champion", version),
        control_version=version,
    )
    conn.commit()
    return ControlVersionResponse(control_id=control_id, version=version, is_champion=True)


@router.put("/{control_id}/planning", response_model=ControlVersionResponse, status_code=status.HTTP_200_OK)
def update_planning(
    control_id: str, payload: UpdatePlanningRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ControlVersionResponse:
    """Met à jour le planning et/ou le niveau de risque du contrôle.

    Lit le document champion, fusionne les champs `planning` et `risk_level`,
    et crée une nouvelle version (immuabilité §6.2). Par défaut, la nouvelle
    version devient champion.
    """
    try:
        champion = control_store.champion_version(ctx.controls_root, control_id)
        if champion is None:
            raise control_store.ControlNotFoundError(f"{control_id} : aucun champion")
        doc = control_store.read_raw(ctx.controls_root, f"{control_id}@{champion}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error

    if "risk_level" in payload.model_fields_set:
        doc["risk_level"] = payload.risk_level
    if "planning" in payload.model_fields_set:
        doc["planning"] = payload.planning.model_dump(exclude_none=False) if payload.planning is not None else None

    return _save(ctx, control_id, doc, make_champion=payload.make_champion, action="planning_updated", user=user)


@router.put("/{control_id}/description", response_model=ControlVersionResponse, status_code=status.HTTP_200_OK)
def update_description(
    control_id: str, payload: UpdateDescriptionRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ControlVersionResponse:
    """Met à jour la description du contrôle.

    Comme le planning : le document champion est relu, seule `description` change,
    et une nouvelle version est créée (immuabilité §6.2) ; elle devient champion par défaut.
    """
    try:
        champion = control_store.champion_version(ctx.controls_root, control_id)
        if champion is None:
            raise control_store.ControlNotFoundError(f"{control_id} : aucun champion")
        doc = control_store.read_raw(ctx.controls_root, f"{control_id}@{champion}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    doc["description"] = payload.description.strip()
    return _save(ctx, control_id, doc, make_champion=payload.make_champion, action="description_updated", user=user)


@router.delete("/{control_id}/versions/{version}", status_code=status.HTTP_204_NO_CONTENT)
def delete_version_endpoint(control_id: str, version: str, ctx: Context, user: Annotated[dict, Depends(get_current_user)]) -> None:
    """Supprime une version non-champion."""
    try:
        control_store.delete_version(ctx.controls_root, control_id, version)
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="version_deleted",
        description="Version de contrôle supprimée",
        result="succeeded",
        user=user,
        operation_id=occurrence_id(control_id, version, "deleted"),
        control_version=version,
    )
    conn.commit()


@router.post(
    "/{control_id}/versions/{version}/toggle-rules",
    response_model=ControlVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def toggle_rules(
    control_id: str, version: str, payload: ToggleRulesRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ControlVersionResponse:
    """Crée une NOUVELLE version avec certaines règles activées/désactivées.

    Ne modifie jamais la version source (immutabilité §6.2).
    """
    try:
        document = control_store.read_raw(ctx.controls_root, f"{control_id}@{version}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error

    # La nouvelle version part de `version`, pas forcément de la champion : les garde-fous de POST /versions
    # s'appliquent donc aussi ici (paramétrage réservé aux administrateurs, promotion d'autres règles de
    # catégorisation réservée aux managers et aux administrateurs).
    _settings_admin_only(ctx, control_id, user, document.get("reference_tables"))
    if payload.make_champion:
        _rules_promotion_reserved(ctx, control_id, user, document)

    rules = document.get("process_control", {}).get("rules", [])
    enabled_set = set(payload.enabled_rules)
    for rule in rules:
        rule["enabled"] = rule["name"] in enabled_set

    try:
        created = control_store.save_version(ctx.controls_root, control_id, document, make_champion=payload.make_champion)
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error

    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="rules_updated",
        description="Règles du contrôle modifiées",
        result="succeeded",
        user=user,
        operation_id=f"{control_id}:{created.version}:rules",
        control_version=created.version,
    )
    conn.commit()
    return ControlVersionResponse(
        control_id=created.control_id,
        version=created.version,
        is_champion=created.is_champion,
    )


def _deny_settings_change(ctx: AppContext, control_id: str, user: Any) -> NoReturn:
    """403, et le refus reste dans le journal : les droits refusés sont vérifiables (NXHMD75-3141)."""
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="reference_tables_denied",
        description="Modification du paramétrage refusée : droits insuffisants",
        result="failed",
        user=user,
    )
    conn.commit()
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Seuls les administrateurs peuvent modifier le paramétrage.")


def _settings_admin_only(ctx: AppContext, control_id: str, user: Any, tables: Any) -> None:
    """Les tables de paramétrage ne changent que par un administrateur, quelle que soit la route.

    Une nouvelle version ou un changement de champion qui garde les tables du champion reste ouvert.
    """
    if getattr(user, "role", None) == Role.admin or not control_store.list_versions(ctx.controls_root, control_id):
        return
    _, champion = _champion_document(ctx, control_id)
    proposed = tables if isinstance(tables, dict) else {}
    if reference_tables.normalize(proposed) != reference_tables.normalize(champion.get("reference_tables") or {}):
        _deny_settings_change(ctx, control_id, user)


def _rules_promotion_reserved(ctx: AppContext, control_id: str, user: Any, document: Any) -> None:
    """Passer en champion d'autres règles de catégorisation que celles de la champion est réservé aux managers et
    aux administrateurs, quelle que soit la route : l'éditeur, l'import, mais aussi la liste des versions.

    Une promotion qui garde les règles de la champion reste ouverte.
    """
    if getattr(user, "role", None) in (Role.manager, Role.admin) or not control_store.list_versions(ctx.controls_root, control_id):
        return
    _, champion = _champion_document(ctx, control_id)
    proposed = _get_cat_rules(document) if isinstance(document, dict) else []
    if proposed != _get_cat_rules(champion):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul un manager ou un administrateur peut passer des règles de catégorisation en champion.",
        )


def _champion_document(ctx: AppContext, control_id: str) -> tuple[str | None, dict[str, Any]]:
    """La version champion (à défaut la dernière) et son JSON brut."""
    versions = control_store.list_versions(ctx.controls_root, control_id)
    if not versions:
        raise _not_found(control_store.ControlNotFoundError(f"contrôle inconnu : {control_id!r}"))
    version = control_store.champion_version(ctx.controls_root, control_id) or versions[-1]
    return version, control_store.read_raw(ctx.controls_root, f"{control_id}@{version}")


@router.get("/{control_id}/reference-tables", response_model=ReferenceTablesResponse)
def get_reference_tables(control_id: str, ctx: Context) -> ReferenceTablesResponse:
    """Les tables de paramétrage enregistrées avec la version champion."""
    version, document = _champion_document(ctx, control_id)
    stored = document.get("reference_tables")
    return ReferenceTablesResponse(
        control_id=control_id,
        version=version,
        tables=reference_tables.normalize(stored or {}),
        sheets={sheet: list(spec.columns) for sheet, spec in reference_tables.SHEETS.items()},
        stored=bool(stored),
    )


@router.post("/{control_id}/reference-tables/preview", response_model=ReferenceTablesPreview)
def preview_reference_tables(
    control_id: str,
    ctx: Context,
    file: Annotated[UploadFile | None, File()] = None,
    operations: Annotated[str | None, Form(max_length=20000)] = None,
) -> ReferenceTablesPreview:
    """Aperçu d'un import de classeur Setting OU d'opérations ligne à ligne. N'enregistre rien.

    Un import remplace les tables ; des opérations partent des tables enregistrées. Le
    résultat est validé de la même façon dans les deux cas.
    """
    version, document = _champion_document(ctx, control_id)
    current = reference_tables.normalize(document.get("reference_tables") or {})
    if file is not None:
        proposed, errors = reference_tables.read_workbook(file.file)
    elif operations:
        try:
            parsed = json.loads(operations)
        except ValueError as error:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="operations : JSON invalide") from error
        if not isinstance(parsed, list):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="operations : liste attendue")
        if not document.get("reference_tables"):
            # Sans tables enregistrées, une opération partirait de tables vides : le run suivant
            # lirait un paramétrage réduit à cette seule ligne.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Aucun paramétrage n'est enregistré : importer d'abord un classeur Setting.",
            )
        proposed, errors = reference_tables.apply_operations(current, parsed)
    else:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="fournir un classeur (file) ou des opérations")
    errors = errors + reference_tables.validate(proposed)
    return ReferenceTablesPreview(base_version=version, tables=proposed, diff=reference_tables.diff(current, proposed), errors=errors)


@router.post("/{control_id}/reference-tables", response_model=ControlVersionResponse, status_code=status.HTTP_201_CREATED)
def save_reference_tables(
    control_id: str, payload: ReferenceTablesSaveRequest, ctx: Context, user: Annotated[Any, Depends(get_current_user)]
) -> ControlVersionResponse:
    """Enregistre les tables dans une NOUVELLE version du contrôle (jamais de modification en place).

    Réservé aux administrateurs. Refuse si le champion a changé depuis l'aperçu (409) ou
    si les tables ne passent pas la validation (422) : rien n'est écrit dans ces cas.
    """
    if getattr(user, "role", None) != Role.admin:
        _deny_settings_change(ctx, control_id, user)
    version, document = _champion_document(ctx, control_id)
    if payload.base_version != version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Le paramétrage a changé depuis l'aperçu (version {version}, aperçu sur {payload.base_version}). Recharger puis recommencer.",
        )
    current = reference_tables.normalize(document.get("reference_tables") or {})
    proposed = reference_tables.normalize(payload.tables)
    errors = reference_tables.validate(proposed)
    if errors:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=errors)
    changes = reference_tables.diff(current, proposed)
    if not changes and document.get("reference_tables"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Aucun changement à enregistrer.")
    try:
        created = control_store.save_version(
            ctx.controls_root, control_id, document | {"reference_tables": proposed}, make_champion=payload.make_champion
        )
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="reference_tables_updated",
        description=f"Paramétrage modifié : {len(changes)} ligne(s)",
        result="succeeded",
        user=user,
        operation_id=f"{control_id}:{created.version}:reference_tables",
        control_version=created.version,
        # Avant / après de chaque ligne : la trace de qui a changé quelle règle (plafonné pour la base).
        metadata={
            "base_version": version,
            "n_changes": len(changes),
            "changes": changes[:200],
            "reason": (payload.reason or "").strip(),
        },
    )
    conn.commit()
    return ControlVersionResponse(control_id=created.control_id, version=created.version, is_champion=created.is_champion)


@router.post("/{control_id}/executions", response_model=ExecutionAccepted, status_code=status.HTTP_202_ACCEPTED)
@log_action(
    action=LogAction.StartExecution,
    initial_description=lambda *args, **kwargs: {
        "status": "Ongoing",
        "control_id": kwargs.get("control_id"),
        "version": _APP_VERSION,
        "sources": list(kwargs.get("payload").sources.keys()) if kwargs.get("payload") else [],
    },
    success_description=lambda result: {
        "status": "Submitted",  # ← 202 : soumis, pas encore terminé
        "execution_id": result.run_id,
        "control_id": result.control_id,
    },
    error_description=lambda exc: {
        "status": "Failed",
        "error_type": type(exc).__name__,
        "error": getattr(exc, "detail", str(exc)),
    },
)
def start_execution(
    control_id: str,
    payload: ExecutionRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
) -> ExecutionAccepted:
    """Lance une exécution. Répond 202 immédiatement : le travail part dans le pool."""
    from app.services.occurrence_service import OccurrenceService

    occ_service = OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir)
    occ = occ_service.resolve_or_create_occurrence_for_run(
        control_id,
        period_key=payload.period_key,
        control_date=payload.control_date,
    )
    occ_id = occ["id"] if occ else None

    try:
        if control_id == CONTROL_ID:
            version = control_store.read_control(ctx.controls_root, _reference(control_id, payload.version))
            _prepare_request_params(version.params, dict(payload.sources), payload.rules_source)
        # Séparateur ou encodage choisis à l'aperçu : la version stockée ne change pas, le run lit avec ces options.
        read_options: dict[str, Any] = {}
        if payload.source_options:
            chosen = control_store.read_control(ctx.controls_root, _reference(control_id, payload.version))
            own_options = payload.source_options
            if fused_run.is_fused(chosen.params, payload.sources):
                # Run fusionné : les options des sources de l'enrichissement vont à l'enrichissement.
                own_options, enrichment_options = _split_read_options(_enrichment_of(ctx, chosen.params), payload.source_options)
                if enrichment_options:
                    read_options["enrichment_read_options"] = {
                        name: option.model_dump(exclude_none=True) for name, option in enrichment_options.items()
                    }
            if own_options:
                read_options["prepared_params"] = _with_read_options(chosen.params, own_options)
                read_options["definition_path"] = chosen.path
        submitted = ctx.runner.submit(
            _reference(control_id, payload.version),
            dict(payload.sources),
            inputs_root=ctx.inputs_root,
            control_date=payload.control_date,
            launched_by=_execution_launcher_name(user),
            author_id=_execution_author_id(user),
            occurrence_id=occ_id,
            rules_source=payload.rules_source,
            **read_options,
        )
        if occ_id:
            occ_service.link_run_to_occurrence(occ_id, submitted.run_id, submitted.control_version)
        if payload.source_options:
            _record_read_options(ctx, control_id, submitted, payload.source_options, user)
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except PoolSubmissionError as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "POOL_SUBMISSION_FAILED", "message": str(error), "run_id": error.run_id},
        ) from error
    except fused_run.FusedRunError as error:
        # Motif déjà rédigé pour l'utilisateur (source manquante, enrichissement illisible) : rendu tel quel.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    except CLIENT_ERRORS as error:
        readable = reformulate_sync(str(error), "lancement d'une exécution de contrôle")
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=readable) from error

    return ExecutionAccepted(**vars(submitted))


def _execution_launcher_name(user: dict) -> str | None:
    value = user.get("full_name")
    if not isinstance(value, str):
        return None
    name = value.strip()
    return name if name and name.lower() != "unknown" else None


def _execution_author_id(user: dict) -> str | None:
    value = user.get("sub") or user.get("email")
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def _with_read_options(params: ControlParams, options: dict[str, SourceReadOptions]) -> ControlParams:
    """Copie des paramètres où les sources nommées sont lues avec le séparateur ou l'encodage choisis."""
    unknown = sorted(set(options) - set(params.data_ingestion.sources))
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Options de lecture pour des sources inconnues : {unknown}. Sources déclarées : {sorted(params.data_ingestion.sources)}",
        )
    prepared = params.model_copy(deep=True)
    for name, option in options.items():
        update = option.model_dump(exclude_none=True)
        if update:
            prepared.data_ingestion.sources[name] = prepared.data_ingestion.sources[name].model_copy(update=update)
    return prepared


def _split_read_options(
    enrichment: ControlParams | None, options: dict[str, SourceReadOptions]
) -> tuple[dict[str, SourceReadOptions], dict[str, SourceReadOptions]]:
    """Options de lecture d'un lancement fusionné : (celles du contrôle, celles des sources de son enrichissement)."""
    theirs = set(enrichment.data_ingestion.sources) if enrichment is not None else set()
    return (
        {name: option for name, option in options.items() if name not in theirs},
        {name: option for name, option in options.items() if name in theirs},
    )


def _record_read_options(ctx: AppContext, control_id: str, submitted: Any, options: dict[str, SourceReadOptions], user: dict) -> None:
    """Trace d'audit : le run a lu ces sources autrement que ne le déclare sa version."""
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="source_read_options",
        description="Options de lecture des sources choisies au lancement",
        result="succeeded",
        user=user,
        run_id=submitted.run_id,
        control_version=submitted.control_version,
        metadata={"source_options": {name: option.model_dump(exclude_none=True) for name, option in options.items()}},
    )
    conn.commit()


@router.post("/{control_id}/preview-source", response_model=SourcePreviewResponse, status_code=status.HTTP_200_OK)
def preview_source(control_id: str, payload: PreviewSourceRequest, ctx: Context) -> SourcePreviewResponse:
    """Premières lignes d'un fichier uploadé, lues comme l'ingestion les lira (feuille, séparateur, encodage).

    Le séparateur choisi ici n'est pas enregistré : le front le renvoie au lancement (`source_options`).
    """
    try:
        version = control_store.read_control(ctx.controls_root, _reference(control_id, payload.version))
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    source = version.params.data_ingestion.sources.get(payload.source_name)
    if source is None:
        # Contrôle fusionné : la source peut être celle de son enrichissement, lue avec le paramétrage qu'il déclare.
        enrichment = _enrichment_of(ctx, version.params)
        source = enrichment.data_ingestion.sources.get(payload.source_name) if enrichment is not None else None
    if source is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Source inconnue : {payload.source_name!r}.")
    try:
        path = confine(ctx.inputs_root, payload.filename)
    except (PathOutsideScopeError, InvalidIdentifierError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Nom de fichier {payload.filename!r} invalide.") from error
    if not path.is_file():
        raise _not_found(FileNotFoundError(f"Fichier {payload.filename!r} introuvable dans data/inputs/."))
    try:
        result = source_preview.preview(
            path,
            sheet=source.sheet,
            separator=payload.separator,
            encoding=payload.encoding or source.encoding,
            default_separator=source.separator,
        )
    except source_preview.SourcePreviewError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    if result["mode"] == "csv":
        result["declared_separator"] = source.separator
    return SourcePreviewResponse(**result)


def _required_sheets(control_id: str, source_name: str, source_params: Any) -> list[str]:
    """Retourne la liste des feuilles requises pour une source donnée.

    Prend en compte la feuille principale déclarée dans `SourceParams` + les
    feuilles supplémentaires définies dans `multisheet.MULTISHEET_EXPANSIONS`.
    """
    sheets: list[str] = []
    main_sheet = (source_params or {}).get("sheet")
    if main_sheet:
        sheets.append(main_sheet)
    extra = MULTISHEET_EXPANSIONS.get((control_id, source_name), {})
    sheets.extend(extra.values())
    return sheets


@router.post("/{control_id}/validate-source", response_model=ValidateSourceResponse, status_code=status.HTTP_200_OK)
def validate_source_route(
    control_id: str, payload: ValidateSourceRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ValidateSourceResponse:
    return _validate_source(control_id, payload, ctx, user)


def validate_source(control_id: str, payload: ValidateSourceRequest, ctx: Context) -> ValidateSourceResponse:
    return _validate_source(control_id, payload, ctx, {"full_name": "System"}, record_history=False)


def _validate_source(
    control_id: str, payload: ValidateSourceRequest, ctx: Context, user: dict, *, record_history: bool = True
) -> ValidateSourceResponse:
    """Valide la compatibilité d'un fichier uploadé avec une source déclarée.

    À appeler APRÈS `POST /api/inputs` (upload), AVANT de lancer l'exécution.
    Vérifie : extension, taille, feuilles requises, non-vide.
    Répond 200 avec `ok=false` + liste d'erreurs explicites en cas de problème —
    jamais un 4xx sur des erreurs métier : c'est le front qui les affiche.
    """
    from app.api.inputs import EXCEL_SUFFIXES, MAX_UPLOAD_MB_EXCEL, MAX_UPLOAD_MB_OTHER

    errors: list[str] = []
    warnings: list[str] = []

    # Resolve exactly the requested version; no version preserves champion behavior.
    try:
        version = control_store.read_control(ctx.controls_root, _reference(control_id, payload.version))
        doc = control_store.read_raw(ctx.controls_root, f"{control_id}@{version.version}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error

    sources_def = (doc.get("data_ingestion") or {}).get("sources") or {}
    if payload.source_name not in sources_def:
        # Contrôle fusionné : une source de l'enrichissement se valide comme sur le contrôle d'enrichissement
        # (ses feuilles, son mode) ; la trace reste dans le journal du contrôle lancé.
        enrichment = _enrichment_of(ctx, version.params)
        if enrichment is not None and payload.source_name in enrichment.data_ingestion.sources:
            routed = payload.model_copy(update={"version": enrichment.version, "rules_source": None})
            result = _validate_source(enrichment.control_id, routed, ctx, user, record_history=False)
            return _record_validation_event(ctx, control_id, payload, result, user or {"full_name": "System"}) if record_history else result
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Source inconnue : {payload.source_name!r}. Sources déclarées : {sorted(sources_def)}",
        )
    source_params = sources_def[payload.source_name]
    source_mode = source_params.get("mode", "xlsx")
    if payload.rules_source is not None and control_id != CONTROL_ID:
        raise HTTPException(status_code=422, detail="rules_source is only applicable to manual_entries_categorization")
    if control_id == CONTROL_ID and payload.source_name == MAPPING_SOURCE and payload.rules_source == "inline":
        return ValidateSourceResponse(ok=True, warnings=["Mapping ignored: inline rules selected."])

    # -- Existence du fichier uploadé ----------------------------------------------
    # Confinement : même helper que les exécutions pour empêcher un nom
    # comportant des segments parents (« ../ ») de viser un fichier extérieur.
    try:
        from app.core.utils_io import confine

        file_path = confine(ctx.inputs_root, payload.filename)
    except (PathOutsideScopeError, InvalidIdentifierError):
        result = ValidateSourceResponse(
            ok=False,
            errors=[f"Nom de fichier {payload.filename!r} invalide ou hors périmètre."],
        )
        return _record_validation_event(ctx, control_id, payload, result, user or {"full_name": "System"}) if record_history else result
    if not file_path.is_file():
        result = ValidateSourceResponse(
            ok=False,
            errors=[f"Fichier {payload.filename!r} introuvable dans data/inputs/."],
        )
        return _record_validation_event(ctx, control_id, payload, result, user or {"full_name": "System"}) if record_history else result

    suffix = file_path.suffix.lower()
    size_bytes = file_path.stat().st_size
    size_mb = size_bytes / (1024 * 1024)

    # -- Taille -------------------------------------------------------------------
    max_mb = MAX_UPLOAD_MB_EXCEL if suffix in EXCEL_SUFFIXES else MAX_UPLOAD_MB_OTHER
    if size_mb > max_mb:
        errors.append(f"Fichier trop volumineux ({size_mb:.1f} MB). Maximum autorisé : {max_mb} MB pour les fichiers {suffix}.")

    # -- Feuilles (xlsx / xlsm uniquement) ----------------------------------------
    sheets_found: list[str] = []
    sheets_required = _required_sheets(control_id, payload.source_name, source_params)

    if suffix in EXCEL_SUFFIXES:
        try:
            import python_calamine

            wb = python_calamine.CalamineWorkbook.from_path(str(file_path))
            sheets_found = wb.sheet_names
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Impossible de lire le classeur : {exc}")

        if sheets_found and sheets_required:
            from rapidfuzz import process as fuzz_process

            missing = []
            for sheet in sheets_required:
                # Vérification avec fallback de renommage
                if sheet not in sheets_found:
                    fallback = SHEET_FALLBACKS.get(sheet)
                    if fallback and fallback in sheets_found:
                        warnings.append(f"Feuille {sheet!r} absente mais {fallback!r} trouvée (renommage accepté).")
                    else:
                        missing.append(sheet)
            if missing:
                # Suggestions fuzzy : pour chaque feuille manquante, chercher la
                # feuille présente la plus proche (seuil 70 pour éviter les faux positifs).
                suggestions: list[str] = []
                for sheet in missing:
                    match = fuzz_process.extractOne(sheet, sheets_found, score_cutoff=70)
                    if match:
                        suggestions.append(f"  • {sheet!r} → proche de {match[0]!r} (similarité {match[1]:.0f}%)")
                hint = "\nSuggestions :\n" + "\n".join(suggestions) if suggestions else ""
                errors.append(f"Feuille(s) requise(s) manquante(s) : {', '.join(missing)}.{hint}")

    # -- Fichier .dset ------------------------------------------------------------
    elif suffix == ".dset":
        if source_mode != "dset":
            warnings.append(f"La source {payload.source_name!r} attend un fichier de mode {source_mode!r}, pas .dset.")
        else:
            try:
                from app.main_pipeline_control.step1_data_ingestion.easymorph import (
                    DsetParseError,
                    read_dset,
                )

                df = read_dset(file_path)
                n_rows = len(df)
            except DsetParseError as exc:
                errors.append(f"Fichier .dset illisible : {exc}")
                n_rows = None
            else:
                if n_rows == 0:
                    errors.append("Le fichier .dset est vide (0 ligne de données).")
            readable_errors = [reformulate_sync(e, "validation de fichier source") for e in errors] if errors else errors
            result = ValidateSourceResponse(
                ok=len(errors) == 0,
                errors=readable_errors,
                warnings=warnings,
                sheets_found=[],
                sheets_required=[],
                size_mb=round(size_mb, 2),
                n_rows=n_rows if len(errors) == 0 else None,
            )
            return _record_validation_event(ctx, control_id, payload, result, user or {"full_name": "System"}) if record_history else result

    mapping_errors: list[str] = []
    if control_id == CONTROL_ID and payload.source_name == MAPPING_SOURCE and not errors:
        from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import (
            TranspilationError,
            compile_mapping,
        )

        try:
            source = version.params.data_ingestion.sources[MAPPING_SOURCE]
            frame = read_mapping_source(source, file_path)
            compile_mapping(frame, sheet_name=source.sheet or "Mapping_Categorization_Formula", strict=True)
        except TranspilationError as error:
            mapping_errors.extend(
                f"Mapping invalide : {item['sheet']}!{item['cell']} ({item['formula_type']}, "
                f"position {item['position']}) : {item['message']}"
                for item in error.diagnostics
            )
        except ValueError as error:
            mapping_errors.append(f"Mapping de categorisation invalide : {error}")
        except (OSError, KeyError) as error:
            mapping_errors.append(f"Impossible de lire le mapping de categorisation ({type(error).__name__}).")
    readable_errors = [reformulate_sync(e, "validation de fichier source") for e in errors] if errors else errors
    # Cell diagnostics must not be replaced by a generic AI reformulation.
    readable_errors = readable_errors + mapping_errors
    result = ValidateSourceResponse(
        ok=not readable_errors,
        errors=readable_errors,
        warnings=warnings,
        sheets_found=sheets_found,
        sheets_required=sheets_required,
        size_mb=round(size_mb, 2),
    )
    return _record_validation_event(ctx, control_id, payload, result, user or {"full_name": "System"}) if record_history else result


def _record_validation_event(
    ctx: AppContext, control_id: str, payload: ValidateSourceRequest, result: ValidateSourceResponse, user: dict
) -> ValidateSourceResponse:
    from app.core.migrations.runner import run_migrations

    run_migrations(ctx.db_path)
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="source_validated",
        description="Source validée" if result.ok else "Validation de source refusée",
        result="succeeded" if result.ok else "failed",
        user=user,
        operation_id=f"{control_id}:source:{payload.source_name}:{payload.filename}:{payload.version or 'champion'}",
        control_version=payload.version,
        metadata={"source_name": payload.source_name, "filename": payload.filename, "ok": result.ok},
    )
    conn.commit()
    return result


@router.post("/{control_id}/resolve", response_model=ResolveResponse, status_code=status.HTTP_200_OK)
def resolve_ranges(
    control_id: str, payload: ResolveRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> ResolveResponse:
    """Relance la résolution par agent. **PAYANT** — et CRÉE une nouvelle version.

    Ne réécrit jamais le bloc `resolution` d'une version publiée (§6.2) : une
    exécution journalise `control_version`, et un bloc réécrit après coup ferait
    désigner par ce numéro un contrôle qui n'est plus celui qui a tourné.

    Le plafond de `BUDGET_MAX_EUR_PER_RUN` s'applique ici comme partout ailleurs :
    le hook shell ne voit rien de ce qui passe par HTTP (§13.6).
    """
    # pylint: disable=import-outside-toplevel
    from app.main_pipeline_control.step1_data_ingestion.resolution import ResolutionFailedError, resolve_source

    try:
        version = control_store.read_control(ctx.controls_root, _reference(control_id, payload.version))
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error

    params = version.params
    unknown = set(payload.sources) - set(params.source_names)
    if unknown:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"sources inconnues du contrôle : {sorted(unknown)}")

    confined = confine_sources(dict(payload.sources), ctx.inputs_root)
    document = control_store.read_raw(ctx.controls_root, f"{control_id}@{version.version}")
    # La version créée devient champion et part de la version demandée, pas forcément de la champion : mêmes
    # garde-fous que POST /versions, vérifiés avant tout appel payant au modèle.
    _settings_admin_only(ctx, control_id, user, document.get("reference_tables"))
    _rules_promotion_reserved(ctx, control_id, user, document)
    run_id = f"resolve-{version.version}-{control_id}"
    resolved: dict[str, dict[str, Any]] = {}
    total = 0.0
    try:
        for name, source_path in confined.items():
            outcome = resolve_source(
                Path(source_path),
                name,
                params.data_ingestion.sources[name],
                db_path=ctx.db_path,
                cache_root=ctx.untracked_dir / "cache_llm",
                run_id=run_id,
            )
            document["data_ingestion"]["sources"][name]["resolution"] = outcome.resolution.model_dump(mode="json")
            resolved[name] = {
                "n_rows": outcome.n_rows_read,
                "cached": outcome.cached,
                "rationale": outcome.resolution.rationale,
            }
            total += outcome.cost_eur
    except BudgetExceededError as error:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(error)) from error
    except (ResolutionFailedError, FileNotFoundError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error

    created = control_store.save_version(ctx.controls_root, control_id, document)
    return ResolveResponse(
        control_id=control_id,
        version=created.version,
        cost_eur=round(total, 6),
        sources=resolved,
    )


@router.post("/{control_id}/dry-run", response_model=DryRunResponse, status_code=status.HTTP_200_OK)
def dry_run_route(
    control_id: str, payload: DryRunRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> DryRunResponse:
    return _dry_run(control_id, payload, ctx, user)


def dry_run(control_id: str, payload: DryRunRequest, ctx: Context) -> DryRunResponse:
    return _dry_run(control_id, payload, ctx, {"full_name": "System"}, record_history=False)


def _prepare_request_params(
    params: ControlParams, sources: dict[str, str], rules_source: str | None
) -> tuple[ControlParams, dict[str, str]]:
    try:
        return prepare_execution_params(params, sources, rules_source=rules_source)
    except TypeError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error


def _dry_run(control_id: str, payload: DryRunRequest, ctx: Context, user: dict, *, record_history: bool = True) -> DryRunResponse:
    """Exécution à blanc : lit, transforme, et vérifie ce que le build NE PEUT PAS.

    Les colonnes des règles et les `identity_columns` n'existent qu'APRÈS
    transformation : aucune validation statique ne peut les voir (§6.3). Le dry-run
    force `action=false` — il ne produit ni rapport ni envoi.
    """
    try:
        version = control_store.read_control(ctx.controls_root, _reference(control_id, payload.version))
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error

    if fused_run.is_fused(version.params, payload.sources):
        return _fused_dry_run(control_id, version.params, payload, ctx, user, record_history=record_history)
    base_params = _with_read_options(version.params, payload.source_options) if payload.source_options else version.params
    try:
        params, sources = _prepare_request_params(base_params, dict(payload.sources), payload.rules_source)
        if params.control_id == CONTROL_ID:
            params.data_transformation.params["enable_ai_fallback"] = False
            if params.data_transformation.params["rules_source"] == "inline":
                _categorization_rule_columns(params.data_transformation.params["categorization_rules"])
        check_sources(params, sources)
        validate_static(params)
        frame = _sample(ctx, params, sources, payload.sample_rows)
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error

    columns = [str(c) for c in frame.columns]
    wanted: set[str] = set()
    for rule in params.process_control.rules:
        for condition in rule.conditions:
            wanted.add(condition.column)
            if condition.other_column:
                wanted.add(condition.other_column)
    missing_rules = sorted(name for name in wanted if name not in columns)
    missing_identity = sorted(c for c in params.process_control.identity_columns if c not in columns)
    result = DryRunResponse(
        control_id=params.control_id,
        version=params.version,
        n_rows_sampled=len(frame),
        columns=columns,
        missing_rule_columns=missing_rules,
        missing_identity_columns=missing_identity,
        ok=not missing_rules and not missing_identity,
    )
    from app.core.migrations.runner import run_migrations

    run_migrations(ctx.db_path)
    if record_history:
        _record_dry_run(ctx, control_id, params.version, result, user)
    return result


def _record_dry_run(ctx: AppContext, control_id: str, control_version: str, result: DryRunResponse, user: dict) -> None:
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="dry_run",
        description="Dry-run terminé",
        result="succeeded" if result.ok else "failed",
        user=user,
        operation_id=f"{control_id}:dry-run:{control_version}:{fingerprint(result.model_dump())}",
        control_version=control_version,
        metadata={"ok": result.ok, "sample_rows": result.n_rows_sampled},
    )
    conn.commit()


def _fused_dry_run(
    control_id: str, params: ControlParams, payload: DryRunRequest, ctx: Context, user: dict, *, record_history: bool
) -> DryRunResponse:
    """Exécution à blanc d'un lancement fusionné : celle de l'enrichissement, avec ses seules sources.

    La catégorisation lit la synthèse que l'enrichissement écrira : sans elle, il n'y a rien à échantillonner pour
    la seconde phase. Le lancement est validé comme il le sera (sources des deux phases, règles de l'application).
    """
    try:
        prepared, sources = _prepare_request_params(params, dict(payload.sources), payload.rules_source)
        plan = fused_run.plan(ctx.controls_root, prepared, sources)
        own_options, enrichment_options = _split_read_options(plan.enrichment, payload.source_options)
        if own_options:
            _with_read_options(prepared, own_options)
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    routed = payload.model_copy(
        update={
            "version": plan.enrichment.version,
            "sources": dict(plan.enrichment_sources),
            "rules_source": None,
            "source_options": enrichment_options,
        }
    )
    result = _dry_run(plan.enrichment.control_id, routed, ctx, user, record_history=False)
    if record_history:
        _record_dry_run(ctx, control_id, params.version, result, user)
    return result


def _expand_multisheet_frames(
    params: ControlParams,
    source_path_map: dict[str, str],
    frames: dict[str, pd.DataFrame],
    sample_rows: int,
) -> None:
    """Ajoute les sources virtuelles (onglets supplémentaires) au dict *frames*.

    Reproduit la logique de ``graph/nodes._expand_multisheet_sources`` mais
    travaille directement sur des DataFrames en mémoire (pas de parquet).
    """
    for (control_id, source_name), sheets in MULTISHEET_EXPANSIONS.items():
        if params.control_id != control_id or source_name not in source_path_map:
            continue
        path = Path(source_path_map[source_name])
        available_sheets = pd.ExcelFile(path).sheet_names
        for virtual_name, sheet_name in sheets.items():
            if virtual_name in frames:
                continue
            actual_sheet = sheet_name
            if sheet_name not in available_sheets:
                actual_sheet = SHEET_FALLBACKS.get(sheet_name, sheet_name)
            data = pd.read_excel(
                path,
                sheet_name=actual_sheet,
                header=0,
                dtype=str,
                keep_default_na=False,
            )
            frames[virtual_name] = data.head(sample_rows).reset_index(drop=True)


def _sample(ctx: AppContext, params: ControlParams, sources: dict[str, str], sample_rows: int) -> pd.DataFrame:
    """Lit un ÉCHANTILLON de chaque source, puis transforme.

    L'échantillonnage a lieu après lecture et avant transformation : couper après la
    transformation ferait tourner un dry-run aussi cher qu'une vraie exécution, ce
    qui lui retirerait sa raison d'être.
    """
    confined = confine_sources(sources, ctx.inputs_root)
    frames = {}
    for name, path in confined.items():
        source = params.data_ingestion.sources[name]
        frames[name] = (
            read_mapping_source(source, Path(path))
            if params.control_id == CONTROL_ID and name == MAPPING_SOURCE
            else read_source(name, source, Path(path)).head(sample_rows).reset_index(drop=True)
        )
    _expand_multisheet_frames(params, confined, frames, sample_rows)
    transformation = params.data_transformation
    if params.control_id == CONTROL_ID:
        transformation, _ = freeze_effective_rules(params, frames, {}, persist=lambda _: None)
        transformation.params["enable_ai_fallback"] = False
    result, _ = transform(frames, transformation, transform_root=TRANSFORM_ROOT)
    return result


# -----------------------------------------------------------------------------
# Suggestion de règles via IA
# -----------------------------------------------------------------------------


def _excel_to_text(data: bytes) -> str:
    """Convertit un classeur Excel en texte brut (toutes les feuilles)."""
    from io import BytesIO

    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    lines: list[str] = []
    for sheet in wb.worksheets:
        lines.append(f"=== Feuille : {sheet.title} ===")
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c) if c is not None else "" for c in row]
            if any(c.strip() for c in cells):
                lines.append("\t".join(cells))
    wb.close()
    return "\n".join(lines)


@router.post(
    "/{control_id}/suggest-rules",
    response_model=SuggestRulesResponse,
    status_code=status.HTTP_200_OK,
)
def suggest_rules(
    control_id: str,
    ctx: Context,
    file: UploadFile | None = File(default=None),
    question: str | None = Form(default=None),
    history: str = Form(default="[]"),  # JSON sérialisé
    data_files: list[UploadFile] = File(default=[]),
) -> dict:
    """Analyse un document Excel ou PDF et suggère des règles.

    Flux conversationnel : l'historique est renvoyé à chaque tour.
    Le fichier n'est envoyé qu'au premier tour ; les tours suivants
    peuvent passer history + question sans file (file optionnel).
    """
    import json as _json

    from app.services.ai.rule_suggestion_service import RuleSuggestionService
    from app.services.readers.pdf_reader import PdfReadError, extract_text

    # 1. Lecture du fichier
    data = file.file.read() if file and file.filename else b""
    if data:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix in {".xlsx", ".xlsm"}:
            document_text = _excel_to_text(data)
        elif suffix == ".pdf":
            try:
                document_text = extract_text(data)
            except PdfReadError as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Format non supporté. Utilisez .xlsx, .xlsm ou .pdf",
            )
    else:
        document_text = ""

    # 2. Règles existantes du champion
    existing_rules: list[dict] = []
    try:
        champion_versions = control_store.list_versions(ctx.controls_root, control_id)
        if champion_versions:
            raw_doc = control_store.read_raw(ctx.controls_root, f"{control_id}@{champion_versions[-1]}")
            existing_rules = raw_doc.get("process_control", {}).get("rules", [])
    except Exception:
        pass  # Pas bloquant

    # 2b. Colonnes disponibles depuis la dernière exécution réussie
    available_columns: list[str] = []
    try:
        successful = repository.list_executions(
            ctx.db_path,
            control_id=control_id,
            status=repository.STATUS_SUCCEEDED,
            limit=1,
        )
        logger.info(
            "suggest_rules[%s]: found %d successful execution(s)",
            control_id,
            len(successful),
        )
        if successful:
            last_run = successful[0]
            run_dir = ctx.untracked_dir / "runs" / control_id / str(last_run["run_id"])
            logger.info(
                "suggest_rules[%s]: looking for parquets in %s  (exists=%s)",
                control_id,
                run_dir,
                run_dir.exists(),
            )
            parquets = sorted(run_dir.glob("*_processed_*.parquet"))
            logger.info(
                "suggest_rules[%s]: found %d parquet file(s): %s",
                control_id,
                len(parquets),
                [p.name for p in parquets],
            )
            if parquets:
                available_columns = [str(c) for c in pd.read_parquet(parquets[-1], columns=[]).columns]
        logger.info(
            "suggest_rules[%s]: available_columns (%d cols): %s",
            control_id,
            len(available_columns),
            available_columns,
        )
    except Exception:
        logger.exception("suggest_rules[%s]: failed to read available columns", control_id)

    # 2c. Fallback : mini dry-run sur les fichiers de data/inputs/ (ou data_files uploadés)
    if not available_columns:
        available_columns = _columns_from_sample(
            ctx,
            control_id,
            data_files,
            logger,
        )
        if available_columns is None:
            # Aucun fichier de données trouvé → demander à l'utilisateur
            source_names: list[str] = []
            try:
                described = control_store.describe(ctx.controls_root, control_id)
                source_names = described.get("source_names", [])
            except Exception:
                pass
            return {
                "analysis": (
                    "⚠️ **Fichiers de données requis**\n\n"
                    "Pour vérifier que les règles portent sur des colonnes existantes, "
                    "j'ai besoin des fichiers de données du contrôle. "
                    "Uploadez-les ci-dessous puis relancez l'analyse.\n\n"
                    "Sources attendues : " + (", ".join(f"**{s}**" for s in source_names) if source_names else "*(aucune source déclarée)*")
                ),
                "suggestions": [],
                "needs_data_files": True,
                "expected_sources": [{"source_name": s} for s in source_names],
            }

    # 3. Contexte du contrôle
    control_context = f"Contrôle : {control_id}"

    # 4. Appel LLM
    parsed_history = _json.loads(history)
    svc = RuleSuggestionService()
    try:
        result = svc.suggest(
            document_text=document_text,
            control_context=control_context,
            existing_rules=existing_rules,
            available_columns=available_columns,
            history=parsed_history,
            user_message=question,
        )
    except Exception as exc:
        import requests

        is_ssl_error = isinstance(exc, requests.exceptions.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(exc)
        if is_ssl_error:
            logger.error("suggest_rules[%s]: erreur de certificat SSL lors de l'appel LLM MyCompany : %s", control_id, exc)
            return {
                "analysis": (
                    "⚠️ **Erreur de certificat SSL (passerelle IA MyCompany)**\n\n"
                    "Impossible d'établir une connexion sécurisée avec la passerelle LLM MyCompany : "
                    "le certificat d'autorité racine (CA bundle) est introuvable ou non reconnu.\n\n"
                    "Vérifiez la variable d'environnement `HERMES_LLM_SSL_VERIFY` ou `REQUESTS_CA_BUNDLE` "
                    "(ex: `/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem` sur OpenShift)."
                ),
                "suggestions": [],
            }
        logger.exception("suggest_rules[%s]: erreur lors de l'appel de suggestion de règles", control_id)
        return {
            "analysis": (
                "⚠️ **Erreur lors de l'analyse du document**\n\n"
                "Le service d'assistance IA n'a pas pu traiter la demande. "
                "Veuillez réessayer ultérieurement ou contacter l'administrateur."
            ),
            "suggestions": [],
        }

    # 5. Sanitisation — voir _sanitize_suggestions().
    logger.info(
        "suggest_rules[%s]: calling _sanitize_suggestions with %d available_columns (validation will %s)",
        control_id,
        len(available_columns),
        "RUN" if available_columns else "be SKIPPED — empty list is falsy",
    )
    result, column_issues = _sanitize_suggestions(
        result,
        available_columns=available_columns,
    )

    # 6. Si des colonnes invalides ont été détectées, enrichir la réponse
    #    pour que le chatbot demande des précisions à l'utilisateur.
    if column_issues:
        result["column_issues"] = [
            {
                "rule_name": issue.rule_name,
                "invalid_column": issue.invalid_column,
                "suggestions": issue.closest_matches,
            }
            for issue in column_issues
        ]
        review_lines = [
            "\n\n⚠️ **Colonnes invalides détectées** — les règles suivantes "
            "référencent des colonnes qui n'existent pas dans les données :\n",
        ]
        for issue in column_issues:
            matches_text = ", ".join(f"`{m}`" for m in issue.closest_matches) if issue.closest_matches else "aucune colonne proche trouvée"
            review_lines.append(f"- Règle **`{issue.rule_name}`** : colonne `{issue.invalid_column}` → Colonnes proches : {matches_text}")
        review_lines.append(
            "\nPour chaque règle, indique la colonne correcte "
            "(ex: « `service_attendu` → `service_expected` ») "
            "ou dis « supprimer » pour retirer la règle."
        )
        result["analysis"] = result.get("analysis", "") + "\n".join(review_lines)

    return result


# -----------------------------------------------------------------------------
# Règles de catégorisation — CRUD + toggle
# -----------------------------------------------------------------------------


def _get_cat_rules(doc: dict) -> list[dict]:
    """Extrait les règles de catégorisation du document de contrôle."""
    return ((doc.get("data_transformation") or {}).get("params") or {}).get("categorization_rules", [])


def _set_cat_rules(doc: dict, rules: list[dict]) -> None:
    """Écrit les règles de catégorisation dans le document de contrôle."""
    dt = doc.setdefault("data_transformation", {})
    params = dt.setdefault("params", {})
    params["categorization_rules"] = rules


def _read_champion_doc(ctx: AppContext, control_id: str) -> dict:
    """Lit le document de la version champion."""
    described = control_store.describe(ctx.controls_root, control_id)
    champion = described.get("champion")
    if not champion:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Ce contrôle n'a pas de version champion.")
    try:
        return control_store.read_raw(ctx.controls_root, f"{control_id}@{champion}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error


def _read_rules_doc(ctx: AppContext, control_id: str, version: str | None = None) -> tuple[str, dict]:
    """La version dont les règles sont lues ou modifiées — la champion si aucune n'est demandée — et son document.

    Une modification crée toujours une nouvelle version. Tant qu'elle n'est pas promue, la suivante doit partir
    d'elle (`base_version`), sinon elle repartirait de la champion et perdrait la première.
    """
    if version is None:
        doc = _read_champion_doc(ctx, control_id)
        return control_store.champion_version(ctx.controls_root, control_id) or "", doc
    try:
        return version, control_store.read_raw(ctx.controls_root, f"{control_id}@{version}")
    except control_store.ControlNotFoundError as error:
        raise _not_found(error) from error
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error


def _promotion_reserved(user: Any, make_champion: bool) -> None:
    """Passer des règles en champion est réservé aux managers et aux administrateurs, quelle que soit la route."""
    if make_champion and getattr(user, "role", None) not in (Role.manager, Role.admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul un manager ou un administrateur peut passer des règles en champion.",
        )


def _save_rules(
    ctx: AppContext,
    control_id: str,
    definition: dict[str, Any],
    *,
    make_champion: bool,
    user: Any,
    action: str,
    description: str,
    metadata: dict[str, Any],
) -> ControlVersionResponse:
    """Enregistre une modification des règles de catégorisation : le journal garde qui l'a faite.

    Une promotion laisse en plus sa propre ligne (`champion_changed`, comme `PUT /champion`) : qui a passé des
    règles en champion se lit toujours au même endroit, que la promotion ait eu lieu ici ou depuis les versions.

    La version de départ n'est pas forcément la champion : le paramétrage qu'elle porte reste réservé aux
    administrateurs, comme sur POST /versions.
    """
    _settings_admin_only(ctx, control_id, user, definition.get("reference_tables"))
    created = _save(
        ctx, control_id, definition, make_champion=make_champion, user=user, action=action, description=description, metadata=metadata
    )
    if make_champion and created.is_champion:
        conn = get_connection(ctx.db_path)
        append_event(
            conn,
            control_id=control_id,
            action_type="champion_changed",
            description="Champion modifié",
            result="succeeded",
            user=user,
            operation_id=occurrence_id(control_id, "champion", created.version),
            control_version=created.version,
        )
        conn.commit()
    return created


@router.get("/{control_id}/categorization-rules", response_model=list[dict], status_code=status.HTTP_200_OK)
def get_categorization_rules(control_id: str, ctx: Context, version: str | None = None) -> list[dict]:
    """Retourne les règles de catégorisation de la version champion, ou de la version demandée."""
    _, doc = _read_rules_doc(ctx, control_id, version)
    return _get_cat_rules(doc)


def _activity_run_paths(ctx: AppContext, run: dict[str, Any]) -> dict[str, Path]:
    paths = {}
    for name in ("synthese_od", "synthese_od_q1"):
        raw = (run.get("ingested_paths") or {}).get(name)
        if not raw:
            continue
        try:
            path = confine(ctx.untracked_dir, str(Path(raw).resolve()))
        except PathOutsideScopeError as error:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="chemin hors perimetre") from error
        if path.is_file():
            paths[name] = path
    return paths


@router.post(
    "/{control_id}/categorization-rules/activity",
    response_model=CategorizationRuleActivityResponse,
    status_code=status.HTTP_200_OK,
)
def get_categorization_rule_activity(
    control_id: str,
    ctx: Context,
    body: CategorizationRuleActivityRequest | None = None,
    scope: Scope = Depends(get_scope),
) -> dict[str, Any]:
    """Replay full ingested data in FastAPI's threadpool, without AI or writes."""
    from app.main_pipeline_control.step1_data_ingestion.easymorph import DsetParseError, read_dset
    from app.main_pipeline_control.step2_data_transformation.transform.manual_entries_categorization import apply_rules

    payload = body or CategorizationRuleActivityRequest()
    try:
        validate_identifier(control_id, field="control_id")
        doc = _read_champion_doc(ctx, control_id)
    except CLIENT_ERRORS as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    params = dict((doc.get("data_transformation") or {}).get("params") or {})
    rules = _get_cat_rules(doc) if payload.rules is None else [rule.model_dump() for rule in payload.rules]
    if len({rule["rule_id"] for rule in rules}) != len(rules):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Les rule_id doivent etre uniques.")
    params.update(categorization_rules=rules, enable_ai_fallback=False)
    for name in ("rules_source", "rules_choice_origin", "rules_path", "replay_effective_rules"):
        params.pop(name, None)
    _categorization_rule_columns(rules)

    selected_run = None
    paths: dict[str, Path] = {}
    if payload.run_id is not None:
        selected_run = repository.get_execution(ctx.db_path, payload.run_id)
        ensure_in_scope(selected_run, scope, ctx.controls_root, db_path=ctx.db_path)
        assert selected_run is not None
        if selected_run["control_id"] != control_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution introuvable pour ce controle.")
        paths = _activity_run_paths(ctx, selected_run)
        if "synthese_od" not in paths:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Donnees synthese_od absentes ou parquet non indexe pour ce run."
            )
    else:
        offset = 0
        while True:
            runs = repository.list_executions(ctx.db_path, control_id=control_id, limit=100, offset=offset)
            for run in runs:
                if run["control_id"] != control_id or not is_run_in_scope(run, scope, ctx.controls_root, db_path=ctx.db_path):
                    continue
                paths = _activity_run_paths(ctx, run)
                if "synthese_od" in paths:
                    ensure_in_scope(run, scope, ctx.controls_root, db_path=ctx.db_path)
                    selected_run = run
                    break
            if selected_run is not None or len(runs) < 100:
                break
            offset += len(runs)

    filename = None
    try:
        if selected_run is not None:
            sources = {name: pd.read_parquet(path) for name, path in paths.items()}
        else:
            candidates = (
                [
                    path
                    for path in ctx.inputs_root.iterdir()
                    if path.is_file() and path.suffix.lower() in {".csv", ".xlsx", ".xlsm", ".dset"}
                ]
                if ctx.inputs_root.is_dir()
                else []
            )
            if not candidates:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Aucune donnee disponible pour analyser l'activite des regles."
                )
            latest = confine(ctx.inputs_root, max(candidates, key=lambda path: path.stat().st_mtime).name)
            filename = latest.name
            source_doc = ((doc.get("data_ingestion") or {}).get("sources") or {}).get("synthese_od") or {}
            if latest.suffix.lower() == ".csv":
                frame = pd.read_csv(
                    latest,
                    sep=source_doc.get("separator", ","),
                    encoding=source_doc.get("encoding", "utf-8-sig"),
                    dtype=str,
                    keep_default_na=False,
                )
            elif latest.suffix.lower() == ".dset":
                frame = read_dset(latest)
            else:
                frame = pd.read_excel(latest, dtype=str)
            sources = {"synthese_od": frame}
        _, stats = apply_rules(sources, **params)
    except PathOutsideScopeError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="chemin hors perimetre") from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Donnees absentes du disque pour cette analyse.") from error
    except (ValueError, OSError, DsetParseError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    return {
        "rule_activity": stats["campaign_summary"]["rule_activity"],
        "campaign_summary": stats["campaign_summary"],
        "run_id": selected_run["run_id"] if selected_run is not None else None,
        "file": filename,
        "total_rows": len(sources["synthese_od"]),
        "rules_source": "inline",
        "choice_origin": "draft_preview",
    }


def _compile_categorization_import(
    ctx: AppContext, control_id: str, payload: ImportCategorizationMappingRequest
) -> tuple[str | None, dict[str, Any], dict[str, Any]]:
    """Champion, its document, and the rules of the uploaded mapping read with the champion's reading settings.

    A workbook exported from the rules page is read with the layout of the export, whatever the champion declares.
    The result also carries what the import would save (`result`, `diff`, `result_digest`) for the requested mode,
    and the version an exported workbook comes from (`source_version`).
    """
    if control_id != CONTROL_ID:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Seul le contrôle de catégorisation importe un fichier de mapping.",
        )
    doc = _read_champion_doc(ctx, control_id)
    try:
        path = confine(ctx.inputs_root, payload.filename)
    except (PathOutsideScopeError, InvalidIdentifierError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Nom de fichier {payload.filename!r} invalide.") from error
    if not path.is_file():
        raise _not_found(FileNotFoundError(f"Fichier {payload.filename!r} introuvable dans data/inputs/."))
    declared = ((doc.get("data_ingestion") or {}).get("sources") or {}).get(MAPPING_SOURCE)
    exported = categorization_rules_import.read_export_info(path)
    source = (
        SourceParams.model_validate(declared) if declared and exported is None else categorization_rules_import.default_mapping_source(path)
    )
    try:
        compiled = categorization_rules_import.compile_mapping_file(path, source)
        plan = categorization_rules_import.plan_import(
            _get_cat_rules(doc), compiled["rules"], numbers=compiled["numbers"], statuses=compiled["statuses"], mode=payload.mode
        )
        categorization_rules_import.validate_inline_rules(plan["rules"])
    except categorization_rules_import.MappingImportError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"message": str(error), "diagnostics": error.diagnostics}
        ) from error
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    compiled["result"] = plan["rules"]
    compiled["diff"] = plan["diff"]
    compiled["result_digest"] = categorization_rules_import.rules_digest(plan["rules"])
    # Version an exported workbook says it comes from; None for a mapping of the business.
    compiled["source_version"] = (str(exported.get("version") or "") or None) if exported else None
    return control_store.champion_version(ctx.controls_root, control_id), doc, compiled


@router.post(
    "/{control_id}/categorization-rules/import/preview",
    response_model=CategorizationImportPreview,
    status_code=status.HTTP_200_OK,
)
def preview_categorization_import(
    control_id: str, payload: ImportCategorizationMappingRequest, ctx: Context
) -> CategorizationImportPreview:
    """Rules an uploaded mapping file would give (replacing the champion's or merged into them) and their
    difference with the champion. Saves nothing."""
    champion, _, compiled = _compile_categorization_import(ctx, control_id, payload)
    source_version = compiled["source_version"]
    return CategorizationImportPreview(
        filename=payload.filename,
        champion=champion,
        rule_count=len(compiled["rules"]),
        rules_digest=compiled["result_digest"],
        rules=compiled["result"],
        diff=compiled["diff"],
        macro_categories=compiled["macro_categories"],
        criteria_columns=compiled["criteria_columns"],
        mode=payload.mode,
        result_count=len(compiled["result"]),
        source_version=source_version,
        source_outdated=source_version is not None and source_version != champion,
    )


@router.post(
    "/{control_id}/categorization-rules/import",
    response_model=ControlVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def import_categorization_rules(
    control_id: str,
    payload: ImportCategorizationMappingRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
) -> ControlVersionResponse:
    """The rules of the mapping file become a new version (inline rules); runs use the champion's rules.

    The rules saved are the ones of the preview (`rules_digest`), compiled again from the file on the server.
    Promoting them is reserved to managers and administrators.
    """
    if payload.make_champion and getattr(user, "role", None) not in (Role.manager, Role.admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul un manager ou un administrateur peut promouvoir les règles importées.",
        )
    champion, doc, compiled = _compile_categorization_import(ctx, control_id, payload)
    # The digest is the one of the result: another file, another mode or other rules in the application since the
    # preview all give another result.
    if payload.rules_digest != compiled["result_digest"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Le fichier ne donne plus les règles de l'aperçu : relancez l'aperçu avant d'importer.",
        )
    diff = compiled["diff"]
    return _save_rules(
        ctx,
        control_id,
        categorization_rules_import.imported_definition(doc, compiled["result"]),
        make_champion=payload.make_champion,
        user=user,
        action="categorization_rules_imported",
        description=f"Règles de catégorisation importées depuis {payload.filename}",
        metadata={
            "filename": payload.filename,
            "rules_digest": compiled["result_digest"],
            "rule_count": len(compiled["rules"]),
            "previous_champion": champion,
            "added": len(diff["added"]),
            "changed": len(diff["changed"]),
            "removed": len(diff["removed"]),
            "mode": payload.mode,
            "kept": diff["kept"],
            "result_count": len(compiled["result"]),
            "source_version": compiled["source_version"],
        },
    )


@router.post("/{control_id}/categorization-rules/export", status_code=status.HTTP_200_OK, response_class=Response)
def export_categorization_rules(control_id: str, ctx: Context, body: ExportCategorizationRulesRequest | None = None) -> Response:
    """The champion's rules (all of them, or the numbers of `rule_ids`) as a workbook the import reads back.

    The workbook carries the two formulas of each rule, its number and its status, and the version it comes from.
    `version` exports the rules of another version: the one being worked on, before it is promoted.
    """
    if control_id != CONTROL_ID:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Seul le contrôle de catégorisation exporte ses règles.",
        )
    version, document = _read_rules_doc(ctx, control_id, body.version if body is not None else None)
    rules = _get_cat_rules(document)
    selected = rules
    if body is not None and body.rule_ids is not None:
        wanted = set(body.rule_ids)
        unknown = sorted(wanted - {rule["rule_id"] for rule in rules})
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Règle(s) absente(s) de la version {version} : {', '.join(map(str, unknown))}. Rechargez la page.",
            )
        selected = [rule for rule in rules if rule["rule_id"] in wanted]
    if not selected:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Aucune règle à exporter.")
    try:
        content = categorization_rules_export.export_workbook(selected, control_id=control_id, version=version, total_rules=len(rules))
    except categorization_rules_export.RuleNotExportableError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    filename = f"regles_categorisation_{version}_{datetime.now():%Y%m%d_%H%M}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _formula_control(control_id: str) -> None:
    if control_id != CONTROL_ID:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Seul le contrôle de catégorisation a des règles écrites en formules.",
        )


def _last_run_columns(ctx: AppContext, control_id: str, scope: Scope) -> tuple[str | None, set[str]]:
    """Colonnes des données de la dernière exécution lisible par l'utilisateur.

    Seul le schéma du parquet est lu, jamais les lignes : ouvrir la fenêtre d'une règle ne charge aucune donnée.
    """
    from pyarrow import parquet

    for run in repository.list_executions(ctx.db_path, control_id=control_id, limit=20):
        if run["control_id"] != control_id or not is_run_in_scope(run, scope, ctx.controls_root, db_path=ctx.db_path):
            continue
        try:
            path = _activity_run_paths(ctx, run).get("synthese_od")
            if path is None:
                continue
            names = parquet.read_schema(path).names
        except (HTTPException, OSError, ValueError):
            continue
        return run["run_id"], {name for name in names if not name.startswith("__index_level_")}
    return None, set()


@router.get(
    "/{control_id}/categorization-rules/formula/columns",
    response_model=RuleFormulaColumns,
    status_code=status.HTTP_200_OK,
)
def rule_formula_columns(
    control_id: str, ctx: Context, version: str | None = None, scope: Scope = Depends(get_scope)
) -> RuleFormulaColumns:
    """Colonnes proposées pendant la saisie d'une formule : celles des règles et celles des dernières données."""
    _formula_control(control_id)
    _, doc = _read_rules_doc(ctx, control_id, version)
    try:
        rule_columns = _categorization_rule_columns(_get_cat_rules(doc))
    except ValueError:
        # Une règle illisible ne doit pas priver les autres de leurs propositions.
        rule_columns = set()
    run_id, data_columns = _last_run_columns(ctx, control_id, scope)
    return RuleFormulaColumns(
        columns=sorted(rule_columns | data_columns | set(categorization_rule_editor.CATEGORY_COLUMNS)),
        data_columns=sorted(data_columns),
        run_id=run_id,
    )


@router.post(
    "/{control_id}/categorization-rules/formula/check",
    response_model=RuleFormulaCheck,
    status_code=status.HTTP_200_OK,
)
def check_rule_formula(control_id: str, payload: RuleFormulaRequest) -> RuleFormulaCheck:
    """Ce que donnent les deux formules d'une règle, pendant leur saisie. Une formule fausse répond 200, avec ses
    erreurs : c'est la réponse attendue. Rien n'est enregistré."""
    _formula_control(control_id)
    return RuleFormulaCheck(
        **categorization_rule_editor.check(payload.macro_formula, payload.submacro_formula, rule_id=payload.rule_id or 1, lang=payload.lang)
    )


@router.post(
    "/{control_id}/categorization-rules/formula/assist",
    response_model=RuleFormulaAssistance,
    status_code=status.HTTP_200_OK,
)
def assist_rule_formula(
    control_id: str, payload: RuleFormulaAssistRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> RuleFormulaAssistance:
    """Explication et proposition de l'IA pour une formule qui ne compile pas, à la demande.

    L'IA n'est pas appelée pour une formule valide. Sa proposition n'est jamais enregistrée : l'utilisateur la
    reprend ou non, et seul le compilateur dit si elle est valide. Le journal garde la demande, pas la formule.
    """
    _formula_control(control_id)
    formulas = (payload.formula, None) if payload.dimension == "macro" else (None, payload.formula)
    # The model reads the compiler's own wording.
    diagnostics = categorization_rule_editor.compile_rule(*formulas, lang="en")["diagnostics"]
    if not diagnostics:
        return RuleFormulaAssistance(status="formula_valid", explanation="La formule est valide : il n'y a rien à corriger.")
    found = diagnostics[0]
    if found["kind"] == "missing":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="La formule est vide.")
    response = MappingAssistance(enabled=settings.hermes_llm_enabled, model_factory=build_chat_model).explain(
        [
            {
                "diagnostic_id": "rule-editor",
                "original_formula": payload.formula,
                "message": found["message"],
                "dimension": payload.dimension,
                "kind": found["kind"],
                "position": found["position"],
            }
        ]
    )
    result = response["results"][0]
    conn = get_connection(ctx.db_path)
    append_event(
        conn,
        control_id=control_id,
        action_type="mapping_assistance",
        description="Assistance IA à l'écriture d'une règle ; rien n'est enregistré",
        result="completed",
        user=user,
        metadata={
            "model": response["model"],
            "source": "rule_editor",
            "dimension": payload.dimension,
            "statuses": [result["status"]],
        },
    )
    conn.commit()
    return RuleFormulaAssistance(
        status=result["status"],
        explanation=result["explanation"],
        suggested_formula=result["suggested_formula"],
        warnings=result["warnings"],
        model=response["model"],
    )


@router.post(
    "/{control_id}/categorization-rules/formula",
    response_model=RuleFormulaSaved,
    status_code=status.HTTP_201_CREATED,
)
def save_rule_formula(
    control_id: str, payload: SaveRuleFormulaRequest, ctx: Context, user: Annotated[dict, Depends(get_current_user)]
) -> RuleFormulaSaved:
    """Enregistre une règle écrite en formules dans une NOUVELLE version, qui n'est pas promue par défaut.

    Les formules sont compilées comme une ligne du fichier de mapping. La version part de `base_version` (la
    champion si absent). La promotion est réservée aux managers et aux administrateurs ; le journal garde qui a
    enregistré la règle et, à part, qui l'a passée en champion.
    """
    _formula_control(control_id)
    _promotion_reserved(user, payload.make_champion)
    base, doc = _read_rules_doc(ctx, control_id, payload.base_version)
    rules = _get_cat_rules(doc)
    if payload.rule_id is None and not payload.create:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Indiquer le numéro de la règle à modifier.")
    rule_id = payload.rule_id if payload.rule_id is not None else categorization_rule_editor.next_rule_id(rules)
    checked = categorization_rule_editor.check(
        payload.macro_formula, payload.submacro_formula, rule_id=rule_id, enabled=payload.enabled, lang=payload.lang
    )
    if not checked["valid"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"message": "Les formules de la règle ne sont pas valides.", "diagnostics": checked["diagnostics"]},
        )
    try:
        result = categorization_rule_editor.put_rule(rules, checked["rule"], create=payload.create)
        categorization_rules_import.validate_inline_rules(result)
    except categorization_rule_editor.RuleNumberTakenError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except categorization_rule_editor.RuleMissingError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Règle de catégorisation {rule_id} introuvable dans la version {base}."
        ) from error
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    _set_cat_rules(doc, result)
    created = _save_rules(
        ctx,
        control_id,
        doc,
        make_champion=payload.make_champion,
        user=user,
        action="categorization_rule_saved",
        description=f"Règle de catégorisation {rule_id} {'créée' if payload.create else 'modifiée'}",
        metadata={
            "rule_id": rule_id,
            "created": payload.create,
            "enabled": payload.enabled,
            "base_version": base,
            "macro_category": checked["macro_category"],
            "submacro_category": checked["submacro_category"],
            "promoted": payload.make_champion,
        },
    )
    return RuleFormulaSaved(control_id=created.control_id, version=created.version, is_champion=created.is_champion, rule_id=rule_id)


@router.get(
    "/{control_id}/categorization-rules/{rule_id}/formula",
    response_model=RuleFormulaOpened,
    status_code=status.HTTP_200_OK,
)
def open_rule_formula(
    control_id: str, rule_id: int, ctx: Context, version: str | None = None, lang: Literal["fr", "en"] = "fr"
) -> RuleFormulaOpened:
    """Une règle de la version champion (ou de la version demandée), rouverte sous forme de formules."""
    _formula_control(control_id)
    base, doc = _read_rules_doc(ctx, control_id, version)
    rule = next((item for item in _get_cat_rules(doc) if item.get("rule_id") == rule_id), None)
    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Règle de catégorisation {rule_id} introuvable dans la version {base}."
        )
    return RuleFormulaOpened(**categorization_rule_editor.open_rule(rule, lang))


@router.post(
    "/{control_id}/toggle-categorization-rules",
    response_model=ControlVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def toggle_categorization_rules(
    control_id: str,
    body: ToggleCategorizationRulesRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
) -> ControlVersionResponse:
    """Active/désactive des règles de catégorisation → crée vN+1.

    La promotion est réservée aux managers et aux administrateurs ; le journal garde qui a changé quoi.
    """
    _promotion_reserved(user, body.make_champion)
    base, doc = _read_rules_doc(ctx, control_id, body.base_version)
    rules = _get_cat_rules(doc)
    enabled_ids = set(body.enabled_rule_ids)
    before = {rule["rule_id"] for rule in rules if rule.get("enabled", True) is not False}
    for rule in rules:
        rule["enabled"] = rule["rule_id"] in enabled_ids
    after = {rule["rule_id"] for rule in rules if rule["enabled"]}
    _set_cat_rules(doc, rules)
    return _save_rules(
        ctx,
        control_id,
        doc,
        make_champion=body.make_champion,
        user=user,
        action="categorization_rules_toggled",
        description="Règles de catégorisation activées ou désactivées",
        metadata={
            "base_version": base,
            "enabled": sorted(after - before),
            "disabled": sorted(before - after),
            "promoted": body.make_champion,
        },
    )


@router.post(
    "/{control_id}/upsert-categorization-rule",
    response_model=ControlVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def upsert_categorization_rule(
    control_id: str,
    body: UpsertCategorizationRuleRequest,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
) -> ControlVersionResponse:
    """Ajoute ou met à jour une règle de catégorisation → crée vN+1.

    Si rule_id existe déjà dans les règles, la règle est remplacée (update).
    Sinon, la règle est ajoutée à la fin (add).
    La promotion est réservée aux managers et aux administrateurs ; le journal garde qui a enregistré la règle.
    """
    _promotion_reserved(user, body.make_champion)
    base, doc = _read_rules_doc(ctx, control_id, body.base_version)
    rules = _get_cat_rules(doc)
    new_rule = body.rule.model_dump()
    # Replace if exists, else append
    idx = next((i for i, r in enumerate(rules) if r.get("rule_id") == new_rule["rule_id"]), None)
    if idx is not None:
        rules[idx] = new_rule
    else:
        rules.append(new_rule)
    _set_cat_rules(doc, rules)
    return _save_rules(
        ctx,
        control_id,
        doc,
        make_champion=body.make_champion,
        user=user,
        action="categorization_rule_saved",
        description=f"Règle de catégorisation {new_rule['rule_id']} {'modifiée' if idx is not None else 'créée'}",
        metadata={
            "rule_id": new_rule["rule_id"],
            "created": idx is None,
            "enabled": new_rule.get("enabled", True) is not False,
            "base_version": base,
            "macro_category": new_rule.get("macro_category"),
            "submacro_category": new_rule.get("submacro_category"),
            "promoted": body.make_champion,
        },
    )


@router.delete(
    "/{control_id}/categorization-rules/{rule_id}",
    response_model=ControlVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def delete_categorization_rule(
    control_id: str,
    rule_id: int,
    ctx: Context,
    user: Annotated[dict, Depends(get_current_user)],
    make_champion: bool = False,
    base_version: str | None = None,
) -> ControlVersionResponse:
    """Supprime une règle de catégorisation par son rule_id → crée vN+1.

    La promotion est réservée aux managers et aux administrateurs ; le journal garde qui a supprimé la règle.
    """
    _promotion_reserved(user, make_champion)
    base, doc = _read_rules_doc(ctx, control_id, base_version)
    rules = _get_cat_rules(doc)
    original_count = len(rules)
    rules = [r for r in rules if r.get("rule_id") != rule_id]
    if len(rules) == original_count:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Règle de catégorisation {rule_id} introuvable.",
        )
    _set_cat_rules(doc, rules)
    return _save_rules(
        ctx,
        control_id,
        doc,
        make_champion=make_champion,
        user=user,
        action="categorization_rule_deleted",
        description=f"Règle de catégorisation {rule_id} supprimée",
        metadata={"rule_id": rule_id, "base_version": base, "promoted": make_champion},
    )


@router.post(
    "/{control_id}/validate-categorization-rules",
    response_model=ColumnsValidationResponse,
    status_code=status.HTTP_200_OK,
)
def validate_categorization_rules(
    control_id: str,
    ctx: Context,
    version: str | None = None,
) -> ColumnsValidationResponse:
    """Confronte les colonnes des règles avec celles du dernier fichier OD uploadé.

    Si un fichier OD est disponible dans data/inputs/, exécute un dry-run sur les
    1 000 premières lignes et retourne les statistiques de couverture.
    `version` : les règles d'une autre version que la champion (celle en cours de modification).
    """
    _, doc = _read_rules_doc(ctx, control_id, version)
    rules = _get_cat_rules(doc)
    params_doc = (doc.get("data_transformation") or {}).get("params") or {}
    default_category: str = params_doc.get("default_category", "Missing")
    try:
        reevaluate_preexisting = resolve_manual_entries_reevaluation(params_doc.get("reevaluate_preexisting"))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    q1_key_columns: list[str] | None = params_doc.get("q1_key_columns")
    source_doc = ((doc.get("data_ingestion") or {}).get("sources") or {}).get("synthese_od") or {}
    csv_separator = source_doc.get("separator", ",")
    csv_encoding = source_doc.get("encoding", "utf-8-sig")

    # Extraire les colonnes référencées dans les règles
    try:
        rule_columns = _categorization_rule_columns(rules)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error

    # Lire les colonnes du dernier fichier OD dans data/inputs/
    od_columns: set[str] = _get_last_od_columns(ctx.inputs_root, csv_separator, csv_encoding)

    # Dry-run optionnel (best-effort — jamais bloquant)
    dry_run: CategorizationDryRunStats | None
    sample_rows: list[dict[str, str]]
    dry_run, sample_rows = _categorization_dry_run_with_sample(
        ctx.inputs_root,
        rules,
        default_category,
        rule_columns,
        csv_separator,
        csv_encoding,
        reevaluate_preexisting=reevaluate_preexisting,
        q1_key_columns=q1_key_columns,
    )

    return ColumnsValidationResponse(
        rule_columns=sorted(rule_columns),
        od_columns=sorted(od_columns),
        columns_ok=sorted(rule_columns & od_columns),
        columns_missing=sorted(rule_columns - od_columns),
        columns_unused=sorted(od_columns - rule_columns),
        dry_run=dry_run,
        sample_rows=sample_rows,
    )


def _expression_columns(ast: dict[str, Any]) -> set[str]:
    validate_expression(ast)
    columns: set[str] = set()
    pending: list[Any] = [ast]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if node.get("type") == "column":
                columns.add(node["value"])
            else:
                pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    return columns


def _categorization_rule_columns(rules: list[dict]) -> set[str]:
    columns: set[str] = set()
    for rule in rules:
        try:
            parsed = CategorizationRule.model_validate(rule)
            for group in (parsed.conditions, parsed.macro_conditions, parsed.submacro_conditions):
                for condition in group:
                    if isinstance(condition, CategorizationExpressionCondition):
                        columns.update(_expression_columns(condition.expression))
                    else:
                        columns.add(condition.column)
            if parsed.submacro_category.startswith("{expression_v1:"):
                columns.update(_expression_columns(json.loads(parsed.submacro_category[len("{expression_v1:") : -1])))
            elif parsed.submacro_category.startswith("{dynamic:"):
                columns.update(re.findall(r"\[([^\]]+)\]", parsed.submacro_category))
            for ast in (parsed.macro_assignment_expression, parsed.submacro_assignment_expression):
                if ast is not None:
                    columns.update(_expression_columns(ast))
        except ValueError as error:
            raise ValueError(f"Categorization rule {rule.get('rule_id', '?')}: {error}") from error
    return columns


_DRY_RUN_SAMPLE = 1_000


def _categorization_dry_run_with_sample(
    inputs_root: Path,
    rules: list[dict],
    default_category: str = "Missing",
    rule_columns: set[str] | None = None,
    csv_separator: str = ",",
    csv_encoding: str = "utf-8-sig",
    reevaluate_preexisting: bool | None = None,
    q1_key_columns: list[str] | None = None,
) -> tuple[CategorizationDryRunStats | None, list[dict[str, str]]]:
    """Applique les règles sur un échantillon et retourne (stats, sample_rows).

    - stats       : couverture sur les N premières lignes (None si pas de fichier)
    - sample_rows : les N lignes restreintes aux colonnes utilisées par les règles,
                    sérialisées en dict[str, str] pour être envoyées au front et
                    permettre un recalcul live à chaque toggle sans appel API.

    With reevaluation, matched/coverage include retained preexisting macros,
    not only rule matches. AI is always disabled for this preview.
    """
    reevaluate_preexisting = resolve_manual_entries_reevaluation(reevaluate_preexisting)
    if not inputs_root.is_dir():
        return None, []
    candidates = sorted(
        (p for p in inputs_root.iterdir() if p.is_file() and p.suffix.lower() in {".csv", ".xlsx", ".xlsm"}),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return None, []
    latest = candidates[0]
    try:
        suffix = latest.suffix.lower()
        if suffix == ".csv":
            df = pd.read_csv(
                latest,
                sep=csv_separator,
                nrows=_DRY_RUN_SAMPLE,
                dtype=str,
                encoding=csv_encoding,
                keep_default_na=False,
            )
        else:
            df = pd.read_excel(latest, nrows=_DRY_RUN_SAMPLE, dtype=str)
    except Exception:  # noqa: BLE001
        logger.warning("_categorization_dry_run_with_sample: cannot read %s", latest)
        return None, []

    # Construire sample_rows : garder uniquement les colonnes des règles présentes dans df
    keep_cols = sorted((rule_columns or set()) & set(str(c) for c in df.columns))
    sample_df = df[keep_cols] if keep_cols else df.iloc[:, :0]
    sample_rows: list[dict[str, str]] = [
        {str(k): ("" if pd.isna(v) else str(v)) for k, v in row.items()} for row in sample_df.to_dict(orient="records")
    ]

    # Appliquer les règles (enabled uniquement) pour calculer les stats initiales
    from app.main_pipeline_control.step2_data_transformation.transform.manual_entries_categorization import (
        apply_rules,
    )

    enabled_rules = [r for r in rules if r.get("enabled", True)]
    if not enabled_rules and not reevaluate_preexisting:
        stats = CategorizationDryRunStats(
            sample_size=len(df),
            matched=0,
            missing_count=len(df),
            conflicts=0,
            coverage_pct=0.0,
            by_macro={default_category: len(df)},
        )
        return stats, sample_rows

    try:
        result_df, _ = apply_rules(
            {"synthese_od": df},
            categorization_rules=enabled_rules,
            default_category=default_category,
            reevaluate_preexisting=reevaluate_preexisting,
            q1_key_columns=q1_key_columns,
            enable_ai_fallback=False,
        )
    except Exception:
        logger.warning("_categorization_dry_run_with_sample: apply_rules failed", exc_info=True)
        return None, sample_rows

    total = len(result_df)
    matched = int((result_df["macro_category"] != default_category).sum())
    missing_count = total - matched
    conflicts = int(result_df.get("rule_conflict", pd.Series([False] * total)).sum())
    coverage_pct = round(matched / total * 100, 1) if total > 0 else 0.0
    by_macro = {str(k): int(v) for k, v in result_df["macro_category"].value_counts().to_dict().items()}

    stats = CategorizationDryRunStats(
        sample_size=total,
        matched=matched,
        missing_count=missing_count,
        conflicts=conflicts,
        coverage_pct=coverage_pct,
        by_macro=by_macro,
    )
    return stats, sample_rows


def _get_last_od_columns(inputs_root: Path, csv_separator: str = ",", csv_encoding: str = "utf-8-sig") -> set[str]:
    """Lit les colonnes du fichier OD le plus récent dans data/inputs/."""
    if not inputs_root.is_dir():
        return set()
    candidates = sorted(
        (p for p in inputs_root.iterdir() if p.is_file() and p.suffix.lower() in {".csv", ".xlsx", ".xlsm", ".dset"}),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return set()
    latest = candidates[0]
    try:
        suffix = latest.suffix.lower()
        if suffix == ".csv":
            df = pd.read_csv(latest, sep=csv_separator, nrows=0, dtype=str, encoding=csv_encoding)
        elif suffix in {".xlsx", ".xlsm"}:
            df = pd.read_excel(latest, nrows=0, dtype=str)
        elif suffix == ".dset":
            from app.main_pipeline_control.step1_data_ingestion.easymorph import read_dset

            df = read_dset(latest)
        else:
            return set()
        return set(str(c) for c in df.columns)
    except Exception:  # noqa: BLE001
        logger.warning("_get_last_od_columns: cannot read %s", latest)
        return set()


# -----------------------------------------------------------------------------
# Helpers — colonnes depuis mini dry-run
# -----------------------------------------------------------------------------


def _columns_from_sample(
    ctx: AppContext,
    control_id: str,
    data_files: list[UploadFile],
    _logger: logging.Logger,
) -> list[str] | None:
    """Tente un mini dry-run (5 lignes) pour obtenir les colonnes post-transformation.

    1. Lit le contrôle champion pour obtenir les ControlParams.
    2. Cherche les fichiers : d'abord dans data_files (uploadés dans ce request),
       puis dans data/inputs/.
    3. Exécute _sample() pour lire + transformer un échantillon.
    4. Retourne les noms de colonnes, ou None si les fichiers sont introuvables.
    """
    try:
        version = control_store.read_control(ctx.controls_root, control_id)
    except Exception:
        _logger.info("_columns_from_sample[%s]: cannot read control", control_id)
        return None

    params = version.params
    expected_sources = set(params.source_names)

    # --- Sauvegarder les data_files uploadés dans un dossier temporaire ---
    import shutil
    import tempfile

    tmp_dir: Path | None = None
    uploaded_names: dict[str, str] = {}
    for uf in data_files or []:
        if uf.filename and uf.size and uf.size > 0:
            if tmp_dir is None:
                tmp_dir = Path(tempfile.mkdtemp(prefix="hermes_suggest_"))
            # Confinement : ne conserver que le basename pour empêcher
            # un nom multipart contenant « ../ » d'écrire hors du tmp_dir.
            safe_name = Path(uf.filename).name
            if not safe_name or safe_name in {".", ".."}:
                continue
            dest = tmp_dir / safe_name
            # Vérification de résolution : le chemin résolu doit rester sous tmp_dir
            if not dest.resolve().is_relative_to(tmp_dir.resolve()):
                continue
            content = uf.file.read()
            dest.write_bytes(content)
            uf.file.seek(0)
            uploaded_names[safe_name] = str(dest)

    try:
        # --- Construire le mapping source_name → fichier ---
        sources_map: dict[str, str] = {}

        if uploaded_names:
            # Heuristique : si une seule source et un seul fichier, associer directement.
            # Sinon, essayer de matcher par nom.
            if len(expected_sources) == 1 and len(uploaded_names) == 1:
                sole_source = next(iter(expected_sources))
                sole_file = next(iter(uploaded_names.values()))
                sources_map[sole_source] = sole_file
            else:
                for source_name in expected_sources:
                    for fname, fpath in uploaded_names.items():
                        if source_name.lower() in fname.lower():
                            sources_map[source_name] = fpath
                            break

        # Compléter avec les fichiers de data/inputs/ si besoin
        if len(sources_map) < len(expected_sources) and ctx.inputs_root.is_dir():
            available_files = sorted(
                (p for p in ctx.inputs_root.iterdir() if p.is_file() and p.suffix.lower() in {".xlsx", ".xlsm", ".csv", ".dset"}),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for source_name in expected_sources - set(sources_map):
                # Chercher un fichier dont le nom contient le source_name
                for candidate in available_files:
                    if source_name.lower() in candidate.stem.lower():
                        sources_map[source_name] = candidate.name
                        break
                else:
                    # Pas de match par nom → prendre le fichier le plus récent non utilisé
                    used_paths = set(sources_map.values())
                    for candidate in available_files:
                        if candidate.name not in used_paths and str(candidate) not in used_paths:
                            sources_map[source_name] = candidate.name
                            break

        if set(sources_map) != expected_sources:
            _logger.info(
                "_columns_from_sample[%s]: missing data files — have %s, need %s",
                control_id,
                sorted(sources_map),
                sorted(expected_sources),
            )
            return None

        _logger.info(
            "_columns_from_sample[%s]: running mini sample with sources=%s",
            control_id,
            sources_map,
        )
        # For uploaded files, use the tmp_dir path directly (not confined)
        # For inputs_root files, use _sample which calls confine_sources
        if tmp_dir and all(v.startswith(str(tmp_dir)) for v in sources_map.values()):
            # All files from upload — read directly without confine
            frames = {
                name: read_source(name, params.data_ingestion.sources[name], Path(path)).head(5).reset_index(drop=True)
                for name, path in sources_map.items()
            }
            _expand_multisheet_frames(params, sources_map, frames, sample_rows=5)
            result, _ = transform(frames, params.data_transformation, transform_root=TRANSFORM_ROOT)
        else:
            result = _sample(ctx, params, sources_map, sample_rows=5)

        columns = [str(c) for c in result.columns]
        _logger.info(
            "_columns_from_sample[%s]: got %d columns: %s",
            control_id,
            len(columns),
            columns,
        )
        return columns

    except Exception:
        _logger.warning(
            "_columns_from_sample[%s]: sample failed",
            control_id,
            exc_info=True,
        )
        return None
    finally:
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


# -----------------------------------------------------------------------------
# Helpers — sanitisation des suggestions LLM
# -----------------------------------------------------------------------------


@dataclass
class ColumnIssue:
    """Une colonne référencée par le LLM mais absente des données."""

    rule_name: str
    invalid_column: str
    closest_matches: list[str] = dc_field(default_factory=list)


_OP_ALIASES: dict[str, str] = {
    "is_not_null": "not_null",
    "matches_regex": "matches",
}
_INVALID_OPS: set[str] = {"ends_with", "not_contains"}
_ALLOWED_CONDITION_KEYS: set[str] = {"column", "op", "value", "other_column"}
_SCALAR_TO_CROSS: dict[str, str] = {
    "eq": "col_eq",
    "lt": "col_lt",
    "gt": "col_gt",
}
_CROSS_OPS: set[str] = {"col_eq", "col_lt", "col_gt"}


def _sanitize_suggestions(
    result: dict,
    available_columns: list[str] | None = None,
) -> tuple[dict, list[ColumnIssue]]:
    """Nettoie les conditions générées par le LLM.

    • Remappe les alias d'opérateurs (``is_not_null`` → ``not_null``).
    • Supprime les opérateurs inconnus du moteur (``ends_with``…).
    • Corrige le cas où le LLM utilise un opérateur scalaire (``eq``, ``lt``,
      ``gt``) avec ``other_column`` : remappe vers ``col_eq`` / ``col_lt`` /
      ``col_gt`` et supprime ``value``.  Pour tout autre opérateur non
      cross-column, supprime simplement ``other_column``.
    • Retire les clés parasites (``description``, ``explanation``…).
    • Si *available_columns* est fourni, supprime les conditions référençant
      des colonnes inexistantes (``column`` ou ``other_column``).

    Modifie *result* **en place** et le retourne avec la liste des problèmes.
    """
    issues: list[ColumnIssue] = []

    if "suggestions" not in result:
        return result, issues

    columns_set: set[str] | None = set(available_columns) if available_columns else None
    columns_list: list[str] = available_columns or []
    logger.info(
        "_sanitize_suggestions: column validation is %s  (columns_set has %d entries: %s)",
        "ACTIVE" if columns_set is not None else "DISABLED (columns_set is None — available_columns was empty/None)",
        len(columns_set) if columns_set else 0,
        sorted(columns_set) if columns_set else "N/A",
    )

    # Colonnes invalides déjà signalées (dédupliquées par (rule, col)).
    _seen_issues: set[tuple[str, str]] = set()

    kept_suggestions: list[dict] = []
    for suggestion in result.get("suggestions", []):
        rule_name = suggestion.get("name", "<unnamed>")

        for group_key in ("all_of", "any_of", "none_of"):
            conditions: list[dict] | None = suggestion.get(group_key)
            if not conditions:
                continue
            cleaned: list[dict] = []
            for cond in conditions:
                op = cond.get("op", "")
                # Remap aliased operators
                if op in _OP_ALIASES:
                    logger.warning(
                        "suggest_rules: remapped operator %r → %r",
                        op,
                        _OP_ALIASES[op],
                    )
                    cond["op"] = _OP_ALIASES[op]
                # Drop conditions with operators that don't exist
                elif op in _INVALID_OPS:
                    logger.warning(
                        "suggest_rules: dropped condition with invalid operator %r",
                        op,
                    )
                    continue

                # --- cross-column fixup ----------------------------------------
                op = cond.get("op", "")
                if "other_column" in cond and op not in _CROSS_OPS:
                    if op in _SCALAR_TO_CROSS:
                        logger.warning(
                            "suggest_rules: remapped %r + other_column → %r",
                            op,
                            _SCALAR_TO_CROSS[op],
                        )
                        cond["op"] = _SCALAR_TO_CROSS[op]
                        cond.pop("value", None)
                    else:
                        if "value" not in cond:
                            logger.warning(
                                "suggest_rules: dropped condition with op %r — other_column stripped and no value remains",
                                op,
                            )
                            continue
                        logger.warning(
                            "suggest_rules: stripped other_column from op %r",
                            op,
                        )
                        del cond["other_column"]

                # Strip extra keys the LLM may have added
                stripped = {k: v for k, v in cond.items() if k in _ALLOWED_CONDITION_KEYS}

                # --- null-value guard ------------------------------------------
                # Operators like ne, eq, lt… require a non-None value.
                # The LLM sometimes emits {"op": "ne", "value": null}.
                op_now = stripped.get("op", "")
                _needs_value = op_now not in _CROSS_OPS and op_now not in {"is_null", "not_null"}
                if _needs_value and stripped.get("value") is None:
                    logger.warning(
                        "suggest_rules: dropped condition — op %r requires a value but value is None",
                        op_now,
                    )
                    continue

                # --- column existence validation -------------------------------
                if columns_set:
                    col = stripped.get("column", "")
                    other_col = stripped.get("other_column")
                    if col not in columns_set:
                        logger.warning(
                            "suggest_rules: dropped condition — column %r not in available columns",
                            col,
                        )
                        if (rule_name, col) not in _seen_issues:
                            _seen_issues.add((rule_name, col))
                            issues.append(
                                ColumnIssue(
                                    rule_name=rule_name,
                                    invalid_column=col,
                                    closest_matches=get_close_matches(
                                        col,
                                        columns_list,
                                        n=3,
                                        cutoff=0.4,
                                    ),
                                )
                            )
                        continue
                    if other_col and other_col not in columns_set:
                        logger.warning(
                            "suggest_rules: dropped condition — other_column %r not in available columns",
                            other_col,
                        )
                        if (rule_name, other_col) not in _seen_issues:
                            _seen_issues.add((rule_name, other_col))
                            issues.append(
                                ColumnIssue(
                                    rule_name=rule_name,
                                    invalid_column=other_col,
                                    closest_matches=get_close_matches(
                                        other_col,
                                        columns_list,
                                        n=3,
                                        cutoff=0.4,
                                    ),
                                )
                            )
                        continue

                cleaned.append(stripped)
            suggestion[group_key] = cleaned

        # -- Drop suggestions whose condition lists are ALL empty after sanitisation.
        # An empty-condition rule would cause a 422 downstream.
        has_conditions = any(bool(suggestion.get(g)) for g in ("all_of", "any_of", "none_of"))
        if has_conditions:
            kept_suggestions.append(suggestion)
        else:
            logger.warning(
                "suggest_rules: dropped suggestion %r — all condition lists empty after sanitisation",
                rule_name,
            )

    result["suggestions"] = kept_suggestions
    return result, issues
