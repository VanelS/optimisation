"""Admin console: the settings file, the controls guard and the chat model catalogue."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app import config
from app.api import admin, ai_sql, controls
from app.core import admin_settings
from app.schemas.assistant_api import MessageCreate
from app.services.ai import assistant_provider
from app.services.ai.chat_service import ChatService

CONTROLLER = {"role": "controller"}
ADMIN = {"role": "admin"}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Every caller without an explicit directory reads the temporary file, never the real data directory."""
    monkeypatch.setattr(admin_settings.config, "get_data_dir", lambda: tmp_path)
    return tmp_path


def _request(control_id: str | None) -> SimpleNamespace:
    return SimpleNamespace(path_params={"control_id": control_id} if control_id else {})


def test_missing_file_disables_nothing_and_update_round_trips(data_dir):
    assert admin_settings.load() == {
        "disabled_controls": [],
        "disabled_models": [],
        "default_model": None,
        "custom_models": [],
        "promotion_roles": None,
        "promotion_roles_changes": [],
    }

    admin_settings.update(disabled_controls=["ctl_b", "ctl_a"])

    assert admin_settings.load()["disabled_controls"] == ["ctl_a", "ctl_b"]
    assert admin_settings.is_control_disabled("ctl_a")
    assert not admin_settings.is_control_disabled("ctl_c")
    assert not (data_dir / "admin_settings.tmp").exists()


def test_unreadable_file_fails_loudly_instead_of_re_enabling(data_dir):
    (data_dir / admin_settings.FILE_NAME).write_text("{not json", encoding="utf-8")

    with pytest.raises(ValueError):
        admin_settings.load()


def test_disabled_control_is_unknown_to_other_roles_only(tmp_path):
    ctx = SimpleNamespace(controls_root=tmp_path / "controls")
    admin_settings.update(tmp_path, disabled_controls=["ctl_off"])

    with pytest.raises(HTTPException) as refused:
        controls._visible_control(_request("ctl_off"), ctx, CONTROLLER)
    assert refused.value.status_code == 404

    controls._visible_control(_request("ctl_off"), ctx, ADMIN)
    controls._visible_control(_request("ctl_on"), ctx, CONTROLLER)
    controls._visible_control(_request(None), ctx, CONTROLLER)  # list and creation carry no control_id
    assert controls._hidden_controls(ctx, CONTROLLER) == ["ctl_off"]
    assert controls._hidden_controls(ctx, ADMIN) == []


def test_disabled_model_leaves_every_catalogue(data_dir, monkeypatch):
    monkeypatch.setattr(config.settings, "hermes_llm_enabled", True)
    monkeypatch.setattr(config.settings, "use_openai_compatible", True)
    admin_settings.update(disabled_models=["gpt-5.6-sol"])

    assert assistant_provider.available_models() == ["claude-sonnet-4.6"]
    assert list(ChatService(config.settings)._model_ids) == ["claude-sonnet-4.6"]
    listed = ai_sql.list_chat_models(current_user=ADMIN)
    assert [model.key for model in listed.models] == ["claude-sonnet-4.6"]
    # The configured default (gpt-5.6-sol) is switched off: the first offered model takes over.
    assert listed.default_model == "claude-sonnet-4.6"


def test_default_model_prefers_the_admin_choice_then_the_configuration(data_dir):
    assert admin_settings.default_chat_model("gpt-5.6-sol") == "gpt-5.6-sol"

    admin_settings.update(default_model="claude-sonnet-4.6")
    assert admin_settings.default_chat_model("gpt-5.6-sol") == "claude-sonnet-4.6"

    admin_settings.update(disabled_models=list(admin_settings.CHAT_MODEL_LABELS))
    assert admin_settings.default_chat_model("gpt-5.6-sol") == "gpt-5.6-sol"  # nothing offered: the schema still needs a key


@pytest.mark.parametrize(
    "enabled, default",
    [
        (["unknown-model"], "gpt-5.6-sol"),
        (["gpt-5.6-sol"], "unknown-model"),
        (["gpt-5.6-sol"], "claude-sonnet-4.6"),  # the default must be one of the offered models
    ],
)
def test_models_update_rejects_an_inconsistent_state(data_dir, enabled, default):
    with pytest.raises(HTTPException) as refused:
        admin.set_models(admin.ModelsUpdate(enabled=enabled, default_model=default), SimpleNamespace(sub="admin-1"))

    assert refused.value.status_code == 422
    assert not (data_dir / admin_settings.FILE_NAME).exists()


