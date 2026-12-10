"""Seven synchronous consultations of a SQLite-referenced immutable publication.

Routes authorize every run (both for comparison) BEFORE calling these helpers.
Use a ``def`` route or offload the entire call, never a SQLAlchemy session. Pass
``capture`` from the verified SQLite execution capture, not a client document.
All helpers return JSON-ready dictionaries. No helper discovers publications.
Sensitive source/criteria projection is opt-in, after route authorization.
"""

import asyncio
import json
import re
import tempfile
import threading
import time
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from app.domain import audit_rule_misses
from app.domain.audit_queries import (
    AuditComparisonError,
    AuditIncompleteError,
    AuditQueryBudgetError,
    AuditQueryError,
    AuditQueryInputError,
    AuditQueryIntegrityError,
    AuditQueryTimeoutError,
    LineSearch,
)
from app.services.audit_arrow import SCHEMAS
from app.services.audit_publication import ROW_STAGE_VERSIONS, AuditPublicationError, read_publication_manifest
from app.services.audit_settings import AuditResourceLimits

DIMENSIONS = ("macro", "sous_macro")
LINE_SORTS = {"row_uid", "source", "ordinal_enregistrement", "ligne_physique", "admission", "cle_metier_hash"}
SENSITIVE_FIELDS = {
    "valeurs_originales_json",
    "cle_metier_composants_json",
    "condition_echouee",
    "valeurs_avant_json",
    "valeurs_apres_json",
    "critere",
    "cle_rapprochement",
    "proposition_assainie_json",
    "raison",
    "motif_exclusion",
}
BRANCH_FIELDS = {"path", "node_type", "boolean_result", "skipped_paths", "executed", "operator", "matched"}
CHILD_TABLES = {"regles": "evaluation_regle", "historique": "evaluation_historique", "ia": "evaluation_ia", "ml": "evaluation_ml"}
STAGE_FIELDS = (
    "invocation_id",
    "sequence",
    "stage",
    "eligible",
    "executed",
    "entry_reason",
    "outcome_reason",
    "conflicts",
    "before",
    "after",
)
# read_publication_manifest already verifies every listed file (size, digest, schema, counts) before returning it.
verified_publication_manifest = read_publication_manifest


def _worker() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AuditQueryInputError("audit queries require a synchronous worker")


def _json_ready(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_ready(item) for item in value]
    return value


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _dimension(value: str | None) -> None:
    if value is not None and value not in DIMENSIONS:
        raise AuditQueryInputError("invalid dimension")


