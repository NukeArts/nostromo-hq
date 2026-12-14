"""Guardrail tests for semantic JS modules, nested manifest & syntax (TKT-0176 / TKT-0201)."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq import static_assets
from nostromo_hq.app import create_app
from nostromo_hq.static_assets import (
    JS_BUNDLE_ORDER,
    _assemble_bundle,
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
_JS_INCLUDE_DIRECTIVE_RE = re.compile(r"//\s*" + r"@include\b")


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (PATH or Playwright bundled driver)."""
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            for match in sorted(root.rglob("playwright/driver/node")):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def test_js_bundle_order_manifest_bidirectional_parity() -> None:
    """JS_BUNDLE_ORDER and static/js/**/*.js must have exact 1:1 parity with no duplicates."""
    disk_files = sorted(
        p.relative_to(JS_DIR).as_posix()
        for p in JS_DIR.rglob("*.js")
        if p.is_file() and not p.is_symlink()
    )
    assert len(JS_BUNDLE_ORDER) == len(set(JS_BUNDLE_ORDER)), "Duplicate entries in JS_BUNDLE_ORDER"
    assert len(JS_BUNDLE_ORDER) == 73
    assert JS_BUNDLE_ORDER.index("modal-scroll-lock.js") + 1 == JS_BUNDLE_ORDER.index(
        "project-modal.js"
    )
    assert JS_BUNDLE_ORDER.index("audit-modal-shared.js") < JS_BUNDLE_ORDER.index(
        "security-audit-modal.js"
    )
    assert JS_BUNDLE_ORDER.index("audit-modal-shared.js") < JS_BUNDLE_ORDER.index(
        "refactor-audit.js"
    )
    assert JS_BUNDLE_ORDER.index("audit-loop-shared.js") < JS_BUNDLE_ORDER.index(
        "security-audit-loop.js"
    )
    assert JS_BUNDLE_ORDER.index("audit-loop-shared.js") < JS_BUNDLE_ORDER.index(
        "refactor-audit-loop.js"
    )

    manifest_set = set(JS_BUNDLE_ORDER)
    disk_set = set(disk_files)
    missing_from_disk = manifest_set - disk_set
    unlisted_on_disk = disk_set - manifest_set
    assert not missing_from_disk, f"Manifest references missing JS files: {missing_from_disk}"
    assert not unlisted_on_disk, f"JS files on disk missing from manifest: {unlisted_on_disk}"

    # Nested agent-view helper modules must appear directly before agent-view.js in order.
    agent_view_idx = JS_BUNDLE_ORDER.index("agent-view.js")
    assert JS_BUNDLE_ORDER[agent_view_idx - 3 : agent_view_idx + 1] == (
        "agent-view/scaffold.js",
        "agent-view/artifacts.js",
        "agent-view/history.js",
        "agent-view.js",
    )

    # Alphabetical sorting of semantic filenames must diverge from JS_BUNDLE_ORDER,
    # confirming the manifest actively governs module load order.
    assert tuple(disk_files) != JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER[0] == "constants.js"
    assert JS_BUNDLE_ORDER[-1] == "design-studio-events.js"
    assert JS_BUNDLE_ORDER.index("uber-agent-drawer.js") < JS_BUNDLE_ORDER.index(
        "uber-agent-swipe-open.js"
    )
    assert JS_BUNDLE_ORDER.index("security-audit-modal.js") < JS_BUNDLE_ORDER.index(
        "overnight-pool.js"
    )


