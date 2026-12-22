"""Draft of the rules page saved as one version: what to store, and what changed since the champion.

The page sends the whole list of rules back. A rule whose content did not change is stored again exactly as it was
(an imported rule keeps the trees of its formulas, a rule keeps the fields it had and no other); only its status
follows the draft. A rule whose content changed is stored as the page sent it.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from pydantic import ValidationError

SUMMARY_KEYS = ("added", "changed", "removed", "enabled", "disabled")


def _content(rule: dict[str, Any]) -> str:
    """What a rule decides, whatever its status and the spelling of its optional fields."""
    from app.api.schemas import CategorizationRule

    try:
        normalized = CategorizationRule.model_validate(rule).model_dump()
    except ValidationError:
        # A stored rule the schema of today refuses is compared as it is: it never equals a rule sent by the page.
        normalized = dict(rule)
    normalized.pop("enabled", None)
    return json.dumps(normalized, sort_keys=True, ensure_ascii=False, default=str)


def plan_save(current: list[dict[str, Any]], proposed: list[dict[str, Any]]) -> dict[str, Any]:
    """`rules`: what the new version stores, in the order of `proposed`. `summary`: rule numbers by kind of change."""
    stored = {rule["rule_id"]: rule for rule in current}
    summary: dict[str, list[int]] = {key: [] for key in SUMMARY_KEYS}
    rules: list[dict[str, Any]] = []
    for rule in proposed:
        rule_id = rule["rule_id"]
        before = stored.get(rule_id)
        if before is None:
            summary["added"].append(rule_id)
            rules.append(copy.deepcopy(rule))
            continue
        enabled = rule.get("enabled", True)
        if enabled != before.get("enabled", True):
            summary["enabled" if enabled else "disabled"].append(rule_id)
        if _content(rule) == _content(before):
            kept = copy.deepcopy(before)
            if enabled != before.get("enabled", True):
                kept["enabled"] = enabled
            rules.append(kept)
        else:
            summary["changed"].append(rule_id)
            rules.append(copy.deepcopy(rule))
    sent = {rule["rule_id"] for rule in proposed}
    summary["removed"] = [rule_id for rule_id in stored if rule_id not in sent]
    return {"rules": rules, "summary": summary}


def changed_count(summary: dict[str, list[int]]) -> int:
    """How many rules the draft touches (a rule edited and disabled counts once)."""
    return len({rule_id for key in SUMMARY_KEYS for rule_id in summary[key]})
