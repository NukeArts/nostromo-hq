"""Regression tests for TKT-0333 shared modal overlay registry refactor."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.conftest import find_node_binary

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "src" / "nostromo_hq" / "static" / "js"


def test_modal_overlay_registry_single_source_of_truth_structure() -> None:
    """Verify scroll-lock, popstate, and global keydown share getRegisteredModalOverlays()."""
    lock_src = (JS_DIR / "modal-scroll-lock.js").read_text(encoding="utf-8")
    spa_src = (JS_DIR / "theme-and-lightbox.js").read_text(encoding="utf-8")
    nav_src = (JS_DIR / "navigation-and-refresh.js").read_text(encoding="utf-8")

    assert "function getRegisteredModalOverlays()" in lock_src
    assert "getRegisteredModalOverlays()" in lock_src.split("function syncModalBodyScrollLock()")[1]
    assert "getRegisteredModalOverlays()" in spa_src.split("function handleSpaPopstate(")[1]
    assert "getRegisteredModalOverlays()" in nav_src.split("function handleGlobalKeydown(")[1]

    # handleSpaPopstate no longer has a one-off handleInfoGuidePopstate branch outside the registry.
    popstate_body = spa_src.split("function handleSpaPopstate(")[1].split("function ")[0]
    assert "handleInfoGuidePopstate" not in popstate_body

    # handleGlobalKeydown delegates Escape and 'r' shortcut modal guards to the shared registry.
    keydown_body = nav_src.split("function handleGlobalKeydown(")[1].split(
        "let modalWindowsInitialized"
    )[0]
    for legacy_flag in (
        "state.projectModalOpen",
        "state.bossDialogueModalOpen",
        "state.metricsReportModalOpen",
        "state.archivedProjectsModalOpen",
        "state.dependenciesModalOpen",
        "state.usageQuotasModalOpen",
        "state.infoGuideModalOpen",
        "secAuditUi",
        "refAuditUi",
    ):
        assert legacy_flag not in keydown_body, (
            f"handleGlobalKeydown should delegate {legacy_flag} to getRegisteredModalOverlays()"
        )


def test_modal_overlay_registry_vm_drift_fix_priority_and_tdz_safety() -> None:
    """Verify live 'r' shortcut drift fix, Escape z-order, popstate routing, and TDZ safety."""
    node_bin = find_node_binary()
    assert node_bin is not None, "Expected Node.js for VM behavioral verification"

    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const lockSrc = fs.readFileSync(process.argv[1], "utf8");
const spaSrc = fs.readFileSync(process.argv[2], "utf8");
const navSrc = fs.readFileSync(process.argv[3], "utf8");

function makeClassList() {
  const set = new Set();
  return {
    add(c) { set.add(c); },
    remove(c) { set.delete(c); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
  };
}

// 1. TDZ safety: initModalScrollLock runs before later const bindings are initialized.
{
  const body = { classList: makeClassList() };
  const docEl = { classList: makeClassList() };
  const tdzSandbox = {
    document: { body, documentElement: docEl, querySelectorAll() { return []; } },
    window: { history: {} },
  };
  vm.createContext(tdzSandbox);
  vm.runInContext(
    `(function () {
${lockSrc}
const state = { overviewInspectModalOpen: false };
const reportModalUi = { open: false };
const secAuditUi = { modalOpen: false };
const refAuditUi = { modalOpen: false };
const depsUi = { open: false };
const usageQuotasUi = { open: false };
const infoGuideUi = { open: false };
this.__count = getRegisteredModalOverlays().length;
}).call(this);`,
    tdzSandbox
  );
  assert(tdzSandbox.__count >= 15, "Expected all registered overlays");
  assert.strictEqual(body.classList.contains("is-modal-open"), false);
}

// 2. Full registry behavioral verification across scroll-lock, Escape, 'r' shortcut, and popstate.
const body = {
  classList: makeClassList(),
  tagName: "BODY",
  nodeType: 1,
  closest() { return null; },
};
const docEl = { classList: makeClassList(), setAttribute() {}, dataset: {} };
let refreshClicks = 0;
const calls = [];

const state = {
  ignoringOverlayPopstate: false,
  isRefreshing: false,
  boardLightbox: { open: false },
  uberAgent: { open: false, lightboxOpen: false, sessionsOpen: false, resetConfirmOpen: false },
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
  bossMobileView: "list",
  activeTab: "overview",
};
const reportModalUi = { open: false };
const infoGuideUi = { open: false, mobileView: "list" };

const sandbox = {
  state,
  reportModalUi,
  infoGuideUi,
  els: {
    refreshBtn: { disabled: false, click() { refreshClicks += 1; } },
  },
  document: {
    body,
    documentElement: docEl,
    activeElement: body,
    querySelectorAll() { return []; },
  },
  window: { location: { hash: "" }, history: {} },
  localStorage: { getItem() { return null; }, setItem() {} },
  hideDarkTooltip() {},
  parseHashRoute() { return { tab: "overview", ticketKey: null }; },
  isMobileBossViewport() { return false; },
  setActiveTab(tab) { calls.push(["setActiveTab", tab]); },
  closeReportModal(fromPopstate) {
    reportModalUi.open = false;
    calls.push(["reportModal", fromPopstate]);
  },
  closeOverviewInspectModal(opts) {
    state.overviewInspectModalOpen = false;
    calls.push(["overviewInspect", opts]);
  },
  closeInfoGuideModal(opts) {
    infoGuideUi.open = false;
    state.infoGuideModalOpen = false;
    calls.push(["infoGuide", opts]);
  },
  handleInfoGuidePopstate(evState) {
    if (!infoGuideUi.open && !state.infoGuideModalOpen) return false;
    if (!evState.__hqInfoGuideModal) {
      sandbox.closeInfoGuideModal({ restoreFocus: true, fromPopstate: true });
      return true;
    }
    if (infoGuideUi.mobileView === "reader" && !evState.__hqInfoGuideMobileReader) {
      infoGuideUi.mobileView = "list";
      calls.push(["infoGuideMobileList", true]);
      return true;
    }
    return false;
  },
  closeUberSessionsSheet(opts) {
    state.uberAgent.sessionsOpen = false;
    calls.push(["uberSessions", opts]);
  },
  closeUberAgentDrawer(opts) {
    state.uberAgent.open = false;
    calls.push(["uberDrawer", opts]);
  },
  closeProjectOverviewModal(opts) {
    state.projectModalOpen = false;
    calls.push(["projectOverview", opts]);
  },
};

const extractFn = (src, name) => {
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(src);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
};

vm.createContext(sandbox);
vm.runInContext(
  `(function () {
${lockSrc}
${extractFn(spaSrc, "handleSpaPopstate")}
${extractFn(navSrc, "isEditableElement")}
${extractFn(navSrc, "handleGlobalKeydown")}
this.__api = {
  getRegisteredModalOverlays,
  syncModalBodyScrollLock,
  handleSpaPopstate,
  handleGlobalKeydown,
};
}).call(this);`,
  sandbox
);

const api = sandbox.__api;

// Unique descriptor IDs
const ids = api.getRegisteredModalOverlays().map((o) => o.id);
assert.strictEqual(new Set(ids).size, ids.length, "Overlay IDs must be unique");

// Baseline: 'r' triggers refresh when no modal is open
api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });
assert.strictEqual(refreshClicks, 1);

// Drift fix #1: overviewInspectModalOpen blocks 'r', locks scroll, closes on Escape & popstate
state.overviewInspectModalOpen = true;
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), true);
assert.strictEqual(docEl.classList.contains("is-modal-open"), true);
api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });
assert.strictEqual(refreshClicks, 1, "'r' must be suppressed while overviewInspectModalOpen");
api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(state.overviewInspectModalOpen, false);
assert.strictEqual(calls.at(-1)[0], "overviewInspect");

// Drift fix #2: reportModalUi.open blocks 'r', locks scroll, closes on Esc & popstate
reportModalUi.open = true;
state.projectModalOpen = true;
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), true);
api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });
assert.strictEqual(refreshClicks, 1, "'r' must be suppressed while reportModalUi.open");
// Escape closes reportModal first (z-order), leaving projectOverview open
api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(reportModalUi.open, false);
assert.strictEqual(state.projectModalOpen, true);
assert.deepStrictEqual(calls.at(-1), ["reportModal", false]);
// Popstate closes reportModal with fromPopstate=true
reportModalUi.open = true;
api.handleSpaPopstate({ state: {} });
assert.strictEqual(reportModalUi.open, false);
assert.deepStrictEqual(calls.at(-1), ["reportModal", true]);
state.projectModalOpen = false;

// Info Guide popstate folded into registry: mobile reader -> list, then modal close
infoGuideUi.open = true;
state.infoGuideModalOpen = true;
infoGuideUi.mobileView = "reader";
api.handleSpaPopstate({ state: { __hqInfoGuideModal: true } });
assert.strictEqual(infoGuideUi.open, true);
assert.strictEqual(infoGuideUi.mobileView, "list");
assert.deepStrictEqual(calls.at(-1), ["infoGuideMobileList", true]);
api.handleSpaPopstate({ state: {} });
assert.strictEqual(infoGuideUi.open, false);
assert.strictEqual(calls.at(-1)[0], "infoGuide");
assert.strictEqual(calls.at(-1)[1].fromPopstate, true);

// Uber Agent nested Escape order: sessions sheet closes before drawer
state.uberAgent.open = true;
state.uberAgent.sessionsOpen = true;
api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(state.uberAgent.sessionsOpen, false);
assert.strictEqual(state.uberAgent.open, true);
assert.strictEqual(calls.at(-1)[0], "uberSessions");
api.handleGlobalKeydown({ key: "Escape", target: body });
assert.strictEqual(state.uberAgent.open, false);
assert.strictEqual(calls.at(-1)[0], "uberDrawer");

// All modals closed: scroll lock released and 'r' works again
api.syncModalBodyScrollLock();
assert.strictEqual(body.classList.contains("is-modal-open"), false);
assert.strictEqual(docEl.classList.contains("is-modal-open"), false);
api.handleGlobalKeydown({ key: "r", target: body, preventDefault() {} });
assert.strictEqual(refreshClicks, 2);

console.log("MODAL_OVERLAY_REGISTRY_OK");
"""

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
        f"Node VM check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "MODAL_OVERLAY_REGISTRY_OK" in proc.stdout
