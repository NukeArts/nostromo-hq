"""QA GÖDEL Check adversarial regression tests for TKT-0025."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tests._static_bundle import (
    materialized_app_js_path,
    materialized_styles_css_path,
)
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_JS_PATH = materialized_app_js_path()
STYLES_CSS_PATH = materialized_styles_css_path()


def _run_node(js_source: str, harness_script: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime required for QA behavioral verification"
    proc = subprocess.run(
        [node_bin, "-e", harness_script],
        input=js_source,
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node QA harness failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


# GÖDEL Probe 1 (Defect 1): Optimistic Start Crew launch syncs Overview UI
# ---------------------------------------------------------------------------


_START_CREW_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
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
    hidden: false,
    open: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    _text: "",
    get textContent() {
      if (this.children.length > 0) {
        return this.children.map((c) => c.textContent).join("");
      }
      return this._text;
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(v) {
      classes.clear();
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) {
        classes.add(tok);
      }
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = String(v);
      }
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) node.appendChild(c);
        child.children = [];
        return child;
      }
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx !== -1) node.children.splice(idx, 1);
      return child;
    },
    get firstChild() {
      return node.children[0] || null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(type, ev = {}) {
      const fns = listeners.get(type) || [];
      for (const fn of fns) fn(ev);
    },
    focus() {},
    scrollIntoView() {},
    querySelectorAll(sel) {
      const res = [];
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      function walk(n) {
        for (const ch of n.children || []) {
          if (cls && ch.classList && ch.classList.contains(cls)) res.push(ch);
          walk(ch);
        }
      }
      walk(node);
      return res;
    },
    querySelector(sel) {
      return node.querySelectorAll(sel)[0] || null;
    },
  };
  return node;
}

const byId = new Map();
function ensureId(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createEl(tag, id));
  return byId.get(id);
}

const requiredIds = [
  "overall-health-badge", "last-updated", "global-error-banner", "refresh-btn",
  "live-refresh-pill", "live-refresh-toggle", "live-refresh-label", "refresh-interval",
  "tab-overview", "tab-boss", "tab-ui-designer", "tab-dev", "tab-qa", "tab-ui-grader",
  "tab-status-overview", "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
  "tab-status-qa", "tab-status-ui-grader",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader",
  "overview-active-crews", "overview-active-crews-badge", "overview-active-crews-notice",
  "overview-active-crews-grid",
  "boss-active-crews", "boss-tickets-panel", "boss-tickets-summary",
  "boss-tickets-status-badge", "boss-tickets-notice", "boss-tickets-status-bar",
  "boss-ticket-list", "boss-ticket-list-disclosure", "boss-dialogue-empty",
  "boss-dialogue-detail", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-ticket-key", "boss-ticket-project",
  "boss-ticket-type", "boss-ticket-status", "boss-ticket-title", "boss-ticket-branch",
  "boss-ticket-updated", "boss-ticket-description", "boss-ticket-dialogue-list",
  "boss-start-crew-btn", "boss-crew-status-badge", "boss-crew-meta",
  "boss-crew-skip-ui", "boss-crew-notice", "boss-crew-stepper", "boss-crew-friction",
  "boss-crew-friction-label", "boss-crew-friction-text", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-dialogue-form", "boss-dialogue-role", "boss-dialogue-mode-write",
  "boss-dialogue-mode-preview", "boss-dialogue-input", "boss-dialogue-preview",
  "boss-dialogue-error", "boss-dialogue-submit-btn",
  "metrics-status-badge", "metrics-notice", "metrics-grid",
  "workspaces-status-badge", "workspaces-notice", "workspaces-summary", "workspaces-list",
  "workloads-status-badge", "workloads-notice", "workloads-summary", "workloads-list",
  "telemetry-status-badge", "telemetry-notice", "telemetry-summary", "telemetry-tbody",
  "telemetry-disclosure", "filter-project", "filter-role", "filter-status", "clear-filters-btn",
  "agent-view-boss", "agent-view-ui-designer", "agent-view-dev", "agent-view-qa",
  "agent-view-ui-grader",
  "footer-version", "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];
for (const id of requiredIds) ensureId(id);
const overviewPillInit = ensureId("tab-status-overview", "span");
overviewPillInit.className = "badge badge-info tab-badge is-live-running hidden";
ensureId("tab-overview", "button").setAttribute("data-tab", "overview");
ensureId("tab-boss", "button").setAttribute("data-tab", "boss");

const ticketSummary = {
  id: 30,
  ticket_key: "TKT-0030",
  project: "nostromo-hq",
  type: "feature",
  status: "open",
  title: "Launch me from Boss UI",
  branch: null,
  created_at: "2026-12-10T01:00:00+01:00",
  updated_at: "2026-12-10T02:00:00+01:00",
};
const dashboardPayload = {
  generated_at: "2026-12-10T04:00:00+01:00",
  version: "0.1.0",
  git_commit: "7db4ffb",
  host_uptime_seconds: 100,
  host_uptime_source: "/proc/uptime",
  metrics: {
    status: "ok", error: null, cpu_percent: 10, cpu_cores: 4,
    load_1m: 0.5, load_5m: 0.5, load_15m: 0.5,
    mem_used_bytes: 1, mem_total_bytes: 2, mem_percent: 50,
    disk_used_bytes: 1, disk_total_bytes: 2, disk_percent: 50,
  },
  workspaces: { status: "ok", error: null, workspace_dir: "/tmp", projects: [] },
  telemetry: {
    status: "ok", error: null, telemetry_file: "/tmp/r",
    total: 0, runs: [], projects: [], roles: [], statuses: [],
  },
  workloads: {
    status: "ok", error: null, user: "agent",
    pytest_count: 0, chromium_count: 0, podman_count: 0,
    processes: [], containers: [],
  },
  agents: { status: "ok", error: null, agents: [] },
  crew: { status: "ok", error: null, max_concurrent_crews: 2, active_projects: [], runs: [] },
  tickets: {
    status: "ok", error: null, total: 1,
    by_status: { open: 1 }, tickets: [ticketSummary],
  },
};

const launchedRun = {
  ticket_id: 30,
  ticket_key: "TKT-0030",
  project: "nostromo-hq",
  title: "Launch me from Boss UI",
  status: "running",
  started_at: "2026-12-10T04:15:00+01:00",
  crew_id: "Crew 1",
  source: "ui",
  active_roles: ["boss"],
  current_stage: "BOSS-PLAN",
  pid: 55111,
  stage_history: [],
};

const docListeners = new Map();
const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => ensureId(id),
  querySelectorAll: (sel) => {
    if (sel === ".tab-btn") return [byId.get("tab-overview"), byId.get("tab-boss")];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => ({
    nodeType: 11,
    children: [],
    appendChild(c) {
      this.children.push(c);
      return c;
    },
  }),
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};

const window = {
  document,
  location: { hash: "#boss" },
  history: { replaceState(_s, _t, url) { window.location.hash = url; } },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  addEventListener: () => {},
  requestAnimationFrame: (fn) => fn(),
};

async function fetch(url, opts = {}) {
  if (String(url).startsWith("/api/dashboard")) {
    return { ok: true, status: 200, json: async () => dashboardPayload };
  }
  if (String(url) === "/api/tickets/30" && (!opts.method || opts.method === "GET")) {
    const detail = { ...ticketSummary, description: "desc", context: [] };
    return { ok: true, status: 200, json: async () => detail };
  }
  if (String(url) === "/api/tickets/30/start-crew" && opts.method === "POST") {
    return { ok: true, status: 202, json: async () => launchedRun };
  }
  return { ok: false, status: 404, json: async () => ({}) };
}

const sandbox = {
  window, document, fetch, URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
};
vm.runInNewContext(js, sandbox);

(async () => {
  for (const fn of docListeners.get("DOMContentLoaded") || []) fn();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  byId.get("boss-start-crew-btn").dispatchEvent("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const overviewPill = byId.get("tab-status-overview");
  const overviewBadge = byId.get("overview-active-crews-badge");
  const overviewGrid = byId.get("overview-active-crews-grid");
  const occupiedCards = overviewGrid.children.filter(
    (c) => c.classList && c.classList.contains("overview-crew-slot-card")
  );
  console.log(JSON.stringify({
    overviewPillHidden: overviewPill.classList.contains("hidden"),
    overviewPillText: overviewPill.textContent,
    overviewPillAriaHidden: overviewPill.getAttribute("aria-hidden"),
    overviewBadgeText: overviewBadge.textContent,
    occupiedCardCount: occupiedCards.length,
    occupiedTicketKey: occupiedCards[0] ? occupiedCards[0].getAttribute("data-ticket-key") : null,
  }));
})();
"""


