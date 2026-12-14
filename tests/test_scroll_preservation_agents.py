"""Agent tab scroll preservation, node identity, and recovery tests (TKT-0034)."""

from __future__ import annotations

import json

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, run_node_json

APP_JS_PATH = materialized_app_js_path()


def _run_browser_scenario(scenario_js: str) -> dict:
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        f'const assert = require("assert");\n'
        f"const {{ createBrowserEnv, loadAppJs: _loadAppJs, flushMicrotasks }} = "
        f"require({json.dumps(str(FAKE_DOM_JS_PATH))});\n"
        f"const loadAppJs = (env, fetchHandler) => "
        f"_loadAppJs(env, fetchHandler, {{ appJsPath: APP_JS_PATH }});\n" + scenario_js
    )
    return run_node_json(script, timeout=30)


def test_agent_tabs_scroll_node_identity_selection_and_nav_resets() -> None:
    """AC 1-3 & DES-1/DES-2/DES-5: All 5 Agent tabs keep live .artifact-preview mounted in place."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollCounter = 0;
  let qaPreviewText =
    "# QA Report\n\n## Cycle 1\n\n" +
    Array.from({ length: 40 }, (_, i) => `- Check ${i + 1}: PASS`).join("\n");
  let qaUpdatedAt = "2026-12-12T18:00:00Z";

  function makeAgentsPayload() {
    const roles = [
      ["boss", "Boss", "SPEC.md"],
      ["ui-designer", "UI Designer", "DESIGN.md"],
      ["dev", "Dev", "DEV_HANDOFF.md"],
      ["qa", "QA", "QA_REPORT.md"],
      ["ui-grader", "UI Grader", "UI_GRADE.md"],
    ];
    return {
      status: "ok",
      agents: roles.map(([role, label, filename]) => ({
        role,
        label,
        description: `${label} role`,
        artifact_filename: filename,
        total_runs: 10 + pollCounter,
        ok_count: 9 + pollCounter,
        pass_count: 1,
        fail_count: 0,
        success_rate_percent: 100.0,
        latest_status: "pass",
        latest_run: {
          ts: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
          project: "nostromo-hq",
          role,
          crew: "Crew 1",
          status: "pass",
          notes: `Poll ${pollCounter} telemetry update`,
        },
        runs: [
          {
            ts: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
            project: "nostromo-hq",
            role,
            crew: "Crew 1",
            status: "pass",
            notes: `Poll ${pollCounter} telemetry update`,
          },
        ],
        is_running: false,
        active_processes: [],
        active_containers: [],
        active_crews: [],
        artifacts: [
          {
            project: "nostromo-hq",
            relative_path: `.agent-board/${filename}`,
            updated_at: role === "qa" ? qaUpdatedAt : "2026-12-12T18:00:00Z",
            line_count: 45,
            size_bytes: 1800,
            truncated: false,
            error: null,
            related_files: [],
            preview: role === "qa" ? qaPreviewText : `# ${filename}\n\nStable body for ${role}.`,
          },
          {
            project: "nostromo-tickets",
            relative_path: `.agent-board/${filename}`,
            updated_at: "2026-12-12T17:00:00Z",
            line_count: 12,
            size_bytes: 400,
            truncated: false,
            error: null,
            related_files: [],
            preview: `# ${filename} (tickets)\n\nSecond project document.`,
          },
        ],
      })),
    };
  }

  function makeDashboard() {
    return {
      generated_at: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:15Z`,
      git_commit: "3e5a959",
      host_uptime_seconds: 3600 + pollCounter * 15,
      metrics: {
        status: "ok", source: "host-pulse",
        cpu: null, memory: null, disk: null, cgroup: null,
      },
      workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
      telemetry: {
        status: "ok",
        total_runs: 10 + pollCounter,
        filtered_runs: 1,
        runs: [
          {
            ts: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
            project: "nostromo-hq",
            role: "qa",
            crew: "Crew 1",
            status: "pass",
            notes: `Poll ${pollCounter} telemetry note`,
          },
        ],
      },
      workloads: {
        status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
        podman_count: 0, processes: [], containers: [],
      },
      containers: { available: true, running_count: 0, total_count: 0, containers: [] },
      agents: makeAgentsPayload(),
      crew: { runs: [], max_concurrent_crews: 2 },
      autopilot: { enabled: false, paused: false, sweep_running: false },
      tickets: { status: "ok", total: 0, by_status: {}, tickets: [] },
    };
  }

  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => makeDashboard(),
  }));
  await flushMicrotasks();

  // Switch to #qa tab and scroll window + QA_REPORT.md preview
  hq.setActiveTab("qa", { updateHash: false });
  const roleNames = ["boss", "ui-designer", "dev", "qa", "ui-grader"];
  const initialPreviews = {};
  for (const r of roleNames) {
    const p = hq.els.agentContainers[r].querySelector(".artifact-preview");
    assert.ok(p, `Expected initial preview for ${r}`);
    p.scrollTop = 300;
    p.scrollLeft = 18;
    initialPreviews[r] = p;
  }

  const qaPreviewBefore = initialPreviews.qa;
  const qaTextAnchor = qaPreviewBefore.childNodes[0];
  env.setSelectionOn(qaTextAnchor);
  env.setWindowScroll(12, 420);

  // 1) Identical-content poll (pollCounter stays 0)
  env.beginPollTracking();
  await hq.refreshDashboard();
  const minYIdentical = env.endPollTracking();

  const identicalResults = {
    windowY: env.windowMock.scrollY,
    windowX: env.windowMock.scrollX,
    minYIdentical,
    qaScrollTop: qaPreviewBefore.scrollTop,
    qaScrollLeft: qaPreviewBefore.scrollLeft,
    allSameIdentity: roleNames.every(
      (r) => hq.els.agentContainers[r].querySelector(".artifact-preview") === initialPreviews[r]
    ),
    allZeroDetaches: roleNames.every((r) => initialPreviews[r].detachCount === 0),
    selectionIntact: env.getSelectionState().intact,
  };

  // 2) Updated-telemetry poll (pollCounter = 1, timestamps/runs/KPIs mutate, preview unchanged)
  pollCounter = 1;
  env.beginPollTracking();
  await hq.refreshDashboard();
  const minYTelemetry = env.endPollTracking();

  const telemetryUpdatedResults = {
    windowY: env.windowMock.scrollY,
    qaScrollTop: qaPreviewBefore.scrollTop,
    qaScrollLeft: qaPreviewBefore.scrollLeft,
    minYTelemetry,
    allSameIdentity: roleNames.every(
      (r) => hq.els.agentContainers[r].querySelector(".artifact-preview") === initialPreviews[r]
    ),
    allZeroDetaches: roleNames.every((r) => initialPreviews[r].detachCount === 0),
    selectionIntact: env.getSelectionState().intact,
  };

  // 3) Changed QA_REPORT.md content poll (atomic swap preserves scrollTop & windowY)
  pollCounter = 2;
  qaPreviewText += "\n- Check 41: PASS (live update)";
  qaUpdatedAt = "2026-12-12T18:02:00Z";
  env.beginPollTracking();
  await hq.refreshDashboard();
  const minYChanged = env.endPollTracking();
  const qaPreviewChanged = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const changedContentResults = {
    windowY: env.windowMock.scrollY,
    minYChanged,
    replacedNode: qaPreviewChanged !== qaPreviewBefore,
    preservedScrollTop: qaPreviewChanged.scrollTop,
    preservedScrollLeft: qaPreviewChanged.scrollLeft,
    collapseCount: env.getCollapseCount(),
  };

  // 4) Explicit project-pill switch resets preview scrollTop to 0
  const projBtns = hq.els.agentContainers.qa.querySelectorAll(".artifact-project-btn");
  const ticketsBtn = projBtns.find((b) => b.textContent === "nostromo-tickets");
  assert.ok(ticketsBtn, "Expected second project pill");
  ticketsBtn.click();
  const qaAfterProjectSwitch = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const projectSwitchScrollTop = qaAfterProjectSwitch.scrollTop;

  // 5) Explicit top-level tab switch resets preview scrollTop to 0
  qaAfterProjectSwitch.scrollTop = 275;
  hq.setActiveTab("dev", { updateHash: false });
  const devPreviewAfterTabSwitch = hq.els.agentContainers.dev.querySelector(".artifact-preview");
  hq.setActiveTab("qa", { updateHash: false });
  const qaPreviewAfterReturnTab = hq.els.agentContainers.qa.querySelector(".artifact-preview");

  process.stdout.write(JSON.stringify({
    identicalResults,
    telemetryUpdatedResults,
    changedContentResults,
    projectSwitchScrollTop,
    devTabResetScrollTop: devPreviewAfterTabSwitch.scrollTop,
    qaReturnTabResetScrollTop: qaPreviewAfterReturnTab.scrollTop,
  }));
})();
"""
    res = _run_browser_scenario(scenario)

    assert res["identicalResults"] == {
        "windowY": 420,
        "windowX": 12,
        "minYIdentical": 420,
        "qaScrollTop": 300,
        "qaScrollLeft": 18,
        "allSameIdentity": True,
        "allZeroDetaches": True,
        "selectionIntact": True,
    }
    assert res["telemetryUpdatedResults"] == {
        "windowY": 420,
        "qaScrollTop": 300,
        "qaScrollLeft": 18,
        "minYTelemetry": 420,
        "allSameIdentity": True,
        "allZeroDetaches": True,
        "selectionIntact": True,
    }
    assert res["changedContentResults"] == {
        "windowY": 420,
        "minYChanged": 420,
        "replacedNode": True,
        "preservedScrollTop": 300,
        "preservedScrollLeft": 18,
        "collapseCount": 0,
    }
    assert res["projectSwitchScrollTop"] == 0
    assert res["devTabResetScrollTop"] == 0
    assert res["qaReturnTabResetScrollTop"] == 0


