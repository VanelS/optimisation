"""Lecture d'un run fusionné : détail, lignes et règles par phase, sources, artefacts, suppression, relance."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fused_run_support import CATEGORIZATION, CLEAN_ENTRIES, ENTRIES, FUSED_SOURCES, OD, Q1, launch, make_workspace, through_the_gate

from app.api import controls, executions, reruns
from app.api.rows_explorer_models import ExplorerJudgeRequest
from app.api.schemas import ExecutionDetail, ExecutionRequest, RerunRequest, RerunSourceChoice, SourceReadOptions
from app.core import repository
from app.core.utils_hash import sha256_text
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

USER = {"sub": "sub:u1", "full_name": "Ada", "role": "user"}


def _context(workspace: dict[str, Path]) -> SimpleNamespace:
    return SimpleNamespace(
        db_path=workspace["db"],
        controls_root=workspace["controls"],
        inputs_root=workspace["inputs"],
        untracked_dir=workspace["untracked"],
        runner=ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread"),
    )


@pytest.fixture(autouse=True)
def _open_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executions, "ensure_in_scope", lambda *args, **kwargs: None)
    monkeypatch.setattr(controls, "reformulate_sync", lambda message, _hint="": message)


@pytest.fixture
def halted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Un run arrêté à l'enrichissement (une écriture au PCI « Missing »)."""
    workspace = make_workspace(tmp_path, monkeypatch)
    run = launch(workspace)
    assert run["status"] == "halted", run.get("error")
    ctx = _context(workspace)
    yield SimpleNamespace(ctx=ctx, run=run, run_id=run["run_id"], workspace=workspace)
    ctx.runner.shutdown(wait=True)


@pytest.fixture
def finished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Un run fusionné allé au bout (aucune anomalie de cohérence)."""
    workspace = make_workspace(tmp_path, monkeypatch, entries=CLEAN_ENTRIES)
    run = launch(workspace)
    assert run["status"] == "succeeded", run.get("error")
    ctx = _context(workspace)
    yield SimpleNamespace(ctx=ctx, run=run, run_id=run["run_id"], workspace=workspace)
    ctx.runner.shutdown(wait=True)


@pytest.fixture(params=["halted", "finished"])
def case(request: pytest.FixtureRequest) -> SimpleNamespace:
    """Les deux états d'un run fusionné, un par passage du test."""
    return request.getfixturevalue(request.param)


def _phase_dir(case: SimpleNamespace, control_id: str) -> Path:
    return case.workspace["untracked"] / "runs" / control_id / case.run_id


def _status(call) -> int:
    with pytest.raises(HTTPException) as refused:
        call()
    return refused.value.status_code


# --- détail ------------------------------------------------------------------------------------------------------------


def test_the_detail_exposes_fusion_and_enrichment(halted: SimpleNamespace):
    detail = executions.get_execution(halted.run_id, halted.ctx, scope=None)

    assert (detail["status"], detail["is_terminal"], detail["control_id"]) == ("halted", True, CATEGORIZATION)
    assert detail["transform_metrics"]["fusion"]["phase"] == "enrichment"
    assert detail["transform_metrics"]["enrichment"]["status_counts"]["ko"] == 1
    assert [step["step_key"] for step in detail["steps"]][:2] == ["enrichment", "enrichment/data_ingestion"]
    validated = ExecutionDetail.model_validate(detail)
    assert validated.status == "halted" and validated.transform_metrics["enrichment"]["n_rows"] == 3


# --- lignes et règles par phase ----------------------------------------------------------------------------------------


def test_the_rules_summary_gives_the_columns_each_rule_tests(halted: SimpleNamespace):
    """Le lien entre un contrôle et l'origine de ses anomalies : les colonnes que sa règle teste."""
    rules = executions.rules_summary(halted.run_id, halted.ctx, scope=None)

    assert {rule.rule_name: rule.columns for rule in rules} == {"pci_missing": ["PCI_Classification"], "(sans règle)": []}


