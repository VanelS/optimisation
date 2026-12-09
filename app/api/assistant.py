"""Authenticated private assistant API; confirmation is UI-only, never a chat tool."""

import secrets
import sqlite3
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.api.deps import AppContext, context
from app.config import settings
from app.core.database import get_db
from app.schemas import assistant_api as dto
from app.services.ai import assistant_chat, assistant_provider
from app.services.ai import assistant_service as service
from app.services.ai.assistant_settings import get_assistant_settings
from app.services.auth.owner_identity import extract_owner_id
from app.services.auth.security import get_current_user
from app.services.stores import assistant_operation_store as operations
from app.services.stores import assistant_turn_store as turns
from app.services.stores import chat_history_store as conversations


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


class AssistantRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                fail("invalid_arguments", 422)

        return validated


router = APIRouter(
    prefix="/api/ai/assistant",
    tags=["assistant"],
    route_class=AssistantRoute,
    dependencies=[Depends(get_current_user), Depends(private_response)],
)


def fail(code: str, status: int) -> None:
    recovery = {
        "chat_acknowledgement_required": "acknowledge_chat_notice",
        "request_id_conflict": "new_request_id",
        "invalid_arguments": "review_arguments",
        "conversation_busy": "read_active_turn",
    }.get(code, "retry_read")
    raise HTTPException(status, detail=dto.ErrorDetail(code=code, message=f"assistant.{code}", recovery=recovery).model_dump())


def owner(user: Annotated[dict, Depends(get_current_user)]) -> str:
    return extract_owner_id(user)


def current_user(user: Annotated[dict, Depends(get_current_user)]) -> dict:
    return user


Context = Annotated[AppContext, Depends(context)]
Database = Annotated[Session, Depends(get_db)]
Owner = Annotated[str, Depends(owner)]
CurrentUser = Annotated[dict, Depends(current_user)]


def csrf_write(request: Request) -> None:
    if request.headers.get("origin") not in settings.cors_origins:
        fail("origin_not_allowed", 403)
    token = request.headers.get("X-CSRF-Token")
    cookie = request.cookies.get(settings.csrf_cookie_name)
    if not token or not cookie or not secrets.compare_digest(token.encode(), cookie.encode()):
        fail("csrf_validation_failed", 403)


def mutation(request: Request) -> None:
    csrf_write(request)
    if not get_assistant_settings().enabled:
        fail("assistant_disabled", 503)


def invoke(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except service.AssistantError as exc:
        fail(exc.code, exc.status)
    except operations.OperationNotFoundError:
        fail("private_object_not_found", 404)
    except operations.OperationConflictError:
        fail("operation_conflict", 409)
    except (OSError, ValueError, KeyError, sqlite3.Error):
        fail("assistant_unavailable", 503)


def conversation_read(conv, messages=()) -> dto.ConversationRead:
    return dto.ConversationRead(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[dto.MessageRead(id=m.id, sequence=m.sequence, role=m.role, content=m.content, created_at=m.created_at) for m in messages],
    )


def require_conversation(db: Session, conversation_id: str, owner_id: str):
    conv = conversations.get_conversation(db, conversation_id, owner_id, mode="assistant")
    if conv is None:
        fail("private_object_not_found", 404)
    return conv


@router.get("/capabilities", response_model=dto.Capabilities)
def capabilities() -> dto.Capabilities:
    flags = get_assistant_settings()
    return dto.Capabilities(
        enabled=flags.enabled,
        can_prepare=flags.enabled,
        csrf_cookie_name=settings.csrf_cookie_name,
        can_confirm=bool(flags.enabled and flags.confirmation_enabled and flags.audited_controls),
        can_chat=assistant_chat.chat_enabled(),
        models=assistant_provider.available_models(),
        limits={
            name: getattr(flags, name)
            for name in (
                "max_message_chars",
                "max_history_chars",
                "max_context_chars",
                "max_output_chars",
                "max_tool_result_chars",
                "max_tool_calls",
                "max_provider_calls",
                "max_output_tokens",
                "max_input_tokens",
                "chat_timeout_seconds",
            )
        },
    )


@router.get("/controls", response_model=list[dto.ControlSummary])
def search_controls(ctx: Context, query: str = Query("", max_length=200), limit: int = Query(20, ge=1, le=100)):
    return invoke(service.search_controls, ctx, query, limit)


@router.get("/controls/{control_id}/versions/{version}", response_model=dto.ControlDetail)
def get_control(control_id: dto.Identifier, version: dto.Version, ctx: Context):
    return invoke(service.get_control, ctx, control_id, version)


@router.get("/inputs", response_model=list[dto.InputEntry])
def list_inputs(ctx: Context, limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0)):
    return invoke(service.list_inputs, ctx, limit, offset)


