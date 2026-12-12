"""Deterministic tests for TKT-0016: active parallel crews, state registry & worktree dispatch."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.config import DEFAULT_CREW_STATE_DIR, DashboardSettings
from nostromo_hq.models import (
    CrewStartRequest,
    MetricsPayload,
    TicketDetailProxy,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


class _FakeProcess:
    def __init__(self, pid: int = 5100, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_ticket(
    ticket_id: int,
    project: str = "nostromo-hq",
    status: str = "open",
    title: str | None = None,
) -> TicketDetailProxy:
    key = f"TKT-{ticket_id:04d}"
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=key,
        project=project,
        type="feature",
        title=title or f"Ticket {key}",
        description="Test ticket description",
        status=status,
        branch=f"feat/{key.lower()}-demo",
        commit_hash=None,
        created_at="2026-12-09T23:00:00+01:00",
        updated_at="2026-12-09T23:05:00+01:00",
        context=[],
    )


def _write_state_file(state_dir: Path, filename: str, payload: Any) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / filename
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_fake_proc(
    proc_root: Path,
    pid: int,
    argv: list[str],
    state_char: str = "S",
) -> Path:
    pid_dir = proc_root / str(pid)
    pid_dir.mkdir(parents=True, exist_ok=True)
    (pid_dir / "stat").write_text(f"{pid} (python3) {state_char} 1 1 1 0 -1\n", encoding="utf-8")
    (pid_dir / "cmdline").write_bytes(b"\x00".join(arg.encode("utf-8") for arg in argv) + b"\x00")
    return pid_dir


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.lstrip("#")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def test_crew_state_dir_default_and_env_parsing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """AC-1: DashboardSettings defines crew_state_dir default and NOSTROMO_HQ_CREW_STATE_DIR env."""
    expected_default = Path.home() / ".local" / "share" / "nostromo-hq" / "crew-state"
    assert expected_default == DEFAULT_CREW_STATE_DIR
    assert DashboardSettings().crew_state_dir == expected_default

    monkeypatch.delenv("NOSTROMO_HQ_CREW_STATE_DIR", raising=False)
    assert DashboardSettings.from_env().crew_state_dir == expected_default

    custom_dir = tmp_path / "custom-crew-state"
    monkeypatch.setenv("NOSTROMO_HQ_CREW_STATE_DIR", f"  {custom_dir}  ")
    assert DashboardSettings.from_env().crew_state_dir == custom_dir

    monkeypatch.setenv("NOSTROMO_HQ_CREW_STATE_DIR", "   ")
    assert DashboardSettings.from_env().crew_state_dir == expected_default


def test_external_parallel_crews_discovery_restart_survival_and_stage_synthesis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2: Discover Crew 1 + Crew 2 state files across fresh app instances & all endpoints."""
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)

    _write_fake_proc(
        proc_root,
        698033,
        [
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "/home/agent/workspace/nostromo-hq",
            "--ticket",
            "TKT-0016",
            "--crew-id",
            "Crew 1",
            "--source",
            "autopilot",
        ],
    )
    _write_fake_proc(
        proc_root,
        698034,
        [
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "/home/agent/workspace/nostromo-hq",
            "--ticket",
            "TKT-0014",
            "--crew-id",
            "Crew 2",
            "--source",
            "cli",
        ],
    )

    alive_pids = {698033, 698034}

    def fake_kill(pid: int, sig: int) -> None:
        assert sig == 0
        if pid not in alive_pids:
            raise ProcessLookupError(pid)

    monkeypatch.setattr(os, "kill", fake_kill)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", proc_root)
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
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

    # Write Crew 2 first to verify canonical Crew 1 -> Crew 2 ordering
    _write_state_file(
        state_dir,
        "TKT-0014.json",
        {
            "crew_id": "Crew 2",
            "source": "cli",
            "pid": 698034,
            "ticket_key": "TKT-0014",
            "title": "Report full width",
            "project": "nostromo-hq",
            "branch": "feat/TKT-0014",
            "worktree": "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0014",
            "ui_port": 18084,
            "status": "running",
            "current_stage": "QA-C2 + UI-GRADER-C2",
            "current_cycle": 2,
            "max_cycles": 3,
            "active_roles": ["UI-GRADER", "qa", "qa"],
            "started_at": "2026-12-09T23:54:00+01:00",
            "finished_at": None,
            "exit_code": None,
            "updated_at": "2026-12-09T23:59:00+01:00",
        },
    )
    _write_state_file(
        state_dir,
        "TKT-0016.json",
        {
            "crew_id": "Crew 1",
            "source": "autopilot",
            "pid": 698033,
            "ticket_key": "TKT-0016",
            "title": "Show active parallel crews",
            "project": "nostromo-hq",
            "branch": "feat/TKT-0016",
            "worktree": "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0016",
            "ui_port": 18082,
            "status": "running",
            "current_stage": "DEV-C1",
            "current_cycle": 1,
            "max_cycles": 3,
            "active_roles": ["DEV"],
            "started_at": "2026-12-09T23:53:32+01:00",
            "finished_at": None,
            "exit_code": None,
            "updated_at": "2026-12-09T23:58:00+01:00",
        },
    )
    _write_state_file(
        state_dir,
        "TKT-0010.json",
        {
            "crew_id": "Crew 1",
            "source": "cron-unknown",
            "pid": 11111,
            "ticket_key": "TKT-0010",
            "project": "nostromo-hq",
            "status": "succeeded",
            "current_stage": "DONE",
            "current_cycle": 1,
            "max_cycles": 3,
            "active_roles": ["boss"],
            "started_at": "2026-12-09T22:00:00+01:00",
            "finished_at": "2026-12-09T22:30:00+01:00",
            "exit_code": 0,
            "updated_at": "2026-12-09T22:30:00+01:00",
        },
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
        crew_log_dir=tmp_path / "logs",
    )

    # Simulate service restart: brand-new create_app() with zero in-memory runs
    client = TestClient(create_app(settings))
    crew_resp = client.get("/api/crew")
    assert crew_resp.status_code == 200
    crew_body = crew_resp.json()
    assert crew_body["max_concurrent_crews"] == 2
    assert crew_body["active_projects"] == ["nostromo-hq"]
    assert [r["ticket_key"] for r in crew_body["runs"]] == ["TKT-0016", "TKT-0014", "TKT-0010"]

    c1, c2, done = crew_body["runs"]
    assert c1["crew_id"] == "Crew 1"
    assert c1["source"] == "autopilot"
    assert c1["ui_port"] == 18082
    assert c1["active_roles"] == ["dev"]
    assert [s["stage"] for s in c1["stage_history"]] == ["BOSS-PLAN", "UI-DESIGNER", "DEV-C1"]
    assert c1["stage_history"][-1]["status"] == "running"

    assert c2["crew_id"] == "Crew 2"
    assert c2["source"] == "cli"
    assert c2["active_roles"] == ["qa", "ui-grader"]
    assert [s["stage"] for s in c2["stage_history"]] == [
        "BOSS-PLAN",
        "UI-DESIGNER",
        "DEV-C2",
        "QA-C2",
        "UI-GRADER-C2",
    ]

    assert done["source"] == "cli"  # unknown source normalized
    assert done["active_roles"] == []
    assert done["stage_history"][-1]["stage"] == "BOSS-SHIP"
    assert done["stage_history"][-1]["status"] == "passed"

    # Cross-endpoint survival: /api/agents, /api/dashboard, and direct collect_agents()
    for endpoint_agents in (
        client.get("/api/agents").json()["agents"],
        client.get("/api/dashboard").json()["agents"]["agents"],
        [
            a.model_dump()
            for a in collect_agents(
                settings,
                workloads=WorkloadsPayload(status="ok", user="agent"),
            ).agents
        ],
    ):
        by_role = {a["role"]: a for a in endpoint_agents}
        assert by_role["dev"]["is_running"] is True
        assert by_role["dev"]["active_ticket_key"] == "TKT-0016"
        assert by_role["dev"]["active_stage"] == "DEV-C1"
        assert by_role["qa"]["is_running"] is True
        assert by_role["qa"]["active_ticket_key"] == "TKT-0014"
        assert by_role["ui-grader"]["is_running"] is True
        assert by_role["ui-grader"]["active_ticket_key"] == "TKT-0014"
        assert by_role["boss"]["is_running"] is False


