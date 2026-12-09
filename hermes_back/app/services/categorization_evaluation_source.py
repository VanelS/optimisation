"""Evaluation source of a categorization run: audit publication, or the run's own outputs.

Mode selection is deterministic and per run:

* ``audit``: the run carries ``transform_metrics.audit_publication`` (behaviour unchanged);
* ``run_outputs``: no publication, but a processed file, a complete control trace and a verified
  categorization link (``categorization_link == "verified"``);
* otherwise the evaluation source is unavailable (HTTP 409 ``evaluation_source_unavailable``).

The ``run_outputs`` reader exposes, over the processed Parquet joined to the control-trace link, the same
``ligne_donnee`` / ``resultat`` views (same column names) as the audit reader, so the evaluation queries do
not depend on the mode. Everything here is synchronous: callers run it from a worker thread.

``macro_origine`` / ``sous_macro_origine`` change vocabulary in this mode. The processed file only knows the
resolving stage (``macro_resolved_by`` / ``submacro_resolved_by``), mapped as follows:

* ``RULES_1`` and ``RULES_2`` -> ``RULE`` (the single ``RULE`` value therefore covers every rule in this mode);
* ``Q1`` -> ``Q1``, ``ML`` -> ``ML`` and ``AI`` -> ``AI``;
* ``PREEXISTING``, ``DISCARDED`` and ``NONE`` -> NULL.

``cle_metier_hash`` is NULL in this mode: the business key hash is an audit-only artifact.
"""
import json
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from app import config_control as cc
from app.core.utils_io import confine
from app.domain.audit_queries import (
    AuditQueryBudgetError,
    AuditQueryError,
    AuditQueryInputError,
    AuditQueryIntegrityError,
    AuditQueryTimeoutError,
)
from app.services import audit_queries, control_trace
from app.services import categorization_evaluation_processed_rows as processed_rows
REFERENCE_VERSION = "run-outputs@1"
REFERENCE_KEYS = ("schema_version", "execution_id", "processed_sha256", "control_trace_manifest_sha256")
UNAVAILABLE_CODE = "evaluation_source_unavailable"
LEGACY_UNAVAILABLE_CODE = "audit_unavailable"
Mode = Literal["audit", "run_outputs"]
DEADLINE_SECONDS = 30.0
MEMORY_LIMIT = "256MB"
TEMP_LIMIT = "256MB"
THREADS = 2
PAGE_ROWS = 500
RESPONSE_BYTES = 64 * 1024 * 1024
MANIFEST_MAX_BYTES = 1024 * 1024
ORIGIN_MAP = (("RULES_1", "RULE"), ("RULES_2", "RULE"), ("Q1", "Q1"), ("ML", "ML"), ("AI", "AI"))
OPERATOR_COLUMNS = ("Operator_ID", "Operator_Name")
class EvaluationSourceUnavailable(AuditQueryError):
    """No evaluation source (audit publication or run outputs) can serve this run."""
    code = UNAVAILABLE_CODE
@dataclass(frozen=True)
class RunOutputsLimits:
    """Budgets of the run_outputs reader, with the field names the evaluation services read."""
    query_timeout_seconds: float = DEADLINE_SECONDS
    page_rows: int = PAGE_ROWS
    response_bytes: int = RESPONSE_BYTES
    duckdb_threads: int = THREADS
@dataclass(frozen=True)
class Selection:
    """Outcome of the mode selection: the mode and the reference stored with each evaluation."""
    mode: Mode
    reference: dict[str, Any]
def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)
def _trace_complete(metrics: Mapping) -> bool:
    trace = metrics.get("control_trace")
    return isinstance(trace, Mapping) and trace.get("status") == "complete" and isinstance(trace.get("sha256"), str)
