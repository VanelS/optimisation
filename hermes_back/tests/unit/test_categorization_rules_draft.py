"""The rules page works on a draft: every change (add, edit, enable, disable, delete) is saved together as ONE version.

Rules the draft did not touch stay in the document exactly as they were stored, imported rules included. The save is
refused when the champion moved since the draft began, when nothing changed, or when a new rule could not be exported
back as a mapping. The history keeps what changed and who saved it.
"""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import controls
from app.api.schemas import SaveCategorizationRulesRequest
from app.core import control_store
from app.core.migrations.runner import run_migrations
from app.main_pipeline_control.step2_data_transformation.transform.categorization_mapping_compiler import _compile_rule
from app.services import categorization_rules_draft as draft
from app.services import categorization_rules_export as rules_export
from app.services import promotion_rights
from app.services.auth.security import CurrentUser, Role

CONTROL = "manual_entries_categorization"
CONTROLLER = CurrentUser(sub="u2", name="Controller", email="controller@hermes.local", role=Role.controller)
ADMIN = CurrentUser(sub="u1", name="Admin", email="admin@hermes.local", role=Role.admin)


def _rule(rule_id: int, macro: str = "Fees", **extra) -> dict:
    return {
        "rule_id": rule_id,
        "macro_category": macro,
        "submacro_category": "Brokerage",
        "conditions": [{"column": "PCI", "op": "eq", "value": f"60{rule_id:04d}"}],
        **extra,
    }


#: A rule as the import stores it: the trees of its two formulas come with it.
IMPORTED = {
    **_compile_rule(
        (
            "if([Entity]='NX000' or contains([Label],'swap'),'Funding',[Macro_Category])",
            "if([Entity]='NX000' or contains([Label],'swap'),'Swaps',[Submacro_Category])",
        ),
        7,
    ),
    "enabled": True,
}


def _definition(rules: list[dict]) -> dict:
    return {
        "control_id": CONTROL,
        "label": "Manual Entries Categorization",
        "data_ingestion": {"sources": {"synthese_od": {"mode": "csv", "separator": ";"}}},
        "data_transformation": {
            "engine": "python",
            "transform_ref": "manual_entries_categorization.apply_rules",
            "params": {"rules_source": "inline", "categorization_rules": rules},
        },
        "process_control": {},
    }


@pytest.fixture
def ctx(tmp_path: Path):
    root = tmp_path / "controls"
    control_store.save_version(root, CONTROL, _definition([_rule(1), _rule(2), IMPORTED]))
    run_migrations(tmp_path / "hermes.db")
    return SimpleNamespace(controls_root=root, db_path=tmp_path / "hermes.db", inputs_root=tmp_path / "inputs")


def _stored(ctx, version: str) -> list[dict]:
    return control_store.read_raw(ctx.controls_root, f"{CONTROL}@{version}")["data_transformation"]["params"]["categorization_rules"]


def _body(rules: list[dict], **extra) -> SaveCategorizationRulesRequest:
    # The page sends back what it read: through JSON, like the browser does.
    return SaveCategorizationRulesRequest(rules=json.loads(json.dumps(rules)), **extra)


def _refused(call) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        call()
    return error.value


# ---- what changed ----


def test_the_plan_tells_added_changed_removed_enabled_and_disabled_rules():
    current = [_rule(1), _rule(2), _rule(3, enabled=False), _rule(4)]
    proposed = [_rule(1), _rule(2, macro="Other"), _rule(3, enabled=True), {**_rule(4), "enabled": False}, _rule(9)]
    plan = draft.plan_save(current, proposed)
    assert plan["summary"] == {"added": [9], "changed": [2], "removed": [], "enabled": [3], "disabled": [4]}
    plan = draft.plan_save(current, [_rule(1)])
    assert plan["summary"] == {"added": [], "changed": [], "removed": [2, 3, 4], "enabled": [], "disabled": []}


def test_a_rule_that_did_not_change_is_kept_as_it_was_stored():
    # The schema would drop nothing here, but the page may send defaults back: the stored rule wins when the content is the same.
    proposed = [{**_rule(1), "enabled": True}, json.loads(json.dumps(IMPORTED))]
    plan = draft.plan_save([_rule(1), IMPORTED], proposed)
    assert plan["rules"] == [_rule(1), IMPORTED]
    assert "enabled" not in plan["rules"][0]
    assert draft.changed_count(plan["summary"]) == 0


def test_a_status_change_keeps_the_stored_content_of_the_rule():
    plan = draft.plan_save([IMPORTED], [{**json.loads(json.dumps(IMPORTED)), "enabled": False}])
    assert plan["rules"] == [{**IMPORTED, "enabled": False}]
    assert plan["summary"]["disabled"] == [7] and plan["summary"]["changed"] == []


# ---- the route ----


def test_thirty_changes_are_one_version(ctx):
    rules = [_rule(1, enabled=False), _rule(2, macro="Other"), *[_rule(number) for number in range(10, 38)]]
    created = controls.save_categorization_rules(CONTROL, _body(rules, base_version="v001", make_champion=True), ctx, CONTROLLER)
    assert (created.version, created.is_champion) == ("v002", True)
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001", "v002"]
    saved = _stored(ctx, "v002")
    assert [rule["rule_id"] for rule in saved] == [1, 2, *range(10, 38)]
    assert saved[0]["enabled"] is False and saved[1]["macro_category"] == "Other"


