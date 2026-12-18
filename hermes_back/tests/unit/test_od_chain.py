"""Enchaînement enrichissement OD → catégorisation des écritures manuelles.

Au lancement de l'OD, le métier peut demander la catégorisation à la suite. La demande est validée tout de suite (un
refus empêche l'OD de partir), puis stockée dans les métriques du run OD (``transform_metrics.chain``). À la fin d'un
OD réussi, la catégorisation démarre avec les octets exacts de ``synthese_od.csv``.
"""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.schemas import ChainRequest, ExecutionRequest
from app.core import control_store, repository
from app.core.migrations.runner import run_migrations
from app.core.utils_hash import sha256_file
from app.services import od_chain

CATEGORIZATION = "manual_entries_categorization"
OD = "od_data_generation"


def _categorization_definition() -> dict:
    return {
        "control_id": CATEGORIZATION,
        "label": CATEGORIZATION,
        "data_ingestion": {
            "sources": {
                "synthese_od": {"mode": "xlsx", "sheet": "Detail", "cell_range": "A1:Z100"},
                "synthese_od_q1": {"mode": "xlsx", "sheet": "Detail", "cell_range": "A1:Z100"},
                "mapping_categorization": {"mode": "xlsx", "sheet": "Detail", "cell_range": "A1:Z100"},
            }
        },
        "data_transformation": {
            "engine": "python",
            "transform_ref": "passthrough.copy@v1",
            "params": {"rules_source": "inline", "categorization_rules": []},
        },
        "process_control": {},
    }


@pytest.fixture
def setup(tmp_path: Path):
    controls = tmp_path / "controls"
    control_store.save_version(controls, CATEGORIZATION, _categorization_definition())
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "q1.xlsx").write_bytes(b"q1")
    db = tmp_path / "hermes.db"
    run_migrations(db)
    return controls, inputs, db


def _chain(**sources: str) -> ChainRequest:
    return ChainRequest(control_id=CATEGORIZATION, sources=sources)


def test_the_launch_request_accepts_an_optional_chain():
    assert ExecutionRequest(sources={"a": "a.csv"}).chain is None
    request = ExecutionRequest(sources={"a": "a.csv"}, chain={"control_id": CATEGORIZATION, "sources": {"synthese_od_q1": "q1.xlsx"}})
    assert request.chain == _chain(synthese_od_q1="q1.xlsx")


def test_chain_is_refused_for_another_control(setup):
    controls, inputs, _ = setup
    with pytest.raises(od_chain.ChainRequestError):
        od_chain.validate_request(controls, inputs, CATEGORIZATION, _chain(synthese_od_q1="q1.xlsx"))


@pytest.mark.parametrize("name", ["synthese_od", "mapping_categorization"])
def test_chain_refuses_synthese_od_and_mapping_in_its_sources(setup, name):
    controls, inputs, _ = setup
    with pytest.raises(od_chain.ChainRequestError):
        od_chain.validate_request(controls, inputs, OD, _chain(synthese_od_q1="q1.xlsx", **{name: "q1.xlsx"}))


def test_chain_requires_the_other_required_sources(setup):
    controls, inputs, _ = setup
    with pytest.raises(od_chain.ChainRequestError):
        od_chain.validate_request(controls, inputs, OD, _chain())


@pytest.mark.parametrize("path", ["absent.xlsx", "../hors_entrees.xlsx"])
def test_chain_is_checked_like_a_launch(setup, path):
    controls, inputs, _ = setup
    (inputs.parent / "hors_entrees.xlsx").write_bytes(b"x")
    with pytest.raises(od_chain.ChainRequestError):
        od_chain.validate_request(controls, inputs, OD, _chain(synthese_od_q1=path))


def test_a_valid_chain_is_stored_pending_with_the_resolved_version(setup):
    controls, inputs, _ = setup
    document = od_chain.validate_request(controls, inputs, OD, _chain(synthese_od_q1="q1.xlsx"))
    assert document == {
        "status": "pending",
        "control_id": CATEGORIZATION,
        "version": "v001",
        "sources": {"synthese_od_q1": "q1.xlsx"},
        "source_sha256": {"synthese_od_q1": sha256_file(inputs / "q1.xlsx")},
        "source_options": {},
    }


def test_reserve_chain_succeeds_once(setup):
    controls, inputs, db = setup
    repository.create_execution(db, run_id="01OD", control_id=OD, control_version="v001", sources={})
    document = od_chain.validate_request(controls, inputs, OD, _chain(synthese_od_q1="q1.xlsx"))
    repository.set_chain(db, "01OD", document)

    reserved = repository.reserve_chain(db, "01OD")

    assert reserved == {**document, "status": "launching"}
    assert repository.reserve_chain(db, "01OD") is None
    assert (repository.get_execution(db, "01OD") or {})["transform_metrics"]["chain"]["status"] == "launching"