def test_start_crew_click_optimistically_syncs_overview_strip_and_tab_pill() -> None:
    """GÖDEL Probe 1 (Defect 1): Boss UI Start Crew syncs Overview strip & nav pill immediately."""
    result = _run_node(APP_JS_PATH.read_text(encoding="utf-8"), _START_CREW_HARNESS)
    assert result["overviewPillHidden"] is False
    assert result["overviewPillText"] == "1/2"
    assert result["overviewPillAriaHidden"] == "false"
    assert result["overviewBadgeText"] == "1 / 2 Active"
    assert result["occupiedCardCount"] == 1
    assert result["occupiedTicketKey"] == "TKT-0030"


# ---------------------------------------------------------------------------
# GÖDEL Probe 8 (Cycle 2): Sequential 2nd-crew optimistic launch & collector recovery
# ---------------------------------------------------------------------------


_SECOND_CREW_AND_RECOVERY_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1, tagName: tagName.toUpperCase(), id, value: "", checked: false,
    disabled: false, hidden: false, open: false, tabIndex: 0, type: "",
    scrollTop: 0, scrollHeight: 0, dataset: {}, style: {}, children: [],
    parentNode: null, _text: "",
    get textContent() {
      return this.children.length
        ? this.children.map((c) => c.textContent).join("")
        : this._text;
    },
    set textContent(v) { this._text = String(v ?? ""); this.children = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) classes.add(tok);
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => {
        if (f === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (f) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) node.appendChild(c);
        child.children = [];
        return child;
      }
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx !== -1) node.children.splice(idx, 1);
      return child;
    },
    get firstChild() { return node.children[0] || null; },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(type, ev = {}) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
    focus() {},
    scrollIntoView() {},
    querySelectorAll(sel) {
      const res = [];
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      function walk(n) {
        for (const ch of n.children || []) {
          if (cls && ch.classList && ch.classList.contains(cls)) res.push(ch);
          walk(ch);
        }
      }
      walk(node);
      return res;
    },
    querySelector(sel) { return node.querySelectorAll(sel)[0] || null; },
  };
  return node;
}

