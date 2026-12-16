"""Guardrail & edge-case tests for semantic CSS modules and CSS_BUNDLE_ORDER (TKT-0175)."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import DashboardSettings, create_app
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    STANDALONE_CSS_MODULES,
    clear_static_asset_cache,
    get_bundled_css,
    render_index_html,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
CSS_DIR = STATIC_DIR / "css"

_LEADING_DIGIT_RE = re.compile(r"^\d+-")
_GENERIC_CHUNK_RE = re.compile(r"(?:styles-part|batch-\d+|step-\d+|panel-\d+)")
_SEMANTIC_FILENAME_RE = re.compile(r"^[a-z][a-z0-9-]*\.css$")
_STALE_NUMBERED_CSS_RE = re.compile(r"\b\d{2}-[a-zA-Z0-9_-]+\.css\b")


def test_css_bundle_order_manifest_bidirectional_parity() -> None:
    """CSS_BUNDLE_ORDER and static/css/*.css must have exact 1:1 parity with no duplicates."""
    disk_files = sorted(
        p.name
        for p in CSS_DIR.iterdir()
        if p.is_file() and p.suffix == ".css" and p.name not in STANDALONE_CSS_MODULES
    )
    assert len(CSS_BUNDLE_ORDER) == len(set(CSS_BUNDLE_ORDER)), (
        "Duplicate entries in CSS_BUNDLE_ORDER"
    )
    assert len(CSS_BUNDLE_ORDER) == 78
    assert CSS_BUNDLE_ORDER.index("audit-loop-shared.css") < CSS_BUNDLE_ORDER.index(
        "security-audit-loop.css"
    )
    assert CSS_BUNDLE_ORDER.index("audit-loop-shared.css") < CSS_BUNDLE_ORDER.index(
        "refactor-audit.css"
    )

    manifest_set = set(CSS_BUNDLE_ORDER)
    disk_set = set(disk_files)
    missing_from_disk = manifest_set - disk_set
    unlisted_on_disk = disk_set - manifest_set
    assert not missing_from_disk, f"Manifest references missing CSS files: {missing_from_disk}"
    assert not unlisted_on_disk, f"CSS files on disk missing from manifest: {unlisted_on_disk}"


def test_css_module_naming_hygiene_and_line_budget() -> None:
    """Every CSS module uses semantic kebab-case naming and stays within <= 800 lines."""
    for name in CSS_BUNDLE_ORDER:
        assert _LEADING_DIGIT_RE.search(name) is None, f"Leading-digit prefix forbidden: {name}"
        assert _GENERIC_CHUNK_RE.search(name) is None, f"Generic chunk name forbidden: {name}"
        assert _SEMANTIC_FILENAME_RE.match(name) is not None, (
            f"CSS filename must be lowercase semantic kebab-case: {name}"
        )

        css_path = CSS_DIR / name
        assert not css_path.is_symlink(), f"CSS module must not be a symlink: {name}"
        line_count = len(css_path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{name} exceeded 800-line ceiling ({line_count} lines)"


def test_css_bundle_exact_byte_and_sha256_parity_and_http_delivery() -> None:
    """Assembled /static/styles.css matches exact pre-refactor bytes and SHA-256 hash."""
    clear_static_asset_cache()
    bundled = get_bundled_css(STATIC_DIR)
    assert bundled is not None
    payload, digest = bundled

    expected_concat = b"".join((CSS_DIR / name).read_bytes() for name in CSS_BUNDLE_ORDER)
    expected_sha8 = hashlib.sha256(expected_concat).hexdigest()[:8]
    assert payload == expected_concat
    assert digest == expected_sha8

    rendered_html = render_index_html(STATIC_DIR)
    assert f"/static/styles.css?v={expected_sha8}" in rendered_html

    client = TestClient(create_app(DashboardSettings(allow_insecure_bind=True)))
    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert css_resp.content == expected_concat
    assert hashlib.sha256(css_resp.content).hexdigest()[:8] == expected_sha8

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert f"/static/styles.css?v={expected_sha8}" in index_resp.text


def test_no_stale_numbered_css_references_in_tests() -> None:
    """Zero test files should reference legacy numbered CSS filenames."""
    tests_dir = REPO_ROOT / "tests"
    stale_hits: list[str] = []
    for path in sorted(tests_dir.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            match = _STALE_NUMBERED_CSS_RE.search(line)
            if match:
                stale_hits.append(f"{path.name}:{line_no}: {match.group(0)}")
    assert not stale_hits, f"Stale numbered CSS references found in tests/: {stale_hits}"


def test_tmp_path_manifest_ordering_missing_subset_and_unlisted_tail(tmp_path: Path) -> None:
    """Manifest order beats alphabetical order; missing entries skip; unlisted files sort last."""
    clear_static_asset_cache()
    css_dir = tmp_path / "css"
    css_dir.mkdir()

    # Pick names where alphabetical order differs from CSS_BUNDLE_ORDER:
    # Alphabetical: agent-artifacts... < layout-and-metrics... < tokens-and-header...
    # Manifest:     tokens-and-header... -> layout-and-metrics... -> agent-artifacts...
    (css_dir / "agent-artifacts.css").write_bytes(b"/*3:artifacts*/\n")
    (css_dir / "base-controls.css").write_bytes(b"/*2:layout*/\n")
    (css_dir / "tokens.css").write_bytes(b"/*1:tokens*/\n")
    # Extra unlisted files must appear after manifest entries in deterministic sorted order
    (css_dir / "z-custom.css").write_bytes(b"/*5:z*/\n")
    (css_dir / "a-custom.css").write_bytes(b"/*4:a*/\n")
    # Non-.css file must be ignored
    (css_dir / "README.txt").write_bytes(b"ignore me")

    result = get_bundled_css(tmp_path)
    assert result is not None
    payload, digest = result
    expected = b"/*1:tokens*/\n/*2:layout*/\n/*3:artifacts*/\n/*4:a*/\n/*5:z*/\n"
    assert payload == expected
    assert digest == hashlib.sha256(expected).hexdigest()[:8]