def _od_definition() -> dict:
    return {
        "control_id": OD,
        "label": OD,
        "data_ingestion": {"sources": {"entries_od": {"mode": "csv"}}},
        "data_transformation": {"engine": "python", "transform_ref": "passthrough.copy@v1", "params": {}},
        "process_control": {},
    }


class _Pool:
    """Pool qui garde les tâches sans les exécuter, et note l'état du run au moment de la soumission."""

    def __init__(self, db: Path):
        self.db = db
        self.seen: list[dict] = []

    def submit(self, *args, **kwargs):
        from concurrent.futures import Future

        self.seen.append(repository.get_execution(self.db, "01OD") or {})
        return Future()


def test_submit_stores_the_chain_before_the_run_is_sent_to_the_pool(setup, monkeypatch):
    from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

    controls, inputs, db = setup
    control_store.save_version(controls, OD, _od_definition())
    (inputs / "entries.csv").write_text("a\n1\n")
    runner = ExecutionRunner(db_path=db, controls_root=controls, isolation="thread")
    pool = _Pool(db)
    monkeypatch.setattr(runner, "_pool", pool)
    chain = od_chain.validate_request(controls, inputs, OD, _chain(synthese_od_q1="q1.xlsx"))

    runner.submit(OD, {"entries_od": "entries.csv"}, inputs_root=inputs, run_id="01OD", chain=chain)

    assert pool.seen[0]["transform_metrics"]["chain"] == chain


# --- à la fin de l'OD ----------------------------------------------------------------------------------------------

SYNTHESIS = "Key;Entity;Montant\n0|1;PA868;1,5\n1|1;NX000;-2\n".encode("utf-8-sig")


class _Runner:
    """Runner factice : note chaque soumission et crée la ligne du run de catégorisation."""

    def __init__(self, db: Path, controls: Path, refuse: Exception | None = None):
        self.db_path = db
        self.controls_root = controls
        self.refuse = refuse
        self.calls: list[tuple[str, dict, dict]] = []

    def submit(self, reference, sources, **kwargs):
        from app.main_pipeline_control.orchestrator.runner import SubmittedExecution

        if self.refuse is not None:
            raise self.refuse
        self.calls.append((reference, dict(sources), kwargs))
        repository.create_execution(self.db_path, run_id="01CAT", control_id=CATEGORIZATION, control_version="v001", sources={})
        return SubmittedExecution("01CAT", CATEGORIZATION, "v001", "queued")


@pytest.fixture
def od(setup, tmp_path: Path):
    """Un OD avec sa demande d'enchaînement, encore en cours ; ``finish`` le termine."""
    controls, inputs, db = setup
    untracked = tmp_path / "untracked"
    run_dir = untracked / "runs" / OD / "01OD"
    run_dir.mkdir(parents=True)
    (run_dir / "synthese_od.csv").write_bytes(SYNTHESIS)
    repository.create_execution(
        db,
        run_id="01OD",
        control_id=OD,
        control_version="v001",
        sources={},
        control_date="2026-11-30",
        launched_by="jdupont",
        launched_by_name="Jean Dupont",
    )
    repository.set_chain(db, "01OD", od_chain.validate_request(controls, inputs, OD, _chain(synthese_od_q1="q1.xlsx")))

    def finish(succeeded: bool = True):
        if succeeded:
            repository.mark_succeeded(db, "01OD", state={"status_counts": {"ok": 2}}, duration_s=1.0)
        else:
            repository.mark_failed(db, "01OD", error="boom")

    return SimpleNamespace(controls=controls, inputs=inputs, db=db, untracked=untracked, run_dir=run_dir, finish=finish)


def _after(od, runner) -> dict:
    od_chain.after_run(runner, "01OD", inputs_root=od.inputs, untracked_dir=od.untracked)
    return (repository.get_execution(od.db, "01OD") or {})["transform_metrics"]["chain"]


def _events(db: Path, run_id: str) -> list[str]:
    with sqlite3.connect(db) as conn:
        return [row[0] for row in conn.execute("SELECT action_type FROM history_events WHERE run_id = ? ORDER BY rowid", (run_id,))]


def test_a_failed_od_skips_the_chain(od):
    od.finish(succeeded=False)
    runner = _Runner(od.db, od.controls)

    assert _after(od, runner)["status"] == "skipped"
    assert runner.calls == []


def test_a_running_od_leaves_the_chain_pending(od):
    runner = _Runner(od.db, od.controls)

    assert _after(od, runner)["status"] == "pending"
    assert runner.calls == []


