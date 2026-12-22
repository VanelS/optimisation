"""Categorization rules live in the application: the mapping file is imported on the rules page, not at each run.

The import compiles the file exactly as a run on the mapping would, shows the difference with the champion, then
saves a new version whose rules are inline. A run then uses the champion's rules without any mapping file.

A rule of the file is recognised by its content, whatever its row: a row inserted in the mapping no longer shifts
every rule below it. A workbook exported from the rules page carries the rule numbers and the statuses; imported
again, it gives the same rules back, and it can either replace the rules or be merged into them.
"""

import json
import sqlite3
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from app.api import controls
from app.api.schemas import ExportCategorizationRulesRequest, ImportCategorizationMappingRequest
from app.core import control_store
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.models.control_params import ControlParams, SourceParams
from app.services import categorization_rules_export as rules_export
from app.services import categorization_rules_import as rules_import
from app.services import promotion_rights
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


def test_the_difference_with_the_champion_is_by_content_not_by_row(tmp_path: Path):
    current = _compiled([FEES, VALUATION, FUNDING], tmp_path)  # rules 2, 3, 4
    proposed = _compiled([FEES, FUNDING], tmp_path)  # the row of rule 3 was deleted: the swap rule moved up to row 3
    diff = rules_import.diff_rules(current, proposed)
    assert (diff["added"], diff["changed"], diff["removed"], diff["unchanged"]) == ([], [], [3], 2)
    removed = diff["details"][0]
    assert (removed["rule_id"], removed["kind"]) == (3, "removed")
    assert (removed["before"]["macro_category"], removed["after"]) == ("Valuation", None)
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


def test_promoting_the_imported_rules_follows_the_roles_of_the_administration_console(ctx):
    promotion_rights.set_roles(["manager", "admin"], MANAGER, ctx.controls_root.parent)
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


def test_by_default_a_controller_promotes_the_imported_rules(ctx):
    preview = controls.preview_categorization_import(CONTROL, _request(ctx, [FEES]), ctx)
    created = controls.import_categorization_rules(
        CONTROL, _request(ctx, [FEES], rules_digest=preview.rules_digest, make_champion=True), ctx, CONTROLLER
    )
    assert (created.version, created.is_champion) == ("v002", True)
    with sqlite3.connect(ctx.db_path) as conn:
        events = conn.execute(
            "SELECT action_type, author_label FROM history_events WHERE control_id = ? ORDER BY rowid", (CONTROL,)
        ).fetchall()
    assert events == [("categorization_rules_imported", "Controller"), ("champion_changed", "Controller")]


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


# --- recognising rules by their content ------------------------------------------------------------------------------

NETTING = ("if([Desk]='NET','Netting',[Macro_Category])", None)
VALUATION_PA = ("if([Entity]='PA868','Valuation',[Macro_Category])", None)


def _plan(current: list[dict], compiled: dict, mode: str = "replace") -> dict:
    return rules_import.plan_import(current, compiled["rules"], numbers=compiled["numbers"], statuses=compiled["statuses"], mode=mode)


def _counts(diff: dict) -> tuple:
    return diff["added"], diff["changed"], diff["removed"], diff["unchanged"], diff["kept"]


def _file(rows: list[tuple], tmp_path: Path) -> dict:
    source = SourceParams.model_validate(XLSX_SOURCE)
    return rules_import.compile_mapping_file(_workbook(tmp_path / "file.xlsx", rows), source)


def test_a_row_inserted_in_the_mapping_is_one_addition_and_shifts_no_rule(tmp_path: Path):
    current = _compiled([FEES, VALUATION, FUNDING], tmp_path)  # rules 2, 3, 4
    plan = _plan(current, _file([FEES, NETTING, VALUATION, FUNDING], tmp_path))
    # Row 3 already names another rule of the application: the new rule takes the next free number.
    assert _counts(plan["diff"]) == ([5], [], [], 3, 0)
    assert [rule["rule_id"] for rule in plan["rules"]] == [2, 5, 3, 4]
    assert [rule["macro_category"] for rule in plan["rules"]] == ["Fees", "Netting", "Valuation", "Funding"]
    assert plan["rules"][0] == current[0] and plan["rules"][2:] == current[1:]


