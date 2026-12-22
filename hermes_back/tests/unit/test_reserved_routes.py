"""What the front reserves to administrators, the back end refuses to the other roles.

The data-loading screens (workbooks, SQLite databases, dataset descriptors), the control-creation wizard and its SQL
generation are admin-only in the front (``mlAdminGuard``). Before this guard, the matching routes only asked for a
session. A controller also reaches only the occurrences he owns, as in the occurrence list.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai_sql, controls, databases, datasets, deps, occurrences, workbooks
from app.core import database
from app.core.database import get_db
from app.core.migrations.runner import run_migrations
from app.services.auth.security import CurrentUser, Role, get_current_user

RESERVED_PREFIXES = ("/api/workbooks", "/api/databases", "/api/datasets", "/api/ai/sql-gen")
CONTROL_CREATION = ("POST", "/api/controls")


def _user(role: Role, sub: str = "u-1", name: str = "Alice Martin") -> CurrentUser:
    return CurrentUser(sub=sub, name=name, email=f"{sub}@example.com", role=role)


@pytest.fixture
def ctx(tmp_path):
    run_migrations(tmp_path / "hermes.db")
    for folder in ("controls", "inputs", "untracked"):
        (tmp_path / folder).mkdir()
    return SimpleNamespace(
        controls_root=tmp_path / "controls",
        db_path=tmp_path / "hermes.db",
        inputs_root=tmp_path / "inputs",
        untracked_dir=tmp_path / "untracked",
    )


@pytest.fixture
def app(ctx):
    app = FastAPI()
    for router in (workbooks.router, databases.router, datasets.router, ai_sql.router):
        app.include_router(router, prefix="/api")
    app.include_router(controls.router)
    app.include_router(occurrences.router)
    app.state.user = _user(Role.controller)
    app.dependency_overrides[get_current_user] = lambda: app.state.user
    app.dependency_overrides[deps.context] = lambda: ctx
    app.dependency_overrides[get_db] = lambda: None
    return app


@pytest.fixture
def client(app):
    return TestClient(app, raise_server_exceptions=False)


def _reserved(app) -> list[tuple[str, str]]:
    """Read from the OpenAPI description, which lists the routes of the included routers whatever FastAPI's internals."""
    found = []
    for path, operations in app.openapi()["paths"].items():
        for method in sorted(operation.upper() for operation in operations):
            if path.startswith(RESERVED_PREFIXES) or (method, path) == CONTROL_CREATION:
                found.append((method, path))
    return found


def _url(path: str) -> str:
    return path.replace("{workbook_id}", "1").replace("{database_id}", "1").replace("{descriptor_id}", "1").replace("{record_id}", "1")


def test_the_reserved_routes_are_the_ones_the_admin_screens_call(app):
    reserved = _reserved(app)

    assert CONTROL_CREATION in reserved
    assert ("POST", "/api/workbooks/batch") in reserved
    assert ("POST", "/api/databases/{database_id}/query") in reserved
    assert ("DELETE", "/api/datasets/{descriptor_id}") in reserved
    assert ("POST", "/api/ai/sql-gen") in reserved
    assert ("DELETE", "/api/ai/sql-gen/{record_id}") in reserved
    assert len(reserved) >= 20


@pytest.mark.parametrize("role", [Role.controller, Role.manager])
def test_every_reserved_route_refuses_a_user_who_is_not_an_administrator(app, client, role):
    app.state.user = _user(role)

    answers = {(method, path): client.request(method, _url(path)) for method, path in _reserved(app)}

    refused = {route: answer.status_code for route, answer in answers.items()}
    assert set(refused.values()) == {403}, {route: code for route, code in refused.items() if code != 403}
    assert all(answer.json()["detail"] == {"code": "ADMIN_REQUIRED"} for answer in answers.values())


def test_an_administrator_gets_through_to_the_routes(app, client):
    app.state.user = _user(Role.admin)

    codes = {(method, path): client.request(method, _url(path)).status_code for method, path in _reserved(app)}

    assert 403 not in codes.values(), {route: code for route, code in codes.items() if code == 403}


def test_the_other_control_and_chat_routes_stay_open_to_a_controller(app, client):
    """The guard is on the reserved routes only: the catalogue and the chat models are not admin screens."""
    assert client.get("/api/controls").status_code == 200
    assert client.get("/api/ai/chat/models").status_code == 200


