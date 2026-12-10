"""[Ligne de résumé non visible dans la vidéo]

``publish_audit(store, execution, artifacts_root=..., primary_source=...,
external_refs=(...))`` returns a compact reference for a FUTURE repository
transaction. A returned reference alone does not make a run visible or successful.
The caller supplies the strict terminal ExecutionRecord and frozen budgets.
Diagnostic mode tolerates unresolved population/provenance, not corrupt evidence.
All disk, Arrow, hashing and DuckDB work must run in a synchronous worker.
Readers use read_publication_manifest with the authorized repository reference,
never a glob. External capture references are explicit caller attestations; this
module cannot authenticate the input capture or commit/retain it in SQLite.
"""

import asyncio
import io
import json
import os
import threading
import time
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import ValidationError

from app.domain.audit_contracts import ExecutionRecord
from app.services.audit_arrow import MODELS, SCHEMAS, record_batches
from app.services.audit_settings import AuditResourceLimits
from app.services.audit_store import AuditStore

VERSION = "audit-publication@1"
DIMENSIONS = ("macro", "sous_macro")
ROW_STAGE_VERSIONS = ("audit-row-stages@2",)
EVENT_COLUMNS = (
    "kind",
    "execution_id",
    "invocation_id",
    "source",
    "row_uid",
    "dimension",
    "assignment_id",
    "artifact_id",
    "evaluation_id",
    "value",
    "stage",
    "proof_status",
    "result_uid",
)


class AuditPublicationError(RuntimeError):
    """Fail-closed publication error, with a safe invariant name, no input values."""


class _PublicationBudget:
    """One worker owns the total private footprint, including failed retries."""

    def __init__(self, staging: Path, limits: AuditResourceLimits) -> None:
        self.limit = limits.staging_bytes
        self.used = 0
        for path in staging.rglob("*"):
            _confined(staging, path.relative_to(staging).as_posix())
            if path.is_file():
                self.used += path.stat().st_size
        self.check(0)

    def check(self, size: int) -> None:
        if self.used + size > self.limit:
            raise AuditPublicationError("publication staging byte budget exceeded")


class _PublicationSink(io.RawIOBase):
    def __init__(self, stream: BinaryIO, budget: _PublicationBudget) -> None:
        super().__init__()
        self.stream = stream
        self.budget = budget

    def writable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.stream.tell()

    def write(self, content: Any) -> int:
        self.budget.check(memoryview(content).nbytes)
        written = self.stream.write(content)
        self.budget.used += written
        return written

    def flush(self) -> None:
        if not self.stream.closed:
            self.stream.flush()


class _DeadlineConnection:
    """Only interrupt crosses threads; all query/cursor work stays in the owner."""

    def __init__(self, connection: Any, expired: threading.Event, deadline: float) -> None:
        self.connection = connection
        self.expired = expired
        self.deadline = deadline

    def check(self) -> None:
        if self.expired.is_set() or time.monotonic() >= self.deadline:
            raise AuditPublicationError("audit DuckDB operation timeout")

    def __getattr__(self, name: str) -> Any:
        member = getattr(self.connection, name)
        if not callable(member) or name == "close":
            return member

        def invoke(*args: Any, **kwargs: Any) -> Any:
            self.check()
            result = member(*args, **kwargs)
            self.check()
            if name == "cursor":
                return _DeadlineConnection(result, self.expired, self.deadline)
            if result is self.connection:
                return self
            return result

        return invoke


def _worker() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AuditPublicationError("audit publication requires a synchronous worker")


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _decode(content: bytes | str) -> Any:
    def invalid_constant(value: str) -> None:
        raise AuditPublicationError("invalid JSON constant")

    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise AuditPublicationError("duplicate JSON member")
            result[key] = value
        return result

    return json.loads(content, parse_constant=invalid_constant, object_pairs_hook=unique_pairs)


def _confined(root: Path, relative: str, *, exists: bool = True) -> Path:
    if (
        not isinstance(relative, str)
        or "\\" in relative
        or ":" in relative
        or any(part.endswith((".", " ")) for part in relative.split("/"))
    ):
        raise AuditPublicationError("unsafe relative audit path")
    parts = PurePosixPath(relative)
    if parts.is_absolute() or not parts.parts or any(part in (".", "..") for part in parts.parts):
        raise AuditPublicationError("unsafe relative audit path")
    current = root
    for part in parts.parts:
        current /= part
        if current.is_symlink() or current.is_junction():
            raise AuditPublicationError("linked audit path forbidden")
    if not current.resolve(strict=exists).is_relative_to(root):
        raise AuditPublicationError("audit path escapes root")
    return current


def _hash_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def _rename_generation(source: Path, destination: Path) -> None:
    if source.stat().st_dev != destination.parent.stat().st_dev:
        raise AuditPublicationError("publication requires same volume")
    os.rename(source, destination)


def _reject(connection: Any, sql: str, invariant: str, parameters: list | None = None) -> None:
    if connection.execute(f"SELECT EXISTS ({sql})", parameters or []).fetchone()[0]:
        raise AuditPublicationError(invariant)


@contextmanager
def _connection(work: Path, limits: AuditResourceLimits):
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    connection = duckdb.connect(
        ":memory:",
        config={
            "threads": limits.duckdb_threads,
            "memory_limit": f"{limits.duckdb_memory_bytes}B",
            "max_temp_directory_size": f"{limits.duckdb_temp_bytes}B",
            "temp_directory": str(work),
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
            "allow_unsigned_extensions": False,
        },
    )
    expired = threading.Event()
    deadline = time.monotonic() + limits.query_timeout_seconds

    def interrupt() -> None:
        expired.set()
        connection.interrupt()

    timer = threading.Timer(limits.query_timeout_seconds, interrupt)
    timer.daemon = True
    try:
        timer.start()
        connection.execute("SET disabled_filesystems='HTTPFileSystem,S3FileSystem'")
        guarded = _DeadlineConnection(connection, expired, deadline)
        guarded.check()
        yield guarded
        guarded.check()
    finally:
        timer.cancel()
        timer.join()
        connection.close()


def _batches(connection: Any, sql: str, limits: AuditResourceLimits, parameters: list | None = None):
    cursor = connection.execute(sql, parameters or [])
    names = [column[0] for column in cursor.description]
    while values := cursor.fetchmany(limits.batch_rows):
        records = [dict(zip(names, row, strict=True)) for row in values]
        if pa.Table.from_pylist(records).nbytes > limits.batch_bytes:
            raise AuditPublicationError("publication batch byte budget exceeded")
        yield records


