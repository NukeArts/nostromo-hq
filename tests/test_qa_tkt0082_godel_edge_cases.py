"""QA GÖDEL adversarial regression tests for TKT-0082 holistic UI visual polish."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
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


def _srgb(hex_pair: str) -> float:
    val = int(hex_pair, 16) / 255.0
    return val / 12.92 if val <= 0.03928 else ((val + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    return 0.2126 * _srgb(clean[0:2]) + 0.7152 * _srgb(clean[2:4]) + 0.0722 * _srgb(clean[4:6])


def _contrast(fg: str, bg: str) -> float:
    l1 = _luminance(fg)
    l2 = _luminance(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def test_godel_contextual_text_size_bootstrap_invalid_query_and_dynamic_sync() -> None:
    """GÖDEL Probe 1: Invalid ?textSize=, corrupt localStorage, dynamic A+ sync, no double-bind."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const html = fs.readFileSync(process.argv[1], "utf8");
const js = fs.readFileSync(process.argv[2], "utf8");

// Extract inline zero-flash bootstrap script from index.html
const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(scriptMatch, "Expected inline bootstrap script in index.html");
const bootScript = scriptMatch[1];

function runBoot(search, initialStorage, hash = "#dev") {
  const storage = Object.assign(Object.create(null), initialStorage || {});
  const attrs = {};
  const metaColor = { setAttribute(k, v) { this[k] = v; } };
  const metaTheme = { setAttribute(k, v) { this[k] = v; } };
  let replacedUrl = null;
  const ctx = {
    URLSearchParams,
    window: {
      location: { search, pathname: "/", hash },
      localStorage: {
        getItem: (k) => (k in storage ? storage[k] : null),
        setItem: (k, v) => { storage[k] = String(v); },
      },
      history: {
        replaceState: (_s, _t, u) => { replacedUrl = u; },
      },
    },
    document: {
      documentElement: {
        setAttribute: (k, v) => { attrs[k] = String(v); },
        getAttribute: (k) => (k in attrs ? attrs[k] : null),
      },
      querySelector: (sel) => {
        if (sel.includes("color-scheme")) return metaColor;
        if (sel.includes("theme-color")) return metaTheme;
        return null;
      },
    },
  };
  vm.runInNewContext(bootScript, ctx);
  return { storage, attrs, replacedUrl };
}

// 1. Invalid ?textSize= must NOT overwrite persisted "large" or set garbage
const r1 = runBoot("?textSize=HUGE&foo=1", { "nostromo-hq-text-size": "large" }, "#qa");
assert.strictEqual(r1.storage["nostromo-hq-text-size"], "large");
assert.strictEqual(r1.attrs["data-text-size"], "large");
assert.strictEqual(r1.replacedUrl, null);

// 2. Corrupted localStorage value must NOT activate large mode
const r2 = runBoot("", { "nostromo-hq-text-size": "giant" });
assert.strictEqual(r2.attrs["data-text-size"], undefined);

// 3. Valid ?textSize=large strips textSize while keeping unrelated query params and hash
const r3 = runBoot("?textSize=large&keep=yes", {}, "#ui-designer");
assert.strictEqual(r3.storage["nostromo-hq-text-size"], "large");
assert.strictEqual(r3.attrs["data-text-size"], "large");
assert.strictEqual(r3.replacedUrl, "/?keep=yes#ui-designer");

// 4. Valid ?textSize=normal resets persisted large mode cleanly
const r4 = runBoot("?textSize=normal", { "nostromo-hq-text-size": "large" }, "#boss");
assert.strictEqual(r4.storage["nostromo-hq-text-size"], "normal");
assert.strictEqual(r4.attrs["data-text-size"], undefined);

// 5. Runtime multi-surface sync: static + dynamic buttons, no double-bind, and Tickets handoff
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
    this.textContent = "";
    if (id) byId.set(id, this);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  click() { for (const fn of this.listeners.click || []) fn({ target: this }); }
  appendChild(c) { this.children.push(c); return c; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
}

const staticBtnBoss = new Elem("button", "text-size-toggle-btn");
const staticBtnDocs = new Elem("button", "docs-ts");
const staticBtnModal = new Elem("button", "modal-ts");
const dynamicBtnAgent = new Elem("button", "agent-report-ts");
const toggles = [staticBtnBoss, staticBtnDocs, staticBtnModal];
const ticketsNavBtn = new Elem("button", "tickets-nav-btn");
const storage = Object.assign(Object.create(null), {
  "nostromo-hq-theme": "light",
  "nostromo-hq-text-size": "corrupted_value",
});
const docEl = new Elem("html");
const openedUrls = [];

