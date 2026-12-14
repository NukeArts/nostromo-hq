"""Overview telemetry scroll preservation, raw toggle, and asset hygiene tests (TKT-0034)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._static_bundle import materialized_app_js_path, materialized_index_html_path
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings, run_node_json

APP_JS_PATH = materialized_app_js_path()
INDEX_HTML_PATH = materialized_index_html_path()


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(make_settings(tmp_path, workspace_dir=tmp_path)))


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


def test_refresh_telemetry_only_preserves_window_and_table_scroll() -> None:
    """AC 2: refreshTelemetryOnly() snapshots & restores window.scrollY and .table-scroll."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      status: "ok",
      total_runs: 3,
      filtered_runs: 3,
      available_projects: ["nostromo-hq"],
      available_roles: ["dev"],
      available_crews: ["Crew 1"],
      available_statuses: ["ok"],
      runs: [
        {
          ts: "2026-12-12T18:01:00Z", project: "nostromo-hq",
          role: "dev", crew: "Crew 1", status: "ok", notes: "Run 1",
        },
        {
          ts: "2026-12-12T18:02:00Z", project: "nostromo-hq",
          role: "dev", crew: "Crew 1", status: "ok", notes: "Run 2",
        },
        {
          ts: "2026-12-12T18:03:00Z", project: "nostromo-hq",
          role: "dev", crew: "Crew 1", status: "ok", notes: "Run 3",
        },
      ],
    }),
  }));
  await flushMicrotasks();

  const tableScroll = env.byId.get("panel-tab-overview").querySelector(".table-scroll");
  env.setWindowScroll(0, 380);
  tableScroll.scrollTop = 95;
  tableScroll.scrollLeft = 40;

  env.beginPollTracking();
  await hq.refreshTelemetryOnly();
  const minY = env.endPollTracking();

  process.stdout.write(JSON.stringify({
    windowY: env.windowMock.scrollY,
    minY,
    tableScrollTop: tableScroll.scrollTop,
    tableScrollLeft: tableScroll.scrollLeft,
    replaceChildrenCount: hq.els.telemetryTableBody.replaceChildrenCount,
    collapseCount: env.getCollapseCount(),
  }));
})();
"""
    res = _run_browser_scenario(scenario)

    assert res["windowY"] == 380
    assert res["minY"] == 380
    assert res["tableScrollTop"] == 95
    assert res["tableScrollLeft"] == 40
    assert res["replaceChildrenCount"] >= 1
    assert res["collapseCount"] == 0


def test_raw_toggle_chrome_update_and_crew_log_autofollow_across_full_poll() -> None:
    """Verify Rendered/Raw toggle, chrome-only updates, and full-poll log autofollow."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollNum = 0;
  let extraProjectVisible = false;
  let logTailText = "Booting Crew 1...\nRunning tests...\n";

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/34")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 34,
          ticket_key: "TKT-0034",
          project: "nostromo-hq",
          type: "bugfix",
          status: "in_progress",
          title: "Scroll stability",
          description: "Short description",
          context: [],
        }),
      };
    }
    const artifacts = [
      {
        project: "nostromo-hq",
        relative_path: ".agent-board/QA_REPORT.md",
        updated_at: "2026-12-12T18:00:00Z",
        line_count: 10,
        size_bytes: 320,
        truncated: false,
        error: null,
        related_files: extraProjectVisible ? ["screenshots/qa.png"] : [],
        preview: "# QA Report\n\nStable markdown content.",
      },
    ];
    if (extraProjectVisible) {
      artifacts.push({
        project: "nostromo-tickets",
        relative_path: ".agent-board/QA_REPORT.md",
        updated_at: "2026-12-12T18:00:00Z",
        line_count: 5,
        size_bytes: 120,
        truncated: false,
        error: null,
        related_files: [],
        preview: "# Other project",
      });
    }
    return {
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
        telemetry: { status: "ok", total_runs: 1, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: {
          status: "ok",
          agents: [{
            role: "qa",
            label: "QA",
            description: "QA role",
            artifact_filename: "QA_REPORT.md",
            total_runs: 1 + pollNum,
            ok_count: 1 + pollNum,
            pass_count: 0,
            fail_count: 0,
            success_rate_percent: 100.0,
            latest_status: "pass",
            latest_run: null,
            runs: [],
            is_running: false,
            active_processes: [],
            active_containers: [],
            active_crews: [],
            artifacts,
          }],
        },
        crew: {
          max_concurrent_crews: 2,
          runs: [{
            ticket_id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", crew_id: "Crew 1",
            status: "running", pid: 4242, started_at: "2026-12-12T18:00:00Z",
            log_file: "/tmp/crew1.log", log_tail: logTailText,
          }],
        },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok",
          total: 1,
          by_status: { in_progress: 1 },
          tickets: [{
            id: 34, ticket_key: "TKT-0034", project: "nostromo-hq",
            type: "bugfix", status: "in_progress", title: "Scroll stability",
          }],
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("qa", { updateHash: false });
  const qaPreviewInitial = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  qaPreviewInitial.scrollTop = 210;

  // 1) Sibling chrome changes (2nd project + screenshot added) while preview fingerprint matches:
  //    live .artifact-preview MUST stay mounted in place (zero detaches, scrollTop preserved).
  pollNum = 1;
  extraProjectVisible = true;
  await hq.refreshDashboard();
  const qaPreviewAfterChromeUpdate = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const chromeUpdateResult = {
    sameNode: qaPreviewAfterChromeUpdate === qaPreviewInitial,
    detachCount: qaPreviewInitial.detachCount,
    scrollTop: qaPreviewInitial.scrollTop,
    projectPillsCount: hq.els.agentContainers.qa.querySelectorAll(".artifact-project-btn").length,
  };

  // 2) Toggle to Raw mode and run another poll -> Raw preview stays mounted in place
  const rawBtn = hq.els.agentContainers.qa.querySelector(".artifact-mode-btn[data-preview-mode]");
  const modeBtns = hq.els.agentContainers.qa.querySelectorAll(".artifact-mode-btn");
  const actualRawBtn = modeBtns.find((b) => b.getAttribute("data-preview-mode") === "raw");
  assert.ok(actualRawBtn && rawBtn, "Expected mode buttons");
  actualRawBtn.click();
  const rawPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  assert.strictEqual(rawPreview.getAttribute("data-preview-mode"), "raw");
  rawPreview.scrollTop = 145;
  pollNum = 2;
  await hq.refreshDashboard();
  const rawPreviewAfterPoll = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const rawModeResult = {
    sameNode: rawPreviewAfterPoll === rawPreview,
    detachCount: rawPreview.detachCount,
    scrollTop: rawPreview.scrollTop,
    mode: rawPreviewAfterPoll.getAttribute("data-preview-mode"),
  };

  // 3) Full refreshDashboard() poll when pinned within 24px of #boss-crew-log-tail bottom:
  //    restoreScrollPositions MUST NOT undo auto-follow!
  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossCrewLogExpanded["34"] = true;
  await hq.selectBossTicket(34, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();

  const logEl = hq.els.bossCrewLogTail;
  logEl.scrollHeight = 1000;
  logEl.clientHeight = 200;
  logEl.scrollTop = 790; // 10px from bottom (<= 24)
  let nextScrollH = 1350;
  const origDesc = Object.getOwnPropertyDescriptor(logEl, "textContent");
  Object.defineProperty(logEl, "textContent", {
    get() { return origDesc.get.call(this); },
    set(val) {
      origDesc.set.call(this, val);
      if (nextScrollH !== null) {
        this.scrollHeight = nextScrollH;
        nextScrollH = null;
      }
    },
    configurable: true,
  });
  pollNum = 3;
  logTailText += "All 568 tests passed!\n";
  await hq.refreshDashboard();
  await flushMicrotasks();

  process.stdout.write(JSON.stringify({
    chromeUpdateResult,
    rawModeResult,
    crewLogAutoFollowedScrollTop: logEl.scrollTop,
  }));
})();
"""
    res = _run_browser_scenario(scenario)

    assert res["chromeUpdateResult"] == {
        "sameNode": True,
        "detachCount": 0,
        "scrollTop": 210,
        "projectPillsCount": 2,
    }
    assert res["rawModeResult"] == {
        "sameNode": True,
        "detachCount": 0,
        "scrollTop": 145,
        "mode": "raw",
    }
    assert (
        res["crewLogAutoFollowedScrollTop"] == 790
    )  # no inner scroller: never auto-moved (TKT-0266)


def test_design_system_hygiene_and_automatic_cache_busting(tmp_path: Path) -> None:
    """AC 3: Zero innerHTML, zero native title attributes, automatic ?v=<hash> + no-cache intact."""
    js = APP_JS_PATH.read_text(encoding="utf-8")
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")

    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert re.search(r"\btitle\s*=", html) is None

    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert re.search(r"/static/app\.js\?v=[0-9a-f]{8,}", root_resp.text) is not None

    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert "no-cache" in js_resp.headers.get("cache-control", "").lower()