def test_pid_liveness_dead_zombie_reused_and_malformed_state_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2: Catch dead PIDs, zombie 'Z', PID reuse, and malformed state files without crashing."""
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    # PID 7001: dead (ProcessLookupError)
    # PID 7002: zombie ('Z') even though os.kill returns None
    _write_fake_proc(
        proc_root,
        7002,
        ["python3", "/home/agent/.local/bin/nostromo-crew", "--ticket", "TKT-0102"],
        state_char="Z",
    )
    # PID 7003: recycled by unrelated process (python3 -m http.server)
    _write_fake_proc(proc_root, 7003, ["python3", "-m", "http.server", "8000"], state_char="S")
    # PID 7004: alive via PermissionError (no /proc/7004 dir)

    def fake_kill(pid: int, sig: int) -> None:
        if pid == 7001:
            raise ProcessLookupError(pid)
        if pid == 7004:
            raise PermissionError(pid)
        if pid in {7002, 7003}:
            return None
        raise ProcessLookupError(pid)

    monkeypatch.setattr(os, "kill", fake_kill)

    _write_state_file(
        state_dir,
        "TKT-0101.json",
        {
            "crew_id": "Crew 1",
            "source": "autopilot",
            "pid": 7001,
            "ticket_key": "TKT-0101",
            "project": "nostromo-hq",
            "status": "running",
            "current_stage": "DEV-C1",
            "active_roles": ["dev"],
            "started_at": "2026-12-09T23:00:00+01:00",
            "updated_at": "2026-12-09T23:05:00+01:00",
        },
    )
    _write_state_file(
        state_dir,
        "TKT-0102.json",
        {
            "crew_id": "Crew 2",
            "source": "autopilot",
            "pid": 7002,
            "ticket_key": "TKT-0102",
            "project": "nostromo-hq",
            "status": "running",
            "current_stage": "QA-C1",
            "active_roles": ["qa"],
            "started_at": "2026-12-09T23:01:00+01:00",
            "updated_at": "2026-12-09T23:06:00+01:00",
        },
    )
    _write_state_file(
        state_dir,
        "TKT-0103.json",
        {
            "crew_id": "Crew 1",
            "source": "cli",
            "pid": 7003,
            "ticket_key": "TKT-0103",
            "project": "nostromo-hq",
            "status": "running",
            "current_stage": "BOSS-PLAN",
            "active_roles": ["boss"],
            "started_at": "2026-12-09T23:02:00+01:00",
            "updated_at": "2026-12-09T23:07:00+01:00",
        },
    )
    _write_state_file(
        state_dir,
        "TKT-0104.json",
        {
            "crew_id": "Crew 1",
            "source": "autopilot",
            "pid": 7004,
            "ticket_key": "TKT-0104",
            "project": "nostromo-hq",
            "status": "running",
            "current_stage": "BOSS-SHIP",
            "active_roles": ["boss"],
            "started_at": "2026-12-09T23:03:00+01:00",
            "updated_at": "2026-12-09T23:08:00+01:00",
        },
    )
    # Invalid / adversarial state files
    (state_dir / ".TKT-0999.12345.tmp").write_text('{"ticket_key": "TKT-0999"}', encoding="utf-8")
    (state_dir / "TKT-0105.json").write_text("", encoding="utf-8")  # 0-byte
    (state_dir / "TKT-0106.json").write_text("{truncated", encoding="utf-8")  # corrupt
    _write_state_file(state_dir, "TKT-0107.json", ["not", "an", "object"])
    _write_state_file(state_dir, "TKT-0108.json", {"status": "running", "pid": 7004})  # no key
    _write_state_file(
        state_dir,
        "TKT-0109.json",
        {
            "ticket_key": "TKT-0109",
            "project": "nostromo-hq",
            "status": "running",
            "pid": True,  # boolean pid must NOT be treated as pid=1!
            "started_at": "2026-12-09T23:04:00+01:00",
        },
    )
    outside = tmp_path / "outside.json"
    outside.write_text(
        json.dumps({"ticket_key": "TKT-0110", "status": "running", "pid": 7004}),
        encoding="utf-8",
    )
    (state_dir / "TKT-0110.json").symlink_to(outside)
    (state_dir / "subdir.json").mkdir()

    manager = CrewManager(
        DashboardSettings(workspace_dir=tmp_path, crew_state_dir=state_dir),
        proc_root=proc_root,
    )
    payload = manager.list_runs()
    by_key = {run.ticket_key: run for run in payload.runs}

    # Only TKT-0104 (PermissionError -> alive) remains running
    assert [r.ticket_key for r in payload.runs if r.status == "running"] == ["TKT-0104"]
    assert "TKT-0999" not in by_key
    assert "TKT-0110" not in by_key  # outside symlink rejected

    for crashed_key in ("TKT-0101", "TKT-0102", "TKT-0103", "TKT-0109"):
        run = by_key[crashed_key]
        assert run.status == "failed"
        assert run.active_roles == []
        assert run.finished_at is not None
        assert run.friction_summary is not None
        assert "\n" not in run.friction_summary
        assert len(run.friction_summary) <= 140


def test_proc_fallback_discovery_and_three_source_deduplication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2 & AC-3: /proc fallback detects legacy runs and collapses 3-source duplicates to 1."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    # Legacy run in /proc with BOTH uv wrapper + python child for TKT-0099 (no state file!)
    _write_fake_proc(
        proc_root,
        8801,
        [
            "uv",
            "run",
            "--script",
            "/home/agent/.local/bin/nostromo-crew",
            "/home/agent/workspace/nostromo-hq",
            "--ticket",
            "TKT-0099",
            "--crew-id",
            "Crew 1",
            "--source",
            "autopilot",
            "--ui-port",
            "18082",
            "--max-cycles",
            "4",
            "--skip-ui",
        ],
    )
    _write_fake_proc(
        proc_root,
        8802,
        [
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "/home/agent/workspace/nostromo-hq",
            "--ticket=TKT-0099",
            "--crew-id=Crew 1",
            "--source=autopilot",
            "--ui-port=18082",
            "--max-cycles=4",
            "--skip-ui",
        ],
    )
    # Unrelated python -c mentioning nostromo-crew must be ignored
    _write_fake_proc(
        proc_root,
        8803,
        ["python3", "-c", "print('nostromo-crew --ticket TKT-0088')"],
    )
    # Zombie nostromo-crew must be ignored
    _write_fake_proc(
        proc_root,
        8804,
        ["/home/agent/.local/bin/nostromo-crew", "/tmp/proj", "--ticket", "TKT-0077"],
        state_char="Z",
    )

    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", proc_root)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=tmp_path / "logs",
        crew_state_dir=state_dir,
    )
    client = TestClient(create_app(settings))

    # 1. /proc fallback finds exactly 1 running entry for TKT-0099 (preferring child PID 8802)
    crew_data = client.get("/api/crew").json()
    assert len(crew_data["runs"]) == 1
    proc_run = crew_data["runs"][0]
    assert proc_run["ticket_key"] == "TKT-0099"
    assert proc_run["pid"] == 8802
    assert proc_run["project"] == "nostromo-hq"
    assert proc_run["crew_id"] == "Crew 1"
    assert proc_run["source"] == "autopilot"
    assert proc_run["ui_port"] == 18082
    assert proc_run["max_cycles"] == 4
    assert proc_run["skip_ui"] is True

    # 2. Starting TKT-0099 via UI is blocked with 409 Conflict
    dup_resp = client.post("/api/tickets/99/start-crew", json={})
    assert dup_resp.status_code == 409

    # 3. Launch TKT-0050 via UI -> gets Crew 2 (:18084) on SAME project!
    fake_proc = _FakeProcess(pid=9050, returncode=None)
    spawned_cmds: list[list[str]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        spawned_cmds.append(cmd)
        stdout = kwargs["stdout"]
        stdout.write("12:00:00 [INFO] ==> Starting BOSS-PLAN in /tmp/wt\n")
        stdout.flush()
        return fake_proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)
    start_50 = client.post("/api/tickets/50/start-crew", json={"skip_ui": False, "max_cycles": 3})
    assert start_50.status_code == 202
    started = start_50.json()
    assert started["crew_id"] == "Crew 2"
    assert started["ui_port"] == 18084
    assert started["source"] == "ui"
    assert "--worktree" in spawned_cmds[0]

    # Write BOTH a matching state file AND a /proc/9050 entry for TKT-0050 -> must collapse to 1!
    _write_state_file(
        state_dir,
        "TKT-0050.json",
        {
            "crew_id": "Crew 2",
            "source": "ui",
            "pid": 9050,
            "ticket_key": "TKT-0050",
            "project": "nostromo-hq",
            "worktree": "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0050",
            "ui_port": 18084,
            "status": "running",
            "current_stage": "DEV-C1",
            "current_cycle": 1,
            "max_cycles": 3,
            "active_roles": ["dev"],
            "started_at": started["started_at"],
            "updated_at": "2026-12-09T23:59:59+01:00",
        },
    )
    _write_fake_proc(
        proc_root,
        9050,
        ["/usr/bin/python3", "/home/agent/.local/bin/nostromo-crew", "--ticket", "TKT-0050"],
    )
    monkeypatch.setattr(os, "kill", lambda pid, _sig: None)

    merged_runs = client.get("/api/crew").json()["runs"]
    tkt50_runs = [r for r in merged_runs if r["ticket_key"] == "TKT-0050"]
    assert len(tkt50_runs) == 1
    merged_50 = tkt50_runs[0]
    assert merged_50["ticket_id"] == 50
    assert merged_50["log_file"] != ""
    assert "Starting BOSS-PLAN" in merged_50["log_tail"]
    assert merged_50["worktree"].endswith("/TKT-0050")
    assert merged_50["current_stage"] == "DEV-C1"
    assert merged_50["active_roles"] == ["dev"]
    assert len([r for r in merged_runs if r["status"] == "running"]) == 2


def test_slot_and_port_fallback_when_crew2_holds_default_port(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3: Allocates Crew 1 when Crew 2 is occupied and avoids colliding ui_port."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    _write_state_file(
        state_dir,
        "TKT-0014.json",
        {
            "crew_id": "Crew 2",
            "source": "autopilot",
            "pid": 6100,
            "ticket_key": "TKT-0014",
            "project": "nostromo-hq",
            "ui_port": 18082,  # Crew 2 happens to hold 18082
            "status": "running",
            "current_stage": "DEV-C1",
            "active_roles": ["dev"],
            "started_at": "2026-12-09T23:55:00+01:00",
        },
    )
    monkeypatch.setattr(os, "kill", lambda pid, _sig: None)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )
    spawned: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> _FakeProcess:
        spawned.append(cmd)
        return _FakeProcess(pid=6101, returncode=None)

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)

    manager = CrewManager(
        DashboardSettings(
            workspace_dir=workspace,
            crew_bin=str(fake_bin),
            crew_log_dir=tmp_path / "logs",
            crew_state_dir=state_dir,
        ),
        proc_root=proc_root,
    )
    launched = manager.start_for_ticket("16", CrewStartRequest(skip_ui=False, max_cycles=3))
    assert launched.crew_id == "Crew 1"
    assert launched.ui_port == 18084  # skipped occupied 18082
    assert "--crew-id" in spawned[0] and "Crew 1" in spawned[0]
    assert "--ui-port" in spawned[0] and "18084" in spawned[0]


class _Tkt16HtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.primary_buttons: list[str | None] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        elem_id = amap.get("id")
        if elem_id:
            self.all_ids.append(elem_id)
        cls_list = (amap.get("class") or "").split()
        if lower == "button" and "btn-primary" in cls_list:
            self.primary_buttons.append(elem_id)
        if lower == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))
        if lower == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))


def test_frontend_html_css_contracts_dark_tooltip_wcag_aa_and_v11_cache(
    tmp_path: Path,
) -> None:
    """AC-6 & DES-1..DES-7: Verify HTML structure, CSS balance, WCAG AA contrast & hash parity."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    html_resp = client.get("/")
    html = html_resp.text
    parser = _Tkt16HtmlParser()
    parser.feed(html)
    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_resp = client.get(parser.stylesheets[0])
    js_resp = client.get(parser.scripts[0])
    css_plain = client.get("/static/styles.css")
    js_plain = client.get("/static/app.js")

    for resp in (html_resp, css_resp, css_plain, js_resp, js_plain):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert css_resp.content == css_plain.content
    assert js_resp.content == js_plain.content
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_plain.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_plain.content).hexdigest()[:8]}"
    )
    css = css_resp.text
    js = js_resp.text

    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]

    # Active Crews strip sits above #boss-tickets-panel; #boss-crew-meta inline in crew bar
    assert html.index('id="boss-active-crews"') < html.index('id="boss-tickets-panel"')
    assert 'id="boss-crew-meta"' in html
    assert 'id="nostromo-tooltip"' in html

    # CSS invariants & WCAG AA contrast
    assert css.count("{") == css.count("}")
    assert ".boss-active-crews-grid" in css
    assert ".crew-slot-card-idle" in css
    assert ".nostromo-tooltip" in css

    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    for label, fg, bg in (
        ("crew card primary on card", palette["--text-primary"], palette["--bg-card"]),
        ("crew card selected", palette["--text-primary"], palette["--bg-hover"]),
        ("crew slot badge", palette["--info-text"], palette["--info-bg"]),
        ("crew origin badge", palette["--neutral-text"], palette["--neutral-bg"]),
        ("crew stage on card", palette["--info-text"], palette["--bg-card"]),
        ("crew worktree meta", palette["--text-secondary"], palette["--bg-card"]),
        ("idle slot card", palette["--text-secondary"], palette["--bg-input"]),
        ("idle strip", palette["--text-secondary"], palette["--bg-panel"]),
        ("dark tooltip", palette["--text-primary"], palette["--bg-panel"]),
    ):
        assert _contrast_ratio(fg, bg) >= 4.5, f"Contrast failed for {label}"

    # Zero XSS sinks in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js


