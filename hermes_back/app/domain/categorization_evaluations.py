"""Pure business rules, independent of API, persistence and automated judgments."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final

COMMENTS: Final[Mapping[str, str]] = MappingProxyType({"book_1_vs_book_2": "book 1 vs book 2"})
TICKET_LINK_MAXIMUM: Final = 2000
EXTENDED_FIELDS: Final = (
    "datr_macro",
    "datr_submacro",
    "datr_reason",
    "datr_comment_code",
    "datr_author",
    "datr_updated_at",
    "ticket_link",
    "final_macro",
    "final_submacro",
    "final_comment",
    "validated_by",
    "validated_at",
    "datr_ticket_link",
)


class EvaluationValidationError(ValueError):
    """The complete merged business state violates an evaluation invariant."""


def _normalize_text(value: Any, field: str, maximum: int, *, blank_as_none: bool = False) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EvaluationValidationError(f"{field} must be a string or null")
    value = value.strip()
    if not value:
        if blank_as_none:
            return None
        raise EvaluationValidationError(f"{field} must not be blank")
    if len(value) > maximum:
        raise EvaluationValidationError(f"{field} must not exceed {maximum} characters")
    return value


def effective_categories(
    state: dict[str, Any] | None, initial_macro: str | None, initial_submacro: str | None
) -> tuple[str | None, str | None]:
    """Final pair once accepted, otherwise business, then DATR, then initial values; null never removes an initial category."""
    state = state or {}
    if state.get("status") == "accepted" and state.get("final_macro") is not None:
        return state["final_macro"], state.get("final_submacro")
    macro = _normalize_text(state.get("business_macro"), "business_macro", 200)
    submacro = _normalize_text(state.get("business_submacro"), "business_submacro", 200)
    if macro is None:
        macro = _normalize_text(state.get("datr_macro"), "datr_macro", 200)
    if submacro is None:
        submacro = _normalize_text(state.get("datr_submacro"), "datr_submacro", 200)
    return (macro if macro is not None else initial_macro, submacro if submacro is not None else initial_submacro)


def categories_modified(state: dict[str, Any] | None, initial_macro: str | None, initial_submacro: str | None) -> bool:
    """Judgment, reason and comment do not contribute to category changes."""
    return effective_categories(state, initial_macro, initial_submacro) != (initial_macro, initial_submacro)


def merge_evaluation(
    current: dict[str, Any] | None, patch: dict[str, Any], initial_macro: str | None, initial_submacro: str | None
) -> dict[str, Any]:
    """Merge only business fields and validate before any persistence operation."""
    state: dict[str, Any] = {
        "status": "new",
        "business_macro": None,
        "business_submacro": None,
        "reason": None,
        "comment_code": None,
    }
    for field in state:
        if current is not None and field in current:
            state[field] = current[field]
        if field in patch:
            state[field] = patch[field]

    if state["status"] not in ("new", "accepted", "rejected", "to_follow"):
        raise EvaluationValidationError("status must be new, accepted, rejected or to_follow")
    for field in ("business_macro", "business_submacro"):
        state[field] = _normalize_text(state[field], field, 200)
    state["reason"] = _normalize_text(state["reason"], "reason", 2000, blank_as_none=True)
    comment = state["comment_code"]
    if comment is not None and (not isinstance(comment, str)):
        raise EvaluationValidationError("Unknown comment_code")
    if state["status"] in ("rejected", "to_follow") and state["reason"] is None:
        raise EvaluationValidationError("A non-blank reason is required for rejected and to_follow")

    macro, submacro = effective_categories(state, initial_macro, initial_submacro)
    previous_macro, _ = effective_categories(current, initial_macro, initial_submacro)
    if macro != previous_macro and "business_submacro" not in patch:
        raise EvaluationValidationError("Changing the effective macro requires an explicit business_submacro")
    if macro is None and submacro is not None:
        raise EvaluationValidationError("An effective submacro requires an effective macro")
    return state


def _base_state(current: dict[str, Any] | None) -> dict[str, Any]:
    state: dict[str, Any] = {
        "status": "new",
        "business_macro": None,
        "business_submacro": None,
        "reason": None,
        "comment_code": None,
        **dict.fromkeys(EXTENDED_FIELDS),
    }
    for field in state:
        if current is not None and field in current:
            state[field] = current[field]
    return state


def _check_comment(comment: Any) -> None:
    if comment is not None and (not isinstance(comment, str)):
        raise EvaluationValidationError("Unknown comment_code")


def _ticket_link(value: Any) -> str | None:
    link = _normalize_text(value, "ticket_link", TICKET_LINK_MAXIMUM, blank_as_none=True)
    if link is not None and any(ord(char) < 32 or ord(char) == 127 for char in link):
        raise EvaluationValidationError("ticket_link must be plain text")
    return link


def merge_ccc(
    current: dict[str, Any] | None, patch: dict[str, Any], initial_macro: str | None, initial_submacro: str | None
) -> dict[str, Any]:
    """CC&C proposal: business pair, its comment, standard comment and optional ticket link; status forced to to_follow."""
    state = _base_state(current)
    if state["status"] == "accepted":
        raise EvaluationValidationError("An accepted evaluation is frozen")
    if patch.get("status") not in (None, "to_follow"):
        raise EvaluationValidationError("CC&C cannot set a status")
    for field in ("business_macro", "business_submacro", "reason", "comment_code"):
        if field in patch:
            state[field] = patch[field]
    if "ticket_link" in patch:
        state["ticket_link"] = _ticket_link(patch["ticket_link"])
    for field in ("business_macro", "business_submacro"):
        state[field] = _normalize_text(state[field], field, 200)
    state["reason"] = _normalize_text(state["reason"], "reason", 2000, blank_as_none=True)
    _check_comment(state["comment_code"])
    state["status"] = "to_follow"
    macro, submacro = effective_categories(state, initial_macro, initial_submacro)
    previous_macro, _ = effective_categories(current, initial_macro, initial_submacro)
    if macro != previous_macro and "business_submacro" not in patch:
        raise EvaluationValidationError("Changing the effective macro requires an explicit business_submacro")
    if macro is None and submacro is not None:
        raise EvaluationValidationError("An effective submacro requires an effective macro")
    return state


def merge_datr(
    current: dict[str, Any] | None, patch: dict[str, Any], initial_macro: str | None, initial_submacro: str | None, *, author: str, now: str
) -> dict[str, Any]:
    """DATR proposal or validation: new/accepted (or an unchanged to_follow) fill the DATR box, accepted also the final values."""
    state = _base_state(current)
    previous = state["status"]
    if previous == "accepted":
        raise EvaluationValidationError("An accepted evaluation is frozen")
    status = patch.get("status", previous)
    if status not in ("new", "accepted", "to_follow"):
        raise EvaluationValidationError("status must be new or accepted")
    if status == "to_follow" and previous != "to_follow":
        raise EvaluationValidationError("DATR cannot set to_follow")
    if "comment_code" in patch:
        _check_comment(patch["comment_code"])
    state["status"] = status
    # The DATR ticket has its own column: it never overwrites the one the CC&C proposal cites.
    if "ticket_link" in patch:
        state["datr_ticket_link"] = _ticket_link(patch["ticket_link"])
    reference_macro, reference_submacro = effective_categories(state, initial_macro, initial_submacro)
    macro = _normalize_text(patch["macro"], "macro", 200) if "macro" in patch else reference_macro
    submacro = _normalize_text(patch["submacro"], "submacro", 200) if "submacro" in patch else reference_submacro
    if "macro" in patch and "submacro" not in patch and macro != reference_macro:
        raise EvaluationValidationError("Changing the macro requires an explicit submacro")
    if macro is None and submacro is not None:
        raise EvaluationValidationError("A submacro requires a macro")
    reason = _normalize_text(patch["reason"], "reason", 2000, blank_as_none=True) if "reason" in patch else state["datr_reason"]
    comment = patch["comment_code"] if "comment_code" in patch else state["datr_comment_code"]
    if status == "accepted":
        if macro is None or submacro is None:
            raise EvaluationValidationError("accepted requires a macro and a submacro")
        state.update(final_macro=macro, final_submacro=submacro, final_comment=reason, validated_by=author, validated_at=now)
    state.update(
        datr_macro=macro, datr_submacro=submacro, datr_reason=reason, datr_comment_code=comment, datr_author=author, datr_updated_at=now
    )
    return state

