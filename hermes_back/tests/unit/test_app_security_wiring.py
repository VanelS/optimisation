"""The security guards as the real application mounts them.

``app.api.app`` configures logging and builds the application when it is imported: the factory is therefore run in a
child process, once outside development mode and once in development mode, and the tests read what it answered.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PARENT_DOMAIN = ".mycaas.intramycompany.fr"  # as read back, attributes in lower case
FRONT = "https://hermes-front.mycaas.intraMyCompany.fr"
API = "https://hermes-back.mycaas.intraMyCompany.fr"
MLFLOW_URI = "sqlite:////srv/hermes/private/mlflow.db"
CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

PROBE = r"""
import json
import os
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import auth
from app.api.app import create_app
from app.config import settings
from app.core import tracking
from app.services.auth.setup import get_auth_service

BASE = os.environ["PROBE_BASE_URL"]
FRONT = settings.cors_origins[0]
SECURITY = ("x-content-type-options", "x-frame-options", "referrer-policy", "content-security-policy", "strict-transport-security")
out = {}


def cookies(response):
    return response.headers.get_list("set-cookie")


def security(response):
    return {name: response.headers.get(name) for name in SECURITY}


def value_of(set_cookies, name):
    for cookie in set_cookies:
        first = cookie.split(";")[0]
        if first.startswith(name + "=") and "Max-Age=0" not in cookie:
            return first.split("=", 1)[1]
    return None


def answer(response):
    try:
        detail = response.json().get("detail")
    except Exception:
        detail = None
    return {"status": response.status_code, "detail": detail, "cookies": cookies(response), "location": response.headers.get("location")}


app = create_app()
tracking.warnings.append("amorçage MLflow impossible (sqlite:////srv/hermes/private/mlflow.db) : [Errno 2]")
if not settings.is_dev_mode:
    async def exchanged(_request):
        return {"id_token": "signed", "access_token": "access", "refresh_token": "refresh"}

    claims = {"sub": "u-1", "email": "alice@example.com", "given_name": "Alice", "family_name": "Martin"}
    auth.oauth = SimpleNamespace(MyCompany=SimpleNamespace(authorize_access_token=exchanged))
    app.dependency_overrides[get_auth_service] = lambda: SimpleNamespace(parse_and_validate_id_token=lambda _token: claims)

