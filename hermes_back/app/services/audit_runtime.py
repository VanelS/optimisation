"""Run-local side channel for actual reads, never a complete published audit.

Construct and close in the same synchronous worker as AuditStore. Pass the live
object through RunnableConfig.configurable['audit_context'], not through JSON or
business columns. Source positions are zero-based positions in ingestion OUTPUT
(retained reader rows); preserve these integers before business masks/reset_index.
Admissions are versioned resource event shards pending a later publication join.
No source values/evaluations are retained. Identity ambiguity remains a population
join at publication, including reader exclusions, excluding context resources.
"""
import json
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal, Self
import pyarrow as pa
from app.domain.audit_identity import BusinessKeyDeclaration, PeriodDeclaration
from app.main_pipeline_control.step1_data_ingestion.observation import ReadObservation, ReadObserver
from app.services.audit_arrow import SCHEMAS
from app.services.audit_ingestion import SourceAuditContext, observation_batch
from app.services.audit_store import AuditStore
class AuditRuntimeError(RuntimeError):
    """Fail-closed runtime error without business values or filesystem paths."""
@dataclass(frozen=True)
class RuntimeSource:
    captured_file_ref: str
    role: Literal["ecriture", "contexte"]
    business_key: BusinessKeyDeclaration | None = None
    period: PeriodDeclaration | None = None
    def __post_init__(self) -> None:
        if self.role not in ("ecriture", "contexte") or not self.captured_file_ref.strip():
            raise AuditRuntimeError("invalid runtime source declaration")
        if self.role == "contexte" and (self.business_key is not None or self.period is not None):
            raise AuditRuntimeError("context sources cannot declare writing identity")
        if (self.business_key is None) != (self.period is None):
            raise AuditRuntimeError("writing identity requires a row period declaration")
    @classmethod
    def from_declaration(cls, captured_file_ref: str, declaration: Mapping) -> Self:
        """Restore the exact frozen source declaration, including FR/EN aliases."""
        key, period = declaration.get("business_key"), declaration.get("period")
        return cls(
            captured_file_ref,
            declaration["role"],
            BusinessKeyDeclaration(key["version"], tuple(key["columns"]), tuple((name, tuple(aliases)) for name, aliases in key["aliases"]))
            if key is not None
            else None,
            PeriodDeclaration(period["version"], tuple(period["year_columns"]), tuple(period["month_columns"]))
            if period is not None
            else None,
        )