def test_frontend_behavioral_active_crews_badges_tooltips_notices_and_reopen_cleanup(
    tmp_path: Path,
) -> None:
    """AC-4..AC-6 & DES-1..DES-8: Node VM behavioral test of Active Crews UI & edge cases."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral frontend tests"

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() {
      return attrs.get("title") || "";
    },
    set title(v) {
      attrs.set("title", String(v));
    },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 };
    },
  };
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id === "refresh-interval" ? "select" : "div";
    const el = createElementMock(tag, id);
    if (id === "boss-start-crew-btn") {
      el.classList.add("btn-primary");
      el.textContent = "Start Crew";
    }
    if (id === "refresh-interval") el.value = "15";
    byId.set(id, el);
  }
  return byId.get(id);
}

const docListeners = new Map();
const documentMock = {
  body: createElementMock("body"),
  activeElement: null,
  getElementById(id) { return getOrCreateById(id); },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return createElementMock(tag); },
  createDocumentFragment() {
    const f = createElementMock("#frag");
    f.nodeType = 11;
    return f;
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatch(type, evt) {
    for (const fn of docListeners.get(type) || []) fn(evt);
  },
};

const tooltipNode = getOrCreateById("nostromo-tooltip");
tooltipNode.className = "nostromo-tooltip hidden";
documentMock.body.appendChild(tooltipNode);

let crewRuns = [];
let startCrewOutcome = { ok: true, status: 202, body: null };

const ticketDetails = {
  "14": {
    id: 14, ticket_key: "TKT-0014", project: "nostromo-hq", type: "feature",
    status: "in_progress", title: "Full-width agent report",
    branch: "feat/TKT-0014", updated_at: "2026-12-09T23:55:00+01:00",
    description: "Report view", context: [],
  },
  "16": {
    id: 16, ticket_key: "TKT-0016", project: "nostromo-hq", type: "feature",
    status: "in_progress", title: "Show active parallel crews",
    branch: "feat/TKT-0016", updated_at: "2026-12-09T23:56:00+01:00",
    description: "Active crews", context: [],
  },
  "17": {
    id: 17, ticket_key: "TKT-0017", project: "nostromo-hq", type: "task",
    status: "open", title: "Reopened ticket after failure",
    branch: "task/TKT-0017", updated_at: "2026-12-10T00:10:00+01:00",
    description: "Reopened check", context: [],
  },
  "18": {
    id: 18, ticket_key: "TKT-0018", project: "nostromo-hq", type: "task",
    status: "done", title: "Done ticket",
    branch: null, updated_at: "2026-12-09T22:00:00+01:00",
    description: "Completed work", context: [],
  },
};

function makeDashboard() {
  const list = Object.values(ticketDetails);
  return {
    generated_at: "2026-12-10T00:05:00+01:00",
    metrics: { status: "ok" },
    workspaces: { status: "ok", projects: [], total_projects: 0, dirty_projects: 0 },
    telemetry: {
      status: "ok", runs: [], total_runs: 0, filtered_runs: 0,
      ok_count: 0, pass_count: 0, fail_count: 0,
      pass_rate_percent: null, success_rate_percent: null,
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
      podman_count: 0, processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    crew: {
      status: "ok",
      error: null,
      max_concurrent_crews: 2,
      active_projects: Array.from(
        new Set(crewRuns.filter((r) => r.status === "running").map((r) => r.project))
      ),
      runs: crewRuns,
    },
    tickets: {
      status: "ok",
      error: null,
      total: list.length,
      by_status: { open: 1, in_progress: 2, done: 1 },
      tickets: list,
    },
  };
}

async function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return makeDashboard(); } };
  }
  if (u.endsWith("/start-crew") && opts.method === "POST") {
    return {
      ok: startCrewOutcome.ok,
      status: startCrewOutcome.status,
      async json() { return startCrewOutcome.body; },
    };
  }
  const m = u.match(/^\/api\/tickets\/(\d+)$/);
  if (m && ticketDetails[m[1]]) {
    return { ok: true, status: 200, async json() { return ticketDetails[m[1]]; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

function walkElements(node, out = []) {
  if (!node || node.nodeType !== 1) return out;
  out.push(node);
  for (const child of node.children || []) walkElements(child, out);
  return out;
}

async function flush() {
  for (let i = 0; i < 12; i += 1) {
    await new Promise((r) => setImmediate(r));
  }
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    setInterval() { return 1; },
    clearInterval() {},
    addEventListener() {},
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const strip = getOrCreateById("boss-active-crews");
  const ticketList = getOrCreateById("boss-ticket-list");
  const statusBar = getOrCreateById("boss-tickets-status-bar");
  const startBtn = getOrCreateById("boss-start-crew-btn");
  const crewBadge = getOrCreateById("boss-crew-status-badge");
  const crewMeta = getOrCreateById("boss-crew-meta");
  const crewLogBox = getOrCreateById("boss-crew-log-box");
  const crewNotice = getOrCreateById("boss-crew-notice");
  const crewStepper = getOrCreateById("boss-crew-stepper");
  const crewFriction = getOrCreateById("boss-crew-friction");
  const refreshBtn = getOrCreateById("refresh-btn");

  // 1. Idle state (0 crews)
  assert.strictEqual(strip.classList.contains("is-idle"), true);
  assert.ok(strip.textContent.includes("0/2 slots running"), strip.textContent);
  assert.ok(strip.textContent.includes("Ready"), strip.textContent);

  // 2. Active state: 1 external autopilot crew (ticket_id: null!) with malicious worktree string
  const xssWorktree = "/tmp/wt/<img src=x onerror=alert(1)>";
  crewRuns = [
    {
      ticket_id: null,
      ticket_key: "TKT-0016",
      title: "Show active parallel crews",
      project: "nostromo-hq",
      crew_id: "Crew 1",
      source: "autopilot",
      worktree: xssWorktree,
      ui_port: 18082,
      status: "running",
      pid: 698033,
      current_stage: "DEV-C1",
      current_cycle: 1,
      max_cycles: 3,
      active_roles: ["dev"],
      stage_history: [
        { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
        { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "running" },
      ],
      started_at: "2026-12-09T23:53:32+01:00",
      log_file: "",
      log_tail: "",
    },
  ];
  refreshBtn.click();
  await flush();

  // 1 active crew + 1 open slot placeholder card on desktop
  assert.strictEqual(strip.classList.contains("is-idle"), false);
  const stripEls1 = walkElements(strip);
  assert.strictEqual(stripEls1.filter((e) => e.classList.contains("crew-slot-card")).length, 1);
  const idleCards = stripEls1.filter((e) => e.classList.contains("crew-slot-card-idle"));
  assert.strictEqual(idleCards.length, 1);
  assert.ok(strip.textContent.includes("Crew 1"), strip.textContent);
  assert.ok(strip.textContent.includes("Autopilot"), strip.textContent);
  assert.ok(strip.textContent.includes("Dev · C1/3"), strip.textContent);
  assert.ok(strip.textContent.includes("worktree · :18082"), strip.textContent);
  assert.ok(strip.textContent.includes("Crew 2 · Open Slot"), strip.textContent);

  // Ticket list badge matches by ticket_key even though ticket_id is null
  const tkt16Card = ticketList.children.find((c) => c.textContent.includes("TKT-0016"));
  assert.ok(tkt16Card, "TKT-0016 ticket card missing");
  assert.ok(tkt16Card.textContent.includes("Crew 1 · Dev C1"), tkt16Card.textContent);
  const tkt16Badges = walkElements(tkt16Card).filter((e) => e.classList.contains("badge"));
  assert.ok(tkt16Badges.length <= 3, `Expected <= 3 badges, got ${tkt16Badges.length}`);

  // 3. Filter ticket list to Done, then click Crew 1 card -> resets filter & selects TKT-0016!
  const doneFilterBtn = statusBar.children.find((b) => b.getAttribute("data-status") === "done");
  assert.ok(doneFilterBtn);
  doneFilterBtn.click();
  await flush();
  assert.strictEqual(ticketList.children.length, 1);

  const crew1Card = stripEls1.find((e) => e.classList.contains("crew-slot-card"));
  crew1Card.click();
  await flush();
  assert.strictEqual(getOrCreateById("boss-ticket-key").textContent, "TKT-0016");
  assert.strictEqual(startBtn.textContent, "Crew Running…");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(crewBadge.textContent, "Crew 1 · Dev · C1/3");
  assert.strictEqual(crewMeta.textContent, "Autopilot · :18082");
  assert.strictEqual(crewMeta.classList.contains("hidden"), false);
  // External run without log_file / log_tail hides Crew Output drawer
  assert.strictEqual(crewLogBox.classList.contains("hidden"), true);
  // Filter cleared so TKT-0016 is visible in ticket list again
  assert.strictEqual(ticketList.children.length, 4);

  // 4. Zero native title attributes anywhere in Boss crew UI + dark tooltip XSS-safe + Escape
  const bossCrewNodes = [
    ...walkElements(strip),
    ...walkElements(ticketList),
    crewBadge,
    crewMeta,
    ...walkElements(crewStepper),
  ];
  for (const node of bossCrewNodes) {
    assert.strictEqual(
      node.hasAttribute("title"),
      false,
      `Found forbidden native title on <${node.tagName} class="${node.className}">`
    );
  }
  const activeCrew1Card = walkElements(strip).find((e) => e.classList.contains("crew-slot-card"));
  assert.strictEqual(activeCrew1Card.getAttribute("aria-pressed"), "true");
  documentMock.dispatch("mouseover", { target: activeCrew1Card });
  assert.strictEqual(tooltipNode.classList.contains("hidden"), false);
  assert.ok(tooltipNode.textContent.includes(xssWorktree));
  assert.strictEqual(tooltipNode.children.length, 0); // strictly textContent, zero injected tags
  documentMock.dispatch("keydown", { key: "Escape" });
  assert.strictEqual(tooltipNode.classList.contains("hidden"), true);

  // 5. Add Crew 2 -> 2/2 busy; open ticket TKT-0017 shows "All Crews Busy" & "2/2 Crews Busy"
  crewRuns = [
    ...crewRuns,
    {
      ticket_id: 14,
      ticket_key: "TKT-0014",
      project: "nostromo-hq",
      crew_id: "Crew 2",
      source: "ui",
      worktree: "/tmp/wt/TKT-0014",
      ui_port: 18084,
      status: "running",
      pid: 698034,
      current_stage: "QA-C2 + UI-GRADER-C2",
      current_cycle: 2,
      max_cycles: 3,
      active_roles: ["qa", "ui-grader"],
      started_at: "2026-12-09T23:54:00+01:00",
      log_file: "/tmp/tkt14.log",
      log_tail: "running qa",
    },
  ];
  refreshBtn.click();
  await flush();
  assert.strictEqual(
    walkElements(strip).filter((e) => e.classList.contains("crew-slot-card")).length,
    2
  );
  assert.ok(strip.textContent.includes("Boss UI"), strip.textContent);
  assert.ok(strip.textContent.includes("QA + UI · C2/3"), strip.textContent);

  const tkt17Btn = ticketList.children.find((c) => c.textContent.includes("TKT-0017"));
  tkt17Btn.click();
  await flush();
  assert.strictEqual(startBtn.textContent, "All Crews Busy");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(crewBadge.textContent, "2/2 Crews Busy");

  // 6. Launch notice auto-dismisses on running -> failed while 409 API error is preserved
  crewRuns = [];
  refreshBtn.click();
  await flush();
  assert.strictEqual(startBtn.disabled, false);

  startCrewOutcome = {
    ok: true,
    status: 202,
    body: {
      ticket_id: 17,
      ticket_key: "TKT-0017",
      project: "nostromo-hq",
      crew_id: "Crew 1",
      source: "ui",
      ui_port: 18082,
      status: "running",
      pid: 9991,
      started_at: "2026-12-10T00:11:00+01:00",
      log_file: "/tmp/tkt17.log",
      log_tail: "",
    },
  };
  startBtn.click();
  await flush();
  assert.strictEqual(crewNotice.classList.contains("hidden"), false);
  assert.ok(crewNotice.textContent.includes("Launched nostromo-crew for TKT-0017"));

  // Hovering an active crew card opens dark tooltip; detaching on poll hides it
  const launchedCard = walkElements(strip).find((e) => e.classList.contains("crew-slot-card"));
  assert.ok(launchedCard);
  documentMock.dispatch("mouseover", { target: launchedCard });
  assert.strictEqual(tooltipNode.classList.contains("hidden"), false);

  // Transition TKT-0017 to failed -> failure shown, launch notice & tooltip cleared
  crewRuns = [
    {
      ...startCrewOutcome.body,
      status: "failed",
      exit_code: 1,
      finished_at: "2026-12-10T00:12:00+01:00",
      friction_summary: "Aborted: DEV-C1 exited with code 1",
      stage_history: [
        { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 1 },
      ],
    },
  ];
  refreshBtn.click();
  await flush();
  assert.strictEqual(tooltipNode.classList.contains("hidden"), true);
  assert.strictEqual(crewNotice.classList.contains("hidden"), true);
  assert.strictEqual(crewFriction.classList.contains("hidden"), false);
  assert.ok(crewBadge.textContent.includes("Last run failed"), crewBadge.textContent);

  // 7. Re-open TKT-0017 (updated_at newer than failed finished_at) -> stale failure hidden!
  ticketDetails["17"].updated_at = "2026-12-10T00:15:00+01:00";
  refreshBtn.click();
  await flush();
  assert.strictEqual(crewBadge.textContent, "Ready");
  assert.strictEqual(crewFriction.classList.contains("hidden"), true);
  assert.strictEqual(crewStepper.classList.contains("hidden"), true);

  // 8. 409 Conflict API error IS preserved across poll refreshes
  startCrewOutcome = {
    ok: false,
    status: 409,
    body: { detail: "All 2 crew slots are busy." },
  };
  startBtn.click();
  await flush();
  assert.strictEqual(crewNotice.classList.contains("hidden"), false);
  assert.strictEqual(crewNotice.classList.contains("alert-danger"), true);
  assert.ok(crewNotice.textContent.includes("All 2 crew slots are busy."));
  refreshBtn.click();
  await flush();
  assert.strictEqual(crewNotice.classList.contains("hidden"), false);
  assert.strictEqual(innerHtmlAssignments, 0);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
