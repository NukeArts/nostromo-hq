"""Deterministic tests for TKT-0005 live active crew role, stepper & friction spotlight."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.crew import _read_log_for_parsing, parse_crew_log
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AutopilotStatus,
    ContainersSnapshot,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    MetricsPayload,
    TicketDetailProxy,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


class _FakeProcess:
    def __init__(self, pid: int = 5150, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_ticket(
    ticket_id: int = 5,
    project: str = "nostromo-hq",
    status: str = "open",
) -> TicketDetailProxy:
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=f"TKT-{ticket_id:04d}",
        project=project,
        type="feature",
        title="Live crew role and stepper",
        description="Track active role, stepper, and friction spotlight",
        status=status,
        branch=f"feat/TKT-{ticket_id:04d}-live-crew",
        commit_hash=None,
        created_at="2026-12-09T18:45:00+01:00",
        updated_at="2026-12-09T18:45:00+01:00",
        context=[],
    )


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def test_parse_crew_log_full_history_beyond_tail_and_spoof_resistance() -> None:
    """Parser reads full log past 40-line tail and ignores unanchored stdout spoofing."""
    noisy_stdout = "\n".join(
        [
            "Some agent output quoting ==> Starting BOSS-SHIP in /tmp",
            "   ==> Starting DEV-C9 in /tmp",
            "Cycle 1 results -> QA: True | UI Grader: True",
            *[f"pytest output line {idx}" for idx in range(1, 80)],
        ]
    )
    log_text = "\n".join(
        [
            "18:45:58 [INFO] ==> Starting BOSS-PLAN in /home/agent/workspace/nostromo-hq",
            noisy_stdout,
            "18:49:10 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "18:49:12 [INFO] ==> Starting UI-DESIGNER in /home/agent/workspace/nostromo-hq",
            "18:53:40 [INFO] <== Finished UI-DESIGNER (exit=0)",
            "18:54:00 [INFO] --- Cycle 1/3 ---",
            "18:54:01 [INFO] ==> Starting DEV-C1 in /home/agent/workspace/nostromo-hq",
            *[f"compiler stdout line {idx}" for idx in range(1, 60)],
        ]
    )

    parsed = parse_crew_log(
        log_text,
        started_at="2026-12-09T18:45:58+01:00",
        run_status="running",
        max_cycles=3,
    )

    assert parsed.current_cycle == 1
    assert parsed.max_cycles == 3
    assert parsed.active_roles == ["dev"]
    assert parsed.current_stage == "DEV-C1"
    assert parsed.stage_started_at == "2026-12-09T18:54:01+01:00"
    assert parsed.friction_summary is None
    assert [step.stage for step in parsed.stage_history] == [
        "BOSS-PLAN",
        "UI-DESIGNER",
        "DEV-C1",
    ]
    assert parsed.stage_history[0].status == "passed"
    assert parsed.stage_history[0].exit_code == 0
    assert parsed.stage_history[0].started_at == "2026-12-09T18:45:58+01:00"
    assert parsed.stage_history[0].finished_at == "2026-12-09T18:49:10+01:00"
    assert parsed.stage_history[1].role == "ui-designer"
    assert parsed.stage_history[1].step == "design"
    assert parsed.stage_history[1].status == "passed"
    assert parsed.stage_history[2].role == "dev"
    assert parsed.stage_history[2].step == "dev"
    assert parsed.stage_history[2].cycle == 1
    assert parsed.stage_history[2].status == "running"


def test_parse_crew_log_parallel_verification_and_verdict_reconciliation() -> None:
    """Parallel QA + UI-Grader works in either finish order and reconciles exit=0 FAIL verdicts."""
    # Case 1: Both running concurrently
    both_running_log = "\n".join(
        [
            "18:00:00 [INFO] --- Cycle 1/3 ---",
            "18:00:01 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:05:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:05:02 [INFO] ==> Starting UI-GRADER-C1 in /tmp/repo",
            "18:05:03 [INFO] ==> Starting QA-C1 in /tmp/repo",
        ]
    )
    parsed_both = parse_crew_log(
        both_running_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    # Canonical role ordering always puts qa before ui-grader
    assert parsed_both.active_roles == ["qa", "ui-grader"]
    assert parsed_both.current_stage == "QA-C1 + UI-GRADER-C1"
    assert parsed_both.stage_started_at == "2026-12-09T18:05:03+01:00"

    # Case 2: QA finishes first (exit=0) while UI-Grader is still running
    qa_first_log = both_running_log + "\n18:08:00 [INFO] <== Finished QA-C1 (exit=0)"
    parsed_qa_first = parse_crew_log(
        qa_first_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert parsed_qa_first.active_roles == ["ui-grader"]
    assert parsed_qa_first.current_stage == "UI-GRADER-C1"
    qa_step = next(s for s in parsed_qa_first.stage_history if s.stage == "QA-C1")
    assert qa_step.status == "completed"
    assert qa_step.verdict is None
    assert qa_step.exit_code == 0

    # Case 3: UI-Grader finishes first (exit=0) while QA is still running
    ui_first_log = both_running_log + "\n18:07:30 [INFO] <== Finished UI-GRADER-C1 (exit=0)"
    parsed_ui_first = parse_crew_log(
        ui_first_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert parsed_ui_first.active_roles == ["qa"]
    assert parsed_ui_first.current_stage == "QA-C1"
    ui_step = next(s for s in parsed_ui_first.stage_history if s.stage == "UI-GRADER-C1")
    assert ui_step.status == "completed"
    assert ui_step.verdict is None

    # Case 4: Both exit=0, then Cycle 1 results marks UI Grader False -> reconciled to failed
    reconciled_log = "\n".join(
        [
            qa_first_log,
            "18:09:15 [INFO] <== Finished UI-GRADER-C1 (exit=0)",
            "18:09:20 [INFO] Cycle 1 results -> QA: True | UI Grader: False",
        ]
    )
    parsed_reconciled = parse_crew_log(
        reconciled_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    qa_final = next(s for s in parsed_reconciled.stage_history if s.stage == "QA-C1")
    ui_final = next(s for s in parsed_reconciled.stage_history if s.stage == "UI-GRADER-C1")
    assert qa_final.verdict == "pass"
    assert qa_final.status == "passed"
    assert ui_final.verdict == "fail"
    assert ui_final.status == "failed"
    assert parsed_reconciled.friction_summary is not None
    assert "UI Grader failed Cycle 1" in parsed_reconciled.friction_summary


def test_parse_crew_log_fix_loop_lifecycle_skip_ui_and_escalation() -> None:
    """Verify friction_summary across fixing, re-verifying, resolved, skip_ui, and escalation."""
    base_cycle1_bounce = "\n".join(
        [
            "18:00:00 [INFO] ==> Starting BOSS-PLAN in /tmp/repo",
            "18:01:00 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "18:01:05 [INFO] ==> Starting UI-DESIGNER in /tmp/repo",
            "18:02:00 [INFO] <== Finished UI-DESIGNER (exit=0)",
            "18:02:05 [INFO] --- Cycle 1/3 ---",
            "18:02:06 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:04:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:04:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "18:04:01 [INFO] ==> Starting UI-GRADER-C1 in /tmp/repo",
            "18:05:00 [INFO] <== Finished QA-C1 (exit=0)",
            "18:05:10 [INFO] <== Finished UI-GRADER-C1 (exit=0)",
            "18:05:11 [INFO] Cycle 1 results -> QA: False | UI Grader: False",
            "18:05:12 [INFO] --- Cycle 2/3 ---",
            "18:05:13 [INFO] ==> Starting DEV-C2 in /tmp/repo",
        ]
    )

    # Active Dev fixing in Cycle 2
    p_fixing = parse_crew_log(
        base_cycle1_bounce,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert p_fixing.current_cycle == 2
    assert p_fixing.active_roles == ["dev"]
    assert p_fixing.friction_summary == "Fix loop 2/3: QA & UI Grader failed Cycle 1 → Dev fixing"

    # Re-verifying in Cycle 2
    reverify_log = "\n".join(
        [
            base_cycle1_bounce,
            "18:08:00 [INFO] <== Finished DEV-C2 (exit=0)",
            "18:08:01 [INFO] ==> Starting QA-C2 in /tmp/repo",
            "18:08:01 [INFO] ==> Starting UI-GRADER-C2 in /tmp/repo",
        ]
    )
    p_reverify = parse_crew_log(
        reverify_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert p_reverify.active_roles == ["qa", "ui-grader"]
    assert p_reverify.friction_summary == (
        "Fix loop 2/3: QA & UI Grader failed Cycle 1 → re-verifying"
    )

    # Resolved in Cycle 2 -> BOSS-SHIP -> succeeded
    resolved_log = "\n".join(
        [
            reverify_log,
            "18:10:00 [INFO] <== Finished QA-C2 (exit=0)",
            "18:10:05 [INFO] <== Finished UI-GRADER-C2 (exit=0)",
            "18:10:06 [INFO] Cycle 2 results -> QA: True | UI Grader: True",
            "18:10:07 [INFO] ==> Starting BOSS-SHIP in /tmp/repo",
            "18:12:00 [INFO] <== Finished BOSS-SHIP (exit=0)",
        ]
    )
    p_resolved = parse_crew_log(
        resolved_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="succeeded",
        run_exit_code=0,
    )
    assert p_resolved.active_roles == []
    assert p_resolved.current_stage == "BOSS-SHIP"
    assert p_resolved.friction_summary == (
        "Fix loop 2/3: QA & UI Grader failed Cycle 1 → resolved in Cycle 2"
    )

    # skip_ui=True clean run has no UI-DESIGNER / UI-GRADER steps and friction_summary=None
    skip_ui_log = "\n".join(
        [
            "18:00:00 [INFO] ==> Starting BOSS-PLAN in /tmp/repo",
            "18:01:00 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "18:01:01 [INFO] --- Cycle 1/2 ---",
            "18:01:02 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:02:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:02:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "18:03:00 [INFO] <== Finished QA-C1 (exit=0)",
            "18:03:01 [INFO] Cycle 1 results -> QA: True | UI Grader: True",
            "18:03:02 [INFO] ==> Starting BOSS-SHIP in /tmp/repo",
            "18:04:00 [INFO] <== Finished BOSS-SHIP (exit=0)",
        ]
    )
    p_skip_ui = parse_crew_log(
        skip_ui_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="succeeded",
        run_exit_code=0,
        skip_ui=True,
        max_cycles=2,
    )
    assert p_skip_ui.max_cycles == 2
    assert p_skip_ui.friction_summary is None
    assert all(step.role not in {"ui-designer", "ui-grader"} for step in p_skip_ui.stage_history)

    # Escalated after max cycles
    escalated_log = "\n".join(
        [
            "18:00:00 [INFO] --- Cycle 3/3 ---",
            "18:00:01 [INFO] ==> Starting DEV-C3 in /tmp/repo",
            "18:02:00 [INFO] <== Finished DEV-C3 (exit=0)",
            "18:02:01 [INFO] ==> Starting QA-C3 in /tmp/repo",
            "18:03:00 [INFO] <== Finished QA-C3 (exit=0)",
            "18:03:01 [INFO] Cycle 3 results -> QA: False | UI Grader: True",
            "18:03:02 [ERROR] Max fix cycles (3) reached without full PASS. Escalating to user.",
        ]
    )
    p_esc = parse_crew_log(
        escalated_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=2,
    )
    assert p_esc.active_roles == []
    assert p_esc.friction_summary == "Escalated (3/3): QA failed Cycle 3"
    assert len(p_esc.friction_summary) <= 140
    assert "\n" not in p_esc.friction_summary


def test_parse_crew_log_dead_process_cleanup_abort_and_midnight_rollover() -> None:
    """Dead/crashed runs clear active_roles/running steps; midnight rollover preserves tz offset."""
    # Crashed mid-stage without `<== Finished`
    crashed_log = "\n".join(
        [
            "23:59:55 [INFO] ==> Starting BOSS-PLAN in /tmp/repo",
            "00:01:10 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "00:01:12 [INFO] --- Cycle 1/3 ---",
            "00:01:15 [INFO] ==> Starting DEV-C1 in /tmp/repo",
        ]
    )
    p_crash = parse_crew_log(
        crashed_log,
        started_at="2026-12-09T23:59:50+01:00",
        run_status="failed",
        run_exit_code=137,
    )
    assert p_crash.active_roles == []
    assert all(step.status != "running" for step in p_crash.stage_history)
    assert p_crash.stage_history[0].started_at == "2026-12-09T23:59:55+01:00"
    assert p_crash.stage_history[0].finished_at == "2026-12-10T00:01:10+01:00"
    assert p_crash.stage_history[1].started_at == "2026-12-10T00:01:15+01:00"
    assert p_crash.stage_history[1].status == "failed"
    assert p_crash.friction_summary == "Aborted: DEV-C1 exited with code 137"

    # Explicit non-zero stage exit
    aborted_log = "\n".join(
        [
            "18:45:58 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:47:00 [INFO] <== Finished DEV-C1 (exit=1)",
        ]
    )
    p_abort = parse_crew_log(
        aborted_log,
        started_at="2026-12-09T18:45:59+01:00",  # 1s startup skew must NOT advance date!
        run_status="failed",
        run_exit_code=1,
    )
    assert p_abort.stage_history[0].started_at == "2026-12-09T18:45:58+01:00"
    assert p_abort.stage_history[0].finished_at == "2026-12-09T18:47:00+01:00"
    assert p_abort.friction_summary == "Aborted: DEV-C1 exited with code 1"

    # Process failed before logging anything
    p_empty_fail = parse_crew_log(
        "",
        started_at="2026-12-09T18:45:58+01:00",
        run_status="failed",
        run_exit_code=1,
    )
    assert p_empty_fail.active_roles == []
    assert p_empty_fail.friction_summary == "Crew exited with code 1"


def test_collect_agents_propagates_live_crew_roles_with_zero_workloads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """collect_agents lights up live crew roles even with zero OS workloads."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    empty_workloads = WorkloadsPayload(status="ok", user="agent")

    # Parallel QA + UI-Grader run + UI-DESIGNER run on another project
    crew_payload = CrewRunsPayload(
        status="ok",
        active_projects=["nostromo-hq", "nostromo-tickets"],
        runs=[
            CrewRunInfo(
                ticket_id=5,
                ticket_key="TKT-0005",
                project="nostromo-hq",
                status="running",
                pid=5001,
                started_at="2026-12-09T18:45:58+01:00",
                log_file="/tmp/tkt5.log",
                command="nostromo-crew /tmp/hq --ticket TKT-0005 --max-cycles 3",
                current_cycle=2,
                max_cycles=3,
                active_roles=["qa", "ui-grader"],
                current_stage="QA-C2 + UI-GRADER-C2",
                stage_history=[
                    CrewStageStep(
                        stage="QA-C2",
                        role="qa",
                        step="verify",
                        cycle=2,
                        status="running",
                    ),
                    CrewStageStep(
                        stage="UI-GRADER-C2",
                        role="ui-grader",
                        step="verify",
                        cycle=2,
                        status="running",
                    ),
                ],
            ),
            CrewRunInfo(
                ticket_id=6,
                ticket_key="TKT-0006",
                project="nostromo-tickets",
                status="running",
                pid=5002,
                started_at="2026-12-09T18:40:00+01:00",
                log_file="/tmp/tkt6.log",
                command="nostromo-crew /tmp/tkt --ticket TKT-0006 --max-cycles 3",
                active_roles=["ui-designer"],
                current_stage="UI-DESIGNER",
                stage_history=[
                    CrewStageStep(
                        stage="UI-DESIGNER",
                        role="ui-designer",
                        step="design",
                        cycle=None,
                        status="running",
                    )
                ],
            ),
        ],
    )

    agents_payload = collect_agents(settings, workloads=empty_workloads, crew=crew_payload)
    assert [a.role for a in agents_payload.agents] == [
        "boss",
        "ui-designer",
        "dev",
        "qa",
        "ui-grader",
    ]
    by_role = {a.role: a for a in agents_payload.agents}

    # Boss & Dev are idle (UI-DESIGNER lights up ui-designer only, never Boss or Dev)
    assert by_role["boss"].is_running is False
    assert by_role["boss"].active_ticket_key is None
    assert by_role["dev"].is_running is False
    assert by_role["dev"].active_stage is None

    # UI-Designer lights up strictly for TKT-0006 with active_cycle=None
    assert by_role["ui-designer"].is_running is True
    assert by_role["ui-designer"].active_ticket_key == "TKT-0006"
    assert by_role["ui-designer"].active_cycle is None
    assert by_role["ui-designer"].active_stage == "UI-DESIGNER"

    # Both QA and UI-Grader light up simultaneously on Cycle 2
    assert by_role["qa"].is_running is True
    assert by_role["qa"].active_ticket_key == "TKT-0005"
    assert by_role["qa"].active_cycle == 2
    assert by_role["qa"].active_stage == "QA-C2"

    assert by_role["ui-grader"].is_running is True
    assert by_role["ui-grader"].active_ticket_key == "TKT-0005"
    assert by_role["ui-grader"].active_cycle == 2
    assert by_role["ui-grader"].active_stage == "UI-GRADER-C2"

    # Backward compatibility when crew=None
    compat_payload = collect_agents(settings, workloads=empty_workloads)
    assert all(a.is_running is False and a.active_ticket_key is None for a in compat_payload.agents)


