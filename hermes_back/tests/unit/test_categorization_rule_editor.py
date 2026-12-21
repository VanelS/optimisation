"""A categorization rule is written in the application as the two formulas of a mapping row (rule editor).

The editor compiles the formulas exactly as the import compiles a row of the mapping, reopens any rule as formulas,
and says in words what the compiled rule does. Saving creates a new version from the version being worked on; only
a manager or an administrator promotes it, and the journal keeps who saved the rule and who promoted it.
"""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from app.api import controls
from app.api.schemas import (
    ControlVersionRequest,
    ExportCategorizationRulesRequest,
    ImportCategorizationMappingRequest,
    RuleFormulaAssistRequest,
    RuleFormulaRequest,
    SaveRuleFormulaRequest,
    SetChampionRequest,
    ToggleCategorizationRulesRequest,
    UpsertCategorizationRuleRequest,
)
from app.core import control_store, repository
from app.core.migrations.runner import run_migrations
from app.core.scope import Scope
from app.main_pipeline_control.models.control_params import SourceParams
from app.main_pipeline_control.step2_data_transformation.transform.easymorph_formula import without_positions
from app.services import categorization_rule_editor as editor
from app.services import categorization_rules_import as rules_import
from app.services.auth.security import CurrentUser, Role
from tests.unit.test_categorization_rules_import import CONTROL, FEES, FUNDING, VALUATION, XLSX_SOURCE, _definition, _workbook

CONTROLLER = CurrentUser(sub="u2", name="Controller", email="controller@hermes.local", role=Role.controller)
MANAGER = CurrentUser(sub="u3", name="Manager", email="manager@hermes.local", role=Role.manager)
EVERYTHING = Scope(all=True, user_sub=None, user_name=None)
TYPED = {
    "rule_id": 9,
    "macro_category": "Fees",
    "submacro_category": "Custody",
    "conditions": [{"column": "PCI", "op": "starts_with", "value": "60"}, {"column": "Entity", "op": "not_in", "value": ["NX1", "NX2"]}],
}
BROKEN = "if([PCI]='601000','Fees'"


def _imported(rows: list[tuple], tmp_path: Path) -> list[dict]:
    """The rules the import gives for these mapping rows (the first row is rule 2)."""
    source = SourceParams.model_validate(XLSX_SOURCE)
    return rules_import.compile_mapping_file(_workbook(tmp_path / "compiled.xlsx", rows), source)["rules"]


# --- compiling the two formulas ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("row", [FEES, VALUATION, FUNDING, (None, "if(isempty([Section]),'None - ' & [PCI],[Submacro_Category])")])
def test_the_editor_compiles_a_rule_exactly_as_the_import_compiles_its_row(tmp_path: Path, row: tuple):
    compiled = editor.compile_rule(*row, rule_id=2)
    assert compiled["diagnostics"] == []
    assert compiled["rule"] == {**_imported([row], tmp_path)[0], "enabled": True}


def test_a_disabled_rule_is_compiled_disabled():
    assert editor.compile_rule(*FEES, rule_id=4, enabled=False)["rule"]["enabled"] is False


def test_a_formula_error_says_which_formula_where_and_why():
    compiled = editor.compile_rule(BROKEN, FEES[1])
    assert compiled["rule"] is None
    assert compiled["diagnostics"] == [{"dimension": "macro", "kind": "syntax", "position": 24, "message": "« ) » attendu."}]


def test_each_formula_has_its_own_diagnostic():
    compiled = editor.compile_rule("if([PCI]='601000','Fees',[Other])", "[PCI]='601000'")
    assert [(item["dimension"], item["position"]) for item in compiled["diagnostics"]] == [("macro", 25), ("submacro", 5)]
    assert compiled["diagnostics"][0]["message"] == "Dernier argument invalide : [Macro_Category] ou 'Missing' attendu."
    assert compiled["diagnostics"][1]["message"] == "La formule doit être de la forme if(condition, catégorie, [Submacro_Category])."


def test_the_messages_of_the_compiler_are_kept_in_english():
    assert editor.compile_rule(BROKEN, None, lang="en")["diagnostics"][0]["message"] == "Expected ')'"


