"""OpenAI-compatible transport and its tool-calling loop, against a mock HTTP transport."""

import json

import httpx
import pytest

from app.config import Settings
from app.core.openai_compatible import LLMError, OpenAICompatibleAgent, OpenAICompatibleLLM, tool_schema


@pytest.fixture(autouse=True)
def _no_ambient_llm_env(monkeypatch):
    for name in ("USE_OPENAI_COMPATIBLE", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "HERMES_LLM_ENABLED", "HERMES_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)


def _cfg(**values):
    base = {
        "use_openai_compatible": True,
        "openai_base_url": "http://llm.test/v1/",
        "openai_api_key": "sk-test",
        "openai_model": "test-model",
        "hermes_llm_enabled": True,
    }
    return Settings(_env_file=None, **{**base, **values})


def _llm(handler, **values):
    return OpenAICompatibleLLM(_cfg(**values), transport=httpx.MockTransport(handler))


def _completion(content="", tool_calls=None, finish_reason="stop", usage=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message, "finish_reason": finish_reason}], "usage": usage or {}}


def _call(call_id, name, arguments):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _sse(*events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"


def _delta(finish_reason=None, **delta):
    return {"choices": [{"delta": delta, "finish_reason": finish_reason}]}


def _sse_response(*events):
    return httpx.Response(200, text=_sse(*events), headers={"Content-Type": "text/event-stream"})


def _script(*replies):
    """Handler answering the queued replies in order and recording each request body."""
    queue = list(replies)
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        reply = queue.pop(0)
        return reply if isinstance(reply, httpx.Response) else _sse_response(*reply)

    return handler, bodies


# --- chat() -----------------------------------------------------------------


def test_chat_posts_to_chat_completions_with_bearer_key_and_effective_model():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json=_completion(
                "Bonjour",
                [_call("c1", "add", '{"a": 1, "b": 2}'), _call("c2", "add", "{not json")],
                "tool_calls",
                {"prompt_tokens": 7, "completion_tokens": 3},
            ),
        )

    reply = _llm(handler).chat(
        [{"role": "user", "content": "salut"}], tools=[{"type": "function", "function": {"name": "add"}}], max_tokens=64
    )

    assert seen["url"] == "http://llm.test/v1/chat/completions"
    assert seen["headers"]["authorization"] == "Bearer sk-test"
    assert seen["headers"]["content-type"] == "application/json"
    assert seen["body"]["model"] == "test-model"
    assert seen["body"]["stream"] is False
    assert seen["body"]["max_tokens"] == 64
    assert seen["body"]["tool_choice"] == "auto"
    assert reply["content"] == "Bonjour"
    assert reply["finish_reason"] == "tool_calls"
    assert reply["usage"] == {"prompt_tokens": 7, "completion_tokens": 3}
    assert reply["tool_calls"][0] == {"id": "c1", "name": "add", "arguments": {"a": 1, "b": 2}}
    assert reply["tool_calls"][1]["arguments"] == {}
    assert reply["tool_calls"][1]["error"].startswith("invalid arguments")


def test_chat_sends_no_key_tools_or_response_format_unless_given():
    seen = {}

    def handler(request):
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_completion("ok"))

    _llm(handler, openai_api_key="", openai_model="", hermes_llm_model="existing-model").chat([{"role": "user", "content": "x"}])

    assert "authorization" not in seen["headers"]
    assert seen["body"]["model"] == "existing-model"
    assert not {"tools", "tool_choice", "response_format"} & set(seen["body"])


