"""Every answer of the API carries the browser security headers."""

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from app.api.security_headers import CONTENT_SECURITY_POLICY, SecurityHeadersMiddleware

ALWAYS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "content-security-policy": CONTENT_SECURITY_POLICY,
}


def _client(tmp_path, *, hsts: bool = True, csp_exempt_paths=()) -> TestClient:
    app = FastAPI(docs_url="/docs")
    app.add_middleware(SecurityHeadersMiddleware, hsts=hsts, csp_exempt_paths=csp_exempt_paths)
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4")

    @app.get("/api/json")
    def as_json():
        return {"ok": True}

    @app.get("/api/refused")
    def refused():
        raise HTTPException(status_code=403, detail="no")

    @app.exception_handler(LookupError)
    async def handled(_request, _error):
        return JSONResponse(status_code=500, content={"detail": "handled"})

    @app.get("/api/broken")
    def broken():
        raise LookupError("an application error, turned into a 500 by its handler as HermesError is")

    @app.get("/api/file")
    def as_file():
        return FileResponse(report, filename="report.pdf")

    @app.get("/api/stream")
    def as_stream():
        return StreamingResponse(iter([b"a", b"b"]), media_type="text/csv")

    @app.get("/api/own")
    def with_its_own_headers():
        return JSONResponse({"ok": True}, headers={"Content-Security-Policy": "default-src 'self'", "X-Frame-Options": "SAMEORIGIN"})

    return TestClient(app, raise_server_exceptions=False)


def _carried(response) -> dict[str, str]:
    return {name: response.headers.get(name) for name in ALWAYS}


@pytest.mark.parametrize(
    ("path", "status"),
    [("/api/json", 200), ("/api/refused", 403), ("/api/broken", 500), ("/api/file", 200), ("/api/stream", 200), ("/api/missing", 404)],
)
def test_every_answer_carries_the_headers_whatever_its_kind_and_status(tmp_path, path, status):
    response = _client(tmp_path).get(path)

    assert response.status_code == status
    assert _carried(response) == ALWAYS


def test_the_policy_forbids_scripts_and_framing():
    directives = dict(directive.strip().split(" ", 1) for directive in CONTENT_SECURITY_POLICY.split(";"))

    assert directives["default-src"] == "'none'"
    assert directives["frame-ancestors"] == "'none'"
    assert "script-src" not in directives
    assert "'unsafe-inline'" not in directives["default-src"]


def test_strict_transport_security_is_sent_only_when_asked(tmp_path):
    assert _client(tmp_path, hsts=True).get("/api/json").headers["strict-transport-security"] == "max-age=31536000"
    assert "strict-transport-security" not in _client(tmp_path, hsts=False).get("/api/json").headers


def test_a_header_set_by_the_route_is_kept(tmp_path):
    response = _client(tmp_path).get("/api/own")

    assert response.headers["content-security-policy"] == "default-src 'self'"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert len(response.headers.get_list("content-security-policy")) == 1


def test_a_page_exempted_from_the_policy_keeps_the_other_headers(tmp_path):
    client = _client(tmp_path, csp_exempt_paths=("/docs",))

    docs, other = client.get("/docs"), client.get("/api/json")

    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers
    assert docs.headers["x-content-type-options"] == "nosniff"
    assert other.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
