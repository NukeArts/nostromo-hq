"""QA GÖDEL Check backend, systemd, and filesystem edge-case tests for Autopilot controls."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import collect_autopilot_status
from nostromo_hq.config import DashboardSettings
from tests._qa_autopilot_helpers import (
    _DOM_HARNESS_PREAMBLE,
    _completed,
    _stub_non_autopilot_collectors,
)
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def test_godel_probe2_unreadable_autopilot_state_dir_never_causes_http_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 2: chmod 000 state_dir must not crash GET /api/autopilot or /dashboard."""
    if os.geteuid() == 0:
        pytest.skip("Root ignores chmod 000 permission restrictions")

    locked_dir = tmp_path / "locked-autopilot"
    locked_dir.mkdir()
    os.chmod(locked_dir, 0o000)

    try:
        settings = make_settings(
            tmp_path,
            ensure_workspace=True,
            crew_log_dir=tmp_path / "crew-logs",
            autopilot_state_dir=locked_dir,
            subprocess_timeout=2.5,
        )
        monkeypatch.setattr(
            "nostromo_hq.collectors.autopilot.subprocess.run",
            lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
        )
        _stub_non_autopilot_collectors(monkeypatch)

        client = TestClient(create_app(settings), raise_server_exceptions=False)

        r_ap = client.get("/api/autopilot")
        assert r_ap.status_code == 200, (
            f"Unreadable autopilot_state_dir caused HTTP {r_ap.status_code} on GET /api/autopilot"
        )

        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200, (
            f"Unreadable autopilot_state_dir crashed /api/dashboard with HTTP {r_dash.status_code}"
        )

        r_post = client.post("/api/autopilot", json={"enabled": False})
        assert r_post.status_code == 503, (
            f"Expected 503 on unwritable pause dir, got HTTP {r_post.status_code}"
        )
    finally:
        os.chmod(locked_dir, 0o700)


