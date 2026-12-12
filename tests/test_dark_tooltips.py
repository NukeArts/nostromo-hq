"""Deterministic tests for dark-mode custom tooltips (TKT-0015)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import DashboardSettings, create_app


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )


def _find_node_binary() -> str:
    """Locate a local Node.js runtime (system PATH or Playwright's bundled driver)."""
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n){re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    match = pattern.search(css)
    assert match is not None, f"CSS rule {selector!r} not found"
    return match.group(1)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(hex_fg: str, hex_bg: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(hex_fg))
    l2 = _relative_luminance(_hex_to_rgb(hex_bg))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class _TooltipHtmlAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.title_attr_elements: list[tuple[str, dict[str, str | None]]] = []
        self.in_head_title = False
        self.head_title_text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "title":
            self.in_head_title = True
        if "title" in attr_map:
            self.title_attr_elements.append((tag, attr_map))
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if attr_map.get("id"):
            self.elements_by_id[str(attr_map["id"])] = (tag, attr_map)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_head_title = False

    def handle_data(self, data: str) -> None:
        if self.in_head_title:
            self.head_title_text += data


def _run_app_vm_probe(js: str, body_js: str) -> dict[str, object]:
    """Run app.js inside a deterministic Node VM harness and parse JSON output."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    href: "",
    target: "",
    rel: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    _rect: { top: 120, left: 200, bottom: 150, right: 360, width: 160, height: 30 },
    _focusVisible: true,
    _matchesMode: "normal",
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    get childNodes() { return this.children; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      child.isConnected = false;
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        child.isConnected = true;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
      if (k === "tabindex") this.tabIndex = Number(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "tabindex") this.tabIndex = -1;
    },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() { return null; },
    matches(sel) {
      if (this._matchesMode === "throw") {
        throw new Error("Unsupported selector");
      }
      if (sel === ":focus-visible") {
        return Boolean(this._focusVisible);
      }
      return false;
    },
    getBoundingClientRect() { return this._rect; },
  };
  return node;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") || id.endsWith("-toggle")
      ? "button"
      : id === "refresh-interval" || id.startsWith("filter-")
      ? "select"
      : "div";
    const el = createElementMock(tag, id);
    if (id === "refresh-interval") el.value = "15";
    byId.set(id, el);
  }
  return byId.get(id);
}

const docListeners = new Map();
const winListeners = new Map();
const bodyEl = createElementMock("body");

const tabButtons = ["overview", "boss", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.className = "tab-btn";
  btn.dataset.tab = tab;
  if (tab !== "overview") {
    const badge = getOrCreateById(`tab-status-${tab}`);
    btn.appendChild(badge);
  }
  byId.set(btn.id, btn);
  bodyEl.appendChild(btn);
  return btn;
});

const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) { return getOrCreateById(id); },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return tabButtons;
    return [];
  },
  createElement(tag) { return createElementMock(tag); },
  createElementNS(_ns, tag) { return createElementMock(tag); },
  createDocumentFragment() {
    const f = createElementMock("#frag");
    f.nodeType = 11;
    return f;
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  addEventListener(type, fn, capture) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push({ fn, capture: Boolean(capture) });
  },
  dispatch(type, evt) {
    for (const entry of docListeners.get(type) || []) entry.fn(evt);
  },
};

const tooltipNode = getOrCreateById("nostromo-tooltip");
tooltipNode.className = "nostromo-tooltip hidden";
tooltipNode.setAttribute("role", "tooltip");
tooltipNode._rect = { top: 0, left: 0, bottom: 32, right: 180, width: 180, height: 32 };
bodyEl.appendChild(tooltipNode);

// Pre-seed static header tooltip triggers matching index.html
const liveToggle = getOrCreateById("live-refresh-toggle");
liveToggle.setAttribute("aria-pressed", "true");
liveToggle.setAttribute("aria-label", "Pause auto-refresh");
liveToggle.setAttribute("data-tooltip", "Pause auto-refresh");
const refreshInterval = getOrCreateById("refresh-interval");
refreshInterval.setAttribute("aria-label", "Auto-refresh interval");
refreshInterval.setAttribute("data-tooltip", "Auto-refresh interval");
const refreshBtn = getOrCreateById("refresh-btn");
refreshBtn.setAttribute("aria-label", "Refresh dashboard");
refreshBtn.setAttribute("data-tooltip", "Refresh dashboard (R)");
refreshBtn.setAttribute("aria-keyshortcuts", "r");

function walkElements(node, out = []) {
  if (!node || node.nodeType !== 1) return out;
  out.push(node);
  for (const child of node.children || []) walkElements(child, out);
  return out;
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "setActiveTab('overview', { updateHash: false }); bindEvents(); applyAutoRefreshSchedule(); " +
  "globalThis.__hq = { state, els, renderFooter, renderMetrics, renderWorkspaces, " +
  "renderTelemetry, renderWorkloads, renderAgentView, renderMarkdownToFragment, " +
  "syncLiveRefreshUi, toggleLiveRefresh, setActiveTab, setCustomTooltip, showDarkTooltip, " +
  "hideDarkTooltip, positionDarkTooltip, clearNode, handleGlobalKeydown };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: { replaceState() {} },
  addEventListener(type, fn, capture) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push({ fn, capture: Boolean(capture) });
  },
  dispatch(type, evt) {
    for (const entry of winListeners.get(type) || []) entry.fn(evt);
  },
  setInterval() { return 1; },
  clearInterval() {},
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  URL, URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise, decodeURIComponent,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);
"""
    proc = subprocess.run(
        [node_bin, "-e", preamble + "\n" + body_js],
        input=js,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_static_html_zero_native_titles_portal_and_v13_cache_hygiene(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-4, AC-7: Zero HTML title attrs, single portal & ?v=25 cache parity."""
    client = _make_client(tmp_path)

    root = client.get("/")
    assert root.status_code == 200
    assert root.headers.get("cache-control") == "no-cache"
    html = root.text

    for stale in range(1, 14):
        assert re.search(rf"\?v={stale}(?!\d)", html) is None, f"Stale ?v={stale} in index.html"

    parser = _TooltipHtmlAuditParser()
    parser.feed(html)

    # Document <title> in <head> stays untouched
    assert parser.head_title_text.strip() == "nostromo-hq — Local Operational Dashboard"

    # Zero native HTML title="..." attributes anywhere in index.html
    assert parser.title_attr_elements == [], (
        f"Native HTML title attributes found: {parser.title_attr_elements}"
    )

    # Asset version parity (?v=25) + no-cache headers
    assert parser.stylesheets == ["/static/styles.css?v=25"]
    assert parser.scripts == ["/static/app.js?v=25"]
    for versioned, bare in (
        ("/static/styles.css?v=25", "/static/styles.css"),
        ("/static/app.js?v=25", "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        b_resp = client.get(bare)
        assert v_resp.status_code == 200
        assert b_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == b_resp.content

    # Single shared tooltip portal (#nostromo-tooltip) and no competing #app-tooltip
    assert "nostromo-tooltip" in parser.elements_by_id
    assert "app-tooltip" not in parser.elements_by_id
    tip_tag, tip_attrs = parser.elements_by_id["nostromo-tooltip"]
    assert tip_tag == "div"
    assert tip_attrs.get("role") == "tooltip"
    assert set((tip_attrs.get("class") or "").split()) == {"nostromo-tooltip", "hidden"}

    # All 3 header controls migrated cleanly with accessible names intact
    _, toggle_attrs = parser.elements_by_id["live-refresh-toggle"]
    assert toggle_attrs.get("data-tooltip") == "Pause auto-refresh"
    assert toggle_attrs.get("aria-label") == "Pause auto-refresh"
    assert toggle_attrs.get("aria-pressed") == "true"
    assert "title" not in toggle_attrs

    _, interval_attrs = parser.elements_by_id["refresh-interval"]
    assert interval_attrs.get("data-tooltip") == "Auto-refresh interval"
    assert interval_attrs.get("aria-label") == "Auto-refresh interval"
    assert "title" not in interval_attrs

    _, refresh_attrs = parser.elements_by_id["refresh-btn"]
    assert refresh_attrs.get("data-tooltip") == "Refresh dashboard (R)"
    assert refresh_attrs.get("aria-label") == "Refresh dashboard"
    assert refresh_attrs.get("aria-keyshortcuts") == "r"
    assert "title" not in refresh_attrs


def test_css_dark_tooltip_tokens_wcag_aa_contrast_motion_and_balance(tmp_path: Path) -> None:
    """AC-2, AC-5, AC-6: Dark tokens, WCAG AA/AAA contrast, reduced motion & zero CLS."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css?v=25").text

    assert css.count("{") == css.count("}")

    tip_block = _extract_css_rule_block(css, ".nostromo-tooltip")
    for required in (
        "position: fixed;",
        "z-index: 1200;",
        "pointer-events: none;",
        "max-width: min(320px, calc(100vw - 24px));",
        "display: -webkit-box;",
        "-webkit-box-orient: vertical;",
        "-webkit-line-clamp: 3;",
        "overflow: hidden;",
        "background-color: var(--bg-panel);",
        "border: 1px solid var(--border-strong);",
        "border-radius: var(--radius-sm);",
        "color: var(--text-primary);",
        "font-family: var(--font-sans);",
        "white-space: pre-line;",
        "overflow-wrap: anywhere;",
        "box-shadow:",
        "animation: nostromoTooltipIn 90ms ease-out;",
    ):
        assert required in tip_block, f"Missing {required!r} in .nostromo-tooltip"

    # Entrance animation must be opacity-only (never transform, avoiding rect distortion)
    kf_match = re.search(r"@keyframes\s+nostromoTooltipIn\s*\{(.*?)\n\}", css, re.DOTALL)
    assert kf_match is not None
    assert "opacity: 0;" in kf_match.group(1)
    assert "opacity: 1;" in kf_match.group(1)
    assert "transform" not in kf_match.group(1)

    # Reduced-motion media query disables tooltip animation
    rm_match = re.search(
        r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{(.*?)\n\}", css, re.DOTALL
    )
    assert rm_match is not None
    assert ".nostromo-tooltip" in rm_match.group(1)
    assert "animation: none;" in rm_match.group(1)

    # Focus-visible ring + subtle footer uptime affordance
    assert "[data-tooltip]:focus-visible" in css
    footer_tip_block = _extract_css_rule_block(css, "#footer-host-uptime[data-tooltip]")
    assert "underline dotted var(--border-strong)" in footer_tip_block
    assert "cursor: help;" in footer_tip_block

    # Parse actual hex colors from :root and confirm WCAG AA/AAA contrast
    root_block = _extract_css_rule_block(css, ":root")
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_block))
    tip_contrast = _contrast_ratio(tokens["--text-primary"], tokens["--bg-panel"])
    assert tip_contrast >= 15.0, f"Expected >= 15:1 tooltip contrast, got {tip_contrast:.2f}"
    for surface in ("--bg-canvas", "--bg-panel", "--bg-card"):
        ring_contrast = _contrast_ratio(tokens["--accent"], tokens[surface])
        assert ring_contrast >= 7.0, (
            f"Expected >= 7:1 focus ring on {surface}, got {ring_contrast:.2f}"
        )


