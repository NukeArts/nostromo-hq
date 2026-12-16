"""QA GÖDEL Check adversarial regression tests for TKT-0333 modal overlay registry."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.conftest import find_node_binary

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "src" / "nostromo_hq" / "static" / "js"


def _run_node_vm(script: str, expected_marker: str) -> None:
    node_bin = find_node_binary()
    assert node_bin is not None, "Expected Node.js for VM behavioral verification"
    proc = subprocess.run(
        [
            node_bin,
            "-e",
            script,
            str(JS_DIR / "modal-scroll-lock.js"),
            str(JS_DIR / "theme-and-lightbox.js"),
            str(JS_DIR / "navigation-and-refresh.js"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM GÖDEL probe failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert expected_marker in proc.stdout


def test_godel_all_overlays_and_dual_flags_parity_matrix() -> None:
    """Probe 1: Every overlay & dual-flag pair keeps scroll-lock, 'r'-guard, and Escape parity."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const lockSrc = fs.readFileSync(process.argv[1], "utf8");
const navSrc = fs.readFileSync(process.argv[3], "utf8");

function makeClassList() {
  const set = new Set();
  return {
    contains(c) { return set.has(c); },
    toggle(c, force) {
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
  };
}

const body = {
  classList: makeClassList(),
  tagName: "BODY",
  nodeType: 1,
  closest() { return null; },
};
const docEl = { classList: makeClassList() };
let refreshClicks = 0;
const closed = [];

const state = {
  isRefreshing: false,
  boardLightbox: { open: false },
  uberAgent: {
    open: false,
    lightboxOpen: false,
    sessionsOpen: false,
    resetConfirmOpen: false,
  },
  overviewInspectModalOpen: false,
  designStudio: { open: false },
  infoGuideModalOpen: false,
  usageQuotasModalOpen: false,
  dependenciesModalOpen: false,
  bossDialogueModalOpen: false,
  metricsReportModalOpen: false,
  archivedProjectsModalOpen: false,
  projectModalOpen: false,
  bossRerunDoneConfirmTicketId: null,
};
const reportModalUi = { open: false };
const refAuditUi = { modalOpen: false };
const secAuditUi = { modalOpen: false };
const infoGuideUi = { open: false };
const usageQuotasUi = { open: false };
const depsUi = { open: false };

const sandbox = {
  state,
  reportModalUi,
  refAuditUi,
  secAuditUi,
  infoGuideUi,
  usageQuotasUi,
  depsUi,
  els: { refreshBtn: { disabled: false, click() { refreshClicks += 1; } } },
  document: {
    body,
    documentElement: docEl,
    activeElement: body,
    querySelectorAll() { return []; },
  },
  window: { history: {} },
  hideDarkTooltip() {},
  closeBoardScreenshotLightbox(o) {
    state.boardLightbox.open = false;
    closed.push(["boardLightbox", o]);
  },
  closeUberLightbox(o) {
    state.uberAgent.lightboxOpen = false;
    closed.push(["uberLightbox", o]);
  },
  closeUberAgentDrawer(o) {
    state.uberAgent.open = false;
    closed.push(["uberAgent", o]);
  },
  closeReportModal(fromPop) {
    reportModalUi.open = false;
    closed.push(["reportModal", fromPop]);
  },
  closeOverviewInspectModal(o) {
    state.overviewInspectModalOpen = false;
    closed.push(["overviewInspect", o]);
  },
  closeRefactorAuditModal(o) {
    refAuditUi.modalOpen = false;
    closed.push(["refactorAudit", o]);
  },
  closeSecurityAuditModal(o) {
    secAuditUi.modalOpen = false;
    closed.push(["securityAudit", o]);
  },
  closeDesignFleetRerunModal(o) {
    state.designFleetRerunOpen = false;
    closed.push(["designFleetRerun", o]);
  },
  closeDesignStudioModal(o) {
    state.designStudio.open = false;
    closed.push(["designStudio", o]);
  },
  closeInfoGuideModal(o) {
    state.infoGuideModalOpen = false;
    infoGuideUi.open = false;
    closed.push(["infoGuide", o]);
  },
  closeUsageQuotasModal(o) {
    state.usageQuotasModalOpen = false;
    usageQuotasUi.open = false;
    closed.push(["usageQuotas", o]);
  },
  closeDependenciesModal(o) {
    state.dependenciesModalOpen = false;
    depsUi.open = false;
    closed.push(["dependencies", o]);
  },
  closeBossDialogueModal(o) {
    state.bossDialogueModalOpen = false;
    closed.push(["bossDialogue", o]);
  },
  closeMetricsReportModal(o) {
    state.metricsReportModalOpen = false;
    closed.push(["metricsReport", o]);
  },
  closeArchivedProjectsModal(o) {
    state.archivedProjectsModalOpen = false;
    closed.push(["archivedProjects", o]);
  },
  closeProjectOverviewModal(o) {
    state.projectModalOpen = false;
    closed.push(["projectOverview", o]);
  },
  closeBossRerunDoneConfirm(o) {
    state.bossRerunDoneConfirmTicketId = null;
    closed.push(["bossRerunDoneConfirm", o]);
  },
};

const extractFn = (src, name) => {
  const m = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m").exec(src);
  if (!m) throw new Error(`Missing ${name}`);
  return m[0].trim();
};

vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${lockSrc}
${extractFn(navSrc, "isEditableElement")}
${extractFn(navSrc, "handleGlobalKeydown")}
this.__api = { getRegisteredModalOverlays, syncModalBodyScrollLock, handleGlobalKeydown };
}).call(this);`,
  sandbox
);

const api = sandbox.__api;
const overlays = api.getRegisteredModalOverlays();

// Invariant: blocksScrollLock and blocksRefreshShortcut are strictly paired (zero drift).
for (const ov of overlays) {
  assert.strictEqual(
    ov.blocksScrollLock,
    ov.blocksRefreshShortcut,
    `Scroll-lock / refresh-shortcut drift on overlay ${ov.id}`
  );
}

const scenarios = [
  ["boardLightbox", () => { state.boardLightbox.open = true; }, true],
  ["uberLightbox", () => { state.uberAgent.lightboxOpen = true; }, true],
  ["uberAgent", () => { state.uberAgent.open = true; }, false],
  ["reportModal", () => { reportModalUi.open = true; }, true],
  ["overviewInspect", () => { state.overviewInspectModalOpen = true; }, true],
  ["refactorAudit", () => { refAuditUi.modalOpen = true; }, true],
  ["securityAudit", () => { secAuditUi.modalOpen = true; }, true],
  ["designFleetRerun", () => { state.designFleetRerunOpen = true; }, true],
  ["designStudio", () => { state.designStudio.open = true; }, true],
  ["infoGuide", () => { state.infoGuideModalOpen = true; }, true],
  ["infoGuide", () => { infoGuideUi.open = true; }, true],
  ["usageQuotas", () => { state.usageQuotasModalOpen = true; }, true],
  ["usageQuotas", () => { usageQuotasUi.open = true; }, true],
  ["dependencies", () => { state.dependenciesModalOpen = true; }, true],
  ["dependencies", () => { depsUi.open = true; }, true],
  ["bossDialogue", () => { state.bossDialogueModalOpen = true; }, true],
  ["metricsReport", () => { state.metricsReportModalOpen = true; }, true],
  ["archivedProjects", () => { state.archivedProjectsModalOpen = true; }, true],
  ["projectOverview", () => { state.projectModalOpen = true; }, true],
  ["bossRerunDoneConfirm", () => { state.bossRerunDoneConfirmTicketId = "TKT-1"; }, false],
];

// Verify our matrix covers 100% of registered overlay IDs.
const coveredIds = new Set(scenarios.map(([id]) => id));
for (const ov of overlays) {
  assert(coveredIds.has(ov.id), `Overlay ${ov.id} missing from QA parity matrix`);
}

for (const [id, openIt, shouldBlock] of scenarios) {
  openIt();
  api.syncModalBodyScrollLock();
  assert.strictEqual(
    body.classList.contains("is-modal-open"),
    shouldBlock,
    `body lock mismatch for ${id}`
  );
  assert.strictEqual(
    docEl.classList.contains("is-modal-open"),
    shouldBlock,
    `html lock mismatch for ${id}`
  );

  const before = refreshClicks;
  api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });
  api.handleGlobalKeydown({ key: "R", target: body, preventDefault() {} });
  assert.strictEqual(
    refreshClicks,
    shouldBlock ? before : before + 2,
    `'r'/'R' shortcut mismatch for ${id}`
  );

  api.handleGlobalKeydown({ key: "Escape", target: body });
  assert.strictEqual(closed.at(-1)[0], id, `Escape did not close ${id}`);

  api.syncModalBodyScrollLock();
  assert.strictEqual(
    body.classList.contains("is-modal-open"),
    false,
    `body lock leaked after closing ${id}`
  );
}

console.log("GODEL_PARITY_MATRIX_OK");
"""
    _run_node_vm(script, "GODEL_PARITY_MATRIX_OK")


def test_godel_popstate_stacking_and_partial_harness_fallthrough() -> None:
    """Probe 2: Non-history overlays, noop infoGuide popstate, and missing handlers allow Back."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const lockSrc = fs.readFileSync(process.argv[1], "utf8");
const spaSrc = fs.readFileSync(process.argv[2], "utf8");

const closed = [];
const state = {
  ignoringOverlayPopstate: false,
  boardLightbox: { open: false },
  uberAgent: { open: false, lightboxOpen: false },
  infoGuideModalOpen: false,
  projectModalOpen: false,
  bossMobileView: "list",
  activeTab: "overview",
};
const refAuditUi = { modalOpen: false };
const infoGuideUi = { open: false, mobileView: "list" };

const sandbox = {
  state,
  refAuditUi,
  infoGuideUi,
  window: { location: { hash: "" }, history: {} },
  document: { body: null, querySelectorAll() { return []; } },
  parseHashRoute() { return { tab: "overview", ticketKey: null }; },
  isMobileBossViewport() { return false; },
  setActiveTab(t) { closed.push(["tab", t]); },
  // Intentionally omit closeBoardScreenshotLightbox & handleInfoGuidePopstate initially.
  closeInfoGuideModal(opts) {
    state.infoGuideModalOpen = false;
    infoGuideUi.open = false;
    closed.push(["infoGuide", opts]);
  },
  closeProjectOverviewModal(opts) {
    state.projectModalOpen = false;
    closed.push(["projectOverview", opts]);
  },
};

const extractFn = (src, name) => {
  const m = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m").exec(src);
  if (!m) throw new Error(`Missing ${name}`);
  return m[0].trim();
};

vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${lockSrc}
${extractFn(spaSrc, "handleSpaPopstate")}
this.__handleSpaPopstate = handleSpaPopstate;
}).call(this);`,
  sandbox
);

