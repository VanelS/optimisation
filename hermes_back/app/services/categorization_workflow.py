"""CC&C / DATR workflow over the business categorization evaluations.

CC&C is the only profile that modifies; DATR validates, keeps the application proposal or returns the row; a closed
analysis is frozen until an administrator reopens it. Authorization stays in the routes: this module applies the
rules to already authorized callers and keeps workflow state separate from the versioned evaluation.
"""
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from app.core import categorization_evaluations as evaluation_store
from app.core import categorization_workflow as store
from app.core.utils_io import now_iso
from app.domain.audit_queries import AuditQueryInputError
WORKFLOW_FIELDS = ("workflow_state", "decision", "decided_by_name", "decided_at", "author_name")
class AnalysisClosed(ValueError):
    """The analysis is closed: no evaluation may change."""
class ProfileRequired(PermissionError):
    """The caller lacks the business profile this action requires."""
    def __init__(self, profile: str):
        super().__init__(profile)
        self.profile = profile
class OpenRowsRemain(ValueError):
    """Closure refused: some rows are not yet validated."""
    def __init__(self, pending: int):
        super().__init__(str(pending))
        self.pending = pending
def has_profile(user: Any, profile: str) -> bool:
    profiles = user.get("profiles") if isinstance(user, Mapping) else getattr(user, "profiles", None)
    return profile in tuple(profiles or ())
def require_profile(user: Any, profile: str) -> None:
    if not has_profile(user, profile):
        raise ProfileRequired(profile)
def resolve_write_role(user: Any, as_profile: str | None = None) -> str:
    """Role of a PATCH: the caller's single profile, or the explicit as_profile of a two-profile caller."""
    if as_profile is not None:
        require_profile(user, as_profile)
        return as_profile
    held = [profile for profile in ("ccc", "datr") if has_profile(user, profile)]
    if len(held) == 1:
        return held[0]
    raise ProfileRequired("ccc" if not held else "as_profile")
def is_super_user(user: Any) -> bool:
    role = user.get("role") if isinstance(user, Mapping) else getattr(user, "role", None)
    return getattr(role, "value", role) == "admin"
def _name(user: Any) -> str | None:
    return user.get("name") if isinstance(user, Mapping) else getattr(user, "name", None)
def ensure_open(db_path: Path, run_id: str) -> None:
    if store.is_closed(db_path, run_id):
        raise AnalysisClosed(run_id)
def public_state(evaluation: Mapping[str, Any] | None, workflow: Mapping[str, Any] | None) -> dict[str, Any]:
    """Workflow fields of one row; a pre-workflow saved correction counts as proposed by CC&C."""
    if workflow is not None:
        return {name: workflow.get(name) for name in WORKFLOW_FIELDS}
    proposed = bool(evaluation and (evaluation.get("business_macro") or evaluation.get("business_submacro")))
    state = {name: None for name in WORKFLOW_FIELDS}
    state["workflow_state"] = "proposee_ccc" if proposed else "a_traiter"
    return state
def after_ccc_write(db_path: Path, run_id: str, saved: list[Mapping[str, Any]], user: Any) -> None:
    """Record CC&C proposals for the saved rows that carry a business correction."""
    name = _name(user)
    sub = user.get("sub") if hasattr(user, "get") else getattr(user, "sub", "")
    email = user.get("email") if hasattr(user, "get") else getattr(user, "email", None)
    rows, details = [], {}
    for record in saved:
        uid = record["row_uid"]
        rows.append(uid)
        details[uid] = {
            "version": record.get("version"),
            "business_macro": record.get("business_macro"),
            "business_submacro": record.get("business_submacro"),
            "reason": record.get("reason"),
            "status": record.get("status"),
            "email": email if isinstance(email, str) and email.strip() else None,
        }
    if rows:
        store.mark_proposed(db_path, run_id, rows, str(sub), name, details)
