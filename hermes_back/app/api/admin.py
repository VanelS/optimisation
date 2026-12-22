"""Console d'administration (role admin) : controles visibles, modeles de chat proposes, etat de la plateforme."""

import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel, Field

from app.api.deps import AppContext, context
from app.api.user_profiles import admin
from app.config import settings
from app.config_pricing import MODEL_PRICES
from app.core import admin_settings, budget, control_store, database, progress, repository
from app.core.openai_compatible import LLMError, OpenAICompatibleLLM
from app.domain.scheduling.schedules import ScheduleRead
from app.infrastructure.activity_logger import log_service
from app.services import promotion_rights
from app.services.ai import assistant_provider
from app.services.ai.assistant_oauth_cache import TOKEN_CACHE
from app.services.ai.assistant_service import AssistantError
from app.services.ai.assistant_settings import get_assistant_settings
from app.services.auth.security import CurrentUser, _admin_emails
from app.services.occurrence_service import OccurrenceService

router = APIRouter(prefix="/api/admin", tags=["administration"], dependencies=[Depends(admin)])
Context = Annotated[AppContext, Depends(context)]
Admin = Annotated[CurrentUser, Depends(admin)]

SPEND_DAYS = 30


class AdminControl(BaseModel):
    control_id: str
    label: str
    champion: str | None
    enabled: bool


class AdminModel(BaseModel):
    key: str
    label: str
    model_id: str  # ID technique envoye au gateway : visible de l'administrateur seulement
    builtin: bool  # True : cable par l'environnement du serveur, non supprimable ici
    configured: bool  # False : aucun ID gateway, le modele ne peut pas etre appele meme active
    enabled: bool


class ModelsState(BaseModel):
    models: list[AdminModel]
    default_model: str


class SpendRow(BaseModel):
    day: str
    model: str
    calls: int
    tokens_in: int
    tokens_out: int
    cost_eur: float


class RunningExecution(BaseModel):
    run_id: str
    control_id: str
    launched_by_name: str | None
    started_at: str | None
    current_node: str | None
    last_heartbeat_at: str | None
    is_stalled: bool


class LogEntry(BaseModel):
    email: str
    action: str
    action_start_time: str | None
    duration_ms: float | None
    description: str | None


class PromotionChange(BaseModel):
    at: str
    by: str
    roles: list[str]


class PromotionRights(BaseModel):
    roles: list[str]  # roles qui passent une version en champion ; `admin` en fait toujours partie
    changes: list[PromotionChange] = []  # derniers changements du reglage, du plus ancien au plus recent


class PromotionRolesUpdate(BaseModel):
    roles: list[str]


class Overview(ModelsState):
    controls: list[AdminControl]
    promotion: PromotionRights | None = None
    switches: dict[str, bool]  # lecture seule : poses par l'environnement au demarrage
    llm_mode: str
    llm_environment: str
    pipeline_model: str
    budget_per_run_eur: float
    budget_per_day_eur: float
    spent_today_eur: float
    spend: list[SpendRow]
    running: list[RunningExecution]
    schedules: list[ScheduleRead]
    admins: list[str] | None  # None : pas de liste blanche, les roles du SSO s'appliquent
    logs: list[LogEntry]


class ControlToggle(BaseModel):
    enabled: bool


class ModelCreate(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=200, pattern=r"^\S+$")


class ModelsUpdate(BaseModel):
    enabled: list[str]
    default_model: str


class AvailableModel(BaseModel):
    model_id: str
    label: str  # nom propose, derive de l'ID ; l'administrateur peut le changer


class AvailableModels(BaseModel):
    source: str  # "server" : liste lue sur le serveur de modeles ; "known" : modeles connus de l'application
    models: list[AvailableModel]


class GatewayHealth(BaseModel):
    mode: str
    ok: bool
    detail: str | None = None
    latency_ms: int = 0


def _llm_mode() -> str:
    if not settings.hermes_llm_enabled:
        return "disabled"
    return "openai_compatible" if settings.use_openai_compatible else "gateway"


