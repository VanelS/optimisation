"""Bounded Excel exchanges. All filesystem, workbook and database work is synchronous."""
import io
import json
import math
import os
import re
import time
import zlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, NoReturn
from uuid import uuid4
from xml.parsers import expat
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
import pyarrow as pa
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import PatternFill, Protection
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.datavalidation import DataValidation, DataValidationList
from openpyxl.worksheet.filters import AutoFilter
from app.core import categorization_evaluations as store
from app.core import database
from app.core.utils_io import confine, forbid_write_to_code, validate_identifier
from app.domain.audit_queries import AuditQueryBudgetError, AuditQueryIntegrityError, AuditQueryTimeoutError
from app.domain.categorization_evaluations import EvaluationValidationError, effective_categories, merge_ccc
from app.main_pipeline_control.step4_action.postprocess.excel_labels import excel_label
from app.services import audit_queries
from app.services import categorization_evaluation_processed_rows as processed_rows
from app.services import categorization_evaluations as evaluations
from app.services.categorization_evaluation_taxonomy import Taxonomy, run_taxonomy, validate_edit
FORMAT = "hermes-evaluations@2"
MAX_ROWS = 20000
MAX_COLUMNS = 400
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
MAX_ZIP_BYTES = 512 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
MAX_STORED_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOTS = 64
TTL_SECONDS = 24 * 3600
PARSE_SECONDS = 360
UPLOAD_SECONDS = 120
MAX_XML_NODES = 16000000
EDITABLE = ("business_macro", "business_submacro", "reason")
EDITABLE_FILL = "D9D9D9"
TAXONOMY_SHEET = "taxonomy"
SUBMACRO_LIST_ROWS = 1000
COLUMNS = (
    "run_id",
    "row_uid",
    "version",
    "source_name",
    "source_sheet",
    "source_record_ordinal",
    "source_physical_line",
    "business_key_hash",
    "operator_id",
    "operator_label",
    "macro_origin",
    "submacro_origin",
    "initial_macro",
    "initial_submacro",
    "business_macro",
    "business_submacro",
    "status",
    "reason",
    "comment_code",
)
def _invalid(message="invalid or expired evaluation exchange") -> NoReturn:
    raise EvaluationValidationError(message)
def _directory(root: Path) -> Path:
    directory = confine(root, "evaluation-exchanges")
    forbid_write_to_code(directory)
    return directory
def _persist(db_path: Path, root: Path, document: dict, identifier: str | None = None) -> str:
    identifier = identifier or uuid4().hex
    data = json.dumps(document, ensure_ascii=False, allow_nan=False).encode()
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise AuditQueryBudgetError("evaluation snapshot byte budget exceeded")
    directory = _directory(root)
    # Reuse the existing SQLite write lock to serialize quotas across processes
    with database.transaction(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        directory.mkdir(mode=0o700, exist_ok=True)
        count = size = 0
        for entry in directory.iterdir():
            if entry.is_symlink():
                raise AuditQueryIntegrityError("invalid evaluation exchange directory")
            path = confine(directory, entry.name)
            if path.is_symlink() or not path.is_file():
                raise AuditQueryIntegrityError("invalid evaluation exchange directory")
            stat = path.stat()
            if stat.st_mtime + TTL_SECONDS <= time.time():
                path.unlink()
            else:
                count += 1
                size += stat.st_size
        if count >= MAX_SNAPSHOTS or size + len(data) > MAX_STORED_BYTES:
            raise AuditQueryBudgetError("evaluation exchange storage budget exceeded")
        target = confine(directory, identifier + ".json")
        temporary = confine(directory, identifier + ".tmp")
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return identifier
def _load(root: Path, identifier: str, run_id: str, reference: Mapping, author: str, kind: str) -> dict:
    validate_identifier(identifier, field="exchange_id")
    path = confine(_directory(root), identifier + ".json")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SNAPSHOT_BYTES + 1)
        if len(data) > MAX_SNAPSHOT_BYTES:
            _invalid()
        document = json.loads(data)
        if not isinstance(document, dict):
            _invalid()
    except (OSError, ValueError):
        _invalid()
    if (
        document.get("format") != FORMAT
        or document.get("kind") != kind
        or document.get("run_id") != run_id
        or document.get("publication") != dict(reference)
        or document.get("author") != author
        or document.get("expires_at", 0) <= time.time()
    ):
        _invalid()
    return document
