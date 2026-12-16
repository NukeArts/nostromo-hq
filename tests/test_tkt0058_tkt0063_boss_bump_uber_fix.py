"""Unit tests for Batch 1: timers, workloads, Boss Bump, Concentric UI & Uber Agent fix."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.collectors.workloads import (
    collect_agent_resources,
    collect_transcript_tickers,
    collect_workloads,
    summarize_workload_command,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewRunInfo, TicketDetailProxy, UberAgentMessageRequest
from tests._static_bundle import (
    materialized_styles_css_path,
)


def test_workloads_excludes_bash_wrappers_and_collapses_chromium_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pw_bin = "/home/agent/.cache/ms-playwright/chromium-1208/chrome-headless-shell"
    pytest_bin = "/home/agent/workspace/demo/.venv/bin/pytest"
    ps_stdout = "\n".join(
        [
            "  4001   38  0.0  0.0 bash -c set -euo pipefail uv run pytest -q",
            "  4002   35  0.1  0.0 /bin/sh -c pytest tests/",
            f"  4003   30  4.2  1.5 {pytest_bin} tests/test_api.py -q",
            f"  4010   40  5.0  4.0 {pw_bin} --headless --disable-gpu",
            f"  4011   40  1.5  1.2 {pw_bin} --type=zygote",
            f"  4012   40  2.0  1.8 {pw_bin} --type=gpu-process",
            f"  4013   40  3.0  2.5 {pw_bin} --type=renderer",
        ]
    )

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, ps_stdout, "")
        if cmd[0] == "podman":
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent", allow_insecure_bind=True))
    assert result.pytest_count == 1
    assert result.chromium_count == 1
    pytest_item = next(p for p in result.processes if p.category == "pytest")
    assert pytest_item.pid == 4003
    assert pytest_item.display_label == "pytest tests/test_api.py -q"

    chrome_item = next(p for p in result.processes if p.category == "chromium")
    assert chrome_item.pid == 4010
    assert chrome_item.process_count == 4
    assert chrome_item.cpu_percent == pytest.approx(11.5)
    assert chrome_item.mem_percent == pytest.approx(9.5)
    assert chrome_item.display_label == "Playwright Headless Chromium (4 procs)"


def test_summarize_workload_command_strips_noise() -> None:
    raw = (
        "/home/agent/.cache/ms-playwright/chromium-1208/chrome-headless-shell "
        "--disable-background-networking --disable-default-apps --headless"
    )
    assert summarize_workload_command("chromium", raw) == "Playwright Headless Chromium"


def test_collect_agent_resources_process_tree_and_transcript_ticker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    brain_dir = tmp_path / "brain"
    conv_dir = brain_dir / "abc-123" / ".system_generated" / "logs"
    conv_dir.mkdir(parents=True)
    transcript = conv_dir / "transcript.jsonl"
    transcript.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "content": "Act as Dev. Tracked Ticket: `TKT-0072` | Crew: `Crew 1`",
                    }
                ),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-12T22:00:10Z",
                        "thinking": (
                            "Validating ManicTime zoom boundary edge cases before running pytest. "
                            "Second sentence omitted."
                        ),
                        "tool_calls": [
                            {
                                "name": "run_command",
                                "arguments": {"toolSummary": "Run unit tests"},
                            }
                        ],
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       16777216 kB\n", encoding="utf-8")

    ps_tree = "\n".join(
        [
            "  5000     1  0.5  0.2  20480 python3 nostromo-crew TKT-0072",
            "  5001  5000 12.0  1.5 153600 agy /usr/local/bin/agy -p dev",
            "  5002  5001 35.0  2.0 204800 pytest /home/agent/.venv/bin/pytest tests/ -q",
            "  6000     1  0.2  0.5  51200 uvicorn uvicorn nostromo_hq.app:create_app",
        ]
    )

    crew_run = CrewRunInfo(
        ticket_key="TKT-0072",
        project="nostromo-hq",
        status="running",
        pid=5000,
        started_at="2026-12-12T22:00:00+01:00",
        current_stage="DEV-C1",
        active_roles=["dev"],
        crew_id="Crew 1",
    )

    resources, total_mib = collect_agent_resources(
        DashboardSettings(workload_user="agent", allow_insecure_bind=True),
        [crew_run],
        brain_dir=brain_dir,
        meminfo_path=meminfo,
        ps_stdout_override=ps_tree,
    )

    assert total_mib == pytest.approx(16384.0)
    assert len(resources) == 2
    crew_res = resources[0]
    assert crew_res.group_key == "crew:TKT-0072"
    assert crew_res.process_count == 3
    assert crew_res.cpu_percent == pytest.approx(47.5)
    assert crew_res.rss_mib == pytest.approx((20480 + 153600 + 204800) / 1024.0, rel=1e-2)
    assert crew_res.child_tags == ["pytest"]
    assert crew_res.current_action == "Run unit tests"
    assert (
        crew_res.reasoning_ticker
        == "Validating ManicTime zoom boundary edge cases before running pytest."
    )

    svc_res = resources[1]
    assert svc_res.group_key == "services:hub"
    assert svc_res.process_count == 1


def test_collect_transcript_tickers_ignores_stale_files(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    conv_dir = brain_dir / "old-1" / ".system_generated" / "logs"
    conv_dir.mkdir(parents=True)
    transcript = conv_dir / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"type": "USER_INPUT", "content": "Tracked Ticket: `TKT-0099`"}) + "\n",
        encoding="utf-8",
    )
    future_now = transcript.stat().st_mtime + 3600
    assert collect_transcript_tickers(brain_dir=brain_dir, now_ts=future_now) == {}


def test_crew_manager_parses_stage_timings_and_total_duration(tmp_path: Path) -> None:
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    (state_dir / "TKT-0058.json").write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0058",
                "project": "nostromo-hq",
                "status": "succeeded",
                "started_at": "2026-12-12T20:00:00+01:00",
                "finished_at": "2026-12-12T20:15:40+01:00",
                "stage_started_at": "2026-12-12T20:14:30+01:00",
                "current_stage": "DONE",
                "stage_timings": [
                    {
                        "stage": "BOSS-PLAN",
                        "started_at": "2026-12-12T20:00:00+01:00",
                        "finished_at": "2026-12-12T20:02:00+01:00",
                        "duration_sec": 120,
                    },
                    {
                        "stage": "DEV-C1",
                        "started_at": "2026-12-12T20:02:00+01:00",
                        "finished_at": "2026-12-12T20:10:00+01:00",
                        "duration_sec": 480,
                    },
                ],
                "total_duration_sec": 940,
                "exit_code": 0,
            }
        ),
        encoding="utf-8",
    )

    mgr = CrewManager(
        DashboardSettings(crew_state_dir=state_dir, allow_insecure_bind=True),
        proc_root=tmp_path / "proc",
    )
    payload = mgr.list_runs()
    assert len(payload.runs) == 1
    run = payload.runs[0]
    assert run.total_duration_sec == 940
    assert run.stage_started_at == "2026-12-12T20:14:30+01:00"
    assert len(run.stage_timings) == 2
    assert run.stage_timings[0].stage == "BOSS-PLAN"
    assert run.stage_timings[0].duration_sec == 120
    assert run.stage_timings[1].duration_sec == 480


def test_boss_ticket_bump_and_unbump_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_bump(_settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
        return TicketDetailProxy(
            id=58,
            ticket_key=ticket_id,
            project="nostromo-hq",
            type="feature",
            title="Timers",
            status="open",
            priority=10,
            created_at="2026-12-12T10:00:00Z",
            updated_at="2026-12-12T10:05:00Z",
        )

    def fake_unbump(_settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
        return TicketDetailProxy(
            id=58,
            ticket_key=ticket_id,
            project="nostromo-hq",
            type="feature",
            title="Timers",
            status="open",
            priority=0,
            created_at="2026-12-12T10:00:00Z",
            updated_at="2026-12-12T10:06:00Z",
        )

    monkeypatch.setattr("nostromo_hq.app.bump_ticket", fake_bump)
    monkeypatch.setattr("nostromo_hq.app.unbump_ticket", fake_unbump)

    client = TestClient(create_app(DashboardSettings(allow_insecure_bind=True)))
    r1 = client.post("/api/tickets/TKT-0058/bump")
    assert r1.status_code == 200
    assert r1.json()["priority"] == 10

    r2 = client.post("/api/tickets/TKT-0058/unbump")
    assert r2.status_code == 200
    assert r2.json()["priority"] == 0


def test_uber_agent_parses_real_agy_stream_json_events(tmp_path: Path) -> None:
    """Verify UberAgentManager captures nested step_update text_delta and result.response."""
    events = [
        json.dumps({"event": "init", "conversation_id": "conv-real-123"}),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-real-123",
                    "step_index": 0,
                    "state": "DONE",
                    "step_type": "user_input",
                },
            }
        ),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-real-123",
                    "step_index": 1,
                    "state": "ACTIVE",
                    "step_type": "agent_response",
                    "text_delta": "Hello from ",
                },
            }
        ),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-real-123",
                    "step_index": 1,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "text_delta": "Uber Agent!",
                },
            }
        ),
        json.dumps(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-real-123",
                    "status": "SUCCESS",
                    "response": "Hello from Uber Agent!\n",
                },
            }
        ),
    ]

    async def fake_runner(_argv: list[str], _stop: asyncio.Event) -> AsyncIterator[str]:
        for line in events:
            yield line

    async def _run() -> Any:
        settings = DashboardSettings(
            uber_agent_chat_file=tmp_path / "chat.json",
            uber_agent_uploads_dir=tmp_path / "uploads",
            ide_brain_dir=tmp_path / "ide-brain",
            allow_insecure_bind=True,
        )
        mgr = UberAgentManager(settings, runner=fake_runner)
        await mgr.start_turn(UberAgentMessageRequest(message="hi"))
        if mgr._active_task is not None:
            await mgr._active_task
        return mgr.get_state()

    final_state = asyncio.run(_run())
    assert final_state.conversation_id == "conv-real-123"
    assert final_state.status == "idle"
    assert final_state.error is None
    assert len(final_state.messages) == 2
    assert final_state.messages[1].role == "assistant"
    assert final_state.messages[1].content == "Hello from Uber Agent!"


def test_concentric_border_radius_and_tooltip_guard_css() -> None:
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    assert ".tab-badge {\n  font-size: 0.68rem;\n  padding: 1px 7px;\n  border-radius: 4px;" in css
    assert "border-radius: 5px;" in css
    assert "max-width: min(360px, calc(100vw - 24px));" in css
    assert "-webkit-line-clamp: 3;" in css


def test_read_proc_tree_computes_live_cpu_percent_from_stat(tmp_path: Path) -> None:
    """Verify _read_proc_tree computes real CPU% from /proc/<pid>/stat without spawning ps."""
    from nostromo_hq.collectors.workloads import _PREV_PROC_CPU, _read_proc_tree

    fake_proc = tmp_path / "proc"
    pdir = fake_proc / "4242"
    pdir.mkdir(parents=True)
    # uptime = 200.0s, starttime = 19000 ticks (190.0s -> age 10.0s)
    # utime=400 + stime=100 = 500 ticks (5.0s CPU over 10s age -> ~50.0% initial)
    (fake_proc / "uptime").write_text("200.00 100.00\n", encoding="utf-8")
    stat_fields_1 = ["S", "1", "4242", "4242", "0", "-1", "0", "0", "0", "0", "0"]
    stat_fields_1 += ["400", "100", "0", "0", "20", "0", "1", "0", "19000", "0", "1024"]
    (pdir / "stat").write_text(f"4242 (pytest) {' '.join(stat_fields_1)}\n", encoding="utf-8")
    (pdir / "cmdline").write_bytes(b"python\x00-m\x00pytest\x00")

    _PREV_PROC_CPU.pop((4242, 19000), None)
    try:
        first = _read_proc_tree(
            fake_proc, None, 16 * 1024 * 1024, now_mono=1000.0, use_delta_cache=True
        )
        assert 4242 in first
        assert first[4242]["cpu"] == 50.0

        # 2.0s later, utime grew by +300 ticks (+3.0s CPU -> 150.0% across cores)
        stat_fields_2 = list(stat_fields_1)
        stat_fields_2[11] = "700"
        (pdir / "stat").write_text(f"4242 (pytest) {' '.join(stat_fields_2)}\n", encoding="utf-8")
        second = _read_proc_tree(
            fake_proc, None, 16 * 1024 * 1024, now_mono=1002.0, use_delta_cache=True
        )
        assert second[4242]["cpu"] == 150.0
    finally:
        _PREV_PROC_CPU.pop((4242, 19000), None)
