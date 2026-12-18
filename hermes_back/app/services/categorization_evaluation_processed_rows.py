"""Processed rows of a categorization run, joined to their business evaluation state.

Synchronous worker-only helper. The processed Parquet is read by a bounded DuckDB engine (never loaded
whole), linked to the audit occurrences only through the verified control trace, and filtered with the
same population selection as the evaluation list.
"""
import json
import math
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeAlias
import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from app import config_control as cc
from app.core.utils_io import confine
from app.domain.audit_queries import AuditQueryBudgetError, AuditQueryInputError, AuditQueryIntegrityError, AuditQueryTimeoutError
from app.main_pipeline_control.step4_action.postprocess import rows_catalog
from app.services import categorization_evaluations as evaluations
from app.services import control_trace, rows_explorer
MAX_LIMIT = 500
DEADLINE_SECONDS = 30.0
POSITION = "__hermes_pos"
LINK_SCHEMA = pa.schema([("identity_key", pa.string()), ("row_uid", pa.string())])
POPULATION_SCHEMA = pa.schema(
    [("row_uid", pa.string()), ("version", pa.int64()), ("status", pa.string()), ("categories_modified", pa.bool_())]
)
def _verified_links(root: Path, found: Mapping, run_id: str, processed: Path) -> pa.Table:
    """``identity_key -> row_uid`` of the verified trace; raises when the trace cannot be trusted."""
    reference = (found.get("transform_metrics") or {}).get("control_trace")
    if not isinstance(reference, Mapping) or reference.get("status") != "complete":
        raise AuditQueryIntegrityError("control trace unavailable")
    try:
        if reference.get("schema_version") != control_trace.SCHEMA_VERSION or reference.get("path") != "control-trace/manifest.json":
            raise ValueError("trace reference contract")
        deadline = time.monotonic() + DEADLINE_SECONDS
        manifest_path = confine(root, reference["path"])
        if not control_trace.file_matches_digest(manifest_path, reference.get("sha256"), maximum=1024 * 1024, deadline=deadline):
            raise ValueError("trace manifest fingerprint mismatch")
        manifest = control_trace._read_json(manifest_path, 1024 * 1024)
        if (
            manifest.get("schema_version") != control_trace.SCHEMA_VERSION
            or manifest.get("execution_id") != run_id
            or manifest.get("status") != "complete"
        ):
            raise ValueError("trace execution contract mismatch")
        rows_path = confine(manifest_path.parent, "rows.parquet")
        if not control_trace.file_matches_digest(
            rows_path, manifest["files"].get("rows.parquet"), maximum=control_trace.MAX_TRACE_BYTES, deadline=deadline
        ):
            raise ValueError("trace artifact fingerprint mismatch")
        if not control_trace.file_matches_digest(processed, manifest["processed_sha256"], deadline=deadline):
            raise ValueError("processed fingerprint mismatch")
        if manifest.get("categorization_link") != "verified":
            return LINK_SCHEMA.empty_table()
        table = pq.read_table(rows_path, columns=["identity_key", "categorization_row_uid"])
        if table.num_rows != manifest["row_count"] or pq.ParquetFile(processed).metadata.num_rows != manifest["row_count"]:
            raise ValueError("trace row count mismatch")
        table = table.rename_columns(["identity_key", "row_uid"])
        return table.filter(pc.is_valid(table["row_uid"])).cast(LINK_SCHEMA)
    except (ValueError, OSError, KeyError, TypeError, pa.ArrowException):
        raise AuditQueryIntegrityError("control trace integrity unavailable") from None
def _population(
    db_path: Path, root: Path, reference: Mapping | None, run_id: str, filters: dict[str, Any], found: Mapping | None = None
) -> pa.Table:
    """Evaluation state of the (filtered) admitted writings, selected exactly like the evaluation list."""
    with evaluations._operation(root, reference, run_id, found) as reader:
        assert reference is not None
        sql, parameters = evaluations.filtered_population(reader, db_path, reference, run_id, **filters)
        cursor = reader.execute(
            f"SELECT row_uid,version,status,categories_modified FROM ({sql}) q",
            parameters,
        )
        records = [dict(zip(POPULATION_SCHEMA.names, row, strict=True)) for row in cursor.fetchall()]
        reader.check()
    return pa.Table.from_pylist(records, schema=POPULATION_SCHEMA)
def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) else value
    return str(value)