def test_a_retouched_row_of_a_file_without_numbers_is_a_removal_and_an_addition(tmp_path: Path):
    current = _compiled([FEES, VALUATION], tmp_path)  # rules 2, 3
    plan = _plan(current, _file([FEES, VALUATION_PA], tmp_path))
    assert _counts(plan["diff"]) == ([4], [], [3], 1, 0)
    kinds = {detail["rule_id"]: detail["kind"] for detail in plan["diff"]["details"]}
    assert kinds == {4: "added", 3: "removed"}


def test_the_first_import_numbers_the_rules_by_their_row(tmp_path: Path):
    plan = _plan([], _file([FEES, (None, None), VALUATION], tmp_path))
    assert [rule["rule_id"] for rule in plan["rules"]] == [2, 4]
    assert _counts(plan["diff"]) == ([2, 4], [], [], 0, 0)


def test_a_mapping_imported_again_keeps_the_statuses_set_in_the_application(tmp_path: Path):
    current = _compiled([FEES, VALUATION], tmp_path)
    current[0]["enabled"] = True  # what the toggle of the rules page writes on every rule
    current[1]["enabled"] = False
    plan = _plan(current, _file([FEES, VALUATION], tmp_path))
    assert _counts(plan["diff"]) == ([], [], [], 2, 0)
    assert plan["rules"] == current


def test_merging_a_file_removes_nothing(tmp_path: Path):
    current = _compiled([FEES, VALUATION, FUNDING], tmp_path)
    plan = _plan(current, _file([VALUATION, NETTING], tmp_path), mode="merge")
    assert _counts(plan["diff"]) == ([5], [], [], 1, 2)
    # The rules of the application keep their place; the new one comes last.
    assert [rule["rule_id"] for rule in plan["rules"]] == [2, 3, 4, 5]
    assert plan["rules"][:3] == current


def test_two_identical_rows_do_not_claim_the_same_rule(tmp_path: Path):
    current = _compiled([FEES], tmp_path)
    plan = _plan(current, _file([FEES, FEES], tmp_path))
    assert _counts(plan["diff"]) == ([3], [], [], 1, 0)


def test_an_unknown_mode_is_refused(tmp_path: Path):
    with pytest.raises(ValueError, match="mode"):
        _plan([], _file([FEES], tmp_path), mode="append")


# --- a workbook exported from the rules page ------------------------------------------------------------------------


def _exported(path: Path, rules: list[dict], *, version: str = "v002", total: int | None = None, edit=None) -> Path:
    """The workbook of the export, optionally edited as a user would in Excel (A: number, B: active, F and G: formulas)."""
    content = rules_export.export_workbook(rules, control_id=CONTROL, version=version, total_rules=total or len(rules))
    book = openpyxl.load_workbook(BytesIO(content))
    if edit is not None:
        edit(book[SHEET])
    book.save(path)
    return path


def _read(path: Path) -> dict:
    return rules_import.compile_mapping_file(path, SourceParams.model_validate(XLSX_SOURCE))


@pytest.fixture
def current(tmp_path: Path) -> list[dict]:
    """Rules of the application: numbers that are not rows any more, one rule disabled."""
    fees, valuation, funding = _compiled([FEES, VALUATION, FUNDING], tmp_path)
    return [{**fees, "rule_id": 10}, {**valuation, "rule_id": 11, "enabled": False}, {**funding, "rule_id": 12}]


def test_the_export_sheet_is_the_one_the_import_reads():
    assert rules_export.SHEET == rules_import.DEFAULT_SHEET == SHEET


def test_an_exported_workbook_imported_again_gives_exactly_the_same_rules(tmp_path: Path, current):
    compiled = _read(_exported(tmp_path / "export.xlsx", current))
    assert compiled["numbers"] == {2: 10, 3: 11, 4: 12}
    assert compiled["statuses"] == {2: True, 3: False, 4: True}
    plan = _plan(current, compiled)
    assert _counts(plan["diff"]) == ([], [], [], 3, 0)
    assert plan["rules"] == current


def test_a_filtered_export_merged_back_changes_nothing(tmp_path: Path, current):
    plan = _plan(current, _read(_exported(tmp_path / "export.xlsx", current[1:], total=3)), mode="merge")
    assert _counts(plan["diff"]) == ([], [], [], 2, 1)
    assert plan["rules"] == current


def test_a_filtered_export_replacing_the_rules_removes_the_others(tmp_path: Path, current):
    plan = _plan(current, _read(_exported(tmp_path / "export.xlsx", current[1:], total=3)))
    assert _counts(plan["diff"]) == ([], [], [10], 2, 0)
    assert plan["rules"] == current[1:]


