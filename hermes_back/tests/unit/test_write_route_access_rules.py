"""Every route that writes says who may call it.

The table below files each ``POST``, ``PUT``, ``PATCH`` and ``DELETE`` route of the application under the access rule
its code enforces today. The routes are read from the application as it is mounted, so a new write route fails here
until it is filed under a rule: the choice is made on purpose, and it is read in one place.

The table describes the code, it does not decide for it: the last rule keeps the routes that only ask for a session
and whose business rule is still to be confirmed.

Making a version the champion is not tied to a role in the code: it follows the roles an administrator sets in the
administration console, every role by default. The probe checks both states, through the route that sets them.

``app.api.app`` configures logging and builds the application when it is imported: as in
``test_app_security_wiring.py``, the factory is run in a child process, outside development mode.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
FRONT = "https://hermes-front.mycaas.intraMyCompany.fr"
API = "https://hermes-back.mycaas.intraMyCompany.fr"
KEY = "probe-key"

ADMIN = "admin"
MANAGER = "manager ou admin"
SCOPE = "périmètre ou propriétaire"
API_KEY = "clé d'API"
PUBLIC = "publique par nature"
PARTLY_RESERVED = "tout utilisateur connecté ; création et paramétrage réservés, passage en champion selon le réglage par rôle"
ANY_USER = "tout utilisateur connecté — règle métier à confirmer"

BY_RULE: dict[str, tuple[str, ...]] = {
    # The role is asked by a dependency of the route or of its router, or by the first lines of the handler.
    ADMIN: (
        "POST /api/admin/categorization-ml/comparisons",
        "POST /api/admin/categorization-ml/datasets/campaigns",
        "POST /api/admin/categorization-ml/datasets/import",
        "POST /api/admin/categorization-ml/datasets/labels",
        "POST /api/admin/categorization-ml/datasets/preview",
        "POST /api/admin/categorization-ml/deployment/{action}",
        "POST /api/admin/categorization-ml/jobs",
        "POST /api/admin/categorization-ml/observations",
        "PUT /api/admin/controls/{control_id}",
        "POST /api/admin/models",
        "PUT /api/admin/models",
        "DELETE /api/admin/models/{key}",
        "PUT /api/admin/promotion-roles",
        "PUT /api/admin/user-profiles",
        "DELETE /api/admin/user-profiles/{profile_id}",
        "POST /api/ai/sql-gen",
        "DELETE /api/ai/sql-gen/{record_id}",
        "POST /api/controls",
        "POST /api/controls/{control_id}/reference-tables",
        "POST /api/databases",
        "DELETE /api/databases/{database_id}",
        "POST /api/databases/{database_id}/query",
        "POST /api/datasets",
        "PATCH /api/datasets/{descriptor_id}",
        "DELETE /api/datasets/{descriptor_id}",
        "POST /api/datasets/{descriptor_id}/apply",
        "POST /api/datasets/{descriptor_id}/apply-all",
        "PUT /api/schedules/{control_id}",
        "POST /api/workbooks",
        "POST /api/workbooks/batch",
        "DELETE /api/workbooks/{workbook_id}",
    ),
    MANAGER: (
        "PUT /api/closing/milestones/{milestone_id}",
        "POST /api/occurrences/{occurrence_id}/validate",
        "POST /api/occurrences/{occurrence_id}/waive",
    ),
    # Any signed-in user, on what his perimeter covers or on what is his own: his runs, his conversations, his session.
    SCOPE: (
        "POST /api/ai/assistant/conversations",
        "DELETE /api/ai/assistant/conversations",
        "DELETE /api/ai/assistant/conversations/{conversation_id}",
        "POST /api/ai/assistant/conversations/{conversation_id}/acknowledgement",
        "POST /api/ai/assistant/conversations/{conversation_id}/messages",
        "POST /api/ai/assistant/operations",
        "POST /api/ai/assistant/operations/{operation_id}/confirm",
        "POST /api/ai/assistant/operations/{operation_id}/prepare",
        "PUT /api/ai/assistant/operations/{operation_id}/sources",
        "DELETE /api/ai/chat/conversations",
        "DELETE /api/ai/chat/conversations/{conversation_id}",
        "POST /api/ai/chat/v2",
        "POST /api/controls/{control_id}/categorization-rules/activity",
        "POST /api/controls/{control_id}/mapping-assistance",
        "POST /api/controls/{control_id}/mapping-corrections",
        "POST /api/controls/{control_id}/mapping-diagnostics",
        "DELETE /api/dispositions/{disposition_id}",
        "DELETE /api/executions/{run_id}",
        "POST /api/executions/{run_id}/categorization-evaluations/bulk",
        "POST /api/executions/{run_id}/categorization-evaluations/bulk-by-filter",
        "POST /api/executions/{run_id}/categorization-evaluations/close",
        "POST /api/executions/{run_id}/categorization-evaluations/decisions/bulk",
        "POST /api/executions/{run_id}/categorization-evaluations/decisions/bulk-by-filter",
        "POST /api/executions/{run_id}/categorization-evaluations/full-export",
        "POST /api/executions/{run_id}/categorization-evaluations/import/preview",
        "POST /api/executions/{run_id}/categorization-evaluations/import/{preview_id}/commit",
        "POST /api/executions/{run_id}/categorization-evaluations/reopen",
        "PATCH /api/executions/{run_id}/categorization-evaluations/{row_uid}",
        "POST /api/executions/{run_id}/categorization-evaluations/{row_uid}/decision",
        "POST /api/executions/{run_id}/continue",
        "POST /api/executions/{run_id}/perimeters",
        "POST /api/executions/{run_id}/rerun",
        "POST /api/executions/{run_id}/rows-explorer/judge",
        "POST /api/executions/{run_id}/rows/{identity_key}/disposition",
        "POST /api/occurrences/{occurrence_id}/close",
        "DELETE /api/session/drafts/by-type/{draft_type}",
        "POST /api/session/drafts/decrypt",
        "POST /api/session/drafts/encrypt",
        "DELETE /api/session/drafts/{draft_id}",
        "POST /api/session/refresh",
    ),
    # No session: the caller is a machine that holds the key of the journal.
    API_KEY: (
        "DELETE /api/logs",
        "DELETE /api/logs/purge",
    ),
    # No session asked: they end one.
    PUBLIC: (
        "POST /api/logout",
        "POST /api/session/lock",
    ),
    # Any signed-in user saves a version; RESERVED says which part of a route asks for a role, PROMOTES which routes
    # can make a version the champion.
    PARTLY_RESERVED: (
        "DELETE /api/controls/{control_id}/categorization-rules/{rule_id}",
        "POST /api/controls/{control_id}/categorization-rules/import",
        "POST /api/controls/{control_id}/categorization-rules/save",
        "PUT /api/controls/{control_id}/champion",
        "PUT /api/controls/{control_id}/description",
        "PUT /api/controls/{control_id}/planning",
        "POST /api/controls/{control_id}/resolve",
        "POST /api/controls/{control_id}/toggle-categorization-rules",
        "POST /api/controls/{control_id}/upsert-categorization-rule",
        "POST /api/controls/{control_id}/versions",
        "POST /api/controls/{control_id}/versions/{version}/toggle-rules",
    ),
    # A session is all the code asks for. Whether a role or a perimeter should be asked as well is a business decision.
    ANY_USER: (
        "POST /api/ai/chat",
        "POST /api/ai/chat/conversations",
        "POST /api/controls/{control_id}/categorization-rules/export",
        "POST /api/controls/{control_id}/categorization-rules/import/preview",
        "POST /api/controls/{control_id}/dry-run",
        "POST /api/controls/{control_id}/evidence",
        "DELETE /api/controls/{control_id}/evidence/{filename}",
        "POST /api/controls/{control_id}/executions",
        "POST /api/controls/{control_id}/preview-source",
        "POST /api/controls/{control_id}/reference-tables/preview",
        "POST /api/controls/{control_id}/suggest-rules",
        "POST /api/controls/{control_id}/validate-categorization-rules",
        "POST /api/controls/{control_id}/validate-source",
        "DELETE /api/controls/{control_id}/versions/{version}",
        "POST /api/inputs",
        "POST /api/inputs/upload/init",
        "POST /api/inputs/upload/{upload_id}/chunk",
        "POST /api/inputs/upload/{upload_id}/complete",
        "POST /api/sql/execute",
        "POST /api/templates",
    ),
}
RULES = {route: rule for rule, routes in BY_RULE.items() for route in routes}

# These handlers ask for the role themselves, once the body is read: the call that gets that far.
CALLS = {
    "PUT /api/closing/milestones/{milestone_id}": {"json": {}},
    "POST /api/controls/{control_id}/reference-tables": {"json": {"tables": {}}},
    "POST /api/occurrences/{occurrence_id}/waive": {"json": {"reason": "motif de test"}},
    "PUT /api/schedules/{control_id}": {"json": {}},
}

# The user-profile routes also read data/admins.json themselves: an administrator who is not listed there is refused.
LISTED_ADMINS_ONLY = {"PUT /api/admin/user-profiles", "DELETE /api/admin/user-profiles/{profile_id}"}

_RULE = {"rule_id": 1, "macro_category": "Macro", "submacro_category": "Sous-macro", "conditions": []}
_PROMOTE = {"make_champion": True}
# The part of a route open to any signed-in user that asks for a role: the call that reaches it, and the rule it follows.
RESERVED = [
    # The first version of a control creates it.
    ("POST /api/controls/{control_id}/versions", {"json": {"definition": {}}}, ADMIN),
]
# Routes that make a version the champion, with the call that asks for it. They check the right to promote before
# they read the control, so the probe reaches the check on an application that has no control.
PROMOTES = [
    ("DELETE /api/controls/{control_id}/categorization-rules/{rule_id}", {"query": {"make_champion": "true"}}),
    ("POST /api/controls/{control_id}/categorization-rules/import", {"json": {"filename": "mapping.xlsx", **_PROMOTE}}),
    ("POST /api/controls/{control_id}/categorization-rules/save", {"json": {"rules": [_RULE], **_PROMOTE}}),
    ("PUT /api/controls/{control_id}/champion", {"json": {"version": "v001"}}),
    ("POST /api/controls/{control_id}/toggle-categorization-rules", {"json": {"enabled_rule_ids": [], **_PROMOTE}}),
    ("POST /api/controls/{control_id}/upsert-categorization-rule", {"json": {"rule": _RULE, **_PROMOTE}}),
    ("POST /api/controls/{control_id}/versions/{version}/toggle-rules", {"json": {"enabled_rules": [], **_PROMOTE}}),
]
# These read the control before they check the right to promote, and the probe has no control: test_promotion_rights.py,
# test_reserved_routes.py and test_reference_tables.py cover them on a real one (POST /versions too, filed above).
PROMOTES_ELSEWHERE = {
    "PUT /api/controls/{control_id}/description",
    "PUT /api/controls/{control_id}/planning",
    "POST /api/controls/{control_id}/resolve",
}
RESERVED_TO = ["manager", "admin"]

PROBE = r"""
import json
import re
import sys