MAX_COLUMN_FILTERS = 30
MAX_COLUMN_FILTER_LENGTH = 200
#: Filters of the data table: the former ``{column: text}`` or the rows explorer list (``[{column, op, ...}]``).
ColumnFilters: TypeAlias = Mapping[str, str] | list[dict[str, Any]]
def normalize_column_filters(raw: Any) -> dict[str, str] | list[dict[str, Any]]:
    """Column filters of the data table, combined with AND.

    Either ``{column: text}`` (case-insensitive "contains", blank values dropped) or the rows explorer list of filters
    (``in``/``not_in``/``contains``/``between``/``empty``/``not_empty``), kept as given here and checked column by column
    against the processed Parquet when the query runs, with the explorer's rules. Raises AuditQueryInputError for any
    other shape.
    """
    if raw is None:
        return {}
    if isinstance(raw, list):
        if len(raw) > rows_explorer.MAX_FILTERS or not all(isinstance(item, Mapping) for item in raw):
            raise AuditQueryInputError("invalid column filters")
        return [dict(item) for item in raw]
    if not isinstance(raw, Mapping) or len(raw) > MAX_COLUMN_FILTERS:
        raise AuditQueryInputError("invalid column filters")
    filters: dict[str, str] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not name or len(name) > MAX_COLUMN_FILTER_LENGTH:
            raise AuditQueryInputError("invalid column filter name")
        if not isinstance(value, str) or len(value) > MAX_COLUMN_FILTER_LENGTH:
            raise AuditQueryInputError("invalid column filter value")
        if value.strip():
            filters[name] = value.strip()
    return filters
def _column_where(column_filters: Mapping[str, str], columns: list[str], alias: str) -> tuple[str, list[str]]:
    """Parameterized WHERE fragment; every filtered column must be a Parquet column (quoted, never interpolated raw)."""
    if not column_filters:
        return "", []
    if any(name not in columns for name in column_filters):
        raise AuditQueryInputError("unknown column filter")
    clauses = []
    for name in column_filters:
        quoted = '"' + name.replace('"', '""') + '"'
        clauses.append(f"contains(lower(coalesce(CAST({alias}{quoted} AS VARCHAR), '')), lower(?))")
    return " WHERE " + " AND ".join(clauses), list(column_filters.values())
def _filters_where(column_filters: ColumnFilters, processed: Path, columns: list[str]) -> tuple[str, list[Any]]:
    """WHERE fragment (alias ``r``) of either filter form; the explorer filters reuse the explorer's catalogue and SQL."""
    if not isinstance(column_filters, list):
        return _column_where(column_filters, columns, "")
    if not column_filters:
        return "", []
    # The judgement column is virtual (joined from the dispositions by the explorer): this table cannot filter it.
    known = [column for column in rows_explorer.catalog_for(processed) if column.name != rows_catalog.DISPOSITION]
    try:
        parsed = rows_explorer.parse_filters(json.dumps(column_filters), known)
    except (rows_explorer.ExplorerInputError, TypeError, ValueError):
        raise AuditQueryInputError("invalid column filter") from None
    return rows_explorer.where_clause(parsed, known)
