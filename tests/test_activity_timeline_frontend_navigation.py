"""Frontend mobile load and Boss-jump history navigation tests for Activity Timeline."""

from __future__ import annotations

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, run_node_js

APP_JS_PATH = materialized_app_js_path()


def test_timeline_frontend_initial_load_on_boss_mobile_and_tab_switch_without_poll() -> None:
    """Initial #boss load defers layout; tab round-trip without poll restores scroll."""

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let overviewHidden = false;

const { createSimpleNode } = require(process.argv[2]);
function makeNode(tag, id = "") {
  return createSimpleNode(tag, id, {
    clientWidth: 368,
    isHidden: (n) => n.id === "timeline-scroller" && overviewHidden,
    onClassListChange: (n) => {
      if (n.id === "panel-tab-overview") {
        overviewHidden = n.classList.contains("hidden");
        if (overviewHidden) {
          const sc = byId.get("timeline-scroller");
          if (sc) sc._scrollLeft = 0;
        }
      }
    },
  });
}

const byId = new Map();
function reg(tag, id, extraAttrs = {}) {
  const n = makeNode(tag, id);
  Object.entries(extraAttrs).forEach(([k, v]) => n.setAttribute(k, v));
  byId.set(id, n);
  return n;
}

[
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "tab-status-overview",
  "tab-status-boss", "tab-status-ui-designer", "tab-status-dev", "tab-status-qa",
  "tab-status-ui-grader", "metrics-source", "metrics-status-badge", "metrics-notice",
  "metrics-body", "workspaces-summary", "workspaces-status-badge", "workspaces-notice",
  "workspaces-body", "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "telemetry-body", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman", "filter-project",
  "filter-role", "filter-crew", "filter-status", "filter-reset-btn", "footer-git-commit",
  "footer-host-uptime",
].forEach((id) => reg("div", id));

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
reg("div", "timeline-axis-track");
reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
const timelineSnapNow = reg("button", "timeline-snap-now");
timelineScroller.appendChild(timelineCanvas);

const rangeButtons = [2, 6, 24, 168].map((h) => {
  const b = makeNode("button", `range-${h}`);
  b.setAttribute("data-timeline-hours", String(h));
  if (h === 24) b.classList.add("is-active");
  return b;
});
const tabOverview = reg("button", "tab-overview", { "data-tab": "overview" });
const tabBoss = reg("button", "tab-boss", { "data-tab": "boss" });
const tabButtons = [tabOverview, tabBoss];

