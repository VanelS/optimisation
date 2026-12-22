"""Router IA — génération SQL assistée et chatbot contextuel.

Endpoints :
  POST   /api/ai/sql-gen                              Génère et persiste une requête SQL
  GET    /api/ai/sql-gen                              Liste paginée de toutes les générations
  GET    /api/ai/sql-gen/{id}                         Détail d'une génération par UUID
  DELETE /api/ai/sql-gen/{id}                         Supprime une génération (ADMIN)
  GET    /api/ai/chat/models                          Catalogue des modèles autorisés
  POST   /api/ai/chat/conversations                   Crée une conversation persistée
  GET    /api/ai/chat/conversations                   Liste paginée des conversations du user
  GET    /api/ai/chat/conversations/{id}              Détail + messages d'une conversation
  DELETE /api/ai/chat/conversations/{id}              Supprime une conversation
  DELETE /api/ai/chat/conversations                   Supprime tout l'historique du user
  POST   /api/ai/chat                                 Chatbot RAG avec persistance

Auth : get_current_user sur tous les endpoints.
Sync  : les routes dépendent de Session (get_db) → def, pas async def
        (FastAPI exécute les routes synchrones dans un thread-pool).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.deps import AppContext, context
from app.api.user_profiles import admin
from app.config import settings
from app.core import admin_settings
from app.core.database import get_db
from app.core.scope import Scope, ensure_in_scope, get_scope
from app.core.utils_io import confine, validate_identifier
from app.domain.audit_queries import AuditIncompleteError, AuditQueryError, AuditQueryIntegrityError
from app.infrastructure.activity_decorator import log_action
from app.infrastructure.activity_logger import LogAction
from app.models.chat_conversation import ChatConversation
from app.schemas.ai import (
    ChatArtifact,
    ChatConversationCreate,
    ChatConversationDetail,
    ChatConversationList,
    ChatConversationSummary,
    ChatMessageRead,
    ChatModelsResponse,
    ChatRequest,
    ChatRequestV2,
    ChatResponse,
    ChatResponseV2,
    GeneratedSqlListSchema,
    GeneratedSqlRead,
    SqlGenRequest,
    SqlGenResponse,
)
from app.services import audit_queries
from app.services.ai.audit_chat_service import AuditChatRun, AuditChatService
from app.services.ai.chat_artifact_service import generate_chat_artifacts, requested_formats
from app.services.ai.chat_service import ChatService
from app.services.ai.manual_entries_chat_source import build_entries_tool_context
from app.services.ai.manual_entries_chat_tools import EntriesToolContext
from app.services.ai.sql_gen_service import SqlGenService
from app.services.audit_chat_queries import AuditChatQueries
from app.services.auth.owner_identity import extract_owner_id
from app.services.auth.security import get_current_user
from app.services.stores import chat_history_store, sql_query_store

logger = logging.getLogger(__name__)

_CHAT_ARTIFACT_TYPES = {
    ".docx": "docx",
    ".pdf": "pdf",
    ".pptx": "pptx",
    ".xlsx": "xlsx",
    ".csv": "csv",
}


def _artifacts_from_names(directory: Path, names: list[str]) -> list[ChatArtifact]:
    """Construit des ``ChatArtifact`` à partir de noms de fichiers dans un répertoire.

    Les fichiers absents ou dont l'extension n'est pas reconnue sont ignorés
    (le fichier a pu être supprimé manuellement après génération).
    """
    artifacts: list[ChatArtifact] = []
    for name in names:
        path = directory / name
        suffix = path.suffix.lower()
        if suffix not in _CHAT_ARTIFACT_TYPES:
            continue
        if not path.is_file():
            continue
        artifacts.append(ChatArtifact(name=path.name, size=path.stat().st_size, media_type=_CHAT_ARTIFACT_TYPES[suffix]))
    return artifacts


def _office_artifacts(ctx: AppContext, run_id: str) -> list[ChatArtifact]:
    """Liste TOUS les livrables Office du run (rétro-compatibilité).

    Utilisé uniquement par le endpoint ``GET .../artifacts`` de la conversation
    comme fallback pour les messages historiques sans ``artifacts_json``.
    """
    from app.core import repository
    from app.core.utils_io import confine, validate_identifier

    execution = repository.get_execution(ctx.db_path, run_id)
    if execution is None:
        return []
    control_id = validate_identifier(str(execution["control_id"]), field="control_id")
    directory = confine(ctx.untracked_dir, "runs", control_id, run_id)
    if not directory.is_dir():
        return []
    return [
        ChatArtifact(name=path.name, size=path.stat().st_size, media_type=_CHAT_ARTIFACT_TYPES[path.suffix.lower()])
        for path in sorted(directory.iterdir())
        if path.is_file() and path.suffix.lower() in _CHAT_ARTIFACT_TYPES
    ]


def _run_artifact_directory(ctx: AppContext, run_id: str) -> Path | None:
    from app.core import repository
    from app.core.utils_io import confine, validate_identifier

    execution = repository.get_execution(ctx.db_path, run_id)
    if execution is None:
        return None
    control_id = validate_identifier(str(execution["control_id"]), field="control_id")
    return confine(ctx.untracked_dir, "runs", control_id, run_id)


def _resolve_ss_parquet(ctx: AppContext, conv: ChatConversation) -> Path | None:
    """Résout le chemin du parquet processed pour un run section_setting.

    Retourne None silencieusement si le run ou le parquet est introuvable
    (fallback vers le mode sans outil).
    """
    from app.core import repository
    from app.core.utils_io import confine, validate_identifier

    PROCESSED_STEP = "processed"

    execution = repository.get_execution(ctx.db_path, conv.run_id)
    if execution is None:
        return None
    run_status = str(execution.get("status", ""))
    if run_status != "succeeded":
        return None
    control_id = validate_identifier(str(execution["control_id"]), field="control_id")
    if control_id != "section_setting":
        return None
    directory = confine(ctx.untracked_dir, "runs", control_id, conv.run_id)
    matches = sorted(directory.glob(f"*_{PROCESSED_STEP}_*.parquet"))
    if not matches:
        return None
    return matches[-1]


def _resolve_entries_tools(ctx: AppContext, conv: ChatConversation, scope: Scope) -> EntriesToolContext | None:
    """Contexte des outils des écritures manuelles, ou None : le chat répond alors sans outil, comme avant.

    Une donnée illisible (parquet purgé ou corrompu) ne doit pas bloquer la conversation.
    """
    if conv.run_id is None:
        return None
    try:
        return build_entries_tool_context(ctx, conv.run_id, scope)
    except (OSError, ValueError, KeyError) as exc:
        logger.warning("Outils écritures manuelles indisponibles (run=%s) : %s", conv.run_id, type(exc).__name__)
        return None


router = APIRouter(prefix="/ai", tags=["intelligence artificielle"])

# Instanciés une seule fois — aucun état mutable.
_sql_gen_service = SqlGenService()
_chat_service = ChatService()


def _authorize_chat_run(ctx: AppContext, run_id: str, scope: Scope) -> dict:
    from app.core import repository

    found = repository.get_execution(ctx.db_path, run_id)
    ensure_in_scope(found, scope, ctx.controls_root, db_path=ctx.db_path)
    assert found is not None
    return found


def _citation_execution_ids(text: str) -> set[str]:
    """Read server-rendered citation ownership, including a comparison's second run."""
    executions: set[str] = set()

    def collect(value):
        if isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in {"execution_id", "other_execution_id"} and isinstance(item, str):
                    executions.add(item)
                elif key != "values":
                    collect(item)

    lines = text.splitlines()
    for index, line in enumerate(lines):
        citation = re.match(r"^\[p[0-9]+(?:\.[0-9]+)?: execution=([\w.@:-]+); publication=[0-9a-f]{64};", line)
        if citation is None:
            continue
        executions.update(re.findall(r"\[\s*(?:p[0-9]+(?:\.[0-9]+)?: )?execution=([\w.@:-]+); publication=[0-9a-f]{64};", line))
        if index + 1 < len(lines):
            try:
                collect(json.loads(lines[index + 1]))
            except (ValueError, RecursionError):
                raise HTTPException(status_code=409, detail="Citations d'audit indisponibles ou invalides.") from None
    return executions


