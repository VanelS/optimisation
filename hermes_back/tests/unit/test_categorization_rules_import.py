"""Categorization rules live in the application: the mapping file is imported on the rules page, not at each run.

The import compiles the file exactly as a run on the mapping would, shows the difference with the champion, then
saves a new version whose rules are inline. A run then uses the champion's rules without any mapping file.
"""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from app.api import controls
from app.api.schemas import ImportCategorizationMappingRequest
from app.core import control_store
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.models.control_params import ControlParams, SourceParams
from app.services import categorization_rules_import as rules_import
from app.services.auth.security import CurrentUser, Role
from app.services.execution_manifest import prepare_execution_params

CONTROL = "manual_entries_categorization"
SHEET = "Mapping_Categorization_Formula"
CONTROLLER = CurrentUser(sub="u2", name="Controller", email="controller@hermes.local", role=Role.controller)
MANAGER = CurrentUser(sub="u3", name="Manager", email="manager@hermes.local", role=Role.manager)

FEES = (
    "if([PCI]='601000' and [Section]='A12','Fees',[Macro_Category])",
    "if([PCI]='601000' and [Section]='A12','Brokerage',[Submacro_Category])",
)
VALUATION = ("if([Entity]='NX000','Valuation',[Macro_Category])", None)
XLSX_SOURCE = {"mode": "xlsx", "sheet": SHEET, "instruction": "Whole sheet, formulas as text."}
FUNDING = ("if(contains([PCI_Description],'swap'),'Funding',[Macro_Category])", None)


def _definition(rules: list[dict] | None = None) -> dict:
    params: dict = {"rules_source": "mapping"}
    if rules is not None:
        params["categorization_rules"] = rules
    return {
        "control_id": CONTROL,
        "label": "Manual Entries Categorization",
        "data_ingestion": {
            "sources": {
                "synthese_od": {"mode": "csv", "separator": ";"},
                "mapping_categorization": XLSX_SOURCE,
            }
        },
        "data_transformation": {"engine": "python", "transform_ref": "manual_entries_categorization.apply_rules", "params": params},
        "process_control": {},
    }


