"""Adversarial GÖDEL Check regression tests for TKT-0334 frontend decomposition."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import get_bundled_js
from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"


def _run_node_json(script: str, *, stdin_text: str = "") -> dict[str, object]:
    """Execute a Node script with an explicit timeout and parse its JSON stdout."""
    node_bin = find_node_binary()
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node exited {proc.returncode}:\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_godel_probe1_full_bundle_syntax_and_split_audit_loops_meta_transitions() -> None:
    """Concatenated JS bundle parses and split audit-loops-meta handles transitions."""
    bundled = get_bundled_js(STATIC_DIR)
    assert bundled is not None
    js_bytes, _digest = bundled
    bundle_src = js_bytes.decode("utf-8")

    # 1. Verify full concatenated production bundle compiles with zero syntax/duplicate-let errors.
    parse_check = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(0, "utf8");
new vm.Script(src, { filename: "app.bundle.js" });
console.log(JSON.stringify({ ok: true, length: src.length }));
"""
    parse_res = _run_node_json(parse_check, stdin_text=bundle_src)
    assert parse_res["ok"] is True

    # 2. Verify audit-loops-meta.js + audit-loops-meta-render.js interact cleanly across
    #    null payload -> >=4 mixed loops (filter switch) -> click All -> shrink <4 (filter removed).
    combined_meta = (
        (JS_DIR / "audit-loops-meta.js").read_text(encoding="utf-8")
        + "\n"
        + (JS_DIR / "audit-loops-meta-render.js").read_text(encoding="utf-8")
    )

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(0, "utf8");

function makeNode(tag, className = "", text = "") {
  const classes = new Set(String(className || "").split(/\s+/).filter(Boolean));
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: String(tag).toUpperCase(),
    textContent: text,
    children: [],
    parentNode: null,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) || null,
    appendChild(child) {
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    insertBefore(child, ref) {
      child.parentNode = node;
      const idx = node.children.indexOf(ref);
      if (idx === -1) node.children.push(child);
      else node.children.splice(idx, 0, child);
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx !== -1) node.children.splice(idx, 1);
      child.parentNode = null;
      return child;
    },
    querySelector(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      for (const ch of node.children) {
        if (cls && ch.classList.contains(cls)) return ch;
        const deep = ch.querySelector(sel);
        if (deep) return deep;
      }
      return null;
    },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    click() {
      for (const fn of listeners.get("click") || []) fn({});
    },
  };
  return node;
}

const hdrRight = makeNode("div", "alm-hdr-right");
const toggleBtn = makeNode("button", "alm-toggle");
hdrRight.appendChild(toggleBtn);

const els = {
  bossAuditLoopsMeta: makeNode("section"),
  bossAuditLoopsDot: makeNode("span"),
  bossAuditLoopsSummary: makeNode("span"),
  bossAuditLoopsBadge: makeNode("span"),
  bossAuditLoopsToggle: toggleBtn,
  bossAuditLoopsBody: makeNode("div", "hidden"),
  bossAuditLoopsList: makeNode("div"),
  bossAuditLoopsSvgFrame: makeNode("div"),
  bossAuditLoopsDetailBar: makeNode("div"),
  bossAuditLoopsAlert: makeNode("div", "hidden"),
};

const state = {
  latestAuditLoops: null,
  auditLoopsMeta: {
    userExpanded: null,
    _storageChecked: true,
    hadActive: false,
    selectedKey: null,
    filterMode: null,
  },
};

const sandbox = {
  els,
  state,
  el: makeNode,
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  replaceNodeChildren: (n, ...kids) => {
    n.children = [];
    for (const k of kids) n.appendChild(k);
  },
  setBadge: (n, text) => { n.textContent = text; },
  setCustomTooltip: () => {},
  buildAuditLoopMetaSvg: () => makeNode("svg"),
  syncCrewElapsedTicker: () => {},
  window: {},
  localStorage: { getItem: () => null, setItem: () => {} },
};