def _load_tables(connection: Any, staging: Path, limits: AuditResourceLimits) -> dict[str, list[Path]]:
    files: dict[str, list[Path]] = {}
    for table, schema in SCHEMAS.items():
        json_fields = tuple(name for name in schema.names if name.endswith("_json"))
        paths = sorted((staging / table).rglob("*.parquet"))
        files[table] = paths
        empty = pa.Table.from_batches([], schema=schema)
        connection.register("audit_empty", empty)
        connection.execute(f'CREATE TABLE "{table}" AS SELECT * FROM audit_empty')
        connection.unregister("audit_empty")
        for path in paths:
            _confined(staging, path.relative_to(staging).as_posix())
            with pq.ParquetFile(path) as reader:
                actual = reader.schema_arrow
                projected = pa.schema([actual.field(name) for name in schema.names], metadata=actual.metadata)
                if not projected.equals(schema, check_metadata=True):
                    raise AuditPublicationError("audit Arrow schema mismatch")
                for batch in reader.iter_batches(batch_size=limits.batch_rows, columns=schema.names):
                    if batch.nbytes > limits.batch_bytes:
                        raise AuditPublicationError("audit input batch byte budget exceeded")
                    batch.validate(full=True)
                    last_valid_json: dict[str, str] = {}
                    for row in batch.to_pylist():
                        MODELS[table].model_validate(row)
                        for name in json_fields:
                            value = row[name]
                            if value is not None and last_valid_json.get(name) != value:
                                _decode(value)
                                last_valid_json[name] = value
                        if table == "ligne_donnee":
                            _validate_key(row)
                    connection.register("audit_batch", batch)
                    connection.execute(f'INSERT INTO "{table}" SELECT * FROM audit_batch')
                    connection.unregister("audit_batch")
    return files


def _validate_key(row: dict) -> None:
    content = row["cle_metier_composants_json"]
    if content is None:
        return
    key = _decode(content)
    if not isinstance(key, dict) or key.get("version") != row["cle_metier_version"] or not isinstance(key.get("components"), list):
        raise AuditPublicationError("business key version/components mismatch")
    components = key["components"]
    names = [component["name"] for component in components]
    if not components or len(set(names)) != len(names) or names[0] != "periode_metier":
        raise AuditPublicationError("invalid business key components")
    if row["cle_metier_disponible"]:
        if any(
            component["type"] != "text" or not isinstance(component["value"], str) or not component["value"].strip()
            for component in components
        ):
            raise AuditPublicationError("available key has missing components")
        if sha256(_json(key)).hexdigest() != row["cle_metier_hash"]:
            raise AuditPublicationError("business key digest mismatch")
        import re

        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", components[0]["value"]) or components[0]["value"].startswith("0000"):
            raise AuditPublicationError("invalid business key period")


def _insert_event_batch(connection: Any, table: str, records: list[dict], limits: AuditResourceLimits) -> None:
    if not records:
        return
    schema = (
        pa.schema([(name, pa.string()) for name in ("execution_id", "source", "row_uid", "admission", "motif_exclusion", "filtre_ref")])
        if table == "admissions"
        else pa.schema(
            [(name, pa.string()) for name in EVENT_COLUMNS]
            + [("event_order", pa.int64()), ("producer_count", pa.int64()), ("payload", pa.string())]
        )
    )
    batch = pa.RecordBatch.from_pylist(records, schema=schema)
    if batch.num_rows > limits.batch_rows or batch.nbytes > limits.batch_bytes:
        raise AuditPublicationError("event batch rows/bytes budget exceeded")
    batch.validate(full=True)
    connection.register("audit_events", batch)
    try:
        connection.execute(f'INSERT INTO "{table}" SELECT * FROM audit_events')
    finally:
        connection.unregister("audit_events")


def _load_resources(connection: Any, staging: Path, limits: AuditResourceLimits) -> list[Path]:
    connection.execute("CREATE TABLE resources (ref VARCHAR, digest VARCHAR, version VARCHAR)")
    columns = ",".join(f'"{name}" VARCHAR' for name in EVENT_COLUMNS)
    connection.execute(f"CREATE TABLE events ({columns}, event_order BIGINT, producer_count BIGINT, payload VARCHAR)")
    connection.execute(
        "CREATE TABLE admissions (execution_id VARCHAR, source VARCHAR, row_uid VARCHAR, admission VARCHAR, motif_exclusion VARCHAR, filtre_ref VARCHAR)"
    )
    paths = sorted((staging / "resources").glob("*.bin"))
    for path in paths:
        ref = path.relative_to(staging).as_posix()
        _confined(staging, ref)
        if path.stat().st_size > limits.resource_bytes or _hash_file(path) != path.stem:
            raise AuditPublicationError("resource budget/digest mismatch")
        content = path.read_bytes()
        document = _decode(content) if content.lstrip().startswith((b"{", b"[")) else None
        version = document.get("schema_version") if isinstance(document, dict) else None
        connection.execute("INSERT INTO resources VALUES (?, ?, ?)", [ref, path.stem, str(version) if version is not None else None])
        if isinstance(document, dict) and version == "audit-admissions@1":
            events = document["events"]
            if not isinstance(events, list) or len(events) > limits.batch_rows:
                raise AuditPublicationError("admission resource row budget exceeded")
            validated = []
            for event in events:
                expected = ("execution_id", "source", "row_uid", "admission", "motif_exclusion", "filtre_ref")
                if set(event) != set(expected) or event["admission"] not in ("admise", "exclue"):
                    raise AuditPublicationError("invalid admission event")
                validated.append(event)
            _insert_event_batch(connection, "admissions", validated, limits)
        elif isinstance(document, dict) and version == "audit-rule-decisions@1":
            events = document["events"]
            if not isinstance(events, list) or len(events) > limits.batch_rows:
                raise AuditPublicationError("decision resource row budget exceeded")
            validated = []
            for event in events:
                if type(event.get("order")) is not int or event["order"] < 0 or not event.get("invocation_id"):
                    raise AuditPublicationError("invalid decision logical order")
                values = [event.get(name) for name in EVENT_COLUMNS]
                if any(value is not None and not isinstance(value, str) for value in values):
                    raise AuditPublicationError("invalid decision event type")
                validated.append(
                    {
                        **dict(zip(EVENT_COLUMNS, values, strict=True)),
                        "event_order": event["order"],
                        "producer_count": event.get("producer_count"),
                        "payload": _json(event).decode(),
                    }
                )
            _insert_event_batch(connection, "events", validated, limits)
    return paths