const payload = {
  status: "ok",
  window_start: "2026-12-12T10:00:00Z",
  window_end: "2026-12-12T12:00:00Z",
  now: "2026-12-12T12:00:00Z",
  summary: {
    active_seconds: 3600, idle_seconds: 3600, utilization_pct: 50.0, idle_gaps_count: 1,
    cloud_seconds: 500, local_seconds: 500, cloud_pct: 50.0, local_pct: 50.0,
    total_input_tokens: 1000, total_output_tokens: 200, net_rx_bytes: 1024, net_tx_bytes: 512,
  },
  system_spans: [
    {
      state: "busy_partial", active_crews: 1,
      start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z", duration_sec: 3600,
    },
  ],
  lanes: [{ crew_id: "Crew 1", spans: [] }, { crew_id: "Crew 2", spans: [] }],
};

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Map, Set, RegExp, Error,
  Promise, JSON, URLSearchParams, encodeURIComponent, decodeURIComponent, parseInt,
  parseFloat, isNaN, isFinite,
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {}, requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    if (String(url).startsWith("/api/timeline")) {
      return { ok: true, status: 200, json: async () => payload };
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        generated_at: "2026-12-12T12:00:00Z", git_commit: "abc1234",
        metrics: { status: "ok" },
        workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
        telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
        workloads: { status: "ok", user: "agent", processes: [], containers: [] },
        agents: { status: "ok", agents: [] },
        tickets: { status: "ok", source: "http://127.0.0.1:8081", total: 0, tickets: [] },
        crew: { status: "ok", runs: [] },
        autopilot: {
          enabled: true, paused: false, timer_active: true,
          sweep_running: false, pause_file: "/tmp/p",
        },
        containers: { available: true, containers: [] },
      }),
    };
  },
  document: {
    body: makeNode("body", "body"),
    documentElement: makeNode("html", "html"),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => {
      if (sel.includes(".timeline-range-btn")) return rangeButtons;
      if (sel.includes(".tab-btn")) return tabButtons;
      return [];
    },
    querySelector: () => null,
    createElement: (tag) => makeNode(tag),
    createDocumentFragment: () => ({
      nodeType: 11, childNodes: [],
      appendChild(c) { this.childNodes.push(c); return c; },
    }),
    addEventListener: () => {},
  },
  window: {
    innerWidth: 390, innerHeight: 844, scrollX: 0, scrollY: 0,
    location: { hash: "#boss" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
    setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
    addEventListener: () => {}, getSelection: () => null,
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Initial load on #boss: Overview hidden, canvas must NOT receive hardcoded 1200px fallback
  assert(overviewHidden, "Overview must start hidden on #boss");
  assert.strictEqual(
    timelineCanvas.style.width,
    undefined,
    "Hidden initial load must defer layout"
  );

  // Switch to Overview: layout renders using actual mobile scroller width (368px)
  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden, "Overview should now be visible");
  assert.strictEqual(parseInt(timelineCanvas.style.width, 10), 368);

  // Zoom in, scroll to history offset 120, switch to Boss and straight back with NO poll
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 120;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 120);
  assert(timelineSnapNow.classList.contains("is-history-mode"));

  tabBoss.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden);

  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden);
  assert.strictEqual(
    timelineScroller.scrollLeft,
    120,
    `Tab round-trip without poll must restore scrollLeft=120, got ${timelineScroller.scrollLeft}`
  );
  assert(timelineSnapNow.classList.contains("is-history-mode"));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    run_node_js(script, args=[str(APP_JS_PATH), str(FAKE_DOM_JS_PATH)], timeout=30)


def test_timeline_frontend_boss_jump_pushes_history_and_popstate_returns_to_overview() -> None:

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");

const { createSimpleNode } = require(process.argv[2]);
function makeNode(tag, id = "") {
  return createSimpleNode(tag, id, { clientWidth: 1200 });
}

const byId = new Map();
function reg(tag, id) { const n = makeNode(tag, id); byId.set(id, n); return n; }

const tabOverview = reg("button", "tab-overview"); tabOverview.dataset.tab = "overview";
const tabBoss = reg("button", "tab-boss"); tabBoss.dataset.tab = "boss";
const panelOverview = reg("div", "panel-tab-overview");
const panelBoss = reg("div", "panel-tab-boss");
panelBoss.hidden = true;
panelBoss.classList.add("hidden");

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
timelineScroller.appendChild(timelineCanvas);
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
reg("button", "timeline-snap-now");

const rangeBtn24 = makeNode("button");
rangeBtn24.dataset.timelineHours = "24";
rangeBtn24.classList.add("timeline-range-btn", "is-active");

const tlPayload = {
  status: "ok",
  window_start: "2026-12-12T00:00:00Z",
  window_end: "2026-12-13T00:00:00Z",
  now: "2026-12-13T00:00:00Z",
  summary: {
    active_seconds: 1800, idle_seconds: 84600, utilization_pct: 2.1, idle_gaps_count: 1,
    cloud_seconds: 900, local_seconds: 900, cloud_pct: 50.0, local_pct: 50.0,
    total_input_tokens: 1000, total_output_tokens: 500, net_rx_bytes: 1024, net_tx_bytes: 512,
  },
  system_spans: [{
    state: "busy_partial", active_crews: 1,
    start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z", duration_sec: 1800,
  }],
  lanes: [{
    crew_id: "Crew 1",
    spans: [{
      crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
      stage: "dev", role: "dev", outcome: "ok",
      start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z",
      duration_sec: 1800, is_live: false,
      cloud_seconds: 900, local_seconds: 900,
    }],
  }],
};

const historyStack = [{ state: { __hqTab: "#overview" }, hash: "#overview" }];
let historyIdx = 0;
const pushedHashes = [];

