"""QA GÖDEL Check adversarial regression tests for TKT-0049 (Workflow & Cycle Bounce Visualizer)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _find_node_binary() -> str:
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


def _load_app_js(tmp_path: Path) -> str:
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    return resp.text


def _run_qa_node_vm(js: str, body_js: str) -> dict[str, object]:
    """Run app.js in a deterministic Node VM exposing workflow, tab, and scroll helpers."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const rawJs = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let rectVisible = true;
const rectOverrides = new Map();

function createNode(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: String(tagName || "div").toUpperCase(),
    id,
    type: "",
    value: "",
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    tabIndex: 0,
    isConnected: true,
    dataset: Object.create(null),
    style: Object.create(null),
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    _scrollTop: 0,
    _scrollLeft: 0,
    scrollHeight: 0,
    scrollWidth: 400,
    clientHeight: 200,
    clientWidth: 400,
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) {
      this._scrollTop = Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
    },
    get scrollLeft() { return this._scrollLeft; },
    set scrollLeft(v) {
      this._scrollLeft = Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
    },
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get outerHTML() { return ""; },
    set outerHTML(_v) { innerHtmlAssignments += 1; },
    insertAdjacentHTML() { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(val) {
      classes.clear();
      for (const token of String(val || "").split(/\s+/)) {
        if (token) classes.add(token);
      }
      attrs.set("class", Array.from(classes).join(" "));
    },
    classList: {
      add(...items) {
        for (const item of items) if (item) classes.add(item);
        attrs.set("class", Array.from(classes).join(" "));
      },
      remove(...items) {
        for (const item of items) classes.delete(item);
        attrs.set("class", Array.from(classes).join(" "));
      },
      toggle(item, force) {
        const next = force === undefined ? !classes.has(item) : Boolean(force);
        if (next) classes.add(item);
        else classes.delete(item);
        attrs.set("class", Array.from(classes).join(" "));
        return next;
      },
      contains(item) { return classes.has(item); },
    },
    get textContent() {
      if (this.children.length > 0 && !this._text) {
        return this.children.map((c) => c.textContent).join("");
      }
      return this._text;
    },
    set textContent(v) {
      this._text = v === null || v === undefined ? "" : String(v);
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    get childNodes() { return this.children; },
    setAttribute(k, v) {
      const str = String(v);
      attrs.set(k, str);
      if (k === "id") this.id = str;
      if (k === "class") this.className = str;
      if (k === "tabindex") this.tabIndex = Number(str);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const grand of child.children) {
          grand.parentNode = this;
          grand.parentElement = this;
          this.children.push(grand);
        }
        child.children = [];
        return child;
      }
      if (child.parentNode && Array.isArray(child.parentNode.children)) {
        const idx = child.parentNode.children.indexOf(child);
        if (idx >= 0) child.parentNode.children.splice(idx, 1);
      }
      child.parentNode = this;
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    replaceChildren(...items) {
      for (const existing of this.children) {
        existing.parentNode = null;
        existing.parentElement = null;
      }
      this.children = [];
      this._text = "";
      for (const item of items) {
        if (item !== null && item !== undefined) this.appendChild(item);
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(event) {
      const ev = event || {};
      ev.target = ev.target || this;
      ev.currentTarget = this;
      ev.preventDefault = ev.preventDefault || (() => {});
      ev.stopPropagation = ev.stopPropagation || (() => {});
      for (const fn of listeners.get(ev.type) || []) fn(ev);
      return true;
    },
    click() { this.dispatchEvent({ type: "click" }); },
    focus() { documentMock.activeElement = this; },
    scrollIntoView() {},
    getBoundingClientRect() {
      if (!rectVisible) {
        return { top: 0, left: 0, bottom: 0, right: 0, width: 0, height: 0 };
      }
      const nodeId = attrs.get("data-node-id");
      if (nodeId && rectOverrides.has(nodeId)) {
        return { ...rectOverrides.get(nodeId) };
      }
      if (classes.has("workflow-graph-canvas") && rectOverrides.has("canvas")) {
        return { ...rectOverrides.get("canvas") };
      }
      return { top: 100, left: 100, bottom: 136, right: 170, width: 70, height: 36 };
    },
    matches(sel) { return matchesSimple(this, sel); },
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSimple(cur, sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const parts = String(sel).split(",").map((s) => s.trim()).filter(Boolean);
      const out = [];
      const walk = (n) => {
        for (const ch of n.children || []) {
          if (ch.nodeType === 1) {
            if (parts.some((p) => matchesSimple(ch, p))) out.push(ch);
            walk(ch);
          }
        }
      };
      walk(this);
      return out;
    },
  };
  return node;
}

function matchesSimple(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const s = String(selector || "").trim();
  if (!s) return false;
  if (s.startsWith("#")) return node.id === s.slice(1);
  if (s.startsWith(".")) return node.classList.contains(s.slice(1));
  const attrMatch = /^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/.exec(s);
  if (attrMatch) {
    if (!node.hasAttribute(attrMatch[1])) return false;
    return attrMatch[2] === undefined
      ? true
      : node.getAttribute(attrMatch[1]) === attrMatch[2];
  }
  return node.tagName.toLowerCase() === s.toLowerCase();
}

function walkAll(root, out = []) {
  if (!root || root.nodeType !== 1) return out;
  out.push(root);
  for (const ch of root.children || []) walkAll(ch, out);
  return out;
}

const byId = new Map();
function ensureId(id, tag = "div", cls = "", parent = null) {
  let node = byId.get(id);
  if (!node) {
    node = createNode(tag, id);
    if (cls) node.className = cls;
    byId.set(id, node);
  }
  if (parent && node.parentNode !== parent) {
    parent.appendChild(node);
  }
  return node;
}

const bodyEl = createNode("body");
const panelOverview = ensureId("panel-overview", "section", "tab-panel", bodyEl);
const panelBoss = ensureId("panel-boss", "section", "tab-panel hidden", bodyEl);
const tabBtnOverview = createNode("button");
tabBtnOverview.className = "tab-btn is-active";
tabBtnOverview.dataset.tab = "overview";
bodyEl.appendChild(tabBtnOverview);
const tabBtnBoss = createNode("button");
tabBtnBoss.className = "tab-btn";
tabBtnBoss.dataset.tab = "boss";
bodyEl.appendChild(tabBtnBoss);

const detailEl = ensureId("boss-dialogue-detail", "div", "boss-dialogue-detail hidden", panelBoss);
ensureId("boss-dialogue-empty", "div", "empty-state", panelBoss);
ensureId("boss-ticket-key", "span", "badge", detailEl);
ensureId("boss-ticket-status", "span", "badge", detailEl);
ensureId("boss-ticket-project", "span", "meta-inline", detailEl);
ensureId("boss-ticket-type", "span", "meta-inline", detailEl);
ensureId("boss-ticket-title", "h3", "", detailEl);
ensureId("boss-ticket-branch-row", "div", "hidden", detailEl);
ensureId("boss-ticket-description", "div", "", detailEl);
ensureId("boss-ticket-description-actions", "div", "", detailEl);
ensureId("boss-dialogue-mode-chat", "button", "is-active", detailEl);
ensureId("boss-dialogue-mode-all", "button", "", detailEl);
ensureId("boss-dialogue-heading", "h4", "", detailEl);
ensureId("boss-dialogue-triage-status", "span", "hidden", detailEl);
ensureId("boss-dialogue-count", "span", "", detailEl);
ensureId("boss-dialogue-disclosure-bar", "div", "hidden", detailEl);
ensureId("boss-dialogue-thread", "ol", "boss-dialogue-thread", detailEl);
ensureId("boss-dialogue-error", "div", "hidden", detailEl);
ensureId("boss-start-crew-btn", "button", "btn-primary", detailEl);
ensureId("boss-reopen-ticket-btn", "button", "btn-secondary hidden", detailEl);
ensureId("boss-rerun-done-wrap", "div", "hidden", detailEl);
ensureId("boss-rerun-done-btn", "button", "", detailEl);
ensureId("boss-rerun-done-confirm", "div", "hidden", detailEl);
ensureId("boss-rerun-done-confirm-btn", "button", "", detailEl);
ensureId("boss-rerun-done-cancel-btn", "button", "", detailEl);
ensureId("boss-crew-skip-toggle", "label", "boss-crew-skip-toggle", detailEl);
ensureId("boss-crew-skip-ui", "input", "", detailEl);
ensureId("boss-crew-meta", "span", "hidden", detailEl);
ensureId("boss-crew-status-badge", "span", "badge", detailEl);
const stepperEl = ensureId("boss-crew-stepper", "div", "crew-stepper hidden", detailEl);
ensureId("boss-crew-stepper-list", "ol", "crew-stepper-list", stepperEl);
ensureId("boss-workflow-graph", "div", "workflow-graph hidden", stepperEl);
ensureId("boss-crew-friction", "div", "crew-friction hidden", detailEl);
ensureId("boss-crew-friction-label", "span", "", detailEl);
ensureId("boss-crew-friction-text", "span", "", detailEl);
ensureId("boss-crew-friction-actions", "div", "", detailEl);
ensureId("boss-crew-friction-cta", "div", "hidden", detailEl);
ensureId("boss-crew-notice", "div", "hidden", detailEl);
ensureId("boss-crew-log-box", "div", "hidden", detailEl);
ensureId("boss-crew-log-details", "details", "", detailEl);
ensureId("boss-crew-log-meta", "span", "", detailEl);
ensureId("boss-crew-log-tail", "pre", "", detailEl);

const documentMock = {
  body: bodyEl,
  documentElement: createNode("html"),
  activeElement: null,
  getElementById(id) {
    if (byId.has(id)) return byId.get(id);
    for (const n of walkAll(bodyEl)) {
      if (n.id === id) return n;
    }
    return null;
  },
  createElement(tag) { return createNode(tag); },
  createElementNS(_ns, tag) { return createNode(tag); },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text ?? ""), parentNode: null, parentElement: null };
  },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelector(sel) { return bodyEl.querySelector(sel); },
  querySelectorAll(sel) { return bodyEl.querySelectorAll(sel); },
  addEventListener() {},
};

