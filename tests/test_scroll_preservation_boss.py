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


def test_boss_crew_log_tail_smart_scroll_and_skip_unchanged() -> None:
    """AC 1 & DES-4: #boss-crew-log-tail skips unchanged writes & only auto-follows within 24px."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  const hq = loadAppJs(env, async () => ({ ok: true, status: 200, json: async () => ({}) }));

  const detail1 = { id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", status: "in_progress" };
  const detail2 = { id: 35, ticket_key: "TKT-0035", project: "nostromo-hq", status: "in_progress" };
  const logEl = hq.els.bossCrewLogTail;

  // Initial render for ticket 34 -> auto-scrolls to bottom
  hq.state.bossCrewLogExpanded["34"] = true;
  logEl.scrollHeight = 1000;
  logEl.clientHeight = 200;
  hq.state.latestCrew = {
    max_concurrent_crews: 2,
    runs: [{
      ticket_id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", crew_id: "Crew 1",
      status: "running", pid: 4242, started_at: "2026-12-12T18:00:00Z",
      log_file: "/tmp/crew1.log", log_tail: "Line 1\nLine 2\n",
    }],
  };
  hq.renderBossCrewControls(detail1);
  const initialScrollTop = logEl.scrollTop;
  const writesAfterInitial = logEl.textContentWriteCount;

  // User scrolls UP to read earlier lines (distance from bottom = 1000 - 120 - 200 = 680 > 24)
  logEl.scrollTop = 120;

  // 1) Poll with identical log tail -> must NOT overwrite textContent or move scrollTop
  hq.renderBossCrewControls(detail1);
  const unchangedWritesDelta = logEl.textContentWriteCount - writesAfterInitial;
  const scrollAfterUnchanged = logEl.scrollTop;

  // 2) Poll with NEW log lines while user is scrolled up -> updates text, stays at scrollTop=120
  hq.state.latestCrew.runs[0].log_tail = "Line 1\nLine 2\nLine 3\n";
  // Simulate real browser: scrollHeight grows when textContent is updated
  let pendingNextScrollHeight = 1200;
  const origDesc = Object.getOwnPropertyDescriptor(logEl, "textContent");
  Object.defineProperty(logEl, "textContent", {
    get() { return origDesc.get.call(this); },
    set(val) {
      origDesc.set.call(this, val);
      if (pendingNextScrollHeight !== null) {
        this.scrollHeight = pendingNextScrollHeight;
        pendingNextScrollHeight = null;
      }
    },
    configurable: true,
  });
  hq.renderBossCrewControls(detail1);
  const scrollAfterUpdateWhileScrolledUp = logEl.scrollTop;

  // 3) User scrolls back within 24px of bottom (1200 - 980 - 200 = 20 <= 24)
  logEl.scrollTop = 980;
  hq.state.latestCrew.runs[0].log_tail = "Line 1\nLine 2\nLine 3\nLine 4\n";
  pendingNextScrollHeight = 1400;
  hq.renderBossCrewControls(detail1);
  const scrollAfterUpdateNearBottom = logEl.scrollTop;

  // 4) Explicit ticket switch -> scrolls to bottom for new ticket even if previously scrolled up
  logEl.scrollTop = 50;
  hq.state.bossCrewLogExpanded["35"] = true;
  hq.state.latestCrew.runs.push({
    ticket_id: 35, ticket_key: "TKT-0035", project: "nostromo-hq", crew_id: "Crew 2",
    status: "running", pid: 4343, started_at: "2026-12-12T18:05:00Z",
    log_file: "/tmp/crew2.log", log_tail: "Ticket 35 line 1\n",
  });
  pendingNextScrollHeight = 900;
  hq.renderBossCrewControls(detail2);
  const scrollAfterTicketSwitch = logEl.scrollTop;

  process.stdout.write(JSON.stringify({
    initialScrollTop,
    unchangedWritesDelta,
    scrollAfterUnchanged,
    scrollAfterUpdateWhileScrolledUp,
    scrollAfterUpdateNearBottom,
    scrollAfterTicketSwitch,
  }));
})();
"""
    res = _run_browser_scenario(scenario)

    assert res["initialScrollTop"] == 1000
    assert res["unchangedWritesDelta"] == 0
    assert res["scrollAfterUnchanged"] == 120
    assert res["scrollAfterUpdateWhileScrolledUp"] == 120
    assert res["scrollAfterUpdateNearBottom"] == 1400
    assert res["scrollAfterTicketSwitch"] == 900