def test_a_message_without_translation_is_shown_as_the_compiler_wrote_it():
    assert editor.message("Something the compiler will say one day", "fr") == "Something the compiler will say one day"


@pytest.mark.parametrize(
    ("formula", "message"),
    [
        ("if([PCI]='601000,'Fees',[Macro_Category])", "Texte non fermé : il manque une apostrophe."),
        ("if([PCI = '601000', 'Fees', 'Missing')", "Nom de colonne non fermé ou vide : une colonne s'écrit [Colonne]."),
        ("if([] = '601000', 'Fees', 'Missing')", "Nom de colonne non fermé ou vide : une colonne s'écrit [Colonne]."),
        ("if(PCI='601000','Fees',[Macro_Category])", "Mot inconnu : pci. Une colonne s'écrit entre crochets, un texte entre apostrophes."),
        ("if(lower([PCI])='a','Fees',[Macro_Category])", "Fonction inconnue ou nombre d'arguments incorrect : lower."),
        ("if([PCI]='601000','Fees',[Macro_Category]) and", "Une valeur ou une expression est attendue ici."),
        ("if([PCI]='601000','Fees',[Macro_Category]) 'x'", "Texte en trop après la fin de la formule."),
        ("if([PCI],'Fees',[Macro_Category])", "Une condition (vrai ou faux) est attendue ici."),
        ("if([PCI]='601000',[Section],[Macro_Category])", "La macro doit être un texte fixe, entre apostrophes."),
        ("if([PCI]='601000' § 1,'Fees',[Macro_Category])", "Caractère ou opérateur non pris en charge."),
    ],
)
def test_the_usual_mistakes_are_explained_in_french(formula: str, message: str):
    assert editor.compile_rule(formula, None)["diagnostics"][0]["message"] == message


def test_a_rule_needs_at_least_one_formula():
    for formulas in ((None, None), ("", "   ")):
        compiled = editor.compile_rule(*formulas)
        assert compiled["rule"] is None
        assert compiled["diagnostics"] == [
            {"dimension": "macro", "kind": "missing", "position": 0, "message": "Renseignez au moins une des deux formules."}
        ]


# --- the check shown while typing --------------------------------------------------------------------------------------


def test_the_check_says_what_the_rule_does():
    checked = editor.check(*FEES, rule_id=5)
    assert checked["valid"] is True
    assert checked["diagnostics"] == []
    assert checked["description"] == "Si PCI vaut « 601000 » et Section vaut « A12 » : macro « Fees », sous-macro « Brokerage »."
    assert (checked["macro_category"], checked["submacro_category"], checked["submacro_computed"]) == ("Fees", "Brokerage", False)
    assert checked["columns"] == ["PCI", "Section"]
    assert checked["rule"]["rule_id"] == 5


def test_the_check_of_a_macro_only_rule_names_no_sub_macro():
    checked = editor.check(*VALUATION)
    assert (checked["macro_category"], checked["submacro_category"], checked["submacro_computed"]) == ("Valuation", None, False)


def test_the_check_of_a_computed_sub_macro_says_it_is_computed():
    checked = editor.check(None, "if([PCI]='601000','Fees - ' & [Section],[Submacro_Category])")
    assert (checked["macro_category"], checked["submacro_category"], checked["submacro_computed"]) == (None, None, True)
    assert checked["columns"] == ["PCI", "Section"]


def test_the_check_of_a_wrong_formula_has_no_rule_and_no_sentence():
    checked = editor.check(BROKEN, None)
    assert (checked["valid"], checked["rule"], checked["description"]) == (False, None, "")
    assert checked["columns"] == []


def test_the_check_in_english():
    assert editor.check(*VALUATION, lang="en")["description"] == 'If Entity equals "NX000": macro "Valuation".'


# --- reopening a rule as formulas -----------------------------------------------------------------------------------