const instrumentedJs = rawJs.replace(
  "setActiveTab(resolveInitialTabFromHash(), { updateHash: false });",
  `globalThis.__hq = {
    state, els, deriveBossWorkflowGraph, isDesignArtifactEntry,
    renderBossWorkflowGraph, renderBossCrewStepper, renderBossCrewControls,
    renderBossTicketDetail, alignWorkflowBounceSvg, scheduleWorkflowBounceAlignment,
    setActiveTab, snapshotScrollPositions, restoreScrollPositions, showDarkTooltip,
    initDarkTooltipController,
  };
  return;`
);

const windowListeners = new Map();
const sandbox = {
  console,
  document: documentMock,
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollX: 0,
    scrollY: 0,
    location: { hash: "", pathname: "/", search: "" },
    history: { pushState() {}, replaceState() {} },
    addEventListener(type, fn) {
      if (!windowListeners.has(type)) windowListeners.set(type, []);
      windowListeners.get(type).push(fn);
    },
    matchMedia() { return { matches: false }; },
    scrollTo() {},
  },
  dispatchWindowEvent(type, ev = {}) {
    for (const fn of windowListeners.get(type) || []) fn({ type, ...ev });
  },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async () => ({ ok: true, status: 200, async json() { return {}; } }),
  setTimeout() { return 1; },
  clearTimeout() {},
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
  assert,
  byId,
  bodyEl,
  documentMock,
  setRectVisible(flag) { rectVisible = Boolean(flag); },
  setRectOverride(key, rect) { rectOverrides.set(key, rect); },
  getInnerHtmlAssignments() { return innerHtmlAssignments; },
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