const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { protocol: "http:", hostname: "192.168.1.101", hash: "" },
  localStorage: {
    getItem: (k) => (k in storage ? storage[k] : null),
    setItem: (k, v) => { storage[k] = String(v); },
  },
  open: (u) => { openedUrls.push(u); },
  addEventListener: () => {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
};
const doc = {
  documentElement: docEl,
  body: new Elem("body"),
  getElementById: (id) => {
    if (!byId.has(id)) new Elem("div", id);
    return byId.get(id);
  },
  querySelectorAll: (sel) => (sel === ".js-text-size-toggle" ? toggles : []),
  querySelector: () => null,
  createElement: (t) => new Elem(t),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  "window.__t = { state, toggleHqTextSize, openTicketInTracker }; })();"
);
vm.runInNewContext(instrumented, {
  window: win, document: doc, URL, URLSearchParams, console,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
});

// Corrupted localStorage falls back cleanly to normal
assert.strictEqual(win.__t.state.textSize, "normal");
assert.strictEqual(docEl.getAttribute("data-text-size"), null);
// #text-size-toggle-btn must be bound exactly once (not double-toggling back to normal)
assert.strictEqual((staticBtnBoss.listeners.click || []).length, 1);

// Mount a dynamically rendered Agent Report toggle and click it
toggles.push(dynamicBtnAgent);
dynamicBtnAgent.addEventListener("click", win.__t.toggleHqTextSize);
dynamicBtnAgent.click();

assert.strictEqual(win.__t.state.textSize, "large");
assert.strictEqual(storage["nostromo-hq-text-size"], "large");
assert.strictEqual(docEl.getAttribute("data-text-size"), "large");
for (const b of toggles) {
  assert.strictEqual(b.textContent, "A−");
  assert.strictEqual(b.getAttribute("aria-pressed"), "true");
  assert.strictEqual(b.classList.contains("is-active"), true);
}

// Top-bar Tickets button preserves both light theme and large textSize over LAN host
ticketsNavBtn.click();
assert.strictEqual(openedUrls.length, 1);
assert.strictEqual(openedUrls[0], "http://192.168.1.101:8081/?theme=light&textSize=large");

