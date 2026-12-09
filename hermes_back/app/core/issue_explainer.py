"""Bounded, optional explanations of structured OD failures."""
from __future__ import annotations
import json
import logging
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import BoundedSemaphore
from typing import Any, Literal
from langchain_core.messages import HumanMessage, SystemMessage
from app.core.data_issues import PERSONAL_DATA_SOURCES, DataIssue, IssueCode, issues_from_exception
from app.core.error_reformulator import REFORMULATION_MODEL
from app.core.issue_templates import render_issue
from app.core.llm import build_chat_model
from app.core.prompts import load_prompts
from app.core.utils_io import now_iso
logger = logging.getLogger(__name__)
_IN_FLIGHT = BoundedSemaphore(2)
_QUOTED = re.compile(r'"([^"\n]+)"|«\s*([^»\n]+?)\s*»')
_CONTEXT = "contrôle OD : validation des données"
_COUNT_KEYS = frozenset({"n_rows_full_data", "n_rows_after_business_filter", "n_synthesis_entities"})
@dataclass(frozen=True)
class ExplainedReport:
    status: Literal["llm", "template"]
    summary: str
    messages: list[str]
def _valid_text(value: Any, allowed: set[str]) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= 600
        and all((double or french).strip() in allowed for double, french in _QUOTED.findall(value))
    )
def _invoke(facts: list[dict[str, Any]], timeout_s: float) -> Any:
    prompts = load_prompts("issue_explanation")
    model = build_chat_model(
        model_name=REFORMULATION_MODEL,
        temperature=0.0,
        request_timeout=timeout_s,
        token_timeout=timeout_s,
        max_attempts=1,
        max_tokens=2048,
    )
    response = model.invoke(
        [
            SystemMessage(content=prompts.render("system")),
            HumanMessage(content=prompts.render("user", context_hint=_CONTEXT, facts_json=json.dumps(facts, ensure_ascii=False))),
        ]
    )
    return response.content
def explain_issues(issues: list[DataIssue], *, context_hint: str, timeout_s: float = 8.0) -> ExplainedReport:
    """Use only aggregate facts; caller context is deliberately never transmitted.
    Timed-out calls retain their capacity slot until the supplier actually exits.
    Never wait for executor shutdown: Python cannot interrupt a running thread.
    """
    messages = [render_issue(issue) for issue in issues]
    summary = (
        messages[0][:600] if len(messages) == 1 else f"{len(messages)} problèmes empêchent le contrôle OD. Vérifiez les fichiers concernés."
    )
    fallback = ExplainedReport("template", summary, messages)
    if (
        not issues
        or any(issue.code in {IssueCode.UNKNOWN, IssueCode.RESOURCE_LIMIT} for issue in issues)
        or os.getenv("HERMES_ISSUE_LLM_ENABLED", "true").strip().lower() in {"false", "0", "no", "off"}
    ):
        return fallback
    pool = None
    acquired = False
    submitted = False
    try:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            return fallback
        facts = [issue.llm_facts() for issue in issues]
        for fact in facts:
            # Context is extensible: accept only the known aggregate counters.
            fact["context"] = {
                key: value for key, value in fact["context"].items() if key in _COUNT_KEYS and type(value) is int and value >= 0
            }
            if fact["source"] in PERSONAL_DATA_SOURCES:
                fact["examples"] = []
        acquired = _IN_FLIGHT.acquire(blocking=False)
        if not acquired:
            logger.warning("OD issue explanation capacity unavailable; templates retained")
            return fallback
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="od-issue")
        future = pool.submit(_invoke, facts, timeout_s)
        submitted = True
        future.add_done_callback(lambda _, slots=_IN_FLIGHT: slots.release())
        raw = future.result(timeout=timeout_s)
        if not isinstance(raw, str) or len(raw) > 100_000:
            raise ValueError("Invalid response size")
        result = json.loads(raw)
        if not isinstance(result, dict) or set(result) != {"summary", "issues"}:
            raise ValueError("Invalid report shape")
        entries = result["issues"]
        if not isinstance(entries, list) or len(entries) != len(issues):
            raise ValueError("Invalid issue coverage")
        indexed: dict[int, str] = {}
        allowed_all: set[str] = set()
        partial = False
        for fact in facts:
            allowed_all.update(fact["columns"])
            if fact["source"]:
                allowed_all.add(fact["source"])
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"index", "message"}:
                raise ValueError("Invalid issue shape")
            index = entry["index"]
            if type(index) is not int or not 0 <= index < len(issues) or index in indexed:
                raise ValueError("Invalid issue index")
            text = entry["message"]
            if not isinstance(text, str) or not text.strip() or len(text) > 600:
                raise ValueError("Invalid message")
            fact = facts[index]
            allowed = set(fact["columns"])
            if fact["source"]:
                allowed.add(fact["source"])
            if not _valid_text(text, allowed):
                indexed[index] = messages[index]
                partial = True
            else:
                indexed[index] = text.strip()
        if not _valid_text(result["summary"], allowed_all):
            raise ValueError("Invalid summary")
        if partial:
            logger.warning("OD issue explanation contains unsupported identifiers; templates retained")
        return ExplainedReport(
            "template" if partial else "llm", summary if partial else result["summary"].strip(), [indexed[i] for i in range(len(issues))]
        )
    except Exception:
        # Exception text and traceback may contain supplier payloads or raw PII.
        logger.warning(
            "OD issue explanation unavailable; templates retained", exc_info=(RuntimeError, RuntimeError("Explanation unavailable"), None)
        )
        return fallback
    finally:
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        if acquired and not submitted:
            _IN_FLIGHT.release()
def build_failure_report(error: BaseException, *, run_id: str, control_id: str) -> dict[str, Any]:
    """Keep technical details local; report failure must not prevent persistence."""
    issues = issues_from_exception(error)
    try:
        explained = explain_issues(issues, context_hint=_CONTEXT)
    except Exception:
        logger.warning("OD failure explanation unavailable", exc_info=(RuntimeError, RuntimeError("Explanation unavailable"), None))
        messages = [render_issue(issue) for issue in issues]
        explained = ExplainedReport("template", "Le contrôle OD ne peut pas aboutir. Vérifiez les problèmes indiqués.", messages)
    return {
        "schema_version": 1,
        "status": explained.status,
        "summary": explained.summary,
        "run_id": run_id,
        "issues": [
            {
                "code": issue.code.value,
                "source": issue.source,
                "columns": list(issue.columns),
                "count": issue.count,
                "concerned_keys": list(issue.concerned_keys),
                "key_conflicts": {key: list(columns) for key, columns in issue.key_conflicts.items()},
                "user_message": message,
                "technical_message": issue.technical_message,
                "node": issue.node,
            }
            for issue, message in zip(issues, explained.messages, strict=True)
        ],
        "generated_at": now_iso(),
    }

