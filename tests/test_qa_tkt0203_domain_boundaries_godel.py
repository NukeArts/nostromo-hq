"""GÖDEL Check adversarial regression tests for TKT-0203 single-domain JS/CSS split."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq import app as app_module
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    clear_static_asset_cache,
    get_bundled_css,
    get_bundled_js,
    read_bundled_css,
    read_bundled_js,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"
CSS_DIR = STATIC_DIR / "css"

_TOP_LEVEL_DECL_RE = re.compile(
    r"^  (?:async\s+)?(?:function\s+([A-Za-z_$][A-Za-z0-9_$]*)"
    r"|(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*))\b",
    re.MULTILINE,
)

_REMOVED_GRAB_BAG_FILENAMES: tuple[str, ...] = (
    "activity-timeline-and-design-entry.css",
    "agent-artifacts-and-markdown.css",
    "containers-and-boss-tickets.css",
    "crew-friction-and-agent-strip.css",
    "design-studio-finalize-and-mobile.css",
    "draggable-modals-and-charts.css",
    "events-and-theme.js",
    "hardware-thermals-and-archive.css",
    "layout-and-metrics.css",
    "lightbox-docs-and-workloads.css",
    "pipeline-and-workflow-graph.css",
    "project-docs-and-uber-helpers.js",
    "prose-clamping-and-workloads.css",
    "standalone-agents-and-services.css",
    "tokens-and-header.css",
    "tooltips-and-dom.js",
    "workspaces-and-telemetry.css",
)


def _find_node_binary() -> str:
    """Locate a local Node.js runtime (PATH or Playwright bundled driver)."""
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        REPO_ROOT / ".venv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            for match in sorted(root.rglob("playwright/driver/node")):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    raise AssertionError("Expected local Node.js runtime for GÖDEL Check JS boot probe")


def _lex_css_structure(text: str) -> tuple[int, int, bool, str | None]:
    """Tokenize CSS comments, strings, and braces; return (depth, min_depth, in_comment, in_str)."""
    i = 0
    length = len(text)
    depth = 0
    min_depth = 0
    in_comment = False
    in_str: str | None = None
    while i < length:
        ch = text[i]
        if in_comment:
            if ch == "*" and i + 1 < length and text[i + 1] == "/":
                in_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "*":
            in_comment = True
            i += 2
            continue
        if ch in ('"', "'"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < min_depth:
                min_depth = depth
        i += 1
    return depth, min_depth, in_comment, in_str


def _strip_css_comments(text: str) -> str:
    """Strip CSS block comments while preserving quoted string literals."""
    out: list[str] = []
    i = 0
    length = len(text)
    in_comment = False
    in_str: str | None = None
    while i < length:
        ch = text[i]
        if in_comment:
            if ch == "*" and i + 1 < length and text[i + 1] == "/":
                in_comment = False
                i += 2
                continue
            if ch == "\n":
                out.append("\n")
            i += 1
            continue
        if in_str is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < length:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "*":
            in_comment = True
            i += 2
            continue
        if ch in ('"', "'"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def test_godel_probe1_css_lexer_seam_integrity_and_no_comment_or_brace_bleed() -> None:
    """All 53 CSS modules pass tokenized brace/comment checks, trailing LF, and zero BOM."""
    # Adversarial self-check: prove our lexer catches defects naive .count("{")==.count("}") misses.
    assert _lex_css_structure("} .broken {")[1] == -1
    assert _lex_css_structure("/* unclosed comment")[2] is True
    assert _lex_css_structure('.icon::before { content: "{"; }') == (0, 0, False, None)

    for name in CSS_BUNDLE_ORDER:
        path = CSS_DIR / name
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM forbidden in CSS module: {name}"
        assert raw.endswith(b"\n"), (
            f"CSS module {name} must end with trailing LF to avoid seam fusion in b''.join()"
        )
        text = raw.decode("utf-8")
        depth, min_depth, in_comment, in_str = _lex_css_structure(text)
        assert not in_comment, f"Unclosed block comment bleeds out of CSS module: {name}"
        assert in_str is None, f"Unclosed string literal bleeds out of CSS module: {name}"
        assert min_depth >= 0, f"Negative brace depth (stray closing brace) in CSS module: {name}"
        assert depth == 0, f"Unclosed CSS block (final depth={depth}) in module: {name}"


def test_godel_probe2_assembled_app_js_v8_boot_tdz_and_cross_module_runtime() -> None:
    """Assembled app.js has zero duplicate top-level decls, zero ASI seams, and boots in V8."""
    # 1. Duplicate top-level declaration & BOM & ASI seam audit across all 66 JS modules
    by_symbol: dict[str, list[str]] = defaultdict(list)
    for name in JS_BUNDLE_ORDER:
        raw = (JS_DIR / name).read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM forbidden in JS module: {name}"
        assert raw.endswith(b"\n"), f"JS module {name} missing trailing newline"
        text = raw.decode("utf-8")
        for match in _TOP_LEVEL_DECL_RE.finditer(text):
            sym = match.group(1) or match.group(2)
            assert sym is not None
            by_symbol[sym].append(name)

    duplicates = {sym: files for sym, files in by_symbol.items() if len(files) > 1}
    assert not duplicates, f"Duplicate top-level JS declarations across bundle: {duplicates}"

    for prev_name, next_name in zip(JS_BUNDLE_ORDER, JS_BUNDLE_ORDER[1:], strict=False):
        next_stripped = (JS_DIR / next_name).read_text(encoding="utf-8").lstrip()
        if next_stripped:
            assert next_stripped[0] not in "([`+-", (
                f"Potential JS ASI seam hazard between {prev_name} and {next_name}: "
                f"{next_stripped[:30]!r}"
            )

    # 2. Boot assembled app.js in real V8 via Node vm.runInContext and invoke re-homed functions
    node_bin = _find_node_binary()
    bundle = read_bundled_js(STATIC_DIR)
    assert bundle.endswith("})();\n")
    instrumented = (
        bundle[: -len("})();\n")]
        + """
  globalThis.__QA_TKT0203__ = {
    types: {
      ensureDarkTooltipElement: typeof ensureDarkTooltipElement,
      clearNode: typeof clearNode,
      formatHumanEnumLabel: typeof formatHumanEnumLabel,
      normalizeDirtyFiles: typeof normalizeDirtyFiles,
      renderUnifiedDiffLines: typeof renderUnifiedDiffLines,
      buildWorkspaceDirtyPanel: typeof buildWorkspaceDirtyPanel,
      renderWorkspaces: typeof renderWorkspaces,
      syncSelectOptions: typeof syncSelectOptions,
      renderOverviewTelemetryKpis: typeof renderOverviewTelemetryKpis,
      renderBossWorkflowGraph: typeof renderBossWorkflowGraph,
      renderBossFrictionTokens: typeof renderBossFrictionTokens,
      extractMergeConflictFallbackFromContext: typeof extractMergeConflictFallbackFromContext,
      buildActiveCrewSlotCard: typeof buildActiveCrewSlotCard,
      renderOverviewActiveCrews: typeof renderOverviewActiveCrews,
      computeAutopilotViewModel: typeof computeAutopilotViewModel,
      renderAutopilotControls: typeof renderAutopilotControls,
      initDraggableResizableModals: typeof initDraggableResizableModals,
      bindEvents: typeof bindEvents,
      applyHqTheme: typeof applyHqTheme,
      bindThemeTextSizeAndLightboxEvents: typeof bindThemeTextSizeAndLightboxEvents,
      renderProjectModalDocs: typeof renderProjectModalDocs,
      cleanProjectDocMarkdown: typeof cleanProjectDocMarkdown,
      deriveUberChatTitle: typeof deriveUberChatTitle,
      renderActivityTimeline: typeof renderActivityTimeline,
      getDesignPresetById: typeof getDesignPresetById,
      formatDesignModeLabel: typeof formatDesignModeLabel,
      openDesignStudioModal: typeof openDesignStudioModal,
    },
    cleanMd: cleanProjectDocMarkdown(
      "<!-- AUTO:VER -->\\nSee [CHANGELOG.md](CHANGELOG.md) and [docs](https://example.com)"
    ),
    humanEnum: formatHumanEnumLabel("qa_in_progress"),
    autopilotState: computeAutopilotViewModel({
      enabled: true,
      paused: false,
      sweep_running: false,
    }).stateKey,
    presetFound: Boolean(getDesignPresetById(DS_MOOD_PRESETS[0].id)),
    modeLabel: formatDesignModeLabel("pragmatic"),
    dirtyNormalized: normalizeDirtyFiles({ dirty_files: [{ path: "a.py", status: "M" }] }),
  };
})();
"""
    )

    harness = r"""
