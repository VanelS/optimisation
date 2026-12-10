"""Modèle LLM et embeddings pour le gateway GenAI interne MyCompany.
Ce module est le SEUL point de contact avec l'API MyCompany. Il expose deux classes
LangChain — ``MyCompanyChatModel`` et ``MyCompanyEmbeddings`` — qui héritent des
abstractions standard et sont donc instrumentées par ``mlflow.langchain.autolog()``
sans aucune configuration supplémentaire.
Adapté depuis le projet de référence MLFLOW_FOR_MLOPS (Bitbucket MyCompany).
"""
import asyncio
import json
import logging
import random
import re
import time
import uuid
from typing import Any
import requests
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_core.tools import BaseTool
from pydantic import ConfigDict, Field, PrivateAttr
from app.config import get_llm_ssl_verify
log = logging.getLogger("MyCompany_llm")
# =========================================================================
# URLs par environnement (source unique)
# =========================================================================
_MyCompany_URLS: dict[str, dict[str, str]] = {
    "dev": {
        "token": "INTRANET_VALUE.groupeMyCompany.fr/oauth2/token",
        "chat": "INTRANET_VALUE.groupeMyCompany.fr/generativeAI/v2/texts",
        "embedding": "INTRANET_VALUE.groupeMyCompany.fr/embedding/v1/embeddings",
    },
    "prod": {
        "token": "INTRANET_NON_UAT_VALUE.groupeMyCompany.fr/oauth2/token",
        "chat": "INTRANET_NON_UAT_VALUE.groupeMyCompany.fr/generativeAI/v2/texts",
        "embedding": "INTRANET_NON_UAT_VALUE.groupeMyCompany.fr/embedding/v1/embeddings",
    },
    "bench": {
        "token": "INTRANET_BENCH_VALUE.groupeMyCompany.fr/oauth2/token",
        "chat": "INTRANET_BENCH_VALUE.groupeMyCompany.fr/generativeAI/v2/texts",
        "embedding": "INTRANET_BENCH_VALUE.groupeMyCompany.fr/embedding/v1/embeddings",
    },
}
# Plafonds de tokens en sortie par famille de modèle (l'API renvoie 400 si dépassé)
_MODEL_MAX_OUTPUT_TOKENS: dict[str, int] = {
    "gemini": 65535,
}
# =========================================================================
# MyCompany CHAT MODEL
# =========================================================================
class MyCompanyChatModel(BaseChatModel):
    """Modèle de conversation routé via le gateway GenAI MyCompany."""
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="allow")
    model_name: str = Field(default="gemini-3.5-flash")
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    max_tokens: int = Field(default=65535, gt=0)
    output_format: str = Field(default="TEXT")
    request_timeout: float = Field(default=180, gt=0)
    token_timeout: float = Field(default=30, gt=0)
    max_attempts: int = Field(default=3, ge=1, le=3)
    environment: str = Field(default="dev")
    username: str | None = Field(default=None)
    password: str | None = Field(default=None)
    rate_limiter: InMemoryRateLimiter | None = Field(default=None)
    _access_token: str | None = PrivateAttr(default=None)
    _bound_tools: list[dict[str, Any]] = PrivateAttr(default_factory=list)
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not self.username:
            from app import config
            self.username = config.get_MyCompany_user_id()
        if not self.password:
            from app import config
            self.password = config.get_MyCompany_user_secret()
        if not self.username or not self.password:
            raise ValueError("Identifiants MyCompany manquants. Renseigner HERMES_LLM_CLIENT_ID et HERMES_LLM_CLIENT_SECRET dans le .env.")
    @property
    def _llm_type(self) -> str:
        return "MyCompany"
    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "output_format": self.output_format,
            "environment": self.environment,
        }
    def _get_invocation_params(
        self,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Expose ``model`` pour que MLflow identifie le modèle sur chaque span."""
        params = super()._get_invocation_params(stop=stop, **kwargs)
        params["model"] = self.model_name
        return params
    # -----------------------------------------------------------------
    # Tool binding (simulation via system prompt)
    # -----------------------------------------------------------------
    def bind_tools(self, tools: list[Any], **kwargs: Any) -> "MyCompanyChatModel":
        """Renvoie une copie du modèle avec les outils liés.
        L'API MyCompany ne supporte pas le tool calling natif : les schémas d'outils
        sont injectés dans le system prompt et le LLM répond avec un bloc JSON
        ``tool_calls`` que ``_generate`` convertit en ``AIMessage.tool_calls``.
        """
        tool_defs: list[dict[str, Any]] = []
        for t in tools:
            if isinstance(t, dict):
                tool_defs.append(t)
            elif isinstance(t, BaseTool):
                tool_defs.append(
                    {
                        "name": t.name,
                        "description": t.description,
                        "parameters": (t.args_schema.model_json_schema() if t.args_schema else {}),
                    }
                )
            elif callable(t) and hasattr(t, "name"):
                tool_defs.append(
                    {
                        "name": t.name,
                        "description": getattr(t, "description", ""),
                        "parameters": (t.args_schema.model_json_schema() if hasattr(t, "args_schema") and t.args_schema else {}),
                    }
                )
            else:
                try:
                    from langchain_core.utils.function_calling import (
                        convert_to_openai_tool,
                    )
                    converted = convert_to_openai_tool(t)
                    tool_defs.append(converted.get("function", converted))
                except Exception:
                    log.warning("[MyCompany] Impossible de convertir l'outil : %s", t)
        clone = self.__class__(
            model_name=self.model_name,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            output_format=self.output_format,
            environment=self.environment,
            username=self.username,
            password=self.password,
            rate_limiter=self.rate_limiter,
            request_timeout=self.request_timeout,
            token_timeout=self.token_timeout,
            max_attempts=self.max_attempts,
        )
        clone._access_token = self._access_token
        clone._bound_tools = tool_defs
        return clone
    # -----------------------------------------------------------------
    # Authentification OAuth2
    # -----------------------------------------------------------------
    def _get_token(self) -> str:
        """Récupère (ou réutilise) un jeton d'accès OAuth2."""
        if self._access_token:
            return self._access_token
        if self.environment not in _MyCompany_URLS:
            raise ValueError(f"Environnement non supporté : {self.environment}")
        try:
            response = requests.post(
                _MyCompany_URLS[self.environment]["token"],
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                data={"grant_type": "client_credentials"},
                auth=(self.username, self.password),
                verify=get_llm_ssl_verify(),
                timeout=self.token_timeout,
            )
            response.raise_for_status()
            self._access_token = response.json()["access_token"]
            log.info("[MyCompany] Jeton obtenu pour %s", self.environment)
            return self._access_token
        except Exception as exc:
            log.error("[MyCompany] Erreur d'obtention du jeton : %s", exc)
            raise
    # -----------------------------------------------------------------
    # Appel API
    # -----------------------------------------------------------------
    def _effective_max_tokens(self) -> int:
        """Plafonne max_tokens selon les limites du modèle."""
        for prefix, limit in _MODEL_MAX_OUTPUT_TOKENS.items():
            if self.model_name.startswith(prefix):
                if self.max_tokens > limit:
                    log.debug(
                        "[MyCompany] Plafonnement outputMaxTokens %d -> %d pour %s",
                        self.max_tokens,
                        limit,
                        self.model_name,
                    )
                return min(self.max_tokens, limit)
        return self.max_tokens
    def _call_api(self, messages: list[dict], context: str = "") -> dict[str, Any]:
        """Appel API MyCompany avec retry (3 tentatives, backoff exponentiel).
        Renvoie la réponse JSON complète (``candidates`` + ``usageMetadata``)
        pour que l'appelant puisse en extraire le décompte de tokens.
        """
        token = self._get_token()
        if self.environment not in _MyCompany_URLS:
            raise ValueError(f"Environnement non supporté : {self.environment}")
        url = _MyCompany_URLS[self.environment]["chat"]
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        effective_context = context
        if self.output_format.upper() == "JSON" and "json" not in context.lower():
            json_hint = "Always respond with valid JSON."
            effective_context = f"{json_hint}\n{context}" if context else json_hint
        payload: dict[str, Any] = {
            "modelId": self.model_name,
            "input": {
                "messages": messages,
                **({"systemInstructions": [{"text": effective_context}]} if effective_context else {}),
            },
            "generationConfig": {
                "temperature": self.temperature,
                "outputMaxTokens": self._effective_max_tokens(),
                "outputFormat": self.output_format,
                "stopSequences": ["[STOP]", "[END]"],
            },
        }
        for attempt in range(self.max_attempts):
            try:
                log.info(
                    "[MyCompany] Appel API tentative %d/%d pour %s",
                    attempt + 1,
                    self.max_attempts,
                    self.model_name,
                )
                response = requests.post(
                    url,
                    headers=headers,
                    json=payload,
                    verify=get_llm_ssl_verify(),
                    timeout=self.request_timeout,
                )
                if response.status_code == 401 and attempt == 0 and attempt < self.max_attempts - 1:
                    log.warning("[MyCompany] Jeton expiré, renouvellement…")
                    self._access_token = None
                    token = self._get_token()
                    headers["Authorization"] = f"Bearer {token}"
                    continue
                if response.status_code in (429, 500, 502, 503, 504) and attempt < self.max_attempts - 1:
                    if response.status_code == 429:
                        retry_after = response.headers.get("Retry-After")
                        try:
                            wait_time = float(retry_after) if retry_after else None
                        except ValueError:
                            wait_time = None
                        wait_time = wait_time or (4**attempt) + random.uniform(1, 3)
                    else:
                        wait_time = (2**attempt) + random.uniform(0, 1)
                    log.warning("[MyCompany] %d, retry dans %.1fs", response.status_code, wait_time)
                    time.sleep(wait_time)
                    continue
                if response.status_code == 400:
                    log.error("[MyCompany] 400 Bad Request : %s", response.text[:1000])
                response.raise_for_status()
                resp_json = response.json()
                candidates = resp_json.get("candidates", [])
                log.info("[MyCompany] Réponse reçue : %d candidat(s)", len(candidates))
                return resp_json
            except requests.exceptions.HTTPError as exc:
                log.error("[MyCompany] Erreur tentative %d : %s", attempt + 1, exc)
                if exc.response is not None and exc.response.status_code == 400:
                    raise
                if attempt == self.max_attempts - 1:
                    raise
                time.sleep(2**attempt)
            except Exception as exc:
                log.error("[MyCompany] Erreur tentative %d : %s", attempt + 1, exc)
                if attempt == self.max_attempts - 1:
                    raise
                time.sleep(2**attempt)
        return {"candidates": []}
    # -----------------------------------------------------------------
    # Prompt d'outils et parsing
    # -----------------------------------------------------------------
    def _build_tool_system_prompt(self) -> str:
        """Construit le fragment de system prompt décrivant les outils liés."""
        if not self._bound_tools:
            return ""
        tool_descriptions = []
        for t in self._bound_tools:
            props = t.get("parameters", {}).get("properties", {})
            required = t.get("parameters", {}).get("required", [])
            param_lines = [
                f"    - {name} ({info.get('type', 'string')})"
                f"{' (required)' if name in required else ' (optional)'}: "
                f"{info.get('description', '')}"
                for name, info in props.items()
            ] or ["    (no parameters)"]
            tool_descriptions.append(f"- {t['name']}: {t.get('description', '')}\n  Parameters:\n" + "\n".join(param_lines))
        return (
            "You have access to the following tools:\n\n" + "\n\n".join(tool_descriptions) + "\n\n"
            "When you need to use a tool, respond with EXACTLY this JSON format "
            "(no extra text before or after):\n"
            "```json\n"
            "{\n"
            '  "tool_calls": [\n'
            '    {"name": "<tool_name>", "arguments": {<arg_name>: <arg_value>, ...}}\n'
            "  ]\n"
            "}\n"
            "```\n\n"
            "You can call multiple tools at once by adding more entries to the "
            "tool_calls array.\n"
            "When you have the final answer and do NOT need any tool, respond "
            "normally with plain text.\n"
            "IMPORTANT: Do NOT wrap your final answer in the tool_calls JSON format."
        )
    def _parse_tool_calls(self, text: str) -> list[dict[str, Any]]:
        """Extrait les tool_calls de la réponse du LLM."""
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*\n?", "", cleaned)
            cleaned = re.sub(r"\n?```\s*$", "", cleaned)
            cleaned = cleaned.strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and "tool_calls" in parsed:
                return parsed["tool_calls"]
        except json.JSONDecodeError:
            pass
        match = re.search(
            r'\{[\s\S]*?"tool_calls"\s*:\s*\[.*?\]\s*\}',
            text,
            re.DOTALL,
        )
        if match:
            try:
                parsed = json.loads(match.group())
                if isinstance(parsed, dict) and "tool_calls" in parsed:
                    return parsed["tool_calls"]
            except json.JSONDecodeError:
                pass
        return []
    # -----------------------------------------------------------------
    # Extraction de contenu
    # -----------------------------------------------------------------
    @staticmethod
    def _extract_text(content: Any) -> str:
        """Extrait le texte d'un contenu (str ou liste de blocs)."""
        if not isinstance(content, list):
            return str(content)
        return " ".join(item.get("text", str(item)) if isinstance(item, dict) else str(item) for item in content)
    # -----------------------------------------------------------------
    # Génération
    # -----------------------------------------------------------------
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Génère une réponse via l'API MyCompany."""
        context = self._build_tool_system_prompt()
        MyCompany_messages: list[dict] = []
        for msg in messages:
            if isinstance(msg, SystemMessage):
                sys_text = self._extract_text(msg.content)
                context = f"{context}\n\n{sys_text}" if context else sys_text
            elif isinstance(msg, ToolMessage):
                tool_name = getattr(msg, "name", "tool")
                MyCompany_messages.append(
                    {
                        "author": "USER",
                        "contents": [
                            {"text": f"Tool '{tool_name}' returned:\n{msg.content}"},
                        ],
                    }
                )
            elif isinstance(msg, AIMessage):
                ai_text = self._extract_text(msg.content)
                if ai_text.strip():
                    MyCompany_messages.append(
                        {
                            "author": "MODEL",
                            "contents": [{"text": ai_text}],
                        }
                    )
            elif hasattr(msg, "content") and isinstance(msg.content, list):
                contents = []
                for item in msg.content:
                    if isinstance(item, dict):
                        if item.get("type") == "text":
                            contents.append({"text": item.get("text", "")})
                        elif item.get("type") == "image_url":
                            url = item.get("image_url", {}).get("url", "")
                            if "base64," in url:
                                contents.append(
                                    {"imageBase64": url.split("base64,")[1]},
                                )
                if contents:
                    MyCompany_messages.append({"author": "USER", "contents": contents})
            else:
                MyCompany_messages.append(
                    {
                        "author": "USER",
                        "contents": [{"text": str(msg.content)}],
                    }
                )
        if not MyCompany_messages:
            raise ValueError("Aucun message valide fourni")
        try:
            resp_json = self._call_api(MyCompany_messages, context)
            candidates = resp_json.get("candidates", [])
            if not candidates:
                raise ValueError("Aucune réponse de l'API MyCompany")
            usage_meta = resp_json.get("usageMetadata", {})
            prompt_tokens = usage_meta.get(
                "inputTokens",
                usage_meta.get("promptTokenCount", 0),
            )
            completion_tokens = usage_meta.get(
                "outputTokens",
                usage_meta.get("candidatesTokenCount", 0),
            )
            total_tokens = usage_meta.get(
                "totalTokens",
                prompt_tokens + completion_tokens,
            )
            token_usage = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            }
            generations = []
            for candidate in candidates:
                content = candidate.get("text", "")
                additional = {
                    "model": self.model_name,
                    "finish_reason": candidate.get("finishReason", "stop"),
                }
                lc_usage = {
                    "input_tokens": prompt_tokens,
                    "output_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                }
                tool_calls_data = self._parse_tool_calls(content) if self._bound_tools else []
                if tool_calls_data:
                    ai_message = AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": tc["name"],
                                "args": tc.get("arguments", tc.get("args", {})),
                                "id": str(uuid.uuid4()),
                                "type": "tool_call",
                            }
                            for tc in tool_calls_data
                        ],
                        additional_kwargs=additional,
                        usage_metadata=lc_usage,
                    )
                else:
                    ai_message = AIMessage(
                        content=content,
                        additional_kwargs=additional,
                        usage_metadata=lc_usage,
                    )
                generations.append(
                    ChatGeneration(
                        message=ai_message,
                        generation_info={
                            "model": self.model_name,
                            "candidate": candidate,
                        },
                    ),
                )
            return ChatResult(
                generations=generations,
                llm_output={
                    "token_usage": token_usage,
                    "model_name": self.model_name,
                },
            )
        except Exception as exc:
            log.error("[MyCompanyChatModel] Erreur de génération : %s", exc)
            raise
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        **kwargs: Any,
    ) -> ChatResult:
        """Version asynchrone (délègue au pool de threads)."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self._generate,
            messages,
            None,
            None,
        )
# ==========================================================================
# MyCompany EMBEDDINGS
# ==========================================================================
class MyCompanyEmbeddings(Embeddings):
    """Modèle d'embeddings routé via le gateway GenAI MyCompany.
    Utilise l'endpoint dédié ``/embedding/v1/embeddings``.
    """
    def __init__(
        self,
        model: str = "gemini-embedding-001",
        environment: str = "dev",
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self.model = model
        self.environment = environment
        from app import config
        self.username = username or config.get_MyCompany_user_id()
        self.password = password or config.get_MyCompany_user_secret()
        # Mode OpenAI-compatible : les embeddings suivent OPENAI_BASE_URL / OPENAI_API_KEY, sans identifiants gateway.
        self._openai_compatible = config.settings.use_openai_compatible
        if not self._openai_compatible and (not self.username or not self.password):
            raise ValueError("Identifiants MyCompany manquants. Renseigner HERMES_LLM_CLIENT_ID et HERMES_LLM_CLIENT_SECRET dans le .env.")
        self._access_token: str | None = None
    def _get_token(self) -> str:
        """Récupère (ou réutilise) un jeton d'accès OAuth2."""
        if self._access_token:
            return self._access_token
        if self.environment not in _MyCompany_URLS:
            raise ValueError(f"Environnement non supporté : {self.environment}")
        response = requests.post(
            _MyCompany_URLS[self.environment]["token"],
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            data={"grant_type": "client_credentials"},
            auth=(self.username, self.password),
            verify=get_llm_ssl_verify(),
            timeout=30,
        )
        response.raise_for_status()
        self._access_token = response.json()["access_token"]
        return self._access_token
    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Calcule les embeddings d'un lot de textes via l'API MyCompany."""
        if self._openai_compatible:
            from app.core.openai_compatible import OpenAICompatibleLLM

            return OpenAICompatibleLLM().embed(texts, model=self.model)
        token = self._get_token()
        url = _MyCompany_URLS[self.environment]["embedding"]
        payload = {
            "modelId": self.model,
            "inputs": [{"text": t} for t in texts],
        }
        for attempt in range(3):
            try:
                resp = requests.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    verify=get_llm_ssl_verify(),
                    timeout=120,
                )
                if resp.status_code == 401 and attempt == 0:
                    self._access_token = None
                    token = self._get_token()
                    continue
                resp.raise_for_status()
                data = resp.json()
                embeddings = data.get("embeddings", [])
                if not embeddings:
                    raise ValueError(
                        f"Aucun embedding dans la réponse MyCompany pour le modèle {self.model}",
                    )
                return [e["embedding"] for e in embeddings]
            except requests.exceptions.HTTPError:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        return []
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Calcule les embeddings d'une liste de documents (par lots)."""
        if not texts:
            return []
        results: list[list[float]] = []
        for i in range(0, len(texts), 100):
            results.extend(self._embed_batch(texts[i : i + 100]))
        return results
    def embed_query(self, text: str) -> list[float]:
        """Calcule l'embedding d'une seule requête."""
        return self._embed_batch([text])[0]

