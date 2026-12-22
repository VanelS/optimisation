"""Which role a signed-in user gets, and what may never grant one outside development mode."""

import json

import pytest

from app.services.auth import security
from app.services.auth.security import Role, apply_admin_allowlist, resolve_role


@pytest.fixture
def mode(monkeypatch):
    def configure(*, dev_mode: bool, dev_role: str | None = None) -> None:
        monkeypatch.setattr(security.settings, "is_dev_mode", dev_mode)
        monkeypatch.setattr(security.settings, "hermes_dev_role", dev_role)

    return configure


def _groups(*names: str) -> dict:
    return {"groups": list(names)}


# --- HERMES_DEV_ROLE -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "manager", "controller"])
def test_the_development_role_applies_in_development_mode(mode, role):
    mode(dev_mode=True, dev_role=role)

    assert resolve_role(_groups()) is Role(role)


@pytest.mark.parametrize("forgotten", ["admin", "manager"])
def test_a_development_role_left_in_the_environment_grants_nothing_outside_development_mode(mode, forgotten):
    mode(dev_mode=False, dev_role=forgotten)

    assert resolve_role(_groups()) is Role.controller
    assert resolve_role(_groups(security.settings.role_user)) is Role.controller


def test_outside_development_mode_the_groups_decide_even_with_a_development_role(mode):
    mode(dev_mode=False, dev_role="controller")

    assert resolve_role(_groups(security.settings.role_admin)) is Role.admin


# --- group names ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("generic", ["admin", "Admin", "manager", "MANAGER"])
def test_a_group_merely_called_admin_or_manager_grants_no_role_outside_development_mode(mode, generic):
    mode(dev_mode=False)

    assert resolve_role(_groups(generic)) is Role.controller


@pytest.mark.parametrize(("generic", "role"), [("admin", Role.admin), ("manager", Role.manager), ("controller", Role.controller)])
def test_the_generic_names_keep_working_in_development_mode(mode, generic, role):
    mode(dev_mode=True)

    assert resolve_role(_groups(generic)) is role


@pytest.mark.parametrize("dev_mode", [True, False])
def test_the_configured_groups_grant_their_role_in_both_modes(mode, dev_mode):
    mode(dev_mode=dev_mode)
    configured = security.settings

    assert resolve_role(_groups(configured.role_admin)) is Role.admin
    assert resolve_role(_groups(configured.role_user_manager)) is Role.manager
    assert resolve_role(_groups(configured.role_user)) is Role.controller
    assert resolve_role(_groups("GRP_HERMES_ADMINS")) is Role.admin
    assert resolve_role(_groups("GRP_HERMES_MANAGERS", configured.role_user)) is Role.manager


def test_a_user_without_any_hermes_group_keeps_the_default_role(mode):
    """Unchanged on purpose (decision of 2026-12-22): the default role stays ``controller``."""
    mode(dev_mode=False)

    assert resolve_role(_groups("SOME_OTHER_APPLICATION")) is Role.controller


# --- the administrators' allow-list ------------------------------------------------------------------------------------


@pytest.fixture
def admins_file(tmp_path, monkeypatch):
    path = tmp_path / "admins.json"
    monkeypatch.setattr(security, "ADMINS_FILE", path)
    monkeypatch.setattr(security, "_admins_cache", None)
    return path


def test_without_the_file_the_role_of_the_sso_stands(admins_file):
    assert apply_admin_allowlist(Role.admin, "alice@example.com") is Role.admin
    assert apply_admin_allowlist(Role.controller, "bob@example.com") is Role.controller


def test_with_the_file_only_the_listed_addresses_are_administrators(admins_file):
    admins_file.write_text(json.dumps({"admins": ["Alice@Example.com"]}), encoding="utf-8")

    assert apply_admin_allowlist(Role.manager, "alice@example.com") is Role.admin
    assert apply_admin_allowlist(Role.admin, "bob@example.com") is Role.manager
    assert apply_admin_allowlist(Role.controller, "bob@example.com") is Role.controller


@pytest.mark.parametrize("content", ["{not json", '{"administrators": []}', '{"admins": 7}', ""])
def test_an_unreadable_file_makes_nobody_an_administrator(admins_file, content):
    admins_file.write_text(content, encoding="utf-8")

    assert apply_admin_allowlist(Role.admin, "alice@example.com") is Role.manager
    assert apply_admin_allowlist(Role.manager, "alice@example.com") is Role.manager
    assert apply_admin_allowlist(Role.controller, "alice@example.com") is Role.controller


def test_an_unreadable_file_still_closes_the_admin_only_routes(admins_file):
    from fastapi import HTTPException

    from app.api.user_profiles import require_admin
    from app.services.auth.security import CurrentUser

    admins_file.write_text("{not json", encoding="utf-8")

    with pytest.raises(HTTPException) as refused:
        require_admin(CurrentUser(sub="u-1", name="Alice", email="alice@example.com", role=Role.admin))

    assert refused.value.status_code == 403


def test_a_file_repaired_afterwards_is_read_again(admins_file):
    admins_file.write_text("{not json", encoding="utf-8")
    assert apply_admin_allowlist(Role.admin, "alice@example.com") is Role.manager

    admins_file.write_text(json.dumps({"admins": ["alice@example.com"]}), encoding="utf-8")

    assert apply_admin_allowlist(Role.admin, "alice@example.com") is Role.admin


def test_a_file_that_is_a_link_to_nothing_makes_nobody_an_administrator(admins_file, tmp_path):
    """The list is wanted (the link is there) and cannot be read: same as an unreadable file."""
    try:
        admins_file.symlink_to(tmp_path / "moved-away.json")
    except OSError:
        pytest.skip("this platform does not let the test create a symbolic link")

    assert apply_admin_allowlist(Role.admin, "alice@example.com") is Role.manager
    assert apply_admin_allowlist(Role.controller, "alice@example.com") is Role.controller