@pytest.mark.parametrize("row", [FEES, VALUATION, FUNDING])
def test_a_rule_reopens_as_formulas_that_compile_back_to_it(tmp_path: Path, row: tuple):
    rule = {**_imported([row], tmp_path)[0], "enabled": True}
    opened = editor.open_rule(rule)
    assert opened["editable"] is True
    again = editor.compile_rule(opened["macro_formula"], opened["submacro_formula"], rule_id=rule["rule_id"])["rule"]
    # Positions are those of the spelling: the formula written back is spaced its own way.
    assert without_positions(again) == without_positions(rule)


def test_a_rule_typed_in_the_old_editor_reopens_as_formulas():
    opened = editor.open_rule(TYPED)
    assert opened["macro_formula"] == "if(left([PCI], 2) = '60' and not in([Entity], 'NX1,NX2', ','), 'Fees', [Macro_Category])"
    assert opened["submacro_formula"] == "if(left([PCI], 2) = '60' and not in([Entity], 'NX1,NX2', ','), 'Custody', [Submacro_Category])"
    assert (opened["rule_id"], opened["enabled"], opened["editable"], opened["reason"]) == (9, True, True, None)
    assert (
        opened["description"]
        == "Si PCI commence par « 60 » et Entity n'est pas parmi « NX1 », « NX2 » : macro « Fees », sous-macro « Custody »."
    )


def test_a_rule_no_formula_can_write_opens_empty_with_the_reason():
    opened = editor.open_rule({**TYPED, "enabled": False, "conditions": [{"column": "PCI", "op": "matches", "value": "6.*"}]})
    assert (opened["macro_formula"], opened["submacro_formula"], opened["editable"], opened["enabled"]) == (None, None, False, False)
    assert "matches" in opened["reason"]
    assert opened["description"] == ""


# --- putting the rule in the list ------------------------------------------------------------------------------------


def test_an_edited_rule_keeps_its_place_and_a_new_one_goes_last():
    rules = [{"rule_id": 2, "x": 1}, {"rule_id": 5, "x": 2}]
    assert editor.put_rule(rules, {"rule_id": 2, "x": 9}, create=False) == [{"rule_id": 2, "x": 9}, {"rule_id": 5, "x": 2}]
    assert editor.put_rule(rules, {"rule_id": 3, "x": 9}, create=True) == [*rules, {"rule_id": 3, "x": 9}]
    assert rules == [{"rule_id": 2, "x": 1}, {"rule_id": 5, "x": 2}]


def test_a_new_rule_never_takes_the_number_of_another_and_an_edit_needs_its_rule():
    rules = [{"rule_id": 2}, {"rule_id": 5}]
    with pytest.raises(editor.RuleNumberTakenError):
        editor.put_rule(rules, {"rule_id": 5}, create=True)
    with pytest.raises(editor.RuleMissingError):
        editor.put_rule(rules, {"rule_id": 3}, create=False)
    assert editor.next_rule_id(rules) == 6
    assert editor.next_rule_id([]) == 1


# --- routes ------------------------------------------------------------------------------------------------------------


@pytest.fixture
def ctx(tmp_path: Path):
    root = tmp_path / "controls"
    control_store.save_version(root, CONTROL, _definition([{**editor.compile_rule(*FEES, rule_id=2)["rule"]}, dict(TYPED)]))
    run_migrations(tmp_path / "hermes.db")
    inputs, untracked = tmp_path / "inputs", tmp_path / "untracked"
    inputs.mkdir()
    untracked.mkdir()
    return SimpleNamespace(controls_root=root, db_path=tmp_path / "hermes.db", inputs_root=inputs, untracked_dir=untracked)


def _rules(ctx, version: str) -> list[dict]:
    return control_store.read_raw(ctx.controls_root, f"{CONTROL}@{version}")["data_transformation"]["params"]["categorization_rules"]


def _events(ctx) -> list[tuple]:
    with sqlite3.connect(ctx.db_path) as conn:
        return conn.execute(
            "SELECT action_type, control_version, author_id, metadata_json FROM history_events WHERE control_id = ? ORDER BY rowid",
            (CONTROL,),
        ).fetchall()


def _save(ctx, user=CONTROLLER, **fields):
    return controls.save_rule_formula(CONTROL, SaveRuleFormulaRequest(**fields), ctx, user)


