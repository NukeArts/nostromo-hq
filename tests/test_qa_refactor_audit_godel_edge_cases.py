"""QA GÖDEL adversarial regression tests for TKT-0114 (Refactor Audit, Report Modal & Loop)."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import _MAX_REPORT_BYTES
from nostromo_hq.collectors.security_audit_loop import (
    SecurityAuditLoopManager,
    merge_standalone_runs,
)
from nostromo_hq.collectors.timeline import collect_timeline
from nostromo_hq.collectors.workloads_proc import detect_standalone_agent_roots
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun

REPORT_TWO_FINDINGS = """# Readability Audit

#### [HIGH] Alpha Giant Function
- **Location:** `src/app/alpha.py:1-400`
- **Category:** Complexity
- **Root Cause:** Monolithic handler.
- **Impact & Scenario:** Hard to maintain.
- **Remediation:** Extract helpers.

#### [MEDIUM] Beta Duplicate Validator
- **Location:** `src/app/beta.py:10-90`
- **Category:** Duplication
- **Root Cause:** Copy-pasted checks.
- **Impact & Scenario:** Drift risk.
- **Remediation:** Share validator.
"""

REPORT_TWO_FINDINGS_REORDERED = """# Readability Audit

#### [MEDIUM] Beta Duplicate Validator
- **Location:** `src/app/beta.py:10-90`
- **Category:** Duplication
- **Root Cause:** Copy-pasted checks.
- **Impact & Scenario:** Drift risk.
- **Remediation:** Share validator.

#### [HIGH] Alpha Giant Function
- **Location:** `src/app/alpha.py:1-400`
- **Category:** Complexity
- **Root Cause:** Monolithic handler.
- **Impact & Scenario:** Hard to maintain.
- **Remediation:** Extract helpers.
"""

REPORT_CLEAN = """# Readability Audit