from fastapi.testclient import TestClient

from app.api.app import create_app
from app.services.auth.security import CurrentUser, Role, get_current_user

asked = json.loads(sys.stdin.read())
app = create_app()
# Read from the OpenAPI description, which lists the routes of the included routers whatever FastAPI's internals.
routes = sorted(
    f"{method.upper()} {path}"
    for path, operations in app.openapi()["paths"].items()
    for method in operations
    if method.upper() in ("POST", "PUT", "PATCH", "DELETE")
)


def sign_in(role):
    # Without a role nothing is replaced: the session guard of the application answers.
    app.dependency_overrides.pop(get_current_user, None)
    if role:
        user = CurrentUser(sub=f"{role}-1", name=f"Probe {role}", email=f"{role}@probe.example", role=Role[role])
        app.dependency_overrides[get_current_user] = lambda: user


def call(client, route, shape=None, headers=None):
    shape = shape or {}
    method, path = route.split(" ", 1)
    values = shape.get("path", {})
    url = re.sub(r"\{(\w+)\}", lambda found: str(values.get(found.group(1), 1)), path)
    response = client.request(method, url, json=shape.get("json"), params=shape.get("query"), headers=headers)
    try:
        detail = response.json().get("detail")
    except Exception:
        detail = None
    return [response.status_code, detail if isinstance(detail, (str, dict)) else None]


