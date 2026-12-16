"""QA GÖDEL edge-case tests for SHA-256 static asset cache busting (TKT-0077)."""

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

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha8(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:8]


def _make_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    static_dir: Path,
) -> TestClient:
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
    return TestClient(app)


def test_qa_empty_and_binary_assets_hash_deterministically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-1: 0-byte empty assets and arbitrary non-UTF-8 bytes hash without crashing."""
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        '<link rel="stylesheet" href="/static/styles.css">'
        '<script src="/static/app.js" defer></script>',
        encoding="utf-8",
    )
    (static_dir / "styles.css").write_bytes(b"")
    binary_js = b"\x80\xff\x00/* non-utf8 */"
    (static_dir / "app.js").write_bytes(binary_js)

    client = _make_client(tmp_path, monkeypatch, static_dir)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    assert f"/static/styles.css?v={_sha8(b'')}" in resp.text
    assert f"/static/app.js?v={_sha8(binary_js)}" in resp.text


def test_qa_directory_broken_symlink_and_symlink_loop_strip_legacy_query_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-2: Non-file asset paths (dir, broken symlink, symlink loop) degrade cleanly."""
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        '<link rel="stylesheet" href="/static/styles.css?v=27">'
        '<script src="/static/app.js?v=legacy"></script>',
        encoding="utf-8",
    )
    # Directory masquerading as styles.css; broken symlink for app.js
    (static_dir / "styles.css").mkdir()
    (static_dir / "app.js").symlink_to(static_dir / "missing_target.js")

    client = _make_client(tmp_path, monkeypatch, static_dir)
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'href="/static/styles.css"' in resp.text
    assert 'src="/static/app.js"' in resp.text
    assert "?v=" not in resp.text

    # Symlink loop must also return None instead of raising 500
    loop_dir = tmp_path / "loop_static"
    loop_dir.mkdir()
    loop_a = loop_dir / "styles.css"
    loop_b = loop_dir / "loop_b.css"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    assert static_assets_module.get_bundled_css(loop_dir) is None


