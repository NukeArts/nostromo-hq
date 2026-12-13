"""Tests for TKT-0082: Holistic UI Designer Audit & Visual Polish Across nostromo-hq."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def _srgb_channel(hex_pair: str) -> float:
    val = int(hex_pair, 16) / 255.0
    return val / 12.92 if val <= 0.03928 else ((val + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    r = _srgb_channel(clean[0:2])
    g = _srgb_channel(clean[2:4])
    b = _srgb_channel(clean[4:6])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _extract_block(css: str, pattern: str) -> str:
    matches = re.findall(rf"{pattern}\s*\{{([^}}]+)\}}", css)
    assert matches, f"CSS block not found for pattern: {pattern}"
    return "\n".join(matches)


def test_des1_decluttered_header_and_contextual_text_size_sync() -> None:
    """DES-1: Zero A+ in header; contextual A+ aligns at 30px and syncs across surfaces."""
    html = (materialized_index_html_path()).read_text(encoding="utf-8")
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    header_section = html.split('<div class="header-controls"', 1)[1].split("</header>", 1)[0]
    assert "js-text-size-toggle" not in header_section
    assert "text-size-toggle-btn" not in header_section
    assert html.count("js-text-size-toggle") >= 3
    assert "reportTextSizeBtn" in js

    # Desktop height alignment: A+, Rendered|Raw, and tab buttons all align on 30px
    text_btn_block = _extract_block(css, r"\n\.text-size-btn")
    assert "min-height: 30px;" in text_btn_block
    assert "height: 30px;" in text_btn_block
    mode_toggle_block = _extract_block(css, r"\.artifact-mode-toggle")
    assert "min-height: 30px;" in mode_toggle_block
    proj_btn_block = _extract_block(css, r"\.artifact-project-btn")
    assert "min-height: 30px;" in proj_btn_block

    # Invalid ?textSize= values are ignored by zero-flash bootstrap script
    assert 'qTextSize === "large" || qTextSize === "normal"' in html

    # Node runtime verification of multi-button sync & persistence
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(process.argv[1], "utf8");

class ClassList {
  constructor() { this._s = new Set(); }
  add(...xs) { xs.forEach(x => x && this._s.add(x)); }
  remove(...xs) { xs.forEach(x => this._s.delete(x)); }
  toggle(x, f) {
    const on = f === undefined ? !this._s.has(x) : Boolean(f);
    if (on) this._s.add(x); else this._s.delete(x);
    return on;
  }
  contains(x) { return this._s.has(x); }
}
class Elem {
  constructor(tag, id = "") {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.classList = new ClassList();
    this.attrs = {};
    this.style = {};
    this.dataset = {};
    this.children = [];
    this.childNodes = this.children;
    this.textContent = "";
    this.listeners = {};
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  appendChild(c) { this.children.push(c); return c; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
}

const storage = Object.create(null);
const toggles = [new Elem("button", "t1"), new Elem("button", "t2"), new Elem("button", "t3")];
const docEl = new Elem("html");
let openedUrl = "";
const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { protocol: "http:", hostname: "localhost", hash: "" },
  localStorage: {
    getItem: (k) => (k in storage ? storage[k] : null),
    setItem: (k, v) => { storage[k] = String(v); },
  },
  open: (u) => { openedUrl = u; },
  addEventListener: () => {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: () => 1,
  clearTimeout: () => {},
};
const doc = {
  documentElement: docEl,
  body: new Elem("body"),
  getElementById: () => new Elem("div"),
  querySelectorAll: (sel) => (sel === ".js-text-size-toggle" ? toggles : []),
  querySelector: () => null,
  createElement: (t) => new Elem(t),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  "window.__t = { state, applyHqTextSize, toggleHqTextSize, openTicketInTracker }; })();"
);
vm.runInNewContext(instrumented, {
  window: win, document: doc, URL, URLSearchParams, console,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
});
const api = win.__t;
api.toggleHqTextSize();
assert.strictEqual(docEl.getAttribute("data-text-size"), "large");
assert.strictEqual(storage["nostromo-hq-text-size"], "large");
for (const b of toggles) {
  assert.strictEqual(b.textContent, "A−");
  assert.strictEqual(b.getAttribute("aria-pressed"), "true");
  assert.strictEqual(b.classList.contains("is-active"), true);
}
api.openTicketInTracker("TKT-0082");
assert.ok(openedUrl.includes("textSize=large"), `Expected textSize=large in ${openedUrl}`);
api.toggleHqTextSize();
assert.strictEqual(docEl.getAttribute("data-text-size"), null);
assert.strictEqual(storage["nostromo-hq-text-size"], "normal");
for (const b of toggles) {
  assert.strictEqual(b.textContent, "A+");
  assert.strictEqual(b.getAttribute("aria-pressed"), "false");
}
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_des2_light_dark_switches_and_wcag_aa_contrast() -> None:
    """DES-2: Light switches, dirty pill, hover states, and reading/diff tokens >= 4.5:1."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")

    # Light-theme switch specificity fix (unchecked + checked track & thumb)
    light_sw = _extract_block(
        css,
        r'html\[data-theme="light"\] \.toggle-control input\[type="checkbox"\]',
    )
    assert "#e2e8f0" in light_sw
    light_sw_thumb = _extract_block(
        css,
        r'html\[data-theme="light"\] \.toggle-control input\[type="checkbox"\]::after',
    )
    assert "#64748b" in light_sw_thumb
    light_sw_checked = _extract_block(
        css,
        r'html\[data-theme="light"\] \.toggle-control input\[type="checkbox"\]:checked',
    )
    assert "var(--accent-strong)" in light_sw_checked
    light_sw_checked_thumb = _extract_block(
        css,
        r'html\[data-theme="light"\] \.toggle-control input\[type="checkbox"\]:checked::after',
    )
    assert "#ffffff" in light_sw_checked_thumb

    # Theme-aware variables replace hard-coded dark hexes
    live_hover = _extract_block(css, r"\.live-status-btn:hover")
    assert "var(--text-primary)" in live_hover
    assert "#ffffff" not in live_hover

    dirty_expanded = _extract_block(
        css,
        r"\.workspace-badges \.dirty-pill-btn\.is-expanded,\s*"
        r'\.workspace-badges \.dirty-pill-btn\[aria-expanded="true"\]',
    )
    assert "var(--warn-bg-active)" in dirty_expanded
    assert "#4a3811" not in dirty_expanded

    assert 'html[data-theme="light"] .live-interval-select' in css
    assert 'html[data-theme="light"] .boss-rerun-done-cancel-btn:hover:not(:disabled)' in css
    assert 'html[data-theme="light"] .crew-friction.is-danger .md-inline-code' in css
    assert "var(--spotlight-bg)" in css

    # WCAG AA >= 4.5:1 contrast across all new Dark and Light reading/diff/state token pairs
    light_block = _extract_block(css, r'html\[data-theme="light"\]')
    dark_block = _extract_block(css, r"\n:root")
    light_tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", light_block))
    dark_tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", dark_block))

    for theme_name, pal in (("dark", dark_tokens), ("light", light_tokens)):
        pairs = [
            ("inline code", pal["--code-inline-text"], pal["--code-inline-bg"]),
            ("dirty pill active", pal["--warn-text-active"], pal["--warn-bg-active"]),
            ("diff add", pal["--diff-add-text"], pal["--diff-add-bg"]),
            ("diff del", pal["--diff-del-text"], pal["--diff-del-bg"]),
            ("diff hunk", pal["--diff-hunk-text"], pal["--diff-hunk-bg"]),
            ("diff meta on canvas", pal["--diff-meta-text"], pal["--bg-canvas"]),
        ]
        for label, fg, bg in pairs:
            ratio = _contrast_ratio(fg, bg)
            assert ratio >= 4.5, (
                f"{theme_name} {label} failed WCAG AA: {ratio:.2f}:1 ({fg} on {bg})"
            )


