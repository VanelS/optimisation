"""Bounded, synchronous anomaly dossier. The route authorizes the run first.

No current definition is replayed and no business key is used to join occurrences.
Legacy data remains explicitly a processed result, never a controlled input.
"""
import asyncio
import json
import math
import tempfile
import threading
import time
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any
import duckdb
from app import config_control as cc
from app.core.utils_io import confine
from app.domain.audit_queries import AuditQueryBudgetError, AuditQueryIntegrityError, AuditQueryTimeoutError
from app.services import audit_queries
RESPONSE_BYTES = 2 * 1024 * 1024
FIELD_BYTES = 64 * 1024
TIMEOUT_SECONDS = 10
class OccurrenceNotFoundError(ValueError):
    """No processed occurrence for the requested identity and retained rule."""
class OccurrenceAmbiguousError(ValueError):
    """Multiple occurrences cannot be resolved through the disposition identity."""
def _clean(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {str(key): _clean(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(item) for item in value]
    if isinstance(value, str | int | float | bool):
        return value
    if hasattr(value, "item"):
        return _clean(value.item())
    return str(value)
def _check(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise AuditQueryTimeoutError("dossier deadline exceeded")
def _processed_row(path: Path, identity_key: str, rule_name: str, deadline: float) -> dict:
    """Filtered relation in a bounded engine, never a full-run pandas materialization."""
    with (
        tempfile.TemporaryDirectory(prefix="hermes-dossier-") as work,
        duckdb.connect(
            ":memory:",
            config={
                "threads": 1,
                "memory_limit": "128MB",
                "max_temp_directory_size": "64MB",
                "temp_directory": work,
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
            },
        ) as connection,
    ):
        timer = threading.Timer(max(0.001, deadline - time.monotonic()), connection.interrupt)
        timer.daemon = True
        timer.start()
        try:
            relation = connection.from_parquet(str(path))
            if not {cc.COL_IDENTITY_KEY, cc.COL_CONTROL_RULE}.issubset(relation.columns):
                raise AuditQueryIntegrityError("processed identity unavailable")
            relation.create_view("processed")
            cursor = connection.execute(
                'SELECT * FROM processed WHERE "identity_key"=? AND COALESCE("control_rule", \'\')=? LIMIT 2',
                [identity_key, rule_name],
            )
            names = [entry[0] for entry in cursor.description]
            rows = cursor.fetchall()
            _check(deadline)
        except duckdb.InterruptException:
            raise AuditQueryTimeoutError("dossier query interrupted") from None
        except duckdb.OutOfMemoryException:
            raise AuditQueryBudgetError("dossier memory budget exceeded") from None
        except duckdb.Error:
            raise AuditQueryIntegrityError("processed occurrence unavailable") from None
        finally:
            timer.cancel()
            timer.join()
    if not rows:
        raise OccurrenceNotFoundError("occurrence absent")
    if len(rows) != 1:
        raise OccurrenceAmbiguousError("occurrence ambiguous")
    return _clean(dict(zip(names, rows[0], strict=True)))
def _page(value: dict | None, limit: int, offset: int) -> dict:
    page = value or {"items": [], "total": None, "limit": limit, "offset": offset}
    total = page.get("total")
    end = page["offset"] + len(page["items"])
    return {
        **page,
        "next_offset": end if total is not None and end < total else None,
        "complete": total is not None and page["offset"] == 0 and end >= total,
    }
def _location(row: dict, found: dict) -> dict:
    source = row.get(cc.COL_SOURCE_NAME)
    raw_file = (found.get("sources") or {}).get(source)
    file = Path(str(raw_file).replace("\\", "/")).name if raw_file else None
    sheet = row.get(cc.COL_SOURCE_SHEET)
    line = row.get(cc.COL_SOURCE_ROW)
    # An ingestion ordinal or aggregate is not a physical workbook coordinate.
    physical = (
        file
        and Path(file).suffix.lower() in {".xlsx", ".xlsm", ".xlsb", ".xls"}
        and sheet
        and type(line) is int
        and line > 0
        and not row.get(cc.COL_SOURCE_ROWS)
    )
    return {"file": file, "sheet": sheet, "physical_line": line if physical else None}
def build_row_audit_detail(
    root: Path,
    found: dict,
    processed_path: Path,
    identity_key: str,
    rule_name: str,
    *,
    limit: int = 50,
    evaluations_offset: int = 0,
    links_offset: int = 0,
) -> dict:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("dossier requires a synchronous worker")
    deadline = time.monotonic() + TIMEOUT_SECONDS
    root = root.resolve(strict=True)
    processed_path = confine(root, str(processed_path))
    row = _processed_row(processed_path, identity_key, rule_name, deadline)
    fields_row = row
    provenance = "processed_result"
    warnings: list[str] = []
    metrics = found.get("transform_metrics") or {}
    reference = metrics.get("control_trace") or (metrics.get("execution_manifest") or {}).get("control_trace")
    control: dict[str, Any] = {"availability": "unavailable", "reason": "trace_not_retained", "events": [], "rules": []}
    linked_uid = None
    invocation_id = None
    if reference:
        if reference.get("status") != "complete":
            control.update(availability="incomplete", reason="trace_incomplete")
        else:
            from app.services.control_trace import read_control_trace
            try:
                transformed = found.get("transformed_path")
                trace = read_control_trace(
                    root,
                    reference,
                    found["run_id"],
                    identity_key,
                    row[cc.COL_CONTROL_RULE],
                    processed_path,
                    confine(root, transformed) if transformed else None,
                    deadline=deadline,
                )
                _check(deadline)
                control.update(availability="available", reason=None, events=trace["events"], rules=trace["rules"])
                if trace.get("controlled_input") is not None:
                    fields_row = trace["controlled_input"]
                    provenance = "controlled_input"
                linked_uid = trace["record"].get("categorization_row_uid")
                invocation_id = trace["record"].get("categorization_invocation_id")
            except (ValueError, OSError, KeyError, TypeError):
                control.update(availability="incomplete", reason="trace_integrity_unavailable")
                warnings.append("control_trace_unavailable")
    categorization: dict[str, Any] = {
        "availability": "unlinked",
        "reason": "occurrence_link_unavailable",
        "stages": [],
        "evaluations": _page(None, limit, evaluations_offset),
        "links": _page(None, limit, links_offset),
        "result": None,
        "final_proofs": [],
    }
    if linked_uid:
        try:
            category = audit_queries.dossier_categorisation(
                root,
                metrics.get("audit_publication"),
                linked_uid,
                invocation_id=invocation_id,
                limit=limit,
                offset=evaluations_offset,
                links_offset=links_offset,
                deadline=deadline,
            )
            categorization.update(
                availability=category["availability"],
                reason=category.get("reason"),
                stages=category.get("stages", []),
                evaluations=_page(category.get("evaluations"), limit, evaluations_offset),
                links=_page(category.get("links"), limit, links_offset),
                result=category.get("result"),
                final_proofs=[{"dimension": key, **value} for key, value in category.get("final_proofs", {}).items()],
            )
        except audit_queries.AuditQueryError:
            categorization.update(availability="incomplete", reason="categorization_evidence_unavailable")
            warnings.append("categorization_evidence_unavailable")
    fields = []
    fields_complete = True
    for name, value in fields_row.items():
        value = _clean(value)
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode()) > FIELD_BYTES:
            value = None
            fields_complete = False
            warnings.append(f"field_budget_exceeded:{name}")
        fields.append({"name": str(name), "value": value})
    response = _clean(
        {
            "run_id": found["run_id"],
            "identity": {"identity_key": identity_key, "business_key": fields_row.get("Key"), "row_uid": linked_uid},
            "location": _location(fields_row, found),
            "fields": fields,
            "fields_provenance": provenance,
            "fields_complete": fields_complete,
            "categorization": categorization,
            "control": control,
            "finding": {
                "status": row.get(cc.COL_CONTROL_STATUS),
                "rule_name": row.get(cc.COL_CONTROL_RULE),
                "detail": row.get(cc.COL_CONTROL_DETAIL),
            },
            "warnings": warnings,
        }
    )
    _check(deadline)
    if len(json.dumps(response, ensure_ascii=False, allow_nan=False).encode()) > RESPONSE_BYTES:
        raise AuditQueryBudgetError("dossier response budget exceeded")
    return response

