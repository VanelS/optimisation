"""Bounded synchronous evaluation consultations of a verified audit publication.

Callers authorize the execution before invoking these helpers from a sync worker.
SQLite state is read once and registered as Arrow, never through a DuckDB extension.
"""
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import pyarrow as pa
from app.core import categorization_evaluations as store
from app.core.utils_io import now_iso
from app.domain.audit_queries import AuditIncompleteError, AuditQueryInputError, AuditQueryIntegrityError
from app.domain.categorization_evaluations import (
    COMMENTS,
    EXTENDED_FIELDS,
    EvaluationValidationError,
    effective_categories,
    merge_ccc,
    merge_datr,
)
from app.services import audit_queries
from app.services import categorization_evaluation_operators as operators
from app.services import categorization_evaluation_source as source
from app.services.categorization_evaluation_taxonomy import Taxonomy, validate_edit, validate_proposal
STATUSES = ("new", "accepted", "rejected", "to_follow")
EXTENDED_SCHEMA = [(name, pa.string()) for name in EXTENDED_FIELDS]
STATE_SCHEMA = pa.schema(
    [
        ("row_uid", pa.string()),
        ("initial_macro", pa.string()),
        ("initial_submacro", pa.string()),
        ("business_macro", pa.string()),
        ("business_submacro", pa.string()),
        ("status", pa.string()),
        ("reason", pa.string()),
        ("comment_code", pa.string()),
        ("version", pa.int64()),
        ("author", pa.string()),
        ("created_at", pa.string()),
        ("updated_at", pa.string()),
        *EXTENDED_SCHEMA,
    ]
)
PROVENANCE = """l.row_uid,l.source AS source_name,l.feuille_reelle AS source_sheet,
    l.ordinal_enregistrement AS source_record_ordinal,l.ligne_physique AS source_physical_line,
    l.cle_metier_hash AS business_key_hash"""
ORDER = "source_name,source_sheet,source_record_ordinal,row_uid"
ORIGINS = {"AI": ("AI",), "RULE": ("RULE", "PROPAGATION_RULES"), "Q1": ("Q1",), "ML": ("ML",)}
BULK_CLEARABLE_FIELDS = frozenset({"reason", "ticket_link"})
EXTENDED_COLUMNS = ",".join(f"e.{name}" for name in EXTENDED_FIELDS)
ORIGIN_PROJECTION = "r.macro_origine AS macro_origin,r.sous_macro_origine AS submacro_origin"
class EvaluationNotFound(ValueError):
    """The occurrence is unknown in this authorized publication."""
class EvaluationNotEligible(ValueError):
    """The occurrence or control is outside the evaluation population."""
@contextmanager
def _operation(root: Path, reference: Mapping | None, run_id: str, found: Mapping | None = None):
    """Reader of the run's evaluation population: the audit publication, or the run outputs (``found`` required)."""
    error = None
    if source.is_run_outputs(reference) and found is None:
        raise AuditQueryIntegrityError("run outputs evaluation requires the execution record")
    with source.open_population(root, found or {}, reference, run_id) as reader:
        try:
            if reader is None:
                raise AuditIncompleteError("evaluation requires a complete audit publication")
            if reader.manifest["execution_id"] != run_id:
                raise AuditQueryIntegrityError("evaluation publication run mismatch")
            if reader.manifest["execution_snapshot"]["controle_id"] != "manual_entries_categorization":
                raise EvaluationNotEligible("control is not eligible for categorization evaluation")
            yield reader
        except (EvaluationNotFound, EvaluationNotEligible, EvaluationValidationError, store.EvaluationVersionConflict) as exc:
            # The shared reader translates ValueError; preserve these API contracts.
            error = exc
    if error is not None:
        raise error
def _snapshot(record: dict | None, reference: Mapping, run_id: str, row_uid: str | None = None) -> None:
    if record is not None and (
        record.get("publication") != dict(reference)
        or record.get("run_id") != run_id
        or (row_uid is not None and record.get("row_uid") != row_uid)
    ):
        raise AuditQueryIntegrityError("evaluation publication snapshot mismatch")
def _response(reader, **content: Any) -> dict:
    response = audit_queries._response(reader, **content)
    response.pop("trace_available")
    response.pop("execution_id")
    return response
def _is_run_outputs(reader) -> bool:
    return isinstance(reader, source.RunOutputsReader)