def _workbook(path: Path, rows: list[tuple]) -> Path:
    """A mapping workbook: formulas are text in cells, one rule per row (its Excel row number is its rule_id)."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = SHEET
    sheet.append(("Key", "Formula_Macro_Category", "Formula_Submacro_Category"))
    for index, (macro, submacro) in enumerate(rows, start=1):
        sheet.append((f"K{index}", macro, submacro))
    book.save(path)
    return path


def _compiled(rows: list[tuple], tmp_path: Path) -> list[dict]:
    source = SourceParams.model_validate(XLSX_SOURCE)
    return rules_import.compile_mapping_file(_workbook(tmp_path / "compiled.xlsx", rows), source)["rules"]


# --- compilation, difference, new definition -------------------------------------------------------------------


def test_the_mapping_file_is_compiled_as_a_run_would_compile_it(tmp_path: Path):
    source = SourceParams.model_validate(XLSX_SOURCE)
    result = rules_import.compile_mapping_file(_workbook(tmp_path / "mapping.xlsx", [FEES, VALUATION]), source)
    assert [rule["rule_id"] for rule in result["rules"]] == [2, 3]
    assert [(rule["macro_category"], rule["submacro_category"]) for rule in result["rules"]] == [
        ("Fees", "Brokerage"),
        ("Valuation", "Missing"),
    ]
    assert result["macro_categories"] == ["Fees", "Valuation"]
    assert result["rules_digest"] == rules_import.rules_digest(result["rules"])


def test_a_formula_error_names_its_cell_and_saves_nothing(tmp_path: Path):
    source = SourceParams.model_validate(XLSX_SOURCE)
    broken = _workbook(tmp_path / "broken.xlsx", [FEES, ("if([PCI]='601000','Fees'", None)])
    with pytest.raises(rules_import.MappingImportError) as error:
        rules_import.compile_mapping_file(broken, source)
    assert [item["cell"] for item in error.value.diagnostics] == ["B3"]


def test_the_difference_with_the_champion_is_by_rule(tmp_path: Path):
    current = _compiled([FEES, VALUATION, FUNDING], tmp_path)  # rules 2, 3, 4
    proposed = _compiled([FEES, FUNDING], tmp_path)  # rule 3 now reads the swap formula; rule 4 is gone
    diff = rules_import.diff_rules(current, proposed)
    assert (diff["added"], diff["changed"], diff["removed"], diff["unchanged"]) == ([], [3], [4], 1)
    changed = diff["details"][0]
    assert (changed["rule_id"], changed["kind"]) == (3, "changed")
    assert (changed["before"]["macro_category"], changed["after"]["macro_category"]) == ("Valuation", "Funding")
    assert rules_import.diff_rules([], proposed)["added"] == [2, 3]


def test_the_new_definition_carries_the_rules_inline_and_nothing_else_changes(tmp_path: Path):
    doc = _definition()
    doc["data_transformation"]["params"]["rules_path"] = "old/mapping.xlsx"
    rules = _compiled([FEES], tmp_path)
    imported = rules_import.imported_definition(doc, rules)
    params = imported["data_transformation"]["params"]
    assert params["categorization_rules"] == rules
    assert params["rules_source"] == "inline"
    assert "rules_path" not in params
    assert imported["data_ingestion"] == doc["data_ingestion"]
    assert "categorization_rules" not in doc["data_transformation"]["params"]  # the champion document is not touched


# --- routes ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def ctx(tmp_path: Path):
    root = tmp_path / "controls"
    control_store.save_version(root, CONTROL, _definition())
    run_migrations(tmp_path / "hermes.db")
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    return SimpleNamespace(controls_root=root, db_path=tmp_path / "hermes.db", inputs_root=inputs)


def _request(ctx, rows: list[tuple], **extra) -> ImportCategorizationMappingRequest:
    _workbook(ctx.inputs_root / "mapping.xlsx", rows)
    return ImportCategorizationMappingRequest(filename="mapping.xlsx", **extra)


def test_the_preview_shows_the_rules_and_the_difference_and_saves_nothing(ctx):
    preview = controls.preview_categorization_import(CONTROL, _request(ctx, [FEES, VALUATION]), ctx)
    assert preview.rule_count == 2
    assert preview.champion == "v001"
    assert (preview.diff["added"], preview.diff["removed"]) == ([2, 3], [])
    assert [rule["rule_id"] for rule in preview.rules] == [2, 3]
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_the_import_saves_a_new_version_without_promoting_it_by_default(ctx):
    preview = controls.preview_categorization_import(CONTROL, _request(ctx, [FEES]), ctx)
    created = controls.import_categorization_rules(CONTROL, _request(ctx, [FEES], rules_digest=preview.rules_digest), ctx, CONTROLLER)
    assert (created.version, created.is_champion) == ("v002", False)
    saved = control_store.read_raw(ctx.controls_root, f"{CONTROL}@v002")["data_transformation"]["params"]
    assert [rule["rule_id"] for rule in saved["categorization_rules"]] == [2]
    assert saved["rules_source"] == "inline"
    with sqlite3.connect(ctx.db_path) as conn:
        events = conn.execute("SELECT action_type, control_version FROM history_events WHERE control_id = ?", (CONTROL,)).fetchall()
    assert events == [("categorization_rules_imported", "v002")]


def test_a_manager_can_promote_the_imported_rules_a_controller_cannot(ctx):
    preview = controls.preview_categorization_import(CONTROL, _request(ctx, [FEES]), ctx)
    with pytest.raises(HTTPException) as denied:
        controls.import_categorization_rules(
            CONTROL, _request(ctx, [FEES], rules_digest=preview.rules_digest, make_champion=True), ctx, CONTROLLER
        )
    assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    created = controls.import_categorization_rules(
        CONTROL, _request(ctx, [FEES], rules_digest=preview.rules_digest, make_champion=True), ctx, MANAGER
    )
    assert (created.version, created.is_champion) == ("v002", True)


def test_a_file_changed_since_the_preview_is_refused(ctx):
    preview = controls.preview_categorization_import(CONTROL, _request(ctx, [FEES]), ctx)
    with pytest.raises(HTTPException) as stale:
        controls.import_categorization_rules(CONTROL, _request(ctx, [FEES, VALUATION], rules_digest=preview.rules_digest), ctx, CONTROLLER)
    assert stale.value.status_code == 409
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_a_formula_error_is_a_422_with_its_cells(ctx):
    with pytest.raises(HTTPException) as error:
        controls.preview_categorization_import(CONTROL, _request(ctx, [("if([PCI]='601000','Fees'", None)]), ctx)
    assert error.value.status_code == 422
    assert [item["cell"] for item in error.value.detail["diagnostics"]] == ["B2"]


def test_only_the_categorization_control_imports_a_mapping(ctx):
    with pytest.raises(HTTPException) as error:
        controls.preview_categorization_import("od_data_generation", _request(ctx, [FEES]), ctx)
    assert error.value.status_code == 422


def test_a_missing_file_is_a_404(ctx):
    with pytest.raises(HTTPException) as error:
        controls.preview_categorization_import(CONTROL, ImportCategorizationMappingRequest(filename="absent.xlsx"), ctx)
    assert error.value.status_code == 404


# --- runs --------------------------------------------------------------------------------------------------------------


def test_a_run_uses_the_application_rules_by_default(tmp_path: Path):
    doc = _definition(_compiled([FEES], tmp_path))
    del doc["data_transformation"]["params"]["rules_source"]
    params = ControlParams.model_validate(doc)
    prepared, sources = prepare_execution_params(params, {"synthese_od": "od.csv", "mapping_categorization": "mapping.xlsx"})
    assert prepared.data_transformation.params["rules_source"] == "inline"
    assert "mapping_categorization" not in sources
    assert "mapping_categorization" not in prepared.data_ingestion.sources