def test_godel_crew_log_exact_24px_boundary_and_scroll_top_zero_paradox() -> None:
    """GÖDEL Probe: exact 24px vs 25px threshold & scrollTop===0 top-of-log paradox across polls."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollNum = 0;
  let logTailText = "Line 1\nLine 2\n";

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/34")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 34, ticket_key: "TKT-0034", project: "nostromo-hq",
          type: "bugfix", status: "in_progress", title: "Log boundary probe",
          description: "Desc", context: [],
        }),
      };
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
        telemetry: { status: "ok", total_runs: 1 + pollNum, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: { status: "ok", agents: [] },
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
          status: "ok", total: 1, by_status: { in_progress: 1 },
          tickets: [{
            id: 34, ticket_key: "TKT-0034", project: "nostromo-hq",
            type: "bugfix", status: "in_progress", title: "Log boundary probe",
          }],
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossCrewLogExpanded["34"] = true;
  const logEl = hq.els.bossCrewLogTail;
  logEl.scrollHeight = 1000;
  logEl.clientHeight = 200;
  await hq.selectBossTicket(34, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();

  let pendingHeight = null;
  const origDesc = Object.getOwnPropertyDescriptor(logEl, "textContent");
  Object.defineProperty(logEl, "textContent", {
    get() { return origDesc.get.call(this); },
    set(val) {
      origDesc.set.call(this, val);
      if (pendingHeight !== null) {
        this.scrollHeight = pendingHeight;
        pendingHeight = null;
      }
    },
    configurable: true,
  });

  // 1) Boundary: distance === 25 (1000 - 775 - 200 = 25 > 24) -> MUST NOT auto-follow
  logEl.scrollTop = 775;
  pollNum = 1;
  logTailText += "Line 3 (at 25px)\n";
  pendingHeight = 1150;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const scrollAt25px = logEl.scrollTop;

  // 2) Boundary: distance === 24 (1150 - 926 - 200 = 24 <= 24) -> MUST auto-follow to 1300
  logEl.scrollTop = 926;
  pollNum = 2;
  logTailText += "Line 4 (at 24px)\n";
  pendingHeight = 1300;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const scrollAt24px = logEl.scrollTop;

  // 3) Paradox: user scrolls ALL THE WAY to top (scrollTop === 0, distance === 1100 > 24)
  //    snapshotScrollPositions omits scrollTop===0; poll with new lines MUST keep scrollTop===0!
  logEl.scrollTop = 0;
  pollNum = 3;
  logTailText += "Line 5 (at top=0)\n";
  pendingHeight = 1450;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const scrollAtZero = logEl.scrollTop;

  process.stdout.write(JSON.stringify({ scrollAt25px, scrollAt24px, scrollAtZero }));
})();
"""
    res = _run_browser_scenario(scenario)
    assert res == {"scrollAt25px": 775, "scrollAt24px": 1300, "scrollAtZero": 0}