def by_role(client, route, shape):
    answers = {}
    for profile in ("controller", "manager", "admin"):
        sign_in(profile)
        answers[profile] = call(client, route, shape)
    return answers


out = {"routes": routes, "answers": {route: {} for route in routes}, "with_key": {}, "reserved": [], "promotes": {}}
with TestClient(app, base_url=asked["base_url"], raise_server_exceptions=False) as client:
    for profile in ("anonymous", "controller", "manager", "admin"):
        sign_in(None if profile == "anonymous" else profile)
        for route in routes:
            out["answers"][route][profile] = call(client, route, asked["calls"].get(route))
    sign_in(None)
    for route in asked["with_key"]:
        out["with_key"][route] = call(client, route, headers={"X-API-Key": asked["key"]})
    for route, shape in asked["reserved"]:
        out["reserved"].append(by_role(client, route, shape))
    # Last, since it changes a setting: who promotes, before and after an administrator reserves the promotion.
    out["promotes"]["open"] = [by_role(client, route, shape) for route, shape in asked["promotes"]]
    sign_in("admin")
    out["promotes"]["setting"] = client.put("/api/admin/promotion-roles", json={"roles": asked["reserved_to"]}).status_code
    out["promotes"]["reserved"] = [by_role(client, route, shape) for route, shape in asked["promotes"]]