def test_qa_cache_key_isolates_distinct_paths_and_symlink_retargets_with_same_stat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-3: Identical (mtime_ns, size) across paths or repointed symlinks never collide."""
    static_assets_module.clear_static_asset_cache()

    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    css_a = dir_a / "styles.css"
    css_b = dir_b / "styles.css"
    css_a.write_bytes(b"body{color:#111;}")
    css_b.write_bytes(b"body{color:#999;}")
    st = css_a.stat()
    os.utime(css_b, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert css_a.stat().st_size == css_b.stat().st_size
    assert css_a.stat().st_mtime_ns == css_b.stat().st_mtime_ns

    bundled_a = static_assets_module.get_bundled_css(dir_a)
    bundled_b = static_assets_module.get_bundled_css(dir_b)
    assert bundled_a is not None and bundled_a[1] == _sha8(b"body{color:#111;}")
    assert bundled_b is not None and bundled_b[1] == _sha8(b"body{color:#999;}")

    # Symlink repointing from css_a -> css_b with identical (mtime_ns, size)
    sym_dir = tmp_path / "sym"
    sym_dir.mkdir()
    (sym_dir / "index.html").write_text(
        '<link rel="stylesheet" href="/static/styles.css">',
        encoding="utf-8",
    )
    link_css = sym_dir / "styles.css"
    link_css.symlink_to(css_a)

    client = _make_client(tmp_path, monkeypatch, sym_dir)
    r1 = client.get("/")
    assert f"/static/styles.css?v={_sha8(b'body{color:#111;}')}" in r1.text

    link_css.unlink()
    link_css.symlink_to(css_b)
    r2 = client.get("/")
    assert f"/static/styles.css?v={_sha8(b'body{color:#999;}')}" in r2.text


def test_qa_delete_evicts_cache_and_atomic_replace_updates_hash_without_stale_hit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-4: Deleting an asset evicts its cached digest; recreating with old stat re-hashes."""
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        "<link rel='preload' href='/static/styles.css'>"
        '<link rel="stylesheet" href="/static/styles.css?v=old">'
        "<script src='/static/app.js'></script>",
        encoding="utf-8",
    )
    css_path = static_dir / "styles.css"
    js_path = static_dir / "app.js"
    css_v1 = b"body { margin: 0; }\n"
    js_v1 = b"const a = 1;\n"
    css_path.write_bytes(css_v1)
    js_path.write_bytes(js_v1)
    orig_stat = css_path.stat()

    client = _make_client(tmp_path, monkeypatch, static_dir)
    r1 = client.get("/")
    assert r1.status_code == 200
    assert r1.text.count(f"/static/styles.css?v={_sha8(css_v1)}") == 2
    assert f"src='/static/app.js?v={_sha8(js_v1)}'" in r1.text

    # Delete styles.css -> evicts cache entry
    css_path.unlink()
    r_missing = client.get("/")
    assert r_missing.status_code == 200
    assert r_missing.text.count("/static/styles.css") == 2
    assert "/static/styles.css?v=" not in r_missing.text

    # Recreate with DIFFERENT bytes but IDENTICAL (mtime_ns, size) -> must compute fresh hash
    css_v2 = b"body { margin: 9; }\n"
    assert len(css_v2) == len(css_v1)
    css_path.write_bytes(css_v2)
    os.utime(css_path, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    r2 = client.get("/")
    assert r2.text.count(f"/static/styles.css?v={_sha8(css_v2)}") == 2

    # Atomic os.replace swap on app.js with same size & bumped mtime_ns
    js_v2 = b"const a = 2;\n"
    assert len(js_v2) == len(js_v1)
    js_tmp = static_dir / "app.js.tmp"
    js_tmp.write_bytes(js_v2)
    js_stat = js_path.stat()
    os.utime(js_tmp, ns=(js_stat.st_atime_ns, js_stat.st_mtime_ns + 2_000_000))
    os.replace(js_tmp, js_path)
    r3 = client.get("/")
    assert f"src='/static/app.js?v={_sha8(js_v2)}'" in r3.text

    # Even stale client query strings return 200 + no-cache + latest bytes
    stale_resp = client.get("/static/app.js?v=00000000")
    assert stale_resp.status_code == 200
    assert stale_resp.headers.get("cache-control") == "no-cache"
    assert stale_resp.content == js_v2


def test_qa_concurrent_atomic_updates_and_root_reads_stay_consistent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-5: Interleaved atomic writes and concurrent GET / never 500 or corrupt HTML."""
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        '<link rel="stylesheet" href="/static/styles.css"><script src="/static/app.js"></script>',
        encoding="utf-8",
    )
    (static_dir / "styles.css").write_bytes(b"v0")
    (static_dir / "app.js").write_bytes(b"js0")

    client = _make_client(tmp_path, monkeypatch, static_dir)
    valid_css_hashes = {_sha8(b"v0")}
    payloads = [f"body{{--step:{i};}}".encode() for i in range(1, 12)]
    valid_css_hashes.update(_sha8(p) for p in payloads)

    def writer() -> None:
        base_mtime = (static_dir / "styles.css").stat().st_mtime_ns
        for idx, data in enumerate(payloads, 1):
            tmp_file = static_dir / f"styles.{idx}.tmp"
            tmp_file.write_bytes(data)
            os.utime(tmp_file, ns=(base_mtime, base_mtime + idx * 1_000_000))
            os.replace(tmp_file, static_dir / "styles.css")

    def reader(_i: int) -> tuple[int, str]:
        resp = client.get("/")
        return resp.status_code, resp.text

    with ThreadPoolExecutor(max_workers=6) as pool:
        write_future = pool.submit(writer)
        read_results = list(pool.map(reader, range(24)))
        write_future.result()

    for code, html in read_results:
        assert code == 200
        match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
        assert match is not None
        assert match.group(1) in valid_css_hashes

    final = client.get("/")
    assert f"/static/styles.css?v={_sha8(payloads[-1])}" in final.text


def test_qa_repo_audit_zero_hardcoded_numeric_asset_versions_remain() -> None:
    """GÖDEL-6: No src/ or tests/ file hardcodes sequential /static/{styles.css,app.js}?v=<N>."""
    hardcoded_asset_v = re.compile(r"/static/(?:styles\.css|app\.js)\?v=(?:\d+|\\d|\(\\d)")
    # Allowlist only the explicit legacy-replacement fixture in test_static_cache_busting.py
    # and this test file itself.
    allowlisted = {
        Path("tests/test_static_cache_busting.py"),
        Path("tests/test_qa_static_cache_busting_edge_cases.py"),
    }
    offenders: list[str] = []
    for folder in ("src", "tests"):
        for path in sorted((REPO_ROOT / folder).rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".html", ".css", ".js"}:
                continue
            rel = path.relative_to(REPO_ROOT)
            if rel in allowlisted:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(text.splitlines(), 1):
                if hardcoded_asset_v.search(line):
                    offenders.append(f"{rel}:{lineno}: {line.strip()}")
    assert offenders == [], f"Found hardcoded numeric asset version pins: {offenders}"
