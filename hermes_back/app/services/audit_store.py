"""Private bounded Parquet staging, never a publication or completeness claim.

All I/O belongs to one synchronous worker. Inputs must already be bounded by
the caller: Arrow allocations and source JSON projection precede disk writes.
Admissions remain observations; evolving admissions/assignments and their final
joins are not implemented here. No concurrent callback channel is provided.
"""
import asyncio
import io
import re
import threading
from collections.abc import Buffer, Iterable, Mapping
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any, BinaryIO, Self
import pyarrow as pa
import pyarrow.parquet as pq
from app.services.audit_arrow import MAX_BATCH_ROWS, MODELS, SCHEMAS, record_batches, source_line_batch
from app.services.audit_settings import AuditResourceLimits
class AuditStoreError(RuntimeError):
    """Fail-closed staging error with no source values or filesystem paths."""
def _require_worker() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AuditStoreError("audit store requires a synchronous worker outside the event loop")
def _safe_identifier(value: str) -> None:
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) or value.upper() in reserved:
        raise AuditStoreError("unsafe audit staging identity")
def _arrow_value_bound(value: Any, kind: pa.DataType) -> int:
    """Upper bound logical Arrow bytes, including one validity byte per value."""
    if pa.types.is_string(kind):
        return 5 + (len(value.encode("utf-8")) if value is not None else 0)
    if pa.types.is_list(kind):
        return 5 + sum(_arrow_value_bound(item, kind.value_type) for item in value or ())
    if pa.types.is_boolean(kind):
        return 2
    return 9
class _BudgetSink(io.RawIOBase):
    """Reserve actual disk bytes before every Parquet write, including footer."""
    def __init__(self, stream: BinaryIO, store: "AuditStore") -> None:
        super().__init__()
        self.stream = stream
        self.store = store
    def writable(self) -> bool:
        return True
    def tell(self) -> int:
        return self.stream.tell()
    def write(self, data: Buffer) -> int:
        self.store._check_staging(memoryview(data).nbytes)
        written = self.stream.write(data)
        self.store._staging_bytes += written
        return written
    def flush(self) -> None:
        if not self.stream.closed:
            self.stream.flush()
