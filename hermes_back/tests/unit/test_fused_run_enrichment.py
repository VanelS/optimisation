"""Run fusionné, phase 1 : lancement, enrichissement dans le même run, arrêt sur KO de cohérence."""

from pathlib import Path

import pytest
from fused_run_support import (
    CATEGORIZATION,
    ENRICH,
    FUSED_SOURCES,
    OD,
    Q1,
    enrichment_definition,
    history,
    launch,
    make_workspace,
    steps,
)

from app.core import repository
from app.core.utils_hash import sha256_file, sha256_text
from app.main_pipeline_control.orchestrator import fused_run
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner
from app.main_pipeline_control.step2_data_transformation.transform.categorization_steps import ORDER


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    return make_workspace(tmp_path, monkeypatch)


def _phase_dir(workspace: dict[str, Path], control_id: str, run_id: str) -> Path:
    return workspace["untracked"] / "runs" / control_id / run_id


# --- lancement ---------------------------------------------------------------------------------------------------------


def test_a_fused_launch_creates_one_execution_without_manifest(workspace: dict[str, Path]):
    run = launch(workspace, run=False)

    assert [row["run_id"] for row in repository.list_executions(workspace["db"])] == [run["run_id"]]
    assert (run["control_id"], run["control_version"], run["status"]) == (CATEGORIZATION, "v001", "queued")
    assert set(run["sources"]) == set(FUSED_SOURCES)
    metrics = run["transform_metrics"]
    assert "execution_manifest" not in metrics
    fusion = metrics["fusion"]
    assert (fusion["enrichment_control_id"], fusion["enrichment_version"], fusion["phase"]) == (OD, "v001", "enrichment")
    assert not (workspace["untracked"] / "execution_captures").exists()


def test_own_sources_are_frozen_at_launch(workspace: dict[str, Path]):
    run = launch(workspace, run=False)
    (workspace["inputs"] / "q1.csv").write_text("Key;Macro_Category\nK1;Autre\n", encoding="utf-8")

    frozen = run["transform_metrics"]["fusion"]["frozen_sources"]

    assert set(frozen) == {"synthese_od_q1"}
    entry = frozen["synthese_od_q1"]
    copy = Path(entry["path"])
    assert copy == _phase_dir(workspace, CATEGORIZATION, run["run_id"]) / "frozen_inputs" / "synthese_od_q1" / "q1.csv"
    assert copy.read_text(encoding="utf-8") == Q1
    assert (entry["original_reference"], entry["sha256"]) == ("q1.csv", sha256_text(Q1))


def test_a_refused_fused_launch_creates_nothing(workspace: dict[str, Path]):
    with pytest.raises(fused_run.FusedRunError, match="entries_od"):
        launch(workspace, sources={"synthese_od_q1": "q1.csv"}, run=False)

    assert repository.list_executions(workspace["db"]) == []
    assert not (workspace["untracked"] / "runs").exists()


def test_a_missing_source_file_refuses_the_launch(workspace: dict[str, Path]):
    (workspace["inputs"] / "entries.csv").unlink()

    with pytest.raises(fused_run.FusedRunError, match="entries_od"):
        launch(workspace, run=False)

    assert repository.list_executions(workspace["db"]) == []
    assert not (workspace["untracked"] / "runs").exists()


