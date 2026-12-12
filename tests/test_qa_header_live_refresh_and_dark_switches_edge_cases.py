"""QA GÖDEL Check adversarial & regression tests for TKT-0009."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_client(tmp_path: Path) -> TestClient:
    settings = DashboardSettings(
        workspace_dir=tmp_path / "workspaces",
        telemetry_file=tmp_path / "runs.jsonl",
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(settings))


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime if installed (including playwright's bundled driver)."""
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
    return None


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.lstrip("#")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def _extract_css_block_with_pos(css: str, selector_pattern: str) -> tuple[int, str]:
    match = re.search(rf"{selector_pattern}\s*\{{", css)
    assert match is not None, f"CSS block matching {selector_pattern!r} not found"
    idx = match.end() - 1
    depth = 0
    for pos in range(idx, len(css)):
        ch = css[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return match.start(), css[match.start() : pos + 1]
    raise AssertionError(f"Unclosed CSS block for {selector_pattern!r}")


def _extract_js_function(js_source: str, func_name: str) -> str:
    match = re.search(
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
        js_source,
    )
    assert match is not None, f"Function {func_name!r} not found in app.js"
    idx = match.end() - 1
    depth = 0
    for pos in range(idx, len(js_source)):
        ch = js_source[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js_source[match.start() : pos + 1]
    raise AssertionError(f"Unclosed JS function {func_name!r}")


class _CheckboxAndLabelAuditParser(HTMLParser):
    """Audit every <input> element, its ancestor <label>, and every container ID/class."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, dict[str, str | None]]] = []
        self.inputs: list[
            tuple[dict[str, str | None], list[tuple[str, dict[str, str | None]]]]
        ] = []
        self.id_classes: dict[str, set[str]] = {}
        self.svg_data_uris: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        elem_id = amap.get("id")
        if elem_id:
            self.id_classes[elem_id] = set((amap.get("class") or "").split())
        for val in amap.values():
            if val and "data:image/svg+xml," in val:
                self.svg_data_uris.append(val)
        if lower == "input":
            self.inputs.append((amap, list(self.stack)))
        if lower not in {"input", "meta", "link", "br", "hr", "img"}:
            self.stack.append((lower, amap))

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == lower:
                del self.stack[idx:]
                break


def _run_node_harness(js_source: str, harness_js: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected Node.js runtime for GÖDEL V8 behavioral verification"
    proc = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js_source,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    return json.loads(proc.stdout)


def test_godel_probe1_adversarial_intervals_bfcache_desync_and_timer_contention(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Corrupted intervals, double-pause, bfcache desync & timer/manual race."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Static guard: setRefreshIntervalSeconds validates finiteness & positivity.
    set_interval_fn = _extract_js_function(js, "setRefreshIntervalSeconds")
    assert "Number.isFinite(seconds) && seconds > 0" in set_interval_fn

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    title: "",
    isContentEditable: false,
    dataset: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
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
        this.children.push(child);
      }
      return child;
    },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      for (const fn of listeners.get(type) || []) fn(event);
    },
    click() {
      this.dispatch("click", { target: this, preventDefault() {} });
    },
    closest(selector) {
      const wanted = new Set(selector.split(",").map((s) => s.trim().toUpperCase()));
      let cur = this;
      while (cur) {
        if (wanted.has(cur.tagName)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    focus() {},
  };
}

const byId = new Map();
function ensureEl(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createElementMock(tag, id));
  return byId.get(id);
}

// Simulate bfcache/reload form-state desync: browser restored select to "0" before boot!
const pill = ensureEl("live-refresh-pill", "div");
pill.className = "live-refresh-pill is-paused";
const liveToggle = ensureEl("live-refresh-toggle", "button");
liveToggle.setAttribute("aria-pressed", "false");
const liveLabel = ensureEl("live-refresh-label", "span");
liveLabel.textContent = "Paused";
liveToggle.appendChild(liveLabel);

const refreshInterval = ensureEl("refresh-interval", "select");
refreshInterval.value = "0"; // Stale browser-restored value prior to boot

const refreshBtn = ensureEl("refresh-btn", "button");
refreshBtn.className = "btn-icon-ghost refresh-icon-btn";
refreshBtn.setAttribute("data-tooltip", "Refresh dashboard (R)");
refreshBtn.setAttribute("aria-label", "Refresh dashboard");
refreshBtn.setAttribute("aria-keyshortcuts", "r");
const refreshIcon = createElementMock("span");
refreshIcon.className = "refresh-icon";
refreshIcon.textContent = "↻";
refreshBtn.appendChild(refreshIcon);

ensureEl("global-error-banner", "div").className = "notice-banner hidden";
ensureEl("overall-health-badge", "span");
ensureEl("filter-project", "select");
ensureEl("filter-role", "select");
ensureEl("filter-status", "select");
ensureEl("filter-reset-btn", "button");

const docListeners = new Map();
const bodyEl = createElementMock("body");
const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) { return ensureEl(id); },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text ?? ""), parentElement: null };
  },
  createDocumentFragment() {
    return { nodeType: 11, children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatch(type, event) {
    for (const fn of docListeners.get(type) || []) fn(event);
  },
};

let nextTimerId = 1;
const activeTimers = new Map(); // id -> { fn, ms }
let maxConcurrentTimers = 0;

const pendingFetches = [];
function fetchMock(url, opts) {
  return new Promise((resolve, reject) => {
    pendingFetches.push({ url, opts, resolve, reject });
  });
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "bindEvents(); applyAutoRefreshSchedule(); " +
  "globalThis.__hq = { state, els, refreshDashboard, toggleLiveRefresh, " +
  "setRefreshIntervalSeconds, syncLiveRefreshUi, handleGlobalKeydown };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const sandbox = {
  window: {
    location: { hash: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval(fn, ms) {
      const id = nextTimerId++;
      activeTimers.set(id, { fn, ms });
      if (activeTimers.size > maxConcurrentTimers) maxConcurrentTimers = activeTimers.size;
      return id;
    },
    clearInterval(id) {
      activeTimers.delete(id);
    },
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise, SyntaxError,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);

(async () => {
  const hq = sandbox.__hq;

  // 1. Bfcache / reload desync reconciliation at boot:
  // Even though DOM select started at "0" and pill started ".is-paused",
  // applyAutoRefreshSchedule() must sync DOM back to active 15s.
  const bfcacheReconciledOk =
    refreshInterval.value === "15" &&
    pill.classList.contains("is-live") &&
    !pill.classList.contains("is-paused") &&
    liveToggle.getAttribute("aria-pressed") === "true" &&
    liveLabel.textContent === "Live" &&
    activeTimers.size === 1;

  // 2. Select 30s, then bombard setRefreshIntervalSeconds with corrupted / adversarial values
  // and repeated idempotent pauses.
  hq.setRefreshIntervalSeconds("30");
  const badInputs = ["0", "0", "", "NaN", "abc", null, undefined, -15, -0, "Infinity", "-Infinity"];
  let allCorruptedPausedCleanly = true;
  for (const bad of badInputs) {
    hq.setRefreshIntervalSeconds(bad);
    if (
      hq.state.autoRefreshEnabled !== false ||
      hq.state.intervalSeconds !== 0 ||
      hq.state.lastActiveIntervalSeconds !== 30 ||
      refreshInterval.value !== "0" ||
      liveToggle.getAttribute("aria-pressed") !== "false" ||
      liveLabel.textContent !== "Paused" ||
      liveToggle.getAttribute("data-tooltip") !== "Resume auto-refresh (30s)" ||
      liveToggle.getAttribute("aria-label") !== "Resume auto-refresh (30s)" ||
      Boolean(liveToggle.getAttribute("title")) ||
      activeTimers.size !== 0
    ) {
      allCorruptedPausedCleanly = false;
      break;
    }
  }

  // Clicking toggle after repeated corrupted inputs must resume 30s (NOT 15s or 0).
  liveToggle.click();
  const resumed30AfterAbuseOk =
    hq.state.autoRefreshEnabled === true &&
    hq.state.intervalSeconds === 30 &&
    refreshInterval.value === "30" &&
    activeTimers.size === 1 &&
    Array.from(activeTimers.values())[0].ms === 30000;

  // 3. Corrupted lastActiveIntervalSeconds fallback guard (0, -5, NaN -> safe 15s fallback)
  hq.state.autoRefreshEnabled = false;
  hq.state.intervalSeconds = 0;
  hq.state.lastActiveIntervalSeconds = Number.NaN;
  hq.syncLiveRefreshUi();
  const nanTitleFallbackOk =
    liveToggle.getAttribute("data-tooltip") === "Resume auto-refresh (15s)" &&
    liveToggle.getAttribute("aria-label") === "Resume auto-refresh (15s)";
  hq.toggleLiveRefresh();
  const nanResumeFallbackOk =
    hq.state.autoRefreshEnabled === true &&
    hq.state.intervalSeconds === 15 &&
    hq.state.lastActiveIntervalSeconds === 15 &&
    refreshInterval.value === "15" &&
    activeTimers.size === 1;

  // 4. Real timer callback + concurrent timer/manual/R contention + malformed JSON recovery
  const timerEntry = Array.from(activeTimers.values())[0];
  timerEntry.fn(); // Fires refreshDashboard() from interval timer
  const fetchCountAfterTick1 = pendingFetches.length;
  const spinningAfterTick1 =
    hq.state.isRefreshing === true &&
    refreshBtn.disabled === true &&
    refreshBtn.classList.contains("is-refreshing");

  // Overlapping timer tick + manual refresh + R shortcut while fetch #1 is still in flight
  timerEntry.fn();
  await hq.refreshDashboard();
  let rPreventedInFlight = false;
  documentMock.dispatch("keydown", {
    key: "r",
    target: bodyEl,
    defaultPrevented: false,
    isComposing: false,
    keyCode: 82,
    repeat: false,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    preventDefault() { rPreventedInFlight = true; },
  });

  const contentionProtectedOk =
    fetchCountAfterTick1 === 1 &&
    pendingFetches.length === 1 &&
    spinningAfterTick1 &&
    hq.state.isRefreshing === true &&
    refreshBtn.disabled === true &&
    refreshBtn.classList.contains("is-refreshing") &&
    !rPreventedInFlight;

  // Resolve HTTP 200 with malformed JSON body (response.json() rejects with SyntaxError)
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => { throw new SyntaxError("Unexpected token < in JSON"); },
  });
  // Flush microtask queue
  await new Promise((r) => setTimeout(r, 0));

  const malformedJsonRecoveredOk =
    hq.state.isRefreshing === false &&
    refreshBtn.disabled === false &&
    !refreshBtn.classList.contains("is-refreshing") &&
    refreshBtn.getAttribute("data-tooltip") === "Refresh dashboard (R)" &&
    refreshBtn.getAttribute("aria-label") === "Refresh dashboard" &&
    refreshBtn.getAttribute("aria-keyshortcuts") === "r" &&
    refreshBtn.children.length === 1 &&
    refreshBtn.children[0].className === "refresh-icon" &&
    refreshBtn.children[0].textContent === "↻" &&
    byId.get("global-error-banner").textContent.includes("Unexpected token") &&
    !byId.get("global-error-banner").classList.contains("hidden");

  // Pausing clears the active timer completely
  liveToggle.click();
  const clearedAfterPauseOk = activeTimers.size === 0 && maxConcurrentTimers === 1;

  console.log(JSON.stringify({
    bfcacheReconciledOk,
    allCorruptedPausedCleanly,
    resumed30AfterAbuseOk,
    nanTitleFallbackOk,
    nanResumeFallbackOk,
    contentionProtectedOk,
    malformedJsonRecoveredOk,
    clearedAfterPauseOk,
  }));
})().catch((err) => { console.error(err); process.exit(1); });
"""

    result = _run_node_harness(js, harness_js)
    assert result == {
        "bfcacheReconciledOk": True,
        "allCorruptedPausedCleanly": True,
        "resumed30AfterAbuseOk": True,
        "nanTitleFallbackOk": True,
        "nanResumeFallbackOk": True,
        "contentionProtectedOk": True,
        "malformedJsonRecoveredOk": True,
        "clearedAfterPauseOk": True,
    }


def test_godel_probe2_exhaustive_checkbox_and_markdown_container_coverage(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Exhaustive checkbox inventory, markdown container classes & switch math."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # 1. Exhaustive HTML <input> audit: every static checkbox <input> is in .toggle-control.
    parser = _CheckboxAndLabelAuditParser()
    parser.feed(html)
    checkbox_inputs = [
        (attrs, ancestors) for attrs, ancestors in parser.inputs if attrs.get("type") == "checkbox"
    ]
    file_inputs = [
        (attrs, ancestors) for attrs, ancestors in parser.inputs if attrs.get("type") == "file"
    ]
    assert [attrs.get("id") for attrs, _ in file_inputs] == [
        "ds-ref-file-input",
        "uber-agent-file-input",
    ]
    assert len(checkbox_inputs) == 5
    input_ids = {attrs.get("id") for attrs, _ in checkbox_inputs}
    assert input_ids == {
        "overview-autopilot-switch",
        "boss-autopilot-switch",
        "boss-crew-skip-ui",
        "ds-pragmatic-restyle-switch",
        "ds-custom-restyle-switch",
    }
    for input_attrs, ancestors in checkbox_inputs:
        assert input_attrs.get("type") == "checkbox"
        assert input_attrs.get("role") == "switch"
        label_ancestors = [
            attrs
            for tag, attrs in ancestors
            if tag == "label" and attrs.get("for") == input_attrs["id"]
        ]
        assert len(label_ancestors) == 1
        assert "toggle-control" in (label_ancestors[0].get("class") or "").split()

    # 2. Exhaustive dynamic <input> creation audit in app.js:
    #    Only the single read-only .md-task-checkbox factory inside buildMarkdownList exists.
    input_creations = re.findall(
        r"""(?:document\.createElement|el)\(\s*["']input["']""",
        js,
    )
    assert len(input_creations) == 1, f"Unexpected dynamic <input> creations: {input_creations}"
    md_list_fn = _extract_js_function(js, "buildMarkdownList")
    assert 'document.createElement("input")' in md_list_fn
    assert 'checkbox.type = "checkbox"' in md_list_fn
    assert 'checkbox.className = "md-task-checkbox"' in md_list_fn
    assert "checkbox.disabled = true" in md_list_fn
    assert "checkbox.tabIndex = -1" in md_list_fn

    # 3. Every call site of renderMarkdownToFragment must mount into .md-preview or .md-prose
    #    so no .md-task-checkbox can ever escape CSS appearance: none dark styling.
    call_sites = [
        m.start()
        for m in re.finditer(r"\brenderMarkdownToFragment\s*\(", js)
        if not js[max(0, m.start() - 12) : m.start()].rstrip().endswith("function")
    ]
    assert len(call_sites) >= 4
    for pos in call_sites:
        window = js[max(0, pos - 400) : pos + 200]
        if "bossDialoguePreview" in window:
            assert "md-prose" in parser.id_classes.get("boss-dialogue-preview", set())
        else:
            assert ("md-prose" in window) or ("md-preview" in window), (
                f"renderMarkdownToFragment call site missing .md-prose/.md-preview: {window!r}"
            )

    # 4. Zero legacy accent-color fallbacks left in styles.css (must use appearance: none)
    assert "accent-color" not in css

    # 5. Exact pixel-geometry verification for toggle switch track + thumb (border-box math)
    _, track_block = _extract_css_block_with_pos(
        css, r'\.toggle-control\s+input\[type="checkbox"\]'
    )
    _, thumb_block = _extract_css_block_with_pos(
        css, r'\.toggle-control\s+input\[type="checkbox"\]::after'
    )
    _, checked_thumb_block = _extract_css_block_with_pos(
        css, r'\.toggle-control\s+input\[type="checkbox"\]:checked::after'
    )

    track_w = int(re.search(r"width:\s*(\d+)px;", track_block).group(1))
    track_h = int(re.search(r"height:\s*(\d+)px;", track_block).group(1))
    border_w = int(re.search(r"border:\s*(\d+)px\s+solid", track_block).group(1))
    thumb_w = int(re.search(r"width:\s*(\d+)px;", thumb_block).group(1))
    thumb_h = int(re.search(r"height:\s*(\d+)px;", thumb_block).group(1))
    thumb_top = int(re.search(r"top:\s*(\d+)px;", thumb_block).group(1))
    thumb_left = int(re.search(r"left:\s*(\d+)px;", thumb_block).group(1))
    translate_x = int(re.search(r"translateX\((\d+)px\)", checked_thumb_block).group(1))

    inner_w = track_w - 2 * border_w
    inner_h = track_h - 2 * border_w
    # Symmetric vertical inset and symmetric Off/On horizontal inset with zero clipping
    assert thumb_top == inner_h - thumb_top - thumb_h
    assert thumb_left == inner_w - (thumb_left + translate_x + thumb_w)
    assert thumb_top >= 2 and thumb_left >= 2


def test_godel_probe3_inline_svg_data_uri_validity_css_cascade_and_accent_budget(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Inline SVG XML/contrast validity, CSS cascade order & strict accent audit."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    css = client.get("/static/styles.css").text

    # 1. Every data:image/svg+xml URI in HTML and CSS must decode to valid SVG XML with namespace
    css_svgs = re.findall(r'url\("(data:image/svg\+xml,[^"]+)"\)', css)
    assert len(css_svgs) >= 1, "Expected inline SVG chevron in styles.css"

    parser = _CheckboxAndLabelAuditParser()
    parser.feed(html)
    assert len(parser.svg_data_uris) >= 1, "Expected inline SVG favicon in index.html"

    for uri in css_svgs + parser.svg_data_uris:
        payload = uri.split("data:image/svg+xml,", 1)[1]
        decoded = urllib.parse.unquote(payload)
        root = ET.fromstring(decoded)
        assert root.tag == "{http://www.w3.org/2000/svg}svg"
        assert root.attrib.get("viewBox")

    # Verify the CSS chevron specifically has a <path> with WCAG AA >= 4.5:1 stroke on --bg-input
    chevron_decoded = urllib.parse.unquote(css_svgs[0].split("data:image/svg+xml,", 1)[1])
    chevron_root = ET.fromstring(chevron_decoded)
    paths = chevron_root.findall("{http://www.w3.org/2000/svg}path")
    assert len(paths) == 1
    stroke = paths[0].attrib.get("stroke", "")
    assert re.fullmatch(r"#[0-9a-fA-F]{6}", stroke)
    assert _contrast_ratio(stroke, "#0e151f") >= 4.5

    # 2. CSS Cascade & Specificity order:
    #    @media (prefers-reduced-motion: reduce) MUST come AFTER the spin animation & transitions
    #    and @media (max-width: 640px) MUST come AFTER base desktop sizing rules.
    spin_pos, _ = _extract_css_block_with_pos(
        css,
        r"#refresh-btn\.is-refreshing\s+\.refresh-icon,\s*\.refresh-icon-btn\.is-refreshing\s+\.refresh-icon",
    )
    pill_pos, _ = _extract_css_block_with_pos(css, r"\.live-refresh-pill")
    ghost_pos, _ = _extract_css_block_with_pos(css, r"\.btn-icon-ghost")
    switch_pos, _ = _extract_css_block_with_pos(css, r'\.toggle-control\s+input\[type="checkbox"\]')
    reduced_pos, reduced_block = _extract_css_block_with_pos(
        css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)"
    )
    mobile_pos, mobile_block = _extract_css_block_with_pos(css, r"@media\s*\(max-width:\s*640px\)")

    assert reduced_pos > spin_pos
    assert reduced_pos > pill_pos
    assert reduced_pos > ghost_pos
    assert reduced_pos > switch_pos
    assert "#refresh-btn.is-refreshing .refresh-icon" in reduced_block
    assert '.toggle-control input[type="checkbox"]::after' in reduced_block

    assert mobile_pos > pill_pos
    assert mobile_pos > ghost_pos
    assert mobile_pos > switch_pos
    assert "#refresh-btn" in mobile_block

    # 3. Exhaustive accent budget audit: NO CSS rule referencing #refresh-btn, .refresh-icon-btn,
    #    or .btn-icon-ghost (including hover/focus/active/is-refreshing) may use --accent-strong.
    for match in re.finditer(r"([^{}@]+)\{([^{}]*)\}", css):
        selector, body = match.group(1), match.group(2)
        if any(tok in selector for tok in ("#refresh-btn", ".refresh-icon-btn", ".btn-icon-ghost")):
            assert "--accent-strong" not in body, (
                f"Header ghost refresh rule {selector.strip()!r} must not use --accent-strong"
            )


def test_godel_probe4_r_shortcut_bubbling_focus_asymmetry_and_skip_ui_payload(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: R shortcut child-target/focus-asymmetry & skip_ui crew launch payload."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    title: "",
    isContentEditable: false,
    dataset: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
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
        this.children.push(child);
      }
      return child;
    },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      for (const fn of listeners.get(type) || []) fn(event);
    },
    click() {
      this.dispatch("click", { target: this, preventDefault() {} });
    },
    closest(selector) {
      const wanted = new Set(selector.split(",").map((s) => s.trim().toUpperCase()));
      let cur = this;
      while (cur) {
        if (wanted.has(cur.tagName)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    focus() {},
  };
}

const byId = new Map();
function ensureEl(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createElementMock(tag, id));
  return byId.get(id);
}

const liveToggle = ensureEl("live-refresh-toggle", "button");
const liveDot = createElementMock("span");
liveDot.className = "live-dot";
const liveLabel = ensureEl("live-refresh-label", "span");
liveToggle.appendChild(liveDot);
liveToggle.appendChild(liveLabel);

const refreshInterval = ensureEl("refresh-interval", "select");
const option15 = createElementMock("option");
option15.value = "15";
refreshInterval.appendChild(option15);

const refreshBtn = ensureEl("refresh-btn", "button");
const skipUiSwitch = ensureEl("boss-crew-skip-ui", "input");
skipUiSwitch.setAttribute("role", "switch");
const startCrewBtn = ensureEl("boss-start-crew-btn", "button");
ensureEl("boss-crew-notice", "div").className = "notice-banner hidden";
ensureEl("filter-project", "select");
ensureEl("filter-role", "select");
ensureEl("filter-status", "select");
ensureEl("filter-reset-btn", "button");

const docListeners = new Map();
const bodyEl = createElementMock("body");
const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) { return ensureEl(id); },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text ?? ""), parentElement: null };
  },
  createDocumentFragment() {
    return { nodeType: 11, children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatch(type, event) {
    for (const fn of docListeners.get(type) || []) fn(event);
  },
};

const capturedCrewPosts = [];
async function fetchMock(url, opts = {}) {
  if (String(url).includes("/start-crew")) {
    capturedCrewPosts.push({ url: String(url), method: opts.method, body: JSON.parse(opts.body) });
    return {
      ok: true,
      status: 200,
      json: async () => ({ ticket_key: "TKT-0009", project: "nostromo-hq", pid: 4242 }),
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "bindEvents(); " +
  "globalThis.__hq = { state, els, handleStartCrewClick, renderMarkdownToFragment };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const sandbox = {
  window: {
    location: { hash: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);

(async () => {
  const hq = sandbox.__hq;
  let clicks = 0;
  refreshBtn.click = () => { clicks += 1; };

  function fireKey(key, target, activeEl, extras = {}) {
    documentMock.activeElement = activeEl;
    let prevented = false;
    documentMock.dispatch("keydown", {
      key,
      target,
      defaultPrevented: false,
      isComposing: false,
      keyCode: 82,
      repeat: false,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      preventDefault() { prevented = true; },
      ...extras,
    });
    return prevented;
  }

  // 1. Child elements of #live-refresh-toggle & uppercase Shift+R trigger refresh
  const pLabelChild = fireKey("r", liveLabel, liveToggle);
  const pDotChild = fireKey("R", liveDot, liveToggle);
  const childAndUpperOk = clicks === 2 && pLabelChild && pDotChild;

  // 2. <option> child inside #refresh-interval AND focus-vs-target asymmetry suppress R
  const pOptionChild = fireKey("r", option15, refreshInterval);
  const pFocusSwitch = fireKey("R", bodyEl, skipUiSwitch);
  const pFocusSelect = fireKey("r", bodyEl, refreshInterval);
  const pTextNodeInsideSwitch = fireKey("r", { nodeType: 3, parentElement: skipUiSwitch }, bodyEl);
  const asymmetrySuppressedOk =
    clicks === 2 && !pOptionChild && !pFocusSwitch && !pFocusSelect && !pTextNodeInsideSwitch;

  // 3. Disabled refresh button suppresses R cleanly without calling preventDefault
  refreshBtn.disabled = true;
  const pDisabled = fireKey("r", bodyEl, bodyEl);
  refreshBtn.disabled = false;
  const disabledSuppressedOk = clicks === 2 && !pDisabled;

  // 4. End-to-end skip_ui crew payload binding with role="switch" checkbox (Off and On)
  hq.state.selectedBossTicketId = 9;
  hq.state.selectedBossTicketDetail = { id: 9, ticket_key: "TKT-0009", project: "nostromo-hq" };

  skipUiSwitch.checked = false;
  await hq.handleStartCrewClick();
  skipUiSwitch.checked = true;
  await hq.handleStartCrewClick();

  const skipUiPayloadOk =
    capturedCrewPosts.length === 2 &&
    capturedCrewPosts[0].url === "/api/tickets/9/start-crew" &&
    capturedCrewPosts[0].body.skip_ui === false &&
    capturedCrewPosts[1].body.skip_ui === true;

  // 5. Dynamic Markdown task checkbox factory verification (read-only + aria-label + className)
  const frag = hq.renderMarkdownToFragment("- [ ] Unchecked item\n- [x] Checked item", "");
  const checkboxes = [];
  (function walk(node) {
    if (!node) return;
    if (node.tagName === "INPUT") checkboxes.push(node);
    for (const c of node.children || []) walk(c);
  })(frag);
  const mdTaskCheckboxesOk =
    checkboxes.length === 2 &&
    checkboxes[0].className === "md-task-checkbox" &&
    checkboxes[0].disabled === true &&
    checkboxes[0].checked === false &&
    checkboxes[0].tabIndex === -1 &&
    checkboxes[0].getAttribute("aria-label") === "Incomplete task" &&
    checkboxes[1].className === "md-task-checkbox" &&
    checkboxes[1].disabled === true &&
    checkboxes[1].checked === true &&
    checkboxes[1].tabIndex === -1 &&
    checkboxes[1].getAttribute("aria-label") === "Completed task";

  console.log(JSON.stringify({
    childAndUpperOk,
    asymmetrySuppressedOk,
    disabledSuppressedOk,
    skipUiPayloadOk,
    mdTaskCheckboxesOk,
  }));
})().catch((err) => { console.error(err); process.exit(1); });
"""

    result = _run_node_harness(js, harness_js)
    assert result == {
        "childAndUpperOk": True,
        "asymmetrySuppressedOk": True,
        "disabledSuppressedOk": True,
        "skipUiPayloadOk": True,
        "mdTaskCheckboxesOk": True,
    }


def test_godel_probe5_missing_dom_node_resilience_and_strict_static_cache_parity(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Null/detached header node safety & strict v7 no-cache hygiene."""
    client = _make_client(tmp_path)
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text

    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None
    assert js_match is not None

    js_resp = client.get(js_match.group(0))
    css_resp = client.get(css_match.group(0))
    js_raw = client.get("/static/app.js")
    css_raw = client.get("/static/styles.css")
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert js_raw.headers.get("cache-control") == "no-cache"
    assert css_raw.headers.get("cache-control") == "no-cache"
    assert js_resp.content == js_raw.content
    assert css_resp.content == css_raw.content
    assert css_match.group(1) == hashlib.sha256(css_raw.content).hexdigest()[:8]
    assert js_match.group(1) == hashlib.sha256(js_raw.content).hexdigest()[:8]
    assert "http://" not in js_resp.text and "https://" not in js_resp.text
    assert "http://" not in css_resp.text and "https://" not in css_resp.text

    # V8 proof: calling live refresh helpers when header DOM nodes are null never throws.
    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function makeStubEl(tag = "div") {
  return {
    nodeType: 1, tagName: tag.toUpperCase(), value: "", checked: false, disabled: false,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute() {}, getAttribute() { return null; }, addEventListener() {},
    children: [], appendChild() {}, dataset: {},
  };
}

const documentMock = {
  body: makeStubEl("body"),
  activeElement: null,
  getElementById(id) {
    const omitted = [
      "live-refresh-pill",
      "live-refresh-toggle",
      "live-refresh-label",
      "refresh-interval",
    ];
    if (omitted.includes(id)) {
      return null;
    }
    return makeStubEl();
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return makeStubEl(tag); },
  createTextNode(t) { return { nodeType: 3, textContent: String(t) }; },
  createDocumentFragment() { return { nodeType: 11, children: [], appendChild() {} }; },
  addEventListener() {},
};

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "bindEvents(); applyAutoRefreshSchedule(); " +
  "globalThis.__hq = { state, toggleLiveRefresh, setRefreshIntervalSeconds, " +
  "syncLiveRefreshUi };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);

const activeTimers = new Set();
let nextId = 1;
const sandbox = {
  window: {
    location: { hash: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval() { const id = nextId++; activeTimers.add(id); return id; },
    clearInterval(id) { activeTimers.delete(id); },
  },
  document: documentMock,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);

const hq = sandbox.__hq;
hq.toggleLiveRefresh(); // pause
const pausedOk = hq.state.autoRefreshEnabled === false && activeTimers.size === 0;
hq.toggleLiveRefresh(); // resume 15s
const resumedOk =
  hq.state.autoRefreshEnabled === true &&
  hq.state.intervalSeconds === 15 &&
  activeTimers.size === 1;
hq.setRefreshIntervalSeconds("5");
const set5Ok = hq.state.intervalSeconds === 5 && activeTimers.size === 1;
hq.setRefreshIntervalSeconds("0");
const offOk = hq.state.autoRefreshEnabled === false && activeTimers.size === 0;

console.log(JSON.stringify({ pausedOk, resumedOk, set5Ok, offOk }));
"""
    result = _run_node_harness(js_resp.text, harness_js)
    assert result == {
        "pausedOk": True,
        "resumedOk": True,
        "set5Ok": True,
        "offOk": True,
    }
