"""Synchronous, versioned evaluation storage; callers validate the complete state."""
import json
import sqlite3
from pathlib import Path
from typing import Any
from app.core import database
from app.core.utils_io import now_iso
from app.domain.categorization_evaluations import EXTENDED_FIELDS
BASE_FIELDS = ("business_macro", "business_submacro", "status", "reason", "comment_code")
STATE_FIELDS = (*BASE_FIELDS, *EXTENDED_FIELDS)
def _state_values(state: dict[str, Any]) -> tuple:
    return tuple(state.get(field) for field in STATE_FIELDS)
_ASSIGNMENTS = ", ".join(f"{field} = ?" for field in STATE_FIELDS)
_COLUMNS = ", ".join(STATE_FIELDS)
_PLACEHOLDERS = ", ".join("?" for _ in STATE_FIELDS)
def _baseline_value(item: dict[str, Any], field: str) -> Any:
    """Excel baseline columns, completed by the persisted state captured at preview for the fields the workbook does not carry."""
    baseline = item["baseline"]
    if field in baseline:
        return baseline[field]
    return (item.get("before") or {}).get(field)
class EvaluationVersionConflict(ValueError):
    """The expected version no longer matches the run-local evaluation."""
def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    record = dict(row)
    record["publication"] = json.loads(record.pop("publication_json"))
    return record
