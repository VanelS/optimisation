"""Who may make a version the champion is a setting of the administration console, one box per role.

Every role may by default, as the business saves and promotes its own rules. An administrator can reserve the
promotion to some roles: the rule then holds on every path that promotes (saving a version, the import of a mapping,
the versions tab, the rule routes), and a refused promotion writes nothing. Administrators always keep the right.
"""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import admin, controls
from app.api.schemas import (
    CategorizationRule,
    ControlVersionRequest,
    ResolveRequest,
    SetChampionRequest,
    ToggleCategorizationRulesRequest,
    ToggleRulesRequest,
    UpdateDescriptionRequest,
    UpsertCategorizationRuleRequest,
)
from app.core import admin_settings, control_store
from app.core.migrations.runner import run_migrations
from app.services import promotion_rights
from app.services.auth.security import CurrentUser, Role

CONTROL = "manual_entries_categorization"
CONTROLLER = CurrentUser(sub="u2", name="Controller", email="controller@hermes.local", role=Role.controller)
MANAGER = CurrentUser(sub="u3", name="Manager", email="manager@hermes.local", role=Role.manager)
ADMIN = CurrentUser(sub="u1", name="Admin", email="admin@hermes.local", role=Role.admin)

RULE = {
    "rule_id": 1,
    "macro_category": "Fees",
    "submacro_category": "Brokerage",
    "conditions": [{"column": "PCI", "op": "eq", "value": "601000"}],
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
    control_store.save_version(root, CONTROL, _definition([RULE]))
    run_migrations(tmp_path / "hermes.db")
    return SimpleNamespace(controls_root=root, db_path=tmp_path / "hermes.db", inputs_root=tmp_path / "inputs")


def _reserve(ctx, *roles: str) -> None:
    promotion_rights.set_roles(list(roles), ADMIN, ctx.controls_root.parent)


def _refused(call) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        call()
    return error.value


# ---- the setting ----


def test_every_role_may_promote_until_an_administrator_says_otherwise(tmp_path):
    assert promotion_rights.allowed_roles(tmp_path) == ["controller", "manager", "admin"]
    assert all(promotion_rights.can_promote(user, tmp_path) for user in (CONTROLLER, MANAGER, ADMIN))


def test_the_setting_reserves_the_promotion_to_the_checked_roles(tmp_path):
    promotion_rights.set_roles(["manager", "admin"], ADMIN, tmp_path)
    assert promotion_rights.allowed_roles(tmp_path) == ["manager", "admin"]
    assert not promotion_rights.can_promote(CONTROLLER, tmp_path)
    assert promotion_rights.can_promote(MANAGER, tmp_path)
    assert promotion_rights.can_promote({"role": "admin"}, tmp_path)
    # Someone whose role is unknown is not let through a reserved promotion.
    assert not promotion_rights.can_promote({"sub": "nobody"}, tmp_path)
    assert not promotion_rights.can_promote(None, tmp_path)


def test_the_setting_keeps_who_changed_it_and_when(tmp_path):
    promotion_rights.set_roles(["manager", "admin"], ADMIN, tmp_path)
    promotion_rights.set_roles(["controller", "manager", "admin"], ADMIN, tmp_path)
    changes = promotion_rights.state(tmp_path)["changes"]
    assert [change["roles"] for change in changes] == [["manager", "admin"], ["controller", "manager", "admin"]]
    assert {change["by"] for change in changes} == {"Admin"}
    assert all(change["at"] for change in changes)


def test_the_change_log_keeps_the_last_twenty_changes(tmp_path):
    for index in range(25):
        promotion_rights.set_roles(["manager", "admin"] if index % 2 else ["admin"], ADMIN, tmp_path)
    assert len(promotion_rights.state(tmp_path)["changes"]) == 20


@pytest.mark.parametrize("roles", [["controller", "manager"], [], ["admin", "auditor"], ["admin", "admin"]])
def test_administrators_always_keep_the_right_and_only_known_roles_are_accepted(tmp_path, roles):
    with pytest.raises(ValueError):
        promotion_rights.set_roles(roles, ADMIN, tmp_path)
    assert promotion_rights.allowed_roles(tmp_path) == ["controller", "manager", "admin"]


def test_the_other_settings_of_the_console_are_kept_when_the_roles_change(tmp_path):
    admin_settings.update(tmp_path, disabled_controls=["section_setting"])
    promotion_rights.set_roles(["admin"], ADMIN, tmp_path)
    admin_settings.update(tmp_path, default_model="gpt-5.6-sol")
    assert admin_settings.load(tmp_path)["disabled_controls"] == ["section_setting"]
    assert promotion_rights.allowed_roles(tmp_path) == ["admin"]


# ---- the console ----


def test_the_console_shows_and_changes_the_roles(ctx):
    data_dir = ctx.controls_root.parent
    assert admin._promotion(data_dir).roles == ["controller", "manager", "admin"]
    state = admin.set_promotion_roles(admin.PromotionRolesUpdate(roles=["manager", "admin"]), ctx, ADMIN)
    assert state.roles == ["manager", "admin"]
    assert state.changes[-1].by == "Admin"
    refused = _refused(lambda: admin.set_promotion_roles(admin.PromotionRolesUpdate(roles=["manager"]), ctx, ADMIN))
    assert refused.status_code == 422
    assert admin._promotion(data_dir).roles == ["manager", "admin"]


# ---- every path that promotes ----


def test_a_control_says_whether_the_reader_may_promote(ctx):
    assert controls.get_control(CONTROL, ctx, CONTROLLER).can_promote is True
    _reserve(ctx, "manager", "admin")
    assert controls.get_control(CONTROL, ctx, CONTROLLER).can_promote is False
    assert controls.get_control(CONTROL, ctx, MANAGER).can_promote is True


def _promotions(ctx, user):
    """One call per path that asks for a promotion."""
    champion = control_store.read_raw(ctx.controls_root, f"{CONTROL}@v001")
    rule = CategorizationRule(**{**RULE, "macro_category": "Other"})
    return {
        "versions": lambda: controls.create_version(CONTROL, ControlVersionRequest(definition=champion, make_champion=True), ctx, user),
        "description": lambda: controls.update_description(CONTROL, UpdateDescriptionRequest(description="Texte"), ctx, user),
        "judge_rules": lambda: controls.toggle_rules(CONTROL, "v001", ToggleRulesRequest(enabled_rules=[], make_champion=True), ctx, user),
        "toggle": lambda: controls.toggle_categorization_rules(
            CONTROL, ToggleCategorizationRulesRequest(enabled_rule_ids=[], make_champion=True), ctx, user
        ),
        "upsert": lambda: controls.upsert_categorization_rule(
            CONTROL, UpsertCategorizationRuleRequest(rule=rule, make_champion=True), ctx, user
        ),
        "delete": lambda: controls.delete_categorization_rule(CONTROL, 1, ctx, True, user),
    }


@pytest.mark.parametrize("path", ["versions", "description", "judge_rules", "toggle", "upsert", "delete"])
def test_a_role_without_the_right_promotes_by_no_path_and_nothing_is_written(ctx, path):
    _reserve(ctx, "manager", "admin")
    refused = _refused(_promotions(ctx, CONTROLLER)[path])
    assert refused.status_code == 403
    assert refused.detail == promotion_rights.FORBIDDEN
    assert control_store.list_versions(ctx.controls_root, CONTROL) == ["v001"]
    assert control_store.champion_version(ctx.controls_root, CONTROL) == "v001"


@pytest.mark.parametrize("path", ["versions", "description", "judge_rules", "toggle", "upsert", "delete"])
def test_a_role_with_the_right_promotes_by_every_path(ctx, path):
    _reserve(ctx, "manager", "admin")
    created = _promotions(ctx, MANAGER)[path]()
    assert (created.version, created.is_champion) == ("v002", True)


def test_the_versions_tab_refuses_a_role_without_the_right(ctx):
    control_store.save_version(ctx.controls_root, CONTROL, _definition([RULE]), make_champion=False)
    _reserve(ctx, "manager", "admin")
    refused = _refused(lambda: controls.set_champion(CONTROL, SetChampionRequest(version="v002"), ctx, CONTROLLER))
    assert refused.status_code == 403
    assert control_store.champion_version(ctx.controls_root, CONTROL) == "v001"
    assert controls.set_champion(CONTROL, SetChampionRequest(version="v002"), ctx, MANAGER).is_champion


def test_a_role_without_the_right_still_saves_a_version_that_waits(ctx):
    _reserve(ctx, "manager", "admin")
    rule = CategorizationRule(**{**RULE, "macro_category": "Other"})
    created = controls.upsert_categorization_rule(CONTROL, UpsertCategorizationRuleRequest(rule=rule), ctx, CONTROLLER)
    assert (created.version, created.is_champion) == ("v002", False)
    assert control_store.champion_version(ctx.controls_root, CONTROL) == "v001"


def test_by_default_a_controller_promotes_like_everyone(ctx):
    created = _promotions(ctx, CONTROLLER)["upsert"]()
    assert (created.version, created.is_champion) == ("v002", True)


# ---- the history says who created and who promoted ----


def _events(ctx) -> list[tuple]:
    with sqlite3.connect(ctx.db_path) as conn:
        return conn.execute(
            "SELECT action_type, control_version, author_label FROM history_events WHERE control_id = ? ORDER BY rowid", (CONTROL,)
        ).fetchall()


def test_the_rule_routes_write_who_saved_and_who_promoted(ctx):
    rule = CategorizationRule(**{**RULE, "macro_category": "Other"})
    controls.upsert_categorization_rule(CONTROL, UpsertCategorizationRuleRequest(rule=rule), ctx, CONTROLLER)
    controls.toggle_categorization_rules(CONTROL, ToggleCategorizationRulesRequest(enabled_rule_ids=[], make_champion=True), ctx, MANAGER)
    assert _events(ctx) == [
        ("categorization_rules_saved", "v002", "Controller"),
        ("categorization_rules_saved", "v003", "Manager"),
        ("champion_changed", "v003", "Manager"),
    ]


# ---- a route that promotes without being asked ----


def test_resolving_the_ranges_makes_a_champion_only_for_a_role_with_the_right(ctx, tmp_path, monkeypatch):
    # `POST /resolve` saves a version of the control (any version, re-read with the answer of the agent) and has always
    # made it the champion. Without the right, the version is saved and waits, like every other one.
    from app.main_pipeline_control.models.control_params import ResolutionParams
    from app.main_pipeline_control.step1_data_ingestion import resolution

    outcome = resolution.ResolutionOutcome(
        resolution=ResolutionParams(mode="each_run", rationale="header on the first row"),
        n_rows_read=3,
        cost_eur=0.0,
        cached=True,
        n_llm_calls=0,
    )
    monkeypatch.setattr(resolution, "resolve_source", lambda *args, **kwargs: outcome)
    ctx = SimpleNamespace(**vars(ctx), untracked_dir=tmp_path / "untracked")

    def champion() -> str | None:
        return control_store.champion_version(ctx.controls_root, CONTROL)

    body = ResolveRequest(sources={"synthese_od": "od.csv"})

    created = controls.resolve_ranges(CONTROL, body, ctx, CONTROLLER)
    assert (created.version, created.is_champion, champion()) == ("v002", True, "v002")

    _reserve(ctx, "manager", "admin")
    waiting = controls.resolve_ranges(CONTROL, body, ctx, CONTROLLER)
    assert (waiting.version, waiting.is_champion, champion()) == ("v003", False, "v002")
    # Naming a waiting version does not promote a copy of it either.
    copy = controls.resolve_ranges(CONTROL, ResolveRequest(sources={"synthese_od": "od.csv"}, version="v003"), ctx, CONTROLLER)
    assert (copy.version, copy.is_champion, champion()) == ("v004", False, "v002")
    promoted = controls.resolve_ranges(CONTROL, body, ctx, MANAGER)
    assert (promoted.version, promoted.is_champion, champion()) == ("v005", True, "v005")
