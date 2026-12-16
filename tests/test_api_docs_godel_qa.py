"""QA GÖDEL adversarial probes for opt-in API docs and scoped Swagger CSP (TKT-0269, TKT-0373).

These probes step outside the Developer's own tests: Unicode look-alike opt-in values,
construction-time env snapshotting, percent-encoded / case-variant path bypasses,
legacy FastAPI default doc paths, duplicate CSP headers, gzip, non-GET methods,
HTML AST tag/protocol-relative URL auditing, vendored checksum & CSS self-containment
invariants, directory-listing/sourcemap/encoding boundaries, and token-auth enforcement.
"""

import base64
import hashlib
import re
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import STATIC_DIR, create_app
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
        assert "style-src 'self'" in policy
        assert "jsdelivr" not in policy
        assert "https://" not in policy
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
    head_csp = head.headers["content-security-policy"]
    assert "default-src 'none'" in head_csp
    assert "style-src 'self'" in head_csp
    assert "jsdelivr" not in head_csp
    assert head_csp != standard

    for method in ("POST", "PUT", "DELETE"):
        response = client.request(method, "/api/docs", headers={"origin": "http://testserver"})
        assert response.status_code in {403, 405}, (method, response.status_code)
        assert response.headers["content-security-policy"] == standard


class _DocsAssetTagCollector(HTMLParser):
    """Collect all script/link URLs and inline script bodies from /api/docs HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.external_urls: list[tuple[str, str]] = []
        self.inline_scripts: list[str] = []
        self._in_inline_script = False
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        tag_lower = tag.lower()
        if tag_lower == "script":
            src = attr_map.get("src")
            if src:
                self.external_urls.append(("script", src))
            else:
                self._in_inline_script = True
                self._script_buf = []
        elif tag_lower == "link" and attr_map.get("href"):
            self.external_urls.append(("link", attr_map["href"]))

    def handle_data(self, data: str) -> None:
        if self._in_inline_script:
            self._script_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_inline_script:
            self.inline_scripts.append("".join(self._script_buf))
            self._in_inline_script = False


def test_docs_html_only_loads_same_origin_root_relative_assets_and_matches_csp_hashes(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every <script>/<link> in /api/docs must be root-relative (never // or http(s):)
    and script-src must match inline script SHA-256 hashes 1:1."""
    client = _client(dashboard_settings, monkeypatch, "1")
    response = client.get("/api/docs")
    assert response.status_code == 200

    collector = _DocsAssetTagCollector()
    collector.feed(response.text)
    assert collector.external_urls, "Expected vendored Swagger UI script/link tags"

    for tag, url in collector.external_urls:
        assert url.startswith("/"), (tag, url)
        assert not url.startswith("//"), f"Protocol-relative URL forbidden: {tag}={url}"
        assert "://" not in url, (tag, url)

    assert ("script", "/static/vendor/swagger-ui/swagger-ui-bundle.js") in collector.external_urls
    assert ("link", "/static/vendor/swagger-ui/swagger-ui.css") in collector.external_urls

    assert len(collector.inline_scripts) == 1
    expected_hashes = {
        f"'sha256-{base64.b64encode(hashlib.sha256(body.encode('utf-8')).digest()).decode('ascii')}'"
        for body in collector.inline_scripts
    }
    directives = dict(
        part.strip().split(" ", 1)
        for part in response.headers["content-security-policy"].split(";")
    )
    script_tokens = set(directives["script-src"].split())
    assert script_tokens == {"'self'", *expected_hashes}
    assert directives["style-src"] == "'self'"


def test_vendored_swagger_assets_match_pinned_checksums_and_have_zero_external_css_refs() -> None:
    """Vendored files on disk must match README SHA-256 digests and CSS must have zero
    external @import or non-data url() fetches that would break or bypass strict CSP."""
    vendor_dir = STATIC_DIR / "vendor" / "swagger-ui"
    readme_text = (vendor_dir / "README.md").read_text(encoding="utf-8")

    checksum_matches = dict(re.findall(r"-\s+`([^`]+)`:\s+`([0-9a-f]{64})`", readme_text))
    assert {"swagger-ui-bundle.js", "swagger-ui.css", "LICENSE"} <= set(checksum_matches)

    for filename, expected_sha256 in checksum_matches.items():
        asset_path = vendor_dir / filename
        assert asset_path.is_file() and not asset_path.is_symlink(), filename
        actual_sha256 = hashlib.sha256(asset_path.read_bytes()).hexdigest()
        assert actual_sha256 == expected_sha256, (filename, actual_sha256, expected_sha256)

    css_text = (vendor_dir / "swagger-ui.css").read_text(encoding="utf-8")
    assert "@import" not in css_text.lower()
    css_urls = re.findall(r"url\(([^)]+)\)", css_text, flags=re.IGNORECASE)
    external_css_urls = [
        raw.strip() for raw in css_urls if not raw.strip().strip("'\"").lower().startswith("data:")
    ]
    assert external_css_urls == [], external_css_urls