def test_godel_probe3_pause_sentinel_filesystem_paradoxes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 3: PAUSED dir, file-as-state-dir, and broken symlink must never return 500."""
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )

    # Case A: PAUSED is a directory
    dir_case = tmp_path / "case-dir"
    (dir_case / "PAUSED").mkdir(parents=True)
    client_a = TestClient(
        create_app(
            make_settings(
                tmp_path,
                ensure_workspace=True,
                crew_log_dir=tmp_path / "crew-logs",
                autopilot_state_dir=dir_case,
                subprocess_timeout=2.5,
            )
        ),
        raise_server_exceptions=False,
    )
    r_get_a = client_a.get("/api/autopilot")
    assert r_get_a.status_code == 200
    assert r_get_a.json()["paused"] is True
    assert client_a.post("/api/autopilot/trigger").status_code == 409
    # Attempting to unlink a directory returns 503 (never 500)
    r_resume_a = client_a.post("/api/autopilot", json={"enabled": True})
    assert r_resume_a.status_code == 503

    # Case B: autopilot_state_dir itself is a regular file
    file_as_dir = tmp_path / "not-a-directory"
    file_as_dir.write_text("oops", encoding="utf-8")
    client_b = TestClient(
        create_app(
            make_settings(
                tmp_path,
                ensure_workspace=True,
                crew_log_dir=tmp_path / "crew-logs",
                autopilot_state_dir=file_as_dir,
                subprocess_timeout=2.5,
            )
        ),
        raise_server_exceptions=False,
    )
    r_get_b = client_b.get("/api/autopilot")
    assert r_get_b.status_code == 200
    assert r_get_b.json()["paused"] is False
    r_pause_b = client_b.post("/api/autopilot", json={"enabled": False})
    assert r_pause_b.status_code == 503

    # Case C: PAUSED is a broken symlink pointing to a missing parent dir
    sym_case = tmp_path / "case-symlink"
    sym_case.mkdir()
    broken_link = sym_case / "PAUSED"
    broken_link.symlink_to(tmp_path / "nonexistent-parent" / "PAUSED")
    client_c = TestClient(
        create_app(
            make_settings(
                tmp_path,
                ensure_workspace=True,
                crew_log_dir=tmp_path / "crew-logs",
                autopilot_state_dir=sym_case,
                subprocess_timeout=2.5,
            )
        ),
        raise_server_exceptions=False,
    )
    assert client_c.get("/api/autopilot").status_code == 200
    # Touching a broken symlink whose target parent does not exist -> 503 (never 500)
    assert client_c.post("/api/autopilot", json={"enabled": False}).status_code == 503
    # Resuming cleanly unlinks the dangling symlink -> 200
    r_resume_c = client_c.post("/api/autopilot", json={"enabled": True})
    assert r_resume_c.status_code == 200
    assert not broken_link.is_symlink()


def test_godel_probe4_foreign_timer_units_corrupt_json_partial_timeout_and_stdout_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 4: Never borrow foreign unit timestamps; preserve state on partial timeout."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )

    # Case 1: list-timers contains ONLY an unrelated timer unit -> must NOT borrow its timestamps
    def foreign_unit_run(cmd: list[str], **kwargs: Any) -> Any:
        assert kwargs.get("timeout") == settings.subprocess_timeout
        if "list-timers" in cmd:
            return _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "unrelated-backup.timer",
                            "next": 1797078300_000000,
                            "last": 1797077560_000000,
                        }
                    ]
                )
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(
                stdout=(
                    "ActiveState=active\n"
                    "SubState=waiting\n"
                    "LastTriggerUSec=n/a\n"
                    "NextElapseUSecRealtime=0\n"
                )
            )
        if "nostromo-autopilot.service" in cmd:
            return _completed(
                stdout="ActiveState=inactive\nSubState=dead\nExecMainStartTimestamp=@1797077560\n"
            )
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", foreign_unit_run)
    status = collect_autopilot_status(settings)
    assert status.timer_active is True
    assert status.next_run_at is None, "Must not borrow timestamps from unrelated-backup.timer"
    assert status.last_run_at is not None
    assert datetime.fromisoformat(status.last_run_at).tzinfo is not None

    # Case 2: Non-list JSON, boolean/negative epoch us, and partial list-timers timeout
    for bad_json in (
        json.dumps({"unit": "nostromo-autopilot.timer", "next": 1797078300_000000}),
        "null",
        "42",
        json.dumps(
            [
                None,
                "noise",
                {"unit": "nostromo-autopilot.timer", "next": True, "last": -500},
            ]
        ),
    ):

        def bad_json_run(cmd: list[str], _payload: str = bad_json, **_kw: Any) -> Any:
            if "list-timers" in cmd:
                return _completed(stdout=_payload)
            if "nostromo-autopilot.timer" in cmd:
                return _completed(stdout="ActiveState=active\nSubState=waiting\n")
            if "nostromo-autopilot.service" in cmd:
                return _completed(stdout="ActiveState=inactive\nSubState=dead\n")
            raise AssertionError(cmd)

        monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", bad_json_run)
        s = collect_autopilot_status(settings)
        assert s.timer_active is True
        assert s.next_run_at is None
        assert s.last_run_at is None

    # Case 3: list-timers times out AFTER timer & service show succeeded -> preserves sweep_running
    def partial_timeout_run(cmd: list[str], **_kw: Any) -> Any:
        if "list-timers" in cmd:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=settings.subprocess_timeout)
        if "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=running\n")
        if "nostromo-autopilot.service" in cmd:
            return _completed(stdout="ActiveState=activating\nSubState=start\n")
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", partial_timeout_run)
    s_partial = collect_autopilot_status(settings)
    assert s_partial.timer_active is True
    assert s_partial.sweep_running is True

    # Case 4: trigger fails with empty stderr + stdout message, forwarding subprocess_timeout
    seen_timeouts: list[float] = []

    def start_stdout_error_run(cmd: list[str], **kwargs: Any) -> Any:
        seen_timeouts.append(kwargs.get("timeout"))
        if "start" in cmd:
            return _completed(
                stdout="Unit nostromo-autopilot.service is masked.",
                stderr="",
                returncode=1,
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=waiting\n")
        if "nostromo-autopilot.service" in cmd:
            return _completed(stdout="ActiveState=inactive\nSubState=dead\n")
        if "list-timers" in cmd:
            return _completed(stdout="[]")
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", start_stdout_error_run)
    client = TestClient(create_app(settings))
    r_trig = client.post("/api/autopilot/trigger")
    assert r_trig.status_code == 503
    assert "masked" in r_trig.json()["detail"]
    assert all(t == settings.subprocess_timeout for t in seen_timeouts)


def test_godel_probe7_real_symlink_loop_state_dir_never_returns_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 7: Real Linux symlink loop (ELOOP) degrades cleanly across all endpoints."""
    loop_a = tmp_path / "ap-loop-a"
    loop_b = tmp_path / "ap-loop-b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)

    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=loop_a,
        subprocess_timeout=2.5,
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )
    _stub_non_autopilot_collectors(monkeypatch)

    client = TestClient(create_app(settings), raise_server_exceptions=False)

    r_get = client.get("/api/autopilot")
    assert r_get.status_code == 200, f"ELOOP crashed GET /api/autopilot: {r_get.status_code}"
    body = r_get.json()
    assert body["paused"] is False
    assert body["enabled"] is True
    assert body["pause_file"].endswith("/ap-loop-a/PAUSED")

    r_dash = client.get("/api/dashboard")
    assert r_dash.status_code == 200, f"ELOOP crashed GET /api/dashboard: {r_dash.status_code}"
    assert r_dash.json()["autopilot"]["pause_file"] == body["pause_file"]

    r_pause = client.post("/api/autopilot", json={"enabled": False})
    assert r_pause.status_code == 503, f"Expected 503 on ELOOP pause, got {r_pause.status_code}"

    r_resume = client.post("/api/autopilot", json={"enabled": True})
    assert r_resume.status_code == 503, f"Expected 503 on ELOOP resume, got {r_resume.status_code}"