def test_complete_text_sends_a_system_and_a_user_message():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_completion("réponse"))

    assert _llm(handler).complete_text("sys", "question") == "réponse"
    assert seen["body"]["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "question"}]


# --- stream() ---------------------------------------------------------------


def test_stream_reassembles_text_and_tool_call_fragments():
    handler, bodies = _script(
        [
            _delta(content="Bon"),
            _delta(content="jour"),
            _delta(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "add", "arguments": '{"a": 1,'}}]),
            _delta(tool_calls=[{"index": 1, "id": "c2", "function": {"name": "noop", "arguments": ""}}]),
            _delta(tool_calls=[{"index": 0, "function": {"arguments": ' "b": 2}'}}]),
            {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 5}},
        ]
    )

    chunks = list(_llm(handler).stream([{"role": "user", "content": "x"}]))

    assert bodies[0]["stream"] is True
    assert bodies[0]["stream_options"] == {"include_usage": True}
    assert [chunk["content"] for chunk in chunks[:-1]] == ["Bon", "jour"]
    final = chunks[-1]
    assert final["done"] is True
    assert final["tool_calls"] == [
        {"id": "c1", "name": "add", "arguments": {"a": 1, "b": 2}},
        {"id": "c2", "name": "noop", "arguments": {}},
    ]
    assert final["finish_reason"] == "tool_calls"  # the provider sent none: defaulted from the calls
    assert final["usage"] == {"prompt_tokens": 11, "completion_tokens": 5}


def test_stream_finish_reason_defaults_to_stop_and_keeps_the_provider_value():
    handler, _ = _script([_delta(content="a")], [_delta(content="b", finish_reason="length")])
    llm = _llm(handler)

    assert list(llm.stream([]))[-1]["finish_reason"] == "stop"
    assert list(llm.stream([]))[-1]["finish_reason"] == "length"


# --- errors -----------------------------------------------------------------


@pytest.mark.parametrize("method", ["chat", "stream"])
@pytest.mark.parametrize(("status", "retryable"), [(500, True), (503, True), (401, False), (404, False)])
def test_non_200_raises_llm_error_retryable_from_500(method, status, retryable):
    llm = _llm(lambda request: httpx.Response(status, text="sk-test must never be echoed"))

    with pytest.raises(LLMError) as caught:
        result = getattr(llm, method)([{"role": "user", "content": "x"}])
        list(result) if method == "stream" else result

    assert caught.value.status_code == status
    assert caught.value.retryable is retryable
    assert "sk-test" not in str(caught.value)


@pytest.mark.parametrize("method", ["chat", "stream"])
def test_network_error_raises_a_retryable_llm_error(method):
    def handler(request):
        raise httpx.ConnectError("connexion refusée")

    llm = _llm(handler)

    with pytest.raises(LLMError) as caught:
        result = getattr(llm, method)([{"role": "user", "content": "x"}])
        list(result) if method == "stream" else result

    assert caught.value.retryable is True
    assert caught.value.status_code is None


# --- health / enabled / embeddings -----------------------------------------


def test_health_is_a_200_on_models_with_the_headers():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": []})

    assert _llm(handler).health() is True
    assert seen == {"url": "http://llm.test/v1/models", "auth": "Bearer sk-test"}
    assert _llm(lambda request: httpx.Response(500)).health() is False


def test_enabled_needs_the_switch_and_the_llm_flag():
    def unused(request):
        raise AssertionError("no request expected")

    assert _llm(unused).enabled is True
    assert _llm(unused, hermes_llm_enabled=False).enabled is False
    gateway = {
        "hermes_llm_token_url": "https://gateway.test/token",
        "hermes_llm_api_base_url": "https://gateway.test/v2",
        "hermes_llm_client_id": "id",
        "hermes_llm_client_secret": "secret",
        "hermes_chat_model_gpt_56_sol_id": "gpt",
        "hermes_chat_model_claude_sonnet_46_id": "claude",
    }
    assert _llm(unused, use_openai_compatible=False, **gateway).enabled is False


def test_embed_posts_to_embeddings():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2]}, {"embedding": [0.3, 0.4]}]})

    assert _llm(handler).embed(["a", "b"], model="embed-x") == [[0.1, 0.2], [0.3, 0.4]]
    assert seen == {"url": "http://llm.test/v1/embeddings", "body": {"model": "embed-x", "input": ["a", "b"]}}