// Case A: Non-history overlays (uberAgent + refactorAudit) open above projectOverview.
state.uberAgent.open = true;
refAuditUi.modalOpen = true;
state.projectModalOpen = true;
sandbox.__handleSpaPopstate({ state: {} });
assert.strictEqual(state.projectModalOpen, false, "projectOverview must close");
assert.strictEqual(closed.at(-1)[0], "projectOverview");
assert.strictEqual(closed.at(-1)[1].fromPopstate, true);
state.uberAgent.open = false;
refAuditUi.modalOpen = false;

// Case B: Higher-z overlay (boardLightbox) open with absent close handler falls through.
state.boardLightbox.open = true;
state.projectModalOpen = true;
sandbox.__handleSpaPopstate({ state: {} });
assert.strictEqual(state.projectModalOpen, false, "Missing close handler must not swallow Back");
assert.strictEqual(closed.at(-1)[0], "projectOverview");
state.boardLightbox.open = false;

// Case C: infoGuide open while handleInfoGuidePopstate is undefined -> historyKey fallback.
infoGuideUi.open = true;
sandbox.__handleSpaPopstate({ state: {} });
assert.strictEqual(infoGuideUi.open, false, "infoGuide must close via historyKey fallback");
assert.strictEqual(closed.at(-1)[0], "infoGuide");
assert.strictEqual(closed.at(-1)[1].fromPopstate, true);

