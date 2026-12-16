"""Branchement des outils des écritures manuelles : résolution du run, boucle d'outil, routage du chat."""

import datetime as dt
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest

from app.api import ai_sql
from app.config import Settings
from app.core.scope import Scope
from app.models.chat_conversation import ChatMessage
from app.schemas.ai import ChatRequest, ChatRequestV2
from app.services.ai import chat_service
from app.services.ai import manual_entries_chat_source as source
from app.services.ai.chat_service import ChatService
from app.services.ai.manual_entries_chat_tools import CATEGORIZATION_CONTROL_ID, OD_CONTROL_ID, EntriesToolContext, ToolInputError
from app.services.categorization_evaluation_source import EvaluationSourceUnavailable

MANAGER = Scope(all=True, user_sub=None, user_name=None)
CONTROLLER = Scope(all=False, user_sub="alice", user_name="Alice")
CONV_ID = str(uuid.uuid4())


def _frame(*macros: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Key": [f"{position}|1" for position in range(len(macros))],
            "Document_Nb": [str(position) for position in range(len(macros))],
            "Writing_Ledger_Row_Nb": ["1"] * len(macros),
            "Amount BaseCcy M€": [1.0] * len(macros),
            "macro_category": list(macros),
            "submacro_category": list(macros),
        }
    )


