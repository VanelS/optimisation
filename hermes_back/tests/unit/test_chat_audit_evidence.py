"""Audit chat evidence: persisted with the answer, then paged back from the verified publication."""

import datetime as dt
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import ai_sql
from app.models.chat_conversation import ChatMessage
from app.schemas.ai import ChatRequestV2
from app.services.ai.audit_chat_service import AuditChatText

CONV_ID = str(uuid.uuid4())
DIGEST = "a" * 64
DETAILS = {
    "version": "audit-chat-evidence@1",
    "preuves": [
        {
            "scope": "result",
            "tool": "parcours_ligne",
            "execution_id": "run-1",
            "publication": DIGEST,
            "facts": {"row_uid": "row-1", "parcours": {"version": "audit-row-journey@1", "row_uid": "row-1"}, "statut": "ok"},
        },
        {"scope": "evidence", "tool": "parcours_ligne", "execution_id": "run-1", "publication": DIGEST, "facts": {"etape_id": "s1"}},
    ],
}


def _message(role: str, content: str, sequence: int, details: dict | None = None) -> ChatMessage:
    message = ChatMessage(
        id=str(uuid.uuid4()),
        conversation_id=CONV_ID,
        sequence=sequence,
        role=role,
        content=content,
        model="gpt-5.6-sol" if role == "assistant" else None,
        created_at=dt.datetime.now(dt.UTC),
    )
    if details is not None:
        message.audit_details_json = ai_sql.json.dumps(details)
    return message


@pytest.fixture
def conversation(monkeypatch):
    conv = SimpleNamespace(id=CONV_ID, run_id="run-1", control_id="manual_entries_categorization", can_send_reason=None)
    monkeypatch.setattr(ai_sql.chat_history_store, "get_conversation", lambda *a, **k: conv)
    monkeypatch.setattr(ai_sql, "_authorize_chat_history", lambda *a, **k: None)
    monkeypatch.setattr(
        ai_sql, "_authorize_chat_run", lambda ctx, run_id, scope: {"run_id": run_id, "control_id": "manual_entries_categorization"}
    )
    return conv


def test_audit_answer_persists_its_evidence(conversation, monkeypatch):
    captured = {}

    def add_turn(db, **kwargs):
        captured.update(kwargs)
        return _message("user", kwargs["user_content"], 0), _message(
            "assistant", kwargs["assistant_content"], 1, kwargs.get("audit_details")
        )

    monkeypatch.setattr(ai_sql.chat_history_store, "get_history_for_llm", lambda *a, **k: [])
    monkeypatch.setattr(ai_sql.chat_history_store, "add_turn", add_turn)
    monkeypatch.setattr(ai_sql, "_audit_chat_answer", lambda *a: AuditChatText("[p1: preuve]", DETAILS))
    body = ChatRequestV2(conversation_id=CONV_ID, model="gpt-5.6-sol", context="c", question="q", mode="audit")

    response = ai_sql.chat_with_persistence(body, db=None, current_user={"sub": "u1"}, ctx=None, scope=None)

    assert captured["audit_details"] == DETAILS
    assert response.assistant_message.audit_details == DETAILS


@pytest.fixture
def evidence(conversation, monkeypatch):
    message = _message("assistant", "[p1: preuve]", 1, DETAILS)
    monkeypatch.setattr(ai_sql.chat_history_store, "get_messages", lambda *a, **k: [message])
    reference = {"execution_id": "run-1", "manifest_sha256": DIGEST, "audit_statut": "complet"}
    monkeypatch.setattr(
        ai_sql,
        "_authorize_chat_run",
        lambda ctx, run_id, scope: {
            "run_id": run_id,
            "control_id": "manual_entries_categorization",
            "transform_metrics": {"audit_publication": reference},
        },
    )
    calls = []

    def parcours(root, ref, row_uid, *, limit=None, offset=0, links_offset=0, include_sensitive=False):
        calls.append((ref, row_uid, offset, links_offset, include_sensitive))
        return {
            "trace_available": True,
            "evaluations": {"total": 3, "limit": 2, "offset": offset, "items": [{"evaluation_id": "e1"}, {"evaluation_id": "e2"}]},
            "liens": {"total": 1, "limit": 2, "offset": links_offset, "items": [{"lien_id": "l1"}]},
        }

    monkeypatch.setattr(ai_sql.audit_queries, "parcours_ligne", parcours)
    ctx = SimpleNamespace(untracked_dir=SimpleNamespace())
    monkeypatch.setattr(ai_sql, "confine", lambda *parts: "root")
    return SimpleNamespace(message=message, calls=calls, reference=reference, ctx=ctx)


def _get(evidence, **params):
    return ai_sql.get_chat_audit_evidence(
        CONV_ID,
        evidence.message.id,
        proof_index=params.get("proof_index", 0),
        offset=params.get("offset", 0),
        links_offset=params.get("links_offset", 0),
        db=None,
        current_user={"sub": "u1"},
        ctx=evidence.ctx,
        scope=None,
    )


def test_evidence_pages_the_row_journey(evidence):
    body = _get(evidence, offset=2, links_offset=1)

    assert evidence.calls == [(evidence.reference, "row-1", 2, 1, False)]
    assert body["proof_count"] == 2
    assert body["proof"] == {"execution_id": "run-1", "publication": DIGEST, "scope": "result", "tool": "parcours_ligne"}
    # Nested journey stays out of the flat facts table.
    assert body["facts"] == {"row_uid": "row-1", "statut": "ok"}
    assert [item["evaluation_id"] for item in body["evaluations"]] == ["e1", "e2"]
    assert (body["evaluations_total"], body["limit"], body["offset"]) == (3, 2, 2)
    assert (body["links_total"], body["links_offset"]) == (1, 1)


def test_evidence_without_row_has_empty_pages(evidence):
    body = _get(evidence, proof_index=1)

    assert evidence.calls == []
    assert (body["evaluations"], body["evaluations_total"], body["links"], body["links_total"]) == ([], 0, [], 0)


def test_evidence_errors(evidence, monkeypatch):
    with pytest.raises(HTTPException) as error:
        _get(evidence, proof_index=2)
    assert error.value.status_code == 422

    evidence.reference["manifest_sha256"] = "b" * 64  # republished since the answer
    with pytest.raises(HTTPException) as error:
        _get(evidence)
    assert error.value.status_code == 409

    monkeypatch.setattr(ai_sql.chat_history_store, "get_messages", lambda *a, **k: [_message("assistant", "texte", 1)])
    with pytest.raises(HTTPException) as error:
        _get(evidence)
    assert error.value.status_code == 404