@router.post("/conversations", response_model=dto.ConversationRead, status_code=201, dependencies=[Depends(mutation)])
def create_conversation(body: dto.ConversationCreate, db: Database, owner_id: Owner, ctx: Context):
    conv = conversations.create_conversation(
        db, owner_id=owner_id, run_id=None, control_id=None, model="preparation-only", mode="assistant"
    )
    return chat_conversation_read(ctx, conv, owner_id)


@router.get("/conversations", response_model=dto.ConversationList)
def list_conversations(db: Database, owner_id: Owner, ctx: Context, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0)):
    total, items = conversations.list_conversations(db, owner_id, mode="assistant", limit=limit, offset=offset)
    return dto.ConversationList(
        items=[chat_conversation_read(ctx, conv, owner_id) for conv in items], total=total, limit=limit, offset=offset
    )


@router.get("/conversations/{conversation_id}", response_model=dto.ConversationRead)
def get_conversation(conversation_id: UUID, db: Database, owner_id: Owner, ctx: Context):
    conv = require_conversation(db, str(conversation_id), owner_id)
    return chat_conversation_read(ctx, conv, owner_id, conversations.get_messages(db, conv.id, owner_id, mode="assistant"))


@router.delete("/conversations/{conversation_id}", status_code=204, dependencies=[Depends(mutation)])
def delete_conversation(conversation_id: UUID, db: Database, owner_id: Owner, ctx: Context):
    if not conversations.delete_conversation(db, str(conversation_id), owner_id, mode="assistant"):
        fail("private_object_not_found", 404)
    invoke(service.purge_snapshots, ctx)


@router.delete("/conversations", status_code=204, dependencies=[Depends(mutation)])
def delete_all_conversations(db: Database, owner_id: Owner, ctx: Context):
    conversations.delete_all_conversations(db, owner_id, mode="assistant")
    invoke(service.purge_snapshots, ctx)


@router.post("/operations", response_model=dto.OperationRead, status_code=201, dependencies=[Depends(mutation)])
def create_operation(body: dto.OperationCreate, ctx: Context, db: Database, owner_id: Owner):
    require_conversation(db, str(body.conversation_id), owner_id)
    return service.project_operation(invoke(service.create_operation, ctx, owner_id, body))