def test_a_formula_edited_in_the_workbook_changes_the_rule_its_number_names(tmp_path: Path, current):
    def edit(sheet) -> None:
        sheet["F3"] = VALUATION_PA[0]  # rule 11

    plan = _plan(current, _read(_exported(tmp_path / "export.xlsx", current, edit=edit)))
    assert _counts(plan["diff"]) == ([], [11], [], 2, 0)
    changed = plan["rules"][1]
    assert (changed["rule_id"], changed["enabled"]) == (11, False)  # same number, same status
    assert rules_export.rule_formulas(changed)[0] == "if([Entity] = 'PA868', 'Valuation', [Macro_Category])"
    assert plan["rules"][0] == current[0] and plan["rules"][2] == current[2]
    (detail,) = plan["diff"]["details"]
    assert (detail["rule_id"], detail["kind"]) == (11, "changed")


def test_the_active_column_sets_the_status(tmp_path: Path, current):
    def edit(sheet) -> None:
        sheet["B2"] = "Non"  # rule 10 was active
        sheet["B3"] = "oui"  # rule 11 was not

    plan = _plan(current, _read(_exported(tmp_path / "export.xlsx", current, edit=edit)))
    assert _counts(plan["diff"]) == ([], [10, 11], [], 1, 0)
    assert [rule.get("enabled", True) for rule in plan["rules"]] == [False, True, True]
    details = {detail["rule_id"]: (detail["before"]["enabled"], detail["after"]["enabled"]) for detail in plan["diff"]["details"]}
    assert details == {10: (True, False), 11: (False, True)}
    # Only the status changed: the content of the rules is the one of the application.
    assert {key: value for key, value in plan["rules"][0].items() if key != "enabled"} == current[0]


def test_a_new_row_of_the_workbook_is_added_with_its_number_or_the_next_free_one(tmp_path: Path, current):
    def edit(sheet) -> None:
        sheet.append((40, "Oui", None, None, None, NETTING[0], None))  # a number the application does not use
        sheet.append((None, "Non", None, None, None, VALUATION_PA[0], None))  # no number: a new rule

    compiled = _read(_exported(tmp_path / "export.xlsx", current, edit=edit))
    assert compiled["numbers"] == {2: 10, 3: 11, 4: 12, 5: 40}
    plan = _plan(current, compiled)
    assert _counts(plan["diff"]) == ([40, 41], [], [], 3, 0)
    added = {rule["rule_id"]: (rule["macro_category"], rule.get("enabled", True)) for rule in plan["rules"][3:]}
    assert added == {40: ("Netting", True), 41: ("Valuation", False)}


def test_an_old_export_is_matched_by_content_then_by_number(tmp_path: Path, current):
    """The rules changed since the export: what still exists is recognised, the rest goes by its number."""
    old = _exported(tmp_path / "export.xlsx", current)
    fees, _, funding = current
    (netting,) = _compiled([NETTING], tmp_path)
    (valuation_pa,) = _compiled([VALUATION_PA], tmp_path)
    # Since then: rule 10 was renumbered 77, rule 11 was rewritten, rule 12 was deleted, rule 20 was added.
    now = [{**fees, "rule_id": 77}, {**valuation_pa, "rule_id": 11}, {**netting, "rule_id": 20}]
    plan = _plan(now, _read(old), mode="merge")
    assert _counts(plan["diff"]) == ([12], [11], [], 1, 1)
    by_id = {rule["rule_id"]: rule for rule in plan["rules"]}
    assert sorted(by_id) == [11, 12, 20, 77]
    assert by_id[77] == now[0]
    assert rules_export.rule_fingerprint(by_id[11]) == rules_export.rule_fingerprint(current[1])  # the file wins on rule 11
    assert by_id[12]["macro_category"] == funding["macro_category"]


@pytest.mark.parametrize(
    ("cell", "value", "message"),
    [
        ("A3", "abc", "Rule_ID"),
        ("A3", 2.5, "Rule_ID"),
        ("A3", 0, "Rule_ID"),
        ("A3", 10, "Rule_ID"),  # already the number of row 2
        ("B3", "peut-être", "Active"),
    ],
)
def test_a_wrong_number_or_status_names_its_cell_and_nothing_is_read(tmp_path: Path, current, cell, value, message):
    def edit(sheet) -> None:
        sheet[cell] = value

    with pytest.raises(rules_import.MappingImportError) as error:
        _read(_exported(tmp_path / "export.xlsx", current, edit=edit))
    assert [item["cell"] for item in error.value.diagnostics] == [cell]
    assert message in error.value.diagnostics[0]["message"]