## Summary
No actionable refactoring findings remain.
"""


def _wait_loop_done(
    manager: RefactorAuditLoopManager, project: str, timeout: float = 5.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = manager.get_status(project)
        if not st["running"]:
            return st
        time.sleep(0.015)
    return manager.get_status(project)


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Path traversal, symlinks, type-confusion payloads, oversize
# ---------------------------------------------------------------------------


def test_godel_type_confusion_symlinks_and_oversized_report(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    proj = ws / "demo-app"
    proj.mkdir(parents=True)

    outside_dir = tmp_path / "outside-board"
    outside_dir.mkdir()
    outside_md = outside_dir / "REFACTOR_AUDIT.md"
    outside_md.write_text(REPORT_TWO_FINDINGS, encoding="utf-8")

    # Symlinked project escaping workspace -> 404
    (ws / "escape-proj").symlink_to(outside_dir)

    loops_dir = tmp_path / "refactor-loops"
    settings = DashboardSettings(
        workspace_dir=ws, refactor_loops_dir=loops_dir, allow_insecure_bind=True
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    assert client.get("/api/projects/escape-proj/refactor-audit").status_code == 404
    assert client.get("/api/projects/escape-proj/refactor-audit/loop").status_code == 404

    # Symlinked .agent-board directory refused on status, report, and loop worker
    (proj / ".agent-board").symlink_to(outside_dir)
    st_sym = client.get("/api/projects/demo-app/refactor-audit")
    assert st_sym.status_code == 200
    assert st_sym.json()["report_exists"] is False
    assert client.get("/api/projects/demo-app/refactor-audit/report").status_code == 400

    # Replace with real .agent-board + oversized report (> _MAX_REPORT_BYTES)
    (proj / ".agent-board").unlink()
    board = proj / ".agent-board"
    board.mkdir()
    padding = "x" * (_MAX_REPORT_BYTES + 40_000)
    (board / "REFACTOR_AUDIT.md").write_text(
        REPORT_TWO_FINDINGS + "\n## Appendix\n" + padding,
        encoding="utf-8",
    )
    rep_big = client.get("/api/projects/demo-app/refactor-audit/report")
    assert rep_big.status_code == 200
    rep_json = rep_big.json()
    assert len(rep_json["content"].encode("utf-8")) <= _MAX_REPORT_BYTES
    assert len(rep_json["findings"]) == 2

    # Clean/empty report -> fix returns 400
    (board / "REFACTOR_AUDIT.md").write_text(REPORT_CLEAN, encoding="utf-8")
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/fix",
            json={"scope": "high_plus"},
        ).status_code
        == 400
    )

    # Restore findings and probe fix validation matrix
    (board / "REFACTOR_AUDIT.md").write_text(REPORT_TWO_FINDINGS, encoding="utf-8")
    for bad_fix_payload in (
        {"all_high_plus": "true"},
        {"start_crew": 1},
        {"scope": 123},
        {"scope": "unknown_scope"},
        {},
    ):
        resp = client.post("/api/projects/demo-app/refactor-audit/fix", json=bad_fix_payload)
        assert resp.status_code == 400, f"Expected 400 for fix payload {bad_fix_payload!r}"

    # Nonexistent finding_id -> 404
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/fix",
            json={"finding_ids": ["H99-deadbeef"]},
        ).status_code
        == 404
    )

    # Loop start type-confusion matrix (bool-as-int True/False, float, string, out-of-range)
    for bad_loop_payload in (
        {"max_rounds": True},
        {"max_rounds": False},
        {"max_rounds": 2.0},
        {"max_rounds": "3"},
        {"max_rounds": 0},
        {"max_rounds": 6},
        {"target_severity": 123},
        {"target_severity": "critical"},
        {"stop_on_no_progress": "yes"},
        ["not", "a", "dict"],
    ):
        assert (
            client.post(
                "/api/projects/demo-app/refactor-audit/loop/start",
                json=bad_loop_payload,
            ).status_code
            == 400
        ), f"Expected 400 for loop payload {bad_loop_payload!r}"

    # Symlinked per-project loop state file refused (400)
    loops_dir.mkdir(parents=True, exist_ok=True)
    outside_state = tmp_path / "outside.json"
    outside_state.write_text('{"phase": "clean"}', encoding="utf-8")
    (loops_dir / "demo-app.json").symlink_to(outside_state)
    assert client.get("/api/projects/demo-app/refactor-audit/loop").status_code == 400


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Loop races, token isolation, stall reordering, corrupt state
# ---------------------------------------------------------------------------


def test_godel_loop_stop_during_audit_race_and_stale_worker_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "race-proj").mkdir(parents=True)
    loops_dir = tmp_path / "loops"
    settings = DashboardSettings(
        workspace_dir=ws, refactor_loops_dir=loops_dir, allow_insecure_bind=True
    )

    entered_a = threading.Event()
    release_a = threading.Event()
    call_idx = 0

    def racing_audit(_proj: str, project_dir: Path, _round_num: int) -> tuple[int, str]:
        nonlocal call_idx
        call_idx += 1
        my_call = call_idx
        if my_call == 1:
            entered_a.set()
            release_a.wait(timeout=5.0)
            # Simulate stale worker crashing AFTER stop + restart!
            raise RuntimeError("Stale worker A crashed after cancellation")
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "REFACTOR_AUDIT.md").write_text(REPORT_CLEAN, encoding="utf-8")
        return 0, ""

    mgr = RefactorAuditLoopManager(
        settings,
        audit_runner=racing_audit,
        poll_interval_sec=0.01,
    )

    # Start Loop A, wait until blocked inside _execute_audit
    mgr.start_loop("race-proj", target_severity="medium", max_rounds=3)
    assert entered_a.wait(timeout=3.0)

    # Stop Loop A -> immediately start Loop B BEFORE Worker A finishes
    stopped = mgr.stop_loop("race-proj")
    assert stopped["phase"] == "stopped"
    assert stopped["running"] is False

    mgr.start_loop("race-proj", target_severity="high", max_rounds=2)
    final_b = _wait_loop_done(mgr, "race-proj")
    assert final_b["phase"] == "clean"
    assert final_b["running"] is False

    # Now release stale Worker A so it throws RuntimeError — must NOT clobber Loop B's clean state
    release_a.set()
    time.sleep(0.08)
    after_stale_crash = mgr.get_status("race-proj")
    assert after_stale_crash["phase"] == "clean"
    assert after_stale_crash["last_error"] is None

    # Idempotent stop_loop on terminal clean state must NOT overwrite phase to "stopped"
    after_noop_stop = mgr.stop_loop("race-proj")
    assert after_noop_stop["phase"] == "clean"


def test_godel_loop_reordered_stall_max_rounds_1_corrupt_state_and_shutdown(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    for name in ("reorder-proj", "cap1-proj", "corrupt-proj", "shutdown-proj"):
        (ws / name).mkdir(parents=True)
    loops_dir = tmp_path / "loops"
    settings = DashboardSettings(
        workspace_dir=ws, refactor_loops_dir=loops_dir, allow_insecure_bind=True
    )

    # 1. Stall detection catches identical findings even when reordered (renumbered IDs!)
    def reordered_audit(_proj: str, project_dir: Path, round_num: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        md = REPORT_TWO_FINDINGS if round_num == 1 else REPORT_TWO_FINDINGS_REORDERED
        (board / "REFACTOR_AUDIT.md").write_text(md, encoding="utf-8")
        return 0, ""

    mgr = RefactorAuditLoopManager(
        settings,
        audit_runner=reordered_audit,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0801"]},
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr.start_loop("reorder-proj", target_severity="medium", max_rounds=4)
    st_stall = _wait_loop_done(mgr, "reorder-proj")
    assert st_stall["phase"] == "stalled"
    assert len(st_stall["history"]) == 2

    # 2. max_rounds=1 terminates at max_rounds_reached WITHOUT dispatching any fix tickets
    fix_calls: list[str] = []
    mgr_cap1 = RefactorAuditLoopManager(
        settings,
        audit_runner=reordered_audit,
        fix_dispatcher=lambda _p, _s, ids: (fix_calls.extend(ids), {"ticket_keys": ["TKT-0802"]})[
            1
        ],
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr_cap1.start_loop("cap1-proj", target_severity="high", max_rounds=1)
    st_cap1 = _wait_loop_done(mgr_cap1, "cap1-proj")
    assert st_cap1["phase"] == "max_rounds_reached"
    assert fix_calls == []

    # 3. Corrupt JSON / non-dict JSON on disk recovers cleanly to idle
    loops_dir.mkdir(parents=True, exist_ok=True)
    (loops_dir / "corrupt-proj.json").write_text("{truncated json", encoding="utf-8")
    fresh_mgr = RefactorAuditLoopManager(settings)
    st_corrupt = fresh_mgr.get_status("corrupt-proj")
    assert st_corrupt["phase"] == "idle"
    assert st_corrupt["running"] is False

    # 4. shutdown() cleanly stops running loops and persists state to disk
    gate = threading.Event()
    entered = threading.Event()
    mgr_sd = RefactorAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (entered.set(), gate.wait(timeout=5.0), (0, ""))[2],
        poll_interval_sec=0.01,
    )
    mgr_sd.start_loop("shutdown-proj", target_severity="medium", max_rounds=3)
    assert entered.wait(timeout=3.0)
    mgr_sd.shutdown()
    gate.set()
    persisted = json.loads((loops_dir / "shutdown-proj.json").read_text(encoding="utf-8"))
    assert persisted["running"] is False
    assert persisted["phase"] == "stopped"


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Concurrent Security + Refactor standalone visibility isolation
# ---------------------------------------------------------------------------


def test_godel_concurrent_security_and_refactor_loops_and_proc_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=ws,
        security_loops_dir=tmp_path / "sec-loops",
        refactor_loops_dir=tmp_path / "ref-loops",
        allow_insecure_bind=True,
    )

    sec_gate = threading.Event()
    ref_gate = threading.Event()
    sec_entered = threading.Event()
    ref_entered = threading.Event()

    sec_loop = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (sec_entered.set(), sec_gate.wait(timeout=5.0), (0, ""))[2],
    )
    ref_loop = RefactorAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (ref_entered.set(), ref_gate.wait(timeout=5.0), (0, ""))[2],
    )

    try:
        sec_loop.start_loop("demo-app", target_severity="high", max_rounds=2)
        ref_loop.start_loop("demo-app", target_severity="medium", max_rounds=3)
        assert sec_entered.wait(timeout=3.0)
        assert ref_entered.wait(timeout=3.0)

        cli_runs = [
            StandaloneAgentRun(
                run_id="security-auditor:demo-app:5100",
                agent_type="security-auditor",
                agent_label="Security Auditor",
                project="demo-app",
                pid=5100,
                source="cli",
                summary="Running via CLI",
            ),
            StandaloneAgentRun(
                run_id="refactor-auditor:demo-app:5200",
                agent_type="refactor-auditor",
                agent_label="Refactor Auditor",
                project="demo-app",
                pid=5200,
                source="cli",
                summary="Running via CLI",
            ),
        ]
        merged = merge_standalone_runs(
            cli_runs,
            RefactorAuditManager(settings).list_active_runs(include_proc_scan=False),
            sec_loop.list_active_runs(),
            ref_loop.list_active_runs(),
        )
        assert len(merged) == 2
        by_type = {r.agent_type: r for r in merged}
        assert by_type["security-auditor"].agent_label == "Security Harden Loop"
        assert by_type["security-auditor"].pid == 5100
        assert by_type["refactor-auditor"].agent_label == "Refactor Loop"
        assert by_type["refactor-auditor"].pid == 5200

        # Stopping Refactor Loop must NOT affect Security Harden Loop
        ref_loop.stop_loop("demo-app")
        assert ref_loop.is_running("demo-app") is False
        assert sec_loop.is_running("demo-app") is True

        # CLI --project= flag + runs.jsonl alias ("refactor-audit")
        procs = {
            6100: {
                "pid": 6100,
                "ppid": 1,
                "cpu": 1.0,
                "mem": 0.5,
                "rss_kb": 10240,
                "comm": "python3",
                "args": "nostromo-refactor-audit --file-tickets --project=demo-app",
            }
        }
        roots = detect_standalone_agent_roots(procs, ws)
        assert len(roots) == 1
        assert roots[0]["agent_type"] == "refactor-auditor"
        assert roots[0]["project"] == "demo-app"

        now_dt = datetime.now(UTC)
        runs_jsonl = tmp_path / "runs.jsonl"
        runs_jsonl.write_text(
            json.dumps(
                {
                    "ts": (now_dt - timedelta(minutes=15)).isoformat(),
                    "project": "demo-app",
                    "role": "refactor-audit",
                    "status": "ok",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        tl = collect_timeline(
            settings,
            hours=2,
            now=now_dt,
            crew_timeline_path=tmp_path / "missing.jsonl",
            crew_state_dir=tmp_path / "missing-state",
            runs_jsonl_path=runs_jsonl,
            transcripts_dir=tmp_path / "missing-tr",
            proc_net_dev_path=tmp_path / "missing-net",
            net_counters_path=tmp_path / "net.jsonl",
            standalone_runs=merged,
        )
        lane = next((ln for ln in tl.lanes if ln.crew_id == "Standalone"), None)
        assert lane is not None
        assert any(sp.stage == "REFACTOR-AUDIT" and not sp.is_live for sp in lane.spans)
        assert any(sp.stage == "REFACTOR-AUDIT" and sp.is_live for sp in lane.spans)
        assert any(sp.stage == "SECURITY-AUDIT" and sp.is_live for sp in lane.spans)
    finally:
        sec_loop.shutdown()
        ref_loop.shutdown()
        sec_gate.set()
        ref_gate.set()