vm.runInNewContext(src + "\nthis.__exports = { renderAuditLoopsMeta };", sandbox);

// Step 1: null payload -> empty state
sandbox.__exports.renderAuditLoopsMeta(null);
const emptyIsEmpty = els.bossAuditLoopsMeta.classList.contains("is-empty");
const emptySummary = els.bossAuditLoopsSummary.textContent;

// Step 2: 4 mixed loops (1 active + 3 finished) -> filter switch shown, default active (1 card)
const fourLoops = {
  loops: [
    { project: "alpha", loop_type: "security", running: true, history: [] },
    { project: "beta", loop_type: "refactor", running: false, history: [] },
    { project: "gamma", loop_type: "security", running: false, history: [] },
    { project: "delta", loop_type: "refactor", running: false, history: [] },
  ],
};
state.latestAuditLoops = fourLoops;
sandbox.__exports.renderAuditLoopsMeta(fourLoops);
const filterGroup = hdrRight.querySelector(".alm-filter-group");
const activeCardCount = els.bossAuditLoopsList.children.length;
const defaultFilterMode = state.auditLoopsMeta.filterMode;

// Step 3: click "All (4)" button -> renders all 4 cards
const allBtn = filterGroup.children[1];
allBtn.click();
const allCardCount = els.bossAuditLoopsList.children.length;
const afterClickFilterMode = state.auditLoopsMeta.filterMode;

// Step 4: shrink to 2 loops -> filter switch removed and filterMode reset to "all"
const twoLoops = { loops: fourLoops.loops.slice(0, 2) };
state.latestAuditLoops = twoLoops;
sandbox.__exports.renderAuditLoopsMeta(twoLoops);
const filterAfterShrink = hdrRight.querySelector(".alm-filter-group");

