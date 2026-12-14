"""Frontend Node runtime QA tests for agent currently-running banner edge cases."""

from __future__ import annotations

from pathlib import Path

from tests._qa_agent_running_banner_harness import _run_node_harness
from tests._static_bundle import materialized_styles_css_path


def test_godel_runtime_clock_skew_partial_completion_and_self_healing_ticker(
    tmp_path: Path,
) -> None:
    """Future skew crosses into past; partial idle keeps ticker alive; DOM removal self-heals."""
    _run_node_harness(
        tmp_path,
        r"""
  // Future started_at (+5s ahead of nowMs) -> clamps to "0s", never negative
  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", []),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", []),
      makeAgent("qa", "QA", "QA_REPORT.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0032",
          title: "Future Clock Skew Probe",
          project: "nostromo-hq",
          stage: "QA-C1",
          cycle: 1,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T06:16:05+01:00",
        },
      ]),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0032",
          title: "Parallel Grader Probe",
          project: "nostromo-hq",
          stage: "UI-GRADER-C1",
          cycle: 1,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-99-99T99:99:99Z", // malformed -> fall back to stage_started_at
          stage_started_at: "2026-12-10T06:15:30+01:00", // 30s ago
        },
      ]),
    ],
  });

  const qaElapsed = hq.els.agentContainers.qa.querySelector(".agent-running-elapsed");
  const uigElapsed = hq.els.agentContainers["ui-grader"].querySelector(".agent-running-elapsed");
  assert.strictEqual(qaElapsed.textContent, "0s");
  assert.strictEqual(uigElapsed.textContent, "30s");
  assert.strictEqual(activeIntervals.size, 1);

  // Advance clock +8s: future timestamp crosses into past (3s), uig becomes 38s, same DOM node
  const timerFn = Array.from(activeIntervals.values())[0].fn;
  nowMs += 8000;
  timerFn();
  assert.strictEqual(hq.els.agentContainers.qa.querySelector(".agent-running-elapsed"), qaElapsed);
  assert.strictEqual(qaElapsed.textContent, "3s");
  assert.strictEqual(uigElapsed.textContent, "38s");

  // Partial completion: QA finishes (idle), UI-Grader still running -> interval MUST stay alive
  hq.renderAgentView(makeAgent("qa", "QA", "QA_REPORT.md", []));
  assert.strictEqual(hq.els.agentContainers.qa.querySelector(".agent-running-strip"), null);
  assert.strictEqual(activeIntervals.size, 1, "Interval must survive while UI-Grader still active");

  // Advance +2s: UI-Grader still ticks cleanly
  nowMs += 2000;
  timerFn();
  assert.strictEqual(uigElapsed.textContent, "40s");

  // Self-healing probe: corrupt data-started-at out-of-band -> next tick self-terminates timer
  uigElapsed.setAttribute("data-started-at", "corrupted-non-iso");
  timerFn();
  assert.strictEqual(
    activeIntervals.size,
    0,
    "Ticker must self-terminate when no valid nodes remain"
  );

  // NaN / Infinity safety on formatElapsedFromIso
  assert.strictEqual(hq.formatElapsedFromIso("2026-12-10T06:15:00+01:00", NaN), "—");
  assert.strictEqual(hq.formatElapsedFromIso("2026-12-10T06:15:00+01:00", Infinity), "—");
  assert.strictEqual(hq.formatElapsedFromIso(null, nowMs), "—");
  assert.strictEqual(hq.formatElapsedFromIso(12345, nowMs), "—");
""",
    )


