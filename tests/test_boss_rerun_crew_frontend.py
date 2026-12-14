"""Deterministic Node DOM interactive tests for TKT-0041 Rerun Crew UX."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import (
    BOSS_MOCK_DOM_JS_PATH,
    make_settings,
)
from tests._test_helpers import find_node_binary as _find_node_binary


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            make_settings(
                tmp_path,
                workspace_dir=tmp_path / "workspace",
                autopilot_state_dir=tmp_path / "autopilot-state",
            )
        )
    )


def test_node_dom_rerun_crew_inline_friction_done_confirm_and_async_races(
    tmp_path: Path,
) -> None:
    """AC-1..AC-3 & AC-5: Full interactive Rerun Crew, Dismiss, Done confirm, busy & async races."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    client = _make_client(tmp_path)
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[2], "utf8");


const { createBossMockDom } = require(process.argv[3]);
const {
  byId,
  register,
  tabButtons,
  documentMock,
  MockElement,
  MockClassList,
} = createBossMockDom({ autoCreateOnGetById: true });


const ticketsDb = {
  "1": {
    id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", type: "feature",
    status: "open", title: "Failed code ticket", description: "Desc 1", context: [],
  },
  "2": {
    id: 2, ticket_key: "TKT-0002", project: "research", type: "task",
    status: "open", title: "Failed research ticket", description: "Desc 2", context: [],
  },
  "3": {
    id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", type: "feature",
    status: "done", title: "Completed code ticket", description: "Desc 3", context: [],
  },
  "4": {
    id: 4, ticket_key: "TKT-0004", project: "nostromo-hq", type: "feature",
    status: "open", title: "Active fix loop ticket", description: "Desc 4",
    context: [
      {
        id: 41,
        role: "qa",
        kind: "qa_report",
        content: "Verdict: FAIL\nCycle: 1\nDEF-1: broken filter",
        created_at: "2026-12-12T10:05:00Z",
      },
    ],
  },
  "5": {
    id: 5, ticket_key: "TKT-0005", project: "nostromo-hq", type: "feature",
    status: "open", title: "Long merge conflict ticket", description: "Desc 5", context: [],
  },
  "6": {
    id: 6, ticket_key: "TKT-0006", project: "nostromo-hq", type: "feature",
    status: "open", title: "Ready open ticket", description: "Desc 6", context: [],
  },
  "7": {
    id: 7, ticket_key: "TKT-0007", project: "research", type: "task",
    status: "done", title: "Completed research ticket", description: "Desc 7", context: [],
  },
};

let currentDashboardCrewRuns = [
  {
    ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", status: "failed",
    pid: 1001, exit_code: 143,
    started_at: "2026-12-12T10:00:00Z", finished_at: "2026-12-12T10:02:00Z",
    current_stage: "DEV-C1", friction_summary: "Aborted: DEV-C1 exited with code 143",
    stage_history: [
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 143 },
    ],
  },
  {
    ticket_id: 2, ticket_key: "TKT-0002", project: "research", status: "failed",
    pid: 1002, exit_code: 1,
    started_at: "2026-12-12T10:01:00Z", finished_at: "2026-12-12T10:03:00Z",
    current_stage: "RESEARCH", friction_summary: "Aborted: RESEARCH exited with code 1",
    stage_history: [
      { stage: "RESEARCH", role: "boss", step: "boss", status: "failed", exit_code: 1 },
    ],
  },
  {
    ticket_id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", status: "succeeded",
    pid: 1003, exit_code: 0,
    started_at: "2026-12-12T09:00:00Z", finished_at: "2026-12-12T09:20:00Z",
    current_stage: "DONE", stage_history: [],
  },
  {
    ticket_id: 4, ticket_key: "TKT-0004", project: "nostromo-hq", status: "running",
    pid: 1004, crew_id: "Crew 1", ui_port: 18082, current_cycle: 2, max_cycles: 3,
    started_at: "2026-12-12T10:04:00Z", current_stage: "DEV-C2", active_roles: ["dev"],
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 -> Dev fixing",
    stage_history: [{ stage: "DEV-C2", role: "dev", step: "dev", cycle: 2, status: "running" }],
  },
  {
    ticket_id: 5, ticket_key: "TKT-0005", project: "nostromo-hq", status: "failed",
    pid: 1005, exit_code: 2,
    started_at: "2026-12-12T09:50:00Z", finished_at: "2026-12-12T09:55:00Z",
    current_stage: "MERGE-CONFLICT",
    failure_reason:
      "Non-tiny merge conflict against main in src/nostromo_hq/static/app.js and " +
      "src/nostromo_hq/static/styles.css while rebasing branch " +
      "feat/TKT-0005-long-conflict-description-exceeding-clamp-threshold-cleanly.",
    stage_history: [
      { stage: "BOSS-SHIP", role: "boss", step: "ship", status: "failed", exit_code: 2 },
    ],
  },
];

