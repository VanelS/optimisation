"""Activity-log routes: the API key is mandatory outside development mode.

Before this guard, an empty ``NXIXB_GP_API_KEY`` left reading, exporting and deleting the journal open to anyone.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import logs


class _Journal:
    """Stand-in for the SQLite journal: records the deletions it is asked for."""

    def __init__(self) -> None:
        self.deleted: list[str] = []

    def get_logs(self, **_filters):
        return {"total": 0, "logs": []}

    def get_logs_stats(self):
        return {"total": 0, "by_action": {}, "by_day": {}}

    def delete_logs(self, **_range):
        self.deleted.append("range")
        return 3

    def purge_old_logs(self, **_ttl):
        self.deleted.append("purge")
        return 5


ROUTES = [
    ("GET", "/api/logs"),
    ("GET", "/api/logs/stats"),
    ("GET", "/api/logs/export"),
    ("DELETE", "/api/logs"),
    ("DELETE", "/api/logs/purge"),
]


@pytest.fixture
def journal(monkeypatch):
    journal = _Journal()
    monkeypatch.setattr(logs, "log_service", journal)
    return journal


@pytest.fixture
def client(journal):
    app = FastAPI()
    app.include_router(logs.router, prefix="/api")
    return TestClient(app)


def _configure(monkeypatch, *, key: str, dev_mode: bool) -> None:
    monkeypatch.setattr(logs, "_API_KEY", key)
    monkeypatch.setattr(logs.settings, "is_dev_mode", dev_mode)


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_without_a_configured_key_every_route_is_closed_outside_development(monkeypatch, client, journal, method, path):
    _configure(monkeypatch, key="", dev_mode=False)

    response = client.request(method, path)

    assert response.status_code == 503
    assert "NXIXB_GP_API_KEY" in response.json()["detail"]
    assert journal.deleted == []


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_a_key_sent_by_the_caller_does_not_open_an_unconfigured_journal(monkeypatch, client, journal, method, path):
    _configure(monkeypatch, key="", dev_mode=False)

    response = client.request(method, path, headers={"X-API-Key": "anything"})

    assert response.status_code == 503
    assert journal.deleted == []


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_with_a_configured_key_a_missing_or_wrong_key_is_refused(monkeypatch, client, journal, method, path):
    _configure(monkeypatch, key="expected-key", dev_mode=False)

    assert client.request(method, path).status_code == 403
    assert client.request(method, path, headers={"X-API-Key": "wrong"}).status_code == 403
    assert journal.deleted == []


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_with_a_configured_key_the_right_key_is_accepted(monkeypatch, client, method, path):
    _configure(monkeypatch, key="expected-key", dev_mode=False)

    assert client.request(method, path, headers={"X-API-Key": "expected-key"}).status_code == 200


def test_development_mode_keeps_the_journal_readable_without_a_key(monkeypatch, client):
    _configure(monkeypatch, key="", dev_mode=True)

    assert client.get("/api/logs").status_code == 200


def test_development_mode_still_checks_a_configured_key(monkeypatch, client):
    _configure(monkeypatch, key="expected-key", dev_mode=True)

    assert client.get("/api/logs").status_code == 403


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_the_placeholder_of_the_example_file_is_not_a_key(monkeypatch, client, journal, method, path):
    """``NXIXB_GP_API_KEY=[TO_CHANGE]`` is what ``.env.example`` ships: known to everyone, it must open nothing."""
    _configure(monkeypatch, key="[TO_CHANGE]", dev_mode=False)

    assert client.request(method, path, headers={"X-API-Key": "[TO_CHANGE]"}).status_code == 503
    assert client.request(method, path).status_code == 503
    assert journal.deleted == []


def test_a_key_with_characters_outside_ascii_is_refused_not_an_error(monkeypatch, client):
    _configure(monkeypatch, key="expected-key", dev_mode=False)

    assert client.get("/api/logs", headers={"X-API-Key": "clé".encode("utf-8")}).status_code == 403


def test_a_configured_key_outside_ascii_is_compared_as_any_other(monkeypatch, client):
    _configure(monkeypatch, key="clé-attendue", dev_mode=False)

    assert client.get("/api/logs", headers={"X-API-Key": "clé-attendue".encode("utf-8")}).status_code == 200
    assert client.get("/api/logs", headers={"X-API-Key": "cle-attendue"}).status_code == 403