def _relations(connection: Any, execution_id: str) -> None:
    keys = {"execution": "execution_id", "ligne_donnee": "row_uid", "resultat": "row_uid", "lignage": "lien_id"}
    for table in SCHEMAS:
        key = keys.get(table, "evaluation_id")
        _reject(connection, f'SELECT {key} FROM "{table}" GROUP BY {key} HAVING count(*) > 1', f"duplicate {table} primary key")
        _reject(connection, f'SELECT 1 FROM "{table}" WHERE execution_id <> ?', "cross execution evidence", [execution_id])
    _reject(
        connection,
        "SELECT 1 FROM events WHERE execution_id <> ? UNION ALL SELECT 1 FROM admissions WHERE execution_id <> ?",
        "cross execution event",
        [execution_id, execution_id],
    )
    _reject(connection, "SELECT 1 FROM events GROUP BY invocation_id,event_order HAVING count(*) > 1", "duplicate decision order")
    _reject(
        connection,
        "SELECT 1 FROM events WHERE execution_id IS NULL OR kind IS NULL OR invocation_id IS NULL OR event_order IS NULL",
        "missing decision identity",
    )
    _reject(
        connection,
        "SELECT 1 FROM admissions WHERE execution_id IS NULL OR source IS NULL OR row_uid IS NULL OR (admission='exclue' AND (motif_exclusion IS NULL OR filtre_ref IS NULL)) OR (admission='admise' AND (motif_exclusion IS NOT NULL OR filtre_ref IS NOT NULL))",
        "invalid admission metadata",
    )
    _reject(
        connection,
        "SELECT 1 FROM lignage GROUP BY etape_id,artifact_id,result_uid,row_uid_source,row_uid_cible,evaluation_id,dimension,nature HAVING count(*)>1",
        "duplicate semantic lineage producer",
    )
    _reject(
        connection, "SELECT 1 FROM resultat WHERE result_uid IS NOT NULL GROUP BY result_uid HAVING count(*)>1", "duplicate result identity"
    )
    for table, field in (("evaluation", "row_uid"), ("resultat", "row_uid"), ("lignage", "row_uid_source"), ("lignage", "row_uid_cible")):
        _reject(
            connection,
            f'SELECT 1 FROM "{table}" t LEFT JOIN ligne_donnee l ON t.{field}=l.row_uid WHERE t.{field} IS NOT NULL AND l.row_uid IS NULL',
            "orphan source occurrence",
        )
    _reject(
        connection,
        "SELECT 1 FROM evaluation e JOIN ligne_donnee l USING(row_uid) WHERE l.role <> 'ecriture'",
        "context evaluation forbidden",
    )
    _reject(
        connection, "SELECT 1 FROM resultat r JOIN ligne_donnee l USING(row_uid) WHERE l.role <> 'ecriture'", "context result forbidden"
    )
    for child, kind in (("evaluation_regle", "regles"), ("evaluation_historique", "historique"), ("evaluation_ia", "ia")):
        _reject(
            connection,
            f"SELECT 1 FROM {child} c LEFT JOIN evaluation e USING(evaluation_id) WHERE e.evaluation_id IS NULL OR e.etape_type <> '{kind}'",
            "orphan or wrong evaluation child",
        )
        _reject(
            connection,
            f"SELECT 1 FROM evaluation e LEFT JOIN {child} c USING(evaluation_id) WHERE e.etape_type='{kind}' AND c.evaluation_id IS NULL",
            "missing evaluation child",
        )
    _reject(
        connection,
        "SELECT 1 FROM evaluation_regle c JOIN evaluation e USING(evaluation_id) WHERE c.dimension<>e.dimension OR c.passe<>e.etape_id",
        "rule child dimension/stage mismatch",
    )
    _reject(
        connection,
        "SELECT 1 FROM lignage l LEFT JOIN evaluation e USING(evaluation_id) WHERE l.evaluation_id IS NOT NULL AND (e.evaluation_id IS NULL OR e.row_uid<>l.row_uid_source OR e.dimension<>l.dimension OR e.etape_id<>l.etape_id)",
        "invalid lineage producer",
    )
    _reject(connection, "SELECT 1 FROM admissions GROUP BY row_uid HAVING count(*)>1", "duplicate admission decision")
    _reject(
        connection,
        "SELECT 1 FROM admissions a LEFT JOIN ligne_donnee l USING(row_uid) WHERE l.row_uid IS NULL OR l.source<>a.source OR l.role<>'ecriture' OR l.admission<>'observee'",
        "invalid admission target",
    )
    _reject(
        connection,
        "SELECT 1 FROM events e LEFT JOIN ligne_donnee l USING(row_uid) WHERE e.row_uid IS NOT NULL AND l.row_uid IS NULL",
        "orphan decision occurrence",
    )
    _reject(
        connection,
        "SELECT 1 FROM events e LEFT JOIN evaluation v USING(evaluation_id) WHERE e.evaluation_id IS NOT NULL AND v.evaluation_id IS NULL",
        "orphan decision evaluation",
    )


def _resolve_admissions(connection: Any, primary_source: str) -> None:
    connection.execute(
        "UPDATE ligne_donnee SET admission=a.admission, motif_exclusion=a.motif_exclusion, filtre_ref=a.filtre_ref FROM admissions a WHERE ligne_donnee.row_uid=a.row_uid"
    )
    connection.execute("UPDATE ligne_donnee SET cle_metier_ambigue=false")
    connection.execute(
        "UPDATE ligne_donnee SET cle_metier_ambigue=true WHERE source=? AND role='ecriture' AND cle_metier_hash IN (SELECT cle_metier_hash FROM ligne_donnee WHERE source=? AND role='ecriture' AND cle_metier_hash IS NOT NULL GROUP BY cle_metier_hash HAVING count(*)>1)",
        [primary_source, primary_source],
    )


