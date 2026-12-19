"""Run fusionné « Écritures manuelles » : bloc `enrichment` et répartition des sources au lancement.

Un contrôle qui porte `enrichment` exécute d'abord la définition d'enrichissement (le pipeline OD), qui lui fournit
la source `synthese_od`. Au lancement, l'utilisateur donne les sources de l'enrichissement et les autres sources du
contrôle ; fournir directement `synthese_od` reste une catégorisation seule.
"""

from pathlib import Path

import pytest
from fused_run_support import CATEGORIZATION, OD, categorization_definition, enrichment_definition, save_controls

from app.core import control_store
from app.main_pipeline_control.orchestrator import fused_run


@pytest.fixture
def controls(tmp_path: Path) -> Path:
    root = tmp_path / "controls"
    save_controls(root, od=enrichment_definition(), categorization=categorization_definition())
    return root


def _params(controls: Path):
    return control_store.read_control(controls, CATEGORIZATION).params


def test_a_control_without_enrichment_is_not_fused(tmp_path: Path):
    root = tmp_path / "controls"
    save_controls(root, categorization=categorization_definition(enrichment=False))

    assert _params(root).enrichment is None
    assert fused_run.is_fused(_params(root), {"entries_od": "entries.csv"}) is False


def test_a_supplied_synthesis_is_a_plain_categorization(controls: Path):
    assert fused_run.is_fused(_params(controls), {"synthese_od": "synthese.csv"}) is False
    assert fused_run.is_fused(_params(controls), {"entries_od": "entries.csv"}) is True


def test_sources_are_split_between_the_two_phases(controls: Path):
    plan = fused_run.plan(controls, _params(controls), {"entries_od": "entries.csv", "synthese_od_q1": "q1.csv"})

    assert plan.enrichment_sources == {"entries_od": "entries.csv"}
    assert plan.own_sources == {"synthese_od_q1": "q1.csv"}
    assert plan.enrichment.control_id == OD


def test_the_champion_enrichment_version_is_pinned(controls: Path):
    save_controls(controls, od=enrichment_definition())  # v002 devient champion

    champion = fused_run.plan(controls, _params(controls), {"entries_od": "entries.csv"})
    pinned = fused_run.plan(controls, _params(controls), {"entries_od": "entries.csv"}, enrichment_version="v001")

    assert champion.enrichment.version == "v002"
    assert pinned.enrichment.version == "v001"
    assert pinned.enrichment_path.name == "v001.json"


def test_a_missing_enrichment_definition_is_refused(tmp_path: Path):
    root = tmp_path / "controls"
    save_controls(root, categorization=categorization_definition())

    with pytest.raises(fused_run.FusedRunError, match=OD):
        fused_run.plan(root, _params(root), {"entries_od": "entries.csv"})


def test_an_invalid_enrichment_definition_is_refused(tmp_path: Path):
    root = tmp_path / "controls"
    save_controls(root, od=enrichment_definition(transform_ref="absente.du_registre@v1"), categorization=categorization_definition())

    with pytest.raises(fused_run.FusedRunError):
        fused_run.plan(root, _params(root), {"entries_od": "entries.csv"})


def test_a_missing_required_enrichment_source_is_refused(controls: Path):
    with pytest.raises(fused_run.FusedRunError, match="entries_od"):
        fused_run.plan(controls, _params(controls), {"synthese_od_q1": "q1.csv"})


def test_a_missing_required_own_source_is_refused(tmp_path: Path):
    root = tmp_path / "controls"
    save_controls(root, od=enrichment_definition(), categorization=categorization_definition(q1_required=True))

    with pytest.raises(fused_run.FusedRunError, match="synthese_od_q1"):
        fused_run.plan(root, _params(root), {"entries_od": "entries.csv"})


def test_an_unknown_source_is_refused(controls: Path):
    with pytest.raises(fused_run.FusedRunError, match="inconnue"):
        fused_run.plan(controls, _params(controls), {"entries_od": "entries.csv", "inconnue": "x.csv"})


def test_overlapping_source_names_are_refused(tmp_path: Path):
    root = tmp_path / "controls"
    overlapping = enrichment_definition()
    overlapping["data_ingestion"]["sources"]["synthese_od_q1"] = {"mode": "csv", "required": False}
    save_controls(root, od=overlapping, categorization=categorization_definition())

    with pytest.raises(fused_run.FusedRunError, match="synthese_od_q1"):
        fused_run.plan(root, _params(root), {"entries_od": "entries.csv"})


def test_launch_sources_merge_both_definitions_without_the_synthesis(controls: Path):
    sources = fused_run.launch_sources(controls, _params(controls))

    assert list(sources) == ["entries_od", "synthese_od_q1", "mapping_categorization"]
    assert sources["entries_od"].required is True
    assert sources["synthese_od_q1"].required is False


def test_only_the_categorization_control_can_be_fused(controls: Path):
    other = _params(controls).model_copy(update={"control_id": "section_setting"})

    with pytest.raises(fused_run.FusedRunError, match="manual_entries_categorization"):
        fused_run.plan(controls, other, {"entries_od": "entries.csv"})


def test_a_fused_control_must_declare_the_synthesis_source(tmp_path: Path):
    """Sans source `synthese_od`, la catégorisation n'aurait rien à lire après l'enrichissement : refus avant de lancer."""
    root = tmp_path / "controls"
    without = categorization_definition()
    del without["data_ingestion"]["sources"]["synthese_od"]
    save_controls(root, od=enrichment_definition(), categorization=without)

    with pytest.raises(fused_run.FusedRunError, match="synthese_od"):
        fused_run.plan(root, _params(root), {"entries_od": "entries.csv"})
    with pytest.raises(fused_run.FusedRunError, match="synthese_od"):
        fused_run.check_document(root, without)


def test_only_the_od_generation_can_enrich(tmp_path: Path):
    """Seul le traitement OD écrit la synthèse : un autre contrôle en enrichissement est refusé avant de lancer."""
    root = tmp_path / "controls"
    fused = categorization_definition()
    fused["enrichment"] = {"control_id": "section_setting"}
    save_controls(root, other=enrichment_definition() | {"control_id": "section_setting"}, categorization=fused)

    with pytest.raises(fused_run.FusedRunError, match=OD):
        fused_run.plan(root, _params(root), {"entries_od": "entries.csv"})
    with pytest.raises(fused_run.FusedRunError, match=OD):
        fused_run.check_document(root, fused)
