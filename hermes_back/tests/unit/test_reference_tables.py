"""Settings tables stored with the control version: import, row operations, validation, diff, save."""

import io
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from app.api import controls
from app.api.schemas import ReferenceTablesSaveRequest
from app.core import control_store
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.multisheet import covered_sources
from app.services import reference_tables as rt
from app.services.auth.security import CurrentUser, Role

BU = "DefaultService_BU_Section"
ENTITY = "Default_EntityService"
BU3 = "eMatch - Business unit 3 - Full name"


def _tables() -> rt.Tables:
    return rt.normalize(
        {
            BU: [
                {BU3: "Global Markets", "Service": "CMFR", "Mode": "CMF/CMFR"},
                {"Section": "2F1", "Service": "CMFR", "Comment": "CMFR - 2F1", "Mode": "Force"},
            ],
            ENTITY: [{"Entity": "NX", "Followed": "True", "Default Service": "CMF", "Mode": "CMF/CMFR"}],
            "Section_Type_NotEligible": [{"Section type": "Technique", "Eligible": "False"}],
            "Manager_List_PortoSide": [{"Manager": "Bruna FERREIRA", "Code_UO": "SN1"}],
        }
    )


def _workbook(tables: rt.Tables, skip: str | None = None) -> io.BytesIO:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer) as writer:
        for sheet, rows in tables.items():
            if sheet != skip:
                pd.DataFrame(rows).drop(columns=[rt.ACTIVE]).to_excel(writer, sheet_name=sheet, index=False)
    buffer.seek(0)
    return buffer


def test_a_workbook_round_trips_and_extra_columns_are_dropped():
    tables, errors = rt.read_workbook(_workbook(_tables()))
    assert errors == []
    assert tables == _tables()
    assert rt.validate(tables) == []


def test_a_missing_sheet_is_reported():
    _, errors = rt.read_workbook(_workbook(_tables(), skip=ENTITY))
    assert errors == [f"Onglet manquant : {ENTITY}"]


def test_validation_blocks_what_would_make_a_rule_wrong_or_ambiguous():
    tables = _tables()
    tables[BU] += [
        {BU3: "Real Assets", "Service": "", "Mode": "Force"},  # no service
        {"Service": "HP", "Mode": "Force"},  # matches nothing
        {BU3: "M&A", "Service": "CMF", "Mode": "Forced"},  # unknown mode
        {BU3: "global markets", "Service": "HP", "Mode": "Force"},  # contradicts the first row
        {"Section": "2F1", "Service": "CMFR", "Comment": "CMFR - 2F1", "Mode": "Force"},  # identical: harmless
    ]
    errors = rt.validate(rt.normalize(tables))
    assert len(errors) == 4
    assert "« Service » est obligatoire" in errors[0]
    assert "aucun critère" in errors[1]
    assert "mode inconnu « Forced »" in errors[2]
    assert "défini deux fois" in errors[3]


def test_operations_add_update_and_deactivate_one_row():
    proposed, errors = rt.apply_operations(
        _tables(),
        [
            {"op": "add", "sheet": BU, "row": {BU3: "Real Assets", "Service": "CMF", "Mode": "CMF/CMFR"}},
            {"op": "update", "sheet": BU, "match": {"Section": "2f1"}, "row": {"Service": "HP"}},
            {"op": "deactivate", "sheet": ENTITY, "match": {"Entity": "NX"}},
        ],
    )
    assert errors == []
    assert [row["Service"] for row in proposed[BU]] == ["CMFR", "HP", "CMF"]
    assert proposed[ENTITY][0][rt.ACTIVE] == "False"
    assert [(c["sheet"], c["change"]) for c in rt.diff(_tables(), proposed)] == [(BU, "changed"), (BU, "added"), (ENTITY, "changed")]


def test_an_ambiguous_or_unknown_operation_is_refused():
    _, errors = rt.apply_operations(
        _tables(),
        [
            {"op": "update", "sheet": BU, "match": {"Service": "CMFR"}, "row": {"Service": "HP"}},  # two rows match
            {"op": "update", "sheet": BU, "match": {"Section": "ZZZ"}, "row": {"Service": "HP"}},  # none
            {"op": "add", "sheet": "Nope", "row": {}},
            {"op": "add", "sheet": BU, "row": {"Servce": "HP"}},
            {"op": "drop", "sheet": BU, "match": {"Section": "2F1"}},
        ],
    )
    assert len(errors) == 5
    assert errors[1] == "Opération 2 : 0 ligne(s) correspondent à « Section = ZZZ » dans DefaultService_BU_Section ; une seule attendue."