def test_tmp_path_symlink_escape_rejection_and_fallback(tmp_path: Path) -> None:
    """Symlinked CSS files (including manifest-named escapes) and css/ dirs are rejected."""
    clear_static_asset_cache()
    outside_secret = tmp_path / "outside.css"
    outside_secret.write_bytes(b"/*SECRET_ESCAPE*/\n")

    static_dir = tmp_path / "static"
    css_dir = static_dir / "css"
    css_dir.mkdir(parents=True)
    (css_dir / "base-controls.css").write_bytes(b"/*SAFE*/\n")
    # Manifest-named symlink pointing outside static_dir must be excluded
    os.symlink(outside_secret, css_dir / "tokens.css")
    # Unlisted symlink pointing inside static_dir must also be excluded
    os.symlink(css_dir / "base-controls.css", css_dir / "alias.css")

    result = get_bundled_css(static_dir)
    assert result is not None
    payload, _ = result
    assert payload == b"/*SAFE*/\n"
    assert b"SECRET_ESCAPE" not in payload

    # Symlinked css/ directory must be ignored and fall back to styles.css
    static_sym = tmp_path / "static_sym"
    static_sym.mkdir()
    os.symlink(css_dir, static_sym / "css")
    (static_sym / "styles.css").write_bytes(b"/*FALLBACK*/\n")

    fallback_res = get_bundled_css(static_sym)
    assert fallback_res is not None
    assert fallback_res[0] == b"/*FALLBACK*/\n"

    # Empty css/ with no styles.css returns None
    static_empty = tmp_path / "static_empty"
    (static_empty / "css").mkdir(parents=True)
    assert get_bundled_css(static_empty) is None


def test_tmp_path_stat_cache_invalidation_on_change(tmp_path: Path) -> None:
    """Stat-keyed cache refreshes when a CSS file changes size/mtime or a new module is added."""
    clear_static_asset_cache()
    css_dir = tmp_path / "css"
    css_dir.mkdir()
    tokens_file = css_dir / "tokens.css"
    tokens_file.write_bytes(b"/*v1*/\n")

    res1 = get_bundled_css(tmp_path)
    assert res1 is not None
    assert res1[0] == b"/*v1*/\n"

    # Mutate content (size + mtime)
    tokens_file.write_bytes(b"/*v2-updated*/\n")
    st = tokens_file.stat()
    os.utime(tokens_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    res2 = get_bundled_css(tmp_path)
    assert res2 is not None
    assert res2[0] == b"/*v2-updated*/\n"
    assert res2[1] != res1[1]

    # Add a second manifest file and ensure cache updates in manifest order
    (css_dir / "quality-chain.css").write_bytes(b"/*qc*/\n")
    res3 = get_bundled_css(tmp_path)
    assert res3 is not None
    assert res3[0] == b"/*v2-updated*/\n/*qc*/\n"
    assert res3[1] != res2[1]
