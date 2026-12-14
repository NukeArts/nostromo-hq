"""Boss ticket detail, dialogue, and crew log scroll preservation tests (TKT-0034)."""

from __future__ import annotations

import json

import pytest

from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH, run_node_json

APP_JS_PATH = materialized_app_js_path()


def _run_browser_scenario(scenario_js: str, extra_js: str = "") -> dict:
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + extra_js
        + 'const assert = require("assert");\n'
        + f"const {{ createBrowserEnv, loadAppJs: _loadAppJs, flushMicrotasks }} = "
        f"require({json.dumps(str(FAKE_DOM_JS_PATH))});\n"
        + "const loadAppJs = (env, fetchHandler) => "
        "_loadAppJs(env, fetchHandler, { appJsPath: APP_JS_PATH });\n" + scenario_js
    )
    return run_node_json(script, timeout=30)


@pytest.mark.parametrize("viewport", [(1440, 900), (390, 844)])
def test_boss_description_timeline_and_ticket_switch_desktop_and_mobile(
    viewport: tuple[int, int],
) -> None:
    """AC 1-3 & DES-2/DES-3/DES-5: Boss description & timeline stay mounted (desktop + mobile)."""
    vw, vh = viewport
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: VW, viewportHeight: VH });
  let pollCounter = 0;

  const longDesc =
    "Line 1 of ticket specification.\n\n" +
    Array.from(
      { length: 12 },
      (_, i) => `- Requirement ${i + 1}: keep scroll steady across polls`
    ).join("\n");

  const baseContext = [
    {
      id: 101, role: "boss", kind: "spec", artifact_path: ".agent-board/SPEC.md",
      created_at: "2026-12-12T17:00:00Z", content: "# SPEC\n\nDetailed spec body.",
    },
    {
      id: 102, role: "dev", kind: "handoff", artifact_path: ".agent-board/DEV_HANDOFF.md",
      created_at: "2026-12-12T17:10:00Z", content: "# DEV HANDOFF\n\nSummary of changes.",
    },
    {
      id: 103, role: "qa", kind: "qa_report", artifact_path: ".agent-board/QA_REPORT.md",
      created_at: "2026-12-12T17:20:00Z", content: "# QA REPORT\n\nAll probes PASS.",
    },
    {
      id: 104, role: "user", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T17:25:00Z", content: "Looks good, check mobile scrolling too.",
    },
    {
      id: 105, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T17:30:00Z", content: "Confirmed on desktop and mobile viewports.",
    },
    {
      id: 106, role: "ui-grader", kind: "ui_grade", artifact_path: ".agent-board/UI_GRADE.md",
      created_at: "2026-12-12T17:35:00Z", content: "# UI GRADE\n\nVerdict: PASS.",
    },
  ];
  let ticket1Context = baseContext.slice();

  const ticket2Detail = {
    id: 2,
    ticket_key: "TKT-0035",
    project: "nostromo-hq",
    type: "feature",
    status: "open",
    title: "Second ticket for switch reset",
    branch: "feat/TKT-0035",
    description: "Second ticket description.",
    context: [
      {
        id: 201, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:40:00Z", content: "Second ticket entry.",
      },
    ],
  };

  const ticketsSummary = [
    {
      id: 1, ticket_key: "TKT-0034", project: "nostromo-hq",
      type: "bugfix", status: "in_progress", title: "Preserve scroll", branch: "fix/TKT-0034",
    },
    {
      id: 2, ticket_key: "TKT-0035", project: "nostromo-hq",
      type: "feature", status: "open", title: "Second ticket", branch: "feat/TKT-0035",
    },
  ];

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/1")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 1,
          ticket_key: "TKT-0034",
          project: "nostromo-hq",
          type: "bugfix",
          status: "in_progress",
          title: "Preserve scroll",
          branch: "fix/TKT-0034",
          description: longDesc,
          context: ticket1Context,
        }),
      };
    }
    if (url.includes("/api/tickets/2")) {
      return { ok: true, status: 200, json: async () => ticket2Detail };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
        git_commit: "3e5a959",
        metrics: {
          status: "ok", source: "host-pulse",
          cpu: null, memory: null, disk: null, cgroup: null,
        },
        workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
        telemetry: { status: "ok", total_runs: 5 + pollCounter, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: { status: "ok", agents: [] },
        crew: { runs: [], max_concurrent_crews: 2 },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok", total: 2, by_status: { open: 1, in_progress: 1 },
          tickets: ticketsSummary,
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossDialogueMode = "all";
  hq.state.bossThreadExpanded[1] = true;
  await hq.selectBossTicket(1, { openMobileDetail: VW <= 767, scrollToDetail: false });
  await flushMicrotasks();

  // Expand ticket description via Show more button
  const descToggle = hq.els.bossTicketDescriptionActions.querySelector("button");
  assert.ok(descToggle, "Expected description Show more button");
  descToggle.click();

  const descFirstChildBefore = hq.els.bossTicketDescription.childNodes[0];
  const threadItemsBefore = hq.els.bossDialogueThread.children.slice();
  assert.strictEqual(threadItemsBefore.length, 6, "Expected all 6 Full Timeline entries");

  // Scroll window + inner containers + anchor text selection inside timeline
  env.setWindowScroll(0, 420);
  hq.els.bossTicketDescription.scrollTop = 115;
  hq.els.bossDialogueThread.scrollTop = 260;
  hq.els.bossTicketList.scrollTop = 140;
  env.setSelectionOn(threadItemsBefore[2]);

  // 1) Poll with identical ticket detail + mutated telemetry timestamp
  pollCounter = 1;
  env.beginPollTracking();
  await hq.refreshDashboard();
  await flushMicrotasks();
  const minYPoll1 = env.endPollTracking();

  const afterPoll1 = {
    windowY: env.windowMock.scrollY,
    minYPoll1,
    descScrollTop: hq.els.bossTicketDescription.scrollTop,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    listScrollTop: hq.els.bossTicketList.scrollTop,
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descFirstChildBefore,
    descZeroDetaches: descFirstChildBefore.detachCount === 0,
    descStillExpanded: !hq.els.bossTicketDescription.classList.contains("md-clamped-desc"),
    threadAllSameNodes:
      hq.els.bossDialogueThread.children.length === threadItemsBefore.length &&
      hq.els.bossDialogueThread.children.every((li, i) => li === threadItemsBefore[i]),
    threadZeroDetaches: threadItemsBefore.every((li) => li.detachCount === 0),
    selectionIntact: env.getSelectionState().intact,
    collapseCount: env.getCollapseCount(),
  };

  // 2) Poll where a new timeline entry arrives -> atomic swap preserves thread scrollTop & windowY
  pollCounter = 2;
  ticket1Context = [
    ...ticket1Context,
    {
      id: 107, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T18:02:00Z", content: "New timeline entry.",
    },
  ];
  env.beginPollTracking();
  await hq.refreshDashboard();
  await flushMicrotasks();
  const minYPoll2 = env.endPollTracking();

  const afterNewEntryPoll = {
    windowY: env.windowMock.scrollY,
    minYPoll2,
    threadCount: hq.els.bossDialogueThread.children.length,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descFirstChildBefore,
    collapseCount: env.getCollapseCount(),
  };

  // 3) Explicit switch to Ticket 2 resets thread & description scrollTop to 0
  await hq.selectBossTicket(2, { openMobileDetail: VW <= 767, scrollToDetail: false });
  await flushMicrotasks();

  process.stdout.write(JSON.stringify({
    afterPoll1,
    afterNewEntryPoll,
    switchedTicketThreadScrollTop: hq.els.bossDialogueThread.scrollTop,
    switchedTicketDescScrollTop: hq.els.bossTicketDescription.scrollTop,
  }));
})();
"""
    res = _run_browser_scenario(scenario, extra_js=f"const VW = {vw}; const VH = {vh};\n")

    assert res["afterPoll1"] == {
        "windowY": 420,
        "minYPoll1": 420,
        "descScrollTop": 115,
        "threadScrollTop": 260,
        "listScrollTop": 140,
        "descSameNode": True,
        "descZeroDetaches": True,
        "descStillExpanded": True,
        "threadAllSameNodes": True,
        "threadZeroDetaches": True,
        "selectionIntact": True,
        "collapseCount": 0,
    }
    assert res["afterNewEntryPoll"] == {
        "windowY": 420,
        "minYPoll2": 420,
        "threadCount": 7,
        "threadScrollTop": 260,
        "descSameNode": True,
        "collapseCount": 0,
    }
    assert res["switchedTicketThreadScrollTop"] == 0
    assert res["switchedTicketDescScrollTop"] == 0


def test_boss_crew_log_tail_excerpt_skips_unchanged_and_has_no_scroll_trap() -> None:
    """TKT-0266: crew log shows a last-12-lines excerpt, skips unchanged writes, full text kept."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  const hq = loadAppJs(env, async () => ({ ok: true, status: 200, json: async () => ({}) }));
  const detail1 = { id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", status: "in_progress" };
  const logEl = hq.els.bossCrewLogTail;
  const lines = Array.from({ length: 30 }, (_, i) => `Line ${i + 1}`);
  hq.state.latestCrew = {
    max_concurrent_crews: 2,
    runs: [{
      ticket_id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", crew_id: "Crew 1",
      status: "running", pid: 4242, started_at: "2026-12-12T18:00:00Z",
      log_file: "/tmp/crew1.log", log_tail: lines.join("\n") + "\n",
    }],
  };
  hq.renderBossCrewControls(detail1);
  const shown = logEl.textContent.split("\n");
  const writesAfterInitial = logEl.textContentWriteCount;
  hq.renderBossCrewControls(detail1);
  const unchangedWritesDelta = logEl.textContentWriteCount - writesAfterInitial;
  process.stdout.write(JSON.stringify({
    shownCount: shown.length, first: shown[0], last: shown[shown.length - 1], unchangedWritesDelta,
  }));
})();
"""
    res = _run_browser_scenario(scenario)
    assert res == {
        "shownCount": 12,
        "first": "Line 19",
        "last": "Line 30",
        "unchangedWritesDelta": 0,
    }
