"""Scope of the session cookie.

It used to be set on the parent domain of the platform with ``SameSite=None``: every other application of that domain
received it, and it travelled with cross-site requests. It now belongs to the API host alone, ``SameSite=Lax``, unless
the deployment says otherwise. The CSRF cookie keeps the parent domain: the front, on another host, has to read it.
"""

import pytest
from starlette.responses import Response

from app.api import session_cookies
from app.api.session_cookies import LEGACY_PARENT_DOMAIN


@pytest.fixture
def deployment(monkeypatch):
    def configure(*, dev_mode=False, origins="https://hermes-front.intranet.example", domain="", samesite="lax") -> None:
        for name, value in {
            "is_dev_mode": dev_mode,
            "app_origins": origins,
            "session_cookie_domain": domain,
            "session_cookie_samesite": samesite,
        }.items():
            monkeypatch.setattr(session_cookies.settings, name, value)

    return configure


def _cookies(response: Response) -> list[str]:
    return [value.decode() for name, value in response.raw_headers if name == b"set-cookie"]


def _attributes(cookie: str) -> dict[str, str]:
    name, _, rest = cookie.partition("=")
    value, *attributes = [part.strip() for part in rest.split(";")]
    parsed = {"name": name, "value": value.strip('"')}
    for attribute in attributes:
        key, _, attribute_value = attribute.partition("=")
        parsed[key.lower()] = attribute_value
    return parsed


# --- options -----------------------------------------------------------------------------------------------------------


def test_deployed_the_session_cookie_belongs_to_the_api_host_alone(deployment):
    deployment()

    assert session_cookies.session_cookie_options() == {"secure": True, "samesite": "lax", "domain": None}


def test_deployed_the_csrf_cookie_keeps_the_parent_domain_so_that_the_front_reads_it(deployment):
    deployment()

    assert session_cookies.csrf_cookie_options() == {"secure": True, "samesite": "lax", "domain": LEGACY_PARENT_DOMAIN}


def test_a_configured_domain_is_used_for_both_cookies(deployment):
    deployment(domain=".hermes.intranet.example")

    assert session_cookies.session_cookie_options()["domain"] == ".hermes.intranet.example"
    assert session_cookies.csrf_cookie_options()["domain"] == ".hermes.intranet.example"


@pytest.mark.parametrize("samesite", ["strict", "none"])
def test_a_configured_samesite_is_used_for_both_cookies(deployment, samesite):
    deployment(samesite=samesite)

    assert session_cookies.session_cookie_options() == {"secure": True, "samesite": samesite, "domain": None}
    assert session_cookies.csrf_cookie_options()["samesite"] == samesite


@pytest.mark.parametrize(
    "local",
    [{"dev_mode": True}, {"origins": "http://localhost:4200"}, {"origins": "http://127.0.0.1:4200"}],
)
def test_on_a_developer_machine_both_cookies_are_plain_local_cookies(deployment, local):
    deployment(samesite="none", **local)

    expected = {"secure": False, "samesite": "lax", "domain": None}
    assert session_cookies.session_cookie_options() == expected
    assert session_cookies.csrf_cookie_options() == expected


# --- what is written on the response -----------------------------------------------------------------------------------


def test_signing_in_sets_a_host_only_cookie_and_retires_the_one_of_the_parent_domain(deployment):
    deployment()
    response = Response()

    session_cookies.set_session_cookie(response, "opaque-token")

    current, legacy = (_attributes(cookie) for cookie in _cookies(response))
    assert (current["name"], current["value"]) == (session_cookies.settings.session_cookie_name, "opaque-token")
    assert "domain" not in current
    assert {"httponly", "secure"} <= current.keys()
    assert (current["samesite"], current["path"]) == ("lax", "/")
    assert current["max-age"] == str(session_cookies.settings.session_absolute_timeout_seconds)
    assert (legacy["name"], legacy["value"], legacy["domain"], legacy["max-age"]) == (current["name"], "", LEGACY_PARENT_DOMAIN, "0")


def test_signing_out_removes_the_host_only_cookie_and_the_one_of_the_parent_domain(deployment):
    deployment()
    response = Response()

    session_cookies.clear_session_cookie(response)

    current, legacy = (_attributes(cookie) for cookie in _cookies(response))
    assert (current["value"], current["max-age"]) == ("", "0")
    assert "domain" not in current
    assert (legacy["value"], legacy["max-age"], legacy["domain"]) == ("", "0", LEGACY_PARENT_DOMAIN)
    assert current["name"] == legacy["name"] == session_cookies.settings.session_cookie_name


def test_with_another_configured_domain_the_cookie_of_the_parent_domain_is_retired_too(deployment):
    deployment(domain=".hermes.intranet.example")
    signed_in, signed_out = Response(), Response()

    session_cookies.set_session_cookie(signed_in, "opaque-token")
    session_cookies.clear_session_cookie(signed_out)

    for response in (signed_in, signed_out):
        current, legacy = (_attributes(cookie) for cookie in _cookies(response))
        assert current["domain"] == ".hermes.intranet.example"
        assert (legacy["domain"], legacy["value"], legacy["max-age"]) == (LEGACY_PARENT_DOMAIN, "", "0")


@pytest.mark.parametrize(
    "written",
    [
        LEGACY_PARENT_DOMAIN,
        LEGACY_PARENT_DOMAIN.lstrip("."),
        LEGACY_PARENT_DOMAIN.lower(),
        LEGACY_PARENT_DOMAIN.upper().lstrip("."),
        f" {LEGACY_PARENT_DOMAIN} ",
    ],
)
def test_with_the_parent_domain_configured_on_purpose_there_is_only_that_cookie(deployment, written):
    """The operator chose the former scope: nothing to retire, the cookie is the same one.

    A browser ignores the leading dot and the case of a cookie domain: retiring "the other" cookie would delete the
    session that has just been set (seen in Chrome by the independent review).
    """
    deployment(domain=written)
    signed_in, signed_out = Response(), Response()

    session_cookies.set_session_cookie(signed_in, "opaque-token")
    session_cookies.clear_session_cookie(signed_out)

    assert len(_cookies(signed_in)) == len(_cookies(signed_out)) == 1
    assert _attributes(_cookies(signed_in)[0])["value"] == "opaque-token"
    assert _attributes(_cookies(signed_out)[0])["max-age"] == "0"


@pytest.mark.parametrize(
    "origins",
    ["https://hermes-front.intranet.example,http://localhost:4200", "http://127.0.0.1:4200, https://hermes-front.intranet.example"],
)
def test_a_deployed_environment_that_also_lists_a_local_front_keeps_secure_cookies(deployment, origins):
    """One local origin among the others must not turn the cookies of everyone into plain local cookies."""
    deployment(origins=origins)

    assert session_cookies.is_local() is False
    assert session_cookies.session_cookie_options() == {"secure": True, "samesite": "lax", "domain": None}
    assert session_cookies.csrf_cookie_options()["secure"] is True


@pytest.mark.parametrize("origins", ["https://localhost.attacker.example", "https://hermes.example/?next=http://localhost:4200", ""])
def test_an_origin_that_only_mentions_localhost_is_not_local(deployment, origins):
    deployment(origins=origins)

    assert session_cookies.is_local() is False


def test_on_a_developer_machine_nothing_of_the_parent_domain_is_touched(deployment):
    deployment(dev_mode=True)
    response = Response()

    session_cookies.set_session_cookie(response, "opaque-token")

    (cookie,) = (_attributes(cookie) for cookie in _cookies(response))
    assert "domain" not in cookie and "secure" not in cookie
    assert cookie["samesite"] == "lax"