class AuditRuntime:
    """Bind observations and compact positional identities to one writer authority.

    The caller owns the lifetime using ``with AuditRuntime(...)`` around the whole
    graph. ``ingestion_scope`` aborts on read/write failure or interruption but
    does not close on success: subsequent engine observers need the same store.
    Closing creates diagnostic staging only, never asserts admissions/completeness.
    """
    def __init__(self, store: AuditStore, *, execution_id: str, capture_id: str, sources: Mapping[str, RuntimeSource]) -> None:
        store.__enter__()
        if not execution_id.strip() or not capture_id.strip() or not all(isinstance(source, RuntimeSource) for source in sources.values()):
            raise AuditRuntimeError("invalid runtime identity or sources")
        self.store = store
        self.execution_id = execution_id
        self.capture_id = capture_id
        self.sources = MappingProxyType(dict(sources))
        self._positions: dict[str, list[str]] = {name: [] for name in sources}
        self._observed_counts = dict.fromkeys(sources, 0)
        self._started: set[str] = set()
        self._admission_refs: list[str] = []
        self._schema_refs: set[str] = set()
        self._failed = False
        self._closed = False
        self._abort_flushes: list[Callable[[], None]] = []
    @property
    def failed(self) -> bool:
        return self._failed or self.store.failed
    @property
    def admissions_complete(self) -> bool:
        return False
    @property
    def admission_refs(self) -> tuple[str, ...]:
        return tuple(self._admission_refs)
    @property
    def schema_refs(self) -> tuple[str, ...]:
        return tuple(sorted(self._schema_refs))
    def _require_open(self) -> None:
        if self._failed or self._closed:
            raise AuditRuntimeError("audit runtime is failed or closed")
        self.store.__enter__()
    def register_flush_on_abort(self, flush: Callable[[], None]) -> None:
        """Run ``flush`` before the store is marked failed, so observations buffered by an engine survive an abort."""
        self._abort_flushes.append(flush)
    def _abort(self, error: BaseException) -> None:
        if not self._failed and not self.store.failed:
            for flush in self._abort_flushes:
                try:
                    flush()
                except Exception:
                    break  # the store is being aborted anyway; keep the original error
        self._failed = True
        self.store.__exit__(type(error), error, error.__traceback__)
    @contextmanager
    def ingestion_scope(self) -> Iterator[None]:
        self._require_open()
        try:
            yield
        except BaseException as error:
            self._abort(error)
            raise
    def row_uids(self, source: str) -> tuple[str, ...]:
        """Position -> row_uid in reader output order, not pandas index labels.

        Reader exclusions/boundary probes are persisted but not in this mapping.
        For subsets use ``row_uid(source, original_position)`` to avoid copies.
        """
        self._require_open()
        return tuple(self._positions[source])
    def row_uid(self, source: str, original_position: int) -> str:
        self._require_open()
        if type(original_position) is not int or original_position < 0:
            raise AuditRuntimeError("invalid original source position")
        try:
            return self._positions[source][original_position]
        except (KeyError, IndexError):
            raise AuditRuntimeError("unknown original source position") from None
    def source_observer(self, source: str) -> ReadObserver:
        """Start one actual read; preserve supplied ordinals/coordinates when splitting.

        Subsequent observations must carry their original ordinal_start, including
        gaps. The runtime never replaces it with a received-row counter.
        """
        self._require_open()
        if source not in self.sources or source in self._started:
            raise AuditRuntimeError("unknown or already observed audit source")
        self._started.add(source)
        def collect(observation: ReadObservation) -> None:
            self._require_open()
            try:
                for start in range(0, max(len(observation.data), 1), self.store.limits.batch_rows):
                    stop = min(start + self.store.limits.batch_rows, len(observation.data))
                    part = replace(
                        observation,
                        data=observation.data.iloc[start:stop],
                        ordinal_start=observation.ordinal_start + start,
                        dispositions=observation.dispositions[start:stop],
                        physical_rows=observation.physical_rows[start:stop] if observation.physical_rows is not None else None,
                    )
                    self._write_observation(source, part)
            except BaseException as error:
                self._abort(error)
                if not isinstance(error, Exception):
                    raise
                raise AuditRuntimeError("audit source observation failed") from None
        return collect
    def _write_observation(self, source: str, observation: ReadObservation) -> None:
        declaration = self.sources[source]
        schema = pa.Schema.from_pandas(observation.data, preserve_index=False).remove_metadata()
        # Each observed type/schema has its own store shard; null-only batches
        # must not coerce a later typed batch or a heterogeneous resource.
        schema_ref = self.store.add_resource(schema.serialize().to_pybytes())
        self._schema_refs.add(schema_ref)
        context = SourceAuditContext(
            self.execution_id,
            self.capture_id,
            source,
            declaration.role,
            declaration.captured_file_ref,
            schema_ref,
            schema,
            business_key=declaration.business_key,
            period=declaration.period,
        )
        batch = observation_batch(context, observation)
        # Size the complete typed/JSON batch before any source write, not by
        # retrying a failed store. Preflight also rejects oversized single rows.
        pending = [(0, batch.num_rows)]
        ranges = []
        while pending:
            start, stop = pending.pop()
            if batch.slice(start, stop - start).nbytes <= self.store.limits.batch_bytes:
                ranges.append((start, stop))
            elif stop - start <= 1:
                raise AuditRuntimeError("audit source byte budget exceeded")
            else:
                middle = (start + stop) // 2
                pending.extend(((middle, stop), (start, middle)))
        for start, stop in ranges:
            part = batch.slice(start, stop - start)
            metadata = pa.RecordBatch.from_arrays(
                [part.column(name) for name in SCHEMAS["ligne_donnee"].names], schema=SCHEMAS["ligne_donnee"]
            )
            values = part.column("valeurs_originales")
            originals = pa.RecordBatch.from_arrays([values.field(i) for i in range(len(schema))], schema=schema)
            self.store.write_source(metadata, originals, source=source)
            uids = metadata.column("row_uid").to_pylist()
            self._positions[source].extend(
                uid for uid, disposition in zip(uids, observation.dispositions[start:stop], strict=True) if disposition == "retenue"
            )
            self._observed_counts[source] += part.num_rows
    def record_admissions(
        self,
        source: str,
        original_positions: Iterable[int],
        *,
        excluded: bool = False,
        reason: str | None = None,
        filter_ref: str | None = None,
    ) -> None:
        """Record the REAL executed mask, no reevaluation or implicit complement.

        ``original_positions`` are zero-based ingestion-output positions saved
        before masks/index resets. ``excluded=True`` requires reason/filter_ref;
        the default explicitly admits ONLY supplied positions. Call admission
        once final masks have run, never mark survivors of an intermediate mask
        admitted. Reader-excluded/context rows cannot be admitted by this API.
        Versioned resources contain execution_id/source/row_uid/admission/reason/
        filter_ref; publication must join them to observations and reject missing
        or contradictory events. No source Parquet is rewritten here.
        """
        self._require_open()
        try:
            if type(excluded) is not bool or source not in self._started or self.sources[source].role != "ecriture":
                raise AuditRuntimeError("invalid audit admission source or decision")
            if excluded and (not reason or not reason.strip() or not filter_ref or not filter_ref.strip()):
                raise AuditRuntimeError("exclusion requires reason and filter reference")
            if not excluded and (reason is not None or filter_ref is not None):
                raise AuditRuntimeError("admission cannot carry exclusion metadata")
            pending: list[dict] = []
            pending_bytes = len(self._admission_content([]))
            for position in original_positions:
                event = {
                    "execution_id": self.execution_id,
                    "source": source,
                    "row_uid": self.row_uid(source, position),
                    "admission": "exclue" if excluded else "admise",
                    "motif_exclusion": reason,
                    "filtre_ref": filter_ref,
                }
                event_bytes = len(json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
                if pending and (
                    len(pending) == self.store.limits.batch_rows or pending_bytes + event_bytes + 1 > self.store.limits.resource_bytes
                ):
                    self._admission_refs.append(self.store.add_resource(self._admission_content(pending)))
                    pending = []
                    pending_bytes = len(self._admission_content([]))
                pending_bytes += event_bytes + (1 if pending else 0)
                pending.append(event)
                if pending_bytes > self.store.limits.resource_bytes:
                    raise AuditRuntimeError("audit admission resource budget exceeded")
            if pending:
                self._admission_refs.append(self.store.add_resource(self._admission_content(pending)))
        except BaseException as error:
            self._abort(error)
            if not isinstance(error, Exception):
                raise
            raise AuditRuntimeError("audit admission recording failed") from None
    @staticmethod
    def _admission_content(events: list[dict]) -> bytes:
        return json.dumps(
            {"schema_version": "audit-admissions@1", "events": events},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    def close(self) -> None:
        if self._closed:
            return
        self._require_open()
        self.store.close()
        self._closed = True
    def __enter__(self) -> Self:
        self._require_open()
        return self
    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        if isinstance(exc_value, BaseException):
            self._abort(exc_value)
        elif not self.failed:
            self.close()
