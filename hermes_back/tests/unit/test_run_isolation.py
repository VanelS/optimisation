"""Heavy runs (OD generation, categorization, every control run) compute in a separate process.

A run in the API process slows the API down (Python threads share one interpreter) and its memory adds up in the
same pod. In `process` isolation each run gets a fresh process (spawn, one run per process); everything durable
still goes through the database. A process that dies (memory) fails its run; runs still waiting go to a new pool.
"""

import os
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import config
from app.core import control_store, repository
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.orchestrator import runner as runner_module
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner, run_isolation, run_processes


def _definition() -> dict:
    return {
        "control_id": "isolation_check",
        "label": "Isolation check",
        "data_ingestion": {"sources": {"data": {"mode": "csv", "separator": ";"}}},
        "data_transformation": {"engine": "python", "transform_ref": "passthrough.copy@v1"},
        "process_control": {},
    }


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A data folder of its own; the child process reads it from the environment it inherits."""
    untracked = tmp_path / "untracked"
    monkeypatch.setenv("UNTRACKED_DIR", str(untracked))
    monkeypatch.setattr(config, "get_untracked_dir", lambda: untracked)
    controls = tmp_path / "controls"
    control_store.save_version(controls, "isolation_check", _definition())
    db_path = tmp_path / "hermes.db"
    run_migrations(db_path)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "data.csv").write_text("entity;amount\nNX001;10\nNX002;20\n", encoding="utf-8")
    return {"db": db_path, "controls": controls, "inputs": inputs, "untracked": untracked}


# --- settings ------------------------------------------------------------------------------------------------------


def test_runs_go_to_processes_by_default_even_in_dev_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("HERMES_RUN_ISOLATION", raising=False)
    monkeypatch.setenv("IS_DEV_MODE", "true")
    settings = config.Settings(_env_file=None)
    assert settings.hermes_run_isolation == "process"
    monkeypatch.setattr(config, "settings", settings)
    assert run_isolation() == "process"


def test_the_isolation_comes_from_the_configuration(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HERMES_RUN_ISOLATION", "thread")
    settings = config.Settings(_env_file=None)
    monkeypatch.setattr(config, "settings", settings)
    assert run_isolation() == "thread"
    monkeypatch.setenv("HERMES_RUN_ISOLATION", "fork")
    with pytest.raises(ValidationError):
        config.Settings(_env_file=None)


def test_two_runs_at_a_time_unless_the_configuration_says_otherwise(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("HERMES_RUN_PROCESSES", raising=False)
    monkeypatch.setattr(config, "settings", config.Settings(_env_file=None))
    assert run_processes() == 2
    monkeypatch.setenv("HERMES_RUN_PROCESSES", "1")
    monkeypatch.setattr(config, "settings", config.Settings(_env_file=None))
    assert run_processes() == 1
    for invalid in ("0", "-1", "two"):
        monkeypatch.setenv("HERMES_RUN_PROCESSES", invalid)
        with pytest.raises(ValidationError):
            config.Settings(_env_file=None)


# --- a real run in a child process -------------------------------------------------------------------------------


def test_a_run_computes_in_another_process_and_its_result_is_in_the_database(workspace: dict[str, Path]):
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    try:
        submitted = runner.submit("isolation_check", {"data": "data.csv"}, inputs_root=workspace["inputs"])
        runner.wait(submitted.run_id, timeout=180)
    finally:
        runner.shutdown(wait=True)
    execution = repository.get_execution(workspace["db"], submitted.run_id)
    assert execution["status"] == repository.STATUS_SUCCEEDED, execution.get("error")
    assert execution["n_rows"] == 2
    run_log = (workspace["untracked"] / "runs" / "isolation_check" / submitted.run_id / "run.log").read_text(encoding="utf-8")
    pids = {int(line.rsplit("processus ", 1)[1].split()[0]) for line in run_log.splitlines() if "dans le processus" in line}
    assert pids and os.getpid() not in pids


def test_thread_isolation_keeps_runs_in_the_api_process(workspace: dict[str, Path]):
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    try:
        submitted = runner.submit("isolation_check", {"data": "data.csv"}, inputs_root=workspace["inputs"])
        runner.wait(submitted.run_id, timeout=120)
    finally:
        runner.shutdown(wait=True)
    assert repository.get_execution(workspace["db"], submitted.run_id)["status"] == repository.STATUS_SUCCEEDED
    run_log = (workspace["untracked"] / "runs" / "isolation_check" / submitted.run_id / "run.log").read_text(encoding="utf-8")
    assert f"dans le processus {os.getpid()}" in run_log


# --- a worker process that dies ----------------------------------------------------------------------------------


def _reserve(db_path: Path, run_id: str) -> None:
    repository.create_execution(db_path, run_id=run_id, control_id="isolation_check", control_version="v001", sources={})


def _broken() -> Future:
    future: Future = Future()
    future.set_exception(BrokenProcessPool("A child process terminated abruptly"))
    return future


def test_a_dead_worker_fails_the_run_it_was_computing_and_requeues_the_waiting_ones(
    workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch
):
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    _reserve(workspace["db"], "RUNNING01")
    repository.mark_running(workspace["db"], "RUNNING01")
    _reserve(workspace["db"], "WAITING01")
    resubmitted: list[str] = []
    monkeypatch.setattr(runner, "_submit_to_processes", lambda run_id, args: resubmitted.append(run_id) or Future())

    runner._process_args.update({"RUNNING01": ("args",), "WAITING01": ("args",)})
    runner._on_process_done("RUNNING01", _broken(), None)
    runner._on_process_done("WAITING01", _broken(), None)

    running = repository.get_execution(workspace["db"], "RUNNING01")
    assert running["status"] == repository.STATUS_FAILED
    assert running["error"] == runner_module.WORKER_DIED
    assert resubmitted == ["WAITING01"]
    assert repository.get_execution(workspace["db"], "WAITING01")["status"] == repository.STATUS_QUEUED


def test_an_ordinary_failure_is_left_to_the_run_which_already_recorded_it(workspace: dict[str, Path]):
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    _reserve(workspace["db"], "FAILED01")
    repository.mark_running(workspace["db"], "FAILED01")
    future: Future = Future()
    future.set_exception(RuntimeError("ValueError: colonne absente"))
    runner._on_process_done("FAILED01", future, None)
    assert repository.get_execution(workspace["db"], "FAILED01")["status"] == repository.STATUS_RUNNING


def test_the_audit_slot_taken_for_a_process_run_is_given_back_when_the_run_ends(workspace: dict[str, Path]):
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    runner._audit_slots.acquire(1)
    runner._process_slots.add("AUDITED01")
    done: Future = Future()
    done.set_result(None)
    runner._on_process_done("AUDITED01", done, None)
    runner._audit_slots.acquire(1)  # free again: a second audited run is admitted
    assert "AUDITED01" not in runner._process_slots
