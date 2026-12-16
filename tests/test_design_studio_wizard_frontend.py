"""Frontend Node VM tests for Design Studio wizard (split from test_design_studio_wizard.py)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary


def test_ac5_ac6_ac7_wizard_js_runtime_entry_points_poll_safety_and_navigation(
    tmp_path: Path,
) -> None:
    """AC-5/AC-6/AC-7: Entry points, 1-step-at-a-time wizard, chat, save, poll safety, Esc/Back."""
    node_bin = _find_node_binary()
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))
    js = client.get("/static/app.js").text
    assert "innerHTML" not in js

    script = r"""
const fs = require("fs");
const vm = require("vm");
const { createClassList } = require(process.argv[1]);
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = createClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = {};
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.scrollTop = 0;
    this.scrollHeight = 120;
    this.focused = false;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  get options() { return this.children.filter(c => c.tagName === "OPTION"); }
  get innerHTML() { return ""; }
  set innerHTML(_v) { innerHtmlAssignments += 1; }
  appendChild(child) {
    if (!child) return child;
    if (child.nodeType === 11) {
      for (const c of [...child.children]) this.appendChild(c);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children.length = 0;
    this._text = "";
    for (const n of nodes) this.appendChild(n);
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) this.children.splice(idx, 1);
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const event = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(event);
  }
  click() { this.dispatch("click"); }
  focus() { this.focused = true; documentMock.activeElement = this; }
  querySelectorAll(sel) {
    const out = [];
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const walk = (node) => {
      for (const c of node.children || []) {
        if (cls && c.classList && c.classList.contains(cls)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const neededIds = [
  "workspaces-body", "workspaces-status-badge", "workspaces-summary", "workspaces-notice",
  "panel-tab-ui-designer", "project-overview-backdrop", "project-overview-modal",
  "project-modal-title", "project-modal-service-badge", "project-modal-open-app",
  "project-modal-close", "project-modal-error", "project-modal-body",
  "project-modal-description", "project-modal-git-body", "project-modal-tickets-body",
  "project-modal-view-boss", "project-modal-crew-strip", "project-modal-design-strip",
  "project-modal-design-chip", "project-modal-open-design-studio", "project-modal-downloads-body",
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-pragmatic-preview-label", "ds-pragmatic-mini-ui",
  "ds-pragmatic-swatches", "ds-pragmatic-heading", "ds-pragmatic-desc", "ds-pragmatic-file-fact",
  "ds-pragmatic-restyle-switch", "ds-stage-step-1", "ds-mood-grid", "ds-vibe-input",
  "ds-custom-theme-light", "ds-custom-theme-dark", "ds-stage-step-2", "ds-url-form",
  "ds-url-input", "ds-url-list", "ds-ref-dropzone", "ds-ref-file-input", "ds-ref-grid",
  "ds-stage-step-3", "ds-step3-grid", "ds-step3-tab-chat", "ds-step3-tab-brief",
  "ds-chat-log", "ds-chat-form", "ds-chat-input", "ds-chat-send-btn",
  "ds-brief-theme-chip", "ds-brief-swatches", "ds-brief-typography", "ds-brief-mood",
  "ds-brief-rules", "ds-stage-step-4", "ds-step4-summary-meta", "ds-brand-mode-preview",
  "ds-brand-mode-edit", "ds-brand-preview-box", "ds-brand-edit-textarea",
  "ds-custom-restyle-switch", "ds-custom-restyle-sub", "ds-footer-back-btn",
  "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn", "nostromo-tooltip",
];
for (const id of neededIds) new Elem("div", id);

byId.get("ds-mode-pragmatic-dark").setAttribute("data-ds-mode", "pragmatic-dark");
byId.get("ds-mode-pragmatic-light").setAttribute("data-ds-mode", "pragmatic-light");
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
for (let s = 1; s <= 4; s += 1) {
  const b = new Elem("button");
  b.className = "ds-step-btn";
  b.setAttribute("data-ds-step", String(s));
  byId.get("ds-step-bar").appendChild(b);
}
const starter = new Elem("button");
starter.className = "ds-starter-chip";
starter.setAttribute("data-ds-prompt", "Draft brief from mood & refs");
byId.get("ds-stage-step-3").appendChild(starter);
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

const bodyEl = new Elem("body");
const docListeners = new Map();
const winListeners = new Map();
const historyStack = [{}];
const documentMock = {
  body: bodyEl,
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => {
    if (!byId.has(id)) new Elem("div", id);
    return byId.get(id);
  },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => {
    const f = new Elem("fragment");
    f.nodeType = 11;
    return f;
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: {
    get state() { return historyStack[historyStack.length - 1]; },
    pushState(st) { historyStack.push(st); },
    replaceState(st) { historyStack[historyStack.length - 1] = st; },
    back() {
      if (historyStack.length > 1) historyStack.pop();
      for (const fn of winListeners.get("popstate") || []) fn({ state: windowMock.history.state });
    },
  },
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  scrollTo: () => {},
};

const fetchCalls = [];
const fetchMock = async (url, opts = {}) => {
  const u = String(url);
  const method = (opts.method || "GET").toUpperCase();
  fetchCalls.push({ url: u, method, body: opts.body || null });
  if (u === "/api/projects/alpha/design" && method === "GET") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        project: "alpha",
        mode: "pragmatic",
        default_theme: "dark",
        user_theme_switch: true,
        has_brand_file: false,
        brand_markdown: "",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/alpha/design/chat" && method === "POST") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        reply: "Drafted a bold editorial direction with warm paper cards.",
        used_fallback: false,
        proposal: {
          palette_hexes: ["#FAFAF8", "#FFFFFF", "#171717", "#B84A27"],
          typography: "Newsreader / Inter",
          mood_summary: "Crisp light editorial system.",
          style_rules: ["Use 1px hairline borders", "Single vermilion CTA"],
          default_theme: "light",
          brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Alpha Editorial\n",
        },
      }),
    };
  }
  if (u === "/api/projects/alpha/design/brand" && method === "PUT") {
    const parsed = JSON.parse(opts.body);
    return {
      ok: true,
      status: 200,
      json: async () => ({
        design: {
          project: "alpha",
          mode: parsed.mode,
          default_theme: parsed.default_theme,
          user_theme_switch: true,
          has_brand_file: parsed.mode === "custom" || parsed.default_theme === "light",
          brand_markdown: parsed.brand_markdown,
          refs: [],
        },
        created_ticket: parsed.create_restyle_ticket
          ? {
              id: 91,
              ticket_key: "TKT-0091",
              project: "alpha",
              type: "task",
              title: "Restyle alpha using .design/BRAND.md",
              status: "open",
              created_at: "2026-12-12T23:00:00+01:00",
              updated_at: "2026-12-12T23:00:00+01:00",
            }
          : null,
        ticket_error: null,
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, renderWorkspaces, renderAgentView,
    openDesignStudioModal, closeDesignStudioModal, handleGlobalKeydown,
  };
})();`
);

const ctx = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URL,
  URLSearchParams,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
};
vm.runInNewContext(instrumented, ctx);
const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // 1. Render workspace card and verify quiet design strip + stopPropagation isolation
  hq.renderWorkspaces({
    status: "ok",
    total_projects: 1,
    dirty_projects: 0,
    projects: [{
      name: "alpha",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      agent_board_files: [],
      design_mode: "pragmatic",
      design_default_theme: "dark",
    }],
  });
  const studioBtn = byId.get("workspaces-body").querySelector(".workspace-design-btn");
  if (!studioBtn) throw new Error("Missing workspace card Design Studio button");

  // 2. Render UI-Designer tab and verify subview launcher inside .agent-subview-bar
  hq.renderAgentView({
    role: "ui-designer",
    label: "UI-Designer",
    description: "Design",
    artifact_filename: "DESIGN.md",
    artifacts: [],
    runs: [],
    active_processes: [],
    active_containers: [],
    total_runs: 0,
  });
  const launcher = byId.get("panel-tab-ui-designer").querySelector(".ds-subview-launcher");
  if (!launcher) throw new Error("Missing UI-Designer subview launcher");

  // 3. Open Design Studio modal from workspace button
  studioBtn.click();
  await flush();
  if (!hq.state.designStudio.open || hq.state.projectModalOpen) {
    throw new Error("Design Studio should open without opening Project Overview modal");
  }

  // 4. Switch to Custom Design Studio -> Step 1 visible alone (8 curated archetypes)
  byId.get("ds-mode-custom").click();
  const moodCards = byId.get("ds-mood-grid").querySelectorAll(".ds-mood-card");
  if (moodCards.length !== 8) throw new Error(`Expected 8 mood cards, got ${moodCards.length}`);
  if (byId.get("ds-stage-step-1").classList.contains("hidden")) throw new Error("Step 1 hidden");
  if (!byId.get("ds-stage-step-2").classList.contains("hidden")) throw new Error("Step 2 visible");
  moodCards[0].click(); // Crisp Light Editorial
  byId.get("ds-vibe-input").value = "Warm paper editorial";
  byId.get("ds-vibe-input").dispatch("input");

  // 5. Step 2: add valid URL, reject invalid URL
  byId.get("ds-footer-primary-btn").click(); // Next -> Step 2
  if (hq.state.designStudio.step !== 2) throw new Error("Expected Step 2");
  byId.get("ds-url-input").value = "javascript:alert(1)";
  byId.get("ds-url-form").dispatch("submit");
  if (hq.state.designStudio.exampleUrls.length !== 0) throw new Error("Invalid URL accepted");
  byId.get("ds-url-input").value = "https://stripe.com";
  byId.get("ds-url-form").dispatch("submit");
  if (hq.state.designStudio.exampleUrls[0] !== "https://stripe.com") {
    throw new Error("Valid URL missing");
  }

  // 6. Step 3: starter prompt triggers chat & updates Live Brand Brief preview
  byId.get("ds-footer-primary-btn").click(); // Next -> Step 3
  if (hq.state.designStudio.step !== 3) throw new Error("Expected Step 3");
  starter.click();
  await flush();
  if (hq.state.designStudio.messages.length !== 2) throw new Error("Expected 2 chat messages");
  if (byId.get("ds-brief-typography").textContent !== "Newsreader / Inter") {
    throw new Error("Brief preview typography not updated");
  }

  // 7. Poll safety: background renderWorkspaces MUST NOT close or clobber open wizard state!
  hq.renderWorkspaces({
    status: "ok",
    total_projects: 1,
    dirty_projects: 0,
    projects: [{
      name: "alpha",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      agent_board_files: [],
      design_mode: "pragmatic",
      design_default_theme: "dark",
    }],
  });
  if (
    !hq.state.designStudio.open ||
    hq.state.designStudio.step !== 3 ||
    hq.state.designStudio.vibeNote !== "Warm paper editorial" ||
    hq.state.designStudio.messages.length !== 2
  ) {
    throw new Error("Background poll clobbered open Design Studio state!");
  }

  // 8. Step 4: Preview | Edit toggle, queue restyle ticket, Save Brand Brief
  byId.get("ds-footer-primary-btn").click(); // Next -> Step 4
  if (hq.state.designStudio.step !== 4) throw new Error("Expected Step 4");
  byId.get("ds-brand-mode-edit").click();
  if (byId.get("ds-brand-edit-textarea").classList.contains("hidden")) {
    throw new Error("Edit textarea should be visible");
  }
  byId.get("ds-custom-restyle-switch").checked = true;
  byId.get("ds-custom-restyle-switch").dispatch("change");
  byId.get("ds-footer-primary-btn").click(); // Save Brand Brief
  await flush();
  if (!byId.get("ds-alert-text").textContent.includes("TKT-0091")) {
    throw new Error(`Expected TKT-0091, got: ${byId.get("ds-alert-text").textContent}`);
  }
  // Workspace project badge updated immediately to Custom · Light
  const updatedChip = byId.get("workspaces-body").querySelector(".ds-mode-chip");
  if (!updatedChip || updatedChip.textContent !== "Custom · Light") {
    throw new Error(`Workspace badge did not update: ${updatedChip && updatedChip.textContent}`);
  }

  // 9. Esc closes modal and restores focus; Back-swipe (popstate) also closes cleanly
  hq.handleGlobalKeydown({ key: "Escape", preventDefault() {} });
  if (hq.state.designStudio.open) throw new Error("Esc did not close Design Studio");

  hq.openDesignStudioModal("alpha", studioBtn);
  await flush();
  windowMock.history.back();
  if (hq.state.designStudio.open) {
    throw new Error("popstate Back swipe did not close Design Studio");
  }

  process.stdout.write(
    JSON.stringify({ ok: true, innerHtmlAssignments, fetchCount: fetchCalls.length })
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node runtime failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    result = json.loads(proc.stdout)
    assert result["ok"] is True
    assert result["innerHtmlAssignments"] == 0
    assert result["fetchCount"] >= 3


def test_cycle2_url_normalization_frontmatter_preview_and_stale_save_isolation(
    tmp_path: Path,
) -> None:
    """Verify bare-domain URL normalization, Step 4 frontmatter preview, and stale save guard."""
    node_bin = _find_node_binary()
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))
    js = client.get("/static/app.js").text

    script = r"""
const fs = require("fs");
const vm = require("vm");
const { createClassList } = require(process.argv[1]);
const js = fs.readFileSync(0, "utf8");

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = createClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = {};
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) {
    this._className = String(v || "");
  }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  appendChild(child) {
    if (!child) return child;
    if (child.nodeType === 11) {
      for (const c of [...child.children]) this.appendChild(c);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children.length = 0;
    this._text = "";
    for (const n of nodes) this.appendChild(n);
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const e = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(e);
  }
  click() { this.dispatch("click"); }
  focus() { documentMock.activeElement = this; }
  querySelectorAll(sel) {
    const out = [];
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const walk = (node) => {
      for (const c of node.children || []) {
        if (cls && c.classList && c.classList.contains(cls)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

for (const id of [
  "workspaces-body", "workspaces-status-badge", "workspaces-summary", "workspaces-notice",
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-stage-step-1", "ds-stage-step-2", "ds-stage-step-3", "ds-stage-step-4",
  "ds-custom-theme-light", "ds-custom-theme-dark",
  "ds-url-form", "ds-url-input", "ds-url-list", "ds-ref-grid",
  "ds-brand-preview-box", "ds-brand-edit-textarea", "ds-brand-mode-preview", "ds-brand-mode-edit",
  "ds-step4-summary-meta", "ds-custom-restyle-sub", "ds-custom-restyle-switch",
  "ds-footer-back-btn", "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn",
  "nostromo-tooltip",
]) new Elem("div", id);
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

let resolveAlphaSave = null;
const fetchMock = async (url, opts = {}) => {
  const u = String(url);
  if (u === "/api/projects/alpha/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "alpha", mode: "custom", default_theme: "dark",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: dark\n---\n\n# Alpha Brand\n",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/beta/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "beta", mode: "custom", default_theme: "light",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Beta Brand\n",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/alpha/design/brand" && opts.method === "PUT") {
    return await new Promise((resolve) => { resolveAlphaSave = resolve; });
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, renderWorkspaces, openDesignStudioModal, closeDesignStudioModal,
    saveDesignStudioBrand, normalizeDesignExampleUrl, renderDesignStudioStep4,
  }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock, document: documentMock, fetch: fetchMock,
  URL, URLSearchParams, console,
  setTimeout: windowMock.setTimeout, clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval, clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // 1. Bare domain URL normalization (including host:port) + strict rejection
  if (hq.normalizeDesignExampleUrl("linear.app") !== "https://linear.app") {
    throw new Error("Expected linear.app -> https://linear.app");
  }
  if (hq.normalizeDesignExampleUrl("stripe.com/pricing") !== "https://stripe.com/pricing") {
    throw new Error("Expected stripe.com/pricing -> https://stripe.com/pricing");
  }
  if (hq.normalizeDesignExampleUrl("linear.app:8080") !== "https://linear.app:8080") {
    throw new Error("Expected linear.app:8080 -> https://linear.app:8080");
  }
  if (
    hq.normalizeDesignExampleUrl("sub.domain.io:8443/pricing") !==
    "https://sub.domain.io:8443/pricing"
  ) {
    throw new Error("Expected sub.domain.io:8443/pricing -> https://sub.domain.io:8443/pricing");
  }
  for (const bad of [
    "javascript:alert(1)",
    "http://:8080/x",
    "not-a-host",
    "https://u:p@a.com",
    "linear.app:99999",
    "tel:123.456",
    "a.b:123abc",
  ]) {
    if (hq.normalizeDesignExampleUrl(bad) !== null) {
      throw new Error(`Expected null for invalid URL: ${bad}`);
    }
  }

  hq.renderWorkspaces({
    status: "ok", total_projects: 2, dirty_projects: 0,
    projects: [
      {
        name: "alpha", is_git_repo: true, branch: "main", dirty: false,
        dirty_files_count: 0, agent_board_files: [],
        design_mode: "custom", design_default_theme: "dark",
      },
      {
        name: "beta", is_git_repo: true, branch: "main", dirty: false,
        dirty_files_count: 0, agent_board_files: [],
        design_mode: "custom", design_default_theme: "light",
      },
    ],
  });

  // 2. Frontmatter preview renders clean chip strip & Step 1 light toggle syncs frontmatter
  hq.openDesignStudioModal("alpha");
  await flush();
  byId.get("ds-custom-theme-light").click();
  if (!hq.state.designStudio.brandMarkdown.includes("default_theme: light")) {
    throw new Error("Expected Step 1 light toggle to sync BRAND.md frontmatter default_theme");
  }
  hq.state.designStudio.step = 4;
  hq.renderDesignStudioStep4();
  const previewBox = byId.get("ds-brand-preview-box");
  const fmStrip = previewBox.querySelector(".ds-frontmatter-strip");
  if (!fmStrip || !fmStrip.textContent.includes("default_theme: light")) {
    throw new Error("Expected clean .ds-frontmatter-strip in Step 4 Rendered Preview");
  }

  // 3. Stale save on alpha updates alpha's dashboard badge but does NOT clobber beta's open modal
  const pendingSave = hq.saveDesignStudioBrand();
  await flush();
  if (!resolveAlphaSave) throw new Error("Alpha save did not start");

  hq.closeDesignStudioModal({ restoreFocus: false });
  hq.openDesignStudioModal("beta");
  await flush();

  resolveAlphaSave({
    ok: true, status: 200,
    json: async () => ({
      design: {
        project: "alpha", mode: "custom", default_theme: "light",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Alpha Saved\n",
        refs: [],
      },
      created_ticket: null, ticket_error: null,
    }),
  });
  await pendingSave;
  await flush();

  if (hq.state.designStudio.project !== "beta") {
    throw new Error("Active wizard project should remain beta");
  }
  if (hq.state.designStudio.brandMarkdown.includes("Alpha Saved")) {
    throw new Error("Stale alpha save overwrote beta's brandMarkdown");
  }
  if (hq.state.designStudio.alertText.includes("alpha")) {
    throw new Error("Stale alpha save injected alert banner into beta's modal");
  }
  const alphaRec = hq.state.latestWorkspaces.projects.find((p) => p.name === "alpha");
  if (!alphaRec || alphaRec.design_default_theme !== "light") {
    throw new Error("Completed background save for alpha should still update dashboard badge");
  }

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert json.loads(proc.stdout)["ok"] is True