def test_a_succeeded_od_launches_categorization_with_the_same_bytes(od):
    od.finish()
    runner = _Runner(od.db, od.controls)

    chain = _after(od, runner)

    assert chain["status"] == "launched" and chain["run_id"] == "01CAT"
    reference, sources, kwargs = runner.calls[0]
    assert reference == f"{CATEGORIZATION}@v001"
    assert set(sources) == {"synthese_od", "synthese_od_q1"}
    assert sha256_file(od.inputs / sources["synthese_od"]) == sha256_file(od.run_dir / "synthese_od.csv")
    synthesis = kwargs["prepared_params"].data_ingestion.sources["synthese_od"]
    assert (synthesis.mode, synthesis.separator, synthesis.encoding) == ("csv", ";", "utf-8-sig")
    assert kwargs["rules_source"] == "inline"
    assert (kwargs["control_date"], kwargs["author_id"], kwargs["launched_by"]) == ("2026-11-30", "jdupont", "Jean Dupont")
    chained = (repository.get_execution(od.db, "01CAT") or {})["transform_metrics"]["chained_from"]
    assert chained == {"run_id": "01OD", "sha256": sha256_file(od.run_dir / "synthese_od.csv")}
    assert _events(od.db, "01OD")[-1] == "chain_launched"
    assert _events(od.db, "01CAT")[-1] == "chained_from_od"


def test_the_chain_runs_once_when_called_twice(od):
    od.finish()
    runner = _Runner(od.db, od.controls)

    _after(od, runner)
    _after(od, runner)

    assert len(runner.calls) == 1


def test_a_missing_synthesis_refuses_the_chain(od):
    od.finish()
    (od.run_dir / "synthese_od.csv").unlink()

    chain = _after(od, _Runner(od.db, od.controls))

    assert chain["status"] == "refused" and "synthese_od.csv" in chain["error"]
    assert _events(od.db, "01OD")[-1] == "chain_refused"


def test_a_q1_file_removed_since_the_launch_refuses_the_chain_and_keeps_the_od(od):
    od.finish()
    (od.inputs / "q1.xlsx").unlink()

    chain = _after(od, _Runner(od.db, od.controls))

    assert chain["status"] == "refused" and "synthese_od_q1" in chain["error"]
    assert (repository.get_execution(od.db, "01OD") or {})["status"] == "succeeded"


def test_after_run_never_raises(od):
    od.finish()

    chain = _after(od, _Runner(od.db, od.controls, refuse=RuntimeError("pool fermé")))

    assert chain["status"] == "refused" and "pool fermé" in chain["error"]
    od_chain.after_run(_Runner(od.db, od.controls), "INCONNU", inputs_root=od.inputs, untracked_dir=od.untracked)


def test_the_real_submit_archives_the_synthesis_with_the_od_digest(od, monkeypatch):
    from app import config as app_config
    from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

    monkeypatch.setattr(app_config, "get_untracked_dir", lambda: od.untracked)
    od.finish()
    runner = ExecutionRunner(db_path=od.db, controls_root=od.controls, isolation="thread")
    monkeypatch.setattr(runner, "_pool", _Pool(od.db))

    chain = _after(od, runner)

    assert chain["status"] == "launched", chain.get("error")
    manifest = (repository.get_execution(od.db, chain["run_id"]) or {})["transform_metrics"]["execution_manifest"]
    archived = manifest["inputs"]["synthese_od"]
    assert archived["sha256"] == sha256_file(od.run_dir / "synthese_od.csv")
    assert archived["source_params"]["separator"] == ";" and archived["source_params"]["encoding"] == "utf-8-sig"
    assert "mapping_categorization" not in manifest["inputs"]


def test_an_invalid_categorization_definition_is_refused_at_the_od_launch(setup):
    controls, inputs, _ = setup
    broken = _categorization_definition()
    broken["data_transformation"]["transform_ref"] = "passthrough.copy"
    control_store.save_version(controls, CATEGORIZATION, broken)

    with pytest.raises(od_chain.ChainRequestError):
        od_chain.validate_request(
            controls, inputs, OD, ChainRequest(control_id=CATEGORIZATION, version="v002", sources={"synthese_od_q1": "q1.xlsx"})
        )


# --- déclenchement par le runner -----------------------------------------------------------------------------------


def _recorder(monkeypatch):
    import threading

    seen: list[str] = []
    done = threading.Event()

    def record(runner, run_id, *, inputs_root, untracked_dir):
        seen.append(run_id)
        done.set()

    monkeypatch.setattr(od_chain, "after_run", record)
    return seen, done


def test_the_end_of_a_thread_run_triggers_the_chain(setup, monkeypatch):
    from concurrent.futures import Future

    from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

    controls, inputs, db = setup
    control_store.save_version(controls, OD, _od_definition())
    (inputs / "entries.csv").write_text("a\n1\n")
    runner = ExecutionRunner(db_path=db, controls_root=controls, isolation="thread")
    future: Future = Future()
    monkeypatch.setattr(runner._pool, "submit", lambda *args, **kwargs: future)
    seen, done = _recorder(monkeypatch)

    runner.submit(OD, {"entries_od": "entries.csv"}, inputs_root=inputs, run_id="01OD")
    future.set_result(None)

    assert done.wait(5) and seen == ["01OD"]