def _assignments(connection: Any) -> None:
    connection.execute("CREATE TABLE assignments AS SELECT * FROM events WHERE kind='assignment'")
    _reject(connection, "SELECT 1 FROM assignments GROUP BY assignment_id HAVING count(*)>1", "duplicate assignment identity")
    _reject(
        connection,
        "SELECT 1 FROM assignments WHERE assignment_id IS NULL OR artifact_id IS NULL OR value IS NULL OR value IN ('','Missing') OR dimension NOT IN ('macro','sous_macro')",
        "invalid rule assignment",
    )
    connection.execute(
        "CREATE TABLE producers AS SELECT a.assignment_id,a.invocation_id,a.event_order,a.row_uid,a.dimension,a.value,a.stage,a.artifact_id,l.evaluation_id,l.row_uid_source FROM assignments a JOIN lignage l ON l.result_uid=a.assignment_id AND l.artifact_id=a.artifact_id AND l.row_uid_cible=a.row_uid AND l.dimension=a.dimension AND l.etape_id=a.stage AND l.nature IN ('contribution','propagation_key')"
    )
    _reject(
        connection,
        "SELECT 1 FROM assignments a LEFT JOIN (SELECT assignment_id,count(*) n FROM producers GROUP BY assignment_id) p USING (assignment_id) WHERE p.n IS NULL OR p.n<>a.producer_count",
        "assignment missing producers",
    )
    _reject(
        connection,
        "SELECT 1 FROM assignments a WHERE a.producer_count IS NULL OR a.producer_count<=0 OR a.row_uid IS NULL OR a.dimension IS NULL OR a.stage IS NULL",
        "missing assignment identity/count",
    )
    _reject(
        connection,
        "SELECT 1 FROM producers p JOIN evaluation e USING(evaluation_id) WHERE e.etape_type<>'regles' OR e.dimension<>p.dimension OR e.etape_id<>p.stage OR NOT list_contains(e.champs_proposes,p.dimension) OR (CASE p.dimension WHEN 'macro' THEN e.macro_proposee ELSE e.sous_macro_proposee END) IS DISTINCT FROM p.value",
        "fictitious rule attribution",
    )
    _reject(
        connection,
        "SELECT 1 FROM lignage l WHERE l.nature IN ('contribution','propagation_key') AND NOT EXISTS (SELECT 1 FROM producers p WHERE p.assignment_id=l.result_uid AND p.evaluation_id=l.evaluation_id AND p.row_uid=l.row_uid_cible)",
        "invalid propagation assignment",
    )
    _reject(
        connection,
        "SELECT 1 FROM producers p WHERE NOT EXISTS (SELECT 1 FROM lignage c WHERE c.nature='candidat' AND c.artifact_id=p.artifact_id AND c.result_uid=c.artifact_id AND c.row_uid_source=p.row_uid_source AND c.evaluation_id=p.evaluation_id AND c.dimension=p.dimension AND c.etape_id=p.stage)",
        "propagation lacks candidate lineage",
    )
    _reject(
        connection,
        "SELECT 1 FROM lignage WHERE (nature='propagation_key' AND row_uid_source=row_uid_cible) OR (nature='contribution' AND row_uid_source IS DISTINCT FROM row_uid_cible)",
        "incompatible propagation edge",
    )
    _reject(
        connection,
        "SELECT 1 FROM events d JOIN evaluation e USING(evaluation_id) WHERE d.kind='direct_assignment' AND (d.row_uid<>e.row_uid OR d.dimension<>e.dimension OR d.stage<>e.etape_id OR e.etape_type NOT IN ('historique','ia') OR NOT list_contains(e.champs_proposes,d.dimension) OR (CASE d.dimension WHEN 'macro' THEN e.macro_proposee ELSE e.sous_macro_proposee END) IS DISTINCT FROM d.value)",
        "fictitious direct attribution",
    )
    _reject(
        connection,
        "SELECT 1 FROM events d JOIN evaluation_ia i USING(evaluation_id) WHERE d.kind='direct_assignment' AND i.decision<>'acceptee'",
        "rejected AI attribution",
    )
    _reject(
        connection,
        "SELECT 1 FROM events d JOIN evaluation_historique h USING(evaluation_id) WHERE d.kind='direct_assignment' AND (h.resolution<>'retenue' OR h.preuve_retenue_ref IS NULL)",
        "unselected history attribution",
    )
    connection.execute(
        "CREATE TABLE applied AS SELECT DISTINCT evaluation_id,dimension FROM producers UNION SELECT DISTINCT evaluation_id,dimension FROM events WHERE kind='direct_assignment'"
    )
    _reject(
        connection,
        "SELECT 1 FROM evaluation e WHERE len(e.champs_attribues)>0 AND NOT EXISTS (SELECT 1 FROM applied a WHERE a.evaluation_id=e.evaluation_id AND list_contains(e.champs_attribues,a.dimension))",
        "unobserved attribution",
    )
    connection.execute(
        "UPDATE evaluation SET statut='appliquee',champs_attribues=[a.dimension] FROM applied a WHERE evaluation.evaluation_id=a.evaluation_id"
    )


def _finals(connection: Any, diagnostic: bool) -> None:
    connection.execute("CREATE TABLE finals AS SELECT * FROM events WHERE kind='final'")
    connection.execute("CREATE TABLE provenance AS SELECT * FROM events WHERE kind='result_provenance'")
    _reject(
        connection,
        "SELECT 1 FROM finals WHERE dimension IS NULL OR dimension NOT IN ('macro','sous_macro') OR value IS NULL OR proof_status IS NULL OR (proof_status='rules' AND assignment_id IS NULL) OR (proof_status IN ('q1','ai') AND evaluation_id IS NULL) OR (proof_status='preexisting' AND (evaluation_id IS NOT NULL OR assignment_id IS NOT NULL))",
        "invalid final proof shape",
    )
    _reject(
        connection,
        "SELECT 1 FROM finals f JOIN evaluation e USING(evaluation_id) WHERE (f.proof_status='q1' AND e.etape_type<>'historique') OR (f.proof_status='ai' AND e.etape_type<>'ia')",
        "final proof type mismatch",
    )
    for table in ("finals", "provenance"):
        _reject(connection, f"SELECT 1 FROM {table} GROUP BY row_uid,dimension HAVING count(*)>1", "duplicate final dimension")
    if not diagnostic:
        _reject(
            connection,
            "SELECT 1 FROM lignage WHERE nature NOT IN ('candidat','contribution','propagation_key')",
            "unsupported unresolved lineage nature",
        )
        _reject(connection, "SELECT 1 FROM lignage WHERE evaluation_id IS NULL OR dimension IS NULL", "unresolved lineage proof")
        _reject(
            connection,
            "SELECT 1 FROM provenance p LEFT JOIN resultat r USING(row_uid) WHERE r.row_uid IS NULL",
            "missing final result identity",
        )
    _reject(
        connection,
        "SELECT 1 FROM provenance p JOIN resultat r USING(row_uid) WHERE r.result_uid IS DISTINCT FROM p.result_uid",
        "invalid final result identity",
    )
    _reject(
        connection,
        "SELECT 1 FROM provenance p LEFT JOIN finals f USING(row_uid,dimension) WHERE f.row_uid IS NULL OR p.invocation_id<>f.invocation_id OR p.event_order<=f.event_order OR p.assignment_id IS DISTINCT FROM f.assignment_id OR (f.value NOT IN ('','Missing') AND p.evaluation_id IS DISTINCT FROM f.evaluation_id)",
        "incoherent final result provenance",
    )
    _reject(
        connection,
        "SELECT 1 FROM finals f LEFT JOIN assignments a USING(assignment_id) WHERE f.assignment_id IS NOT NULL AND (a.assignment_id IS NULL OR a.row_uid<>f.row_uid OR a.dimension<>f.dimension OR a.artifact_id<>f.artifact_id OR a.value IS DISTINCT FROM f.value OR a.stage<>f.stage OR a.invocation_id<>f.invocation_id OR a.event_order>=f.event_order)",
        "invalid final assignment",
    )
    _reject(
        connection,
        "SELECT 1 FROM finals f WHERE f.assignment_id IS NOT NULL AND EXISTS (SELECT 1 FROM events w WHERE w.kind='withdrawal' AND w.assignment_id=f.assignment_id AND w.invocation_id=f.invocation_id AND w.event_order<f.event_order)",
        "withdrawn final rule assignment",
    )
    _reject(
        connection,
        "SELECT 1 FROM finals f WHERE f.evaluation_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM events d WHERE d.kind='direct_assignment' AND d.evaluation_id=f.evaluation_id AND d.row_uid=f.row_uid AND d.dimension=f.dimension AND d.value=f.value AND d.stage=f.stage AND d.invocation_id=f.invocation_id AND d.event_order<f.event_order AND NOT EXISTS (SELECT 1 FROM events w WHERE w.kind='direct_withdrawal' AND w.evaluation_id=d.evaluation_id AND w.invocation_id=d.invocation_id AND w.event_order>d.event_order AND w.event_order<f.event_order))",
        "unobserved or withdrawn final direct assignment",
    )
    for dimension in DIMENSIONS:
        _reject(
            connection,
            f"SELECT 1 FROM resultat r JOIN finals f ON r.row_uid=f.row_uid AND f.dimension='{dimension}' WHERE r.{dimension}_automatique IS NOT NULL AND ((f.proof_status='rules' AND r.{dimension}_origine<>'RULE') OR (f.proof_status='q1' AND r.{dimension}_origine<>'Q1') OR (f.proof_status='ai' AND r.{dimension}_origine<>'AI') OR (f.proof_status='preexisting' AND r.{dimension}_origine<>'PREEXISTING') OR r.{dimension}_etape_id IS DISTINCT FROM f.stage)",
            "final origin/stage mismatch",
        )
        _reject(
            connection,
            f"SELECT 1 FROM resultat r JOIN finals f ON r.row_uid=f.row_uid AND f.dimension='{dimension}' WHERE r.{dimension}_automatique IS DISTINCT FROM (CASE WHEN f.value IN ('','Missing') THEN NULL ELSE f.value END)",
            "final category mismatch",
        )
        _reject(
            connection,
            f"SELECT 1 FROM resultat r WHERE r.{dimension}_automatique IS NOT NULL AND r.{dimension}_evaluation_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM finals f WHERE f.row_uid=r.row_uid AND f.dimension='{dimension}' AND f.evaluation_id=r.{dimension}_evaluation_id)",
            "fictitious final evaluation reference",
        )
        if not diagnostic:
            _reject(
                connection,
                f"SELECT 1 FROM resultat r JOIN ligne_donnee l USING(row_uid) LEFT JOIN finals f ON r.row_uid=f.row_uid AND f.dimension='{dimension}' LEFT JOIN provenance p ON r.row_uid=p.row_uid AND p.dimension='{dimension}' WHERE l.admission='admise' AND (f.row_uid IS NULL OR p.row_uid IS NULL OR (r.{dimension}_automatique IS NOT NULL AND f.proof_status NOT IN ('rules','q1','ai','preexisting')))",
                "unresolved final provenance",
            )
    if not diagnostic:
        _reject(
            connection,
            "SELECT 1 FROM events WHERE kind IN ('unavailable_resource','ai_observation_missing')",
            "unresolved decision resources",
        )
        _reject(
            connection,
            "SELECT 1 FROM ligne_donnee WHERE role='ecriture' AND admission NOT IN ('admise','exclue')",
            "unresolved writing admission",
        )
        _reject(
            connection,
            "SELECT 1 FROM ligne_donnee l LEFT JOIN resultat r USING(row_uid) WHERE l.role='ecriture' AND r.row_uid IS NULL",
            "missing occurrence result",
        )
    _reject(
        connection,
        "SELECT 1 FROM resultat r JOIN ligne_donnee l USING(row_uid) WHERE (l.admission='exclue' AND (r.statut<>'exclue' OR r.macro_automatique IS NOT NULL OR r.sous_macro_automatique IS NOT NULL)) OR (l.admission='admise' AND r.statut='exclue')",
        "result admission mismatch",
    )
    _reject(
        connection,
        "SELECT 1 FROM evaluation e JOIN ligne_donnee l USING(row_uid) WHERE l.admission='exclue'",
        "excluded evaluation forbidden",
    )
    _reject(
        connection,
        "SELECT 1 FROM producers p JOIN ligne_donnee l ON p.row_uid=l.row_uid WHERE l.admission<>'admise'",
        "unadmitted attribution target",
    )