def join_processed(
    processed: Path,
    links: pa.Table,
    population: pa.Table,
    *,
    inner: bool,
    limit: int | None = None,
    offset: int = 0,
    projection: tuple[str, ...] | None = None,
    column_filters: ColumnFilters | None = None,
) -> tuple[list[str], int, list[str], list[tuple]]:
    """Processed rows in file order joined to an already read population, through a bounded DuckDB engine.

    Returns the Parquet column names, the joined row count, the joined projection names and the fetched rows
    (``limit=None`` fetches every joined row). The Parquet columns lead each fetched row, in file order: callers read
    them by position because DuckDB renames columns that differ only by case. ``projection`` restricts the Parquet columns
    that are read and returned (the identity and position columns are always available to the join).
    """
    join = "INNER JOIN" if inner else "LEFT JOIN"
    with (
        tempfile.TemporaryDirectory(prefix="hermes-processed-rows-") as work,
        duckdb.connect(
            ":memory:",
            config={
                "threads": 2,
                "memory_limit": "256MB",
                "max_temp_directory_size": "256MB",
                "temp_directory": work,
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
            },
        ) as connection,
    ):
        timer = threading.Timer(DEADLINE_SECONDS, connection.interrupt)
        timer.daemon = True
        timer.start()
        try:
            columns = [str(name) for name in pq.ParquetFile(processed).schema_arrow.names]
            if cc.COL_IDENTITY_KEY not in columns or POSITION in columns:
                raise AuditQueryIntegrityError("processed identity unavailable")
            where, where_parameters = _filters_where(column_filters or {}, processed, columns)
            connection.register("trace_links", links)
            connection.register("evaluation_population", population)
            # CREATE VIEW cannot be prepared: expose the Parquet through the relation API (bound path), then reference it.
            connection.from_parquet(str(processed), file_row_number=True).create_view("processed_source")
            if projection is not None:
                if any(name not in columns for name in projection):
                    raise AuditQueryIntegrityError("processed columns unavailable")
                columns = list(projection)
            extra = f",p.{POSITION}" if projection is not None else ""
            selected = ",".join('p."' + name.replace('"', '""') + '"' for name in columns) if projection is not None else "p.*"
            # Column filters are bound parameters: a view cannot hold them, so the joined selection is a reusable string.
            joined = f"""SELECT {selected}{extra},pop.row_uid AS __hermes_uid,pop.version AS __hermes_version,
                    pop.status AS __hermes_status,pop.categories_modified AS __hermes_modified
                FROM (SELECT *,file_row_number AS {POSITION} FROM processed_source r{where}) p
                {join} trace_links l ON p.{cc.COL_IDENTITY_KEY}=l.identity_key
                {join} evaluation_population pop ON pop.row_uid=l.row_uid"""
            counted = connection.execute(f"SELECT count(*) FROM ({joined}) j", where_parameters).fetchone()
            assert counted is not None
            total = counted[0]
            if limit is None:
                cursor = connection.execute(f"SELECT * FROM ({joined}) j ORDER BY {POSITION}", where_parameters)
            else:
                cursor = connection.execute(
                    f"SELECT * FROM ({joined}) j ORDER BY {POSITION} LIMIT ? OFFSET ?", [*where_parameters, limit, offset]
                )
            names = [entry[0] for entry in cursor.description]
            fetched = cursor.fetchall()
        except duckdb.InterruptException:
            raise AuditQueryTimeoutError("processed rows query interrupted") from None
        except duckdb.OutOfMemoryException:
            raise AuditQueryBudgetError("processed rows memory budget exceeded") from None
        except (duckdb.Error, OSError):
            raise AuditQueryIntegrityError("processed rows unavailable") from None
        finally:
            timer.cancel()
            timer.join()
    return columns, total, names, fetched
