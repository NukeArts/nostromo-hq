"""GÖDEL Check adversarial runtime & bundle-integrity probes for TKT-0247."""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from pathlib import Path

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import find_node_binary

JS_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "js"


def _run_node_probe(
    script: str, extra_args: list[str] | None = None
) -> subprocess.CompletedProcess[str]:
    node_bin = find_node_binary()
    assert node_bin is not None, "Node.js binary is required for GÖDEL runtime probes"
    cmd = [node_bin, "-e", script, *(extra_args or [])]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_godel_probe1_bundle_has_zero_top_level_symbol_collisions() -> None:
    """Hoisted helpers must not shadow any symbol in the concatenated app.js IIFE."""
    app_js = materialized_app_js_path().read_text(encoding="utf-8")

    fn_names = re.findall(r"^  (?:async )?function ([A-Za-z0-9_$]+)\s*\(", app_js, re.M)
    dup_fns = {name: count for name, count in Counter(fn_names).items() if count > 1}
    assert not dup_fns, f"Duplicate top-level functions in app.js (silent shadowing): {dup_fns}"

    var_names = re.findall(r"^  (?:const|let|var) ([A-Za-z0-9_$]+)\s*=", app_js, re.M)
    dup_vars = {name: count for name, count in Counter(var_names).items() if count > 1}
    assert not dup_vars, f"Duplicate top-level const/let/var declarations in app.js: {dup_vars}"


