"""Frontend zoom, pan, poll, tooltips, and XSS tests for Activity Timeline (TKT-0072)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, run_node_js

APP_JS_PATH = materialized_app_js_path()
TIMELINE_CSS_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "nostromo_hq"
    / "static"
    / "css"
    / "activity-timeline-and-design-entry.css"
)


def test_timeline_frontend_zoom_pan_poll_scroll_preservation_tooltips_xss_and_boss_jump() -> None:

    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    # Static check: zero innerHTML in the Activity Timeline section
    tl_section = app_js[app_js.index("Compact ManicTime-Style Overview Activity Timeline") :]
    assert "innerHTML" not in tl_section
    assert re.search(r'setAttribute\(\s*["\']title["\']', tl_section) is None

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let innerHtmlWrites = 0;

const { createSimpleNode } = require(process.argv[2]);
function makeNode(tag, id = "") {
  return createSimpleNode(tag, id, {
    clientWidth: 1200,
    onInnerHtmlWrite: () => { innerHtmlWrites += 1; },
  });
}

const byId = new Map();
function reg(tag, id, extraAttrs = {}) {
  const n = makeNode(tag, id);
  Object.entries(extraAttrs).forEach(([k, v]) => n.setAttribute(k, v));
  byId.set(id, n);
  return n;
}

// Core minimal elements app.js touches on boot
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

// Timeline elements
const overviewTimeline = reg("section", "overview-activity-timeline");
const timelineMetricUtil = reg("span", "timeline-metric-util");
const timelineMetricCompute = reg("span", "timeline-metric-compute");
const timelineMetricNet = reg("span", "timeline-metric-net");
const timelineNotice = reg("div", "timeline-notice");
const timelineViewport = reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
const timelineAxisTrack = reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
const timelineEmptyOverlay = reg("div", "timeline-empty-overlay");
const timelineZoomOut = reg("button", "timeline-zoom-out");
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

const fetchCalls = [];
let timelineFetchCount = 0;

function makeTimelinePayload(shiftSec = 0) {
  const base = Date.parse("2026-12-12T10:00:00Z") + shiftSec * 1000;
  const iso = (offsetSec) => new Date(base + offsetSec * 1000).toISOString();
  return {
    status: "ok",
    window_start: iso(0),
    window_end: iso(7200),
    now: iso(7200),
    summary: {
      active_seconds: 3600,
      idle_seconds: 3600,
      utilization_pct: 50.0,
      idle_gaps_count: 2,
      cloud_seconds: 1800,
      local_seconds: 600,
      cloud_pct: 75.0,
      local_pct: 25.0,
      total_input_tokens: 120000,
      total_output_tokens: 25000,
      net_rx_bytes: 12 * 1024 * 1024,
      net_tx_bytes: 3 * 1024 * 1024,
    },
    system_spans: [
      { state: "idle", active_crews: 0, start: iso(0), end: iso(1800), duration_sec: 1800 },
      {
        state: "busy_partial",
        active_crews: 1,
        start: iso(1800),
        end: iso(3600),
        duration_sec: 1800,
      },
      { state: "busy_full", active_crews: 2, start: iso(3600), end: iso(5400), duration_sec: 1800 },
      { state: "idle", active_crews: 0, start: iso(5400), end: iso(7200), duration_sec: 1800 },
    ],
    lanes: [
      {
        crew_id: "Crew 1",
        spans: [
          {
            crew_id: "Crew 1",
            ticket_key: "TKT-0072",
            project: "<img src=x onerror=alert(1)>",
            stage: "DEV-C1<script>",
            role: "dev",
            outcome: "ok",
            start: iso(1800),
            end: iso(5400),
            duration_sec: 3600,
            is_live: false,
            cloud_seconds: 2400,
            local_seconds: 1200,
          },
        ],
      },
      {
        crew_id: "Crew 2",
        spans: [
          {
            crew_id: "Crew 2",
            ticket_key: "TKT-0054",
            project: "nostromo-hq",
            stage: "QA-C1",
            role: "qa",
            outcome: "failed",
            start: iso(3600),
            end: iso(5400),
            duration_sec: 1800,
            is_live: false,
            cloud_seconds: null,
            local_seconds: null,
          },
        ],
      },
    ],
  };
}

const windowListeners = new Map();
const sandbox = {
  console,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Map,
  Set,
  RegExp,
  Error,
  Promise,
  JSON,
  URLSearchParams,
  encodeURIComponent,
  decodeURIComponent,
  parseInt,
  parseFloat,
  isNaN,
  isFinite,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    fetchCalls.push(url);
    if (String(url).startsWith("/api/timeline")) {
      timelineFetchCount += 1;
      const shift = (timelineFetchCount - 1) * 15;
      return { ok: true, status: 200, json: async () => makeTimelinePayload(shift) };
    }
    if (String(url).startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          generated_at: "2026-12-12T12:00:00Z",
          git_commit: "abc1234",
          metrics: { status: "ok" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: {
            status: "ok",
            source: "http://127.0.0.1:8081",
            total: 1,
            tickets: [
              {
                id: 72,
                ticket_key: "TKT-0072",
                project: "nostromo-hq",
                type: "feature",
                title: "Timeline",
                status: "in_progress",
                created_at: "2026-12-12T10:00:00Z",
                updated_at: "2026-12-12T12:00:00Z",
              },
            ],
          },
          crew: { status: "ok", runs: [] },
          autopilot: {
            enabled: true,
            paused: false,
            timer_active: true,
            sweep_running: false,
            pause_file: "/tmp/p",
          },
          containers: { available: true, containers: [] },
        }),
      };
    }
    if (String(url).startsWith("/api/tickets/")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 72, ticket_key: "TKT-0072", project: "nostromo-hq", type: "feature",
          title: "Timeline", description: "", status: "in_progress",
          created_at: "2026-12-12T10:00:00Z", updated_at: "2026-12-12T12:00:00Z", context: [],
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
      nodeType: 11,
      childNodes: [],
      appendChild(c) {
        this.childNodes.push(c);
        return c;
      },
    }),
    addEventListener: () => {},
  },
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollX: 0,
    scrollY: 0,
    location: { hash: "" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {},
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: (fn) => { fn(); return 1; },
    clearTimeout: () => {},
    addEventListener: (t, fn) => {
      if (!windowListeners.has(t)) windowListeners.set(t, []);
      windowListeners.get(t).push(fn);
    },
    getSelection: () => null,
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;

vm.runInNewContext(appJs, sandbox);

(async () => {
  // Let initial boot promises resolve
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // 1. Verify initial metrics strip and rendered bars
  assert(timelineMetricUtil.textContent.includes("Active 1h"), timelineMetricUtil.textContent);
  assert(timelineMetricUtil.textContent.includes("Idle 1h"), timelineMetricUtil.textContent);
  assert(
    timelineMetricCompute.textContent.includes("Cloud 75% · Local 25%"),
    timelineMetricCompute.textContent
  );
  assert(
    timelineMetricNet.textContent.includes("Net ↓ 12.0 MiB · ↑ 3.0 MiB"),
    timelineMetricNet.textContent
  );

  const bars = timelineLanesBody.querySelectorAll(".tl-bar");
  const sysSegs = timelineLanesBody.querySelectorAll(".tl-sys-seg");
  assert.strictEqual(bars.length, 2);
  assert.strictEqual(sysSegs.length, 4);

  // 2. Verify inline TKT-0072 label, micro-tooltip <= 3 lines, zero native title, zero innerHTML
  const bar1 = bars[0];
  assert.strictEqual(bar1.textContent, "TKT-0072");
  assert.strictEqual(bar1.getAttribute("title"), null);
  assert.strictEqual(bar1.getAttribute("data-tooltip-compact"), "true");
  const tip1 = bar1.getAttribute("data-tooltip") || "";
  assert(tip1.split("\n").length <= 3, `Tooltip > 3 lines: ${tip1}`);
  assert(tip1.includes("Cloud 40m (67%) · Local 20m (33%)"), tip1);

  const idleSeg = sysSegs[0];
  assert.strictEqual(idleSeg.getAttribute("title"), null);
  const idleTip = idleSeg.getAttribute("data-tooltip") || "";
  assert(idleTip.startsWith("System Idle · 30m"), idleTip);

  // 3. Zoom in via + button and Ctrl+Wheel, then pan via drag and scroll into history
  timelineZoomIn.dispatch("click");
  let ctrlWheelPrevented = false;
  timelineScroller.dispatch("wheel", {
    ctrlKey: true,
    deltaY: -100,
    clientX: 400,
    preventDefault: () => { ctrlWheelPrevented = true; },
  });
  assert(ctrlWheelPrevented, "Ctrl+Wheel must preventDefault and zoom");
  timelineZoomIn.dispatch("click");
  const zoomedWidth = parseInt(timelineCanvas.style.width, 10);
  assert(zoomedWidth > 1800, `Expected zoomed width > 1800, got ${zoomedWidth}`);

  // Mouse click-drag pan to the right (moves viewport left into history)
  timelineScroller.scrollLeft = 500;
  timelineScroller.dispatch("mousedown", { button: 0, clientX: 300 });
  (windowListeners.get("mousemove") || []).forEach((fn) => fn({ clientX: 560 }));
  (windowListeners.get("mouseup") || []).forEach((fn) => fn({}));
  assert.strictEqual(timelineScroller.scrollLeft, 240, "Mouse drag should pan scrollLeft");
  assert(
    timelineSnapNow.classList.contains("is-history-mode"),
    "Now button should highlight in history mode"
  );

  // 4. Trigger 15s poll via refreshBtn -> scrollLeft MUST stay 240 and zoom preserved
  byId.get("refresh-btn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(timelineScroller.scrollLeft, 240, "Polling jumped scrollLeft!");
  assert.strictEqual(parseInt(timelineCanvas.style.width, 10), zoomedWidth, "Polling reset zoom!");
  assert(timelineSnapNow.classList.contains("is-history-mode"), "Polling snapped back to live!");

  // 5. Click Now button -> snaps to live edge and clears history mode
  timelineSnapNow.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(
    !timelineSnapNow.classList.contains("is-history-mode"),
    "Now snap should clear history highlight"
  );
  assert(timelineScroller.scrollLeft > 240, "Now snap should jump to right live edge");

  // 6. Range preset switch (6h)
  rangeButtons[1].dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(fetchCalls.some((u) => u === "/api/timeline?hours=6"), JSON.stringify(fetchCalls));
  assert(rangeButtons[1].classList.contains("is-active"));
  assert(!rangeButtons[2].classList.contains("is-active"));

  // 7. Click crew bar -> jumps to Boss tab for TKT-0072
  const freshBars = timelineLanesBody.querySelectorAll(".tl-bar");
  freshBars[0].dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(tabBoss.classList.contains("is-active"), "Clicking ticket bar should switch to Boss tab");

  // 8. Zero innerHTML writes across entire timeline flow
  assert.strictEqual(innerHtmlWrites, 0, "Zero innerHTML writes allowed");

  console.log(
    JSON.stringify({ ok: true, bars: freshBars.length, timelineFetches: timelineFetchCount })
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = run_node_js(script, args=[str(APP_JS_PATH), str(FAKE_DOM_JS_PATH)], timeout=30)
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["ok"] is True
    assert result["bars"] == 2
    assert result["timelineFetches"] >= 3


def test_timeline_scroller_has_no_vertical_scroll_cap() -> None:
    """Activity Timeline expands cleanly to fit all lanes without a vertical scrollbar."""
    css_text = TIMELINE_CSS_PATH.read_text(encoding="utf-8")
    scroller_match = re.search(r"\.timeline-scroller\s*\{([^}]+)\}", css_text)
    assert scroller_match is not None
    scroller_rules = scroller_match.group(1)
    assert "overflow-x: auto;" in scroller_rules
    assert "overflow-y: hidden;" in scroller_rules
    assert "max-height" not in scroller_rules
    assert ".timeline-scroller.has-many-lanes" not in css_text

    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    assert "has-many-lanes" not in app_js
