"""Read-only full Excel export of the evaluations matching the list filters, built by a tracked background job.

Bounded memory regardless of the run size:

* the population (identity, state, initial categories) is read once, and only its small columns are kept;
* the processed (Parquet) result columns are joined and written chunk by chunk (``CHUNK_ROWS``), never all at once;
* the workbook is written by xlsxwriter in constant-memory mode straight to a file on disk, then served by chunks;
  each chunk goes column by column through ``xlsx_fast_rows`` (a distinct value is encoded once), cell by cell when
  the fast writer declines it.

Unlike the re-importable export, no snapshot or token is stored: this file cannot be re-imported. Files expire after
``TTL_SECONDS`` and are deleted on download failure paths by the purge.
"""
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
import numpy as np
import pandas as pd
import pyarrow as pa
from openpyxl import Workbook
from app.core import database
from app.core.utils_io import confine, forbid_write_to_code, now_iso
from app.domain.audit_queries import AuditQueryIntegrityError
from app.main_pipeline_control.step4_action.postprocess.xlsx_fast_rows import write_data_rows
from app.services import categorization_evaluation_excel as excel
from app.services import categorization_evaluation_processed_rows as processed_rows
from app.services import categorization_evaluations as evaluations
logger = logging.getLogger(__name__)
CHUNK_ROWS = 2000
TTL_SECONDS = 2 * 3600
STALE_SECONDS = {"running": 15 * 60, "queued": 30 * 60}
WORKERS = 2
DIRECTORY = "evaluation-full-exports"
_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()
class ExportJobActive(ValueError):
    """The author already has an export queued or running on this run."""
    def __init__(self, job: dict[str, Any]):
        super().__init__("categorization_export_job_active")
        self.job = job
def executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="hermes-export")
        return _executor
# ── Job storage ─────────────────────────────────────────────────────────────
def _expire(conn: Any, run_id: str) -> None:
    now = datetime.now(UTC)
    for row in conn.execute(
        "SELECT job_id,status,updated_at FROM categorization_export_jobs WHERE run_id=? AND status IN ('queued','running')", (run_id,)
    ).fetchall():
        if (now - datetime.fromisoformat(row["updated_at"])).total_seconds() > STALE_SECONDS[row["status"]]:
            stamp = now_iso()
            conn.execute(
                "UPDATE categorization_export_jobs SET status='failed',error_code='interrupted',updated_at=?,ended_at=? "
                "WHERE job_id=? AND status IN ('queued','running')",
                (stamp, stamp, row["job_id"]),
            )
def create_job(path: Path, run_id: str, total: int, author: str) -> dict[str, Any]:
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _expire(conn, run_id)
        active = conn.execute(
            "SELECT * FROM categorization_export_jobs WHERE run_id=? AND author=? AND status IN ('queued','running') LIMIT 1",
            (run_id, author),
        ).fetchone()
        if active is not None:
            raise ExportJobActive(dict(active))
        job_id, now = uuid4().hex, now_iso()
        conn.execute(
            "INSERT INTO categorization_export_jobs (job_id,run_id,status,total,processed,author,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (job_id, run_id, "queued", total, 0, author, now, now),
        )
        return dict(conn.execute("SELECT * FROM categorization_export_jobs WHERE job_id=?", (job_id,)).fetchone())
def get_job(path: Path, run_id: str, job_id: str, author: str) -> dict[str, Any] | None:
    """A job is visible only to the author who requested it."""
    database.initialize_raw_db(path)
    with database.transaction(path) as conn:
        _expire(conn, run_id)
        row = conn.execute(
            "SELECT * FROM categorization_export_jobs WHERE run_id=? AND job_id=? AND author=?", (run_id, job_id, author)
        ).fetchone()
        return dict(row) if row is not None else None
def _update(path: Path, job_id: str, **values: Any) -> None:
    values["updated_at"] = now_iso()
    assignments = ",".join(f"{name}=?" for name in values)
    database.execute(path, f"UPDATE categorization_export_jobs SET {assignments} WHERE job_id=?", (*values.values(), job_id))