vm.runInNewContext(instrumentedJs, sandbox, { filename: "app.js" });
"""
    proc = subprocess.run(
        [node_bin, "-e", preamble + "\n" + body_js],
        input=js,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Stale Pre-Reopen CrewRunInfo Leakage Across Reopen Boundaries
# ---------------------------------------------------------------------------


def test_godel_reopened_ticket_ignores_stale_pre_reopen_succeeded_and_failed_runs(
    tmp_path: Path,
) -> None:
    """Freshly reopened tickets and Attempt 2 runs must not inherit Attempt 1 CrewRunInfo."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at, artifact_path = null) => ({
  id, role, kind, content, created_at, artifact_path,
});

// 1a. Ticket shipped via UI Crew (succeeded CrewRunInfo), then reopened (done -> open)
const staleSucceededRun = {
  ticket_id: 201,
  ticket_key: "TKT-0201",
  project: "nostromo-hq",
  status: "succeeded",
  skip_ui: false,
  current_stage: "DONE",
  current_cycle: 1,
  started_at: "2026-12-12T10:00:00Z",
  finished_at: "2026-12-12T10:15:00Z",
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "UI-DESIGNER", role: "ui-designer", step: "design", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "passed", verdict: "pass" },
    {
      stage: "UI-GRADER-C1",
      role: "ui-grader",
      step: "verify",
      cycle: 1,
      status: "passed",
      verdict: "pass",
    },
    { stage: "BOSS-SHIP", role: "boss", step: "ship", status: "passed" },
  ],
};
const reopenedOpenDetail = {
  id: 201,
  ticket_key: "TKT-0201",
  project: "nostromo-hq",
  status: "open",
  updated_at: "2026-12-12T11:00:00Z",
  context: [
    mk(1, "boss", "spec", "# Attempt 1 Spec", "2026-12-12T10:01:00Z"),
    mk(2, "dev", "handoff", "# Attempt 1 Handoff", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "Verdict: PASS", "2026-12-12T10:10:00Z"),
    mk(4, "system", "status_change", "Status changed from done to open", "2026-12-12T11:00:00Z"),
  ],
};

hq.state.latestCrew = { status: "ok", max_concurrent_crews: 2, runs: [staleSucceededRun] };
hq.state.selectedBossTicketId = 201;
hq.state.selectedBossTicketDetail = reopenedOpenDetail;
hq.renderBossCrewControls(reopenedOpenDetail);

const stepper = byId.get("boss-crew-stepper");
const graphEl = byId.get("boss-workflow-graph");
assert.strictEqual(
  stepper.classList.contains("hidden"),
  true,
  "Freshly reopened open ticket with stale pre-reopen succeeded CrewRunInfo must hide stepper"
);
assert.strictEqual(
  graphEl.classList.contains("hidden"),
  true,
  "Freshly reopened open ticket must not render Attempt 1 workflow graph"
);

// 1b. Reopened ticket: Attempt 2 ran via CLI & ended Blocked while stale succeeded run lingers
const attempt2BlockedDetail = {
  id: 201,
  ticket_key: "TKT-0201",
  project: "nostromo-hq",
  status: "blocked",
  updated_at: "2026-12-12T12:15:00Z",
  context: [
    ...reopenedOpenDetail.context,
    mk(5, "boss", "spec", "# Attempt 2 Spec", "2026-12-12T12:00:00Z"),
    mk(6, "dev", "handoff", "# Attempt 2 Handoff", "2026-12-12T12:05:00Z"),
    mk(7, "qa", "qa_report", "# Attempt 2 QA\nVerdict: FAIL", "2026-12-12T12:10:00Z"),
    mk(
      8,
      "system",
      "status_change",
      "Status changed from in_review to blocked",
      "2026-12-12T12:12:00Z",
    ),
  ],
};
const gAttempt2Blocked = hq.deriveBossWorkflowGraph(attempt2BlockedDetail, staleSucceededRun);
assert.ok(gAttempt2Blocked);
assert.strictEqual(
  gAttempt2Blocked.terminal.label,
  "Blocked",
  "Stale Attempt 1 succeeded CrewRunInfo must not override Attempt 2 Blocked status as Ship/Done"
);
assert.strictEqual(
  gAttempt2Blocked.terminal.state,
  "failed",
  "Attempt 2 Blocked terminal state must be failed"
);
assert.strictEqual(
  gAttempt2Blocked.hasDesign,
  false,
  "Stale Attempt 1 UI-DESIGNER stage must not bleed into Attempt 2 without DESIGN.md"
);

// 1c. Reopened blocked -> open: Attempt 1 failed DEV-C1, then Attempt 2 completed Done via CLI
const staleFailedRun = {
  ticket_id: 202,
  ticket_key: "TKT-0202",
  project: "nostromo-hq",
  status: "failed",
  exit_code: 1,
  current_stage: "DEV-C1",
  started_at: "2026-12-12T08:00:00Z",
  finished_at: "2026-12-12T08:10:00Z",
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 1 },
  ],
};
const attempt2DoneDetail = {
  id: 202,
  ticket_key: "TKT-0202",
  project: "nostromo-hq",
  status: "done",
  updated_at: "2026-12-12T09:30:00Z",
  context: [
    mk(10, "boss", "spec", "# Attempt 1 Spec", "2026-12-12T08:01:00Z"),
    mk(
      11,
      "system",
      "status_change",
      "Status changed from blocked to open",
      "2026-12-12T09:00:00Z",
    ),
    mk(12, "boss", "spec", "# Attempt 2 Spec", "2026-12-12T09:05:00Z"),
    mk(13, "dev", "handoff", "# Attempt 2 Handoff", "2026-12-12T09:15:00Z"),
    mk(14, "qa", "qa_report", "Verdict: PASS", "2026-12-12T09:20:00Z"),
  ],
};
const gAttempt2Done = hq.deriveBossWorkflowGraph(attempt2DoneDetail, staleFailedRun);
assert.ok(gAttempt2Done);
assert.strictEqual(
  gAttempt2Done.cycles[0].dev.state,
  "passed",
  "Stale Attempt 1 DEV-C1 failure must not mark Attempt 2 Dev C1 as failed"
);

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Hidden-Tab Render & Re-Alignment Upon Switching to Boss Tab
# ---------------------------------------------------------------------------