# --- occurrences -------------------------------------------------------------------------------------------------------


def _occurrence(ctx, *, owner_sub: str | None, owner_name: str | None = None, step_owner: str | None = None) -> int:
    with database.transaction(ctx.db_path) as conn:
        period = conn.execute("SELECT count(*) FROM control_occurrences").fetchone()[0] + 1
        cursor = conn.execute(
            """
            INSERT INTO control_occurrences (control_id, period_key, period_start, period_end, due_at, owner_sub, owner_name, created_at)
            VALUES ('ctrl', ?, '2026-11-01', '2026-11-30', '2026-12-05', ?, ?, '2026-11-01T08:00:00')
            """,
            (f"2026-{period:02d}", owner_sub, owner_name),
        )
        occurrence_id = int(cursor.lastrowid)
        if step_owner:
            conn.execute(
                "INSERT INTO occurrence_steps (occurrence_id, name, owner_sub, sort_order) VALUES (?, 'Revue', ?, 1)",
                (occurrence_id, step_owner),
            )
    return occurrence_id


def _status(ctx, occurrence_id: int) -> str:
    return database.fetch_one(ctx.db_path, "SELECT status FROM control_occurrences WHERE id = ?", (occurrence_id,))["status"]


@pytest.fixture(autouse=True)
def _silent_journal(monkeypatch):
    from app.services import occurrence_service

    monkeypatch.setattr(occurrence_service.log_service, "add_log", lambda **_fields: None)


def test_a_controller_reads_and_closes_the_occurrence_he_owns(app, client, ctx):
    app.state.user = _user(Role.controller, sub="U-1")
    mine = _occurrence(ctx, owner_sub="u-1")

    assert client.get(f"/api/occurrences/{mine}").status_code == 200
    assert client.post(f"/api/occurrences/{mine}/close").json()["status"] == "done"


def test_a_controller_reads_and_closes_an_occurrence_owned_under_his_name_or_through_a_step(app, client, ctx):
    app.state.user = _user(Role.controller, sub="u-1", name="Alice Martin")
    by_name = _occurrence(ctx, owner_sub=None, owner_name="alice martin")
    by_step = _occurrence(ctx, owner_sub="someone-else", step_owner="U-1")

    assert client.get(f"/api/occurrences/{by_name}").status_code == 200
    assert client.post(f"/api/occurrences/{by_step}/close").status_code == 200


def test_a_controller_neither_reads_nor_closes_the_occurrence_of_someone_else(app, client, ctx):
    app.state.user = _user(Role.controller, sub="u-1")
    theirs = _occurrence(ctx, owner_sub="u-2", owner_name="Bob Durand")

    read = client.get(f"/api/occurrences/{theirs}")
    closed = client.post(f"/api/occurrences/{theirs}/close")

    assert (read.status_code, closed.status_code) == (404, 404)
    assert read.json()["detail"] == "Occurrence introuvable"
    assert _status(ctx, theirs) == "planned"


def test_an_occurrence_without_owner_stays_out_of_reach_of_a_controller(app, client, ctx):
    app.state.user = _user(Role.controller, sub="u-1")
    orphan = _occurrence(ctx, owner_sub=None)

    assert client.get(f"/api/occurrences/{orphan}").status_code == 404
    assert client.post(f"/api/occurrences/{orphan}/close").status_code == 404


def test_an_empty_name_or_identifier_never_matches_an_occurrence_without_owner(app, client, ctx):
    """A session without name, an occurrence without owner name: two empty texts are not the same person."""
    app.state.user = _user(Role.controller, sub="u-1", name="")
    unnamed = _occurrence(ctx, owner_sub="u-2", owner_name="")
    app.state.user = _user(Role.controller, sub="", name="")
    orphan = _occurrence(ctx, owner_sub="", owner_name="", step_owner="")

    assert client.get(f"/api/occurrences/{orphan}").status_code == 404
    app.state.user = _user(Role.controller, sub="u-1", name="")
    assert client.get(f"/api/occurrences/{unnamed}").status_code == 404
    assert client.post(f"/api/occurrences/{unnamed}/close").status_code == 404