const byId = new Map();
function ensureId(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createEl(tag, id));
  return byId.get(id);
}
for (const id of [
  "overall-health-badge", "last-updated", "global-error-banner", "refresh-btn",
  "live-refresh-pill", "live-refresh-toggle", "live-refresh-label", "refresh-interval",
  "tab-overview", "tab-boss", "tab-ui-designer", "tab-dev", "tab-qa", "tab-ui-grader",
  "tab-status-overview", "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
  "tab-status-qa", "tab-status-ui-grader",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader",
  "overview-active-crews", "overview-active-crews-badge", "overview-active-crews-notice",
  "overview-active-crews-grid",
  "boss-active-crews", "boss-tickets-panel", "boss-tickets-summary",
  "boss-tickets-status-badge", "boss-tickets-notice", "boss-tickets-status-bar",
  "boss-ticket-list", "boss-ticket-list-disclosure", "boss-dialogue-empty",
  "boss-dialogue-detail", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-ticket-key", "boss-ticket-project",
  "boss-ticket-type", "boss-ticket-status", "boss-ticket-title", "boss-ticket-branch",
  "boss-ticket-updated", "boss-ticket-description", "boss-ticket-dialogue-list",
  "boss-start-crew-btn", "boss-crew-status-badge", "boss-crew-meta",
  "boss-crew-skip-ui", "boss-crew-notice", "boss-crew-stepper", "boss-crew-friction",
  "boss-crew-friction-label", "boss-crew-friction-text", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-dialogue-form", "boss-dialogue-role", "boss-dialogue-mode-write",
  "boss-dialogue-mode-preview", "boss-dialogue-input", "boss-dialogue-preview",
  "boss-dialogue-error", "boss-dialogue-submit-btn",
  "metrics-status-badge", "metrics-notice", "metrics-grid",
  "workspaces-status-badge", "workspaces-notice", "workspaces-summary", "workspaces-list",
  "workloads-status-badge", "workloads-notice", "workloads-summary", "workloads-list",
  "telemetry-status-badge", "telemetry-notice", "telemetry-summary", "telemetry-tbody",
  "telemetry-disclosure", "filter-project", "filter-role", "filter-status", "clear-filters-btn",
  "footer-version", "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
]) ensureId(id);

