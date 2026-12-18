"""Bounded, run-local judge evidence. No rule replay and no business-column transport."""
from __future__ import annotations
import hashlib
import json
import shutil
import threading
import time
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4
import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from app import config_control as cc
from app.core.utils_io import confine
from app.domain.audit_identity import occurrence_uid
SCHEMA_VERSION = "control-trace@1"
LINK_VERSION = "categorization-output-link@1"
LINK_FILENAME = "categorization-output-link.json"
# Limites multipliées par dix le 2026-12-18 : au-delà, la trace est incomplète ou le lien absent, et les
# évaluations de la catégorisation ne s'ouvrent pas (409) alors que le run est réussi.
MAX_LINK_BYTES = 160 * 1024 * 1024
MAX_LINK_ROWS = 1_000_000
#: Taille maximale d'un fichier de trace, à l'écriture (``TraceLimits.max_bytes``) comme à la relecture.
MAX_TRACE_BYTES = 1280 * 1024 * 1024
#: Taille maximale d'un parquet du run (transformé, jugé) dont la trace vérifie l'empreinte.
MAX_HASHED_FILE_BYTES = 5 * 1024 * 1024 * 1024
EVENT_SCHEMA = pa.schema(
    [
        ("output_position", pa.int64()),
        ("rule_order", pa.int64()),
        ("enabled", pa.bool_()),
        ("predicate_match", pa.bool_()),
        ("eligible", pa.bool_()),
        ("assigned", pa.bool_()),
        ("status_before", pa.string()),
        ("status_after", pa.string()),
        ("condition_matches_json", pa.string()),
    ]
)
ROW_SCHEMA = pa.schema(
    [
        ("execution_id", pa.string()),
        ("identity_key", pa.string()),
        ("output_position", pa.int64()),
        ("final_rule", pa.string()),
        ("final_status", pa.string()),
        ("final_detail", pa.string()),
        ("categorization_row_uid", pa.string()),
        ("categorization_invocation_id", pa.string()),
    ]
)
@dataclass(frozen=True)
class TraceLimits:
    batch_rows: int = 512
    batch_bytes: int = 1024 * 1024
    max_events: int = 20_000_000
    max_bytes: int = MAX_TRACE_BYTES
    max_seconds: float = 300.0
def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
def _condition_matches(conditions: list[pd.Series], count: int) -> pa.Array:
    """Per-row JSON list of condition outcomes, byte-identical to ``_json([bool, ...])``."""
    if not conditions:
        return pa.array(np.full(count, "[]", dtype=object), type=pa.string())
    parts = [np.where(mask.to_numpy(dtype=bool), "true", "false").astype(object) for mask in conditions]
    joined = parts[0]
    for part in parts[1:]:
        joined = joined + "," + part
    return pa.array("[" + joined + "]", type=pa.string())
def frame_fingerprint(frame: pd.DataFrame) -> str:
    """Bind schema, values, count and order, deliberately excluding pandas labels."""
    digest = hashlib.sha256(_json([(str(name), str(dtype)) for name, dtype in zip(frame.columns, frame.dtypes, strict=True)]))
    digest.update(str(len(frame)).encode())
    for start in range(0, len(frame), 512):
        digest.update(pd.util.hash_pandas_object(frame.iloc[start : start + 512], index=False).to_numpy().tobytes())
    return digest.hexdigest()
def make_output_link(frame: pd.DataFrame, execution_id: str, invocation_id: str, row_uids: list[str]) -> dict[str, Any]:
    if len(frame) > MAX_LINK_ROWS or len(frame) != len(row_uids) or len(set(row_uids)) != len(row_uids):
        raise ValueError("categorization occurrence link budget or count mismatch")
    link = {
        "schema_version": LINK_VERSION,
        "execution_id": execution_id,
        "invocation_id": invocation_id,
        "row_count": len(frame),
        "output_fingerprint": frame_fingerprint(frame),
        "row_uids": row_uids,
    }
    if len(_json(link)) > MAX_LINK_BYTES:
        raise ValueError("categorization occurrence link byte budget")
    return link
