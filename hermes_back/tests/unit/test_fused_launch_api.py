"""API des contrôles pour un contrôle fusionné : sources à demander, validation, exécution à blanc, lancement."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import openpyxl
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
    make_workspace,
    save_controls,
    through_the_gate,
)

from app.api import controls
from app.api.schemas import DryRunRequest, ExecutionRequest, PreviewSourceRequest, SourceReadOptions, ValidateSourceRequest
from app.core import control_store, repository
from app.main_pipeline_control.orchestrator.runner import ExecutionRunner

USER = {"sub": "sub:u1", "full_name": "Ada", "role": "user"}


def _context(workspace: dict[str, Path]) -> SimpleNamespace:
    runner = ExecutionRunner(db_path=workspace["db"], controls_root=workspace["controls"], isolation="thread")
    return SimpleNamespace(
        db_path=workspace["db"],
        controls_root=workspace["controls"],
        inputs_root=workspace["inputs"],
        untracked_dir=workspace["untracked"],
        runner=runner,
    )


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Écritures sans anomalie de cohérence ; les messages d'erreur ne passent pas par la reformulation IA."""
    monkeypatch.setattr(controls, "reformulate_sync", lambda message, _hint="": message)
    context = _context(make_workspace(tmp_path, monkeypatch, entries=CLEAN_ENTRIES))
    yield context
    context.runner.shutdown(wait=True)


def _events(ctx: SimpleNamespace) -> list[tuple[str, str]]:
    with sqlite3.connect(ctx.db_path) as conn:
        return [tuple(row) for row in conn.execute("SELECT control_id, action_type FROM history_events ORDER BY rowid")]


def _launch(ctx: SimpleNamespace, **request) -> dict:
    accepted = controls.start_execution(
        control_id=CATEGORIZATION, payload=ExecutionRequest(**({"sources": dict(FUSED_SOURCES)} | request)), ctx=ctx, user=USER
    )
    ctx.runner.wait(accepted.run_id, timeout=120)
    # Un run sans KO s'arrête pour le choix des étapes : il est repris avec toutes celles que sa porte permet.
    return through_the_gate(ctx.runner, ctx.db_path, accepted.run_id)


# --- résumé du contrôle : ce que le tiroir de lancement demande --------------------------------------------------------


def test_the_summary_lists_the_merged_sources(ctx: SimpleNamespace):
    summary = controls.get_control(CATEGORIZATION, ctx)

    assert summary.source_names == ["entries_od", "synthese_od_q1", "mapping_categorization"]
    assert summary.optional_source_names == ["synthese_od_q1", "mapping_categorization"]
    assert summary.source_modes == {"entries_od": "csv", "synthese_od_q1": "csv", "mapping_categorization": "xlsx"}
    assert summary.source_sheets == {"entries_od": None, "synthese_od_q1": None, "mapping_categorization": "Mapping"}
    listed = {item.control_id: item for item in controls.list_controls(ctx, USER)}
    assert listed[CATEGORIZATION].source_names == summary.source_names
    assert listed[OD].source_names == ["entries_od"]


def test_the_summary_hides_the_launch_data_and_paths_of_the_last_run(ctx: SimpleNamespace):
    """La dernière exécution rendue avec le contrôle : comme le détail du run, ni données de lancement ni chemin."""
    run = _launch(ctx)
    assert run["status"] == "succeeded", run.get("error")

    listed = {item.control_id: item for item in controls.list_controls(ctx, USER)}
    for summary in (controls.get_control(CATEGORIZATION, ctx), listed[CATEGORIZATION]):
        metrics = summary.last_execution["transform_metrics"]
        assert metrics["fusion"]["phase"] == "categorization" and "launch" not in metrics["fusion"]
        assert "processed_path" not in metrics["enrichment"]
        assert str(ctx.untracked_dir) not in str(metrics["fusion"]) + str(metrics["enrichment"])


def test_the_summary_of_a_control_without_enrichment_is_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    context = _context(make_workspace(tmp_path, monkeypatch, categorization=categorization_definition(enrichment=False)))
    try:
        summary = controls.get_control(CATEGORIZATION, context)
    finally:
        context.runner.shutdown(wait=True)

    assert summary.source_names == ["synthese_od", "synthese_od_q1", "mapping_categorization"]
    assert summary.optional_source_names == ["synthese_od_q1", "mapping_categorization"]