ensureId("tab-overview", "button").setAttribute("data-tab", "overview");
ensureId("tab-boss", "button").setAttribute("data-tab", "boss");

const tkt29 = {
  id: 29, ticket_key: "TKT-0029", project: "nostromo-hq", type: "feature",
  status: "in_progress", title: "Already running Crew 1", branch: "feat/29",
  created_at: "2026-12-10T01:00:00+01:00", updated_at: "2026-12-10T02:00:00+01:00",
};
const tkt30 = {
  id: 30, ticket_key: "TKT-0030", project: "nostromo-hq", type: "feature",
  status: "open", title: "Second parallel crew", branch: null,
  created_at: "2026-12-10T01:00:00+01:00", updated_at: "2026-12-10T02:30:00+01:00",
};

const dashboardPayload = {
  generated_at: "2026-12-10T04:00:00+01:00",
  version: "0.1.0", git_commit: "e9dec26", host_uptime_seconds: 100,
  host_uptime_source: "/proc/uptime",
  metrics: {
    status: "ok", error: null, cpu_percent: 10, cpu_cores: 4,
    load_1m: 0.5, load_5m: 0.5, load_15m: 0.5,
    mem_used_bytes: 1, mem_total_bytes: 2, mem_percent: 50,
    disk_used_bytes: 1, disk_total_bytes: 2, disk_percent: 50,
  },
  workspaces: { status: "ok", error: null, workspace_dir: "/tmp", projects: [] },
  telemetry: {
    status: "ok", error: null, telemetry_file: "/tmp/r",
    total: 0, runs: [], projects: [], roles: [], statuses: [],
  },
  workloads: {
    status: "ok", error: null, user: "agent",
    pytest_count: 0, chromium_count: 0, podman_count: 0,
    processes: [], containers: [],
  },
  agents: { status: "ok", error: null, agents: [] },
  crew: {
    status: "ok", error: null, max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [{
      ticket_id: 29, ticket_key: "TKT-0029", project: "nostromo-hq",
      title: "Already running Crew 1", status: "running",
      started_at: "2026-12-10T04:00:00+01:00", crew_id: "Crew 1",
      source: "autopilot", active_roles: ["dev"], current_stage: "DEV-C1",
      current_cycle: 1, pid: 44100, stage_history: [],
    }],
  },
  tickets: {
    status: "ok", error: null, total: 2,
    by_status: { open: 1, in_progress: 1 }, tickets: [tkt30, tkt29],
  },
};

const launchedCrew2 = {
  ticket_id: 30, ticket_key: "TKT-0030", project: "nostromo-hq",
  title: "Second parallel crew", status: "running",
  started_at: "2026-12-10T04:15:00+01:00", crew_id: "Crew 2",
  source: "ui", active_roles: ["boss"], current_stage: "BOSS-PLAN",
  pid: 55222, stage_history: [],
};

const docListeners = new Map();
const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => ensureId(id),
  querySelectorAll: (sel) => {
    if (sel === ".tab-btn") return [byId.get("tab-overview"), byId.get("tab-boss")];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => ({
    nodeType: 11, children: [],
    appendChild(c) { this.children.push(c); return c; },
  }),
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};
const window = {
  document,
  location: { hash: "#boss" },
  history: { replaceState(_s, _t, url) { window.location.hash = url; } },
  innerWidth: 1440, innerHeight: 900, scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  addEventListener: () => {}, requestAnimationFrame: (fn) => fn(),
};

