"""Native durable turn reservations, independent of ORM transactions and run logs."""
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from app.core import database
from app.schemas import assistant_api as dto
from app.services.ai.assistant_service import AssistantError
from app.services.stores.assistant_operation_store import _require_conversation
from app.services.stores.chat_history_store import _derive_title
NOTICE_VERSION = "chat-paid-v1"
def acknowledged(path, conversation_id, owner):
    row = database.fetch_one(
        path,
        "SELECT notice_version FROM assistant_chat_acknowledgements WHERE conversation_id = ? AND owner_id = ?",
        (conversation_id, owner),
    )
    return bool(row and row[0] == NOTICE_VERSION)
def acknowledge(path, conversation_id, owner):
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_conversation(conn, conversation_id, owner)
        conn.execute(
            "INSERT OR REPLACE INTO assistant_chat_acknowledgements VALUES (?, ?, ?, ?)",
            (owner, conversation_id, NOTICE_VERSION, datetime.now(UTC).isoformat()),
        )
def _get(conn, conversation_id, owner, request_id):
    _require_conversation(conn, conversation_id, owner)
    row = conn.execute(
        "SELECT * FROM assistant_chat_turns WHERE owner_id = ? AND request_id = ? AND conversation_id = ?",
        (owner, request_id, conversation_id),
    ).fetchone()
    if row is None:
        raise AssistantError("private_object_not_found", 404)
    return row
def project(row, replayed=False):
    state = row["state"]
    diagnostic_raw = row["diagnostic_json"] if "diagnostic_json" in row.keys() else "{}"
    diagnostic_dict = json.loads(diagnostic_raw or "{}")
    diagnostic = dto.TurnDiagnostic.model_validate(diagnostic_dict) if diagnostic_dict else None
    sequence = int(row["sequence"]) if "sequence" in row.keys() and row["sequence"] is not None else 0
    error = None
    if state == "ambiguous":
        err_code = diagnostic.error_code if diagnostic and diagnostic.error_code else "provider_outcome_unknown"
        error = dto.ErrorDetail(
            code=err_code,
            message=f"assistant.{err_code}",
            recovery="review_actions_then_new_request",
        )
    return dto.TurnRead(
        request_id=row["request_id"],
        conversation_id=row["conversation_id"],
        state=state,
        replayed=replayed,
        messages=json.loads(row["response_json"] or "[]"),
        actions=json.loads(row["actions_json"]),
        usage=json.loads(row["usage_json"]),
        error=error,
        diagnostic=diagnostic,
        sequence=sequence,
    )
def read(path, conversation_id, owner, request_id):
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _expire(conn)
        return project(_get(conn, conversation_id, owner, request_id), True)
def _expire(conn):
    conn.execute(
        "UPDATE assistant_chat_turns SET state = 'ambiguous', updated_at = ? WHERE state = 'pending' AND deadline_at <= ?",
        (datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat()),
    )
def reserve(path, conversation_id, owner, body, timeout, protocol="json"):
    fingerprint = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    now = datetime.now(UTC)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_conversation(conn, conversation_id, owner)
        _expire(conn)
        existing = conn.execute(
            "SELECT * FROM assistant_chat_turns WHERE owner_id = ? AND request_id = ?", (owner, str(body.request_id))
        ).fetchone()
        if existing:
            if existing["conversation_id"] != conversation_id or existing["request_sha"] != fingerprint:
                raise AssistantError("request_id_conflict", 409)
            return project(existing, True)
        if not acknowledged(path, conversation_id, owner):
            raise AssistantError("chat_acknowledgement_required", 409)
        if conn.execute(
            "SELECT 1 FROM assistant_chat_turns WHERE owner_id = ? AND conversation_id = ? AND state = 'pending'", (owner, conversation_id)
        ).fetchone():
            raise AssistantError("conversation_busy", 409)
        diag = dto.TurnDiagnostic(phase="init", provider_outcome="not_sent", protocol=protocol)
        conn.execute(
            "INSERT INTO assistant_chat_turns (owner_id, request_id, conversation_id, request_sha, state, "
            "question, model, diagnostic_json, sequence, created_at, deadline_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, 0, ?, ?, ?)",
            (
                owner,
                str(body.request_id),
                conversation_id,
                fingerprint,
                body.content,
                body.model,
                diag.model_dump_json(),
                now.isoformat(),
                (now + timedelta(seconds=timeout)).isoformat(),
                now.isoformat(),
            ),
        )
    return None