@pytest.mark.parametrize("role", [Role.manager, Role.admin])
def test_a_manager_or_an_administrator_reaches_every_occurrence(app, client, ctx, role):
    app.state.user = _user(role, sub="boss")
    theirs = _occurrence(ctx, owner_sub="u-2")

    assert client.get(f"/api/occurrences/{theirs}").status_code == 200
    assert client.post(f"/api/occurrences/{theirs}/close").json()["status"] == "done"


def test_an_unknown_occurrence_is_still_not_found(app, client):
    app.state.user = _user(Role.admin)

    assert client.get("/api/occurrences/999").status_code == 404
    assert client.post("/api/occurrences/999/close").status_code == 404


# --- a control cannot be created through the route of its versions ----------------------------------------------------


def _valid_definition() -> dict:
    from tests.unit.test_categorization_rules_import import _definition

    return _definition([])


@pytest.mark.parametrize("role", [Role.controller, Role.manager])
def test_the_first_version_of_an_unknown_control_is_a_creation_and_is_refused_to_a_non_administrator(app, client, ctx, role):
    from app.core import control_store

    app.state.user = _user(role)

    answer = client.post("/api/controls/brand_new_control/versions", json={"definition": _valid_definition(), "make_champion": True})

    assert answer.status_code == 403
    assert answer.json()["detail"] == {"code": "ADMIN_REQUIRED"}
    assert control_store.list_versions(ctx.controls_root, "brand_new_control") == []


def test_an_administrator_may_still_create_a_control_through_its_first_version(app, client, ctx):
    from app.core import control_store

    app.state.user = _user(Role.admin)

    answer = client.post("/api/controls/brand_new_control/versions", json={"definition": _valid_definition(), "make_champion": True})

    assert answer.status_code == 201
    assert control_store.list_versions(ctx.controls_root, "brand_new_control") == ["v001"]


def test_a_controller_still_adds_a_version_to_an_existing_control(app, client, ctx):
    from app.core import control_store

    control_store.save_version(ctx.controls_root, "existing_control", _valid_definition())
    app.state.user = _user(Role.controller)

    answer = client.post("/api/controls/existing_control/versions", json={"definition": _valid_definition(), "make_champion": False})

    assert answer.status_code == 201
    assert control_store.list_versions(ctx.controls_root, "existing_control") == ["v001", "v002"]


@pytest.mark.parametrize("role", [Role.controller, Role.manager, Role.admin])
def test_an_invalid_control_identifier_is_a_client_error_not_a_crash(app, client, role):
    app.state.user = _user(role)

    answer = client.post("/api/controls/NOT_A_VALID_ID/versions", json={"definition": _valid_definition(), "make_champion": True})

    assert answer.status_code == 422


# --- enabling or disabling rules is not a way round the promotion right ---------------------------------------------------
#
# Who may make a version the champion is set by role in the administration console (every role by default).


@pytest.fixture
def other_rules_in_v002(ctx):
    """A control whose champion is v001, and a v002, not promoted, with other categorization rules."""
    from app.core import control_store
    from tests.unit.test_categorization_rules_import import _definition

    def rule(macro: str) -> dict:
        return {
            "rule_id": 1,
            "macro_category": macro,
            "submacro_category": "Any",
            "conditions": [{"column": "PCI", "op": "eq", "value": "601000"}],
        }

    control = "manual_entries_categorization"
    control_store.save_version(ctx.controls_root, control, _definition([rule("Fees")]), make_champion=True)
    control_store.save_version(ctx.controls_root, control, _definition([rule("Funding")]), make_champion=False)
    assert control_store.champion_version(ctx.controls_root, control) == "v001"
    return control


def _reserve_promotion(ctx, *roles: str) -> None:
    from app.services import promotion_rights

    promotion_rights.set_roles(list(roles), _user(Role.admin), ctx.controls_root.parent)


def _toggle(client, control: str, version: str, *, make_champion: bool):
    return client.post(
        f"/api/controls/{control}/versions/{version}/toggle-rules", json={"enabled_rules": [], "make_champion": make_champion}
    )