console.log(JSON.stringify({
  emptyIsEmpty,
  emptySummary,
  hasFilterGroup: Boolean(filterGroup),
  defaultFilterMode,
  activeCardCount,
  afterClickFilterMode,
  allCardCount,
  filterRemovedAfterShrink: filterAfterShrink === null,
  filterModeAfterShrink: state.auditLoopsMeta.filterMode,
}));
"""
    res = _run_node_json(harness, stdin_text=combined_meta)
    assert res["emptyIsEmpty"] is True
    assert res["emptySummary"] == "No active or recent audit loops"
    assert res["hasFilterGroup"] is True
    assert res["defaultFilterMode"] == "active"
    assert res["activeCardCount"] == 1
    assert res["afterClickFilterMode"] == "all"
    assert res["allCardCount"] == 4
    assert res["filterRemovedAfterShrink"] is True
    assert res["filterModeAfterShrink"] == "all"


def test_godel_probe2_dirty_panel_failure_preserves_expansion_and_empty_files_boundary() -> None:
    """Failed Stash/Discard keeps panel expanded, preserves siblings, and encodes project."""
    panel_js = (JS_DIR / "workspace-dirty-panel.js").read_text(encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(0, "utf8");

function makeEl(tag, className = "", text = "") {
  const classes = new Set(String(className || "").split(/\s+/).filter(Boolean));
  const listeners = new Map();
  const attrs = new Map();
  const node = {
    tagName: String(tag).toUpperCase(),
    id: "",
    type: "",
    disabled: false,
    textContent: text,
    children: [],
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) || null,
    appendChild: (c) => { node.children.push(c); return c; },
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    async trigger(ev) {
      for (const fn of listeners.get(ev) || []) await fn({ stopPropagation() {} });
    },
  };
  return node;
}

function findByText(root, label) {
  if (root.textContent === label) return root;
  for (const ch of root.children || []) {
    const hit = findByText(ch, label);
    if (hit) return hit;
  }
  return null;
}

const fetchCalls = [];
let nextOk = false;
const sandbox = {
  UI_MAX_DIRTY_FILES: 2,
  TOOLTIP_MAX_DIRTY_FILES: 5,
  state: {
    workspaceDirtyExpanded: Object.assign(Object.create(null), {
      "my repo/sub#1": true,
      "other-repo": true,
    }),
  },
  el: makeEl,
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  document: {},
  refreshDashboard: () => {},
  fetch: async (url, opts) => {
    fetchCalls.push({ url, method: (opts && opts.method) || "GET" });
    return {
      ok: nextOk,
      status: nextOk ? 200 : 500,
      json: async () => (nextOk ? { message: "Cleaned" } : { detail: "Lock held" }),
    };
  },
};

vm.runInNewContext(src + "\nthis.__exports = { buildWorkspaceDirtyPanel };", sandbox);

(async () => {
  // Build with outer whitespace + special chars + empty dirtyFiles despite dirtyCount=3
  const panel = sandbox.__exports.buildWorkspaceDirtyPanel(
    "panel-special",
    3,
    [],
    true,
    "  my repo/sub#1  "
  );

  const hasEmptyDiv = panel.children.some((c) => c.classList.contains("workspace-dirty-empty"));
  const hasUl = panel.children.some((c) => c.tagName === "UL");
  const hasMore = panel.children.some((c) => c.classList.contains("workspace-dirty-more"));
  const hasDiffPre = panel.children.some((c) => c.classList.contains("workspace-dirty-diff"));

  // 1. Failing discard must NOT delete workspaceDirtyExpanded and must reset confirm UI
  const discardBtn = findByText(panel, "Discard");
  const confirmBtn = findByText(panel, "Confirm Discard");
  await discardBtn.trigger("click");
  await confirmBtn.trigger("click");
  await new Promise((r) => setImmediate(r));

  const expandedAfterFail = Boolean(sandbox.state.workspaceDirtyExpanded["my repo/sub#1"]);
  const siblingAfterFail = Boolean(sandbox.state.workspaceDirtyExpanded["other-repo"]);
  const discardVisibleAfterFail = !discardBtn.classList.contains("hidden");
  const noteEl = panel.children.find((c) => c.classList.contains("workspace-dirty-action-note"));
  const errorText = noteEl ? noteEl.textContent : "";
  const noteIsError = noteEl ? noteEl.classList.contains("is-error") : false;

  // 2. Succeeding stash must delete only trimmed project key and preserve sibling
  nextOk = true;
  const stashBtn = findByText(panel, "Stash");
  await stashBtn.trigger("click");
  await new Promise((r) => setImmediate(r));

  console.log(JSON.stringify({
    hasEmptyDiv,
    hasUl,
    hasMore,
    hasDiffPre,
    expandedAfterFail,
    siblingAfterFail,
    discardVisibleAfterFail,
    errorText,
    noteIsError,
    expandedAfterSuccess: Boolean(sandbox.state.workspaceDirtyExpanded["my repo/sub#1"]),
    siblingAfterSuccess: Boolean(sandbox.state.workspaceDirtyExpanded["other-repo"]),
    fetchUrls: fetchCalls.map((c) => c.url),
  }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    res = _run_node_json(harness, stdin_text=panel_js)
    assert res["hasEmptyDiv"] is True
    assert res["hasUl"] is False
    assert res["hasMore"] is False
    assert res["hasDiffPre"] is True
    assert res["expandedAfterFail"] is True
    assert res["siblingAfterFail"] is True
    assert res["discardVisibleAfterFail"] is True
    assert res["errorText"] == "Lock held"
    assert res["noteIsError"] is True
    assert res["expandedAfterSuccess"] is False
    assert res["siblingAfterSuccess"] is True
    assert res["fetchUrls"] == [
        "/api/projects/my%20repo%2Fsub%231/git/discard",
        "/api/projects/my%20repo%2Fsub%231/git/stash",
    ]


def test_godel_probe3_cve_status_bar_prototype_safety_and_cross_mode_guards() -> None:
    """renderCveStatusBar resists prototype keys and enforces cross-mode visibility."""
    cve_js = (JS_DIR / "dependencies-cve-render.js").read_text(encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(0, "utf8");

function makeEl(attrsInit = {}) {
  const classes = new Set();
  const attrs = new Map(Object.entries(attrsInit));
  return {
    textContent: "",
    disabled: false,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) || null,
  };
}

const pills = ["all", "critical", "high", "medium", "low", "clean"].map((sev) =>
  makeEl({ "data-cve-sev": sev })
);
const dom = {
  scanBtn: makeEl(),
  kpiAdvisories: makeEl(),
  kpiAdvisoriesVal: makeEl(),
  kpiAdvisoriesSub: makeEl(),
  stateBadge: makeEl(),
  statusMeta: makeEl(),
  budgetPill: makeEl(),
  schedulePill: makeEl(),
  overnightToggle: makeEl(),
  createAllBtn: makeEl(),
  feedbackBanner: makeEl(),
  severityFilters: Object.assign(makeEl(), { querySelectorAll: () => pills }),
};

const depsUi = { viewMode: "packages" };
const cveUi = {
  scanning: true,
  creatingAll: false,
  severityFilter: "high",
  feedbackText: "",
  feedbackIsError: false,
  data: { status: "ok", running: true, severity_counts: { total: 0 } },
};

const findings = [
  { severity: "__proto__", ecosystem: "PyPI", normalized_name: "pkg-a" },
  { severity: "constructor", ecosystem: "PyPI", normalized_name: "pkg-b" },
  { severity: "toString", ecosystem: "PyPI", normalized_name: "pkg-c" },
  { severity: null, ecosystem: "PyPI", normalized_name: "pkg-d" },
  { severity: "CRITICAL", ecosystem: "PyPI", normalized_name: "pkg-e" },
  { severity: "High", ecosystem: "PyPI", normalized_name: "pkg-f" },
];
const pkgs = [
  { ecosystem: "PyPI", normalized_name: "pkg-a" },
  { ecosystem: "PyPI", normalized_name: "pkg-clean-1" },
  { ecosystem: "PyPI", normalized_name: "pkg-clean-2" },
];

const sandbox = {
  depsUi,
  cveUi,
  getCveDom: () => dom,
  getScopedCveFindings: () => findings,
  getScopedDepsPackages: () => pkgs,
  formatCveElapsed: () => "3s",
  formatCveBytes: (n) => `${n || 0}B`,
  formatCveShortTimestamp: () => "03:00",
  renderCveSurfingAndVisited: () => {},
};

vm.runInNewContext(src + "\nthis.__exports = { renderCveStatusBar };", sandbox);

// 1. Running with 0 findings in packages view: NOT is-cve-clean, severityFilters hidden
sandbox.__exports.renderCveStatusBar();
const cleanWhileRunning = dom.kpiAdvisories.classList.contains("is-cve-clean");
const pillsHiddenInPackages = dom.severityFilters.classList.contains("hidden");

// 2. Switch to advisories view with adversarial severities
depsUi.viewMode = "advisories";
cveUi.scanning = false;
cveUi.data = { status: "ok", running: false, severity_counts: { total: 6, critical: 1, high: 1 } };
sandbox.__exports.renderCveStatusBar();

const pillMap = Object.fromEntries(
  pills.map((p) => [
    p.getAttribute("data-cve-sev"),
    {
      text: p.textContent,
      active: p.classList.contains("is-active"),
      pressed: p.getAttribute("aria-pressed"),
    },
  ])
);

console.log(JSON.stringify({
  cleanWhileRunning,
  pillsHiddenInPackages,
  pillsHiddenInAdvisories: dom.severityFilters.classList.contains("hidden"),
  protoPolluted: Object.prototype.hasOwnProperty.call(Object.prototype, "polluted"),
  pillMap,
}));
"""
    res = _run_node_json(harness, stdin_text=cve_js)
    assert res["cleanWhileRunning"] is False
    assert res["pillsHiddenInPackages"] is True
    assert res["pillsHiddenInAdvisories"] is False
    assert res["protoPolluted"] is False
    pill_map = res["pillMap"]
    assert isinstance(pill_map, dict)
    assert pill_map["all"]["text"] == "All · 6"
    assert pill_map["critical"]["text"] == "Critical · 1"
    assert pill_map["high"] == {"text": "High · 1", "active": True, "pressed": "true"}
    assert pill_map["clean"]["text"] == "Clean · 2"