class AuditStore:
    """Own one private run/generation; write validated bounded immutable shards.

    ``limits`` is mandatory and comes from the frozen resource declaration.
    One shard per batch means no persistent writer or financial-row buffer.
    ``close`` creates missing empty tables, not a valid/complete generation.
    Failed or interrupted staging is retained for diagnostics, never published.
    """
    def __init__(self, artifacts_root: Path, execution_id: str, generation_id: str, *, limits: AuditResourceLimits) -> None:
        _require_worker()
        _safe_identifier(execution_id)
        _safe_identifier(generation_id)
        if not isinstance(limits, AuditResourceLimits) or limits.batch_rows > MAX_BATCH_ROWS:
            raise AuditStoreError("invalid explicit audit store budgets")
        self._limits = limits
        self._execution_id = execution_id
        self._generation_id = generation_id
        self._owner = threading.get_ident()
        self._failed = False
        self._closed = False
        self._staging_bytes = 0
        self._resources_dir: Path | None = None
        self._counts = dict.fromkeys(SCHEMAS, 0)
        self._parts = dict.fromkeys(SCHEMAS, 0)
        try:
            root = Path(artifacts_root)
            if root.is_symlink() or root.is_junction() or not root.is_dir():
                raise AuditStoreError("invalid audit artifacts root")
            self._root = root.resolve(strict=True)
            parent = self._directory(self._root / ".audit-staging" / execution_id)
            self._staging_path = parent / generation_id
            self._staging_path.mkdir(mode=0o700, exist_ok=False)
        except (OSError, ValueError, TypeError, RuntimeError):
            raise AuditStoreError("cannot open private audit staging") from None
    @property
    def staging_path(self) -> Path:
        return self._staging_path
    @property
    def limits(self) -> AuditResourceLimits:
        return self._limits
    @property
    def failed(self) -> bool:
        return self._failed
    @property
    def staging_bytes(self) -> int:
        return self._staging_bytes
    @property
    def row_counts(self) -> Mapping[str, int]:
        return MappingProxyType(self._counts.copy())
    def _directory(self, path: Path) -> Path:
        current = self._root
        for component in path.relative_to(self._root).parts:
            current = current / component
            if current.is_symlink() or current.is_junction():
                raise AuditStoreError("unsafe audit staging path")
            current.mkdir(mode=0o700, exist_ok=True)
            if not current.resolve(strict=True).is_relative_to(self._root):
                raise AuditStoreError("unsafe audit staging path")
        return current
    def _resources_directory(self) -> Path:
        """Validate and create ``resources/`` once; the private tree is owned by this single worker thread."""
        if self._resources_dir is None:
            self._resources_dir = self._directory(self._staging_path / "resources")
        return self._resources_dir
    @staticmethod
    def _verify_existing_resource(path: Path, content: bytes) -> None:
        if path.is_symlink():
            raise AuditStoreError("unsafe audit resource path")
        if path.stat().st_size != len(content) or path.read_bytes() != content:
            raise AuditStoreError("audit resource integrity mismatch")
    def _require_authority(self) -> None:
        _require_worker()
        if threading.get_ident() != self._owner:
            raise AuditStoreError("audit writer authority belongs to another thread")
    def _require_open(self) -> None:
        self._require_authority()
        if self._failed or self._closed:
            raise AuditStoreError("audit store is failed or closed")
    def _check_staging(self, size: int) -> None:
        if self._staging_bytes + size > self._limits.staging_bytes:
            raise AuditStoreError("audit staging byte budget exceeded")
    def _check_batch(self, batch: pa.RecordBatch) -> None:
        if batch.num_rows > self._limits.batch_rows or batch.nbytes > self._limits.batch_bytes:
            raise AuditStoreError("audit batch rows/bytes budget exceeded")
    def _validate_metadata(self, table: str, batch: pa.RecordBatch) -> None:
        if table not in SCHEMAS or not batch.schema.equals(SCHEMAS[table], check_metadata=True):
            raise AuditStoreError("audit table schema mismatch")
        self._check_batch(batch)
        batch.validate(full=True)
        for field, column in zip(batch.schema, batch.columns, strict=True):
            if not field.nullable and column.null_count:
                raise AuditStoreError("null in required audit field")
        for row in batch.to_pylist():
            MODELS[table].model_validate(row)
            if row["execution_id"] != self._execution_id or (table == "execution" and row["generation_id"] != self._generation_id):
                raise AuditStoreError("audit batch identity mismatch")
    def _write_shard(self, table: str, batch: pa.RecordBatch, *, shard: str | None = None) -> None:
        self._check_batch(batch)
        directory = self._staging_path / table
        if shard is not None:
            directory /= shard
        directory = self._directory(directory)
        path = directory / f"part-{self._parts[table]:08d}.parquet"
        if path.is_symlink() or path.exists():
            raise AuditStoreError("audit shard already exists or is unsafe")
        with (
            path.open("xb") as stream,
            _BudgetSink(stream, self) as sink,
            pq.ParquetWriter(sink, batch.schema, compression="zstd") as writer,
        ):
            writer.write_batch(batch, row_group_size=self._limits.batch_rows)
        self._parts[table] += 1
        self._counts[table] += batch.num_rows
    def write_batch(self, table: str, batch: pa.RecordBatch) -> None:
        """Write one explicit Arrow batch; source lines require write_source."""
        self._require_open()
        try:
            if table == "ligne_donnee":
                raise AuditStoreError("source lines require explicit originals")
            self._validate_metadata(table, batch)
            self._write_shard(table, batch)
        except BaseException as error:
            self._failed = True
            if not isinstance(error, Exception):
                raise
            raise self._sanitized_failure(error) from None
    def write_records(self, table: str, records: Iterable[Mapping[str, Any]]) -> None:
        """Lazily validate rows; retain at most one declared rows/bytes batch.

        A single supplied row is materialized before its byte size is known;
        callers must not build unbounded values before invoking this method.
        """
        self._require_open()
        try:
            pending: list[dict[str, Any]] = []
            size = 0
            consumed = False
            schema = SCHEMAS[table]
            for record in records:
                consumed = True
                row = MODELS[table].model_validate(record).model_dump(mode="python")
                bound = sum(_arrow_value_bound(row[field.name], field.type) for field in schema)
                if pending and (size + bound > self._limits.batch_bytes or len(pending) == self._limits.batch_rows):
                    self.write_batch(table, next(record_batches(table, pending, batch_rows=self._limits.batch_rows)))
                    pending = []
                    size = 0
                if bound > self._limits.batch_bytes:
                    self.write_batch(table, next(record_batches(table, [row])))
                    continue
                pending.append(row)
                size += bound
                if len(pending) == self._limits.batch_rows:
                    self.write_batch(table, next(record_batches(table, pending, batch_rows=self._limits.batch_rows)))
                    pending = []
                    size = 0
            if pending or not consumed:
                self.write_batch(table, next(record_batches(table, pending, batch_rows=self._limits.batch_rows)))
        except BaseException as error:
            self._failed = True
            if not isinstance(error, Exception):
                raise
            raise self._sanitized_failure(error) from None
    def write_source(self, metadata: pa.RecordBatch, originals: pa.RecordBatch, *, source: str) -> None:
        """Keep each source/schema in separate shards, including empty structs."""
        self._require_open()
        try:
            if not isinstance(source, str) or not source or len(source) > 256:
                raise AuditStoreError("invalid audit source identity")
            self._validate_metadata("ligne_donnee", metadata)
            self._check_batch(originals)
            if metadata.nbytes + originals.nbytes > self._limits.batch_bytes:
                raise AuditStoreError("audit source byte budget exceeded")
            if any(value != source for value in metadata.column("source").to_pylist()):
                raise AuditStoreError("audit source identity mismatch")
            batch = source_line_batch(metadata, originals, source_schema=originals.schema)
            digest = sha256(source.encode() + b"\0" + originals.schema.serialize().to_pybytes()).hexdigest()
            self._write_shard("ligne_donnee", batch, shard=digest)
        except BaseException as error:
            self._failed = True
            if not isinstance(error, Exception):
                raise
            raise self._sanitized_failure(error) from None
    def add_resource(self, content: bytes) -> str:
        """Return a run-local content-hash reference; deduplicate on disk."""
        self._require_open()
        try:
            if not isinstance(content, bytes):
                raise AuditStoreError("audit resource requires bytes")
            if len(content) > self._limits.resource_bytes:
                raise AuditStoreError("audit resource byte budget exceeded")
            digest = sha256(content).hexdigest()
            relative = f"resources/{digest}.bin"
            path = self._resources_directory() / f"{digest}.bin"
            if self._staging_bytes + len(content) <= self._limits.staging_bytes:
                # Exclusive create is the existence test: one filesystem call for a new resource.
                try:
                    stream = path.open("xb")
                except FileExistsError:
                    self._verify_existing_resource(path, content)
                    return relative
                with stream, _BudgetSink(stream, self) as sink:
                    sink.write(content)
                return relative
            # Over budget: only an already-stored identical resource may still be returned.
            if path.is_symlink():
                raise AuditStoreError("unsafe audit resource path")
            if path.exists():
                self._verify_existing_resource(path, content)
                return relative
            self._check_staging(len(content))
            return relative
        except BaseException as error:
            self._failed = True
            if not isinstance(error, Exception):
                raise
            raise self._sanitized_failure(error) from None
    def _sanitized_failure(self, error: BaseException) -> BaseException:
        self._failed = True
        if not isinstance(error, Exception):
            return error
        safe_messages = {
            "audit staging byte budget exceeded",
            "audit batch rows/bytes budget exceeded",
            "audit source byte budget exceeded",
            "audit resource byte budget exceeded",
            "audit batch identity mismatch",
            "audit source identity mismatch",
        }
        message = str(error) if isinstance(error, AuditStoreError) and str(error) in safe_messages else "audit staging operation failed"
        return AuditStoreError(message)
    def close(self) -> None:
        """Close staging, materializing absent tables with their explicit schema."""
        self._require_authority()
        if self._failed:
            raise AuditStoreError("audit store failed; staging is incomplete")
        if self._closed:
            return
        try:
            for table, schema in SCHEMAS.items():
                if not self._parts[table]:
                    self._write_shard(table, pa.RecordBatch.from_pylist([], schema=schema))
            self._closed = True
        except BaseException as error:
            self._failed = True
            if not isinstance(error, Exception):
                raise
            raise self._sanitized_failure(error) from None
    def __enter__(self) -> Self:
        self._require_open()
        return self
    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self._require_authority()
        if exc_type is not None:
            self._failed = True
            return
        self.close()
