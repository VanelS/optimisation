"""Bulk CC&C edits and DATR decisions over every evaluation matching the list filters.

Performance contract (large runs, tens of thousands of writings):

* the targeted population, its versions, saved states and initial categories are resolved by ONE query over the
  same selection as the evaluation list (``filtered_population``), never one lookup per row;
* every business rule is checked for every row BEFORE the job starts, synchronously, so a refused selection writes
  nothing and the caller gets the error immediately;
* writes run in a dedicated worker thread, in chunks reusing the existing atomic bulk writers (each chunk rechecks
  versions under the SQLite write lock, held only for that chunk), with one progress heartbeat per chunk.

A conflicting concurrent edit discovered while writing stops the job: earlier chunks stay applied and the job
reports how many rows were written and which rows conflicted.
"""
import logging
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from app.core import categorization_bulk_jobs as jobs
from app.core import categorization_evaluations as store
from app.core import categorization_workflow as workflow_store
from app.domain.audit_queries import AuditQueryInputError
from app.domain.categorization_evaluations import EvaluationValidationError, merge_ccc
from app.services import categorization_evaluations as evaluations
from app.services import categorization_workflow as workflow
from app.services.categorization_evaluation_taxonomy import Taxonomy
logger = logging.getLogger(__name__)
# Chunk size of a write transaction: the existing bulk writers accept at most 100 rows. Measured on a real run:
# 16 712 rows written in about 5 s, the write lock being released between chunks.
CHUNK_ROWS = 100
ERROR_UIDS = 100
WORKERS = 2
_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()
class SelectionChanged(ValueError):
    """The population matching the filters no longer has the size the user confirmed."""
    def __init__(self, expected: int, actual: int):
        super().__init__("categorization_bulk_selection_changed")
        self.expected = expected
        self.actual = actual
class SelectionInvalid(ValueError):
    """Some rows of the selection cannot take the requested change; nothing is written."""
    def __init__(self, code: str, row_uids: list[str], message: str | None = None):
        super().__init__(code)
        self.code = code
        self.row_uids = row_uids[:ERROR_UIDS]
        self.count = len(row_uids)
        self.message = message
def executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="hermes-bulk")
        return _executor
def resolve_population(db_path: Path, root: Path, reference: Mapping | None, run_id: str, filters: dict, found: Mapping) -> list[dict]:
    """Every evaluation matching the filters, with its saved state, in one query (no per-row lookup)."""
    with evaluations._operation(root, reference, run_id, found) as reader:
        assert reference is not None
        sql, parameters = evaluations.filtered_population(reader, db_path, reference, run_id, **filters)
        cursor = reader.execute(f"SELECT * FROM ({sql}) q ORDER BY {evaluations.ORDER}", parameters)
        names = [column[0] for column in cursor.description]
        rows = [dict(zip(names, record, strict=True)) for record in cursor.fetchall()]
        reader.check()
    return rows
def population_table(rows: list[dict]):
    """Resolved population as the Arrow table joined to the processed rows (column filters)."""
    from app.services.categorization_evaluation_processed_rows import POPULATION_SCHEMA, pa
    records = [
        {
            "row_uid": row["row_uid"],
            "version": int(row["version"] or 0),
            "status": row.get("status") or "new",
            "categories_modified": bool(row.get("categories_modified")),
        }
        for row in rows
    ]
    return pa.Table.from_pylist(records, schema=POPULATION_SCHEMA)
def count_population(db_path: Path, root: Path, reference: Mapping | None, run_id: str, filters: dict, found: Mapping) -> int:
    with evaluations._operation(root, reference, run_id, found) as reader:
        assert reference is not None
        sql, parameters = evaluations.filtered_population(reader, db_path, reference, run_id, **filters)
        counted = reader.execute(f"SELECT count(*) FROM ({sql}) q", parameters).fetchone()
        reader.check()
    return int(counted[0])
def _saved_state(row: dict) -> dict | None:
    """The persisted evaluation of a population row, None when it was never saved (version 0)."""
    if not row["version"]:
        return None
    return {field: row.get(field) for field in (*store.STATE_FIELDS, "version", "author", "created_at")}
def _check_count(rows: list[dict], expected_count: int) -> None:
    if not rows:
        raise EvaluationValidationError("no evaluation matches the filters")
    if len(rows) != expected_count:
        raise SelectionChanged(expected_count, len(rows))
def ccc_patch(data: dict) -> dict:
    """Same CC&C patch as the explicit bulk: categories, optional reason, comment, ticket and cleared fields."""
    patch: dict[str, Any] = {"business_macro": data["business_macro"], "business_submacro": data["business_submacro"]}
    for name in ("reason", "ticket_link"):
        value = data.get(name)
        if isinstance(value, str) and value.strip():
            patch[name] = value
    if data.get("comment_code") is not None:
        patch["comment_code"] = data["comment_code"]
    for name in data.get("clear_fields") or []:
        if name in patch:
            raise EvaluationValidationError(f"{name} cannot be both set and cleared")
        patch[name] = None
    return patch
class Prepared(list):
    """Rows to write, plus the rows skipped because their state cannot take the change (e.g. already accepted)."""
    skipped: int = 0
