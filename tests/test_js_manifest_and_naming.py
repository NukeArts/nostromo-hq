"""Guardrail & edge-case tests for semantic JS modules and JS_BUNDLE_ORDER (TKT-0176)."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.static_assets import (
    JS_BUNDLE_ORDER,
    clear_static_asset_cache,
    get_bundled_js,
    render_index_html,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"

_LEADING_DIGIT_RE = re.compile(r"^\d+[a-z]?-")
_GENERIC_CHUNK_RE = re.compile(r"(?:-part|batch-\d+|step-\d+)\.js$")
_SEMANTIC_FILENAME_RE = re.compile(r"^[a-z][a-z0-9-]*\.js$")
_NUMBERED_JS_REF_RE = re.compile(r"\b\d+[a-z]?-[a-zA-Z0-9_-]+\.js\b")
_SYNTHETIC_TMP_JS_FIXTURES = frozenset({"01-safe.js", "02-link.js", "01-a.js"})

_EXPECTED_BUNDLE_BYTES = 1229284
_EXPECTED_BUNDLE_SHA8 = "114b079b"
_EXPECTED_BUNDLE_SHA64 = "114b079b5ee59f0ed0499acb8af2e9d0248b4738e314b089de9fd25a39abe587"


def test_js_bundle_order_manifest_bidirectional_parity() -> None:
    """JS_BUNDLE_ORDER and static/js/*.js must have exact 1:1 parity with no duplicates."""
    disk_files = sorted(p.name for p in JS_DIR.iterdir() if p.is_file() and p.suffix == ".js")
    assert len(JS_BUNDLE_ORDER) == len(set(JS_BUNDLE_ORDER)), "Duplicate entries in JS_BUNDLE_ORDER"
    assert len(JS_BUNDLE_ORDER) == 53

    manifest_set = set(JS_BUNDLE_ORDER)
    disk_set = set(disk_files)
    missing_from_disk = manifest_set - disk_set
    unlisted_on_disk = disk_set - manifest_set
    assert not missing_from_disk, f"Manifest references missing JS files: {missing_from_disk}"
    assert not unlisted_on_disk, f"JS files on disk missing from manifest: {unlisted_on_disk}"

    # Alphabetical sorting of semantic filenames must diverge from JS_BUNDLE_ORDER,
    # confirming the manifest actively governs module load order.
    assert tuple(disk_files) != JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER[0] == "config-state.js"
    assert JS_BUNDLE_ORDER[-1] == "design-studio-events.js"
    assert JS_BUNDLE_ORDER.index("uber-agent-drawer.js") < JS_BUNDLE_ORDER.index(
        "uber-agent-swipe-open.js"
    )
    assert JS_BUNDLE_ORDER.index("security-audit-modal.js") < JS_BUNDLE_ORDER.index(
        "overnight-pool.js"
    )


def test_js_module_naming_hygiene_and_line_budget() -> None:
    """Every JS module (top-level and nested includes) uses kebab-case and <= 800 lines."""
    all_js_files = sorted(JS_DIR.rglob("*.js"))
    assert len(all_js_files) == 56  # 53 top-level + 3 agent-view includes

    for js_path in all_js_files:
        name = js_path.name
        assert not js_path.is_symlink(), f"JS module must not be a symlink: {js_path}"
        assert _LEADING_DIGIT_RE.search(name) is None, f"Leading-digit prefix forbidden: {js_path}"
        assert _GENERIC_CHUNK_RE.search(name) is None, f"Generic chunk name forbidden: {js_path}"
        assert _SEMANTIC_FILENAME_RE.match(name) is not None, (
            f"JS filename must be lowercase semantic kebab-case: {js_path}"
        )
        line_count = len(js_path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{js_path.name} exceeded 800-line ceiling ({line_count} lines)"

    agent_view_dir = JS_DIR / "agent-view"
    assert sorted(p.name for p in agent_view_dir.iterdir() if p.is_file()) == [
        "artifacts.js",
        "history.js",
        "scaffold.js",
    ]
    agent_view_src = (JS_DIR / "agent-view.js").read_text(encoding="utf-8")
    for rel in ("scaffold.js", "artifacts.js", "history.js"):
        assert f"// @include js/agent-view/{rel}" in agent_view_src


def test_js_bundle_exact_byte_and_sha256_parity_and_http_delivery() -> None:
    """Assembled /static/app.js matches exact pre-refactor bytes and SHA-256 digest."""
    clear_static_asset_cache()
    bundled = get_bundled_js(STATIC_DIR)
    assert bundled is not None
    payload, digest = bundled

    assert len(payload) == _EXPECTED_BUNDLE_BYTES
    assert digest == _EXPECTED_BUNDLE_SHA8
    assert hashlib.sha256(payload).hexdigest() == _EXPECTED_BUNDLE_SHA64
    assert payload.startswith(b'(() => {\n  "use strict";\n\n')
    assert payload.endswith(b"})();\n")

    rendered_html = render_index_html(STATIC_DIR)
    assert f"/static/app.js?v={_EXPECTED_BUNDLE_SHA8}" in rendered_html

    client = TestClient(create_app())
    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert len(js_resp.content) == _EXPECTED_BUNDLE_BYTES
    assert hashlib.sha256(js_resp.content).hexdigest() == _EXPECTED_BUNDLE_SHA64

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert f"/static/app.js?v={_EXPECTED_BUNDLE_SHA8}" in index_resp.text


def test_no_stale_numbered_repo_js_references_in_src_or_tests() -> None:
    """Zero repo JS references in src/ or tests/ should use legacy numbered filenames."""
    stale_hits: list[str] = []
    for root in (REPO_ROOT / "src", REPO_ROOT / "tests"):
        for path in sorted(root.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for line_no, line in enumerate(text.splitlines(), start=1):
                for match in _NUMBERED_JS_REF_RE.finditer(line):
                    token = match.group(0)
                    if token not in _SYNTHETIC_TMP_JS_FIXTURES:
                        stale_hits.append(f"{path.relative_to(REPO_ROOT)}:{line_no}: {token}")
    assert not stale_hits, f"Stale numbered JS references found: {stale_hits}"


def test_tmp_path_manifest_ordering_missing_subset_and_unlisted_tail(tmp_path: Path) -> None:
    """Manifest order beats alphabetical order; missing entries skip; unlisted files sort last."""
    clear_static_asset_cache()
    js_dir = tmp_path / "js"
    js_dir.mkdir()

    # Alphabetical: config-state.js < overnight-pool.js < security-audit-modal.js
    # Manifest:     config-state.js -> security-audit-modal.js -> overnight-pool.js
    (js_dir / "overnight-pool.js").write_bytes(b"/*3:overnight*/\n")
    (js_dir / "security-audit-modal.js").write_bytes(b"/*2:security*/\n")
    (js_dir / "config-state.js").write_bytes(b"/*1:config*/\n")
    # Extra unlisted files must appear after manifest entries in deterministic sorted order
    (js_dir / "z-custom.js").write_bytes(b"/*5:z*/\n")
    (js_dir / "a-custom.js").write_bytes(b"/*4:a*/\n")
    # Non-.js file must be ignored
    (js_dir / "README.txt").write_bytes(b"ignore me")

    result = get_bundled_js(tmp_path)
    assert result is not None
    payload, digest = result
    expected = (
        b'(() => {\n  "use strict";\n\n'
        b"/*1:config*/\n/*2:security*/\n/*3:overnight*/\n/*4:a*/\n/*5:z*/\n"
        b"})();\n"
    )
    assert payload == expected
    assert digest == hashlib.sha256(expected).hexdigest()[:8]