def _run(run_id: str, control_date: str | None, **overrides) -> dict:
    return {"run_id": run_id, "control_id": CATEGORIZATION_CONTROL_ID, "status": "succeeded", "control_date": control_date, **overrides}


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Exécutions en mémoire et parquets jugés sur disque ; le périmètre du contrôleur se limite à ``visible``."""
    runs: dict[str, dict] = {}
    state = SimpleNamespace(
        runs=runs, visible=set(), ctx=SimpleNamespace(db_path=tmp_path / "db.sqlite", untracked_dir=tmp_path, controls_root=tmp_path)
    )

    def add(run: dict, frame: pd.DataFrame | None = None, *, visible: bool = True) -> dict:
        runs[run["run_id"]] = run
        if visible:
            state.visible.add(run["run_id"])
        if frame is not None:
            directory = tmp_path / "runs" / run["control_id"] / run["run_id"]
            directory.mkdir(parents=True)
            frame.to_parquet(directory / f"{run['control_id']}_processed_20250101_000000.parquet", index=False)
        return run

    def list_executions(path, *, control_id=None, status=None, limit=50, **kwargs):
        # Même ordre que le dépôt : du plus récent au plus ancien (ici, ordre d'insertion inversé).
        found = [run for run in reversed(list(runs.values())) if run["control_id"] == control_id and run["status"] == status]
        return found[:limit]

    monkeypatch.setattr(source.repository, "get_execution", lambda path, run_id: runs.get(run_id))
    monkeypatch.setattr(source.repository, "list_executions", list_executions)
    monkeypatch.setattr(source, "is_run_in_scope", lambda run, scope, *a, **k: scope.all or run["run_id"] in state.visible)
    state.add = add
    return state


# --- résolution du run ------------------------------------------------------


def test_the_judged_parquet_of_an_authorized_run_becomes_the_tool_dataset(store):
    store.add(_run("run-q3", "2025-09-30"), _frame("Fees", "Missing"))

    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    assert context is not None
    assert (context.run_id, context.control_id, context.control_date) == ("run-q3", CATEGORIZATION_CONTROL_ID, "2025-09-30")
    assert list(context.df["macro_category"]) == ["Fees", "Missing"]
    assert context.validation is not None and context.comparison is not None


def test_an_od_run_gets_the_tools_without_validation_follow_up(store):
    store.add(_run("run-od", "2025-09-30", control_id=OD_CONTROL_ID), _frame("x"))

    context = source.build_entries_tool_context(store.ctx, "run-od", MANAGER)

    assert context is not None and context.validation is None


@pytest.mark.parametrize(
    ("run", "with_data", "visible"),
    [
        (_run("run-other", "2025-09-30", control_id="section_setting"), True, True),
        (_run("run-failed", "2025-09-30", status="failed"), True, True),
        (_run("run-hidden", "2025-09-30"), True, False),
        (_run("run-purged", "2025-09-30"), False, True),
    ],
)
def test_tools_do_not_apply_outside_an_authorized_successful_run_with_data(store, run, with_data, visible):
    store.add(run, _frame("Fees") if with_data else None, visible=visible)

    assert source.build_entries_tool_context(store.ctx, run["run_id"], CONTROLLER) is None
    assert source.build_entries_tool_context(store.ctx, "run-unknown", CONTROLLER) is None


def test_the_rules_frozen_by_the_run_are_given_to_the_tools(store):
    rules = [{"rule_id": 12, "macro_category": "Fees", "submacro_category": "Brokerage", "conditions": []}, "ignoré"]
    manifest = {"rules_source": "mapping", "effective_rules": rules, "capture_root": "captures/x"}
    store.add(_run("run-q3", "2025-09-30", transform_metrics={"execution_manifest": manifest}), _frame("Fees"))
    store.add(_run("run-old", "2025-06-30", transform_metrics={"fdi_rows": 3}), _frame("Fees"))
    store.add(_run("run-od", "2025-09-30", control_id=OD_CONTROL_ID, transform_metrics={"execution_manifest": manifest}), _frame("x"))

    captured = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)
    without_capture = source.build_entries_tool_context(store.ctx, "run-old", CONTROLLER)
    od_run = source.build_entries_tool_context(store.ctx, "run-od", CONTROLLER)

    assert captured.rules == (rules[0],) and captured.rules_source == "mapping"
    assert without_capture.rules is None and without_capture.rules_source is None
    assert od_run.rules is None


def test_comparison_defaults_to_the_latest_run_of_the_previous_period(store):
    store.add(_run("run-q1", "2025-03-31"), _frame("Q1"))
    store.add(_run("run-q2-old", "2025-06-30"), _frame("Q2-old"))
    store.add(_run("run-q2", "2025-06-30"), _frame("Q2"))
    store.add(_run("run-q3-bis", "2025-09-30"), _frame("same period"))
    store.add(_run("run-q4", "2025-12-31"), _frame("later"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    meta, frame = context.comparison({})

    assert meta == {"run_id": "run-q2", "control_date": "2025-06-30"}
    assert list(frame["macro_category"]) == ["Q2"]


def test_comparison_by_period_or_run_identifier(store):
    store.add(_run("run-q1", "2025-03-31"), _frame("Q1"))
    store.add(_run("run-q2", "2025-06-30"), _frame("Q2"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    assert context.comparison({"periode": "2025-03"})[0]["run_id"] == "run-q1"
    assert context.comparison({"periode": "2025-06-30"})[0]["run_id"] == "run-q2"
    assert context.comparison({"run_id": "run-q1"})[0]["run_id"] == "run-q1"
    with pytest.raises(ToolInputError, match="Aucune exécution réussie et accessible pour la période 2024-12"):
        context.comparison({"periode": "2024-12"})
    with pytest.raises(ToolInputError, match="AAAA-MM"):
        context.comparison({"periode": "T2 2025"})


def test_comparison_never_opens_a_run_outside_the_user_scope(store):
    store.add(_run("run-q2-hidden", "2025-06-30"), _frame("secret"), visible=False)
    store.add(_run("run-od", "2025-06-30", control_id=OD_CONTROL_ID), _frame("other control"))
    store.add(_run("run-failed", "2025-06-30", status="failed"), _frame("failed"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    context = source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER)

    # Hors périmètre, autre contrôle, en échec, inconnue, elle-même ou identifiant invalide : même réponse.
    for run_id in ("run-q2-hidden", "run-od", "run-failed", "run-unknown", "run-q3", "../../etc"):
        with pytest.raises(ToolInputError, match="introuvable ou hors périmètre"):
            context.comparison({"run_id": run_id})
    with pytest.raises(ToolInputError, match="Aucune exécution réussie et accessible d'une période antérieure"):
        context.comparison({})
    with pytest.raises(ToolInputError, match="période 2025-06"):
        context.comparison({"periode": "2025-06"})
    # Le manager, lui, voit l'exécution masquée au contrôleur.
    manager = source.build_entries_tool_context(store.ctx, "run-q3", MANAGER)
    assert manager.comparison({})[0]["run_id"] == "run-q2-hidden"


def test_comparison_reports_purged_data_and_a_missing_control_date(store):
    store.add(_run("run-q2", "2025-06-30"))
    store.add(_run("run-q3", "2025-09-30"), _frame("Q3"))
    store.add(_run("run-undated", None), _frame("undated"))

    with pytest.raises(ToolInputError, match="ne sont plus disponibles"):
        source.build_entries_tool_context(store.ctx, "run-q3", CONTROLLER).comparison({})
    with pytest.raises(ToolInputError, match="n'a pas de date de contrôle"):
        source.build_entries_tool_context(store.ctx, "run-undated", CONTROLLER).comparison({})


# --- suivi de validation ----------------------------------------------------


@pytest.fixture
def evaluation(store, monkeypatch):
    store.add(_run("run-q3", "2025-09-30"), _frame("Fees"))
    summary = {"total": 10, "counts": {"new": 4, "accepted": 5, "rejected": 0, "to_follow": 1}, "modified_rate": 0.2, "run_id": "run-q3"}
    states = {
        "u1": {"workflow_state": "validee", "decided_by": "bob", "decided_by_name": "Bob Durand"},
        "u2": {"workflow_state": "validee", "decided_by": "bob", "decided_by_name": "Bob Durand"},
        "u3": {"workflow_state": "validee", "decided_by": "carol", "decided_by_name": None},
        "u4": {"workflow_state": "proposee_ccc", "decided_by": None, "decided_by_name": None},
    }
    monkeypatch.setattr(source.evaluation_source, "select_mode", lambda found, root, run_id: SimpleNamespace(reference={"kind": "ref"}))
    monkeypatch.setattr(source.evaluations, "summary", lambda db, root, reference, run_id, found: summary)
    monkeypatch.setattr(source.workflow_store, "get_states", lambda db, run_id: states)
    monkeypatch.setattr(source.workflow_store, "get_analysis", lambda db, run_id: {"run_id": run_id, "status": "ouverte"})
    return store


def test_a_manager_sees_the_validation_follow_up_per_validator(evaluation):
    data = source.build_entries_tool_context(evaluation.ctx, "run-q3", MANAGER).validation()

    assert data["available"] is True
    assert (data["total"], data["counts"]["accepted"], data["modified_rate"]) == (10, 5, 0.2)
    assert data["analysis"]["status"] == "ouverte"
    assert data["by_actor"] == [{"name": "Bob Durand", "count": 2}, {"name": "carol", "count": 1}]


def test_a_controller_gets_the_counts_without_names(evaluation):
    data = source.build_entries_tool_context(evaluation.ctx, "run-q3", CONTROLLER).validation()

    assert data["available"] is True and data["total"] == 10
    assert data["by_actor"] is None


def test_validation_follow_up_is_reported_unavailable_without_an_evaluation_source(evaluation, monkeypatch):
    def unavailable(found, root, run_id):
        raise EvaluationSourceUnavailable("evaluation source unavailable")

    monkeypatch.setattr(source.evaluation_source, "select_mode", unavailable)

    data = source.build_entries_tool_context(evaluation.ctx, "run-q3", MANAGER).validation()

    assert data["available"] is False and "absente ou incomplète" in data["reason"]


# --- boucle d'outil du service de chat --------------------------------------


def _service(monkeypatch, replies: list[str]) -> tuple[ChatService, list[dict]]:
    service = ChatService(
        Settings(_env_file=None, use_openai_compatible=True, openai_base_url="http://llm.test/v1", hermes_llm_enabled=True)
    )
    calls: list[dict] = []

    def raw_llm_call(messages, system_prompt, token, model_id, **kwargs):
        calls.append({"messages": [dict(message) for message in messages], "system_prompt": system_prompt})
        return replies.pop(0)

    monkeypatch.setattr(service, "_raw_llm_call", raw_llm_call)
    return service, calls


def _request() -> ChatRequest:
    return ChatRequest(run_id="run-q3", model="gpt-5.6-sol", context="Résumé {du} run", question="L'écriture 1|1 existe-t-elle ?")


def _tool_context() -> EntriesToolContext:
    return EntriesToolContext(
        df=_frame("Fees", "Missing"), run_id="run-q3", control_id=CATEGORIZATION_CONTROL_ID, control_date="2025-09-30"
    )


def test_the_model_queries_the_full_dataset_before_answering(monkeypatch):
    call = '<<<TOOL_CALL>>>\n{"tool": "trouver_ecriture", "params": {"identifiant": "1|1"}}\n<<<END_TOOL_CALL>>>'
    service, calls = _service(monkeypatch, [call, "Oui, elle existe."])

    answer = service.chat_with_entry_tools(_request(), _tool_context())

    assert answer == "Oui, elle existe."
    assert len(calls) == 2
    prompt = calls[0]["system_prompt"]
    assert "Résumé {du} run" in prompt
    assert "trouver_ecriture" in prompt and "comparer_trimestres" in prompt and "Colonnes disponibles" in prompt
    assert chat_service.ACTION_START not in prompt  # les propositions d'action restent propres à section_setting
    result = calls[1]["messages"][-1]["contents"][0]["text"]
    assert "<<<TOOL_RESULT>>>" in result
    assert "1 écriture trouvée" in result and "macro_category : Missing" in result


def test_the_section_setting_tool_loop_is_unchanged(monkeypatch):
    call = '<<<TOOL_CALL>>>\n{"tool": "count", "params": {}}\n<<<END_TOOL_CALL>>>'
    service, calls = _service(monkeypatch, [call, "Deux sections."])
    sections = pd.DataFrame({"section_code": ["A", "B"], "ctrl_service_ok": [True, False]})

    answer = service._tool_loop(_request(), "", "model", sections)

    assert answer == "Deux sections."
    assert chat_service.ACTION_START in calls[0]["system_prompt"]
    assert "Nombre de sections : 2" in calls[1]["messages"][-1]["contents"][0]["text"]


def test_entry_tools_stay_offline_when_the_llm_is_disabled():
    service = ChatService(Settings(_env_file=None, hermes_llm_enabled=False))

    assert "désactivé" in service.chat_with_entry_tools(_request(), _tool_context())


# --- routage de POST /api/ai/chat/v2 ----------------------------------------


def _message(role: str, content: str, sequence: int) -> ChatMessage:
    return ChatMessage(
        id=str(uuid.uuid4()),
        conversation_id=CONV_ID,
        sequence=sequence,
        role=role,
        content=content,
        model="gpt-5.6-sol" if role == "assistant" else None,
        created_at=dt.datetime.now(dt.UTC),
    )


@pytest.fixture
def chat(monkeypatch):
    conv = SimpleNamespace(id=CONV_ID, run_id="run-q3", control_id=CATEGORIZATION_CONTROL_ID, can_send_reason=None, assistant_version=None)
    used = SimpleNamespace(conv=conv, resolved=[], answered=[], context=_tool_context())
    monkeypatch.setattr(ai_sql.chat_history_store, "get_conversation", lambda *a, **k: conv)
    monkeypatch.setattr(ai_sql.chat_history_store, "get_history_for_llm", lambda *a, **k: [])
    monkeypatch.setattr(
        ai_sql.chat_history_store,
        "add_turn",
        lambda db, **kwargs: (_message("user", kwargs["user_content"], 0), _message("assistant", kwargs["assistant_content"], 1)),
    )
    monkeypatch.setattr(ai_sql, "_authorize_chat_history", lambda *a, **k: None)
    monkeypatch.setattr(ai_sql, "_authorize_chat_run", lambda *a, **k: {"run_id": "run-q3", "control_id": CATEGORIZATION_CONTROL_ID})

    def resolve(ctx, conversation, scope):
        used.resolved.append(conversation.run_id)
        return used.context

    monkeypatch.setattr(ai_sql, "_resolve_entries_tools", resolve)
    monkeypatch.setattr(
        ai_sql._chat_service, "chat_with_entry_tools", lambda req, context: used.answered.append(("outils", context)) or "avec outils"
    )
    monkeypatch.setattr(ai_sql._chat_service, "chat", lambda req: used.answered.append(("simple", None)) or "sans outil")
    monkeypatch.setattr(ai_sql, "_audit_chat_answer", lambda *a: used.answered.append(("audit", None)) or "audit")
    return used


def _post(mode: str = "contextuel"):
    body = ChatRequestV2(conversation_id=CONV_ID, model="gpt-5.6-sol", context="c", question="q", mode=mode)
    return ai_sql.chat_with_persistence(body, db=None, current_user={"sub": "u1"}, ctx=None, scope=CONTROLLER)


def test_a_contextual_turn_on_manual_entries_uses_the_tools(chat):
    response = _post()

    assert response.answer == "avec outils"
    assert chat.resolved == ["run-q3"]
    assert chat.answered == [("outils", chat.context)]


def test_a_turn_without_tool_dataset_keeps_the_plain_chat(chat):
    chat.context = None

    assert _post().answer == "sans outil"
    assert chat.answered == [("simple", None)]


def test_audit_mode_never_resolves_contextual_tools(chat):
    assert _post("audit").answer == "audit"
    assert chat.resolved == []


def test_a_section_setting_conversation_does_not_resolve_entry_tools(chat, monkeypatch):
    chat.conv.control_id = "section_setting"
    monkeypatch.setattr(ai_sql, "_resolve_ss_parquet", lambda ctx, conv: None)

    assert _post().answer == "sans outil"
    assert chat.resolved == []


def test_unreadable_run_data_falls_back_to_the_plain_chat(monkeypatch):
    def unreadable(ctx, run_id, scope):
        raise OSError("parquet corrompu")

    monkeypatch.setattr(ai_sql, "build_entries_tool_context", unreadable)
    conv = SimpleNamespace(run_id="run-q3")

    assert ai_sql._resolve_entries_tools(None, conv, CONTROLLER) is None
    assert ai_sql._resolve_entries_tools(None, SimpleNamespace(run_id=None), CONTROLLER) is None