def test_a_halted_run_reads_its_enrichment_rows_and_rules_by_default(halted: SimpleNamespace):
    page = executions.explore_rows(halted.run_id, halted.ctx, scope=None)
    rules = executions.rules_summary(halted.run_id, halted.ctx, scope=None)

    assert (page.control_id, page.control_version, page.total, page.identity_columns) == (OD, "v001", 3, ["Key"])
    assert {rule.rule_name: (rule.n_ko, rule.n_total) for rule in rules} == {"pci_missing": (1, 1), "(sans règle)": (0, 2)}
    assert executions.explore_rows(halted.run_id, halted.ctx, phase="enrichment", scope=None).total == 3
    assert _status(lambda: executions.explore_rows(halted.run_id, halted.ctx, phase="categorization", scope=None)) == 404


def test_a_finished_run_reads_categorization_by_default_and_enrichment_on_request(finished: SimpleNamespace):
    default = executions.explore_rows(finished.run_id, finished.ctx, scope=None)
    enrichment = executions.explore_rows(finished.run_id, finished.ctx, phase="enrichment", scope=None)

    # La catégorisation ne garde que les lignes FDI ; l'enrichissement a toutes les écritures.
    assert (default.control_id, default.total) == (CATEGORIZATION, 2)
    assert (enrichment.control_id, enrichment.total) == (OD, 3)
    assert executions.explore_rows(finished.run_id, finished.ctx, phase="categorization", scope=None).total == 2
    values = executions.explore_values(finished.run_id, finished.ctx, column="Department", phase="enrichment", scope=None)
    assert {item.value for item in values.values} == {"FDI", "OPS"}
    assert _status(lambda: executions.explore_rows(finished.run_id, finished.ctx, phase="autre", scope=None)) == 404


def test_a_phase_has_no_meaning_for_a_plain_run(finished: SimpleNamespace):
    (finished.workspace["inputs"] / "synthese.csv").write_text(CLEAN_ENTRIES, encoding="utf-8-sig")
    plain = launch(finished.workspace, sources={"synthese_od": "synthese.csv"})
    assert plain["status"] == "succeeded", plain.get("error")

    assert executions.explore_rows(plain["run_id"], finished.ctx, scope=None).total == 2
    assert _status(lambda: executions.explore_rows(plain["run_id"], finished.ctx, phase="enrichment", scope=None)) == 404


def test_enrichment_rows_cannot_be_judged(case: SimpleNamespace):
    request = ExplorerJudgeRequest(judgment="accepted", reason="vu", author="Ada", expected_count=1, status="ko")

    refused = _status(lambda: executions.judge_explored_rows(case.run_id, request, case.ctx, USER, phase="enrichment", scope=None))

    assert refused == 409
    assert repository.list_dispositions(case.ctx.db_path, OD) == []


def test_the_rows_of_a_halted_run_cannot_be_judged_by_default(halted: SimpleNamespace):
    request = ExplorerJudgeRequest(judgment="accepted", reason="vu", author="Ada", expected_count=1, status="ko")

    assert _status(lambda: executions.judge_explored_rows(halted.run_id, request, halted.ctx, USER, scope=None)) == 409


# --- sources et artefacts ----------------------------------------------------------------------------------------------


def test_sources_list_the_files_the_user_provided(case: SimpleNamespace):
    entries = (case.workspace["inputs"] / "entries.csv").read_text(encoding="utf-8")

    listed = {entry.name: entry for entry in executions.list_run_sources(case.run_id, case.ctx, scope=None)}

    # La synthèse est un produit du run, pas un fichier fourni.
    assert set(listed) == {"entries_od", "synthese_od_q1"}
    assert (listed["entries_od"].filename, listed["entries_od"].sha256, listed["entries_od"].available) == (
        "entries.csv",
        sha256_text(entries),
        True,
    )
    assert (listed["synthese_od_q1"].filename, listed["synthese_od_q1"].sha256) == ("q1.csv", sha256_text(Q1))
    assert listed["synthese_od_q1"].available is True