def test_godel_bounce_svg_realigns_after_hidden_tab_initial_render(tmp_path: Path) -> None:
    """Bounce SVG rendered while Boss tab is hidden must re-align once Boss tab becomes visible."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at) => ({
  id, role, kind, content, created_at, artifact_path: null,
});

const bounceDetail = {
  id: 301,
  ticket_key: "TKT-0301",
  project: "nostromo-hq",
  type: "feature",
  title: "Hidden tab bounce test",
  status: "done",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "# QA C1\nVerdict: FAIL", "2026-12-12T10:08:00Z"),
    mk(4, "dev", "handoff", "# Dev C2", "2026-12-12T10:12:00Z"),
    mk(5, "qa", "qa_report", "# QA C2\nVerdict: PASS", "2026-12-12T10:15:00Z"),
  ],
};

// Initial load occurs while Overview tab is active (panel-boss is display:none -> rects are 0x0)
sandbox.setRectVisible(false);
hq.state.activeTab = "overview";
hq.state.selectedBossTicketId = 301;
hq.state.selectedBossTicketDetail = bounceDetail;
hq.renderBossTicketDetail(bounceDetail);

// Now user switches to Boss tab -> real layout geometry is available
sandbox.setRectVisible(true);
sandbox.setRectOverride("canvas", {
  top: 200, left: 20, bottom: 290, right: 700, width: 680, height: 90,
});
sandbox.setRectOverride("qa-c1", {
  top: 210, left: 240, bottom: 246, right: 310, width: 70, height: 36,
});
sandbox.setRectOverride("dev-c2", {
  top: 210, left: 340, bottom: 246, right: 410, width: 70, height: 36,
});

hq.setActiveTab("boss", { updateHash: false });
// Even after an unchanged poll refresh, bounce SVG must align to measured rects
hq.renderBossCrewControls(bounceDetail);

const graphEl = byId.get("boss-workflow-graph");
const bounceSvg = graphEl.querySelector(".workflow-bounce-svg");
const bouncePath = graphEl.querySelector(".workflow-bounce-path");
assert.ok(bounceSvg && bouncePath);
assert.strictEqual(
  bounceSvg.getAttribute("viewBox"),
  "0 0 680 24",
  "Bounce SVG viewBox must align to measured canvas width (680) once Boss tab is visible"
);
const dAttr = bouncePath.getAttribute("d") || "";
// Expected x1 = (240 - 20) + 35 = 255.0, x2 = (340 - 20) + 35 = 355.0
assert.ok(
  dAttr.startsWith("M 255.0 0") && dAttr.endsWith("L 355.0 3.5"),
  `Bounce SVG path remained stuck on unaligned estimate after tab became visible: ${dAttr}`
);

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: skip_ui=True With Explicit "skipped" UI Stage in stage_history
# ---------------------------------------------------------------------------


def test_godel_skip_ui_with_skipped_ui_stage_omits_phantom_ui_nodes(tmp_path: Path) -> None:
    """A skipped UI-GRADER stage under skip_ui=true must not fabricate UI nodes in later cycles."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at) => ({
  id, role, kind, content, created_at, artifact_path: null,
});

const run = {
  ticket_id: 401,
  ticket_key: "TKT-0401",
  project: "nostromo-hq",
  status: "running",
  skip_ui: true,
  current_stage: "DEV-C2",
  current_cycle: 2,
  active_roles: ["dev"],
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "failed", verdict: "fail" },
    { stage: "UI-GRADER-C1", role: "ui-grader", step: "verify", cycle: 1, status: "skipped" },
    { stage: "DEV-C2", role: "dev", step: "dev", cycle: 2, status: "running" },
  ],
};
const detail = {
  id: 401,
  ticket_key: "TKT-0401",
  project: "nostromo-hq",
  status: "in_progress",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "# QA C1\nVerdict: FAIL", "2026-12-12T10:08:00Z"),
  ],
};

const graph = hq.deriveBossWorkflowGraph(detail, run);
assert.ok(graph);
assert.strictEqual(
  graph.skipUi,
  true,
  "skip_ui=true with only skipped ui stage must stay skipUi=true"
);
assert.strictEqual(
  graph.cycles[0].verifiers.length,
  1,
  "Cycle 1 must omit UI-Grader when skip_ui=true and no ui_grade exists"
);
assert.strictEqual(
  graph.cycles[1].verifiers.length,
  1,
  "Cycle 2 must not fabricate a phantom UI Pending verifier when skip_ui=true"
);

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Design Artifact Filename Matching Precision
# ---------------------------------------------------------------------------


def test_godel_design_artifact_matcher_rejects_unrelated_filenames(tmp_path: Path) -> None:
    """Artifacts like api-design.md or redesign.md.bak must not match as DESIGN.md."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;

const truePositives = [
  { kind: "artifact", role: "boss", artifact_path: ".agent-board/DESIGN.md", content: "# Spec" },
  { kind: "artifact", role: "boss", artifact_path: "DESIGN.md", content: "" },
  { kind: "artifact", role: "boss", artifact_path: "foo\\bar\\design.md", content: "" },
  { kind: "artifact", role: "ui-designer", artifact_path: "custom.md", content: "# Notes" },
];
for (const entry of truePositives) {
  assert.strictEqual(
    hq.isDesignArtifactEntry(entry),
    true,
    `Expected true for ${entry.artifact_path}`
  );
}

const falsePositives = [
  {
    kind: "artifact",
    role: "dev",
    artifact_path: "docs/api-design.md",
    content: "# API Architecture",
  },
  {
    kind: "artifact",
    role: "dev",
    artifact_path: "notes/redesign.md",
    content: "# Migration Notes",
  },
  {
    kind: "artifact",
    role: "dev",
    artifact_path: ".agent-board/DESIGN.md.bak",
    content: "# Backup",
  },
];
for (const entry of falsePositives) {
  assert.strictEqual(
    hq.isDesignArtifactEntry(entry),
    false,
    `Unrelated artifact_path must not trigger UI Design node: ${entry.artifact_path}`
  );
}

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Adversarial XSS, Control Chars, Unicode & Oversized Inputs
# ---------------------------------------------------------------------------


def test_godel_xss_unicode_control_chars_and_oversized_inputs(tmp_path: Path) -> None:
    """Untrusted payloads in verdicts, timestamps, and failure_reason must remain safe & clamped."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const hugePayload = "<img src=x onerror=alert(1)>\n\n\r\t\u0000" + "🔥🧪".repeat(2500);