def test_des3_semantic_inline_git_diff_renderer() -> None:
    """DES-3: Unified git diff renders semantic add/del/hunk/meta/ctx lines safely."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    assert "innerHTML" not in js
    assert "function renderUnifiedDiffLines(" in js

    for cls in (
        ".workspace-dirty-diff-line.is-add",
        ".workspace-dirty-diff-line.is-del",
        ".workspace-dirty-diff-line.is-hunk",
        ".workspace-dirty-diff-line.is-meta",
        ".workspace-dirty-diff-line.is-ctx",
    ):
        assert cls in css

    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(process.argv[1], "utf8");
class Elem {
  constructor(tag) {
    this.tagName = tag;
    this.className = "";
    this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false };
    this.style = {};
    this.dataset = {};
    this.textContent = "";
    this.children = [];
    this.childNodes = this.children;
  }
  appendChild(c) {
    if (c && c.nodeType === 11) {
      for (const x of c.children) this.children.push(x);
      return c;
    }
    this.children.push(c);
    return c;
  }
  replaceChildren(...ns) { this.children = []; for (const n of ns) this.appendChild(n); }
  setAttribute() {}
  getAttribute() { return null; }
  addEventListener() {}
  querySelectorAll() { return []; }
  querySelector() { return null; }
}
const doc = {
  documentElement: new Elem("html"),
  body: new Elem("body"),
  getElementById: () => new Elem("div"),
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (t) => new Elem(t),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => { const f = new Elem("frag"); f.nodeType = 11; return f; },
  addEventListener: () => {},
};
const win = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  addEventListener: () => {}, matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  "window.__t = { renderUnifiedDiffLines }; })();"
);
vm.runInNewContext(instrumented, {
  window: win, document: doc, URL, URLSearchParams, console,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
});
const pre = new Elem("pre");
const diff = [
  "diff --git a/a.py b/a.py",
  "--- a/a.py",
  "+++ b/a.py",
  "@@ -1,2 +1,2 @@",
  "-<script>alert(1)</script>",
  "+print('ok')",
  " unchanged",
].join("\n");
win.__t.renderUnifiedDiffLines(pre, diff);
const classes = pre.children.map(c => c.className);
assert.deepStrictEqual(classes, [
  "workspace-dirty-diff-line is-meta",
  "workspace-dirty-diff-line is-meta",
  "workspace-dirty-diff-line is-meta",
  "workspace-dirty-diff-line is-hunk",
  "workspace-dirty-diff-line is-del",
  "workspace-dirty-diff-line is-add",
  "workspace-dirty-diff-line is-ctx",
]);
assert.strictEqual(pre.children[4].textContent, "-<script>alert(1)</script>");
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_des4_calm_markdown_typography_and_quiet_inline_code() -> None:
    """DES-4: Comfortable >= 15px Markdown scale (>= 17px large), 14px tables, calm code."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")

    prose = _extract_block(css, r"\n\.md-prose")
    assert "font-size: 15px;" in prose
    assert "line-height: 1.65;" in prose

    large_prose = _extract_block(
        css,
        r'html\[data-text-size="large"\] \.md-prose,\s*'
        r'html\[data-text-size="large"\] \.md-preview',
    )
    assert "font-size: 17.5px;" in large_prose

    for selector in (
        r"\.md-preview code,\s*\.md-preview \.md-inline-code",
        r"\.md-prose code,\s*\.md-prose \.md-inline-code",
    ):
        block = _extract_block(css, selector)
        assert "background-color: var(--code-inline-bg);" in block
        assert "color: var(--code-inline-text);" in block
        assert "border: none;" in block

    assert "font-size: 20px;" in _extract_block(css, r"\.md-preview h1")
    assert "font-size: 17px;" in _extract_block(css, r"\.md-preview h2")
    assert "font-size: 15px;" in _extract_block(css, r"\.md-preview h3")
    assert "font-size: 14px;" in _extract_block(css, r"\.md-prose \.md-table")


