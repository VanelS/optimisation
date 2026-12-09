"""Native, owner-scoped persistence; initialize the same run DB through v17 first.

Owners are server-derived chat identities, never client payload fields.
Reservation never enqueues a run.
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4
from app.core import database
from app.schemas.assistant import (
    AssistantOperation,
    OperationConfirmation,
    OperationDraft,
    OperationPreparation,
    OperationReservation,
)
DEFAULT_PREPARATION_TTL = timedelta(minutes=30)
class OperationNotFoundError(LookupError):
    """Map absent and foreign private objects identically to HTTP 404."""
class OperationConflictError(ValueError):
    """Map stale revisions, immutable states and conflicting keys to HTTP 409."""
class OperationExpiredError(OperationConflictError):
    """Preparation expired; a new operation is required."""
def _utc_now() -> str:
    return datetime.now(UTC).isoformat()
def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
def _operation(row: sqlite3.Row) -> AssistantOperation:
    fields = dict(row)
    for name in ("sources", "snapshots", "preparation", "capabilities", "warnings", "estimation"):
        raw = fields.pop(f"{name}_json")
        fields[name] = json.loads(raw) if raw is not None else None
    return AssistantOperation.model_validate(fields)
def _get(conn: sqlite3.Connection, operation_id: str, owner_id: str) -> AssistantOperation:
    row = conn.execute(
        "SELECT * FROM assistant_operations WHERE id = ? AND owner_id = ?",
        (operation_id, owner_id),
    ).fetchone()
    if row is None:
        raise OperationNotFoundError("Operation not found.")
    return _operation(row)
def _require_conversation(conn: sqlite3.Connection, conversation_id: str, owner_id: str) -> None:
    row = conn.execute(
        "SELECT 1 FROM chat_conversations WHERE id = ? AND owner_id = ? AND mode = 'assistant'",
        (conversation_id, owner_id),
    ).fetchone()
    if row is None:
        raise OperationNotFoundError("Conversation not found.")
def _expire(conn: sqlite3.Connection, owner_id: str, now: str) -> None:
    conn.execute(
        "UPDATE assistant_operations SET state = 'expired', updated_at = ? WHERE owner_id = ? AND state = 'prepared' AND expires_at <= ?",
        (now, owner_id, now),
    )
def _require_editable(operation: AssistantOperation, revision: int) -> None:
    if operation.state == "expired":
        raise OperationExpiredError("Preparation expired.")
    if operation.state == "submitted":
        raise OperationConflictError("Submitted operations are immutable.")
    if operation.revision != revision:
        raise OperationConflictError("Operation revision changed.")
def create_operation(
    path: Path,
    *,
    owner_id: str,
    conversation_id: str,
    draft: OperationDraft,
) -> AssistantOperation:
    if not owner_id.strip():
        raise ValueError("Server-derived owner is required.")
    operation_id, now = str(uuid4()), _utc_now()
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_conversation(conn, conversation_id, owner_id)
        conn.execute(
            "INSERT INTO assistant_operations (id, owner_id, conversation_id, control_id, control_version, "
            "definition_sha, sources_json, control_date, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                operation_id,
                owner_id,
                conversation_id,
                draft.control_id,
                draft.control_version,
                draft.definition_sha,
                _json(draft.sources),
                draft.control_date.isoformat() if draft.control_date else None,
                now,
                now,
            ),
        )
        return _get(conn, operation_id, owner_id)
def get_operation(path: Path, operation_id: str, owner_id: str) -> AssistantOperation:
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _expire(conn, owner_id, _utc_now())
        return _get(conn, operation_id, owner_id)
def list_operations(
    path: Path,
    owner_id: str,
    *,
    conversation_id: str | None = None,
    limit: int = 30,
    offset: int = 0,
) -> list[AssistantOperation]:
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Invalid pagination.")
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _expire(conn, owner_id, _utc_now())
        clause = " AND conversation_id = ?" if conversation_id is not None else ""
        params = (owner_id, conversation_id, limit, offset) if clause else (owner_id, limit, offset)
        rows = conn.execute(
            "SELECT * FROM assistant_operations WHERE owner_id = ?" + clause + " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
            params,
        ).fetchall()
        return [_operation(row) for row in rows]
def update_operation(
    path: Path,
    operation_id: str,
    *,
    owner_id: str,
    revision: int,
    draft: OperationDraft,
) -> AssistantOperation:
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = _utc_now()
        operation = _get(conn, operation_id, owner_id)
        _require_editable(operation, revision)
        if operation.expires_at is not None and operation.expires_at <= datetime.fromisoformat(now):
            raise OperationExpiredError("Preparation expired.")
        _require_conversation(conn, operation.conversation_id, owner_id)
        conn.execute(
            "UPDATE assistant_operations SET control_id = ?, control_version = ?, definition_sha = ?, "
            "sources_json = ?, control_date = ?, revision = revision + 1, state = 'draft', "
            "snapshots_json = '{}', preparation_json = NULL, preparation_fingerprint = NULL, "
            "capabilities_json = '{}', warnings_json = '[]', estimation_json = '{}', "
            "expires_at = NULL, prepared_at = NULL, updated_at = ? WHERE id = ? AND owner_id = ?",
            (
                draft.control_id,
                draft.control_version,
                draft.definition_sha,
                _json(draft.sources),
                draft.control_date.isoformat() if draft.control_date else None,
                now,
                operation_id,
                owner_id,
            ),
        )
        return _get(conn, operation_id, owner_id)
def prepare_operation(
    path: Path,
    operation_id: str,
    *,
    owner_id: str,
    revision: int,
    preparation: OperationPreparation,
    ttl: timedelta = DEFAULT_PREPARATION_TTL,
) -> AssistantOperation:
    if ttl <= timedelta(0):
        raise ValueError("Preparation TTL must be positive.")
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = _get(conn, operation_id, owner_id)
        _require_editable(operation, revision)
        _require_conversation(conn, operation.conversation_id, owner_id)
        now = datetime.fromisoformat(_utc_now())
        if operation.expires_at is not None and operation.expires_at <= now:
            raise OperationExpiredError("Preparation expired.")
        if preparation.definition_sha != operation.definition_sha:
            raise OperationConflictError("Control definition changed.")
        if set(preparation.snapshots) != set(operation.sources):
            raise OperationConflictError("Snapshots must cover exactly the selected sources.")
        conn.execute(
            "UPDATE assistant_operations SET state = 'prepared', revision = revision + 1, snapshots_json = ?, "
            "preparation_json = ?, preparation_fingerprint = ?, capabilities_json = ?, warnings_json = ?, "
            "estimation_json = ?, expires_at = ?, prepared_at = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
            (
                _json({key: snapshot.model_dump() for key, snapshot in preparation.snapshots.items()}),
                _json(preparation.content),
                preparation.fingerprint,
                _json(preparation.capabilities),
                _json(preparation.warnings),
                _json(preparation.estimation),
                (now + ttl).isoformat(),
                now.isoformat(),
                now.isoformat(),
                operation_id,
                owner_id,
            ),
        )
        return _get(conn, operation_id, owner_id)
def reserve_operation_on_connection(
    conn: sqlite3.Connection,
    *,
    owner_id: str,
    confirmation: OperationConfirmation,
    execution_sources: dict[str, str] | None = None,
    launched_by: str | None = None,
    execution_manifest: dict[str, Any] | None = None,
    run_id: str | None = None,
) -> OperationReservation:
    """Caller owns BEGIN IMMEDIATE, commit/rollback and a sqlite3.Row connection.

    Pass only a server-verified confirmation after policy/SHA checks. Replays use
    the durable operation, without touching the conversation, run or any queue.
    This primitive has no internal commit; failure requires caller rollback.
    """
    if not conn.in_transaction:
        raise RuntimeError("Reservation requires a caller-owned BEGIN IMMEDIATE transaction.")
    operation_id, key = str(confirmation.operation_id), str(confirmation.key)
    operation = _get(conn, operation_id, owner_id)
    reserved = conn.execute(
        "SELECT * FROM assistant_operations WHERE owner_id = ? AND idempotency_key = ?",
        (owner_id, key),
    ).fetchone()
    if reserved is not None:
        existing = _operation(reserved)
        if (
            existing.id != confirmation.operation_id
            or existing.revision != confirmation.revision
            or existing.preparation_fingerprint != confirmation.preparation_fingerprint
            or existing.request_fingerprint != confirmation.request_fingerprint
        ):
            raise OperationConflictError("Idempotency key reserved for a different request.")
        return OperationReservation(operation=existing, replayed=True)
    _require_editable(operation, confirmation.revision)
    if operation.state != "prepared" or operation.preparation_fingerprint != confirmation.preparation_fingerprint:
        raise OperationConflictError("Prepared confirmation does not match.")
    now = _utc_now()
    if operation.expires_at is None or operation.expires_at <= datetime.fromisoformat(now):
        _expire(conn, owner_id, now)
        raise OperationExpiredError("Preparation expired.")
    _require_conversation(conn, operation.conversation_id, owner_id)
    if execution_sources is None:
        raise OperationConflictError("Server-resolved execution filenames are required.")
    if set(execution_sources) != set(operation.sources) or any(
        not filename or Path(filename).name != filename or "/" in filename or "\\" in filename or filename in {".", ".."} or ":" in filename
        for filename in execution_sources.values()
    ):
        raise OperationConflictError("Execution filenames must cover exactly the selected sources.")
    if any(
        hashlib.sha256(b"hermes-assistant-input-v1\0" + filename.encode("utf-8")).hexdigest() != operation.sources[name]
        for name, filename in execution_sources.items()
    ):
        raise OperationConflictError("Execution filenames do not match the selected input references.")
    run_id = run_id or str(uuid4())
    if execution_manifest is not None:
        from app.services.execution_manifest import verify_execution_capture
        verify_execution_capture(execution_manifest)
        if (
            execution_manifest["run_id"] != run_id
            or execution_manifest["control_id"] != operation.control_id
            or execution_manifest["control_version"] != operation.control_version
            or {name: entry["sha256"] for name, entry in execution_manifest["inputs"].items()}
            != {name: snapshot.sha256 for name, snapshot in operation.snapshots.items()}
        ):
            raise OperationConflictError("Execution capture does not match preparation.")
    # create_execution opens its own transaction; this insert must share ours.
    conn.execute(
        "INSERT INTO executions (run_id, control_id, control_version, status, sources_json, "
        "sources_sha_json, started_at, control_date, launched_by) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?)",
        (
            run_id,
            operation.control_id,
            operation.control_version,
            # Shared execution reads must never expose the private snapshot paths.
            _json(execution_sources),
            _json({name: snapshot.sha256 for name, snapshot in operation.snapshots.items()}),
            now,
            operation.control_date.isoformat() if operation.control_date else None,
            launched_by,
        ),
    )
    if execution_manifest is not None:
        conn.execute(
            "UPDATE executions SET transform_metrics_json = ? WHERE run_id = ?",
            (_json({"execution_manifest": execution_manifest}), run_id),
        )
    conn.execute(
        "UPDATE assistant_operations SET state = 'submitted', idempotency_key = ?, request_fingerprint = ?, "
        "run_id = ?, submitted_at = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
        (key, confirmation.request_fingerprint, run_id, now, now, operation_id, owner_id),
    )
    return OperationReservation(operation=_get(conn, operation_id, owner_id), replayed=False)
def reserve_operation(
    path: Path,
    *,
    owner_id: str,
    confirmation: OperationConfirmation,
    execution_sources: dict[str, str] | None = None,
    launched_by: str | None = None,
) -> OperationReservation:
    """Commit one reservation and queued run, or replay it. Never enqueue here."""
    expired = None
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = reserve_operation_on_connection(
                conn,
                owner_id=owner_id,
                confirmation=confirmation,
                execution_sources=execution_sources,
                launched_by=launched_by,
            )
        except OperationExpiredError as exc:
            expired = exc
    if expired is not None:
        raise expired
    return result