// Case D: infoGuide open with __hqInfoGuideModal still active in evState -> underlying closes.
sandbox.handleInfoGuidePopstate = function (evState) {
  if (!evState.__hqInfoGuideModal) {
    sandbox.closeInfoGuideModal({ restoreFocus: true, fromPopstate: true });
    return true;
  }
  return false;
};
infoGuideUi.open = true;
state.infoGuideModalOpen = true;
state.projectModalOpen = true;
sandbox.__handleSpaPopstate({ state: { __hqInfoGuideModal: true } });
assert.strictEqual(infoGuideUi.open, true, "infoGuide must stay open when historyKey active");
assert.strictEqual(state.projectModalOpen, false, "Underlying projectOverview must close");

console.log("GODEL_POPSTATE_STACKING_OK");
"""
    _run_node_vm(script, "GODEL_POPSTATE_STACKING_OK")


def test_godel_uber_four_layer_escape_and_falsy_zero_ticket_id() -> None:
    """Probe 3: Uber 4-layer Escape unwind and falsy-but-non-null rerun confirm ticket ID."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const lockSrc = fs.readFileSync(process.argv[1], "utf8");
const navSrc = fs.readFileSync(process.argv[3], "utf8");

function makeClassList() {
  const set = new Set();
  return {
    contains(c) { return set.has(c); },
    toggle(c, force) { if (force) set.add(c); else set.delete(c); return Boolean(force); },
  };
}