const windowListeners = new Map();
const fakeWindow = {
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  scrollX: 0,
  location: {
    get hash() { return historyStack[historyIdx].hash; },
    set hash(v) { historyStack[historyIdx].hash = String(v); },
  },
  history: {
    get state() { return historyStack[historyIdx].state; },
    pushState(st, _title, url) {
      historyStack.splice(historyIdx + 1);
      historyStack.push({ state: st, hash: String(url || "") });
      historyIdx = historyStack.length - 1;
      pushedHashes.push(String(url || ""));
    },
    replaceState(st, _title, url) {
      historyStack[historyIdx] = { state: st, hash: String(url || "") };
    },
    back() {
      if (historyIdx > 0) {
        historyIdx -= 1;
        fakeWindow.dispatch("popstate", { state: historyStack[historyIdx].state });
      }
    },
  },
  scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
  setTimeout: () => 1, clearTimeout: () => {},
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
  dispatch(type, ev = {}) { (windowListeners.get(type) || []).forEach((fn) => fn(ev)); },
  getSelection: () => null,
};

const fakeDocument = {
  documentElement: makeNode("html"),
  body: makeNode("body"),
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) {
      byId.set(id, makeNode("div", id));
    }
    return byId.get(id);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return [tabOverview, tabBoss];
    if (sel === ".timeline-range-btn") return [rangeBtn24];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => makeNode(tag),
  createDocumentFragment: () => ({
    nodeType: 11, childNodes: [],
    appendChild(c) { this.childNodes.push(c); return c; },
  }),
  addEventListener() {},
};

const sandbox = {
  console, Math, Date, Number, String, Boolean, Array, Object, Map, Set, RegExp, JSON, Promise,
  Error, TypeError, RangeError, parseInt, parseFloat, isFinite, isNaN,
  encodeURIComponent, decodeURIComponent, URL, URLSearchParams,
  setTimeout: fakeWindow.setTimeout, clearTimeout: fakeWindow.clearTimeout,
  setInterval: fakeWindow.setInterval, clearInterval: fakeWindow.clearInterval,
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    const u = String(url);
    const okJson = (payload) => ({ ok: true, status: 200, json: async () => payload });
    if (u.startsWith("/api/timeline")) return okJson(tlPayload);
    if (u.startsWith("/api/tickets/TKT-0072")) {
      return okJson({
        id: 72, ticket_key: "TKT-0072", title: "Timeline",
        status: "in_progress", project: "nostromo-hq", artifacts: [],
      });
    }
    return okJson({
      generated_at: "2026-12-13T00:00:00Z", git_commit: "abc1234",
      metrics: { status: "ok" },
      workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
      telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
      workloads: { status: "ok", user: "agent", processes: [], containers: [] },
      agents: { status: "ok", agents: [] },
      tickets: {
        status: "ok", source: "http://127.0.0.1:8081", total: 1,
        tickets: [{
          id: 72, ticket_key: "TKT-0072", title: "Timeline",
          status: "in_progress", project: "nostromo-hq",
        }],
      },
      crew: { status: "ok", runs: [] },
      autopilot: {
        enabled: true, paused: false, timer_active: true,
        sweep_running: false, pause_file: "/tmp/p",
      },
      containers: { available: true, containers: [] },
    });
  },
  document: fakeDocument,
  window: fakeWindow,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