def _workbook_sheet_names(path: Path) -> list[str] | None:
    import openpyxl
    try:
        workbook = openpyxl.load_workbook(path, read_only=True)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile):
        return None
    try:
        return list(workbook.sheetnames)
    finally:
        workbook.close()
def unaudited_link_scope(manifest: Any) -> dict[str, Any] | None:
    """Identify inputs of the row link for a run without audit, or None when the reading cannot be linked.

    Linkable readings reproduce the ordinals of the audited ingestion exactly: a CSV (including a
    converted XLSB), or a whole Excel sheet without anchor or range whose declared sheet exists in the
    captured workbook, so the sheet that is read is the declared one. Everything else stays unlinked.
    """
    try:
        entry = manifest["inputs"]["synthese_od"]
        params = entry["source_params"]
        capture_id = Path(manifest["capture_root"]).name
        suffix = Path(entry["archived_path"]).suffix.lower()
        mode, header_rows = params["mode"], params["header"]["rows"]
        if not capture_id or type(header_rows) is not int or header_rows < 0:
            return None
        if mode in ("csv", "xlsb") and suffix == ".csv":
            return {"capture_id": capture_id, "header_rows": header_rows, "actual_sheet": None}
        resolution = params.get("resolution")
        sheet = params.get("sheet")
        if (
            mode == "xlsx"
            and suffix in (".xlsx", ".xlsm")
            and isinstance(sheet, str)
            and sheet
            and params.get("cell_range") is None
            and (resolution is None or (resolution.get("anchor") is None and resolution.get("mode") != "each_run"))
        ):
            names = _workbook_sheet_names(Path(entry["archived_path"]))
            if names is not None and sheet in names:
                return {"capture_id": capture_id, "header_rows": header_rows, "actual_sheet": sheet}
    except (KeyError, TypeError, AttributeError):
        return None
    return None
def unaudited_row_uids(frame: pd.DataFrame, *, capture_id: str, header_rows: int, actual_sheet: str | None) -> list[str]:
    """Recompute the audited ``row_uid`` of each output row from its source row number."""
    if cc.COL_SOURCE_ROW not in frame.columns:
        raise ValueError("output rows without source row numbers cannot be linked")
    return [
        occurrence_uid(capture_id=capture_id, source_name="synthese_od", actual_sheet=actual_sheet, record_ordinal=int(row) - header_rows)
        for row in frame[cc.COL_SOURCE_ROW]
    ]
def write_output_link(root: Path, link: dict[str, Any]) -> None:
    destination = confine(root, LINK_FILENAME)
    temporary = confine(root, f".{LINK_FILENAME}-{uuid4().hex}")
    content = _json(link)
    if len(content) > MAX_LINK_BYTES:
        raise ValueError("categorization occurrence link byte budget")
    try:
        temporary.write_bytes(content)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
def read_output_link(root: Path, execution_id: str, frame: pd.DataFrame) -> dict[str, Any] | None:
    try:
        link = _read_json(confine(root, LINK_FILENAME), MAX_LINK_BYTES)
        uids = link.get("row_uids")
        if (
            link.get("schema_version") != LINK_VERSION
            or link.get("execution_id") != execution_id
            or not isinstance(link.get("invocation_id"), str)
            or not link["invocation_id"]
            or len(frame) > MAX_LINK_ROWS
            or link.get("row_count") != len(frame)
            or not isinstance(uids, list)
            or len(uids) != len(frame)
            or not all(isinstance(uid, str) and uid for uid in uids)
            or len(set(uids)) != len(uids)
            or link.get("output_fingerprint") != frame_fingerprint(frame)
        ):
            return None
        return link
    except (OSError, ValueError, TypeError, KeyError):
        return None