def _resource_refs(connection: Any, external_refs: tuple[str, ...]) -> None:
    connection.execute("CREATE TABLE allowed_refs AS SELECT ref FROM resources")
    for ref in external_refs:
        connection.execute("INSERT INTO allowed_refs VALUES (?)", [ref])
    fields = {
        "ligne_donnee": ("fichier_capture_ref", "valeurs_schema_version", "filtre_ref"),
        "evaluation": ("contexte_ref",),
        "evaluation_regle": ("condition_ref",),
        "evaluation_historique": ("snapshot_ref", "preuve_retenue_ref"),
        "evaluation_ia": ("appel_passerelle_ref", "lot_ref", "explication_ref"),
        "resultat": ("confiance_ref", "explication_ref"),
        "execution": ("manifeste_entree_ref", "strategies_ref"),
    }
    for table, names in fields.items():
        for name in names:
            _reject(
                connection,
                f"SELECT 1 FROM {table} t LEFT JOIN allowed_refs a ON t.{name}=a.ref WHERE t.{name} IS NOT NULL AND a.ref IS NULL",
                "unresolved resource reference",
            )
    _reject(
        connection,
        "SELECT 1 FROM evaluation_historique h, unnest(h.ecritures_references) u(ref) WHERE NOT EXISTS (SELECT 1 FROM allowed_refs a WHERE a.ref=u.ref)",
        "unresolved historical resource",
    )
    _reject(
        connection,
        "SELECT 1 FROM evaluation_regle r JOIN resources s ON r.condition_ref=s.ref WHERE r.regle_empreinte<>s.digest",
        "rule resource digest mismatch",
    )
    _reject(
        connection,
        "SELECT 1 FROM evaluation_historique h JOIN resources s ON h.snapshot_ref=s.ref WHERE h.snapshot_empreinte IS DISTINCT FROM s.digest",
        "history resource digest mismatch",
    )
    for name in ("prompt_empreinte", "contexte_empreinte"):
        _reject(
            connection,
            f"SELECT 1 FROM evaluation_ia i WHERE NOT EXISTS (SELECT 1 FROM resources s WHERE s.digest=i.{name})",
            "unresolved AI digest resource",
        )
    _reject(
        connection,
        "SELECT 1 FROM evaluation_historique WHERE (resolution='aucune' AND nombre_correspondances<>0) OR (resolution='unique' AND nombre_correspondances<>1) OR (resolution='ambigue' AND nombre_correspondances<2) OR (resolution='retenue' AND (nombre_correspondances<>1 OR preuve_retenue_ref IS NULL))",
        "history resolution/count mismatch",
    )