def _declared_link(metrics: Mapping, root: Path) -> bool:
    """True when the trace manifest declares ``categorization_link == "verified"``.

    A manifest that is missing or no longer matches its recorded digest is an integrity failure, not an
    unavailable source: the digest is checked here (cached per path, size and modification time).
    """
    try:
        trace = metrics["control_trace"]
        if trace.get("path") != "control-trace/manifest.json":
            return False
        path = confine(root, trace["path"])
        if not control_trace.file_matches_digest(path, trace.get("sha256"), maximum=MANIFEST_MAX_BYTES):
            raise ValueError("trace manifest fingerprint mismatch")
        manifest = control_trace._read_json(path, MANIFEST_MAX_BYTES)
    except (OSError, ValueError, TypeError, KeyError):
        raise AuditQueryIntegrityError("run outputs integrity unavailable") from None
    return manifest.get("categorization_link") == "verified"
def select_mode(found: Mapping, root: Path, run_id: str) -> Selection:
    """Mode and stored reference of one run; raises ``EvaluationSourceUnavailable`` when none applies.

    ``audit`` wins whenever a publication is present, including an inconsistent one (the audit reader then
    reports its own errors, ``audit_incomplete`` included). Without publication, the run_outputs reference is
    rebuilt from the verified files (hashes are cached per path, size and modification time).
    """
    metrics = found.get("transform_metrics") or {}
    publication = metrics.get("audit_publication")
    if publication is not None:
        if not isinstance(publication, dict) or publication.get("execution_id") != run_id:
            raise AuditQueryIntegrityError("publication execution mismatch")
        return Selection("audit", publication)
    processed = found.get("processed_path")
    if not processed or not _trace_complete(metrics) or not _declared_link(metrics, root):
        raise EvaluationSourceUnavailable("evaluation source unavailable")
    return Selection("run_outputs", build_reference(root, found, run_id))
def build_reference(root: Path, found: Mapping, run_id: str) -> dict[str, Any]:
    """``run-outputs@1`` reference, hashes verified against the control-trace manifest."""
    try:
        root = root.resolve(strict=True)
        processed = confine(root, str(found["processed_path"]))
        trace = found["transform_metrics"]["control_trace"]
        manifest_path = confine(root, trace["path"])
        deadline = time.monotonic() + DEADLINE_SECONDS
        if not control_trace.file_matches_digest(manifest_path, trace.get("sha256"), maximum=MANIFEST_MAX_BYTES, deadline=deadline):
            raise ValueError("trace manifest fingerprint mismatch")
        manifest = control_trace._read_json(manifest_path, MANIFEST_MAX_BYTES)
        digest = manifest.get("processed_sha256")
        if (
            manifest.get("execution_id") != run_id
            or manifest.get("status") != "complete"
            or manifest.get("categorization_link") != "verified"
            or not _is_digest(digest)
            or not control_trace.file_matches_digest(processed, digest, deadline=deadline)
        ):
            raise ValueError("run outputs contract mismatch")
    except (OSError, ValueError, TypeError, KeyError):
        raise AuditQueryIntegrityError("run outputs integrity unavailable") from None
    return {
        "schema_version": REFERENCE_VERSION,
        "execution_id": run_id,
        "processed_sha256": digest,
        "control_trace_manifest_sha256": trace["sha256"],
    }
def is_run_outputs(reference: Mapping | None) -> bool:
    return isinstance(reference, Mapping) and reference.get("schema_version") == REFERENCE_VERSION
def _header_rows(found: Mapping) -> int:
    try:
        rows = found["transform_metrics"]["execution_manifest"]["inputs"]["synthese_od"]["source_params"]["header"]["rows"]
    except (KeyError, TypeError):
        raise AuditQueryIntegrityError("run outputs source parameters unavailable") from None
    if type(rows) is not int or rows < 0:
        raise AuditQueryIntegrityError("run outputs source parameters unavailable")
    return rows
def _excel_input(found: Mapping) -> bool:
    try:
        entry = found["transform_metrics"]["execution_manifest"]["inputs"]["synthese_od"]
        return Path(entry["archived_path"]).suffix.lower() in (".xlsx", ".xlsm")
    except (KeyError, TypeError):
        return False