def _models_state() -> ModelsState:
    return ModelsState(
        models=[
            AdminModel(**model, configured=bool(settings.use_openai_compatible or model["model_id"]))
            for model in admin_settings.chat_models()
        ],
        default_model=admin_settings.default_chat_model(settings.hermes_chat_default_model),
    )


def _controls(ctx: AppContext) -> list[AdminControl]:
    disabled = admin_settings.load(ctx.controls_root.parent)["disabled_controls"]
    result = []
    for control_id in control_store.list_controls(ctx.controls_root):
        described = control_store.describe(ctx.controls_root, control_id)
        result.append(
            AdminControl(
                control_id=control_id, label=described["label"], champion=described["champion"], enabled=control_id not in disabled
            )
        )
    return result


def _promotion(data_dir: Path | None) -> PromotionRights:
    return PromotionRights(**promotion_rights.state(data_dir))


def _spend(ctx: AppContext) -> list[SpendRow]:
    database.initialize_raw_db(ctx.db_path)
    since = (datetime.now(UTC) - timedelta(days=SPEND_DAYS)).date().isoformat()
    rows = database.fetch_all(
        ctx.db_path,
        "SELECT substr(called_at, 1, 10) AS day, model, COUNT(*) AS calls, COALESCE(SUM(tokens_in), 0) AS tokens_in, "
        "COALESCE(SUM(tokens_out), 0) AS tokens_out, COALESCE(SUM(cost_eur), 0) AS cost_eur "
        "FROM llm_calls WHERE called_at >= ? GROUP BY day, model ORDER BY day DESC, model",
        (since,),
    )
    return [SpendRow(**dict(row)) for row in rows]


def _running(ctx: AppContext) -> list[RunningExecution]:
    result = []
    for row in repository.list_executions(ctx.db_path, status="running", limit=200):
        live = progress.summarize(repository.list_steps(ctx.db_path, row["run_id"]), "running")
        result.append(
            RunningExecution(
                run_id=row["run_id"],
                control_id=row["control_id"],
                launched_by_name=row.get("launched_by_name") or row.get("launched_by"),
                started_at=row.get("started_at"),
                current_node=row.get("current_node"),
                last_heartbeat_at=live["last_heartbeat_at"],
                is_stalled=live["is_stalled"],
            )
        )
    return result


@router.get("/overview", response_model=Overview)
def overview(ctx: Context) -> Overview:
    flags = get_assistant_settings()
    admins = _admin_emails()
    return Overview(
        **_models_state().model_dump(),
        controls=_controls(ctx),
        promotion=_promotion(ctx.controls_root.parent),
        switches={
            "llm": settings.hermes_llm_enabled,
            "assistant": flags.enabled,
            "assistant_chat": flags.chat_enabled,
            "assistant_confirmation": flags.confirmation_enabled,
        },
        llm_mode=_llm_mode(),
        llm_environment=settings.genai_environment,
        pipeline_model=settings.effective_model,
        budget_per_run_eur=settings.budget_max_eur_per_run,
        budget_per_day_eur=settings.budget_max_eur_per_day,
        spent_today_eur=budget.spent_today(ctx.db_path),
        spend=_spend(ctx),
        running=_running(ctx),
        schedules=OccurrenceService(ctx.db_path, ctx.controls_root, ctx.untracked_dir).list_schedules(),
        admins=None if admins is None else sorted(admins),
        logs=log_service.get_logs(limit=50)["logs"],
    )


@router.put("/controls/{control_id}", response_model=AdminControl)
def set_control_enabled(control_id: str, payload: ControlToggle, ctx: Context, user: Admin) -> AdminControl:
    if control_id not in control_store.list_controls(ctx.controls_root):
        raise HTTPException(404, detail={"code": "control_not_found"})
    data_dir = ctx.controls_root.parent
    disabled = set(admin_settings.load(data_dir)["disabled_controls"])
    disabled.discard(control_id) if payload.enabled else disabled.add(control_id)
    admin_settings.update(data_dir, disabled_controls=sorted(disabled))
    logger.info("Administration : controle {} {} par {}", control_id, "active" if payload.enabled else "desactive", user.sub)
    return next(item for item in _controls(ctx) if item.control_id == control_id)