const evilDetail = {
  id: 501,
  ticket_key: 'TKT-0501"<script>alert(1)</script>',
  project: "nostromo-hq",
  status: "blocked",
  updated_at: hugePayload,
  context: [
    {
      id: 1,
      role: "boss",
      kind: "spec",
      content: "# Spec\n" + hugePayload,
      created_at: "not-a-date\n<svg onload=1>",
    },
    {
      id: 2,
      role: "qa",
      kind: "qa_report",
      content: "Verdict: FAIL\n" + hugePayload,
      created_at: hugePayload,
    },
  ],
};
const evilRun = {
  ticket_id: 501,
  ticket_key: evilDetail.ticket_key,
  project: "nostromo-hq",
  status: "failed",
  failure_reason: hugePayload,
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "failed", verdict: "fail" },
  ],
};

hq.state.latestCrew = { status: "ok", max_concurrent_crews: 2, runs: [evilRun] };
hq.state.selectedBossTicketId = 501;
hq.state.selectedBossTicketDetail = evilDetail;
hq.renderBossCrewControls(evilDetail);

const graphEl = byId.get("boss-workflow-graph");
const nodes = graphEl.querySelectorAll(".wf-node");
assert.ok(nodes.length >= 4);
for (const n of nodes) {
  assert.strictEqual(n.hasAttribute("title"), false, "Zero native title attributes allowed");
  const tip = n.getAttribute("data-tooltip") || "";
  assert.ok(tip.length > 0 && tip.length <= 160, `Tooltip exceeded 160 chars: ${tip.length}`);
  assert.ok(tip.split("\n").length <= 3, `Tooltip exceeded 3 lines: ${tip.split("\n").length}`);
  assert.strictEqual(
    /[\u0000-\u0009\u000b-\u001f\u007f]/.test(tip),
    false,
    "Control chars leaked into tooltip"
  );
  hq.showDarkTooltip(n);
}
assert.strictEqual(sandbox.getInnerHtmlAssignments(), 0, "Zero innerHTML sinks allowed");

console.log(JSON.stringify({ ok: true, nodeCount: nodes.length }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res["ok"] is True


# ---------------------------------------------------------------------------
# GÖDEL Probe 6: Scroll Snapshot/Restore Isolation Across Polls & Ticket Switches
# ---------------------------------------------------------------------------


def test_godel_scroll_snapshot_restore_preserves_same_ticket_and_resets_on_switch(
    tmp_path: Path,
) -> None:
    """Scroll snapshot/restore preserves scrollLeft only on the same ticket."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at) => ({
  id, role, kind, content, created_at, artifact_path: null,
});

const ticketA = {
  id: 601,
  ticket_key: "TKT-0601",
  project: "nostromo-hq",
  type: "feature",
  title: "Ticket A",
  status: "done",
  context: [
    mk(1, "boss", "spec", "# Spec A", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev A1", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "Verdict: FAIL", "2026-12-12T10:08:00Z"),
    mk(4, "dev", "handoff", "# Dev A2", "2026-12-12T10:12:00Z"),
    mk(5, "qa", "qa_report", "Verdict: PASS", "2026-12-12T10:15:00Z"),
  ],
};
const ticketB = {
  id: 602,
  ticket_key: "TKT-0602",
  project: "nostromo-hq",
  type: "feature",
  title: "Ticket B",
  status: "done",
  context: [
    mk(11, "boss", "spec", "# Spec B", "2026-12-12T11:00:00Z"),
    mk(12, "dev", "handoff", "# Dev B1", "2026-12-12T11:05:00Z"),
    mk(13, "qa", "qa_report", "Verdict: PASS", "2026-12-12T11:10:00Z"),
  ],
};

hq.state.selectedBossTicketId = 601;
hq.state.selectedBossTicketDetail = ticketA;
hq.renderBossTicketDetail(ticketA);

const graphEl = byId.get("boss-workflow-graph");
const railA = graphEl.querySelector(".workflow-graph-rail");
railA.scrollLeft = 210;

// Same-ticket snapshot -> update -> restore keeps scrollLeft = 210
const snapSame = hq.snapshotScrollPositions(documentMock);
const ticketAUpdated = {
  ...ticketA,
  context: [...ticketA.context, mk(6, "boss", "git_event", "Merged", "2026-12-12T10:20:00Z")],
};
hq.state.selectedBossTicketDetail = ticketAUpdated;
hq.renderBossCrewControls(ticketAUpdated);
hq.restoreScrollPositions(snapSame, documentMock);
assert.strictEqual(graphEl.querySelector(".workflow-graph-rail").scrollLeft, 210);

// Switching to Ticket B must NOT inherit Ticket A's scrollLeft = 210
const snapBeforeSwitch = hq.snapshotScrollPositions(documentMock);
hq.state.selectedBossTicketId = 602;
hq.state.selectedBossTicketDetail = ticketB;
hq.renderBossTicketDetail(ticketB);
hq.restoreScrollPositions(snapBeforeSwitch, documentMock);
assert.strictEqual(graphEl.querySelector(".workflow-graph-rail").scrollLeft, 0);

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 7 (Cycle 2): Multi-Reopen (Attempt 1 -> Attempt 2 -> Attempt 3)
# & Exact-Boundary Timestamp Equality Isolation
# ---------------------------------------------------------------------------


def test_godel_c2_multi_reopen_attempt_three_and_equal_timestamp_isolation(
    tmp_path: Path,
) -> None:
    """Double-reopened tickets isolate Attempt 3 and reject equal-timestamp stale runs."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at, artifact_path = null) => ({
  id, role, kind, content, created_at, artifact_path,
});