def test_app_js_zero_native_title_writes_and_unsafe_html_sinks(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-7, AC-8: Syntax check, zero .title writes, zero HTML sinks & zero ?v=12."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text

    # Node syntax check on app.js
    node_bin = _find_node_binary()
    app_js_path = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/app.js"
    proc = subprocess.run(
        [node_bin, "--check", str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed: {proc.stderr}"

    # Zero native title assignments anywhere in app.js
    assert re.search(r"\.title\s*=", js) is None, "Found native .title = assignment in app.js"
    assert re.search(r"""setAttribute\(\s*["']title["']""", js) is None, (
        "Found setAttribute('title', ...) in app.js"
    )

    # Zero unsafe HTML sinks
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js, f"Unsafe sink {forbidden!r} found in app.js"

    # Existing helper names preserved for TKT-0016 / TKT-0024 compatibility
    for helper in (
        "ensureDarkTooltipElement",
        "hideDarkTooltip",
        "positionDarkTooltip",
        "showDarkTooltip",
        "findTooltipTrigger",
        "setCustomTooltip",
        "initDarkTooltipController",
        "clearNode",
        "handleGlobalKeydown",
    ):
        assert f"function {helper}(" in js, f"Missing preserved helper {helper}"

    # Zero stale ?v=12 references in src/ or tests/
    repo_root = Path(__file__).resolve().parents[1]
    for folder in ("src", "tests"):
        for path in (repo_root / folder).rglob("*"):
            if path.is_file() and path.suffix in {".py", ".html", ".js", ".css"}:
                content = path.read_text(encoding="utf-8", errors="ignore")
                if path.name == "test_dark_tooltips.py":
                    continue
                assert "?v=12" not in content, f"Stale ?v=12 found in {path}"


def test_runtime_all_migrated_sites_zero_native_titles_and_accessibility_contracts(
    tmp_path: Path,
) -> None:
    """AC-1, AC-4: All 14 migrated sites render via data-tooltip with 0 [title] nodes in DOM."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text

    body_js = r"""
const hq = sandbox.__hq;

// 1. Footer with uptime_source present -> data-tooltip + tabindex="0"
hq.renderFooter({
  git_commit: "15c450e",
  metrics: { uptime_seconds: 90061, uptime_source: "/proc/uptime" },
});
const footerWithSource = {
  tooltip: byId.get("footer-host-uptime").getAttribute("data-tooltip"),
  tabindex: byId.get("footer-host-uptime").getAttribute("tabindex"),
  title: byId.get("footer-host-uptime").getAttribute("title"),
};

// 2. Metrics with cgroup path
hq.renderMetrics({
  status: "ok",
  error: null,
  cpu: { load_1m: 0.4, load_5m: 0.5, load_15m: 0.6, core_count: 8, used_percent: 5.0 },
  memory: { total_bytes: 16e9, used_bytes: 8e9, available_bytes: 8e9, used_percent: 50.0 },
  disk: { mount: "/", total_bytes: 100e9, used_bytes: 40e9, free_bytes: 60e9, used_percent: 40.0 },
  cgroup: {
    available: true,
    path: "/sys/fs/cgroup/user.slice",
    memory_current_bytes: 1e9,
    memory_max_bytes: 4e9,
    memory_high_bytes: 3e9,
    memory_used_percent: 25.0,
    cpu_max_cores: 4.0,
    pids_current: 12,
    pids_max: 256,
  },
});

// 3. Workspaces with branch + commit subject
hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 1,
  dirty_projects: 0,
  projects: [{
    name: "nostromo-hq",
    is_git_repo: true,
    branch: "task/TKT-0015-replace-native-browser-title-tooltips-wi",
    dirty: false,
    dirty_files_count: 0,
    last_commit: {
      sha: "15c450e1234567",
      subject: "Add sleek dark-mode tooltips across all views",
      author: "agent",
      timestamp: "2026-12-10T01:00:00Z",
    },
    agent_board_files: [],
  }],
});

// 4. Telemetry with clickable roleBtn
hq.renderTelemetry({
  status: "ok",
  error: null,
  total_runs: 1,
  runs: [{
    ts: "2026-12-10T01:10:00Z",
    project: "nostromo-hq",
    role: "dev",
    status: "pass",
    notes: "Migrated [app.js](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/app.js)",
  }],
  filters: { projects: ["nostromo-hq"], roles: ["dev"], statuses: ["pass"] },
});

// 5. Workloads with process command box + container nameBadge
hq.renderWorkloads({
  status: "ok",
  error: null,
  total_active: 2,
  processes: [{
    category: "pytest",
    pid: 4242,
    elapsed_seconds: 12,
    cpu_percent: 24.5,
    mem_percent: 1.8,
    command: "uv run pytest -q tests/test_dark_tooltips.py",
  }],
  containers: [{
    id: "abcdef1234567890",
    state: "running",
    status: "Up 4m",
    names: ["nostromo-worker-alpha"],
    image: "localhost/nostromo:latest",
    created: "2026-12-10",
  }],
});

// 6. Agent view with live running status + markdown file link chip
hq.renderAgentView({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  is_running: true,
  active_ticket_key: "TKT-0015",
  active_stage: "DEV",
  active_cycle: 1,
  running_count: 1,
  active_processes: [{
    category: "pytest",
    pid: 9001,
    elapsed_seconds: 30,
    cpu_percent: 12.0,
    mem_percent: 2.1,
    command: "uv run pytest",
  }],
  active_containers: [],
  latest_status: "pass",
  total_runs: 1,
  success_rate_percent: 100.0,
  runs: [],
  artifacts: [{
    project: "nostromo-hq",
    filename: "DEV_HANDOFF.md",
    exists: true,
    size_bytes: 120,
    updated_at: "2026-12-10T01:12:00Z",
    preview: "Edited [styles.css](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/styles.css)",
    screenshots: [],
  }],
});

// Gather all rendered DOM nodes across every panel/container
const roots = [
  bodyEl,
  byId.get("live-refresh-toggle"),
  byId.get("refresh-interval"),
  byId.get("refresh-btn"),
  byId.get("footer-host-uptime"),
  byId.get("metrics-body"),
  byId.get("workspaces-body"),
  byId.get("telemetry-table-body"),
  byId.get("workloads-list"),
  byId.get("panel-tab-dev"),
  byId.get("tab-status-dev"),
];
const allNodes = [];
const seen = new Set();
for (const r of roots) {
  for (const n of walkElements(r)) {
    if (!seen.has(n)) {
      seen.add(n);
      allNodes.push(n);
    }
  }
}

const nativeTitleNodes = allNodes.filter((n) => n.hasAttribute("title") || Boolean(n.title));
const cgTitle = allNodes.find(
  (n) => n.className.includes("metric-card-title") && n.textContent === "Cgroup v2 Limits"
);
const branchBadge = allNodes.find(
  (n) => n.textContent === "task/TKT-0015-replace-native-browser-title-tooltips-wi"
);
const subjectSpan = allNodes.find((n) => n.className.includes("commit-subject-text"));
const roleBtn = allNodes.find((n) => n.tagName === "BUTTON" && n.className.includes("badge-link"));
const workloadBox = allNodes.find((n) => n.className.includes("workload-cmd-btn"));
const containerBadge = allNodes.find(
  (n) =>
    n.className.includes("workload-row-meta") &&
    n.textContent.includes("nostromo-worker-alpha")
);
const fileChip = allNodes.find((n) => n.className.includes("md-file-link"));
const tabBadge = byId.get("tab-status-dev");
const tabBadgeTooltipWhileLive = tabBadge ? tabBadge.getAttribute("data-tooltip") : null;
const liveBadge = allNodes.find((n) => n.className.includes("is-live-running") && n !== tabBadge);

// 7. Clearing uptime_source removes both data-tooltip and tabindex
hq.renderFooter({
  git_commit: "15c450e",
  metrics: { uptime_seconds: 90061, uptime_source: "" },
});
const footerCleared = {
  tooltip: byId.get("footer-host-uptime").getAttribute("data-tooltip"),
  tabindex: byId.get("footer-host-uptime").getAttribute("tabindex"),
  title: byId.get("footer-host-uptime").getAttribute("title"),
};

// 8. Non-live agent clears tabBadge data-tooltip
hq.renderAgentView({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  is_running: false,
  running_count: 0,
  active_processes: [],
  active_containers: [],
  latest_status: "pass",
  total_runs: 1,
  success_rate_percent: 100.0,
  runs: [],
  artifacts: [],
});

console.log(JSON.stringify({
  innerHtmlAssignments,
  nativeTitleCount: nativeTitleNodes.length,
  footerWithSource,
  footerCleared,
  cgTooltip: cgTitle ? cgTitle.getAttribute("data-tooltip") : null,
  branchTooltip: branchBadge ? branchBadge.getAttribute("data-tooltip") : null,
  subjectTooltip: subjectSpan ? subjectSpan.getAttribute("data-tooltip") : null,
  roleBtnTooltip: roleBtn ? roleBtn.getAttribute("data-tooltip") : null,
  roleBtnAriaLabel: roleBtn ? roleBtn.getAttribute("aria-label") : null,
  workloadBoxTooltip: workloadBox ? workloadBox.getAttribute("data-tooltip") : null,
  containerBadgeTooltip: containerBadge ? containerBadge.getAttribute("data-tooltip") : null,
  fileChipTooltip: fileChip ? fileChip.getAttribute("data-tooltip") : null,
  tabBadgeTooltipWhileLive,
  tabBadgeTooltipAfterIdle: tabBadge ? tabBadge.getAttribute("data-tooltip") : null,
  liveBadgeTooltip: liveBadge ? liveBadge.getAttribute("data-tooltip") : null,
  liveToggleTooltip: liveToggle.getAttribute("data-tooltip"),
  liveToggleAriaLabel: liveToggle.getAttribute("aria-label"),
  refreshIntervalTooltip: refreshInterval.getAttribute("data-tooltip"),
  refreshBtnTooltip: refreshBtn.getAttribute("data-tooltip"),
}));
"""
    res = _run_app_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert res["nativeTitleCount"] == 0
    assert res["footerWithSource"] == {
        "tooltip": "Source: /proc/uptime",
        "tabindex": "0",
        "title": None,
    }
    assert res["footerCleared"] == {"tooltip": None, "tabindex": None, "title": None}
    assert res["cgTooltip"] == "Cgroup path: /sys/fs/cgroup/user.slice"
    assert res["branchTooltip"] == "task/TKT-0015-replace-native-browser-title-tooltips-wi"
    assert res["subjectTooltip"] == "Add sleek dark-mode tooltips across all views"
    assert res["roleBtnTooltip"] == "Open dev tab"
    assert res["roleBtnAriaLabel"] == "Open dev tab"
    assert res["workloadBoxTooltip"] == "Click to expand full command"
    assert res["containerBadgeTooltip"].startswith("nostromo-worker-alpha")
    assert res["fileChipTooltip"] == (
        "/home/agent/workspace/nostromo-hq/src/nostromo_hq/static/styles.css"
    )
    assert res["tabBadgeTooltipWhileLive"] == "TKT-0015 · DEV"
    assert res["tabBadgeTooltipAfterIdle"] is None
    assert res["liveBadgeTooltip"] == "TKT-0015 · DEV"
    assert res["liveToggleTooltip"] == "Pause auto-refresh"
    assert res["liveToggleAriaLabel"] == "Pause auto-refresh"
    assert res["refreshIntervalTooltip"] == "Auto-refresh interval"
    assert res["refreshBtnTooltip"] == "Refresh dashboard (R)"


def test_runtime_aria_describedby_live_sync_focus_visible_dismissal_xss_and_clamping(
    tmp_path: Path,
) -> None:
    """AC-2..AC-5: aria-describedby, live sync, :focus-visible, dismissals, XSS & bounds."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text

    body_js = r"""
const hq = sandbox.__hq;

// 1. Non-clobbering aria-describedby lifecycle + trigger swap
const trigA = createElementMock("button", "trig-a");
trigA.setAttribute("aria-describedby", "hint-1");
hq.setCustomTooltip(trigA, "Alpha tooltip");

const trigB = createElementMock("button", "trig-b");
hq.setCustomTooltip(trigB, "Beta tooltip");

documentMock.dispatch("mouseover", { target: trigA });
const ariaAWhileActive = trigA.getAttribute("aria-describedby");
const tipTextA = tooltipNode.textContent;
const tipVisibleA = !tooltipNode.classList.contains("hidden");

// Swap directly to Trigger B -> Trigger A restored to "hint-1", Trigger B gets "nostromo-tooltip"
documentMock.dispatch("mouseover", { target: trigB });
const ariaAAfterSwap = trigA.getAttribute("aria-describedby");
const ariaBWhileActive = trigB.getAttribute("aria-describedby");
const tipTextB = tooltipNode.textContent;

// Dismiss via Escape -> Trigger B removes aria-describedby completely
hq.handleGlobalKeydown({ key: "Escape" });
const ariaBAfterEscape = trigB.getAttribute("aria-describedby");
const hiddenAfterEscape =
  tooltipNode.classList.contains("hidden") && tooltipNode.textContent === "";

// 2. Live tooltip mutation on active trigger (#live-refresh-toggle Live <-> Paused)
documentMock.dispatch("mouseover", { target: liveToggle });
const toggleTextBefore = tooltipNode.textContent;
hq.toggleLiveRefresh();
const toggleTextAfterPause = tooltipNode.textContent;
const toggleStillVisible = !tooltipNode.classList.contains("hidden");
const toggleAriaAfterPause = liveToggle.getAttribute("aria-label");

// Clearing active trigger's tooltip hides immediately + cleans aria-describedby
hq.setCustomTooltip(liveToggle, "");
const hiddenAfterClear = tooltipNode.classList.contains("hidden");
const toggleDescribedByAfterClear = liveToggle.getAttribute("aria-describedby");

// Restore live toggle tooltip for subsequent checks
hq.toggleLiveRefresh();

// 3. :focus-visible modality gating + fallback when .matches throws or is missing
const focusBtn = createElementMock("button", "focus-btn");
hq.setCustomTooltip(focusBtn, "Keyboard hint");

focusBtn._focusVisible = false;
documentMock.dispatch("focusin", { target: focusBtn });
const hiddenOnMouseFocus = tooltipNode.classList.contains("hidden");

focusBtn._focusVisible = true;
documentMock.dispatch("focusin", { target: focusBtn });
const visibleOnKeyboardFocus =
  !tooltipNode.classList.contains("hidden") && tooltipNode.textContent === "Keyboard hint";

// Dismiss on focusout
documentMock.dispatch("focusout", { target: focusBtn, relatedTarget: null });
const hiddenAfterFocusout = tooltipNode.classList.contains("hidden");

// Fallback when .matches throws (older/mock DOM)
focusBtn._matchesMode = "throw";
documentMock.dispatch("focusin", { target: focusBtn });
const visibleOnMatchesThrow = !tooltipNode.classList.contains("hidden");

// Dismiss on pointerdown (mobile tap / desktop click hygiene)
documentMock.dispatch("pointerdown", { target: focusBtn });
const hiddenAfterPointerdown = tooltipNode.classList.contains("hidden");

// Fallback when .matches is missing completely
delete focusBtn.matches;
documentMock.dispatch("focusin", { target: focusBtn });
const visibleWithoutMatches = !tooltipNode.classList.contains("hidden");

// Dismiss on scroll (capture), resize, setActiveTab, and clearNode
windowMock.dispatch("scroll", {});
const hiddenAfterScroll = tooltipNode.classList.contains("hidden");

documentMock.dispatch("mouseover", { target: focusBtn });
windowMock.dispatch("resize", {});
const hiddenAfterResize = tooltipNode.classList.contains("hidden");

documentMock.dispatch("mouseover", { target: focusBtn });
hq.setActiveTab("boss", { updateHash: false });
const hiddenAfterTabSwitch = tooltipNode.classList.contains("hidden");

const parentBox = createElementMock("div", "parent-box");
const childTrigger = createElementMock("span", "child-trig");
hq.setCustomTooltip(childTrigger, "Detaching tooltip");
parentBox.appendChild(childTrigger);
documentMock.dispatch("mouseover", { target: childTrigger });
const visibleBeforeClearNode = !tooltipNode.classList.contains("hidden");
hq.clearNode(parentBox);
const hiddenAfterClearNode = tooltipNode.classList.contains("hidden");
const childAriaAfterClearNode = childTrigger.getAttribute("aria-describedby");

// 4. Adversarial XSS & multi-line textContent-only safety
const xssTrigger = createElementMock("code", "xss-trig");
const xssPayload = "<img src=x onerror=alert(1)>\nQA/UI: pass";
hq.setCustomTooltip(xssTrigger, xssPayload);
documentMock.dispatch("mouseover", { target: xssTrigger });
const xssResult = {
  childrenLen: tooltipNode.children.length,
  exactText: tooltipNode.textContent === xssPayload,
  innerHtmlAssignments,
};
hq.hideDarkTooltip();

// 5. Subpixel-safe viewport clamping on desktop (1440x900) and mobile (390x844)
// Desktop top-right #refresh-btn with fractional tooltip width
windowMock.innerWidth = 1440;
windowMock.innerHeight = 900;
refreshBtn._rect = { top: 12, left: 1396.5, bottom: 48, right: 1432.5, width: 36, height: 36 };
tooltipNode._rect = { top: 0, left: 0, bottom: 32.4, right: 183.7, width: 183.7, height: 32.4 };
hq.showDarkTooltip(refreshBtn);
const desktopTopRight = {
  left: Number.parseFloat(tooltipNode.style.left),
  top: Number.parseFloat(tooltipNode.style.top),
  rightEdge: Number.parseFloat(tooltipNode.style.left) + 183.7,
  bottomEdge: Number.parseFloat(tooltipNode.style.top) + 32.4,
};

// Desktop bottom-edge #footer-host-uptime -> flips upward above footer
const footerUptime = byId.get("footer-host-uptime");
hq.setCustomTooltip(footerUptime, "Source: /proc/uptime");
footerUptime._rect = {
  top: 868.4, left: 1310.2, bottom: 888.4, right: 1428.2, width: 118, height: 20,
};
tooltipNode._rect = { top: 0, left: 0, bottom: 30.6, right: 192.8, width: 192.8, height: 30.6 };
hq.showDarkTooltip(footerUptime);
const desktopBottomFooter = {
  left: Number.parseFloat(tooltipNode.style.left),
  top: Number.parseFloat(tooltipNode.style.top),
  rightEdge: Number.parseFloat(tooltipNode.style.left) + 192.8,
  bottomEdge: Number.parseFloat(tooltipNode.style.top) + 30.6,
};

// Mobile 390x844 with 200-char unbroken path near right edge
windowMock.innerWidth = 390;
windowMock.innerHeight = 844;
const longPathTrigger = createElementMock("code", "long-path");
hq.setCustomTooltip(longPathTrigger, "/home/agent/" + "segment_".repeat(25) + "file.py");
longPathTrigger._rect = { top: 14, left: 320.5, bottom: 44, right: 382.5, width: 62, height: 30 };
tooltipNode._rect = { top: 0, left: 0, bottom: 92.4, right: 365.6, width: 365.6, height: 92.4 };
hq.showDarkTooltip(longPathTrigger);
const mobileLongPath = {
  left: Number.parseFloat(tooltipNode.style.left),
  top: Number.parseFloat(tooltipNode.style.top),
  rightEdge: Number.parseFloat(tooltipNode.style.left) + 365.6,
  bottomEdge: Number.parseFloat(tooltipNode.style.top) + 92.4,
};

console.log(JSON.stringify({
  ariaAWhileActive,
  tipTextA,
  tipVisibleA,
  ariaAAfterSwap,
  ariaBWhileActive,
  tipTextB,
  ariaBAfterEscape,
  hiddenAfterEscape,
  toggleTextBefore,
  toggleTextAfterPause,
  toggleStillVisible,
  toggleAriaAfterPause,
  hiddenAfterClear,
  toggleDescribedByAfterClear,
  hiddenOnMouseFocus,
  visibleOnKeyboardFocus,
  hiddenAfterFocusout,
  visibleOnMatchesThrow,
  hiddenAfterPointerdown,
  visibleWithoutMatches,
  hiddenAfterScroll,
  hiddenAfterResize,
  hiddenAfterTabSwitch,
  visibleBeforeClearNode,
  hiddenAfterClearNode,
  childAriaAfterClearNode,
  xssResult,
  desktopTopRight,
  desktopBottomFooter,
  mobileLongPath,
}));
"""
    res = _run_app_vm_probe(js, body_js)

    # Non-clobbering aria-describedby & trigger swap
    assert res["ariaAWhileActive"] == "hint-1 nostromo-tooltip"
    assert res["tipTextA"] == "Alpha tooltip"
    assert res["tipVisibleA"] is True
    assert res["ariaAAfterSwap"] == "hint-1"
    assert res["ariaBWhileActive"] == "nostromo-tooltip"
    assert res["tipTextB"] == "Beta tooltip"
    assert res["ariaBAfterEscape"] is None
    assert res["hiddenAfterEscape"] is True

    # Live sync on active trigger
    assert res["toggleTextBefore"] == "Pause auto-refresh"
    assert res["toggleTextAfterPause"] == "Resume auto-refresh (15s)"
    assert res["toggleStillVisible"] is True
    assert res["toggleAriaAfterPause"] == "Resume auto-refresh (15s)"
    assert res["hiddenAfterClear"] is True
    assert res["toggleDescribedByAfterClear"] is None

    # :focus-visible modality & all dismissal paths
    assert res["hiddenOnMouseFocus"] is True
    assert res["visibleOnKeyboardFocus"] is True
    assert res["hiddenAfterFocusout"] is True
    assert res["visibleOnMatchesThrow"] is True
    assert res["hiddenAfterPointerdown"] is True
    assert res["visibleWithoutMatches"] is True
    assert res["hiddenAfterScroll"] is True
    assert res["hiddenAfterResize"] is True
    assert res["hiddenAfterTabSwitch"] is True
    assert res["visibleBeforeClearNode"] is True
    assert res["hiddenAfterClearNode"] is True
    assert res["childAriaAfterClearNode"] is None

    # XSS & multi-line
    assert res["xssResult"] == {
        "childrenLen": 0,
        "exactText": True,
        "innerHtmlAssignments": 0,
    }

    # Subpixel-safe viewport clamping (1440x900 & 390x844)
    dtr = res["desktopTopRight"]
    assert isinstance(dtr, dict)
    assert dtr["top"] >= 48 + 8  # flipped below top-bar trigger
    assert dtr["left"] >= 8
    assert dtr["rightEdge"] <= 1440 - 8
    assert dtr["bottomEdge"] <= 900 - 8

    dbf = res["desktopBottomFooter"]
    assert isinstance(dbf, dict)
    assert dbf["top"] >= 8
    assert dbf["bottomEdge"] <= 868.4 - 8  # flipped upward above footer
    assert dbf["left"] >= 8
    assert dbf["rightEdge"] <= 1440 - 8

    mlp = res["mobileLongPath"]
    assert isinstance(mlp, dict)
    assert mlp["left"] >= 8
    assert mlp["rightEdge"] <= 390 - 8
    assert mlp["top"] >= 44 + 8  # flipped below top trigger
    assert mlp["bottomEdge"] <= 844 - 8


def test_runtime_pre_measurement_reset_shrink_to_fit_and_whitespace_guard(
    tmp_path: Path,
) -> None:
    """AC-4, AC-5 (DEF-1 / UI-001): Reset left/top before measuring & ignore blank tooltips."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text

    body_js = r"""
const hq = sandbox.__hq;

// Install a shrink-to-fit measurement spy on #nostromo-tooltip that records style.left/top
// at the exact moment positionDarkTooltip calls tip.getBoundingClientRect().
const observedAtMeasure = [];
tooltipNode.getBoundingClientRect = function () {
  observedAtMeasure.push({ left: this.style.left, top: this.style.top });
  const vw = windowMock.innerWidth;
  const curLeft = Number.parseFloat(this.style.left || "0") || 0;
  const curTop = Number.parseFloat(this.style.top || "0") || 0;
  const cssMaxWidth = Math.min(320, vw - 24);
  const availWidth = Math.max(44, Math.min(cssMaxWidth, vw - curLeft));
  const padX = 22;
  const padY = 14;
  const charW = 7.5;
  const lineH = 18;
  const rawLines = String(this.textContent || "").split("\n");
  let totalLines = 0;
  let maxContentW = 0;
  const innerAvail = Math.max(22, availWidth - padX);
  for (const line of rawLines) {
    const prefW = line.length * charW;
    if (prefW <= innerAvail) {
      totalLines += 1;
      maxContentW = Math.max(maxContentW, prefW);
    } else {
      totalLines += Math.ceil(prefW / innerAvail);
      maxContentW = Math.max(maxContentW, innerAvail);
    }
  }
  const width = Math.min(availWidth, maxContentW + padX);
  const height = Math.max(1, totalLines) * lineH + padY;
  return {
    left: curLeft,
    top: curTop,
    right: curLeft + width,
    bottom: curTop + height,
    width,
    height,
  };
};

// Desktop 1440x900: start with a right-edge narrow tooltip leaving style.left ~ 1250-1300px
windowMock.innerWidth = 1440;
windowMock.innerHeight = 900;
refreshBtn._rect = { top: 12, left: 1392, bottom: 48, right: 1428, width: 36, height: 36 };
hq.showDarkTooltip(refreshBtn);
const leftAfterRefresh = Number.parseFloat(tooltipNode.style.left);

// Immediately show a wide/multi-line tooltip near the right edge (no hide in between)
const wideRight = createElementMock("div", "wide-right");
hq.setCustomTooltip(
  wideRight,
  "QA/UI: Stage completed with full verification report\n/home/agent/workspace/nostromo-hq/" +
    "segment_".repeat(20) +
    "report.md"
);
wideRight._rect = { top: 240, left: 1320, bottom: 270, right: 1424, width: 104, height: 30 };
hq.showDarkTooltip(wideRight);
const wideRightRect = tooltipNode.getBoundingClientRect();

// Hide resets style.left and style.top to "0px"
hq.hideDarkTooltip();
const styleAfterHide = { left: tooltipNode.style.left, top: tooltipNode.style.top };

// After right-edge hover + hide, hover a left-side single-line trigger -> no detached gap
hq.showDarkTooltip(refreshBtn);
hq.hideDarkTooltip();
const leftSingle = createElementMock("span", "left-single");
hq.setCustomTooltip(leftSingle, "Single-line commit subject that fits easily on one row");
leftSingle._rect = { top: 320, left: 24, bottom: 344, right: 220, width: 196, height: 24 };
hq.showDarkTooltip(leftSingle);
const leftSingleRect = tooltipNode.getBoundingClientRect();
const gapAboveLeftSingle = leftSingle._rect.top - leftSingleRect.bottom;

// Live-growing tooltip on right-edge #live-refresh-toggle stays inside [8, vw - 8] on mobile too
windowMock.innerWidth = 390;
windowMock.innerHeight = 844;
liveToggle._rect = { top: 12, left: 300, bottom: 48, right: 378, width: 78, height: 36 };
hq.setCustomTooltip(liveToggle, "Pause auto-refresh", "Pause auto-refresh");
hq.showDarkTooltip(liveToggle);
hq.setCustomTooltip(liveToggle, "Resume auto-refresh (15s)", "Resume auto-refresh (15s)");
const mobileLiveGrowRect = tooltipNode.getBoundingClientRect();

// Secondary hardening: whitespace-only data-tooltip never spawns a blank tooltip
const blankTrigger = createElementMock("span", "blank-trigger");
blankTrigger.setAttribute("data-tooltip", "   \t\n  ");
hq.showDarkTooltip(blankTrigger);
const hiddenAfterDirectBlankShow = tooltipNode.classList.contains("hidden");

// Whitespace-only child inside valid parent tooltip falls through to parent on mouseover
const validParent = createElementMock("div", "valid-parent");
hq.setCustomTooltip(validParent, "Parent dark tooltip");
validParent.appendChild(blankTrigger);
documentMock.dispatch("mouseover", { target: blankTrigger });
const parentShownThroughBlankChild =
  !tooltipNode.classList.contains("hidden") && tooltipNode.textContent === "Parent dark tooltip";

// Every positionDarkTooltip call resets style.left and style.top to "0px" before measuring.
const originMeasures = observedAtMeasure.filter((m) => m.left === "0px" && m.top === "0px");
console.log(JSON.stringify({
  leftAfterRefresh,
  measuredAtOriginCount: originMeasures.length,
  wideRight: {
    left: wideRightRect.left,
    right: wideRightRect.right,
    top: wideRightRect.top,
    width: wideRightRect.width,
  },
  styleAfterHide,
  gapAboveLeftSingle,
  mobileLiveGrow: {
    left: mobileLiveGrowRect.left,
    right: mobileLiveGrowRect.right,
  },
  hiddenAfterDirectBlankShow,
  parentShownThroughBlankChild,
}));
"""
    res = _run_app_vm_probe(js, body_js)

    assert float(res["leftAfterRefresh"]) > 1200
    # 7 show/live-update positionDarkTooltip calls all measured with (0px, 0px)
    assert int(res["measuredAtOriginCount"]) >= 7

    wr = res["wideRight"]
    assert isinstance(wr, dict)
    assert wr["left"] >= 8
    assert wr["right"] <= 1440 - 8
    assert wr["top"] >= 8
    assert wr["width"] >= 300  # measured at natural max-width (~360px), not crushed to ~140px

    assert res["styleAfterHide"] == {"left": "0px", "top": "0px"}
    assert 7 <= float(res["gapAboveLeftSingle"]) <= 10

    mlg = res["mobileLiveGrow"]
    assert isinstance(mlg, dict)
    assert mlg["left"] >= 8
    assert mlg["right"] <= 390 - 8

    assert res["hiddenAfterDirectBlankShow"] is True
    assert res["parentShownThroughBlankChild"] is True