def test_api_dashboard_and_agents_wire_live_crew_state_atomically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST start-crew -> GET /api/crew, /api/agents, and /api/dashboard share live stage state."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_app_commit",
        lambda _s: "585b2d1",
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_metrics",
        lambda _s: MetricsPayload(status="ok"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_containers",
        lambda _s: ContainersSnapshot(available=True),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=0,
            by_status={"open": 0, "in_progress": 0, "in_review": 0, "blocked": 0, "done": 0},
        ),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_autopilot_status",
        lambda s: AutopilotStatus(
            enabled=True,
            paused=False,
            timer_active=True,
            sweep_running=False,
            pause_file=str(s.autopilot_state_dir / "PAUSED"),
        ),
    )

    fake_proc = _FakeProcess(pid=9191, returncode=None)
    log_path_box: list[Path] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        stdout = kwargs["stdout"]
        log_path_box.append(Path(stdout.name))
        stdout.write(
            "18:45:58 [INFO] ==> Starting BOSS-PLAN in /home/agent/workspace/nostromo-hq\n"
        )
        stdout.flush()
        return fake_proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")

    app = create_app(
        DashboardSettings(
            workspace_dir=workspace,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_bin=str(fake_bin),
            crew_log_dir=tmp_path / "crew-logs",
            crew_state_dir=tmp_path / "crew-state",
        )
    )
    client = TestClient(app)

    start_resp = client.post("/api/tickets/5/start-crew", json={"skip_ui": False, "max_cycles": 3})
    assert start_resp.status_code == 202
    started = start_resp.json()
    assert started["active_roles"] == ["boss"]
    assert started["current_stage"] == "BOSS-PLAN"
    assert started["max_cycles"] == 3
    assert started["friction_summary"] is None

    # /api/agents and /api/dashboard both report boss as running on BOSS-PLAN
    agents_data = client.get("/api/agents").json()
    boss_agent = next(a for a in agents_data["agents"] if a["role"] == "boss")
    assert boss_agent["is_running"] is True
    assert boss_agent["active_ticket_key"] == "TKT-0005"
    assert boss_agent["active_stage"] == "BOSS-PLAN"
    assert boss_agent["active_cycle"] is None

    dash_data = client.get("/api/dashboard").json()
    dash_boss = next(a for a in dash_data["agents"]["agents"] if a["role"] == "boss")
    assert dash_boss["is_running"] is True
    assert dash_boss["active_stage"] == "BOSS-PLAN"
    assert dash_data["crew"]["runs"][0]["active_roles"] == ["boss"]

    # Process completes -> active_roles clears and boss reverts to idle
    log_path_box[0].write_text(
        "18:45:58 [INFO] ==> Starting BOSS-PLAN in /home/agent/workspace/nostromo-hq\n"
        "18:49:00 [INFO] <== Finished BOSS-PLAN (exit=0)\n",
        encoding="utf-8",
    )
    fake_proc.returncode = 0
    done_dash = client.get("/api/dashboard").json()
    done_boss = next(a for a in done_dash["agents"]["agents"] if a["role"] == "boss")
    assert done_boss["is_running"] is False
    assert done_boss["active_ticket_key"] is None
    assert done_dash["crew"]["runs"][0]["active_roles"] == []