def _read_json(path: Path, maximum: int) -> dict[str, Any]:
    if path.stat().st_size > maximum:
        raise ValueError("trace JSON byte budget")
    with path.open("rb") as stream:
        content = stream.read(maximum + 1)
    if len(content) > maximum:
        raise ValueError("trace JSON byte budget")
    value = json.loads(content)
    if not isinstance(value, dict):
        raise TypeError("trace JSON contract")
    return value
def _file_hash(path: Path, *, maximum: int = MAX_HASHED_FILE_BYTES, deadline: float | None = None) -> str:
    if path.stat().st_size > maximum:
        raise ValueError("trace file byte budget")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            if deadline is not None and time.monotonic() > deadline:
                raise ValueError("trace read time budget")
            digest.update(chunk)
    return digest.hexdigest()
TRUSTED_FILES_CACHE_SIZE = 256
_trusted_lock = threading.Lock()
_trusted: OrderedDict[tuple[str, str, int, int, int], None] = OrderedDict()
def file_matches_digest(path: Path, expected: Any, *, maximum: int = MAX_HASHED_FILE_BYTES, deadline: float | None = None) -> bool:
    """True when the file hashes to ``expected``; a positive answer is cached per process.

    The key binds the resolved path, the expected digest, the size and the modification time: a file is
    re-hashed only when its size or timestamp changes. An alteration that keeps both unchanged is not
    detected until the process restarts. Mismatches are never cached.
    """
    if not isinstance(expected, str):
        return False
    status = path.stat()
    key = (str(path.resolve()), expected, maximum, status.st_size, status.st_mtime_ns)
    with _trusted_lock:
        if key in _trusted:
            _trusted.move_to_end(key)
            return True
    if _file_hash(path, maximum=maximum, deadline=deadline) != expected:
        return False
    with _trusted_lock:
        _trusted[key] = None
        while len(_trusted) > TRUSTED_FILES_CACHE_SIZE:
            _trusted.popitem(last=False)
    return True
def clear_trusted_files() -> None:
    with _trusted_lock:
        _trusted.clear()
