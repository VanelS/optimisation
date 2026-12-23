"""Run fusionné, phase 2 : capture différée de la synthèse, puis catégorisation dans le même run."""

from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fused_run_support import CATEGORIZATION, CLEAN_ENTRIES, FUSED_SOURCES, OD, Q1, history, launch, make_workspace, resume, steps

from app.core import repository
from app.core.utils_hash import sha256_file, sha256_text
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator import runner as runner_module
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner
from app.services import audit_settings


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Écritures sans anomalie de cohérence : l'enrichissement ne bloque pas."""
    return make_workspace(tmp_path, monkeypatch, entries=CLEAN_ENTRIES)


def _synthesis(workspace: dict[str, Path], run_id: str) -> Path:
    return workspace["untracked"] / "runs" / OD / run_id / "synthese_od.csv"


def _captures(workspace: dict[str, Path], run_id: str) -> list[Path]:
    root = workspace["untracked"] / "execution_captures" / CATEGORIZATION / run_id
    return sorted(root.iterdir()) if root.is_dir() else []


def _after(monkeypatch: pytest.MonkeyPatch, name: str, effect: Any) -> None:
    """Exécute `effect()` juste après `fused_run.<name>`, dans le worker : simule un fichier modifié entre deux étapes."""
    original = getattr(fused_run, name)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        effect()
        return result

    monkeypatch.setattr(fused_run, name, wrapper)


# --- un run, deux phases -----------------------------------------------------------------------------------------------


def test_a_clean_fused_run_goes_to_the_end(workspace: dict[str, Path]):
    run = launch(workspace)

    assert run["status"] == "succeeded", run.get("error")
    # La ligne porte les compteurs de la catégorisation (lignes FDI) ; ceux de l'enrichissement restent à part.
    assert (run["n_rows"], run["status_counts"]) == (2, {"ok": 2})
    metrics = run["transform_metrics"]
    assert metrics["fdi_rows"] == 2 and metrics["fusion"]["phase"] == "categorization"
    assert metrics["enrichment"]["n_rows"] == 3 and metrics["enrichment"]["control_id"] == OD
    assert Path(run["processed_path"]).parent == workspace["untracked"] / "runs" / CATEGORIZATION / run["run_id"]
    assert history(workspace, run["run_id"]).count(("execution", "succeeded")) == 1
    # Un seul arrêt, celui du choix des étapes (le run n'a aucun KO), puis la reprise va au bout.
    assert history(workspace, run["run_id"]).count(("execution", "halted")) == 1
    assert run["transform_metrics"]["fusion"]["gate"]["reason"] == "choice"


def test_the_archived_synthesis_has_the_bytes_of_phase_one(workspace: dict[str, Path]):
    run = launch(workspace)

    entry = run["transform_metrics"]["execution_manifest"]["inputs"]["synthese_od"]
    synthesis = _synthesis(workspace, run["run_id"])
    assert entry["sha256"] == sha256_file(synthesis) == run["transform_metrics"]["enrichment"]["synthesis_sha256"]
    assert Path(entry["archived_path"]).read_bytes() == synthesis.read_bytes()
    assert entry["original_reference"] == "synthese_od.csv"
    read = entry["source_params"]
    assert (read["mode"], read["separator"], read["encoding"]) == ("csv", ";", "utf-8-sig")