def test_the_end_of_a_process_run_triggers_the_chain_once_not_requeued(setup, monkeypatch):
    from concurrent.futures import Future

    from app.main_pipeline_control.models.control_params import ControlParams
    from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

    controls, _, db = setup
    runner = ExecutionRunner(db_path=db, controls_root=controls, isolation="process")
    seen, done = _recorder(monkeypatch)
    future: Future = Future()
    future.set_result(None)
    params = ControlParams.model_validate(_od_definition())
    runner._process_args["01OD"] = (params, {}, "01OD", None)

    runner._on_process_done("01OD", future, None)

    assert done.wait(5) and seen == ["01OD"]


def test_a_run_of_another_control_does_not_trigger_the_chain(setup, monkeypatch):
    from concurrent.futures import Future

    from app.main_pipeline_control.models.control_params import ControlParams
    from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

    controls, _, db = setup
    runner = ExecutionRunner(db_path=db, controls_root=controls, isolation="process")
    seen, done = _recorder(monkeypatch)
    future: Future = Future()
    future.set_result(None)
    runner._process_args["01CAT"] = (ControlParams.model_validate(_categorization_definition()), {}, "01CAT", None)

    runner._on_process_done("01CAT", future, None)

    assert not done.wait(0.3) and seen == []


# --- au démarrage du serveur ---------------------------------------------------------------------------------------


def test_pending_chains_of_finished_ods_resume_at_startup(od):
    od.finish()
    runner = _Runner(od.db, od.controls)

    assert od_chain.resume_pending(runner, inputs_root=od.inputs, untracked_dir=od.untracked) == 1
    assert (repository.get_execution(od.db, "01OD") or {})["transform_metrics"]["chain"]["status"] == "launched"
    assert od_chain.resume_pending(runner, inputs_root=od.inputs, untracked_dir=od.untracked) == 0


def test_an_od_interrupted_by_a_restart_skips_its_chain(od):
    repository.mark_running(od.db, "01OD")
    repository.sweep_interrupted(od.db)
    runner = _Runner(od.db, od.controls)

    od_chain.resume_pending(runner, inputs_root=od.inputs, untracked_dir=od.untracked)

    assert (repository.get_execution(od.db, "01OD") or {})["transform_metrics"]["chain"]["status"] == "skipped"
    assert runner.calls == []


def test_a_launch_interrupted_by_a_restart_is_refused_with_a_reason(od):
    od.finish()
    repository.reserve_chain(od.db, "01OD")

    od_chain.resume_pending(_Runner(od.db, od.controls), inputs_root=od.inputs, untracked_dir=od.untracked)

    chain = (repository.get_execution(od.db, "01OD") or {})["transform_metrics"]["chain"]
    assert chain["status"] == "refused" and "redémarrage" in chain["error"]


def test_the_startup_sweep_resumes_the_chains(setup, monkeypatch):
    from app import config as app_config
    from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

    controls, _, db = setup
    monkeypatch.setattr(app_config, "get_untracked_dir", lambda: db.parent / "untracked")
    resumed = []
    monkeypatch.setattr(od_chain, "resume_pending", lambda runner, **kwargs: resumed.append(kwargs) or 0)

    ExecutionRunner(db_path=db, controls_root=controls, isolation="thread").sweep_interrupted()

    assert len(resumed) == 1


# --- relecture finale ----------------------------------------------------------------------------------------------


def test_a_q1_file_replaced_since_the_launch_refuses_the_chain(od):
    od.finish()
    (od.inputs / "q1.xlsx").write_bytes(b"un autre Q-1 sous le meme nom")
    runner = _Runner(od.db, od.controls)

    chain = _after(od, runner)

    assert chain["status"] == "refused" and "synthese_od_q1" in chain["error"] and "modifi" in chain["error"]
    assert runner.calls == []


def test_the_categorization_gets_its_own_occurrence_for_the_od_period(od):
    from app.services.occurrence_service import OccurrenceService

    occurrences = OccurrenceService(od.db, od.controls)
    od_occurrence = occurrences.resolve_or_create_occurrence_for_run(OD, period_key="2026-11")
    occurrences.link_run_to_occurrence(od_occurrence["id"], "01OD", "v001")
    od.finish()

    _after(od, _Runner(od.db, od.controls))

    categorization = repository.get_execution(od.db, "01CAT") or {}
    occurrence = occurrences.get_occurrence(categorization["occurrence_id"]) or {}
    assert occurrence["control_id"] == CATEGORIZATION
    assert occurrence["period_key"] == od_occurrence["period_key"]
    assert occurrence["current_run_id"] == "01CAT"