def test_inactive_rows_are_not_read_by_a_run():
    tables = _tables()
    tables[BU][0][rt.ACTIVE] = "False"
    frames = rt.to_frames(tables)
    assert list(frames[BU]["Service"]) == ["CMFR"]
    assert list(frames[BU]["Section"]) == ["2F1"]
    assert rt.ACTIVE not in frames[BU].columns


def _definition(**extra) -> dict:
    return {
        "control_id": "section_setting",
        "label": "Section setting",
        "data_ingestion": {
            "sources": {
                "perimeters": {"mode": "csv"},
                "rpg_fdi": {"mode": "dset"},
                "setting": {"mode": "xlsx", "sheet": "DefaultService_BU_Section", "cell_range": "A1:I500"},
            }
        },
        "data_transformation": {"engine": "python", "transform_ref": "section_setting.build_analysis"},
        "process_control": {},
    } | extra


def test_stored_tables_make_the_settings_file_optional():
    assert ControlParams.model_validate(_definition()).required_source_names == ("perimeters", "rpg_fdi", "setting")
    stored = ControlParams.model_validate(_definition(reference_tables=_tables()))
    assert stored.required_source_names == ("perimeters", "rpg_fdi")
    assert stored.optional_source_names == ("setting",)
    assert covered_sources("other_control", _tables()) == set()


@pytest.fixture
def ctx(tmp_path: Path):
    control_store.save_version(tmp_path / "controls", "section_setting", _definition())
    run_migrations(tmp_path / "hermes.db")
    return SimpleNamespace(controls_root=tmp_path / "controls", db_path=tmp_path / "hermes.db")


ADMIN = CurrentUser(sub="u1", name="Admin", email="admin@hermes.local", role=Role.admin)
CONTROLLER = CurrentUser(sub="u2", name="Controller", email="controller@hermes.local", role=Role.controller)


def test_saving_creates_a_new_version_and_the_champion_reads_it(ctx):
    assert controls.get_reference_tables("section_setting", ctx).stored is False
    request = ReferenceTablesSaveRequest(tables=_tables(), base_version="v001")
    created = controls.save_reference_tables("section_setting", request, ctx, ADMIN)
    assert (created.version, created.is_champion) == ("v002", True)
    read = controls.get_reference_tables("section_setting", ctx)
    assert (read.version, read.stored, read.tables) == ("v002", True, _tables())
    # v001 is untouched: a run launched before the change stays explainable.
    assert "reference_tables" not in control_store.read_raw(ctx.controls_root, "section_setting@v001")


@pytest.mark.parametrize("role", [Role.controller, Role.manager])
def test_a_non_admin_cannot_carry_other_settings_into_a_version_by_the_rule_routes(ctx, role):
    """Toggling rules starts from any version, and the categorization-rule routes save the document they are given.

    v001 has no stored tables: a version built on it, promoted or not, would not carry the settings an administrator
    stored. Only an administrator may do that, whatever the route (found by the independent review of 2026-12-22).
    """
    from app.api.schemas import ToggleRulesRequest

    user = CurrentUser(sub="u9", name="Someone", email="someone@hermes.local", role=role)
    controls.save_reference_tables("section_setting", ReferenceTablesSaveRequest(tables=_tables(), base_version="v001"), ctx, ADMIN)
    without_tables = control_store.read_raw(ctx.controls_root, "section_setting@v001")

    for attempt in (
        lambda: controls.toggle_rules("section_setting", "v001", ToggleRulesRequest(enabled_rules=[], make_champion=True), ctx, user),
        lambda: controls.toggle_rules("section_setting", "v001", ToggleRulesRequest(enabled_rules=[]), ctx, user),
        lambda: controls._save_categorization_rules(ctx, "section_setting", without_tables, make_champion=True, user=user),
        lambda: controls._save_categorization_rules(ctx, "section_setting", without_tables, make_champion=False, user=user),
    ):
        with pytest.raises(HTTPException) as denied:
            attempt()
        assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, "section_setting") == ["v001", "v002"]
    assert control_store.champion_version(ctx.controls_root, "section_setting") == "v002"

    # The same routes stay open on a version that keeps the stored tables, and to an administrator on any version.
    kept = controls.toggle_rules("section_setting", "v002", ToggleRulesRequest(enabled_rules=[]), ctx, user)
    by_admin = controls.toggle_rules("section_setting", "v001", ToggleRulesRequest(enabled_rules=[]), ctx, ADMIN)
    assert (kept.version, by_admin.version) == ("v003", "v004")