@router.get("/operations", response_model=list[dto.OperationRead])
def list_operations(
    ctx: Context,
    db: Database,
    owner_id: Owner,
    conversation_id: UUID | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    if conversation_id is not None:
        require_conversation(db, str(conversation_id), owner_id)
    items = invoke(
        operations.list_operations,
        ctx.db_path,
        owner_id,
        conversation_id=str(conversation_id) if conversation_id else None,
        limit=limit,
        offset=offset,
    )
    return [service.project_operation(item) for item in items]


@router.get("/operations/{operation_id}", response_model=dto.OperationRead)
def get_operation(operation_id: UUID, ctx: Context, owner_id: Owner):
    return service.project_operation(invoke(operations.get_operation, ctx.db_path, str(operation_id), owner_id))


@router.put("/operations/{operation_id}/sources", response_model=dto.OperationRead, dependencies=[Depends(mutation)])
def select_sources(operation_id: UUID, body: dto.SourceSelection, ctx: Context, owner_id: Owner):
    return service.project_operation(invoke(service.select_sources, ctx, owner_id, str(operation_id), body))


@router.post("/operations/{operation_id}/prepare", response_model=dto.PreparationResult, dependencies=[Depends(mutation)])
def prepare(operation_id: UUID, body: dto.PrepareRequest, ctx: Context, owner_id: Owner):
    return invoke(service.prepare, ctx, owner_id, str(operation_id), body.revision)


@router.post("/operations/{operation_id}/confirm", response_model=dto.ConfirmationRead, status_code=202, dependencies=[Depends(mutation)])
def confirm(operation_id: UUID, body: dto.ConfirmationRequest, ctx: Context, owner_id: Owner, user: CurrentUser):
    return invoke(service.confirm, ctx, owner_id, str(operation_id), body, user.get("full_name"))


@router.get("/operations/{operation_id}/status", response_model=dto.OperationStatus)
def operation_status(operation_id: UUID, ctx: Context, owner_id: Owner):
    summary = invoke(service.execution_summary, ctx, owner_id, str(operation_id))
    return dto.OperationStatus(**summary.model_dump(include=set(dto.OperationStatus.model_fields)))


@router.get("/operations/{operation_id}/summary", response_model=dto.ExecutionSummary)
def execution_summary(operation_id: UUID, ctx: Context, owner_id: Owner):
    return invoke(service.execution_summary, ctx, owner_id, str(operation_id))


def chat_conversation_read(ctx, conv, owner_id, messages=()):
    ack = invoke(turns.acknowledged, ctx.db_path, conv.id, owner_id)
    return conversation_read(conv, messages).model_copy(
        update={
            "chat_acknowledged": ack,
            "can_chat": bool(ack and assistant_chat.chat_enabled()),
        }
    )


@router.post("/conversations/{conversation_id}/acknowledgement", response_model=dto.ConversationRead, dependencies=[Depends(mutation)])
def acknowledge_chat(conversation_id: UUID, body: dto.ChatAcknowledgement, ctx: Context, db: Database, owner_id: Owner):
    conv = require_conversation(db, str(conversation_id), owner_id)
    invoke(turns.acknowledge, ctx.db_path, conv.id, owner_id)
    return chat_conversation_read(ctx, conv, owner_id)


@router.post("/conversations/{conversation_id}/messages", response_model=dto.TurnRead, dependencies=[Depends(csrf_write)])
def send_message(conversation_id: UUID, body: dto.MessageCreate, ctx: Context, owner_id: Owner, response: Response):
    result = invoke(assistant_chat.submit, ctx, str(conversation_id), owner_id, body)
    if result.state == "pending":
        response.status_code = 202
    return result


@router.get("/conversations/{conversation_id}/turns/{request_id}", response_model=dto.TurnRead)
def get_turn(conversation_id: UUID, request_id: UUID, ctx: Context, owner_id: Owner):
    return invoke(turns.read, ctx.db_path, str(conversation_id), owner_id, str(request_id))


@router.get("/conversations/{conversation_id}/artifacts", response_model=list[dto.ArtifactRead])
def list_private_artifacts(conversation_id: UUID, db: Database, owner_id: Owner):
    require_conversation(db, str(conversation_id), owner_id)
    # Generation is deliberately unavailable. Never resolve legacy shared-run artifacts.
    return []


@router.get("/conversations/{conversation_id}/artifacts/{artifact_id}/download", response_model=None)
def download_private_artifact(conversation_id: UUID, artifact_id: UUID, db: Database, owner_id: Owner):
    require_conversation(db, str(conversation_id), owner_id)
    fail("private_object_not_found", 404)