# --- tool schemas -----------------------------------------------------------


def test_tool_schema_is_built_from_signature_and_docstring():
    def search(
        query: str, limit: int = 10, exact: bool | None = None, tags: list[str] | None = None, weight: float = 1.0, meta: dict | None = None
    ):
        """Cherche des contrôles.

        Détail qui ne fait pas partie du résumé.

        Args:
            query: Texte recherché.
            limit: Nombre maximal de résultats.
        """

    schema = tool_schema(search)

    assert schema["type"] == "function"
    function = schema["function"]
    assert function["name"] == "search"
    assert function["description"] == "Cherche des contrôles."
    assert function["parameters"]["required"] == ["query"]
    properties = function["parameters"]["properties"]
    assert properties["query"] == {"type": "string", "description": "Texte recherché."}
    assert properties["limit"] == {"type": "integer", "description": "Nombre maximal de résultats."}
    assert [properties[name]["type"] for name in ("exact", "tags", "weight", "meta")] == ["boolean", "array", "number", "object"]


# --- agent loop -------------------------------------------------------------


def add(a: int, b: int) -> int:
    """Additionne deux entiers."""
    return a + b


def _tool_round(call_id, name, arguments, usage=None):
    events = [
        _delta(tool_calls=[{"index": 0, "id": call_id, "function": {"name": name, "arguments": arguments}}], finish_reason="tool_calls")
    ]
    return [*events, {"choices": [], "usage": usage or {}}]


def _text_round(text, usage=None, finish_reason="stop"):
    return [_delta(content=text, finish_reason=finish_reason), {"choices": [], "usage": usage or {}}]


def _agent(handler, tools=(add,), **options):
    return OpenAICompatibleAgent(_llm(handler), tools, system_prompt="Tu es un agent.", retry_delay=0, **options)


def test_agent_runs_a_full_tool_loop_and_sums_usage():
    handler, bodies = _script(
        _tool_round("c1", "add", '{"a": 2, "b": 3}', {"prompt_tokens": 10, "completion_tokens": 4}),
        _text_round("Le total est 5.", {"prompt_tokens": 20, "completion_tokens": 6}),
    )

    events = list(_agent(handler).stream("2 + 3 ?", [{"role": "user", "content": "avant"}, {"role": "assistant", "content": "ok"}]))

    assert [event["type"] for event in events] == ["tool_call", "tool_result", "text", "done"]
    assert events[0] == {"type": "tool_call", "id": "c1", "name": "add", "arguments": {"a": 2, "b": 3}}
    assert events[1] == {"type": "tool_result", "id": "c1", "name": "add", "result": "5"}
    assert events[2] == {"type": "text", "text": "Le total est 5."}
    assert events[3]["text"] == "Le total est 5."
    assert events[3]["finish_reason"] == "stop"
    assert events[3]["usage"]["prompt_tokens"] == 30
    assert events[3]["usage"]["completion_tokens"] == 10
    # first request: system prompt, past messages, user message, and the tool schema
    assert [message["role"] for message in bodies[0]["messages"]] == ["system", "user", "assistant", "user"]
    assert bodies[0]["tools"][0]["function"]["name"] == "add"
    # second request: the model's call and the tool result went back to the model
    assert bodies[1]["messages"][-2]["tool_calls"][0]["function"] == {"name": "add", "arguments": '{"a": 2, "b": 3}'}
    assert bodies[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "name": "add", "content": "5"}


def test_agent_sends_the_last_iteration_without_tools():
    handler, bodies = _script(_tool_round("c1", "add", '{"a": 1, "b": 1}'), _text_round("Réponse finale."))

    events = list(_agent(handler, max_iterations=2).stream("x"))

    assert "tools" in bodies[0]
    assert "tools" not in bodies[1]
    assert "tool_choice" not in bodies[1]
    assert events[-1]["type"] == "done"
    assert len(bodies) == 2


