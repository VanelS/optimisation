"""Synchronous storage of user profiles, per-row workflow state and analysis closure.
Callers own authorization and eligibility. SQLite access is blocking: call from synchronous endpoints only.
Workflow state lives beside, never inside, the versioned business evaluation.
"""
import json
import sqlite3
from pathlib import Path
from typing import Any
from app.core import database
from app.core.utils_io import now_iso
PROFILES = ("ccc", "datr")
STATES = ("a_traiter", "proposee_ccc", "validee")
class ProfileConflict(ValueError):
    """The profile is already granted to this email."""
class WorkflowConflict(ValueError):
    """The row is not in a state that accepts the requested transition."""
def normalize_email(value: str) -> str:
    return value.strip().lower()
# -- Profiles --------------------------------------------------------------
def list_profiles(path: Path) -> list[dict[str, Any]]:
    database.initialize_raw_db(path)
    rows = database.fetch_all(path, "SELECT id,email,profile,granted_by,granted_at FROM user_profiles ORDER BY email,profile")
    return [dict(row) for row in rows]
def profiles_of(path: Path, email: str | None) -> list[str]:
    """Profiles granted to an email, sorted; none for a missing email."""
    if not email or not email.strip():
        return []
    database.initialize_raw_db(path)
    rows = database.fetch_all(path, "SELECT profile FROM user_profiles WHERE email = ? ORDER BY profile", (normalize_email(email),))
    return [row["profile"] for row in rows]
def grant_profile(path: Path, email: str, profile: str, granted_by: str) -> dict[str, Any]:
    if profile not in PROFILES:
        raise ValueError("unknown profile")
    email = normalize_email(email)
    if not email or "@" not in email or len(email) > 320:
        raise ValueError("invalid email")
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        try:
            cursor = conn.execute(
                "INSERT INTO user_profiles (email, profile, granted_by, granted_at) VALUES (?, ?, ?, ?)",
                (email, profile, granted_by, now_iso()),
            )
        except sqlite3.IntegrityError:
            raise ProfileConflict("profile already granted") from None
        row = conn.execute("SELECT id,email,profile,granted_by,granted_at FROM user_profiles WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return dict(row)
def revoke_profile(path: Path, profile_id: int) -> bool:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        return conn.execute("DELETE FROM user_profiles WHERE id = ?", (profile_id,)).rowcount > 0
# -- Analysis closure ------------------------------------------------------
def get_analysis(path: Path, run_id: str) -> dict[str, Any]:
    """Open by default: a run without a row has never been closed."""
    database.initialize_raw_db(path)
    row = database.fetch_one(path, "SELECT * FROM categorization_analyses WHERE run_id = ?", (run_id,))
    if row is None:
        return {
            "run_id": run_id,
            "status": "ouverte",
            "closed_by": None,
            "closed_by_name": None,
            "closed_at": None,
            "reopened_by": None,
            "reopened_by_name": None,
            "reopened_at": None,
            "reopen_reason": None,
        }
    return dict(row)
def is_closed(path: Path, run_id: str) -> bool:
    return get_analysis(path, run_id)["status"] == "cloturee"
def close_analysis(path: Path, run_id: str, actor: str, actor_name: str | None) -> dict[str, Any]:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = now_iso()
        conn.execute(
            "INSERT INTO categorization_analyses (run_id,status,closed_by,closed_by_name,closed_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(run_id) DO UPDATE SET status='cloturee',closed_by=excluded.closed_by,"
            "closed_by_name=excluded.closed_by_name,closed_at=excluded.closed_at",
            (run_id, "cloturee", actor, actor_name, now),
        )
    return get_analysis(path, run_id)
def reopen_analysis(path: Path, run_id: str, actor: str, actor_name: str | None, reason: str) -> dict[str, Any]:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE categorization_analyses SET status='ouverte',reopened_by=?,reopened_by_name=?,reopened_at=?,reopen_reason=? "
            "WHERE run_id = ?",
            (actor, actor_name, now_iso(), reason, run_id),
        )
    return get_analysis(path, run_id)