def test_an_imported_rule_left_alone_comes_out_of_the_save_unchanged(ctx):
    rules = [*_stored(ctx, "v001"), _rule(8)]
    controls.save_categorization_rules(CONTROL, _body(rules, base_version="v001"), ctx, CONTROLLER)
    saved = _stored(ctx, "v002")
    assert saved[2] == IMPORTED
    assert rules_export.rule_formulas(saved[2]) == rules_export.rule_formulas(IMPORTED)


def test_the_history_keeps_what_changed_who_saved_and_who_promoted(ctx):
    rules = [_rule(1, macro="Other"), {**IMPORTED, "enabled": False}, _rule(9)]
    controls.save_categorization_rules(CONTROL, _body(rules, base_version="v001", make_champion=True), ctx, CONTROLLER)
    with sqlite3.connect(ctx.db_path) as conn:
        events = conn.execute(
            "SELECT action_type, control_version, author_label, metadata_json FROM history_events WHERE control_id = ? ORDER BY rowid",
            (CONTROL,),
        ).fetchall()
    assert [event[:3] for event in events] == [
        ("categorization_rules_saved", "v002", "Controller"),
        ("champion_changed", "v002", "Controller"),
    ]
    metadata = json.loads(events[0][3])
    assert {name: metadata[name] for name in ("added", "changed", "removed", "enabled", "disabled")} == {
        "added": 1,
        "changed": 1,
        "removed": 1,
        "enabled": 0,
        "disabled": 1,
    }
    assert metadata["previous_champion"] == "v001" and metadata["rule_count"] == 3


def test_a_draft_begun_on_another_champion_is_refused_and_nothing_is_written(ctx):
    control_store.save_version(ctx.controls_root, CONTROL, _definition([_rule(1)]), make_champion=True)
    refused = _refused(
        lambda: controls.save_categorization_rules(CONTROL, _body([_rule(1), _rule(5)], base_version="v001"), ctx, CONTROLLER)
    )
    assert refused.status_code == 409
    assert refused.detail["champion"] == "v002"
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001", "v002"]
    # Saved anyway, knowingly: the draft then applies to the champion of the moment.
    created = controls.save_categorization_rules(CONTROL, _body([_rule(1), _rule(5)]), ctx, CONTROLLER)
    assert created.version == "v003"


def test_a_draft_that_changes_nothing_is_refused(ctx):
    refused = _refused(
        lambda: controls.save_categorization_rules(CONTROL, _body(_stored(ctx, "v001"), base_version="v001"), ctx, CONTROLLER)
    )
    assert refused.status_code == 422
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_two_rules_with_the_same_number_are_refused():
    with pytest.raises(ValueError):
        SaveCategorizationRulesRequest(rules=[_rule(1), _rule(1, macro="Other")])


def test_a_rule_that_could_not_be_exported_back_is_refused_with_its_number(ctx):
    broken = {**_rule(5), "conditions": [{"column": "PCI", "op": "between", "value": "1"}]}
    refused = _refused(lambda: controls.save_categorization_rules(CONTROL, _body([*_stored(ctx, "v001"), broken]), ctx, CONTROLLER))
    assert refused.status_code == 422
    assert "5" in str(refused.detail)
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]


def test_a_rule_of_the_second_pass_gives_a_macro_and_no_sub_macro(ctx):
    second_pass = {**_rule(6, macro="Valuation"), "submacro_category": "Missing", "macro_only": True}
    controls.save_categorization_rules(CONTROL, _body([*_stored(ctx, "v001"), second_pass]), ctx, CONTROLLER)
    saved = _stored(ctx, "v002")[-1]
    assert saved["macro_only"] is True
    macro, submacro = rules_export.rule_formulas(saved)
    assert "Valuation" in macro and submacro is None


def test_a_rule_edited_in_the_builder_no_longer_carries_the_trees_of_its_formulas(ctx):
    """Else the engine would go on evaluating the old formulas and ignore the new conditions."""
    edited = {
        "rule_id": 7,
        "enabled": True,
        "macro_category": "Funding",
        "submacro_category": "Swaps",
        "conditions": [{"column": "Entity", "op": "eq", "value": "NX001"}],
    }
    controls.save_categorization_rules(CONTROL, _body([_rule(1), _rule(2), edited]), ctx, CONTROLLER)
    saved = _stored(ctx, "v002")[2]
    assert "macro_assignment_expression" not in saved and "assignment_expression_version" not in saved
    assert "NX001" in rules_export.rule_formulas(saved)[0]


def test_saving_and_promoting_follows_the_roles_of_the_administration_console(ctx):
    promotion_rights.set_roles(["manager", "admin"], ADMIN, ctx.controls_root.parent)
    rules = [*_stored(ctx, "v001"), _rule(8)]
    refused = _refused(lambda: controls.save_categorization_rules(CONTROL, _body(rules, make_champion=True), ctx, CONTROLLER))
    assert refused.status_code == 403
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    waiting = controls.save_categorization_rules(CONTROL, _body(rules), ctx, CONTROLLER)
    assert (waiting.version, waiting.is_champion) == ("v002", False)


def test_the_route_is_mounted_with_the_other_rule_routes():
    routes = {(route.path, tuple(sorted(route.methods))) for route in controls.router.routes}
    assert ("/api/controls/{control_id}/categorization-rules/save", ("POST",)) in routes