const vm = require("vm");
const fs = require("fs");
const code = fs.readFileSync(0, "utf8");

function makeClassList() {
  const s = new Set();
  return {
    add: (...c) => c.forEach((x) => s.add(x)),
    remove: (...c) => c.forEach((x) => s.delete(x)),
    toggle: (c, f) => {
      const on = f === undefined ? !s.has(c) : Boolean(f);
      if (on) s.add(c); else s.delete(c);
      return on;
    },
    contains: (c) => s.has(c),
  };
}
function makeEl(tag = "div", id = "") {
  const attrs = new Map();
  const children = [];
  return {
    id,
    tagName: String(tag).toUpperCase(),
    className: "",
    classList: makeClassList(),
    style: { setProperty() {}, removeProperty() {} },
    dataset: {},
    children,
    childNodes: children,
    options: [],
    textContent: "",
    innerHTML: "",
    value: "",
    disabled: false,
    checked: false,
    scrollTop: 0,
    scrollLeft: 0,
    scrollHeight: 0,
    clientHeight: 0,
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(c) { children.push(c); return c; },
    replaceChildren(...nodes) { children.length = 0; children.push(...nodes); },
    remove() {},
    addEventListener() {},
    removeEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    focus() {},
    blur() {},
    getBoundingClientRect() {
      return { top: 0, left: 0, right: 100, bottom: 20, width: 100, height: 20 };
    },
    get firstChild() { return children[0] || null; },
    removeChild(c) {
      const idx = children.indexOf(c);
      if (idx >= 0) children.splice(idx, 1);
      return c;
    },
  };
}

