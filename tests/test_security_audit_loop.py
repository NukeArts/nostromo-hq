"""Deterministic tests for the autonomous Security Audit <-> Fix feedback loop (TKT-0112)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.security_audit import SecurityAuditError
from nostromo_hq.collectors.security_audit_loop import (
    SecurityAuditLoopManager,
    merge_standalone_runs,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun

AUDIT_2_MED_PLUS = """# Security Audit Report — `demo-app`

#### [HIGH] Missing Auth on Admin Endpoint
- **Location:** `src/api.py:40`
- **Category:** CWE-306

#### [MEDIUM] Missing Security Headers
- **Location:** `src/api.py:10`
- **Category:** CWE-693

#### [LOW] Verbose Server Banner
- **Location:** `src/api.py:5`
- **Category:** CWE-200

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""

AUDIT_1_MED_PLUS = """# Security Audit Report — `demo-app`

#### [MEDIUM] Missing Security Headers
- **Location:** `src/api.py:10`
- **Category:** CWE-693

#### [LOW] Verbose Server Banner
- **Location:** `src/api.py:5`
- **Category:** CWE-200
"""

AUDIT_ONLY_LOW_AND_INFO = """# Security Audit Report — `demo-app`

#### [LOW] Verbose Server Banner
- **Location:** `src/api.py:5`
- **Category:** CWE-200

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""

AUDIT_ONLY_INFO = """# Security Audit Report — `demo-app`

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""


def _write_report(project_dir: Path, markdown: str) -> None:
    board = project_dir / ".agent-board"
    board.mkdir(parents=True, exist_ok=True)
    (board / "SECURITY_AUDIT.md").write_text(markdown, encoding="utf-8")


def _wait_until_stopped(
    mgr: SecurityAuditLoopManager,
    project_name: str,
    *,
    timeout: float = 4.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = mgr.get_status(project_name)
        if not st["running"]:
            return st
        time.sleep(0.01)
    raise AssertionError(
        f"Loop for {project_name} did not finish in {timeout}s: {mgr.get_status(project_name)}"
    )


def test_clean_convergence_records_round_history_and_excludes_info(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj_dir = workspace / "demo-app"
    proj_dir.mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    settings = DashboardSettings(
        workspace_dir=workspace, security_loops_dir=loops_dir, allow_insecure_bind=True
    )

    dispatched_calls: list[tuple[str, str, list[str]]] = []
    poll_count = [0]

    def fake_audit(_proj: str, cwd: Path, round_num: int) -> tuple[int, str]:
        if round_num == 1:
            _write_report(cwd, AUDIT_2_MED_PLUS)
        else:
            _write_report(cwd, AUDIT_ONLY_LOW_AND_INFO)
        return 0, ""

    def fake_fix(proj: str, sev: str, finding_ids: list[str]) -> dict[str, Any]:
        dispatched_calls.append((proj, sev, list(finding_ids)))
        return {
            "items": [
                {"finding_id": fid, "ticket_key": f"TKT-{100 + idx:04d}"}
                for idx, fid in enumerate(finding_ids)
            ]
        }

    def fake_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        poll_count[0] += 1
        if poll_count[0] == 1:
            return {keys[0]: "done", keys[1]: "in_progress"}
        return {k: "done" for k in keys}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=fake_poll,
        poll_interval_sec=0.01,
    )

    started = mgr.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert started["running"] is True
    assert started["round"] == 1
    assert started["phase"] == "auditing"

    final = _wait_until_stopped(mgr, "demo-app")
    assert final["running"] is False
    assert final["phase"] == "clean"
    assert final["round"] == 2
    assert final["friction_summary"] is None
    assert final["active_ticket_keys"] == []
    assert len(final["history"]) == 2
    assert final["history"][0]["round"] == 1
    assert final["history"][0]["matching_count"] == 2
    assert final["history"][0]["ticket_keys"] == ["TKT-0100", "TKT-0101"]
    assert final["history"][1]["round"] == 2
    assert final["history"][1]["matching_count"] == 0
    assert len(dispatched_calls) == 1
    assert dispatched_calls[0][1] == "medium"
    assert len(dispatched_calls[0][2]) == 2

    # Persisted atomically and reloadable across manager restarts
    reloaded = SecurityAuditLoopManager(settings)
    persisted = reloaded.get_status("demo-app")
    assert persisted["phase"] == "clean"
    assert persisted["history"] == final["history"]

    # target_severity="low" matches low+ and excludes info -> clean when only info exists
    mgr_low = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, cwd, _r: (_write_report(cwd, AUDIT_ONLY_INFO), (0, ""))[1],
        poll_interval_sec=0.01,
    )
    mgr_low.start_loop("demo-app", target_severity="low", max_rounds=2)
    low_final = _wait_until_stopped(mgr_low, "demo-app")
    assert low_final["phase"] == "clean"
    assert low_final["history"][0]["matching_count"] == 0
    assert low_final["history"][0]["counts"]["info"] == 1


