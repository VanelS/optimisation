"""Transport OpenAI-compatible (``USE_OPENAI_COMPATIBLE=true``) et sa boucle d'outils.

Quand le mode est actif, chaque appel LLM de Hermès part vers
``{OPENAI_BASE_URL}/chat/completions`` (OpenAI, Azure OpenAI, vLLM, Ollama,
LM Studio, OpenRouter…) avec ``OPENAI_API_KEY``, sans jeton OAuth2 ni gateway.

Tout est SYNCHRONE, comme les appelants existants (services exécutés en threadpool,
pipeline) : ne jamais appeler ce module directement depuis une ``async def``.
La clé d'API n'est jamais journalisée ni recopiée dans un message d'erreur.
"""

import difflib
import inspect
import json
import logging
import re
import time
import types
import typing
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict, Field

from app.config import Settings
from app.config import settings as _default_settings
from app.core.errors import HermesError

logger = logging.getLogger(__name__)


class LLMError(HermesError):
    """Échec d'un appel LLM. ``retryable`` : erreur réseau ou statut >= 500."""

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


def _tool_call(call_id: str, name: str, raw_arguments: Any) -> dict[str, Any]:
    """Appel d'outil normalisé. Des arguments illisibles deviennent ``error``, jamais une exception."""
    call: dict[str, Any] = {"id": call_id, "name": name, "arguments": {}}
    try:
        arguments = raw_arguments if isinstance(raw_arguments, dict) else json.loads(raw_arguments or "{}")
    except (ValueError, TypeError) as exc:
        call["error"] = f"invalid arguments: {exc}"
    else:
        if isinstance(arguments, dict):
            call["arguments"] = arguments
        else:
            call["error"] = "invalid arguments: a JSON object is expected"
    return call


