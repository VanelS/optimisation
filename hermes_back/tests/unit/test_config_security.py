"""Start-up guards of the settings that the security audit of 2026-12-22 tightened."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings

SECRETS = {
    "secret_key": "s" * 32,
    "session_pepper": "p" * 32,
    "draft_encryption_key": "d" * 32,
    "token_encryption_key": "t" * 32,
}


def _deployed(**values) -> Settings:
    """Settings as outside development mode: the real authentication path, with its secrets."""
    return Settings(_env_file=None, is_dev_mode=False, **SECRETS, **values)


def _development(**values) -> Settings:
    return Settings(_env_file=None, is_dev_mode=True, **values)


# --- development mode never listens on the network ---------------------------------------------------------------------


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "10.1.2.3", "hermes.example"])
def test_development_mode_refuses_to_start_on_a_network_address(host):
    with pytest.raises(ValidationError, match="IS_DEV_MODE=True"):
        _development(api_host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_development_mode_starts_on_the_loopback(host):
    assert _development(api_host=host).api_host == host


def test_outside_development_mode_the_listening_address_is_free():
    assert _deployed(api_host="0.0.0.0").api_host == "0.0.0.0"


# --- clients trusted in development mode -------------------------------------------------------------------------------


def test_no_client_is_trusted_by_default():
    assert _development().dev_mode_trusted_networks == ()


def test_trusted_clients_are_read_as_networks():
    networks = _development(dev_mode_trusted_clients="172.17.0.0/16, 10.9.8.7").dev_mode_trusted_networks

    assert [str(network) for network in networks] == ["172.17.0.0/16", "10.9.8.7/32"]


@pytest.mark.parametrize("raw", ["everyone", "0.0.0.0/0"])
def test_an_unusable_list_of_trusted_clients_stops_the_start(raw):
    with pytest.raises(ValidationError, match="DEV_MODE_TRUSTED_CLIENTS"):
        _development(dev_mode_trusted_clients=raw)


# --- SameSite of the session cookie -----------------------------------------------------------------------------------


def test_the_session_cookie_is_lax_by_default():
    assert _deployed().session_cookie_samesite == "lax"


@pytest.mark.parametrize(("raw", "read"), [("None", "none"), (" STRICT ", "strict"), ("lax", "lax")])
def test_samesite_is_read_whatever_its_case(raw, read):
    assert _deployed(session_cookie_samesite=raw).session_cookie_samesite == read


def test_an_unknown_samesite_stops_the_start():
    with pytest.raises(ValidationError, match="SESSION_COOKIE_SAMESITE"):
        _deployed(session_cookie_samesite="relaxed")


# --- OpenAI-compatible mode: where the model calls may go --------------------------------------------------------------


def test_outside_development_mode_an_unlisted_host_stops_the_start():
    with pytest.raises(ValidationError, match="OPENAI_ALLOWED_HOSTS") as raised:
        _deployed(use_openai_compatible="true", openai_base_url="https://api.openai.com/v1")

    assert "api.openai.com" in str(raised.value)


@pytest.mark.parametrize("url", ["https://llm.intranet.example/v1", "https://LLM.intranet.example:8443/v1/"])
def test_outside_development_mode_a_listed_host_is_accepted(url):
    settings = _deployed(use_openai_compatible="true", openai_base_url=url, openai_allowed_hosts="other.example, llm.intranet.example")

    assert settings.use_openai_compatible is True


def test_a_host_that_only_looks_like_a_listed_one_is_refused():
    with pytest.raises(ValidationError, match="OPENAI_ALLOWED_HOSTS"):
        _deployed(
            use_openai_compatible="true",
            openai_base_url="https://llm.intranet.example.evil.test/v1",
            openai_allowed_hosts="llm.intranet.example",
        )


@pytest.mark.parametrize("url", ["http://localhost:11434/v1", "http://127.0.0.1:8001/v1", "http://[::1]:8001/v1"])
def test_outside_development_mode_a_model_on_the_machine_itself_is_accepted(url):
    assert _deployed(use_openai_compatible="true", openai_base_url=url).use_openai_compatible is True


def test_development_mode_keeps_any_host():
    assert _development(use_openai_compatible="true", openai_base_url="https://api.openai.com/v1").use_openai_compatible is True


def test_the_mode_switched_off_ignores_the_list():
    assert _deployed(openai_base_url="https://api.openai.com/v1").use_openai_compatible is False


# --- secrets left at their placeholder ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(SECRETS))
def test_outside_development_mode_a_secret_left_at_the_placeholder_of_the_example_file_stops_the_start(name):
    with pytest.raises(ValidationError, match=name.upper()):
        Settings(_env_file=None, is_dev_mode=False, **{**SECRETS, name: "[TO_CHANGE]"})


def test_development_mode_starts_with_the_placeholders():
    placeholders = dict.fromkeys(SECRETS, "[TO_CHANGE]")

    assert Settings(_env_file=None, is_dev_mode=True, **placeholders).is_dev_mode is True


def test_the_example_file_no_longer_starts_in_development_mode():
    lines = (Path(__file__).resolve().parents[2] / ".env.example").read_text(encoding="utf-8").splitlines()

    assert "IS_DEV_MODE=False" in lines
    assert "IS_DEV_MODE=True" not in lines


# --- found by the independent review of 2026-12-22 ---------------------------------------------------------------------


def test_no_host_is_trusted_in_development_mode_by_default():
    assert _development().dev_mode_trusted_host_names == ()


def test_trusted_hosts_are_read_without_case_or_spaces():
    settings = _development(dev_mode_trusted_hosts=" Hermes-Dev.apps.example ,other.example,, ")

    assert settings.dev_mode_trusted_host_names == ("hermes-dev.apps.example", "other.example")


def test_outside_development_mode_the_debug_pages_stop_the_start():
    """With ``DEBUG=true`` an unhandled error answers a page with the stack trace and the local variables."""
    with pytest.raises(ValidationError, match="DEBUG"):
        _deployed(debug=True)


def test_development_mode_may_use_the_debug_pages():
    assert _development(debug=True).debug is True


@pytest.mark.parametrize(
    "host", ["evil-llm.intranet.example", "sub.llm.intranet.example", "llm.intranet.example.evil.test", "intranet.example"]
)
def test_only_the_exact_listed_host_is_accepted_not_a_name_that_ends_or_starts_like_it(host):
    with pytest.raises(ValidationError, match="OPENAI_ALLOWED_HOSTS"):
        _deployed(use_openai_compatible="true", openai_base_url=f"https://{host}/v1", openai_allowed_hosts="llm.intranet.example")


@pytest.mark.parametrize(
    "origins", ["https://hermes-front.intranet.example", "http://localhost:4200,https://hermes-front.intranet.example"]
)
def test_development_mode_with_a_front_that_is_not_local_stops_the_start(origins):
    """A front served elsewhere is the sign of a deployed environment: there, development mode makes everyone an administrator."""
    with pytest.raises(ValidationError, match="APP_ORIGINS"):
        _development(app_origins=origins)


@pytest.mark.parametrize("origins", ["http://localhost:4200", "http://127.0.0.1:4200, http://[::1]:4200", ""])
def test_development_mode_starts_with_a_local_front(origins):
    assert _development(app_origins=origins).is_dev_mode is True


def test_development_mode_behind_a_declared_host_is_an_assumed_choice():
    settings = _development(app_origins="https://hermes-dev.apps.example", dev_mode_trusted_hosts="hermes-dev.apps.example")

    assert settings.dev_mode_trusted_host_names == ("hermes-dev.apps.example",)


def test_outside_development_mode_the_front_is_of_course_not_local():
    assert _deployed(app_origins="https://hermes-front.intranet.example").is_dev_mode is False