def test_des5_des6_des7_layout_balance_concentric_radii_and_crews_header() -> None:
    """DES-5/6/7: Compact cards/Studio, concentric radii, single Sweeping label, 34px headers."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    # DES-5: Compact workspace bottom row & tight Design Studio Pragmatic preview
    assert "workspace-bottom-row" in js
    assert ".workspace-bottom-row {" in css
    assert "align-items: start;" in _extract_block(css, r"\.ds-pragmatic-grid")
    assert "flex: 0 0 auto;" in _extract_block(css, r"\.ds-mini-ui")
    assert "artifact-toolbar-row" in js
    assert ".artifact-toolbar-row {" in css

    # DES-6: Concentric radii (12px panel -> 8px card -> 6px button/chip)
    root = _extract_block(css, r"\n:root")
    assert "--radius-lg: 12px;" in root
    assert "--radius-md: 8px;" in root
    assert "--radius-sm: 6px;" in root
    uber_ctx = _extract_block(css, r"\.uber-context-pill")
    assert "border-radius: var(--radius-sm);" in uber_ctx
    assert "999px" not in uber_ctx

    # DES-7: Metrics Report 34px baseline alignment & Active Crews sweeping deduplication
    assert "height: 34px;" in _extract_block(css, r"#metrics-report-window-switch")
    assert "height: 34px;" in _extract_block(css, r"\.metrics-report-csv-btn")

    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(process.argv[1], "utf8");
const stub = () => ({
  setAttribute() {},
  getAttribute() { return null; },
  addEventListener() {},
  querySelectorAll: () => [],
  querySelector: () => null,
  classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
  style: {},
  dataset: {},
});
const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  addEventListener: () => {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: () => 1,
  clearTimeout: () => {},
};
const doc = {
  documentElement: stub(),
  body: stub(),
  getElementById: stub,
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: stub,
  createTextNode: (t) => ({ textContent: t }),
  addEventListener: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  "window.__t = { computeAutopilotViewModel }; })();"
);
vm.runInNewContext(instrumented, {
  window: win,
  document: doc,
  URL,
  URLSearchParams,
  console,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
});
const vm1 = win.__t.computeAutopilotViewModel({
  enabled: true,
  paused: false,
  sweep_running: true,
  timer_active: true,
  next_run_at: null,
});
const labels = [vm1.labelText, vm1.metaText, vm1.sweepText];
const sweepingCount = labels.filter(t => /sweeping/i.test(t)).length;
assert.strictEqual(
  sweepingCount,
  1,
  `Expected at most 1 Sweeping label, got: ${JSON.stringify(labels)}`
);
assert.strictEqual(vm1.sweepDisabled, true);
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_des8_des9_mobile_ergonomics_touch_targets_and_modal_escape_back() -> None:
    """DES-8/9: Mobile 1-col crews, top-right close pin, >= 34px targets, and Escape/Back."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    # Mobile rules present and hex-free in the TKT-0082 section
    marker = "/* Mobile Layout & >= 34px Touch Target Enforcement (TKT-0082) */"
    assert marker in css
    mobile_section = css.split(marker, 1)[1]
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", mobile_section) is None
    assert "grid-template-columns: minmax(0, 1fr);" in mobile_section
    assert ".boss-active-crews-grid" in mobile_section
    for ctrl in (
        ".tickets-nav-trigger",
        ".metrics-window-btn",
        ".metrics-report-btn",
        ".power-profile-btn",
        ".archived-projects-btn",
        ".workload-view-btn",
        ".workspace-dirty-action-btn",
        ".text-size-btn",
        ".boss-open-tickets-btn",
        ".artifact-screenshots-gallery-btn",
        ".workspace-design-btn",
    ):
        assert ctrl in mobile_section
    assert "min-height: 34px;" in mobile_section

    # DES-9: Metrics Report & Archived Projects modals wired into Escape + SPA popstate history
    assert "__hqMetricsReportModal" in js
    assert "__hqArchivedProjectsModal" in js
    assert "state.metricsReportModalOpen" in js
    assert "state.archivedProjectsModalOpen" in js

    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(process.argv[1], "utf8");