def _optional_text(value: Any) -> str | None:
    """Category value as text; null stays null."""
    return None if value is None else str(value)
def _population(reader, db_path: Path, reference: Mapping, run_id: str) -> str:
    states = store.list_evaluations(db_path, run_id)
    for state in states:
        reader.check()
        _snapshot(state, reference, run_id)
    table = pa.Table.from_pylist(states, schema=STATE_SCHEMA)
    reader.connection.register("evaluation_states", table)
    reader.execute(
        f"""CREATE VIEW evaluation_population AS
        WITH initial AS (
            SELECT {PROVENANCE},{ORIGIN_PROJECTION},{operators.projection_sql(include_sensitive=True, run_outputs=_is_run_outputs(reader))},
                CASE WHEN e.row_uid IS NOT NULL THEN e.initial_macro ELSE r.macro_automatique END AS initial_macro,
                CASE WHEN e.row_uid IS NOT NULL THEN e.initial_submacro ELSE r.sous_macro_automatique END AS initial_submacro,
                e.business_macro,e.business_submacro,coalesce(e.status,'new') AS status,
                e.reason,e.comment_code,coalesce(e.version,0) AS version,e.author,e.created_at,e.updated_at,
                {EXTENDED_COLUMNS}
            FROM ligne_donnee l JOIN resultat r USING(row_uid)
            LEFT JOIN evaluation_states e USING(row_uid)
            WHERE l.role='ecriture' AND l.admission='admise'
        ), effective AS (
            SELECT *,
                CASE WHEN status='accepted' AND final_macro IS NOT NULL THEN final_macro
                    ELSE coalesce(business_macro,datr_macro,initial_macro) END AS effective_macro,
                CASE WHEN status='accepted' AND final_macro IS NOT NULL THEN final_submacro
                    ELSE coalesce(business_submacro,datr_submacro,initial_submacro) END AS effective_submacro FROM initial
        ) SELECT *,effective_macro IS DISTINCT FROM initial_macro
            OR effective_submacro IS DISTINCT FROM initial_submacro AS categories_modified FROM effective"""
    )
    return "SELECT * FROM evaluation_population"
def _public_row(row: dict, run_id: str) -> dict:
    return {"run_id": run_id, **row, "comment_label": COMMENTS.get(row["comment_code"])}
def filtered_population(
    reader,
    db_path: Path,
    reference: Mapping,
    run_id: str,
    *,
    status=None,
    categories_modified=None,
    origins=None,
    operator_id=None,
    my_lines=False,
):
    """One SQL selection shared by pagination and bounded whole-population exports."""
    if status not in (None, *STATUSES) or (categories_modified is not None and type(categories_modified) is not bool):
        raise AuditQueryInputError("invalid evaluation filters")
    selected = origins.split(",") if isinstance(origins, str) else []
    if origins is not None and (not selected or len(set(selected)) != len(selected) or any(value not in ORIGINS for value in selected)):
        raise AuditQueryInputError("invalid evaluation origins")
    operator_sql, operator_parameters = operators.operator_filter(operator_id=operator_id, my_lines=my_lines, include_sensitive=True)
    sql = _population(reader, db_path, reference, run_id) + " WHERE " + operator_sql
    parameters: list[Any] = list(operator_parameters)
    if status is not None:
        sql += " AND status=?"
        parameters.append(status)
    if categories_modified is not None:
        sql += " AND categories_modified=?"
        parameters.append(categories_modified)
    if selected:
        values = [value for origin in selected for value in ORIGINS[origin]]
        placeholders = ",".join("?" for _ in values)
        sql += f" AND (macro_origin IN ({placeholders}) OR submacro_origin IN ({placeholders}))"
        parameters.extend([*values, *values])
    return sql, parameters
