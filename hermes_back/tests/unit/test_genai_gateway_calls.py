"""What the three httpx callers of the GenAI gateway put on the wire, and how they read the answers.

Characterisation tests: written against the code as it was before the two HTTP calls (OAuth2 token, then ``/texts``)
were gathered in one place, they pin every request argument, every result, every error and every log line, so that
moving the calls cannot change them.
"""

import logging

import httpx
import pytest

from app.config import Settings
from app.domain.audit_queries import AuditQueryTimeoutError
from app.schemas.ai import ChatMessage, ChatRequest, ColumnMeta, SourceMetaSchema, SqlGenRequest
from app.services.ai import audit_chat_service, sql_gen_service
from app.services.ai.audit_chat_service import GenAIAuditTransport
from app.services.ai.chat_service import ChatService
from app.services.ai.sql_gen_service import SqlGenService

TOKEN_URL = "https://gateway.test/oauth2/token"
BASE_URL = "https://gateway.test/v2/"  # trailing slash on purpose: the callers strip it
TEXTS_URL = "https://gateway.test/v2/texts"
TOKEN_CALL = {
    "headers": {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    "data": {"grant_type": "client_credentials"},
    "auth": ("client-id", "client-secret"),
    "verify": False,
}
TEXTS_HEADERS = {"Authorization": "Bearer tok-1", "Content-Type": "application/json", "Accept": "application/json"}


@pytest.fixture(autouse=True)
def _no_ambient_llm_env(monkeypatch):
    for name in ("USE_OPENAI_COMPATIBLE", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "HERMES_LLM_ENABLED", "HERMES_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def cfg() -> Settings:
    return Settings(
        _env_file=None,
        hermes_llm_enabled=True,
        hermes_llm_model="gemini-x",
        hermes_llm_token_url=TOKEN_URL,
        hermes_llm_api_base_url=BASE_URL,
        hermes_llm_client_id="client-id",
        hermes_llm_client_secret="client-secret",
        hermes_chat_model_gpt_56_sol_id="gpt-5.6-sol-id",
        hermes_chat_model_claude_sonnet_46_id="claude-sonnet-4-6",
    )


class Gateway:
    """Stands in for ``httpx.post``: records each call and plays the queued answers."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.answers: list = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        if isinstance(body, str):
            return httpx.Response(status, text=body, request=httpx.Request("POST", url))
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))

    def will_answer(self, *answers) -> "Gateway":
        self.answers.extend(answers)
        return self


@pytest.fixture
def gateway(monkeypatch) -> Gateway:
    gateway = Gateway()
    monkeypatch.setattr(httpx, "post", gateway)
    return gateway


TOKEN_OK = (200, {"access_token": "tok-1"})


def _candidates(text: str):
    return (200, {"candidates": [{"text": text}]})


def _errors(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


# --- SQL generation ----------------------------------------------------------------------------------------------------


def _sql_request() -> SqlGenRequest:
    return SqlGenRequest(
        control_id="Controle Demo",
        business_spec="Signaler les montants négatifs du fichier.",
        sources=[SourceMetaSchema(alias="ecritures", columns=[ColumnMeta(name="montant", type="REAL")], sample=[[12.5]], row_count=3)],
        identity_columns=["id"],
    )


def test_sql_generation_asks_for_a_token_then_posts_its_prompt(cfg, gateway):
    gateway.will_answer(TOKEN_OK, _candidates("```sql\nSELECT 1\n```"))

    result = SqlGenService(cfg).generate(_sql_request())

    (token_url, token_call), (texts_url, texts_call) = gateway.calls
    assert (token_url, token_call) == (TOKEN_URL, {**TOKEN_CALL, "timeout": 15.0})
    assert texts_url == TEXTS_URL
    assert set(texts_call) == {"headers", "json", "verify", "timeout"}
    assert (texts_call["headers"], texts_call["verify"], texts_call["timeout"]) == (TEXTS_HEADERS, False, 60.0)
    payload = texts_call["json"]
    assert payload["modelId"] == "gemini-x"
    assert payload["generationConfig"] == {
        "temperature": 0.1,
        "outputMaxTokens": 8192,
        "topP": 0.0,
        "maxCandidates": 1,
        "outputFormat": "TEXT",
    }
    assert payload["input"]["systemInstructions"] == [{"text": sql_gen_service._SYSTEM_INSTRUCTION}]
    (message,) = payload["input"]["messages"]
    assert message["author"] == "USER"
    assert "Signaler les montants négatifs du fichier." in message["contents"][0]["text"]
    assert (result.sql_query, result.is_stub, result.sql_ref) == ("SELECT 1", False, "controle_demo@v001")


def test_sql_generation_refuses_an_answer_without_token(cfg, gateway):
    gateway.will_answer((200, {"expires_in": 60}))

    with pytest.raises(ValueError, match="Réponse token GenAI invalide : access_token absent."):
        SqlGenService(cfg)._get_access_token()


def test_sql_generation_logs_and_raises_a_refused_token(cfg, gateway, caplog):
    gateway.will_answer((401, "bad client"))

    with caplog.at_level(logging.ERROR, logger=sql_gen_service.__name__), pytest.raises(httpx.HTTPStatusError):
        SqlGenService(cfg)._get_access_token()

    assert _errors(caplog) == ["Erreur obtention token GenAI 401 : bad client"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"candidates": []}, "Réponse GenAI LLM vide : aucun candidat retourné."),
        ({}, "Réponse GenAI LLM vide : aucun candidat retourné."),
        ({"candidates": [{"text": ""}]}, "Réponse GenAI LLM invalide : texte du candidat absent."),
        ({"candidates": [{}]}, "Réponse GenAI LLM invalide : texte du candidat absent."),
    ],
)
def test_sql_generation_refuses_an_empty_model_answer(cfg, gateway, body, message):
    gateway.will_answer((200, body))

    with pytest.raises(ValueError, match=message):
        SqlGenService(cfg)._call_llm("prompt", "tok-1")


def test_sql_generation_logs_and_raises_a_model_http_error(cfg, gateway, caplog):
    gateway.will_answer((503, "upstream down"))

    with caplog.at_level(logging.ERROR, logger=sql_gen_service.__name__), pytest.raises(httpx.HTTPStatusError):
        SqlGenService(cfg)._call_llm("prompt", "tok-1")

    assert _errors(caplog) == ["Erreur HTTP GenAI LLM 503 : upstream down"]


def test_sql_generation_lets_a_network_failure_through(cfg, gateway):
    gateway.will_answer(httpx.ConnectError("no route"))

    with pytest.raises(httpx.ConnectError):
        SqlGenService(cfg)._get_access_token()


# --- contextual chat ---------------------------------------------------------------------------------------------------


def _chat_request() -> ChatRequest:
    return ChatRequest(
        run_id="run-1",
        model="claude-sonnet-4.6",
        context="3 anomalies",
        history=[ChatMessage(role="user", content="bonjour"), ChatMessage(role="assistant", content="salut")],
        question="combien ?",
    )


def test_chat_asks_for_a_token_then_posts_the_conversation(cfg, gateway):
    gateway.will_answer(TOKEN_OK, _candidates("  trois anomalies \n"))

    answer = ChatService(cfg).chat(_chat_request())

    (token_url, token_call), (texts_url, texts_call) = gateway.calls
    assert (token_url, token_call) == (TOKEN_URL, {**TOKEN_CALL, "timeout": 15.0})
    assert texts_url == TEXTS_URL
    assert set(texts_call) == {"headers", "json", "verify", "timeout"}
    assert (texts_call["headers"], texts_call["verify"], texts_call["timeout"]) == (TEXTS_HEADERS, False, 60.0)
    payload = texts_call["json"]
    assert payload["modelId"] == "claude-sonnet-4-6"
    assert payload["generationConfig"] == {
        "temperature": 0.2,
        "outputMaxTokens": 2048,
        "topP": 0.8,
        "maxCandidates": 1,
        "outputFormat": "TEXT",
    }
    assert payload["input"]["messages"] == [
        {"author": "USER", "contents": [{"text": "bonjour"}]},
        {"author": "MODEL", "contents": [{"text": "salut"}]},
        {"author": "USER", "contents": [{"text": "combien ?"}]},
    ]
    assert "3 anomalies" in payload["input"]["systemInstructions"][0]["text"]
    assert answer == "trois anomalies"


def test_chat_passes_the_output_ceiling_it_is_given(cfg, gateway):
    gateway.will_answer(_candidates("ok"))

    ChatService(cfg)._raw_llm_call([{"author": "USER", "contents": [{"text": "q"}]}], "S", "tok-1", "model-x", output_max_tokens=77)

    payload = gateway.calls[0][1]["json"]
    assert (payload["modelId"], payload["generationConfig"]["outputMaxTokens"]) == ("model-x", 77)
    assert payload["input"]["systemInstructions"] == [{"text": "S"}]


def test_chat_refuses_an_answer_without_token(cfg, gateway):
    gateway.will_answer((200, {}))

    with pytest.raises(ValueError, match="Réponse token GenAI invalide : access_token absent."):
        ChatService(cfg)._get_access_token()


def test_chat_logs_and_raises_a_refused_token(cfg, gateway, caplog):
    gateway.will_answer((403, "forbidden"))

    with caplog.at_level(logging.ERROR, logger="app.services.ai.chat_service"), pytest.raises(httpx.HTTPStatusError):
        ChatService(cfg)._get_access_token()

    assert _errors(caplog) == ["Erreur obtention token GenAI (chat) 403 : forbidden"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"candidates": []}, "Réponse GenAI LLM vide : aucun candidat retourné."),
        ({"candidates": [{"text": ""}]}, "Réponse GenAI LLM invalide : texte du candidat absent."),
    ],
)
def test_chat_refuses_an_empty_model_answer(cfg, gateway, body, message):
    gateway.will_answer((200, body))

    with pytest.raises(ValueError, match=message):
        ChatService(cfg)._raw_llm_call([], "S", "tok-1", "model-x")


def test_chat_logs_and_raises_a_model_http_error(cfg, gateway, caplog):
    gateway.will_answer((500, "boom"))

    with caplog.at_level(logging.ERROR, logger="app.services.ai.chat_service"), pytest.raises(httpx.HTTPStatusError):
        ChatService(cfg)._raw_llm_call([], "S", "tok-1", "model-x")

    assert _errors(caplog) == ["Erreur HTTP GenAI LLM (chat) 500 : boom"]


# --- audit chat --------------------------------------------------------------------------------------------------------

MESSAGES = [{"author": "USER", "contents": [{"text": "bilan ?"}]}]


def _complete(cfg, *, remaining_seconds: float = 1000.0, model: str = "claude-sonnet-4.6") -> str:
    return GenAIAuditTransport(cfg).complete(
        messages=MESSAGES, system_prompt="AUDIT", model=model, remaining_seconds=remaining_seconds, output_max_tokens=512
    )


def test_audit_chat_asks_for_a_token_then_posts_with_the_time_it_has_left(cfg, gateway):
    gateway.will_answer(TOKEN_OK, _candidates("réponse"))

    assert _complete(cfg) == "réponse"

    (token_url, token_call), (texts_url, texts_call) = gateway.calls
    assert (token_url, token_call) == (TOKEN_URL, {**TOKEN_CALL, "timeout": 15.0})
    assert texts_url == TEXTS_URL
    assert texts_call == {
        "headers": TEXTS_HEADERS,
        "json": {
            "modelId": "claude-sonnet-4-6",
            "input": {"messages": MESSAGES, "systemInstructions": [{"text": "AUDIT"}]},
            "generationConfig": {"temperature": 0.2, "outputMaxTokens": 512, "topP": 0.8, "maxCandidates": 1, "outputFormat": "TEXT"},
        },
        "verify": False,
        "timeout": 60.0,
    }


def test_audit_chat_never_waits_longer_than_its_deadline(cfg, gateway):
    gateway.will_answer(TOKEN_OK, _candidates("réponse"))

    _complete(cfg, remaining_seconds=5.0)

    token_timeout, texts_timeout = (call["timeout"] for _url, call in gateway.calls)
    assert 0 < texts_timeout <= token_timeout <= 5.0


def test_audit_chat_gives_up_before_calling_when_no_time_is_left(cfg, gateway):
    with pytest.raises(AuditQueryTimeoutError):
        _complete(cfg, remaining_seconds=0.0)

    assert gateway.calls == []


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ([(401, "bad client")], "provider_auth"),
        ([(200, {"access_token": 12})], "provider_auth"),
        ([(200, {})], "provider_auth"),
        ([TOKEN_OK, (500, "boom")], "provider_http"),
        ([TOKEN_OK, (200, {"candidates": []})], "provider_format"),
        ([TOKEN_OK, (200, {"candidates": [{"text": ""}]})], "provider_format"),
        ([TOKEN_OK, (200, {"candidates": [{"text": 7}]})], "provider_format"),
        ([httpx.ConnectError("no route")], "provider_auth"),
        ([TOKEN_OK, httpx.ConnectError("no route")], "provider_http"),
    ],
)
def test_audit_chat_names_the_phase_that_failed_and_logs_no_upstream_body(cfg, gateway, caplog, answers, reason):
    gateway.will_answer(*answers)

    with caplog.at_level(logging.DEBUG), pytest.raises(audit_chat_service._ProviderError) as failure:
        _complete(cfg)

    assert failure.value.reason.value == reason
    assert failure.value.__cause__ is None
    assert not any("boom" in record.getMessage() or "bad client" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("answers", [[httpx.ReadTimeout("slow")], [TOKEN_OK, httpx.ConnectTimeout("slow")]])
def test_audit_chat_turns_a_timeout_into_its_own_error(cfg, gateway, caplog, answers):
    gateway.will_answer(*answers)

    with caplog.at_level(logging.WARNING, logger=audit_chat_service.__name__), pytest.raises(AuditQueryTimeoutError):
        _complete(cfg)

    assert [record.getMessage() for record in caplog.records] == ["audit_chat reason=provider_timeout"]


def test_audit_chat_refuses_a_model_it_does_not_know(cfg, gateway):
    from app.domain.audit_queries import AuditQueryInputError

    with pytest.raises(AuditQueryInputError):
        _complete(cfg, model="unknown-model")

    assert gateway.calls == []