class OpenAICompatibleLLM:
    """Client ``/chat/completions`` : ``chat``, ``stream``, ``complete_text``, ``health``, ``embed``."""

    # Point d'injection du transport HTTP (tests, proxy maison). None = transport httpx standard.
    transport: httpx.BaseTransport | None = None

    def __init__(self, cfg: Settings = _default_settings, *, transport: httpx.BaseTransport | None = None, timeout: float = 60.0) -> None:
        self._cfg = cfg
        self._timeout = timeout
        if transport is not None:
            self.transport = transport
        logger.info("LLM OpenAI-compatible : base_url=%s modèle=%s", cfg.openai_base_url, cfg.effective_model)

    @property
    def enabled(self) -> bool:
        cfg = self._cfg
        return bool(cfg.use_openai_compatible and cfg.hermes_llm_enabled and cfg.openai_base_url)

    def _url(self, path: str) -> str:
        return f"{self._cfg.openai_base_url.rstrip('/')}/{path}"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._cfg.openai_api_key:
            headers["Authorization"] = f"Bearer {self._cfg.openai_api_key}"
        return headers

    def _client(self, timeout: float | None) -> httpx.Client:
        return httpx.Client(transport=self.transport, timeout=timeout or self._timeout, verify=self._cfg.ssl_ca_bundle or True)

    def _body(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        stream: bool,
        model: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: Any = "auto",
        response_format: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self._cfg.resolve_model(model),
            "messages": list(messages),
            "temperature": self._cfg.temperature if temperature is None else temperature,
            "stream": stream,
        }
        # Envoyé seulement s'il est demandé : les modèles récents d'OpenAI refusent `max_tokens`.
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if stream:
            # Sans cette option OpenAI n'envoie aucun décompte en flux, et le budget enregistrerait 0 €.
            # shortcut: un serveur qui rejette les champs inconnus répondra 400 ; rendre l'option réglable ce jour-là.
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = list(tools)
            body["tool_choice"] = tool_choice
        if response_format:
            body["response_format"] = dict(response_format)
        return body

    @staticmethod
    def _check(response: httpx.Response) -> None:
        # Le corps de la réponse n'est pas recopié : certains fournisseurs y renvoient un extrait de la clé.
        if response.status_code != 200:
            raise LLMError(
                f"OpenAI-compatible endpoint answered HTTP {response.status_code}",
                status_code=response.status_code,
                retryable=response.status_code >= 500,
            )

    @staticmethod
    def _network_error(exc: httpx.HTTPError) -> LLMError:
        return LLMError(f"OpenAI-compatible endpoint unreachable: {type(exc).__name__}", retryable=True)

    def chat(self, messages: Sequence[Mapping[str, Any]], *, timeout: float | None = None, **options: Any) -> dict[str, Any]:
        """Un appel non diffusé. Rend ``content``, ``tool_calls``, ``finish_reason`` et ``usage``."""
        body = self._body(messages, stream=False, **options)
        try:
            with self._client(timeout) as client:
                response = client.post(self._url("chat/completions"), headers=self._headers(), json=body)
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        self._check(response)
        try:
            data = response.json()
            choice = data["choices"][0]
            message = choice["message"]
            calls = [
                _tool_call(c.get("id", ""), c["function"]["name"], c["function"].get("arguments")) for c in message.get("tool_calls") or []
            ]
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError("OpenAI-compatible endpoint returned an unexpected response") from exc
        return {
            "content": message.get("content") or "",
            "tool_calls": calls,
            "finish_reason": choice.get("finish_reason"),
            "usage": data.get("usage") or {},
        }

    def stream(self, messages: Sequence[Mapping[str, Any]], *, timeout: float | None = None, **options: Any) -> Iterator[dict[str, Any]]:
        """Le même appel en SSE : un bloc ``{"content"}`` par delta, puis un bloc final ``done``.

        Le bloc final porte les appels d'outils complets, ``finish_reason`` et ``usage``.
        """
        body = self._body(messages, stream=True, **options)
        fragments: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        usage: dict[str, Any] = {}
        try:
            with (
                self._client(timeout) as client,
                client.stream("POST", self._url("chat/completions"), headers=self._headers(), json=body) as response,
            ):
                self._check(response)  # avant toute lecture du flux
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        event = json.loads(payload)
                    except ValueError:
                        continue
                    usage = event.get("usage") or usage
                    for choice in event.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            yield {"content": delta["content"]}
                        for fragment in delta.get("tool_calls") or []:
                            # Le premier fragment d'un index porte id et nom ; les arguments arrivent en morceaux.
                            call = fragments.setdefault(fragment.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            function = fragment.get("function") or {}
                            call["id"] = fragment.get("id") or call["id"]
                            call["name"] = function.get("name") or call["name"]
                            call["arguments"] += function.get("arguments") or ""
                        finish_reason = choice.get("finish_reason") or finish_reason
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        calls = [_tool_call(c["id"], c["name"], c["arguments"]) for _, c in sorted(fragments.items())]
        yield {
            "done": True,
            "content": "",
            "tool_calls": calls,
            "finish_reason": finish_reason or ("tool_calls" if calls else "stop"),
            "usage": usage,
        }

    def complete_text(self, system: str, user: str, **options: Any) -> str:
        """Complétion ponctuelle : un message système, un message utilisateur, le texte en retour."""
        return self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], **options)["content"]

    def health(self) -> bool:
        """Sain = ``GET {base}/models`` répond 200."""
        try:
            with self._client(10.0) as client:
                return client.get(self._url("models"), headers=self._headers()).status_code == 200
        except httpx.HTTPError:
            return False

    def list_models(self) -> list[str]:
        """Les identifiants servis par ``GET {base}/models``."""
        try:
            with self._client(10.0) as client:
                response = client.get(self._url("models"), headers=self._headers())
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        self._check(response)
        try:
            return [str(item["id"]) for item in response.json()["data"]]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError("OpenAI-compatible endpoint returned an unexpected response") from exc

    def embed(self, texts: Sequence[str], *, model: str) -> list[list[float]]:
        """Embeddings via ``POST {base}/embeddings``, même URL de base et même clé que le chat."""
        try:
            with self._client(None) as client:
                response = client.post(self._url("embeddings"), headers=self._headers(), json={"model": model, "input": list(texts)})
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        self._check(response)
        try:
            return [item["embedding"] for item in response.json()["data"]]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError("OpenAI-compatible endpoint returned an unexpected response") from exc


def from_gateway_messages(messages: Iterable[Mapping[str, Any]], system_prompt: str = "") -> list[dict[str, str]]:
    """Messages au format du gateway (``author``/``contents``) traduits au format OpenAI (``role``/``content``)."""
    converted = [{"role": "system", "content": system_prompt}] if system_prompt else []
    for message in messages:
        text = "\n".join(part.get("text", "") for part in message.get("contents", []))
        converted.append({"role": "assistant" if message.get("author") == "MODEL" else "user", "content": text})
    return converted