def list_page(
    db_path: Path,
    root: Path,
    reference: Mapping | None,
    run_id: str,
    *,
    status: str | None = None,
    categories_modified: bool | None = None,
    origins: str | None = None,
    operator_id: str | None = None,
    my_lines: bool = False,
    limit: int | None = None,
    offset: int = 0,
    found: Mapping | None = None,
) -> dict:
    """Filter the complete population before counting and paging stable occurrences."""
    if (
        (limit is not None and (type(limit) is not int or not 1 <= limit <= 500))
        or type(offset) is not int
        or offset < 0
        or status not in (None, *STATUSES)
        or (categories_modified is not None and type(categories_modified) is not bool)
    ):
        raise AuditQueryInputError("invalid evaluation filters or pagination")
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        limit = min(100, 500, reader.limits.page_rows) if limit is None else limit
        if limit > reader.limits.page_rows:
            raise AuditQueryInputError("evaluation page exceeds audit row budget")
        sql, parameters = filtered_population(
            reader,
            db_path,
            reference,
            run_id,
            status=status,
            categories_modified=categories_modified,
            origins=origins,
            operator_id=operator_id,
            my_lines=my_lines,
        )
        page = reader.page(sql, parameters, ORDER, limit, offset)
        return _response(
            reader,
            run_id=run_id,
            total=page["total"],
            limit=page["limit"],
            offset=page["offset"],
            rows=[_public_row(row, run_id) for row in page["items"]],
        )
def summary(db_path: Path, root: Path, reference: Mapping | None, run_id: str, found: Mapping | None = None) -> dict:
    """Aggregate all counts and the evaluated-only modification rate in one query."""
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        _population(reader, db_path, reference, run_id)
        counts_sql = ",".join(f"count(*) FILTER (WHERE status='{status}') AS {status}" for status in STATUSES)
        row = reader.rows(
            f"""SELECT count(*) AS total,{counts_sql},
            count(*) FILTER (WHERE status!='new') AS evaluated_count,
            count(*) FILTER (WHERE status!='new' AND categories_modified) AS modified_evaluated_count
            FROM evaluation_population"""
        )[0]
        counts = {status: row.pop(status) for status in STATUSES}
        evaluated = row["evaluated_count"]
        return _response(
            reader,
            run_id=run_id,
            **row,
            counts=counts,
            modified_rate=row["modified_evaluated_count"] / evaluated if evaluated else None,
        )
def _target_line(reader, row_uid: str) -> dict:
    """Resolve one admitted writing with its final automatic proposal, never the whole population."""
    lines = reader.rows(
        f"""SELECT {PROVENANCE},{ORIGIN_PROJECTION},{operators.projection_sql(include_sensitive=True, run_outputs=_is_run_outputs(reader))},l.role,l.admission,
            r.row_uid AS result_row_uid,r.macro_automatique AS initial_macro,
            r.sous_macro_automatique AS initial_submacro
        FROM ligne_donnee l LEFT JOIN resultat r USING(row_uid) WHERE l.row_uid=? LIMIT 2""",
        [row_uid],
    )
    if not lines:
        raise EvaluationNotFound("evaluation occurrence not found")
    if len(lines) != 1:
        raise AuditQueryIntegrityError("ambiguous evaluation occurrence")
    line = lines[0]
    if line.pop("role") != "ecriture" or line.pop("admission") != "admise":
        raise EvaluationNotEligible("evaluation occurrence is not an admitted writing")
    if line.pop("result_row_uid") is None:
        raise AuditQueryIntegrityError("evaluation final result unavailable")
    return line
RATIONALE_TABLES = {"regles": "evaluation_regle", "historique": "evaluation_historique", "ia": "evaluation_ia", "ml": "evaluation_ml"}
RATIONALE_MAX_STEPS = 50
def _rationale(reader, row_uid: str) -> dict | None:
    """Non-sensitive evaluation steps of one occurrence, never rule operands, tested values or candidates."""
    sql, parameters = reader.row_evaluations(row_uid)
    # Inapplicable rule misses are noise (a row evaluates hundreds of rules): drop them before the limit,
    # otherwise they fill it and hide the steps that proposed, applied or failed.
    evaluations = reader.rows(
        f"SELECT * FROM ({sql}) q WHERE NOT (etape_type='regles' AND statut='non_applicable') "
        "ORDER BY etape_rang,rang,evaluation_id LIMIT ?",
        [*parameters, RATIONALE_MAX_STEPS + 1],
    )
    steps = []
    for evaluation in evaluations:
        reader.check()
        stage = evaluation["etape_type"]
        children = reader.evaluation_children(RATIONALE_TABLES[stage], evaluation["evaluation_id"], 2)
        child = children[0] if len(children) == 1 else {}
        steps.append(
            {
                "stage": stage,
                "strategy": evaluation["strategie"],
                "dimension": evaluation["dimension"],
                "status": evaluation["statut"],
                "proposed_macro": evaluation["macro_proposee"],
                "proposed_submacro": evaluation["sous_macro_proposee"],
                "reason_code": evaluation["raison"],
                "rule_id": child.get("regle_id") if stage == "regles" else None,
                "confidence": child.get("confiance") if stage in ("ia", "ml") else None,
                "threshold": child.get("seuil") if stage in ("ia", "ml") else None,
                "decision": child.get("decision") if stage in ("ia", "ml") else None,
            }
        )
    if not steps:
        return None
    return {"steps": steps[:RATIONALE_MAX_STEPS], "truncated": len(steps) > RATIONALE_MAX_STEPS}
