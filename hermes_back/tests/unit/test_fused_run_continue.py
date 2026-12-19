"""Reprise d'un run fusionné arrêté à l'enrichissement : « continuer quand même », une seule fois."""

from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fused_run_support import (
    CATEGORIZATION,
    CLEAN_ENTRIES,
    ENRICH,
    OD,
    categorization_definition,
    enrichment_definition,
    history,
    launch,
    make_workspace,
    resume,
    save_controls,
    steps,
)

from app.api import executions
from app.core import repository
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner, PoolSubmissionError
from app.services import audit_settings


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Une écriture a un PCI « Missing » : l'enrichissement s'arrête sur ce KO de cohérence."""
    return make_workspace(tmp_path, monkeypatch)


@pytest.fixture
def halted(workspace: dict[str, Path]) -> dict:
    run = launch(workspace)
    assert run["status"] == "halted", run.get("error")
    return run


def _synthesis(workspace: dict[str, Path], run_id: str) -> Path:
    return workspace["untracked"] / "runs" / OD / run_id / "synthese_od.csv"


# --- reprise -----------------------------------------------------------------------------------------------------------


def test_a_halted_run_continues_to_the_end(workspace: dict[str, Path], halted: dict):
    run = resume(workspace, halted["run_id"])

    assert run["status"] == "succeeded", run.get("error")
    assert [row["run_id"] for row in repository.list_executions(workspace["db"])] == [halted["run_id"]]
    assert (run["n_rows"], run["status_counts"]) == (2, {"ok": 2})
    fusion = run["transform_metrics"]["fusion"]
    assert fusion["phase"] == "categorization"
    assert {key: fusion["accepted"][key] for key in ("by", "by_name", "ko")} == {"by": "sub:u1", "by_name": "Ada", "ko": 1}
    assert fusion["accepted"]["at"]
    assert run["transform_metrics"]["enrichment"]["status_counts"]["ko"] == 1
    events = history(workspace, run["run_id"])
    assert ("enrichment_gaps_accepted", "succeeded") in events
    assert events.index(("execution", "halted")) < events.index(("execution", "succeeded"))


def test_a_resumed_run_has_the_steps_and_durations_of_both_phases(workspace: dict[str, Path], halted: dict):
    run = resume(workspace, halted["run_id"])

    found = steps(workspace, run["run_id"])
    assert {key: found[key] for key, _label in fused_run.STEPS} == dict.fromkeys((key for key, _label in fused_run.STEPS), "done")
    assert list(found)[: len(fused_run.STEPS)] == [key for key, _label in fused_run.STEPS]
    assert {"enrichment/action", "data_ingestion", "action"} <= set(run["node_durations"])
    assert run["duration_s"] >= run["transform_metrics"]["enrichment"]["duration_s"]
    assert run["ended_at"] >= halted["ended_at"]


def test_continue_works_once(workspace: dict[str, Path], halted: dict):
    resume(workspace, halted["run_id"])

    with pytest.raises(fused_run.FusedRunError, match="arrêté"):
        resume(workspace, halted["run_id"])


def test_continue_is_refused_when_the_synthesis_changed(workspace: dict[str, Path], halted: dict):
    synthesis = _synthesis(workspace, halted["run_id"])
    synthesis.write_text(synthesis.read_text(encoding="utf-8-sig") + "K9;FDI;Classified;1\n", encoding="utf-8-sig")

    with pytest.raises(fused_run.FusedRunError, match="synthèse"):
        resume(workspace, halted["run_id"])

    run = repository.get_execution(workspace["db"], halted["run_id"]) or {}
    assert run["status"] == "halted" and "accepted" not in run["transform_metrics"]["fusion"]
    assert ("enrichment_gaps_accepted", "succeeded") not in history(workspace, halted["run_id"])


def test_continue_uses_the_versions_pinned_at_launch(workspace: dict[str, Path], halted: dict):
    """Un nouveau champion des deux contrôles entre l'arrêt et la reprise ne change rien au run repris."""
    newer = categorization_definition()
    newer["data_transformation"]["params"]["default_category"] = "Nouveau défaut"
    save_controls(
        workspace["controls"], enrichment=enrichment_definition(transform_ref=ENRICH, rule_status="pending"), categorization=newer
    )

    run = resume(workspace, halted["run_id"])

    assert run["status"] == "succeeded", run.get("error")
    manifest = run["transform_metrics"]["execution_manifest"]
    assert (run["control_version"], manifest["control_version"]) == ("v001", "v001")
    assert manifest["definition"]["original_reference"] == "v001.json"
    assert "default_category" not in manifest["options"]
    assert run["transform_metrics"]["enrichment"]["control_version"] == "v001"


