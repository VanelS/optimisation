"""Memory measurements (added to chase an out-of-memory) cost time on every run: deep DataFrame sizes and forced
garbage collections. They run only in debug mode (LOG_LEVEL=DEBUG)."""

import pandas as pd
import pytest

from app import config
from app.core import mem_debug


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(mem_debug.gc, "collect", lambda *args: seen.append("gc") or 0)
    original = pd.DataFrame.memory_usage

    def measured(self, *args, **kwargs):
        seen.append("memory_usage")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pd.DataFrame, "memory_usage", measured)
    return seen


def test_outside_debug_mode_nothing_is_measured(calls: list[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config.settings, "log_level", "INFO")
    assert mem_debug.log_mem("step", collect=True) == {}
    mem_debug.log_dataframe_mem("frame", pd.DataFrame({"a": ["x"] * 10}))
    assert calls == []


def test_in_debug_mode_memory_is_measured(calls: list[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config.settings, "log_level", "debug")
    mem_debug.log_mem("step", collect=True)
    mem_debug.log_dataframe_mem("frame", pd.DataFrame({"a": ["x"] * 10}))
    assert calls[0] == "gc" and "memory_usage" in calls