def get_evaluation(db_path: Path, root: Path, reference: Mapping | None, run_id: str, row_uid: str, found: Mapping | None = None) -> dict:
    """Return one occurrence in the list/PATCH shape, including unsaved rows at version zero."""
    if not isinstance(row_uid, str) or not row_uid:
        raise AuditQueryInputError("invalid evaluation occurrence")
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        line = _target_line(reader, row_uid)
        current = store.get_evaluation(db_path, run_id, row_uid)
        _snapshot(current, reference, run_id, row_uid)
        if current is None:
            state = {
                "business_macro": None,
                "business_submacro": None,
                "status": "new",
                "reason": None,
                "comment_code": None,
                "version": 0,
                "author": None,
                "created_at": None,
                "updated_at": None,
                **dict.fromkeys(EXTENDED_FIELDS),
            }
        else:
            state = {name: current[name] for name in STATE_SCHEMA.names if name != "row_uid"}
        initial_macro = _optional_text(state.pop("initial_macro", line["initial_macro"]))
        initial_submacro = _optional_text(state.pop("initial_submacro", line["initial_submacro"]))
        row = {**line, **state, "row_uid": row_uid, "initial_macro": initial_macro, "initial_submacro": initial_submacro}
        row["effective_macro"], row["effective_submacro"] = effective_categories(state, initial_macro, initial_submacro)
        row["categories_modified"] = (row["effective_macro"], row["effective_submacro"]) != (initial_macro, initial_submacro)
        return _response(reader, **_public_row(row, run_id))
def find_occurrence(
    db_path: Path,
    root: Path,
    reference: Mapping | None,
    run_id: str,
    *,
    source_name: str,
    source_sheet: str | None,
    record_ordinal: int,
    found: Mapping | None = None,
) -> dict | None:
    """Evaluation row of the admitted writing read at this source position, or None when there is none.

    Same population (and therefore same effective categories) as the evaluation screen; used by the chat, which
    only knows a writing by its position in the source file. Reads only: nothing is saved.
    """
    if type(record_ordinal) is not int or record_ordinal < 1 or not isinstance(source_name, str) or not source_name:
        raise AuditQueryInputError("invalid source position")
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        population = _population(reader, db_path, reference, run_id)
        rows = reader.rows(
            f"SELECT * FROM ({population}) q WHERE source_name=? AND source_sheet IS NOT DISTINCT FROM ? AND source_record_ordinal=? LIMIT 2",
            [source_name, source_sheet, record_ordinal],
        )
        if len(rows) != 1:
            return None
        return _public_row(rows[0], run_id)


def get_rationale(db_path: Path, root: Path, reference: Mapping | None, run_id: str, row_uid: str, found: Mapping | None = None) -> dict:
    """Return the non-sensitive pipeline rationale of one admitted writing (steps is empty on legacy publications)."""
    if not isinstance(row_uid, str) or not row_uid:
        raise AuditQueryInputError("invalid evaluation occurrence")
    with _operation(root, reference, run_id, found) as reader:
        _target_line(reader, row_uid)
        # Per-rule evidence is an audit artifact: run outputs carry none, so no proof is reconstructed.
        rationale = None if _is_run_outputs(reader) else _rationale(reader, row_uid)
        rationale = rationale or {"steps": [], "truncated": False}
        return _response(reader, run_id=run_id, row_uid=row_uid, **rationale)
def ensure_eligible(
    root: Path, reference: Mapping | None, run_id: str, row_uids: list[str], found: Mapping | None = None
) -> dict[str, tuple[str | None, str | None]]:
    """Every occurrence must be an admitted writing of this authorized publication; returns its automatic categories."""
    initials = {}
    with _operation(root, reference, run_id, found) as reader:
        for row_uid in row_uids:
            reader.check()
            line = _target_line(reader, row_uid)
            initials[row_uid] = (line["initial_macro"], line["initial_submacro"])
    return initials