def test_the_check_route_answers_200_for_a_wrong_formula(ctx):
    checked = controls.check_rule_formula(CONTROL, RuleFormulaRequest(macro_formula=BROKEN))
    assert checked.valid is False
    assert checked.diagnostics[0]["position"] == 24
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_the_check_route_gives_the_sentence_in_the_language_asked(ctx):
    checked = controls.check_rule_formula(CONTROL, RuleFormulaRequest(macro_formula=VALUATION[0], lang="en"))
    assert (checked.valid, checked.description) == (True, 'If Entity equals "NX000": macro "Valuation".')


def test_a_rule_of_the_champion_opens_as_formulas(ctx):
    opened = controls.open_rule_formula(CONTROL, 9, ctx)
    assert opened.macro_formula == "if(left([PCI], 2) = '60' and not in([Entity], 'NX1,NX2', ','), 'Fees', [Macro_Category])"
    assert opened.editable is True


def test_an_unknown_rule_is_a_404(ctx):
    with pytest.raises(HTTPException) as error:
        controls.open_rule_formula(CONTROL, 404, ctx)
    assert error.value.status_code == 404


def test_saving_a_new_rule_creates_a_version_that_is_not_the_champion(ctx):
    saved = _save(ctx, create=True, macro_formula=VALUATION[0])
    assert (saved.version, saved.is_champion, saved.rule_id) == ("v002", False, 10)
    assert control_store.champion_version(ctx.controls_root, CONTROL) == "v001"
    assert _rules(ctx, "v002") == [*_rules(ctx, "v001"), editor.compile_rule(*VALUATION, rule_id=10)["rule"]]


def test_the_journal_keeps_who_saved_the_rule(ctx):
    _save(ctx, create=True, macro_formula=VALUATION[0])
    [(action, version, author, metadata)] = _events(ctx)
    assert (action, version, author) == ("categorization_rule_saved", "v002", "u2")
    assert json.loads(metadata) == {
        "rule_id": 10,
        "created": True,
        "enabled": True,
        "base_version": "v001",
        "macro_category": "Valuation",
        "submacro_category": None,
        "promoted": False,
    }


def test_editing_a_rule_replaces_it_in_place(ctx):
    saved = _save(ctx, rule_id=2, macro_formula=FUNDING[0], enabled=False)
    assert (saved.version, saved.rule_id) == ("v002", 2)
    rules = _rules(ctx, "v002")
    assert [rule["rule_id"] for rule in rules] == [2, 9]
    assert rules[0] == editor.compile_rule(*FUNDING, rule_id=2, enabled=False)["rule"]


def test_changes_stack_on_the_version_being_worked_on(ctx):
    """Without this, a second change would start again from the champion and lose the first one."""
    first = _save(ctx, create=True, macro_formula=VALUATION[0])
    second = _save(ctx, create=True, macro_formula=FUNDING[0], base_version=first.version)
    assert (second.version, second.rule_id) == ("v003", 11)
    assert [rule["rule_id"] for rule in _rules(ctx, "v003")] == [2, 9, 10, 11]
    assert control_store.champion_version(ctx.controls_root, CONTROL) == "v001"


def test_only_a_manager_or_an_administrator_promotes_a_saved_rule(ctx):
    with pytest.raises(HTTPException) as denied:
        _save(ctx, create=True, macro_formula=VALUATION[0], make_champion=True)
    assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    saved = _save(ctx, MANAGER, create=True, macro_formula=VALUATION[0], make_champion=True)
    assert (saved.version, saved.is_champion) == ("v002", True)


def test_the_journal_keeps_who_promoted_the_rule(ctx):
    _save(ctx, MANAGER, create=True, macro_formula=VALUATION[0], make_champion=True)
    assert [(action, version, author) for action, version, author, _ in _events(ctx)] == [
        ("categorization_rule_saved", "v002", "u3"),
        ("champion_changed", "v002", "u3"),
    ]


def test_a_wrong_formula_is_a_422_with_its_diagnostics_and_saves_nothing(ctx):
    with pytest.raises(HTTPException) as error:
        _save(ctx, create=True, macro_formula=BROKEN)
    assert error.value.status_code == 422
    assert error.value.detail["diagnostics"][0]["position"] == 24
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    assert _events(ctx) == []