class ControlTraceWriter:
    """Consume one rule's existing masks at a time; atomically publish all evidence."""
    def __init__(self, root: Path, execution_id: str, snapshot: dict[str, Any], *, limits: TraceLimits | None = None) -> None:
        self.root = root
        self.execution_id = execution_id
        self.snapshot = snapshot
        self.limits = limits or TraceLimits()
        self.spent = 0.0
        self.working_since: float | None = None
        self.failure: str | None = None
        self.events = 0
        self.bytes = 0
        self.staging = confine(root, f".control-trace-{uuid4().hex}")
        self.staging.mkdir()
        self.writer: pq.ParquetWriter | None = None
        try:
            self.writer = pq.ParquetWriter(self.staging / "events.parquet", EVENT_SCHEMA)
        except Exception:
            shutil.rmtree(self.staging, ignore_errors=True)
            raise
    def _elapsed(self) -> float:
        """Time spent in trace work only: business rule evaluation between observations is not charged."""
        running = time.monotonic() - self.working_since if self.working_since is not None else 0.0
        return self.spent + running
    def _begin(self) -> None:
        self.working_since = time.monotonic()
    def _end(self) -> None:
        if self.working_since is not None:
            self.spent += time.monotonic() - self.working_since
            self.working_since = None
    def _check(self, content_bytes: int = 0) -> None:
        self.bytes += content_bytes
        if self.bytes > self.limits.max_bytes or self._elapsed() > self.limits.max_seconds:
            raise ValueError("trace budget exceeded")
    def _write(self, records: list[dict[str, Any]] | pa.Table, writer: pq.ParquetWriter, schema: pa.Schema) -> None:
        self._check()
        table = records if isinstance(records, pa.Table) else pa.Table.from_pylist(records, schema=schema)
        writer.write_table(table, row_group_size=self.limits.batch_rows)
    def observe_rule(self, **event: Any) -> None:
        """Columnar write of one event per output row: same records as a row-by-row build, without a Python loop."""
        if self.failure:
            return
        self._begin()
        try:
            self._observe_rule(**event)
        finally:
            self._end()
    def _observe_rule(self, *, rule_order, rule, predicate, eligible, assigned, status_before, conditions) -> None:
        assert self.writer is not None
        count = len(eligible)
        if self.events + count > self.limits.max_events:
            raise ValueError("trace event budget exceeded")
        assigned_values = assigned.to_numpy(dtype=bool)
        before = status_before.astype(str).to_numpy(dtype=object)
        table = pa.table(
            {
                "output_position": pa.array(np.arange(count, dtype=np.int64)),
                "rule_order": pa.array(np.full(count, rule_order, dtype=np.int64)),
                "enabled": pa.array(np.full(count, bool(rule.enabled))),
                "predicate_match": pa.array(predicate.to_numpy(dtype=bool)) if predicate is not None else pa.nulls(count, pa.bool_()),
                "eligible": pa.array(eligible.to_numpy(dtype=bool)),
                "assigned": pa.array(assigned_values),
                "status_before": pa.array(before, type=pa.string()),
                "status_after": pa.array(np.where(assigned_values, rule.status, before), type=pa.string()),
                "condition_matches_json": _condition_matches(conditions, count) if rule.enabled else pa.nulls(count, pa.string()),
            },
            schema=EVENT_SCHEMA,
        )
        self._check(table.nbytes)
        for start in range(0, count, self.limits.batch_rows):
            batch = table.slice(start, self.limits.batch_rows)
            if batch.nbytes > self.limits.batch_bytes and batch.num_rows == 1:
                raise ValueError("trace single event byte budget")
            self._write(batch, self.writer, EVENT_SCHEMA)
        self.events += count
    def fail(self, error: Exception) -> None:
        self.failure = "budget_exceeded" if isinstance(error, ValueError) and "budget" in str(error) else "publication_failed"
        if self.writer is not None:
            try:
                self.writer.close()
            except (OSError, ValueError, RuntimeError):
                self.failure = "publication_failed"
            self.writer = None
        shutil.rmtree(self.staging, ignore_errors=True)
    def publish(self, controlled: pd.DataFrame, result: pd.DataFrame, transformed: Path, processed: Path, *, link=None) -> dict[str, Any]:
        if self.failure:
            return {"schema_version": SCHEMA_VERSION, "status": "incomplete", "reason": self.failure}
        self._begin()
        try:
            return self._publish(controlled, result, transformed, processed, link)
        finally:
            self._end()
    def _publish(self, controlled: pd.DataFrame, result: pd.DataFrame, transformed: Path, processed: Path, link) -> dict[str, Any]:
        try:
            assert self.writer is not None
            self.writer.close()
            self.writer = None
            self._check()
            if cc.COL_IDENTITY_KEY not in result or not result[cc.COL_IDENTITY_KEY].is_unique:
                raise ValueError("trace identity unavailable")
            if len(controlled) != len(result) or frame_fingerprint(controlled) != frame_fingerprint(result[list(controlled.columns)]):
                raise ValueError("controlled input occurrence mismatch")
            if link is not None:
                try:
                    verified = make_output_link(controlled, self.execution_id, link["invocation_id"], link["row_uids"])
                    if link != verified:
                        link = None
                except (ValueError, TypeError, KeyError):
                    link = None
            with pq.ParquetWriter(self.staging / "rows.parquet", ROW_SCHEMA) as writer:
                pending: list[dict[str, Any]] = []
                pending_bytes = 0
                for position, row in enumerate(
                    result[[cc.COL_IDENTITY_KEY, cc.COL_CONTROL_RULE, cc.COL_CONTROL_STATUS, cc.COL_CONTROL_DETAIL]].itertuples(
                        index=False, name=None
                    )
                ):
                    record = {
                        "execution_id": self.execution_id,
                        "identity_key": row[0],
                        "output_position": position,
                        "final_rule": row[1],
                        "final_status": row[2],
                        "final_detail": row[3],
                        "categorization_row_uid": link["row_uids"][position] if link else None,
                        "categorization_invocation_id": link["invocation_id"] if link else None,
                    }
                    size = len(_json(record))
                    self._check(size)
                    if size > self.limits.batch_bytes:
                        raise ValueError("trace single row byte budget")
                    if pending and (len(pending) >= self.limits.batch_rows or pending_bytes + size > self.limits.batch_bytes):
                        self._write(pending, writer, ROW_SCHEMA)
                        pending, pending_bytes = [], 0
                    pending.append(record)
                    pending_bytes += size
                if pending:
                    self._write(pending, writer, ROW_SCHEMA)
            snapshot = _json({"schema_version": SCHEMA_VERSION, "execution_id": self.execution_id, **self.snapshot})
            self._check(len(snapshot))
            (self.staging / "snapshot.json").write_bytes(snapshot)
            deadline = time.monotonic() + max(0.0, self.limits.max_seconds - self._elapsed())
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "execution_id": self.execution_id,
                "status": "complete",
                "row_count": len(result),
                "event_count": self.events,
                "categorization_link": "verified" if link else "unlinked",
                "controlled_input_fingerprint": frame_fingerprint(controlled),
                "transformed_sha256": _file_hash(transformed, deadline=deadline),
                "processed_sha256": _file_hash(processed, deadline=deadline),
                "files": {
                    name: _file_hash(self.staging / name, maximum=self.limits.max_bytes, deadline=deadline)
                    for name in ("rows.parquet", "events.parquet", "snapshot.json")
                },
            }
            (self.staging / "manifest.json").write_bytes(_json(manifest))
            if sum(path.stat().st_size for path in self.staging.iterdir()) > self.limits.max_bytes:
                raise ValueError("trace publication byte budget")
            reference = {
                "schema_version": SCHEMA_VERSION,
                "status": "complete",
                "path": "control-trace/manifest.json",
                "sha256": _file_hash(self.staging / "manifest.json"),
            }
            self._check()
            self.staging.replace(confine(self.root, "control-trace"))
            return reference
        except (OSError, ValueError, TypeError, RuntimeError, LookupError) as error:
            self.fail(error)
            return {"schema_version": SCHEMA_VERSION, "status": "incomplete", "reason": self.failure}
