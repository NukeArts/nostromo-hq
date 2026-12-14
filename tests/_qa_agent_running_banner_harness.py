"""Shared Node DOM harness for QA agent currently-running banner edge-case tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings

# ---------------------------------------------------------------------------
# GÖDEL Probes 4, 5, 6: Node/DOM Runtime Edge Cases
# ---------------------------------------------------------------------------


def _run_node_harness(tmp_path: Path, test_body_js: str) -> str:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for DOM runtime tests"

    client = TestClient(
        create_app(
            make_settings(tmp_path, ensure_workspace=True, telemetry_text="", workload_user="agent")
        )
    )
    app_js = client.get("/static/app.js").text
    app_js_file = tmp_path / "app_v19.js"
    app_js_file.write_text(app_js, encoding="utf-8")

    harness = (
        r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const appJs = fs.readFileSync(process.env.APP_JS_PATH, "utf8");
const bootRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);"
);
const patchedJs = appJs.replace(
  bootRe,
  `window.__hq = {
    state,
    els,
    renderAgents,
    renderAgentView,
    renderCrewRuns,
    renderBossTicketsOverview,
    refreshDashboard,
    setActiveTab,
    formatAgentRunningStageLabel,
    formatElapsedFromIso,
    syncAgentElapsedTicker,
    stopAgentElapsedTicker,
    tickAgentRunningElapsed,
    showDarkTooltip,
  };
})();`
);
assert(patchedJs.includes("window.__hq ="), "Failed to expose __hq hook");

const byId = new Map();
const allTabButtons = [];

function mkEl(tag, id = "", cls = "", attrs = {}) {
  const attrMap = new Map();
  const listeners = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  for (const [k, v] of Object.entries(attrs)) attrMap.set(k, String(v));
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    id,
    type: "",
    value: "",
    disabled: false,
    checked: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    scope: "",
    colSpan: 1,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    _text: "",
    get childNodes() { return this.children; },
    get firstChild() { return this.children[0] || null; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      add(...names) { for (const n of names) if (n) classes.add(n); },
      remove(...names) { for (const n of names) classes.delete(n); },
      contains(n) { return classes.has(n); },
      toggle(n, force) {
        if (force === undefined) {
          if (classes.has(n)) { classes.delete(n); return false; }
          classes.add(n); return true;
        }
        if (force) classes.add(n); else classes.delete(n);
        return Boolean(force);
      },
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const c of child.children) {
          c.parentNode = this;
          this.children.push(c);
        }
        child.children = [];
        return child;
      }
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) {
        this.children.splice(idx, 1);
        child.parentNode = null;
      }
      return child;
    },
    setAttribute(k, v) {
      const s = String(v);
      attrMap.set(k, s);
      if (k === "id") { this.id = s; byId.set(s, this); }
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = s;
      }
    },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    hasAttribute(k) { return attrMap.has(k); },
    removeAttribute(k) { attrMap.delete(k); },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    click() {
      for (const fn of listeners.get("click") || []) fn({ target: this, preventDefault() {} });
    },
    focus() {},
    scrollIntoView() {},
    querySelector(sel) { return findAll(this, (n) => matchesSel(n, sel))[0] || null; },
    querySelectorAll(sel) { return findAll(this, (n) => matchesSel(n, sel)); },
    getBoundingClientRect() {
      return { top: 0, left: 0, bottom: 20, right: 100, width: 100, height: 20 };
    },
  };
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      node.dataset[camel] = String(v);
    }
  }
  if (id) byId.set(id, node);
  return node;
}

function matchesSel(node, sel) {
  if (!node || node.nodeType !== 1) return false;
  if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
  if (sel.startsWith("#")) return node.id === sel.slice(1);
  return node.tagName.toLowerCase() === sel.toLowerCase();
}

function findAll(root, pred, out = []) {
  if (!root || !root.children) return out;
  for (const child of root.children) {
    if (child.nodeType === 1) {
      if (pred(child)) out.push(child);
      findAll(child, pred, out);
    }
  }
  return out;
}

const ids = [
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "boss-agent-details",
  "boss-agent-details-meta", "overview-active-crews", "overview-active-crews-badge",
  "overview-active-crews-notice", "overview-active-crews-grid", "boss-active-crews",
  "boss-tickets-panel", "boss-tickets-summary", "boss-tickets-status-badge",
  "boss-tickets-notice", "boss-tickets-status-bar", "boss-ticket-list",
  "boss-ticket-list-disclosure", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-dialogue-empty", "boss-dialogue-detail",
  "boss-ticket-key", "boss-ticket-project", "boss-ticket-type", "boss-ticket-status",
  "boss-ticket-title", "boss-ticket-branch-row", "boss-start-crew-btn", "boss-reopen-ticket-btn",
  "boss-crew-skip-ui", "boss-crew-meta", "boss-crew-status-badge", "boss-crew-stepper",
  "boss-crew-stepper-list", "boss-crew-friction", "boss-crew-friction-label",
  "boss-crew-friction-text", "boss-crew-friction-actions", "boss-crew-notice",
  "boss-crew-log-box", "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-ticket-description", "boss-ticket-description-actions", "boss-dialogue-mode-chat",
  "boss-dialogue-mode-all", "boss-dialogue-heading", "boss-dialogue-count",
  "boss-dialogue-disclosure-bar", "boss-dialogue-thread", "boss-dialogue-error",
  "boss-dialogue-form", "boss-dialogue-role", "boss-ask-reasoning-btn",
  "boss-dialogue-mode-write", "boss-dialogue-mode-preview", "boss-dialogue-input",
  "boss-dialogue-preview", "boss-dialogue-submit-btn",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice", "telemetry-table-body",
  "telemetry-disclosure-bar", "filter-project", "filter-role", "filter-crew", "filter-status",
  "filter-reset-btn", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman",
  "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];
for (const id of ids) mkEl("div", id);
byId.get("boss-tickets-panel").setAttribute("data-mobile-view", "list");

const mockBody = mkEl("body", "body");
mockBody.appendChild(byId.get("nostromo-tooltip"));
byId.get("nostromo-tooltip").classList.add("hidden");
for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const btn = mkEl("button", `tab-${tab}`, "tab-btn", { "data-tab": tab });
  const badge = mkEl("span", `tab-status-${tab}`, "badge badge-neutral tab-badge");
  btn.appendChild(badge);
  allTabButtons.push(btn);
}

let nowMs = Date.parse("2026-12-10T06:16:00+01:00");
class MockDate extends Date {
  constructor(...args) {
    if (args.length === 0) super(nowMs);
    else super(...args);
  }
  static now() { return nowMs; }
}

let nextTimerId = 1;
const activeIntervals = new Map();
let totalIntervalsCreated = 0;
function fakeSetInterval(fn, ms) {
  const id = nextTimerId++;
  totalIntervalsCreated += 1;
  activeIntervals.set(id, { fn, ms });
  return id;
}
function fakeClearInterval(id) {
  activeIntervals.delete(id);
}

let viewportWidth = 1440;
const mockTicketDetails = new Map();
const fetchedUrls = [];
let mockDashboardResponse = null;

const sandbox = {
  console,
  URLSearchParams,
  Date: MockDate,
  Math,
  Number,
  String,
  Array,
  Object,
  Set,
  Map,
  RegExp,
  Promise,
  Error,
  setTimeout,
  clearTimeout,
  setInterval: fakeSetInterval,
  clearInterval: fakeClearInterval,
  window: {
    get innerWidth() { return viewportWidth; },
    innerHeight: 900,
    scrollY: 0,
    scrollTo() {},
    location: { hash: "#dev" },
    history: {
      replaceState(_s, _t, url) { sandbox.window.location.hash = String(url || ""); },
    },
    setInterval: fakeSetInterval,
    clearInterval: fakeClearInterval,
    addEventListener() {},
    matchMedia(q) {
      return { matches: q.includes("767px") && viewportWidth <= 767 };
    },
  },
  document: {
    body: mockBody,
    getElementById(id) { return byId.get(id) || null; },
    querySelectorAll(sel) {
      if (sel === ".tab-btn[data-tab]") return allTabButtons;
      return [];
    },
    querySelector() { return null; },
    createElement(tag) { return mkEl(tag); },
    createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
    createDocumentFragment() {
      return {
        nodeType: 11,
        children: [],
        appendChild(c) { this.children.push(c); return c; },
      };
    },
    addEventListener() {},
  },
  fetch: async (url) => {
    fetchedUrls.push(String(url));
    if (String(url).startsWith("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => mockDashboardResponse };
    }
    const m = String(url).match(/^\/api\/tickets\/([^?]+)/);
    if (m) {
      const tid = decodeURIComponent(m[1]);
      const detail = mockTicketDetails.get(tid);
      if (detail) return { ok: true, status: 200, json: async () => detail };
      return { ok: false, status: 404, json: async () => ({ detail: "Not found" }) };
    }
    throw new Error(`Unexpected fetch URL: ${url}`);
  },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

vm.createContext(sandbox);
vm.runInContext(patchedJs, sandbox);
const hq = sandbox.window.__hq;

function makeAgent(role, label, filename, activeCrews) {
  return {
    role,
    label,
    description: `${label} role`,
    artifact_filename: filename,
    latest_status: "ok",
    is_running: activeCrews.length > 0,
    active_ticket_key: activeCrews[0] ? activeCrews[0].ticket_key : null,
    active_cycle: activeCrews[0] ? activeCrews[0].cycle : null,
    active_stage: activeCrews[0] ? activeCrews[0].stage : null,
    active_crews: activeCrews,
    total_runs: 1,
    ok_count: 1,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: {
      ts: "2026-12-10T05:30:00+01:00",
      project: "nostromo-hq",
      role,
      status: "ok",
      notes: "Completed earlier",
      crew: "Crew 1",
    },
    runs: [],
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
}

(async () => {
"""
        + test_body_js
        + r"""
  console.log("GODEL_NODE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(app_js_file)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"Node GÖDEL test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "GODEL_NODE_OK" in proc.stdout
    return proc.stdout