def test_godel_probe4_nav_idempotency_boss_race_and_uber_running_delete_guard() -> None:
    """Verify setActiveTab idempotency, selectBossTicket async race guard, and Uber delete lock."""
    nav_js = (JS_DIR / "navigation-and-refresh.js").read_text(encoding="utf-8")
    boss_js = (JS_DIR / "boss-ticket-detail.js").read_text(encoding="utf-8")
    uber_js = (JS_DIR / "uber-agent-sessions.js").read_text(encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const [navSrc, bossSrc, uberSrc] = fs.readFileSync(0, "utf8").split("\n/*__SPLIT__*/\n");

function makeEl(tag = "div", className = "", text = "") {
  const classes = new Set(String(className || "").split(/\s+/).filter(Boolean));
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: String(tag).toUpperCase(),
    id: "",
    type: "",
    disabled: false,
    hidden: false,
    value: "",
    scrollTop: 0,
    scrollLeft: 0,
    clientWidth: 400,
    textContent: text,
    dataset: {},
    children: [],
    childNodes: [],
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) || null,
    removeAttribute: (k) => attrs.delete(k),
    appendChild(c) { node.children.push(c); node.childNodes.push(c); return c; },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    click() {
      if (node.disabled) return;
      for (const fn of listeners.get("click") || []) fn({});
    },
  };
  return node;
}