def test_vendored_swagger_directory_listing_sourcemap_head_gzip_and_encoded_traversal(
    dashboard_settings: DashboardSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vendor mount must never list directories, serve missing sourcemaps, leak Swagger CSP
    onto static responses, or allow backslash/double-encoded traversal."""
    client = _client(dashboard_settings, monkeypatch, "1")
    normal_csp = client.get("/api/health").headers["content-security-policy"]

    for missing_path in (
        "/static/vendor/swagger-ui",
        "/static/vendor/swagger-ui/",
        "/static/vendor/swagger-ui/swagger-ui.css.map",
    ):
        resp = client.get(missing_path, follow_redirects=False)
        assert resp.status_code == 404, (missing_path, resp.status_code)
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["content-security-policy"] == normal_csp

    for asset_path in (
        "/static/vendor/swagger-ui/swagger-ui-bundle.js",
        "/static/vendor/swagger-ui/swagger-ui.css",
    ):
        head = client.head(asset_path)
        assert head.status_code == 200, asset_path
        assert head.headers["x-content-type-options"] == "nosniff"
        assert head.headers["cache-control"] == "no-cache"
        assert head.headers["content-security-policy"] == normal_csp

        gzipped = client.get(asset_path, headers={"accept-encoding": "gzip"})
        assert gzipped.status_code == 200, asset_path
        assert gzipped.headers["x-content-type-options"] == "nosniff"
        assert gzipped.headers["cache-control"] == "no-cache"
        assert gzipped.headers.get_list("content-security-policy") == [normal_csp]

    for traversal_path in (
        "/static/vendor/swagger-ui/%252e%252e/%252e%252e/app.py",
        "/static/vendor/swagger-ui/%5c..%5c..%5capp.py",
        "/static/vendor/swagger-ui/..%5c..%5capp.py",
    ):
        resp = client.get(traversal_path, follow_redirects=False)
        assert resp.status_code == 404, (traversal_path, resp.status_code)
        assert "def create_app" not in resp.text


def test_docs_and_vendored_assets_enforce_auth_boundary_when_token_configured(
    tmp_path: Path,
    make_settings_factory: Callable[..., DashboardSettings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When token auth is enabled, /api/docs and /openapi.json must reject unauthenticated
    requests with 401 and normal CSP (never leaking Swagger CSP or HTML), while encoded
    traversal and mutating requests against /static/vendor/swagger-ui/ are also rejected."""
    token = "tkt-0373-qa-auth-token-0123456789abcdef"
    settings = make_settings_factory(tmp_path, auth_token=token)
    monkeypatch.setenv(_ENV, "1")
    client = TestClient(create_app(settings))
    normal_csp = client.get("/api/health").headers["content-security-policy"]

    for protected_path in ("/api/docs", "/openapi.json"):
        unauth = client.get(protected_path)
        assert unauth.status_code == 401, (protected_path, unauth.status_code)
        assert unauth.headers["content-security-policy"] == normal_csp
        assert "swagger-ui-bundle.js" not in unauth.text

    authed_docs = client.get("/api/docs", headers={"authorization": f"Bearer {token}"})
    assert authed_docs.status_code == 200
    assert "/static/vendor/swagger-ui/swagger-ui-bundle.js" in authed_docs.text
    assert "style-src 'self'" in authed_docs.headers["content-security-policy"]
    assert "jsdelivr" not in authed_docs.headers["content-security-policy"]

    suspicious = client.get(
        "/static/vendor/swagger-ui/%2e%2e/index.html",
        follow_redirects=False,
    )
    assert suspicious.status_code == 401

    mutating = client.post(
        "/static/vendor/swagger-ui/swagger-ui-bundle.js",
        headers={"origin": "http://testserver"},
    )
    assert mutating.status_code in {401, 405}
