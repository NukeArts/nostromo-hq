"""Tests for Refactor Until Clean loop state machine, API, mutual exclusion, and frontend UI."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.refactor_audit import RefactorAuditError, RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static"

REPORT_TWO_FINDINGS = """# Readability Audit

#### [HIGH] Split Oversized Router
- **Location:** `src/app/router.py:1-1200`
- **Category:** Modularity
- **Root Cause:** Too many endpoints in one module.
- **Impact & Scenario:** Hard to review.
- **Remediation:** Split per domain.

#### [MEDIUM] Simplify Nested Loop
- **Location:** `src/app/worker.py:40-130`
- **Category:** Complexity
- **Root Cause:** 4 levels of nesting.
- **Impact & Scenario:** Hard to follow.
- **Remediation:** Extract helper.
"""

REPORT_CLEAN = """# Readability Audit

## Summary
All modules are concise and readable.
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


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def test_refactor_loop_converges_audit_fix_reaudit_clean(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    proj = ws / "demo-app"
    proj.mkdir(parents=True)
    loops_dir = tmp_path / "refactor-loops"
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=loops_dir)

    audit_calls: list[int] = []
    dispatched: list[tuple[str, list[str]]] = []

    def fake_audit(_proj: str, project_dir: Path, round_num: int) -> tuple[int, str]:
        audit_calls.append(round_num)
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        md = REPORT_TWO_FINDINGS if round_num == 1 else REPORT_CLEAN
        (board / "REFACTOR_AUDIT.md").write_text(md, encoding="utf-8")
        return 0, ""

    def fake_fix(_proj: str, sev: str, finding_ids: list[str]) -> dict[str, Any]:
        dispatched.append((sev, list(finding_ids)))
        return {"items": [{"ticket_key": "TKT-0501"}, {"ticket_key": "TKT-0502"}]}

    poll_count = 0

    def fake_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        nonlocal poll_count
        poll_count += 1
        if poll_count == 1:
            return {k: "in_progress" for k in keys}
        return {k: "done" for k in keys}

    mgr = RefactorAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=fake_poll,
        poll_interval_sec=0.01,
    )

    started = mgr.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert started["running"] is True
    assert started["phase"] == "auditing"

    final = _wait_loop_done(mgr, "demo-app")
    assert final["running"] is False
    assert final["phase"] == "clean"
    assert audit_calls == [1, 2]
    assert len(dispatched) == 1
    assert len(final["history"]) == 2
    assert final["history"][0]["matching_count"] == 2
    assert final["history"][0]["ticket_keys"] == ["TKT-0501", "TKT-0502"]
    assert final["history"][1]["matching_count"] == 0

    # Persisted atomically under refactor_loops_dir
    persisted = json.loads((loops_dir / "demo-app.json").read_text(encoding="utf-8"))
    assert persisted["phase"] == "clean"
    assert persisted["running"] is False