def test_godel_runtime_refresh_dashboard_hydration_and_no_interval_accumulation(
    tmp_path: Path,
) -> None:
    """refreshDashboard() hydrates crew state before renderAgents and never leaks intervals."""
    _run_node_harness(
        tmp_path,
        r"""
  mockDashboardResponse = {
    generated_at: "2026-12-10T06:16:00+01:00",
    git_commit: "80bedbf",
    metrics: {
      status: "ok",
      source: "host",
      cpu_percent: 12.0,
      memory_percent: 30.0,
      disk_percent: 25.0,
    },
    workspaces: {
      status: "ok",
      workspace_dir: "/ws",
      total_projects: 0,
      dirty_projects: 0,
      projects: [],
    },
    telemetry: { status: "ok", telemetry_file: "/runs.jsonl", total_runs: 0, runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    tickets: {
      status: "unavailable",
      error: "offline",
      source: "http://127.0.0.1:8081",
      total: 0,
      by_status: {},
      projects: [],
      tickets: [],
    },
    crew: {
      status: "ok",
      max_concurrent_crews: 2,
      runs: [
        {
          ticket_id: 32,
          ticket_key: "TKT-0032",
          project: "nostromo-hq",
          status: "running",
          crew_id: "Crew 2",
          source: "autopilot",
          title: "Hydrated From Crew On First Poll",
          branch: "feat/TKT-0032-hydrated",
          started_at: "2026-12-10T06:14:00+01:00",
        },
      ],
    },
    agents: {
      status: "ok",
      agents: [
        makeAgent("boss", "Boss", "SPEC.md", []),
        makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
        makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
          {
            crew_id: "Crew 2",
            ticket_key: "TKT-0032",
            ticket_id: null,
            title: null, // must hydrate from data.crew.runs on very first refreshDashboard()
            project: null,
            branch: null,
            stage: "DEV-C1",
            cycle: 1,
            max_cycles: 3,
            source: null,
            started_at: null,
            stage_started_at: null,
          },
        ]),
        makeAgent("qa", "QA", "QA_REPORT.md", []),
        makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
      ],
    },
  };

  await hq.refreshDashboard();
  const row = hq.els.agentContainers.dev.querySelector(".agent-running-row");
  assert(row !== null, "Strip must render on first refreshDashboard");
  assert.strictEqual(
    row.querySelector(".agent-running-title").textContent,
    "Hydrated From Crew On First Poll"
  );
  assert.strictEqual(
    row.querySelector(".agent-running-branch").textContent,
    "feat/TKT-0032-hydrated"
  );
  assert.strictEqual(row.querySelector(".agent-running-elapsed").textContent, "2m 0s");
  assert.strictEqual(row.querySelectorAll(".badge").length, 2);
  assert.strictEqual(
    hq.els.agentContainers.dev.querySelector(".agent-running-header").querySelectorAll(".badge").length,
    0
  );
  // Zero raw enum tokens in visible stage label
  assert.strictEqual(row.querySelector(".agent-running-stage").textContent, "Dev · C1/3");
  assert(!row.querySelector(".agent-running-stage").textContent.includes("DEV-C1"));

  assert.strictEqual(activeIntervals.size, 1);
  const createdAfterFirstPoll = totalIntervalsCreated;

  // Simulate two more 15s dashboard polls -> must NOT spawn duplicate intervals
  await hq.refreshDashboard();
  await hq.refreshDashboard();
  assert.strictEqual(activeIntervals.size, 1);
  assert.strictEqual(totalIntervalsCreated, createdAfterFirstPoll);
""",
    )