def get_evaluation(path: Path, run_id: str, row_uid: str) -> dict[str, Any] | None:
    """Return the persisted state, or None (an unsaved evaluation has version zero)."""
    database.initialize_raw_db(path)
    row = database.fetch_one(path, "SELECT * FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, row_uid))
    return _row_to_dict(row) if row is not None else None
def list_evaluations(path: Path, run_id: str) -> list[dict[str, Any]]:
    """Read all persisted states for one run, ordered by occurrence identity."""
    database.initialize_raw_db(path)
    rows = database.fetch_all(path, "SELECT * FROM categorization_evaluations WHERE run_id = ? ORDER BY row_uid", (run_id,))
    return [_row_to_dict(row) for row in rows]
def save_evaluation(
    path: Path,
    run_id: str,
    row_uid: str,
    *,
    expected_version: int,
    state: dict[str, Any],
    initial_macro: str | None,
    initial_submacro: str | None,
    publication: dict[str, Any],
    author: str,
) -> dict[str, Any]:
    """Atomically save a complete state and revision, including accepted no-ops.
    The caller owns eligibility, PATCH merging and business validation. Initial
    categories and publication are captured only on creation and ignored later.
    SQLite access is blocking: call from synchronous endpoints, not an async def.
    """
    if type(expected_version) is not int or expected_version < 0:
        raise ValueError("expected_version must be a nonnegative integer")
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT * FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, row_uid)).fetchone()
        version = current["version"] if current is not None else 0
        if version != expected_version:
            raise EvaluationVersionConflict("categorization_evaluation.version_conflict")
        version += 1
        now = now_iso()
        values = (*_state_values(state), version, author, now)
        if current is None:
            conn.execute(
                f"INSERT INTO categorization_evaluations ({_COLUMNS}, "
                "version, author, updated_at, run_id, row_uid, initial_macro, initial_submacro, publication_json, created_at) "
                f"VALUES ({_PLACEHOLDERS}, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*values, run_id, row_uid, initial_macro, initial_submacro, json.dumps(publication, ensure_ascii=False), now),
            )
        else:
            conn.execute(
                f"UPDATE categorization_evaluations SET {_ASSIGNMENTS}, "
                "version = ?, author = ?, updated_at = ? WHERE run_id = ? AND row_uid = ?",
                (*values, run_id, row_uid),
            )
        saved = conn.execute("SELECT * FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, row_uid)).fetchone()
        assert saved is not None
        result = _row_to_dict(saved)
        conn.execute(
            "INSERT INTO categorization_evaluation_revisions (run_id, row_uid, version, state_json, author, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, row_uid, version, json.dumps(result, ensure_ascii=False), author, now),
        )
        return result
class BulkEvaluationVersionConflict(EvaluationVersionConflict):
    """Every conflicting occurrence in the requested atomic update."""
    def __init__(self, row_uids: list[str]):
        super().__init__("categorization_evaluation.version_conflict")
        self.row_uids = row_uids
def save_evaluations(
    path: Path,
    run_id: str,
    evaluations: list[dict[str, Any]],
    *,
    publication: dict[str, Any],
    author: str,
    _import_id: str | None = None,
) -> list[dict[str, Any]]:
    """Save prevalidated states and revisions together, rechecking all versions under the write lock."""
    maximum = 5000 if _import_id is not None else 100
    if not 1 <= len(evaluations) <= maximum or len({item["row_uid"] for item in evaluations}) != len(evaluations):
        raise ValueError("bulk targets must contain 1 to 100 distinct occurrences")
    for item in evaluations:
        if type(item["expected_version"]) is not int or item["expected_version"] < 0:
            raise ValueError("expected_version must be a nonnegative integer")
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if _import_id is not None:
            changed = [item for item in evaluations if any(item["state"][field] != _baseline_value(item, field) for field in item["state"])]
            if changed:
                first = changed[0]
                previous = conn.execute(
                    "SELECT state_json FROM categorization_evaluation_revisions WHERE run_id=? AND row_uid=? AND version=?",
                    (run_id, first["row_uid"], first["expected_version"] + 1),
                ).fetchone()
                if previous is not None and json.loads(previous["state_json"]).get("excel_import_id") == _import_id:
                    return [
                        json.loads(
                            conn.execute(
                                "SELECT state_json FROM categorization_evaluation_revisions WHERE run_id=? AND row_uid=? AND version=?",
                                (run_id, item["row_uid"], item["expected_version"] + 1),
                            ).fetchone()["state_json"]
                        )
                        for item in changed
                    ]
        currents = [
            conn.execute("SELECT * FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, item["row_uid"])).fetchone()
            for item in evaluations
        ]
        conflicts = [
            item["row_uid"]
            for item, current in zip(evaluations, currents, strict=True)
            if item["expected_version"] != (current["version"] if current is not None else 0)
        ]
        if conflicts:
            raise BulkEvaluationVersionConflict(conflicts)
        if _import_id is not None:
            fields = (*STATE_FIELDS, "initial_macro", "initial_submacro")
            conflicts = [
                item["row_uid"]
                for item, current in zip(evaluations, currents, strict=True)
                if current is not None
                and (
                    json.loads(current["publication_json"]) != publication
                    or any(current[field] != _baseline_value(item, field) for field in fields)
                )
            ]
            if conflicts:
                raise BulkEvaluationVersionConflict(conflicts)
        results = []
        for item, current in zip(evaluations, currents, strict=True):
            row_uid, state = item["row_uid"], item["state"]
            if _import_id is not None and all(state[field] == _baseline_value(item, field) for field in state):
                continue
            version, now = item["expected_version"] + 1, now_iso()
            values = (*_state_values(state), version, author, now)
            if current is None:
                conn.execute(
                    f"INSERT INTO categorization_evaluations ({_COLUMNS}, "
                    "version, author, updated_at, run_id, row_uid, initial_macro, initial_submacro, publication_json, created_at) "
                    f"VALUES ({_PLACEHOLDERS}, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        *values,
                        run_id,
                        row_uid,
                        item["initial_macro"],
                        item["initial_submacro"],
                        json.dumps(publication, ensure_ascii=False),
                        now,
                    ),
                )
            else:
                conn.execute(
                    f"UPDATE categorization_evaluations SET {_ASSIGNMENTS}, "
                    "version = ?, author = ?, updated_at = ? WHERE run_id = ? AND row_uid = ?",
                    (*values, run_id, row_uid),
                )
            saved = conn.execute("SELECT * FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, row_uid)).fetchone()
            assert saved is not None
            result = _row_to_dict(saved)
            revision = {**result, "excel_import_id": _import_id} if _import_id is not None else result
            conn.execute(
                "INSERT INTO categorization_evaluation_revisions (run_id, row_uid, version, state_json, author, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, row_uid, version, json.dumps(revision, ensure_ascii=False), author, now),
            )
            results.append(result)
        return results
def save_import(path: Path, run_id: str, evaluations: list[dict[str, Any]], *, publication: dict[str, Any], author: str, import_id: str):
    """Import-only budget, no-op suppression and durable replay within the same transaction."""
    if not evaluations:
        return []
    return save_evaluations(path, run_id, evaluations, publication=publication, author=author, _import_id=import_id)
def decide_rows(
    path: Path,
    run_id: str,
    states: dict[str, dict[str, Any]],
    saved: dict[str, dict[str, Any] | None],
    *,
    publication: dict[str, Any],
    author: str,
) -> None:
    """Atomically apply DATR decisions to complete states, creating a version and a revision per row.
    Every row is rechecked under the write lock against the version read by the caller. Rows without a saved
    evaluation carry their initial categories in ``saved`` under ``initial``.
    """
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conflicts = []
        for row_uid in states:
            current = conn.execute(
                "SELECT version FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, row_uid)
            ).fetchone()
            expected = (saved[row_uid] or {}).get("version", 0)
            if (current["version"] if current is not None else 0) != expected:
                conflicts.append(row_uid)
        if conflicts:
            raise BulkEvaluationVersionConflict(conflicts)
        for row_uid, state in states.items():
            current = saved[row_uid]
            version, now = ((current or {}).get("version", 0)) + 1, now_iso()
            values = (*_state_values(state), version, author, now)
            if current is None:
                initial = state.get("_initial", (None, None))
                conn.execute(
                    f"INSERT INTO categorization_evaluations ({_COLUMNS}, "
                    "version, author, updated_at, run_id, row_uid, initial_macro, initial_submacro, publication_json, created_at) "
                    f"VALUES ({_PLACEHOLDERS}, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*values, run_id, row_uid, initial[0], initial[1], json.dumps(publication, ensure_ascii=False), now),
                )
            else:
                conn.execute(
                    f"UPDATE categorization_evaluations SET {_ASSIGNMENTS}, "
                    "version = ?, author = ?, updated_at = ? WHERE run_id = ? AND row_uid = ?",
                    (*values, run_id, row_uid),
                )
            row = conn.execute("SELECT * FROM categorization_evaluations WHERE run_id = ? AND row_uid = ?", (run_id, row_uid)).fetchone()
            conn.execute(
                "INSERT INTO categorization_evaluation_revisions (run_id, row_uid, version, state_json, author, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, row_uid, version, json.dumps(_row_to_dict(row), ensure_ascii=False), author, now),
            )