def history(path, conversation_id, owner, max_chars):
    conn = database.get_connection(path)
    _require_conversation(conn, conversation_id, owner)
    rows = conn.execute(
        "SELECT question, response_json FROM assistant_chat_turns WHERE owner_id = ? "
        "AND conversation_id = ? AND state = 'completed' ORDER BY created_at DESC LIMIT 10",
        (owner, conversation_id),
    ).fetchall()
    pairs, size = [], 0
    for row in rows:
        messages = json.loads(row["response_json"])
        pair_size = sum(len(m["content"]) for m in messages)
        if size + pair_size > max_chars:
            break
        size += pair_size
        pairs.append([{"role": m["role"], "content": m["content"]} for m in messages])
    return [message for pair in reversed(pairs) for message in pair]
def checkpoint(path, conversation_id, owner, request_id, actions, usage, diagnostic=None, sequence=None):
    now = datetime.now(UTC).isoformat()
    with database.transaction(path) as conn:
        diag_json = diagnostic.model_dump_json() if diagnostic is not None else None
        if sequence is not None and diag_json is not None:
            conn.execute(
                "UPDATE assistant_chat_turns SET actions_json = ?, usage_json = ?, "
                "diagnostic_json = ?, sequence = ?, updated_at = ? "
                "WHERE owner_id = ? AND conversation_id = ? AND request_id = ? AND state = 'pending'",
                (json.dumps(actions), usage.model_dump_json(), diag_json, sequence, now, owner, conversation_id, request_id),
            )
        elif diag_json is not None:
            conn.execute(
                "UPDATE assistant_chat_turns SET actions_json = ?, usage_json = ?, "
                "diagnostic_json = ?, updated_at = ? "
                "WHERE owner_id = ? AND conversation_id = ? AND request_id = ? AND state = 'pending'",
                (json.dumps(actions), usage.model_dump_json(), diag_json, now, owner, conversation_id, request_id),
            )
        else:
            conn.execute(
                "UPDATE assistant_chat_turns SET actions_json = ?, usage_json = ?, updated_at = ? "
                "WHERE owner_id = ? AND conversation_id = ? AND request_id = ? AND state = 'pending'",
                (json.dumps(actions), usage.model_dump_json(), now, owner, conversation_id, request_id),
            )
def finish(path, conversation_id, owner, body, content, actions, usage, diagnostic=None):
    now = datetime.now(UTC).isoformat()
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _get(conn, conversation_id, owner, str(body.request_id))
        if row["state"] != "pending" or row["deadline_at"] <= now:
            content = None
        messages = []
        if content is not None:
            seq = conn.execute(
                "SELECT COALESCE(MAX(sequence), -1) + 1 FROM chat_messages WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()[0]
            for index, (role, text) in enumerate((("user", body.content), ("assistant", content))):
                message = {"id": str(uuid4()), "sequence": seq + index, "role": role, "content": text, "created_at": now}
                conn.execute(
                    "INSERT INTO chat_messages (id, conversation_id, sequence, role, content, model, "
                    "request_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        message["id"],
                        conversation_id,
                        seq + index,
                        role,
                        text,
                        body.model if index else None,
                        None if index else str(body.request_id),
                        now,
                    ),
                )
                messages.append(message)
            conn.execute(
                "UPDATE chat_conversations SET updated_at = ?, model = ? WHERE id = ? AND owner_id = ? AND mode = 'assistant'",
                (now, body.model, conversation_id, owner),
            )
            if seq == 0:
                conn.execute(
                    "UPDATE chat_conversations SET title = ? WHERE id = ? AND owner_id = ? AND mode = 'assistant'",
                    (_derive_title(body.content), conversation_id, owner),
                )
        diag = diagnostic
        if diag is None:
            prev_diag = json.loads(row["diagnostic_json"] or "{}") if "diagnostic_json" in row.keys() else {}
            diag = dto.TurnDiagnostic(
                phase="terminal",
                provider_outcome="response_received" if content is not None else prev_diag.get("provider_outcome", "unknown"),
                protocol=prev_diag.get("protocol", "json"),
                requires_review=any(a.get("state") == "attempting" for a in actions) if actions else False,
            )
        conn.execute(
            "UPDATE assistant_chat_turns SET state = ?, response_json = ?, actions_json = ?, usage_json = ?, "
            "diagnostic_json = ?, sequence = sequence + 1, updated_at = ? "
            "WHERE owner_id = ? AND request_id = ? AND conversation_id = ? AND state = 'pending'",
            (
                "completed" if content is not None else "ambiguous",
                json.dumps(messages),
                json.dumps(actions),
                usage.model_dump_json(),
                diag.model_dump_json(),
                now,
                owner,
                str(body.request_id),
                conversation_id,
            ),
        )
        return project(_get(conn, conversation_id, owner, str(body.request_id)))
