"""Tests for TKT-0009: Header Live Refresh Pill, Ghost Refresh Icon & Dark Switches."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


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


def _extract_css_block(css: str, selector_pattern: str) -> str:
    match = re.search(rf"{selector_pattern}\s*\{{", css)
    assert match is not None, f"CSS rule matching {selector_pattern!r} not found"
    idx = match.end() - 1
    depth = 0
    for pos in range(idx, len(css)):
        ch = css[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[match.start() : pos + 1]
    raise AssertionError(f"Unclosed CSS block for {selector_pattern!r}")


class _HeaderAndControlsParser(HTMLParser):
    """Inspect header refresh controls, primary CTA buttons, checkboxes, and assets."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.all_ids: list[str] = []
        self.primary_buttons: list[str | None] = []
        self.checkboxes: list[dict[str, str | None]] = []
        self.refresh_interval_options: list[tuple[str | None, str, bool]] = []
        self.live_toggle_children: list[tuple[str, dict[str, str | None]]] = []
        self.refresh_btn_children: list[tuple[str, dict[str, str | None]]] = []
        self.refresh_btn_text = ""
        self.live_label_text = ""
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.classes_seen: set[str] = set()

        self._in_refresh_interval = False
        self._in_option = False
        self._cur_opt_value: str | None = None
        self._cur_opt_selected = False
        self._cur_opt_text: list[str] = []
        self._in_live_toggle = False
        self._in_live_label = False
        self._in_refresh_btn = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        elem_id = amap.get("id")
        if elem_id:
            self.all_ids.append(elem_id)
            self.elements_by_id[elem_id] = (lower, amap)

        cls_list = (amap.get("class") or "").split()
        self.classes_seen.update(cls_list)

        if lower == "button" and "btn-primary" in cls_list:
            self.primary_buttons.append(elem_id)

        if lower == "input" and (amap.get("type") or "").lower() == "checkbox":
            self.checkboxes.append(amap)

        if lower == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))

        if lower == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))

        if lower == "select" and elem_id == "refresh-interval":
            self._in_refresh_interval = True
        elif self._in_refresh_interval and lower == "option":
            self._in_option = True
            self._cur_opt_value = amap.get("value")
            self._cur_opt_selected = "selected" in amap
            self._cur_opt_text = []

        if lower == "button" and elem_id == "live-refresh-toggle":
            self._in_live_toggle = True
        elif self._in_live_toggle:
            self.live_toggle_children.append((lower, amap))
            if elem_id == "live-refresh-label":
                self._in_live_label = True

        if lower == "button" and elem_id == "refresh-btn":
            self._in_refresh_btn = True
        elif self._in_refresh_btn:
            self.refresh_btn_children.append((lower, amap))

    def handle_data(self, data: str) -> None:
        if self._in_option:
            self._cur_opt_text.append(data)
        if self._in_live_label:
            self.live_label_text += data
        if self._in_refresh_btn:
            self.refresh_btn_text += data

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "option" and self._in_option:
            self.refresh_interval_options.append(
                (self._cur_opt_value, "".join(self._cur_opt_text).strip(), self._cur_opt_selected)
            )
            self._in_option = False
        elif lower == "select" and self._in_refresh_interval:
            self._in_refresh_interval = False
        elif lower == "span" and self._in_live_label:
            self._in_live_label = False
        elif lower == "button" and self._in_live_toggle:
            self._in_live_toggle = False
        elif lower == "button" and self._in_refresh_btn:
            self._in_refresh_btn = False


