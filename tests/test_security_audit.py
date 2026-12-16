"""Tests for Security Auditor routes, finding parser, fix dispatcher & standalone tracking."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.security_audit import (
    SecurityAuditManager,
    parse_audit_findings,
)
from nostromo_hq.collectors.tickets import TicketsServiceError
from nostromo_hq.collectors.workloads import collect_agent_resources
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketSummary

SAMPLE_AUDIT_MD = """# Security Audit Report — `demo-app`

## 1. Executive Summary
- **Critical:** 1, **High:** 1, **Medium:** 1, **Low:** 1

## 2. Findings

#### [CRITICAL] SQL Injection in User Search
- **Location:** `src/demo_app/db.py:42` (`search_users`)
- **Category:** SQL Injection (CWE-89)
- **Root Cause:** String interpolation directly into SQL `WHERE` clause.
- **Impact & Scenario:** Unauthenticated attacker dumps entire database.
- **Remediation:** Use parameterized queries:
  ```python
  #### not a finding heading inside code fence
  cursor.execute("SELECT * FROM users WHERE name = ?", (query,))
  ```

---

#### [HIGH] Missing Authentication on Admin API
- **Location:** `src/demo_app/api.py:88` (`delete_all`)
- **Category:** Missing Authentication (CWE-306)
- **Root Cause:** No bearer token check on `/api/admin/reset`.
- **Impact & Scenario:** Any LAN host can wipe application state.
- **Remediation:** Require `X-API-Token` header verified with `hmac.compare_digest`.

---

#### [MEDIUM] Missing Security Headers
- **Location:** `src/demo_app/api.py:12` (`create_app`)
- **Category:** Security Misconfiguration (CWE-693)
- **Root Cause:** No `X-Content-Type-Options` or `CSP` header middleware.
- **Impact & Scenario:** Clickjacking and MIME sniffing risk.
- **Remediation:** Add middleware setting standard security headers.

---

#### [LOW] Floating Base Image Tag
- **Location:** `Containerfile:1`
- **Category:** Supply Chain (CWE-829)
- **Root Cause:** Uses `:latest` instead of digest pinning.
- **Impact & Scenario:** Non-reproducible builds.
- **Remediation:** Pin exact version and SHA-256 digest.

---