const byId = new Map();
const listeners = new Map();
const doc = {
  readyState: "loading",
  documentElement: makeEl("html"),
  head: makeEl("head"),
  body: makeEl("body"),
  activeElement: null,
  getElementById: (id) => {
    if (!byId.has(id)) byId.set(id, makeEl("div", id));
    return byId.get(id);
  },
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: (t) => makeEl(t),
  createElementNS: (_ns, t) => makeEl(t),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => makeEl("fragment"),
  addEventListener: (ev, fn) => {
    if (!listeners.has(ev)) listeners.set(ev, []);
    listeners.get(ev).push(fn);
  },
  removeEventListener: () => {},
};
const store = new Map();
const win = {
  document: doc,
  location: {
    hash: "",
    pathname: "/",
    search: "",
    origin: "http://localhost:8000",
    href: "http://localhost:8000/",
  },
  history: { state: null, pushState() {}, replaceState() {}, back() {} },
  localStorage: {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  },
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  navigator: { clipboard: { writeText: async () => {} }, userAgent: "node-qa" },
  innerWidth: 1280,
  innerHeight: 800,
  scrollX: 0,
  scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  addEventListener: () => {},
  removeEventListener: () => {},
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: () => 1,
  cancelAnimationFrame: () => {},
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => "" }),
  EventSource: class { addEventListener() {} close() {} },
  ResizeObserver: class { observe() {} disconnect() {} },
  IntersectionObserver: class { observe() {} disconnect() {} },
  MutationObserver: class { observe() {} disconnect() {} },
  AbortController: global.AbortController,
  URL: global.URL,
  URLSearchParams: global.URLSearchParams,
  CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } },
  Event: class { constructor(t) { this.type = t; } },
  HTMLElement: class {},
  Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
  console,
  Date, Math, JSON, Number, String, Boolean, Array, Object, Set, Map, RegExp,
  Error, TypeError, Promise,
  parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent,
};
win.window = win;
win.self = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(code, ctx, { filename: "app.js", timeout: 5000 });
for (const fn of (listeners.get("DOMContentLoaded") || [])) {
  fn({ type: "DOMContentLoaded" });
}
console.log(JSON.stringify(win.__QA_TKT0203__));
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=instrumented,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Assembled app.js boot failed:\n{proc.stderr}"
    payload = json.loads(proc.stdout)
    for fn_name, fn_type in payload["types"].items():
        assert fn_type == "function", f"Re-homed symbol {fn_name} not callable at runtime"
    assert payload["cleanMd"] == "See `CHANGELOG.md` and [docs](https://example.com)"
    assert payload["humanEnum"] == "QA In Progress"
    assert payload["autopilotState"] == "active"
    assert payload["presetFound"] is True
    assert payload["modeLabel"] == "Pragmatic · Dark"
    assert len(payload["dirtyNormalized"]) == 1
    assert payload["dirtyNormalized"][0]["path"] == "a.py"


