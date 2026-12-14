"""Deterministic Node DOM interactive tests for TKT-0038 Reopen Ticket."""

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


def test_node_dom_reopen_ticket_visibility_races_cleanup_and_error_recovery(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, Probes 1..5: Full interactive reopen workflow in a deterministic Node DOM."""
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
} = createBossMockDom({ autoCreateOnGetById: false });

// Controllable timer queue for verifying 4.5s auto-dismiss & cancellation
let nextTimerId = 1;
const activeTimers = new Map();
function mockSetTimeout(fn, ms) {
  const id = nextTimerId++;
  activeTimers.set(id, { fn, ms });
  return id;
}
function mockClearTimeout(id) {
  activeTimers.delete(id);
}
function runScheduledTimers(minMs = 0) {
  for (const [id, entry] of Array.from(activeTimers.entries())) {
    if (entry.ms >= minMs) {
      activeTimers.delete(id);
      entry.fn();
    }
  }
}
function countScheduledTimers(minMs = 0) {
  return Array.from(activeTimers.values()).filter((entry) => entry.ms >= minMs).length;
}

const ticketsById = {
  1: {
    id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    type: "feature",
    title: "Blocked ticket with same-second merge conflict",
    description: "Needs reopen from Boss tab.",
    status: "blocked",
    branch: "feat/TKT-0001-blocked",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [],
  },
  2: {
    id: 2,
    ticket_key: "TKT-0002",
    project: "nostromo-hq",
    type: "bug",
    title: "Second blocked ticket for switch isolation",
    description: "Blocked ticket B.",
    status: "blocked",
    branch: "fix/TKT-0002-second",
    commit_hash: null,
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [],
  },
  3: {
    id: 3,
    ticket_key: "TKT-0003",
    project: "nostromo-hq",
    type: "task",
    title: "Done ticket ready to reopen",
    description: "Already done.",
    status: "done",
    branch: "task/TKT-0003-done",
    commit_hash: "abc1234",
    created_at: "2026-12-10T01:10:00Z",
    updated_at: "2026-12-10T02:10:00Z",
    context: [],
  },
  4: {
    id: 4,
    ticket_key: "TKT-0004",
    project: "nostromo-hq",
    type: "feature",
    title: "Open ticket",
    description: "Already open.",
    status: "open",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:15:00Z",
    updated_at: "2026-12-10T02:15:00Z",
    context: [],
  },
  5: {
    id: 5,
    ticket_key: "TKT-0005",
    project: "nostromo-hq",
    type: "feature",
    title: "In-progress ticket",
    description: "Working.",
    status: "in_progress",
    branch: "feat/TKT-0005",
    commit_hash: null,
    created_at: "2026-12-10T01:20:00Z",
    updated_at: "2026-12-10T02:20:00Z",
    context: [],
  },
  6: {
    id: 6,
    ticket_key: "TKT-0006",
    project: "nostromo-hq",
    type: "feature",
    title: "In-review ticket",
    description: "Reviewing.",
    status: "in_review",
    branch: "feat/TKT-0006",
    commit_hash: null,
    created_at: "2026-12-10T01:25:00Z",
    updated_at: "2026-12-10T02:25:00Z",
    context: [],
  },
};

let crewRuns = [
  {
    ticket_id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    status: "failed",
    pid: 4101,
    exit_code: 2,
    started_at: "2026-12-10T01:50:00Z",
    finished_at: "2026-12-10T02:00:00Z",
    log_file: "/tmp/crew-tkt1-run1.log",
    log_tail: "MERGE-CONFLICT on app.js",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Rebase failed with merge conflict on app.js",
    failure_reason: "Merge conflict on app.js",
    stage_history: [
      { stage: "BOSS", role: "boss", step: "boss", status: "completed" },
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" },
    ],
    active_roles: [],
  },
  {
    ticket_id: 3,
    ticket_key: "TKT-0003",
    project: "nostromo-hq",
    status: "succeeded",
    pid: 4103,
    exit_code: 0,
    started_at: "2026-12-10T01:40:00Z",
    finished_at: "2026-12-10T02:10:00Z",
    log_file: "/tmp/crew-tkt3.log",
    log_tail: "Shipped cleanly",
    stage_history: [],
    active_roles: [],
  },
];

let maxConcurrentCrews = 2;
const patchCalls = [];
let nextPatchHandler = null;
let ticketsOverviewFetchCount = 0;

function buildTicketsPayload() {
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

function buildDashboardPayload() {
  return {
    generated_at: "2026-12-10T04:30:00Z",
    git_commit: "f929bfc",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: buildTicketsPayload(),
    crew: {
      status: "ok",
      error: null,
      active_projects: [],
      max_concurrent_crews: maxConcurrentCrews,
      runs: crewRuns,
    },
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();

  if (path.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  if (path === "/api/tickets" && method === "GET") {
    ticketsOverviewFetchCount += 1;
    return { ok: true, status: 200, async json() { return buildTicketsPayload(); } };
  }
  const statusMatch = /^\/api\/tickets\/(\d+)\/status$/.exec(path);
  if (statusMatch && method === "PATCH") {
    const id = statusMatch[1];
    const body = JSON.parse(opts.body || "{}");
    patchCalls.push({ id, body });
    if (nextPatchHandler) {
      const handler = nextPatchHandler;
      nextPatchHandler = null;
      return handler(id, body);
    }
    const prev = ticketsById[id];
    const updated = {
      ...prev,
      status: body.status,
      // Deliberately SAME timestamp as failed run finished_at to probe same-second clearing!
      updated_at: "2026-12-10T02:00:00Z",
      context: [
        ...(prev.context || []),
        {
          id: 500 + patchCalls.length,
          ticket_id: Number(id),
          role: "system",
          kind: "status_change",
          content: `Status changed from ${prev.status} to ${body.status}`,
          artifact_path: null,
          created_at: "2026-12-10T02:00:00Z",
        },
      ],
    };
    ticketsById[id] = updated;
    return { ok: true, status: 200, async json() { return updated; } };
  }
  const startMatch = /^\/api\/tickets\/(\d+)\/start-crew$/.exec(path);
  if (startMatch && method === "POST") {
    const id = Number(startMatch[1]);
    return {
      ok: true,
      status: 202,
      async json() {
        return {
          ticket_id: id,
          ticket_key: ticketsById[id].ticket_key,
          project: "nostromo-hq",
          status: "running",
          pid: 9901,
          started_at: "2026-12-10T04:40:00Z",
          log_file: `/tmp/crew-${id}-new.log`,
          log_tail: "Starting crew...",
          stage_history: [],
          active_roles: ["boss"],
        };
      },
    };
  }
  const ticketMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (ticketMatch && method === "GET") {
    const detail = ticketsById[ticketMatch[1]];
    return {
      ok: Boolean(detail),
      status: detail ? 200 : 404,
      async json() { return detail || { detail: "Not found" }; },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout: mockSetTimeout,
    clearTimeout: mockClearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: mockSetTimeout,
  clearTimeout: mockClearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

function getTicketCardByKey(key) {
  return byId["boss-ticket-list"].children.find((c) => c.textContent.includes(key));
}
function getStatusFilterButton(statusKey) {
  return byId["boss-tickets-status-bar"].children.find(
    (b) => b.getAttribute("data-status") === statusKey
  );
}

(async () => {
  vm.runInNewContext(appJs, sandbox);
  await flush();

  const reopenBtn = byId["boss-reopen-ticket-btn"];
  const startBtn = byId["boss-start-crew-btn"];
  const noticeEl = byId["boss-crew-notice"];
  const frictionEl = byId["boss-crew-friction"];
  const stepperEl = byId["boss-crew-stepper"];
  const logBoxEl = byId["boss-crew-log-box"];
  const crewBadgeEl = byId["boss-crew-status-badge"];
  const ticketStatusEl = byId["boss-ticket-status"];

  // 1. Visibility across all 5 statuses
  // Initial selection prefers first open ticket (TKT-0004)
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0004");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), true, "Open must hide Reopen Ticket");

  getTicketCardByKey("TKT-0005").click();
  await flush();
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    true,
    "In Progress must hide Reopen Ticket"
  );

  getTicketCardByKey("TKT-0006").click();
  await flush();
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    true,
    "In Review must hide Reopen Ticket"
  );

  // Done ticket shows enabled Reopen Ticket beside quiet disabled Completed
  getTicketCardByKey("TKT-0003").click();
  await flush();
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false, "Done must show Reopen Ticket");
  assert.strictEqual(reopenBtn.disabled, false, "Done Reopen Ticket must be enabled");
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);

  // Blocked ticket shows enabled Reopen Ticket + conflict banner
  getTicketCardByKey("TKT-0001").click();
  await flush();
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    false,
    "Blocked must show Reopen Ticket"
  );
  assert.strictEqual(reopenBtn.disabled, false);
  assert.strictEqual(
    frictionEl.classList.contains("hidden"),
    false,
    "Pre-reopen conflict banner visible"
  );
  assert.strictEqual(stepperEl.classList.contains("hidden"), false, "Pre-reopen stepper visible");
  assert.strictEqual(logBoxEl.classList.contains("hidden"), false, "Pre-reopen log box visible");
  assert.ok(
    crewBadgeEl.textContent.includes("Last run failed"),
    "Failed badge visible before reopen"
  );

  // Busy slots check: All Crews Busy MUST keep Reopen Ticket enabled on Blocked & Done
  crewRuns.push(
    {
      ticket_id: 5,
      ticket_key: "TKT-0005",
      project: "nostromo-hq",
      status: "running",
      started_at: "2026-12-10T04:00:00Z",
      active_roles: ["dev"],
      stage_history: [],
    },
    {
      ticket_id: 6,
      ticket_key: "TKT-0006",
      project: "nostromo-hq",
      status: "running",
      started_at: "2026-12-10T04:01:00Z",
      active_roles: ["qa"],
      stage_history: [],
    }
  );
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(startBtn.textContent, "All Crews Busy");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false);
  assert.strictEqual(
    reopenBtn.disabled,
    false,
    "Reopen Ticket must stay enabled when all crew slots busy"
  );

  // Active crew run on THIS blocked ticket MUST disable Reopen Ticket with dark-mode data-tooltip
  crewRuns.push({
    ticket_id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    status: "running",
    started_at: "2026-12-10T04:05:00Z",
    active_roles: ["dev"],
    stage_history: [],
  });
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(
    reopenBtn.disabled,
    true,
    "Reopen Ticket disabled when this ticket has running crew"
  );
  assert.ok(
    (reopenBtn.getAttribute("data-tooltip") || "").includes("active"),
    "Dark-mode data-tooltip explains disabled state"
  );
  assert.strictEqual(reopenBtn.hasAttribute("title"), false, "Zero native title attribute");

  // Remove the running crews so slots are free again
  crewRuns = crewRuns.filter((r) => r.status !== "running");
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(reopenBtn.disabled, false);

  // 2. Probe 1 (Duplicate-click & slow network) + Probe 2 (Mid-flight ticket switch isolation)
  let resolveSlowPatchA;
  nextPatchHandler = (id, body) =>
    new Promise((resolve) => {
      resolveSlowPatchA = () => {
        const prev = ticketsById[id];
        const updated = {
          ...prev,
          status: body.status,
          updated_at: "2026-12-10T02:00:00Z", // same second as failed run finished_at!
          context: [
            {
              id: 501,
              ticket_id: Number(id),
              role: "system",
              kind: "status_change",
              content: "Status changed from blocked to open",
              artifact_path: null,
              created_at: "2026-12-10T02:00:00Z",
            },
          ],
        };
        ticketsById[id] = updated;
        resolve({ ok: true, status: 200, async json() { return updated; } });
      };
    });

  // Select TKT-0002 (Blocked B) and click Reopen 3 times rapidly while in-flight
  getTicketCardByKey("TKT-0002").click();
  await flush();
  reopenBtn.click();
  reopenBtn.click();
  reopenBtn.click();
  assert.strictEqual(patchCalls.length, 1, "Rapid clicks must send strictly 1 PATCH");
  assert.strictEqual(reopenBtn.disabled, true);
  assert.strictEqual(reopenBtn.textContent, "Reopening…");
  assert.strictEqual(reopenBtn.getAttribute("aria-busy"), "true");
  assert.strictEqual(startBtn.disabled, true, "Start Crew locked while reopening");

  // Switch to TKT-0001 (Blocked A) BEFORE TKT-0002's PATCH resolves
  getTicketCardByKey("TKT-0001").click();
  await flush();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(
    reopenBtn.textContent,
    "Reopen Ticket",
    "Ticket A must not inherit Ticket B Reopening… label"
  );
  assert.strictEqual(reopenBtn.disabled, false, "Ticket A must remain enabled");
  assert.strictEqual(reopenBtn.getAttribute("aria-busy"), "false");

  // Resolve TKT-0002's PATCH while TKT-0001 is selected
  resolveSlowPatchA();
  await flush();
  assert.strictEqual(
    byId["boss-ticket-key"].textContent,
    "TKT-0001",
    "Ticket A detail must not be clobbered"
  );
  assert.strictEqual(ticketStatusEl.textContent, "Blocked");
  assert.strictEqual(
    getStatusFilterButton("blocked").textContent,
    "Blocked (1)",
    "Counts updated for Ticket B"
  );
  assert.strictEqual(
    getStatusFilterButton("open").textContent,
    "Open (2)",
    "Open count incremented"
  );

  // 3. Probe 3 (Same-second conflict banner clearing) & Probe 4 (Blocked filter + timer + focus)
  getStatusFilterButton("blocked").click();
  assert.strictEqual(getStatusFilterButton("blocked").textContent, "Blocked (1)");

  // Focus reopenBtn before clicking to verify focus migration to Start Crew
  reopenBtn.focus();
  const prevOverviewFetches = ticketsOverviewFetchCount;
  reopenBtn.click();
  await flush();

  assert.strictEqual(
    ticketsOverviewFetchCount > prevOverviewFetches,
    true,
    "Authoritative GET /api/tickets refresh fired"
  );
  assert.strictEqual(
    byId["boss-ticket-key"].textContent,
    "TKT-0001",
    "Reopened ticket stays selected under Blocked filter"
  );
  assert.strictEqual(ticketStatusEl.textContent, "Open");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), true, "Reopen Ticket hides once Open");
  assert.strictEqual(startBtn.disabled, false, "Start Crew enabled after reopen");
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(
    documentMock.activeElement,
    startBtn,
    "Focus moves cleanly from hidden Reopen btn to Start Crew"
  );

  // Same-second conflict banner, stepper, log box, and failed badge ALL cleared
  assert.strictEqual(
    frictionEl.classList.contains("hidden"),
    true,
    "Same-second conflict banner cleared"
  );
  assert.strictEqual(stepperEl.classList.contains("hidden"), true, "Pre-reopen stepper cleared");
  assert.strictEqual(logBoxEl.classList.contains("hidden"), true, "Pre-reopen log box cleared");
  assert.strictEqual(crewBadgeEl.textContent, "Ready", "Failed badge reset to Ready");

  // Counts updated: Blocked (0), Open (3)
  assert.strictEqual(getStatusFilterButton("blocked").textContent, "Blocked (0)");
  assert.strictEqual(getStatusFilterButton("open").textContent, "Open (3)");

  // Full Timeline shows humanized Status Change (no raw snake_case)
  byId["boss-dialogue-mode-all"].click();
  const timelineText = byId["boss-dialogue-thread"].textContent;
  assert.ok(timelineText.includes("Status Change"), "Timeline shows Status Change label");
  assert.ok(
    timelineText.includes("Status changed from Blocked to Open"),
    "Timeline humanizes status_change content"
  );
  assert.strictEqual(
    timelineText.includes("status_change"),
    false,
    "No raw snake_case in timeline"
  );

  // Confirmation notice is .alert-ok with role="status" and auto-dismisses cleanly
  assert.strictEqual(noticeEl.classList.contains("hidden"), false);
  assert.strictEqual(noticeEl.classList.contains("alert-ok"), true);
  assert.strictEqual(noticeEl.getAttribute("role"), "status");
  assert.ok(noticeEl.textContent.includes("Reopened TKT-0001 to Open"));

  // Auto-dismiss timer clears notice cleanly
  runScheduledTimers(4000);
  assert.strictEqual(
    noticeEl.classList.contains("hidden"),
    true,
    "Confirmation notice auto-dismisses after TTL"
  );

  // Probe 3 part B: A NEW failed crew run later on reopened TKT-0001 MUST NOT be suppressed
  crewRuns.unshift({
    ticket_id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    status: "failed",
    pid: 9999,
    exit_code: 1,
    started_at: "2026-12-10T04:45:00Z",
    finished_at: "2026-12-10T04:50:00Z",
    log_file: "/tmp/crew-tkt1-run2.log",
    log_tail: "QA failed cycle 3",
    current_stage: "QA-C3",
    friction_summary: "Escalated (3/3): QA failed cycle 3",
    failure_reason: "QA failed cycle 3",
    stage_history: [{ stage: "QA-C3", role: "qa", step: "verify", cycle: 3, status: "failed" }],
    active_roles: [],
  });
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(
    frictionEl.classList.contains("hidden"),
    false,
    "New failed run after reopen MUST appear"
  );
  assert.ok(
    crewBadgeEl.textContent.includes("Last run failed"),
    "New failure badge appears normally"
  );

  // 4. Probe 5 (Error recovery) + Done ticket reopen + timer cancellation on ticket switch
  getStatusFilterButton("").click();
  getTicketCardByKey("TKT-0003").click();
  await flush();
  assert.strictEqual(ticketStatusEl.textContent, "Done");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false);

  // Inject 502 error on first reopen click
  nextPatchHandler = async () => ({
    ok: false,
    status: 502,
    async json() {
      return { detail: "Tickets service unreachable at http://127.0.0.1:8081" };
    },
  });
  reopenBtn.click();
  await flush();
  assert.strictEqual(ticketStatusEl.textContent, "Done", "Status preserved on error");
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    false,
    "Button remains visible on error"
  );
  assert.strictEqual(reopenBtn.disabled, false, "Button restored enabled for immediate retry");
  assert.strictEqual(reopenBtn.textContent, "Reopen Ticket");
  assert.strictEqual(reopenBtn.getAttribute("aria-busy"), "false");
  assert.strictEqual(noticeEl.classList.contains("alert-danger"), true, "Error uses alert-danger");
  assert.strictEqual(noticeEl.getAttribute("role"), "alert", "Error notice uses role=alert");
  assert.ok(noticeEl.textContent.includes("Tickets service unreachable"));

  // Immediate retry succeeds on Done ticket — simulate Chromium blurring disabled button to body
  let resolveDonePatch = null;
  nextPatchHandler = (id) =>
    new Promise((resolve) => {
      resolveDonePatch = () => {
        const updated = {
          ...ticketsById[id],
          status: "open",
          updated_at: "2026-12-10T04:55:00Z",
          context: [
            {
              id: 502,
              ticket_id: Number(id),
              role: "system",
              kind: "status_change",
              content: "Status changed from done to open",
              artifact_path: null,
              created_at: "2026-12-10T04:55:00Z",
            },
          ],
        };
        ticketsById[id] = updated;
        resolve({ ok: true, status: 200, async json() { return updated; } });
      };
    });
  reopenBtn.focus();
  reopenBtn.click();
  // Real Chromium blurs a button to document.body immediately when disabled=true is set
  documentMock.activeElement = documentMock.body;
  resolveDonePatch();
  await flush();
  assert.strictEqual(ticketStatusEl.textContent, "Open");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), true);
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(
    documentMock.activeElement,
    startBtn,
    "Focus still migrates to Start Crew when disabled button blurred to document.body"
  );
  assert.strictEqual(noticeEl.classList.contains("alert-ok"), true);
  assert.strictEqual(getStatusFilterButton("done").textContent, "Done (0)");

  // Switch tickets BEFORE confirmation timer fires -> timer cancelled, no stale notice on return
  assert.strictEqual(countScheduledTimers(4000), 1);
  getTicketCardByKey("TKT-0004").click();
  await flush();
  assert.strictEqual(
    countScheduledTimers(4000),
    0,
    "Switching tickets cancels pending reopen auto-dismiss timer"
  );
  getTicketCardByKey("TKT-0003").click();
  await flush();
  assert.strictEqual(
    noticeEl.classList.contains("hidden"),
    true,
    "No stale confirmation notice upon returning"
  );

  console.log("NODE_REOPEN_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    script_path = tmp_path / "reopen_harness.js"
    script_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(script_path), str(app_js_path), str(BOSS_MOCK_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_REOPEN_OK" in proc.stdout