@pytest.mark.parametrize("role", [Role.controller, Role.manager])
def test_a_non_admin_cannot_carry_other_settings_into_a_version_by_resolving_ranges(ctx, tmp_path, monkeypatch, role):
    """`POST /resolve` saves a version from the version asked for: refused before any paid call to the model."""
    from app.api.schemas import ResolveRequest
    from app.main_pipeline_control.step1_data_ingestion import resolution

    def paid_call(*_args, **_options):
        raise AssertionError("the model was called before the settings were checked")

    monkeypatch.setattr(resolution, "resolve_source", paid_call)
    user = CurrentUser(sub="u9", name="Someone", email="someone@hermes.local", role=role)
    controls.save_reference_tables("section_setting", ReferenceTablesSaveRequest(tables=_tables(), base_version="v001"), ctx, ADMIN)
    ctx = SimpleNamespace(**vars(ctx), inputs_root=tmp_path / "inputs", untracked_dir=tmp_path / "untracked")
    request = ResolveRequest(sources={"perimeters": "perimeters.csv"}, version="v001")

    with pytest.raises(HTTPException) as denied:
        controls.resolve_ranges("section_setting", request, ctx, user)

    assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, "section_setting") == ["v001", "v002"]


def test_row_operations_are_refused_until_a_workbook_has_been_stored(ctx):
    operations = '[{"sheet": "Default_EntityService", "op": "add", "row": {"Entity": "PA", "Default Service": "HP"}}]'
    with pytest.raises(HTTPException) as refused:  # v001 has no stored tables: the edit would start from empty ones
        controls.preview_reference_tables("section_setting", ctx, file=None, operations=operations)
    assert refused.value.status_code == 422

    controls.save_reference_tables("section_setting", ReferenceTablesSaveRequest(tables=_tables(), base_version="v001"), ctx, ADMIN)
    preview = controls.preview_reference_tables("section_setting", ctx, file=None, operations=operations)
    assert (preview.errors, [c["change"] for c in preview.diff]) == ([], ["added"])
    assert len(preview.tables[ENTITY]) == 2


def test_a_non_admin_cannot_change_the_settings_through_another_route(ctx):
    from app.api.schemas import ControlVersionRequest, SetChampionRequest

    controls.save_reference_tables("section_setting", ReferenceTablesSaveRequest(tables=_tables(), base_version="v001"), ctx, ADMIN)
    champion = control_store.read_raw(ctx.controls_root, "section_setting@v002")

    # A new version that keeps the stored tables is allowed: only the tables are reserved.
    kept = controls.create_version("section_setting", ControlVersionRequest(definition=champion, make_champion=True), ctx, CONTROLLER)
    assert kept.version == "v003"

    changed = _tables()
    changed[BU][0]["Service"] = "HP"
    for attempt in (
        lambda: controls.create_version(
            "section_setting", ControlVersionRequest(definition=champion | {"reference_tables": changed}), ctx, CONTROLLER
        ),
        # v001 has no stored tables: promoting it would silently drop the settings.
        lambda: controls.set_champion("section_setting", SetChampionRequest(version="v001"), ctx, CONTROLLER),
    ):
        with pytest.raises(HTTPException) as denied:
            attempt()
        assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, "section_setting") == ["v001", "v002", "v003"]
    assert control_store.champion_version(ctx.controls_root, "section_setting") == "v003"

    # Each refusal is kept in the journal, with its author.
    refused = _history(ctx, actions="reference_tables_denied")
    assert [(e.result, e.author) for e in refused] == [("failed", "Controller")] * 2

    assert controls.set_champion("section_setting", SetChampionRequest(version="v001"), ctx, ADMIN).version == "v001"


def _history(ctx, **filters):
    params = {"limit": 50, "cursor": None, "section": None, "actions": None} | filters
    return controls.get_history("section_setting", ctx, **params).events


def test_the_history_keeps_who_changed_what_and_why_and_filters_by_section(ctx):
    request = ReferenceTablesSaveRequest(tables=_tables(), base_version="v001", reason="Demande métier du 10/12")
    controls.save_reference_tables("section_setting", request, ctx, ADMIN)

    (saved,) = _history(ctx)
    assert (saved.action_type, saved.control_version) == ("reference_tables_updated", "v002")
    assert saved.metadata["reason"] == "Demande métier du 10/12"
    assert {c["change"] for c in saved.metadata["changes"]} == {"added"}

    # A section is found by its exact code, whatever the case; a part of a code is not a match.
    assert [e.event_id for e in _history(ctx, section="2f1")] == [saved.event_id]
    assert _history(ctx, section="2F") == []
    assert [e.event_id for e in _history(ctx, actions="reference_tables_updated,disposition_created")] == [saved.event_id]
    assert _history(ctx, actions="champion_changed") == []