def test_refactor_loop_stall_detection_and_max_rounds_cap(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "stall-proj").mkdir(parents=True)
    (ws / "cap-proj").mkdir(parents=True)
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=tmp_path / "loops")

    def always_same_audit(_proj: str, project_dir: Path, _r: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "REFACTOR_AUDIT.md").write_text(REPORT_TWO_FINDINGS, encoding="utf-8")
        return 0, ""

    # 1. Stall detection halts on Round 2 when findings don't change
    mgr_stall = RefactorAuditLoopManager(
        settings,
        audit_runner=always_same_audit,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0601"]},
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr_stall.start_loop("stall-proj", target_severity="medium", max_rounds=5)
    stalled = _wait_loop_done(mgr_stall, "stall-proj")
    assert stalled["phase"] == "stalled"
    assert len(stalled["history"]) == 2
    assert "Stalled on Round 2" in (stalled["friction_summary"] or "")

    # 2. Max rounds cap enforced when stop_on_no_progress=False
    mgr_cap = RefactorAuditLoopManager(
        settings,
        audit_runner=always_same_audit,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0602"]},
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr_cap.start_loop(
        "cap-proj",
        target_severity="high",
        max_rounds=2,
        stop_on_no_progress=False,
    )
    capped = _wait_loop_done(mgr_cap, "cap-proj")
    assert capped["phase"] == "max_rounds_reached"
    assert len(capped["history"]) == 2
    assert "Reached max 2 rounds" in (capped["friction_summary"] or "")


def test_refactor_loop_stop_during_wait_and_restart_recovery(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "stop-proj").mkdir(parents=True)
    loops_dir = tmp_path / "refactor-loops"
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=loops_dir)

    entered_wait = threading.Event()

    def audit_once(_proj: str, project_dir: Path, _r: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "REFACTOR_AUDIT.md").write_text(REPORT_TWO_FINDINGS, encoding="utf-8")
        return 0, ""

    def blocking_poller(_proj: str, keys: list[str]) -> dict[str, str]:
        entered_wait.set()
        return {k: "in_progress" for k in keys}

    mgr = RefactorAuditLoopManager(
        settings,
        audit_runner=audit_once,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0701"]},
        ticket_poller=blocking_poller,
        poll_interval_sec=0.02,
    )
    mgr.start_loop("stop-proj", target_severity="high", max_rounds=3)
    assert entered_wait.wait(timeout=3.0)

    stopped = mgr.stop_loop("stop-proj")
    assert stopped["running"] is False
    assert stopped["phase"] == "stopped"
    assert stopped["active_ticket_keys"] == []

    # Simulate server restart with stale running=True file on disk
    stale_path = loops_dir / "stop-proj.json"
    stale_state = json.loads(stale_path.read_text(encoding="utf-8"))
    stale_state["running"] = True
    stale_state["phase"] = "waiting_crews"
    stale_state["active_ticket_keys"] = ["TKT-0701"]
    stale_state["friction_summary"] = None
    stale_path.write_text(json.dumps(stale_state), encoding="utf-8")

    fresh_mgr = RefactorAuditLoopManager(settings)
    recovered = fresh_mgr.get_status("stop-proj")
    assert recovered["running"] is False
    assert recovered["phase"] == "stopped"
    assert recovered["active_ticket_keys"] == []
    assert "interrupted by a server restart" in (recovered["friction_summary"] or "")


def test_refactor_loop_api_mutual_exclusion_and_symlink_guard(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "demo-app").mkdir(parents=True)
    loops_dir = tmp_path / "refactor-loops"
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=loops_dir)
    app = create_app(settings=settings)

    gate = threading.Event()

    def hold_runner(_cmd: list[str], cwd: Path) -> tuple[int, str]:
        gate.wait(timeout=5.0)
        board = cwd / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "REFACTOR_AUDIT.md").write_text(REPORT_CLEAN, encoding="utf-8")
        return 0, ""

    app.state.refactor_audit_manager._command_runner = hold_runner

    with TestClient(app) as client:
        # 1. Start single-shot audit -> loop start returns 409
        r1 = client.post("/api/projects/demo-app/refactor-audit", json={})
        assert r1.status_code == 200
        r_conflict = client.post(
            "/api/projects/demo-app/refactor-audit/loop/start",
            json={"target_severity": "medium", "max_rounds": 3},
        )
        assert r_conflict.status_code == 409
        gate.set()

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not client.get("/api/projects/demo-app/refactor-audit").json()["running"]:
                break
            time.sleep(0.02)

        # 2. Start loop -> single-shot audit returns 409, standalone_runs shows Refactor Loop
        loop_gate = threading.Event()
        app.state.refactor_audit_loop_manager._audit_runner = lambda _p, _d, _r: (
            loop_gate.wait(timeout=5.0),
            (0, ""),
        )[1]
        l_start = client.post(
            "/api/projects/demo-app/refactor-audit/loop/start",
            json={"target_severity": "high", "max_rounds": 2},
        )
        assert l_start.status_code == 200
        assert l_start.json()["running"] is True

        single_conflict = client.post("/api/projects/demo-app/refactor-audit", json={})
        assert single_conflict.status_code == 409

        standalone = client.get("/api/crew").json()["standalone_runs"]
        assert any(
            r["agent_type"] == "refactor-auditor"
            and r["agent_label"] == "Refactor Loop"
            and r["project"] == "demo-app"
            for r in standalone
        )

        # Concurrent security audit on SAME project is completely allowed & isolated
        sec_gate = threading.Event()
        app.state.security_audit_manager._command_runner = lambda _c, _d: (
            sec_gate.wait(timeout=5.0),
            (0, ""),
        )[1]
        sec_start = client.post("/api/projects/demo-app/security-audit", json={})
        assert sec_start.status_code == 200
        both = client.get("/api/crew").json()["standalone_runs"]
        types = {r["agent_type"] for r in both if r["project"] == "demo-app"}
        assert {"security-auditor", "refactor-auditor"} <= types

        l_stop = client.post("/api/projects/demo-app/refactor-audit/loop/stop")
        assert l_stop.status_code == 200
        assert l_stop.json()["phase"] == "stopped"
        loop_gate.set()
        sec_gate.set()

    # Symlinked refactor_loops_dir refused cleanly
    symlink_dir = tmp_path / "sym-loops"
    symlink_dir.symlink_to(tmp_path)
    bad_mgr = RefactorAuditLoopManager(
        DashboardSettings(workspace_dir=ws, refactor_loops_dir=symlink_dir),
        refactor_audit_manager=RefactorAuditManager(settings),
    )
    with pytest.raises(RefactorAuditError) as exc_info:
        bad_mgr.get_status("demo-app")
    assert exc_info.value.status_code == 400