def test_stall_protection_terminates_without_infinite_dispatch(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        allow_insecure_bind=True,
    )

    fix_rounds: list[int] = []
    audit_rounds: list[int] = []

    def fake_audit(_proj: str, cwd: Path, round_num: int) -> tuple[int, str]:
        audit_rounds.append(round_num)
        _write_report(cwd, AUDIT_2_MED_PLUS)
        return 0, ""

    def fake_fix(_proj: str, _sev: str, _fids: list[str]) -> dict[str, Any]:
        fix_rounds.append(len(fix_rounds) + 1)
        return {"ticket_keys": ["TKT-0200", "TKT-0201"]}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=lambda _p, keys: {k: "blocked" for k in keys},
        poll_interval_sec=0.01,
    )

    mgr.start_loop("demo-app", target_severity="medium", max_rounds=5, stop_on_no_progress=True)
    final = _wait_until_stopped(mgr, "demo-app")

    assert final["phase"] == "stalled"
    assert final["running"] is False
    assert final["round"] == 2
    assert audit_rounds == [1, 2]
    assert fix_rounds == [1]
    assert final["friction_summary"] is not None
    assert "Stalled" in final["friction_summary"]
    assert "unchanged" in final["friction_summary"]


def test_max_rounds_bound_caps_execution_and_reports_friction(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        allow_insecure_bind=True,
    )

    fix_calls = [0]

    def fake_audit(_proj: str, cwd: Path, round_num: int) -> tuple[int, str]:
        _write_report(cwd, AUDIT_2_MED_PLUS if round_num == 1 else AUDIT_1_MED_PLUS)
        return 0, ""

    def fake_fix(_proj: str, _sev: str, _fids: list[str]) -> dict[str, Any]:
        fix_calls[0] += 1
        return {"ticket_keys": [f"TKT-030{fix_calls[0]}"]}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )

    mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
    final = _wait_until_stopped(mgr, "demo-app")

    assert final["phase"] == "max_rounds_reached"
    assert final["running"] is False
    assert final["round"] == 2
    assert fix_calls[0] == 1
    assert [h["matching_count"] for h in final["history"]] == [2, 1]
    assert final["friction_summary"] is not None
    assert "max 2 rounds" in final["friction_summary"]


def test_prompt_stop_cancellation_during_waiting_and_rapid_restart_race(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        allow_insecure_bind=True,
    )

    entered_wait = threading.Event()
    audit_calls = [0]

    def fake_audit(_proj: str, cwd: Path, _round_num: int) -> tuple[int, str]:
        audit_calls[0] += 1
        _write_report(cwd, AUDIT_2_MED_PLUS)
        return 0, ""

    def fake_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        entered_wait.set()
        return {k: "in_progress" for k in keys}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0400"]},
        ticket_poller=fake_poll,
        poll_interval_sec=5.0,
    )

    mgr.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert entered_wait.wait(timeout=3.0), "Loop never reached waiting_crews"

    t0 = time.monotonic()
    stopped = mgr.stop_loop("demo-app")
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    assert stopped["phase"] == "stopped"
    assert stopped["running"] is False
    assert stopped["stop_requested"] is True
    assert stopped["active_ticket_keys"] == []
    assert audit_calls[0] == 1

    # Idempotent stop when already stopped
    stopped_again = mgr.stop_loop("demo-app")
    assert stopped_again["phase"] == "stopped"
    assert stopped_again["running"] is False

    # Rapid Start -> Stop -> Start race: Run 1 blocked in audit cannot clobber Run 2's clean state
    run1_entered = threading.Event()
    run1_release = threading.Event()
    run_counter = [0]

    def race_audit(_proj: str, cwd: Path, _round_num: int) -> tuple[int, str]:
        run_counter[0] += 1
        if run_counter[0] == 1:
            run1_entered.set()
            run1_release.wait(timeout=3.0)
            return 1, "stale run 1 error"
        _write_report(cwd, AUDIT_ONLY_INFO)
        return 0, ""

    race_mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=race_audit,
        poll_interval_sec=0.01,
    )
    race_mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
    assert run1_entered.wait(timeout=3.0)

    race_mgr.stop_loop("demo-app")
    race_mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
    run2_final = _wait_until_stopped(race_mgr, "demo-app")
    assert run2_final["phase"] == "clean"

    # Now unblock lingering Run 1 thread and verify Run 2's state stays untouched
    run1_release.set()
    time.sleep(0.05)
    after = race_mgr.get_status("demo-app")
    assert after["phase"] == "clean"
    assert after["last_error"] is None