def _authorize_chat_history(ctx: AppContext, conv: ChatConversation, scope: Scope, messages=()) -> None:
    from app.core import repository

    if conv.run_id is None:
        raise HTTPException(status_code=404, detail="Conversation introuvable.")
    if conv.control_id == "manual_entries_categorization":
        _authorize_chat_run(ctx, conv.run_id, scope)
    else:
        # Conversation metadata is client supplied, never an audit permission.
        found = repository.get_execution(ctx.db_path, conv.run_id)
        if found is not None and found.get("control_id") == "manual_entries_categorization":
            ensure_in_scope(found, scope, ctx.controls_root, db_path=ctx.db_path)
    executions = set()
    for message in messages:
        if message.role == "assistant":
            executions.update(_citation_execution_ids(message.content))
    for run_id in sorted(executions):
        _authorize_chat_run(ctx, run_id, scope)
    if executions:
        from app.services import audit_settings
        from app.services.audit_chat_queries import _permissions

        try:
            _, _, load_run = _build_audit_chat_service(ctx, scope)
            for run_id in sorted(executions):
                run = load_run(run_id)
                captured = run.capture["audit"]["settings"].get("chatbot_policy")
                audit_settings.validate_audit_chat_policy(captured)
                current = audit_settings.capture_audit_chat_policy()
                audit_settings.validate_audit_chat_policy(current)
                # Text has no per-turn permission snapshot. Require the entire
                # captured ceiling, rather than guess which old facts were safe.
                if _permissions(run.capture, current) != _permissions(run.capture, captured):
                    raise AuditQueryIntegrityError("historical projection permissions changed")
        except HTTPException:
            raise
        except (AuditQueryError, ValueError, OSError, KeyError, TypeError):
            raise HTTPException(status_code=409, detail="Citations d'audit indisponibles avec les permissions actuelles.") from None


