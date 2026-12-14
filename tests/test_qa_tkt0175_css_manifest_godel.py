"""Adversarial QA GÖDEL Check regression tests for TKT-0175 CSS manifest & domain renames."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import app as app_module
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    _assemble_bundle,
    clear_static_asset_cache,
    get_bundled_css,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
CSS_DIR = STATIC_DIR / "css"

_ANY_DIGIT_PREFIX_CSS_RE = re.compile(r"\b\d+-[a-zA-Z0-9_-]+\.css\b")
_GENERIC_CHUNK_CSS_RE = re.compile(
    r"\b[a-zA-Z0-9_-]*(?:styles-part|batch-\d+|step-\d+|panel-\d+)[a-zA-Z0-9_-]*\.css\b"
)


def test_godel_probe1_direct_git_main_tree_byte_parity_and_alphabetical_divergence() -> None:
    """Prove exact 64-char SHA-256 identity against main's git tree & manifest necessity."""
    clear_static_asset_cache()
    bundled = get_bundled_css(STATIC_DIR)
    assert bundled is not None
    head_bytes, head_sha8 = bundled
    head_sha64 = hashlib.sha256(head_bytes).hexdigest()

    assert len(head_bytes) == 346023
    assert head_sha8 == "f99c9a0c"
    assert head_sha64.startswith("f99c9a0c")

    # Alphabetical sorting of semantic filenames MUST diverge from CSS_BUNDLE_ORDER
    # (proves manifest_order actively preserves cascade order rather than matching alpha order).
    alpha_names = sorted(p.name for p in CSS_DIR.iterdir() if p.is_file() and p.suffix == ".css")
    assert tuple(alpha_names) != CSS_BUNDLE_ORDER
    alpha_bytes = b"".join((CSS_DIR / name).read_bytes() for name in alpha_names)
    assert hashlib.sha256(alpha_bytes).hexdigest() != head_sha64

    # Independently reconstruct pre-refactor bundle from git history when available.
    # Before TKT-0175 merges to `main`, `main` holds the numbered CSS files; after merge,
    # baseline commit `072b041` (parent of the TKT-0175 squash commit) holds them.
    baseline_ref: str | None = None
    for candidate in ("072b041", "main"):
        rev_check = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", candidate],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if rev_check.returncode == 0:
            baseline_ref = candidate
            break
    if baseline_ref is None:
        pytest.skip("Neither pre-refactor baseline commit nor `main` git ref is available")

    ls_proc = subprocess.run(
        ["git", "ls-tree", "--name-only", baseline_ref, "src/nostromo_hq/static/css/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    baseline_css_paths = sorted(p for p in ls_proc.stdout.splitlines() if p.endswith(".css"))
    assert len(baseline_css_paths) == len(CSS_BUNDLE_ORDER) == 29

    # If the baseline ref already uses semantic names, apply CSS_BUNDLE_ORDER; otherwise
    # alphabetical order IS the pre-refactor numbered cascade order.
    by_name = {Path(p).name: p for p in baseline_css_paths}
    if set(by_name) == set(CSS_BUNDLE_ORDER):
        ordered_paths = [by_name[name] for name in CSS_BUNDLE_ORDER]
    else:
        ordered_paths = baseline_css_paths

    baseline_chunks: list[bytes] = []
    for rel_path in ordered_paths:
        show_proc = subprocess.run(
            ["git", "show", f"{baseline_ref}:{rel_path}"],
            cwd=REPO_ROOT,
            capture_output=True,
            timeout=15,
            check=True,
        )
        baseline_chunks.append(show_proc.stdout)
    baseline_bytes = b"".join(baseline_chunks)

    assert baseline_bytes == head_bytes
    assert hashlib.sha256(baseline_bytes).hexdigest() == head_sha64


def test_godel_probe2_manifest_traversal_duplicates_dirs_and_dangling_symlinks(
    tmp_path: Path,
) -> None:
    """Adversarial manifest/filesystem inputs must never traverse, duplicate, or crash."""
    clear_static_asset_cache()
    outside = tmp_path / "outside.css"
    outside.write_bytes(b"/*OUTSIDE_SECRET*/\n")

    static_dir = tmp_path / "static"
    css_dir = static_dir / "css"
    css_dir.mkdir(parents=True)
    (css_dir / "tokens-and-header.css").write_bytes(b"/*TOKENS*/\n")
    (css_dir / "quality-chain.css").write_bytes(b"/*QC*/\n")

    # Directory whose name ends with .css (matches a manifest entry!) must be ignored safely
    (css_dir / "layout-and-metrics.css").mkdir()
    # Nested CSS file inside a subdirectory must not be swept into the top-level bundle
    nested = css_dir / "nested"
    nested.mkdir()
    (nested / "hidden.css").write_bytes(b"/*NESTED_SHOULD_NOT_APPEAR*/\n")
    # Dangling/broken symlink bearing a manifest filename must not raise OSError
    os.symlink(tmp_path / "does-not-exist.css", css_dir / "refactor-audit.css")

    adversarial_manifest = (
        "../outside.css",
        "/etc/passwd",
        "nested/hidden.css",
        "layout-and-metrics.css",
        "refactor-audit.css",
        "quality-chain.css",
        "quality-chain.css",  # duplicate entry must concatenate only once
        "tokens-and-header.css",
    )
    res = _assemble_bundle(
        static_dir,
        kind="css",
        subdir_name="css",
        suffix=".css",
        fallback_name="styles.css",
        wrap_iife=False,
        manifest_order=adversarial_manifest,
    )
    assert res is not None
    payload, digest = res
    expected = b"/*QC*/\n/*TOKENS*/\n"
    assert payload == expected
    assert digest == hashlib.sha256(expected).hexdigest()[:8]
    assert b"OUTSIDE_SECRET" not in payload
    assert b"NESTED_SHOULD_NOT_APPEAR" not in payload

    # Symlink-only css/ directory must fall back cleanly to static_dir/styles.css
    sym_only_static = tmp_path / "sym_only_static"
    sym_only_css = sym_only_static / "css"
    sym_only_css.mkdir(parents=True)
    os.symlink(outside, sym_only_css / "tokens-and-header.css")
    (sym_only_static / "styles.css").write_bytes(b"/*CLEAN_FALLBACK*/\n")

    fb = get_bundled_css(sym_only_static)
    assert fb is not None
    assert fb[0] == b"/*CLEAN_FALLBACK*/\n"
    assert b"OUTSIDE_SECRET" not in fb[0]


def test_godel_probe3_cache_eviction_inode_swap_order_swap_and_concurrency(
    tmp_path: Path,
) -> None:
    """Verify stat-cache soundness on deletion, same-size/same-mtime inode swap, & reorder."""
    clear_static_asset_cache()
    static_dir = tmp_path / "static"
    css_dir = static_dir / "css"
    css_dir.mkdir(parents=True)

    f_tokens = css_dir / "tokens-and-header.css"
    f_layout = css_dir / "layout-and-metrics.css"
    f_tokens.write_bytes(b"/*AAAA*/\n")
    f_layout.write_bytes(b"/*BBBB*/\n")

    # 1. Canonical path aliasing produces identical bytes and digest
    r_direct = get_bundled_css(static_dir)
    r_noncanon = get_bundled_css(static_dir / "css" / "..")
    assert r_direct is not None and r_direct == r_noncanon
    assert r_direct[0] == b"/*AAAA*/\n/*BBBB*/\n"

    # 2. Same-size + identical-mtime atomic inode replacement must still bust cache via st_ino
    orig_st = f_tokens.stat()
    replacement = css_dir / ".tokens-swap.tmp"
    replacement.write_bytes(b"/*ZZZZ*/\n")  # exact same 9-byte length
    os.utime(replacement, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
    os.replace(replacement, f_tokens)
    new_st = f_tokens.stat()
    assert new_st.st_size == orig_st.st_size
    assert new_st.st_mtime_ns == orig_st.st_mtime_ns
    if new_st.st_ino != orig_st.st_ino:
        r_swapped = get_bundled_css(static_dir)
        assert r_swapped is not None
        assert r_swapped[0] == b"/*ZZZZ*/\n/*BBBB*/\n"
        assert r_swapped[1] != r_direct[1]

    # 3. Manifest order change invalidates cache because signature tuple preserves order
    r_ab = _assemble_bundle(
        static_dir,
        kind="css",
        subdir_name="css",
        suffix=".css",
        fallback_name="styles.css",
        manifest_order=("tokens-and-header.css", "layout-and-metrics.css"),
    )
    r_ba = _assemble_bundle(
        static_dir,
        kind="css",
        subdir_name="css",
        suffix=".css",
        fallback_name="styles.css",
        manifest_order=("layout-and-metrics.css", "tokens-and-header.css"),
    )
    assert r_ab is not None and r_ba is not None
    assert r_ab[0] == b"/*ZZZZ*/\n/*BBBB*/\n"
    assert r_ba[0] == b"/*BBBB*/\n/*ZZZZ*/\n"
    assert r_ab[1] != r_ba[1]

    # 4. Deleting all files in css/ evicts stale cache -> transitions to fallback then None
    (static_dir / "styles.css").write_bytes(b"/*FALLBACK_AFTER_DELETE*/\n")
    f_tokens.unlink()
    f_layout.unlink()
    r_fb = get_bundled_css(static_dir)
    assert r_fb is not None
    assert r_fb[0] == b"/*FALLBACK_AFTER_DELETE*/\n"

    (static_dir / "styles.css").unlink()
    assert get_bundled_css(static_dir) is None

    # 5. Concurrent reads under cache lock stay deterministic and tear-free
    f_tokens.write_bytes(b"/*CONC_1*/\n")
    f_layout.write_bytes(b"/*CONC_2*/\n")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: get_bundled_css(static_dir), range(24)))
    expected = b"/*CONC_1*/\n/*CONC_2*/\n"
    expected_sha8 = hashlib.sha256(expected).hexdigest()[:8]
    assert all(res == (expected, expected_sha8) for res in results)


def test_godel_probe4_recursive_no_stale_numbered_css_refs_in_tests_and_non_css_src() -> None:
    """Recursively verify zero numbered or generic chunk .css references in tests/ & code."""
    hits: list[str] = []

    for path in sorted((REPO_ROOT / "tests").rglob("*.py")):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _ANY_DIGIT_PREFIX_CSS_RE.search(line) or _GENERIC_CHUNK_CSS_RE.search(line):
                hits.append(f"{path.relative_to(REPO_ROOT)}:{line_no}: {line.strip()}")

    src_root = REPO_ROOT / "src" / "nostromo_hq"
    for ext in ("*.py", "*.js", "*.html"):
        for path in sorted(src_root.rglob(ext)):
            for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if _ANY_DIGIT_PREFIX_CSS_RE.search(line) or _GENERIC_CHUNK_CSS_RE.search(line):
                    hits.append(f"{path.relative_to(REPO_ROOT)}:{line_no}: {line.strip()}")

    assert not hits, f"Stale numbered/generic CSS references found: {hits}"


def test_godel_probe5_http_manifest_delivery_and_empty_degradation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end HTTP check: manifest order hash injection and clean 404/unversioned fallback."""
    clear_static_asset_cache()
    static_dir = tmp_path / "static"
    css_dir = static_dir / "css"
    css_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text(
        '<!doctype html><link rel="stylesheet" href="/static/styles.css">',
        encoding="utf-8",
    )
    # Create manifest files out of alphabetical order plus an unlisted file
    (css_dir / "quality-chain.css").write_bytes(b".qc{order:2}\n")
    (css_dir / "tokens-and-header.css").write_bytes(b":root{--x:1}\n")
    (css_dir / "zzz-extra.css").write_bytes(b".extra{order:3}\n")

    monkeypatch.setattr(app_module, "STATIC_DIR", static_dir)
    app = app_module.create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "workspaces",
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
        )
    )
    client = TestClient(app)

    expected = b":root{--x:1}\n.qc{order:2}\n.extra{order:3}\n"
    expected_sha8 = hashlib.sha256(expected).hexdigest()[:8]

    idx_resp = client.get("/")
    assert idx_resp.status_code == 200
    assert f'/static/styles.css?v={expected_sha8}"' in idx_resp.text

    css_resp = client.get(f"/static/styles.css?v={expected_sha8}")
    assert css_resp.status_code == 200
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert "text/css" in css_resp.headers.get("content-type", "")
    assert css_resp.content == expected

    # Remove all CSS modules with no styles.css fallback -> clean 404 + unversioned index link
    for p in css_dir.iterdir():
        p.unlink()

    css_missing = client.get("/static/styles.css")
    assert css_missing.status_code == 404

    idx_degraded = client.get("/")
    assert idx_degraded.status_code == 200
    assert 'href="/static/styles.css"' in idx_degraded.text
    assert "?v=" not in idx_degraded.text