def test_the_summary_survives_an_unreadable_enrichment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Sans définition d'enrichissement, le contrôle reste affichable : c'est le lancement qui dira pourquoi il refuse."""
    workspace = make_workspace(tmp_path, monkeypatch)
    definition = categorization_definition()
    definition["enrichment"] = {"control_id": "enrichissement_absent"}
    save_controls(workspace["controls"], categorization=definition)
    context = _context(workspace)
    try:
        summary = controls.get_control(CATEGORIZATION, context)
    finally:
        context.runner.shutdown(wait=True)

    assert summary.source_names == ["synthese_od", "synthese_od_q1", "mapping_categorization"]


# --- enregistrement d'une version --------------------------------------------------------------------------------------


def test_saving_a_version_with_overlapping_source_names_is_refused(ctx: SimpleNamespace):
    definition = categorization_definition()
    definition["data_ingestion"]["sources"]["entries_od"] = {"mode": "csv", "separator": ";", "required": False}

    with pytest.raises(HTTPException) as refused:
        controls._save(ctx, CATEGORIZATION, definition, make_champion=True, user=USER)

    assert refused.value.status_code == 422 and "entries_od" in refused.value.detail
    assert control_store.list_versions(ctx.controls_root, CATEGORIZATION) == ["v001"]


def test_saving_a_version_with_an_unknown_enrichment_is_refused(ctx: SimpleNamespace):
    definition = categorization_definition()
    definition["enrichment"] = {"control_id": "enrichissement_absent"}

    with pytest.raises(HTTPException) as refused:
        controls._save(ctx, CATEGORIZATION, definition, make_champion=True, user=USER)

    assert refused.value.status_code == 422 and "enrichissement_absent" in refused.value.detail
    assert control_store.list_versions(ctx.controls_root, CATEGORIZATION) == ["v001"]


def test_saving_a_fused_version_is_accepted(ctx: SimpleNamespace):
    created = controls._save(ctx, CATEGORIZATION, categorization_definition(), make_champion=True, user=USER)

    assert (created.version, created.is_champion) == ("v002", True)


# --- validation et aperçu d'une source de l'enrichissement -------------------------------------------------------------


def _two_source_enrichment(ctx: SimpleNamespace) -> None:
    """L'enrichissement déclare en plus un classeur `accounts`, feuille « Accounts »."""
    definition = enrichment_definition(transform_ref=ENRICH)
    definition["data_ingestion"]["sources"]["accounts"] = {"mode": "xlsx", "sheet": "Accounts", "cell_range": "A1:B10", "required": False}
    save_controls(ctx.controls_root, enrichment=definition)
    workbook = openpyxl.Workbook()
    workbook.active.title = "Autre feuille"
    workbook.save(ctx.inputs_root / "accounts.xlsx")


def test_an_enrichment_source_is_validated_with_its_own_definition(ctx: SimpleNamespace):
    _two_source_enrichment(ctx)

    entries = controls.validate_source_route(
        CATEGORIZATION, ValidateSourceRequest(source_name="entries_od", filename="entries.csv"), ctx, USER
    )
    accounts = controls.validate_source_route(
        CATEGORIZATION, ValidateSourceRequest(source_name="accounts", filename="accounts.xlsx", rules_source="inline"), ctx, USER
    )

    assert entries.ok is True
    assert accounts.ok is False and accounts.sheets_required == ["Accounts"] and "Accounts" in accounts.errors[0]
    # La trace reste dans le journal du contrôle lancé, pas dans celui de l'enrichissement.
    assert _events(ctx) == [(CATEGORIZATION, "source_validated")] * 2


def test_a_source_of_neither_definition_is_still_refused(ctx: SimpleNamespace):
    with pytest.raises(HTTPException) as refused:
        controls.validate_source_route(CATEGORIZATION, ValidateSourceRequest(source_name="inconnue", filename="entries.csv"), ctx, USER)

    assert refused.value.status_code == 422 and "inconnue" in refused.value.detail


