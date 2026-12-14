"""QA GÖDEL Check frontend poll-vs-mutation race tests for Autopilot controls."""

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


def test_godel_probe1_stale_dashboard_poll_does_not_clobber_newer_autopilot_mutation(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Slow /api/dashboard started before Pause/Sweep Now must not revert UI."""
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

function buildDashboard(autopilotSnapshot) {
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
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    autopilot: autopilotSnapshot,
  };
}

let holdNextDashboard = false;
let releaseHeldDashboard = null;

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    const snapshot = { ...serverAutopilot };
    if (holdNextDashboard) {
      holdNextDashboard = false;
      return new Promise((resolve) => {
        releaseHeldDashboard = () =>
          resolve({ ok: true, status: 200, async json() { return buildDashboard(snapshot); } });
      });
    }
    return { ok: true, status: 200, async json() { return buildDashboard(snapshot); } };
  }
  if (method === "POST" && url === "/api/autopilot") {
    const body = JSON.parse(opts.body);
    serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 200, async json() { return snap; } };
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    serverAutopilot = { ...serverAutopilot, sweep_running: true };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 202, async json() { return snap; } };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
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
  setTimeout(fn, _ms) { return setTimeout(fn, 10); },
  clearTimeout(id) { clearTimeout(id); },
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
  const bossLabel = byId.get("boss-autopilot-label");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const bossSweep = byId.get("boss-autopilot-sweep-btn");
  const refreshBtn = byId.get("refresh-btn");

  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(bossSwitch.checked, true);

  // Scenario A: Background poll starts while Active -> User Pauses & POST completes ->
  // Earlier stale /api/dashboard resolves -> UI MUST stay Paused (not snap back to Active!)
  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected slow dashboard poll to be in flight");

  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");

  // Release stale poll that captured enabled=true before pause
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovSwitch.checked,
    false,
    "Stale in-flight /api/dashboard poll clobbered Overview switch back to Active!"
  );
  assert.strictEqual(
    bossSwitch.checked,
    false,
    "Stale in-flight /api/dashboard poll clobbered #boss switch back to Active!"
  );
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // Scenario B: Resume -> slow poll starts while sweep_running=false -> User clicks Sweep Now ->
  // POST /trigger resolves with sweep_running=true -> Stale poll resolves -> UI MUST stay Sweeping!
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovSweep.disabled, false);

  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard);

  bossSweep.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);

  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovLabel.textContent,
    "Autopilot · Sweeping",
    "Stale in-flight /api/dashboard poll clobbered Sweeping state back to Active!"
  );
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_stale_poll.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Stale-poll race regression failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_godel_probe6_mid_mutation_dashboard_poll_does_not_clobber_autopilot_state(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6: /api/dashboard started WHILE POST is in flight must not revert state."""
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

function buildDashboard(autopilotSnapshot) {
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
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    autopilot: autopilotSnapshot,
  };
}

let holdNextPost = false;
let releaseHeldPost = null;
let holdNextDashboard = false;
let releaseHeldDashboard = null;

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    const snapshot = { ...serverAutopilot };
    if (holdNextDashboard) {
      holdNextDashboard = false;
      return new Promise((resolve) => {
        releaseHeldDashboard = () =>
          resolve({ ok: true, status: 200, async json() { return buildDashboard(snapshot); } });
      });
    }
    return { ok: true, status: 200, async json() { return buildDashboard(snapshot); } };
  }
  if (method === "POST" && url === "/api/autopilot") {
    const body = JSON.parse(opts.body);
    if (holdNextPost) {
      holdNextPost = false;
      return new Promise((resolve) => {
        releaseHeldPost = () => {
          serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
          const snap = { ...serverAutopilot };
          resolve({ ok: true, status: 200, async json() { return snap; } });
        };
      });
    }
    serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 200, async json() { return snap; } };
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    if (holdNextPost) {
      holdNextPost = false;
      return new Promise((resolve) => {
        releaseHeldPost = () => {
          serverAutopilot = { ...serverAutopilot, sweep_running: true };
          const snap = { ...serverAutopilot };
          resolve({ ok: true, status: 202, async json() { return snap; } });
        };
      });
    }
    serverAutopilot = { ...serverAutopilot, sweep_running: true };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 202, async json() { return snap; } };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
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
  setTimeout(fn, _ms) { return setTimeout(fn, 10); },
  clearTimeout(id) { clearTimeout(id); },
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
  const bossLabel = byId.get("boss-autopilot-label");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const bossSweep = byId.get("boss-autopilot-sweep-btn");
  const refreshBtn = byId.get("refresh-btn");

  // Scenario A: POST /api/autopilot (Pause) starts and is in flight ->
  // WHILE POST is in flight (server still has enabled=true), /api/dashboard poll starts ->
  // POST completes FIRST (UI -> Paused) ->
  // Concurrent /api/dashboard poll resolves AFTER POST -> UI MUST stay Paused!
  holdNextPost = true;
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.ok(releaseHeldPost, "Expected POST /api/autopilot to be in flight");

  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected mid-mutation /api/dashboard poll to be in flight");

  // POST completes first and updates authoritative state to Paused
  releaseHeldPost();
  releaseHeldPost = null;
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");

  // Mid-mutation dashboard poll (which captured pre-pause enabled=true) resolves last
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovSwitch.checked,
    false,
    "Mid-mutation /api/dashboard poll clobbered Overview switch from Paused back to Active!"
  );
  assert.strictEqual(
    bossSwitch.checked,
    false,
    "Mid-mutation /api/dashboard poll clobbered #boss switch from Paused back to Active!"
  );
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // Scenario B: Resume, then Sweep Now POST starts -> mid-mutation poll starts ->
  // Trigger POST completes (Sweeping) -> mid-mutation poll resolves (Active) -> MUST stay Sweeping!
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovSweep.disabled, false);

  holdNextPost = true;
  bossSweep.click();
  await flush();
  assert.ok(releaseHeldPost, "Expected POST /api/autopilot/trigger to be in flight");

  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected mid-trigger /api/dashboard poll to be in flight");

  releaseHeldPost();
  releaseHeldPost = null;
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);

  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovLabel.textContent,
    "Autopilot · Sweeping",
    "Mid-trigger /api/dashboard poll clobbered Sweeping state back to Active!"
  );
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // Scenario C: Subsequent fresh poll (started AFTER mutation finished) MUST update state normally
  serverAutopilot = { ...serverAutopilot, sweep_running: false };
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");
  assert.strictEqual(ovSweep.disabled, false);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_mid_mutation_poll.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Mid-mutation poll race regression failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