def test_godel_probe8_env_whitespace_tilde_and_409_drift_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 8: Whitespace/tilde env parsing + 409 drift recovery via subsequent poll."""
    from nostromo_hq.config import DEFAULT_AUTOPILOT_STATE_DIR

    # 1. Whitespace-only env falls back to default; tilde + spaces expands cleanly
    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", "   \t  ")
    assert DashboardSettings.from_env().autopilot_state_dir == DEFAULT_AUTOPILOT_STATE_DIR

    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", "  ~/custom-autopilot-dir  ")
    expected_expanded = Path("~/custom-autopilot-dir").expanduser()
    assert DashboardSettings.from_env().autopilot_state_dir == expected_expanded

    # 2. UI 409 Conflict drift recovery: subsequent fresh poll updates state without stalling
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
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    autopilot: { ...serverAutopilot },
  };
}

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboard(); } };
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    serverAutopilot = { ...serverAutopilot, sweep_running: true };
    return {
      ok: false,
      status: 409,
      async json() { return { detail: "An Autopilot sweep is already running." }; },
    };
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

  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const ovLabel = byId.get("overview-autopilot-label");
  const bossLabel = byId.get("boss-autopilot-label");
  const ovNotice = byId.get("overview-active-crews-notice");
  const refreshBtn = byId.get("refresh-btn");

  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");
  assert.strictEqual(ovSweep.disabled, false);

  // Trigger returns 409 because sweep already started externally
  ovSweep.click();
  await flush();
  assert.ok(ovNotice.textContent.includes("already running"));

  // Next fresh dashboard poll must NOT be stalled by autopilotMutationSeq and must sync to Sweeping
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_409_recovery.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"409 drift recovery probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_godel_probe9_timestamp_and_systemd_boundary_paradoxes_and_strict_422(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 9: Boolean/overflow epochs, mid-flight service timeout, & non-mutating 422s."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )

    # Case 1: list-timers emits JSON booleans (True is int in Python!), overflow, etc.
    # Must NOT treat True as 1us (1970) or raise OverflowError; fall back to show timestamps.
    def boolean_and_overflow_json_run(cmd: list[str], **_kw: Any) -> Any:
        if "list-timers" in cmd:
            return _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "nostromo-autopilot.timer",
                            "next": True,
                            "last": 10**30,
                        }
                    ]
                )
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(
                stdout=(
                    "ActiveState=active\n"
                    "SubState=waiting\n"
                    "LastTriggerUSec=n/a\n"
                    "NextElapseUSecRealtime=Sat 2026-12-12 13:12:40 UTC\n"
                )
            )
        return _completed(
            stdout=(
                "ActiveState=inactive\n"
                "SubState=dead\n"
                "ExecMainStartTimestamp=Sat 2026-12-12 12:30:00 +05:30\n"
            )
        )

    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run", boolean_and_overflow_json_run
    )
    status_1 = collect_autopilot_status(settings)
    assert status_1.timer_active is True
    assert status_1.sweep_running is False
    assert status_1.next_run_at is not None
    assert datetime.fromisoformat(status_1.next_run_at).year == 2026
    assert status_1.last_run_at is not None
    assert datetime.fromisoformat(status_1.last_run_at).year == 2026

    # Case 2: Pathological @-epoch strings (@nan, @1e30, @-42) and negative/string JSON epochs
    def pathological_ts_run(cmd: list[str], **_kw: Any) -> Any:
        if "list-timers" in cmd:
            return _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "nostromo-autopilot.timer",
                            "next": -5_000_000,
                            "last": "1797077560000000",
                        }
                    ]
                )
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(
                stdout=(
                    "ActiveState=active\n"
                    "SubState=waiting\n"
                    "LastTriggerUSec=@nan\n"
                    "NextElapseUSecRealtime=@1e30\n"
                )
            )
        return _completed(
            stdout=("ActiveState=failed\nSubState=failed\nExecMainStartTimestamp=@-42\n")
        )

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", pathological_ts_run)
    status_2 = collect_autopilot_status(settings)
    assert status_2.timer_active is True
    assert status_2.sweep_running is False
    assert status_2.next_run_at is None
    assert status_2.last_run_at is None

    # Case 3: Mid-flight TimeoutExpired on 2nd subprocess call (service show) after timer succeeded
    def midflight_service_timeout_run(cmd: list[str], **_kw: Any) -> Any:
        if "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=waiting\n")
        if "nostromo-autopilot.service" in cmd:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=settings.subprocess_timeout)
        raise AssertionError("Should not invoke list-timers after service show timed out")

    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run", midflight_service_timeout_run
    )
    status_3 = collect_autopilot_status(settings)
    assert status_3.timer_active is False
    assert status_3.sweep_running is False
    assert status_3.next_run_at is None
    assert status_3.last_run_at is None

    # Case 4: Malformed / strict-bool-violating payloads to POST /api/autopilot return 422
    # and NEVER create or delete the PAUSED file on disk.
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )
    client = TestClient(create_app(settings))
    pause_file = settings.autopilot_state_dir / "PAUSED"
    assert not pause_file.exists()

    bad_payloads: list[Any] = [
        {},
        {"enabled": None},
        {"enabled": 0},
        {"enabled": 1},
        {"enabled": "false"},
        {"enabled": "true"},
        {"enabled": False, "unexpected": True},
        [],
    ]
    for bad in bad_payloads:
        resp = client.post("/api/autopilot", json=bad)
        assert resp.status_code == 422, f"Payload {bad!r} expected 422, got {resp.status_code}"
        assert not pause_file.exists(), f"422 payload {bad!r} mutated PAUSED sentinel!"


def test_godel_probe11_e2e_contract_parity_no_cache_and_zero_host_state_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 11: Live HTTP asset parity, HTML/JS ID wiring, dashboard parity, & isolation."""
    from nostromo_hq.config import DEFAULT_AUTOPILOT_STATE_DIR

    real_host_pause = DEFAULT_AUTOPILOT_STATE_DIR / "PAUSED"
    existed_before = real_host_pause.exists()
    mtime_before = real_host_pause.stat().st_mtime_ns if existed_before else None

    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda cmd, **_kw: (
            _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "nostromo-autopilot.timer",
                            "next": 1797080400000000,
                            "last": 1797079800000000,
                        }
                    ]
                )
            )
            if "list-timers" in cmd
            else _completed(stdout="ActiveState=active\nSubState=waiting\n")
            if "nostromo-autopilot.timer" in cmd
            else _completed(stdout="ActiveState=inactive\nSubState=dead\n")
        ),
    )
    _stub_non_autopilot_collectors(monkeypatch)

    client = TestClient(create_app(settings))

    # 1. Cache-Control: no-cache + content-hash asset parity over real HTTP routes
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert r_index.headers.get("cache-control") == "no-cache"
    html = r_index.text
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None
    assert js_match is not None

    r_css = client.get(css_match.group(0))
    r_css_raw = client.get("/static/styles.css")
    assert r_css.status_code == 200
    assert r_css.headers.get("cache-control") == "no-cache"
    assert r_css_raw.headers.get("cache-control") == "no-cache"
    assert r_css.content == r_css_raw.content
    assert css_match.group(1) == hashlib.sha256(r_css_raw.content).hexdigest()[:8]
    assert r_css.text.count("{") == r_css.text.count("}")

    r_js = client.get(js_match.group(0))
    r_js_raw = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert r_js.headers.get("cache-control") == "no-cache"
    assert r_js_raw.headers.get("cache-control") == "no-cache"
    assert r_js.content == r_js_raw.content
    assert js_match.group(1) == hashlib.sha256(r_js_raw.content).hexdigest()[:8]
    js_text = r_js.text

    # 2. Every Autopilot element ID referenced via getElementById in app.js exists in index.html
    referenced_ids = set(
        re.findall(r'getElementById\("((?:overview|boss)-autopilot-[a-z0-9-]+)"\)', js_text)
    )
    assert len(referenced_ids) == 16, f"Expected 16 Autopilot DOM IDs, found {len(referenced_ids)}"
    for elem_id in sorted(referenced_ids):
        assert f'id="{elem_id}"' in html, f"app.js references #{elem_id} missing from index.html"

    # Zero native title= in HTML and zero unsafe DOM sinks in JS
    assert re.search(r"\btitle=", html) is None
    unsafe_sink_re = r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b"
    assert re.search(unsafe_sink_re, js_text) is None

    # 3. GET /api/autopilot and GET /api/dashboard.autopilot return identical payloads
    # and preserve all legacy top-level keys
    ap_body = client.get("/api/autopilot").json()
    dash_body = client.get("/api/dashboard").json()
    expected_top_keys = {
        "generated_at",
        "git_commit",
        "metrics",
        "workspaces",
        "telemetry",
        "workloads",
        "agents",
        "tickets",
        "crew",
        "autopilot",
    }
    assert expected_top_keys.issubset(dash_body.keys())
    assert dash_body["autopilot"] == ap_body

    # 4. Pause/resume via API using tmp_path settings must never touch host PAUSED sentinel
    assert client.post("/api/autopilot", json={"enabled": False}).status_code == 200
    assert client.post("/api/autopilot", json={"enabled": True}).status_code == 200
    assert real_host_pause.exists() == existed_before
    if existed_before:
        assert real_host_pause.stat().st_mtime_ns == mtime_before