def test_godel_probe2_hoisted_audit_controllers_runtime_no_closure_leaks() -> None:
    """Execute hoisted audit-modal-shared.js and audit-loop-shared.js helpers in Node vm."""
    script = r"""
const fs = require("fs");
const vm = require("vm");

function makeEl(tag, cls = "", text = "") {
  const attrs = Object.create(null);
  const listeners = Object.create(null);
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: String(tag || "DIV").toUpperCase(),
    _text: String(text || ""),
    children: [],
    childNodes: [],
    parentNode: null,
    style: {},
    dataset: {},
    disabled: false,
    hidden: false,
    isConnected: true,
    focused: false,
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v ?? ""); },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const c of String(v || "").split(/\s+/).filter(Boolean)) classes.add(c);
    },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      toggle: (x, force) => {
        const next = force === undefined ? !classes.has(x) : Boolean(force);
        if (next) classes.add(x); else classes.delete(x);
        return next;
      },
      contains: (x) => classes.has(x),
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    removeAttribute(k) { delete attrs[k]; },
    appendChild(child) {
      if (!child) return child;
      child.parentNode = this;
      this.children.push(child);
      this.childNodes.push(child);
      return child;
    },
    addEventListener(ev, fn) {
      if (!listeners[ev]) listeners[ev] = [];
      listeners[ev].push(fn);
    },
    click() {
      const ev = {
        target: this,
        currentTarget: this,
        preventDefault() {},
        stopPropagation() {},
      };
      for (const fn of listeners.click || []) fn(ev);
    },
    focus() { this.focused = true; },
    querySelectorAll(sel) {
      const m = sel.match(/^\[([a-z0-9-]+)\]$/i);
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (m && c.getAttribute(m[1]) !== null) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
  };
}

let intervalId = 0;
const activeIntervals = new Set();
const navigatedTickets = [];

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Set, Map, JSON, Error,
  encodeURIComponent,
  lastModalWindowInteractAt: 0,
  state: { projectModalOpen: true, projectModalProject: "alpha" },
  els: {},
  el: (tag, cls, text) => makeEl(tag, cls, text),
  clearNode: (n) => { n.children = []; n.childNodes = []; },
  replaceNodeChildren: (n, ...kids) => {
    n.children = [];
    n.childNodes = [];
    kids.forEach((k) => n.appendChild(k));
  },
  setCustomTooltip: (n, tip) => { if (n) n.setAttribute("data-tooltip", tip || ""); },
  hideDarkTooltip: () => {},
  syncModalBodyScrollLock: () => {},
  closeProjectOverviewModal: () => {},
  setActiveTab: () => {},
  navigateToTicketKey: (k) => navigatedTickets.push(k),
  getLiveCrewRuns: () => [{ ticket_key: "TKT-900", crew_id: "Crew 2" }],
  refreshDashboard: () => Promise.resolve(),
  document: {
    createElement: (tag) => makeEl(tag),
    createTextNode: (t) => makeEl("#text", "", t),
  },
  window: {
    setInterval: () => { intervalId += 1; activeIntervals.add(intervalId); return intervalId; },
    clearInterval: (id) => { activeIntervals.delete(id); },
  },
  fetch: async (url) => ({
    ok: true,
    status: 200,
    json: async () => {
      if (url.includes("/report")) {
        return {
          project: "alpha",
          updated_at: "2026-12-14T15:00:00Z",
          content: "# Report\nAll details.",
          severity_counts: { critical: 1, high: 1, medium: 0, low: 0, info: 1, total: 3 },
          findings: [
            {
              id: "f1",
              severity: "critical",
              title: "Proto key finding",
              location: "a".repeat(150),
              category: "Security",
              existing_ticket_id: "__proto__",
              existing_ticket_status: "open",
              body_markdown: "details",
            },
            {
              id: "f2",
              severity: "high",
              title: "Running crew finding",
              existing_ticket_id: "TKT-900",
              existing_ticket_status: "in_progress",
              body_markdown: "details",
            },
            {
              id: "f3",
              severity: "info",
              title: "Unfiled info",
              body_markdown: "info details",
            },
          ],
        };
      }
      if (url.includes("/loop")) {
        return {
          running: true,
          phase: "waiting_crews",
          round: 2,
          max_rounds: 3,
          target_severity: "high",
          history: [
            { round: 1, matching_count: 5 },
            null,
            { round: 2, matching_count: "not-a-num" },
          ],
          active_ticket_keys: ["TKT-900", ""],
        };
      }
      return { running: false, report_exists: true, severity_counts: { total: 0 } };
    },
  }),
};

const modalSrc = fs.readFileSync(process.argv[1], "utf8");
const loopSrc = fs.readFileSync(process.argv[2], "utf8");
vm.createContext(sandbox);
vm.runInContext(modalSrc + "\n" + loopSrc, sandbox);

const domMap = {
  chip: makeEl("span"),
  runBtn: makeEl("button"),
  viewBtn: makeEl("button"),
  closeBtn: makeEl("button"),
  backdrop: makeEl("div", "hidden"),
  modal: makeEl("div"),
  projectBadge: makeEl("span"),
  updatedMeta: makeEl("span"),
  body: makeEl("div"),
  feedback: makeEl("div", "hidden"),
  fontBtn: makeEl("button"),
  viewSwitch: makeEl("div"),
  scopeSwitch: makeEl("div"),
  severityFilters: makeEl("div"),
  ticketsBtn: makeEl("button"),
  fixBtn: makeEl("button"),
  ticketsToggle: makeEl("button"),
};
const vFind = makeEl("button"); vFind.setAttribute("data-sec-view", "findings");
const vFull = makeEl("button"); vFull.setAttribute("data-sec-view", "full");
domMap.viewSwitch.appendChild(vFind);
domMap.viewSwitch.appendChild(vFull);
const sHigh = makeEl("button"); sHigh.setAttribute("data-sec-scope", "high_plus");
const sAll = makeEl("button"); sAll.setAttribute("data-sec-scope", "all");
domMap.scopeSwitch.appendChild(sHigh);
domMap.scopeSwitch.appendChild(sAll);

const ctrl = sandbox.createAuditModalController({
  prefix: "sec",
  apiSlug: "security-audit",
  reportFilename: "SECURITY_AUDIT.md",
  cleanChipLabel: "Clean",
  dom: Object.fromEntries(Object.keys(domMap).map((k) => [k, () => domMap[k]])),
});
ctrl.bindEvents();
ctrl.applyStatus({
  running: true,
  report_exists: true,
  severity_counts: { critical: 1, total: 1 },
});
if (activeIntervals.size !== 1) throw new Error("Expected status poll interval to start");
ctrl.applyStatus({ running: false, report_exists: true, severity_counts: { total: 0 } });
if (activeIntervals.size !== 0) throw new Error("Expected status poll interval to stop");
if (domMap.chip.textContent !== "Clean") {
  throw new Error("Unexpected clean chip label: " + domMap.chip.textContent);
}

(async () => {
  await ctrl.openReport("alpha", domMap.viewBtn);
  if (!ctrl.ui.modalOpen || ctrl.ui.reportData.findings.length !== 3) {
    throw new Error("openReport did not hydrate reportData");
  }
  if (!sHigh.textContent.includes("2")) {
    throw new Error("Scope count mismatch: " + sHigh.textContent);
  }
  domMap.fontBtn.click();
  if (!domMap.body.classList.contains("is-font-lg") || domMap.fontBtn.textContent !== "A++") {
    throw new Error("Font step 1 failed");
  }
  domMap.fontBtn.click();
  if (!domMap.body.classList.contains("is-font-xl") || domMap.fontBtn.textContent !== "A") {
    throw new Error("Font step 2 failed");
  }
  vFull.click();
  if (ctrl.ui.viewMode !== "full") throw new Error("Full view switch failed");
  ctrl.setFeedback("Done", "ok", ["TKT-123"]);
  domMap.feedback.children[1].children[0].click();
  if (navigatedTickets[0] !== "TKT-123") throw new Error("Ticket link navigation failed");
  if (ctrl.ui.modalOpen) throw new Error("Expected modal to close on ticket navigation");

  const loopContainer = makeEl("div");
  loopContainer.setAttribute("data-sec-loop-surface", "project");
  const badge = makeEl("span"); badge.setAttribute("data-sec-loop-badge", "");
  const trend = makeEl("span"); trend.setAttribute("data-sec-loop-trend", "");
  const scopeHigh = makeEl("button"); scopeHigh.setAttribute("data-sec-loop-scope", "high");
  const rounds5 = makeEl("button"); rounds5.setAttribute("data-sec-loop-rounds", "5");
  const toggleBtn = makeEl("button"); toggleBtn.setAttribute("data-sec-loop-toggle", "");
  const subrow = makeEl("div"); subrow.setAttribute("data-sec-loop-subrow", "");
  const ticketsEl = makeEl("div"); ticketsEl.setAttribute("data-sec-loop-tickets", "");
  const frictionEl = makeEl("div"); frictionEl.setAttribute("data-sec-loop-friction", "");
  for (const n of [badge, trend, scopeHigh, rounds5, toggleBtn, subrow, ticketsEl, frictionEl]) {
    loopContainer.appendChild(n);
  }

  const loopCtrl = sandbox.createAuditLoopController({
    prefix: "sec",
    apiSlug: "security-audit",
    getContainers: () => [loopContainer],
    getAuditUi: () => ctrl.ui,
    closeAuditModal: () => ctrl.closeModal({ restoreFocus: false }),
  });
  loopCtrl.bindEvents();
  if (loopCtrl.formatPhaseBadge(null).text !== "Idle") throw new Error("Null badge failed");
  const reAudit = loopCtrl.formatPhaseBadge({ phase: "auditing", round: 2, max_rounds: 3 });
  if (reAudit.text !== "Cycle 2/3 · Re-auditing…") throw new Error("Re-auditing badge failed");
  const trendStr = loopCtrl.formatTrend([
    { round: 1, matching_count: 4 },
    null,
    { round: 2, matching_count: NaN },
  ]);
  if (trendStr !== "R1: 4 → R2: 0") throw new Error("formatTrend edge case failed");
  loopCtrl.loadLoop("alpha");
  await new Promise((r) => setTimeout(r, 10));
  if (badge.textContent !== "Cycle 2/3 · Fixing…") {
    throw new Error("Loop badge render failed: " + badge.textContent);
  }
  if (trend.textContent !== "R1: 5 → R2: 0") {
    throw new Error("Loop trend render failed: " + trend.textContent);
  }
  if (toggleBtn.textContent !== "Stop Loop") {
    throw new Error("Loop toggle text failed: " + toggleBtn.textContent);
  }

  sandbox.state.projectModalOpen = false;
  loopCtrl.teardownIfClosed();
  if (activeIntervals.size !== 0) throw new Error("Expected loop poll teardown");
  console.log("PROBE2_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = _run_node_probe(
        script,
        [str(JS_DIR / "audit-modal-shared.js"), str(JS_DIR / "audit-loop-shared.js")],
    )
    assert proc.returncode == 0, f"Probe 2 failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert "PROBE2_OK" in proc.stdout


def test_godel_probe3_meta_svg_draggable_and_sparkline_boundaries() -> None:
    """Probe boundary paradoxes in audit-loops-meta-svg, draggable-modals, and cpu-sparkline."""
    script = r"""
