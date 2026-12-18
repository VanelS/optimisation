"""Limites de la trace de contrôle et du lien de catégorisation, multipliées par dix le 2026-12-18.

Quand la trace dépasse une limite, elle est marquée incomplète (``budget_exceeded``). Le run reste pourtant
réussi, mais les évaluations et la table des lignes de la catégorisation, qui en dépendent, répondent 409
(« les évaluations ne sont pas encore ouvertes »). Même effet si le lien vers la catégorisation n'est pas écrit
au-delà de 100 000 lignes. Les limites d'avant (2 millions d'événements, soit lignes × règles du juge,
128 Mo, 30 secondes, 100 000 lignes liées) bloquaient des runs réels.
"""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from app.services import control_trace
from app.services.control_trace import ControlTraceWriter, make_output_link, read_output_link, write_output_link


def _writer(tmp_path: Path) -> ControlTraceWriter:
    return ControlTraceWriter(tmp_path, "01RUN", {"rules": []})


def _observe(writer: ControlTraceWriter) -> None:
    mask = pd.Series([True, False, True])
    writer.observe_rule(
        rule_order=0,
        rule=SimpleNamespace(enabled=True, status="ko"),
        predicate=mask,
        eligible=mask,
        assigned=mask,
        status_before=pd.Series(["ok", "ok", "ok"]),
        conditions=[mask],
    )


def test_a_trace_beyond_two_million_events_is_still_written(tmp_path: Path):
    writer = _writer(tmp_path)
    writer.events = 2_000_000

    _observe(writer)

    assert writer.events == 2_000_003


def test_trace_work_beyond_128_megabytes_and_30_seconds_is_still_accepted(tmp_path: Path):
    writer = _writer(tmp_path)
    writer.bytes = 200 * 1024 * 1024
    writer.spent = 60.0

    writer._check()


def test_the_raised_limits_still_stop_a_runaway_trace(tmp_path: Path):
    writer = _writer(tmp_path)
    writer.events = 20_000_000
    with pytest.raises(ValueError, match="trace event budget exceeded"):
        _observe(writer)

    writer = _writer(tmp_path)
    writer.spent = 301.0
    with pytest.raises(ValueError, match="trace budget exceeded"):
        writer._check()


def test_the_trace_files_are_read_up_to_the_size_they_may_be_written_at():
    assert control_trace.MAX_TRACE_BYTES == control_trace.TraceLimits().max_bytes == 1280 * 1024 * 1024


def test_a_categorization_of_150000_rows_keeps_its_link(tmp_path: Path):
    frame = pd.DataFrame({"Key": [f"K{index}" for index in range(150_000)]})
    uids = [f"{index:064x}" for index in range(150_000)]

    link = make_output_link(frame, "01RUN", "invocation", uids)
    write_output_link(tmp_path, link)

    assert link["row_count"] == 150_000
    assert read_output_link(tmp_path, "01RUN", frame) == link