def _check_taxonomy(
    taxonomy: Taxonomy | Callable[[], Taxonomy] | None, role: str, state: dict, initial_macro: str | None, initial_submacro: str | None
) -> None:
    """Server-side macro/submacro validation of what the caller typed; the taxonomy is built only when a pair is typed."""
    if taxonomy is None:
        return
    typed = (state["business_macro"], state["business_submacro"]) if role == "ccc" else (state["datr_macro"], state["datr_submacro"])
    if typed == (None, None):
        return
    if callable(taxonomy):
        taxonomy = taxonomy()
    if role == "ccc":
        validate_edit(taxonomy, state, initial_macro, initial_submacro)
    else:
        validate_proposal(taxonomy, state["datr_macro"], state["datr_submacro"])
def _merge_by_role(role: str, current: dict | None, patch: dict, macro: str | None, submacro: str | None, author: str) -> dict:
    if role == "ccc":
        return merge_ccc(current, patch, macro, submacro)
    return merge_datr(current, patch, macro, submacro, author=author, now=now_iso())
def _own_ccc_proposal(role: str, current: dict | None, patch: dict, author: str) -> bool:
    """True when a DATR user validates a CC&C proposal they wrote themselves.

    No longer blocking: a DATR user may validate their own proposal (business decision). Kept to identify the case.
    """
    return (
        role == "datr"
        and patch.get("status") == "accepted"
        and current is not None
        and current.get("status") == "to_follow"
        and current.get("author") == author
        and bool(current.get("business_macro") or current.get("business_submacro"))
    )
def patch_evaluation(
    db_path: Path,
    root: Path,
    reference: Mapping | None,
    run_id: str,
    row_uid: str,
    patch: dict,
    author: str,
    *,
    role: str = "ccc",
    taxonomy: Taxonomy | Callable[[], Taxonomy] | None = None,
    found: Mapping | None = None,
) -> dict:
    """Resolve only the target, merge a partial PATCH for the caller's role, then atomically save its state."""
    if not isinstance(row_uid, str) or not row_uid:
        raise AuditQueryInputError("invalid evaluation occurrence")
    expected_version = patch.get("expected_version")
    if type(expected_version) is not int or expected_version < 0:
        raise EvaluationValidationError("expected_version must be a nonnegative integer")
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        line = _target_line(reader, row_uid)
        current = store.get_evaluation(db_path, run_id, row_uid)
        _snapshot(current, reference, run_id, row_uid)
        if expected_version != (current["version"] if current is not None else 0):
            raise store.EvaluationVersionConflict("categorization_evaluation.version_conflict")
        initial_macro = current["initial_macro"] if current is not None else line["initial_macro"]
        initial_submacro = current["initial_submacro"] if current is not None else line["initial_submacro"]
        state = _merge_by_role(role, current, patch, initial_macro, initial_submacro, author)
        _check_taxonomy(taxonomy, role, state, initial_macro, initial_submacro)
        result = {
            **line,
            **state,
            "initial_macro": initial_macro,
            "initial_submacro": initial_submacro,
            "version": expected_version + 1,
            "author": author,
            "created_at": current["created_at"] if current is not None else "2000-01-01T00:00:00+00:00",
            "updated_at": "2000-01-01T00:00:00+00:00",
        }
        result["effective_macro"], result["effective_submacro"] = effective_categories(state, initial_macro, initial_submacro)
        result["categories_modified"] = (result["effective_macro"], result["effective_submacro"]) != (
            initial_macro,
            initial_submacro,
        )
        # UTC timestamps have a fixed serialized size in the storage contract.
        # Finish response and deadline checks, including reader cleanup, BEFORE commit.
        response = _response(reader, **_public_row(result, run_id))
    saved = store.save_evaluation(
        db_path,
        run_id,
        row_uid,
        expected_version=expected_version,
        state=state,
        initial_macro=initial_macro,
        initial_submacro=initial_submacro,
        publication=dict(reference),
        author=author,
    )
    response.update({name: saved[name] for name in STATE_SCHEMA.names})
    return response
def operator_options(db_path: Path, root: Path, reference: Mapping | None, run_id: str, found: Mapping | None = None) -> dict:
    """Project only operator choices from the complete, already authorized run."""
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        _population(reader, db_path, reference, run_id)
        return _response(reader, **operators.list_operators(reader, include_sensitive=True))