// --- A. Navigation idempotency & scroll save/restore ---
const previewEl = makeEl("div", "artifact-preview");
previewEl.scrollTop = 120;
const overviewPanel = Object.assign(makeEl("section"), { querySelectorAll: () => [previewEl] });
const bossPanel = Object.assign(makeEl("section"), { querySelectorAll: () => [] });
const hashCalls = [];
let modalClosed = 0;

const navSandbox = {
  VALID_TABS: new Set(["overview", "boss"]),
  hideDarkTooltip: () => {},
  syncUrlHash: (h, opts) => hashCalls.push({ h, opts }),
  closeBossDialogueModal: () => { modalClosed += 1; },
  getBossDialogueScrollMetrics: () => ({ hasLayoutMetrics: false }),
  updateBossDialogueJumpLatest: () => {},
  scheduleWorkflowBounceAlignment: () => {},
  getTimelineMaxScrollLeft: () => 500,
  setTimelineScrollLeft: (v) => { navSandbox.els.timelineScroller.scrollLeft = v; },
  updateTimelineNowButtonState: () => {},
  document: { getElementById: () => null },
  state: {
    activeTab: "overview",
    pendingDeepLinkTicketKey: null,
    bossDialogueModalOpen: true,
    bossDialogueNeedsAnchorOnTabShow: false,
    timeline: {
      data: { items: [] },
      savedScrollLeft: 0,
      pinnedToLive: false,
      needsRender: false,
      lastRenderedClientWidth: 400,
    },
    workloadScrollTop: { overview: 0 },
  },
  els: {
    tabButtons: [],
    tabPanels: { overview: overviewPanel, boss: bossPanel },
    agentContainers: {},
    timelineScroller: Object.assign(makeEl("div"), { clientWidth: 400, scrollLeft: 215 }),
    workloadsList: Object.assign(makeEl("div"), { scrollTop: 88 }),
    bossDialogueViewport: makeEl("div"),
    bossDialogueThread: makeEl("div"),
  },
};
vm.runInNewContext(navSrc + "\nthis.__exports = { setActiveTab };", navSandbox);

