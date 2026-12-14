"""Frontend hidden-tab poll, stale-fetch race, and drag-pan tests for Activity Timeline."""

from __future__ import annotations

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, run_node_js

APP_JS_PATH = materialized_app_js_path()


def test_godel_frontend_hidden_tab_poll_preserves_scroll_width_and_pct_sum() -> None:
    """Hidden Overview tab poll must not wipe history scrollLeft; Cloud+Local header sums to 100."""

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let overviewHidden = false;

const { createSimpleNode } = require(process.argv[2]);
function makeNode(tag, id = "") {
  return createSimpleNode(tag, id, {
    clientWidth: 1200,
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
const timelineMetricCompute = reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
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

function makePayload() {
  return {
    status: "ok",
    window_start: "2026-12-12T10:00:00Z",
    window_end: "2026-12-12T12:00:00Z",
    now: "2026-12-12T12:00:00Z",
    summary: {
      active_seconds: 3600,
      idle_seconds: 3600,
      utilization_pct: 50.0,
      idle_gaps_count: 1,
      cloud_seconds: 505,
      local_seconds: 495,
      cloud_pct: 50.5,
      local_pct: 49.5,
      total_input_tokens: 1000,
      total_output_tokens: 200,
      net_rx_bytes: 1024,
      net_tx_bytes: 512,
    },
    system_spans: [
      {
        state: "busy_partial", active_crews: 1,
        start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z", duration_sec: 3600,
      },
    ],
    lanes: [
      {
        crew_id: "Crew 1",
        spans: [
          {
            crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
            stage: "DEV-C1", role: "dev", outcome: "ok",
            start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z",
            duration_sec: 3600, is_live: false, cloud_seconds: 505, local_seconds: 495,
          },
        ],
      },
      { crew_id: "Crew 2", spans: [] },
    ],
  };
}

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Map, Set, RegExp, Error,
  Promise, JSON, URLSearchParams, encodeURIComponent, decodeURIComponent, parseInt,
  parseFloat, isNaN, isFinite,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    if (String(url).startsWith("/api/timeline")) {
      return { ok: true, status: 200, json: async () => makePayload() };
    }
    if (String(url).startsWith("/api/dashboard")) {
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
    }
    return { ok: true, status: 200, json: async () => ({}) };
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
    innerWidth: 1440, innerHeight: 900, scrollX: 0, scrollY: 0,
    location: { hash: "" },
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

  const defects = [];

  // Defect 3 check: Cloud 50.5% / Local 49.5% must sum to 100%, never 51% + 50% = 101%
  const match = timelineMetricCompute.textContent.match(/Cloud\s+(\d+)%\s+·\s+Local\s+(\d+)%/);
  if (!match) {
    defects.push(`Unexpected compute strip: ${timelineMetricCompute.textContent}`);
  } else if (Number(match[1]) + Number(match[2]) !== 100) {
    defects.push(
      `Cloud + Local must sum to 100%, got ${timelineMetricCompute.textContent}`
    );
  }

  // Defect 1 check: Zoom in, scroll into history, jump to Boss tab (Overview hidden),
  // run 15s poll while hidden, then switch back to Overview -> scrollLeft MUST stay 240!
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 240;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 240);
  assert(timelineSnapNow.classList.contains("is-history-mode"));

  // Click bar -> switches to Boss tab -> hides Overview (clientWidth & scrollLeft become 0)
  const bars = timelineLanesBody.querySelectorAll(".tl-bar");
  bars[0].dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden, "Overview panel should be hidden after jumping to Boss");

  // 15s background poll fires while user is reading Boss tab
  byId.get("refresh-btn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Switch back to Overview tab -> history scrollLeft MUST be restored to 240!
  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden, "Overview panel should be visible again");
  if (timelineScroller.scrollLeft !== 240) {
    defects.push(
      `Hidden-tab poll wiped timeline scrollLeft (expected 240, got ${timelineScroller.scrollLeft})`
    );
  }
  if (!timelineSnapNow.classList.contains("is-history-mode")) {
    defects.push("History mode highlight lost after hidden-tab poll round-trip");
  }
  if (defects.length > 0) {
    throw new Error(defects.join(" | "));
  }
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    run_node_js(script, args=[str(APP_JS_PATH), str(FAKE_DOM_JS_PATH)], timeout=30)


def test_godel_c2_frontend_stale_fetch_race_drag_click_suppression_and_hidden_resize_scroll() -> (
    None
):
    """GÖDEL C2 Probe 3: Out-of-order fetchSeq, drag-pan click block, hidden scroll+resize."""

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let overviewHidden = false;
let currentClientWidth = 1360;
const windowListeners = new Map();
const pendingTimeouts = [];

const { createSimpleNode } = require(process.argv[2]);
function makeNode(tag, id = "") {
  return createSimpleNode(tag, id, {
    getClientWidth: () => currentClientWidth,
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
const metricCompute = reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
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
const tabDev = reg("button", "tab-dev", { "data-tab": "dev" });
const tabButtons = [tabOverview, tabBoss, tabDev];

function makePayload(cloudSec, localSec, cloudPct, localPct) {
  return {
    status: "ok",
    window_start: "2026-12-12T10:00:00Z",
    window_end: "2026-12-12T12:00:00Z",
    now: "2026-12-12T12:00:00Z",
    summary: {
      active_seconds: 3600, idle_seconds: 3600, utilization_pct: 50.0, idle_gaps_count: 1,
      cloud_seconds: cloudSec, local_seconds: localSec,
      cloud_pct: cloudPct, local_pct: localPct,
      total_input_tokens: 1000, total_output_tokens: 200, net_rx_bytes: 1024, net_tx_bytes: 512,
    },
    system_spans: [
      {
        state: "busy_partial", active_crews: 1,
        start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z", duration_sec: 3600,
      },
    ],
    lanes: [
      {
        crew_id: "Crew 1",
        spans: [
          {
            crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
            stage: "DEV-C2", role: "dev", outcome: "ok",
            start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z",
            duration_sec: 3600, is_live: false, cloud_seconds: cloudSec, local_seconds: localSec,
          },
        ],
      },
      { crew_id: "Crew 2", spans: [] },
    ],
  };
}

let resolveSlow168 = null;
const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Map, Set, RegExp, Error,
  Promise, JSON, URLSearchParams, encodeURIComponent, decodeURIComponent, parseInt,
  parseFloat, isNaN, isFinite,
  setTimeout: (fn) => { pendingTimeouts.push(fn); return pendingTimeouts.length; },
  clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {}, requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    const u = String(url);
    if (/[?&]hours=168(?:&|$)/.test(u)) {
      return await new Promise((resolve) => {
        resolveSlow168 = () => resolve({
          ok: true, status: 200,
          json: async () => makePayload(0, 120, 0.0, 100.0),
        });
      });
    }
    if (/[?&]hours=2(?:&|$)/.test(u)) {
      return { ok: true, status: 200, json: async () => makePayload(120, 0, 100.0, 0.0) };
    }
    if (u.startsWith("/api/timeline")) {
      return { ok: true, status: 200, json: async () => makePayload(0, 120, 0.0, 100.0) };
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
        tickets: {
          status: "ok", source: "http://127.0.0.1:8081", total: 1,
          tickets: [
            {
              id: 72, ticket_key: "TKT-0072", project: "nostromo-hq", type: "feature",
              title: "Timeline", status: "in_review",
              created_at: "2026-12-12T10:00:00Z", updated_at: "2026-12-12T12:00:00Z",
            },
          ],
        },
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
    innerWidth: 1440, innerHeight: 900, scrollX: 0, scrollY: 0,
    location: { hash: "#overview" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
    setTimeout: (fn) => { pendingTimeouts.push(fn); return pendingTimeouts.length; },
    clearTimeout: () => {},
    addEventListener(type, fn) {
      if (!windowListeners.has(type)) windowListeners.set(type, []);
      windowListeners.get(type).push(fn);
    },
    dispatch(type, ev = {}) { (windowListeners.get(type) || []).forEach((fn) => fn(ev)); },
    getSelection: () => null,
  },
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

  // Boundary check: 0% Cloud / 100% Local
  assert.strictEqual(metricCompute.textContent, "Cloud 0% · Local 100%");

  // 1) Out-of-order fetchSeq race: click 7d (slow), then 2h (fast), then resolve stale 7d
  rangeButtons[3].dispatch("click"); // 168h (pending)
  rangeButtons[0].dispatch("click"); // 2h (resolves immediately -> Cloud 100% · Local 0%)
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(metricCompute.textContent, "Cloud 100% · Local 0%");

  assert(resolveSlow168, "Expected pending 168h request");
  resolveSlow168();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(
    metricCompute.textContent,
    "Cloud 100% · Local 0%",
    "Stale out-of-order 168h response must NOT overwrite newer 2h response"
  );

  // 2) Drag-pan suppresses accidental click-to-jump on crew bar
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 400;
  timelineScroller.dispatch("scroll");
  const crewBar = findFirstCrewBar(timelineLanesBody);
  assert(crewBar, "Expected rendered crew bar");

  timelineScroller.dispatch("mousedown", { button: 0, clientX: 200 });
  sandbox.window.dispatch("mousemove", { clientX: 160 }); // dx = -40 -> dragMoved = true
  sandbox.window.dispatch("mouseup", {});
  let prevented = false;
  crewBar.dispatch("click", { preventDefault() { prevented = true; } });
  assert(prevented, "Click immediately after drag-pan must be prevented");
  assert(!overviewHidden, "Drag-pan release over crew bar must NOT jump away from Overview");

  // Flush deferred dragMoved reset macrotask
  while (pendingTimeouts.length > 0) pendingTimeouts.shift()();

  // 3) Spurious hidden-tab scroll + multi-tab switch (Overview -> Boss -> Dev -> Overview) + resize
  timelineScroller.scrollLeft = 400;
  timelineScroller.dispatch("scroll");
  assert(timelineSnapNow.classList.contains("is-history-mode"));

  tabBoss.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden);

  // Browser fires spurious scroll event with scrollLeft=0 & clientWidth=0 while hidden
  timelineScroller.dispatch("scroll");

  // Switch Boss -> Dev (second non-overview tab)
  tabDev.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden);

  // Resize window down to mobile width (368px) while Overview is hidden
  currentClientWidth = 368;
  sandbox.window.innerWidth = 390;
  sandbox.window.dispatch("resize", {});
  await new Promise((r) => setImmediate(r));

  // Return to Overview: MUST relayout to mobile width (not stale 1360px), keep history scroll > 0
  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden);
  const canvasW = parseInt(timelineCanvas.style.width, 10);
  // zoom = 1.6^2 = 2.56; railW = 64 or 76; at 368px width, canvasW << 1360
  assert(canvasW < 1100, `Expected mobile relayout width < 1100px, got ${canvasW}px`);
  assert(
    timelineScroller.scrollLeft > 0,
    `History scrollLeft must survive hidden scroll/resize, got ${timelineScroller.scrollLeft}`
  );
  assert(
    timelineSnapNow.classList.contains("is-history-mode"),
    "History mode highlight must survive hidden scroll + multi-tab + resize"
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    run_node_js(script, args=[str(APP_JS_PATH), str(FAKE_DOM_JS_PATH)], timeout=30)