// Clicking Boss toggle returns all 4 surfaces (including dynamic Agent button) to normal
staticBtnBoss.click();
assert.strictEqual(win.__t.state.textSize, "normal");
for (const b of toggles) {
  assert.strictEqual(b.textContent, "A+");
  assert.strictEqual(b.getAttribute("aria-pressed"), "false");
  assert.strictEqual(b.classList.contains("is-active"), false);
}
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_index_html_path()), str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_godel_exhaustive_dual_theme_contrast_and_concentric_radii() -> None:
    """GÖDEL Probe 2: Exhaustive Light/Dark WCAG AA contrast, zero pill-in-box 999px clashes."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")

    light_block = re.findall(r'html\[data-theme="light"\]\s*\{([^}]+)\}', css)[0]
    dark_block = re.findall(r"\n:root\s*\{([^}]+)\}", css)[0]
    light = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", light_block))
    dark = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", dark_block))

    # Extended cross-surface text pairs (>= 4.5:1) beyond the Dev's 6 pairs
    text_pairs = [
        ("dark blockquote", dark["--text-secondary"], dark["--blockquote-bg"]),
        ("light blockquote", light["--text-secondary"], light["--blockquote-bg"]),
        ("dark table stripe", dark["--text-primary"], dark["--table-stripe-bg"]),
        ("light table stripe", light["--text-primary"], light["--table-stripe-bg"]),
        ("dark spotlight primary", dark["--text-primary"], dark["--spotlight-bg"]),
        ("light spotlight primary", light["--text-primary"], light["--spotlight-bg"]),
        ("dark diff meta on input", dark["--diff-meta-text"], dark["--bg-input"]),
        ("light diff meta on input", light["--diff-meta-text"], light["--bg-input"]),
        ("dark diff ctx on input", dark["--text-primary"], dark["--bg-input"]),
        ("light diff ctx on input", light["--text-primary"], light["--bg-input"]),
        ("dark accent button", dark["--accent-ink"], dark["--accent-strong"]),
        ("light accent button", light["--accent-ink"], light["--accent-strong"]),
        ("light crew friction rerun", "#991b1b", "#fee2e2"),
        ("light crew friction rerun hover", "#7f1d1d", "#fecaca"),
        ("light crew friction jump", "#78350f", "#fef3c7"),
        ("light crew friction jump hover", "#451a03", "#fde68a"),
        ("light artifact chip", "#5b21b6", "#f3e8ff"),
        ("light artifact chip active", "#ffffff", "#6d28d9"),
    ]
    for tl_key in (
        "--tl-role-boss",
        "--tl-role-design",
        "--tl-role-dev",
        "--tl-role-failed",
        "--tl-role-grader",
        "--tl-role-qa",
        "--tl-sys-full",
        "--tl-sys-partial",
    ):
        text_pairs.append((f"timeline {tl_key}", light["--tl-bar-ink"], light[tl_key]))

    for label, fg, bg in text_pairs:
        ratio = _contrast(fg, bg)
        assert ratio >= 4.5, f"{label} failed WCAG AA: {ratio:.2f}:1 ({fg} on {bg})"

    # Non-text UI graphics contrast (>= 3.0:1 WCAG 2.1 SC 1.4.11)
    assert _contrast("#64748b", "#e2e8f0") >= 3.0  # Light unchecked switch thumb vs track
    assert _contrast("#ffffff", light["--accent-strong"]) >= 4.5  # Light checked switch
    assert _contrast("#3f4f66", light["--bg-card"]) >= 4.5  # Light select chevron

    # Every remaining border-radius: 999px must be strictly on capsule switches, bars, dots,
    # scrollbars, or circular 18px remove icons (never buttons/context pills inside cards/modals)
    allowed_999_tokens = (
        "scrollbar-thumb",
        "toggle-control",
        "progress-track",
        "progress-fill",
        "uber-trigger-dot",
        "uber-trace-dot",
        "uber-attachment-remove",
        "workload-resource-ram-",
        "per-core-bar",
        "thermal-bar-",
        "ds-switch-",
    )
    lines = css.splitlines()
    for idx, line in enumerate(lines):
        if "border-radius: 999px" in line:
            selector = ""
            for back in range(idx - 1, max(-1, idx - 20), -1):
                if "{" in lines[back]:
                    selector = lines[back].strip()
                    break
            assert any(tok in selector for tok in allowed_999_tokens), (
                f"Disallowed 999px pill radius on non-capsule selector: {selector} (line {idx + 1})"
            )


def test_godel_modal_stacking_escape_popstate_idempotency_and_zindex_parity() -> None:
    """GÖDEL Probe 3: Multi-overlay stacking, z-index==Escape order, idempotent close, R guard."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")

    # Verify visual z-index layering strictly matches Escape close precedence
    def _z(selector_pat: str) -> int:
        m = re.search(rf"{selector_pat}\s*\{{[^}}]*z-index:\s*(\d+);", css)
        assert m, f"Missing z-index for {selector_pat}"
        return int(m.group(1))

    z_project = _z(r"\.project-modal-backdrop")
    z_dialogue = _z(r"\.boss-dialogue-modal-backdrop")
    z_ds = _z(r"\.ds-backdrop")
    z_uber_lb = _z(r"\.uber-lightbox")
    z_board_lb = _z(r"\.board-lightbox")
    assert z_board_lb > z_uber_lb > z_ds > z_project
    assert z_ds > z_dialogue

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
    this.disabled = false;
    this.clicks = 0;
    if (id) byId.set(id, this);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...ns) { this.children = ns; }
  focus() {}
  click() { this.clicks += 1; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
}