# ── Files ───────────────────────────────────────────────────────────────────
def _directory(root: Path) -> Path:
    directory = confine(root, DIRECTORY)
    forbid_write_to_code(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory
def file_path(root: Path, job_id: str) -> Path:
    return confine(root, DIRECTORY, job_id + ".xlsx")
def purge_expired(root: Path) -> None:
    """Delete exported files older than the TTL (and leftover partial files)."""
    directory = confine(root, DIRECTORY)
    if not directory.is_dir():
        return
    limit = time.time() - TTL_SECONDS
    for entry in directory.iterdir():
        if entry.is_file() and not entry.is_symlink() and entry.stat().st_mtime < limit:
            entry.unlink(missing_ok=True)
# ── Build ───────────────────────────────────────────────────────────────────
def count(db_path: Path, root: Path, reference: Mapping, run_id: str, filters: dict, found: Mapping) -> int:
    with evaluations._operation(root, reference, run_id, found) as reader:
        sql, parameters = evaluations.filtered_population(reader, db_path, reference, run_id, **filters)
        counted = reader.execute(f"SELECT count(*) FROM ({sql}) q", parameters).fetchone()
        reader.check()
    return int(counted[0])
def _population(db_path: Path, root: Path, reference: Mapping, run_id: str, filters: dict, found: Mapping) -> list[tuple]:
    """Exchange columns of every matching evaluation, as compact tuples in export order (no per-row dict)."""
    fields = [field for field in excel.COLUMNS if field not in ("run_id", "operator_label")]
    selected = ",".join([*fields, "operator_name"])
    with evaluations._operation(root, reference, run_id, found) as reader:
        sql, parameters = evaluations.filtered_population(reader, db_path, reference, run_id, **filters)
        cursor = reader.execute(f"SELECT {selected},categories_modified FROM ({sql}) q ORDER BY {evaluations.ORDER}", parameters)
        rows: list[tuple] = []
        while batch := cursor.fetchmany(CHUNK_ROWS):
            reader.check()
            rows.extend(batch)
    return rows
def _exchange_row(record: tuple, run_id: str) -> list[Any]:
    """Exchange cells in ``excel.COLUMNS`` order from a population tuple."""
    fields = [field for field in excel.COLUMNS if field not in ("run_id", "operator_label")]
    values = dict(zip([*fields, "operator_name"], record, strict=False))
    return [
        run_id if field == "run_id" else values["operator_name"] if field == "operator_label" else excel._cell_value(values.get(field))
        for field in excel.COLUMNS
    ]
def _cleaned(column: tuple, cell: Callable[[Any], Any] = excel._cell_value) -> pd.Series:
    """``cell`` (``excel._cell_value`` by default) of each cell, computed once per distinct text; other cells keep their exact Python type.

    A column of amounts only (floats and empty cells) becomes a float64 column, non-finite values empty like
    ``excel._cell_value``: the fast writer then encodes each distinct amount once.
    """
    if set(map(type, column)) <= {float, type(None)}:
        amounts = np.array(column, dtype=np.float64)
        amounts[~np.isfinite(amounts)] = np.nan
        return pd.Series(amounts)
    codes, uniques = pd.factorize(pd.Series(column, dtype=object), use_na_sentinel=True)
    if all(type(value) is str for value in uniques):
        table = np.empty(len(uniques) + 1, dtype=object)
        table[: len(uniques)] = [cell(value) for value in uniques]
        table[len(uniques)] = None
        return pd.Series(table[codes], dtype=object)
    return pd.Series([cell(value) for value in column], dtype=object)
def _block(chunk: list[tuple], run_id: str, values: dict[str, tuple], uid_index: int, result_count: int) -> pd.DataFrame:
    """The cells of ``_exchange_row`` followed by the result cells, column by column, for the fast writer."""
    fields = [field for field in excel.COLUMNS if field not in ("run_id", "operator_label")]
    exchange = list(zip(*chunk, strict=True))
    results = list(zip(*(values[record[uid_index]] for record in chunk), strict=True)) or [()] * result_count
    series = [
        pd.Series([run_id] * len(chunk), dtype=object)
        if field == "run_id"
        else pd.Series(exchange[len(fields)], dtype=object)
        if field == "operator_label"
        else _cleaned(exchange[fields.index(field)])
        for field in excel.COLUMNS
    ]
    series.extend(_cleaned(column, excel._result_cell) for column in results)
    return pd.DataFrame(dict(enumerate(series)))
def _result_chunk(processed: Path, links: pa.Table, chunk: list[tuple], uid_index: int, version_index: int, status_index: int):
    population = pa.Table.from_pylist(
        [
            {
                "row_uid": record[uid_index],
                "version": record[version_index],
                "status": record[status_index],
                "categories_modified": record[-1],
            }
            for record in chunk
        ],
        schema=processed_rows.POPULATION_SCHEMA,
    )
    columns, _, names, fetched = processed_rows.join_processed(processed, links, population, inner=True)
    position = names.index("__hermes_uid")
    values: dict[str, tuple] = {}
    for record in fetched:
        uid = record[position]
        if uid in values:
            raise AuditQueryIntegrityError("evaluation occurrence linked to several processed rows")
        values[uid] = tuple(record[: len(columns)])
    if len(values) != len(chunk):
        raise AuditQueryIntegrityError("evaluation occurrence without processed row")
    return columns, values
def build(
    db_path: Path,
    root: Path,
    reference: Mapping,
    run_id: str,
    found: Mapping,
    processed: Path,
    filters: dict,
    target: Path,
    progress: Callable[[int, int], None],
) -> int:
    """Write the full export to ``target`` chunk by chunk; returns the number of rows written."""
    population = _population(db_path, root, reference, run_id, filters, found)
    total = len(population)
    progress(0, total)
    fields = [field for field in excel.COLUMNS if field not in ("run_id", "operator_label")]
    uid_index, version_index, status_index = fields.index("row_uid"), fields.index("version"), fields.index("status")
    processed = confine(root.resolve(strict=True), str(processed))
    links = processed_rows._verified_links(root, found, run_id, processed)
    with _sheet_writer(target) as (append, append_block):
        header_written = False
        written = 0
        for start in range(0, total, CHUNK_ROWS):
            chunk = population[start : start + CHUNK_ROWS]
            columns, values = _result_chunk(processed, links, chunk, uid_index, version_index, status_index)
            if not header_written:
                append([*excel.COLUMNS, *excel._result_headers(columns)])
                header_written = True
            if append_block is None or not append_block(_block(chunk, run_id, values, uid_index, len(columns))):
                for record in chunk:
                    append([*_exchange_row(record, run_id), *(excel._result_cell(value) for value in values[record[uid_index]])])
            written += len(chunk)
            progress(written, total)
        if not header_written:
            append(list(excel.COLUMNS))
        del population
    return written
@contextmanager
def _sheet_writer(target: Path):
    """Row appender and block appender writing straight to ``target`` with bounded memory.

    xlsxwriter in ``constant_memory`` mode is about ten times faster than openpyxl for millions of cells (measured on a
    real run); openpyxl write-only is the fallback when xlsxwriter is not installed (no block appender then). The block
    appender writes a whole chunk column by column (``xlsx_fast_rows``, same file as cell by cell) and returns False,
    without writing anything, when the fast writer declines it.
    """
    try:
        import xlsxwriter
    except ImportError:
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("evaluations")
        yield sheet.append, None
        workbook.save(target)
        return
    # ZIP64 only when a member exceeds 4 GB (about 200,000 rows x 300 columns): smaller files are unchanged, larger ones
    # no longer fail when the workbook is closed, after the whole export was written.
    book = xlsxwriter.Workbook(
        str(target), {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False, "use_zip64": True}
    )
    try:
        sheet = book.add_worksheet("evaluations")
        position = [0]
        def append(values: list[Any]) -> None:
            sheet.write_row(position[0], 0, values)
            position[0] += 1
        def append_block(block: pd.DataFrame) -> bool:
            if not write_data_rows(sheet, block, semantics="generic", first_row=position[0]):
                return False
            position[0] += len(block)
            return True
        yield append, append_block
    finally:
        book.close()
def _run_job(
    db_path: Path, root: Path, reference: Mapping, run_id: str, found: Mapping, processed: Path, filters: dict, job_id: str
) -> None:
    target = file_path(root, job_id)
    partial = confine(root, DIRECTORY, job_id + ".partial")
    try:
        _directory(root)
        purge_expired(root)
        _update(db_path, job_id, status="running", started_at=now_iso())
        def progress(done: int, total: int) -> None:
            _update(db_path, job_id, processed=done, total=total)
        build(db_path, root, reference, run_id, found, processed, filters, partial, progress)
        os.replace(partial, target)
        stamp = now_iso()
        _update(db_path, job_id, status="succeeded", ended_at=stamp)
    except Exception as error:  # noqa: BLE001 - tHe job must always reach a terminal state
        logger.error("Export complet %s en echec (%s)", job_id, type(error).__name__)
        partial.unlink(missing_ok=True)
        _update(db_path, job_id, status="failed", error_code="unexpected_error", ended_at=now_iso())
def start(db_path: Path, root: Path, reference: Mapping, run_id: str, found: Mapping, processed: Path, filters: dict, author: str) -> dict:
    total = count(db_path, root, reference, run_id, filters, found)
    job = create_job(db_path, run_id, total, author)
    executor().submit(_run_job, db_path, root, dict(reference), run_id, found, processed, filters, job["job_id"])
    return job

