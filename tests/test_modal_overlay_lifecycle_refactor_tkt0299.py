"""Regression tests for TKT-0299: unified modal overlay lifecycle, focus trap & scroll-lock."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static" / "js"


def test_global_popstate_listeners_consolidated_and_shared_helpers_used() -> None:
    """Only handleSpaPopstate and handleUberAgentPopstate register global popstate listeners."""
    popstate_files: list[str] = []
    for path in sorted(JS_DIR.rglob("*.js")):
        src = path.read_text(encoding="utf-8")
        if re.search(r'addEventListener\(\s*["\']popstate["\']', src):
            popstate_files.append(path.relative_to(JS_DIR).as_posix())

    assert popstate_files == ["theme-and-lightbox.js", "uber-agent-drawer.js"]

    lock_src = (JS_DIR / "modal-scroll-lock.js").read_text(encoding="utf-8")
    assert "const MODAL_BACKDROP_SELECTOR =" in lock_src
    assert ".report-modal-backdrop" in lock_src
    assert lock_src.count(".project-modal-backdrop") == 1
    assert "MODAL_BACKDROP_SELECTOR" in lock_src.split("function initModalScrollLock")[1]
    assert "state.overviewInspectModalOpen" in lock_src
    assert "reportModalUi.open" in lock_src
    assert "function trapModalTabFocus(" in lock_src
    assert "function pushModalHistoryEntry(" in lock_src
    assert "function popModalHistoryEntry(" in lock_src

    for rel in ("overview-inspect-modal.js", "report-modal.js"):
        src = (JS_DIR / rel).read_text(encoding="utf-8")
        assert "trapModalTabFocus(" in src, rel
        assert "pushModalHistoryEntry(" in src, rel
        assert "popModalHistoryEntry(" in src, rel

    dialogue_src = (JS_DIR / "boss-dialogue-triage.js").read_text(encoding="utf-8")
    assert 'pushModalHistoryEntry("__bossDialogueModal")' in dialogue_src
    assert 'popModalHistoryEntry("__bossDialogueModal"' in dialogue_src
    assert "bossDialogueModalIgnoringPopstate" not in dialogue_src

    state_src = (JS_DIR / "state.js").read_text(encoding="utf-8")
    assert "bossDialogueModalIgnoringPopstate" not in state_src

    spa_src = (JS_DIR / "theme-and-lightbox.js").read_text(encoding="utf-8")
    assert "getRegisteredModalOverlays()" in spa_src
    for key in ('"reportModal"', '"__hqOverviewInspect"', '"__bossDialogueModal"'):
        assert key in lock_src


def test_modal_overlay_helpers_vm_behavior() -> None:
    """Verify scroll-lock fallback, Tab focus-trap, and coordinated history popstate in Node VM."""
    node_bin = find_node_binary()
    assert node_bin is not None, "Expected Node.js for VM behavioral verification"

    lock_js_path = JS_DIR / "modal-scroll-lock.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) { set.add(c); return true; }
      set.delete(c); return false;
    },
  };
}

const reportBackdrop = {
  classList: makeClassList(["report-modal-backdrop", "hidden"]),
  hidden: false,
};
const body = { classList: makeClassList() };
const documentElement = { classList: makeClassList() };
let observedSelector = null;
const observedTargets = [];
const observerCallbacks = [];

class FakeMutationObserver {
  constructor(cb) { observerCallbacks.push(cb); }
  observe(target) { observedTargets.push(target); }
}

const historyStack = [{ tab: "overview" }];
let backCalls = 0;
let replaceCalls = 0;

const windowMock = {
  history: {
    get state() { return historyStack[historyStack.length - 1]; },
    pushState(st) { historyStack.push(st); },
    replaceState(st) {
      replaceCalls += 1;
      historyStack[historyStack.length - 1] = st;
    },
    back() {
      backCalls += 1;
      if (historyStack.length > 1) historyStack.pop();
    },
  },
};

const state = {
  projectModalOpen: false,
  bossDialogueModalOpen: false,
  metricsReportModalOpen: false,
  archivedProjectsModalOpen: false,
  overviewInspectModalOpen: false,
  dependenciesModalOpen: false,
  usageQuotasModalOpen: false,
  designStudio: { open: false },
  boardLightbox: { open: false },
  uberAgent: { lightboxOpen: false },
  ignoringOverlayPopstate: false,
};

const documentMock = {
  body,
  documentElement,
  activeElement: null,
  querySelectorAll(sel) {
    observedSelector = sel;
    return [reportBackdrop];
  },
};

const sandbox = {
  document: documentMock,
  window: windowMock,
  MutationObserver: FakeMutationObserver,
  state,
};

const src = fs.readFileSync(process.argv[1], "utf8");
vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${src}
const reportModalUi = { open: false };
this.__api = {
  MODAL_BACKDROP_SELECTOR,
  MODAL_FOCUSABLE_SELECTOR,
  syncModalBodyScrollLock,
  trapModalTabFocus,
  pushModalHistoryEntry,
  popModalHistoryEntry,
  reportModalUi,
};
}).call(this);`,
  sandbox
);

const api = sandbox.__api;

// 1. Shared backdrop selector includes .report-modal-backdrop and MutationObserver watches it
assert.ok(observedSelector.includes(".report-modal-backdrop"));
assert.strictEqual(observedTargets.length, 1);
assert.strictEqual(body.classList.contains("is-modal-open"), false);

reportBackdrop.classList.remove("hidden");
observerCallbacks[0]();
assert.strictEqual(body.classList.contains("is-modal-open"), true);
reportBackdrop.classList.add("hidden");
observerCallbacks[0]();
assert.strictEqual(body.classList.contains("is-modal-open"), false);

// 2. Fallback flags include overviewInspectModalOpen and reportModalUi.open
state.overviewInspectModalOpen = true;
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), true);
state.overviewInspectModalOpen = false;
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), false);

api.reportModalUi.open = true;
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), true);
api.reportModalUi.open = false;
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), false);

// 3. trapModalTabFocus wraps forward/backward and handles fallbackEl
let focused = null;
function makeNode(id, { disabled = false, hidden = false } = {}) {
  return { id, disabled, hidden, focus() { focused = id; documentMock.activeElement = this; } };
}
const inputEl = makeNode("search");
const disabledBtn = makeNode("disabled", { disabled: true });
const closeBtn = makeNode("close");
const dialogEl = makeNode("dialog");
const container = {
  querySelectorAll(sel) {
    assert.strictEqual(sel, api.MODAL_FOCUSABLE_SELECTOR);
    assert.ok(sel.includes("input") && sel.includes("select") && sel.includes("textarea"));
    return [inputEl, disabledBtn, closeBtn];
  },
  contains(node) {
    return node === inputEl || node === closeBtn || node === dialogEl;
  },
};

function makeTabEvent(shiftKey) {
  let prevented = false;
  return {
    key: "Tab",
    shiftKey,
    preventDefault() { prevented = true; },
    get prevented() { return prevented; },
  };
}

// Forward Tab on last -> wraps to first
documentMock.activeElement = closeBtn;
let ev = makeTabEvent(false);
assert.strictEqual(api.trapModalTabFocus(container, ev), true);
assert.strictEqual(ev.prevented, true);
assert.strictEqual(focused, "search");

// Shift+Tab on first -> wraps to last
documentMock.activeElement = inputEl;
ev = makeTabEvent(true);
assert.strictEqual(api.trapModalTabFocus(container, ev), true);
assert.strictEqual(ev.prevented, true);
assert.strictEqual(focused, "close");

// Shift+Tab on fallbackEl -> focuses last
documentMock.activeElement = dialogEl;
ev = makeTabEvent(true);
assert.strictEqual(api.trapModalTabFocus(container, ev, { fallbackEl: dialogEl }), true);
assert.strictEqual(ev.prevented, true);
assert.strictEqual(focused, "close");

// Empty focusables with fallbackEl -> focuses fallbackEl
const emptyContainer = { querySelectorAll() { return []; }, contains() { return false; } };
ev = makeTabEvent(false);
assert.strictEqual(api.trapModalTabFocus(emptyContainer, ev, { fallbackEl: dialogEl }), true);
assert.strictEqual(ev.prevented, true);
assert.strictEqual(focused, "dialog");

// 4. pushModalHistoryEntry & popModalHistoryEntry coordinate ignoringOverlayPopstate
assert.strictEqual(api.pushModalHistoryEntry("reportModal"), true);
assert.deepEqual(windowMock.history.state, { tab: "overview", reportModal: true });

// Programmatic close -> sets ignoringOverlayPopstate and calls history.back()
assert.strictEqual(api.popModalHistoryEntry("reportModal", { fromPopstate: false }), true);
assert.strictEqual(state.ignoringOverlayPopstate, true);
assert.strictEqual(backCalls, 1);
assert.deepEqual(windowMock.history.state, { tab: "overview" });

// Popstate-driven close -> does NOT call history.back() or set ignoringOverlayPopstate
state.ignoringOverlayPopstate = false;
assert.strictEqual(api.popModalHistoryEntry("reportModal", { fromPopstate: true }), false);
assert.strictEqual(state.ignoringOverlayPopstate, false);
assert.strictEqual(backCalls, 1);

// preserveNavigation -> strips flag with replaceState without calling history.back()
assert.strictEqual(api.pushModalHistoryEntry("__bossDialogueModal"), true);
assert.strictEqual(
  api.popModalHistoryEntry("__bossDialogueModal", {
    fromPopstate: false,
    preserveNavigation: true,
  }),
  true
);
assert.strictEqual(backCalls, 1);
assert.strictEqual(replaceCalls, 1);
assert.deepEqual(windowMock.history.state, { tab: "overview" });

console.log("MODAL_OVERLAY_HELPERS_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(lock_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "MODAL_OVERLAY_HELPERS_OK" in proc.stdout


def test_handle_spa_popstate_routes_report_overview_and_boss_dialogue_modals() -> None:
    """Verify handleSpaPopstate closes refactored modals on Back and honors suppression."""
    node_bin = find_node_binary()
    assert node_bin is not None, "Expected Node.js for VM behavioral verification"

    spa_js_path = JS_DIR / "theme-and-lightbox.js"
    lock_js_path = JS_DIR / "modal-scroll-lock.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const closedCalls = [];
const state = {
  ignoringOverlayPopstate: false,
  boardLightbox: { open: false },
  overviewInspectModalOpen: false,
  bossDialogueModalOpen: false,
  designStudio: { open: false },
  usageQuotasModalOpen: false,
  dependenciesModalOpen: false,
  metricsReportModalOpen: false,
  archivedProjectsModalOpen: false,
  projectModalOpen: false,
  uberAgent: { open: false },
  bossMobileView: "list",
  activeTab: "overview",
};
const reportModalUi = { open: false };

const sandbox = {
  state,
  reportModalUi,
  els: {},
  document: { documentElement: { setAttribute() {}, dataset: {} } },
  window: { location: { hash: "" } },
  localStorage: { getItem() { return null; }, setItem() {} },
  closeBoardScreenshotLightbox(opts) { closedCalls.push(["lightbox", opts]); },
  closeReportModal(fromPopstate) {
    reportModalUi.open = false;
    closedCalls.push(["reportModal", fromPopstate]);
  },
  closeOverviewInspectModal(opts) {
    state.overviewInspectModalOpen = false;
    closedCalls.push(["overviewInspect", opts]);
  },
  closeBossDialogueModal(opts) {
    state.bossDialogueModalOpen = false;
    closedCalls.push(["bossDialogue", opts]);
  },
  closeDesignStudioModal(opts) { closedCalls.push(["designStudio", opts]); },
  closeMetricsReportModal(opts) { closedCalls.push(["metricsReport", opts]); },
  closeArchivedProjectsModal(opts) { closedCalls.push(["archivedProjects", opts]); },
  closeProjectOverviewModal(opts) { closedCalls.push(["projectOverview", opts]); },
  parseHashRoute() { return { tab: "overview", ticketKey: null }; },
  isMobileBossViewport() { return false; },
  setActiveTab(tab) { closedCalls.push(["setActiveTab", tab]); },
};

const lockSrc = fs.readFileSync(process.argv[2], "utf8");
const src = fs.readFileSync(process.argv[1], "utf8");
vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${lockSrc}
${src}
this.__handleSpaPopstate = handleSpaPopstate;
}).call(this);`,
  sandbox
);

const handleSpaPopstate = sandbox.__handleSpaPopstate;

// 1. Suppressed popstate (from programmatic history.back()) is absorbed without closing anything
state.ignoringOverlayPopstate = true;
reportModalUi.open = true;
handleSpaPopstate({ state: {} });
assert.strictEqual(state.ignoringOverlayPopstate, false);
assert.strictEqual(reportModalUi.open, true);
assert.strictEqual(closedCalls.length, 0);

// 2. Browser Back closes Report Modal when reportModal flag is absent from event.state
handleSpaPopstate({ state: {} });
assert.strictEqual(reportModalUi.open, false);
assert.deepEqual(closedCalls[0], ["reportModal", true]);

// 3. Browser Back closes Overview Inspect Modal when __hqOverviewInspect flag is absent
state.overviewInspectModalOpen = true;
handleSpaPopstate({ state: {} });
assert.strictEqual(state.overviewInspectModalOpen, false);
assert.strictEqual(closedCalls[1][0], "overviewInspect");
assert.strictEqual(closedCalls[1][1].fromPopstate, true);

// 4. Browser Back closes Boss Dialogue Modal when __bossDialogueModal flag is absent
state.bossDialogueModalOpen = true;
handleSpaPopstate({ state: {} });
assert.strictEqual(state.bossDialogueModalOpen, false);
assert.strictEqual(closedCalls[2][0], "bossDialogue");
assert.strictEqual(closedCalls[2][1].fromPopstate, true);

console.log("SPA_POPSTATE_ROUTING_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(spa_js_path), str(lock_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "SPA_POPSTATE_ROUTING_OK" in proc.stdout
