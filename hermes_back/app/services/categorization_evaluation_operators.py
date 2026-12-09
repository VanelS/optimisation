"""Narrow sensitive operator projection for already authorized evaluation runs.

Callers opt in only after authorizing the run, as for the sensitive audit dossier.
This does not expand captured generic searchable columns or chatbot permissions.
All queries execute in the owning synchronous audit worker and retain its budgets.
"""
from typing import Any
from app.domain.audit_queries import AuditQueryBudgetError, AuditQueryInputError
from app.main_pipeline_control.step1_data_ingestion.column_aliases import COLUMN_ALIASES_FR_TO_EN
def projection_sql(*, include_sensitive: bool = False, run_outputs: bool = False) -> str:
    """SELECT expressions for ``ligne_donnee l``; never return the original JSON.

    Only documented field names and their explicit ingestion aliases are used.
    Case and surrounding whitespace are normalized, without fuzzy matching.
    Conflicting nonempty values remain unavailable, not an arbitrary first match.
    In run_outputs mode the view already carries the normalized ``operator_id`` / ``operator_name`` columns.
    """
    if type(include_sensitive) is not bool or type(run_outputs) is not bool:
        raise AuditQueryInputError("sensitive projection requires a boolean")
    if not include_sensitive:
        return "NULL::VARCHAR AS operator_id,NULL::VARCHAR AS operator_name"
    if run_outputs:
        return "l.operator_id AS operator_id,l.operator_name AS operator_name"
    expressions = []
    for field, output in (("Operator_ID", "operator_id"), ("Operator_Name", "operator_name")):
        aliases = [field, *(alias for alias, target in COLUMN_ALIASES_FR_TO_EN.items() if target == field)]
        # These literals come only from the versioned ingestion whitelist, never input.
        literals = ",".join("'" + alias.lower().replace("'", "''") + "'" for alias in aliases)
        value = "nullif(regexp_replace(json_extract_string(j.value,'$.value'),'^\\s+|\\s+$','','g'),'')"
        if field == "Operator_ID":
            value = f"lower({value})"
        expressions.append(
            f"""(SELECT CASE WHEN count(DISTINCT v)=1 THEN min(v) END FROM (
                SELECT {value} AS v FROM json_each(l.valeurs_originales_json) j
                WHERE json_type(l.valeurs_originales_json)='ARRAY'
                AND json_type(j.value,'$.name')='VARCHAR'
                AND lower(regexp_replace(json_extract_string(j.value,'$.name'),'^\\s+|\\s+$','','g')) IN ({literals})
                AND json_type(j.value,'$.value')='VARCHAR'
            ) operator_values) AS {output}"""
        )
    return ",".join(expressions)
def resolve_my_operator_id(current_user: Any = None) -> str | None:
    """No verified SSO operator-id contract exists; even extra claims are untrusted.

    Do not equate source operators with evaluation authors, subjects, names or
    emails. A future explicit, validated identity contract needs its own change.
    """
    return None
def operator_filter(
    *,
    operator_id: str | None = None,
    my_lines: bool = False,
    current_user: Any = None,
    include_sensitive: bool = False,
) -> tuple[str, list[str]]:
    """Bound WHERE predicate on the projected population; unavailable mine is 422.

    ``AuditQueryInputError`` is already the audit invalid-input/HTTP 422 contract.
    The caller preserves its code in the evaluation endpoint error handler.
    """
    if type(my_lines) is not bool or type(include_sensitive) is not bool:
        raise AuditQueryInputError("invalid operator filters")
    if my_lines:
        raise AuditQueryInputError("categorization_evaluation.my_operator_unavailable")
    if operator_id is None:
        return "true", []
    if not isinstance(operator_id, str) or not operator_id.strip():
        raise AuditQueryInputError("invalid operator identifier")
    if not include_sensitive:
        raise AuditQueryInputError("operator filter requires sensitive projection authorization")
    return "operator_id=?", [operator_id.strip().lower()]
def list_operators(reader: Any, *, include_sensitive: bool = False, current_user: Any = None) -> dict:
    """One grouped query on the unfiltered, admitted ``evaluation_population``.

    Caller creates the population with the matching sensitive projection first.
    Do not truncate silently: a too-large selector fails with the audit budget.
    Conflicting names for one identifier remain null rather than invent a label.
    """
    if type(include_sensitive) is not bool:
        raise AuditQueryInputError("sensitive projection requires a boolean")
    if not include_sensitive:
        return {"operators": [], "my_operator_id": None}
    rows = reader.rows(
        """SELECT operator_id,
        CASE WHEN count(DISTINCT operator_name)=1 THEN min(operator_name) END AS operator_name
        FROM evaluation_population WHERE operator_id IS NOT NULL
        GROUP BY operator_id ORDER BY operator_id LIMIT ?""",
        [reader.limits.page_rows + 1],
    )
    if len(rows) > reader.limits.page_rows:
        raise AuditQueryBudgetError("operator selector exceeds audit row budget")
    return {"operators": rows, "my_operator_id": resolve_my_operator_id(current_user)}