// Same-tab call must NOT reset previewEl.scrollTop or push history
navSandbox.__exports.setActiveTab("overview", { pushHistory: true });
const sameTabPreviewScroll = previewEl.scrollTop;
const sameTabPush = hashCalls[0].opts.push;

// User scrolls timeline while on overview, then switches overview -> boss -> overview
navSandbox.els.timelineScroller.scrollLeft = 215;
navSandbox.__exports.setActiveTab("boss", { pushHistory: true });
const savedTimeline = navSandbox.state.timeline.savedScrollLeft;
const savedWorkloads = navSandbox.state.workloadScrollTop.overview;
const previewResetAfterSwitch = previewEl.scrollTop;
navSandbox.els.timelineScroller.scrollLeft = 0;
navSandbox.els.workloadsList.scrollTop = 0;
navSandbox.__exports.setActiveTab("overview", { pushHistory: true });
const restoredTimeline = navSandbox.els.timelineScroller.scrollLeft;
const restoredWorkloads = navSandbox.els.workloadsList.scrollTop;

// --- B. Boss ticket async race guard + resetBossTicketDetailDomOnSwitch ---
const resolvers = {};
const renderedDetails = [];
const bossSandbox = {
  state: {
    selectedBossTicketId: null,
    selectedBossTicketDetail: null,
    bossTicketRequestSeq: 0,
    bossDialogueModalOpen: false,
    bossMobileView: "list",
    latestTickets: null,
    latestCrew: null,
  },
  els: {
    bossDialogueDetail: makeEl("div"),
    bossDialogueEmpty: makeEl("div"),
    bossDialogueJumpLatest: makeEl("button"),
    bossTicketDescription: Object.assign(makeEl("div"), { scrollTop: 77 }),
    bossDialogueViewport: Object.assign(makeEl("div"), { scrollTop: 55 }),
    bossDialogueThread: Object.assign(makeEl("div"), { scrollTop: 33 }),
    bossWorkflowGraph: Object.assign(makeEl("div"), { querySelector: () => null }),
    bossDialogueRole: makeEl("select"),
    bossDialogueError: makeEl("div"),
    bossTicketsNotice: makeEl("div"),
  },
  clearBossSpotlightHighlight: () => {},
  resolveBossTicketKey: (id, key) => key || String(id),
  normalizeTicketKey: (k) => String(k || "").trim().toUpperCase(),
  closeBossDialogueModal: () => {},
  clearTransientReopenNotices: () => {},
  renderBossCrewControls: () => {},
  renderBossDialogueTriageStatus: () => {},
  setBossComposerMode: (m) => { bossSandbox._composerMode = m; },
  syncBossCrewNotice: () => {},
  clearBossDetailFetchErrorNotice: () => {},
  isMobileBossViewport: () => false,
  syncBossMobileDetailTicketKey: () => {},
  scrollBossDesktopDetailIntoView: () => {},
  setNotice: () => {},
  renderBossTicketDetail: (d) => renderedDetails.push(d.id),
  fetch: (url) => new Promise((resolve) => {
    const id = url.split("/").pop();
    resolvers[id] = () => resolve({ ok: true, status: 200, json: async () => ({ id }) });
  }),
};
bossSandbox.els.bossTicketDescription.setAttribute("data-render-fingerprint", "stale");
vm.runInNewContext(
  bossSrc +
    "\nrenderBossTicketDetail = (d) => { renderedDetails.push(d.id); };" +
    "\nthis.__exports = { selectBossTicket };",
  Object.assign(bossSandbox, { renderedDetails })
);