def test_agent_reports_an_answer_cut_off_by_length():
    handler, _ = _script(_text_round("Début de", finish_reason="length"))

    done = list(_agent(handler).stream("x"))[-1]

    assert done["finish_reason"] == "length"
    assert done["truncated"] is True


def test_unknown_tool_and_raising_tool_go_back_to_the_model_as_errors():
    def boom(reason: str):
        """Échoue toujours."""
        raise RuntimeError(f"cassé : {reason}")

    handler, bodies = _script(
        _tool_round("c1", "ad", "{}"),
        _tool_round("c2", "boom", '{"reason": "disque"}'),
        _text_round("Désolé."),
    )

    events = list(_agent(handler, tools=(add, boom)).stream("x"))

    assert events[-1]["type"] == "done"
    unknown = json.loads(bodies[1]["messages"][-1]["content"])
    assert unknown == {"error": "unknown tool ad", "did_you_mean": "add", "tools": ["add", "boom"]}
    assert json.loads(bodies[2]["messages"][-1]["content"]) == {"error": "cassé : disque"}


def test_invalid_json_arguments_go_back_to_the_model_as_an_error():
    handler, bodies = _script(_tool_round("c1", "add", "{not json"), _text_round("ok"))

    list(_agent(handler).stream("x"))

    assert json.loads(bodies[1]["messages"][-1]["content"])["error"].startswith("invalid arguments")


def test_tool_receives_only_the_arguments_its_signature_accepts_and_non_string_results_are_json():
    def lookup(key: str):
        """Renvoie un dictionnaire."""
        return {"key": key, "trouvé": True}

    handler, bodies = _script(_tool_round("c1", "lookup", '{"key": "k", "extra": 1}'), _text_round("ok"))

    list(_agent(handler, tools=(lookup,)).stream("x"))

    assert json.loads(bodies[1]["messages"][-1]["content"]) == {"key": "k", "trouvé": True}


def test_agent_retries_a_retryable_error_before_any_output():
    handler, bodies = _script(httpx.Response(500), httpx.Response(502), _text_round("ok"))

    events = list(_agent(handler, max_retries=2).stream("x"))

    assert [event["type"] for event in events] == ["text", "done"]
    assert len(bodies) == 3


def test_agent_stops_with_an_error_event_when_retries_are_used_up_or_not_retryable():
    exhausted, exhausted_bodies = _script(httpx.Response(500), httpx.Response(500))
    forbidden, forbidden_bodies = _script(httpx.Response(401))

    exhausted_events = list(_agent(exhausted, max_retries=1).stream("x"))
    forbidden_events = list(_agent(forbidden, max_retries=3).stream("x"))

    assert [event["type"] for event in exhausted_events] == ["error"]
    assert len(exhausted_bodies) == 2
    assert [event["type"] for event in forbidden_events] == ["error"]
    assert len(forbidden_bodies) == 1


def test_agent_never_resends_a_half_streamed_answer():
    def handler(request):
        handler.calls += 1
        # a stream that breaks after its first text delta
        return httpx.Response(200, stream=_BrokenStream())

    handler.calls = 0

    events = list(_agent(handler, max_retries=3).stream("x"))

    assert [event["type"] for event in events] == ["text", "error"]
    assert handler.calls == 1


class _BrokenStream(httpx.SyncByteStream):
    def __iter__(self):
        yield f"data: {json.dumps(_delta(content='Début'))}\n\n".encode()
        raise httpx.ReadError("flux coupé")


def test_agent_reuses_existing_json_schemas():
    schemas = [{"name": "add", "description": "Somme.", "parameters": {"type": "object", "properties": {}, "required": []}}]
    handler, bodies = _script(_text_round("ok"))

    list(_agent(handler, tools={"add": add}, schemas=schemas).stream("x"))

    assert bodies[0]["tools"] == [{"type": "function", "function": schemas[0]}]