class RunOutputsReader:
    """One operation owns one DuckDB connection; only interrupt crosses threads.

    Same read interface as the audit reader for what the evaluation services use: ``check``, ``execute``,
    ``rows``, ``page``, ``limits``, ``connection`` and ``manifest``.
    """
    def __init__(self, reference: Mapping, limits: RunOutputsLimits | None = None):
        self.limits = limits or RunOutputsLimits()
        self.manifest = {"execution_id": reference["execution_id"], "execution_snapshot": {"controle_id": "manual_entries_categorization"}}
        self.connection: Any = None
        self.expired = threading.Event()
        self.deadline = time.monotonic() + self.limits.query_timeout_seconds
    def check(self) -> None:
        if self.expired.is_set() or time.monotonic() >= self.deadline:
            raise AuditQueryTimeoutError("evaluation query deadline exceeded")
    def execute(self, sql: str, parameters: list | None = None):
        self.check()
        result = self.connection.execute(sql, parameters or [])
        self.check()
        return result
    def rows(self, sql: str, parameters: list | None = None) -> list[dict]:
        cursor = self.execute(sql, parameters)
        names = [column[0] for column in cursor.description]
        records = []
        size = 0
        while row := cursor.fetchone():
            self.check()
            record = audit_queries._json_ready(dict(zip(names, row, strict=True)))
            size += len(json.dumps(record, ensure_ascii=False, allow_nan=False).encode())
            if size > self.limits.response_bytes:
                raise AuditQueryBudgetError("evaluation response byte budget exceeded")
            records.append(record)
        return records
    def page(self, sql: str, parameters: list, order: str, limit: int | None, offset: int) -> dict:
        size = self.limits.page_rows if limit is None else limit
        if type(size) is not int or not 1 <= size <= self.limits.page_rows or type(offset) is not int or offset < 0:
            raise AuditQueryInputError("invalid evaluation pagination")
        total = self.execute(f"SELECT count(*) FROM ({sql}) q", parameters).fetchone()[0]
        items = self.rows(f"SELECT * FROM ({sql}) q ORDER BY {order} LIMIT ? OFFSET ?", [*parameters, size, offset])
        return {"total": total, "limit": size, "offset": offset, "items": items}
    def row_evaluations(self, row_uid: str):
        raise AuditQueryIntegrityError("rule evidence is not available from run outputs")
    def evaluation_children(self, table: str, evaluation_id: str, limit: int):
        raise AuditQueryIntegrityError("rule evidence is not available from run outputs")
def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
def _views_sql(columns: list[str], header_rows: int, excel: bool) -> tuple[str, str]:
    """``ligne_donnee`` and ``resultat`` view definitions over ``processed_source`` and ``trace_links``."""
    names = {name.lower() for name in columns}
    has = names.__contains__
    def column(name: str) -> str:
        return f"p.{_quote(name)}" if has(name.lower()) else "NULL"
    operator = [
        f"nullif(regexp_replace(CAST({column(name)} AS VARCHAR),'^\\s+|\\s+$','','g'),'')" if has(name.lower()) else "NULL::VARCHAR"
        for name in OPERATOR_COLUMNS
    ]
    operator[0] = f"lower({operator[0]})"
    source_row = f"CAST({column(cc.COL_SOURCE_ROW)} AS BIGINT)"
    line = f"CASE WHEN {source_row} IS NULL THEN NULL ELSE {source_row}-{header_rows} END"
    physical = source_row if excel else "NULL::BIGINT"
    origin = "CASE {c} " + " ".join(f"WHEN '{source}' THEN '{target}'" for source, target in ORIGIN_MAP) + " END"
    def category(name: str) -> str:
        return f"NULLIF(CAST({column(name)} AS VARCHAR),'Missing')"
    line_view = f"""SELECT l.row_uid AS row_uid,'ecriture' AS role,'admise' AS admission,
        CAST({column(cc.COL_SOURCE_NAME)} AS VARCHAR) AS source,
        NULLIF(CAST({column(cc.COL_SOURCE_SHEET)} AS VARCHAR),'') AS feuille_reelle,
        {line} AS ordinal_enregistrement,{physical} AS ligne_physique,
        NULL::VARCHAR AS cle_metier_hash,
        {operator[0]} AS operator_id,{operator[1]} AS operator_name
        FROM processed_source p JOIN trace_links l ON p.{_quote(cc.COL_IDENTITY_KEY)}=l.identity_key"""
    result_view = f"""SELECT l.row_uid AS row_uid,
        {category("macro_category")} AS macro_automatique,{category("submacro_category")} AS sous_macro_automatique,
        {origin.format(c=f"CAST({column('macro_resolved_by')} AS VARCHAR)")} AS macro_origine,
        {origin.format(c=f"CAST({column('submacro_resolved_by')} AS VARCHAR)")} AS sous_macro_origine
        FROM processed_source p JOIN trace_links l ON p.{_quote(cc.COL_IDENTITY_KEY)}=l.identity_key"""
    return line_view, result_view