with TestClient(app, base_url=BASE, follow_redirects=False, raise_server_exceptions=False) as local:
    remote = TestClient(app, base_url=BASE, follow_redirects=False, client=("203.0.113.9", 4242))
    trusted = TestClient(app, base_url=BASE, follow_redirects=False, client=("198.51.100.7", 4242))

    out["documentation"] = {path: local.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")}
    health = local.get("/api/health")
    out["health"] = {"status": health.status_code, "body": health.json(), "security": security(health)}
    out["security_of_a_missing_route"] = security(local.get("/api/nowhere"))
    out["security_of_the_documentation"] = security(local.get("/docs"))
    out["remote"] = {"health": remote.get("/api/health").status_code, "controls": remote.get("/api/controls").status_code}
    out["trusted"] = {"health": trusted.get("/api/health").status_code}
    loopback = ("127.0.0.1", 5555)
    by_name = TestClient(app, base_url="http://localhost:8000", follow_redirects=False, client=loopback)
    by_another_name = TestClient(app, base_url="http://attacker.example:8000", follow_redirects=False, client=loopback)
    by_trusted_name = TestClient(app, base_url="http://hermes-dev.apps.example", follow_redirects=False, client=loopback)
    out["loopback"] = {
        "local_name": by_name.get("/api/health").status_code,
        "relayed": by_name.get("/api/health", headers={"X-Forwarded-For": "203.0.113.9"}).status_code,
        "another_name": by_another_name.get("/api/controls").status_code,
        "trusted_name_relayed": by_trusted_name.get("/api/health", headers={"X-Forwarded-For": "203.0.113.9"}).status_code,
    }
    out["logs"] = {
        "without_key": local.get("/api/logs").status_code,
        "purge_with_key_and_no_origin": local.delete("/api/logs/purge", headers={"X-API-Key": "probe-key"}).status_code,
    }

    if settings.is_dev_mode:
        invalid = "/api/controls/NOT_A_VALID_ID"
        out["invalid_identifier"] = {
            "rules": answer(local.get(f"{invalid}/categorization-rules")),
            "tables": answer(local.get(f"{invalid}/reference-tables")),
            "planning": answer(local.put(f"{invalid}/planning", json={"risk_level": "low"}, headers={"Origin": FRONT})),
        }
        out["sign_in"] = answer(local.get("/api/login"))
    else:
        out["sign_in"] = answer(local.get("/api/openid"))
        local.cookies.clear()  # the calls below state their cookies themselves
        session = value_of(out["sign_in"]["cookies"], settings.session_cookie_name)
        csrf = value_of(out["sign_in"]["cookies"], settings.csrf_cookie_name)
        jar = {"Cookie": f"{settings.session_cookie_name}={session}; {settings.csrf_cookie_name}={csrf}", "X-CSRF-Token": csrf}
        write = "/api/session/drafts/decrypt"
        out["origin"] = {
            "session_without_origin": answer(local.post(write, json={}, headers=jar)),
            "session_with_a_foreign_origin": answer(local.post(write, json={}, headers={**jar, "Origin": "https://other.mycaas.intraMyCompany.fr"})),
            "session_with_the_front_origin": answer(local.post(write, json={}, headers={**jar, "Origin": FRONT})),
            "no_session_no_origin": answer(local.post("/api/session/lock")),
        }
        out["sign_out"] = answer(local.post("/api/logout", headers={**jar, "Origin": FRONT}))
        out["lock"] = answer(local.post("/api/session/lock", headers={**jar, "Origin": FRONT}))

print("PROBE-RESULT " + json.dumps(out))
"""


def _probe(directory: Path, **overrides: str) -> dict:
    script = directory / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    env = {
        **os.environ,
        "PYTHONPATH": str(BACKEND_ROOT),
        "DATA_DIR": str(directory / "data"),
        "UNTRACKED_DIR": str(directory / "untracked"),
        "API_HOST": "127.0.0.1",
        "SECRET_KEY": "k" * 32,
        "SESSION_PEPPER": "p" * 32,
        "DRAFT_ENCRYPTION_KEY": "d" * 32,
        "TOKEN_ENCRYPTION_KEY": "t" * 32,
        "SESSION_COOKIE_DOMAIN": "",
        "SESSION_COOKIE_SAMESITE": "lax",
        "NXIXB_GP_API_KEY": "probe-key",
        "MLFLOW_TRACKING": "off",
        "MLFLOW_TRACES": "off",
        "MLFLOW_TRACKING_URI": MLFLOW_URI,
        "HERMES_LLM_ENABLED": "false",
        "USE_OPENAI_COMPATIBLE": "false",
        "HERMES_DEV_ROLE": "",
        "DEV_MODE_TRUSTED_CLIENTS": "",
        "DEV_MODE_TRUSTED_HOSTS": "",
        "DEBUG": "false",
        "LOG_LEVEL": "WARNING",
        "PROBE_BASE_URL": API,
        **overrides,
    }
    done = subprocess.run(
        [sys.executable, str(script)], cwd=BACKEND_ROOT, env=env, capture_output=True, text=True, timeout=180, check=False
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("PROBE-RESULT ")]
    assert done.returncode == 0 and lines, f"the application did not start:\n{done.stdout[-2000:]}\n{done.stderr[-4000:]}"
    return json.loads(lines[-1].removeprefix("PROBE-RESULT "))


@pytest.fixture(scope="module")
def deployed(tmp_path_factory) -> dict:
    return _probe(tmp_path_factory.mktemp("deployed"), IS_DEV_MODE="false", APP_ORIGINS=FRONT)


@pytest.fixture(scope="module")
def development(tmp_path_factory) -> dict:
    return _probe(
        tmp_path_factory.mktemp("development"),
        IS_DEV_MODE="true",
        APP_ORIGINS="http://localhost:4200",
        PROBE_BASE_URL="http://localhost:8000",
        DEV_MODE_TRUSTED_CLIENTS="198.51.100.0/24",
        DEV_MODE_TRUSTED_HOSTS="hermes-dev.apps.example",
    )


def _named(cookies: list[str], name: str) -> list[str]:
    return [cookie for cookie in cookies if cookie.startswith(f"{name}=")]


def _attributes(cookie: str) -> set[str]:
    return {part.strip().lower() for part in cookie.split(";")[1:]}


# --- outside development mode ------------------------------------------------------------------------------------------


def test_deployed_the_interactive_documentation_is_not_served(deployed):
    assert deployed["documentation"] == {"/docs": 404, "/redoc": 404, "/openapi.json": 404}


def test_deployed_the_health_route_no_longer_tells_where_mlflow_stores_its_data(deployed):
    health = deployed["health"]

    assert health["status"] == 200
    assert set(health["body"]) == {"name", "version", "mlflow_tracking", "mlflow_traces", "mlflow_tracking_uri", "warnings"}
    assert health["body"]["mlflow_tracking_uri"] == ""
    assert "private" not in json.dumps(health["body"])


def test_deployed_the_health_route_says_that_tracking_warns_without_the_detail(deployed):
    """The warning held the MLflow address: outside development mode it stays in the server logs."""
    assert deployed["health"]["body"]["warnings"] == ["Suivi MLflow en avertissement : détail dans les journaux du serveur."]


def test_deployed_every_answer_carries_the_security_headers(deployed):
    expected = {
        "x-content-type-options": "nosniff",
        "x-frame-options": "DENY",
        "referrer-policy": "no-referrer",
        "content-security-policy": CSP,
        "strict-transport-security": "max-age=31536000",
    }

    assert deployed["health"]["security"] == expected
    assert deployed["security_of_a_missing_route"] == expected


def test_deployed_clients_come_from_the_network_as_they_must(deployed):
    assert deployed["remote"]["health"] == 200
    assert deployed["remote"]["controls"] == 401


def test_deployed_the_journal_asks_for_its_key_and_its_caller_needs_no_origin(deployed):
    assert deployed["logs"] == {"without_key": 403, "purge_with_key_and_no_origin": 200}


def test_deployed_signing_in_sets_a_session_cookie_for_the_api_host_alone(deployed):
    sign_in = deployed["sign_in"]
    current, legacy = _named(sign_in["cookies"], "hermes_session")

    assert (sign_in["status"], sign_in["location"]) == (307, f"{FRONT}/sso")
    assert {"httponly", "secure", "samesite=lax", "path=/", "max-age=28800"} <= _attributes(current)
    assert not any(attribute.startswith("domain=") for attribute in _attributes(current))
    assert {f"domain={PARENT_DOMAIN}", "max-age=0"} <= _attributes(legacy)
    assert legacy.split(";")[0] == 'hermes_session=""'


def test_deployed_the_csrf_cookie_stays_readable_by_the_front(deployed):
    (csrf,) = _named(deployed["sign_in"]["cookies"], "hermes_csrf")

    assert {f"domain={PARENT_DOMAIN}", "secure", "samesite=lax", "path=/"} <= _attributes(csrf)
    assert "httponly" not in _attributes(csrf)


def test_deployed_a_write_made_with_a_session_needs_the_origin_of_the_front(deployed):
    origin = deployed["origin"]

    assert (origin["session_without_origin"]["status"], origin["session_without_origin"]["detail"]) == (403, "Origin required")
    assert (origin["session_with_a_foreign_origin"]["status"], origin["session_with_a_foreign_origin"]["detail"]) == (
        403,
        "Origin not allowed",
    )
    assert origin["session_with_the_front_origin"]["status"] == 422


def test_deployed_a_call_without_session_is_not_stopped_by_the_origin_check(deployed):
    """It goes on to the route, which refuses it for its own reason (here the missing CSRF token)."""
    answer = deployed["origin"]["no_session_no_origin"]

    assert (answer["status"], answer["detail"]) == (403, "CSRF validation failed")


@pytest.mark.parametrize(("action", "status"), [("sign_out", 307), ("lock", 200)])
def test_deployed_signing_out_and_locking_remove_the_session_cookie_on_both_scopes(deployed, action, status):
    current, legacy = _named(deployed[action]["cookies"], "hermes_session")

    assert deployed[action]["status"] == status
    assert "max-age=0" in _attributes(current) and "max-age=0" in _attributes(legacy)
    assert not any(attribute.startswith("domain=") for attribute in _attributes(current))
    assert f"domain={PARENT_DOMAIN}" in _attributes(legacy)


def test_deployed_signing_out_removes_the_csrf_cookie_where_it_was_set(deployed):
    (csrf,) = _named(deployed["sign_out"]["cookies"], "hermes_csrf")

    assert {f"domain={PARENT_DOMAIN}", "max-age=0"} <= _attributes(csrf)


# --- development mode ----------------------------------------------------------------------------------------------------


def test_development_keeps_the_interactive_documentation(development):
    assert development["documentation"] == {"/docs": 200, "/redoc": 200, "/openapi.json": 200}
    assert development["security_of_the_documentation"]["content-security-policy"] is None
    assert development["security_of_the_documentation"]["x-content-type-options"] == "nosniff"


def test_development_keeps_the_mlflow_address_in_the_health_answer(development):
    assert development["health"]["body"]["mlflow_tracking_uri"] == MLFLOW_URI


def test_development_sends_no_strict_transport_security(development):
    assert development["health"]["security"]["strict-transport-security"] is None
    assert development["health"]["security"]["content-security-policy"] == CSP


def test_development_serves_the_machine_itself_and_refuses_the_network(development):
    assert development["health"]["status"] == 200
    assert development["remote"] == {"health": 403, "controls": 403}


def test_development_serves_a_client_declared_as_trusted(development):
    assert development["trusted"] == {"health": 200}


def test_development_refuses_a_local_connection_that_is_relayed_or_asks_for_another_host(development):
    assert development["loopback"] == {"local_name": 200, "relayed": 403, "another_name": 403, "trusted_name_relayed": 200}


def test_development_keeps_the_detail_of_the_tracking_warnings(development):
    assert any("private/mlflow.db" in warning for warning in development["health"]["body"]["warnings"])


def test_deployed_there_is_no_such_restriction_on_hosts_or_relays(deployed):
    """Outside development mode the application is behind its route: every request is relayed, under its public name."""
    assert deployed["loopback"] == {"local_name": 200, "relayed": 200, "another_name": 401, "trusted_name_relayed": 200}


def test_an_invalid_identifier_is_answered_as_a_client_error_on_every_route(development):
    """These routes used to crash (500, without the security headers) on an identifier the store refuses."""
    statuses = {name: answer["status"] for name, answer in development["invalid_identifier"].items()}

    assert statuses == {"rules": 422, "tables": 422, "planning": 422}


def test_development_sign_in_sets_plain_local_cookies(development):
    sign_in = development["sign_in"]
    (session,) = _named(sign_in["cookies"], "hermes_session")
    (csrf,) = _named(sign_in["cookies"], "hermes_csrf")

    assert sign_in["status"] == 307
    for cookie in (session, csrf):
        assert "samesite=lax" in _attributes(cookie)
        assert "secure" not in _attributes(cookie)
        assert not any(attribute.startswith("domain=") for attribute in _attributes(cookie))
    assert "httponly" in _attributes(session)