def test_a_replaced_input_is_no_longer_served_but_the_frozen_copy_is(halted: SimpleNamespace):
    (halted.workspace["inputs"] / "entries.csv").write_text("Key\nK9\n", encoding="utf-8")
    (halted.workspace["inputs"] / "q1.csv").write_text("Key\nK9\n", encoding="utf-8")

    listed = {entry.name: entry for entry in executions.list_run_sources(halted.run_id, halted.ctx, scope=None)}
    served = executions.download_run_source(halted.run_id, "synthese_od_q1", halted.ctx, USER, scope=None)

    assert listed["entries_od"].available is False and listed["synthese_od_q1"].available is True
    assert Path(served.path).read_text(encoding="utf-8") == Q1 and served.filename == "q1.csv"
    assert _status(lambda: executions.download_run_source(halted.run_id, "entries_od", halted.ctx, USER, scope=None)) == 410
    assert _status(lambda: executions.download_run_source(halted.run_id, "synthese_od", halted.ctx, USER, scope=None)) == 404


def test_the_artifacts_of_a_halted_run_are_those_of_its_enrichment(halted: SimpleNamespace):
    stopped = {entry.name for entry in executions.list_artifacts(halted.run_id, halted.ctx, scope=None)}

    assert {"synthese_od.csv", "full_data.csv"} <= stopped


def test_artifacts_are_listed_by_phase(finished: SimpleNamespace):
    default = {entry.name for entry in executions.list_artifacts(finished.run_id, finished.ctx, scope=None)}
    enrichment = {entry.name for entry in executions.list_artifacts(finished.run_id, finished.ctx, phase="enrichment", scope=None)}

    assert "synthese_od.csv" not in default and any(name.startswith(f"{CATEGORIZATION}_processed_") for name in default)
    assert {"synthese_od.csv", "full_data.csv"} <= enrichment
    served = executions.download_artifact(finished.run_id, "synthese_od.csv", finished.ctx, USER, phase="enrichment", scope=None)
    assert Path(served.path) == _phase_dir(finished, OD) / "synthese_od.csv"
    assert _status(lambda: executions.download_artifact(finished.run_id, "synthese_od.csv", finished.ctx, USER, scope=None)) == 404


# --- suppression -------------------------------------------------------------------------------------------------------


def test_deleting_a_fused_run_removes_both_phase_directories(case: SimpleNamespace):
    assert _phase_dir(case, OD).is_dir() and _phase_dir(case, CATEGORIZATION).is_dir()

    executions.delete_execution(case.run_id, case.ctx, USER, scope=None)

    assert repository.get_execution(case.ctx.db_path, case.run_id) is None
    assert not _phase_dir(case, OD).exists() and not _phase_dir(case, CATEGORIZATION).exists()


# --- relance -----------------------------------------------------------------------------------------------------------


def _rerun(case: SimpleNamespace, **choices: RerunSourceChoice) -> dict:
    prepared = reruns.prepare(case.run_id, case.ctx)
    request = RerunRequest(
        idempotency_key=uuid4(),
        context_token=prepared.context_token,
        control_date=None,
        sources={
            "entries_od": RerunSourceChoice(action="reuse"),
            "synthese_od_q1": RerunSourceChoice(action="reuse"),
            "mapping_categorization": RerunSourceChoice(action="remove"),
        }
        | choices,
        acknowledged_warnings=[warning.code for warning in prepared.warnings if warning.requires_acknowledgement],
    )
    accepted = reruns.submit(case.run_id, request, case.ctx, USER)
    case.ctx.runner.wait(accepted.run_id, timeout=120)
    # Une relance sans KO s'arrête elle aussi pour le choix des étapes : elle est reprise avec celles que sa porte permet.
    return through_the_gate(case.ctx.runner, case.ctx.db_path, accepted.run_id)


def test_the_rerun_context_of_a_fused_run_proposes_the_launch_sources(case: SimpleNamespace):
    prepared = reruns.prepare(case.run_id, case.ctx)

    assert [source.source_name for source in prepared.sources] == ["entries_od", "synthese_od_q1", "mapping_categorization"]
    states = {source.source_name: (source.state, source.filename) for source in prepared.sources}
    assert states["entries_od"] == ("available", "entries.csv") and states["synthese_od_q1"] == ("available", "q1.csv")
    assert prepared.blockers == [] and prepared.replay_available is False