class ClassList {
  constructor() { this._s = new Set(["hidden"]); }
  add(...xs) { xs.forEach(x => x && this._s.add(x)); }
  remove(...xs) { xs.forEach(x => this._s.delete(x)); }
  toggle(x, f) {
    const on = f === undefined ? !this._s.has(x) : Boolean(f);
    if (on) this._s.add(x); else this._s.delete(x);
    return on;
  }
  contains(x) { return this._s.has(x); }
}
const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.classList = new ClassList();
    this.attrs = {};
    this.style = {};
    this.dataset = {};
    this.children = [];
    this.childNodes = this.children;
    this.listeners = {};
    this.isConnected = true;
    if (id) byId.set(id, this);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...ns) { this.children = ns; }
  focus() {}
  querySelectorAll() { return []; }
  querySelector() { return null; }
}

const historyStack = [{}];
const winListeners = {};
const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: {
    get state() { return historyStack[historyStack.length - 1]; },
    pushState(st) { historyStack.push(st); },
    replaceState(st) { historyStack[historyStack.length - 1] = st; },
    back() {
      if (historyStack.length > 1) historyStack.pop();
      for (const fn of winListeners.popstate || []) fn({ state: win.history.state });
    },
  },
  addEventListener(t, fn) { (winListeners[t] ||= []).push(fn); },
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
};
const doc = {
  documentElement: new Elem("html"),
  body: new Elem("body"),
  activeElement: null,
  getElementById: (id) => {
    if (!byId.has(id)) new Elem("div", id);
    return byId.get(id);
  },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (t) => new Elem(t),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  "window.__t = { state, els, openMetricsReportModal, openArchivedProjectsModal, "
  + "handleGlobalKeydown }; })();"
);
vm.runInNewContext(instrumented, {
  window: win, document: doc, URL, URLSearchParams, console,
  fetch: async () => ({
    ok: true,
    status: 200,
    json: async () => ({ items: [], summary: {}, samples: [] }),
  }),
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
});
const api = win.__t;

// Metrics Report opens, pushes history, and closes on Escape
api.openMetricsReportModal();
assert.strictEqual(api.state.metricsReportModalOpen, true);
assert.strictEqual(api.els.metricsReportBackdrop.classList.contains("hidden"), false);
assert.strictEqual(Boolean(win.history.state.__hqMetricsReportModal), true);
api.handleGlobalKeydown({ key: "Escape" });
assert.strictEqual(api.state.metricsReportModalOpen, false);
assert.strictEqual(api.els.metricsReportBackdrop.classList.contains("hidden"), true);

// Archived Projects opens and closes on Android Back (popstate)
api.openArchivedProjectsModal();
assert.strictEqual(api.state.archivedProjectsModalOpen, true);
assert.strictEqual(Boolean(win.history.state.__hqArchivedProjectsModal), true);
win.history.back();
assert.strictEqual(api.state.archivedProjectsModalOpen, false);
assert.strictEqual(api.els.archivedProjectsBackdrop.classList.contains("hidden"), true);
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
