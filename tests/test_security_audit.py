"""Tests for on-demand Senior Application Security Auditor routes and manager in nostromo-hq."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.security_audit import SecurityAuditManager
from nostromo_hq.config import DashboardSettings


def test_security_audit_endpoints_trigger_report_and_prevent_overlap(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj_dir = workspace / "demo-app"
    proj_dir.mkdir(parents=True)

    settings = DashboardSettings(workspace_dir=workspace)
    app = create_app(settings=settings)

    gate = threading.Event()
    recorded_cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], cwd: Path) -> tuple[int, str]:
        recorded_cmds.append(list(cmd))
        gate.wait(timeout=3.0)
        board = cwd / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "SECURITY_AUDIT.md").write_text(
            "### 1. Executive Summary\n- 0 Critical, 0 High\n",
            encoding="utf-8",
        )
        return 0, ""

    app.state.security_audit_manager._command_runner = fake_runner
    client = TestClient(app)

    # Initial status: not running, no report
    st0 = client.get("/api/projects/demo-app/security-audit")
    assert st0.status_code == 200
    assert st0.json()["running"] is False
    assert st0.json()["report_exists"] is False
    assert client.get("/api/projects/demo-app/security-audit/report").status_code == 404

    # Trigger audit with file_tickets=True
    started = client.post(
        "/api/projects/demo-app/security-audit",
        json={"file_tickets": True},
    )
    assert started.status_code == 200
    assert started.json()["running"] is True
    assert started.json()["file_tickets"] is True

    # Overlapping trigger returns 409 Conflict
    dup = client.post("/api/projects/demo-app/security-audit", json={})
    assert dup.status_code == 409

    # Release worker and wait for completion
    gate.set()
    deadline = time.time() + 3.0
    while time.time() < deadline:
        cur = client.get("/api/projects/demo-app/security-audit").json()
        if not cur["running"]:
            break
        time.sleep(0.05)

    final_st = client.get("/api/projects/demo-app/security-audit").json()
    assert final_st["running"] is False
    assert final_st["last_exit_code"] == 0
    assert final_st["report_exists"] is True
    assert "--file-tickets" in recorded_cmds[0]

    # Report endpoint returns Markdown content
    rep = client.get("/api/projects/demo-app/security-audit/report")
    assert rep.status_code == 200
    assert "Executive Summary" in rep.json()["content"]

    # Path traversal and unknown project rejected safely
    assert client.get("/api/projects/unknown-proj/security-audit").status_code == 404
    mgr = SecurityAuditManager(settings)
    try:
        mgr.get_status("../etc")
        raise AssertionError("Expected SecurityAuditError on path traversal")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 400

    # Index HTML exposes the Security Audit controls inside Project Modal
    html = client.get("/").text
    assert 'id="project-modal-sec-run-btn"' in html
    assert 'id="project-modal-sec-view-btn"' in html
