"""Unit tests for automatic SHA-256 content-hash static asset cache busting (TKT-0077)."""

from __future__ import annotations

import hashlib
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import app as app_module
from nostromo_hq import static_assets as static_assets_module
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)


def _sha256_prefix(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:8]


def _make_isolated_static_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    index_html: str | None = None,
    css_bytes: bytes | None = b"body { background: #0b1017; }\n",
    js_bytes: bytes | None = b"console.info('nostromo-hq');\n",
) -> tuple[TestClient, Path]:
    static_dir = tmp_path / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    if index_html is not None:
        (static_dir / "index.html").write_text(index_html, encoding="utf-8")
    if css_bytes is not None:
        (static_dir / "styles.css").write_bytes(css_bytes)
    if js_bytes is not None:
        (static_dir / "app.js").write_bytes(js_bytes)

    monkeypatch.setattr(app_module, "STATIC_DIR", static_dir)
    static_assets_module.clear_static_asset_cache()
    app = app_module.create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "workspaces",
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app), static_dir


DEFAULT_INDEX_HTML = (
    "<!DOCTYPE html>\n"
    '<html lang="en">\n'
    "<head>\n"
    '  <link rel="stylesheet" href="/static/styles.css">\n'
    "</head>\n"
    "<body>\n"
    '  <script src="/static/app.js" defer></script>\n'
    "</body>\n"
    "</html>\n"
)


def test_source_index_html_on_disk_has_zero_version_query_strings() -> None:
    """AC-1 & AC-3: Source index.html on disk keeps clean unversioned asset paths."""
    index_path = materialized_index_html_path()
    source_html = index_path.read_text(encoding="utf-8")
    assert "?v=" not in source_html
    assert 'href="/static/styles.css"' in source_html
    assert 'src="/static/app.js"' in source_html


def test_uber_agent_composer_styles_follow_drawer_styles_in_bundle() -> None:
    css_dir = app_module.STATIC_DIR / "css"
    drawer = (css_dir / "uber-agent-drawer.css").read_bytes()
    composer = (css_dir / "uber-agent-composer.css").read_bytes()

    assert b".uber-composer-dock {" not in drawer
    assert composer.startswith(b".uber-composer-dock {")
    assert drawer + composer in materialized_styles_css_path().read_bytes()


def test_real_static_assets_serve_exact_sha256_hashes_and_byte_parity(tmp_path: Path) -> None:
    """AC-1 & AC-3: Live GET / injects exact sha256[:8] for real CSS/JS with no-cache & parity."""
    app = app_module.create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "workspaces",
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            allow_insecure_bind=True,
        )
    )
    client = TestClient(app)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("content-type", "").startswith("text/html")
    assert "charset=utf-8" in root_resp.headers.get("content-type", "").lower()
    assert root_resp.headers.get("cache-control") == "no-cache"

    css_disk = (materialized_styles_css_path()).read_bytes()
    js_disk = (materialized_app_js_path()).read_bytes()
    css_hash = _sha256_prefix(css_disk)
    js_hash = _sha256_prefix(js_disk)

    assert re.fullmatch(r"[0-9a-f]{8}", css_hash)
    assert re.fullmatch(r"[0-9a-f]{8}", js_hash)
    assert f'href="/static/styles.css?v={css_hash}"' in root_resp.text
    assert f'src="/static/app.js?v={js_hash}"' in root_resp.text

    for bare_path, digest, expected_bytes in (
        ("/static/styles.css", css_hash, css_disk),
        ("/static/app.js", js_hash, js_disk),
    ):
        versioned_resp = client.get(f"{bare_path}?v={digest}")
        plain_resp = client.get(bare_path)
        assert versioned_resp.status_code == 200
        assert plain_resp.status_code == 200
        assert versioned_resp.headers.get("cache-control") == "no-cache"
        assert plain_resp.headers.get("cache-control") == "no-cache"
        assert versioned_resp.content == plain_resp.content == expected_bytes