// --- C. Uber sessions running delete lock & IDE auto-follow / pinned parity ---
const deletedIds = [];
const uberSandbox = {
  el: makeEl,
  SVG_NS: "http://www.w3.org/2000/svg",
  document: { createElementNS: (_ns, tag) => makeEl(tag) },
  els: { uberSessionsUberList: makeEl("div"), uberSessionsIdeList: makeEl("div") },
  state: {
    uberAgent: {
      sessionsLoading: false,
      sessionsData: {
        sessions: [
          {
            session_id: "s-run",
            title: "Live",
            is_active: true,
            status: "running",
            message_count: 1,
          },
          {
            session_id: "s-idle",
            title: "Old",
            is_active: false,
            status: "idle",
            message_count: NaN,
          },
        ],
        ide_pinned_conversation_id: "conv-2",
        ide_auto_sync: true,
        ide_sessions: [
          { conversation_id: "conv-1", title: "One", live_status: "idle", is_linked: false },
          { conversation_id: "conv-2", title: "Two", live_status: "running", is_linked: false },
        ],
      },
    },
  },
  formatUberRelativeTime: () => "2m ago",
  createTrashIconSvg: () => makeEl("svg"),
  setCustomTooltip: () => {},
  handleUberSessionSelect: () => {},
  handleUberSessionDelete: (id) => deletedIds.push(id),
  handleUberIdeSessionSelect: () => {},
};
vm.runInNewContext(
  uberSrc +
    "\nhandleUberSessionDelete = (id) => { deletedIds.push(id); };" +
    "\nthis.__exports = { renderUberSessionsList };",
  Object.assign(uberSandbox, { deletedIds })
);

(async () => {
  const p1 = bossSandbox.__exports.selectBossTicket("1");
  const p2 = bossSandbox.__exports.selectBossTicket("2");
  // Resolve ticket 2 BEFORE ticket 1 (out-of-order network race)
  resolvers["2"]();
  await p2;
  resolvers["1"]();
  await p1;

  uberSandbox.__exports.renderUberSessionsList();
  const rows = uberSandbox.els.uberSessionsUberList.children;
  const runDelBtn = rows[0].children[1];
  const idleDelBtn = rows[1].children[1];
  runDelBtn.click();
  idleDelBtn.click();
  const ideBtns = uberSandbox.els.uberSessionsIdeList.children;
  const autoBtnHasLinked = ideBtns[0].classList.contains("is-linked");
  const pinnedBtnHasLinked = ideBtns[2].classList.contains("is-linked");

  console.log(JSON.stringify({
    sameTabPreviewScroll,
    sameTabPush,
    savedTimeline,
    savedWorkloads,
    previewResetAfterSwitch,
    modalClosed,
    restoredTimeline,
    restoredWorkloads,
    renderedDetails,
    finalSelectedId: bossSandbox.state.selectedBossTicketId,
    descFingerprintAfterReset:
      bossSandbox.els.bossTicketDescription.getAttribute("data-render-fingerprint"),
    composerMode: bossSandbox._composerMode,
    runDelDisabled: runDelBtn.disabled,
    deletedIds,
    autoBtnHasLinked,
    pinnedBtnHasLinked,
    nanMsgMeta: rows[1].children[0].children[1].textContent,
    oneMsgMeta: rows[0].children[0].children[1].textContent,
  }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    combined = "\n/*__SPLIT__*/\n".join([nav_js, boss_js, uber_js])
    res = _run_node_json(harness, stdin_text=combined)
    assert res["sameTabPreviewScroll"] == 120
    assert res["sameTabPush"] is False
    assert res["savedTimeline"] == 215
    assert res["savedWorkloads"] == 88
    assert res["previewResetAfterSwitch"] == 0
    assert res["modalClosed"] == 1
    assert res["restoredTimeline"] == 215
    assert res["restoredWorkloads"] == 88
    assert res["renderedDetails"] == ["2"]
    assert res["finalSelectedId"] == "2"
    assert res["descFingerprintAfterReset"] is None
    assert res["composerMode"] == "write"
    assert res["runDelDisabled"] is True
    assert res["deletedIds"] == ["s-idle"]
    assert res["autoBtnHasLinked"] is False
    assert res["pinnedBtnHasLinked"] is True
    assert res["oneMsgMeta"] == "2m ago · 1 msg"
    assert res["nanMsgMeta"] == "2m ago · 0 msgs"
