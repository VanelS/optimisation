"""Enchaînement enrichissement OD → catégorisation des écritures manuelles.

Au lancement de l'OD, le métier peut demander la catégorisation à la suite. La demande est validée tout de suite (un
refus empêche l'OD de partir), puis stockée dans les métriques du run OD (``transform_metrics.chain``). À la fin d'un
OD réussi, la catégorisation démarre avec les octets exacts de ``synthese_od.csv``.
"""

from pathlib import Path

import pytest

from app.api.schemas import ChainRequest, ExecutionRequest
from app.core import control_store, repository
from app.core.migrations.runner import run_migrations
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
            "transform_ref": "passthrough.copy",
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