def test_an_enrichment_source_is_previewed_with_its_own_reading(ctx: SimpleNamespace):
    preview = controls.preview_source(CATEGORIZATION, PreviewSourceRequest(source_name="entries_od", filename="entries.csv"), ctx)

    assert preview.mode == "csv" and preview.declared_separator == ";"
    assert preview.columns[:2] == ["Key", "Department"]
    with pytest.raises(HTTPException) as refused:
        controls.preview_source(CATEGORIZATION, PreviewSourceRequest(source_name="inconnue", filename="entries.csv"), ctx)
    assert refused.value.status_code == 422


# --- exécution à blanc -------------------------------------------------------------------------------------------------


def test_the_dry_run_of_a_fused_launch_is_the_one_of_the_enrichment(ctx: SimpleNamespace):
    result = controls.dry_run_route(CATEGORIZATION, DryRunRequest(sources=dict(FUSED_SOURCES)), ctx, USER)

    assert (result.control_id, result.version, result.ok) == (OD, "v001", True)
    assert result.n_rows_sampled == 3 and "PCI_Classification" in result.columns
    assert _events(ctx) == [(CATEGORIZATION, "dry_run")]


def test_the_dry_run_of_a_fused_launch_refuses_a_missing_source(ctx: SimpleNamespace):
    with pytest.raises(HTTPException) as refused:
        controls.dry_run_route(CATEGORIZATION, DryRunRequest(sources={"synthese_od_q1": "q1.csv"}), ctx, USER)

    assert refused.value.status_code == 422 and "entries_od" in refused.value.detail


def test_the_dry_run_with_the_synthesis_is_the_one_of_the_categorization(ctx: SimpleNamespace):
    (ctx.inputs_root / "synthese.csv").write_text(CLEAN_ENTRIES, encoding="utf-8-sig")

    result = controls.dry_run_route(CATEGORIZATION, DryRunRequest(sources={"synthese_od": "synthese.csv"}), ctx, USER)

    assert result.control_id == CATEGORIZATION and result.n_rows_sampled == 2


# --- lancement ---------------------------------------------------------------------------------------------------------


def test_a_fused_launch_from_the_api_runs_both_phases(ctx: SimpleNamespace):
    run = _launch(ctx)

    assert run["status"] == "succeeded", run.get("error")
    assert (run["launched_by"], run["launched_by_name"]) == ("sub:u1", "Ada")
    assert run["transform_metrics"]["fusion"]["phase"] == "categorization" and run["n_rows"] == 2


def test_a_fused_launch_with_an_invalid_enrichment_definition_is_a_422_and_creates_no_run(ctx: SimpleNamespace):
    save_controls(ctx.controls_root, enrichment=enrichment_definition(transform_ref="absente.du_registre@v1"))

    with pytest.raises(HTTPException) as refused:
        _launch(ctx)

    assert refused.value.status_code == 422 and "absente.du_registre" in refused.value.detail
    assert repository.list_executions(ctx.db_path) == []
    assert not (ctx.untracked_dir / "runs").exists()


def test_a_fused_launch_with_a_missing_source_is_a_422(ctx: SimpleNamespace):
    with pytest.raises(HTTPException) as refused:
        _launch(ctx, sources={"synthese_od_q1": "q1.csv"})

    assert refused.value.status_code == 422 and "entries_od" in refused.value.detail
    assert repository.list_executions(ctx.db_path) == []


def test_read_options_of_an_enrichment_source_reach_the_enrichment(ctx: SimpleNamespace):
    """Séparateur choisi à l'aperçu pour une source de l'enrichissement : c'est l'enrichissement qui lit avec."""
    (ctx.inputs_root / "entries.csv").write_text(CLEAN_ENTRIES.replace(";", ","), encoding="utf-8")

    run = _launch(ctx, source_options={"entries_od": SourceReadOptions(separator=",")})

    assert run["status"] == "succeeded", run.get("error")
    assert run["transform_metrics"]["enrichment"]["n_rows"] == 3
    assert (CATEGORIZATION, "source_read_options") in _events(ctx)


def test_read_options_of_an_unknown_source_are_refused(ctx: SimpleNamespace):
    with pytest.raises(HTTPException) as refused:
        _launch(ctx, source_options={"inconnue": SourceReadOptions(separator=",")})

    assert refused.value.status_code == 422 and "inconnue" in refused.value.detail
    assert repository.list_executions(ctx.db_path) == []