@contextmanager
def _run_outputs_operation(root: Path, found: Mapping, reference: Mapping, run_id: str) -> Iterator[RunOutputsReader]:
    audit_queries._worker()
    reader = None
    timer = None
    try:
        verified = build_reference(root, found, run_id)
        if dict(reference) != verified:
            raise AuditQueryIntegrityError("run outputs reference mismatch")
        root = root.resolve(strict=True)
        processed = confine(root, str(found["processed_path"]))
        links = processed_rows._verified_links(root, found, run_id, processed)
        header_rows = _header_rows(found)
        reader = RunOutputsReader(verified)
        with tempfile.TemporaryDirectory(prefix="hermes-evaluation-run-outputs-") as work:
            columns = [str(name) for name in pq.ParquetFile(processed).schema_arrow.names]
            if cc.COL_IDENTITY_KEY not in columns:
                raise AuditQueryIntegrityError("processed identity unavailable")
            reader.connection = duckdb.connect(
                ":memory:",
                config={
                    "threads": reader.limits.duckdb_threads,
                    "memory_limit": MEMORY_LIMIT,
                    "max_temp_directory_size": TEMP_LIMIT,
                    "temp_directory": work,
                    "autoload_known_extensions": False,
                    "autoinstall_known_extensions": False,
                    "allow_unsigned_extensions": False,
                    "allow_community_extensions": False,
                },
            )
            def interrupt() -> None:
                reader.expired.set()
                reader.connection.interrupt()
            timer = threading.Timer(reader.limits.query_timeout_seconds, interrupt)
            timer.daemon = True
            try:
                timer.start()
                reader.execute("SET disabled_filesystems='HTTPFileSystem,S3FileSystem'")
                reader.execute("SET allowed_paths=?", [[str(processed)]])
                reader.connection.register("trace_links", links)
                reader.connection.from_parquet(str(processed)).create_view("processed_source")
                line_view, result_view = _views_sql(columns, header_rows, _excel_input(found))
                reader.execute(f"CREATE VIEW ligne_donnee AS {line_view}")
                reader.execute(f"CREATE VIEW resultat AS {result_view}")
                reader.execute("SET enable_external_access=false")
                yield reader
                reader.check()
            finally:
                timer.cancel()
                timer.join()
                reader.connection.close()
    except AuditQueryError:
        raise
    except duckdb.InterruptException:
        raise AuditQueryTimeoutError("evaluation query interrupted at deadline") from None
    except duckdb.OutOfMemoryException:
        raise AuditQueryBudgetError("evaluation DuckDB memory budget exceeded") from None
    except (duckdb.Error, OSError, ValueError, KeyError, TypeError, pa.ArrowException):
        if reader is not None and reader.expired.is_set():
            raise AuditQueryTimeoutError("evaluation query deadline exceeded") from None
        raise AuditQueryIntegrityError("run outputs unavailable or invalid") from None
@contextmanager
def open_population(root: Path, found: Mapping, reference: Mapping | None, run_id: str) -> Iterator[Any]:
    """Reader of the evaluation population for ``reference``'s mode (audit when it is not a run-outputs reference)."""
    if is_run_outputs(reference):
        assert reference is not None
        with _run_outputs_operation(root, found, reference, run_id) as reader:
            yield reader
        return
    with audit_queries._operation(root, reference, None, False) as reader:
        yield reader

