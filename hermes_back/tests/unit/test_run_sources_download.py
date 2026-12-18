"""Sources d'une exécution : la liste avec leur empreinte, et le téléchargement des fichiers d'origine.

Besoin du PO : comparer des exécutions et s'assurer qu'elles ont lu les mêmes fichiers. Un run de catégorisation sert
la copie archivée à son lancement (capture), sous le nom du fichier d'origine. Les autres servent le fichier du dépôt
des entrées, seulement s'il a toujours l'empreinte lue par le run : un fichier remplacé depuis n'est plus servi (410).
"""

import hashlib
import inspect
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import executions
from app.core import repository
from app.core.migrations.runner import run_migrations
from app.services import control_trace

USER = {"sub": "jdupont", "email": "jean.dupont@example.com", "role": "controller"}


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    control_trace.clear_trusted_files()
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *args, **kwargs: None)
    db = tmp_path / "hermes.db"
    run_migrations(db)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    return SimpleNamespace(db_path=db, inputs_root=inputs, untracked_dir=tmp_path / "untracked", controls_root=tmp_path / "controls")


def _od_run(ctx: SimpleNamespace) -> Path:
    entries = ctx.inputs_root / "entries_od.csv"
    entries.write_bytes(b"Entity;PCI\nNX000;601000\n")
    repository.create_execution(
        ctx.db_path, run_id="01OD", control_id="od_data_generation", control_version="v001", sources={"entries_od": str(entries)}
    )
    repository.mark_succeeded(
        ctx.db_path,
        "01OD",
        state={"status_counts": {"ok": 1}, "source_shas": {"entries_od": _sha(entries.read_bytes())}},
        duration_s=1.0,
    )
    return entries


def _categorization_run(ctx: SimpleNamespace, tmp_path: Path) -> tuple[Path, bytes]:
    capture = tmp_path / "untracked" / "execution_captures" / "manual_entries_categorization" / "01CAT" / "c1"
    capture.mkdir(parents=True)
    content = b"Key;Entity\nK1;NX000\n"
    archived = capture / "input-0.csv"
    archived.write_bytes(content)
    current = ctx.inputs_root / "synthese_od.csv"
    current.write_bytes(b"replaced since the run\n")
    manifest = {
        "capture_root": str(capture),
        "inputs": {
            "synthese_od": {
                "archived_path": str(archived),
                "original_reference": "Synthese OD novembre.csv",
                "sha256": _sha(content),
                "size_bytes": len(content),
                "source_params": {"mode": "csv"},
            }
        },
    }
    repository.create_execution(
        ctx.db_path,
        run_id="01CAT",
        control_id="manual_entries_categorization",
        control_version="v004",
        sources={"synthese_od": str(current)},
        execution_manifest=manifest,
    )
    return archived, content


def test_the_routes_run_off_the_event_loop():
    assert not inspect.iscoroutinefunction(executions.list_run_sources)
    assert not inspect.iscoroutinefunction(executions.download_run_source)


def test_a_run_lists_its_sources_with_their_fingerprint_and_serves_them(ctx: SimpleNamespace):
    entries = _od_run(ctx)

    (listed,) = executions.list_run_sources("01OD", ctx, scope=None)
    assert listed.model_dump() == {
        "name": "entries_od",
        "filename": "entries_od.csv",
        "size_bytes": entries.stat().st_size,
        "sha256": _sha(entries.read_bytes()),
        "available": True,
    }
    response = executions.download_run_source("01OD", "entries_od", ctx, USER, scope=None)
    assert Path(response.path) == entries.resolve()
    assert response.filename == "entries_od.csv"
    with sqlite3.connect(ctx.db_path) as conn:
        events = conn.execute("SELECT author_id FROM history_events WHERE run_id = '01OD' AND action_type = 'source_downloaded'").fetchall()
    assert events == [("jdupont",)]


def test_a_source_replaced_since_the_run_is_no_longer_served(ctx: SimpleNamespace):
    entries = _od_run(ctx)
    entries.write_bytes(b"Entity;PCI\nNX999;999999\n")

    (listed,) = executions.list_run_sources("01OD", ctx, scope=None)
    assert listed.available is False
    with pytest.raises(HTTPException) as caught:
        executions.download_run_source("01OD", "entries_od", ctx, USER, scope=None)
    assert caught.value.status_code == 410


def test_a_categorization_run_serves_the_copy_archived_at_launch(ctx: SimpleNamespace, tmp_path: Path):
    archived, content = _categorization_run(ctx, tmp_path)

    (listed,) = executions.list_run_sources("01CAT", ctx, scope=None)
    assert (listed.filename, listed.sha256, listed.size_bytes, listed.available) == (
        "Synthese OD novembre.csv",
        _sha(content),
        len(content),
        True,
    )
    response = executions.download_run_source("01CAT", "synthese_od", ctx, USER, scope=None)
    assert Path(response.path) == archived.resolve()
    assert response.filename == "Synthese OD novembre.csv"


def test_an_unknown_source_or_a_path_outside_its_folder_is_refused(ctx: SimpleNamespace, tmp_path: Path):
    _od_run(ctx)
    with pytest.raises(HTTPException) as caught:
        executions.download_run_source("01OD", "inconnue", ctx, USER, scope=None)
    assert caught.value.status_code == 404

    outside = tmp_path / "secret.csv"
    outside.write_bytes(b"secret")
    repository.create_execution(
        ctx.db_path, run_id="01OUT", control_id="od_data_generation", control_version="v001", sources={"entries_od": str(outside)}
    )
    (listed,) = executions.list_run_sources("01OUT", ctx, scope=None)
    assert listed.available is False
    with pytest.raises(HTTPException) as caught:
        executions.download_run_source("01OUT", "entries_od", ctx, USER, scope=None)
    assert caught.value.status_code == 410