// Attempt 1 (done + DESIGN.md) -> Reopen 1 -> Attempt 2 (blocked + failed run) -> Reopen 2
const attempt2FailedRun = {
  ticket_id: 701,
  ticket_key: "TKT-0701",
  project: "nostromo-hq",
  status: "failed",
  current_stage: "QA-C1",
  failure_reason: "Attempt 2 QA failed",
  started_at: "2026-12-12T12:00:00Z",
  finished_at: "2026-12-12T13:00:00Z", // Exact timestamp equality with Reopen 2 boundary!
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "UI-DESIGNER", role: "ui-designer", step: "design", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 1 },
  ],
};

const baseMultiReopenContext = [
  mk(1, "boss", "spec", "# Attempt 1 Spec", "2026-12-12T10:00:00Z"),
  mk(2, "ui-designer", "artifact", "# Design", "2026-12-12T10:02:00Z", ".agent-board/DESIGN.md"),
  mk(3, "dev", "handoff", "# Dev A1", "2026-12-12T10:05:00Z"),
  mk(4, "qa", "qa_report", "Verdict: PASS", "2026-12-12T10:10:00Z"),
  mk(5, "boss", "status_change", "Changed status from `done` to `open`", "2026-12-12T11:00:00Z"),
  mk(6, "boss", "spec", "# Attempt 2 Spec", "2026-12-12T12:01:00Z"),
  mk(7, "dev", "handoff", "# Dev A2 C1", "2026-12-12T12:05:00Z"),
  mk(8, "qa", "qa_report", "Verdict: FAIL", "2026-12-12T12:10:00Z"),
  mk(9, "boss", "status_change", "Changed status from `blocked` to `open`", "2026-12-12T13:00:00Z"),
];

// Case 7A: Freshly reopened a second time (status=open, equal finished_at === boundary) -> null
const freshlyReopenedTwice = {
  id: 701,
  ticket_key: "TKT-0701",
  project: "nostromo-hq",
  status: "open",
  updated_at: "2026-12-12T13:00:00Z",
  context: baseMultiReopenContext,
};
assert.strictEqual(
  hq.deriveBossWorkflowGraph(freshlyReopenedTwice, attempt2FailedRun),
  null,
  "Second reopen with equal-timestamp pre-reopen run must return null"
);

// Case 7B: Attempt 3 completes via CLI (done) while Attempt 2's failed run lingers in /api/crew
const attempt3DoneCli = {
  id: 701,
  ticket_key: "TKT-0701",
  project: "nostromo-hq",
  status: "done",
  updated_at: "2026-12-12T14:20:00Z",
  context: [
    ...baseMultiReopenContext,
    mk(10, "boss", "spec", "# Attempt 3 Spec", "2026-12-12T14:00:00Z"),
    mk(11, "dev", "handoff", "# Dev A3 C1", "2026-12-12T14:05:00Z"),
    mk(12, "qa", "qa_report", "Verdict: PASS", "2026-12-12T14:15:00Z"),
    mk(13, "boss", "git_event", "Squash-merged Attempt 3", "2026-12-12T14:20:00Z"),
  ],
};
const gA3 = hq.deriveBossWorkflowGraph(attempt3DoneCli, attempt2FailedRun);
assert.ok(gA3);
assert.strictEqual(gA3.hasDesign, false, "Attempt 1 DESIGN.md must not leak into Attempt 3");
assert.strictEqual(gA3.cycles.length, 1, "Attempt 3 must have exactly 1 cycle");
assert.strictEqual(gA3.bounces.length, 0, "Attempt 2 FAIL must not leak a bounce into Attempt 3");
assert.strictEqual(gA3.cycles[0].dev.state, "passed");
assert.strictEqual(gA3.cycles[0].verifiers[0].state, "passed");
assert.strictEqual(gA3.terminal.state, "passed");
assert.strictEqual(gA3.summary.text, "1 cycle · Clean pass");
assert.strictEqual(
  gA3.initialNodes[0].entryMeta.entry.id,
  10,
  "Spec node must point to Attempt 3 spec"
);

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 8 (Cycle 2): Partial Zero-Width Node Guard, Unchanged-Poll Retry,
# and Window Resize Re-Alignment
# ---------------------------------------------------------------------------