def test_the_export_says_which_version_it_comes_from(tmp_path: Path, current):
    info = rules_import.read_export_info(_exported(tmp_path / "export.xlsx", current, version="v007"))
    assert info is not None and (info["format"], info["version"]) == (rules_export.FORMAT, "v007")
    assert rules_import.read_export_info(_workbook(tmp_path / "mapping.xlsx", [FEES])) is None
    csv = tmp_path / "mapping.csv"
    csv.write_text("Formula_Macro_Category;Formula_Submacro_Category\n", encoding="utf-8")
    assert rules_import.read_export_info(csv) is None


# --- routes: export, merge, version of the export ---------------------------------------------------------------------


@pytest.fixture
def with_rules(ctx):
    """v002, champion, holds FEES (2), VALUATION (3) and FUNDING (4)."""
    preview = controls.preview_categorization_import(CONTROL, _request(ctx, [FEES, VALUATION, FUNDING]), ctx)
    controls.import_categorization_rules(
        CONTROL, _request(ctx, [FEES, VALUATION, FUNDING], rules_digest=preview.rules_digest, make_champion=True), ctx, MANAGER
    )
    return ctx


def _champion_rules(ctx) -> list[dict]:
    reference = f"{CONTROL}@{control_store.champion_version(ctx.controls_root, CONTROL)}"
    return control_store.read_raw(ctx.controls_root, reference)["data_transformation"]["params"]["categorization_rules"]


def _export(ctx, rule_ids: list[int] | None = None, name: str = "export.xlsx") -> ImportCategorizationMappingRequest:
    """Export through the route, drop the workbook in the uploads: the request to import it."""
    body = None if rule_ids is None else ExportCategorizationRulesRequest(rule_ids=rule_ids)
    response = controls.export_categorization_rules(CONTROL, ctx, body)
    (ctx.inputs_root / name).write_bytes(response.body)
    return ImportCategorizationMappingRequest(filename=name)


def test_the_export_route_returns_the_workbook_of_the_selected_rules(with_rules):
    response = controls.export_categorization_rules(CONTROL, with_rules, ExportCategorizationRulesRequest(rule_ids=[4, 2]))
    assert response.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert 'filename="regles_categorisation_v002_' in response.headers["content-disposition"]
    book = openpyxl.load_workbook(BytesIO(response.body))
    rows = list(book[SHEET].iter_rows(values_only=True))
    assert [row[0] for row in rows[1:]] == [2, 4]
    info = dict(row[:2] for row in book[rules_export.INFO_SHEET].iter_rows(values_only=True) if row[0])
    assert (info["version"], info["rule_count"], info["total_rules"]) == ("v002", 2, 3)


def test_without_a_selection_every_rule_is_exported(with_rules):
    response = controls.export_categorization_rules(CONTROL, with_rules, None)
    rows = list(openpyxl.load_workbook(BytesIO(response.body))[SHEET].iter_rows(values_only=True))
    assert [row[0] for row in rows[1:]] == [2, 3, 4]


@pytest.mark.parametrize("rule_ids", [[2, 99], []])
def test_an_unknown_rule_or_an_empty_selection_is_a_422(with_rules, rule_ids):
    with pytest.raises(HTTPException) as error:
        controls.export_categorization_rules(CONTROL, with_rules, ExportCategorizationRulesRequest(rule_ids=rule_ids))
    assert error.value.status_code == 422


def test_only_the_categorization_control_exports_its_rules(with_rules):
    with pytest.raises(HTTPException) as error:
        controls.export_categorization_rules("od_data_generation", with_rules, None)
    assert error.value.status_code == 422


def test_the_export_imported_again_has_nothing_to_save(with_rules):
    preview = controls.preview_categorization_import(CONTROL, _export(with_rules), with_rules)
    assert _counts(preview.diff) == ([], [], [], 3, 0)
    assert preview.rules == _champion_rules(with_rules)
    assert (preview.mode, preview.source_version, preview.source_outdated) == ("replace", "v002", False)
    assert (preview.rule_count, preview.result_count) == (3, 3)