## 3. Systemic & Hardening Recommendations
1. Add centralized auth middleware.
"""


def test_parse_audit_findings_extracts_all_severities_and_ignores_code_fences() -> None:
    findings, counts = parse_audit_findings(SAMPLE_AUDIT_MD)
    assert counts == {
        "critical": 1,
        "high": 1,
        "medium": 1,
        "low": 1,
        "info": 0,
        "total": 4,
    }
    assert len(findings) == 4
    assert findings[0]["severity"] == "critical"
    assert findings[0]["title"] == "SQL Injection in User Search"
    assert "db.py:42" in findings[0]["location"]
    assert "CWE-89" in findings[0]["category"]
    assert "#### not a finding heading inside code fence" in findings[0]["body_markdown"]
    # Systemic section must not bleed into last finding
    assert "Add centralized auth middleware" not in findings[-1]["body_markdown"]


def test_security_audit_endpoints_trigger_report_and_prevent_overlap(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj_dir = workspace / "demo-app"
    proj_dir.mkdir(parents=True)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    app = create_app(settings=settings)

    gate = threading.Event()
    recorded_cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], cwd: Path) -> tuple[int, str]:
        recorded_cmds.append(list(cmd))
        gate.wait(timeout=3.0)
        board = cwd / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "SECURITY_AUDIT.md").write_text(SAMPLE_AUDIT_MD, encoding="utf-8")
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

    # While running, /api/crew surfaces the standalone Security Auditor run
    crew_resp = client.get("/api/crew")
    assert crew_resp.status_code == 200
    standalone = crew_resp.json()["standalone_runs"]
    assert any(
        run["agent_type"] == "security-auditor" and run["project"] == "demo-app"
        for run in standalone
    )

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
    assert final_st["severity_counts"]["high"] == 1
    assert "--file-tickets" in recorded_cmds[0]

    # Report endpoint returns Markdown content + parsed findings
    rep = client.get("/api/projects/demo-app/security-audit/report")
    assert rep.status_code == 200
    rep_json = rep.json()
    assert "Executive Summary" in rep_json["content"]
    assert len(rep_json["findings"]) == 4
    assert rep_json["severity_counts"]["total"] == 4

    # Path traversal and unknown project rejected safely
    assert client.get("/api/projects/unknown-proj/security-audit").status_code == 404
    mgr = SecurityAuditManager(settings)
    try:
        mgr.get_status("../etc")
        raise AssertionError("Expected SecurityAuditError on path traversal")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 400

    # Index HTML exposes both Project Modal triggers and the full-size Security Audit modal
    html = client.get("/").text
    assert 'id="project-modal-sec-run-btn"' in html
    assert 'id="project-modal-sec-view-btn"' in html
    assert 'id="sec-audit-modal"' in html
    assert 'id="sec-audit-fix-high-btn"' in html
    assert 'id="overview-standalone-agents"' in html


def test_create_fix_tickets_deduplicates_and_queues_when_crews_busy(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj_dir = workspace / "demo-app"
    board = proj_dir / ".agent-board"
    board.mkdir(parents=True)
    (board / "SECURITY_AUDIT.md").write_text(SAMPLE_AUDIT_MD, encoding="utf-8")

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    mgr = SecurityAuditManager(settings)

    created_tickets: list[TicketSummary] = []
    bumped_keys: list[str] = []
    next_id = [100]

    def fake_create(project: str, title: str, description: str, ticket_type: str) -> TicketSummary:
        assert ticket_type == "bugfix"
        t_id = next_id[0]
        next_id[0] += 1
        tkt = TicketSummary(
            id=t_id,
            ticket_key=f"TKT-{t_id:04d}",
            project=project,
            type=ticket_type,
            title=title,
            description=description,
            status="open",
            created_at="2026-12-13T15:00:00Z",
            updated_at="2026-12-13T15:00:00Z",
        )
        created_tickets.append(tkt)
        return tkt

    class FakeCrewManager:
        def __init__(self) -> None:
            self.started: list[str] = []

        def start_for_ticket(self, ticket_key: str, _req: object) -> object:
            if len(self.started) >= 1:
                raise TicketsServiceError(409, "All 2 crew slots are busy.")
            self.started.append(ticket_key)
            return SimpleNamespace(crew_id="Crew 1")

    crew_mgr = FakeCrewManager()

    # Fix All High+ -> creates 2 tickets (Critical + High), starts Crew 1 on #1, queues #2
    res1 = mgr.create_fix_tickets(
        "demo-app",
        all_high_plus=True,
        start_crew=True,
        crew_manager=crew_mgr,
        tickets_loader=lambda: list(created_tickets),
        ticket_creator=fake_create,
        ticket_bumper=lambda key: bumped_keys.append(key),
    )
    assert res1["created_count"] == 2
    assert res1["reused_count"] == 0
    assert res1["started_count"] == 1
    assert res1["queued_count"] == 1
    assert len(bumped_keys) == 2
    assert res1["items"][0]["crew_started"] is True
    assert res1["items"][0]["crew_slot"] == "Crew 1"
    assert res1["items"][1]["queued_for_crew"] is True

    # Calling again reuses the existing tickets instead of creating duplicates
    res2 = mgr.create_fix_tickets(
        "demo-app",
        all_high_plus=True,
        start_crew=False,
        tickets_loader=lambda: list(created_tickets),
        ticket_creator=fake_create,
    )
    assert res2["created_count"] == 0
    assert res2["reused_count"] == 2
    assert len(created_tickets) == 2

    # scope="medium_plus" reuses 2 High+ and creates the 1 Medium finding
    res_med = mgr.create_fix_tickets(
        "demo-app",
        scope="medium_plus",
        start_crew=False,
        tickets_loader=lambda: list(created_tickets),
        ticket_creator=fake_create,
    )
    assert res_med["reused_count"] == 2
    assert res_med["created_count"] == 1
    assert len(created_tickets) == 3

    # scope="all" reuses 3 and creates the remaining 1 Low finding
    res_all = mgr.create_fix_tickets(
        "demo-app",
        scope="all",
        start_crew=False,
        tickets_loader=lambda: list(created_tickets),
        ticket_creator=fake_create,
    )
    assert res_all["reused_count"] == 3
    assert res_all["created_count"] == 1
    assert len(created_tickets) == 4

    # get_report annotates those findings with existing_ticket_id
    rep = mgr.get_report("demo-app", existing_tickets=list(created_tickets))
    assert rep["findings"][0]["existing_ticket_id"] == "TKT-0100"
    assert rep["findings"][1]["existing_ticket_id"] == "TKT-0101"
    assert rep["findings"][2]["existing_ticket_id"] == "TKT-0102"
    assert rep["findings"][3]["existing_ticket_id"] == "TKT-0103"


def test_collect_agent_resources_isolates_standalone_security_auditor(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "yt-debloat").mkdir(parents=True)
    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    # Simulated ps tree:
    # - PID 100: nostromo-hq service
    # - PID 500: nostromo-security-audit /workspace/yt-debloat
    # - PID 501: child agy process doing the audit
    audit_cmd = f"python3 /home/agent/.local/bin/nostromo-security-audit {workspace}/yt-debloat"
    ps_output = "\n".join(
        [
            "  100     1   1.2   0.5   51200 python3 uvicorn nostromo_hq.app:create_app",
            f"  500     1   0.4   0.2   20480 {audit_cmd}",
            "  501   500  48.5   2.1  215040 agy --prompt security-audit",
        ]
    )

    resources, _ = collect_agent_resources(
        settings,
        crew_runs=[],
        ps_stdout_override=ps_output,
    )

    by_group = {res.group_key: res for res in resources}
    assert "standalone:security-auditor:yt-debloat" in by_group
    sec_lane = by_group["standalone:security-auditor:yt-debloat"]
    assert sec_lane.crew_id == "Standalone"
    assert sec_lane.role == "standalone:security-auditor"
    assert sec_lane.project == "yt-debloat"
    assert sec_lane.process_count == 2
    assert sec_lane.cpu_percent == 48.9
    assert "agy" in sec_lane.child_tags

    # Hub services must only count nostromo-hq (PID 100), NOT the security audit tree!
    assert "services:hub" in by_group
    hub_lane = by_group["services:hub"]
    assert hub_lane.process_count == 1
    assert hub_lane.cpu_percent == 1.2


def test_timeline_includes_live_and_historical_standalone_audits(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from nostromo_hq.collectors.timeline import collect_timeline
    from nostromo_hq.models import StandaloneAgentRun

    settings = DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True)
    now_dt = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)
    live_run = StandaloneAgentRun(
        run_id="security-auditor:yt-debloat",
        agent_type="security-auditor",
        agent_label="Security Auditor",
        project="yt-debloat",
        started_at="2026-12-13T17:55:00Z",
        source="ui",
    )
    payload = collect_timeline(
        settings,
        hours=2,
        now=now_dt,
        crew_timeline_path=tmp_path / "empty-timeline.jsonl",
        crew_state_dir=tmp_path / "empty-state",
        runs_jsonl_path=tmp_path / "empty-runs.jsonl",
        transcripts_dir=tmp_path / "empty-transcripts",
        proc_net_dev_path=tmp_path / "empty-net-dev",
        net_counters_path=tmp_path / "empty-net.jsonl",
        standalone_runs=[live_run],
    )
    lane_ids = [lane.crew_id for lane in payload.lanes]
    assert lane_ids == ["Crew 1", "Crew 2", "Standalone"]
    standalone_spans = payload.lanes[2].spans
    assert len(standalone_spans) == 1
    assert standalone_spans[0].project == "yt-debloat"
    assert standalone_spans[0].role == "security-auditor"
    assert standalone_spans[0].is_live is True
    assert standalone_spans[0].duration_sec == 300.0