def test_godel_c2_partial_zero_width_retry_and_window_resize_realignment(
    tmp_path: Path,
) -> None:
    """Partial unmeasured nodes retry on unchanged polls; window resize realigns on Boss tab."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
hq.initDarkTooltipController();
const mk = (id, role, kind, content, created_at) => ({
  id, role, kind, content, created_at, artifact_path: null,
});

const bounceDetail = {
  id: 801,
  ticket_key: "TKT-0801",
  project: "nostromo-hq",
  type: "feature",
  title: "Resize & partial rect alignment",
  status: "done",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "# QA C1\nVerdict: FAIL", "2026-12-12T10:08:00Z"),
    mk(4, "dev", "handoff", "# Dev C2", "2026-12-12T10:15:00Z"),
    mk(5, "qa", "qa_report", "# QA C2\nVerdict: PASS", "2026-12-12T10:20:00Z"),
  ],
};

// Phase 1: Canvas width=680, qa-c1 width=68, but dev-c2 momentarily has width=0
hq.setActiveTab("boss", { updateHash: false });
sandbox.setRectVisible(true);
sandbox.setRectOverride("canvas", {
  top: 0, left: 0, bottom: 80, right: 680, width: 680, height: 80,
});
sandbox.setRectOverride("qa-c1", {
  top: 10, left: 260, bottom: 46, right: 328, width: 68, height: 36,
});
sandbox.setRectOverride("dev-c2", {
  top: 10, left: 420, bottom: 46, right: 420, width: 0, height: 36,
});

hq.state.selectedBossTicketId = 801;
hq.state.selectedBossTicketDetail = bounceDetail;
hq.renderBossTicketDetail(bounceDetail);

const graphEl = byId.get("boss-workflow-graph");
const railBefore = graphEl.querySelector(".workflow-graph-rail");
assert.strictEqual(
  graphEl.getAttribute("data-bounce-aligned"),
  "0",
  "Partial zero-width target node must mark data-bounce-aligned='0'"
);

// Phase 2: dev-c2 layout finishes; unchanged poll retries alignment without rebuilding DOM
sandbox.setRectOverride("dev-c2", {
  top: 10, left: 420, bottom: 46, right: 488, width: 68, height: 36,
});
hq.renderBossCrewControls(bounceDetail);
assert.strictEqual(
  graphEl.querySelector(".workflow-graph-rail"),
  railBefore,
  "Unchanged poll retry must reuse rail DOM without CLS rebuild"
);
assert.strictEqual(graphEl.getAttribute("data-bounce-aligned"), "1");
const svg = graphEl.querySelector(".workflow-bounce-svg");
assert.strictEqual(svg.getAttribute("viewBox"), "0 0 680 24");
const pathAt680 = graphEl.querySelector(".workflow-bounce-path").getAttribute("d");
assert.ok(pathAt680.includes("294.0") && pathAt680.includes("454.0"));

// Phase 3: Viewport resizes to narrower geometry (520px); window resize realigns on Boss tab
sandbox.setRectOverride("canvas", {
  top: 0, left: 0, bottom: 80, right: 520, width: 520, height: 80,
});
sandbox.setRectOverride("qa-c1", {
  top: 10, left: 190, bottom: 46, right: 254, width: 64, height: 36,
});
sandbox.setRectOverride("dev-c2", {
  top: 10, left: 320, bottom: 46, right: 384, width: 64, height: 36,
});
sandbox.dispatchWindowEvent("resize");

assert.strictEqual(svg.getAttribute("viewBox"), "0 0 520 24");
const pathAt520 = graphEl.querySelector(".workflow-bounce-path").getAttribute("d");
assert.ok(
  pathAt520.includes("222.0") && pathAt520.includes("352.0"),
  `Expected resized bounce path (222.0 -> 352.0), got: ${pathAt520}`
);

// Phase 4: Window resize while on Overview tab must be a safe no-op
hq.setActiveTab("overview", { updateHash: false });
sandbox.setRectVisible(false);
sandbox.dispatchWindowEvent("resize");
assert.strictEqual(
  graphEl.getAttribute("data-bounce-aligned"),
  "1",
  "Resize on hidden Overview tab must not clobber Boss alignment state"
);

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 9 (Cycle 2): Terminal Entry Binding (Pending vs Blocked vs Done)
# & Stale-Closure Click-to-Jump Safety Across Unchanged-Fingerprint Polls
# ---------------------------------------------------------------------------


def test_godel_c2_terminal_binding_and_stale_closure_click_to_jump(
    tmp_path: Path,
) -> None:
    """Pending Ship ignores Dev git_event; Blocked prefers status_change; clicks stay fresh."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at) => ({
  id, role, kind, content, created_at, artifact_path: null,
});

// 9A: In-progress ticket with Dev git_event -> Ship is pending and NOT clickable
const inProgressDetail = {
  id: 901,
  ticket_key: "TKT-0901",
  project: "nostromo-hq",
  type: "feature",
  title: "Terminal binding check",
  status: "in_progress",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(3, "dev", "git_event", "Pushed feature branch commit abc1234", "2026-12-12T10:06:00Z"),
  ],
};
const gLive = hq.deriveBossWorkflowGraph(inProgressDetail, null);
assert.strictEqual(gLive.terminal.state, "pending");
assert.strictEqual(gLive.terminal.entryMeta, null, "Pending Ship must not bind Dev git_event");

// 9B: Blocked ticket with Dev git_event + status_change -> Blocked prefers status_change
const blockedDetail = {
  ...inProgressDetail,
  status: "blocked",
  context: [
    ...inProgressDetail.context,
    mk(
      4,
      "boss",
      "status_change",
      "Changed status from `in_progress` to `blocked`",
      "2026-12-12T10:20:00Z"
    ),
  ],
};
const gBlocked = hq.deriveBossWorkflowGraph(blockedDetail, null);
assert.strictEqual(gBlocked.terminal.state, "failed");
assert.strictEqual(gBlocked.terminal.label, "Blocked");
assert.strictEqual(
  gBlocked.terminal.entryMeta.entry.id,
  4,
  "Blocked terminal node must prefer terminal status_change over earlier Dev git_event"
);