def test_a_replayed_reservation_leaves_no_frozen_copy(workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """La réservation rend un autre run (clé de relance déjà servie) : les copies figées de cette tentative sont retirées."""
    first = launch(workspace, run=False)
    monkeypatch.setattr(repository, "create_execution", lambda *args, **kwargs: first["run_id"])

    replayed = launch(workspace, run=False, run_id="01REPLAYED")

    assert replayed["run_id"] == first["run_id"]
    assert not (workspace["untracked"] / "runs" / CATEGORIZATION / "01REPLAYED").exists()
    assert Path(first["transform_metrics"]["fusion"]["frozen_sources"]["synthese_od_q1"]["path"]).is_file()


def test_a_launch_with_the_synthesis_stays_a_plain_categorization(workspace: dict[str, Path]):
    (workspace["inputs"] / "synthese.csv").write_text("Key;Department\nK1;FDI\n", encoding="utf-8-sig")

    run = launch(workspace, sources={"synthese_od": "synthese.csv"}, run=False)

    assert "fusion" not in run["transform_metrics"]
    assert run["transform_metrics"]["execution_manifest"]["inputs"]["synthese_od"]["original_reference"] == "synthese.csv"


# --- phase 1 et porte --------------------------------------------------------------------------------------------------


def test_coherence_ko_halts_the_run(workspace: dict[str, Path]):
    run = launch(workspace)

    assert run["status"] == "halted", run.get("error")
    assert run["ended_at"] and run["current_node"] is None
    metrics = run["transform_metrics"]
    assert "execution_manifest" not in metrics and metrics["fusion"]["phase"] == "enrichment"
    enrichment = metrics["enrichment"]
    assert (enrichment["control_id"], enrichment["control_version"]) == (OD, "v001")
    assert enrichment["status_counts"]["ko"] == 1 and enrichment["n_rows"] == 3
    assert [rule["name"] for rule in enrichment["rules"]] == ["pci_missing"]
    synthesis = _phase_dir(workspace, OD, run["run_id"]) / "synthese_od.csv"
    assert synthesis.is_file() and enrichment["synthesis_sha256"] == sha256_file(synthesis)
    assert Path(enrichment["processed_path"]).parent == synthesis.parent
    assert enrichment["duration_s"] >= 0 and "enrichment/action" in run["node_durations"]


def test_a_halted_run_did_not_start_the_categorization(workspace: dict[str, Path]):
    run = launch(workspace)

    found = steps(workspace, run["run_id"])
    assert list(found) == [key for key, _label in fused_run.STEPS]
    assert {key: status for key, status in found.items() if key.startswith("enrichment")} == dict.fromkeys(
        ("enrichment", "enrichment/data_ingestion", "enrichment/data_transformation", "enrichment/process_control", "enrichment/action"),
        "done",
    )
    assert {status for key, status in found.items() if key.startswith("categorization")} == {"pending"}
    assert ("execution", "halted") in history(workspace, run["run_id"])
    assert ("execution", "succeeded") not in history(workspace, run["run_id"])
    assert not any(_phase_dir(workspace, CATEGORIZATION, run["run_id"]).glob("*.parquet"))


def test_pending_rules_stop_for_the_choice_and_not_for_a_ko(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    workspace = make_workspace(tmp_path, monkeypatch, enrichment=enrichment_definition(transform_ref=ENRICH, rule_status="pending"))

    run = launch(workspace, choose=None)

    # Le run s'arrête toujours pour le choix des étapes ; un statut « à vérifier » n'en fait pas un arrêt pour KO.
    assert run["status"] == "halted"
    gate = run["transform_metrics"]["fusion"]["gate"]
    assert (gate["reason"], gate["ko"]) == ("choice", 0)
    counts = run["transform_metrics"]["enrichment"]["status_counts"]
    assert counts.get("pending") == 1 and not counts.get("ko")
    assert history(workspace, run["run_id"]).count(("execution", "halted")) == 1


def test_an_enrichment_error_fails_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # passthrough.copy ne rend aucun artefact : l'action de l'enrichissement refuse d'écrire la synthèse.
    workspace = make_workspace(tmp_path, monkeypatch, enrichment=enrichment_definition())

    run = launch(workspace)

    assert run["status"] == "failed" and "artefact" in run["error"]
    assert run["current_node"] == "action"
    metrics = run["transform_metrics"]
    assert "enrichment" not in metrics and "execution_manifest" not in metrics
    assert metrics["failure_report"]["run_id"] == run["run_id"]
    found = steps(workspace, run["run_id"])
    assert found["enrichment/action"] == "failed" and found["categorization"] == "skipped"


def test_a_fused_run_interrupted_by_a_restart_is_failed(workspace: dict[str, Path]):
    run = launch(workspace, run=False)
    repository.mark_running(workspace["db"], run["run_id"])
    frozen = Path(run["transform_metrics"]["fusion"]["frozen_sources"]["synthese_od_q1"]["path"])
    restarted = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")

    try:
        assert restarted.sweep_interrupted() == 1
    finally:
        restarted.shutdown(wait=True)

    assert (repository.get_execution(workspace["db"], run["run_id"]) or {})["status"] == "failed"
    assert frozen.is_file()


# --- ce que l'API montre -----------------------------------------------------------------------------------------------


def test_public_metrics_hide_paths_and_launch_data(workspace: dict[str, Path]):
    run = launch(workspace)

    public = fused_run.public_metrics(run["transform_metrics"])

    gate = public["fusion"].pop("gate")
    assert (gate["reason"], gate["ko"]) == ("ko", 1) and set(gate["available"]) == set(ORDER)
    assert public["fusion"] == {
        "enrichment_control_id": OD,
        "enrichment_version": "v001",
        "phase": "enrichment",
        "frozen_sources": {"synthese_od_q1": {"original_reference": "q1.csv", "sha256": sha256_text(Q1)}},
    }
    assert "processed_path" not in public["enrichment"] and public["enrichment"]["status_counts"]["ko"] == 1
    assert str(workspace["untracked"]) not in str(public)
    assert "launch" in run["transform_metrics"]["fusion"]


def test_public_metrics_leave_other_runs_untouched():
    metrics = {"control_counts": {"section": 2}}

    assert fused_run.public_metrics(metrics) == metrics
