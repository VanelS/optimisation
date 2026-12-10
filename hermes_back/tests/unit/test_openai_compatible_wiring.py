"""With USE_OPENAI_COMPATIBLE on, every LLM caller reaches only OPENAI_BASE_URL; off, nothing changes."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from app import config
from app.config import Settings
from app.core import openai_compatible
from app.core.langchain_MyCompany import MyCompanyChatModel, MyCompanyEmbeddings
from app.core.llm import build_chat_model
from app.core.openai_compatible import OpenAICompatibleChatModel, OpenAICompatibleLLM
from app.main_pipeline_control.step1_data_ingestion import resolution
from app.schemas.ai import ChatMessage, ChatRequest, ColumnMeta, SourceMetaSchema, SqlGenRequest
from app.services.ai import assistant_provider, chat_service
from app.services.ai.audit_chat_service import GenAIAuditTransport
from app.services.ai.chat_service import ChatService
from app.services.ai.sql_gen_service import SqlGenService

BASE = "http://llm.test/v1"
GATEWAY = {
    "hermes_llm_token_url": "https://gateway.test/token",
    "hermes_llm_api_base_url": "https://gateway.test/v2",
    "hermes_llm_client_id": "id",
    "hermes_llm_client_secret": "secret",
    "hermes_chat_model_gpt_56_sol_id": "gpt-5.6-sol-id",
    "hermes_chat_model_claude_sonnet_46_id": "claude-sonnet-4-6",
}


@pytest.fixture(autouse=True)
def _no_ambient_llm_env(monkeypatch):
    for name in ("USE_OPENAI_COMPATIBLE", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "HERMES_LLM_ENABLED", "HERMES_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)


def _completion(content="ok", usage=None):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}], "usage": usage or {}})


def _sse(*events):
    text = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, text=text)


def _tool_round(name, arguments):
    call = {"index": 0, "id": f"call-{name}", "function": {"name": name, "arguments": json.dumps(arguments)}}
    return _sse({"choices": [{"delta": {"tool_calls": [call]}}]}, {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 10}})


@pytest.fixture
def endpoint(monkeypatch):
    """The only reachable LLM: records what it receives. Any call to the old gateway fails the test."""
    seen = SimpleNamespace(requests=[], replies=[])

    def handler(request):
        seen.requests.append(request)
        return seen.replies.pop(0) if seen.replies else _completion()

    def gateway_called(*args, **kwargs):
        raise AssertionError("the old gateway must not be called")

    monkeypatch.setattr(OpenAICompatibleLLM, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "post", gateway_called)
    monkeypatch.setattr("requests.post", gateway_called)
    seen.bodies = lambda: [json.loads(request.content) for request in seen.requests]
    seen.urls = lambda: [str(request.url) for request in seen.requests]
    return seen


@pytest.fixture
def switch_on(monkeypatch):
    """Turns the mode on for the code that reads the process-wide settings object."""
    for name, value in {
        "use_openai_compatible": True,
        "openai_base_url": BASE,
        "openai_api_key": "sk-test",
        "openai_model": "",
        "hermes_llm_enabled": True,
        "hermes_chat_model_gpt_56_sol_id": "",
        "hermes_chat_model_claude_sonnet_46_id": "",
    }.items():
        monkeypatch.setattr(config.settings, name, value)


def _cfg(**values):
    base = {
        "use_openai_compatible": True,
        "openai_base_url": BASE,
        "openai_api_key": "sk-test",
        "hermes_llm_enabled": True,
        "hermes_llm_model": "gemini-x",
    }
    return Settings(_env_file=None, **{**base, **values})


def _chat_request():
    return ChatRequest(
        run_id="run-1",
        model="claude-sonnet-4.6",
        context="3 anomalies",
        history=[ChatMessage(role="user", content="bonjour"), ChatMessage(role="assistant", content="salut")],
        question="combien ?",
    )


# --- switch off: the old provider path -------------------------------------


def test_switch_off_keeps_the_gateway_path(monkeypatch):
    urls = []

    def gateway(url, **kwargs):
        urls.append(url)
        body = {"access_token": "t"} if url.endswith("/token") else {"candidates": [{"text": "réponse gateway"}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    def openai_called(request):
        raise AssertionError("the OpenAI-compatible endpoint must not be called")

    monkeypatch.setattr(chat_service.httpx, "post", gateway)
    monkeypatch.setattr(OpenAICompatibleLLM, "transport", httpx.MockTransport(openai_called))
    cfg = Settings(_env_file=None, hermes_llm_enabled=True, openai_base_url=BASE, **GATEWAY)

    assert cfg.use_openai_compatible is False
    assert ChatService(cfg).chat(_chat_request()) == "réponse gateway"
    assert urls == ["https://gateway.test/token", "https://gateway.test/v2/texts"]


def test_switch_off_builds_the_gateway_chat_model():
    assert config.settings.use_openai_compatible is False
    assert isinstance(build_chat_model(username="u", password="p"), MyCompanyChatModel)


# --- switch on --------------------------------------------------------------


def test_chat_service_reaches_only_the_openai_endpoint(endpoint):
    answer = ChatService(_cfg(hermes_chat_model_claude_sonnet_46_id="claude-sonnet-4-6")).chat(_chat_request())

    assert answer == "ok"
    assert endpoint.urls() == [f"{BASE}/chat/completions"]
    assert endpoint.requests[0].headers["authorization"] == "Bearer sk-test"
    body = endpoint.bodies()[0]
    assert body["model"] == "claude-sonnet-4-6"
    assert body["max_tokens"] == 2048
    assert [message["role"] for message in body["messages"]] == ["system", "user", "assistant", "user"]
    assert "3 anomalies" in body["messages"][0]["content"]
    assert body["messages"][-1]["content"] == "combien ?"


def test_openai_model_replaces_the_chat_catalogue_model(endpoint):
    ChatService(_cfg(openai_model="gpt-4o-mini")).chat(_chat_request())

    assert endpoint.bodies()[0]["model"] == "gpt-4o-mini"


def test_sql_generation_reaches_only_the_openai_endpoint(endpoint):
    endpoint.replies.append(_completion("```sql\nSELECT 1\n```"))
    request = SqlGenRequest(
        control_id="ctrl",
        business_spec="Lister les sections sans responsable.",
        sources=[SourceMetaSchema(alias="sections", columns=[ColumnMeta(name="section")])],
    )

    response = SqlGenService(_cfg()).generate(request)

    assert (response.sql_query, response.is_stub) == ("SELECT 1", False)
    assert endpoint.urls() == [f"{BASE}/chat/completions"]
    body = endpoint.bodies()[0]
    assert body["model"] == "gemini-x"
    assert [message["role"] for message in body["messages"]] == ["system", "user"]


def test_audit_transport_reaches_only_the_openai_endpoint(endpoint):
    transport = GenAIAuditTransport(_cfg())
    call = {
        "messages": [{"author": "USER", "contents": [{"text": "question"}]}, {"author": "MODEL", "contents": [{"text": "réponse"}]}],
        "system_prompt": "sys",
        "model": "gpt-5.6-sol",
        "remaining_seconds": 30.0,
        "output_max_tokens": 512,
    }

    assert transport.complete(**call) == "ok"
    assert endpoint.urls() == [f"{BASE}/chat/completions"]
    assert endpoint.bodies()[0]["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "réponse"},
    ]

    endpoint.replies.append(httpx.Response(500))
    with pytest.raises(ValueError, match="provider_http"):
        transport.complete(**call)


def test_build_chat_model_reaches_only_the_openai_endpoint(endpoint, switch_on):
    endpoint.replies.append(_completion("ok", {"prompt_tokens": 12, "completion_tokens": 4}))

    model = build_chat_model(
        model_name="claude-sonnet-4-6", max_tokens=2048, output_format="JSON", request_timeout=15, token_timeout=5, max_attempts=1
    )
    response = model.invoke([SystemMessage(content="Tu expliques."), HumanMessage(content="pourquoi ?")])

    assert isinstance(model, OpenAICompatibleChatModel)
    assert response.content == "ok"
    assert response.usage_metadata["input_tokens"] == 12
    assert response.usage_metadata["output_tokens"] == 4
    assert endpoint.urls() == [f"{BASE}/chat/completions"]
    body = endpoint.bodies()[0]
    assert body["model"] == "claude-sonnet-4-6"
    assert body["max_tokens"] == 2048
    assert body["response_format"] == {"type": "json_object"}
    assert [message["role"] for message in body["messages"]] == ["system", "system", "user"]
    assert "json" in body["messages"][0]["content"].lower()  # OpenAI refuses json_object without the word


def test_chat_model_retries_a_retryable_error(endpoint, switch_on, monkeypatch):
    monkeypatch.setattr(openai_compatible.time, "sleep", lambda seconds: None)
    endpoint.replies.extend([httpx.Response(503), _completion("après relance")])

    assert build_chat_model().invoke([HumanMessage(content="x")]).content == "après relance"
    assert len(endpoint.requests) == 2


def test_assistant_provider_reaches_only_the_openai_endpoint(endpoint, switch_on, monkeypatch):
    monkeypatch.setattr(config.settings, "hermes_assistant_chat_protocol_gpt_56_sol", "native")
    endpoint.replies.append(_completion('{"content": "Bonjour", "tools": []}', {"prompt_tokens": 9, "completion_tokens": 2}))

    assert assistant_provider.available_models() == list(assistant_provider.MODELS)
    assert assistant_provider.get_model_protocol("gpt-5.6-sol") == "json"
    reply, usage = assistant_provider.complete([{"role": "user", "content": "salut"}], "gpt-5.6-sol", time.monotonic() + 30, 256)

    assert reply.content == "Bonjour"
    assert list(usage) == [9, 2]
    assert endpoint.urls() == [f"{BASE}/chat/completions"]
    body = endpoint.bodies()[0]
    assert body["model"] == "gpt-5.6-sol"
    assert body["messages"][0] == {"role": "system", "content": assistant_provider.SYSTEM}
    assert body["max_tokens"] == 256


def test_resolution_agent_reaches_only_the_openai_endpoint(endpoint, switch_on, monkeypatch):
    proposal = {"sheet": "Feuil1", "first_data_row": 2, "first_col": "A", "last_col": "C", "rationale": "en-tête ligne 1"}
    endpoint.replies.extend([_tool_round("list_sheets", {}), _tool_round(resolution.TERMINAL_TOOL, proposal)])
    monkeypatch.setattr(resolution, "_run_tool", lambda path, name, arguments: f"résultat de {name}")

    result = resolution._converse_openai_compatible(Path("classeur.xlsx"), "système", "consigne", 5)

    assert result == {"proposal": proposal, "usage": {"tokens_in": 200, "tokens_out": 20, "n_calls": 2}}
    assert endpoint.urls() == [f"{BASE}/chat/completions"] * 2
    first, second = endpoint.bodies()
    assert [tool["function"]["name"] for tool in first["tools"]] == [schema["name"] for schema in resolution.TOOL_SCHEMAS]
    assert second["messages"][-1]["content"] == "résultat de list_sheets"


def test_resolution_agent_refuses_a_free_text_answer(endpoint, switch_on):
    endpoint.replies.append(_sse({"choices": [{"delta": {"content": "La plage est A1:C9."}}]}))

    with pytest.raises(resolution.ResolutionFailedError):
        resolution._converse_openai_compatible(Path("classeur.xlsx"), "système", "consigne", 5)


def test_embeddings_reach_only_the_openai_endpoint(endpoint, switch_on):
    endpoint.replies.append(httpx.Response(200, json={"data": [{"embedding": [0.5, 0.25]}]}))

    assert MyCompanyEmbeddings(model="embed-x").embed_query("texte") == [0.5, 0.25]
    assert endpoint.urls() == [f"{BASE}/embeddings"]
    assert endpoint.bodies()[0] == {"model": "embed-x", "input": ["texte"]}