def test_tmp_path_js_include_expansion_stat_cache_and_traversal(tmp_path: Path) -> None:
    """// @include expands nested files, invalidates cache on mutation, and blocks traversal."""
    clear_static_asset_cache()
    static_dir = tmp_path / "static"
    js_dir = static_dir / "js"
    nested_dir = js_dir / "agent-view"
    nested_dir.mkdir(parents=True)

    include_file = nested_dir / "scaffold.js"
    include_file.write_text("const PART = 'v1';\n", encoding="utf-8")
    main_file = js_dir / "agent-view.js"
    main_file.write_text("// header\n// @include js/agent-view/scaffold.js\n", encoding="utf-8")

    res1 = get_bundled_js(static_dir)
    assert res1 is not None
    assert b"const PART = 'v1';\n" in res1[0]
    assert b"@include" not in res1[0]

    # Mutate nested include (content + mtime) without touching agent-view.js
    include_file.write_text("const PART = 'v2-updated';\n", encoding="utf-8")
    st = include_file.stat()
    os.utime(include_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    res2 = get_bundled_js(static_dir)
    assert res2 is not None
    assert b"const PART = 'v2-updated';\n" in res2[0]
    assert res2[1] != res1[1]

    # Missing nested include causes stat signature failure -> returns None
    main_file.write_text("// @include js/agent-view/missing.js\n", encoding="utf-8")
    st_main = main_file.stat()
    os.utime(main_file, ns=(st_main.st_atime_ns, st_main.st_mtime_ns + 1_000_000))
    assert get_bundled_js(static_dir) is None

    # Path traversal include escaping static_dir must raise FileNotFoundError
    outside = tmp_path / "secret.js"
    outside.write_text("const SECRET = 1;\n", encoding="utf-8")
    main_file.write_text("// @include ../secret.js\n", encoding="utf-8")
    st_main2 = main_file.stat()
    os.utime(main_file, ns=(st_main2.st_atime_ns, st_main2.st_mtime_ns + 2_000_000))
    with pytest.raises(FileNotFoundError, match="Missing JS include"):
        get_bundled_js(static_dir)


def test_tmp_path_symlink_escape_rejection_and_fallback(tmp_path: Path) -> None:
    """Symlinked JS files (including manifest-named escapes) and js/ dirs are rejected."""
    clear_static_asset_cache()
    outside_secret = tmp_path / "outside.js"
    outside_secret.write_bytes(b"const SECRET_ESCAPE = true;\n")

    static_dir = tmp_path / "static"
    js_dir = static_dir / "js"
    js_dir.mkdir(parents=True)
    (js_dir / "project-modal.js").write_bytes(b"const SAFE = true;\n")
    # Manifest-named symlink pointing outside static_dir must be excluded
    os.symlink(outside_secret, js_dir / "config-state.js")
    # Unlisted symlink pointing inside static_dir must also be excluded
    os.symlink(js_dir / "project-modal.js", js_dir / "alias.js")

    result = get_bundled_js(static_dir)
    assert result is not None
    payload, _ = result
    assert payload == b'(() => {\n  "use strict";\n\nconst SAFE = true;\n})();\n'
    assert b"SECRET_ESCAPE" not in payload

    # Symlinked js/ directory must be ignored and fall back to app.js
    static_sym = tmp_path / "static_sym"
    static_sym.mkdir()
    os.symlink(js_dir, static_sym / "js")
    (static_sym / "app.js").write_bytes(b"// FALLBACK\n")

    fallback_res = get_bundled_js(static_sym)
    assert fallback_res is not None
    assert fallback_res[0] == b"// FALLBACK\n"

    # Empty js/ with no app.js returns None
    static_empty = tmp_path / "static_empty"
    (static_empty / "js").mkdir(parents=True)
    assert get_bundled_js(static_empty) is None
