"""Server reconstructed context, durable exactly-once-attempt turns and bounded tools."""

import json
import time

from app.schemas import assistant_api as dto
from app.services.ai import assistant_provider as provider
from app.services.ai import assistant_service as service
from app.services.ai import assistant_tools as tools
from app.services.ai.assistant_settings import get_assistant_settings
from app.services.stores import assistant_operation_store as operations
from app.services.stores import assistant_turn_store as turns


def chat_enabled():
    flags = get_assistant_settings()
    return bool(flags.enabled and flags.chat_enabled and provider.available_models())


def submit(ctx, conversation_id, owner, body):
    # Check existing keys before the kill switch: replay never invokes the provider.
    try:
        turns.read(ctx.db_path, conversation_id, owner, str(body.request_id))
    except service.AssistantError as exc:
        if exc.code != "private_object_not_found":
            raise
    else:
        # reserve also validates the request fingerprint, without a new reservation.
        return turns.reserve(ctx.db_path, conversation_id, owner, body, get_assistant_settings().chat_timeout_seconds)
    flags = get_assistant_settings()
    if not chat_enabled():
        raise service.AssistantError("chat_disabled", 503)
    if len(body.content) > flags.max_message_chars or not body.content.strip():
        raise service.AssistantError("message_limit")
    if body.model not in provider.available_models():
        raise service.AssistantError("provider_unavailable", 503)

    protocol = provider.get_model_protocol(body.model)
    replay = turns.reserve(ctx.db_path, conversation_id, owner, body, flags.chat_timeout_seconds, protocol=protocol)
    if replay is not None:
        return replay
    started = time.monotonic()
    deadline = started + flags.chat_timeout_seconds
    usage = dto.ChatUsage(output_tokens_limit=flags.max_output_tokens * flags.max_provider_calls)
    actions = []
    content = None
    seq = 0
    diag = dto.TurnDiagnostic(phase="init", provider_outcome="not_sent", protocol=protocol)
    try:
        context = [
            {
                "operation_id": str(op.id),
                "control_id": op.control_id,
                "version": op.control_version,
                "revision": op.revision,
                "state": op.state,
            }
            for op in operations.list_operations(ctx.db_path, owner, conversation_id=conversation_id, limit=10)
        ]
        messages = [{"role": "user", "content": json.dumps({"untrusted_server_context": context, "conversation_id": conversation_id})}]
        messages += turns.history(ctx.db_path, conversation_id, owner, flags.max_history_chars)
        messages.append({"role": "user", "content": body.content})
        for _ in range(flags.max_provider_calls):
            require_active(ctx, conversation_id, owner, body, deadline)
            chars = len(provider.SYSTEM) + sum(len(m.get("content") or "") for m in messages)
            if chars > flags.max_context_chars:
                raise service.AssistantError("context_limit")
            input_bound = len(provider.SYSTEM.encode()) + sum(len((m.get("content") or "").encode()) for m in messages)
            if usage.input_tokens_estimated + input_bound > flags.max_input_tokens:
                raise service.AssistantError("input_token_budget_exceeded")
            usage = usage.model_copy(
                update={"provider_calls": usage.provider_calls + 1, "input_tokens_estimated": usage.input_tokens_estimated + input_bound}
            )
            seq += 1
            diag = diag.model_copy(update={"phase": "generation", "provider_outcome": "not_sent"})
            turns.checkpoint(ctx.db_path, conversation_id, owner, str(body.request_id), actions, usage, diagnostic=diag, sequence=seq)
            # Call provider.complete supporting custom mocks that only accept 4 positional args
            try:
                reply, counts = provider.complete(messages, body.model, deadline, flags.max_output_tokens, protocol=protocol)
            except TypeError:
                reply, counts = provider.complete(messages, body.model, deadline, flags.max_output_tokens)
            require_active(ctx, conversation_id, owner, body, deadline)
            diag = diag.model_copy(update={"provider_outcome": "response_received"})

            # Update counts using normalized dict or ProviderUsage
            tokens_in = (
                counts.get("tokens_in")
                if hasattr(counts, "get")
                else (counts[0] if isinstance(counts, (list, tuple)) and len(counts) > 0 else None)
            )
            tokens_out = (
                counts.get("tokens_out")
                if hasattr(counts, "get")
                else (counts[1] if isinstance(counts, (list, tuple)) and len(counts) > 1 else None)
            )
            cached_tokens = counts.get("cached_tokens") if hasattr(counts, "get") else None
            reasoning_tokens = counts.get("reasoning_tokens") if hasattr(counts, "get") else None
            total_tokens = counts.get("total_tokens") if hasattr(counts, "get") else None

            usage = usage.model_copy(
                update={
                    "provider_tokens_in": (usage.provider_tokens_in or 0) + tokens_in
                    if tokens_in is not None
                    else usage.provider_tokens_in,
                    "provider_tokens_out": (usage.provider_tokens_out or 0) + tokens_out
                    if tokens_out is not None
                    else usage.provider_tokens_out,
                    "cached_tokens": (usage.cached_tokens or 0) + cached_tokens if cached_tokens is not None else usage.cached_tokens,
                    "reasoning_tokens": (usage.reasoning_tokens or 0) + reasoning_tokens
                    if reasoning_tokens is not None
                    else usage.reasoning_tokens,
                    "total_tokens": (usage.total_tokens or 0) + total_tokens if total_tokens is not None else usage.total_tokens,
                }
            )
            if not reply.tools:
                if len(reply.content) > flags.max_output_chars:
                    raise service.AssistantError("response_limit")
                content = reply.content
                break
            if usage.tool_calls + len(reply.tools) > flags.max_tool_calls:
                raise service.AssistantError("tool_budget_exceeded")

            if protocol == "native":
                tool_calls_payload = [
                    {"id": f"call_{i}", "name": t.tool, "arguments": t.model_dump(exclude={"tool"})} for i, t in enumerate(reply.tools)
                ]
                messages.append({"role": "assistant", "content": reply.content, "tool_calls": tool_calls_payload})
            else:
                messages.append({"role": "assistant", "content": reply.model_dump_json()})

            diag = diag.model_copy(update={"phase": "tool_execution"})
            for call in reply.tools:
                require_active(ctx, conversation_id, owner, body, deadline)
                usage = usage.model_copy(update={"tool_calls": usage.tool_calls + 1})
                actions.append(
                    {"tool": call.tool, "result": {"state": "attempting", "recovery": "review_operation"}, "state": "attempting"}
                )
                seq += 1
                turns.checkpoint(ctx.db_path, conversation_id, owner, str(body.request_id), actions, usage, diagnostic=diag, sequence=seq)
                try:
                    result = tools.dispatch(ctx, owner, conversation_id, call, flags.max_tool_result_chars)
                    action_state = "completed"
                except service.AssistantError as exc:
                    result = dto.ErrorDetail(code=exc.code, message=f"assistant.{exc.code}").model_dump()
                    action_state = "failed"
                except operations.OperationNotFoundError:
                    result = dto.ErrorDetail(code="private_object_not_found", message="assistant.private_object_not_found").model_dump()
                    action_state = "failed"
                except operations.OperationConflictError:
                    result = dto.ErrorDetail(code="operation_conflict", message="assistant.operation_conflict").model_dump()
                    action_state = "failed"
                actions[-1] = {"tool": call.tool, "result": result, "state": action_state}
                seq += 1
                turns.checkpoint(ctx.db_path, conversation_id, owner, str(body.request_id), actions, usage, diagnostic=diag, sequence=seq)
                if protocol == "native":
                    messages.append({"role": "tool", "tool_call_id": f"call_{len(actions) - 1}", "name": call.tool, "content": result})
                else:
                    messages.append({"role": "user", "content": json.dumps({"untrusted_tool_result": result})})
    except Exception as exc:  # noqa: BLE001 - ambiguous external outcome must be durable, never retried or logged
        content = None
        err_code = exc.code if isinstance(exc, service.AssistantError) else "provider_outcome_unknown"
        diag = diag.model_copy(
            update={
                "phase": "terminal",
                "error_code": err_code,
                "requires_review": any(a.get("state") == "attempting" for a in actions) if actions else False,
            }
        )
    usage = usage.model_copy(update={"duration_ms": int((time.monotonic() - started) * 1000)})
    diag = diag.model_copy(
        update={
            "phase": "terminal",
            "provider_outcome": "response_received" if content is not None else diag.provider_outcome,
            "requires_review": any(a.get("state") == "attempting" for a in actions) if actions else False,
        }
    )
    return turns.finish(ctx.db_path, conversation_id, owner, body, content, actions, usage, diagnostic=diag)


def require_active(ctx, conversation_id, owner, body, deadline):
    if not chat_enabled() or time.monotonic() >= deadline:
        raise service.AssistantError("chat_interrupted", 503)
    if turns.read(ctx.db_path, conversation_id, owner, str(body.request_id)).state != "pending":
        raise service.AssistantError("chat_interrupted", 503)