def test_a_new_rule_cannot_take_a_number_in_use(ctx):
    with pytest.raises(HTTPException) as error:
        _save(ctx, create=True, rule_id=9, macro_formula=VALUATION[0])
    assert error.value.status_code == 409
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_a_new_rule_takes_the_free_number_asked(ctx):
    assert _save(ctx, create=True, rule_id=40, macro_formula=VALUATION[0]).rule_id == 40


def test_editing_a_rule_that_is_not_in_the_version_is_a_404(ctx):
    with pytest.raises(HTTPException) as error:
        _save(ctx, rule_id=77, macro_formula=VALUATION[0])
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as missing:
        _save(ctx, macro_formula=VALUATION[0])
    assert missing.value.status_code == 422


def test_an_unknown_base_version_is_a_404(ctx):
    with pytest.raises(HTTPException) as error:
        _save(ctx, create=True, macro_formula=VALUATION[0], base_version="v099")
    assert error.value.status_code == 404


def test_only_the_categorization_control_has_formula_rules(ctx):
    for call in (
        lambda: controls.check_rule_formula("od_data_generation", RuleFormulaRequest(macro_formula=VALUATION[0])),
        lambda: controls.save_rule_formula(
            "od_data_generation", SaveRuleFormulaRequest(create=True, macro_formula=VALUATION[0]), ctx, CONTROLLER
        ),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 422


# --- the version being worked on, for the rest of the page -------------------------------------------------------------


def test_the_rules_of_a_version_that_is_not_the_champion_can_be_read(ctx):
    saved = _save(ctx, create=True, macro_formula=VALUATION[0])
    assert [rule["rule_id"] for rule in controls.get_categorization_rules(CONTROL, ctx)] == [2, 9]
    assert [rule["rule_id"] for rule in controls.get_categorization_rules(CONTROL, ctx, version=saved.version)] == [2, 9, 10]
    with pytest.raises(HTTPException) as error:
        controls.get_categorization_rules(CONTROL, ctx, version="v099")
    assert error.value.status_code == 404
    assert controls.open_rule_formula(CONTROL, 10, ctx, version=saved.version).macro_formula == (
        "if([Entity] = 'NX000', 'Valuation', [Macro_Category])"
    )


def test_the_export_follows_the_version_being_worked_on(ctx):
    saved = _save(ctx, create=True, macro_formula=VALUATION[0])
    with pytest.raises(HTTPException) as unknown:
        controls.export_categorization_rules(CONTROL, ctx, ExportCategorizationRulesRequest(rule_ids=[10]))
    assert unknown.value.status_code == 422
    response = controls.export_categorization_rules(CONTROL, ctx, ExportCategorizationRulesRequest(rule_ids=[10], version=saved.version))
    assert f"regles_categorisation_{saved.version}_" in response.headers["content-disposition"]


# --- columns proposed while typing ------------------------------------------------------------------------------------


def test_the_columns_proposed_are_those_of_the_rules_and_of_the_last_run(ctx):
    parquet = ctx.untracked_dir / "synthese_od.parquet"
    pd.DataFrame({"PCI": ["601000"], "Section": ["A12"], "Currency": ["EUR"]}).to_parquet(parquet)
    repository.create_execution(ctx.db_path, run_id="run-1", control_id=CONTROL, control_version="v001", sources={})
    repository.set_ingested_paths(ctx.db_path, "run-1", ingested_paths={"synthese_od": str(parquet)})
    columns = controls.rule_formula_columns(CONTROL, ctx, scope=EVERYTHING)
    assert columns.data_columns == ["Currency", "PCI", "Section"]
    assert columns.run_id == "run-1"
    assert columns.columns == ["Currency", "Entity", "Macro_Category", "PCI", "Section", "Submacro_Category"]


def test_without_a_run_the_columns_are_those_of_the_rules(ctx):
    columns = controls.rule_formula_columns(CONTROL, ctx, scope=EVERYTHING)
    assert (columns.data_columns, columns.run_id) == ([], None)
    assert columns.columns == ["Entity", "Macro_Category", "PCI", "Section", "Submacro_Category"]


def test_a_run_out_of_scope_gives_no_column(ctx):
    parquet = ctx.untracked_dir / "synthese_od.parquet"
    pd.DataFrame({"Currency": ["EUR"]}).to_parquet(parquet)
    repository.create_execution(ctx.db_path, run_id="run-1", control_id=CONTROL, control_version="v001", sources={})
    repository.set_ingested_paths(ctx.db_path, "run-1", ingested_paths={"synthese_od": str(parquet)})
    columns = controls.rule_formula_columns(CONTROL, ctx, scope=Scope(all=False, user_sub="someone-else", user_name="Someone"))
    assert columns.data_columns == []


# --- the older routes: same guard rails --------------------------------------------------------------------------------


def _typed_request(**extra) -> UpsertCategorizationRuleRequest:
    return UpsertCategorizationRuleRequest(rule={**TYPED, "rule_id": 12}, **extra)


def test_the_older_routes_no_longer_promote_for_a_controller(ctx):
    calls = (
        lambda user: controls.upsert_categorization_rule(CONTROL, _typed_request(make_champion=True), ctx, user),
        lambda user: controls.toggle_categorization_rules(
            CONTROL, ToggleCategorizationRulesRequest(enabled_rule_ids=[2], make_champion=True), ctx, user
        ),
        lambda user: controls.delete_categorization_rule(CONTROL, 9, ctx, user, make_champion=True),
    )
    for call in calls:
        with pytest.raises(HTTPException) as denied:
            call(CONTROLLER)
        assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    assert _events(ctx) == []
    assert [call(MANAGER).is_champion for call in calls] == [True, True, True]


def test_the_older_routes_leave_a_line_in_the_journal(ctx):
    controls.upsert_categorization_rule(CONTROL, _typed_request(), ctx, CONTROLLER)
    controls.toggle_categorization_rules(CONTROL, ToggleCategorizationRulesRequest(enabled_rule_ids=[2]), ctx, CONTROLLER)
    controls.delete_categorization_rule(CONTROL, 9, ctx, MANAGER, make_champion=True)
    assert [(action, version, author) for action, version, author, _ in _events(ctx)] == [
        ("categorization_rule_saved", "v002", "u2"),
        ("categorization_rules_toggled", "v003", "u2"),
        ("categorization_rule_deleted", "v004", "u3"),
        ("champion_changed", "v004", "u3"),
    ]
    toggled = json.loads(_events(ctx)[1][3])
    assert (toggled["enabled"], toggled["disabled"], toggled["base_version"]) == ([], [9], "v001")


def test_the_older_routes_work_on_the_version_asked(ctx):
    first = controls.upsert_categorization_rule(CONTROL, _typed_request(), ctx, CONTROLLER)
    toggled = controls.toggle_categorization_rules(
        CONTROL, ToggleCategorizationRulesRequest(enabled_rule_ids=[2, 9], base_version=first.version), ctx, CONTROLLER
    )
    assert [(rule["rule_id"], rule["enabled"]) for rule in _rules(ctx, toggled.version)] == [(2, True), (9, True), (12, False)]
    deleted = controls.delete_categorization_rule(CONTROL, 9, ctx, CONTROLLER, base_version=toggled.version)
    assert [rule["rule_id"] for rule in _rules(ctx, deleted.version)] == [2, 12]


def test_an_import_promoted_by_a_manager_leaves_the_promotion_in_the_journal(ctx):
    _workbook(ctx.inputs_root / "mapping.xlsx", [FEES])
    preview = controls.preview_categorization_import(CONTROL, ImportCategorizationMappingRequest(filename="mapping.xlsx"), ctx)
    request = ImportCategorizationMappingRequest(filename="mapping.xlsx", rules_digest=preview.rules_digest, make_champion=True)
    controls.import_categorization_rules(CONTROL, request, ctx, MANAGER)
    assert [(action, version, author) for action, version, author, _ in _events(ctx)] == [
        ("categorization_rules_imported", "v002", "u3"),
        ("champion_changed", "v002", "u3"),
    ]


# --- promoting from anywhere else ------------------------------------------------------------------------------------------


def test_a_controller_cannot_promote_changed_rules_from_the_versions_page_either(ctx):
    """Otherwise the rule saved without promotion would be promoted one tab further by the same person."""
    saved = _save(ctx, create=True, macro_formula=VALUATION[0])
    with pytest.raises(HTTPException) as denied:
        controls.set_champion(CONTROL, SetChampionRequest(version=saved.version), ctx, CONTROLLER)
    assert denied.value.status_code == 403
    assert control_store.champion_version(ctx.controls_root, CONTROL) == "v001"
    assert controls.set_champion(CONTROL, SetChampionRequest(version=saved.version), ctx, MANAGER).is_champion is True
    assert [(action, version, author) for action, version, author, _ in _events(ctx)][-1] == ("champion_changed", "v002", "u3")


def test_a_controller_still_promotes_a_version_that_keeps_the_rules(ctx):
    document = control_store.read_raw(ctx.controls_root, f"{CONTROL}@v001") | {"label": "Another label"}
    created = controls.create_version(CONTROL, ControlVersionRequest(definition=document, make_champion=False), ctx, CONTROLLER)
    assert controls.set_champion(CONTROL, SetChampionRequest(version=created.version), ctx, CONTROLLER).is_champion is True


def test_a_controller_cannot_create_a_champion_with_other_rules(ctx):
    document = control_store.read_raw(ctx.controls_root, f"{CONTROL}@v001")
    document["data_transformation"]["params"]["categorization_rules"].pop()
    with pytest.raises(HTTPException) as denied:
        controls.create_version(CONTROL, ControlVersionRequest(definition=document, make_champion=True), ctx, CONTROLLER)
    assert denied.value.status_code == 403
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    kept = controls.create_version(CONTROL, ControlVersionRequest(definition=document, make_champion=False), ctx, CONTROLLER)
    assert (kept.version, kept.is_champion) == ("v002", False)
    assert controls.create_version(CONTROL, ControlVersionRequest(definition=document, make_champion=True), ctx, MANAGER).is_champion


# --- help from the AI, on request ----------------------------------------------------------------------------------------


class _Model:
    model_name = "gemini-3.0-flash"

    def __init__(self, answer: dict):
        self.answer = answer
        self.calls: list = []

    def invoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=json.dumps(self.answer), additional_kwargs={})