const fs = require("fs");
const vm = require("vm");

function makeEl(tag, cls = "", text = "") {
  const attrs = Object.create(null);
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: String(tag || "DIV").toUpperCase(),
    textContent: String(text || ""),
    children: [],
    childNodes: [],
    style: {},
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      toggle: (x, f) => {
        const n = f === undefined ? !classes.has(x) : Boolean(f);
        if (n) classes.add(x); else classes.delete(x);
        return n;
      },
      contains: (x) => classes.has(x),
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    appendChild(c) { if (c) { this.children.push(c); this.childNodes.push(c); } return c; },
    addEventListener() {},
    getBoundingClientRect() { return { left: -500, top: -500, width: 2000, height: 2000 }; },
  };
}

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Set, Map, JSON,
  SVG_NS: "http://www.w3.org/2000/svg",
  MAX_CPU_SPARKLINE_POINTS: 24,
  CPU_SPARKLINE_WIDTH: 120,
  CPU_SPARKLINE_HEIGHT: 28,
  CPU_SPARKLINE_BOTTOM_Y: 25,
  CPU_SPARKLINE_TOP_PAD: 3,
  modalWindowsInitialized: false,
  lastModalWindowInteractAt: 0,
  state: {},
  els: {},
  el: (t, c, txt) => makeEl(t, c, txt),
  clearNode: (n) => { n.children = []; n.childNodes = []; },
  setCustomTooltip: () => {},
  computeElapsedSeconds: () => 42,
  formatCompactElapsed: (s) => `${s}s`,
  formatAuditLoopTypeLabel: (t) => (t === "refactor" ? "Refactor" : "Security"),
  formatAuditLoopPhaseInfo: (l) => ({ text: String((l && l.phase) || "Idle"), variant: "idle" }),
  formatAuditLoopTrend: (h) => (
    Array.isArray(h) && h.length ? `R1:${h[0]?.matching_count ?? 0}` : ""
  ),
  document: {
    createElement: (t) => makeEl(t),
    createElementNS: (_ns, t) => makeEl(t),
  },
  window: { innerWidth: 1280, innerHeight: 720, addEventListener() {}, removeEventListener() {} },
};