def test_continue_on_a_run_that_is_not_halted_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    workspace = make_workspace(tmp_path, monkeypatch, entries=CLEAN_ENTRIES)
    finished = launch(workspace)
    assert finished["status"] == "succeeded", finished.get("error")
    (workspace["inputs"] / "synthese.csv").write_text(CLEAN_ENTRIES, encoding="utf-8-sig")
    plain = launch(workspace, sources={"synthese_od": "synthese.csv"})

    for run_id in (finished["run_id"], plain["run_id"], "INCONNU"):
        with pytest.raises(fused_run.FusedRunError, match="arrêté"):
            resume(workspace, run_id)

    assert (repository.get_execution(workspace["db"], finished["run_id"]) or {})["status"] == "succeeded"


def test_process_isolation_takes_the_audit_slot_again_on_continue(
    workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch
):
    limits = audit_settings.AuditResourceLimits(**dict.fromkeys(audit_settings.AuditResourceLimits.__dataclass_fields__, 1))
    monkeypatch.setattr(fused_run, "load_audit_settings", lambda: audit_settings.AuditSettings(enabled=True, resource_limits=limits))
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    monkeypatch.setattr(runner, "_submit_to_processes", lambda run_id, args: Future())
    try:
        submitted = runner.resume(halted["run_id"], author_id="sub:u1", launched_by="Ada")
    finally:
        runner.shutdown(wait=False)

    assert submitted.status == "queued" and halted["run_id"] in runner._process_slots


# --- route -------------------------------------------------------------------------------------------------------------


def _context(workspace: dict[str, Path], runner: ExecutionRunner) -> SimpleNamespace:
    return SimpleNamespace(
        db_path=workspace["db"], controls_root=workspace["controls"], untracked_dir=workspace["untracked"], runner=runner
    )


USER = {"sub": "sub:u1", "full_name": "Ada", "role": "user"}


def test_the_continue_route_accepts_then_refuses(workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *args, **kwargs: None)
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    try:
        accepted = executions.continue_execution(halted["run_id"], _context(workspace, runner), USER, scope=None)
        runner.wait(halted["run_id"], timeout=120)
        with pytest.raises(HTTPException) as refused:
            executions.continue_execution(halted["run_id"], _context(workspace, runner), USER, scope=None)
    finally:
        runner.shutdown(wait=True)

    assert (accepted.run_id, accepted.control_id, accepted.control_version, accepted.status) == (
        halted["run_id"],
        CATEGORIZATION,
        "v001",
        "queued",
    )
    assert refused.value.status_code == 409 and "arrêté" in refused.value.detail
    run = repository.get_execution(workspace["db"], halted["run_id"]) or {}
    assert run["status"] == "succeeded" and run["transform_metrics"]["fusion"]["accepted"]["by_name"] == "Ada"


def test_the_continue_route_answers_404_for_an_unknown_run(workspace: dict[str, Path]):
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    try:
        with pytest.raises(HTTPException) as missing:
            executions.continue_execution("INCONNU", _context(workspace, runner), USER, scope=None)
    finally:
        runner.shutdown(wait=True)

    assert missing.value.status_code == 404


def test_the_detail_hides_launch_data_and_paths(workspace: dict[str, Path], halted: dict):
    public = executions._public_execution(halted)

    assert "launch" not in public["transform_metrics"]["fusion"]
    assert str(workspace["untracked"]) not in str(public["transform_metrics"])
    assert public["transform_metrics"]["enrichment"]["status_counts"]["ko"] == 1
    assert "launch" in halted["transform_metrics"]["fusion"]


def test_a_continue_that_cannot_reach_the_pool_fails_the_run(workspace: dict[str, Path], halted: dict):
    """Une fois la reprise réservée, le run ne peut pas rester en file sans worker : l'envoi refusé le met en échec."""
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    runner.shutdown(wait=True)  # le pool n'accepte plus rien

    with pytest.raises(PoolSubmissionError):
        runner.resume(halted["run_id"], author_id="sub:u1", launched_by="Ada")

    run = repository.get_execution(workspace["db"], halted["run_id"]) or {}
    assert run["status"] == "failed" and run["submission_error"]
