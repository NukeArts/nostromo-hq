"""QA GÖDEL frontend adversarial tests for TKT-0114 (Refactor Audit Modal & Loop)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests._static_bundle import materialized_app_js_path

REPO_ROOT = Path(__file__).resolve().parent.parent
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


# ---------------------------------------------------------------------------
# GÖDEL Probes 4 & 5: XSS-safe DOM, Escape stack, Maximize/Restore,
# Scroll Lock, Polling Teardown & CSS/Modularity Guardrails
# ---------------------------------------------------------------------------


def test_godel_frontend_xss_escape_stack_maximize_scroll_lock_and_poll_teardown() -> None:
    # Static hygiene checks: zero innerHTML/eval/keydown/title=/hardcoded colors, <= 800 lines
    ref_js = (STATIC_DIR / "js" / "refactor-audit.js").read_text(encoding="utf-8")
    loop_js = (STATIC_DIR / "js" / "refactor-audit-loop.js").read_text(encoding="utf-8")
    ref_css = (STATIC_DIR / "css" / "refactor-audit.css").read_text(encoding="utf-8")
    proj_html = (STATIC_DIR / "partials" / "modals-projects.html").read_text(encoding="utf-8")
    ref_html = (STATIC_DIR / "partials" / "modal-refactor-audit.html").read_text(encoding="utf-8")

    for src_text in (ref_js, loop_js):
        assert len(src_text.splitlines()) <= 800
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "keydown", "eval("):
            assert forbidden not in src_text

    assert len(ref_css.splitlines()) <= 800
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", ref_css) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", ref_css) is None
    assert " title=" not in ref_html
    ref_strip_html = proj_html.split('id="project-modal-refactor-strip"', 1)[1].split(
        "</section>", 1
    )[0]
    assert " title=" not in ref_strip_html

    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js = materialized_app_js_path()
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
}

class ClassList {
  constructor(initial = "") {
    this._set = new Set(String(initial).split(/\s+/).filter(Boolean));
  }
  add(...xs) { xs.forEach((x) => x && this._set.add(x)); }
  remove(...xs) { xs.forEach((x) => this._set.delete(x)); }
  toggle(x, force) {
    const on = force === undefined ? !this._set.has(x) : Boolean(force);
    if (on) this._set.add(x); else this._set.delete(x);
    return on;
  }
  contains(x) { return this._set.has(x); }
}

class TextNode {
  constructor(text) { this.nodeType = 3; this.textContent = String(text); }
}

class Fragment {
  constructor() { this.nodeType = 11; this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
}

class Elem {
  constructor(tag, className = "", text = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.classList = new ClassList(className);
    this.textContent = text;
    this.attrs = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.disabled = false;
    this.type = "";
    this.hidden = false;
    this.isConnected = true;
    this.focused = false;
  }
  get className() { return Array.from(this.classList._set).join(" "); }
  set className(val) { this.classList = new ClassList(val); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  appendChild(child) {
    if (child && child.nodeType === 11) {
      for (const c of child.children) this.appendChild(c);
      return child;
    }
    if (child) child.parentNode = this;
    this.children.push(child);
    return child;
  }
  insertBefore(newNode, refNode) {
    newNode.parentNode = this;
    const idx = this.children.indexOf(refNode);
    if (idx === -1) this.children.push(newNode);
    else this.children.splice(idx, 0, newNode);
    return newNode;
  }
  addEventListener(evt, fn) { (this.listeners[evt] ||= []).push(fn); }
  dispatchEvent(evt, payload = {}) {
    (this.listeners[evt] || []).forEach((fn) => fn(payload));
  }
  click() { this.dispatchEvent("click", { stopPropagation() {} }); }
  focus() { this.focused = true; }
  getBoundingClientRect() { return { left: 100, top: 60, width: 1000, height: 700 }; }
  closest() { return null; }
  querySelectorAll(sel) {
    const out = [];
    const matchOne = (node, s) => {
      if (!node || node.nodeType !== 1) return false;
      if (s.startsWith("#")) return node.attrs.id === s.slice(1);
      if (s.startsWith(".")) return node.classList.contains(s.slice(1));
      const m = /^\[([a-z0-9-]+)\]$/.exec(s);
      if (m) return Object.prototype.hasOwnProperty.call(node.attrs, m[1]);
      return false;
    };
    const parts = sel.split(",").map((p) => p.trim());
    const walk = (n) => {
      for (const c of n.children || []) {
        if (parts.some((p) => matchOne(c, p))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const docRoot = new Elem("html");
const bodyEl = new Elem("body");
const projBackdrop = new Elem("div", "project-modal-backdrop hidden");
projBackdrop.setAttribute("id", "project-overview-backdrop");
const refBackdrop = new Elem("div", "project-modal-backdrop hidden");
refBackdrop.setAttribute("id", "ref-audit-backdrop");
const refModal = new Elem("div", "project-modal ref-audit-modal");
refModal.setAttribute("id", "ref-audit-modal");
const refHeader = new Elem("div", "project-modal-header");
const refHeaderActions = new Elem("div", "project-modal-header-actions");
const refClose = new Elem("button", "btn-icon-ghost project-modal-close-btn", "×");
refClose.setAttribute("id", "ref-audit-close");
refHeaderActions.appendChild(refClose);
refHeader.appendChild(refHeaderActions);
refModal.appendChild(refHeader);
refBackdrop.appendChild(refModal);
bodyEl.appendChild(projBackdrop);
bodyEl.appendChild(refBackdrop);

const refBody = new Elem("div", "project-modal-body ref-audit-body");
const refFeedback = new Elem("div", "alert-banner hidden");
const refProjBadge = new Elem("span", "badge", "—");
const refUpdatedMeta = new Elem("span", "panel-meta", "");

function buildLoopStrip(surface) {
  const root = new Elem("div", "ref-loop-strip");
  root.setAttribute("data-ref-loop-surface", surface);
  const badge = new Elem("span", "ref-loop-phase-badge is-idle", "Idle");
  badge.setAttribute("data-ref-loop-badge", "");
  const trend = new Elem("span", "ref-loop-trend hidden", "");
  trend.setAttribute("data-ref-loop-trend", "");
  const toggle = new Elem("button", "btn-accent ref-loop-toggle-btn", "Start Refactor Loop");
  toggle.setAttribute("data-ref-loop-toggle", "");
  const subrow = new Elem("div", "ref-loop-subrow hidden");
  subrow.setAttribute("data-ref-loop-subrow", "");
  const graph = new Elem("div", "workflow-graph ref-loop-workflow-graph hidden");
  graph.setAttribute("data-ref-loop-graph", "");
  const tickets = new Elem("div", "ref-loop-tickets hidden");
  tickets.setAttribute("data-ref-loop-tickets", "");
  const friction = new Elem("div", "ref-loop-friction hidden");
  friction.setAttribute("data-ref-loop-friction", "");
  subrow.appendChild(graph);
  subrow.appendChild(tickets);
  subrow.appendChild(friction);
  root.appendChild(badge);
  root.appendChild(trend);
  root.appendChild(toggle);
  root.appendChild(subrow);
  return { root, badge, graph, friction };
}

const projLoopStrip = buildLoopStrip("project");
const modalLoopStrip = buildLoopStrip("audit");
const activeTimers = new Set();
let nextTimerId = 1;
const winListeners = Object.create(null);

const sandbox = {
  SVG_NS: "http://www.w3.org/2000/svg",
  modalWindowsInitialized: false,
  lastModalWindowInteractAt: 0,
  els: {
    projectOverviewBackdrop: projBackdrop,
    projectModalRefLoopStrip: projLoopStrip.root,
    refAuditLoopStrip: modalLoopStrip.root,
    refAuditBackdrop: refBackdrop,
    refAuditModal: refModal,
    refAuditClose: refClose,
    refAuditBody: refBody,
    refAuditFeedback: refFeedback,
    refAuditProjectBadge: refProjBadge,
    refAuditUpdatedMeta: refUpdatedMeta,
  },
  state: {
    projectModalOpen: false,
    projectModalProject: null,
    bossDialogueModalOpen: false,
  },
  document: {
    documentElement: docRoot,
    body: bodyEl,
    createElement(tag) { return new Elem(tag); },
    createElementNS(_ns, tag) { return new Elem(tag); },
    createTextNode(t) { return new TextNode(t); },
    createDocumentFragment() { return new Fragment(); },
    querySelector(sel) { return bodyEl.querySelector(sel); },
    querySelectorAll(sel) { return bodyEl.querySelectorAll(sel); },
    addEventListener() {},
  },
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    setInterval(_fn, _ms) {
      const id = nextTimerId++;
      activeTimers.add(id);
      return id;
    },
    clearInterval(id) { activeTimers.delete(id); },
    addEventListener(evt, fn) { (winListeners[evt] ||= []).push(fn); },
    removeEventListener() {},
  },
  el(tag, cls, text) { return new Elem(tag, cls, text); },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...kids) { n.children = []; kids.forEach((k) => n.appendChild(k)); },
  setCustomTooltip(n, tip) { n.setAttribute("data-tooltip", tip); },
  hideDarkTooltip() {},
  getLiveCrewRuns() { return []; },
  refreshCalls: 0,
  refreshDashboard() { sandbox.refreshCalls += 1; },
  closeProjectOverviewModal() {
    sandbox.state.projectModalOpen = false;
    sandbox.state.projectModalProject = null;
    projBackdrop.classList.add("hidden");
    qa.stopProjectRefactorAuditPoll();
    qa.teardownRefactorAuditLoopIfClosed();
    qa.syncModalBodyLock();
    qa.syncModalBodyScrollLock();
  },
  async fetch() {
    return {
      ok: true,
      status: 200,
      async json() { return { phase: "idle", running: false, history: [] }; },
    };
  },
};

const refSrc =
  fs.readFileSync(process.argv[2], "utf8") + "\n" + fs.readFileSync(process.argv[3], "utf8");
const loopSrc =
  fs.readFileSync(process.argv[4], "utf8") + "\n" + fs.readFileSync(process.argv[5], "utf8");
const mdConstsMatch = fullJs.match(
  /  const MAX_MD_BLOCK_DEPTH[\s\S]*?MD_TABLE_SEP_CELL_RE[^\n]*\n/
);
const mdConsts = mdConstsMatch ? mdConstsMatch[0] : "";
const mdHelpers = mdConsts + "\n" + [
  "normalizeMarkdownInput",
  "measureMarkdownIndent",
  "parseMarkdownListItem",
  "splitMarkdownTableRow",
  "parseMarkdownTableAlignments",
  "isMarkdownTableStart",
  "isMarkdownBlockBoundary",
  "indexBacktickRuns",
  "findNextBacktickRun",
  "findClosingBold",
  "findClosingItalic",
  "classifyMarkdownLinkUrl",
  "formatFileLinkLabel",
  "indexMarkdownLinkDelimiters",
  "parseMarkdownLinkAt",
  "renderInlineMarkdown",
  "buildMarkdownTable",
  "buildMarkdownList",
  "parseMarkdownBlocks",
  "renderMarkdownToFragment",
  "renderSecAuditMarkdown",
  "syncModalBodyLock",
  "syncModalBodyScrollLock",
  "initDraggableResizableModals",
  "handleGlobalKeydown",
].map((fn) => {
  try { return extractFn(fn); } catch (_e) { return ""; }
}).join("\n\n");

vm.createContext(sandbox);
vm.runInContext(
  mdHelpers + "\n" + refSrc + "\n" + loopSrc + `
this.__qa = {
  refAuditUi,
  refLoopUi,
  renderRefactorAuditModalBody,
  closeRefactorAuditModal,
  applyRefactorAuditStatus,
  applyRefactorAuditLoopData,
  loadProjectRefactorAuditLoop,
  teardownRefactorAuditLoopIfClosed,
  stopProjectRefactorAuditPoll,
  syncModalBodyLock,
  syncModalBodyScrollLock,
  initDraggableResizableModals,
  handleGlobalKeydown,
};`,
  sandbox
);
const qa = sandbox.__qa;

// --- PROBE 4: XSS-safe rendering of untrusted report markdown & finding fields ---
qa.refAuditUi.project = "demo-app";
qa.refAuditUi.modalOpen = true;
qa.refAuditUi.viewMode = "findings";
qa.refAuditUi.reportData = {
  project: "demo-app",
  content:
    "# Audit\n<script>alert(1)</script>\n" +
    "[evil](javascript:alert(2))\n[data](data:text/html,<b>x</b>)",
  severity_counts: { critical: 1, high: 0, medium: 0, low: 0, info: 0, total: 1 },
  findings: [
    {
      id: "C01-12345678",
      severity: "critical",
      title: '<script>alert("t")</script><img src=x onerror=alert(1)>',
      location: "`src/<svg onload=alert(2)>.py:1-9`",
      category: '<iframe src="javascript:alert(3)">Cat</iframe>',
      body_markdown: 'Bad [link](javascript:alert(4)) and <script>alert(5)</script>',
    },
  ],
};
qa.renderRefactorAuditModalBody();

function collectAllNodes(root, acc = []) {
  for (const c of root.children || []) {
    acc.push(c);
    collectAllNodes(c, acc);
  }
  return acc;
}

for (const mode of ["findings", "full"]) {
  qa.refAuditUi.viewMode = mode;
  qa.renderRefactorAuditModalBody();
  const nodes = collectAllNodes(refBody);
  const badTags = nodes.filter(
    (n) => n.nodeType === 1 && ["SCRIPT", "IFRAME", "IMG", "SVG"].includes(n.tagName)
  );
  assert.strictEqual(
    badTags.length,
    0,
    `Unsafe tags rendered in ${mode}: ${badTags.map((b) => b.tagName)}`
  );
  const badLinks = nodes.filter(
    (n) =>
      n.nodeType === 1 &&
      n.tagName === "A" &&
      /^(javascript|data):/i.test(String(n.getAttribute("href") || ""))
  );
  assert.strictEqual(badLinks.length, 0, `Unsafe link href rendered in ${mode}`);
}

// Hostile friction summary rendered as inert textContent
qa.refLoopUi.project = "demo-app";
qa.applyRefactorAuditLoopData("demo-app", {
  project: "demo-app",
  running: false,
  round: 1,
  max_rounds: 3,
  phase: "failed",
  friction_summary: "<img src=x onerror=alert(9)>",
  history: [],
  active_ticket_keys: [],
});
assert.strictEqual(projLoopStrip.friction.textContent, "<img src=x onerror=alert(9)>");
assert.strictEqual(projLoopStrip.friction.children.length, 0);

// --- PROBE 5A: Maximize / Restore injection & toggle ---
qa.initDraggableResizableModals();
const maxBtn = refHeaderActions.querySelector(".modal-window-max-btn");
assert.ok(maxBtn, "Maximize button was not injected into #ref-audit-modal");
assert.strictEqual(refHeaderActions.children[0], maxBtn);
assert.strictEqual(refHeaderActions.children[1], refClose);
maxBtn.click();
assert.strictEqual(refModal.classList.contains("is-window-maximized"), true);
assert.strictEqual(maxBtn.getAttribute("aria-pressed"), "true");
maxBtn.click();
assert.strictEqual(refModal.classList.contains("is-window-maximized"), false);
assert.strictEqual(maxBtn.getAttribute("aria-pressed"), "false");
refHeader.dispatchEvent("dblclick", { target: refHeader });
assert.strictEqual(refModal.classList.contains("is-window-maximized"), true);
refHeader.dispatchEvent("dblclick", { target: refHeader });
assert.strictEqual(refModal.classList.contains("is-window-maximized"), false);

// --- PROBE 5B: Layered scroll lock & synchronized polling teardown ---
sandbox.state.projectModalOpen = true;
sandbox.state.projectModalProject = "demo-app";
projBackdrop.classList.remove("hidden");
refBackdrop.classList.remove("hidden");
qa.refAuditUi.modalOpen = true;
qa.refAuditUi.project = "demo-app";
qa.syncModalBodyLock();
qa.syncModalBodyScrollLock();
assert.strictEqual(docRoot.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("has-open-modal"), true);

// Start both single-audit poll and loop poll
qa.applyRefactorAuditStatus({ running: true, report_exists: true, severity_counts: { total: 1 } });
qa.applyRefactorAuditLoopData("demo-app", {
  project: "demo-app",
  running: true,
  round: 1,
  max_rounds: 3,
  phase: "auditing",
  history: [],
  active_ticket_keys: [],
});
assert.strictEqual(activeTimers.size, 2);

// Press 'r' while Report Modal is open -> refresh shortcut MUST be suppressed
qa.handleGlobalKeydown({ key: "r", target: bodyEl });
assert.strictEqual(sandbox.refreshCalls, 0);

// First Escape closes Report modal ONLY (Project Overview stays open & locked)
qa.handleGlobalKeydown({ key: "Escape", target: bodyEl });
assert.strictEqual(qa.refAuditUi.modalOpen, false);
assert.strictEqual(refBackdrop.classList.contains("hidden"), true);
assert.strictEqual(sandbox.state.projectModalOpen, true);
assert.strictEqual(docRoot.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("has-open-modal"), true);
assert.strictEqual(activeTimers.size, 2);

// Second Escape closes Project Overview -> scroll lock removed & BOTH poll timers torn down!
qa.handleGlobalKeydown({ key: "Escape", target: bodyEl });
assert.strictEqual(sandbox.state.projectModalOpen, false);
assert.strictEqual(docRoot.classList.contains("is-modal-open"), false);
assert.strictEqual(bodyEl.classList.contains("is-modal-open"), false);
assert.strictEqual(bodyEl.classList.contains("has-open-modal"), false);
assert.strictEqual(activeTimers.size, 0);

console.log("GODEL_FRONTEND_PROBES_OK");
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(app_js),
            str(STATIC_DIR / "js" / "audit-modal-shared.js"),
            str(STATIC_DIR / "js" / "refactor-audit.js"),
            str(STATIC_DIR / "js" / "audit-loop-shared.js"),
            str(STATIC_DIR / "js" / "refactor-audit-loop.js"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node GÖDEL harness failed:\n{proc.stdout}\n{proc.stderr}"
    assert "GODEL_FRONTEND_PROBES_OK" in proc.stdout