let postCrewController = null;
let dashboardFetchController = null;
const postCrewRequests = [];

function mkResp(ok, status, data) {
  return { ok, status, json: async () => data };
}

function makeDashboardPayload(runsOverride = null) {
  const runs = runsOverride || currentDashboardCrewRuns;
  return {
    generated_at: "2026-12-12T16:55:00+01:00",
    git_commit: "7c41ff5",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "test", total: Object.keys(ticketsDb).length,
      by_status: { open: 5, done: 2 }, projects: ["nostromo-hq", "research"],
      tickets: Object.values(ticketsDb),
    },
    crew: {
      status: "ok", error: null, max_concurrent_crews: 2,
      active_projects: runs.filter((r) => r.status === "running").map((r) => r.project),
      runs,
    },
    autopilot: {
      enabled: true,
      paused: false,
      timer_active: true,
      sweep_running: false,
      pause_file: "/tmp/p",
    },
  };
}

function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    if (dashboardFetchController) {
      const ctrl = dashboardFetchController;
      dashboardFetchController = null;
      return new Promise((resolve) => {
        ctrl.resolve = (runsOverride) =>
          resolve(mkResp(true, 200, makeDashboardPayload(runsOverride)));
      });
    }
    return Promise.resolve(mkResp(true, 200, makeDashboardPayload()));
  }
  const startMatch = u.match(/^\/api\/tickets\/([^/]+)\/start-crew$/);
  if (startMatch) {
    const tid = decodeURIComponent(startMatch[1]);
    const parsedBody = opts.body ? JSON.parse(opts.body) : {};
    postCrewRequests.push({ ticketId: tid, body: parsedBody });
    if (postCrewController) {
      const ctrl = postCrewController;
      postCrewController = null;
      return new Promise((resolve, reject) => {
        ctrl.resolve = resolve;
        ctrl.reject = reject;
      });
    }
    const tkt = ticketsDb[tid];
    return Promise.resolve(mkResp(true, 202, {
      ticket_id: tkt.id, ticket_key: tkt.ticket_key, project: tkt.project,
      status: "running", pid: 9000 + tkt.id, crew_id: "Crew 2",
      ui_port: tkt.project === "research" ? null : 18084,
      started_at: "2026-12-12T17:00:00Z",
      current_stage: tkt.project === "research" ? "RESEARCH" : "BOSS-PLAN",
      stage_history: [],
    }));
  }
  const detailMatch = u.match(/^\/api\/tickets\/([^/]+)$/);
  if (detailMatch) {
    const tid = decodeURIComponent(detailMatch[1]);
    return Promise.resolve(mkResp(true, 200, ticketsDb[tid]));
  }
  return Promise.resolve(mkResp(true, 200, {}));
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
    "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
    "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const instrumented = appJs.replace(
  bootTailRe,
  `setActiveTab("boss", { updateHash: false });
  bindEvents();
  globalThis.__hq = {
    state, els, selectBossTicket, refreshDashboard, renderCrewRuns, renderBossCrewControls,
  };
})();\n`
);