def _assist(ctx, monkeypatch, model, formula=BROKEN, enabled=True):
    monkeypatch.setattr(controls.settings, "hermes_llm_enabled", enabled)
    monkeypatch.setattr(controls, "build_chat_model", lambda **_: model)
    return controls.assist_rule_formula(CONTROL, RuleFormulaAssistRequest(dimension="macro", formula=formula), ctx, CONTROLLER)


def test_the_ai_proposes_a_formula_only_the_compiler_validates(ctx, monkeypatch):
    fixed = "if([PCI]='601000','Fees',[Macro_Category])"
    model = _Model({"explanation": "Il manque la valeur par défaut.", "suggested_formula": fixed, "warnings": []})
    answer = _assist(ctx, monkeypatch, model)
    assert (answer.status, answer.suggested_formula, answer.explanation) == ("suggestion_valid", fixed, "Il manque la valeur par défaut.")
    sent = json.loads(model.calls[0][1].content)
    assert (sent["original_formula"], sent["dimension"], sent["position"]) == (BROKEN, "macro", 24)
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_a_proposal_that_does_not_compile_is_flagged(ctx, monkeypatch):
    model = _Model({"explanation": "Essai.", "suggested_formula": "if([PCI]='601000','Fees'", "warnings": []})
    assert _assist(ctx, monkeypatch, model).status == "suggestion_invalid"