def _nested_resource_refs(connection: Any, paths: list[Path], limits: AuditResourceLimits) -> None:
    def validate(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                validate(item)
        elif isinstance(value, dict):
            for name, item in value.items():
                if (
                    isinstance(item, str)
                    and (name.endswith("_ref") or name == "ref")
                    and item.startswith("resources/")
                    and connection.execute("SELECT count(*) FROM resources WHERE ref=?", [item]).fetchone()[0] != 1
                ):
                    raise AuditPublicationError("unresolved nested resource reference")
                validate(item)

    for path in paths:
        if path.stat().st_size > limits.resource_bytes:
            raise AuditPublicationError("nested resource byte budget exceeded")
        content = path.read_bytes()
        if content.lstrip().startswith((b"{", b"[")):
            validate(_decode(content))


def _decision_resources(connection: Any, staging: Path, limits: AuditResourceLimits) -> None:
    def document(ref: str) -> dict:
        path = _confined(staging, ref)
        if path.stat().st_size > limits.resource_bytes:
            raise AuditPublicationError("decision resource byte budget exceeded")
        value = _decode(path.read_bytes())
        if not isinstance(value, dict):
            raise AuditPublicationError("decision resource requires object")
        return value

    query = (
        "SELECT h.*,e.dimension,e.macro_proposee,e.sous_macro_proposee FROM evaluation_historique h JOIN evaluation e USING (evaluation_id)"
    )
    for batch in _batches(connection, query, limits):
        for row in batch:
            if row["preuve_retenue_ref"] is None:
                continue
            proof = document(row["preuve_retenue_ref"])
            if (
                proof.get("schema_version") != "audit-history-selection@1"
                or proof.get("snapshot_ref") != row["snapshot_ref"]
                or proof.get("resolution") != row["resolution"]
                or proof.get("candidate_count") != row["nombre_correspondances"]
            ):
                raise AuditPublicationError("history selection evidence mismatch")
            selected = proof.get("selected")
            dimension = row["dimension"]
            if (
                not isinstance(selected, list)
                or len(selected) != 2
                or selected[0 if dimension == "macro" else 1] != row[f"{dimension}_proposee"]
            ):
                raise AuditPublicationError("history selected category mismatch")
    query = "SELECT i.*,e.dimension,e.macro_proposee,e.sous_macro_proposee FROM evaluation_ia i JOIN evaluation e USING(evaluation_id)"
    for batch in _batches(connection, query, limits):
        for row in batch:
            payload = _decode(row["proposition_assainie_json"]) if row["proposition_assainie_json"] is not None else None
            if not isinstance(payload, dict):
                raise AuditPublicationError("missing actual AI proposition")
            resource_refs = payload.get("resource_refs", {})
            if sha256(_json(resource_refs)).hexdigest() != row["ressources_empreinte"]:
                raise AuditPublicationError("AI resources digest mismatch")
            score = payload.get("score_value") if payload.get("score_status") == "known" else None
            if score != row["confiance"] or payload.get("confidence_threshold") != row["seuil"]:
                raise AuditPublicationError("AI score qualification mismatch")
            if row["appel_passerelle_ref"] is not None:
                proof = document(row["appel_passerelle_ref"])
                if proof.get("schema_version") != "audit-ai-service-event@1" or proof.get("payload") != payload:
                    raise AuditPublicationError("AI actual service event mismatch")
            category = payload.get("proposed_macro") if row["dimension"] == "macro" else payload.get("proposed_submacro")
            if row[f"{row['dimension']}_proposee"] != category:
                raise AuditPublicationError("AI proposed category mismatch")


def _resource(output: Path, value: dict, limits: AuditResourceLimits, budget: _PublicationBudget) -> str:
    content = _json(value)
    if len(content) > limits.resource_bytes:
        raise AuditPublicationError("final provenance resource budget exceeded")
    ref = f"resources/{sha256(content).hexdigest()}.bin"
    path = output / ref
    if not path.exists():
        with path.open("xb") as stream, _PublicationSink(stream, budget) as sink:
            sink.write(content)
    return ref


def _resolve_results(connection: Any, output: Path, limits: AuditResourceLimits, budget: _PublicationBudget) -> None:
    (output / "resources").mkdir(mode=0o700, exist_ok=True)
    # Each resource points to ALL producer edges by assignment_id. No min/rank
    # choice can convert a collective rule attribution into a direct evaluation.
    # Complete macro updates before reading submacro: previous_ref must see the
    # published macro proof even when a row straddles two input batches.
    for dimension in DIMENSIONS:
        query = "SELECT r.row_uid,r.result_uid,f.dimension,f.assignment_id,f.artifact_id,f.stage,f.proof_status,f.evaluation_id,r.explication_ref AS previous_ref FROM resultat r JOIN finals f USING(row_uid) WHERE f.value NOT IN ('','Missing') AND f.dimension=? ORDER BY r.row_uid"
        cursor = connection.cursor()
        try:
            for records in _batches(cursor, query, limits, [dimension]):
                updates = []
                for row in records:
                    previous = row.pop("previous_ref")
                    ref = previous
                    if row["assignment_id"] is not None:
                        ref = _resource(
                            output,
                            {
                                "schema_version": "audit-final-rule-provenance@1",
                                **row,
                                "previous_ref": previous,
                                "producer_relation": "lignage",
                                "producer_result_uid": row["assignment_id"],
                                "selection": "all_producers_no_ordinal_choice",
                            },
                            limits,
                            budget,
                        )
                        origin, evaluation_id = "PROPAGATION_RULES", None
                    elif row["proof_status"] in ("q1", "ai"):
                        origin = "Q1" if row["proof_status"] == "q1" else "AI"
                        evaluation_id = row["evaluation_id"]
                    else:
                        continue
                    updates.append(
                        {"row_uid": row["row_uid"], "evaluation_id": evaluation_id, "origin": origin, "stage": row["stage"], "ref": ref}
                    )
                _update_result_batch(connection, dimension, updates, limits)
        finally:
            cursor.close()


def _update_result_batch(connection: Any, dimension: str, updates: list[dict], limits: AuditResourceLimits) -> None:
    if not updates:
        return
    if dimension not in DIMENSIONS:
        raise AuditPublicationError("invalid final dimension")
    schema = pa.schema([(name, pa.string()) for name in ("row_uid", "evaluation_id", "origin", "stage", "ref")])
    batch = pa.RecordBatch.from_pylist(updates, schema=schema)
    if batch.num_rows > limits.batch_rows or batch.nbytes > limits.batch_bytes:
        raise AuditPublicationError("result update batch rows/bytes budget exceeded")
    batch.validate(full=True)
    connection.register("audit_result_updates", batch)
    try:
        connection.execute(
            f"UPDATE resultat SET {dimension}_evaluation_id=u.evaluation_id,{dimension}_origine=u.origin,{dimension}_etape_id=u.stage,explication_ref=u.ref FROM audit_result_updates u WHERE resultat.row_uid=u.row_uid"
        )
    finally:
        connection.unregister("audit_result_updates")


def _write_parquet(path: Path, table: pa.Table, limits: AuditResourceLimits, budget: _PublicationBudget) -> None:
    with path.open("xb") as stream, _PublicationSink(stream, budget) as sink:
        pq.write_table(table, sink, compression="zstd", row_group_size=limits.batch_rows)


def _write_table(output: Path, table: str, records: Iterable[dict], limits: AuditResourceLimits, budget: _PublicationBudget) -> None:
    directory = output / table
    directory.mkdir(mode=0o700, exist_ok=True)
    for index, batch in enumerate(record_batches(table, records, batch_rows=limits.batch_rows)):
        if batch.nbytes > limits.batch_bytes:
            raise AuditPublicationError("final Arrow batch byte budget exceeded")
        _write_parquet(directory / f"part-{index:08d}.parquet", pa.Table.from_batches([batch]), limits, budget)


def _copy_validated_file(source: Path, target: Path, budget: _PublicationBudget) -> None:
    with source.open("rb") as reader, target.open("xb") as stream, _PublicationSink(stream, budget) as sink:
        while block := reader.read(65536):
            sink.write(block)


@contextmanager
def _source_batch_keys(connection: Any, records: list[dict], limits: AuditResourceLimits):
    keys = pa.RecordBatch.from_arrays([pa.array([row["row_uid"] for row in records], type=pa.string())], names=["row_uid"])
    if keys.num_rows > limits.batch_rows or keys.nbytes > limits.batch_bytes:
        raise AuditPublicationError("source lookup batch rows/bytes budget exceeded")
    keys.validate(full=True)
    connection.register("audit_source_keys", keys)
    try:
        yield
    finally:
        connection.unregister("audit_source_keys")


def _write_sources(connection: Any, output: Path, paths: list[Path], limits: AuditResourceLimits, budget: _PublicationBudget) -> None:
    directory = output / "ligne_donnee"
    directory.mkdir(mode=0o700, exist_ok=True)
    part = 0
    for path in paths:
        with pq.ParquetFile(path) as reader:
            for batch in reader.iter_batches(batch_size=limits.batch_rows):
                if batch.nbytes > limits.batch_bytes:
                    raise AuditPublicationError("original source batch byte budget exceeded")
                records = batch.to_pylist()
                with _source_batch_keys(connection, records, limits):
                    metadata_by_uid = {
                        row["row_uid"]: row
                        for matched in _batches(
                            connection, "SELECT l.* FROM ligne_donnee l JOIN audit_source_keys k USING(row_uid)", limits
                        )
                        for row in matched
                    }
                if len(metadata_by_uid) != len(records):
                    raise AuditPublicationError("source metadata population mismatch")
                updated = []
                for row in records:
                    if "valeurs_originales_json" in row:
                        _decode(row["valeurs_originales_json"])
                    metadata = metadata_by_uid[row["row_uid"]]
                    MODELS["ligne_donnee"].model_validate(metadata)
                    updated.append({**row, **metadata})
                final = pa.Table.from_pylist(updated, schema=reader.schema_arrow)
                if final.nbytes > limits.batch_bytes:
                    raise AuditPublicationError("final source batch byte budget exceeded")
                final.validate(full=True)
                _write_parquet(directory / f"part-{part:08d}.parquet", final, limits, budget)
                part += 1
    if not part:
        _write_table(output, "ligne_donnee", (), limits, budget)


def _validate_preexisting(connection: Any, paths: list[Path], limits: AuditResourceLimits) -> None:
    for path in paths:
        with pq.ParquetFile(path) as reader:
            for batch in reader.iter_batches(batch_size=limits.batch_rows):
                if batch.nbytes > limits.batch_bytes:
                    raise AuditPublicationError("preexisting source byte budget exceeded")
                records = batch.to_pylist()
                with _source_batch_keys(connection, records, limits):
                    final_by_uid_dimension = {
                        (row["row_uid"], row["dimension"]): row["value"]
                        for matched in _batches(
                            connection,
                            "SELECT f.row_uid,f.dimension,f.value FROM finals f JOIN audit_source_keys k USING(row_uid) WHERE f.proof_status='preexisting' AND f.value NOT IN ('','Missing')",
                            limits,
                        )
                        for row in matched
                    }
                for row in records:
                    original = row.get("valeurs_originales", {})
                    for dimension, column in (("macro", "Macro_Category"), ("sous_macro", "Submacro_Category")):
                        final = final_by_uid_dimension.get((row["row_uid"], dimension))
                        if final is None:
                            continue
                        value = original.get(column)
                        if value is None or str(value).strip() != final:
                            raise AuditPublicationError("fictitious preexisting category")


def _manifest(
    output: Path,
    root: Path,
    destination: Path,
    snapshot: ExecutionRecord,
    limits: AuditResourceLimits,
    external_refs: tuple[str, ...],
    primary_source: str,
) -> dict:
    entries = []
    total = 0
    counts = dict.fromkeys(SCHEMAS, 0)
    for path in sorted(output.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(output)
        _confined(output, relative.as_posix())
        size = path.stat().st_size
        total += size
        if total > limits.staging_bytes:
            raise AuditPublicationError("final generation byte budget exceeded")
        entry: dict = {"path": (destination / relative).relative_to(root).as_posix(), "size": size, "sha256": _hash_file(path)}
        if path.suffix == ".parquet":
            table = relative.parts[0]
            with pq.ParquetFile(path) as reader:
                entry.update(
                    table=table,
                    rows=reader.metadata.num_rows,
                    schema_version=1,
                    arrow_schema_sha256=sha256(reader.schema_arrow.serialize().to_pybytes()).hexdigest(),
                )
                counts[table] += reader.metadata.num_rows
        else:
            content = path.read_bytes()
            document = _decode(content) if content.lstrip().startswith((b"{", b"[")) else None
            entry.update(
                resource_ref=relative.as_posix(), resource_version=document.get("schema_version") if isinstance(document, dict) else None
            )
            if entry["resource_version"] in ROW_STAGE_VERSIONS:
                # Row index: readers open only the resource of the requested row.
                entry["row_uid"] = document.get("row_uid")
        entries.append(entry)
    return {
        "schema_version": VERSION,
        "execution_id": snapshot.execution_id,
        "generation_id": snapshot.generation_id,
        "capture_id": snapshot.capture_id,
        "audit_statut": snapshot.audit_statut,
        "execution_snapshot": snapshot.model_dump(mode="json"),
        "input_manifest_ref": snapshot.manifeste_entree_ref,
        "external_refs": list(external_refs),
        "primary_source": primary_source,
        "resource_limits": asdict(limits),
        "counts": counts,
        "files": entries,
        "diagnostic": snapshot.audit_statut == "incomplet",
    }


def read_publication_manifest(artifacts_root: Path, reference: Mapping[str, Any]) -> dict:
    """Verify only files explicitly listed by an authorized repository reference.

    Authorization and diagnostic consultation policy belong to the caller.
    Corruption, traversal, links and incompatible versions raise safely.
    """
    _worker()
    try:
        root = Path(artifacts_root).resolve(strict=True)
        if reference["schema_version"] != VERSION:
            raise AuditPublicationError("unsupported publication reference")
        path = _confined(root, reference["manifest_path"])
        if _hash_file(path) != reference["manifest_sha256"]:
            raise AuditPublicationError("publication manifest digest mismatch")
        manifest = _decode(path.read_bytes())
        if manifest["schema_version"] != VERSION or any(
            manifest[name] != reference[name] for name in ("execution_id", "generation_id", "audit_statut", "counts")
        ):
            raise AuditPublicationError("publication reference conflict")
        seen = set()
        counts = dict.fromkeys(SCHEMAS, 0)
        for entry in manifest["files"]:
            file = _confined(root, entry["path"])
            if not file.is_relative_to(path.parent) or entry["path"] in seen:
                raise AuditPublicationError("foreign or duplicate publication file")
            seen.add(entry["path"])
            if file.stat().st_size != entry["size"] or _hash_file(file) != entry["sha256"]:
                raise AuditPublicationError("published file integrity mismatch")
            if "table" in entry:
                with pq.ParquetFile(file) as reader:
                    if (
                        entry["table"] not in SCHEMAS
                        or entry["schema_version"] != 1
                        or reader.metadata.num_rows != entry["rows"]
                        or sha256(reader.schema_arrow.serialize().to_pybytes()).hexdigest() != entry["arrow_schema_sha256"]
                    ):
                        raise AuditPublicationError("published schema/count mismatch")
                    counts[entry["table"]] += entry["rows"]
        if counts != manifest["counts"] or counts["execution"] != 1:
            raise AuditPublicationError("published population count mismatch")
        return manifest
    except AuditPublicationError:
        raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        raise AuditPublicationError("publication manifest verification failed") from None


# Name used by readers (ML sources, audit queries): the manifest above is returned only once every file is verified.
verified_publication_manifest = read_publication_manifest


def publish_audit(
    store: AuditStore,
    execution: ExecutionRecord,
    *,
    artifacts_root: Path,
    primary_source: str,
    external_refs: tuple[str, ...] = (),
    diagnostic: bool = False,
) -> dict:
    """Close, validate, derive immutable files, hash, rename, return reference.

    Never infer execution state. A complete generation requires terminal time,
    resolved admissions, children and per-occurrence final evidence. Diagnostic
    mode retains actual rows only. Retry of the same store/snapshot verifies the
    existing manifest; any changed snapshot or corrupt file conflicts. No file
    cleanup or automatic attachment of an orphan publication is performed.
    """
    _worker()
    try:
        if type(execution) is not ExecutionRecord or type(diagnostic) is not bool or not isinstance(store, AuditStore):
            raise AuditPublicationError("strict execution snapshot required")
        snapshot = ExecutionRecord.model_validate(execution.model_dump(mode="python"))
        store._require_authority()
        if snapshot.audit_statut != ("incomplet" if diagnostic else "complet") or snapshot.terminee_le is None:
            raise AuditPublicationError("terminal snapshot completeness mismatch")
        root_arg = Path(artifacts_root)
        if root_arg.is_symlink() or root_arg.is_junction():
            raise AuditPublicationError("linked artifacts root")
        root = root_arg.resolve(strict=True)
        staging = _confined(root, f".audit-staging/{snapshot.execution_id}/{snapshot.generation_id}")
        if staging != store.staging_path.resolve(strict=True) or not primary_source:
            raise AuditPublicationError("store execution/generation mismatch")
        for ref in external_refs:
            _confined(root, ref, exists=False)
        destination = _confined(root, f"audit/{snapshot.generation_id}", exists=False)
        receipt = staging / ".publication-receipt.json"
        if destination.exists():
            if not receipt.is_file():
                raise AuditPublicationError("existing generation without matching retry receipt")
            reference = _decode(receipt.read_bytes())
            manifest = read_publication_manifest(root, reference)
            if (
                manifest["execution_snapshot"] != snapshot.model_dump(mode="json")
                or manifest["external_refs"] != list(external_refs)
                or manifest["primary_source"] != primary_source
                or manifest["resource_limits"] != asdict(store.limits)
            ):
                raise AuditPublicationError("generation manifest conflict")
            return reference
        if store.failed:
            if not diagnostic:
                raise AuditPublicationError("failed store cannot publish a complete audit")
            # AuditStore writes each shard in a closed context. A failed store
            # remains failed and unwritable; only validated actual shards survive.
        else:
            store.close()
        budget = _PublicationBudget(staging, store.limits)
        output = staging / ".publication"
        if output.exists():
            # A failed private attempt may be retried, but never overwrite evidence.
            from uuid import uuid4

            output = staging / f".publication-{uuid4().hex}"
        output.mkdir(mode=0o700)
        work = _confined(root, f".audit-work/{snapshot.execution_id}/{snapshot.generation_id}", exists=False)
        with _connection(work, store.limits) as connection:
            files = _load_tables(connection, staging, store.limits)
            resources = _load_resources(connection, staging, store.limits)
            existing = connection.execute("SELECT * FROM execution").fetchall()
            if existing and (
                len(existing) != 1 or dict(zip(SCHEMAS["execution"].names, existing[0], strict=True)) != snapshot.model_dump(mode="python")
            ):
                raise AuditPublicationError("caller execution snapshot conflict")
            connection.execute("DELETE FROM execution")
            batch = next(record_batches("execution", [snapshot.model_dump(mode="python")]))
            connection.register("snapshot", batch)
            connection.execute("INSERT INTO execution SELECT * FROM snapshot")
            connection.unregister("snapshot")
            _relations(connection, snapshot.execution_id)
            _resolve_admissions(connection, primary_source)
            _assignments(connection)
            _finals(connection, diagnostic)
            _resource_refs(connection, external_refs)
            _nested_resource_refs(connection, resources, store.limits)
            _decision_resources(connection, staging, store.limits)
            _validate_preexisting(connection, files["ligne_donnee"], store.limits)
            _resolve_results(connection, output, store.limits, budget)
            for table in SCHEMAS:
                if table == "ligne_donnee":
                    _write_sources(connection, output, files[table], store.limits, budget)
                elif table in ("evaluation_regle", "evaluation_historique", "evaluation_ia", "lignage") and files[table]:
                    directory = output / table
                    directory.mkdir(mode=0o700)
                    for index, source in enumerate(files[table]):
                        _copy_validated_file(source, directory / f"part-{index:08d}.parquet", budget)
                else:
                    records = (row for records in _batches(connection, f'SELECT * FROM "{table}"', store.limits) for row in records)
                    _write_table(output, table, records, store.limits, budget)
        (output / "resources").mkdir(mode=0o700, exist_ok=True)
        for path in resources:
            target = output / path.relative_to(staging)
            _copy_validated_file(path, target, budget)
        destination.parent.mkdir(mode=0o700, exist_ok=True)
        manifest = _manifest(output, root, destination, snapshot, store.limits, external_refs, primary_source)
        content = _json(manifest)
        if len(content) > store.limits.resource_bytes:
            raise AuditPublicationError("manifest byte budget exceeded")
        with (output / "manifest.json").open("xb") as stream, _PublicationSink(stream, budget) as sink:
            sink.write(content)
        reference = {
            "schema_version": VERSION,
            "execution_id": snapshot.execution_id,
            "generation_id": snapshot.generation_id,
            "manifest_path": (destination / "manifest.json").relative_to(root).as_posix(),
            "manifest_sha256": sha256(content).hexdigest(),
            "audit_statut": snapshot.audit_statut,
            "counts": manifest["counts"],
        }
        # Receipt is private, never a reader visibility source. It enables retry
        # after a rename failure without silently adopting another generation.
        if receipt.exists():
            _confined(staging, receipt.name)
            budget.used -= receipt.stat().st_size
        with receipt.open("wb") as stream, _PublicationSink(stream, budget) as sink:
            sink.write(_json(reference))
        _rename_generation(output, destination)
        return reference
    except AuditPublicationError:
        raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ValidationError, pa.ArrowException, duckdb.Error):
        raise AuditPublicationError("audit publication operation failed") from None