def test_rerunning_a_halted_run_starts_a_fused_run(halted: SimpleNamespace):
    again = _rerun(halted)

    assert (again["status"], again["parent_run_id"]) == ("halted", halted.run_id)
    assert again["transform_metrics"]["fusion"]["phase"] == "enrichment"


def test_rerunning_a_finished_fused_run_starts_a_fused_run(finished: SimpleNamespace):
    complete = _rerun(finished)

    assert (complete["status"], complete["parent_run_id"]) == ("succeeded", finished.run_id)
    assert complete["transform_metrics"]["fusion"]["phase"] == "categorization"
    # Une relance refait l'enrichissement : la synthèse est celle du nouveau run, pas l'archive du run d'origine.
    assert (finished.workspace["untracked"] / "runs" / OD / complete["run_id"] / "synthese_od.csv").is_file()
    assert complete["transform_metrics"]["execution_manifest"]["parent_run_id"] == finished.run_id


def test_a_rerun_with_other_sources_gets_past_the_halt(halted: SimpleNamespace):
    (halted.workspace["inputs"] / "corrige.csv").write_text(CLEAN_ENTRIES, encoding="utf-8")

    fixed = _rerun(halted, entries_od=RerunSourceChoice(action="replace", filename="corrige.csv"))

    assert fixed["status"] == "succeeded", fixed.get("error")
    assert fixed["transform_metrics"]["enrichment"]["status_counts"].get("ko", 0) == 0


def test_a_rerun_keeps_the_enrichment_version_of_its_origin(halted: SimpleNamespace):
    """Un nouveau champion de l'enrichissement ne s'applique pas à une relance : elle rejoue les versions d'origine."""
    from fused_run_support import ENRICH, enrichment_definition, save_controls

    save_controls(halted.workspace["controls"], enrichment=enrichment_definition(transform_ref=ENRICH, rule_status="pending"))

    again = _rerun(halted)

    assert again["status"] == "halted"
    assert again["transform_metrics"]["fusion"]["enrichment_version"] == "v001"


def test_a_rerun_reads_its_sources_as_its_origin_did(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Séparateurs choisis à l'aperçu du lancement, pour une source de chaque phase : la relance relit de même."""
    workspace = make_workspace(tmp_path, monkeypatch)
    (workspace["inputs"] / "entries.csv").write_text(ENTRIES.replace(";", ","), encoding="utf-8")
    (workspace["inputs"] / "q1.csv").write_text(Q1.replace(";", ","), encoding="utf-8")
    ctx = _context(workspace)
    options = {"entries_od": SourceReadOptions(separator=","), "synthese_od_q1": SourceReadOptions(separator=",")}
    try:
        accepted = controls.start_execution(
            control_id=CATEGORIZATION,
            payload=ExecutionRequest(sources=dict(FUSED_SOURCES), source_options=options),
            ctx=ctx,
            user=USER,
        )
        ctx.runner.wait(accepted.run_id, timeout=120)
        origin = repository.get_execution(ctx.db_path, accepted.run_id) or {}
        assert origin["status"] == "halted", origin.get("error")

        again = _rerun(SimpleNamespace(ctx=ctx, run_id=accepted.run_id))
    finally:
        ctx.runner.shutdown(wait=True)

    assert again["status"] == "halted", again.get("error")
    assert again["transform_metrics"]["enrichment"]["n_rows"] == 3
    launched = fused_run.launch_of(again["transform_metrics"]["fusion"])
    assert launched["enrichment_read_options"] == {"entries_od": {"separator": ","}}
    assert launched["run_params"]["data_ingestion"]["sources"]["synthese_od_q1"]["separator"] == ","


def test_source_shas_of_a_fused_run_cover_both_phases(halted: SimpleNamespace):
    assert fused_run.source_shas(halted.run) == {"entries_od": sha256_text(ENTRIES), "synthese_od_q1": sha256_text(Q1)}