def ccc_proposer_email(db_path: Path, run_id: str, row_uid: str) -> str | None:
    """Email of the latest CC&C proposal of one row; None for proposals recorded before the email was kept."""
    for event in reversed(store.list_events(db_path, run_id, row_uid)):
        if event["kind"] == "proposition_ccc":
            email = event["detail"].get("email")
            return email if isinstance(email, str) and email else None
    return None
def with_ccc_proposer(db_path: Path, run_id: str, row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "ccc_author_email": ccc_proposer_email(db_path, run_id, row["row_uid"])}
def after_datr_validation(db_path: Path, run_id: str, saved: Mapping[str, Any], user: Any) -> None:
    """A DATR save with the accepted status marks the row validated in the workflow, with the DATR decision."""
    store.mark_validated(db_path, run_id, saved["row_uid"], str(user.get("sub")), _name(user), "datr", {"version": saved.get("version")})
def _decision_state(decision: str, saved: Mapping[str, Any] | None, initial: tuple[str | None, str | None], actor: str, now: str) -> dict:
    """Complete evaluation state after a DATR decision: validated with its final values, or reopened (status new)."""
    saved = saved or {}
    state = {field: saved.get(field) for field in evaluation_store.STATE_FIELDS}
    state["status"] = saved.get("status") or "new"
    if decision == "return":
        state["status"] = "new"
        return state
    if decision == "ccc":
        macro = saved.get("business_macro") or initial[0]
        submacro = saved.get("business_submacro") or initial[1]
        comment = saved.get("reason")
    else:
        macro = saved.get("datr_macro") or initial[0]
        submacro = saved.get("datr_submacro") or initial[1]
        comment = saved.get("datr_reason")
    state.update(status="accepted", final_macro=macro, final_submacro=submacro, final_comment=comment, validated_by=actor, validated_at=now)
    return state
def _blocked(decision: str, saved: Mapping[str, Any] | None, actor: str) -> bool:
    """Evaluation-status rules: nothing on a validated row, and a CC&C validation needs a proposal.

    A DATR user may validate a proposal they wrote themselves (business decision): `actor` is kept for the signature only.
    """
    del actor
    status = (saved or {}).get("status") or "new"
    if decision == "return":
        return status != "to_follow"
    if status == "accepted":
        return True
    return decision == "ccc" and status != "to_follow"