def list_processed_rows(
    db_path: Path,
    root: Path,
    reference: Mapping | None,
    found: Mapping,
    processed: Path,
    run_id: str,
    *,
    status: str | None = None,
    categories_modified: bool | None = None,
    origins: str | None = None,
    operator_id: str | None = None,
    my_lines: bool = False,
    limit: int = 200,
    offset: int = 0,
    column_filters: ColumnFilters | None = None,
) -> dict:
    """One page of processed rows; any active evaluation filter hides rows that are not linked to an occurrence.

    ``column_filters`` (``normalize_column_filters``) keeps only the rows that match every column filter.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT or type(offset) is not int or offset < 0:
        raise AuditQueryInputError("invalid processed rows pagination")
    column_filters = normalize_column_filters(column_filters)
    filters = {
        "status": status,
        "categories_modified": categories_modified,
        "origins": origins,
        "operator_id": operator_id,
        "my_lines": my_lines,
    }
    filtered = any(value not in (None, False) for value in filters.values())
    root = root.resolve(strict=True)
    processed = confine(root, str(processed))
    population = _population(db_path, root, reference, run_id, filters, found)
    links = _verified_links(root, found, run_id, processed)
    columns, total, names, fetched = join_processed(
        processed, links, population, inner=filtered, limit=limit, offset=offset, column_filters=column_filters
    )
    rows = []
    for record in fetched:
        values = dict(zip(names, record, strict=True))
        uid = values["__hermes_uid"]
        # DuckDB matches column names case-insensitively and renames case duplicates (macro_category -> macro_category_1):
        # the Parquet columns are read by position, they lead the joined projection in file order.
        business = record[: len(columns)]
        rows.append(
            {
                "values": {name: _json_safe(value) for name, value in zip(columns, business, strict=True)},
                "row_uid": uid,
                "version": values["__hermes_version"],
                "status": values["__hermes_status"],
                "categories_modified": values["__hermes_modified"],
                "linked": uid is not None,
            }
        )
    return {"run_id": run_id, "columns": columns, "total": total, "limit": limit, "offset": offset, "rows": rows}
def matching_row_uids(
    root: Path, found: Mapping, processed: Path, run_id: str, population: pa.Table, column_filters: ColumnFilters
) -> set[str]:
    """Occurrences of ``population`` whose processed row matches the column filters (bulk-by-filter selection)."""
    root = root.resolve(strict=True)
    processed = confine(root, str(processed))
    links = _verified_links(root, found, run_id, processed)
    _, _, names, fetched = join_processed(
        processed, links, population, inner=True, projection=(cc.COL_IDENTITY_KEY,), column_filters=column_filters
    )
    position = names.index("__hermes_uid")
    return {record[position] for record in fetched if record[position] is not None}
APPLICATION_COLUMNS = ("Key", "categorization_rationale")
APPLICATION_OPTIONAL_COLUMNS = ("macro_category", "submacro_category", "macro_resolved_by", "submacro_resolved_by")
# Sentinel written by the pipeline when no category was found; the evaluation source reads it as NULL (``category()``).
MISSING_CATEGORY = "Missing"
def application_proposal(root: Path, found: Mapping, processed: Path, run_id: str, row_uid: str) -> dict:
    """Key, rationale, proposed categories and stage codes of one occurrence, read from the verified processed Parquet; never raises for an unverified link."""
    unavailable = {
        "entry_key": None,
        "rationale": None,
        "macro_category": None,
        "submacro_category": None,
        "macro_resolved_by": None,
        "submacro_resolved_by": None,
        "available": False,
    }
    try:
        root = root.resolve(strict=True)
        processed = confine(root, str(processed))
        print(f"--- > processed:  {processed}")
        links = _verified_links(root, found, run_id, processed)
        links = links.filter(pc.equal(links["row_uid"], row_uid))
        if links.num_rows == 0:
            return unavailable
        population = pa.Table.from_pylist(
            [{"row_uid": row_uid, "version": 0, "status": "new", "categories_modified": False}], schema=POPULATION_SCHEMA
        )
        available_names = set(pq.ParquetFile(processed).schema_arrow.names)
        print(f"--- >  available_names:  {available_names}")
        if any(col not in available_names for col in APPLICATION_COLUMNS):
            return unavailable
        projection = (*APPLICATION_COLUMNS, *(col for col in APPLICATION_OPTIONAL_COLUMNS if col in available_names))
        # DuckDB resout les noms sans tenir compte de la casse : un processed reel porte Macro_Category (source, 'Missing') et
        # macro_category (calculee). Une projection par nom renverrait la colonne source. On lit donc la ligne complete, dont
        # les colonnes Parquet ouvrent le resultat dans l'ordre du fichier, et chaque champ par sa position exacte.
        columns, _, _, fetched = join_processed(processed, links, population, inner=True, limit=2)
    except (AuditQueryIntegrityError, AuditQueryBudgetError, AuditQueryTimeoutError):
        return unavailable
    if len(fetched) != 1:
        return unavailable
    positions = {name: index for index, name in enumerate(columns)}
    row = tuple(fetched[0][positions[name]] for name in projection)
    print(f"--- >  row:  {row}")
    result: dict[str, Any] = {
        "entry_key": None,
        "rationale": None,
        "macro_category": None,
        "submacro_category": None,
        "macro_resolved_by": None,
        "submacro_resolved_by": None,
        "available": False,
    }
    # Les colonnes de la projection ouvrent chaque ligne ; la position et la population suivent et sont ignorées ici.
    fields = {
        "Key": "entry_key",
        "categorization_rationale": "rationale",
        "macro_category": "macro_category",
        "submacro_category": "submacro_category",
        "macro_resolved_by": "macro_resolved_by",
        "submacro_resolved_by": "submacro_resolved_by",
    }
    for col_name, val in zip(projection, row, strict=False):
        result[fields[col_name]] = None if val is None else str(val)
    for category in ("macro_category", "submacro_category"):
        if result[category] == MISSING_CATEGORY:
            result[category] = None
    rationale = result["rationale"]
    result["available"] = rationale is not None and str(rationale).strip() != ""
    return result