def test_frontend_stepper_friction_live_badges_collapsed_log_and_wcag_aa(tmp_path: Path) -> None:
    """Verify TKT-0005 HTML/CSS/JS contracts, XSS safety, reduced-motion, and WCAG AA contrast."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
            )
        )
    )
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # 1. HTML structure: stepper + friction spotlight directly after crew bar, before log box
    css_hash = hashlib.sha256(css.encode("utf-8")).hexdigest()[:8]
    js_hash = hashlib.sha256(js.encode("utf-8")).hexdigest()[:8]
    assert f"/static/styles.css?v={css_hash}" in html
    assert f"/static/app.js?v={js_hash}" in html
    assert html.index('class="boss-crew-bar"') < html.index('id="boss-crew-stepper"')
    assert html.index('id="boss-crew-stepper"') < html.index('id="boss-crew-friction"')
    assert html.index('id="boss-crew-friction"') < html.index('id="boss-crew-log-box"')
    assert 'id="boss-crew-stepper-list"' in html
    assert 'id="boss-crew-friction-label"' in html
    assert 'id="boss-crew-friction-text"' in html

    # 2. CSS: live pulse + reduced motion + 5-col desktop + 2-col mobile + WCAG AA contrast
    assert ".badge-info.is-live-running" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "grid-template-columns: repeat(5, minmax(0, 1fr));" in css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in css
    assert "grid-column: span 2;" in css
    assert ".crew-friction.is-warn" in css
    assert ".crew-friction.is-danger" in css
    assert css.count("{") == css.count("}")

    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    contrast_pairs = [
        ("stepper pending title", palette["--text-secondary"], palette["--bg-input"]),
        ("stepper pending sub", palette["--text-muted"], palette["--bg-input"]),
        ("stepper active title", palette["--text-primary"], palette["--info-bg"]),
        ("stepper active sub", palette["--info-text"], palette["--info-bg"]),
        ("stepper passed title", palette["--ok-text"], palette["--ok-bg"]),
        ("stepper passed sub", palette["--text-primary"], palette["--ok-bg"]),
        ("stepper failed text", palette["--danger-text"], palette["--danger-bg"]),
        ("stepper skipped text", palette["--text-muted"], palette["--bg-input"]),
        ("friction warn label", palette["--warn-text"], palette["--warn-bg"]),
        ("friction warn text", palette["--text-primary"], palette["--warn-bg"]),
        ("friction danger label", palette["--danger-text"], palette["--danger-bg"]),
        ("friction danger text", palette["--text-primary"], palette["--danger-bg"]),
    ]
    for label, fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {label}: {ratio:.2f}:1"

    # 3. JS: live badges, stepper, friction spotlight, collapsed-by-default log, zero XSS sinks
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js

    for required_token in (
        "function formatCrewLiveActorLabel(",
        "function computeCrewPipelineSteps(",
        "function renderBossCrewStepper(",
        "function renderBossCrewFriction(",
        "Running · Plan",
        "Running · Ship",
        "Running · C${agent.active_cycle}",
        "is-live-running",
        'aria-current", "step"',
        "⚠ Fix Loop",
        "✕ Escalated",
        "✕ Aborted",
        "const shouldOpen = savedOpen !== undefined ? Boolean(savedOpen) : false;",
    ):
        assert required_token in js, f"Missing expected JS implementation token: {required_token}"

    # Generic "Crew Running" badge on ticket cards replaced by live actor formatting
    assert 'el("span", "badge badge-info", "Crew Running")' not in js


def test_cycle2_edge_cases_abort_vs_escalation_oversized_lines_and_failed_verify(
    tmp_path: Path,
) -> None:
    """Cover Cycle 2 edge cases: between-stage abort, oversized log lines, failed verify UI."""
    # 1. Cycle 1 failed, run died before Cycle 2 (last_c < max_cycles) -> Aborted, not Escalated
    inter_stage_fail_log = "\n".join(
        [
            "18:00:00 [INFO] --- Cycle 1/3 ---",
            "18:00:01 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:01:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:01:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "18:02:00 [INFO] <== Finished QA-C1 (exit=0)",
            "18:02:01 [INFO] Cycle 1 results -> QA: False | UI Grader: True",
        ]
    )
    parsed_inter = parse_crew_log(
        inter_stage_fail_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=1,
        max_cycles=3,
    )
    assert parsed_inter.friction_summary == "Aborted: crew exited with code 1"

    # 2. Cycle 1 failed, Cycle 2 passed, run died before BOSS-SHIP -> never claims "resolved"
    post_pass_fail_log = "\n".join(
        [
            inter_stage_fail_log,
            "18:02:02 [INFO] --- Cycle 2/3 ---",
            "18:02:03 [INFO] ==> Starting DEV-C2 in /tmp/repo",
            "18:03:00 [INFO] <== Finished DEV-C2 (exit=0)",
            "18:03:01 [INFO] ==> Starting QA-C2 in /tmp/repo",
            "18:04:00 [INFO] <== Finished QA-C2 (exit=0)",
            "18:04:01 [INFO] Cycle 2 results -> QA: True | UI Grader: True",
        ]
    )
    parsed_post_pass = parse_crew_log(
        post_pass_fail_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=2,
        max_cycles=3,
    )
    assert parsed_post_pass.friction_summary == "Aborted: crew exited with code 2"
    assert "resolved" not in parsed_post_pass.friction_summary.lower()

    # 3. Streaming reader skips >64 KiB stdout lines cleanly and keeps subsequent markers
    oversized_log = tmp_path / "oversized-line.log"
    oversized_log.write_text(
        "18:00:00 [INFO] ==> Starting DEV-C1 in /tmp/repo\n"
        + ("x" * 100_000)
        + "\n"
        + "18:02:00 [INFO] <== Finished DEV-C1 (exit=0)\n"
        + "18:02:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
        encoding="utf-8",
    )
    parsed_stream = parse_crew_log(
        _read_log_for_parsing(oversized_log),
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert parsed_stream.active_roles == ["qa"]
    assert [s.stage for s in parsed_stream.stage_history] == ["DEV-C1", "QA-C1"]
    assert parsed_stream.stage_history[0].status == "passed"

    # 4. Frontend unverdicted verify stage on failed run maps to failed, never passed
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
            )
        )
    )
    js = client.get("/static/app.js").text
    assert 'verifyStep.state = isRunActive ? "active" : "passed";' not in js
    assert 'verifyStep.state = "failed";\n          verifyStep.sub = `${cTag} fail`;' in js