def test_models_update_saves_and_reports_the_new_state(data_dir):
    state = admin.set_models(
        admin.ModelsUpdate(enabled=["claude-sonnet-4.6"], default_model="claude-sonnet-4.6"), SimpleNamespace(sub="admin-1")
    )

    assert {model.key: model.enabled for model in state.models} == {"gpt-5.6-sol": False, "claude-sonnet-4.6": True}
    assert state.default_model == "claude-sonnet-4.6"
    assert admin_settings.load()["disabled_models"] == ["gpt-5.6-sol"]


def test_added_model_starts_disabled_then_reaches_the_chat_once_enabled(data_dir, monkeypatch):
    monkeypatch.setattr(config.settings, "hermes_llm_enabled", True)
    who = SimpleNamespace(sub="admin-1")

    state = admin.add_model(admin.ModelCreate(label="Gemini 3.5 Flash", model_id="gw-gemini-35-flash"), who)

    added = next(model for model in state.models if not model.builtin)
    assert (added.key, added.model_id, added.enabled, added.configured) == ("gemini-3.5-flash", "gw-gemini-35-flash", False, True)
    assert "gemini-3.5-flash" not in ChatService(config.settings)._model_ids

    admin.set_models(admin.ModelsUpdate(enabled=["gemini-3.5-flash"], default_model="gemini-3.5-flash"), who)

    assert ChatService(config.settings)._model_ids == {"gemini-3.5-flash": "gw-gemini-35-flash"}
    # The top-bar assistant offers the same catalogue and its request schema accepts the added key.
    assert assistant_provider.available_models() == ["gemini-3.5-flash"]
    assert MessageCreate(request_id=uuid4(), content="x", model="gemini-3.5-flash").model == "gemini-3.5-flash"
    listed = ai_sql.list_chat_models(current_user=ADMIN)
    # Users get the public key and the label, never the gateway ID.
    assert [model.model_dump() for model in listed.models] == [{"key": "gemini-3.5-flash", "label": "Gemini 3.5 Flash"}]
    assert listed.default_model == "gemini-3.5-flash"


def test_model_add_and_delete_refuse_duplicates_wired_models_and_unknown_keys(data_dir):
    who = SimpleNamespace(sub="admin-1")
    admin.add_model(admin.ModelCreate(label="Gemini 3.5 Flash", model_id="gw-gemini"), who)

    for label, model_id in (("Gemini 3.5 flash", "other-id"), ("Another label", "gw-gemini"), ("GPT 5.6 Sol", "x")):
        with pytest.raises(HTTPException) as refused:
            admin.add_model(admin.ModelCreate(label=label, model_id=model_id), who)
        assert refused.value.status_code == 409
    with pytest.raises(HTTPException) as refused:
        admin.add_model(admin.ModelCreate(label="???", model_id="x"), who)
    assert refused.value.status_code == 422

    with pytest.raises(HTTPException) as refused:
        admin.delete_model("gpt-5.6-sol", who)
    assert refused.value.status_code == 409
    with pytest.raises(HTTPException) as refused:
        admin.delete_model("nope", who)
    assert refused.value.status_code == 404

    state = admin.delete_model("gemini-3.5-flash", who)
    assert [model.key for model in state.models] == list(admin_settings.CHAT_MODEL_LABELS)
    assert admin_settings.load()["disabled_models"] == []


@pytest.mark.parametrize(
    ("model_id", "label"),
    [
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite"),
        ("claude-sonnet-4-6", "Claude Sonnet 4.6"),
        ("gpt-5.6-sol", "GPT 5.6 Sol"),
        ("vendor/mistral_large-2", "Mistral Large 2"),
    ],
)
def test_suggested_label_is_readable(model_id, label):
    assert admin.model_label(model_id) == label


