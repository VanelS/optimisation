"""Draft envelopes survive the SQLite round trip, which drops the timezone of expires_at."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services import draft_crypto_service as crypto


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(
        crypto,
        "settings",
        SimpleNamespace(
            draft_encryption_key="k", draft_encryption_key_version="v1", previous_draft_encryption_keys="", draft_retention_days=7
        ),
    )


def test_envelope_rebuilt_from_naive_storage_decrypts():
    envelope = crypto.encrypt("owner", "wizard", 1, {"a": 1})
    # GET /session/drafts/{id} rebuilds expires_at from a naive UTC DateTime column.
    envelope["expires_at"] = datetime.fromisoformat(envelope["expires_at"]).replace(tzinfo=None).isoformat()

    assert crypto.decrypt("owner", envelope) == {"a": 1}


def test_expired_naive_envelope_is_rejected():
    envelope = crypto.encrypt("owner", "wizard", 1, {"a": 1})
    envelope["expires_at"] = "2000-01-01T00:00:00"

    with pytest.raises(ValueError, match="expired"):
        crypto.decrypt("owner", envelope)