# -- Row workflow ----------------------------------------------------------
def get_states(path: Path, run_id: str, row_uids: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Persisted workflow rows by row_uid; a row without one is 'a_traiter'."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(path, "SELECT * FROM categorization_workflow WHERE run_id = ?", (run_id,))
    states = {row["row_uid"]: dict(row) for row in rows}
    if row_uids is not None:
        wanted = set(row_uids)
        return {uid: state for uid, state in states.items() if uid in wanted}
    return states
def get_state(path: Path, run_id: str, row_uid: str) -> dict[str, Any] | None:
    return get_states(path, run_id, [row_uid]).get(row_uid)
def _append_event(
    conn: sqlite3.Connection,
    run_id: str,
    row_uid: str,
    kind: str,
    actor: str,
    actor_name: str | None,
    actor_profile: str | None,
    detail: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO categorization_workflow_events (run_id,row_uid,kind,actor,actor_name,actor_profile,detail_json,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (run_id, row_uid, kind, actor, actor_name, actor_profile, json.dumps(detail, ensure_ascii=False), now_iso()),
    )
def record_event(
    path: Path, run_id: str, row_uid: str, kind: str, actor: str, actor_name: str | None, actor_profile: str | None, detail: dict[str, Any]
) -> None:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        _append_event(conn, run_id, row_uid, kind, actor, actor_name, actor_profile, detail)
def mark_proposed(
    path: Path, run_id: str, row_uids: list[str], actor: str, actor_name: str | None, details: dict[str, dict[str, Any]]
) -> None:
    """A CC&C modification (re)opens the row for DATR review and clears any previous decision."""
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        now = now_iso()
        for uid in row_uids:
            conn.execute(
                "INSERT INTO categorization_workflow (run_id,row_uid,workflow_state,decision,decided_by,decided_by_name,decided_at,"
                "author_name,updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(run_id,row_uid) DO UPDATE SET workflow_state='proposee_ccc',decision=NULL,decided_by=NULL,"
                "decided_by_name=NULL,decided_at=NULL,author_name=excluded.author_name,updated_at=excluded.updated_at",
                (run_id, uid, "proposee_ccc", None, None, None, None, actor_name, now),
            )
            _append_event(conn, run_id, uid, "proposition_ccc", actor, actor_name, "ccc", details.get(uid, {}))
def mark_validated(path: Path, run_id: str, row_uid: str, actor: str, actor_name: str | None, profile: str, detail: dict[str, Any]) -> None:
    """Record a validation made through the evaluation status (no separate decision value is stored for it)."""
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        now = now_iso()
        conn.execute(
            "INSERT INTO categorization_workflow (run_id,row_uid,workflow_state,decision,decided_by,decided_by_name,decided_at,"
            "author_name,updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(run_id,row_uid) DO UPDATE SET workflow_state='validee',decision=excluded.decision,"
            "decided_by=excluded.decided_by,decided_by_name=excluded.decided_by_name,decided_at=excluded.decided_at,"
            "updated_at=excluded.updated_at",
            (run_id, row_uid, "validee", "app", actor, actor_name, now, None, now),
        )
        _append_event(conn, run_id, row_uid, "decision_datr", actor, actor_name, profile, detail)
def decide(
    path: Path,
    run_id: str,
    row_uids: list[str],
    decision: str,
    actor: str,
    actor_name: str | None,
    reason: str | None,
    authors: dict[str, str | None],
    implicit_proposed: frozenset[str] = frozenset(),
    *,
    enforce: bool = True,
) -> list[str]:
    """Atomically validate or return rows; raises WorkflowConflict naming every row that cannot take the decision.
    `implicit_proposed` holds rows saved before the workflow existed: business values without a workflow row.
    """
    if decision not in ("ccc", "app", "return"):
        raise ValueError("unknown decision")
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = {
            uid: conn.execute("SELECT * FROM categorization_workflow WHERE run_id = ? AND row_uid = ?", (run_id, uid)).fetchone()
            for uid in row_uids
        }
        blocked = []
        for uid, row in current.items() if enforce else ():
            state = row["workflow_state"] if row is not None else ("proposee_ccc" if uid in implicit_proposed else "a_traiter")
            # Validating CC&C needs a CC&C proposal; keeping the application proposal needs none; returning needs a proposal.
            wrong_state = (decision in ("ccc", "return") and state != "proposee_ccc") or (decision == "app" and state == "validee")
            own_proposal = decision != "return" and authors.get(uid) is not None and authors[uid] == actor
            if wrong_state or own_proposal:
                blocked.append(uid)
        if blocked:
            raise WorkflowConflict(json.dumps(blocked))
        now = now_iso()
        for uid in row_uids:
            if decision == "return":
                conn.execute(
                    "UPDATE categorization_workflow SET workflow_state='a_traiter',decision=NULL,decided_by=NULL,"
                    "decided_by_name=NULL,decided_at=NULL,updated_at=? WHERE run_id=? AND row_uid=?",
                    (now, run_id, uid),
                )
            else:
                conn.execute(
                    "INSERT INTO categorization_workflow (run_id,row_uid,workflow_state,decision,decided_by,decided_by_name,decided_at,"
                    "author_name,updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(run_id,row_uid) DO UPDATE SET workflow_state='validee',decision=excluded.decision,"
                    "decided_by=excluded.decided_by,decided_by_name=excluded.decided_by_name,decided_at=excluded.decided_at,"
                    "updated_at=excluded.updated_at",
                    (run_id, uid, "validee", decision, actor, actor_name, now, None, now),
                )
            _append_event(conn, run_id, uid, f"decision_{decision}", actor, actor_name, "datr", {"reason": reason})
    return row_uids
def list_events(path: Path, run_id: str, row_uid: str) -> list[dict[str, Any]]:
    database.initialize_raw_db(path)
    rows = database.fetch_all(
        path,
        "SELECT kind,actor,actor_name,actor_profile,detail_json,created_at FROM categorization_workflow_events "
        "WHERE run_id = ? AND row_uid = ? ORDER BY id",
        (run_id, row_uid),
    )
    events = []
    for row in rows:
        record = dict(row)
        record["detail"] = json.loads(record.pop("detail_json"))
        events.append(record)
    return events