def test_godel_probe3_relocated_css_rules_cascade_preservation_and_http_parity(
    tmp_path: Path,
) -> None:
    """Relocated CSS rules have zero later cascade overrides and HTTP serves exact bundle hashes."""
    # 1. Verify cascade order for workloads-resources after responsive-breakpoints
    assert CSS_BUNDLE_ORDER.index("workloads.css") < CSS_BUNDLE_ORDER.index(
        "responsive-breakpoints.css"
    )
    assert CSS_BUNDLE_ORDER.index("responsive-breakpoints.css") < CSS_BUNDLE_ORDER.index(
        "workloads-resources.css"
    )

    css_no_comments = _strip_css_comments(read_bundled_css(STATIC_DIR))

    # 2. Relocated `.overview-workloads-list.is-resources-mode` must not be overridden later
    res_rule_idx = css_no_comments.find(".overview-workloads-list.is-resources-mode")
    assert res_rule_idx != -1
    after_res_rule = css_no_comments[
        res_rule_idx + len(".overview-workloads-list.is-resources-mode") :
    ]
    assert ".overview-workloads-list" not in after_res_rule, (
        "Later rule targets .overview-workloads-list after relocated .is-resources-mode rule"
    )
    assert ".workloads-list" not in after_res_rule, (
        "Later rule targets .workloads-list after relocated .is-resources-mode rule"
    )

    # 3. Relocated `@media (max-width: 640px) { .per-core-grid }` must follow base and stay final
    per_core_matches = [m.start() for m in re.finditer(r"\.per-core-grid\b", css_no_comments)]
    assert len(per_core_matches) == 2, (
        f"Expected 2 .per-core-grid rules (base + 640px media), got {len(per_core_matches)}"
    )
    second_ctx = css_no_comments[max(0, per_core_matches[1] - 60) : per_core_matches[1] + 80]
    assert "@media (max-width: 640px)" in second_ctx
    assert "grid-template-columns: repeat(3, minmax(0, 1fr))" in second_ctx

    # 4. Live FastAPI delivery parity: /, /static/styles.css, /static/app.js
    clear_static_asset_cache()
    js_bundle = get_bundled_js(STATIC_DIR)
    css_bundle = get_bundled_css(STATIC_DIR)
    assert js_bundle is not None and css_bundle is not None
    expected_js_bytes, expected_js_hash = js_bundle
    expected_css_bytes, expected_css_hash = css_bundle

    app = app_module.create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "workspaces",
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
        )
    )
    with TestClient(app) as client:
        html_resp = client.get("/")
        assert html_resp.status_code == 200
        assert f"/static/styles.css?v={expected_css_hash}" in html_resp.text
        assert f"/static/app.js?v={expected_js_hash}" in html_resp.text

        css_resp = client.get(f"/static/styles.css?v={expected_css_hash}")
        assert css_resp.status_code == 200
        assert css_resp.content == expected_css_bytes

        js_resp = client.get(f"/static/app.js?v={expected_js_hash}")
        assert js_resp.status_code == 200
        assert js_resp.content == expected_js_bytes


def test_godel_probe4_zero_stale_removed_filenames_and_line_budget_across_all_modules() -> None:
    """No stale references to the 17 removed files remain and every JS/CSS module is <= 800 LOC."""
    # 1. Line budget across ALL 66 JS and 53 CSS modules
    for name in JS_BUNDLE_ORDER:
        line_count = len((JS_DIR / name).read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"JS module exceeds 800-line budget: {name} ({line_count} lines)"
    for name in CSS_BUNDLE_ORDER:
        line_count = len((CSS_DIR / name).read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"CSS module exceeds 800-line budget: {name} ({line_count} lines)"

    # 2. Stale filename scan across src/ and tests/
    exempt_relpaths = {
        "tests/test_tkt0203_domain_boundaries.py",
        "tests/test_qa_tkt0203_domain_boundaries_godel.py",
    }
    stale_hits: list[tuple[str, str]] = []
    for base_dir in (REPO_ROOT / "src", REPO_ROOT / "tests"):
        for path in sorted(base_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel in exempt_relpaths:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for removed_name in _REMOVED_GRAB_BAG_FILENAMES:
                if removed_name in content:
                    stale_hits.append((rel, removed_name))

    assert not stale_hits, f"Stale references to removed grab-bag modules found: {stale_hits}"
