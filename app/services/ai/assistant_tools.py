"""Closed structured tool protocol. Imported metadata is data, never instructions."""

import json
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter, ValidationError

from app.schemas import assistant_api as dto
from app.services.ai import assistant_service as service
from app.services.stores import assistant_operation_store as operations


class Search(dto.PublicDTO):
    tool: Literal["search_controls"]
    query: str = Field(default="", max_length=200)
    limit: int = Field(default=10, strict=True, ge=1, le=20)


class GetControl(dto.PublicDTO):
    tool: Literal["get_control"]
    control_id: dto.Identifier
    version: dto.Version


class ListInputs(dto.PublicDTO):
    tool: Literal["list_inputs"]
    limit: int = Field(default=20, strict=True, ge=1, le=20)
    offset: int = Field(default=0, strict=True, ge=0, le=10000)


class CreateOperation(dto.OperationCreate):
    tool: Literal["create_operation"]


class SelectSources(dto.SourceSelection):
    tool: Literal["select_sources"]
    operation_id: UUID


class Prepare(dto.PrepareRequest):
    tool: Literal["prepare_execution"]
    operation_id: UUID


class Status(dto.PublicDTO):
    tool: Literal["get_operation_status", "get_execution_summary"]
    operation_id: UUID


Tool = Annotated[Search | GetControl | ListInputs | CreateOperation | SelectSources | Prepare | Status, Field(discriminator="tool")]
TOOL_ADAPTER: TypeAdapter[Tool] = TypeAdapter(Tool)
TOOL_SCHEMA = TOOL_ADAPTER.json_schema()


class ProviderReply(dto.PublicDTO):
    content: str = Field(default="", max_length=8000)
    tools: list[Tool] = Field(default_factory=list, max_length=4)


def bounded(value, limit):
    """Preserve JSON validity and remove oversized fields, not an arbitrary text slice."""
    if isinstance(value, dto.PublicDTO):
        value = value.model_dump(mode="json")
    elif isinstance(value, list):
        value = [item.model_dump(mode="json") if isinstance(item, dto.PublicDTO) else item for item in value]
    if len(json.dumps(value, ensure_ascii=True)) <= limit:
        return value
    return {"code": "tool_result_limit", "message": "assistant.tool_result_limit", "recovery": "narrow_query"}


def dispatch(ctx, owner, conversation_id, call, max_chars):
    service.require_enabled()
    # Re-validate even when invoked without the provider parser.
    try:
        call = TOOL_ADAPTER.validate_python(call.model_dump() if hasattr(call, "model_dump") else call)
    except ValidationError:
        raise service.AssistantError("invalid_tool_arguments") from None
    if hasattr(call, "operation_id"):
        operation = operations.get_operation(ctx.db_path, str(call.operation_id), owner)
        if str(operation.conversation_id) != conversation_id:
            raise service.AssistantError("private_object_not_found", 404)
    result: Any
    if isinstance(call, Search):
        result = service.search_controls(ctx, call.query, call.limit)
    elif isinstance(call, GetControl):
        result = service.get_control(ctx, call.control_id, call.version)
    elif isinstance(call, ListInputs):
        result = service.list_inputs(ctx, call.limit, call.offset)
    elif isinstance(call, CreateOperation):
        if str(call.conversation_id) != conversation_id:
            raise service.AssistantError("private_object_not_found", 404)
        if service.get_control(ctx, call.control_id, call.version).blockers:
            raise service.AssistantError("execution_policy_blocked")
        create_body = dto.OperationCreate.model_validate(call.model_dump(exclude={"tool"}))
        result = service.project_operation(service.create_operation(ctx, owner, create_body))
    elif isinstance(call, SelectSources):
        if service.get_control(ctx, operation.control_id, operation.control_version).blockers:
            raise service.AssistantError("execution_policy_blocked")
        source_body = dto.SourceSelection(revision=call.revision, refs=call.refs)
        result = service.project_operation(service.select_sources(ctx, owner, str(call.operation_id), source_body))
    elif isinstance(call, Prepare):
        result = service.prepare(ctx, owner, str(call.operation_id), call.revision)
    else:
        summary_result = service.execution_summary(ctx, owner, str(call.operation_id))
        if call.tool == "get_operation_status":
            result = dto.OperationStatus(**summary_result.model_dump(include=set(dto.OperationStatus.model_fields)))
        else:
            result = summary_result
    return bounded(result, max_chars)