class _Reader:
    """One operation owns one connection; only interrupt crosses threads."""

    def __init__(self, root: Path, manifest: dict, limits: AuditResourceLimits, sensitive: bool):
        self.root = root
        self.manifest = manifest
        self.limits = limits
        self.sensitive = sensitive
        self.connection: Any = None
        self.expired = threading.Event()
        self.deadline = time.monotonic() + limits.query_timeout_seconds
        self.resources = {entry["resource_ref"]: entry for entry in manifest["files"] if "resource_ref" in entry}
        self.resource_bytes = [0]
        self.other_manifest: dict | None = None
        self.row_docs: dict[str, list[tuple[str, dict]]] = {}
        self.miss_views: dict[str, str] = {}
        self.miss_children: dict[str, dict] = {}
        self.dictionaries: dict[str, dict] = {}

    def check(self) -> None:
        if self.expired.is_set() or time.monotonic() >= self.deadline:
            raise AuditQueryTimeoutError("audit query deadline exceeded")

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
            record = _json_ready(dict(zip(names, row, strict=True)))
            size += len(json.dumps(record, ensure_ascii=False, allow_nan=False).encode())
            if size > self.limits.response_bytes:
                raise AuditQueryBudgetError("audit response byte budget exceeded")
            records.append(record)
        return records

    def project(self, record: dict) -> dict:
        if self.sensitive:
            return record
        result = {key: value for key, value in record.items() if key not in SENSITIVE_FIELDS}
        if "tests_executes_json" in result:
            result["tests_executes_json"] = json.dumps(_branches(json.loads(result["tests_executes_json"])))
        return result

    def page(self, sql: str, parameters: list, order: str, limit: int | None, offset: int) -> dict:
        size = self.limits.page_rows if limit is None else limit
        if type(size) is not int or not 1 <= size <= self.limits.page_rows or type(offset) is not int or offset < 0:
            raise AuditQueryInputError("invalid audit pagination")
        total = self.execute(f"SELECT count(*) FROM ({sql}) q", parameters).fetchone()[0]
        items = self.rows(f"SELECT * FROM ({sql}) q ORDER BY {order} LIMIT ? OFFSET ?", [*parameters, size, offset])
        return {"total": total, "limit": size, "offset": offset, "items": [self.project(item) for item in items]}

    def resource(self, ref: str) -> dict:
        self.check()
        entry = self.resources.get(ref)
        if entry is None:
            raise AuditQueryIntegrityError("unresolved published evidence")
        if entry["size"] > self.limits.resource_bytes:
            raise AuditQueryBudgetError("audit evidence byte budget exceeded")
        self.resource_bytes[0] += entry["size"]
        if self.resource_bytes[0] > self.limits.response_bytes:
            raise AuditQueryBudgetError("audit evidence operation budget exceeded")
        value = json.loads((self.root / entry["path"]).read_bytes())
        self.check()
        if not isinstance(value, dict):
            raise AuditQueryIntegrityError("invalid published evidence")
        return value

    def final_proofs(self, result: dict | None) -> dict:
        if result is None:
            return {}
        proofs = {
            dimension: {
                "execution_id": result["execution_id"],
                "row_uid": result["row_uid"],
                "evaluation_id": result.get(f"{dimension}_evaluation_id"),
                "origine": result.get(f"{dimension}_origine"),
                "etape_id": result.get(f"{dimension}_etape_id"),
            }
            for dimension in DIMENSIONS
        }
        ref = result.get("explication_ref")
        seen = set()
        while ref and self.resources.get(ref, {}).get("resource_version") == "audit-final-rule-provenance@1":
            if ref in seen:
                raise AuditQueryIntegrityError("cyclic final evidence")
            seen.add(ref)
            value = self.resource(ref)
            dimension = value.get("dimension")
            if dimension not in DIMENSIONS or value.get("row_uid") != result["row_uid"]:
                raise AuditQueryIntegrityError("foreign final evidence")
            proofs[dimension].update(
                provenance_ref=ref,
                assignment_id=value["assignment_id"],
                artifact_id=value["artifact_id"],
                producer_relation="lignage",
                selection="all_producers_no_ordinal_choice",
            )
            ref = value.get("previous_ref")
        return proofs

    def result(self, row_uid: str) -> dict | None:
        records = self.rows("SELECT * FROM resultat WHERE row_uid=? LIMIT 1", [row_uid])
        return records[0] if records else None

    def row_stage_documents(self, ref: str) -> list[tuple[str, dict]]:
        """Stage boundaries of one row stage resource, each stamped with its execution, invocation and row."""
        if self.resources.get(ref, {}).get("resource_version") not in ROW_STAGE_VERSIONS:
            raise AuditQueryIntegrityError("not a row stage resource")
        return _stamped(ref, self.resource(ref))

    def row_documents(self, row_uid: str) -> list[tuple[str, dict]]:
        """Row stage resources of ``row_uid``. Manifests without a row index are matched by reading each resource."""
        if row_uid not in self.row_docs:
            found = []
            for ref, entry in self.resources.items():
                if entry.get("resource_version") not in ROW_STAGE_VERSIONS or entry.get("row_uid") not in (None, row_uid):
                    continue
                document = self.resource(ref)
                if document.get("row_uid") != row_uid:
                    continue
                if document.get("execution_id") != self.manifest["execution_id"]:
                    raise AuditQueryIntegrityError("foreign row stage evidence")
                found.append((ref, document))
            self.row_docs[row_uid] = found
        return self.row_docs[row_uid]

    def row_evaluations(self, row_uid: str) -> tuple[str, list]:
        """SQL and parameters selecting every evaluation of ``row_uid``, compacted rule misses rebuilt."""
        if row_uid not in self.miss_views:
            rebuilt = [pair for _, document in self.row_documents(row_uid) if "rule_misses" in document for pair in self._misses(document)]
            view = f"rule_misses_{len(self.miss_views)}" if rebuilt else ""
            if rebuilt:
                self.connection.register(
                    view, pa.Table.from_pylist([evaluation for evaluation, _ in rebuilt], schema=SCHEMAS["evaluation"])
                )
                self.miss_children.update((evaluation["evaluation_id"], child) for evaluation, child in rebuilt)
            self.miss_views[row_uid] = view
        sql = "SELECT * FROM evaluation WHERE row_uid=?"
        view = self.miss_views[row_uid]
        return (f"{sql} UNION ALL SELECT * FROM {_identifier(view)}" if view else sql), [row_uid]

    def _misses(self, document: dict) -> list[tuple[dict, dict]]:
        try:
            ref = document["rule_misses"]["dictionary_ref"]
            if ref not in self.dictionaries:
                dictionary = self.resource(ref)
                audit_rule_misses.validate_dictionary(dictionary)
                self.dictionaries[ref] = dictionary
            return audit_rule_misses.materialize(document, self.dictionaries[ref])
        except (audit_rule_misses.RuleMissError, KeyError, TypeError):
            raise AuditQueryIntegrityError("invalid rule miss evidence") from None

    def evaluation_children(self, table: str, evaluation_id: str, limit: int) -> list[dict]:
        """Typed proof rows of one evaluation; a rebuilt rule miss yields its rebuilt rule proof."""
        if table not in CHILD_TABLES.values():
            raise AuditQueryInputError("invalid evaluation table")
        children = self.rows(f"SELECT * FROM {table} WHERE evaluation_id=? LIMIT ?", [evaluation_id, limit])
        if not children and table == "evaluation_regle" and evaluation_id in self.miss_children:
            children = [self.miss_children[evaluation_id]]
        return children


