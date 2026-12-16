"""Opt-in Swagger UI and OpenAPI response policy regressions (TKT-0269, TKT-0373)."""

import base64
import hashlib
import re

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _check_headers(response: Response) -> str:
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    return response.headers["content-security-policy"]


@pytest.mark.parametrize("value", [None, "", "  ", "0", "false", "no", "on", "yesplease", "2"])
def test_docs_disabled(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("NOSTROMO_HQ_ENABLE_DOCS", raising=False)
    else:
        monkeypatch.setenv("NOSTROMO_HQ_ENABLE_DOCS", value)

    app = create_app(dashboard_settings)
    paths = {route.path for route in app.routes}
    assert paths.isdisjoint({"/api/docs", "/openapi.json"})
    client = TestClient(app)
    health = client.get("/api/health")
    assert health.status_code == 200
    normal_csp = _check_headers(health)
    assert "script-src 'self' 'sha256-" in normal_csp
    for path in ("/api/docs", "/openapi.json", "/api/docs-extra"):
        response = client.get(path)
        assert response.status_code == 404
        assert _check_headers(response) == normal_csp


@pytest.mark.parametrize("value", ["1", "true", "yes", " 1 ", "\tTrUe ", " YeS\n"])
def test_docs_opt_in(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_ENABLE_DOCS", value)
    client = TestClient(create_app(dashboard_settings))
    docs = client.get("/api/docs")
    assert docs.status_code == 200
    assert "/openapi.json" in docs.text
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert "/api/health" in schema.json()["paths"]


def test_swagger_policy_only_applies_to_docs_html(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NOSTROMO_HQ_ENABLE_DOCS", raising=False)
    normal_csp = _check_headers(TestClient(create_app(dashboard_settings)).get("/api/health"))
    assert "jsdelivr" not in normal_csp

    monkeypatch.setenv("NOSTROMO_HQ_ENABLE_DOCS", "1")
    client = TestClient(create_app(dashboard_settings))
    docs = client.get("/api/docs")
    assert docs.status_code == 200
    policy = dict(part.strip().split(" ", 1) for part in _check_headers(docs).split(";"))
    assert policy["default-src"] == "'none'"
    assert policy["frame-ancestors"] == "'none'"
    assert policy["base-uri"] == "'self'"
    assert policy["object-src"] == "'none'"
    assert policy["connect-src"] == "'self'"
    assert policy["img-src"] == "'self' data:"
    assert policy["form-action"] == "'self'"

    # Verify local vendored assets and strict self-only CSP with zero external CDN origins.
    bundle = "/static/vendor/swagger-ui/swagger-ui-bundle.js"
    stylesheet = "/static/vendor/swagger-ui/swagger-ui.css"
    assert f'src="{bundle}"' in docs.text
    assert f'href="{stylesheet}"' in docs.text
    assert "cdn.jsdelivr.net" not in docs.text
    assert "swagger-ui-dist@5" not in docs.text
    assert "https://" not in docs.text
    assert "http://" not in docs.text

    docs_csp = _check_headers(docs)
    assert "cdn.jsdelivr.net" not in docs_csp
    assert "jsdelivr" not in docs_csp
    assert "https://" not in docs_csp
    assert "http://" not in docs_csp

    (bootstrap,) = re.findall(r"<script>(.*?)</script>", docs.text, re.DOTALL)
    digest = base64.b64encode(hashlib.sha256(bootstrap.encode()).digest()).decode()
    assert set(policy["script-src"].split()) == {"'self'", f"'sha256-{digest}'"}
    assert policy["style-src"] == "'self'"

    for path, status in (
        ("/", 200),
        ("/api/health", 200),
        ("/openapi.json", 200),
        ("/api/docs-extra", 404),
        ("/api/docs/missing", 404),
        ("/api/docs/", 307),
        (bundle, 200),
        (stylesheet, 200),
    ):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == status
        assert _check_headers(response) == normal_csp

    rejected = client.get("/api/docs", headers={"host": "invalid.example"})
    assert rejected.status_code == 421
    assert _check_headers(rejected) == normal_csp


def test_swagger_vendored_assets_served_with_security_headers_and_no_traversal(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_ENABLE_DOCS", "1")
    client = TestClient(create_app(dashboard_settings))

    js_resp = client.get("/static/vendor/swagger-ui/swagger-ui-bundle.js")
    assert js_resp.status_code == 200
    assert "javascript" in js_resp.headers["content-type"].lower()
    assert js_resp.headers["x-content-type-options"] == "nosniff"
    assert js_resp.headers["cache-control"] == "no-cache"
    assert "SwaggerUIBundle" in js_resp.text

    css_resp = client.get("/static/vendor/swagger-ui/swagger-ui.css")
    assert css_resp.status_code == 200
    assert "text/css" in css_resp.headers["content-type"].lower()
    assert css_resp.headers["x-content-type-options"] == "nosniff"
    assert css_resp.headers["cache-control"] == "no-cache"
    assert ".swagger-ui" in css_resp.text

    for traversal_path in (
        "/static/vendor/swagger-ui/../../app.py",
        "/static/vendor/swagger-ui/%2e%2e/%2e%2e/app.py",
        "/static/vendor/swagger-ui/../../../pyproject.toml",
        "/static/vendor/swagger-ui/..%2f..%2f..%2fapp.py",
    ):
        resp = client.get(traversal_path, follow_redirects=False)
        assert resp.status_code == 404, (traversal_path, resp.status_code)
        assert "def create_app" not in resp.text
