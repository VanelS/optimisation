"""Durable, append-only business history for controls."""
from __future__ import annotations
import base64
import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4
from app.services.auth.owner_identity import extract_owner_id
def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
def occurrence_id(*parts: str) -> str:
    """Identifiant d'opération unique pour une action utilisateur répétable.

    La déduplication de `append_event` sert aux rejeux idempotents. Une action
    volontairement répétée (re-promotion, nouvel export, nouveau dépôt) doit
    produire un événement distinct, donc une clé de corrélation distincte.
    """
    return ":".join((*parts, uuid4().hex))
def owner_name(user: dict[str, Any] | None, *, system: bool = False) -> tuple[str | None, str]:
    if system:
        return None, "system"
    if not user:
        return None, "user"
    return extract_owner_id(user), "user"
def append_event(
    conn: sqlite3.Connection,
    *,
    control_id: str,
    action_type: str,
    description: str,
    result: str,
    user: dict[str, Any] | None = None,
    system: bool = False,
    operation_id: str | None = None,
    run_id: str | None = None,
    parent_run_id: str | None = None,
    control_version: str | None = None,
    metadata: dict[str, Any] | None = None,
    occurred_at: str | None = None,
) -> str:
    """Append one event on the caller-owned transaction."""
    author_id, origin = owner_name(user, system=system)
    event_id = str(uuid4())
    correlation_id = operation_id or event_id
    encoded_metadata = json.dumps(metadata or {}, ensure_ascii=True, separators=(",", ":"))
    conn.execute(
        """
        INSERT INTO history_events (
            event_id, correlation_id, control_id, run_id, parent_run_id,
            control_version, action_type, occurred_at, author_id, author_label,
            origin, result, description, metadata_json, provenance
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(correlation_id, action_type, result) DO NOTHING
        """,
        (
            event_id,
            correlation_id,
            control_id,
            run_id,
            parent_run_id,
            control_version,
            action_type,
            occurred_at or utc_now(),
            author_id,
            (user or {}).get("full_name") if not system else "System",
            origin,
            result,
            description,
            encoded_metadata,
            "current",
        ),
    )
    return event_id
def encode_cursor(occurred_at: str, event_id: str) -> str:
    value = json.dumps([occurred_at, event_id], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
def decode_cursor(value: str) -> tuple[str, str]:
    padded = value + "=" * (-len(value) % 4)
    try:
        occurred_at, event_id = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("curseur invalide") from exc
    if not isinstance(occurred_at, str) or not isinstance(event_id, str):
        raise ValueError("curseur invalide")
    return occurred_at, event_id
def list_events(
    conn: sqlite3.Connection,
    control_id: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
    mentions: str | None = None,
    actions: tuple[str, ...] = (),
) -> tuple[list[sqlite3.Row], str | None]:
    """Events of one control, newest first.

    ``mentions`` keeps the events whose metadata carries that exact value (a section code in
    the before/after rows of a settings change, or the row a decision was taken on).
    """
    conditions = ["control_id = ?"]
    params: list[Any] = [control_id]
    if mentions:
        # Same encoding as append_event, quotes included: "2F" does not match "2F1".
        conditions.append("instr(upper(metadata_json), upper(?)) > 0")
        params.append(json.dumps(mentions, ensure_ascii=True))
    if actions:
        conditions.append(f"action_type IN ({','.join('?' * len(actions))})")
        params.extend(actions)
    if cursor:
        occurred_at, event_id = decode_cursor(cursor)
        conditions.append("(occurred_at < ? OR (occurred_at = ? AND event_id < ?))")
        params.extend((occurred_at, occurred_at, event_id))
    params.append(limit + 1)
    rows = conn.execute(
        f"""
        SELECT event_id, correlation_id, control_id, run_id, parent_run_id,
               control_version, action_type, occurred_at, author_id, author_label,
               origin, result, description, metadata_json, provenance
        FROM history_events
        WHERE {" AND ".join(conditions)}
        ORDER BY occurred_at DESC, event_id DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(last["occurred_at"], last["event_id"])
        rows = rows[:limit]
    return rows, next_cursor