def _skipped(prepared: list, skipped: int) -> Prepared:
    result = Prepared(prepared)
    result.skipped = skipped
    return result
def prepare_ccc(rows: list[dict], expected_count: int, patch: dict, taxonomy: Taxonomy | Callable[[], Taxonomy] | None) -> Prepared:
    """Merged state of every eligible row, all validated before anything is written.

    Rows already accepted by DATR are frozen: they are skipped (counted), not refused, so a filtered population
    mixing accepted and open rows can still be edited. Any other invalid row refuses the whole selection.
    """
    _check_count(rows, expected_count)
    if callable(taxonomy):
        taxonomy = taxonomy()
    prepared, refused, message, skipped = [], [], None, 0
    for row in rows:
        current = _saved_state(row)
        if current is not None and current.get("status") == "accepted":
            skipped += 1
            continue
        macro, submacro = row["initial_macro"], row["initial_submacro"]
        try:
            state = merge_ccc(current, patch, macro, submacro)
            evaluations._check_taxonomy(taxonomy, "ccc", state, macro, submacro)
        except EvaluationValidationError as error:
            refused.append(row["row_uid"])
            message = message or str(error)
            continue
        prepared.append(
            {
                "row_uid": row["row_uid"],
                "expected_version": int(row["version"]),
                "state": state,
                "initial_macro": macro,
                "initial_submacro": submacro,
            }
        )
    if refused:
        raise SelectionInvalid("categorization_evaluation_invalid", refused, message)
    if not prepared:
        raise SelectionInvalid("categorization_bulk_nothing_eligible", [], "every matching row is already accepted")
    return _skipped(prepared, skipped)
def prepare_decision(rows: list[dict], expected_count: int, decision: str, reason: str | None, user: Any) -> tuple[Prepared, dict]:
    """Eligible rows and initial categories of a DATR decision, every workflow rule checked before anything is written.

    Rows whose workflow state cannot take this decision are skipped (counted); the job fails only when none can.
    """
    if decision == "return" and not (reason and reason.strip()):
        raise AuditQueryInputError("a reason is required to return a row to CC&C")
    _check_count(rows, expected_count)
    actor = str(user.get("sub"))
    eligible = [row for row in rows if not workflow._blocked(decision, _saved_state(row), actor)]
    if not eligible:
        raise SelectionInvalid("workflow_state_conflict", [row["row_uid"] for row in rows])
    uids = _skipped([row["row_uid"] for row in eligible], len(rows) - len(eligible))
    initials = {row["row_uid"]: (row["initial_macro"], row["initial_submacro"]) for row in eligible}
    return uids, initials
def _chunks(items: list, size: int = CHUNK_ROWS):
    for start in range(0, len(items), size):
        yield items[start : start + size]
def _run_job(db_path: Path, run_id: str, job_id: str, total: int, write_chunk: Callable[[list], None], items: list) -> None:
    processed = 0
    try:
        jobs.mark_running(db_path, job_id, total)
        for chunk in _chunks(items):
            workflow.ensure_open(db_path, run_id)
            write_chunk(chunk)
            processed += len(chunk)
            jobs.set_progress(db_path, job_id, processed)
        jobs.finish(db_path, job_id)
    except store.BulkEvaluationVersionConflict as error:
        jobs.finish(db_path, job_id, error_code="version_conflict", detail={"row_uids": error.row_uids, "applied": processed})
    except workflow_store.WorkflowConflict:
        jobs.finish(db_path, job_id, error_code="workflow_state_conflict", detail={"applied": processed})
    except workflow.AnalysisClosed:
        jobs.finish(db_path, job_id, error_code="analysis_closed", detail={"applied": processed})
    except Exception as error:  # noqa: BLE001 - the job must always reach a terminal state
        logger.error("Tache de modification en masse %s en echec (%s)", job_id, type(error).__name__)
        jobs.finish(db_path, job_id, error_code="unexpected_error", detail={"applied": processed})
def start_ccc(db_path: Path, run_id: str, reference: Mapping, author: str, user: Any, prepared: list[dict]) -> dict:
    job = jobs.create_job(db_path, run_id, "ccc", len(prepared), author, skipped=getattr(prepared, "skipped", 0))
    def write_chunk(chunk: list[dict]) -> None:
        saved: list[Mapping[str, Any]] = list(store.save_evaluations(db_path, run_id, chunk, publication=dict(reference), author=author))
        workflow.after_ccc_write(db_path, run_id, saved, user)
    executor().submit(_run_job, db_path, run_id, job["job_id"], len(prepared), write_chunk, prepared)
    return job
def start_decision(
    db_path: Path, run_id: str, reference: Mapping, user: Any, uids: list[str], initials: dict, decision: str, reason: str | None
) -> dict:
    job = jobs.create_job(db_path, run_id, "decision", len(uids), str(user.get("sub")), skipped=getattr(uids, "skipped", 0))
    def write_chunk(chunk: list[str]) -> None:
        workflow.decide(db_path, run_id, user, chunk, decision, reason, {uid: initials[uid] for uid in chunk}, reference)
    executor().submit(_run_job, db_path, run_id, job["job_id"], len(uids), write_chunk, uids)
    return job