async function fetch(url, opts = {}) {
  if (String(url).startsWith("/api/dashboard")) {
    return { ok: true, status: 200, json: async () => dashboardPayload };
  }
  if (String(url) === "/api/tickets/30" && (!opts.method || opts.method === "GET")) {
    const detail = { ...tkt30, description: "d", context: [] };
    return { ok: true, status: 200, json: async () => detail };
  }
  if (String(url) === "/api/tickets/30/start-crew" && opts.method === "POST") {
    return { ok: true, status: 202, json: async () => launchedCrew2 };
  }
  return { ok: false, status: 404, json: async () => ({}) };
}

const patched = js.replace(
  /(\}\)\(\);\s*)$/,
  "\nwindow.__qa = { renderCrewRuns };\n$1"
);
vm.runInNewContext(patched, {
  window, document, fetch, URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
});

(async () => {
  for (const fn of docListeners.get("DOMContentLoaded") || []) fn();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const beforePill = byId.get("tab-status-overview").textContent;
  byId.get("boss-start-crew-btn").dispatchEvent("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const afterLaunch = {
    beforePill,
    pill: byId.get("tab-status-overview").textContent,
    badge: byId.get("overview-active-crews-badge").textContent,
    slots: byId.get("overview-active-crews-grid").children.map((c) => ({
      slot: c.getAttribute("data-crew-slot"),
      ticket: c.getAttribute("data-ticket-key"),
    })),
    launchNoticeVisible: !byId.get("boss-crew-notice").classList.contains("hidden"),
    launchNoticeText: byId.get("boss-crew-notice").textContent,
  };

  // Degraded/unavailable collector notice -> recovery clears notice while preserving 2 idle slots
  window.__qa.renderCrewRuns({
    status: "unavailable",
    error: "<img src=x onerror=alert(1)> collector offline",
    max_concurrent_crews: 2,
    runs: [],
  });
  const unavailableState = {
    noticeHidden: byId.get("overview-active-crews-notice").classList.contains("hidden"),
    noticeDanger: byId.get("overview-active-crews-notice").classList.contains("alert-danger"),
    noticeText: byId.get("overview-active-crews-notice").textContent,
    slotCount: byId.get("overview-active-crews-grid").children.length,
    pillHidden: byId.get("tab-status-overview").classList.contains("hidden"),
  };

  window.__qa.renderCrewRuns({
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    runs: [],
  });
  const recoveredState = {
    noticeHidden: byId.get("overview-active-crews-notice").classList.contains("hidden"),
    slotCount: byId.get("overview-active-crews-grid").children.length,
    badge: byId.get("overview-active-crews-badge").textContent,
  };

  console.log(JSON.stringify({ afterLaunch, unavailableState, recoveredState }));
})();
"""


def test_second_crew_optimistic_launch_and_collector_unavailable_recovery() -> None:
    """GÖDEL Probe 8 (Cycle 2): 1/2 -> 2/2 optimistic Boss launch & unavailable notice recovery."""
    res = _run_node(
        APP_JS_PATH.read_text(encoding="utf-8"),
        _SECOND_CREW_AND_RECOVERY_HARNESS,
    )
    launch = res["afterLaunch"]
    assert launch["beforePill"] == "1/2"
    assert launch["pill"] == "2/2"
    assert launch["badge"] == "2 / 2 Active"
    assert launch["slots"] == [
        {"slot": "Crew 1", "ticket": "TKT-0029"},
        {"slot": "Crew 2", "ticket": "TKT-0030"},
    ]
    assert launch["launchNoticeVisible"] is True
    assert "TKT-0030" in str(launch["launchNoticeText"])

    unavail = res["unavailableState"]
    assert unavail["noticeHidden"] is False
    assert unavail["noticeDanger"] is True
    assert "<img src=x onerror=alert(1)>" in str(unavail["noticeText"])
    assert unavail["slotCount"] == 2
    assert unavail["pillHidden"] is True

    recovered = res["recoveredState"]
    assert recovered["noticeHidden"] is True
    assert recovered["slotCount"] == 2
    assert recovered["badge"] == "Idle"