def test_js_module_naming_hygiene_line_budget_and_no_js_includes() -> None:
    """Every JS module uses kebab-case, respects line budgets, and contains zero JS includes."""
    all_js_files = sorted(JS_DIR.rglob("*.js"))
    assert len(all_js_files) == 73

    for js_path in all_js_files:
        name = js_path.name
        assert not js_path.is_symlink(), f"JS module must not be a symlink: {js_path}"
        assert _LEADING_DIGIT_RE.search(name) is None, f"Leading-digit prefix forbidden: {js_path}"
        assert _GENERIC_CHUNK_RE.search(name) is None, f"Generic chunk name forbidden: {js_path}"
        assert _SEMANTIC_FILENAME_RE.match(name) is not None, (
            f"JS filename must be lowercase semantic kebab-case: {js_path}"
        )
        src = js_path.read_text(encoding="utf-8")
        line_count = len(src.splitlines())
        assert line_count <= 800, f"{js_path.name} exceeded 800-line ceiling ({line_count} lines)"

    # Tighter modularity budgets and explicit top-level contracts for refactored agent-view modules.
    budgets = {
        "agent-view/scaffold.js": (350, "function ensureAgentViewScaffold("),
        "agent-view/artifacts.js": (450, "function renderAgentArtifactsPanel("),
        "agent-view/history.js": (360, "function renderAgentActivityAndHistory("),
        "agent-view.js": (550, "function renderAgentView("),
    }
    for rel_path, (max_lines, expected_decl) in budgets.items():
        text = (JS_DIR / rel_path).read_text(encoding="utf-8")
        lines = len(text.splitlines())
        assert lines <= max_lines, f"{rel_path} exceeded {max_lines}-line budget ({lines} lines)"
        assert expected_decl in text, f"Missing {expected_decl} in {rel_path}"

    # Zero JS include directives anywhere under src/ or tests/ (HTML partials remain allowed).
    include_hits: list[str] = []
    for root in (REPO_ROOT / "src", REPO_ROOT / "tests"):
        for ext in ("*.js", "*.py"):
            for path in sorted(root.rglob(ext)):
                text = path.read_text(encoding="utf-8")
                if _JS_INCLUDE_DIRECTIVE_RE.search(text):
                    include_hits.append(str(path.relative_to(REPO_ROOT)))
    assert not include_hits, f"Forbidden JS include directives found: {include_hits}"

    # Removed preprocessor helpers must not remain in static_assets.py.
    for removed_symbol in (
        "_JS_INCLUDE_RE",
        "_collect_js_include_files",
        "_expand_js_includes",
    ):
        assert not hasattr(static_assets, removed_symbol), (
            f"Deprecated JS include helper still present: {removed_symbol}"
        )