def test_the_ai_is_not_called_for_a_formula_that_compiles(ctx, monkeypatch):
    model = _Model({"explanation": "x", "suggested_formula": None, "warnings": []})
    answer = _assist(ctx, monkeypatch, model, formula=VALUATION[0])
    assert (answer.status, answer.suggested_formula) == ("formula_valid", None)
    assert model.calls == []
    assert _events(ctx) == []


def test_without_the_ai_the_editor_still_works(ctx, monkeypatch):
    model = _Model({"explanation": "x", "suggested_formula": None, "warnings": []})
    answer = _assist(ctx, monkeypatch, model, enabled=False)
    assert (answer.status, answer.suggested_formula) == ("disabled", None)
    assert model.calls == []


def test_a_request_to_the_ai_is_in_the_journal_without_the_formula(ctx, monkeypatch):
    model = _Model({"explanation": "Il manque la valeur par défaut.", "suggested_formula": None, "warnings": []})
    _assist(ctx, monkeypatch, model)
    [(action, _, author, metadata)] = _events(ctx)
    assert (action, author) == ("mapping_assistance", "u2")
    assert json.loads(metadata) == {
        "model": "gemini-3.0-flash",
        "source": "rule_editor",
        "dimension": "macro",
        "statuses": ["no_suggestion"],
    }