def test_a_role_without_the_promotion_right_cannot_promote_by_toggling_rules(app, client, ctx, other_rules_in_v002):
    from app.core import control_store

    _reserve_promotion(ctx, "manager", "admin")
    app.state.user = _user(Role.controller)

    answer = _toggle(client, other_rules_in_v002, "v002", make_champion=True)

    assert answer.status_code == 403
    assert control_store.champion_version(ctx.controls_root, other_rules_in_v002) == "v001"
    assert control_store.list_versions(ctx.controls_root, other_rules_in_v002) == ["v001", "v002"]


def test_without_the_promotion_right_rules_are_still_toggled_into_a_version_that_waits(app, client, ctx, other_rules_in_v002):
    from app.core import control_store

    _reserve_promotion(ctx, "manager", "admin")
    app.state.user = _user(Role.controller)

    kept_aside = _toggle(client, other_rules_in_v002, "v002", make_champion=False)

    assert (kept_aside.status_code, kept_aside.json()["is_champion"]) == (201, False)
    assert control_store.champion_version(ctx.controls_root, other_rules_in_v002) == "v001"


@pytest.mark.parametrize("role", [Role.manager, Role.admin])
def test_a_role_with_the_promotion_right_promotes_by_toggling_rules(app, client, ctx, other_rules_in_v002, role):
    from app.core import control_store

    _reserve_promotion(ctx, "manager", "admin")
    app.state.user = _user(role)

    answer = _toggle(client, other_rules_in_v002, "v002", make_champion=True)

    assert (answer.status_code, answer.json()["is_champion"]) == (201, True)
    assert control_store.champion_version(ctx.controls_root, other_rules_in_v002) == "v003"


def test_by_default_a_controller_promotes_by_toggling_rules(app, client, ctx, other_rules_in_v002):
    from app.core import control_store

    app.state.user = _user(Role.controller)

    answer = _toggle(client, other_rules_in_v002, "v002", make_champion=True)

    assert (answer.status_code, answer.json()["is_champion"]) == (201, True)
    assert control_store.champion_version(ctx.controls_root, other_rules_in_v002) == "v003"


# --- resolving ranges saves a version from any version: it is the champion only for a role that may promote ------------


@pytest.fixture
def resolution(ctx, monkeypatch):
    """The paid, model-driven resolution replaced by a recorder that answers at once: the route around it is the real one."""
    from app.main_pipeline_control.models.control_params import ResolutionParams
    from app.main_pipeline_control.step1_data_ingestion import resolution as module

    calls: list[str] = []

    def resolve_source(_path, name, *_args, **_options):
        calls.append(name)
        return module.ResolutionOutcome(
            resolution=ResolutionParams(mode="each_run", rationale="answered by the test"),
            n_rows_read=1,
            cost_eur=0.0,
            cached=True,
            n_llm_calls=0,
        )

    monkeypatch.setattr(module, "resolve_source", resolve_source)
    (ctx.inputs_root / "synthese.csv").write_text("a;b\n1;2\n", encoding="utf-8")
    return calls


def _resolve(client, control: str, version: str):
    return client.post(f"/api/controls/{control}/resolve", json={"sources": {"synthese_od": "synthese.csv"}, "version": version})


def test_a_role_without_the_promotion_right_does_not_promote_by_resolving_ranges(app, client, ctx, other_rules_in_v002, resolution):
    from app.core import control_store

    _reserve_promotion(ctx, "manager", "admin")
    app.state.user = _user(Role.controller)

    answer = _resolve(client, other_rules_in_v002, "v002")

    # The version is saved and waits: the other rules of v002 did not become the champion's.
    assert (answer.status_code, answer.json()["version"], answer.json()["is_champion"]) == (200, "v003", False)
    assert resolution == ["synthese_od"]
    assert control_store.champion_version(ctx.controls_root, other_rules_in_v002) == "v001"


@pytest.mark.parametrize(("role", "reserved"), [(Role.controller, False), (Role.manager, True), (Role.admin, True)])
def test_resolving_ranges_promotes_for_a_role_that_may(app, client, ctx, other_rules_in_v002, resolution, role, reserved):
    from app.core import control_store

    if reserved:
        _reserve_promotion(ctx, "manager", "admin")
    app.state.user = _user(role)

    answer = _resolve(client, other_rules_in_v002, "v002")

    assert (answer.status_code, answer.json()["is_champion"]) == (200, True)
    assert control_store.champion_version(ctx.controls_root, other_rules_in_v002) == "v003"
