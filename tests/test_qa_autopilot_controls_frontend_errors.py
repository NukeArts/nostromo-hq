"""QA GÖDEL Check frontend error, notice, and timer-cancellation tests for Autopilot controls."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._qa_autopilot_helpers import (
    _DOM_HARNESS_PREAMBLE,
)
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def test_godel_probe5_notice_coexistence_non_json_errors_and_202_triggered_timer(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Crew+Autopilot notice coexistence, non-JSON 502 & 202 Triggered timer."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
const currentAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};

let nextPostHandler = null;
const scheduledTimers = [];

function buildDashboard() {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: {
      status: "degraded",
      error: "Crew log directory degraded",
      active_projects: [],
      max_concurrent_crews: 2,
      runs: [],
    },
    autopilot: { ...currentAutopilot },
  };
}

async function fetchMock(url, opts = {}) {
  if (url.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboard(); } };
  }
  if (nextPostHandler) {
    const h = nextPostHandler;
    nextPostHandler = null;
    return await h(url, opts);
  }
  throw new Error(`Unexpected fetch: ${url}`);
}

const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, ms) {
    const entry = { id: scheduledTimers.length + 1, fn, ms, cleared: false };
    scheduledTimers.push(entry);
    return entry.id;
  },
  clearTimeout(id) {
    const entry = scheduledTimers.find((t) => t.id === id);
    if (entry) entry.cleared = true;
  },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const ovNotice = byId.get("overview-active-crews-notice");
  const bossNotice = byId.get("boss-active-crews-notice");
  const ovMeta = byId.get("overview-autopilot-meta");
  const bossMeta = byId.get("boss-autopilot-meta");
  const ovDot = byId.get("overview-autopilot-dot");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const refreshBtn = byId.get("refresh-btn");

  // 1. Initial degraded crew notice (role="status", non-danger)
  assert.strictEqual(ovNotice.classList.contains("hidden"), false);
  assert.strictEqual(ovNotice.classList.contains("alert-danger"), false);
  assert.strictEqual(ovNotice.getAttribute("role"), "status");
  assert.ok(ovNotice.textContent.includes("Crew log directory degraded"));

  // 2. Non-JSON 502 Bad Gateway error from POST /api/autopilot combines with crew notice
  nextPostHandler = async () => ({
    ok: false,
    status: 502,
    async json() { throw new SyntaxError("Unexpected token < in JSON"); },
  });
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();

  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovNotice.classList.contains("alert-danger"), true);
  assert.strictEqual(ovNotice.getAttribute("role"), "alert");
  assert.ok(ovNotice.textContent.includes("Crew log directory degraded"));
  assert.ok(ovNotice.textContent.includes("HTTP 502"));
  assert.strictEqual(bossNotice.textContent, ovNotice.textContent);

  // 3. Subsequent poll preserves combined error notice without clearing Autopilot error
  refreshBtn.click();
  await flush();
  assert.ok(ovNotice.textContent.includes("HTTP 502"));

  // 4. Network TypeError (same-realm as browser fetch) on Sweep Now updates error cleanly
  nextPostHandler = async () => {
    throw vm.runInContext('new TypeError("Failed to fetch")', ctx);
  };
  ovSweep.click();
  await flush();
  assert.ok(ovNotice.textContent.includes("Failed to fetch"));
  assert.strictEqual(ovSweep.disabled, false);

  // 5. 202 Accepted with sweep_running=false clears Autopilot error (preserving crew warning)
  //    and shows "Triggered" feedback until timeout elapses
  nextPostHandler = async () => ({
    ok: true,
    status: 202,
    async json() { return { ...currentAutopilot, sweep_running: false }; },
  });
  ovSweep.click();
  await flush();

  assert.strictEqual(ovNotice.classList.contains("alert-danger"), false);
  assert.strictEqual(ovNotice.getAttribute("role"), "status");
  assert.strictEqual(ovNotice.textContent, "Crew log directory degraded");
  assert.strictEqual(ovMeta.textContent, "Triggered");
  assert.strictEqual(bossMeta.textContent, "Triggered");
  assert.strictEqual(ovDot.classList.contains("is-sweeping"), true);

  // Fire the 4000ms Triggered feedback timer
  const feedbackTimer = scheduledTimers.find((t) => t.ms === 4000 && !t.cleared);
  assert.ok(feedbackTimer, "Expected 4000ms Triggered feedback timeout");
  feedbackTimer.fn();
  assert.match(ovMeta.textContent, /^Next \d{2}:\d{2}$/);
  assert.strictEqual(bossMeta.textContent, ovMeta.textContent);
  assert.strictEqual(ovDot.classList.contains("is-active"), true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_notice_and_202.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Notice/202 feedback probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_godel_probe10_failed_post_mid_mutation_poll_and_triggered_timer_cancellation(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 10: Failed POST + mid-mutation poll preserves error & cancels Triggered timer."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
let serverAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};
let dashboardCrewRuns = [];

function buildDashboard(autopilotSnapshot, crewRuns) {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: crewRuns },
    autopilot: autopilotSnapshot,
  };
}

let holdNextPost = false;
let failNextPost = false;
let releaseHeldPost = null;
let holdNextDashboard = false;
let releaseHeldDashboard = null;
let nextTriggerReturnsSweeping = false;

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    const snap = { ...serverAutopilot };
    const crewSnap = [...dashboardCrewRuns];
    if (holdNextDashboard) {
      holdNextDashboard = false;
      return new Promise((resolve) => {
        releaseHeldDashboard = () =>
          resolve({
            ok: true,
            status: 200,
            async json() { return buildDashboard(snap, crewSnap); },
          });
      });
    }
    return { ok: true, status: 200, async json() { return buildDashboard(snap, crewSnap); } };
  }
  if (method === "POST" && url === "/api/autopilot") {
    const body = JSON.parse(opts.body);
    const shouldFail = failNextPost;
    failNextPost = false;
    const respond = () => {
      if (shouldFail) {
        return {
          ok: false,
          status: 503,
          async json() { return { detail: "Disk read-only while writing PAUSED" }; },
        };
      }
      serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
      const snap = { ...serverAutopilot };
      return { ok: true, status: 200, async json() { return snap; } };
    };
    if (holdNextPost) {
      holdNextPost = false;
      return new Promise((resolve) => {
        releaseHeldPost = () => resolve(respond());
      });
    }
    return respond();
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    serverAutopilot = { ...serverAutopilot, sweep_running: nextTriggerReturnsSweeping };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 202, async json() { return snap; } };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
}

let pendingTimers = new Map();
let nextTimerId = 1;
const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, _ms) {
    const id = nextTimerId++;
    pendingTimers.set(id, fn);
    return id;
  },
  clearTimeout(id) {
    pendingTimers.delete(id);
  },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const bossSwitch = byId.get("boss-autopilot-switch");
  const ovLabel = byId.get("overview-autopilot-label");
  const ovMeta = byId.get("overview-autopilot-meta");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const ovNotice = byId.get("overview-active-crews-notice");
  const bossNotice = byId.get("boss-active-crews-notice");
  const ovBadge = byId.get("overview-active-crews-badge");
  const refreshBtn = byId.get("refresh-btn");

  // Scenario A: Failing POST + mid-mutation poll capturing drifted autopilot + active crew
  holdNextPost = true;
  failNextPost = true;
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.ok(releaseHeldPost, "Expected failing POST to be in flight");

  // While POST is in flight, server drifts externally (paused=true) and a crew becomes active
  serverAutopilot = { ...serverAutopilot, enabled: false, paused: true };
  dashboardCrewRuns = [
    {
      ticket_key: "TKT-0039",
      project: "nostromo-hq",
      status: "running",
      crew_id: "Crew 1",
      started_at: "2026-12-12T13:19:00+01:00",
    },
  ];
  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected mid-mutation poll to be in flight");

  // Failing POST completes -> UI reverts to Active, displays 503 error notice
  releaseHeldPost();
  releaseHeldPost = null;
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(bossSwitch.checked, true);
  assert.ok(ovNotice.textContent.includes("Disk read-only"));
  assert.ok(bossNotice.textContent.includes("Disk read-only"));

  // Mid-mutation poll now resolves -> autopilot snapshot MUST be discarded,
  // crew panel MUST still update to 1/2 Active, and error notice MUST survive!
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();
  assert.strictEqual(
    ovSwitch.checked,
    true,
    "Mid-mutation poll after failed POST clobbered reverted switch state!"
  );
  assert.strictEqual(ovBadge.textContent, "1 / 2 Active");
  assert.ok(ovNotice.textContent.includes("Disk read-only"));
  assert.ok(bossNotice.textContent.includes("Disk read-only"));

  // Next fresh poll (started AFTER mutation finished) MUST sync to authoritative server state
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");

  // Scenario B: Slow pre-mutation poll across a rapid Resume -> Pause -> Resume chain
  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected slow pre-chain poll in flight");

  // Resume -> Pause -> Resume rapidly
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");

  // Pre-chain slow poll (captured Paused) resolves last -> must NOT revert Active
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");

  // Scenario C: 202 "Triggered" feedback timer cancels when fresh poll sees sweep_running=true
  nextTriggerReturnsSweeping = false;
  pendingTimers.clear();
  ovSweep.click();
  await flush();
  assert.strictEqual(ovMeta.textContent, "Triggered");
  assert.strictEqual(pendingTimers.size, 1, "Expected 4s Triggered feedback timer to be armed");

  serverAutopilot = { ...serverAutopilot, sweep_running: true };
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(
    pendingTimers.size,
    0,
    "Expected Triggered timer to be cancelled once sweep_running=true arrived"
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_failed_post_and_timers.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Failed-POST/timer probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
