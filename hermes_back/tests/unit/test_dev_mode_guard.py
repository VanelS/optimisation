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


@pytest.mark.parametrize("raw", ["0.0.0.0/1,128.0.0.0/1", "128.0.0.0/1", "10.0.0.0/7", "::/1", "2000::/3", "8000::/1"])
def test_a_range_too_wide_to_name_a_network_is_refused(raw):
    """Two halves of the address space are everyone, as ``0.0.0.0/0`` is."""
    with pytest.raises(ValueError, match="DEV_MODE_TRUSTED_CLIENTS"):
        parse_trusted_clients(raw)


@pytest.mark.parametrize("raw", ["10.0.0.0/8", "172.16.0.0/12", "192.168.1.0/24", "fd00::/8", "fe80::/10"])
def test_a_private_network_is_accepted_whole(raw):
    assert [str(network) for network in parse_trusted_clients(raw)] == [raw]


# --- the middleware ----------------------------------------------------------------------------------------------------


def _app(trusted: str = "", trusted_hosts: tuple[str, ...] = ()) -> FastAPI:
    app = FastAPI()
    app.add_middleware(DevModeLocalOnlyMiddleware, trusted=parse_trusted_clients(trusted), trusted_hosts=trusted_hosts)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.post("/api/things")
    def create_thing():
        return {"created": True}

    return app


def test_a_local_client_is_served():
    assert TestClient(_app()).get("/api/health").json() == {"ok": True}
    assert TestClient(_app(), base_url="http://localhost:8000", client=("127.0.0.1", 50000)).post("/api/things").status_code == 200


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


LOOPBACK = ("127.0.0.1", 50000)


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000", "http://localhost"])
def test_the_machine_itself_reaches_the_api_under_a_local_name(url):
    assert TestClient(_app(), base_url=url, client=LOOPBACK).get("/api/health").status_code == 200


@pytest.mark.parametrize(
    "url",
    ["http://attacker.example:8000", "http://hermes-dev.apps.example", "http://localhost.attacker.example:8000", "http://10.1.2.3:8000"],
)
def test_a_local_connection_asking_for_another_host_is_refused(url):
    """A relay on the machine (reverse proxy, tunnel, route) or a rebound DNS name: the connection is local, the caller is not."""
    answer = TestClient(_app(), base_url=url, client=LOOPBACK).get("/api/health")

    assert answer.status_code == 403
    assert answer.json() == {"detail": "Mode développement : l'API se joint par localhost ou 127.0.0.1, pas par un autre nom."}


def test_a_request_without_host_is_refused():
    async def call() -> list[dict]:
        sent: list[dict] = []

        async def receive() -> dict:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {"type": "http", "method": "GET", "path": "/api/health", "raw_path": b"/api/health", "query_string": b""}
        await _app()(
            {**scope, "headers": [], "client": LOOPBACK, "server": ("127.0.0.1", 8000), "scheme": "http", "http_version": "1.1"},
            receive,
            send,
        )
        return sent

    import asyncio

    assert asyncio.run(call())[0]["status"] == 403


def test_a_connection_without_client_address_is_refused():
    async def call() -> list[dict]:
        sent: list[dict] = []

        async def receive() -> dict:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {"type": "http", "method": "GET", "path": "/api/health", "raw_path": b"/api/health", "query_string": b""}
        headers = [(b"host", b"localhost:8000")]
        await _app()(
            {**scope, "headers": headers, "client": None, "server": ("127.0.0.1", 8000), "scheme": "http", "http_version": "1.1"},
            receive,
            send,
        )
        return sent

    import asyncio

    assert asyncio.run(call())[0]["status"] == 403


@pytest.mark.parametrize("header", ["X-Forwarded-For", "Forwarded", "X-Real-IP", "X-Forwarded-Host"])
def test_a_request_passed_on_by_a_relay_is_refused_even_from_the_machine_itself(header):
    """With ``FORWARDED_ALLOW_IPS=*`` the server takes the client address from such a header: it proves nothing."""
    client = TestClient(_app(), base_url="http://localhost:8000", client=LOOPBACK)

    answer = client.get("/api/health", headers={header: "127.0.0.1"})

    assert answer.status_code == 403
    assert answer.json() == {"detail": "Mode développement : une requête relayée par un proxy n'est pas servie."}


def test_a_relayed_request_is_refused_for_a_trusted_client_too():
    client = TestClient(_app("10.20.30.0/24"), base_url="http://10.20.30.1:8000", client=("10.20.30.40", 50000))

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health", headers={"X-Forwarded-For": "10.20.30.40"}).status_code == 403


def test_a_host_declared_as_trusted_is_served_through_its_relay():
    app = _app(trusted_hosts=("hermes-dev.apps.example",))
    relayed = TestClient(app, base_url="http://hermes-dev.apps.example", client=LOOPBACK)
    other = TestClient(app, base_url="http://other.apps.example", client=LOOPBACK)

    assert relayed.get("/api/health", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 200
    assert other.get("/api/health").status_code == 403
    assert TestClient(app, base_url="http://hermes-dev.apps.example", client=("203.0.113.9", 4242)).get("/api/health").status_code == 403


@pytest.mark.parametrize(
    "url", ["http://x.hermes-dev.apps.example", "http://hermes-dev.apps.example.attacker.example", "http://apps.example"]
)
def test_only_the_exact_trusted_host_is_served_not_a_name_that_ends_or_starts_like_it(url):
    app = _app(trusted_hosts=("hermes-dev.apps.example",))

    assert TestClient(app, base_url=url, client=LOOPBACK).get("/api/health").status_code == 403


def test_the_in_memory_test_client_is_served_whatever_its_host():
    assert TestClient(_app(), base_url="http://testserver").get("/api/health").status_code == 200


def test_the_name_of_the_test_client_read_from_a_relay_header_opens_nothing():
    """A server that trusts ``X-Forwarded-For`` would take ``testclient`` from it as the client address."""
    answer = TestClient(_app(), base_url="http://testserver").get("/api/health", headers={"X-Forwarded-For": "testclient"})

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