def decide(
    db_path: Path,
    run_id: str,
    user: Any,
    row_uids: list[str],
    decision: str,
    reason: str | None,
    initials: Mapping[str, tuple[str | None, str | None]] | None = None,
    publication: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate (ccc, app) or reopen (return) rows through the evaluation status, then record the workflow event.

    `initials` carries the automatic categories of the targeted rows: a row never saved still gets its final values.
    """
    require_profile(user, "datr")
    ensure_open(db_path, run_id)
    if decision == "return" and not (reason and reason.strip()):
        raise AuditQueryInputError("a reason is required to return a row to CC&C")
    sub = str(user.get("sub"))
    initials = initials or {}
    saved = {uid: evaluation_store.get_evaluation(db_path, run_id, uid) for uid in row_uids}
    blocked = [uid for uid in row_uids if _blocked(decision, saved[uid], sub)]
    if blocked:
        raise store.WorkflowConflict(json.dumps(blocked))
    now = now_iso()
    states = {}
    for uid in row_uids:
        initial = (saved[uid]["initial_macro"], saved[uid]["initial_submacro"]) if saved[uid] else initials.get(uid, (None, None))
        states[uid] = {**_decision_state(decision, saved[uid], initial, sub, now), "_initial": initial}
    evaluation_store.decide_rows(db_path, run_id, states, saved, publication=dict(publication or {}), author=sub)
    store.decide(db_path, run_id, row_uids, decision, sub, _name(user), reason, {}, frozenset(row_uids), enforce=False)
    return {"run_id": run_id, "row_uids": row_uids, "decision": decision}
def progress(db_path: Path, run_id: str, total_rows: int) -> dict[str, int]:
    """Counts from the evaluation status; the workflow tables only tell proposed rows apart and are never double counted."""
    evaluations = evaluation_store.list_evaluations(db_path, run_id)
    validated = sum(1 for record in evaluations if record["status"] == "accepted")
    proposed = sum(1 for record in evaluations if record["status"] == "to_follow")
    return {
        "total_count": total_rows,
        "validated_count": validated,
        "proposed_count": proposed,
        "pending_count": max(0, total_rows - validated),
    }
def analysis_view(db_path: Path, run_id: str, total_rows: int) -> dict[str, Any]:
    return {**store.get_analysis(db_path, run_id), **progress(db_path, run_id, total_rows)}
def close(db_path: Path, run_id: str, user: Any, total_rows: int) -> dict[str, Any]:
    require_profile(user, "datr")
    ensure_open(db_path, run_id)
    stats = progress(db_path, run_id, total_rows)
    if stats["pending_count"]:
        raise OpenRowsRemain(stats["pending_count"])
    store.close_analysis(db_path, run_id, str(user.get("sub")), _name(user))
    return analysis_view(db_path, run_id, total_rows)
def reopen(db_path: Path, run_id: str, user: Any, reason: str, total_rows: int) -> dict[str, Any]:
    if not is_super_user(user):
        raise ProfileRequired("admin")
    if not reason or not reason.strip():
        raise AuditQueryInputError("a reason is required to reopen an analysis")
    if not store.is_closed(db_path, run_id):
        raise AuditQueryInputError("the analysis is not closed")
    store.reopen_analysis(db_path, run_id, str(user.get("sub")), _name(user), reason.strip())
    return analysis_view(db_path, run_id, total_rows)
def revisions(db_path: Path, run_id: str, row_uid: str) -> list[dict[str, Any]]:
    """Evaluation snapshots with the acting profile, then the workflow events, oldest first."""
    from app.core import database
    database.initialize_raw_db(db_path)
    rows = database.fetch_all(
        db_path,
        "SELECT version,state_json,author,created_at FROM categorization_evaluation_revisions WHERE run_id=? AND row_uid=? ORDER BY version",
        (run_id, row_uid),
    )
    import json
    snapshots = []
    for row in rows:
        state = json.loads(row["state_json"])
        snapshots.append(
            {
                "kind": "revision",
                "version": row["version"],
                "actor": row["author"],
                "at": row["created_at"],
                "business_macro": state.get("business_macro"),
                "business_submacro": state.get("business_submacro"),
                "reason": state.get("reason"),
                "status": state.get("status"),
            }
        )
    events = [
        {
            "kind": event["kind"],
            "actor": event["actor"],
            "actor_name": event["actor_name"],
            "actor_profile": event["actor_profile"],
            "at": event["created_at"],
            "detail": event["detail"],
        }
        for event in store.list_events(db_path, run_id, row_uid)
    ]
    return sorted([*snapshots, *events], key=lambda item: item["at"])
def population_total(db_path: Path, root: Path, reference: Mapping | None, run_id: str, found: Mapping | None = None) -> int:
    """Number of evaluable writings of the run, from the same population the evaluation summary counts."""
    from app.services import categorization_evaluations as evaluations
    return int(evaluations.summary(db_path, root, reference, run_id, found)["total"])
def row_workflow(db_path: Path, run_id: str, row_uid: str) -> dict[str, Any]:
    evaluation = evaluation_store.get_evaluation(db_path, run_id, row_uid)
    return {"run_id": run_id, "row_uid": row_uid, **public_state(evaluation, store.get_state(db_path, run_id, row_uid))}
def import_marker(db_path: Path, run_id: str) -> dict[str, int]:
    """Versions of the run's evaluations before an Excel commit, to find the rows the commit changed."""
    return {record["row_uid"]: record["version"] for record in evaluation_store.list_evaluations(db_path, run_id)}
def after_excel_import(db_path: Path, run_id: str, user: Any, before: Mapping[str, int]) -> None:
    changed = [
        record for record in evaluation_store.list_evaluations(db_path, run_id) if record["version"] != before.get(record["row_uid"], 0)
    ]
    after_ccc_write(db_path, run_id, changed, user)

