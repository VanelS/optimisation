"""Synchronous storage of bulk-by-filter categorization jobs (progress tracking).
One active (queued or running) job per run. A job whose worker disappeared (process restart) would stay active
forever: an active job whose heartbeat (``updated_at``) is older than its staleness window is reported as failed
``interrupted`` and no longer blocks the run. SQLite access is blocking: call from synchronous code only.
"""
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from app.core import database
from app.core.utils_io import now_iso
ACTIONS = ("ccc", "decision")
ACTIVE = ("queued", "running")
# A running job writes a heartbeat at least once per chunk (well under a minute); a queued job may wait for the
# jobs submitted before it. Beyond these windows the worker is considered gone.
STALE_SECONDS = {"running": 15 * 60, "queued": 30 * 60}
DETAIL_MAX_UIDS = 100
class BulkJobActive(ValueError):
    """Another bulk job is already queued or running for this run."""
    def __init__(self, job: dict[str, Any]):
        super().__init__("categorization_bulk_job_active")
        self.job = job
def _public(row: Any) -> dict[str, Any]:
    """Public job; ``skipped`` (rows left out as ineligible) is kept in the detail column, no schema change."""
    record = dict(row)
    detail = record.pop("error_detail_json")
    parsed = json.loads(detail) if detail else {}
    record["skipped"] = int(parsed.pop("skipped", 0) or 0)
    record["error_detail"] = parsed or None
    return record
def _stale(record: dict[str, Any], now: datetime) -> bool:
    if record["status"] not in ACTIVE:
        return False
    updated = datetime.fromisoformat(record["updated_at"])
    return (now - updated).total_seconds() > STALE_SECONDS[record["status"]]
def _expire(conn: Any, run_id: str) -> None:
    """Fail the run's active jobs whose worker no longer reports progress."""
    now = datetime.now(UTC)
    rows = conn.execute("SELECT * FROM categorization_bulk_jobs WHERE run_id = ? AND status IN ('queued','running')", (run_id,)).fetchall()
    for row in rows:
        if _stale(dict(row), now):
            stamp = now_iso()
            conn.execute(
                "UPDATE categorization_bulk_jobs SET status='failed', error_code='interrupted', updated_at=?, ended_at=? "
                "WHERE job_id = ? AND status IN ('queued','running')",
                (stamp, stamp, row["job_id"]),
            )
def create_job(path: Path, run_id: str, action: str, total: int, author: str, skipped: int = 0) -> dict[str, Any]:
    """Atomically create a queued job, refusing a second active job for the same run."""
    if action not in ACTIONS:
        raise ValueError("unknown bulk action")
    if type(total) is not int or total < 0:
        raise ValueError("total must be a nonnegative integer")
    if type(skipped) is not int or skipped < 0:
        raise ValueError("skipped must be a nonnegative integer")
    initial_detail = json.dumps({"skipped": skipped}) if skipped else None
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _expire(conn, run_id)
        active = conn.execute(
            "SELECT * FROM categorization_bulk_jobs WHERE run_id = ? AND status IN ('queued','running') LIMIT 1", (run_id,)
        ).fetchone()
        if active is not None:
            raise BulkJobActive(_public(active))
        job_id, now = uuid4().hex, now_iso()
        conn.execute(
            "INSERT INTO categorization_bulk_jobs "
            "(job_id,run_id,action,status,total,processed,author,created_at,updated_at,error_detail_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job_id, run_id, action, "queued", total, 0, author, now, now, initial_detail),
        )
        row = conn.execute("SELECT * FROM categorization_bulk_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return _public(row)
def get_job(path: Path, run_id: str, job_id: str) -> dict[str, Any] | None:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        _expire(conn, run_id)
        row = conn.execute("SELECT * FROM categorization_bulk_jobs WHERE run_id = ? AND job_id = ?", (run_id, job_id)).fetchone()
        return _public(row) if row is not None else None
def active_job(path: Path, run_id: str) -> dict[str, Any] | None:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        _expire(conn, run_id)
        row = conn.execute(
            "SELECT * FROM categorization_bulk_jobs WHERE run_id = ? AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        return _public(row) if row is not None else None
def mark_running(path: Path, job_id: str, total: int) -> None:
    now = now_iso()
    database.execute(
        path,
        "UPDATE categorization_bulk_jobs SET status='running', total=?, started_at=?, updated_at=? WHERE job_id = ?",
        (total, now, now, job_id),
    )
def set_progress(path: Path, job_id: str, processed: int) -> None:
    """Progress and heartbeat, written once per chunk."""
    database.execute(
        path,
        "UPDATE categorization_bulk_jobs SET processed=?, updated_at=? WHERE job_id = ?",
        (processed, now_iso(), job_id),
    )
def finish(path: Path, job_id: str, *, error_code: str | None = None, detail: dict[str, Any] | None = None) -> None:
    """Terminal state: succeeded without error code, failed otherwise (row lists are truncated)."""
    if detail and isinstance(detail.get("row_uids"), list):
        uids = detail["row_uids"]
        detail = {**detail, "row_uids": uids[:DETAIL_MAX_UIDS], "row_uid_count": len(uids)}
    now = now_iso()
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT error_detail_json FROM categorization_bulk_jobs WHERE job_id = ?", (job_id,)).fetchone()
        previous = json.loads(row["error_detail_json"]) if row is not None and row["error_detail_json"] else {}
        merged = {**({"skipped": previous["skipped"]} if previous.get("skipped") else {}), **(detail or {})}
        conn.execute(
            "UPDATE categorization_bulk_jobs SET status=?, error_code=?, error_detail_json=?, updated_at=?, ended_at=? WHERE job_id = ?",
            (
                "failed" if error_code else "succeeded",
                error_code,
                json.dumps(merged, ensure_ascii=False) if merged else None,
                now,
                now,
                job_id,
            ),
        )