@router.put("/promotion-roles", response_model=PromotionRights)
def set_promotion_roles(payload: PromotionRolesUpdate, ctx: Context, user: Admin) -> PromotionRights:
    """Roles qui passent une version en champion. Un administrateur garde toujours ce droit."""
    try:
        promotion_rights.set_roles(payload.roles, user, ctx.controls_root.parent)
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error
    logger.info("Administration : promotion en champion ouverte a {} par {}", payload.roles, user.sub)
    return _promotion(ctx.controls_root.parent)


@router.put("/models", response_model=ModelsState)
def set_models(payload: ModelsUpdate, user: Admin) -> ModelsState:
    catalogue = {model["key"] for model in admin_settings.chat_models()}
    enabled = set(payload.enabled)
    # Le modele par defaut doit etre propose, sauf si l'administrateur les coupe tous (chat ferme).
    if not enabled <= catalogue or payload.default_model not in catalogue or (enabled and payload.default_model not in enabled):
        raise HTTPException(422, detail={"code": "models_invalid"})
    admin_settings.update(disabled_models=sorted(catalogue - enabled), default_model=payload.default_model)
    logger.info("Administration : modeles proposes {} (defaut {}) par {}", sorted(enabled), payload.default_model, user.sub)
    return _models_state()


@router.post("/models", response_model=ModelsState, status_code=201)
def add_model(payload: ModelCreate, user: Admin) -> ModelsState:
    """Ajoute un modele du gateway au catalogue. Il arrive desactive : l'administrateur l'active ensuite."""
    label = payload.label.strip()
    key = re.sub(r"[^a-z0-9._-]+", "-", label.lower()).strip("-._")[:64]
    if not re.fullmatch(admin_settings.MODEL_KEY_PATTERN, key):
        raise HTTPException(422, detail={"code": "model_invalid"})
    existing = admin_settings.chat_models()
    if any(key == model["key"] or payload.model_id == model["model_id"] for model in existing):
        raise HTTPException(409, detail={"code": "model_exists"})
    data = admin_settings.load()
    admin_settings.update(
        custom_models=[*data["custom_models"], {"key": key, "label": label, "model_id": payload.model_id}],
        disabled_models=sorted({*data["disabled_models"], key}),
    )
    logger.info("Administration : modele {} ajoute par {}", key, user.sub)
    return _models_state()


@router.delete("/models/{key}", response_model=ModelsState)
def delete_model(key: str, user: Admin) -> ModelsState:
    data = admin_settings.load()
    if key in admin_settings.CHAT_MODEL_LABELS:
        raise HTTPException(409, detail={"code": "model_builtin"})
    if all(key != model["key"] for model in data["custom_models"]):
        raise HTTPException(404, detail={"code": "model_not_found"})
    admin_settings.update(
        custom_models=[model for model in data["custom_models"] if model["key"] != key],
        disabled_models=[item for item in data["disabled_models"] if item != key],
    )
    logger.info("Administration : modele {} supprime par {}", key, user.sub)
    return _models_state()


def model_label(model_id: str) -> str:
    """Nom lisible d'un ID : ``claude-sonnet-4-6`` -> ``Claude Sonnet 4.6``, ``gpt-5.6-sol`` -> ``GPT 5.6 Sol``."""
    words: list[str] = []
    for word in filter(None, re.split(r"[-_\s]+", model_id.rsplit("/", 1)[-1])):
        if word.isdigit() and words and words[-1].replace(".", "").isdigit():
            words[-1] += "." + word
        else:
            words.append(word)
    return " ".join(word.upper() if word.lower() == "gpt" else word[:1].upper() + word[1:] for word in words)