class OpenAICompatibleChatModel(BaseChatModel):
    """Modèle LangChain au-dessus de ``OpenAICompatibleLLM.chat``.

    Rendu par ``build_chat_model`` à la place de ``MyCompanyChatModel`` : mêmes appelants,
    même ``usage_metadata``, même instrumentation ``mlflow.langchain.autolog()``.
    """

    # extra="allow" : les réglages propres au gateway (token_timeout, environment…) sont acceptés sans effet.
    model_config = ConfigDict(extra="allow")
    model_name: str
    provider: str = "openai-compatible"
    temperature: float = 0.0
    max_tokens: int | None = None
    output_format: str = "TEXT"
    request_timeout: float = Field(default=180, gt=0)
    max_attempts: int = Field(default=3, ge=1)

    @property
    def _llm_type(self) -> str:
        return "openai-compatible"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"model": self.model_name, "model_name": self.model_name, "temperature": self.temperature}

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        payload = convert_to_openai_messages(messages)
        response_format = None
        if self.output_format.upper() == "JSON":
            response_format = {"type": "json_object"}
            if "json" not in json.dumps(payload).lower():  # OpenAI refuse json_object si le mot est absent
                payload.insert(0, {"role": "system", "content": "Always respond with valid JSON."})
        llm = OpenAICompatibleLLM()
        for attempt in range(self.max_attempts):
            try:
                reply = llm.chat(
                    payload,
                    model=self.model_name,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    response_format=response_format,
                    timeout=self.request_timeout,
                )
                break
            except LLMError as exc:
                if not exc.retryable or attempt == self.max_attempts - 1:
                    raise
                time.sleep(2**attempt)
        tokens_in = int(reply["usage"].get("prompt_tokens") or 0)
        tokens_out = int(reply["usage"].get("completion_tokens") or 0)
        message = AIMessage(
            content=reply["content"],
            additional_kwargs={"model": self.model_name, "finish_reason": reply["finish_reason"]},
            usage_metadata={"input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out},
        )
        return ChatResult(
            generations=[ChatGeneration(message=message)],
            llm_output={
                "token_usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out, "total_tokens": tokens_in + tokens_out},
                "model_name": self.model_name,
            },
        )


# ---------------------------------------------------------------------------
# Schémas d'outils
# ---------------------------------------------------------------------------
_JSON_TYPES: dict[Any, str] = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


def _json_type(hint: Any) -> str:
    if typing.get_origin(hint) in (typing.Union, types.UnionType):  # Optional[X] et X | None
        hint = next((arg for arg in typing.get_args(hint) if arg is not type(None)), str)
    return _JSON_TYPES.get(typing.get_origin(hint) or hint, "string")


def tool_schema(fn: Callable[..., Any]) -> dict[str, Any]:
    """Schéma OpenAI d'une fonction : nom, tête de docstring, annotations, section ``Args:``."""
    doc = inspect.getdoc(fn) or ""
    arg_docs = dict(re.findall(r"^\s*(\w+)\s*(?:\([^)]*\))?\s*:\s*(.+)$", doc.partition("Args:")[2], re.MULTILINE))
    try:
        hints = typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001 - une annotation non résoluble ne doit pas empêcher d'exposer l'outil
        hints = {}
    properties: dict[str, dict[str, str]] = {}
    required: list[str] = []
    for name, parameter in inspect.signature(fn).parameters.items():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        properties[name] = {"type": _json_type(hints.get(name, str))}
        if name in arg_docs:
            properties[name]["description"] = arg_docs[name].strip()
        if parameter.default is parameter.empty:
            required.append(name)
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": " ".join(doc.partition("\n\n")[0].split()),
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


# ---------------------------------------------------------------------------
# Boucle d'outils
# ---------------------------------------------------------------------------
class OpenAICompatibleAgent:
    """Boucle bornée d'appels d'outils au-dessus de ``OpenAICompatibleLLM.stream``.

    ``stream()`` produit des événements ``text``, ``tool_call``, ``tool_result``, puis ``done``
    (ou ``error``, qui arrête le tour). ``usage`` reste lisible sur l'instance pour un
    appelant qui s'arrête avant ``done``.
    """

    def __init__(
        self,
        llm: OpenAICompatibleLLM,
        tools: Mapping[str, Callable[..., Any]] | Iterable[Callable[..., Any]],
        *,
        system_prompt: str = "",
        schemas: Sequence[Mapping[str, Any]] | None = None,
        max_iterations: int = 10,
        temperature: float | None = None,
        max_tokens: int | None = None,
        max_retries: int = 2,
        retry_delay: float = 1.0,
    ) -> None:
        self._llm = llm
        self._tools = dict(tools) if isinstance(tools, Mapping) else {fn.__name__: fn for fn in tools}
        # Des schémas JSON déjà écrits par le projet sont réutilisés tels quels.
        self._schemas = (
            [dict(s) if "function" in s else {"type": "function", "function": dict(s)} for s in schemas]
            if schemas is not None
            else [tool_schema(fn) for fn in self._tools.values()]
        )
        self._system_prompt = system_prompt
        self._max_iterations = max_iterations
        self._options = {"temperature": temperature, "max_tokens": max_tokens}
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    def _run_tool(self, call: Mapping[str, Any]) -> str:
        """Résultat à renvoyer au modèle. Une erreur d'outil devient un résultat, jamais une exception."""
        name = call["name"]
        result: Any
        if call.get("error"):
            result = {"error": call["error"]}
        elif name not in self._tools:
            closest = difflib.get_close_matches(name, list(self._tools), n=1)
            result = {"error": f"unknown tool {name}", "did_you_mean": closest[0] if closest else None, "tools": list(self._tools)}
        else:
            fn = self._tools[name]
            try:
                parameters = inspect.signature(fn).parameters
                open_ended = any(p.kind is p.VAR_KEYWORD for p in parameters.values())
                result = fn(**{k: v for k, v in call["arguments"].items() if open_ended or k in parameters})
            except Exception as exc:  # noqa: BLE001 - quelle que soit l'erreur de l'outil, le tour continue
                result = {"error": str(exc)[:500]}
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)

    def stream(self, user_message: str, past_messages: Sequence[Mapping[str, Any]] = ()) -> Iterator[dict[str, Any]]:
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
        history: list[dict[str, Any]] = [
            *([{"role": "system", "content": self._system_prompt}] if self._system_prompt else []),
            *(dict(message) for message in past_messages),
            {"role": "user", "content": user_message},
        ]
        full_text = ""
        finish_reason = "stop"
        for iteration in range(self._max_iterations):
            # Dernière itération sans outils : le modèle est forcé de conclure.
            tools = self._schemas if iteration < self._max_iterations - 1 else None
            for attempt in range(self._max_retries + 1):
                text = ""
                calls: list[dict[str, Any]] = []
                try:
                    for chunk in self._llm.stream(history, tools=tools, **self._options):
                        if chunk.get("done"):
                            calls = chunk["tool_calls"]
                            finish_reason = chunk["finish_reason"]
                            self.usage["prompt_tokens"] += int(chunk["usage"].get("prompt_tokens") or 0)
                            self.usage["completion_tokens"] += int(chunk["usage"].get("completion_tokens") or 0)
                            self.usage["calls"] += 1
                        elif chunk["content"]:
                            text += chunk["content"]
                            yield {"type": "text", "text": chunk["content"]}
                    break
                except LLMError as exc:
                    # Relance seulement si rien n'a encore été diffusé (les appels d'outils n'arrivent
                    # qu'avec le bloc final) : une réponse à moitié envoyée n'est jamais émise deux fois.
                    if not exc.retryable or text or attempt == self._max_retries:
                        yield {"type": "error", "message": str(exc), "retryable": exc.retryable}
                        return
                    time.sleep(self._retry_delay * 2**attempt)
            full_text += text
            if not calls:
                break
            history.append(
                {
                    "role": "assistant",
                    "content": text or None,
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": json.dumps(call["arguments"], ensure_ascii=False)},
                        }
                        for call in calls
                    ],
                }
            )
            for call in calls:
                yield {"type": "tool_call", "id": call["id"], "name": call["name"], "arguments": call["arguments"]}
                result = self._run_tool(call)
                yield {"type": "tool_result", "id": call["id"], "name": call["name"], "result": result}
                history.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": result})
        yield {
            "type": "done",
            "text": full_text,
            "usage": dict(self.usage),
            "finish_reason": finish_reason,
            "truncated": finish_reason == "length",  # réponse coupée par la limite de jetons
        }