def _document(kind: str, run_id: str, reference: Mapping, author: str, **values):
    return {
        "format": FORMAT,
        "kind": kind,
        "run_id": run_id,
        "publication": dict(reference),
        "author": author,
        "expires_at": time.time() + TTL_SECONDS,
        **values,
    }
def _text(value: str) -> str:
    return ILLEGAL_CHARACTERS_RE.sub("", value)[:32767]
def _cell_value(value: Any) -> Any:
    """Workbook-safe value of a result cell: no NaN, no infinity, no control character, strings stay strings."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return _text(str(value))
def _result_cell(value: Any) -> Any:
    """``_cell_value`` of a result cell, "hors bilan" written one way. Result columns are informative and ignored at
    import; the exchange columns keep their exact value, which the import compares with the snapshot and the taxonomy."""
    return excel_label(_cell_value(value))
def _result_headers(parquet_columns: list[str]) -> list[str]:
    """Result column names, prefixed with ``result.`` while they collide (case-insensitively) with an earlier column."""
    taken = {name.lower() for name in COLUMNS}
    headers = []
    for name in parquet_columns:
        candidate = _text(name)
        while candidate.lower() in taken:
            candidate = "result." + candidate
        taken.add(candidate.lower())
        headers.append(candidate)
    return headers
def _result_values(root: Path, found: Mapping, run_id: str, processed: Path, rows: list[dict]) -> tuple[list[str], dict[str, tuple]]:
    """Processed (Parquet) values of the exported occurrences, joined through the verified control trace.

    Every exported occurrence must resolve to exactly one processed row: anything else is an integrity failure.
    """
    processed = confine(root.resolve(strict=True), str(processed))
    links = processed_rows._verified_links(root, found, run_id, processed)
    names = processed_rows.POPULATION_SCHEMA.names
    population = pa.Table.from_pylist([{name: row[name] for name in names} for row in rows], schema=processed_rows.POPULATION_SCHEMA)
    columns, _, joined_names, fetched = processed_rows.join_processed(processed, links, population, inner=True)
    uid_position = joined_names.index("__hermes_uid")
    values: dict[str, tuple] = {}
    for record in fetched:
        uid = record[uid_position]
        if uid in values:
            raise AuditQueryIntegrityError("evaluation occurrence linked to several processed rows")
        values[uid] = tuple(record[: len(columns)])
    if len(values) != len(rows) or any(row["row_uid"] not in values for row in rows):
        raise AuditQueryIntegrityError("evaluation occurrence without processed row")
    return columns, values
def _taxonomy_columns(taxonomy: Taxonomy, rows: list[dict]) -> list[tuple[str, list[str]]]:
    """One ``(macro, submacros)`` column per macro; a dynamic macro also lists the submacros observed in the export."""
    observed: dict[str, set[str]] = {}
    for row in rows:
        for macro, submacro in (
            (row["initial_macro"], row["initial_submacro"]),
            (row["business_macro"] or row["initial_macro"], row["business_submacro"]),
        ):
            if macro in taxonomy.dynamic and submacro:
                observed.setdefault(macro, set()).add(submacro)
    return [(macro, sorted(taxonomy.macros[macro] | observed.get(macro, set()))[:SUBMACRO_LIST_ROWS]) for macro in sorted(taxonomy.macros)]
def _validations(sheet, count: int, macros: int) -> None:
    """Closed macro list and macro-dependent submacro list, declared before the write-only sheet is saved."""
    letter = {name: get_column_letter(COLUMNS.index(name) + 1) for name in ("initial_macro", "business_macro", "business_submacro")}
    last = get_column_letter(macros)
    effective = f'IF(${letter["business_macro"]}2="",${letter["initial_macro"]}2,${letter["business_macro"]}2)'
    column = f"MATCH({effective},{TAXONOMY_SHEET}!$1:$1,0)-1"
    first = f"{TAXONOMY_SHEET}!$A$2"
    dependent = f"OFFSET({first},0,{column},MAX(1,COUNTA(OFFSET({first},0,{column},{SUBMACRO_LIST_ROWS},1))),1)"
    sheet.data_validations = DataValidationList()
    styles: dict[str, Literal["stop", "warning"]] = {"business_macro": "stop", "business_submacro": "warning"}
    for field, formula, title, message in (
        ("business_macro", f"{TAXONOMY_SHEET}!$A$1:${last}$1", "Macro", "Choisir une macro de la liste ou laisser vide."),
        ("business_submacro", dependent, "Sous-macro", "Sous-macro absente de la liste de la macro."),
    ):
        validation = DataValidation(
            type="list",
            formula1=formula,
            allow_blank=True,
            showErrorMessage=True,
            errorStyle=styles[field],
            errorTitle=title,
            error=message,
        )
        validation.add(f"{letter[field]}2:{letter[field]}{count + 1}")
        sheet.data_validations.append(validation)
def _build_workbook(token: str, run_id: str, headers: list[str], table: list[list], taxonomy_columns: list[tuple[str, list[str]]]) -> bytes:
    """Exchange metadata, the evaluations table (editable columns grey and unlocked) and the hidden taxonomy sheet."""
    workbook = Workbook(write_only=True)
    output = io.BytesIO()
    editable = {headers.index(name) for name in EDITABLE}
    fill = PatternFill("solid", start_color=EDITABLE_FILL, end_color=EDITABLE_FILL)
    try:
        metadata = workbook.create_sheet("exchange")
        sheet = workbook.create_sheet("evaluations")
        taxonomy = workbook.create_sheet(TAXONOMY_SHEET)
        for row in (["format", FORMAT], ["export_id", token], ["run_id", run_id]):
            metadata.append(row)
        metadata.sheet_state = "hidden"
        taxonomy.sheet_state = "hidden"
        sheet.freeze_panes = "A2"
        sheet.auto_filter = AutoFilter(ref=f"A1:{get_column_letter(len(headers))}{len(table) + 1}")
        if table and taxonomy_columns:
            _validations(sheet, len(table), len(taxonomy_columns))
        def styled(value: Any, position: int) -> Any:
            if position not in editable and not isinstance(value, str):
                return value
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            if position in editable:
                cell.fill = fill
                cell.protection = Protection(locked=False)
            return cell
        sheet.append([styled(name, position) for position, name in enumerate(headers)])
        for values in table:
            sheet.append([styled(value, position) for position, value in enumerate(values)])
        if taxonomy_columns:
            for index in range(max(len(submacros) for _, submacros in taxonomy_columns) + 1):
                cells = []
                for macro, submacros in taxonomy_columns:
                    text = macro if index == 0 else submacros[index - 1] if index <= len(submacros) else None
                    cell = WriteOnlyCell(taxonomy, value=text)
                    if text is not None:
                        cell.data_type = "s"
                    cells.append(cell)
                taxonomy.append(cells)
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()
        output.close()
def export_excel(
    db_path: Path, root: Path, reference: Mapping, run_id: str, author: str, found: Mapping, processed: Path, **filters
) -> tuple[bytes, str]:
    audit_queries._worker()
    taxonomy = run_taxonomy(found)
    with evaluations._operation(root, reference, run_id, found) as reader:
        sql, parameters = evaluations.filtered_population(reader, db_path, reference, run_id, **filters)
        total = reader.execute(f"SELECT count(*) FROM ({sql}) q", parameters).fetchone()[0]
        if total > MAX_ROWS:
            raise AuditQueryBudgetError("evaluation export row budget exceeded")
        population = reader.rows(f"SELECT * FROM ({sql}) q ORDER BY {evaluations.ORDER}", parameters)
        byte_budget = min(MAX_UPLOAD_BYTES, reader.limits.response_bytes)
        reader.check()
    parquet_columns, results = _result_values(root, found, run_id, processed, population)
    headers = [*COLUMNS, *_result_headers(parquet_columns)]
    taxonomy_columns = _taxonomy_columns(taxonomy, population)
    if len(headers) > MAX_COLUMNS or len(taxonomy_columns) > MAX_COLUMNS:
        raise AuditQueryBudgetError("evaluation export column budget exceeded")
    # Only the exchange columns are snapshotted: the result columns are informative and ignored at import.
    rows = [
        {field: run_id if field == "run_id" else row["operator_name"] if field == "operator_label" else row.get(field) for field in COLUMNS}
        for row in population
    ]
    table = [
        [*(row[field] for field in COLUMNS), *(_result_cell(value) for value in results[source["row_uid"]])]
        for row, source in zip(rows, population, strict=True)
    ]
    document = _document("export", run_id, reference, author, rows=rows, headers=headers, filters=filters, response_bytes=byte_budget)
    # The token is persisted only after workbook budgets have passed.
    token = uuid4().hex
    content = _build_workbook(token, run_id, headers, table, taxonomy_columns)
    if len(content) > byte_budget:
        raise AuditQueryBudgetError("evaluation workbook response byte budget exceeded")
    export_id = _persist(db_path, root, document, token)
    return content, export_id
def _parse(stream) -> tuple[Any, list[Any], list[dict[Any, Any]]]:
    started = time.monotonic()
    data = stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise AuditQueryBudgetError("evaluation upload byte budget exceeded")
    buffer = io.BytesIO(data)
    workbook = None
    try:
        with ZipFile(buffer) as archive:
            entries = archive.infolist()
            if len(entries) > 100 or len({entry.filename for entry in entries}) != len(entries):
                _invalid("invalid workbook archive")
            if sum(entry.file_size for entry in entries) > MAX_ZIP_BYTES:
                raise AuditQueryBudgetError("evaluation workbook decompression budget exceeded")
            remaining = MAX_ZIP_BYTES
            nodes = 0
            for entry in entries:
                if not entry.filename.endswith((".xml", ".rels")):
                    _invalid("only XML workbook parts are supported")
                if entry.flag_bits & 1 or "vba" in entry.filename.lower():
                    _invalid("encrypted or macro workbook forbidden")
                if entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                    _invalid("unsupported workbook compression")
                parser = expat.ParserCreate(namespace_separator="}") if entry.filename.endswith((".xml", ".rels")) else None
                coordinates: set[str] = set()
                depth = 0
                def start(name, attributes, filename=entry.filename, seen=coordinates):
                    nonlocal nodes, depth
                    nodes += 1
                    depth += 1
                    if nodes > MAX_XML_NODES or depth > 64:
                        raise AuditQueryBudgetError("evaluation XML structure budget exceeded")
                    if attributes.get("TargetMode") == "External":
                        _invalid("external workbook references forbidden")
                    if name.rsplit("}", 1)[-1] == "c":
                        address = attributes.get("r", "")
                        coordinate = re.fullmatch(r"([A-Z]{1,3})([0-9]{1,7})", address)
                        if (
                            coordinate is None
                            or not 1 <= column_index_from_string(coordinate[1]) <= MAX_COLUMNS
                            or not 1 <= int(coordinate[2]) <= MAX_ROWS + 1
                            or address in seen
                        ):
                            _invalid("invalid or duplicate workbook cell coordinates")
                        seen.add(address)
                def end(name):
                    nonlocal depth
                    depth -= 1
                def forbidden(*args):
                    _invalid("workbook DTD and entities forbidden")
                if parser is not None:
                    parser.StartElementHandler = start
                    parser.EndElementHandler = end
                    parser.StartDoctypeDeclHandler = forbidden
                    parser.EntityDeclHandler = forbidden
                    parser.ExternalEntityRefHandler = forbidden
                with archive.open(entry) as member:
                    while chunk := member.read(min(64 * 1024, remaining + 1)):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise AuditQueryBudgetError("evaluation workbook decompression budget exceeded")
                        if time.monotonic() - started > PARSE_SECONDS:
                            raise AuditQueryTimeoutError("evaluation workbook parse deadline exceeded")
                        if parser is not None:
                            parser.Parse(chunk, False)
                    if parser is not None:
                        parser.Parse(b"", True)
                if time.monotonic() - started > PARSE_SECONDS:
                    raise AuditQueryTimeoutError("evaluation workbook parse deadline exceeded")
        buffer.seek(0)
        workbook = load_workbook(buffer, read_only=True, data_only=False, keep_links=False)
        if workbook.sheetnames != ["exchange", "evaluations", TAXONOMY_SHEET]:
            _invalid("invalid workbook sheets")
        parsed = {}
        for sheet in workbook:
            if sheet.title == TAXONOMY_SHEET:
                # The server taxonomy is authoritative: the workbook copy only feeds the Excel lists and is never read.
                continue
            sheet.reset_dimensions()
            records = []
            exchange = sheet.title == "exchange"
            maximum = 3 if exchange else MAX_ROWS + 1
            width = 2
            if not exchange:
                # The header row defines the table width; a cell beyond MAX_COLUMNS is refused.
                header = next(sheet.iter_rows(max_row=1, max_col=MAX_COLUMNS + 1), ())
                if header and header[-1].value is not None:
                    _invalid("invalid workbook dimensions")
                width = max((position for position, cell in enumerate(header, 1) if cell.value is not None), default=0)
            for index, cells in enumerate(sheet.iter_rows(max_col=width + 1), 1):
                if index > maximum or cells[-1].value is not None:
                    _invalid("invalid workbook dimensions")
                cells = cells[:width]
                # Informative result columns are read and ignored; only the exchange columns are checked.
                if any(cell.data_type in ("f", "e") for cell in cells[: len(COLUMNS)]):
                    _invalid("formulas and error cells forbidden")
                records.append([cell.value for cell in cells])
                if time.monotonic() - started > PARSE_SECONDS:
                    raise AuditQueryTimeoutError("evaluation workbook parse deadline exceeded")
            parsed[sheet.title] = records
        metadata = parsed["exchange"]
        if len(metadata) != 3 or metadata[0] != ["format", FORMAT] or metadata[1][0] != "export_id" or metadata[2][0] != "run_id":
            _invalid("invalid workbook metadata")
        records = parsed["evaluations"]
        if not records or records[0][: len(COLUMNS)] != list(COLUMNS) or any(len(row) != len(records[0]) for row in records):
            _invalid("invalid workbook headers")
        if not isinstance(metadata[1][1], str):
            _invalid("invalid workbook export identifier")
        headers = records[0]
        rows = [{**dict(zip(COLUMNS, row, strict=False)), "metadata_run_id": metadata[2][1]} for row in records[1:]]
        return metadata[1][1], headers, rows
    except (
        BadZipFile,
        InvalidFileException,
        expat.ExpatError,
        zlib.error,
        NotImplementedError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ):
        _invalid("invalid evaluation workbook")
    finally:
        if workbook is not None:
            workbook.close()
        buffer.close()
def _persisted_state(current: Mapping | None) -> dict:
    """Complete persisted evaluation state, with the defaults of an unsaved row."""
    state = {field: (current or {}).get(field) for field in store.STATE_FIELDS}
    state["status"] = state["status"] or "new"
    return state
def _ccc_patch(patch: Mapping) -> dict:
    """The workbook reason column carries the CC&C comment; the status is forced by the CC&C merge."""
    return {"business_macro": patch["business_macro"], "business_submacro": patch["business_submacro"], "reason": patch["reason"]}
def _check_taxonomy(taxonomy: Taxonomy, uid: str, state: dict, state_before: dict, macro: str | None, submacro: str | None) -> None:
    """Validate only a row whose effective category pair changes; the error names the row and the faulty value."""
    if effective_categories(state, macro, submacro) == effective_categories(state_before, macro, submacro):
        return
    try:
        validate_edit(taxonomy, state, macro, submacro)
    except EvaluationValidationError as error:
        raise EvaluationValidationError(f"{uid} : {error}") from None
def preview_excel(db_path: Path, root: Path, reference: Mapping, run_id: str, author: str, stream, found: Mapping) -> dict:
    audit_queries._worker()
    taxonomy = run_taxonomy(found)
    export_id, headers, rows = _parse(stream)
    document = _load(root, export_id, run_id, reference, author, "export")
    if headers != document.get("headers"):
        _invalid("workbook headers differ from the export")
    baseline = {row["row_uid"]: row for row in document["rows"]}
    if len({row["row_uid"] for row in rows}) != len(rows):
        _invalid("duplicate evaluation occurrences")
    targets, changes = [], []
    with evaluations._operation(root, reference, run_id, found) as reader:
        for row in rows:
            reader.check()
            uid = row["row_uid"]
            before = baseline.get(uid)
            if before is None or row.pop("metadata_run_id") != run_id:
                _invalid("unknown or foreign evaluation occurrence")
            if any(
                row[field] != before[field] or type(row[field]) is not type(before[field]) for field in COLUMNS if field not in EDITABLE
            ):
                _invalid("read-only evaluation values changed")
            patch = {field: row[field] for field in EDITABLE}
            for field, maximum in (("business_macro", 200), ("business_submacro", 200), ("reason", 2000)):
                value = patch[field]
                if value is not None and (not isinstance(value, str) or len(value) > maximum):
                    _invalid("invalid editable evaluation value")
                if isinstance(value, str) and not value.strip():
                    patch[field] = None
                elif isinstance(value, str):
                    patch[field] = value.strip()
            if all(patch[field] == before[field] for field in EDITABLE):
                continue
            line = evaluations._target_line(reader, uid)
            current = store.get_evaluation(db_path, run_id, uid)
            evaluations._snapshot(current, reference, run_id, uid)
            version = current["version"] if current is not None else 0
            macro = current["initial_macro"] if current else line["initial_macro"]
            submacro = current["initial_submacro"] if current else line["initial_submacro"]
            initial = {"initial_macro": macro, "initial_submacro": submacro}
            if current is not None and current["status"] == "accepted":
                raise EvaluationValidationError(f"{uid} : ligne déjà validée, import refusé")
            state_before = _persisted_state(current)
            if version != before["version"] or any(
                before[field] != value for field, value in {**initial, **state_before}.items() if field in before
            ):
                raise store.BulkEvaluationVersionConflict([uid])
            state = merge_ccc(current, _ccc_patch(patch), macro, submacro)
            # A blank Excel cell cannot express an explicit submacro decision for a new effective macro.
            if (
                effective_categories(state, macro, submacro)[0] != effective_categories(state_before, macro, submacro)[0]
                and patch["business_submacro"] is None
            ):
                _invalid("Changing the effective macro requires a non-blank business_submacro")
            _check_taxonomy(taxonomy, uid, state, state_before, macro, submacro)
            targets.append(
                {"row_uid": uid, "expected_version": version, "state": state, "baseline": before, "before": state_before, **initial}
            )
            if state != state_before:
                changes.append(
                    {
                        "row_uid": uid,
                        "before": {field: state_before[field] for field in EDITABLE},
                        "after": {field: state[field] for field in EDITABLE},
                    }
                )
        response = evaluations._response(
            reader,
            run_id=run_id,
            preview_id="0" * 32,
            changed=len(changes),
            unchanged=len(rows) - len(changes),
            omitted=len(baseline) - len(rows),
            changes=changes,
        )
    preview_document = _document("preview", run_id, reference, author, targets=targets, applied=len(changes), export_id=export_id)
    preview_document["expires_at"] = document["expires_at"]
    response["preview_id"] = _persist(db_path, root, preview_document)
    return response
def commit_excel(
    db_path: Path, root: Path, reference: Mapping, run_id: str, author: str, preview_id: str, found: Mapping | None = None
) -> dict:
    audit_queries._worker()
    document = _load(root, preview_id, run_id, reference, author, "preview")
    with evaluations._operation(root, reference, run_id, found) as reader:
        for target in document["targets"]:
            reader.check()
            line = evaluations._target_line(reader, target["row_uid"])
            if target["expected_version"] == 0 and any(line[field] != target[field] for field in ("initial_macro", "initial_submacro")):
                raise store.BulkEvaluationVersionConflict([target["row_uid"]])
        response = evaluations._response(reader, run_id=run_id, preview_id=preview_id, applied=document["applied"])
    store.save_import(db_path, run_id, document["targets"], publication=dict(reference), author=author, import_id=preview_id)
    return response

