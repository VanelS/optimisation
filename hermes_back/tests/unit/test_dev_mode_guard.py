"""Development mode only serves local clients.

In development mode every request is treated as the administrator, without any login. Wherever the server listens
(``uvicorn --host 0.0.0.0``, a container, a deployed environment started by mistake with ``IS_DEV_MODE=true``), a client
that is not on the machine itself is refused.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.dev_mode_guard import DevModeLocalOnlyMiddleware, is_local_client, parse_trusted_clients


@pytest.mark.parametrize("host", ["127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1", "localhost", "testclient"])
def test_the_machine_itself_is_local(host):
    assert is_local_client(host) is True


@pytest.mark.parametrize(
    "host",
    [
        "10.1.2.3",
        "192.168.1.20",
        "172.17.0.1",
        "203.0.113.9",
        "0.0.0.0",
        "::",
        "fe80::1",
        "::ffff:10.1.2.3",
        "",
        None,
        "hermes.example",
        "evil-localhost",
    ],
)
def test_anything_else_is_not_local(host):
    assert is_local_client(host) is False


def test_an_address_listed_as_trusted_is_accepted_and_only_that_one():
    trusted = parse_trusted_clients("172.17.0.0/16, 10.9.8.7 ,fd00::/8")

    assert is_local_client("172.17.0.1", trusted) is True
    assert is_local_client("10.9.8.7", trusted) is True
    assert is_local_client("fd12::1", trusted) is True
    assert is_local_client("::ffff:172.17.0.1", trusted) is True
    assert is_local_client("10.9.8.8", trusted) is False
    assert is_local_client("172.18.0.1", trusted) is False


def test_no_trusted_client_by_default():
    assert parse_trusted_clients("") == ()
    assert parse_trusted_clients(" , ") == ()


@pytest.mark.parametrize("raw", ["not-an-address", "10.0.0.0/33", "0.0.0.0/0", "::/0", "*"])
def test_an_invalid_or_catch_all_entry_is_refused(raw):
    with pytest.raises(ValueError, match="DEV_MODE_TRUSTED_CLIENTS"):
        parse_trusted_clients(raw)


# --- the middleware ----------------------------------------------------------------------------------------------------


def _app(trusted: str = "") -> FastAPI:
    app = FastAPI()
    app.add_middleware(DevModeLocalOnlyMiddleware, trusted=parse_trusted_clients(trusted))

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.post("/api/things")
    def create_thing():
        return {"created": True}

    return app


def test_a_local_client_is_served():
    assert TestClient(_app()).get("/api/health").json() == {"ok": True}
    assert TestClient(_app(), client=("127.0.0.1", 50000)).post("/api/things").status_code == 200


@pytest.mark.parametrize("method", ["GET", "POST", "OPTIONS"])
def test_a_remote_client_is_refused_on_every_route_and_method(method):
    client = TestClient(_app(), client=("10.20.30.40", 50000))

    health = client.request(method, "/api/health")
    things = client.request(method, "/api/things")
    missing = client.request(method, "/nowhere")

    assert (health.status_code, things.status_code, missing.status_code) == (403, 403, 403)
    assert health.json() == {"detail": "Mode développement : seuls les clients locaux sont servis."}


def test_a_forwarded_header_does_not_make_a_remote_client_local():
    client = TestClient(_app(), client=("10.20.30.40", 50000))

    answer = client.get("/api/health", headers={"X-Forwarded-For": "127.0.0.1", "Forwarded": "for=127.0.0.1", "X-Real-IP": "127.0.0.1"})

    assert answer.status_code == 403


def test_a_trusted_client_is_served():
    assert TestClient(_app("10.20.30.0/24"), client=("10.20.30.40", 50000)).get("/api/health").status_code == 200
    assert TestClient(_app("10.20.30.0/24"), client=("10.20.31.40", 50000)).get("/api/health").status_code == 403


# --- the ``serve`` command ----------------------------------------------------------------------------------------------


@pytest.fixture
def serve(monkeypatch):
    """``python -m app.main serve``, with uvicorn replaced by a recorder."""
    import argparse

    import uvicorn

    from app import main

    started: list[str] = []
    monkeypatch.setattr(uvicorn, "run", lambda *_args, host, **_options: started.append(host))

    def run(host: str, *, dev_mode: bool) -> tuple[int, list[str]]:
        monkeypatch.setattr(main.config.settings, "is_dev_mode", dev_mode)
        return main.command_serve(argparse.Namespace(host=host, port=8000, reload=False)), started

    return run


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "10.1.2.3"])
def test_serve_refuses_development_mode_on_a_network_address(serve, host):
    assert serve(host, dev_mode=True) == (1, [])


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_serve_starts_development_mode_on_the_loopback(serve, host):
    assert serve(host, dev_mode=True) == (0, [host])


def test_serve_starts_on_every_interface_outside_development_mode(serve):
    assert serve("0.0.0.0", dev_mode=False) == (0, ["0.0.0.0"])