const historyStack = [{ base: true }];
let backCalls = 0;
const winListeners = {};
const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "#overview" },
  scrollY: 0,
  scrollTo: () => {},
  history: {
    get state() { return historyStack[historyStack.length - 1]; },
    pushState(st) { historyStack.push(st); },
    replaceState(st) { historyStack[historyStack.length - 1] = st; },
    back() {
      backCalls += 1;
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
  "window.__t = { state, els, openMetricsReportModal, closeMetricsReportModal, "
  + "openArchivedProjectsModal, closeArchivedProjectsModal, openProjectOverviewModal, "
  + "openDesignStudioModal, openUberAgentDrawer, handleGlobalKeydown }; })();"
);
vm.runInNewContext(instrumented, {
  window: win, document: doc, URL, URLSearchParams, console,
  fetch: async () => ({
    ok: true,
    status: 200,
    json: async () => ({ items: [], summary: {}, samples: [], config: { mode: "pragmatic" } }),
  }),
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
});
const api = win.__t;

// 1. Stacking Metrics Report + Uber Agent: Escape peels topmost first without clobbering bottom
api.openMetricsReportModal();
api.openUberAgentDrawer();
assert.strictEqual(api.state.metricsReportModalOpen, true);
assert.strictEqual(api.state.uberAgent.open, true);
assert.strictEqual(historyStack.length, 3);

// Pressing 'r' while modal is open must NOT trigger dashboard refresh
api.handleGlobalKeydown({ key: "r", target: doc.body, preventDefault() {} });
assert.strictEqual(api.els.refreshBtn.clicks, 0);

api.handleGlobalKeydown({ key: "Escape" });
assert.strictEqual(api.state.uberAgent.open, false);
assert.strictEqual(api.state.metricsReportModalOpen, true);

api.handleGlobalKeydown({ key: "Escape" });
assert.strictEqual(api.state.metricsReportModalOpen, false);
assert.strictEqual(historyStack.length, 1);

// 2. Idempotent repeat close must NOT invoke extra history.back()
const backBefore = backCalls;
api.closeMetricsReportModal();
api.closeArchivedProjectsModal();
assert.strictEqual(backCalls, backBefore);

// 3. Stacking Project Overview + Design Studio: Android Back peels Design Studio first
api.openProjectOverviewModal("nostromo-hq");
api.openDesignStudioModal("nostromo-hq");
assert.strictEqual(api.state.projectModalOpen, true);
assert.strictEqual(api.state.designStudio.open, true);
assert.strictEqual(historyStack.length, 3);

win.history.back();
assert.strictEqual(api.state.designStudio.open, false);
assert.strictEqual(api.state.projectModalOpen, true);
assert.strictEqual(historyStack.length, 2);

win.history.back();
assert.strictEqual(api.state.projectModalOpen, false);
assert.strictEqual(historyStack.length, 1);
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_godel_floating_modal_viewport_clamp_and_mobile_reset() -> None:
    """GÖDEL Probe 4: Open floating modals clamp on resize and reset cleanly on mobile."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")

    # Mobile media query MUST override inline floating/maximized coords with !important
    mobile_modal_block = re.search(
        r"@media\s*\(max-width:\s*640px\)\s*\{\s*\.modal-resize-handle[\s\S]*?"
        r"\.project-modal\.is-window-floating,\s*"
        r"\.project-modal\.is-window-maximized[\s\S]*?\{([^}]+)\}",
        css,
    )
    assert mobile_modal_block, "Missing mobile !important floating modal override"
    body = mobile_modal_block.group(1)
    assert "position: relative !important;" in body
    assert "left: auto !important;" in body
    assert "top: auto !important;" in body
    assert "width: calc(100vw - 20px) !important;" in body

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

const dialogRect = { left: 1050, top: 620, width: 620, height: 500 };
const dialog = {
  classList: new ClassList(),
  style: {},
  children: [],
  appendChild(c) { this.children.push(c); return c; },
  getBoundingClientRect() { return { ...dialogRect }; },
  querySelector(sel) {
    if (sel === ".project-modal-header") return header;
    if (sel === "#metrics-report-close") return closeBtn;
    return null;
  },
};
const header = {
  classList: new ClassList(),
  addEventListener() {},
};
const closeBtn = {
  parentElement: { insertBefore() {}, appendChild() {} },
};

const winListeners = {};
const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  addEventListener(t, fn) { (winListeners[t] ||= []).push(fn); },
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
};
const stubEl = () => ({
  classList: new ClassList(),
  style: {},
  dataset: {},
  setAttribute() {},
  getAttribute() { return null; },
  removeAttribute() {},
  addEventListener() {},
  appendChild(c) { return c; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
});
const doc = {
  documentElement: stubEl(),
  body: stubEl(),
  getElementById: stubEl,
  querySelector: (sel) => (sel === "#metrics-report-modal" ? dialog : null),
  querySelectorAll: () => [],
  createElement: stubEl,
  createElementNS: () => stubEl(),
  createTextNode: (t) => ({ textContent: t }),
  addEventListener: () => {},
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  "window.__t = { initDraggableResizableModals }; })();"
);
vm.runInNewContext(instrumented, {
  window: win, document: doc, URL, URLSearchParams, console,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
});

// Simulate a floating modal dragged far right/bottom on 1440x900
dialog.classList.add("is-window-floating", "is-window-dragging");

// 1. Resize to mobile (390x844): dragging/resizing interaction flags are cleared
win.innerWidth = 390;
win.innerHeight = 844;
for (const fn of winListeners.resize || []) fn();
assert.strictEqual(dialog.classList.contains("is-window-dragging"), false);

// 2. Resize to narrower desktop (800x600): open floating dialog clamps fully inside viewport
win.innerWidth = 800;
win.innerHeight = 600;
for (const fn of winListeners.resize || []) fn();
const left = parseInt(dialog.style.left, 10);
const top = parseInt(dialog.style.top, 10);
const width = parseInt(dialog.style.width, 10);
const height = parseInt(dialog.style.height, 10);
assert.ok(left >= 8 && left + width <= 800 - 8, `Dialog escaped X: left=${left}, w=${width}`);
assert.ok(top >= 8 && top <= 600 - 120, `Dialog escaped Y: top=${top}, h=${height}`);
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_godel_unified_diff_adversarial_inputs_and_cache_revalidation() -> None:
    """GÖDEL Probe 5: Null/XSS/CRLF/oversized diffs stay safe & static assets stay no-cache."""
    # Verify static cache revalidation + content-hash versioning on live FastAPI app
    client = TestClient(create_app())
    resp_root = client.get("/")
    assert resp_root.status_code == 200
    assert "no-cache" in (resp_root.headers.get("cache-control") or "")
    assets = re.findall(r"/static/[a-zA-Z0-9._-]+\?v=[a-f0-9]+", resp_root.text)
    assert any("styles.css?v=" in a for a in assets)
    assert any("app.js?v=" in a for a in assets)
    for asset_url in assets:
        resp_asset = client.get(asset_url)
        assert resp_asset.status_code == 200
        assert "no-cache" in (resp_asset.headers.get("cache-control") or "")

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
  innerWidth: 390, innerHeight: 844, location: { hash: "" },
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

const render = win.__t.renderUnifiedDiffLines;

// 1. Null, undefined, whitespace, non-string inputs fall back safely without throwing
for (const bad of [null, undefined, "", "   \r\n\t  ", 12345, {}]) {
  const pre = new Elem("pre");
  render(pre, bad);
  assert.strictEqual(pre.children.length, 1);
  assert.strictEqual(pre.children[0].textContent, "Working tree is clean.");
  assert.strictEqual(pre.children[0].className, "workspace-dirty-diff-line is-ctx");
}

// 2. CRLF, empty add/del lines, binary headers, and XSS payloads stay text-safe
const pre2 = new Elem("pre");
const crlfDiff = [
  "Binary files a/img.png and b/img.png differ",
  "@@ -1,3 +1,3 @@",
  "+",
  "-",
  "+<img src=x onerror=alert(1)>",
  "-</pre><script>evil()</script>",
].join("\r\n");
render(pre2, crlfDiff);
assert.deepStrictEqual(
  pre2.children.map(c => c.className),
  [
    "workspace-dirty-diff-line is-meta",
    "workspace-dirty-diff-line is-hunk",
    "workspace-dirty-diff-line is-add",
    "workspace-dirty-diff-line is-del",
    "workspace-dirty-diff-line is-add",
    "workspace-dirty-diff-line is-del",
  ]
);
assert.strictEqual(pre2.children[4].textContent, "+<img src=x onerror=alert(1)>");

// 3. Oversized 1500-line diff with 400-char lines renders in one batch without dropping lines
const bigLines = ["diff --git a/big.txt b/big.txt", "@@ -1,1500 +1,1500 @@"];
for (let i = 0; i < 1500; i += 1) {
  bigLines.push((i % 2 === 0 ? "+" : "-") + "x".repeat(400) + i);
}
const pre3 = new Elem("pre");
render(pre3, bigLines.join("\n"));
assert.strictEqual(pre3.children.length, 1502);
"""
    proc = subprocess.run(
        [node, "-e", script, str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