function findFirstCrewBar(root) {
  const stack = [root];
  while (stack.length > 0) {
    const cur = stack.shift();
    if (cur.classList && cur.classList.contains("tl-bar")) return cur;
    if (cur.childNodes) stack.push(...cur.childNodes);
  }
  return null;
}

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Zoom in and pan into history before clicking a crew bar
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 280;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 280);

  // Click crew bar -> jumps to Boss tab AND pushes #boss/TKT-0072 onto SPA history
  const crewBar = findFirstCrewBar(timelineLanesBody);
  assert(crewBar, "Expected rendered crew bar");
  crewBar.dispatch("click", { preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(panelOverview.hidden, true, "Overview should hide after Boss jump");
  assert.strictEqual(panelBoss.hidden, false, "Boss panel should be visible after Boss jump");
  assert(
    pushedHashes.includes("#boss/TKT-0072"),
    `Expected history.pushState('#boss/TKT-0072'), got ${JSON.stringify(pushedHashes)}`
  );

  // Simulate Android / browser Back gesture (popstate back to #overview)
  fakeWindow.history.back();
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(panelOverview.hidden, false, "Back popstate must return to Overview");
  assert.strictEqual(panelBoss.hidden, true, "Back popstate must hide Boss tab");
  assert.strictEqual(
    timelineScroller.scrollLeft,
    280,
    `Back popstate must restore timeline scrollLeft=280, got ${timelineScroller.scrollLeft}`
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    run_node_js(script, args=[str(APP_JS_PATH), str(FAKE_DOM_JS_PATH)], timeout=30)


def test_godel_mobile_timeline_boss_jump_android_back_returns_to_overview() -> None:
    """GÖDEL Probe 3: On mobile (390x844), Boss jump -> Android Back must return to Overview."""

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");

const { createSimpleNode } = require(process.argv[2]);
function makeNode(tag, id = "") {
  return createSimpleNode(tag, id, { clientWidth: 360 });
}

const byId = new Map();
function reg(tag, id) { const n = makeNode(tag, id); byId.set(id, n); return n; }

const tabOverview = reg("button", "tab-overview"); tabOverview.dataset.tab = "overview";
const tabBoss = reg("button", "tab-boss"); tabBoss.dataset.tab = "boss";
const panelOverview = reg("div", "panel-tab-overview");
const panelBoss = reg("div", "panel-tab-boss");
panelBoss.hidden = true;
panelBoss.classList.add("hidden");
const bossTicketsPanel = reg("section", "boss-tickets-panel");

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
timelineScroller.appendChild(timelineCanvas);
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
reg("button", "timeline-snap-now");

const rangeBtn24 = makeNode("button");
rangeBtn24.dataset.timelineHours = "24";
rangeBtn24.classList.add("timeline-range-btn", "is-active");

const tlPayload = {
  status: "ok",
  window_start: "2026-12-12T00:00:00Z",
  window_end: "2026-12-13T00:00:00Z",
  now: "2026-12-13T00:00:00Z",
  summary: {
    active_seconds: 1800, idle_seconds: 84600, utilization_pct: 2.1, idle_gaps_count: 1,
    cloud_seconds: 900, local_seconds: 900, cloud_pct: 50.0, local_pct: 50.0,
    total_input_tokens: 1000, total_output_tokens: 500, net_rx_bytes: 1024, net_tx_bytes: 512,
  },
  system_spans: [{
    state: "busy_partial", active_crews: 1,
    start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z", duration_sec: 1800,
  }],
  lanes: [{
    crew_id: "Crew 1",
    spans: [{
      crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
      stage: "dev", role: "dev", outcome: "ok",
      start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z",
      duration_sec: 1800, is_live: false,
      cloud_seconds: 900, local_seconds: 900,
    }],
  }],
};

const historyStack = [{ state: { __hqTab: "#overview" }, hash: "#overview" }];
let historyIdx = 0;

const windowListeners = new Map();
const fakeWindow = {
  innerWidth: 390,
  innerHeight: 844,
  scrollY: 0,
  scrollX: 0,
  matchMedia(query) {
    const m = /max-width:\s*(\d+)px/.exec(String(query || ""));
    const matches = m ? 390 <= Number(m[1]) : false;
    return { matches, media: query, addEventListener() {}, removeEventListener() {} };
  },
  location: {
    get hash() { return historyStack[historyIdx].hash; },
    set hash(v) { historyStack[historyIdx].hash = String(v); },
  },
  history: {
    get state() { return historyStack[historyIdx].state; },
    pushState(st, _title, url) {
      historyStack.splice(historyIdx + 1);
      historyStack.push({ state: st, hash: String(url || historyStack[historyIdx].hash) });
      historyIdx = historyStack.length - 1;
    },
    replaceState(st, _title, url) {
      historyStack[historyIdx] = { state: st, hash: String(url || historyStack[historyIdx].hash) };
    },
    back() {
      if (historyIdx > 0) {
        historyIdx -= 1;
        fakeWindow.dispatch("popstate", { state: historyStack[historyIdx].state });
      }
    },
  },
  scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
  setTimeout: () => 1, clearTimeout: () => {},
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
  dispatch(type, ev = {}) { (windowListeners.get(type) || []).forEach((fn) => fn(ev)); },
  getSelection: () => null,
};

const fakeDocument = {
  documentElement: makeNode("html"),
  body: makeNode("body"),
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) {
      byId.set(id, makeNode("div", id));
    }
    return byId.get(id);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return [tabOverview, tabBoss];
    if (sel === ".timeline-range-btn") return [rangeBtn24];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => makeNode(tag),
  createDocumentFragment: () => ({
    nodeType: 11, childNodes: [],
    appendChild(c) { this.childNodes.push(c); return c; },
  }),
  addEventListener() {},
};

const sandbox = {
  console, Math, Date, Number, String, Boolean, Array, Object, Map, Set, RegExp, JSON, Promise,
  Error, TypeError, RangeError, parseInt, parseFloat, isFinite, isNaN,
  encodeURIComponent, decodeURIComponent, URL, URLSearchParams,
  setTimeout: fakeWindow.setTimeout, clearTimeout: fakeWindow.clearTimeout,
  setInterval: fakeWindow.setInterval, clearInterval: fakeWindow.clearInterval,
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    const u = String(url);
    const okJson = (payload) => ({ ok: true, status: 200, json: async () => payload });
    if (u.startsWith("/api/timeline")) return okJson(tlPayload);
    if (u.startsWith("/api/tickets/")) {
      return okJson({
        id: 72, ticket_key: "TKT-0072", title: "Timeline",
        status: "in_progress", project: "nostromo-hq", artifacts: [],
      });
    }
    return okJson({
      generated_at: "2026-12-13T00:00:00Z", git_commit: "abc1234",
      metrics: { status: "ok" },
      workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
      telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
      workloads: { status: "ok", user: "agent", processes: [], containers: [] },
      agents: { status: "ok", agents: [] },
      tickets: {
        status: "ok", source: "http://127.0.0.1:8081", total: 1,
        tickets: [{
          id: 72, ticket_key: "TKT-0072", title: "Timeline",
          status: "in_progress", project: "nostromo-hq",
        }],
      },
      crew: { status: "ok", runs: [] },
      autopilot: {
        enabled: true, paused: false, timer_active: true,
        sweep_running: false, pause_file: "/tmp/p",
      },
      containers: { available: true, containers: [] },
    });
  },
  document: fakeDocument,
  window: fakeWindow,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

function findFirstCrewBar(root) {
  const stack = [root];
  while (stack.length > 0) {
    const cur = stack.shift();
    if (cur.classList && cur.classList.contains("tl-bar")) return cur;
    if (cur.childNodes) stack.push(...cur.childNodes);
  }
  return null;
}

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Zoom in and scroll timeline into history on mobile 390x844
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 180;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 180);

  // Tap crew bar -> jumps to Boss mobile detail at #boss/TKT-0072
  const crewBar = findFirstCrewBar(timelineLanesBody);
  assert(crewBar, "Expected rendered crew bar");
  crewBar.dispatch("click", { preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(fakeWindow.location.hash, "#boss/TKT-0072");
  assert.strictEqual(panelOverview.hidden, true, "Overview must hide on mobile Boss jump");
  assert.strictEqual(panelBoss.hidden, false, "Boss panel must show on mobile Boss jump");
  assert.strictEqual(
    bossTicketsPanel.dataset.mobileView,
    "detail",
    "Mobile Boss jump must open ticket detail view"
  );

  // Single Android Back swipe -> pops #boss/TKT-0072 back to #overview
  fakeWindow.history.back();
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(fakeWindow.location.hash, "#overview");
  assert.strictEqual(
    panelOverview.hidden,
    false,
    "Mobile Android Back from Boss jump must return to Overview (not Boss list)"
  );
  assert.strictEqual(
    panelBoss.hidden,
    true,
    "Mobile Android Back from timeline Boss jump must hide Boss panel"
  );
  assert.strictEqual(
    timelineScroller.scrollLeft,
    180,
    `Mobile Android Back must restore timeline scrollLeft=180, got ${timelineScroller.scrollLeft}`
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    run_node_js(script, args=[str(APP_JS_PATH), str(FAKE_DOM_JS_PATH)], timeout=30)