def _known_model_ids(ctx: AppContext) -> list[str]:
    # Tarifs a sortie nulle = embeddings, inutilisables en chat.
    ids = [model_id for model_id, (_, price_out) in MODEL_PRICES.items() if price_out > 0]
    ids += [settings.hermes_llm_model, settings.hermes_chat_model_gpt_56_sol_id, settings.hermes_chat_model_claude_sonnet_46_id]
    database.initialize_raw_db(ctx.db_path)
    ids += [row["model"] for row in database.fetch_all(ctx.db_path, "SELECT DISTINCT model FROM llm_calls WHERE model IS NOT NULL")]
    return ids


def _gateway_models() -> dict[str, str | None]:
    """``GET {api_base}/models`` du gateway GenAI : ``{"items": [{"id", "name", "inputMaxTokens"}]}`` -> ``{id: name}``."""
    deadline = time.monotonic() + 15
    with httpx.Client(verify=assistant_provider.tls_context(), follow_redirects=False, trust_env=False) as client:
        token = TOKEN_CACHE.get_token(
            client=client,
            token_url=assistant_provider._https(settings.hermes_llm_token_url),
            client_id=settings.hermes_llm_client_id,
            client_secret=settings.hermes_llm_client_secret,
            deadline=deadline,
        )
        response = client.get(
            assistant_provider._https(settings.hermes_llm_api_base_url.rstrip("/") + "/models"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=max(deadline - time.monotonic(), 1),
        )
    if response.status_code == 401:
        TOKEN_CACHE.invalidate()
    response.raise_for_status()
    return {item["id"]: item.get("name") for item in response.json()["items"] if isinstance(item.get("id"), str)}


@router.get("/models/available", response_model=AvailableModels)
def available_models(ctx: Context) -> AvailableModels:
    """Les modeles a proposer a l'ajout : appel reseau au serveur de modeles, separe de `/overview`."""
    source, models = "known", dict.fromkeys(_known_model_ids(ctx))
    try:
        if _llm_mode() == "openai_compatible":
            source, models = "server", dict.fromkeys(OpenAICompatibleLLM(settings).list_models())
        elif _llm_mode() == "gateway":
            source, models = "server", _gateway_models()
    except (LLMError, AssistantError, httpx.HTTPError, OSError, KeyError, TypeError, ValueError) as error:
        # Le message d'erreur ne porte ni jeton ni corps de reponse.
        logger.warning("Administration : liste des modeles indisponible ({}), repli sur les modeles connus", type(error).__name__)
    unique = {model_id.strip(): name for model_id, name in models.items() if model_id and model_id.strip()}
    return AvailableModels(
        source=source,
        models=[
            AvailableModel(model_id=model_id, label=name.strip() if isinstance(name, str) and name.strip() else model_label(model_id))
            for model_id, name in sorted(unique.items())
        ],
    )


@router.get("/gateway-health", response_model=GatewayHealth)
def gateway_health() -> GatewayHealth:
    """Appel reseau : separe de `/overview` pour qu'un gateway lent ne bloque pas la page."""
    mode = _llm_mode()
    if mode == "disabled":
        return GatewayHealth(mode=mode, ok=False, detail="llm_disabled")
    started = time.monotonic()
    detail = None
    if mode == "openai_compatible":
        ok = OpenAICompatibleLLM(settings).health()
    else:
        # shortcut: checks the OAuth token only (a cached token answers without a call), not /texts, which would bill a completion
        try:
            with httpx.Client(verify=assistant_provider.tls_context(), follow_redirects=False, trust_env=False) as client:
                TOKEN_CACHE.get_token(
                    client=client,
                    token_url=assistant_provider._https(settings.hermes_llm_token_url),
                    client_id=settings.hermes_llm_client_id,
                    client_secret=settings.hermes_llm_client_secret,
                    deadline=started + 10,
                )
            ok = True
        except AssistantError as error:
            ok, detail = False, error.code
        except (httpx.HTTPError, OSError):
            ok, detail = False, "provider_unavailable"
    return GatewayHealth(mode=mode, ok=ok, detail=detail, latency_ms=int((time.monotonic() - started) * 1000))