def test_all_js_modules_and_assembled_bundle_pass_standalone_node_check() -> None:
    """Every static/js/**/*.js module and the assembled bundle parse cleanly via node --check."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected local Node.js runtime for JS syntax validation"

    all_js_files = sorted(JS_DIR.rglob("*.js"))
    assert len(all_js_files) == 73
    for js_path in all_js_files:
        proc = subprocess.run(
            [node_bin, "--check", str(js_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, (
            f"Standalone syntax error in {js_path.relative_to(REPO_ROOT)}:\n{proc.stderr}"
        )

    clear_static_asset_cache()
    bundled = get_bundled_js(STATIC_DIR)
    assert bundled is not None
    payload, _ = bundled
    with tempfile.NamedTemporaryFile(suffix=".js", delete=False) as tf:
        tf.write(payload)
        bundle_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [node_bin, "--check", str(bundle_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"Assembled app.js syntax error:\n{proc.stderr}"
    finally:
        bundle_path.unlink(missing_ok=True)


def test_js_bundle_content_hash_and_http_delivery() -> None:
    """Assembled /static/app.js matches SHA-256 content hash, IIFE wrapper, and no-cache header."""
    clear_static_asset_cache()
    bundled = get_bundled_js(STATIC_DIR)
    assert bundled is not None
    payload, digest = bundled

    expected_sha64 = hashlib.sha256(payload).hexdigest()
    assert len(digest) == 8
    assert expected_sha64.startswith(digest)
    assert payload.startswith(b'(() => {\n  "use strict";\n\n')
    assert payload.endswith(b"})();\n")

    rendered_html = render_index_html(STATIC_DIR)
    assert f"/static/app.js?v={digest}" in rendered_html

    client = TestClient(create_app())
    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert js_resp.content == payload
    assert hashlib.sha256(js_resp.content).hexdigest() == expected_sha64

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert f"/static/app.js?v={digest}" in index_resp.text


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

    # Alphabetical: constants.js < overnight-pool.js < security-audit-modal.js
    # Manifest:     constants.js -> security-audit-modal.js -> overnight-pool.js
    (js_dir / "overnight-pool.js").write_bytes(b"/*3:overnight*/\n")
    (js_dir / "security-audit-modal.js").write_bytes(b"/*2:security*/\n")
    (js_dir / "constants.js").write_bytes(b"/*1:config*/\n")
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


def test_tmp_path_nested_manifest_stat_cache_and_traversal_rejection(tmp_path: Path) -> None:
    """Nested JS modules respect manifest order, bust stat cache on edit, and block traversal."""
    clear_static_asset_cache()
    outside = tmp_path / "secret.js"
    outside.write_text("const SECRET = 1;\n", encoding="utf-8")

    static_dir = tmp_path / "static"
    js_dir = static_dir / "js"
    nested_dir = js_dir / "agent-view"
    nested_dir.mkdir(parents=True)

    scaffold_file = nested_dir / "scaffold.js"
    artifacts_file = nested_dir / "artifacts.js"
    history_file = nested_dir / "history.js"
    main_file = js_dir / "agent-view.js"

    scaffold_file.write_text("/*1:scaffold-v1*/\n", encoding="utf-8")
    artifacts_file.write_text("/*2:artifacts*/\n", encoding="utf-8")
    history_file.write_text("/*3:history*/\n", encoding="utf-8")
    main_file.write_text("/*4:main*/\n", encoding="utf-8")

    res1 = get_bundled_js(static_dir)
    assert res1 is not None
    expected1 = (
        b'(() => {\n  "use strict";\n\n'
        b"/*1:scaffold-v1*/\n/*2:artifacts*/\n/*3:history*/\n/*4:main*/\n"
        b"})();\n"
    )
    assert res1[0] == expected1

    # Mutate nested module (content + mtime) without touching agent-view.js -> cache busts.
    scaffold_file.write_text("/*1:scaffold-v2-updated*/\n", encoding="utf-8")
    st = scaffold_file.stat()
    os.utime(scaffold_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    res2 = get_bundled_js(static_dir)
    assert res2 is not None
    assert b"/*1:scaffold-v2-updated*/\n" in res2[0]
    assert res2[1] != res1[1]

    # Deleting a nested file evicts stale cache entry cleanly.
    history_file.unlink()
    res3 = get_bundled_js(static_dir)
    assert res3 is not None
    assert b"/*3:history*/" not in res3[0]
    assert res3[1] != res2[1]

    # Adversarial manifest traversal entries must be strictly rejected and never leak outside.js.
    adversarial_manifest = (
        "../secret.js",
        "../../secret.js",
        "agent-view/../../secret.js",
        "/etc/passwd",
        "agent-view\\..\\..\\secret.js",
        "agent-view/scaffold.js",
        "agent-view.js",
    )
    res4 = _assemble_bundle(
        static_dir,
        kind="js",
        subdir_name="js",
        suffix=".js",
        fallback_name="app.js",
        wrap_iife=True,
        manifest_order=adversarial_manifest,
        allow_nested=True,
    )
    assert res4 is not None
    assert b"SECRET" not in res4[0]
    assert b"/*1:scaffold-v2-updated*/\n/*4:main*/\n/*2:artifacts*/\n" in res4[0]


def test_tmp_path_symlink_escape_rejection_and_fallback(tmp_path: Path) -> None:
    """Symlinked top-level files, nested files, nested dirs, and js/ dirs are all rejected."""
    clear_static_asset_cache()
    outside_secret = tmp_path / "outside.js"
    outside_secret.write_bytes(b"const SECRET_ESCAPE = true;\n")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "scaffold.js").write_bytes(b"const DIR_SYMLINK_SECRET = true;\n")

    static_dir = tmp_path / "static"
    js_dir = static_dir / "js"
    nested_dir = js_dir / "sub"
    nested_dir.mkdir(parents=True)
    (js_dir / "project-modal.js").write_bytes(b"const SAFE = true;\n")
    # Top-level manifest-named symlink pointing outside static_dir must be excluded
    os.symlink(outside_secret, js_dir / "constants.js")
    # Unlisted symlink pointing inside static_dir must also be excluded
    os.symlink(js_dir / "project-modal.js", js_dir / "alias.js")
    # Nested symlinked file inside regular subdir must be excluded
    os.symlink(outside_secret, nested_dir / "evil.js")
    # Symlinked intermediate directory matching manifest path must be excluded
    os.symlink(outside_dir, js_dir / "agent-view")

    result = get_bundled_js(static_dir)
    assert result is not None
    payload, _ = result
    assert payload == b'(() => {\n  "use strict";\n\nconst SAFE = true;\n})();\n'
    assert b"SECRET_ESCAPE" not in payload
    assert b"DIR_SYMLINK_SECRET" not in payload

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


def test_config_state_split_into_focused_modules_in_order() -> None:
    """TKT-0208: config-state.js is split into constants/state/dom-refs/tooltips."""
    js_dir = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "js"
    assert not (js_dir / "config-state.js").exists()
    head = JS_BUNDLE_ORDER[:5]
    assert head == ("constants.js", "state.js", "dom-refs.js", "tooltips.js", "dom-utils.js")
    for name in head:
        path = js_dir / name
        assert path.is_file()
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 800
