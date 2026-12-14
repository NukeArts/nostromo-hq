"""QA GÖDEL adversarial probes for opt-in API docs and scoped Swagger CSP (TKT-0269).

These probes step outside the Developer's own tests: Unicode look-alike opt-in values,
construction-time env snapshotting, percent-encoded / case-variant path bypasses,
legacy FastAPI default doc paths, duplicate CSP headers, gzip, and non-GET methods.
"""

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings

_ENV = "NOSTROMO_HQ_ENABLE_DOCS"
_FORBIDDEN_CSP_TOKENS = ("'unsafe-inline'", "'unsafe-eval'", "*", "https:", "http:", "data: blob:")


def _client(
    settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> TestClient:
    if value is None:
        monkeypatch.delenv(_ENV, raising=False)
    else:
        monkeypatch.setenv(_ENV, value)
    return TestClient(create_app(settings))


@pytest.mark.parametrize(
    "value",
    [
        "\uff54\uff52\uff55\uff45",  # fullwidth "true"
        "\uff11",  # fullwidth digit one
        "yes\u200b",  # zero-width space is not stripped by str.strip()
        "ye\u017f",  # long s: lower() keeps it, only casefold() would map it to "s"
        "'true'",
        '"1"',
        "true,",
        "y",
        "t",
        "enabled",
        "1 1",
        "tru\u0435",  # Cyrillic small ie look-alike
    ],
)
def test_lookalike_and_quoted_opt_in_values_stay_disabled(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    client = _client(dashboard_settings, monkeypatch, value)
    for path in ("/api/docs", "/openapi.json"):
        assert client.get(path).status_code == 404, (value, path)


def test_env_is_snapshotted_at_construction_and_not_shared_between_apps(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_ENV, "1")
    enabled = TestClient(create_app(dashboard_settings))
    monkeypatch.setenv(_ENV, "0")
    disabled = TestClient(create_app(dashboard_settings))

    # Flipping the env after construction must not retroactively toggle a live app.
    assert enabled.get("/api/docs").status_code == 200
    assert enabled.get("/openapi.json").status_code == 200
    assert disabled.get("/api/docs").status_code == 404
    assert disabled.get("/openapi.json").status_code == 404

    monkeypatch.setenv(_ENV, "yes")
    assert disabled.get("/api/docs").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/api/%64ocs",  # percent-encoded "d"
        "/openapi%2Ejson",
        "/API/DOCS",
        "/OpenAPI.json",
        "/api//docs",
        "/api/docs.json",
        "/docs",
        "/redoc",
        "/api/redoc",
        "/docs/oauth2-redirect",
        "/api/docs/oauth2-redirect",
    ],
)
def test_disabled_docs_have_no_encoded_or_legacy_bypass(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    client = _client(dashboard_settings, monkeypatch, None)
    response = client.get(path, follow_redirects=False)
    assert response.status_code in {404, 307}, (path, response.status_code)
    assert "swagger" not in response.text.lower()
    assert '"openapi"' not in response.text
    assert "jsdelivr" not in response.headers["content-security-policy"]


@pytest.mark.parametrize(
    "path", ["/docs", "/redoc", "/docs/oauth2-redirect", "/api/docs/oauth2-redirect"]
)
def test_enabled_docs_do_not_resurrect_fastapi_default_doc_routes(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    client = _client(dashboard_settings, monkeypatch, "true")
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 404
    assert "jsdelivr" not in response.headers["content-security-policy"]


def test_docs_csp_is_single_header_and_free_of_wildcards_even_gzipped(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(dashboard_settings, monkeypatch, "1")
    for headers in ({}, {"accept-encoding": "gzip"}):
        response = client.get("/api/docs", headers=headers)
        assert response.status_code == 200
        policies = response.headers.get_list("content-security-policy")
        assert len(policies) == 1, policies
        policy = policies[0]
        for token in _FORBIDDEN_CSP_TOKENS:
            assert token not in policy.split(), (token, policy)
        assert "frame-ancestors 'none'" in policy
        assert "object-src 'none'" in policy
        assert "base-uri 'self'" in policy
        assert response.headers["x-frame-options"] == "DENY"


def test_docs_html_points_schema_at_same_origin_path_despite_host_header(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(dashboard_settings, monkeypatch, "1")
    response = client.get("/api/docs", headers={"host": "localhost"})
    assert response.status_code == 200
    assert "url: '/openapi.json'" in response.text
    assert "//localhost" not in response.text


def test_non_get_methods_on_docs_never_receive_swagger_policy(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(dashboard_settings, monkeypatch, "1")
    standard = client.get("/api/health").headers["content-security-policy"]

    head = client.head("/api/docs")
    assert head.status_code == 200
    assert "jsdelivr" in head.headers["content-security-policy"]

    for method in ("POST", "PUT", "DELETE"):
        response = client.request(method, "/api/docs", headers={"origin": "http://testserver"})
        assert response.status_code in {403, 405}, (method, response.status_code)
        assert response.headers["content-security-policy"] == standard