print("PROBE-RESULT " + json.dumps(out))
"""


@pytest.fixture(scope="module")
def probed(tmp_path_factory) -> dict:
    directory = tmp_path_factory.mktemp("write_routes")
    script = directory / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    asked = {
        "base_url": API,
        "calls": CALLS,
        "key": KEY,
        "with_key": list(BY_RULE[API_KEY]),
        "reserved": [[route, shape] for route, shape, _ in RESERVED],
        "promotes": [list(entry) for entry in PROMOTES],
        "reserved_to": RESERVED_TO,
    }
    env = {
        **os.environ,
        "PYTHONPATH": str(BACKEND_ROOT),
        "DATA_DIR": str(directory / "data"),
        "UNTRACKED_DIR": str(directory / "untracked"),
        "IS_DEV_MODE": "false",
        "APP_ORIGINS": FRONT,
        "API_HOST": "127.0.0.1",
        "SECRET_KEY": "k" * 32,
        "SESSION_PEPPER": "p" * 32,
        "DRAFT_ENCRYPTION_KEY": "d" * 32,
        "TOKEN_ENCRYPTION_KEY": "t" * 32,
        "SESSION_COOKIE_DOMAIN": "",
        "SESSION_COOKIE_SAMESITE": "lax",
        "NXIXB_GP_API_KEY": KEY,
        "MLFLOW_TRACKING": "off",
        "MLFLOW_TRACES": "off",
        "MLFLOW_TRACKING_URI": "sqlite:////srv/hermes/private/mlflow.db",
        "HERMES_LLM_ENABLED": "false",
        "USE_OPENAI_COMPATIBLE": "false",
        "HERMES_DEV_ROLE": "",
        "DEV_MODE_TRUSTED_CLIENTS": "",
        "LOG_LEVEL": "WARNING",
    }
    done = subprocess.run(
        [sys.executable, str(script)],
        cwd=BACKEND_ROOT,
        env=env,
        input=json.dumps(asked),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("PROBE-RESULT ")]
    assert done.returncode == 0 and lines, f"the application did not start:\n{done.stdout[-2000:]}\n{done.stderr[-4000:]}"
    return json.loads(lines[-1].removeprefix("PROBE-RESULT "))


def _answers(probed: dict, *rules: str) -> dict[str, dict[str, list]]:
    """The answers given to each profile, for the routes of these rules that the application still serves."""
    return {route: probed["answers"][route] for rule in rules for route in BY_RULE[rule] if route in probed["answers"]}


def _status(answer: list) -> int:
    return answer[0]


def test_every_write_route_of_the_application_is_filed_under_a_rule(probed):
    served, filed = set(probed["routes"]), set(RULES)

    assert served - filed == set(), "write routes without an access rule: file each one in BY_RULE, under the rule its code enforces"
    assert filed - served == set(), "routes of BY_RULE that the application no longer serves: remove them"


def test_a_route_is_filed_under_one_rule_only():
    filed = [route for routes in BY_RULE.values() for route in routes]

    assert sorted({route for route in filed if filed.count(route) > 1}) == []


def test_a_route_asks_for_a_session_unless_it_is_public_or_opened_by_the_key(probed):
    without_session = {route: _status(answers["anonymous"]) for route, answers in probed["answers"].items()}

    assert {route for route, status in without_session.items() if status != 401} == set(_answers(probed, API_KEY, PUBLIC))


def test_an_admin_route_refuses_a_controller_and_a_manager(probed):
    wrong = {
        route: answers
        for route, answers in _answers(probed, ADMIN).items()
        if (_status(answers["controller"]), _status(answers["manager"])) != (403, 403)
        # The administrator gets further than the refusal, except where a second lock reads the list of administrators.
        or (answers["admin"] == answers["controller"]) != (route in LISTED_ADMINS_ONLY)
    }

    assert wrong == {}


def test_a_manager_route_refuses_a_controller_only(probed):
    wrong = {
        route: answers
        for route, answers in _answers(probed, MANAGER).items()
        if _status(answers["controller"]) != 403 or answers["controller"] in (answers["manager"], answers["admin"])
    }

    assert wrong == {}


def test_the_other_routes_answer_the_same_whatever_the_role(probed):
    """A role asked by a route filed under another rule shows here: the route then belongs to a role rule."""
    wrong = {
        route: answers
        for route, answers in _answers(probed, SCOPE, API_KEY, PUBLIC, PARTLY_RESERVED, ANY_USER).items()
        if not answers["controller"] == answers["manager"] == answers["admin"]
    }

    assert wrong == {}


def test_the_journal_routes_open_with_the_key_and_stay_closed_to_a_session_alone(probed):
    for route, answers in _answers(probed, API_KEY).items():
        assert {profile: _status(answer) for profile, answer in answers.items()} == dict.fromkeys(answers, 403), route
        assert _status(probed["with_key"][route]) == 200, route


def test_every_partly_reserved_route_says_how_its_reserved_part_is_reached():
    said = {route for route, _, _ in RESERVED} | {route for route, _ in PROMOTES} | PROMOTES_ELSEWHERE

    assert said == set(BY_RULE[PARTLY_RESERVED])


@pytest.mark.parametrize("index", range(len(RESERVED)), ids=[route for route, _, _ in RESERVED])
def test_the_reserved_part_of_an_open_route_follows_its_own_rule(probed, index):
    _, _, rule = RESERVED[index]
    answers = probed["reserved"][index]

    assert _status(answers["controller"]) == 403
    assert answers["admin"] != answers["controller"]
    assert (answers["manager"] == answers["controller"]) == (rule == ADMIN)


@pytest.mark.parametrize("index", range(len(PROMOTES)), ids=[route for route, _ in PROMOTES])
def test_promoting_is_open_to_every_role_until_an_administrator_reserves_it(probed, index):
    assert probed["promotes"]["setting"] == 200
    before, after = probed["promotes"]["open"][index], probed["promotes"]["reserved"][index]

    # Nothing reserved: no role is refused, and every role gets the same answer.
    assert _status(before["controller"]) != 403
    assert before["controller"] == before["manager"] == before["admin"]
    # Reserved to managers and administrators: the controller alone is refused.
    assert _status(after["controller"]) == 403
    assert after["manager"] == after["admin"] != after["controller"]