const body = {
  classList: makeClassList(),
  tagName: "BODY",
  nodeType: 1,
  closest() { return null; },
};
const docEl = { classList: makeClassList() };
let refreshClicks = 0;
const calls = [];

const state = {
  isRefreshing: false,
  uberAgent: { open: true, lightboxOpen: true, sessionsOpen: true, resetConfirmOpen: true },
  bossRerunDoneConfirmTicketId: 0,
};

const sandbox = {
  state,
  els: { refreshBtn: { disabled: false, click() { refreshClicks += 1; } } },
  document: {
    body,
    documentElement: docEl,
    activeElement: body,
    querySelectorAll() { return []; },
  },
  window: { history: {} },
  hideDarkTooltip() {},
  closeUberLightbox(opts) {
    state.uberAgent.lightboxOpen = false;
    calls.push(["lightbox", opts]);
  },
  closeUberSessionsSheet(opts) {
    state.uberAgent.sessionsOpen = false;
    calls.push(["sessions", opts]);
  },
  setUberResetConfirmOpen(val, opts) {
    state.uberAgent.resetConfirmOpen = val;
    calls.push(["resetConfirm", val, opts]);
  },
  closeUberAgentDrawer(opts) {
    state.uberAgent.open = false;
    calls.push(["drawer", opts]);
  },
  closeBossRerunDoneConfirm(opts) {
    state.bossRerunDoneConfirmTicketId = null;
    calls.push(["rerunConfirm", opts]);
  },
};

const extractFn = (src, name) => {
  const m = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m").exec(src);
  if (!m) throw new Error(`Missing ${name}`);
  return m[0].trim();
};

vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${lockSrc}
${extractFn(navSrc, "isEditableElement")}
${extractFn(navSrc, "handleGlobalKeydown")}
this.__api = { syncModalBodyScrollLock, handleGlobalKeydown };
}).call(this);`,
  sandbox
);

// 4-layer Uber unwind: lightbox -> sessions -> resetConfirm(false, opts) -> drawer
sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(calls.at(-1)[0], "lightbox");
sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(calls.at(-1)[0], "sessions");
sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(calls.at(-1)[0], "resetConfirm");
assert.strictEqual(calls.at(-1)[1], false);
assert.strictEqual(calls.at(-1)[2].restoreFocus, true);
sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(calls.at(-1)[0], "drawer");

// Falsy non-null ticketId (0 and "") must still close via Escape without blocking 'r'.
for (const falsyVal of [0, ""]) {
  state.bossRerunDoneConfirmTicketId = falsyVal;
  sandbox.__api.syncModalBodyScrollLock();
  assert.strictEqual(body.classList.contains("is-modal-open"), false);
  const before = refreshClicks;
  sandbox.__api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });
  assert.strictEqual(refreshClicks, before + 1);
  sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
  assert.strictEqual(state.bossRerunDoneConfirmTicketId, null);
  assert.strictEqual(calls.at(-1)[0], "rerunConfirm");
}

console.log("GODEL_UBER_AND_ZERO_ID_OK");
"""
    _run_node_vm(script, "GODEL_UBER_AND_ZERO_ID_OK")


def test_godel_null_state_resilience_and_dom_backdrop_fallback() -> None:
    """Probe 4: Null/throwing state never crashes consumers; DOM backdrop fallback still locks."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const lockSrc = fs.readFileSync(process.argv[1], "utf8");
const spaSrc = fs.readFileSync(process.argv[2], "utf8");
const navSrc = fs.readFileSync(process.argv[3], "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    contains(c) { return set.has(c); },
    toggle(c, force) { if (force) set.add(c); else set.delete(c); return Boolean(force); },
  };
}

const body = {
  classList: makeClassList(),
  tagName: "BODY",
  nodeType: 1,
  closest() { return null; },
};
const docEl = { classList: makeClassList() };
let backdrops = [];

const sandbox = {
  state: null,
  els: { refreshBtn: { disabled: true, click() {} } },
  document: {
    body,
    documentElement: docEl,
    activeElement: body,
    querySelectorAll() { return backdrops; },
  },
  window: { location: { hash: "" }, history: {} },
  hideDarkTooltip() {},
  parseHashRoute() { return { tab: "overview", ticketKey: null }; },
  isMobileBossViewport() { return false; },
  setActiveTab() {},
};

const extractFn = (src, name) => {
  const m = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m").exec(src);
  if (!m) throw new Error(`Missing ${name}`);
  return m[0].trim();
};

vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${lockSrc}
${extractFn(spaSrc, "handleSpaPopstate")}
${extractFn(navSrc, "isEditableElement")}
${extractFn(navSrc, "handleGlobalKeydown")}
this.__api = { syncModalBodyScrollLock, handleSpaPopstate, handleGlobalKeydown };
}).call(this);`,
  sandbox
);

// Null state must never throw on scroll-lock, Escape, or 'r'.
sandbox.__api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), false);
sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
sandbox.__api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });

// Minimal empty state with a throwing getter must not crash popstate or registry iteration.
const hostileState = {
  get boardLightbox() { throw new Error("boom"); },
};
sandbox.state = hostileState;
sandbox.__api.syncModalBodyScrollLock();
sandbox.__api.handleGlobalKeydown({ key: "Escape", target: body });
sandbox.__api.handleSpaPopstate({ state: null });
sandbox.state = null;

// Visible DOM backdrop still locks scroll even when state is null and all JS flags are false.
backdrops = [{ hidden: false, classList: makeClassList([]) }];
sandbox.__api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), true);
assert.strictEqual(docEl.classList.contains("is-modal-open"), true);

// Hidden DOM backdrop releases scroll lock.
backdrops = [{ hidden: false, classList: makeClassList(["hidden"]) }];
sandbox.__api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), false);

console.log("GODEL_NULL_AND_DOM_FALLBACK_OK");
"""
    _run_node_vm(script, "GODEL_NULL_AND_DOM_FALLBACK_OK")