const metaSrc = fs.readFileSync(process.argv[1], "utf8");
const dragSrc = fs.readFileSync(process.argv[2], "utf8");
const sparkSrc = fs.readFileSync(process.argv[3], "utf8");
vm.createContext(sandbox);
vm.runInContext(metaSrc + "\n" + dragSrc + "\n" + sparkSrc, sandbox);

const idx = sandbox.indexRoundHistory([
  null,
  { round: 2, matching_count: -5 },
  { round: 1, matching_count: 7 },
  { round: "bad", matching_count: NaN },
]);
if (idx.maxHistoryRound !== 4 || idx.peakFindings !== 7) {
  throw new Error("indexRoundHistory mismatch: " + JSON.stringify(idx));
}
const phases = [
  "auditing", "fixing", "waiting_crews", "clean",
  "stalled", "max_rounds_reached", "failed", "stopped",
];
for (const phase of phases) {
  const graph = sandbox.buildAuditLoopMetaSvg({
    project: "demo",
    loop_type: "refactor",
    phase,
    running: phase === "auditing" || phase === "fixing" || phase === "waiting_crews",
    round: 2,
    max_rounds: 3,
    target_severity: "high",
    history: [{ round: 1, matching_count: 4, ticket_keys: ["TKT-1"] }],
    active_ticket_keys: ["TKT-2", "TKT-3"],
    active_crew_slots: [
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-2",
        stage: "DEV-C1",
        started_at: "2026-12-14T15:00:00Z",
      },
    ],
  });
  if (graph.getAttribute("data-alm-graph") !== "true") {
    throw new Error("Missing data-alm-graph for " + phase);
  }
}