def _stamped(ref: str, document: dict) -> list[tuple[str, dict]]:
    stages = document.get("stages")
    if not isinstance(stages, list) or not all(isinstance(stage, dict) for stage in stages):
        raise AuditQueryIntegrityError("invalid stage boundary evidence")
    identity = {key: document.get(key) for key in ("execution_id", "invocation_id", "row_uid")}
    return [(ref, {**stage, **identity}) for stage in stages]


def _attach_proofs(reader: _Reader, evaluations: list[dict]) -> None:
    for evaluation in evaluations:
        children = reader.evaluation_children(CHILD_TABLES[evaluation["etape_type"]], evaluation["evaluation_id"], 1)
        evaluation["preuve"] = reader.project(children[0]) if children else None
        evaluation["attribution_effective"] = bool(evaluation["champs_attribues"])


def _links(reader: _Reader, row_uid: str, limit: int | None, offset: int) -> dict:
    return reader.page(
        "SELECT *,CASE WHEN row_uid_source=? THEN 'producteur' ELSE 'beneficiaire' END role_ligne FROM lignage WHERE row_uid_source=? OR row_uid_cible=?",
        [row_uid, row_uid, row_uid],
        "etape_id,dimension,lien_id",
        limit,
        offset,
    )


def _branches(value: Any) -> Any:
    # Structural trace remains useful without exposing operands, literals or AST.
    if isinstance(value, list):
        return [_branches(item) for item in value]
    if isinstance(value, dict):
        return {
            key: item if key in BRANCH_FIELDS else _branches(item)
            for key, item in value.items()
            if key in BRANCH_FIELDS or key in {"branches", "tests", "events", "trace"}
        }
    return value if isinstance(value, bool) or value is None else None


def _load_views(reader: _Reader, prefix: str = "", manifest: dict | None = None) -> None:
    for table, schema in SCHEMAS.items():
        paths = [reader.root / entry["path"] for entry in (manifest or reader.manifest)["files"] if entry.get("table") == table]
        selects = []
        for index, path in enumerate(paths):
            with pq.ParquetFile(path) as parquet:
                names = parquet.schema_arrow.names
            if not set(schema.names).issubset(names):
                raise AuditQueryIntegrityError("missing audit columns")
            view = f"{prefix}{table}_part_{index}"
            # Values (including paths) are bound through the relation API, not SQL.
            reader.connection.from_parquet(str(path)).create_view(view)
            columns = [_identifier(name) for name in schema.names]
            if table == "ligne_donnee":
                columns.append(
                    "valeurs_originales_json" if "valeurs_originales_json" in names else "NULL::VARCHAR AS valeurs_originales_json"
                )
            selects.append(f"SELECT {','.join(columns)} FROM {_identifier(view)}")
        if not selects:
            empty = pa.Table.from_batches([], schema=schema)
            reader.connection.register(f"{prefix}{table}_empty", empty)
            selects.append(f"SELECT * FROM {_identifier(prefix + table + '_empty')}")
            if table == "ligne_donnee":
                selects[0] = f"SELECT *,NULL::VARCHAR AS valeurs_originales_json FROM {_identifier(prefix + table + '_empty')}"
        reader.execute(f"CREATE VIEW {_identifier(prefix + table)} AS " + " UNION ALL ".join(selects))