def bulk_evaluations(
    db_path: Path,
    root: Path,
    reference: Mapping | None,
    run_id: str,
    payload: dict,
    author: str,
    *,
    taxonomy: Taxonomy | Callable[[], Taxonomy] | None = None,
    found: Mapping | None = None,
) -> dict:
    """Prevalidate every occurrence, close the bounded reader, then atomically save the bulk."""
    targets = payload.get("targets")
    if not isinstance(targets, list) or not 1 <= len(targets) <= 100:
        raise EvaluationValidationError("bulk targets must contain 1 to 100 occurrences")
    seen = set()
    for target in targets:
        if not isinstance(target, dict) or set(target) != {"row_uid", "expected_version"}:
            raise EvaluationValidationError("invalid bulk target")
        uid, version = target["row_uid"], target["expected_version"]
        if not isinstance(uid, str) or not uid or uid in seen or type(version) is not int or version < 0:
            raise EvaluationValidationError("invalid or duplicate bulk target")
        seen.add(uid)
    if set(payload) - {"targets", "business_macro", "business_submacro", "reason", "comment_code", "ticket_link", "clear_fields"}:
        raise EvaluationValidationError("unknown bulk field")
    patch: dict[str, Any] = {}
    for name in ("business_macro", "business_submacro"):
        value = payload.get(name)
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
            raise EvaluationValidationError(f"{name} must be a non-blank string of at most 200 characters")
        patch[name] = value
    reason = payload.get("reason")
    if reason is not None:
        if not isinstance(reason, str) or len(reason.strip()) > 2000:
            raise EvaluationValidationError("reason must be a string of at most 2000 characters")
        if reason.strip():
            patch["reason"] = reason
    comment_code = payload.get("comment_code")
    if comment_code is not None:
        if not isinstance(comment_code, str):
            raise EvaluationValidationError("comment_code must be a string")
        patch["comment_code"] = comment_code
    ticket_link = payload.get("ticket_link")
    if ticket_link is not None:
        if not isinstance(ticket_link, str):
            raise EvaluationValidationError("ticket_link must be a string")
        if ticket_link.strip():
            patch["ticket_link"] = ticket_link
    clear_fields = payload.get("clear_fields", [])
    if not isinstance(clear_fields, list) or len(set(clear_fields)) != len(clear_fields) or not set(clear_fields) <= BULK_CLEARABLE_FIELDS:
        raise EvaluationValidationError("clear_fields must list distinct fields among reason and ticket_link")
    for name in clear_fields:
        if name in patch:
            raise EvaluationValidationError(f"{name} cannot be both set and cleared")
        patch[name] = None
    evaluations, rows, conflicts = [], [], []
    with _operation(root, reference, run_id, found) as reader:
        assert reference is not None
        for target in targets:
            reader.check()
            uid, version = target["row_uid"], target["expected_version"]
            line = _target_line(reader, uid)
            current = store.get_evaluation(db_path, run_id, uid)
            _snapshot(current, reference, run_id, uid)
            if version != (current["version"] if current is not None else 0):
                conflicts.append(uid)
                continue
            macro = current["initial_macro"] if current is not None else line["initial_macro"]
            submacro = current["initial_submacro"] if current is not None else line["initial_submacro"]
            state = merge_ccc(current, patch, macro, submacro)
            _check_taxonomy(taxonomy, "ccc", state, macro, submacro)
            evaluations.append({**target, "state": state, "initial_macro": macro, "initial_submacro": submacro})
            row = {
                **line,
                **state,
                "initial_macro": macro,
                "initial_submacro": submacro,
                "version": version + 1,
                "author": author,
                "created_at": current["created_at"] if current is not None else "2000-01-01T00:00:00+00:00",
                "updated_at": "2000-01-01T00:00:00+00:00",
            }
            row["effective_macro"], row["effective_submacro"] = effective_categories(state, macro, submacro)
            row["categories_modified"] = (row["effective_macro"], row["effective_submacro"]) != (macro, submacro)
            rows.append(_public_row(row, run_id))
        if conflicts:
            raise store.BulkEvaluationVersionConflict(conflicts)
        # As in PATCH, response budgets, deadlines and reader cleanup precede commit.
        response = _response(reader, run_id=run_id, rows=rows)
    saved = store.save_evaluations(db_path, run_id, evaluations, publication=dict(reference), author=author)
    for row, record in zip(response["rows"], saved, strict=True):
        row.update({name: record[name] for name in STATE_SCHEMA.names})
    return response