def test_html_unified_live_pill_ghost_refresh_dark_switch_and_accent_budget(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4, AC-5, AC-8: Header Live pill, ghost refresh icon, switch role, and v7."""
    client = _make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    html = resp.text

    parser = _HeaderAndControlsParser()
    parser.feed(html)

    # Unique IDs & content-hash cache-busting parity
    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    # Legacy 3-widget cluster completely removed
    assert "auto-refresh-toggle" not in parser.elements_by_id
    assert "refresh-control-group" not in parser.classes_seen

    # AC-1: Unified Live status pill
    pill_tag, pill_attrs = parser.elements_by_id["live-refresh-pill"]
    assert pill_tag == "div"
    pill_classes = (pill_attrs.get("class") or "").split()
    assert "live-refresh-pill" in pill_classes
    assert "is-live" in pill_classes

    toggle_tag, toggle_attrs = parser.elements_by_id["live-refresh-toggle"]
    assert toggle_tag == "button"
    assert toggle_attrs.get("type") == "button"
    assert toggle_attrs.get("aria-pressed") == "true"
    assert toggle_attrs.get("aria-label") == "Pause auto-refresh"
    assert toggle_attrs.get("data-tooltip") == "Pause auto-refresh"
    assert toggle_attrs.get("title") is None
    assert parser.live_label_text.strip() == "Live"
    assert any(
        child_tag == "span"
        and "live-dot" in (child_attrs.get("class") or "").split()
        and child_attrs.get("aria-hidden") == "true"
        for child_tag, child_attrs in parser.live_toggle_children
    )
    assert "live-pill-sep" in parser.classes_seen

    # Interval select options in exact spec order: 5s, 15s (selected), 30s, Off
    sel_tag, sel_attrs = parser.elements_by_id["refresh-interval"]
    assert sel_tag == "select"
    assert sel_attrs.get("aria-label") == "Auto-refresh interval"
    assert parser.refresh_interval_options == [
        ("5", "5s", False),
        ("15", "15s", True),
        ("30", "30s", False),
        ("0", "Off", False),
    ]

    # AC-3: Quiet ghost refresh icon button
    btn_tag, btn_attrs = parser.elements_by_id["refresh-btn"]
    assert btn_tag == "button"
    assert btn_attrs.get("type") == "button"
    btn_classes = (btn_attrs.get("class") or "").split()
    assert "btn-icon-ghost" in btn_classes
    assert "refresh-icon-btn" in btn_classes
    assert "btn-primary" not in btn_classes
    assert btn_attrs.get("aria-label") == "Refresh dashboard"
    assert btn_attrs.get("data-tooltip") == "Refresh dashboard (R)"
    assert btn_attrs.get("title") is None
    assert btn_attrs.get("aria-keyshortcuts") == "r"
    assert parser.refresh_btn_text.strip() == "↻"
    assert any(
        child_tag == "span"
        and "refresh-icon" in (child_attrs.get("class") or "").split()
        and child_attrs.get("aria-hidden") == "true"
        for child_tag, child_attrs in parser.refresh_btn_children
    )

    # AC-5: Strict Accent Budget — only Start Crew and Send Message carry btn-primary
    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]

    # AC-4: Every static checkbox in index.html is a styled dark CSS role="switch"
    assert len(parser.checkboxes) == 5
    checkbox_ids = {cb.get("id") for cb in parser.checkboxes}
    assert checkbox_ids == {
        "overview-autopilot-switch",
        "boss-autopilot-switch",
        "boss-crew-skip-ui",
        "ds-pragmatic-restyle-switch",
        "ds-custom-restyle-switch",
    }
    for cb in parser.checkboxes:
        assert cb.get("role") == "switch"


def test_css_dark_switches_zero_raw_checkboxes_contrast_reduced_motion_and_mobile(
    tmp_path: Path,
) -> None:
    """AC-3, AC-4, AC-5, AC-7, AC-8: CSS dark-mode switch/checkbox rules, contrast & parity."""
    client = _make_client(tmp_path)

    index_html = client.get("/").text
    css_match = re.search(r"/static/styles\.css\?v=[0-9a-f]{8}", index_html)
    js_match = re.search(r"/static/app\.js\?v=[0-9a-f]{8}", index_html)
    assert css_match is not None and js_match is not None

    for versioned_url, bare_url in (
        (css_match.group(0), "/static/styles.css"),
        (js_match.group(0), "/static/app.js"),
    ):
        v_resp = client.get(versioned_url)
        b_resp = client.get(bare_url)
        assert v_resp.status_code == 200
        assert b_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == b_resp.content
        assert versioned_url == f"{bare_url}?v={hashlib.sha256(b_resp.content).hexdigest()[:8]}"
        assert "http://" not in v_resp.text
        assert "https://" not in v_resp.text

    css = client.get("/static/styles.css").text
    assert css.count("{") == css.count("}")

    # Global dark color-scheme for native popups & scrollbars
    root_block = _extract_css_block(css, r":root")
    assert "color-scheme: dark;" in root_block

    # Legacy header refresh box removed
    assert ".refresh-control-group" not in css

    # Ghost icon button has zero --accent-strong fill and spins inner .refresh-icon smoothly
    ghost_block = _extract_css_block(css, r"\.btn-icon-ghost")
    assert "background-color: transparent;" in ghost_block
    assert "--accent-strong" not in ghost_block
    assert "@keyframes spin-refresh" in css
    assert "animation: spin-refresh" in css

    # Every checkbox selector in the app explicitly disables raw native checkbox chrome
    for selector in (
        r'\.toggle-control\s+input\[type="checkbox"\]',
        r"\.md-preview\s+\.md-task-checkbox",
        r"\.md-prose\s+\.md-task-checkbox",
    ):
        block = _extract_css_block(css, selector)
        assert "appearance: none;" in block
        assert "-webkit-appearance: none;" in block

    # Custom dark toggle switch Off/On/Focus/Disabled styling
    switch_block = _extract_css_block(css, r'\.toggle-control\s+input\[type="checkbox"\]')
    assert "border-radius: 999px;" in switch_block
    assert "background-color: #162030;" in switch_block
    assert "border: 1px solid #526d90;" in switch_block
    assert '.toggle-control input[type="checkbox"]::after' in css
    assert '.toggle-control input[type="checkbox"]:checked::after' in css
    assert '.toggle-control input[type="checkbox"]:disabled' in css

    # Dark <option> styling and inline SVG chevron without raw http://
    select_block = _extract_css_block(css, r"\.live-interval-select")
    assert "appearance: none;" in select_block
    assert "data:image/svg+xml" in select_block
    assert ".live-interval-select option" in css

    # Focus-visible outlines on all new interactive header & switch controls
    for focus_target in (
        "#live-refresh-toggle:focus-visible",
        "#refresh-interval:focus-visible",
        ".btn-icon-ghost:focus-visible",
        '.toggle-control input[type="checkbox"]:focus-visible',
    ):
        assert focus_target in css

    # Reduced-motion block disables spin animation and transitions
    reduced_block = _extract_css_block(css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
    assert "#refresh-btn.is-refreshing .refresh-icon" in reduced_block
    assert "animation: none;" in reduced_block
    assert "transition: none;" in reduced_block

    # Mobile breakpoint guarantees >= 36px touch targets
    mobile_block = _extract_css_block(css, r"@media\s*\(max-width:\s*640px\)")
    assert ".live-refresh-pill" in mobile_block
    assert ".btn-icon-ghost.refresh-icon-btn" in mobile_block
    assert ".toggle-control.boss-crew-skip-toggle" in mobile_block
    assert "min-height: 36px;" in mobile_block

    # Verified WCAG AA contrast thresholds from DESIGN.md
    assert _contrast_ratio("#eef3f9", "#0e151f") >= 4.5  # Live label on --bg-input
    assert _contrast_ratio("#aec0d6", "#0e151f") >= 4.5  # Paused label & select on --bg-input
    assert _contrast_ratio("#93a7bf", "#0e151f") >= 4.5  # · separator on --bg-input
    assert _contrast_ratio("#4ade80", "#0e151f") >= 3.0  # Active green dot
    assert _contrast_ratio("#64748b", "#0e151f") >= 3.0  # Paused muted dot
    assert _contrast_ratio("#aec0d6", "#121a24") >= 4.5  # Ghost icon on --bg-panel
    assert _contrast_ratio("#eef3f9", "#1d293b") >= 4.5  # Ghost icon hover on --bg-hover
    assert _contrast_ratio("#526d90", "#182231") >= 3.0  # Unchecked switch/checkbox border
    assert _contrast_ratio("#cbd5e1", "#162030") >= 3.0  # Off thumb on track
    assert _contrast_ratio("#ffffff", "#1763b0") >= 4.5  # On thumb / CTA text on --accent-strong
    assert _contrast_ratio("#5cb8ff", "#121a24") >= 3.0  # Focus-visible outline


def test_behavioral_live_pill_state_machine_timer_hygiene_spin_and_r_shortcut(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, AC-6: V8 behavioral proof of polling state machine, spin recovery & R guards."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Ensure zero stale auto-refresh-toggle references remain in app.js
    assert "auto-refresh-toggle" not in js
    assert "autoRefreshToggle" not in js

    node_bin = _find_node_binary()
    if node_bin is None:
        return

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

ensureEl("live-refresh-pill", "div").className = "live-refresh-pill is-live";
const liveToggle = ensureEl("live-refresh-toggle", "button");
liveToggle.setAttribute("aria-pressed", "true");
liveToggle.setAttribute("aria-label", "Pause auto-refresh");
liveToggle.setAttribute("data-tooltip", "Pause auto-refresh");
const liveLabel = ensureEl("live-refresh-label", "span");
liveLabel.textContent = "Live";
liveToggle.appendChild(liveLabel);

const refreshInterval = ensureEl("refresh-interval", "select");
refreshInterval.value = "15";

const refreshBtn = ensureEl("refresh-btn", "button");
refreshBtn.className = "btn-icon-ghost refresh-icon-btn";
refreshBtn.setAttribute("data-tooltip", "Refresh dashboard (R)");
refreshBtn.setAttribute("aria-label", "Refresh dashboard");
refreshBtn.setAttribute("aria-keyshortcuts", "r");
const refreshIcon = createElementMock("span");
refreshIcon.className = "refresh-icon";
refreshIcon.textContent = "↻";
refreshBtn.appendChild(refreshIcon);

ensureEl("boss-crew-skip-ui", "input");
ensureEl("boss-dialogue-input", "textarea");
ensureEl("filter-project", "select");
ensureEl("filter-role", "select");
ensureEl("filter-status", "select");
ensureEl("filter-reset-btn", "button");

const docListeners = new Map();
const bodyEl = createElementMock("body");
const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) {
    return ensureEl(id);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text ?? ""), parentElement: null };
  },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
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
const activeTimers = new Map();
let maxConcurrentTimers = 0;
let clearCount = 0;
let setCount = 0;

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
  "setRefreshIntervalSeconds, handleGlobalKeydown };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const sandbox = {
  window: {
    location: { hash: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval(fn, ms) {
      const id = nextTimerId++;
      setCount += 1;
      activeTimers.set(id, ms);
      if (activeTimers.size > maxConcurrentTimers) maxConcurrentTimers = activeTimers.size;
      return id;
    },
    clearInterval(id) {
      clearCount += 1;
      activeTimers.delete(id);
    },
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
  const pill = byId.get("live-refresh-pill");

  // 1. Initial load: active at 15s, single timer
  const initOk =
    hq.state.autoRefreshEnabled === true &&
    hq.state.intervalSeconds === 15 &&
    hq.state.lastActiveIntervalSeconds === 15 &&
    pill.classList.contains("is-live") &&
    !pill.classList.contains("is-paused") &&
    liveToggle.getAttribute("aria-pressed") === "true" &&
    liveLabel.textContent === "Live" &&
    refreshInterval.value === "15" &&
    activeTimers.size === 1 &&
    Array.from(activeTimers.values())[0] === 15000;

  // 2. Click toggle -> pause (select="0", Paused, 0 active timers)
  liveToggle.click();
  const pausedOk =
    hq.state.autoRefreshEnabled === false &&
    hq.state.intervalSeconds === 0 &&
    hq.state.lastActiveIntervalSeconds === 15 &&
    pill.classList.contains("is-paused") &&
    !pill.classList.contains("is-live") &&
    liveToggle.getAttribute("aria-pressed") === "false" &&
    liveToggle.getAttribute("data-tooltip") === "Resume auto-refresh (15s)" &&
    liveToggle.getAttribute("aria-label") === "Resume auto-refresh (15s)" &&
    !liveToggle.getAttribute("title") &&
    liveLabel.textContent === "Paused" &&
    refreshInterval.value === "0" &&
    activeTimers.size === 0;

  // 3. Click toggle again -> resumes 15s
  liveToggle.click();
  const resumed15Ok =
    hq.state.autoRefreshEnabled === true &&
    hq.state.intervalSeconds === 15 &&
    pill.classList.contains("is-live") &&
    liveToggle.getAttribute("aria-pressed") === "true" &&
    liveToggle.getAttribute("data-tooltip") === "Pause auto-refresh" &&
    liveToggle.getAttribute("aria-label") === "Pause auto-refresh" &&
    !liveToggle.getAttribute("title") &&
    liveLabel.textContent === "Live" &&
    refreshInterval.value === "15" &&
    activeTimers.size === 1 &&
    Array.from(activeTimers.values())[0] === 15000;

  // 4. Select 5s -> pause -> resume MUST restore 5s (not 15s)
  refreshInterval.value = "5";
  refreshInterval.dispatch("change");
  const set5Ok =
    hq.state.intervalSeconds === 5 &&
    hq.state.lastActiveIntervalSeconds === 5 &&
    activeTimers.size === 1 &&
    Array.from(activeTimers.values())[0] === 5000;

  liveToggle.click();
  const paused5TitleOk =
    liveToggle.getAttribute("data-tooltip") === "Resume auto-refresh (5s)" &&
    activeTimers.size === 0;

  liveToggle.click();
  const resumed5Ok =
    hq.state.intervalSeconds === 5 &&
    refreshInterval.value === "5" &&
    activeTimers.size === 1 &&
    Array.from(activeTimers.values())[0] === 5000;

  // 5. Select Off ("0") -> pause preserving 5s -> click toggle resumes 5s
  refreshInterval.value = "0";
  refreshInterval.dispatch("change");
  const selectOffOk =
    hq.state.autoRefreshEnabled === false &&
    hq.state.intervalSeconds === 0 &&
    hq.state.lastActiveIntervalSeconds === 5 &&
    liveLabel.textContent === "Paused" &&
    liveToggle.getAttribute("data-tooltip") === "Resume auto-refresh (5s)" &&
    activeTimers.size === 0;

  liveToggle.click();
  const resumeFromOffOk =
    hq.state.autoRefreshEnabled === true &&
    hq.state.intervalSeconds === 5 &&
    refreshInterval.value === "5" &&
    activeTimers.size === 1 &&
    Array.from(activeTimers.values())[0] === 5000;

  // 6. Rapid 10x toggles never leak timers
  for (let i = 0; i < 10; i += 1) {
    liveToggle.click();
  }
  const rapidNoLeakOk = maxConcurrentTimers === 1 && activeTimers.size === 1;

  // 7. Refresh spin animation & attribute/icon preservation on HTTP 500 and network reject
  const p500 = hq.refreshDashboard();
  const inFlightSpinOk =
    refreshBtn.disabled === true &&
    refreshBtn.classList.contains("is-refreshing") &&
    refreshBtn.children.length === 1 &&
    refreshBtn.children[0].className === "refresh-icon" &&
    refreshBtn.children[0].textContent === "↻";
  pendingFetches.shift().resolve({ ok: false, status: 500, json: async () => ({}) });
  await p500;
  const recovered500Ok =
    refreshBtn.disabled === false &&
    !refreshBtn.classList.contains("is-refreshing") &&
    refreshBtn.getAttribute("data-tooltip") === "Refresh dashboard (R)" &&
    refreshBtn.getAttribute("aria-label") === "Refresh dashboard" &&
    refreshBtn.getAttribute("aria-keyshortcuts") === "r" &&
    refreshBtn.children.length === 1 &&
    refreshBtn.children[0].textContent === "↻";

  const pReject = hq.refreshDashboard();
  pendingFetches.shift().reject(new Error("Network down"));
  await pReject;
  const recoveredRejectOk =
    refreshBtn.disabled === false &&
    !refreshBtn.classList.contains("is-refreshing") &&
    refreshBtn.children.length === 1 &&
    refreshBtn.children[0].textContent === "↻";

  // 8. R keyboard shortcut matrix
  let clickTriggers = 0;
  const origClick = refreshBtn.click.bind(refreshBtn);
  refreshBtn.click = () => { clickTriggers += 1; };

  function fireR(target, activeEl, extras = {}) {
    documentMock.activeElement = activeEl;
    let prevented = false;
    documentMock.dispatch("keydown", {
      key: "r",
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

  // Suppressed on <select id="refresh-interval"> and <input id="boss-crew-skip-ui">
  const beforeSuppressed = clickTriggers;
  const pSel = fireR(refreshInterval, refreshInterval);
  const pSwitch = fireR(byId.get("boss-crew-skip-ui"), byId.get("boss-crew-skip-ui"));
  const pTextarea = fireR(byId.get("boss-dialogue-input"), byId.get("boss-dialogue-input"));
  const pCtrl = fireR(bodyEl, bodyEl, { ctrlKey: true });
  const suppressedOk =
    clickTriggers === beforeSuppressed && !pSel && !pSwitch && !pTextarea && !pCtrl;

  // Allowed on body and on #live-refresh-toggle (<button>)
  const pBody = fireR(bodyEl, bodyEl);
  const pLiveBtn = fireR(liveToggle, liveToggle);
  const allowedOk = clickTriggers === beforeSuppressed + 2 && pBody && pLiveBtn;
  refreshBtn.click = origClick;

  console.log(JSON.stringify({
    initOk,
    pausedOk,
    resumed15Ok,
    set5Ok,
    paused5TitleOk,
    resumed5Ok,
    selectOffOk,
    resumeFromOffOk,
    rapidNoLeakOk,
    inFlightSpinOk,
    recovered500Ok,
    recoveredRejectOk,
    suppressedOk,
    allowedOk,
  }));
})().catch((err) => { console.error(err); process.exit(1); });
"""

    proc = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)
    assert out == {
        "initOk": True,
        "pausedOk": True,
        "resumed15Ok": True,
        "set5Ok": True,
        "paused5TitleOk": True,
        "resumed5Ok": True,
        "selectOffOk": True,
        "resumeFromOffOk": True,
        "rapidNoLeakOk": True,
        "inFlightSpinOk": True,
        "recovered500Ok": True,
        "recoveredRejectOk": True,
        "suppressedOk": True,
        "allowedOk": True,
    }
