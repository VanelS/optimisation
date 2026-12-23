"""Reprise d'un run fusionné arrêté à l'enrichissement : « continuer quand même », une seule fois."""

import threading
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fused_run_support import (
    CATEGORIZATION,
    CLEAN_ENTRIES,
    ENRICH,
    FUSED_SOURCES,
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
from app.core import admin_settings, repository
from app.core.scope import Scope
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator import runner as runner_module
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


def test_the_continue_route_refuses_a_run_out_of_scope_or_of_a_disabled_control(workspace: dict[str, Path], halted: dict):
    """Le périmètre de l'utilisateur et la désactivation du contrôle valent pour la reprise comme pour la relance."""
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    ctx = _context(workspace, runner)
    try:
        with pytest.raises(HTTPException) as outside:
            executions.continue_execution(
                halted["run_id"], ctx, USER | {"sub": "sub:u2"}, scope=Scope(all=False, user_sub="sub:u2", user_name="Bob")
            )
        admin_settings.update(workspace["controls"].parent, disabled_controls=[CATEGORIZATION])
        with pytest.raises(HTTPException) as disabled:
            executions.continue_execution(halted["run_id"], ctx, USER, scope=Scope(all=True, user_sub="sub:u1", user_name="Ada"))
    finally:
        runner.shutdown(wait=True)

    assert (outside.value.status_code, disabled.value.status_code) == (404, 404)
    assert (repository.get_execution(workspace["db"], halted["run_id"]) or {})["status"] == "halted"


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


def test_a_continue_that_cannot_reach_the_pool_leaves_the_run_halted(workspace: dict[str, Path], halted: dict):
    """L'enrichissement est fait : une reprise qui ne part pas ne coûte pas le run, il se reprend plus tard."""
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    runner.shutdown(wait=True)  # le pool n'accepte plus rien

    with pytest.raises(PoolSubmissionError):
        runner.resume(halted["run_id"], author_id="sub:u1", launched_by="Ada")

    run = repository.get_execution(workspace["db"], halted["run_id"]) or {}
    assert (run["status"], run["ended_at"]) == ("halted", halted["ended_at"])
    assert "accepted" not in run["transform_metrics"]["fusion"]
    assert ("enrichment_gaps_accepted", "succeeded") not in history(workspace, halted["run_id"])
    assert resume(workspace, halted["run_id"])["status"] == "succeeded"


def test_continue_is_refused_when_the_launch_definition_is_gone(workspace: dict[str, Path], halted: dict):
    """La version du lancement a été supprimée après un changement de champion : refus, le run reste arrêté."""
    save_controls(workspace["controls"], categorization=categorization_definition())
    (definition,) = (workspace["controls"] / CATEGORIZATION).rglob("v001.json")
    definition.unlink()

    with pytest.raises(fused_run.FusedRunError, match="définition"):
        resume(workspace, halted["run_id"])

    assert (repository.get_execution(workspace["db"], halted["run_id"]) or {})["status"] == "halted"


def test_a_resumed_run_replays_the_explicit_nulls_of_its_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Une option explicitement nulle au lancement l'est encore à la reprise : pas sa valeur par défaut."""
    definition = categorization_definition()
    definition["data_transformation"]["params"]["default_category"] = None
    workspace = make_workspace(tmp_path, monkeypatch, categorization=definition)
    halted = launch(workspace)
    assert halted["status"] == "halted", halted.get("error")

    params, _sources = fused_run.resume_inputs(halted, workspace["untracked"])

    options = params.data_transformation.params
    assert "default_category" in options and options["default_category"] is None


# --- capacité d'audit (isolation `process`) ----------------------------------------------------------------------------


def _audit_enabled(monkeypatch: pytest.MonkeyPatch, concurrent_runs: int) -> None:
    limits = audit_settings.AuditResourceLimits(
        **{**dict.fromkeys(audit_settings.AuditResourceLimits.__dataclass_fields__, 1), "concurrent_runs": concurrent_runs}
    )
    monkeypatch.setattr(fused_run, "load_audit_settings", lambda: audit_settings.AuditSettings(enabled=True, resource_limits=limits))


def _process_runner(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> tuple[ExecutionRunner, list[Future]]:
    """Isolation `process` sans processus réel : chaque envoi rend une future que le test termine lui-même.

    Même câblage que `_submit_to_processes` : la fin du processus appelle `_on_process_done`.
    """
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="process")
    futures: list[Future] = []

    def submit(run_id: str, args: tuple) -> Future:
        future: Future = Future()
        futures.append(future)
        runner._process_args[run_id] = args
        runner._futures[run_id] = future
        future.add_done_callback(lambda done, _rid=run_id: runner._on_process_done(_rid, done, None))
        return future

    monkeypatch.setattr(runner, "_submit_to_processes", submit)
    return runner, futures


def test_two_concurrent_continues_take_a_single_audit_slot(workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch):
    """Deux demandes de reprise en même temps : une seule part, et la capacité d'audit revient entière à la fin."""
    _audit_enabled(monkeypatch, concurrent_runs=2)
    runner, futures = _process_runner(workspace, monkeypatch)
    entered, gate = threading.Event(), threading.Event()
    checked = fused_run.resume_inputs
    calls: list[int] = []

    def slow_first(execution, untracked_dir):
        found = checked(execution, untracked_dir)
        calls.append(1)
        if len(calls) == 1:  # la première demande s'attarde entre sa vérification et sa réservation
            entered.set()
            gate.wait(timeout=30)
        return found

    monkeypatch.setattr(fused_run, "resume_inputs", slow_first)
    outcomes: list[str] = []

    def click(author: str) -> None:
        try:
            runner.resume(halted["run_id"], author_id=author, launched_by=author)
            outcomes.append("accepted")
        except fused_run.FusedRunError:
            outcomes.append("refused")

    first = threading.Thread(target=click, args=("sub:u1",))
    second = threading.Thread(target=click, args=("sub:u2",))
    try:
        first.start()
        assert entered.wait(timeout=30)
        second.start()
        second.join(timeout=2)  # la seconde demande arrive pendant que la première attend
        gate.set()
        first.join(timeout=30)
        second.join(timeout=30)

        assert sorted(outcomes) == ["accepted", "refused"]
        assert runner._audit_slots._active == 1
        for future in futures:
            future.set_result(None)  # le processus de calcul se termine
        assert runner._audit_slots._active == 0 and not runner._process_slots
    finally:
        gate.set()
        runner.shutdown(wait=False)


def test_a_continue_sent_before_the_launch_process_ended_keeps_one_audit_slot(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """Le run est déjà `halted` en base mais son processus n'a pas rendu la main : la reprise garde sa capacité
    d'audit, et la fin tardive du premier processus ne touche pas au second."""
    _audit_enabled(monkeypatch, concurrent_runs=2)
    runner, futures = _process_runner(workspace, monkeypatch)
    try:
        submitted = runner.submit(CATEGORIZATION, dict(FUSED_SOURCES), inputs_root=workspace["inputs"])
        runner_module._run_in_subprocess(workspace["db"], workspace["controls"], *runner._process_args[submitted.run_id])
        assert (repository.get_execution(workspace["db"], submitted.run_id) or {})["status"] == "halted"

        runner.resume(submitted.run_id, author_id="sub:u1", launched_by="Ada")

        assert runner._audit_slots._active == 1
        futures[0].set_result(None)  # le processus du lancement se termine après la reprise
        assert runner._audit_slots._active == 1 and submitted.run_id in runner._process_args
        futures[1].set_result(None)
        assert runner._audit_slots._active == 0 and not runner._process_slots
    finally:
        runner.shutdown(wait=False)


# --- la route reçoit le choix des étapes (ticket NXHMD75-3185) ---------------------------------------------------------


def _continue(workspace: dict[str, Path], run_id: str, monkeypatch: pytest.MonkeyPatch, payload) -> dict:
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *args, **kwargs: None)
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    try:
        executions.continue_execution(run_id, _context(workspace, runner), USER, scope=None, payload=payload)
        runner.wait(run_id, timeout=120)
    finally:
        runner.shutdown(wait=True)
    return repository.get_execution(workspace["db"], run_id) or {}


def test_the_continue_route_passes_the_chosen_steps(workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch):
    from app.api.schemas import ContinueRequest

    done = _continue(workspace, halted["run_id"], monkeypatch, ContinueRequest(steps={"rules_pass2": True}))

    chosen = done["transform_metrics"]["fusion"]["steps"]
    assert chosen["selection"]["rules_pass2"] is True and chosen["selection"]["q1"] is False
    assert (chosen["by"], chosen["by_name"]) == ("sub:u1", "Ada")


def test_the_continue_route_without_body_keeps_pass_one_only(workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch):
    done = _continue(workspace, halted["run_id"], monkeypatch, None)

    selection = done["transform_metrics"]["fusion"]["steps"]["selection"]
    assert [step for step, checked in selection.items() if checked] == ["rules_pass1"]


@pytest.mark.parametrize("steps_requested", [{"rules_pass1": False}, {"etape_inconnue": True}])
def test_the_continue_route_answers_422_for_an_invalid_choice(
    workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch, steps_requested: dict
):
    from app.api.schemas import ContinueRequest

    with pytest.raises(HTTPException) as refused:
        _continue(workspace, halted["run_id"], monkeypatch, ContinueRequest(steps=steps_requested))

    assert refused.value.status_code == 422
    assert repository.get_execution(workspace["db"], halted["run_id"])["status"] == "halted"


def test_the_continue_route_answers_409_for_a_step_the_gate_does_not_allow(
    workspace: dict[str, Path], halted: dict, monkeypatch: pytest.MonkeyPatch
):
    from app.api.schemas import ContinueRequest
    from app.main_pipeline_control.orchestrator import fused_gate

    monkeypatch.setattr(fused_gate.settings, "categorization_ml_enabled", False)
    monkeypatch.setattr(fused_gate.settings, "categorization_ml_mode", "off")
    gate = halted["transform_metrics"]["fusion"]["gate"]
    assert gate["available"]["ml"] is False

    with pytest.raises(HTTPException) as refused:
        _continue(workspace, halted["run_id"], monkeypatch, ContinueRequest(steps={"ml": True}))

    assert refused.value.status_code == 409 and "ml" in refused.value.detail