def _build_audit_chat_service(
    ctx: AppContext, scope: Scope
) -> tuple[AuditChatService, Callable[[str], None], Callable[[str], AuditChatRun]]:
    """Compose fresh, worker-local resolvers; the service retains its process-wide quota."""
    from app.core.utils_io import confine, validate_identifier
    from app.services.audit_publication import AuditPublicationError, read_publication_manifest
    from app.services.audit_settings import AuditResourceLimits
    from app.services.execution_manifest import verify_execution_capture

    def authorize(run_id):
        _authorize_chat_run(ctx, run_id, scope)

    def publication(capture):
        run_id = capture["run_id"]
        found = _authorize_chat_run(ctx, run_id, scope)
        control_id = validate_identifier(str(found["control_id"]), field="control_id")
        root = confine(ctx.untracked_dir, "runs", control_id, validate_identifier(run_id, field="run_id"))
        reference = (found.get("transform_metrics") or {}).get("audit_publication")
        if reference is not None and (not isinstance(reference, dict) or reference.get("execution_id") != run_id):
            raise AuditQueryIntegrityError("publication execution mismatch")
        return root, reference

    def load_run(run_id):
        found = _authorize_chat_run(ctx, run_id, scope)
        capture = (found.get("transform_metrics") or {}).get("execution_manifest")
        if not isinstance(capture, dict) or any(capture.get(key) != found.get(key) for key in ("run_id", "control_id", "control_version")):
            raise AuditQueryIntegrityError("capture execution mismatch")
        confine(ctx.untracked_dir, capture["capture_root"])
        verify_execution_capture(capture)
        root, reference = publication(capture)
        if reference is None:
            raise AuditIncompleteError("complete audit publication unavailable")
        try:
            manifest = read_publication_manifest(root, reference)
        except AuditPublicationError:
            raise AuditQueryIntegrityError("audit publication verification failed") from None
        return AuditChatRun(capture, reference, AuditResourceLimits(**manifest["resource_limits"]))

    return AuditChatService(AuditChatQueries(publication)), authorize, load_run


def _audit_chat_answer(ctx: AppContext, conv: ChatConversation, scope: Scope, body: ChatRequestV2, history) -> str:
    try:
        if conv.run_id is None:
            raise HTTPException(status_code=404, detail="Conversation introuvable.")
        found = _authorize_chat_run(ctx, conv.run_id, scope)
        if found.get("control_id") != "manual_entries_categorization" or found.get("control_version") != "v001":
            raise AuditQueryIntegrityError("audit pilot required")
        if not (found.get("transform_metrics") or {}).get("audit_publication"):
            return "Les traces d'audit complètes de cette exécution sont indisponibles. Aucun bilan zéro ne peut être déduit."
        service, authorize, load_run = _build_audit_chat_service(ctx, scope)
        return service.chat(
            execution_id=conv.run_id,
            question=body.question,
            model=body.model,
            history=[message for message in history if message.role == "user"],
            authorize=authorize,
            load_run=load_run,
        )
    except StarletteHTTPException as exc:
        raise HTTPException(status_code=exc.status_code, detail="Exécution introuvable ou hors périmètre.") from None
    except AuditQueryError as exc:
        http_status = {
            "audit_query_invalid": 422,
            "audit_query_timeout": 504,
            "audit_query_budget_exceeded": 413,
            "audit_query_failed": 503,
            "audit_chat_saturated": 503,
        }.get(exc.code, 409)
        raise HTTPException(
            status_code=http_status,
            detail={"code": exc.code, "message": "Consultation d'audit indisponible ou invalide."},
        ) from exc
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "audit_query_integrity", "message": "Preuve d'audit indisponible ou invalide."},
        ) from exc


# ---------------------------------------------------------------------------
# POST /api/ai/sql-gen — générer + persister
#
# Les quatre routes /sql-gen servent l'assistant de création de contrôle, réservé aux administrateurs dans le front.
# ---------------------------------------------------------------------------