@contextmanager
def _operation(
    root: Path,
    reference: Mapping | None,
    limits: AuditResourceLimits | None,
    sensitive: bool,
    comparison: tuple | None = None,
    *,
    deadline: float | None = None,
):
    _worker()
    if deadline is not None and time.monotonic() >= deadline:
        raise AuditQueryTimeoutError("audit query deadline exceeded")
    if type(sensitive) is not bool:
        raise AuditQueryInputError("sensitive projection requires a boolean")
    if reference is None:
        yield None
        return
    reader = None
    timer = None
    try:
        manifest = read_publication_manifest(root, reference)
        if manifest["audit_statut"] != "complet" or manifest["diagnostic"]:
            raise AuditIncompleteError("standard consultation requires a complete audit")
        budget = AuditResourceLimits(**manifest["resource_limits"]) if limits is None else limits
        reader = _Reader(Path(root).resolve(strict=True), manifest, budget, sensitive)
        if deadline is not None:
            reader.deadline = min(reader.deadline, deadline)
            reader.check()
        other_manifest = read_publication_manifest(*comparison) if comparison is not None else None
        other_root = Path(comparison[0]).resolve(strict=True) if comparison is not None else None
        reader.other_manifest = other_manifest
        if other_manifest is not None and (other_manifest["audit_statut"] != "complet" or other_manifest["diagnostic"]):
            raise AuditIncompleteError("standard comparison requires complete audits")
        with tempfile.TemporaryDirectory(prefix="hermes-audit-query-") as work:
            reader.connection = duckdb.connect(
                ":memory:",
                config={
                    "threads": budget.duckdb_threads,
                    "memory_limit": f"{budget.duckdb_memory_bytes}B",
                    "max_temp_directory_size": f"{budget.duckdb_temp_bytes}B",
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

            timer = threading.Timer(max(0, reader.deadline - time.monotonic()), interrupt)
            timer.daemon = True
            try:
                timer.start()
                reader.execute("SET disabled_filesystems='HTTPFileSystem,S3FileSystem'")
                reader.execute(
                    "SET allowed_paths=?",
                    [
                        [str(reader.root / entry["path"]) for entry in manifest["files"] if "table" in entry]
                        + (
                            [str(other_root / entry["path"]) for entry in other_manifest["files"] if "table" in entry]
                            if other_manifest is not None and other_root is not None
                            else []
                        )
                    ],
                )
                _load_views(reader)
                if other_manifest is not None and other_root is not None:
                    reader.root = other_root
                    try:
                        _load_views(reader, "after_", other_manifest)
                    finally:
                        reader.root = Path(root).resolve(strict=True)
                # Parquet bindings already exist. No subsequent external access
                # or extension installation/loading is allowed through this engine.
                reader.execute("SET enable_external_access=false")
                yield reader
                reader.check()
            finally:
                timer.cancel()
                timer.join()
                reader.connection.close()
    except AuditQueryError:
        raise
    except AuditPublicationError:
        raise AuditQueryIntegrityError("audit publication verification failed") from None
    except duckdb.InterruptException:
        raise AuditQueryTimeoutError("audit query interrupted at deadline") from None
    except duckdb.OutOfMemoryException:
        raise AuditQueryBudgetError("audit DuckDB memory budget exceeded") from None
    except (duckdb.Error, OSError, ValueError, KeyError, TypeError):
        if reader is not None and reader.expired.is_set():
            raise AuditQueryTimeoutError("audit query deadline exceeded") from None
        raise AuditQueryIntegrityError("audit query evidence unavailable or invalid") from None


def _response(reader: _Reader | None, **content: Any) -> dict:
    if reader is None:
        return {"trace_available": False}
    response = {"trace_available": True, "execution_id": reader.manifest["execution_id"], **content}
    response = _json_ready(response)
    if len(json.dumps(response, ensure_ascii=False, allow_nan=False).encode()) > reader.limits.response_bytes:
        raise AuditQueryBudgetError("audit response byte budget exceeded")
    return response


def bilan_execution(
    root: Path, reference: Mapping | None, *, limits: AuditResourceLimits | None = None, include_sensitive: bool = False
) -> dict:
    """Count distinct writing occurrences by result status and final dimension/origin."""
    with _operation(root, reference, limits, include_sensitive) as reader:
        if reader is None:
            return _response(None)
        statuses = reader.rows(
            "SELECT r.statut,count(DISTINCT r.row_uid) nombre FROM resultat r JOIN ligne_donnee l USING(row_uid) WHERE l.role='ecriture' GROUP BY r.statut ORDER BY r.statut"
        )
        dimensions = []
        for dimension in DIMENSIONS:
            dimensions.extend(
                reader.rows(
                    f"SELECT ? dimension,{dimension}_origine origine,count(DISTINCT r.row_uid) nombre FROM resultat r JOIN ligne_donnee l USING(row_uid) WHERE l.role='ecriture' GROUP BY {dimension}_origine ORDER BY {dimension}_origine NULLS LAST",
                    [dimension],
                )
            )
        total = reader.execute("SELECT count(DISTINCT row_uid) FROM ligne_donnee WHERE role='ecriture'").fetchone()[0]
        return _response(reader, total=total, statuts=statuses, dimensions=dimensions)


def _declarations(capture: Mapping | None, reader: _Reader) -> dict:
    if not isinstance(capture, Mapping) or capture.get("run_id") != reader.manifest["execution_id"]:
        raise AuditQueryInputError("verified execution capture required")
    if capture.get("control_id") != reader.manifest["execution_snapshot"]["controle_id"]:
        raise AuditQueryInputError("capture control mismatch")
    sources = capture.get("audit", {}).get("settings", {}).get("sources")
    if not isinstance(sources, dict):
        raise AuditQueryInputError("captured source declarations required")
    return sources


def _search(search: LineSearch, capture: Mapping | None, reader: _Reader) -> tuple[str, list]:
    if not isinstance(search, LineSearch):
        raise AuditQueryInputError("typed line search required")
    key_mode = search.business_key_hash is not None
    column_mode = search.column is not None or search.value is not None
    provenance_mode = any(value is not None for value in (search.sheet, search.ordinal, search.physical_line)) or (
        search.source is not None and not column_mode
    )
    if sum((key_mode, column_mode, provenance_mode)) != 1 or (key_mode and search.source is not None):
        raise AuditQueryInputError("exactly one line search mode required")
    if key_mode:
        if not isinstance(search.business_key_hash, str) or not re.fullmatch("[0-9a-f]{64}", search.business_key_hash):
            raise AuditQueryInputError("invalid business key digest")
        return "cle_metier_hash=?", [search.business_key_hash]
    if column_mode:
        declarations = _declarations(capture, reader)
        declaration = declarations.get(search.source, {})
        if search.column not in declaration.get("searchable_columns", []) or not isinstance(search.value, str) or not search.value.strip():
            raise AuditQueryInputError("undeclared column or empty search")
        return (
            "source=? AND EXISTS (SELECT 1 FROM json_each(valeurs_originales_json) j WHERE json_extract_string(j.value,'$.name')=? AND contains(lower(trim(json_extract_string(j.value,'$.value'))),lower(trim(?))))",
            [search.source, search.column, search.value],
        )
    if not isinstance(search.source, str) or not search.source:
        raise AuditQueryInputError("provenance requires source")
    clauses = ["source=?"]
    parameters: list[Any] = [search.source]
    for column, value in (
        ("feuille_reelle", search.sheet),
        ("ordinal_enregistrement", search.ordinal),
        ("ligne_physique", search.physical_line),
    ):
        if value is not None:
            if column != "feuille_reelle" and (type(value) is not int or value < 1):
                raise AuditQueryInputError("invalid provenance coordinate")
            clauses.append(f"{column}=?")
            parameters.append(value)
    return " AND ".join(clauses), parameters


def trouver_ligne(
    root: Path,
    reference: Mapping | None,
    search: LineSearch,
    *,
    capture: Mapping | None = None,
    limit: int | None = None,
    offset: int = 0,
    sort_by: str = "row_uid",
    descending: bool = False,
    limits: AuditResourceLimits | None = None,
    include_sensitive: bool = False,
) -> dict:
    """Return all matching candidates, never select an ambiguous key automatically."""
    with _operation(root, reference, limits, include_sensitive) as reader:
        if reader is None:
            return _response(None)
        allowed = LINE_SORTS.copy()
        if capture is not None:
            declaration = _declarations(capture, reader).get(search.source, {})
            allowed.update(declaration.get("sortable_columns", []))
        if sort_by not in allowed or type(descending) is not bool:
            raise AuditQueryInputError("undeclared sort column")
        where, parameters = _search(search, capture, reader)
        sql = f"SELECT * FROM ligne_donnee WHERE {where}"
        order = f"{_identifier(sort_by)} {'DESC' if descending else 'ASC'} NULLS LAST,row_uid ASC"
        if sort_by not in LINE_SORTS:
            sql = f"SELECT *, (SELECT json_extract_string(j.value,'$.value') FROM json_each(valeurs_originales_json) j WHERE json_extract_string(j.value,'$.name')=? LIMIT 1) AS {_identifier(sort_by)} FROM ligne_donnee WHERE {where}"
            parameters = [sort_by, *parameters]
            if not include_sensitive:
                raise AuditQueryInputError("source sort requires sensitive projection authorization")
        return _response(reader, **reader.page(sql, parameters, order, limit, offset))


def parcours_ligne(
    root: Path,
    reference: Mapping | None,
    row_uid: str,
    *,
    limit: int | None = None,
    offset: int = 0,
    links_offset: int = 0,
    limits: AuditResourceLimits | None = None,
    include_sensitive: bool = False,
) -> dict:
    """Page ordered direct evaluations and incoming/outgoing producer edges separately."""
    with _operation(root, reference, limits, include_sensitive) as reader:
        if reader is None:
            return _response(None)
        lines = reader.rows("SELECT * FROM ligne_donnee WHERE row_uid=? LIMIT 1", [row_uid])
        result = reader.result(row_uid)
        evaluations = reader.page(*reader.row_evaluations(row_uid), "etape_rang,rang,evaluation_id", limit, offset)
        _attach_proofs(reader, evaluations["items"])
        return _response(
            reader,
            ligne=reader.project(lines[0]) if lines else None,
            resultat=result,
            preuves_finales=reader.final_proofs(result),
            evaluations=evaluations,
            liens=_links(reader, row_uid, limit, links_offset),
        )


def dossier_categorisation(
    root: Path,
    reference: Mapping | None,
    row_uid: str,
    *,
    invocation_id: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    links_offset: int = 0,
    deadline: float | None = None,
    limits: AuditResourceLimits | None = None,
    include_sensitive: bool = False,
) -> dict:
    """Categorization evidence of one linked occurrence: stage boundaries, evaluations, links, result, final proofs.

    ``invocation_id`` comes from the control trace and keeps only the boundaries of that invocation.
    """
    with _operation(root, reference, limits, include_sensitive, deadline=deadline) as reader:
        if reader is None:
            return {"availability": "unavailable", "reason": "audit_not_published"}
        if not reader.rows("SELECT row_uid FROM ligne_donnee WHERE row_uid=? LIMIT 1", [row_uid]):
            return {"availability": "unavailable", "reason": "occurrence_not_published"}
        stages = [
            {key: boundary.get(key) for key in STAGE_FIELDS}
            for ref, document in reader.row_documents(row_uid)
            for _, boundary in _stamped(ref, document)
            if invocation_id is None or boundary["invocation_id"] == invocation_id
        ]
        stages.sort(key=lambda stage: (stage["invocation_id"], stage["sequence"]))
        evaluations = reader.page(*reader.row_evaluations(row_uid), "etape_rang,rang,evaluation_id", limit, offset)
        _attach_proofs(reader, evaluations["items"])
        result = reader.result(row_uid)
        return _response(
            reader,
            availability="available",
            reason=None,
            stages=stages,
            evaluations=evaluations,
            links=_links(reader, row_uid, limit, links_offset),
            result=result,
            final_proofs=reader.final_proofs(result),
        )


def lignes_par_regle(
    root: Path,
    reference: Mapping | None,
    regle_id: str,
    *,
    dimension: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    limits: AuditResourceLimits | None = None,
    include_sensitive: bool = False,
) -> dict:
    """Effective rule producers/beneficiaries only; proposals are not victories."""
    _dimension(dimension)
    with _operation(root, reference, limits, include_sensitive) as reader:
        if reader is None:
            return _response(None)
        sql = """SELECT DISTINCT e.execution_id,e.evaluation_id,c.regle_id,e.dimension,e.etape_id,
            e.row_uid row_uid_producteur,coalesce(l.row_uid_cible,e.row_uid) row_uid,
            CASE WHEN coalesce(l.row_uid_cible,e.row_uid)=e.row_uid THEN 'producteur' ELSE 'beneficiaire' END role_ligne,
            l.result_uid assignment_id,l.artifact_id
            FROM evaluation e JOIN evaluation_regle c USING(evaluation_id)
            LEFT JOIN lignage l ON l.evaluation_id=e.evaluation_id AND l.dimension=e.dimension AND l.nature IN ('contribution','propagation_key')
            WHERE c.regle_id=? AND list_contains(e.champs_attribues,e.dimension)"""
        parameters = [regle_id]
        if dimension is not None:
            sql += " AND e.dimension=?"
            parameters.append(dimension)
        page = reader.page(sql, parameters, "dimension,row_uid,evaluation_id,assignment_id NULLS LAST", limit, offset)
        for item in page["items"]:
            result = reader.result(item["row_uid"])
            proof = reader.final_proofs(result).get(item["dimension"], {})
            item["preuve_finale"] = proof
            item["retenue_finale"] = (
                proof.get("assignment_id") == item["assignment_id"]
                if item["assignment_id"]
                else proof.get("evaluation_id") == item["evaluation_id"]
            )
        return _response(reader, **page)


def decisions_ia(
    root: Path,
    reference: Mapping | None,
    *,
    dimension: str | None = None,
    decision: str | None = None,
    issue_technique: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    limits: AuditResourceLimits | None = None,
    include_sensitive: bool = False,
) -> dict:
    """Keep score qualification, technical outcome, acceptance and final proof distinct."""
    _dimension(dimension)
    if decision not in (None, "acceptee", "rejetee", "erreur") or issue_technique not in (None, "succes", "erreur", "invalide"):
        raise AuditQueryInputError("invalid AI filter")
    with _operation(root, reference, limits, include_sensitive) as reader:
        if reader is None:
            return _response(None)
        sql = "SELECT e.row_uid,e.dimension,e.etape_rang,e.rang,i.*,coalesce(json_extract_string(i.proposition_assainie_json,'$.score_status'),CASE WHEN i.confiance IS NULL THEN 'unknown' ELSE 'known' END) score_status FROM evaluation e JOIN evaluation_ia i USING(evaluation_id) WHERE true"
        parameters = []
        for column, value in (("e.dimension", dimension), ("i.decision", decision), ("i.issue_technique", issue_technique)):
            if value is not None:
                sql += f" AND {column}=?"
                parameters.append(value)
        page = reader.page(sql, parameters, "etape_rang,rang,evaluation_id", limit, offset)
        for item in page["items"]:
            result = reader.result(item["row_uid"])
            proof = reader.final_proofs(result).get(item["dimension"], {})
            item["preuve_finale"] = proof
            item["retenue_finale"] = proof.get("evaluation_id") == item["evaluation_id"]
        return _response(reader, **page)


def comparer_executions(
    root: Path,
    reference: Mapping | None,
    other_root: Path,
    other_reference: Mapping | None,
    *,
    capture: Mapping | None = None,
    other_capture: Mapping | None = None,
    limit: int | None = None,
    offset: int = 0,
    limits: AuditResourceLimits | None = None,
    include_sensitive: bool = False,
) -> dict:
    """Unique business keys only, no ordinal matching and no inferred causality.

    Ambiguous keys produce separate occurrences for each run, not a Cartesian
    product. A duplicate on either side makes *both* sides ambiguous.
    """
    if reference is None or other_reference is None:
        _worker()
        return _response(None)
    with _operation(root, reference, limits, include_sensitive, (other_root, other_reference)) as reader:
        if reader is None:
            return _response(None)
        other = reader.other_manifest
        if other is None:
            raise AuditQueryIntegrityError("comparison manifest unavailable")
        if other["audit_statut"] != "complet" or other["diagnostic"]:
            raise AuditIncompleteError("standard comparison requires complete audits")
        other_reader = _Reader(Path(other_root).resolve(strict=True), other, reader.limits, include_sensitive)
        other_reader.resource_bytes = reader.resource_bytes
        other_reader.expired = reader.expired
        source = reader.manifest["primary_source"]
        other_source = other["primary_source"]
        before_decl = _declarations(capture, reader).get(source, {})
        after_decl = _declarations(other_capture, other_reader).get(other_source, {})
        if (
            reader.manifest["execution_snapshot"]["controle_id"] != other["execution_snapshot"]["controle_id"]
            or not before_decl.get("business_key")
            or any(before_decl.get(key) != after_decl.get(key) for key in ("business_key", "period", "role"))
        ):
            raise AuditComparisonError("same control and compatible key declarations required")
        sql = """WITH b AS (SELECT *,count(*) OVER(PARTITION BY cle_metier_hash) n FROM ligne_donnee WHERE role='ecriture' AND source=?),
            a AS (SELECT *,count(*) OVER(PARTITION BY cle_metier_hash) n FROM after_ligne_donnee WHERE role='ecriture' AND source=?),
            bad AS (SELECT cle_metier_hash FROM b WHERE n>1 OR cle_metier_ambigue UNION SELECT cle_metier_hash FROM a WHERE n>1 OR cle_metier_ambigue),
            pairs AS (
            SELECT b.row_uid before_uid,a.row_uid after_uid,coalesce(b.cle_metier_hash,a.cle_metier_hash) cle_metier_hash,
            CASE WHEN b.row_uid IS NULL THEN 'ajoutee' WHEN a.row_uid IS NULL THEN 'supprimee' ELSE 'rapprochee' END classe
            FROM (SELECT * FROM b WHERE cle_metier_disponible AND cle_metier_hash NOT IN (SELECT cle_metier_hash FROM bad WHERE cle_metier_hash IS NOT NULL)) b
            FULL JOIN (SELECT * FROM a WHERE cle_metier_disponible AND cle_metier_hash NOT IN (SELECT cle_metier_hash FROM bad WHERE cle_metier_hash IS NOT NULL)) a USING(cle_metier_hash)
            UNION ALL SELECT row_uid,NULL,cle_metier_hash,CASE WHEN NOT cle_metier_disponible THEN 'non_rapprochable' ELSE 'ambigue' END FROM b WHERE NOT cle_metier_disponible OR cle_metier_hash IN (SELECT cle_metier_hash FROM bad)
            UNION ALL SELECT NULL,row_uid,cle_metier_hash,CASE WHEN NOT cle_metier_disponible THEN 'non_rapprochable' ELSE 'ambigue' END FROM a WHERE NOT cle_metier_disponible OR cle_metier_hash IN (SELECT cle_metier_hash FROM bad)
            ) SELECT * FROM pairs"""
        page = reader.page(
            sql, [source, other_source], "classe,cle_metier_hash NULLS LAST,before_uid NULLS LAST,after_uid NULLS LAST", limit, offset
        )
        for item in page["items"]:
            for side, prefix, owner in (("avant", "", reader), ("apres", "after_", other_reader)):
                uid = item["before_uid"] if side == "avant" else item["after_uid"]
                records = reader.rows(f"SELECT * FROM {prefix}resultat WHERE row_uid=? LIMIT 1", [uid]) if uid else []
                lines = reader.rows(f"SELECT admission FROM {prefix}ligne_donnee WHERE row_uid=? LIMIT 1", [uid]) if uid else []
                result = records[0] if records else None
                owner.deadline = reader.deadline
                item[side] = {
                    "execution_id": owner.manifest["execution_id"],
                    "row_uid": uid,
                    "admission": lines[0]["admission"] if lines else None,
                    "resultat": result,
                    "preuves_finales": owner.final_proofs(result),
                }
            item["changements"] = (
                {
                    dimension: (item["avant"]["resultat"] or {}).get(f"{dimension}_automatique")
                    != (item["apres"]["resultat"] or {}).get(f"{dimension}_automatique")
                    for dimension in DIMENSIONS
                }
                if item["classe"] == "rapprochee"
                else None
            )
        return _response(reader, other_execution_id=other["execution_id"], **page)