const startRect = { left: 200, top: 100, width: 600, height: 400 };
for (const dir of ["n", "s", "e", "w", "ne", "nw", "se", "sw"]) {
  for (const [dx, dy] of [[-9999, -9999], [9999, 9999], [0, 0]]) {
    const r = sandbox._computeResizedModalRect(dir, startRect, dx, dy);
    if (r.width < 360 || r.height < 260) {
      throw new Error(`Resize collapsed below min for ${dir}: ${JSON.stringify(r)}`);
    }
    if (r.left < 8 || r.top < 8) {
      throw new Error(`Resize escaped viewport margin for ${dir}: ${JSON.stringify(r)}`);
    }
  }
}
const floatingDlg = makeEl("div", "is-window-floating");
sandbox._clampFloatingDialogToViewport(floatingDlg);
if (parseInt(floatingDlg.style.left, 10) < 8 || parseInt(floatingDlg.style.width, 10) > 1264) {
  throw new Error("Viewport clamp failed: " + JSON.stringify(floatingDlg.style));
}
sandbox.window.innerWidth = 390;
floatingDlg.classList.add("is-window-dragging", "is-window-resizing");
sandbox._clampFloatingDialogToViewport(floatingDlg);
if (floatingDlg.classList.contains("is-window-dragging")) {
  throw new Error("Mobile clamp did not clear dragging");
}

if (sandbox.buildMetricsReportChartsSection([{ ts: 1000 }], "1h") !== null) {
  throw new Error("Expected null charts section for <2 points");
}
const emptyBounds = sandbox._computeMetricsChartYBounds(
  { series: [{ key: "x" }], minCeiling: 10 },
  [{ ts: 1, x: null }, { ts: 2, x: NaN }]
);
if (!Number.isFinite(emptyBounds.yMin) || emptyBounds.yMax <= emptyBounds.yMin) {
  throw new Error("Invalid bounds for NaN series: " + JSON.stringify(emptyBounds));
}
const section = sandbox.buildMetricsReportChartsSection(
  [
    { ts: 1700000000, load_1m: 1.2, host_mem_pct: 42, cpu_temp_c: 55, net_rx_kbps: 10 },
    { ts: 1700000060, load_1m: 2.4, host_mem_pct: 48, cpu_temp_c: 61, net_rx_kbps: 30 },
  ],
  "24h"
);
if (!section || section.children.length !== 2) {
  throw new Error("Expected inspector + grid in charts section");
}
console.log("PROBE3_OK");
"""
    proc = _run_node_probe(
        script,
        [
            str(JS_DIR / "audit-loops-meta-svg.js"),
            str(JS_DIR / "draggable-modals.js"),
            str(JS_DIR / "cpu-sparkline.js"),
        ],
    )
    assert proc.returncode == 0, f"Probe 3 failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert "PROBE3_OK" in proc.stdout


def test_godel_probe4_timeline_friction_workspaces_and_crew_controls_runtime() -> None:
    """Execute decomposed timeline, friction, workspaces, and crew-controls helpers."""
    script = r"""
const fs = require("fs");
const vm = require("vm");

function makeEl(tag, cls = "", text = "") {
  const attrs = Object.create(null);
  const listeners = Object.create(null);
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: String(tag || "DIV").toUpperCase(),
    textContent: String(text || ""),
    children: [],
    childNodes: [],
    style: {},
    dataset: {},
    disabled: false,
    open: false,
    scrollTop: 0,
    scrollHeight: 500,
    clientHeight: 100,
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      toggle: (x, f) => {
        const n = f === undefined ? !classes.has(x) : Boolean(f);
        if (n) classes.add(x); else classes.delete(x);
        return n;
      },
      contains: (x) => classes.has(x),
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    removeAttribute(k) { delete attrs[k]; },
    appendChild(c) { if (c) { this.children.push(c); this.childNodes.push(c); } return c; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    click() {
      const ev = { target: this, preventDefault() {}, stopPropagation() {} };
      (listeners.click || []).forEach((fn) => fn(ev));
    },
  };
}