def read_control_trace(
    root: Path,
    reference: dict[str, Any],
    execution_id: str,
    identity_key: str,
    rule_name: str | None,
    processed_path: Path,
    transformed_path: Path | None,
    *,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Synchronous worker-only reader; select exactly one occurrence, never first Key."""
    deadline = deadline if deadline is not None else time.monotonic() + 10.0
    if reference.get("schema_version") != SCHEMA_VERSION or reference.get("status") != "complete":
        raise ValueError("control trace unavailable")
    if reference.get("path") != "control-trace/manifest.json":
        raise ValueError("trace reference path contract")
    path = confine(root, reference["path"])
    if not file_matches_digest(path, reference.get("sha256"), maximum=1024 * 1024, deadline=deadline):
        raise ValueError("trace manifest fingerprint mismatch")
    manifest = _read_json(path, 1024 * 1024)
    if (
        manifest.get("schema_version") != SCHEMA_VERSION
        or manifest.get("execution_id") != execution_id
        or manifest.get("status") != "complete"
    ):
        raise ValueError("trace execution contract mismatch")
    for name in ("rows.parquet", "events.parquet", "snapshot.json"):
        if not file_matches_digest(confine(path.parent, name), manifest["files"].get(name), maximum=MAX_TRACE_BYTES, deadline=deadline):
            raise ValueError("trace artifact fingerprint mismatch")
    processed = confine(root, str(processed_path))
    transformed = confine(root, str(transformed_path)) if transformed_path is not None else None
    if not file_matches_digest(processed, manifest["processed_sha256"], deadline=deadline):
        raise ValueError("controlled input fingerprint mismatch")
    input_available = transformed is not None and transformed.is_file()
    if (
        transformed is not None
        and input_available
        and not file_matches_digest(transformed, manifest["transformed_sha256"], deadline=deadline)
    ):
        raise ValueError("controlled input fingerprint mismatch")
    with duckdb.connect(config={"threads": 1, "memory_limit": "64MB"}) as connection:
        def query(sql: str, parameters: list[Any], *, max_rows: int = 2) -> list[dict[str, Any]]:
            if time.monotonic() > deadline:
                raise ValueError("trace read time budget")
            timer = threading.Timer(max(0.001, deadline - time.monotonic()), connection.interrupt)
            timer.daemon = True
            timer.start()
            try:
                cursor = connection.execute(sql, parameters)
                names = [column[0] for column in cursor.description]
                rows = cursor.fetchmany(max_rows + 1)
                if time.monotonic() > deadline:
                    raise ValueError("trace read time budget")
            except duckdb.InterruptException:
                raise ValueError("trace read time budget") from None
            finally:
                timer.cancel()
                timer.join()
            if len(rows) > max_rows:
                raise ValueError("trace row budget or ambiguous occurrence")
            records = [dict(zip(names, row, strict=True)) for row in rows]
            if len(json.dumps(records, ensure_ascii=False, default=str).encode("utf-8")) > 2 * 1024 * 1024:
                raise ValueError("trace response byte budget")
            return records
        matches = query(
            "SELECT * FROM read_parquet(?) WHERE execution_id = ? AND identity_key = ? AND final_rule IS NOT DISTINCT FROM ? LIMIT 2",
            [str(path.parent / "rows.parquet"), execution_id, identity_key, rule_name],
            max_rows=1,
        )
        if len(matches) != 1:
            raise ValueError("trace occurrence absent")
        record = matches[0]
        finals = query(
            "SELECT identity_key, control_rule, control_status, control_detail, file_row_number FROM read_parquet(?, file_row_number=true) WHERE identity_key = ? AND control_rule IS NOT DISTINCT FROM ? LIMIT 2",
            [str(processed), identity_key, rule_name],
            max_rows=1,
        )
        expected = {
            "identity_key": record["identity_key"],
            "control_rule": record["final_rule"],
            "control_status": record["final_status"],
            "control_detail": record["final_detail"],
            "file_row_number": record["output_position"],
        }
        if finals != [expected] or not 0 <= record["output_position"] < manifest["row_count"]:
            raise ValueError("trace final row mismatch")
        position = record["output_position"]
        events = query(
            "SELECT * FROM read_parquet(?) WHERE output_position = ? ORDER BY rule_order LIMIT 1001",
            [str(path.parent / "events.parquet"), position],
            max_rows=1000,
        )
        snapshot = _read_json(path.parent / "snapshot.json", 2 * 1024 * 1024)
        if (
            snapshot.get("execution_id") != execution_id
            or len(events) != len(snapshot["rules"])
            or [event["rule_order"] for event in events] != list(range(len(snapshot["rules"])))
        ):
            raise ValueError("trace rule sequence mismatch")
        if not input_available:
            return {"record": record, "events": events, "rules": snapshot["rules"], "controlled_input": None}
        # file_row_number is physical Parquet output position, not a pandas index.
        inputs = query(
            "SELECT * EXCLUDE(file_row_number) FROM read_parquet(?, file_row_number=true) WHERE file_row_number = ? LIMIT 2",
            [str(transformed), position],
            max_rows=1,
        )
        if len(inputs) != 1:
            raise ValueError("controlled input occurrence absent")
        return {"record": record, "events": events, "rules": snapshot["rules"], "controlled_input": inputs[0]}