def test_godel_runtime_jump_to_boss_ticket_id_fallback_desktop_mobile_and_boss_self_jump(
    tmp_path: Path,
) -> None:
    """Jump-to-Boss handles ticket_id fallback, desktop vs mobile, and Boss 2-crew."""
    _run_node_harness(
        tmp_path,
        r"""
  // Ticket 42 is NOT in state.latestTickets, only reachable via /api/tickets/42
  mockTicketDetails.set("42", {
    id: 42,
    ticket_key: "TKT-0042",
    project: "nostromo-hq",
    type: "bug",
    title: "Ticket Absent From Cached Overview",
    description: "Fetched directly by ticket_id",
    status: "in_progress",
    branch: "fix/tkt-0042",
    created_at: "2026-12-10T05:00:00+01:00",
    updated_at: "2026-12-10T06:00:00+01:00",
    context: [],
  });
  mockTicketDetails.set("101", {
    id: 101,
    ticket_key: "TKT-0101",
    project: "nostromo-hq",
    type: "feature",
    title: "Boss Plan Ticket",
    description: "Plan phase",
    status: "open",
    branch: null,
    created_at: "2026-12-10T05:00:00+01:00",
    updated_at: "2026-12-10T06:00:00+01:00",
    context: [],
  });
  mockTicketDetails.set("102", {
    id: 102,
    ticket_key: "TKT-0102",
    project: "nostromo-hq",
    type: "feature",
    title: "Boss Ship Ticket",
    description: "Ship phase",
    status: "in_review",
    branch: "feat/tkt-0102",
    created_at: "2026-12-10T05:00:00+01:00",
    updated_at: "2026-12-10T06:00:00+01:00",
    context: [],
  });

  const cachedTickets = [];
  for (let i = 1; i <= 10; i += 1) {
    cachedTickets.push({
      id: i,
      ticket_key: `TKT-00${String(i).padStart(2, "0")}`,
      project: "nostromo-hq",
      type: "feature",
      title: `Filler Ticket ${i}`,
      description: "Filler",
      status: "done",
      branch: null,
      created_at: "2026-12-10T05:00:00+01:00",
      updated_at: "2026-12-10T06:00:00+01:00",
    });
  }
  cachedTickets.push(mockTicketDetails.get("101"), mockTicketDetails.get("102"));
  hq.state.latestTickets = {
    status: "ok",
    source: "http://127.0.0.1:8081",
    total: cachedTickets.length,
    by_status: { open: 1, in_progress: 0, in_review: 1, blocked: 0, done: 10 },
    projects: ["nostromo-hq"],
    tickets: cachedTickets,
  };

  const longBranch = "feat/TKT-0042-" + "very-long-unbroken-branch-name-".repeat(5);
  const xss = '<img src=x onerror=alert(1)>';

  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", [
        {
          crew_id: "Crew 2",
          ticket_key: "TKT-0102",
          ticket_id: 102,
          title: "Boss Ship Ticket",
          project: "nostromo-hq",
          branch: "feat/tkt-0102",
          stage: "BOSS-SHIP",
          cycle: null,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T06:10:00+01:00",
        },
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0101",
          ticket_id: 101,
          title: "Boss Plan Ticket",
          project: "nostromo-hq",
          branch: null,
          stage: "BOSS-PLAN",
          cycle: null,
          max_cycles: 3,
          source: "ui",
          started_at: "2026-12-10T06:12:00+01:00",
        },
      ]),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0042",
          ticket_id: 42,
          title: `${xss} Absent From List`,
          project: "nostromo-hq",
          branch: longBranch,
          stage: "DEV-C1",
          cycle: 1,
          max_cycles: 3,
          source: "cli",
          started_at: "2026-12-10T06:13:00+01:00",
        },
      ]),
      makeAgent("qa", "QA", "QA_REPORT.md", []),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
    ],
  });

  // 1. Mobile click on ticket absent from state.latestTickets -> falls back to ticket_id 42
  viewportWidth = 390;
  hq.setActiveTab("dev");
  const devRow = hq.els.agentContainers.dev.querySelector(".agent-running-row");
  assert.strictEqual(
    findAll(devRow, (n) => n.tagName === "IMG" || n.tagName === "SCRIPT").length,
    0
  );
  assert.strictEqual(devRow.querySelector(".agent-running-branch").textContent, longBranch);
  assert.strictEqual(devRow.hasAttribute("title"), false);

  // Open dark tooltip properly before click to ensure click hides it and clears aria-describedby
  hq.showDarkTooltip(devRow);
  assert.strictEqual(byId.get("nostromo-tooltip").classList.contains("hidden"), false);
  devRow.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert.strictEqual(String(hq.state.selectedBossTicketId), "42");
  assert(
    fetchedUrls.includes("/api/tickets/42"),
    "Must fetch /api/tickets/42 via ticket_id fallback"
  );
  assert.strictEqual(byId.get("boss-tickets-panel").getAttribute("data-mobile-view"), "detail");
  assert.strictEqual(byId.get("nostromo-tooltip").classList.contains("hidden"), true);
  assert.strictEqual(devRow.hasAttribute("aria-describedby"), false);

  // 2. Desktop click on 2 simultaneous crews inside #boss tab itself
  viewportWidth = 1440;
  byId.get("boss-tickets-panel").setAttribute("data-mobile-view", "list");
  hq.state.bossTicketStatusFilter = "done";
  hq.state.bossTicketsExpanded = false;

  const bossRows = hq.els.agentContainers.boss.querySelectorAll(".agent-running-row");
  assert.strictEqual(bossRows.length, 2);
  assert.strictEqual(bossRows[0].getAttribute("data-crew-slot"), "Crew 1");
  assert.strictEqual(bossRows[0].querySelector(".agent-running-stage").textContent, "Boss · Plan");
  assert.strictEqual(bossRows[1].getAttribute("data-crew-slot"), "Crew 2");
  assert.strictEqual(bossRows[1].querySelector(".agent-running-stage").textContent, "Boss · Ship");
  assert.strictEqual(bossRows[0].querySelectorAll(".badge").length, 2);
  assert.strictEqual(bossRows[1].querySelectorAll(".badge").length, 2);

  // Desktop click Crew 1 -> selects 101, clears filter, expands list, stays list view
  bossRows[0].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(String(hq.state.selectedBossTicketId), "101");
  assert.strictEqual(hq.state.bossTicketStatusFilter, "");
  assert.strictEqual(hq.state.bossTicketsExpanded, true);
  assert.strictEqual(byId.get("boss-tickets-panel").getAttribute("data-mobile-view"), "list");

  // Click Crew 2 on desktop -> independently selects 102
  bossRows[1].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(String(hq.state.selectedBossTicketId), "102");
""",
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 8: Post-Rebase TKT-0023 + TKT-0032 Run History Coexistence &
#                Malformed active_crews / Offline Jump Notice Boundaries
# ---------------------------------------------------------------------------


def test_godel_probe8_post_rebase_tkt0023_coexistence_refresh_persistence_and_css_isolation(
    tmp_path: Path,
) -> None:
    """Active Run History preserves TKT-0023 expanded notes & chips across 15s polls + ticker."""
    _run_node_harness(
        tmp_path,
        r"""
  const longNote =
    "TKT-0023 (af1001f): Full-width 14px activity notes and structured chip rail across " +
    "Overview and Agent Run History with expanded detail persistence verified cleanly across " +
    "desktop 1440x900 and mobile 390x844 viewports without truncation debris; 384/384 tests pass.";

  const devRun = {
    ts: "2026-12-10T05:45:00+01:00",
    project: "nostromo-hq",
    role: "dev",
    status: "ok",
    crew: "Crew 1",
    notes: longNote,
  };

  function makeCoexistenceDashboard() {
    const devAgent = makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      {
        crew_id: "Crew 2",
        ticket_key: "TKT-0033",
        ticket_id: 33,
        title: "Parallel Dev Work",
        project: "nostromo-hq",
        branch: "fix/TKT-0033-header",
        stage: "DEV-C2",
        cycle: 2,
        max_cycles: 3,
        source: "ui",
        started_at: "2026-12-10T06:12:00+01:00",
      },
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0032",
        ticket_id: 32,
        title: "Currently Running Banner Coexistence",
        project: "nostromo-hq",
        branch: "feat/TKT-0032-show-clear-currently-running-banner-crew",
        stage: "DEV-C1",
        cycle: 1,
        max_cycles: 3,
        source: "autopilot",
        started_at: "2026-12-10T06:10:00+01:00",
      },
    ]);
    devAgent.latest_run = devRun;
    devAgent.runs = [devRun];
    return {
      generated_at: "2026-12-10T06:16:00+01:00",
      git_commit: "30790a1",
      metrics: {
        status: "ok",
        source: "host",
        cpu_percent: 10.0,
        memory_percent: 25.0,
        disk_percent: 20.0,
      },
      workspaces: {
        status: "ok",
        workspace_dir: "/ws",
        total_projects: 0,
        dirty_projects: 0,
        projects: [],
      },
      telemetry: { status: "ok", telemetry_file: "/runs.jsonl", total_runs: 1, runs: [devRun] },
      workloads: { status: "ok", user: "agent", processes: [], containers: [] },
      tickets: {
        status: "ok",
        source: "http://127.0.0.1:8081",
        total: 0,
        by_status: {},
        projects: [],
        tickets: [],
      },
      crew: { status: "ok", max_concurrent_crews: 2, runs: [] },
      agents: {
        status: "ok",
        agents: [
          makeAgent("boss", "Boss", "SPEC.md", []),
          makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
          devAgent,
          makeAgent("qa", "QA", "QA_REPORT.md", []),
          makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
        ],
      },
    };
  }

  mockDashboardResponse = makeCoexistenceDashboard();
  await hq.refreshDashboard();

  // Switch Dev to Run History
  const devContainer = hq.els.agentContainers.dev;
  devContainer.querySelector("#agent-dev-tab-history").click();

  const histPanelBefore = devContainer.querySelector("#agent-dev-panel-history");
  const noteRowBefore = histPanelBefore.querySelector(".note-activity-row");
  assert(noteRowBefore !== null, "TKT-0023 .note-activity-row must render in Run History");
  assert.strictEqual(noteRowBefore.querySelector(".note-lead-ticket").textContent, "TKT-0023");
  assert.strictEqual(noteRowBefore.querySelector(".note-token-sha").textContent, "af1001f");
  assert.strictEqual(
    noteRowBefore.querySelector(".note-token-tests").textContent,
    "384/384 tests pass"
  );

  // Expand the clamped TKT-0023 note, then fire a 15s refreshDashboard() poll
  const expandBtn = histPanelBefore.querySelector(".btn-text-toggle");
  assert(expandBtn !== null, "Long TKT-0023 note should expose clamp toggle");
  expandBtn.click();
  assert.strictEqual(expandBtn.getAttribute("aria-expanded"), "true");

  const intervalsBeforePoll = totalIntervalsCreated;
  nowMs += 15000;
  mockDashboardResponse = makeCoexistenceDashboard();
  await hq.refreshDashboard();

  // After poll: Run History stays active, strip stays visible, latest-box stays hidden,
  // ticker interval did not multiply, and TKT-0023 expanded note state persists.
  const stripAfter = devContainer.querySelector(".agent-running-strip");
  const latestAfter = devContainer.querySelector(".agent-latest-box");
  const histPanelAfter = devContainer.querySelector("#agent-dev-panel-history");
  assert(stripAfter !== null && !stripAfter.hidden, "Strip must remain visible after poll");
  assert.strictEqual(latestAfter.hidden, true, "Latest Activity must stay hidden on Run History");
  assert.strictEqual(histPanelAfter.hidden, false, "Run History panel must remain active");
  assert.strictEqual(activeIntervals.size, 1);
  assert.strictEqual(totalIntervalsCreated, intervalsBeforePoll);

  const noteRowAfter = histPanelAfter.querySelector(".note-activity-row");
  assert(noteRowAfter !== null);
  assert.strictEqual(noteRowAfter.querySelector(".note-lead-ticket").textContent, "TKT-0023");
  assert.strictEqual(noteRowAfter.querySelector(".note-token-sha").textContent, "af1001f");
  assert.strictEqual(
    histPanelAfter.querySelector(".btn-text-toggle").getAttribute("aria-expanded"),
    "true"
  );
  assert.strictEqual(
    histPanelAfter.querySelector(".note-structured").classList.contains("hidden"),
    false
  );
""",
    )

    # Verify zero CSS token/selector interference between TKT-0032 and TKT-0023 rules
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    assert ".agent-running-strip {" in css
    assert ".note-activity-row {" in css
    assert ".note-activity-meta {" in css
    assert ".note-lead-ticket {" in css
    assert ".agent-latest-box.hidden" not in css or ".hidden {" in css


def test_godel_malformed_active_crews_filtering_and_offline_jump_without_ticket_id(
    tmp_path: Path,
) -> None:
    """Malformed active_crews entries are ignored; click without ticket_id shows graceful notice."""
    _run_node_harness(
        tmp_path,
        r"""
  // 1. All-malformed active_crews with is_running=true must omit strip and stop ticker
  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", []),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
        null,
        {},
        { ticket_key: "" },
        { ticket_key: "   " },
        { ticket_key: 999 },
      ]),
      makeAgent("qa", "QA", "QA_REPORT.md", []),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
    ],
  });
  assert.strictEqual(hq.els.agentContainers.dev.querySelector(".agent-running-strip"), null);
  assert.strictEqual(activeIntervals.size, 0);

  // 2. Mixed valid + malformed entries render only the valid row ("1 active crew")
  hq.state.latestTickets = { status: "unavailable", tickets: [] };
  hq.renderAgentView(
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      null,
      { ticket_key: "  " },
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0777",
        ticket_id: null,
        title: "Offline CLI-Only Crew Run",
        project: "nostromo-hq",
        branch: null,
        stage: "DEV-C1",
        cycle: 1,
        max_cycles: null,
        source: "cli",
        started_at: "2026-12-10T06:14:00+01:00",
      },
    ])
  );
  const strip = hq.els.agentContainers.dev.querySelector(".agent-running-strip");
  assert(strip !== null);
  assert.strictEqual(strip.querySelectorAll(".agent-running-row").length, 1);
  assert.strictEqual(strip.querySelector(".agent-running-count").textContent, "1 active crew");

  // 3. Clicking row when ticket is missing from latestTickets AND ticket_id is null
  //    must switch to Boss and show graceful notice without throwing.
  const row = strip.querySelector(".agent-running-row");
  row.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  const notice = byId.get("boss-tickets-notice");
  assert(
    notice.textContent.includes("TKT-0777"),
    `Expected graceful missing-ticket notice, got: ${notice.textContent}`
  );
""",
    )