let navCalls = 0;
const els = {
  bossCrewFriction: makeEl("div", "crew-friction hidden"),
  bossCrewFrictionLabel: makeEl("span"),
  bossCrewFrictionText: makeEl("span"),
  bossCrewFrictionActions: makeEl("div"),
  bossCrewFrictionCta: makeEl("div", "hidden"),
  bossStartCrewBtn: makeEl("button"),
  bossCrewStatusBadge: makeEl("span"),
  bossCrewMeta: makeEl("span"),
  bossCrewNotice: makeEl("div"),
  bossCrewLogBox: makeEl("div", "hidden"),
  bossCrewLogTail: makeEl("pre"),
  bossCrewLogMeta: makeEl("span"),
  bossCrewLogDetails: makeEl("details"),
  bossBumpTicketBtn: makeEl("button"),
  bossReopenTicketBtn: makeEl("button"),
  bossRerunDoneWrap: makeEl("div"),
  bossRerunDoneBtn: makeEl("button"),
  bossRerunDoneConfirm: makeEl("div"),
  bossRerunDoneConfirmBtn: makeEl("button"),
  bossRerunDoneCancelBtn: makeEl("button"),
};

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Set, Map, JSON,
  TIMELINE_BAR_MIN_WIDTH_PX: 6,
  TIMELINE_LABEL_MIN_WIDTH_PX: 48,
  BOSS_FRICTION_CLAMP_CHARS: 140,
  BOSS_FRICTION_CLAMP_LINES: 2,
  OPAQUE_MERGE_CONFLICT_SUMMARY_RE: /^merge conflict$/i,
  MERGE_CONFLICT_DEFAULT_FALLBACK: "Merge conflict detected; rebase required.",
  els,
  state: {
    timeline: { dragMoved: true },
    expandedNotes: new Set(),
    bossDismissedFrictionRuns: {},
    bossLaunchingTicketIds: new Set(),
    bossReopeningTicketIds: new Set(),
    bossBumpingTicketIds: new Set(),
    bossCrewNotices: {},
    bossCrewLogExpanded: { "42": true },
    workspaceDirtyExpanded: {},
    workspaceBoardExpanded: {},
    latestTickets: null,
    latestAuditLoops: null,
  },
  el: (t, c, txt) => makeEl(t, c, txt),
  clearNode: (n) => { n.children = []; n.childNodes = []; },
  setCustomTooltip: () => {},
  hideDarkTooltip: () => {},
  setBadge: (n, lbl) => { n.textContent = lbl; },
  setNotice: () => {},
  formatTimestamp: (v) => String(v || ""),
  formatTimelineDuration: (s) => `${s || 0}s`,
  formatTimelineClock: () => "12:00",
  resolveTimelineRoleClass: () => "is-dev",
  formatTimelineRoleLabel: () => "Dev",
  navigateToTicketKey: () => { navCalls += 1; },
  shouldClampText: () => false,
  shortHash: () => "abc",
  extractMergeConflictFallbackFromContext: () => "",
  renderBossFrictionTokens: (t) => makeEl("span", "", t),
  buildBossFixLoopSpotlight: () => null,
  buildCrewRunFingerprint: () => "fp-1",
  isResearchProject: () => false,
  getLiveCrewRuns: () => [],
  getMaxConcurrentCrews: () => 2,
  getEffectiveTicketRun: () => ({
    ticket_key: "TKT-42",
    status: "failed",
    exit_code: 1,
    current_stage: "MERGE-CONFLICT",
    friction_summary: "merge conflict",
    log_tail: "line 1\nline 2",
    started_at: "2026-12-14T15:00:00Z",
  }),
  isTicketStatusReopenable: () => false,
  renderBossCrewStepper: () => {},
  pruneStaleLaunchNoticesForTicket: () => {},
  formatCrewOriginPortMeta: () => "",
  formatCrewWorktreeTooltip: () => "",
  normalizeDirtyFiles: (p) => p.dirty_files || [],
  buildDirtyPillTooltip: () => "dirty",
  buildDirtyPillAriaLabel: () => "dirty",
  buildWorkspaceDirtyPanel: () => makeEl("div", "hidden"),
  summarizeBoardFiles: (fs) => `${fs.length} files`,
  appendWorkspaceBoardChips: (target, fs) => {
    fs.forEach((f) => target.appendChild(makeEl("span", "", f)));
  },
  buildWorkspaceTicketStatsRow: () => null,
  applyDesignModeChip: () => {},
  openProjectOverviewModal: () => {},
  openDesignStudioModal: () => {},
  document: {
    createElement: (t) => makeEl(t),
    createDocumentFragment: () => makeEl("#frag"),
    getElementById: () => null,
  },
};