def test_saving_is_refused_for_a_non_admin_a_stale_base_and_invalid_tables(ctx):
    request = ReferenceTablesSaveRequest(tables=_tables(), base_version="v001")
    with pytest.raises(HTTPException) as denied:
        controls.save_reference_tables("section_setting", request, ctx, CONTROLLER)
    assert denied.value.status_code == 403

    controls.save_reference_tables("section_setting", request, ctx, ADMIN)
    with pytest.raises(HTTPException) as stale:  # someone else saved v002 since this preview
        controls.save_reference_tables("section_setting", request, ctx, ADMIN)
    assert stale.value.status_code == 409

    broken = _tables()
    broken[BU][0]["Service"] = ""
    with pytest.raises(HTTPException) as invalid:
        controls.save_reference_tables("section_setting", ReferenceTablesSaveRequest(tables=broken, base_version="v002"), ctx, ADMIN)
    assert invalid.value.status_code == 422
    assert control_store.list_versions(ctx.controls_root, "section_setting") == ["v001", "v002"]


def test_preview_of_operations_saves_nothing(ctx):
    controls.save_reference_tables("section_setting", ReferenceTablesSaveRequest(tables=_tables(), base_version="v001"), ctx, ADMIN)
    operations = '[{"op": "update", "sheet": "DefaultService_BU_Section", "match": {"Section": "2F1"}, "row": {"Service": "HP"}}]'
    preview = controls.preview_reference_tables("section_setting", ctx, file=None, operations=operations)
    assert (preview.base_version, preview.errors) == ("v002", [])
    assert [(c["change"], c["columns"]) for c in preview.diff] == [("changed", ["Service"])]
    assert control_store.list_versions(ctx.controls_root, "section_setting") == ["v001", "v002"]


REAL_SETTING = Path(__file__).resolve().parents[3] / "tets_data" / "Setting.xlsx"


@pytest.mark.skipif(not REAL_SETTING.is_file(), reason="local UAT files not present")
def test_the_real_setting_workbook_imports_without_error():
    tables, errors = rt.read_workbook(str(REAL_SETTING))
    assert errors == []
    assert len(tables[BU]) > 50 and len(tables[ENTITY]) > 30
    # The local copy was rebuilt from photos: its last row is a note typed in the Service column,
    # with no criterion. The import must refuse that row and nothing else.
    assert [e for e in rt.validate(tables) if "aucun critère" not in e] == []


def test_a_run_without_a_settings_file_ingests_the_stored_tables(tmp_path: Path):
    from app.main_pipeline_control.graph.nodes import _expand_multisheet_sources

    tables = _tables()
    tables[BU][0][rt.ACTIVE] = "False"
    params = ControlParams.model_validate(_definition(reference_tables=tables))
    ingested: dict[str, str] = {}
    row_counts: dict[str, int] = {}
    _expand_multisheet_sources(params, {}, ingested, row_counts, tmp_path, "20261210_120000")
    assert sorted(ingested) == ["setting_bu", "setting_entity", "setting_porto", "setting_type"]
    setting_bu = pd.read_parquet(ingested["setting_bu"])
    assert list(setting_bu["Section"]) == ["2F1"]  # the inactive BU3 row is not ingested
    assert row_counts["setting_entity"] == 1

    # Without stored tables and without a file there is nothing to ingest.
    nothing: dict[str, str] = {}
    _expand_multisheet_sources(ControlParams.model_validate(_definition()), {}, nothing, {}, tmp_path, "20261210_120000")
    assert nothing == {}


def test_the_chat_prompt_states_the_proposal_contract():
    from app.services.ai import chat_service
    from app.services.ai.chat_tool_service import parse_tool_call

    prompt = chat_service._ACTION_PROMPT_EXTENSION
    assert chat_service.ACTION_START in prompt and chat_service.ACTION_END in prompt
    for sheet, spec in rt.SHEETS.items():
        assert f"{sheet} : {', '.join(spec.columns)}" in prompt
    assert "qu'après confirmation" in prompt
    # A proposal block is not a tool call: the tool loop must leave it in the answer.
    assert parse_tool_call(f'{chat_service.ACTION_START}\n{{"type": "filter"}}\n{chat_service.ACTION_END}') is None
