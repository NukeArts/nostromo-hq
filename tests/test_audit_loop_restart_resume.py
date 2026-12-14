"""Tests for restart-resilient auto-resume of Security & Refactor Audit Loops."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._loop_resume import scan_resumable_loop_states
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import make_settings

_CLEAN_REPORT = "# Audit Report\n\nNo findings.\n"
_ONE_HIGH_REPORT = """# Audit Report

## Findings

#### [HIGH] Sample Finding
- **Location:** `src/app.py:10` (`handler`)
- **Category:** Injection
- **Root Cause:** Unchecked input.
- **Impact & Scenario:** Arbitrary action.
- **Remediation:** Validate input.
"""


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    proj = ws / "demo-app"
    proj.mkdir(exist_ok=True)
    return make_settings(
        tmp_path,
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-runs",
        crew_state_dir=tmp_path / "crew-state",
        crew_timeline_path=tmp_path / "crew-timeline.jsonl",
        autopilot_state_dir=tmp_path / "autopilot",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        archive_dir=tmp_path / "archive",
        metrics_history_db=tmp_path / "metrics.db",
        power_profile_file=tmp_path / "power-profile.json",
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
    )


def _wait_until(predicate, *, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.015)
    return False


def test_security_loop_preserves_and_auto_resumes_waiting_crews_without_duplicate_dispatch(
    tmp_path: Path,
) -> None:
    """Graceful shutdown(preserve_for_resume=True) resumes waiting_crews cleanly at Round 2."""
    settings = _make_settings(tmp_path)
    proj_dir = settings.workspace_dir / "demo-app"
    board = proj_dir / ".agent-board"
    board.mkdir(parents=True, exist_ok=True)

    r1_audits: list[int] = []
    r1_dispatches: list[list[str]] = []
    entered_wait = threading.Event()

    def audit_runner_1(_proj: str, _pdir: Path, rnum: int) -> tuple[int, str]:
        r1_audits.append(rnum)
        (board / "SECURITY_AUDIT.md").write_text(_ONE_HIGH_REPORT, encoding="utf-8")
        return 0, ""

    def dispatch_1(_proj: str, _sev: str, fids: list[str]) -> dict[str, object]:
        r1_dispatches.append(list(fids))
        return {"ticket_keys": ["TKT-9001"]}

    def poller_1(_proj: str, keys: list[str]) -> dict[str, str]:
        entered_wait.set()
        return {k: "in_progress" for k in keys}

    mgr1 = SecurityAuditLoopManager(
        settings,
        audit_runner=audit_runner_1,
        fix_dispatcher=dispatch_1,
        ticket_poller=poller_1,
        poll_interval_sec=0.01,
    )
    mgr1.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert entered_wait.wait(timeout=3.0)
    assert r1_audits == [1]
    assert len(r1_dispatches) == 1

    # Graceful server restart preserves state instead of marking stopped
    mgr1.shutdown(preserve_for_resume=True)
    disk = json.loads((settings.security_loops_dir / "demo-app.json").read_text(encoding="utf-8"))
    assert disk["running"] is True
    assert disk["resume_on_restart"] is True
    assert disk["phase"] == "waiting_crews"
    assert disk["active_ticket_keys"] == ["TKT-9001"]

    # New process starts up and resumes waiting_crews -> Round 2 Re-Audit -> clean
    r2_audits: list[int] = []
    r2_dispatches: list[list[str]] = []

    def audit_runner_2(_proj: str, _pdir: Path, rnum: int) -> tuple[int, str]:
        r2_audits.append(rnum)
        (board / "SECURITY_AUDIT.md").write_text(_CLEAN_REPORT, encoding="utf-8")
        return 0, ""

    def dispatch_2(_proj: str, _sev: str, fids: list[str]) -> dict[str, object]:
        r2_dispatches.append(list(fids))
        return {"created": []}

    def poller_2(_proj: str, keys: list[str]) -> dict[str, str]:
        return {k: "done" for k in keys}

    mgr2 = SecurityAuditLoopManager(
        settings,
        audit_runner=audit_runner_2,
        fix_dispatcher=dispatch_2,
        ticket_poller=poller_2,
        poll_interval_sec=0.01,
    )
    resumed = mgr2.resume_interrupted_loops()
    assert resumed == ["demo-app"]
    assert _wait_until(lambda: not mgr2.get_status("demo-app")["running"])

    final_st = mgr2.get_status("demo-app")
    assert final_st["phase"] == "clean"
    assert final_st["round"] == 2
    assert r2_audits == [2]  # Did NOT re-run Round 1 audit
    assert r2_dispatches == []  # Did NOT re-dispatch Round 1 tickets
    assert len(final_st["history"]) == 2
    assert final_st["history"][0]["ticket_keys"] == ["TKT-9001"]
    assert final_st["history"][1]["matching_count"] == 0


def test_refactor_loop_preserves_and_auto_resumes_and_respects_manual_stop(tmp_path: Path) -> None:
    """Refactor loop auto-resumes on restart, while explicit stop_loop() never auto-resumes."""
    settings = _make_settings(tmp_path)
    proj_dir = settings.workspace_dir / "demo-app"
    board = proj_dir / ".agent-board"
    board.mkdir(parents=True, exist_ok=True)

    entered_wait = threading.Event()

    def audit_1(_proj: str, _pdir: Path, _r: int) -> tuple[int, str]:
        (board / "REFACTOR_AUDIT.md").write_text(_ONE_HIGH_REPORT, encoding="utf-8")
        return 0, ""

    def dispatch_1(_proj: str, _sev: str, _fids: list[str]) -> dict[str, object]:
        return {"ticket_keys": ["TKT-9101"]}

    def poller_wait(_proj: str, keys: list[str]) -> dict[str, str]:
        entered_wait.set()
        return {k: "in_progress" for k in keys}

    mgr1 = RefactorAuditLoopManager(
        settings,
        audit_runner=audit_1,
        fix_dispatcher=dispatch_1,
        ticket_poller=poller_wait,
        poll_interval_sec=0.01,
    )
    mgr1.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert entered_wait.wait(timeout=3.0)
    mgr1.shutdown(preserve_for_resume=True)

    r2_rounds: list[int] = []

    def audit_2(_proj: str, _pdir: Path, rnum: int) -> tuple[int, str]:
        r2_rounds.append(rnum)
        (board / "REFACTOR_AUDIT.md").write_text(_CLEAN_REPORT, encoding="utf-8")
        return 0, ""

    mgr2 = RefactorAuditLoopManager(
        settings,
        audit_runner=audit_2,
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    assert mgr2.resume_interrupted_loops() == ["demo-app"]
    assert _wait_until(lambda: not mgr2.get_status("demo-app")["running"])
    assert mgr2.get_status("demo-app")["phase"] == "clean"
    assert r2_rounds == [2]

    # Manually stopped loop must NOT resume on subsequent startup
    stop_wait = threading.Event()
    mgr3 = RefactorAuditLoopManager(
        settings,
        audit_runner=audit_1,
        fix_dispatcher=dispatch_1,
        ticket_poller=lambda _p, keys: stop_wait.set() or {k: "in_progress" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr3.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert stop_wait.wait(timeout=3.0)
    mgr3.stop_loop("demo-app")
    mgr3.shutdown(preserve_for_resume=True)

    mgr4 = RefactorAuditLoopManager(settings, poll_interval_sec=0.01)
    assert mgr4.resume_interrupted_loops() == []


def test_scan_resumable_skips_symlinks_corrupt_and_unflagged_crash_files(tmp_path: Path) -> None:
    loops_dir = tmp_path / "loops"
    loops_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text(
        json.dumps(
            {"project": "sym", "running": True, "resume_on_restart": True, "phase": "auditing"}
        ),
        encoding="utf-8",
    )
    (loops_dir / "sym.json").symlink_to(outside)
    (loops_dir / "corrupt.json").write_text("{bad", encoding="utf-8")
    # Unflagged stale crash file (resume_on_restart missing/False) must NOT auto-resume
    (loops_dir / "stale.json").write_text(
        json.dumps({"project": "stale", "running": True, "phase": "auditing"}),
        encoding="utf-8",
    )
    (loops_dir / "valid.json").write_text(
        json.dumps(
            {
                "project": "valid",
                "running": True,
                "resume_on_restart": True,
                "phase": "waiting_crews",
            }
        ),
        encoding="utf-8",
    )

    found = scan_resumable_loop_states(loops_dir)
    assert [name for name, _ in found] == ["valid"]


def test_app_lifespan_invokes_resume_on_startup_and_preserves_on_shutdown(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    calls: list[str] = []

    app.state.security_audit_loop_manager.resume_interrupted_loops = lambda: (  # type: ignore[method-assign]
        calls.append("sec_resume") or []
    )
    app.state.refactor_audit_loop_manager.resume_interrupted_loops = lambda: (  # type: ignore[method-assign]
        calls.append("ref_resume") or []
    )

    orig_sec_shutdown = app.state.security_audit_loop_manager.shutdown
    orig_ref_shutdown = app.state.refactor_audit_loop_manager.shutdown

    def _track_sec_sd(*, preserve_for_resume: bool = False) -> None:
        calls.append(f"sec_sd:{preserve_for_resume}")
        orig_sec_shutdown(preserve_for_resume=preserve_for_resume)

    def _track_ref_sd(*, preserve_for_resume: bool = False) -> None:
        calls.append(f"ref_sd:{preserve_for_resume}")
        orig_ref_shutdown(preserve_for_resume=preserve_for_resume)

    app.state.security_audit_loop_manager.shutdown = _track_sec_sd  # type: ignore[method-assign]
    app.state.refactor_audit_loop_manager.shutdown = _track_ref_sd  # type: ignore[method-assign]

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    assert calls == ["sec_resume", "ref_resume", "sec_sd:True", "ref_sd:True"]