def test_godel_boss_transient_fetch_error_stale_race_and_falsy_id_zero() -> None:
    """GÖDEL Probe: HTTP 500 poll error, stale async ticket race, and falsy id:0 / null."""
    scenario = r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let failTicket1 = false;
  let holdTicket1Resolve = null;

  const ticket1Detail = {
    id: 1, ticket_key: "TKT-0034", project: "nostromo-hq",
    type: "bugfix", status: "in_progress", title: "Edge case ticket",
    description: "Unicode 🚀 café & NUL \u0000 safe description.",
    context: [
      {
        id: 0, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:00:00Z", content: null,
      },
      {
        id: 1, role: "user", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:01:00Z", content: "Emoji 🎉 & NUL \u0000 safe entry.",
      },
    ],
  };
  const ticket2Detail = {
    id: 2, ticket_key: "TKT-0035", project: "nostromo-hq",
    type: "feature", status: "open", title: "Ticket 2 target",
    description: "Second ticket body.",
    context: [
      {
        id: 20, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:10:00Z", content: "Ticket 2 live entry.",
      },
    ],
  };

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/1")) {
      if (failTicket1) {
        return { ok: false, status: 500, json: async () => ({ detail: "transient" }) };
      }
      if (holdTicket1Resolve === "ARM") {
        return await new Promise((resolve) => {
          holdTicket1Resolve = () =>
            resolve({ ok: true, status: 200, json: async () => ticket1Detail });
        });
      }
      return { ok: true, status: 200, json: async () => ticket1Detail };
    }
    if (url.includes("/api/tickets/2")) {
      return { ok: true, status: 200, json: async () => ticket2Detail };
    }
    return {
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
        agents: { status: "ok", agents: [] },
        crew: { runs: [], max_concurrent_crews: 2 },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok", total: 2, by_status: { in_progress: 1, open: 1 },
          tickets: [
            {
              id: 1, ticket_key: "TKT-0034", project: "nostromo-hq",
              type: "bugfix", status: "in_progress", title: "Edge case ticket",
            },
            {
              id: 2, ticket_key: "TKT-0035", project: "nostromo-hq",
              type: "feature", status: "open", title: "Ticket 2 target",
            },
          ],
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossDialogueMode = "all";
  await hq.selectBossTicket(1, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();

  const descNodeBefore = hq.els.bossTicketDescription.childNodes[0];
  const threadItemsBefore = hq.els.bossDialogueThread.children.slice();
  env.setWindowScroll(0, 390);
  hq.els.bossDialogueThread.scrollTop = 210;
  env.setSelectionOn(threadItemsBefore[1]);

  // 1) Identical poll with falsy id:0, null content, Unicode & NUL -> zero teardown!
  await hq.refreshDashboard();
  await flushMicrotasks();
  const afterEdgePoll = {
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descNodeBefore,
    threadSameNodes: threadItemsBefore.every(
      (n, idx) => hq.els.bossDialogueThread.children[idx] === n && n.detachCount === 0
    ),
    windowY: env.windowMock.scrollY,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    selectionIntact: env.getSelectionState().intact,
  };

  // 2) Transient HTTP 500 on /api/tickets/1 during poll -> MUST NOT collapse DOM or scroll!
  failTicket1 = true;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const afterHttp500 = {
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descNodeBefore,
    threadSameNodes: threadItemsBefore.every(
      (n, idx) => hq.els.bossDialogueThread.children[idx] === n && n.detachCount === 0
    ),
    windowY: env.windowMock.scrollY,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    selectionIntact: env.getSelectionState().intact,
    errorShown: !hq.els.bossDialogueError.classList.contains("hidden"),
  };

  // 3) Out-of-order stale /api/tickets/1 response after switching to Ticket 2 -> ignored!
  failTicket1 = false;
  holdTicket1Resolve = "ARM";
  const stalePromise = hq.selectBossTicket(1, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();
  // Now user switches to Ticket 2 while Ticket 1 poll is still in flight
  await hq.selectBossTicket(2, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();
  assert.strictEqual(typeof holdTicket1Resolve, "function", "Expected held Ticket 1 fetch");
  holdTicket1Resolve();
  await stalePromise;
  await flushMicrotasks();

  const afterStaleRace = {
    selectedId: hq.state.selectedBossTicketId,
    renderedTicketId: hq.els.bossDialogueThread.getAttribute("data-rendered-ticket-id"),
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    title: hq.els.bossTicketTitle.textContent,
  };

  process.stdout.write(JSON.stringify({ afterEdgePoll, afterHttp500, afterStaleRace }));
})();
"""
    res = _run_browser_scenario(scenario)
    assert res["afterEdgePoll"] == {
        "descSameNode": True,
        "threadSameNodes": True,
        "windowY": 390,
        "threadScrollTop": 210,
        "selectionIntact": True,
    }
    assert res["afterHttp500"] == {
        "descSameNode": True,
        "threadSameNodes": True,
        "windowY": 390,
        "threadScrollTop": 210,
        "selectionIntact": True,
        "errorShown": True,
    }
    assert res["afterStaleRace"] == {
        "selectedId": 2,
        "renderedTicketId": "2",
        "threadScrollTop": 0,
        "title": "Ticket 2 target",
    }