def test_isolated_fixture_injects_exact_hashes_and_caches_by_mtime_and_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3: Repeated GET / hits the (path, mtime_ns, size) cache without re-reading disk."""
    css_bytes = b":root { --bg: #0b1017; }\n"
    js_bytes = b"window.__hq = 1;\n"
    client, _static_dir = _make_isolated_static_client(
        tmp_path,
        monkeypatch,
        index_html=DEFAULT_INDEX_HTML,
        css_bytes=css_bytes,
        js_bytes=js_bytes,
    )

    hash_calls: list[bytes] = []
    real_hash_fn = static_assets_module._hash_bytes

    def spy_hash(data: bytes) -> str:
        hash_calls.append(data)
        return real_hash_fn(data)

    monkeypatch.setattr(static_assets_module, "_hash_bytes", spy_hash)

    expected_css = _sha256_prefix(css_bytes)
    expected_js = _sha256_prefix(js_bytes)

    first = client.get("/")
    assert first.status_code == 200
    assert first.headers.get("cache-control") == "no-cache"
    assert f"/static/styles.css?v={expected_css}" in first.text
    assert f"/static/app.js?v={expected_js}" in first.text
    assert len(hash_calls) == 2

    # Subsequent hot requests must hit the in-memory (path, mtime_ns, size) cache.
    for _ in range(5):
        cached_resp = client.get("/")
        assert cached_resp.status_code == 200
        assert cached_resp.text == first.text
    assert len(hash_calls) == 2

    # Both versioned and unversioned asset responses return 200, no-cache, and byte parity.
    for bare, digest, expected in (
        ("/static/styles.css", expected_css, css_bytes),
        ("/static/app.js", expected_js, js_bytes),
    ):
        v_resp = client.get(f"{bare}?v={digest}")
        u_resp = client.get(bare)
        assert v_resp.status_code == 200
        assert u_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert u_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == u_resp.content == expected


def test_cache_invalidates_only_modified_asset_for_same_size_and_same_mtime_edits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3 & GÖDEL: Same-size + bumped mtime_ns AND same-mtime_ns + new size both invalidate."""
    initial_css = b"body { color: #111111; }\n"
    initial_js = b"const v = 1;\n"
    client, static_dir = _make_isolated_static_client(
        tmp_path,
        monkeypatch,
        index_html=DEFAULT_INDEX_HTML,
        css_bytes=initial_css,
        js_bytes=initial_js,
    )
    css_path = static_dir / "styles.css"
    js_path = static_dir / "app.js"

    initial_css_hash = _sha256_prefix(initial_css)
    initial_js_hash = _sha256_prefix(initial_js)
    r0 = client.get("/")
    assert f"/static/styles.css?v={initial_css_hash}" in r0.text
    assert f"/static/app.js?v={initial_js_hash}" in r0.text

    # 1. Same-size edit on styles.css with explicitly bumped mtime_ns -> only CSS hash changes.
    orig_css_stat = css_path.stat()
    same_size_css = b"body { color: #222222; }\n"
    assert len(same_size_css) == len(initial_css)
    css_path.write_bytes(same_size_css)
    os.utime(
        css_path,
        ns=(orig_css_stat.st_atime_ns, orig_css_stat.st_mtime_ns + 5_000_000_000),
    )

    r1 = client.get("/")
    new_css_hash = _sha256_prefix(same_size_css)
    assert new_css_hash != initial_css_hash
    assert f"/static/styles.css?v={new_css_hash}" in r1.text
    assert f"/static/app.js?v={initial_js_hash}" in r1.text

    # 2. Different-size edit on app.js with identical restored mtime_ns -> only JS hash changes.
    orig_js_stat = js_path.stat()
    resized_js = b"const v = 123456789;\n"
    assert len(resized_js) != len(initial_js)
    js_path.write_bytes(resized_js)
    os.utime(js_path, ns=(orig_js_stat.st_atime_ns, orig_js_stat.st_mtime_ns))

    r2 = client.get("/")
    new_js_hash = _sha256_prefix(resized_js)
    assert new_js_hash != initial_js_hash
    assert f"/static/styles.css?v={new_css_hash}" in r2.text
    assert f"/static/app.js?v={new_js_hash}" in r2.text