const sandbox = {
  window: {
    location: { hash: "#boss" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout,
    clearTimeout,
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    matchMedia() { return { matches: false }; },
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);

const flush = () => new Promise((r) => setTimeout(r, 0));

(async () => {
  const { state, els, selectBossTicket, refreshDashboard, renderCrewRuns } = sandbox.__hq;
  await refreshDashboard();
  await flush();
  assert.strictEqual(
    els.globalErrorBanner.classList.contains("hidden"),
    true,
    `Unexpected dashboard error: ${els.globalErrorBanner.textContent}`
  );

  // 1. AC-1 & AC-2: Failed non-research ticket (TKT-0001) -> Rerun Crew + inline CTA + Dismiss
  await selectBossTicket(1);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossStartCrewBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(els.bossStartCrewBtn.disabled, false);
  assert.strictEqual(els.bossRerunDoneWrap.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewFriction.classList.contains("is-danger"), true);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(els.bossCrewFrictionCta.classList.contains("hidden"), false);

  const frictionRerun1 = byId["boss-crew-friction-rerun-btn"];
  const frictionDismiss1 = byId["boss-crew-friction-dismiss-btn"];
  assert.ok(frictionRerun1 && frictionDismiss1, "Inline Rerun Crew and Dismiss must exist");
  assert.strictEqual(frictionRerun1.textContent, "Rerun Crew");
  assert.strictEqual(frictionRerun1.classList.contains("btn-primary"), false);
  assert.strictEqual(frictionRerun1.disabled, false);
  assert.strictEqual(frictionDismiss1.textContent, "Dismiss");

  // Dismiss hides banner across polls, keeps primary Rerun Crew enabled, isolates from Ticket 2
  frictionDismiss1.click();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(documentMock.activeElement, els.bossStartCrewBtn);

  // Background poll with same failed run MUST NOT resurrect dismissed banner
  await refreshDashboard();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");

  // Switching to failed research ticket (TKT-0002) -> shows its banner + Rerun Research
  await selectBossTicket(2);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Research");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(byId["boss-crew-friction-rerun-btn"].textContent, "Rerun Research");

  // Switching back to TKT-0001 -> still dismissed; then newer failed run resurrects banner!
  await selectBossTicket(1);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  currentDashboardCrewRuns = currentDashboardCrewRuns.map((r) =>
    r.ticket_id === 1
      ? {
          ...r,
          pid: 1999,
          finished_at: "2026-12-12T11:00:00Z",
          friction_summary: "Aborted: QA-C1 exited with code 1",
        }
      : r
  );
  await refreshDashboard();
  assert.strictEqual(
    els.bossCrewFriction.classList.contains("hidden"),
    false,
    "New failed run must resurface banner"
  );

  // 2. Ready open ticket (TKT-0006) -> Start Crew
  await selectBossTicket(6);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);

  // 3. Long MERGE-CONFLICT -> Show more in actions + Rerun/Dismiss in cta (no collision)
  await selectBossTicket(5);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossCrewFrictionActions.children.length, 1);
  assert.strictEqual(els.bossCrewFrictionActions.children[0].textContent, "Show more");
  assert.strictEqual(els.bossCrewFrictionCta.classList.contains("hidden"), false);
  assert.strictEqual(els.bossCrewFrictionCta.children.length, 2);

  // 4. Active Cycle 2+ Fix-Loop Spotlight (TKT-0004) -> NO Rerun Crew or Dismiss!
  await selectBossTicket(4);
  assert.strictEqual(els.bossCrewFriction.classList.contains("is-fix-loop-spotlight"), true);
  assert.strictEqual(els.bossCrewFrictionCta.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewFrictionCta.children.length, 0);
  const hasJumpBtn = els.bossCrewFrictionActions.children.some((c) =>
    c.classList.contains("crew-friction-jump-btn")
  );
  assert.ok(hasJumpBtn);

  // 5. Done ticket (TKT-0003) -> quiet Completed + Reopen + ghost Rerun -> inline confirm
  await selectBossTicket(3);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Completed");
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(els.bossReopenTicketBtn.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneWrap.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneBtn.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneBtn.disabled, false);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);

  // Open inline confirm -> focus lands on Cancel
  els.bossRerunDoneBtn.click();
  assert.strictEqual(els.bossRerunDoneBtn.classList.contains("hidden"), true);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), false);
  assert.strictEqual(documentMock.activeElement, els.bossRerunDoneCancelBtn);

  // Click Cancel -> closes and restores focus to Rerun
  els.bossRerunDoneCancelBtn.click();
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);
  assert.strictEqual(els.bossRerunDoneBtn.classList.contains("hidden"), false);
  assert.strictEqual(documentMock.activeElement, els.bossRerunDoneBtn);

  // Re-open -> Escape closes and restores focus to Rerun
  els.bossRerunDoneBtn.click();
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), false);
  documentMock.dispatchKeydown("Escape");
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);
  assert.strictEqual(documentMock.activeElement, els.bossRerunDoneBtn);

  // Re-open -> switch ticket closes confirm automatically
  els.bossRerunDoneBtn.click();
  assert.strictEqual(state.bossRerunDoneConfirmTicketId, "3");
  await selectBossTicket(1);
  assert.strictEqual(state.bossRerunDoneConfirmTicketId, null);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);

  const renderRuns = (runs, projects = ["nostromo-hq"]) =>
    renderCrewRuns({
      status: "ok",
      error: null,
      max_concurrent_crews: 2,
      active_projects: projects,
      runs,
    });

  // 6. All Crews Busy (2/2 live slots) -> synchronized disabled + custom data-tooltip
  const twoLiveRuns = [
    ...currentDashboardCrewRuns,
    {
      ticket_id: 99, ticket_key: "TKT-0099", project: "host-pulse", status: "running",
      pid: 9999, crew_id: "Crew 2", ui_port: 18084, started_at: "2026-12-12T10:10:00Z",
    },
  ];
  renderRuns(twoLiveRuns, ["nostromo-hq", "host-pulse"]);
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "All Crews Busy");
  const busyFrictionRerun = byId["boss-crew-friction-rerun-btn"];
  const busyFrictionDismiss = byId["boss-crew-friction-dismiss-btn"];
  assert.strictEqual(busyFrictionRerun.disabled, true);
  assert.ok(busyFrictionRerun.getAttribute("data-tooltip"), "Custom data-tooltip required");
  assert.strictEqual(busyFrictionRerun.getAttribute("title"), null);
  assert.strictEqual(busyFrictionDismiss.disabled, false, "Dismiss stays clickable when busy");

  // Done ticket while 2/2 busy -> Rerun ghost disabled with custom data-tooltip
  await selectBossTicket(3);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Completed");
  assert.strictEqual(els.bossRerunDoneBtn.disabled, true);
  assert.ok(els.bossRerunDoneBtn.getAttribute("data-tooltip"));
  assert.strictEqual(els.bossRerunDoneBtn.getAttribute("title"), null);

  // Restore 1/2 busy
  renderRuns(currentDashboardCrewRuns);

  // 7. Done ticket Confirm Rerun dispatches allow_done: true (code + research)
  els.bossCrewSkipUi.checked = true;
  els.bossRerunDoneBtn.click();
  els.bossRerunDoneConfirmBtn.click();
  await flush();
  const doneCodeReq = postCrewRequests[postCrewRequests.length - 1];
  assert.strictEqual(doneCodeReq.ticketId, "3");
  assert.deepStrictEqual(doneCodeReq.body, { skip_ui: true, allow_done: true });
  assert.strictEqual(els.bossRerunDoneWrap.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");

  // Restore slot before testing done research ticket
  renderRuns(currentDashboardCrewRuns);
  await selectBossTicket(7);
  els.bossRerunDoneBtn.click();
  els.bossRerunDoneConfirmBtn.click();
  await flush();
  const doneResReq = postCrewRequests[postCrewRequests.length - 1];
  assert.strictEqual(doneResReq.ticketId, "7");
  assert.deepStrictEqual(doneResReq.body, { allow_done: true });
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Research Running…");

  // 8. GÖDEL Races: Synchronous reset, double-click guard, mid-flight & stale polls
  renderRuns(currentDashboardCrewRuns);
  await selectBossTicket(1);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), false);

  // Start a dashboard poll BEFORE clicking Rerun (will resolve AFTER 202!)
  const preLaunchPollCtrl = {};
  dashboardFetchController = preLaunchPollCtrl;
  const preLaunchPollPromise = refreshDashboard();

  // Click inline Rerun Crew with held POST
  const postCtrl = {};
  postCrewController = postCtrl;
  const reqCountBefore = postCrewRequests.length;
  byId["boss-crew-friction-rerun-btn"].click();

  // Immediately (before POST settles): friction, stepper, notice cleared & button disabled
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Starting…");

  // Duplicate click while in-flight -> ignored (still only 1 POST!)
  els.bossStartCrewBtn.click();
  assert.strictEqual(postCrewRequests.length, reqCountBefore + 1);

  // Mid-flight poll resolving with OLD failed run MUST NOT resurrect stale friction or stepper!
  renderRuns(currentDashboardCrewRuns);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);

  // Resolve POST with 202 Accepted -> replaces prior TKT-0001 failed run cleanly
  postCtrl.resolve(mkResp(true, 202, {
    ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
    status: "running", pid: 7771, crew_id: "Crew 2", ui_port: 18084,
    started_at: "2026-12-12T17:05:00Z", current_stage: "BOSS-PLAN", stage_history: [],
  }));
  await flush();
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");
  const tkt1RunsInState = state.latestCrew.runs.filter((r) => r.ticket_key === "TKT-0001");
  assert.strictEqual(tkt1RunsInState.length, 1);
  assert.strictEqual(tkt1RunsInState[0].status, "running");

  // Stale pre-launch poll resolving AFTER 202 MUST NOT clobber fresh running state!
  preLaunchPollCtrl.resolve(currentDashboardCrewRuns);
  await preLaunchPollPromise;
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);

  // 9. GÖDEL Race: Switch tickets mid-flight while POST fails with 409 -> target untouched!
  renderRuns(currentDashboardCrewRuns);
  await selectBossTicket(1);
  const errPostCtrl = {};
  postCrewController = errPostCtrl;
  els.bossStartCrewBtn.click();
  await selectBossTicket(6);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), true);

  errPostCtrl.resolve(mkResp(false, 409, { detail: "All 2 crew slots are busy" }));
  await flush();
  // Ticket 6 MUST stay untouched (no Ticket 1 error banner leaking into Ticket 6!)
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");

  // Switching back to Ticket 1 shows Ticket 1's error notice cleanly and restores Rerun Crew
  await selectBossTicket(1);
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), false);
  assert.ok(els.bossCrewNotice.textContent.includes("All 2 crew slots are busy"));
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossStartCrewBtn.disabled, false);

  console.log("ALL_RERUN_CREW_DOM_TESTS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    script_path = tmp_path / "rerun_harness.js"
    script_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(script_path), str(app_js_path), str(BOSS_MOCK_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node DOM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "ALL_RERUN_CREW_DOM_TESTS_PASSED" in proc.stdout