// 9C: Stale-closure click-to-jump safety across an unchanged-fingerprint poll
const doneDetail1 = {
  id: 902,
  ticket_key: "TKT-0902",
  project: "nostromo-hq",
  type: "feature",
  title: "Closure freshness check",
  status: "done",
  context: [
    mk(10, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(11, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(12, "qa", "qa_report", "Verdict: PASS", "2026-12-12T10:10:00Z"),
    mk(13, "boss", "git_event", "Merged to main", "2026-12-12T10:15:00Z"),
  ],
};
hq.state.selectedBossTicketId = 902;
hq.state.selectedBossTicketDetail = doneDetail1;
hq.state.bossDialogueMode = "chat";
hq.renderBossTicketDetail(doneDetail1);

const graphEl = byId.get("boss-workflow-graph");
const specBtnBefore = graphEl.querySelector('[data-node-id="spec"]');
const shipBtnBefore = graphEl.querySelector('[data-node-id="ship"]');
assert.strictEqual(shipBtnBefore.tagName, "BUTTON");

// Append a user comment -> workflow fingerprint stays identical, so specBtnBefore is reused
const doneDetail2 = {
  ...doneDetail1,
  context: [
    ...doneDetail1.context,
    mk(14, "user", "comment", "Thanks for shipping!", "2026-12-12T10:30:00Z"),
  ],
};
hq.state.selectedBossTicketDetail = doneDetail2;
hq.renderBossCrewControls(doneDetail2);
assert.strictEqual(
  graphEl.querySelector('[data-node-id="spec"]'),
  specBtnBefore,
  "Appending a non-workflow comment must keep existing button DOM"
);

// Click reused specBtnBefore -> must resolve fresh doneDetail2 (5 entries) & spotlight #10
specBtnBefore.click();
assert.strictEqual(hq.state.bossDialogueMode, "all");
const threadItems = byId.get("boss-dialogue-thread").children;
assert.strictEqual(
  threadItems.length,
  5,
  "Clicking a cached graph node must render fresh ticket detail including post-render comments"
);
const spotlighted = threadItems.filter((li) => li.classList.contains("is-spotlight-target"));
assert.strictEqual(spotlighted.length, 1);
assert.ok(spotlighted[0].getAttribute("data-context-entry-key").includes("|10|"));

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}


# ---------------------------------------------------------------------------
# GÖDEL Probe 10 (Cycle 2): Skipped UI-Designer + Skipped UI-Grader + Unparseable
# Verdict Report + Real Pipe-Delimited Metadata Bounce Sequence
# ---------------------------------------------------------------------------


def test_godel_c2_skipped_design_and_ui_unparseable_verdict_and_pipe_headers(
    tmp_path: Path,
) -> None:
    """Skipped UI stages stay omitted; unparseable verdict stays Logged; pipe headers work."""
    js = _load_app_js(tmp_path)
    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at) => ({
  id, role, kind, content, created_at, artifact_path: null,
});

// 10A: Both UI-DESIGNER and UI-GRADER-C1 explicitly skipped under skip_ui=true
const skipBothRun = {
  ticket_id: 1001,
  ticket_key: "TKT-1001",
  project: "nostromo-hq",
  status: "succeeded",
  skip_ui: true,
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "UI-DESIGNER", role: "ui-designer", step: "design", status: "skipped" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "passed", verdict: "pass" },
    { stage: "UI-GRADER-C1", role: "ui-grader", step: "verify", cycle: 1, status: "skipped" },
    { stage: "BOSS-SHIP", role: "boss", step: "ship", status: "passed" },
  ],
};
const skipBothDetail = {
  id: 1001,
  ticket_key: "TKT-1001",
  project: "nostromo-hq",
  status: "done",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "Verdict: PASS", "2026-12-12T10:08:00Z"),
  ],
};
const gSkip = hq.deriveBossWorkflowGraph(skipBothDetail, skipBothRun);
assert.strictEqual(gSkip.hasDesign, false, "Skipped UI-DESIGNER must not show Design node");
assert.strictEqual(gSkip.skipUi, true, "Skipped UI-GRADER must preserve skipUi=true");
assert.strictEqual(gSkip.initialNodes.length, 1);
assert.strictEqual(gSkip.cycles[0].verifiers.length, 1);

// 10B: Context-only in_progress ticket with unparseable QA verdict stays Logged & clickable
const draftQaDetail = {
  id: 1002,
  ticket_key: "TKT-1002",
  project: "nostromo-hq",
  status: "in_progress",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", "# Dev C1", "2026-12-12T10:05:00Z"),
    mk(3, "qa", "qa_report", "# Draft QA Notes\nStill checking.", "2026-12-12T10:08:00Z"),
  ],
};
const gDraft = hq.deriveBossWorkflowGraph(draftQaDetail, null);
assert.strictEqual(gDraft.cycles[0].verifiers[0].state, "pending");
assert.strictEqual(gDraft.cycles[0].verifiers[0].statusText, "Logged");
assert.ok(gDraft.cycles[0].verifiers[0].entryMeta, "Unparseable QA report must remain clickable");

// 10C: Real nostromo pipe-delimited headers in sequential 2-cycle bounce
const c1Meta = "- **Ticket:** `TKT-1003` | **Cycle:** 1 | **Crew:** `Crew 1`";
const c2Meta = "- **Ticket:** `TKT-1003` | **Cycle:** 2 | **Crew:** `Crew 1`";
const pipeDetail = {
  id: 1003,
  ticket_key: "TKT-1003",
  project: "nostromo-hq",
  status: "done",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "dev", "handoff", `# Developer Handoff\n\n${c1Meta}`, "2026-12-12T10:05:00Z"),
    mk(
      3,
      "qa",
      "qa_report",
      `# QA Review Report\n\n${c1Meta}\n- **Verdict: FAIL**`,
      "2026-12-12T10:08:00Z"
    ),
    mk(4, "dev", "handoff", `# Developer Handoff\n\n${c2Meta}`, "2026-12-12T10:15:00Z"),
    mk(
      5,
      "qa",
      "qa_report",
      `# QA Review Report\n\n${c2Meta}\n- **Verdict: PASS**`,
      "2026-12-12T10:20:00Z"
    ),
  ],
};
const gPipe = hq.deriveBossWorkflowGraph(pipeDetail, null);
assert.strictEqual(gPipe.cycles.length, 2);
assert.strictEqual(gPipe.bounces.length, 1);
assert.strictEqual(gPipe.bounces[0].shortLabel, "QA ✕");
assert.strictEqual(gPipe.cycles[0].verifiers[0].state, "failed");
assert.strictEqual(gPipe.cycles[1].verifiers[0].state, "passed");
assert.strictEqual(gPipe.summary.text, "2 cycles · 1 bounce");

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_qa_node_vm(js, body_js)
    assert res == {"ok": True}
