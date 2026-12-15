"""GÖDEL Check adversarial boundary probes for TKT-0203 module alignment."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    STANDALONE_CSS_MODULES,
    STANDALONE_JS_MODULES,
    read_bundled_js,
)
from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"
CSS_DIR = STATIC_DIR / "css"
FAKE_DOM_JS = REPO_ROOT / "tests" / "_fake_dom.js"


def _scan_css_structure(text: str) -> tuple[int, int, bool, str | None]:
    """Scan CSS text for brace balance, unclosed block comments, and unclosed strings."""
    i = 0
    n = len(text)
    depth = 0
    min_depth = 0
    in_comment = False
    in_string: str | None = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_comment:
            if ch == "*" and nxt == "/":
                in_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_string is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_string:
                in_string = None
            i += 1
            continue
        if ch == "/" and nxt == "*":
            in_comment = True
            i += 2
            continue
        if ch in ('"', "'"):
            in_string = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < min_depth:
                min_depth = depth
        i += 1
    return depth, min_depth, in_comment, in_string


def test_godel_each_css_module_is_structurally_self_contained() -> None:
    """Every split CSS file must have balanced braces, closed comments/strings, and clean EOLs.

    A mechanical line-range splitter can preserve byte-identical bundle output even while
    slicing right through an @media block or multi-line comment. Checking each module
    individually closes that blind spot.
    """
    issues: list[str] = []
    for name in CSS_BUNDLE_ORDER:
        raw = (CSS_DIR / name).read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            issues.append(f"{name}: UTF-8 BOM")
        if b"\r\n" in raw:
            issues.append(f"{name}: CRLF line endings")
        if not raw.endswith(b"\n"):
            issues.append(f"{name}: missing trailing newline")
        text = raw.decode("utf-8")
        depth, min_depth, in_comment, in_string = _scan_css_structure(text)
        if in_comment:
            issues.append(f"{name}: unclosed /* comment")
        if in_string is not None:
            issues.append(f"{name}: unclosed string ({in_string})")
        if depth != 0 or min_depth < 0:
            issues.append(f"{name}: unbalanced braces (depth={depth}, min_depth={min_depth})")
    assert issues == [], f"CSS self-containment violations: {issues}"


def test_godel_each_js_module_parses_standalone_and_concatenates_safely() -> None:
    """Every split JS file must parse standalone under strict mode and end with LF.

    Because static_assets.py concatenates module bytes with zero separator, a missing
    trailing newline on a file ending in a // comment or non-semicolon line would fuse
    into the first line of the next module.
    """
    byte_issues: list[str] = []
    for name in JS_BUNDLE_ORDER:
        raw = (JS_DIR / name).read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            byte_issues.append(f"{name}: UTF-8 BOM")
        if b"\r\n" in raw:
            byte_issues.append(f"{name}: CRLF line endings")
        if not raw.endswith(b"\n"):
            byte_issues.append(f"{name}: missing trailing newline")
    assert byte_issues == [], f"JS raw byte hygiene violations: {byte_issues}"

    node = find_node_binary()
    script = """
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const files = JSON.parse(process.argv[1]);
const base = process.argv[2];
const failures = [];
for (const rel of files) {
  const src = fs.readFileSync(path.join(base, rel), "utf8");
  try {
    new vm.Script('(() => {\\n  "use strict";\\n' + src + '\\n})();\\n', { filename: rel });
  } catch (err) {
    failures.push({ file: rel, error: String(err.message) });
  }
}
process.stdout.write(JSON.stringify(failures));
"""
    proc = subprocess.run(
        [str(node), "-e", script, json.dumps(list(JS_BUNDLE_ORDER)), str(JS_DIR)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    failures = json.loads(proc.stdout)
    assert failures == [], f"JS modules failed standalone strict-mode parse: {failures}"


def test_godel_reordered_js_declarations_boot_and_resolve_without_tdz(tmp_path: Path) -> None:
    """Assembled JS bundle boots cleanly in fake DOM and re-homed functions are callable."""
    bundle_path = tmp_path / "app.js"
    bundle_path.write_text(read_bundled_js(STATIC_DIR), encoding="utf-8")

    node = find_node_binary()
    exposed = [
        "renderOverviewActiveCrews",
        "renderAutopilotControls",
        "applyHqTheme",
        "bindThemeTextSizeAndLightboxEvents",
        "buildTicketsBaseUrl",
        "openTicketInTracker",
        "cleanProjectDocMarkdown",
        "renderProjectModalDocs",
        "renderOverviewTelemetryKpis",
        "normalizeDirtyFiles",
        "showDarkTooltip",
        "renderBossFrictionTokens",
        "getDesignPresetById",
    ]
    script = """
const fakeDom = require(process.argv[1]);
const appJsPath = process.argv[2];
const exposedNames = JSON.parse(process.argv[3]);
const env = fakeDom.createBrowserEnv();
const ctx = fakeDom.loadAppJs(
  env,
  async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => "" }),
  { appJsPath, expose: exposedNames },
);
const types = {};
for (const name of exposedNames) {
  types[name] = typeof ctx[name];
}
const cleanedMd = ctx.cleanProjectDocMarkdown("# Title\\n<!-- hidden -->\\nBody");
const baseUrl = ctx.buildTicketsBaseUrl();
const dirty = ctx.normalizeDirtyFiles({
  dirty_files: [
    { path: "src/a.py", status: "M" },
    { path: "docs/b.md", status: "??" },
  ],
});
process.stdout.write(JSON.stringify({ types, cleanedMd, baseUrl, dirtyCount: dirty.length }));
"""
    proc = subprocess.run(
        [str(node), "-e", script, str(FAKE_DOM_JS), str(bundle_path), json.dumps(exposed)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    result = json.loads(proc.stdout)
    for name in exposed:
        assert result["types"][name] == "function", f"{name} resolved as {result['types'][name]}"
    assert "hidden" not in result["cleanedMd"]
    assert "Body" in result["cleanedMd"]
    assert result["baseUrl"].startswith(("http://", "https://"))
    assert result["dirtyCount"] == 2


def test_godel_manifest_bijection_and_cascade_ordering_invariants() -> None:
    """Manifests must be duplicate-free bijections with critical cascade anchors preserved."""
    assert len(CSS_BUNDLE_ORDER) == len(set(CSS_BUNDLE_ORDER))
    assert len(JS_BUNDLE_ORDER) == len(set(JS_BUNDLE_ORDER))

    css_disk = sorted(p.name for p in CSS_DIR.glob("*.css") if p.name not in STANDALONE_CSS_MODULES)
    js_disk = sorted(
        p.relative_to(JS_DIR).as_posix()
        for p in JS_DIR.rglob("*.js")
        if p.relative_to(JS_DIR).as_posix() not in STANDALONE_JS_MODULES
    )
    assert sorted(CSS_BUNDLE_ORDER) == css_disk
    assert sorted(JS_BUNDLE_ORDER) == js_disk

    # Critical CSS cascade anchors: tokens first, and workloads split around responsive-breakpoints.
    assert CSS_BUNDLE_ORDER[0] == "tokens.css"
    css_idx = {name: i for i, name in enumerate(CSS_BUNDLE_ORDER)}
    assert (
        css_idx["workloads.css"]
        < css_idx["responsive-breakpoints.css"]
        < css_idx["workloads-resources.css"]
        < css_idx["workloads-resources-autofit.css"]
    )

    # Critical JS bootstrap prefix: constants -> state -> dom-refs -> tooltips.
    assert JS_BUNDLE_ORDER[:4] == (
        "constants.js",
        "state.js",
        "dom-refs.js",
        "tooltips.js",
    )