def test_stale_running_recovery_and_symlink_traversal_resistance(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    loops_dir.mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace, security_loops_dir=loops_dir, allow_insecure_bind=True
    )

    # Write a stale running=True state simulating a hard crash/restart
    stale_payload = {
        "project": "demo-app",
        "running": True,
        "round": 2,
        "phase": "waiting_crews",
        "target_severity": "high",
        "max_rounds": 3,
        "history": [
            {
                "round": 1,
                "counts": {"critical": 0, "high": 1, "medium": 0, "low": 0, "info": 0, "total": 1},
                "matching_count": 1,
                "finding_ids": ["H01-deadbeef"],
                "ticket_keys": ["TKT-0500"],
            }
        ],
        "active_ticket_keys": ["TKT-0500"],
        "stop_requested": False,
        "started_at": "2026-12-13T18:00:00Z",
        "updated_at": "2026-12-13T18:05:00Z",
    }
    (loops_dir / "demo-app.json").write_text(json.dumps(stale_payload), encoding="utf-8")

    mgr = SecurityAuditLoopManager(settings)
    assert mgr.list_active_runs() == []
    recovered = mgr.get_status("demo-app")
    assert recovered["running"] is False
    assert recovered["phase"] == "stopped"
    assert recovered["active_ticket_keys"] == []
    assert recovered["friction_summary"] is not None
    assert "restart" in recovered["friction_summary"].lower()

    # Persisted file was healed on disk
    on_disk = json.loads((loops_dir / "demo-app.json").read_text(encoding="utf-8"))
    assert on_disk["running"] is False
    assert on_disk["phase"] == "stopped"

    # Symlinked project escaping workspace is rejected
    outside = tmp_path / "outside-secret"
    outside.mkdir()
    (workspace / "escape-proj").symlink_to(outside)
    with pytest.raises(SecurityAuditError) as exc_esc:
        mgr.get_status("escape-proj")
    assert exc_esc.value.status_code == 404

    # Symlinked persisted loop JSON is rejected without reading or overwriting target
    (workspace / "sym-proj").mkdir()
    victim = tmp_path / "victim.json"
    victim.write_text('{"secret": true}\n', encoding="utf-8")
    (loops_dir / "sym-proj.json").symlink_to(victim)
    with pytest.raises(SecurityAuditError) as exc_sym:
        mgr.get_status("sym-proj")
    assert exc_sym.value.status_code == 400
    assert victim.read_text(encoding="utf-8") == '{"secret": true}\n'


def test_api_endpoints_validation_conflict_and_standalone_deduplication(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
        allow_insecure_bind=True,
    )
    app = create_app(settings=settings)

    gate = threading.Event()
    entered = threading.Event()

    def slow_audit(_proj: str, cwd: Path, _round_num: int) -> tuple[int, str]:
        entered.set()
        gate.wait(timeout=3.0)
        _write_report(cwd, AUDIT_ONLY_INFO)
        return 0, ""

    app.state.security_audit_loop_manager._audit_runner = slow_audit
    app.state.security_audit_loop_manager._poll_interval_sec = 0.01
    client = TestClient(app)

    # Idle GET returns default idle state
    st0 = client.get("/api/projects/demo-app/security-audit/loop")
    assert st0.status_code == 200
    assert st0.json()["phase"] == "idle"
    assert st0.json()["running"] is False

    # Unknown & invalid project names
    assert client.get("/api/projects/missing-proj/security-audit/loop").status_code == 404
    assert client.post("/api/projects/missing-proj/security-audit/loop", json={}).status_code == 404
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "critical", "max_rounds": 3},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": 6},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": 0},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": True},
        ).status_code
        == 400
    )

    # Start loop
    res = client.post(
        "/api/projects/demo-app/security-audit/loop",
        json={"target_severity": "high", "max_rounds": 4},
    )
    assert res.status_code == 200
    assert res.json()["running"] is True
    assert res.json()["target_severity"] == "high"
    assert res.json()["max_rounds"] == 4
    assert entered.wait(timeout=3.0)

    # Concurrent loop start and overlapping manual audit both return 409
    assert client.post("/api/projects/demo-app/security-audit/loop", json={}).status_code == 409
    assert client.post("/api/projects/demo-app/security-audit", json={}).status_code == 409

    # Active loop surfaces in /api/crew and /api/timeline standalone_runs
    crew_json = client.get("/api/crew").json()
    standalone = crew_json["standalone_runs"]
    assert any(
        r["project"] == "demo-app"
        and r["agent_label"] == "Security Harden Loop"
        and "Cycle 1/4" in (r.get("summary") or "")
        for r in standalone
    )
    tl_json = client.get("/api/timeline?hours=2").json()
    standalone_lane = next(lane for lane in tl_json["lanes"] if lane["crew_id"] == "Standalone")
    assert any(s["project"] == "demo-app" and s["is_live"] for s in standalone_lane["spans"])

    # Deduplication helper merges CLI PID onto Harden Loop card without duplicate project rows
    deduped = merge_standalone_runs(
        [
            StandaloneAgentRun(
                run_id="security-auditor:demo-app:999",
                agent_type="security-auditor",
                agent_label="Security Auditor",
                project="demo-app",
                pid=999,
                source="cli",
                summary="Running via CLI",
            )
        ],
        app.state.security_audit_loop_manager.list_active_runs(),
    )
    assert len(deduped) == 1
    assert deduped[0].agent_label == "Security Harden Loop"
    assert deduped[0].pid == 999

    # Stop via API
    stop_resp = client.post("/api/projects/demo-app/security-audit/loop/stop")
    assert stop_resp.status_code == 200
    assert stop_resp.json()["phase"] == "stopped"
    assert stop_resp.json()["running"] is False
    gate.set()