@log_action(
    action=LogAction.GenerateSql,
    # Description initiale : on a accès aux kwargs → body disponible
    initial_description=lambda *args, **kwargs: {
        "status": "Ongoing",
        "control_id": kwargs.get("body").control_id if kwargs.get("body") else None,
    },
    # Description succès : on reçoit le SqlGenResponse retourné
    success_description=lambda result: {
        "status": "Success",
        "id": result.id,
        "sql_ref": result.sql_ref,
        "is_stub": result.is_stub,
    },
    # Description erreur : on reçoit l'exception
    error_description=lambda exc: {
        "status": "Failed",
        "error_type": type(exc).__name__,
        "error": str(exc),
    },
)
def generate_sql(
    body: SqlGenRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> SqlGenResponse:
    """Génère une requête SQL de contrôle et la persiste en base."""
    email: str = current_user.get("email", "unknown")

    try:
        result = _sql_gen_service.generate(body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Génération SQL impossible : {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Le service de génération SQL est temporairement indisponible.",
        ) from exc

    record = sql_query_store.save(
        db,
        sql_ref=result.sql_ref,
        control_id=body.control_id,
        sql_query=result.sql_query,
        business_spec=body.business_spec,
        generated_by=email,
        is_stub=result.is_stub,
    )

    return SqlGenResponse(
        id=record.id,
        sql_query=record.sql_query,
        sql_ref=record.sql_ref,
        is_stub=record.is_stub,
        generated_at=record.generated_at.isoformat(),
    )


# Enregistrement inchangé
router.add_api_route(
    "/sql-gen",
    generate_sql,
    methods=["POST"],
    dependencies=[Depends(admin)],
    response_model=SqlGenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Générer une requête SQL à partir d'une spec métier",
    description=(
        "Construit un prompt à partir des métadonnées des sources et de la spec "
        "métier, appelle le LLM configuré, puis **persiste** la requête générée en base. "
        "En mode hors-ligne (HERMES_LLM_ENABLED=False), persiste et retourne un stub SQL commenté."
    ),
)

# ---------------------------------------------------------------------------
# GET /api/ai/sql-gen — lister (paginé)
# ---------------------------------------------------------------------------


@router.get(
    "/sql-gen",
    dependencies=[Depends(admin)],
    response_model=GeneratedSqlListSchema,
    status_code=status.HTTP_200_OK,
    summary="Lister les requêtes SQL générées",
)
def list_generated_sql(
    control_id: str | None = Query(default=None, description="Filtrer par slug de contrôle"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> GeneratedSqlListSchema:
    if control_id:
        total, items = sql_query_store.list_by_control(db, control_id, limit=limit, offset=offset)
    else:
        total, items = sql_query_store.list_all(db, limit=limit, offset=offset)

    return GeneratedSqlListSchema(
        total=total,
        items=[GeneratedSqlRead.model_validate(item) for item in items],
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# GET /api/ai/sql-gen/{record_id} — détail
# ---------------------------------------------------------------------------


@router.get(
    "/sql-gen/{record_id}",
    dependencies=[Depends(admin)],
    response_model=GeneratedSqlRead,
    status_code=status.HTTP_200_OK,
    summary="Récupérer une requête SQL générée par son identifiant",
)
def get_generated_sql(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> GeneratedSqlRead:
    record = sql_query_store.get_by_id(db, record_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Requête SQL '{record_id}' introuvable.",
        )
    return GeneratedSqlRead.model_validate(record)


# ---------------------------------------------------------------------------
# DELETE /api/ai/sql-gen/{record_id} — supprimer
# ---------------------------------------------------------------------------


@router.delete(
    "/sql-gen/{record_id}",
    dependencies=[Depends(admin)],
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["intelligence artificielle"],
    summary="Supprimer une requête SQL générée",
)
def delete_generated_sql(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> None:
    deleted = sql_query_store.delete(db, record_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Requête SQL '{record_id}' introuvable.",
        )


# ---------------------------------------------------------------------------
# POST /api/ai/chat — chatbot contextuel RAG
# ---------------------------------------------------------------------------


@router.get(
    "/chat/models",
    response_model=ChatModelsResponse,
    status_code=status.HTTP_200_OK,
    summary="Lister les modèles disponibles pour le chatbot",
)
def list_chat_models(
    current_user: dict = Depends(get_current_user),
) -> ChatModelsResponse:
    return ChatModelsResponse(
        # Seuls les modèles laissés actifs par l'administrateur sont proposés.
        models=[{"key": model["key"], "label": model["label"]} for model in admin_settings.chat_models() if model["enabled"]],
        default_model=admin_settings.default_chat_model(settings.hermes_chat_default_model),
    )


def chat_with_context(
    body: ChatRequest,
    current_user: dict = Depends(get_current_user),
) -> ChatResponse:
    """Génère une réponse contextuelle à partir des résultats d'une exécution.

    Répond uniquement à partir du contexte fourni dans le body. Si l'information
    est absente du contexte, le LLM l'indique explicitement sans inventer.
    En mode hors-ligne (HERMES_LLM_ENABLED=False), retourne un message d'indisponibilité.
    """
    try:
        answer = _chat_service.chat(body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Réponse de l'assistant indisponible : {exc}",
        ) from exc
    except Exception as exc:
        logger.error("Erreur inattendue chatbot (run=%s) : %s", body.run_id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="L'assistant IA est temporairement indisponible.",
        ) from exc

    return ChatResponse(answer=answer, model=body.model)


router.add_api_route(
    "/chat",
    chat_with_context,
    methods=["POST"],
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Chatbot contextuel sur les résultats d'une exécution",
    description=(
        "Répond à une question en se basant uniquement sur le contexte fourni "
        "(résultats sérialisés d'une exécution de contrôle). "
        "L'historique de conversation est stateless : le client renvoie la liste "
        "complète des tours précédents à chaque appel."
    ),
)


# ---------------------------------------------------------------------------
# Conversations persistées — CRUD
# ---------------------------------------------------------------------------


@router.post(
    "/chat/conversations",
    response_model=ChatConversationDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Créer une conversation persistée",
)
def create_conversation(
    body: ChatConversationCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    ctx: AppContext = Depends(context),
) -> ChatConversationDetail:
    """Crée une conversation vide pour l'utilisateur courant.

    Pour les conversations ``section_setting``, résout la source V1 la plus
    récente et la fige dans la conversation (``assistant_version``,
    ``source_run_id``, ``source_artifact_rel``, ``source_sha256``).
    Si aucun run exploitable n'est trouvé, ``can_send_reason`` est positionné
    à ``"no_exploitable_run"`` et l'assistant sera en lecture seule.

    La validation du modèle est assurée par le type ``ChatModelKey``
    (``Literal``) dans le schéma Pydantic ; aucune vérification supplémentaire
    n'est nécessaire ici.
    """
    from app.services.ai.chat_source_resolver import (
        ASSISTANT_VERSION_V1,
        resolve_latest_exploitable_source,
    )

    owner_id = extract_owner_id(current_user)

    # --- Résolution de la source V1 pour section_setting ---
    v1_kwargs: dict = {}
    if body.control_id == "section_setting":
        source = resolve_latest_exploitable_source(ctx.db_path, ctx.untracked_dir)
        if source is not None:
            v1_kwargs = {
                "assistant_version": ASSISTANT_VERSION_V1,
                "source_run_id": source.run_id,
                "source_artifact_rel": source.artifact_rel,
                "source_sha256": source.sha256,
                "can_send_reason": None,
            }
            logger.info(
                "Conversation section_setting V1 créée : source_run=%s, sha256=%s…",
                source.run_id,
                source.sha256[:8],
            )
        else:
            v1_kwargs = {
                "assistant_version": ASSISTANT_VERSION_V1,
                "source_run_id": None,
                "source_artifact_rel": None,
                "source_sha256": None,
                "can_send_reason": "no_exploitable_run",
            }
            logger.warning("Conversation section_setting V1 créée sans source exploitable — can_send=False")

    conv = chat_history_store.create_conversation(
        db,
        owner_id=owner_id,
        run_id=body.run_id,
        control_id=body.control_id,
        model=body.model,
        **v1_kwargs,
    )

    return ChatConversationDetail(
        id=conv.id,
        run_id=conv.run_id,
        control_id=conv.control_id,
        title=conv.title,
        model=conv.model,  # type: ignore[arg-type]
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[],
        assistant_version=conv.assistant_version,
        source_run_id=conv.source_run_id,
        can_send=conv.can_send_reason is None,
        can_send_reason=conv.can_send_reason,
    )


@router.get(
    "/chat/conversations",
    response_model=ChatConversationList,
    status_code=status.HTTP_200_OK,
    summary="Lister les conversations de l'utilisateur courant",
)
def list_conversations(
    run_id: str | None = Query(default=None, description="Filtrer par identifiant de run"),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    ctx: AppContext = Depends(context),
    scope: Scope = Depends(get_scope),
) -> ChatConversationList:
    owner_id = extract_owner_id(current_user)
    total, convs = chat_history_store.list_conversations(db, owner_id, run_id=run_id, limit=limit, offset=offset)
    visible = []
    for conv in convs:
        try:
            _authorize_chat_history(ctx, conv, scope)
            messages = chat_history_store.get_messages(db, conv.id, owner_id)
            _authorize_chat_history(ctx, conv, scope, messages)
        except HTTPException as exc:
            if exc.status_code not in {404, 409}:
                raise
            continue
        visible.append(conv)
    summaries = chat_history_store.build_summaries(visible, db)
    items = [ChatConversationSummary(**s) for s in summaries]
    return ChatConversationList(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/chat/conversations/{conversation_id}",
    response_model=ChatConversationDetail,
    status_code=status.HTTP_200_OK,
    summary="Détail d'une conversation avec ses messages",
)
def get_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    ctx: AppContext = Depends(context),
    scope: Scope = Depends(get_scope),
) -> ChatConversationDetail:
    owner_id = extract_owner_id(current_user)
    conv = chat_history_store.get_conversation(db, conversation_id, owner_id)
    if conv is None or conv.run_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        )
    _authorize_chat_history(ctx, conv, scope)
    msgs = chat_history_store.get_messages(db, conversation_id, owner_id)
    _authorize_chat_history(ctx, conv, scope, msgs)

    # Résoudre le répertoire de l'exécution une seule fois.
    run_dir = _run_artifact_directory(ctx, conv.run_id)

    enriched: list[ChatMessageRead] = []
    for m in msgs:
        read = ChatMessageRead.model_validate(m)
        if m.artifact_names and run_dir is not None:
            read.artifacts = _artifacts_from_names(run_dir, m.artifact_names)
        enriched.append(read)

    return ChatConversationDetail(
        id=conv.id,
        run_id=conv.run_id,
        control_id=conv.control_id,
        title=conv.title,
        model=conv.model,  # type: ignore[arg-type]
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=enriched,
        assistant_version=conv.assistant_version,
        source_run_id=conv.source_run_id,
        can_send=conv.can_send_reason is None,
        can_send_reason=conv.can_send_reason,
    )


@router.delete(
    "/chat/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Supprimer une conversation",
)
def delete_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> None:
    owner_id = extract_owner_id(current_user)
    deleted = chat_history_store.delete_conversation(db, conversation_id, owner_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        )


@router.delete(
    "/chat/conversations",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Supprimer tout l'historique de l'utilisateur courant",
)
def delete_all_conversations(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> None:
    owner_id = extract_owner_id(current_user)
    chat_history_store.delete_all_conversations(db, owner_id)


@router.get(
    "/chat/conversations/{conversation_id}/artifacts",
    response_model=list[ChatArtifact],
    summary="Lister les livrables Office de la conversation",
)
def list_conversation_artifacts(
    conversation_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    ctx: AppContext = Depends(context),
    scope: Scope = Depends(get_scope),
) -> list[ChatArtifact]:
    owner_id = extract_owner_id(current_user)
    conv = chat_history_store.get_conversation(db, conversation_id, owner_id)
    if conv is None or conv.run_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation introuvable.")
    _authorize_chat_history(ctx, conv, scope)
    messages = chat_history_store.get_messages(db, conversation_id, owner_id)
    _authorize_chat_history(ctx, conv, scope, messages)
    return _office_artifacts(ctx, conv.run_id)


@router.get(
    "/chat/conversations/{conversation_id}/messages/{message_id}/audit-evidence",
    summary="Pagination des preuves d'audit d'une réponse",
    responses={404: {}, 409: {}, 422: {}, 503: {}},
)
def get_chat_audit_evidence(
    conversation_id: str,
    message_id: str,
    proof_index: int = Query(default=0, ge=0),
    offset: int = Query(default=0, ge=0),
    links_offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    ctx: AppContext = Depends(context),
    scope: Scope = Depends(get_scope),
) -> dict:
    """Une preuve persistée du message ; évaluations et liens de sa ligne relus dans la même publication."""
    owner_id = extract_owner_id(current_user)
    conv = chat_history_store.get_conversation(db, conversation_id, owner_id)
    if conv is None or conv.run_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation introuvable.")
    _authorize_chat_history(ctx, conv, scope)
    message = next((m for m in chat_history_store.get_messages(db, conversation_id, owner_id) if m.id == message_id), None)
    if message is None or message.audit_details_json is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preuves indisponibles.")
    # Same re-authorization as the history: current scope and unchanged chat permissions.
    _authorize_chat_history(ctx, conv, scope, [message])
    try:
        proofs = message.audit_details["preuves"]
        if proof_index >= len(proofs):
            raise HTTPException(status_code=422, detail="Preuve inexistante pour ce message.")
        proof = proofs[proof_index]
        facts = proof.get("facts") or {}
        row_uid = facts.get("row_uid")
        empty = {"total": 0, "limit": 0, "offset": 0, "items": []}
        journey = {"evaluations": empty, "liens": empty}
        if row_uid is not None:
            run_id = validate_identifier(proof["execution_id"], field="run_id")
            found = _authorize_chat_run(ctx, run_id, scope)
            reference = (found.get("transform_metrics") or {}).get("audit_publication")
            if reference is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preuves indisponibles.")
            if reference.get("execution_id") != run_id or reference.get("manifest_sha256") != proof["publication"]:
                raise AuditQueryIntegrityError("publication changed since the answer")
            if reference.get("audit_statut") == "incomplet":
                raise AuditIncompleteError("standard consultation requires complete audit")
            root = confine(ctx.untracked_dir, "runs", validate_identifier(str(found["control_id"]), field="control_id"), run_id)
            journey = audit_queries.parcours_ligne(
                root, reference, row_uid, offset=offset, links_offset=links_offset, include_sensitive=False
            )
    except HTTPException:
        raise
    except AuditQueryError as exc:
        http_status = {
            "audit_query_invalid": 422,
            "audit_query_timeout": 504,
            "audit_query_budget_exceeded": 413,
            "audit_query_failed": 503,
        }
        raise HTTPException(
            status_code=http_status.get(exc.code, 409), detail={"code": exc.code, "message": "Preuve d'audit indisponible ou invalide."}
        ) from exc
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=409, detail={"code": "audit_query_integrity", "message": "Preuve d'audit indisponible ou invalide."}
        ) from exc
    evaluations, links = journey["evaluations"], journey["liens"]
    return {
        "message_id": message_id,
        "proof_index": proof_index,
        "proof_count": len(proofs),
        "proof": {key: proof.get(key) for key in ("execution_id", "publication", "scope", "tool")},
        "facts": {key: value for key, value in facts.items() if value is None or isinstance(value, str | int | float | bool)},
        "evaluations": evaluations["items"],
        "evaluations_total": evaluations["total"],
        "offset": offset,
        "limit": evaluations["limit"],
        "links": links["items"],
        "links_total": links["total"],
        "links_offset": links_offset,
    }


# ---------------------------------------------------------------------------
# POST /api/ai/chat — chatbot avec persistance (v2)
# ---------------------------------------------------------------------------


def chat_with_persistence(
    body: ChatRequestV2,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    ctx: AppContext = Depends(context),
    scope: Scope = Depends(get_scope),
) -> ChatResponseV2:
    """Génère une réponse et persiste le tour dans la conversation.

    1. Charge la conversation filtrée par (id, owner_id).
    2. Valide le modèle et recharge l'historique serveur.
    3. Appelle le LLM.
    4. En cas de succès, persiste user + assistant en une transaction.
    5. En cas d'échec LLM, aucun message n'est persisté.
    """
    owner_id = extract_owner_id(current_user)

    # --- Vérification conversation ---
    # La validation du modèle est assurée par le type ChatModelKey (Literal)
    # dans le schéma Pydantic ; aucune vérification supplémentaire n'est nécessaire.
    conv = chat_history_store.get_conversation(db, body.conversation_id, owner_id)
    if conv is None or conv.run_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        )

    if body.mode == "audit":
        _authorize_chat_run(ctx, conv.run_id, scope)
    else:
        _authorize_chat_history(ctx, conv, scope)

    # --- Historique serveur → messages LLM ---
    # On passe _conv pour éviter une requête d'autorisation redondante.
    history_msgs = chat_history_store.get_history_for_llm(
        db,
        body.conversation_id,
        owner_id,
        _conv=conv,
    )
    from app.schemas.ai import ChatMessage as ChatMessageSchema

    history_for_llm = [
        ChatMessageSchema(role=m.role, content=m.content)  # type: ignore[arg-type]
        for m in history_msgs
    ]
    if body.mode != "audit":
        _authorize_chat_history(ctx, conv, scope, history_msgs)
        # A contextual turn cannot inherit factual audit proofs or permissions.
        history_for_llm = [m for m in history_for_llm if m.role == "user" or not _citation_execution_ids(m.content)]

    # Construire la requête LLM compatible avec ChatService (champ history).
    from app.schemas.ai import ChatRequest as ChatRequestLegacy

    llm_req = ChatRequestLegacy(
        run_id=conv.run_id,
        model=body.model,
        context=body.context,
        history=history_for_llm,
        question=body.question,
    )

    # --- Résolution du parquet & vérification d'intégrité source figée ---
    # Conversations V1 section_setting : check_conversation_source est autoritaire.
    # Conversations pré-V1 ou autres contrôles : fallback _resolve_ss_parquet.
    parquet_path: Path | None = None
    entries_context: EntriesToolContext | None = None
    if body.mode == "audit":
        pass  # Audit never resolves contextual tools or section_setting sources.
    elif conv.assistant_version is not None and conv.control_id == "section_setting":
        from app.services.ai.chat_source_resolver import check_conversation_source

        src_check = check_conversation_source(conv, ctx.untracked_dir)
        if not src_check.ok:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Envoi bloqué : source de la conversation indisponible "
                    f"(raison : {src_check.reason}). "
                    "Créez une nouvelle conversation pour reprendre avec la source courante."
                ),
            )
        parquet_path = src_check.parquet_path
    elif conv.control_id == "section_setting":
        # Conversation pré-V1 : résolution dynamique (lecture seule de fait)
        parquet_path = _resolve_ss_parquet(ctx, conv)
    else:
        # Écritures manuelles (enrichissement OD, catégorisation) : outils sur le parquet jugé du run.
        # Le contrôle est lu sur l'exécution, jamais sur les métadonnées de conversation fournies par le client.
        entries_context = _resolve_entries_tools(ctx, conv, scope)

    # --- Appel LLM — avant toute persistance ---
    try:
        if body.mode == "audit":
            answer = _audit_chat_answer(ctx, conv, scope, body, history_msgs)
        elif parquet_path is not None:
            logger.info("section_setting détecté — tool calling activé (conv=%s)", body.conversation_id)
            answer = _chat_service.chat_with_tools(llm_req, parquet_path)
        elif entries_context is not None:
            logger.info("écritures manuelles détectées — tool calling activé (conv=%s)", body.conversation_id)
            answer = _chat_service.chat_with_entry_tools(llm_req, entries_context)
        else:
            answer = _chat_service.chat(llm_req)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Réponse de l'assistant indisponible : {exc}",
        ) from exc

    except Exception as exc:
        logger.error(
            "Erreur inattendue chatbot (conv=%s) : %s",
            body.conversation_id,
            type(exc).__name__,
            exc_info=body.mode != "audit",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="L'assistant IA est temporairement indisponible.",
        ) from exc

    artifact_warning = None
    generated_names: list[str] = []
    run_directory: Path | None = None
    if body.mode != "audit" and requested_formats(body.question):
        run_directory = _run_artifact_directory(ctx, conv.run_id)
        if run_directory is None:
            artifact_warning = "\n\nLe fichier n'a pas pu être généré car l'exécution associée est introuvable."
        else:
            try:
                generated_paths = generate_chat_artifacts(run_directory, conv.run_id, body.question, answer)
                generated_names = [p.name for p in generated_paths]
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning("Échec génération livrable chatbot (conv=%s): %s", body.conversation_id, exc)
                artifact_warning = f"\n\nLe contenu a été rédigé, mais le fichier n'a pas pu être généré : {exc}"
    if artifact_warning:
        answer += artifact_warning

    # --- Persistance atomique user + assistant ---
    try:
        user_msg, asst_msg = chat_history_store.add_turn(
            db,
            conversation_id=body.conversation_id,
            owner_id=owner_id,
            user_content=body.question,
            assistant_content=answer,
            model=body.model,
            request_id=body.request_id,
            artifact_names=generated_names or None,
            # AuditChatText carries the proofs that /audit-evidence pages back later.
            audit_details=getattr(answer, "audit_details", None),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflit de séquence : le message a peut-être déjà été envoyé.",
        )

    # --- Construire les artefacts uniquement pour ce tour ---
    turn_artifacts: list[ChatArtifact] = []

    asst_read = ChatMessageRead.model_validate(asst_msg)
    # add_turn may return a previously persisted request_id, not the new answer.
    answer = asst_msg.content
    _authorize_chat_history(ctx, conv, scope, [asst_msg])
    if asst_msg.artifact_names and body.mode != "audit":
        run_directory = run_directory or _run_artifact_directory(ctx, conv.run_id)
        if run_directory is not None:
            turn_artifacts = _artifacts_from_names(run_directory, asst_msg.artifact_names)
    asst_read.artifacts = turn_artifacts

    return ChatResponseV2(
        conversation_id=body.conversation_id,
        answer=answer,
        model=asst_msg.model,
        user_message=ChatMessageRead.model_validate(user_msg),
        assistant_message=asst_read,
        artifacts=turn_artifacts,
        can_send=conv.can_send_reason is None,
        can_send_reason=conv.can_send_reason,
    )


router.add_api_route(
    "/chat/v2",
    chat_with_persistence,
    methods=["POST"],
    response_model=ChatResponseV2,
    status_code=status.HTTP_200_OK,
    summary="Chatbot contextuel avec persistance (v2)",
    description=(
        "Charge l'historique depuis la base, appelle le LLM, puis persiste le tour "
        "(user + assistant) dans une transaction atomique. "
        "En cas d'échec LLM aucun message n'est écrit. "
        "Fournir ``request_id`` pour protéger contre les doubles envois."
    ),
)
