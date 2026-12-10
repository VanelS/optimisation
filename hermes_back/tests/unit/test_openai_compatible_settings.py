"""USE_OPENAI_COMPATIBLE and its three companions: read from .env, off by default."""

import pytest
from pydantic import ValidationError

from app.config import PROJECT_ROOT, Settings

SWITCH_ERROR = "OPENAI_BASE_URL is required when USE_OPENAI_COMPATIBLE=true"


@pytest.fixture(autouse=True)
def _no_ambient_llm_env(monkeypatch):
    for name in ("USE_OPENAI_COMPATIBLE", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "HERMES_LLM_ENABLED", "HERMES_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)


def _env_file(tmp_path, text):
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_switch_is_off_without_env_var_or_env_entry():
    settings = Settings(_env_file=None)

    assert settings.use_openai_compatible is False
    assert (settings.openai_base_url, settings.openai_api_key, settings.openai_model) == ("", "", "")
    assert settings.effective_model == settings.hermes_llm_model


def test_the_four_values_are_read_from_the_env_file(tmp_path):
    env_file = _env_file(
        tmp_path,
        "USE_OPENAI_COMPATIBLE=true\nOPENAI_BASE_URL=http://localhost:11434/v1\nOPENAI_API_KEY=sk-local\nOPENAI_MODEL=llama3\n",
    )

    settings = Settings(_env_file=env_file)

    assert settings.use_openai_compatible is True
    assert settings.openai_base_url == "http://localhost:11434/v1"
    assert settings.openai_api_key == "sk-local"
    assert settings.openai_model == "llama3"
    assert settings.effective_model == "llama3"


@pytest.mark.parametrize("raw", ["false", "FALSE", "", "maybe", "1"])
def test_anything_but_true_keeps_the_switch_off(tmp_path, raw):
    env_file = _env_file(tmp_path, f"USE_OPENAI_COMPATIBLE={raw}\nOPENAI_BASE_URL=http://llm.test/v1\n")

    assert Settings(_env_file=env_file).use_openai_compatible is False


@pytest.mark.parametrize("raw", ["true", "TRUE", " True "])
def test_true_is_case_insensitive(monkeypatch, raw):
    monkeypatch.setenv("USE_OPENAI_COMPATIBLE", raw)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://llm.test/v1")

    assert Settings(_env_file=None).use_openai_compatible is True


def test_a_real_environment_variable_overrides_the_env_file(tmp_path, monkeypatch):
    env_file = _env_file(tmp_path, "USE_OPENAI_COMPATIBLE=false\nOPENAI_BASE_URL=http://file.test/v1\n")
    monkeypatch.setenv("USE_OPENAI_COMPATIBLE", "true")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://env.test/v1")

    settings = Settings(_env_file=env_file)

    assert settings.use_openai_compatible is True
    assert settings.openai_base_url == "http://env.test/v1"


def test_switch_on_without_base_url_fails_at_startup():
    with pytest.raises(ValidationError, match=SWITCH_ERROR):
        Settings(_env_file=None, use_openai_compatible=True)


def test_effective_model_falls_back_to_the_existing_model():
    on = Settings(_env_file=None, use_openai_compatible=True, openai_base_url="http://llm.test/v1", hermes_llm_model="gemini-x")
    off = Settings(_env_file=None, openai_model="ignored-when-off", hermes_llm_model="gemini-x")

    assert on.effective_model == "gemini-x"
    assert on.resolve_model("claude-sonnet-4-6") == "claude-sonnet-4-6"
    assert off.effective_model == "gemini-x"
    assert off.resolve_model("claude-sonnet-4-6") == "claude-sonnet-4-6"


def test_openai_model_replaces_every_existing_model_when_on():
    settings = Settings(_env_file=None, use_openai_compatible=True, openai_base_url="http://llm.test/v1", openai_model="gpt-4o-mini")

    assert settings.resolve_model("claude-sonnet-4-6") == "gpt-4o-mini"


def test_switch_on_does_not_ask_for_the_gateway_credentials():
    settings = Settings(_env_file=None, hermes_llm_enabled=True, use_openai_compatible=True, openai_base_url="http://llm.test/v1")

    assert settings.hermes_llm_enabled is True


def test_switch_off_still_asks_for_the_gateway_credentials():
    with pytest.raises(ValidationError, match="HERMES_LLM_ENABLED=True"):
        Settings(_env_file=None, hermes_llm_enabled=True)


def test_env_example_lists_the_four_variables_with_the_switch_off():
    lines = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()

    assert "USE_OPENAI_COMPATIBLE=false" in lines
    assert {"OPENAI_BASE_URL=", "OPENAI_API_KEY=", "OPENAI_MODEL="} <= set(lines)