def test_legacy_query_string_in_index_html_is_cleanly_replaced_not_double_appended(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Pre-existing ?v=legacy tokens are cleanly replaced with ?v=<sha256[:8]>."""
    legacy_html = (
        "<!DOCTYPE html><html><head>"
        '<link rel="stylesheet" href="/static/styles.css?v=legacy">'
        "</head><body>"
        '<script src="/static/app.js?v=27" defer></script>'
        "</body></html>"
    )
    css_bytes = b"h1 { font-size: 20px; }\n"
    js_bytes = b"(() => {})();\n"
    client, _ = _make_isolated_static_client(
        tmp_path,
        monkeypatch,
        index_html=legacy_html,
        css_bytes=css_bytes,
        js_bytes=js_bytes,
    )

    resp = client.get("/")
    assert resp.status_code == 200
    assert f'href="/static/styles.css?v={_sha256_prefix(css_bytes)}"' in resp.text
    assert f'src="/static/app.js?v={_sha256_prefix(js_bytes)}"' in resp.text
    assert "?v=legacy" not in resp.text
    assert "?v=27" not in resp.text
    assert resp.text.count("?v=") == 2


def test_missing_static_assets_degrade_gracefully_and_missing_index_returns_404(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1 & AC-3: Missing CSS/JS leaves tag unversioned; missing index.html returns 404."""
    js_bytes = b"const ok = true;\n"
    client, static_dir = _make_isolated_static_client(
        tmp_path,
        monkeypatch,
        index_html=DEFAULT_INDEX_HTML,
        css_bytes=None,
        js_bytes=js_bytes,
    )

    # styles.css missing -> stays unversioned; app.js present -> hashed.
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'href="/static/styles.css"' in resp.text
    assert f'src="/static/app.js?v={_sha256_prefix(js_bytes)}"' in resp.text

    # Delete app.js after it was cached -> gracefully falls back to unversioned link.
    (static_dir / "app.js").unlink()
    resp_after_delete = client.get("/")
    assert resp_after_delete.status_code == 200
    assert 'href="/static/styles.css"' in resp_after_delete.text
    assert 'src="/static/app.js"' in resp_after_delete.text
    assert "?v=" not in resp_after_delete.text

    # Delete index.html -> returns 404 instead of 500.
    (static_dir / "index.html").unlink()
    missing_index = client.get("/")
    assert missing_index.status_code == 404


def test_concurrent_root_requests_return_consistent_hashes_and_hash_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Concurrent GET / calls on cold cache are thread-safe and avoid redundant reads."""
    css_bytes = b".card { padding: 12px; }\n"
    js_bytes = b"export const ready = true;\n"
    client, _ = _make_isolated_static_client(
        tmp_path,
        monkeypatch,
        index_html=DEFAULT_INDEX_HTML,
        css_bytes=css_bytes,
        js_bytes=js_bytes,
    )

    hash_calls: list[bytes] = []
    real_hash_fn = static_assets_module._hash_bytes

    def spy_hash(data: bytes) -> str:
        hash_calls.append(data)
        return real_hash_fn(data)

    monkeypatch.setattr(static_assets_module, "_hash_bytes", spy_hash)

    def fetch_root(_idx: int) -> tuple[int, str, str | None]:
        r = client.get("/")
        return r.status_code, r.text, r.headers.get("cache-control")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch_root, range(16)))

    expected_css = _sha256_prefix(css_bytes)
    expected_js = _sha256_prefix(js_bytes)
    for status_code, body, cache_control in results:
        assert status_code == 200
        assert cache_control == "no-cache"
        assert f"/static/styles.css?v={expected_css}" in body
        assert f"/static/app.js?v={expected_js}" in body
    assert len(hash_calls) == 2