def test_godel_agent_error_empty_recovery_and_stale_header_raw_toggle() -> None:
    """GÖDEL Probe: reused Raw toggle reads fresh v2; error/empty recovery & same-pill click."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let phase = "v1";

  function makeArtifacts() {
    if (phase === "empty") return [];
    if (phase === "error") {
      return [{
        project: "nostromo-hq", relative_path: ".agent-board/QA_REPORT.md",
        updated_at: "2026-12-12T18:03:00Z", line_count: 0, size_bytes: 0,
        truncated: false, error: "Permission denied reading QA_REPORT.md",
        related_files: [], preview: "",
      }];
    }
    const body =
      phase === "v1" ? "# QA v1\n\nInitial version." : "# QA v2\n\nUpdated live version.";
    const updated = phase === "v1" ? "2026-12-12T18:00:00Z" : "2026-12-12T18:02:00Z";
    return [
      {
        project: "nostromo-hq", relative_path: ".agent-board/QA_REPORT.md",
        updated_at: updated, line_count: 3, size_bytes: body.length,
        truncated: false, error: null, related_files: [], preview: body,
      },
      {
        // Identical body & timestamp under a DIFFERENT project -> must still reset scrollTop!
        project: "nostromo-clone", relative_path: ".agent-board/QA_REPORT.md",
        updated_at: updated, line_count: 3, size_bytes: body.length,
        truncated: false, error: null, related_files: [], preview: body,
      },
    ];
  }

  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      generated_at: "2026-12-12T18:00:00Z",
      git_commit: "3e5a959",
      metrics: {
        status: "ok", source: "host-pulse",
        cpu: null, memory: null, disk: null, cgroup: null,
      },
      workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
      telemetry: { status: "ok", total_runs: 1, filtered_runs: 0, runs: [] },
      workloads: {
        status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
        podman_count: 0, processes: [], containers: [],
      },
      containers: { available: true, running_count: 0, total_count: 0, containers: [] },
      agents: {
        status: "ok",
        agents: [{
          role: "qa", label: "QA", description: "QA role", artifact_filename: "QA_REPORT.md",
          total_runs: 1, ok_count: 1, pass_count: 1, fail_count: 0,
          success_rate_percent: 100.0, latest_status: "pass", latest_run: null, runs: [],
          is_running: false, active_processes: [], active_containers: [], active_crews: [],
          artifacts: makeArtifacts(),
        }],
      },
      crew: { runs: [], max_concurrent_crews: 2 },
      autopilot: { enabled: false, paused: false, sweep_running: false },
      tickets: { status: "ok", total: 0, by_status: {}, tickets: [] },
    }),
  }));
  await flushMicrotasks();

  hq.setActiveTab("qa", { updateHash: false });
  const rawBtnBefore = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-mode-btn")
    .find((b) => b.getAttribute("data-preview-mode") === "raw");
  assert.ok(rawBtnBefore, "Expected initial Raw button");

  // 1) Content changes v1 -> v2 (header fingerprint unchanged -> rawBtnBefore reused!).
  //    Clicking reused rawBtnBefore MUST display v2, NOT stale closed-over v1!
  phase = "v2";
  await hq.refreshDashboard();
  const rawBtnAfterV2 = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-mode-btn")
    .find((b) => b.getAttribute("data-preview-mode") === "raw");
  const headerReused = rawBtnAfterV2 === rawBtnBefore;
  rawBtnAfterV2.click();
  const rawPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const rawShowsFreshV2 = rawPreview.textContent.includes("Updated live version.");
  rawPreview.scrollTop = 190;

  // Clicking the ALREADY-SELECTED project pill must NOT reset scrollTop or detach preview
  const samePill = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-project-btn")
    .find((b) => b.textContent === "nostromo-hq");
  samePill.click();
  const samePillPreservedScroll = rawPreview.scrollTop;
  const samePillZeroDetaches = rawPreview.detachCount === 0;

  // Clicking a DIFFERENT project pill with IDENTICAL body MUST reset scrollTop to 0
  const clonePill = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-project-btn")
    .find((b) => b.textContent === "nostromo-clone");
  clonePill.click();
  const clonePreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const diffProjectIdenticalBodyScroll = clonePreview.scrollTop;

  // Switch back to nostromo-hq in rendered mode
  const renderedBtn = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-mode-btn")
    .find((b) => b.getAttribute("data-preview-mode") === "rendered");
  renderedBtn.click();
  hq.els.agentContainers.qa
    .querySelectorAll(".artifact-project-btn")
    .find((b) => b.textContent === "nostromo-hq")
    .click();

  // 2) State transitions: ok -> error -> empty -> ok recovery
  phase = "error";
  await hq.refreshDashboard();
  const errorBannerPresent = Boolean(hq.els.agentContainers.qa.querySelector(".alert-danger"));
  const modeToggleHiddenOnError =
    hq.els.agentContainers.qa.querySelectorAll(".artifact-mode-btn").length === 0;

  phase = "empty";
  await hq.refreshDashboard();
  const emptyStatePresent = Boolean(
    hq.els.agentContainers.qa
      .querySelector(".agent-artifact-panel")
      .querySelector(".empty-state")
  );

  phase = "v2";
  await hq.refreshDashboard();
  const recoveredPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const modeToggleRestored =
    hq.els.agentContainers.qa.querySelectorAll(".artifact-mode-btn").length === 2;
  recoveredPreview.scrollTop = 240;
  await hq.refreshDashboard();
  const recoveredAfterPoll = hq.els.agentContainers.qa.querySelector(".artifact-preview");

  process.stdout.write(JSON.stringify({
    headerReused,
    rawShowsFreshV2,
    samePillPreservedScroll,
    samePillZeroDetaches,
    diffProjectIdenticalBodyScroll,
    errorBannerPresent,
    modeToggleHiddenOnError,
    emptyStatePresent,
    modeToggleRestored,
    recoveredSameNode: recoveredAfterPoll === recoveredPreview,
    recoveredZeroDetaches: recoveredPreview.detachCount === 0,
    recoveredScrollTop: recoveredPreview.scrollTop,
  }));
})();
"""
    res = _run_browser_scenario(scenario)
    assert res == {
        "headerReused": True,
        "rawShowsFreshV2": True,
        "samePillPreservedScroll": 190,
        "samePillZeroDetaches": True,
        "diffProjectIdenticalBodyScroll": 0,
        "errorBannerPresent": True,
        "modeToggleHiddenOnError": True,
        "emptyStatePresent": True,
        "modeToggleRestored": True,
        "recoveredSameNode": True,
        "recoveredZeroDetaches": True,
        "recoveredScrollTop": 240,
    }