def test_the_frozen_q1_is_the_one_archived(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    replaced = workspace["inputs"] / "q1.csv"
    _after(monkeypatch, "enrichment_result", lambda: replaced.write_text("Key;Macro_Category\nK1;Autre\n", encoding="utf-8"))

    run = launch(workspace)

    assert run["status"] == "succeeded", run.get("error")
    entry = run["transform_metrics"]["execution_manifest"]["inputs"]["synthese_od_q1"]
    assert (entry["sha256"], entry["original_reference"]) == (sha256_text(Q1), "q1.csv")
    assert Path(entry["archived_path"]).read_text(encoding="utf-8") == Q1


def test_a_synthesis_changed_before_capture_fails_the_run(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    def tamper() -> None:
        for synthesis in (workspace["untracked"] / "runs" / OD).glob("*/synthese_od.csv"):
            synthesis.write_text(synthesis.read_text(encoding="utf-8-sig") + "K9;FDI;Classified;1\n", encoding="utf-8-sig")

    # Entre la reprise acceptée et la capture faite par le worker : la fenêtre que la capture différée doit couvrir.
    _after(monkeypatch, "resume_inputs", tamper)

    run = launch(workspace)

    assert run["status"] == "failed" and "synthèse" in run["error"]
    assert "execution_manifest" not in run["transform_metrics"] and run["transform_metrics"]["fusion"]["phase"] == "enrichment"
    assert _captures(workspace, run["run_id"]) == []


def test_a_frozen_source_changed_before_capture_fails_the_run(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    def tamper() -> None:
        for frozen in (workspace["untracked"] / "runs" / CATEGORIZATION).glob("*/frozen_inputs/synthese_od_q1/q1.csv"):
            frozen.write_text("Key;Macro_Category\nK1;Autre\n", encoding="utf-8")

    _after(monkeypatch, "resume_inputs", tamper)

    run = launch(workspace)

    assert run["status"] == "failed" and "synthese_od_q1" in run["error"]
    assert _captures(workspace, run["run_id"]) == []


def test_steps_of_both_phases_are_done(workspace: dict[str, Path]):
    run = launch(workspace)

    found = steps(workspace, run["run_id"])
    assert {key: found[key] for key, _label in fused_run.STEPS} == dict.fromkeys((key for key, _label in fused_run.STEPS), "done")
    assert found["categorization/data_transformation/rules_pass1"] == "done"
    assert not [key for key in found if not key.startswith(("enrichment", "categorization"))]
    parents = {step["step_key"]: step["parent_key"] for step in repository.list_steps(workspace["db"], run["run_id"])}
    assert parents["categorization/data_transformation/rules_pass1"] == "categorization/data_transformation"


def test_a_plain_categorization_is_unchanged(workspace: dict[str, Path]):
    (workspace["inputs"] / "synthese.csv").write_text(CLEAN_ENTRIES, encoding="utf-8-sig")

    run = launch(workspace, sources={"synthese_od": "synthese.csv", "synthese_od_q1": "q1.csv"})

    assert run["status"] == "succeeded", run.get("error")
    assert "fusion" not in run["transform_metrics"] and "enrichment" not in run["transform_metrics"]
    assert run["transform_metrics"]["execution_manifest"]["inputs"]["synthese_od"]["original_reference"] == "synthese.csv"
    assert set(steps(workspace, run["run_id"])) == {
        "data_ingestion",
        "data_transformation",
        "data_transformation/rules_pass1",
        "process_control",
        "action",
    }
    assert not (workspace["untracked"] / "runs" / OD).exists()


# --- isolation en processus --------------------------------------------------------------------------------------------


def test_the_first_worker_call_stops_at_the_gate_and_the_resume_finishes(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """Le processus de calcul du lancement fait l'enrichissement et s'arrête à la porte ; la reprise fait la suite."""
    queued = launch(workspace, run=False)
    monkeypatch.setattr(runner_module, "_child_logging", lambda: None)

    runner_module._run_in_subprocess(workspace["db"], workspace["controls"], *queued["_worker_args"])

    stopped = repository.get_execution(workspace["db"], queued["run_id"]) or {}
    assert stopped["status"] == "halted", stopped.get("error")
    assert stopped["transform_metrics"]["fusion"]["phase"] == "enrichment"
    run = resume(workspace, queued["run_id"])
    assert run["status"] == "succeeded", run.get("error")
    assert run["transform_metrics"]["fusion"]["phase"] == "categorization" and run["n_rows"] == 2


def _process_runner(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> ExecutionRunner:
    """Isolation `process` sans processus réel : seul le lancement (côté serveur) est exercé."""
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    monkeypatch.setattr(runner, "_submit_to_processes", lambda run_id, args: Future())
    return runner


def _audit_enabled(monkeypatch: pytest.MonkeyPatch, concurrent_runs: int) -> None:
    limits = audit_settings.AuditResourceLimits(
        batch_rows=1,
        batch_bytes=1,
        resource_bytes=1,
        staging_bytes=1,
        duckdb_memory_bytes=1,
        duckdb_temp_bytes=1,
        duckdb_threads=1,
        query_timeout_seconds=1,
        page_rows=1,
        response_bytes=1,
        concurrent_runs=concurrent_runs,
    )
    monkeypatch.setattr(fused_run, "load_audit_settings", lambda: audit_settings.AuditSettings(enabled=True, resource_limits=limits))


def test_process_isolation_takes_the_audit_slot_at_launch(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """La capacité d'audit est commune à tous les runs : elle se compte au lancement, pas dans le processus de calcul."""
    _audit_enabled(monkeypatch, concurrent_runs=1)
    runner = _process_runner(workspace, monkeypatch)
    try:
        first = runner.submit(CATEGORIZATION, dict(FUSED_SOURCES), inputs_root=workspace["inputs"])
        second = runner.submit(CATEGORIZATION, dict(FUSED_SOURCES), inputs_root=workspace["inputs"])
    finally:
        runner.shutdown(wait=False)

    assert first.status == "queued" and first.run_id in runner._process_slots
    assert second.status == "failed" and second.run_id not in runner._process_slots
    assert "audit.capacity_exhausted" in (repository.get_execution(workspace["db"], second.run_id) or {})["error"]


def test_no_audit_slot_is_taken_when_the_audit_is_off(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    runner = _process_runner(workspace, monkeypatch)
    try:
        first = runner.submit(CATEGORIZATION, dict(FUSED_SOURCES), inputs_root=workspace["inputs"])
        second = runner.submit(CATEGORIZATION, dict(FUSED_SOURCES), inputs_root=workspace["inputs"])
    finally:
        runner.shutdown(wait=False)

    assert (first.status, second.status) == ("queued", "queued") and not runner._process_slots
