"""Regression coverage for frontend stage states and Back navigation."""

from pathlib import Path

from tests._test_helpers import run_node_js

JS_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "js"


def test_crew_pipeline_keeps_stage_specific_labels_and_verify_precedence() -> None:
    run_node_js(
        """
const { strict: assert } = require("node:assert");
const fs = require("node:fs");
const vm = require("node:vm");
const context = { isResearchRun: (run) => Boolean(run.research) };
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

function steps(run) {
  return JSON.parse(JSON.stringify(context.computeCrewPipelineSteps(run)));
}
function labels(run) {
  return steps(run).map(({ key, state, sub }) => [key, state, sub]);
}

const qa = { step: "verify", role: "qa", cycle: 2, status: "running" };
const ui = { ...qa, role: "ui-grader" };
const oldFailure = { ...qa, cycle: 1, status: "failed" };
assert.deepEqual(labels({
  status: "running",
  stage_history: [
    { step: "boss", status: "completed" },
    { step: "dev", status: "failed", exit_code: 0 },
    qa, ui, oldFailure,
    { step: "ship", status: "running" },
  ],
}), [
  ["boss", "passed", "Done"],
  ["design", "skipped", "Skipped"],
  ["dev", "failed", "Exit 0"],
  ["verify", "active", "QA+UI · C2"],
  ["ship", "active", "Ship"],
]);

const completed = { ...qa, status: "completed" };
for (const [runStatus, expectedState, expectedLabel] of [
  ["failed", "failed", "C2 fail"],
  ["running", "active", "C2…"],
  ["succeeded", "passed", "C2 pass"],
]) {
  const verify = steps({ status: runStatus, stage_history: [completed, oldFailure] })
    .find((step) => step.key === "verify");
  assert.equal(verify.state, expectedState);
  assert.equal(verify.sub, expectedLabel);
  assert.deepEqual(verify.entries, [completed]);
}

assert.deepEqual(labels({
  research: true,
  status: "failed",
  exit_code: 7,
  stage_history: [{ step: "boss", status: "completed" }],
}), [
  ["research", "failed", "Exit 7"],
  ["report", "skipped", "Skipped"],
]);
""",
        args=(str(JS_DIR / "crew-pipeline.js"),),
    )


def test_browser_back_closes_overlays_before_routing_to_mobile_boss_list() -> None:
    run_node_js(
        """
const { strict: assert } = require("node:assert");
const fs = require("node:fs");
const vm = require("node:vm");
const calls = [];
const listeners = {};
const state = {
  ignoringOverlayPopstate: true,
  designStudio: { open: true },
  usageQuotasModalOpen: true,
  dependenciesModalOpen: true,
  bossMobileView: "detail",
};
const context = {
  state,
  els: {},
  document: {},
  window: { addEventListener: (type, handler) => { listeners[type] = handler; } },
  parseHashRoute: () => ({ tab: "boss", ticketKey: "" }),
  isMobileBossViewport: () => true,
  setBossMobileView: (view, options) => calls.push({ view, ...options }),
  closeDesignStudioModal: (options) => {
    state.designStudio.open = false;
    calls.push({ overlay: "design", ...options });
  },
  closeDependenciesModal: (options) => {
    state.dependenciesModalOpen = false;
    calls.push({ overlay: "dependencies", ...options });
  },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`
  applyHqTheme = () => {};
  applyHqTextSize = () => {};
  readSavedHqTheme = () => {};
  readSavedHqTextSize = () => {};
  bindThemeTextSizeAndLightboxEvents();
`, context);

listeners.popstate({ state: {} });
assert.equal(state.ignoringOverlayPopstate, false);
assert.deepEqual(calls, []);

listeners.popstate({ state: { __hqDesignStudioModal: true } });
listeners.popstate({ state: {} });
listeners.popstate({ state: {} });
assert.deepEqual(calls, [
  { overlay: "dependencies", restoreFocus: true, fromPopstate: true },
  { overlay: "design", restoreFocus: true, fromPopstate: true },
  { view: "list", restoreScroll: true, focusReturn: true, fromPopstate: true },
]);
""",
        args=(
            str(JS_DIR / "theme-and-lightbox.js"),
            str(JS_DIR / "modal-scroll-lock.js"),
        ),
    )