def test_godel_agent_run_history_subview_and_screenshots_disclosure_stability() -> None:
    """GÖDEL Probe: Run History subview table scroll & Screenshots disclosure chrome updates."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollNum = 0;

  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      generated_at: `2026-12-12T18:0${pollNum}:00Z`,
      git_commit: "3e5a959",
      metrics: {
        status: "ok", source: "host-pulse",
        cpu: null, memory: null, disk: null, cgroup: null,
      },
      workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
      telemetry: { status: "ok", total_runs: 2 + pollNum, filtered_runs: 0, runs: [] },
      workloads: {
        status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
        podman_count: 0, processes: [], containers: [],
      },
      containers: { available: true, running_count: 0, total_count: 0, containers: [] },
      agents: {
        status: "ok",
        agents: [{
          role: "qa", label: "QA", description: "QA role", artifact_filename: "QA_REPORT.md",
          total_runs: 2 + pollNum, ok_count: 2 + pollNum, pass_count: 2, fail_count: 0,
          success_rate_percent: 100.0, latest_status: "pass",
          latest_run: {
            ts: `2026-12-12T18:0${pollNum}:00Z`, project: "nostromo-hq",
            role: "qa", crew: "Crew 1", status: "pass", notes: `Run ${pollNum}`,
          },
          runs: [
            {
              ts: `2026-12-12T18:0${pollNum}:00Z`, project: "nostromo-hq",
              role: "qa", crew: "Crew 1", status: "pass", notes: `Run ${pollNum}`,
            },
          ],
          is_running: false, active_processes: [], active_containers: [], active_crews: [],
          artifacts: [{
            project: "nostromo-hq", relative_path: ".agent-board/QA_REPORT.md",
            updated_at: "2026-12-12T18:00:00Z", line_count: 20, size_bytes: 500,
            truncated: false, error: null,
            related_files: ["screenshots/desktop.png", "screenshots/mobile.png"],
            preview: "# QA Report\n\nStable body text for selection anchor.",
          }],
        }],
      },
      crew: { runs: [], max_concurrent_crews: 2 },
      autopilot: { enabled: false, paused: false, sweep_running: false },
      tickets: { status: "ok", total: 0, by_status: {}, tickets: [] },
    }),
  }));
  await flushMicrotasks();

  hq.setActiveTab("qa", { updateHash: false });
  const qaPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  qaPreview.scrollTop = 260;
  env.setSelectionOn(qaPreview.childNodes[0]);

  // 1) User toggles Screenshots <details> open -> chrome fingerprint updates on next poll
  //    while live .artifact-preview MUST stay strictly mounted with intact selection & scrollTop.
  const shotDetails = hq.els.agentContainers.qa.querySelector(".artifact-screenshots-disclosure");
  assert.ok(shotDetails, "Expected screenshots disclosure");
  shotDetails.open = true;
  shotDetails.dispatchEvent("toggle");

  pollNum = 1;
  await hq.refreshDashboard();
  const shotDetailsAfter = hq.els.agentContainers.qa.querySelector(
    ".artifact-screenshots-disclosure"
  );
  const afterShotPoll = {
    samePreviewNode: hq.els.agentContainers.qa.querySelector(".artifact-preview") === qaPreview,
    zeroDetaches: qaPreview.detachCount === 0,
    scrollTop: qaPreview.scrollTop,
    selectionIntact: env.getSelectionState().intact,
    screenshotsStillOpen: Boolean(shotDetailsAfter && shotDetailsAfter.open),
  };

  // 2) Switch to Run History subview, scroll table & window, run poll -> preserve scroll
  const historyBtn = hq.els.agentContainers.qa
    .querySelectorAll(".agent-view-switch-btn")
    .find((b) => b.getAttribute("data-agent-view") === "history");
  historyBtn.click();
  const tableScroll = hq.els.agentContainers.qa
    .querySelector(".agent-activity-panel")
    .querySelector(".table-scroll");
  tableScroll.scrollLeft = 180;
  tableScroll.scrollTop = 90;
  env.setWindowScroll(0, 340);

  pollNum = 2;
  await hq.refreshDashboard();
  const tableScrollAfter = hq.els.agentContainers.qa
    .querySelector(".agent-activity-panel")
    .querySelector(".table-scroll");
  const afterHistoryPoll = {
    stillHistoryView: hq.state.agentActiveView.qa === "history",
    windowY: env.windowMock.scrollY,
    tableScrollLeft: tableScrollAfter.scrollLeft,
    tableScrollTop: tableScrollAfter.scrollTop,
    previewStillSameNode:
      hq.els.agentContainers.qa.querySelector(".artifact-preview") === qaPreview,
    previewStillZeroDetaches: qaPreview.detachCount === 0,
  };

  process.stdout.write(JSON.stringify({ afterShotPoll, afterHistoryPoll }));
})();
"""
    res = _run_browser_scenario(scenario)
    assert res["afterShotPoll"] == {
        "samePreviewNode": True,
        "zeroDetaches": True,
        "scrollTop": 260,
        "selectionIntact": True,
        "screenshotsStillOpen": True,
    }
    assert res["afterHistoryPoll"] == {
        "stillHistoryView": True,
        "windowY": 340,
        "tableScrollLeft": 180,
        "tableScrollTop": 90,
        "previewStillSameNode": True,
        "previewStillZeroDetaches": True,
    }