def test_refactor_audit_frontend_assets_css_no_hex_and_js_workflow_graph() -> None:
    html = materialized_index_html_path().read_text(encoding="utf-8")
    css = (STATIC_DIR / "css" / "refactor-audit.css").read_text(encoding="utf-8")
    full_css = materialized_styles_css_path().read_text(encoding="utf-8")
    js_path = materialized_app_js_path()
    js = js_path.read_text(encoding="utf-8")

    # HTML markup checks
    for token in (
        'id="project-modal-refactor-strip"',
        'id="project-modal-ref-loop-strip"',
        'id="ref-audit-backdrop"',
        'id="ref-audit-modal"',
        'id="ref-audit-view-switch"',
        'id="ref-audit-font-btn"',
        'id="ref-audit-scope-switch"',
        'id="ref-audit-tickets-btn"',
        'id="ref-audit-fix-btn"',
        'id="ref-audit-loop-strip"',
        'id="ref-audit-body"',
    ):
        assert token in html

    # No native title= attributes in our new modal partial
    partial_html = (STATIC_DIR / "partials" / "05b-modal-refactor-audit.html").read_text(
        encoding="utf-8"
    )
    assert " title=" not in partial_html

    # Zero hex color literals in refactor-audit.css
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css) is None
    assert ".wf-node.is-warn" in full_css
    assert "#ref-audit-modal" in js

    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    subprocess.run([node, "--check", str(js_path)], check=True, timeout=30)

    # Extract and test workflow node derivation across active + all terminal states in Node
    m = re.search(r"function buildRefactorWorkflowNodes\(data\)\s*\{[\s\S]*?\n  \}", js)
    assert m is not None
    script = f"""
{m.group(0)}
const idle = buildRefactorWorkflowNodes({{ phase: "idle", running: false, history: [] }});
const active = buildRefactorWorkflowNodes({{
  phase: "waiting_crews",
  running: true,
  round: 1,
  max_rounds: 3,
  active_ticket_keys: ["TKT-0901"],
  history: [{{ round: 1, matching_count: 2, ticket_keys: ["TKT-0901"] }}],
}});
const clean = buildRefactorWorkflowNodes({{
  phase: "clean",
  running: false,
  round: 2,
  max_rounds: 3,
  history: [
    {{ round: 1, matching_count: 2, ticket_keys: ["TKT-0901"] }},
    {{ round: 2, matching_count: 0, ticket_keys: [] }},
  ],
}});
const stalled = buildRefactorWorkflowNodes({{
  phase: "stalled",
  running: false,
  round: 2,
  max_rounds: 3,
  friction_summary: "No progress",
  history: [
    {{ round: 1, matching_count: 1, ticket_keys: ["TKT-0902"] }},
    {{ round: 2, matching_count: 1, ticket_keys: [] }},
  ],
}});
const stopped = buildRefactorWorkflowNodes({{
  phase: "stopped",
  running: false,
  round: 1,
  max_rounds: 3,
  history: [{{ round: 1, matching_count: 1, ticket_keys: ["TKT-0903"] }}],
}});
const failed = buildRefactorWorkflowNodes({{
  phase: "failed",
  running: false,
  round: 1,
  max_rounds: 3,
  last_error: "CLI failed",
  history: [],
}});
console.log(JSON.stringify({{ idle, active, clean, stalled, stopped, failed }}));
"""
    proc = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    out = json.loads(proc.stdout)
    assert out["idle"] == []
    assert [n["label"] for n in out["active"]] == ["Audit", "Fix", "Clean"]
    assert out["active"][1]["state"] == "active"
    assert out["active"][1]["ticketKey"] == "TKT-0901"
    assert [n["label"] for n in out["clean"]] == ["Audit", "Fix", "Re-Audit 2", "Clean ✓"]
    assert out["clean"][-1]["state"] == "passed"
    assert out["stalled"][-1]["label"] == "Stalled"
    assert out["stalled"][-1]["state"] == "warn"
    assert out["stopped"][-1]["label"] == "Stopped"
    assert out["stopped"][-1]["state"] == "skipped"
    assert out["failed"][-1]["label"] == "Failed"
    assert out["failed"][-1]["state"] == "failed"


def test_refactor_audit_loop_passes_verify_only_on_round_two_and_above(tmp_path: Path) -> None:
    """Round 1 runs a full audit; Round 2+ passes --round N --verify-only to stop churn."""
    ws = tmp_path / "ws"
    proj = ws / "demo-app"
    (proj / ".agent-board").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=ws,
        refactor_loops_dir=tmp_path / "ref-loops",
    )
    recorded_cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], _cwd: Path) -> tuple[int, str]:
        recorded_cmds.append(list(cmd))
        return 0, ""

    audit_mgr = RefactorAuditManager(settings, command_runner=fake_runner)
    loop_mgr = RefactorAuditLoopManager(settings, refactor_audit_manager=audit_mgr)

    assert loop_mgr._execute_audit("demo-app", proj, 1) == (0, "")
    assert loop_mgr._execute_audit("demo-app", proj, 2) == (0, "")
    assert recorded_cmds[0] == ["nostromo-refactor-audit", str(proj)]
    assert recorded_cmds[1] == [
        "nostromo-refactor-audit",
        str(proj),
        "--round",
        "2",
        "--verify-only",
    ]