def test_gateway_mode_suggests_the_known_chat_models_without_embeddings(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "hermes_llm_enabled", True)
    monkeypatch.setattr(config.settings, "use_openai_compatible", False)
    monkeypatch.setattr(config.settings, "hermes_chat_model_gpt_56_sol_id", "gpt-5.6-sol-2026")
    monkeypatch.setattr(config.settings, "hermes_chat_model_claude_sonnet_46_id", "")

    def gateway_down():
        raise httpx.ConnectError("down")

    monkeypatch.setattr(admin, "_gateway_models", gateway_down)
    ctx = SimpleNamespace(db_path=tmp_path / "hermes.db")
    admin.database.initialize_raw_db(ctx.db_path)
    with sqlite3.connect(ctx.db_path) as db:
        db.execute("INSERT INTO llm_calls (run_id, model, purpose, called_at) VALUES ('r1', 'mistral-large', 'chat', '2026-12-01')")

    result = admin.available_models(ctx)

    ids = [model.model_id for model in result.models]
    assert result.source == "known"
    assert {"gemini-3.5-flash", "claude-sonnet-4-6", "gpt-5.6-sol-2026", "mistral-large"} <= set(ids)
    assert "gemini-embedding-001" not in ids
    assert "" not in ids
    assert ids == sorted(set(ids))


def test_gateway_mode_lists_the_gateway_models_with_their_names(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "hermes_llm_enabled", True)
    monkeypatch.setattr(config.settings, "use_openai_compatible", False)
    monkeypatch.setattr(config.settings, "hermes_llm_ssl_verify", "true")
    monkeypatch.setattr(config.settings, "ssl_ca_bundle", "")
    monkeypatch.setattr(config.settings, "hermes_llm_token_url", "https://gateway.test/token")
    monkeypatch.setattr(config.settings, "hermes_llm_api_base_url", "https://gateway.test/generativeAI/v2/")
    monkeypatch.setattr(admin.TOKEN_CACHE, "get_token", lambda **_: "tok")
    seen = []

    def gateway(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers["Authorization"]))
        items = [{"id": "gemini-3.5-flash-lite", "name": "Gemini 3.5 Flash Lite", "inputMaxTokens": 1}, {"id": "gpt-x"}, {"name": "no id"}]
        return httpx.Response(200, json={"items": items})

    real_client = httpx.Client
    monkeypatch.setattr(admin.httpx, "Client", lambda **kw: real_client(**kw, transport=httpx.MockTransport(gateway)))

    served = admin.available_models(SimpleNamespace(db_path=tmp_path / "hermes.db"))

    assert seen == [("https://gateway.test/generativeAI/v2/models", "Bearer tok")]
    assert served.source == "server"
    assert [(m.model_id, m.label) for m in served.models] == [("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite"), ("gpt-x", "GPT X")]


def test_openai_compatible_mode_lists_the_server_models_and_falls_back_when_it_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "hermes_llm_enabled", True)
    monkeypatch.setattr(config.settings, "use_openai_compatible", True)
    ctx = SimpleNamespace(db_path=tmp_path / "hermes.db")
    monkeypatch.setattr(admin.OpenAICompatibleLLM, "list_models", lambda self: ["qwen3-32b", "llama-4"])

    served = admin.available_models(ctx)
    assert served.source == "server"
    assert [(m.model_id, m.label) for m in served.models] == [("llama-4", "Llama 4"), ("qwen3-32b", "Qwen3 32b")]

    def down(self):
        raise admin.LLMError("unreachable")

    monkeypatch.setattr(admin.OpenAICompatibleLLM, "list_models", down)
    fallback = admin.available_models(ctx)
    assert fallback.source == "known"
    assert "gemini-3.5-flash" in [m.model_id for m in fallback.models]


def test_admin_routes_are_mounted_behind_the_admin_role():
    paths = {route.path for route in admin.router.routes}

    assert paths == {
        "/api/admin/overview",
        "/api/admin/controls/{control_id}",
        "/api/admin/promotion-roles",
        "/api/admin/models",
        "/api/admin/models/available",
        "/api/admin/models/{key}",
        "/api/admin/gateway-health",
    }
    assert [dependency.dependency for dependency in admin.router.dependencies] == [admin.admin]
    assert Path(admin.__file__).name == "admin.py"