# --- over HTTP: paths, query parameters and bodies as the front sends them ---------------------------------------------


@pytest.fixture
def client(ctx):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import deps
    from app.core.scope import get_scope
    from app.services.auth.security import get_current_user

    app = FastAPI()
    app.include_router(controls.router)
    app.state.user = CONTROLLER
    app.dependency_overrides[get_current_user] = lambda: app.state.user
    app.dependency_overrides[get_scope] = lambda: EVERYTHING
    app.dependency_overrides[deps.context] = lambda: ctx
    return TestClient(app)


def test_the_editor_over_http(client):
    base = f"/api/controls/{CONTROL}/categorization-rules"
    columns = client.get(f"{base}/formula/columns")
    assert (columns.status_code, columns.json()["columns"][0]) == (200, "Entity")

    wrong = client.post(f"{base}/formula/check", json={"macro_formula": BROKEN, "lang": "fr"})
    assert (wrong.status_code, wrong.json()["valid"], wrong.json()["diagnostics"][0]["message"]) == (200, False, "« ) » attendu.")

    opened = client.get(f"{base}/9/formula", params={"lang": "en"})
    assert (opened.status_code, opened.json()["editable"]) == (200, True)
    assert opened.json()["description"].startswith('If PCI starts with "60"')

    saved = client.post(f"{base}/formula", json={"create": True, "macro_formula": VALUATION[0], "submacro_formula": None})
    assert (saved.status_code, saved.json()) == (
        201,
        {"control_id": CONTROL, "version": "v002", "is_champion": False, "rule_id": 10},
    )

    assert [rule["rule_id"] for rule in client.get(base).json()] == [2, 9]
    assert [rule["rule_id"] for rule in client.get(base, params={"version": "v002"}).json()] == [2, 9, 10]
    assert client.get(f"{base}/10/formula", params={"version": "v002"}).json()["macro_formula"] == (
        "if([Entity] = 'NX000', 'Valuation', [Macro_Category])"
    )

    denied = client.post(
        f"{base}/formula", json={"rule_id": 10, "macro_formula": FUNDING[0], "base_version": "v002", "make_champion": True}
    )
    assert denied.status_code == 403
    deleted = client.delete(f"{base}/9", params={"base_version": "v002"})
    assert (deleted.status_code, deleted.json()["version"]) == (201, "v003")
    assert [rule["rule_id"] for rule in client.get(base, params={"version": "v003"}).json()] == [2, 10]

    client.app.state.user = MANAGER
    promoted = client.put(f"/api/controls/{CONTROL}/champion", json={"version": "v003"})
    assert (promoted.status_code, promoted.json()["is_champion"]) == (200, True)
    assert [rule["rule_id"] for rule in client.get(base).json()] == [2, 10]


def test_an_unknown_field_or_language_is_a_422_over_http(client):
    base = f"/api/controls/{CONTROL}/categorization-rules"
    assert client.post(f"{base}/formula/check", json={"macro_formula": VALUATION[0], "lang": "de"}).status_code == 422
    assert client.post(f"{base}/formula/check", json={"formula": VALUATION[0]}).status_code == 422
    assert client.post(f"{base}/formula/assist", json={"dimension": "macro", "formula": ""}).status_code == 422