def test_a_filtered_export_can_replace_the_rules_or_be_merged(with_rules):
    request = _export(with_rules, [3])
    replaced = controls.preview_categorization_import(CONTROL, request, with_rules)
    assert _counts(replaced.diff) == ([], [], [2, 4], 1, 0)
    assert (replaced.rule_count, replaced.result_count) == (1, 1)
    merged = controls.preview_categorization_import(CONTROL, request.model_copy(update={"mode": "merge"}), with_rules)
    assert _counts(merged.diff) == ([], [], [], 1, 2)
    assert (merged.mode, merged.rule_count, merged.result_count) == ("merge", 1, 3)
    assert merged.rules == _champion_rules(with_rules)


def test_the_import_saves_what_the_preview_of_the_same_mode_showed(with_rules):
    def edit(sheet) -> None:
        sheet["F2"] = VALUATION_PA[0]  # the only row: rule 3

    request = _export(with_rules, [3])
    _exported(with_rules.inputs_root / "export.xlsx", [_champion_rules(with_rules)[1]], edit=edit)
    merged = controls.preview_categorization_import(CONTROL, request.model_copy(update={"mode": "merge"}), with_rules)
    assert _counts(merged.diff) == ([], [3], [], 0, 2)
    # The digest is the one of the result: the same file in the other mode is another import.
    with pytest.raises(HTTPException) as other_mode:
        controls.import_categorization_rules(
            CONTROL, request.model_copy(update={"rules_digest": merged.rules_digest}), with_rules, CONTROLLER
        )
    assert other_mode.value.status_code == 409
    created = controls.import_categorization_rules(
        CONTROL, request.model_copy(update={"mode": "merge", "rules_digest": merged.rules_digest}), with_rules, CONTROLLER
    )
    assert created.version == "v003"
    saved = control_store.read_raw(with_rules.controls_root, f"{CONTROL}@v003")["data_transformation"]["params"]["categorization_rules"]
    assert [rule["rule_id"] for rule in saved] == [2, 3, 4]
    assert rules_export.rule_formulas(saved[1])[0] == "if([Entity] = 'PA868', 'Valuation', [Macro_Category])"
    assert saved[0] == _champion_rules(with_rules)[0] and saved[2] == _champion_rules(with_rules)[2]
    with sqlite3.connect(with_rules.db_path) as conn:
        (metadata,) = conn.execute(
            "SELECT metadata_json FROM history_events WHERE control_id = ? AND control_version = 'v003'", (CONTROL,)
        ).fetchone()
    recorded = json.loads(metadata)
    assert (recorded["mode"], recorded["kept"], recorded["changed"], recorded["source_version"]) == ("merge", 2, 1, "v002")


def test_an_export_of_an_older_version_is_flagged(with_rules):
    request = _export(with_rules, [2, 3])  # exported from v002
    rules = _champion_rules(with_rules)
    control_store.save_version(with_rules.controls_root, CONTROL, _definition(rules[:2]), make_champion=True)  # v003: rule 4 deleted
    preview = controls.preview_categorization_import(CONTROL, request.model_copy(update={"mode": "merge"}), with_rules)
    assert (preview.champion, preview.source_version, preview.source_outdated) == ("v003", "v002", True)
    assert _counts(preview.diff) == ([], [], [], 2, 0)


def test_an_exported_workbook_is_read_whatever_the_mapping_source_of_the_control(with_rules):
    request = _export(with_rules)
    doc = _definition(_champion_rules(with_rules))
    doc["data_ingestion"]["sources"]["mapping_categorization"] = {"mode": "xlsx", "sheet": "Feuille du métier", "instruction": "x"}
    control_store.save_version(with_rules.controls_root, CONTROL, doc, make_champion=True)
    preview = controls.preview_categorization_import(CONTROL, request, with_rules)
    assert _counts(preview.diff) == ([], [], [], 3, 0)
    # A mapping of the business is still read with the settings of the control.
    with pytest.raises(HTTPException) as missing_sheet:
        controls.preview_categorization_import(CONTROL, _request(with_rules, [FEES]), with_rules)
    assert missing_sheet.value.status_code == 422


def test_a_rule_no_formula_can_express_stops_the_export_with_its_number(with_rules):
    rules = _champion_rules(with_rules)
    rules[0] = {
        "rule_id": 2,
        "macro_category": "M",
        "submacro_category": "S",
        "conditions": [{"column": "PCI", "op": "regex", "value": "^6"}],
    }
    control_store.save_version(with_rules.controls_root, CONTROL, _definition(rules), make_champion=True)
    with pytest.raises(HTTPException) as error:
        controls.export_categorization_rules(CONTROL, with_rules, None)
    assert error.value.status_code == 422
    assert "Règle 2" in error.value.detail