vm.createContext(sandbox);
const combined = [1, 2, 3, 4, 5].map((i) => fs.readFileSync(process.argv[i], "utf8")).join("\n");
vm.runInContext(combined, sandbox);

const tlCtx = {
  winStartMs: Date.parse("2026-12-14T10:00:00Z"),
  pxPerMs: 0.0001,
  trackWidthPx: 600,
  tickOffsets: [{ x: 0, label: "10:00" }],
  nowX: 300,
  anyLaneLive: false,
  includeDateInTip: false,
  totalLanes: 2,
};
const laneRes = sandbox.renderTimelineLaneRow(
  {
    crew_id: "Crew 1",
    spans: [
      { start: "2026-12-14T12:00:00Z", end: "2026-12-14T11:00:00Z", ticket_key: "BAD" },
      {
        start: "2026-12-14T10:30:00Z",
        end: "2026-12-14T11:30:00Z",
        ticket_key: "TKT-99",
        role: "dev",
        stage: "DEV-C1",
        duration_sec: 3600,
      },
    ],
  },
  false,
  tlCtx
);
if (laneRes.spanCount !== 1) throw new Error("Expected 1 valid span, got " + laneRes.spanCount);
const barBtn = laneRes.row.children[1].children.find((c) => c.tagName === "BUTTON");
barBtn.click();
if (navCalls !== 0) throw new Error("Expected dragMoved=true to suppress bar click navigation");

const disp = sandbox._resolveBossFrictionDisplay(
  { status: "failed", current_stage: "MERGE-CONFLICT", friction_summary: "merge conflict" },
  null,
  true
);
if (
  disp.labelText !== "✕ Merge Conflict" ||
  disp.displayText !== sandbox.MERGE_CONFLICT_DEFAULT_FALLBACK
) {
  throw new Error("Merge conflict fallback failed: " + JSON.stringify(disp));
}

const wsCard = sandbox.buildWorkspaceCard(
  {
    name: "proj-x",
    is_git_repo: true,
    branch: "main",
    dirty: true,
    dirty_files_count: 2,
    dirty_files: ["a.py", "b.py"],
    agent_board_files: ["SPEC.md", "QA_REPORT.md", "DEV_HANDOFF.md"],
  },
  0
);
if (wsCard.getAttribute("data-project") !== "proj-x") {
  throw new Error("Workspace card data-project mismatch");
}

sandbox.renderBossCrewControls({
  id: 42,
  ticket_key: "TKT-42",
  project: "proj-x",
  status: "blocked",
});
if (els.bossStartCrewBtn.textContent !== "Rerun Crew") {
  throw new Error("Expected Rerun Crew button, got: " + els.bossStartCrewBtn.textContent);
}
if (els.bossCrewLogDetails.dataset.programmaticOpen !== "true") {
  throw new Error("Log panel programmaticOpen / auto-scroll failed");
}
sandbox.renderBossCrewControls(null);
if (
  els.bossStartCrewBtn.textContent !== "Start Crew" ||
  !els.bossCrewLogBox.classList.contains("hidden")
) {
  throw new Error("Empty reset failed");
}

console.log("PROBE4_OK");
"""
    proc = _run_node_probe(
        script,
        [
            str(JS_DIR / "activity-timeline.js"),
            str(JS_DIR / "boss-crew-friction.js"),
            str(JS_DIR / "workspaces.js"),
            str(JS_DIR / "report-modal.js"),
            str(JS_DIR / "boss-crew-controls.js"),
        ],
    )
    assert proc.returncode == 0, f"Probe 4 failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert "PROBE4_OK" in proc.stdout
