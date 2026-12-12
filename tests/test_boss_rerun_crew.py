"""Deterministic backend, static contract, WCAG, and Node DOM tests for TKT-0017 (Rerun Crew)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewStartRequest, TicketDetailProxy


class _FakeProcess:
    def __init__(self, pid: int = 4242, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_ticket(
    ticket_id: int = 17,
    project: str = "nostromo-hq",
    status: str = "open",
) -> TicketDetailProxy:
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=f"TKT-{ticket_id:04d}",
        project=project,
        type="feature",
        title="Add clear Rerun Crew action",
        description="Provide one-click rerun recovery.",
        status=status,
        branch=None if project == "research" else f"feat/TKT-{ticket_id:04d}-rerun-crew",
        commit_hash=None,
        created_at="2026-12-12T10:00:00Z",
        updated_at="2026-12-12T10:05:00Z",
        context=[],
    )


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            crew_log_dir=tmp_path / "crew-logs",
            crew_state_dir=tmp_path / "crew-state",
        )
    )
    return TestClient(app)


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


def _setup_workspace_and_bin(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    log_dir = tmp_path / "crew-logs"
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir(parents=True)
    return workspace, fake_bin, log_dir, state_dir


# ---------------------------------------------------------------------------
# AC-3 & AC-5: Backend Rerun, Stale-PID Cleanup, Security, allow_done & Logs
# ---------------------------------------------------------------------------


def test_rerun_failed_and_succeeded_in_memory_replaces_prior_record_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3.2: Rerunning failed or succeeded ticket prunes prior in-memory run."""
    workspace, fake_bin, log_dir, state_dir = _setup_workspace_and_bin(tmp_path)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    procs = [
        _FakeProcess(pid=7101, returncode=None),
        _FakeProcess(pid=7102, returncode=None),
        _FakeProcess(pid=7103, returncode=None),
    ]
    spawn_idx = {"i": 0}

    def fake_popen(_cmd: list[str], **kwargs: Any) -> _FakeProcess:
        proc = procs[spawn_idx["i"]]
        spawn_idx["i"] += 1
        kwargs["stdout"].write(f"12:00:0{spawn_idx['i']} [INFO] ==> Starting BOSS-PLAN\n")
        kwargs["stdout"].flush()
        return proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=log_dir,
        crew_state_dir=state_dir,
    )
    client = TestClient(create_app(settings))

    # 1. Initial launch -> abort with exit 143
    r1 = client.post("/api/tickets/17/start-crew", json={})
    assert r1.status_code == 202
    assert r1.json()["pid"] == 7101
    procs[0].returncode = 143

    crew_after_fail = client.get("/api/crew").json()
    assert len(crew_after_fail["runs"]) == 1
    assert crew_after_fail["runs"][0]["status"] == "failed"
    assert crew_after_fail["runs"][0]["exit_code"] == 143

    # 2. Rerun after failure -> succeeds (202), prunes prior failed run (no duplicates!)
    r2 = client.post("/api/tickets/17/start-crew", json={})
    assert r2.status_code == 202
    assert r2.json()["pid"] == 7102
    assert r2.json()["status"] == "running"
    assert r2.json()["crew_id"] == "Crew 1"
    assert r2.json()["ui_port"] == 18082

    crew_after_rerun = client.get("/api/crew").json()
    tkt17_runs = [r for r in crew_after_rerun["runs"] if r["ticket_key"] == "TKT-0017"]
    assert len(tkt17_runs) == 1
    assert tkt17_runs[0]["status"] == "running"
    assert tkt17_runs[0]["pid"] == 7102

    # 3. Complete run 2 with exit 0 -> rerun again replaces succeeded entry cleanly
    procs[1].returncode = 0
    assert client.get("/api/crew").json()["runs"][0]["status"] == "succeeded"

    r3 = client.post("/api/tickets/17/start-crew", json={})
    assert r3.status_code == 202
    assert r3.json()["pid"] == 7103
    crew_after_third = client.get("/api/crew").json()
    tkt17_runs_3 = [r for r in crew_after_third["runs"] if r["ticket_key"] == "TKT-0017"]
    assert len(tkt17_runs_3) == 1
    assert tkt17_runs_3[0]["pid"] == 7103


def test_rerun_cleans_stale_dead_zombie_recycled_and_terminal_state_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3.2 & AC-5.3: Stale terminal, dead-PID, zombie & recycled-PID state files are cleaned."""
    workspace, fake_bin, log_dir, state_dir = _setup_workspace_and_bin(tmp_path)
    fake_proc_root = tmp_path / "proc"
    fake_proc_root.mkdir()

    # Fake zombie PID (use current process PID? No, mock os.kill to report alive for test PIDs!)
    zombie_pid = 88001
    recycled_pid = 88002
    dead_pid = 88003
    live_other_pid = 88004

    (fake_proc_root / str(zombie_pid)).mkdir()
    (fake_proc_root / str(zombie_pid) / "stat").write_text(
        f"{zombie_pid} (nostromo-crew) Z 1 1 1 0\n", encoding="utf-8"
    )
    (fake_proc_root / str(zombie_pid) / "cmdline").write_bytes(
        b"python3\x00/usr/local/bin/nostromo-crew\x00--ticket\x00TKT-0017\x00"
    )

    (fake_proc_root / str(recycled_pid)).mkdir()
    (fake_proc_root / str(recycled_pid) / "stat").write_text(
        f"{recycled_pid} (pytest) S 1 1 1 0\n", encoding="utf-8"
    )
    (fake_proc_root / str(recycled_pid) / "cmdline").write_bytes(
        b"python3\x00-m\x00pytest\x00-q\x00"
    )

    (fake_proc_root / str(live_other_pid)).mkdir()
    (fake_proc_root / str(live_other_pid) / "stat").write_text(
        f"{live_other_pid} (nostromo-crew) S 1 1 1 0\n", encoding="utf-8"
    )
    (fake_proc_root / str(live_other_pid) / "cmdline").write_bytes(
        b"python3\x00/home/agent/.local/bin/nostromo-crew\x00/tmp/ws/nostromo-hq\x00--ticket\x00TKT-0019\x00"
    )

    alive_pids = {zombie_pid, recycled_pid, live_other_pid}

    def fake_kill(pid: int, _sig: int) -> None:
        if pid not in alive_pids:
            raise ProcessLookupError(f"No such process: {pid}")

    monkeypatch.setattr("nostromo_hq.collectors.crew.os.kill", fake_kill)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", fake_proc_root)

    # Create 4 stale files for TKT-0017 (dead, zombie, recycled, terminal failed) + 1 malformed +
    # 1 live Crew 1 state file for TKT-0019 (occupies slot 1 -> TKT-0017 must get Crew 2!)
    dead_file = state_dir / "TKT-0017-dead.json"
    dead_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "running",
                "pid": dead_pid,
                "crew_id": "Crew 2",
                "ui_port": 18084,
                "started_at": "2026-12-12T09:00:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    zombie_file = state_dir / "TKT-0017-zombie.json"
    zombie_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "running",
                "pid": zombie_pid,
                "crew_id": "Crew 2",
                "started_at": "2026-12-12T09:01:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    recycled_file = state_dir / "TKT-0017-recycled.json"
    recycled_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "running",
                "pid": recycled_pid,
                "crew_id": "Crew 2",
                "started_at": "2026-12-12T09:02:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    failed_file = state_dir / "TKT-0017-failed.json"
    failed_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "failed",
                "exit_code": 143,
                "started_at": "2026-12-12T09:03:00+01:00",
                "finished_at": "2026-12-12T09:04:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    malformed_file = state_dir / "broken.json"
    malformed_file.write_text("{not-valid-json", encoding="utf-8")

    live_other_file = state_dir / "TKT-0019.json"
    live_other_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0019",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_other_pid,
                "crew_id": "Crew 1",
                "ui_port": 18082,
                "started_at": "2026-12-12T09:10:00+01:00",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )
    new_proc = _FakeProcess(pid=89017, returncode=None)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: new_proc,
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=log_dir,
        crew_state_dir=state_dir,
    )
    client = TestClient(create_app(settings))

    # 1 live slot (TKT-0019) + stale dead/zombie/recycled TKT-0017 -> must launch in Crew 2!
    resp = client.post("/api/tickets/17/start-crew", json={})
    assert resp.status_code == 202
    data = resp.json()
    assert data["ticket_key"] == "TKT-0017"
    assert data["status"] == "running"
    assert data["crew_id"] == "Crew 2"
    assert data["ui_port"] == 18084

    # All 4 stale TKT-0017 files removed; malformed and live TKT-0019 untouched
    assert not dead_file.exists()
    assert not zombie_file.exists()
    assert not recycled_file.exists()
    assert not failed_file.exists()
    assert malformed_file.exists()
    assert live_other_file.exists()

    # GET /api/crew has strictly TKT-0019 (Crew 1) and TKT-0017 (Crew 2), no stale duplicates
    crew_runs = client.get("/api/crew").json()["runs"]
    assert [(r["ticket_key"], r["status"]) for r in crew_runs] == [
        ("TKT-0019", "running"),
        ("TKT-0017", "running"),
    ]


def test_rerun_blocks_truly_live_state_file_and_never_unlinks_outside_symlink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3.2 & AC-5.3: Live state returns 409; outside symlink in state dir is never unlinked."""
    workspace, fake_bin, log_dir, state_dir = _setup_workspace_and_bin(tmp_path)
    fake_proc_root = tmp_path / "proc"
    fake_proc_root.mkdir()

    live_pid = 91017
    (fake_proc_root / str(live_pid)).mkdir()
    (fake_proc_root / str(live_pid) / "stat").write_text(
        f"{live_pid} (nostromo-crew) S 1 1 1 0\n", encoding="utf-8"
    )
    (fake_proc_root / str(live_pid) / "cmdline").write_bytes(
        b"python3\x00/home/agent/.local/bin/nostromo-crew\x00/tmp/ws/nostromo-hq\x00--ticket\x00TKT-0018\x00"
    )

    def fake_kill(pid: int, _sig: int) -> None:
        if pid != live_pid:
            raise ProcessLookupError(f"dead: {pid}")

    monkeypatch.setattr("nostromo_hq.collectors.crew.os.kill", fake_kill)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", fake_proc_root)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    # 1. Live state file for TKT-0018 -> 409 Conflict & file remains untouched
    live_file = state_dir / "TKT-0018.json"
    live_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0018",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "crew_id": "Crew 1",
                "ui_port": 18082,
                "started_at": "2026-12-12T10:00:00+01:00",
            }
        ),
        encoding="utf-8",
    )

    # 2. Outside-root symlink for TKT-0017 (stale failed JSON outside crew_state_dir)
    outside_target = tmp_path / "sensitive-outside.json"
    outside_target.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "failed",
                "exit_code": 1,
                "started_at": "2026-12-12T08:00:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    symlink_entry = state_dir / "TKT-0017-link.json"
    symlink_entry.symlink_to(outside_target)

    # Also test an internal symlink pointing to a file inside state_dir
    inside_real = state_dir / "TKT-0017-other.txt"
    inside_real.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "failed",
                "exit_code": 2,
                "started_at": "2026-12-12T08:05:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    inside_symlink = state_dir / "TKT-0017-internal-link.json"
    inside_symlink.symlink_to(inside_real)

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: _FakeProcess(pid=92017, returncode=None),
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=log_dir,
        crew_state_dir=state_dir,
    )
    client = TestClient(create_app(settings))

    conflict = client.post("/api/tickets/18/start-crew", json={})
    assert conflict.status_code == 409
    assert "already running" in conflict.json()["detail"].lower()
    assert live_file.exists()

    # Launch TKT-0017 -> succeeds (202), symlinks and outside target MUST NOT be unlinked,
    # and GET /api/crew suppresses older terminal records for running TKT-0017!
    rerun = client.post("/api/tickets/17/start-crew", json={})
    assert rerun.status_code == 202
    assert outside_target.exists()
    assert symlink_entry.is_symlink()
    assert inside_symlink.is_symlink()
    assert inside_real.exists()

    crew_runs = client.get("/api/crew").json()["runs"]
    tkt17_entries = [r for r in crew_runs if r["ticket_key"] == "TKT-0017"]
    assert len(tkt17_entries) == 1
    assert tkt17_entries[0]["status"] == "running"
    assert tkt17_entries[0]["pid"] == 92017


def test_done_ticket_allow_done_opt_in_for_code_and_research_and_same_second_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3.2 & AC-5.1: allow_done opt-in on done code/research tickets + unique logs."""
    workspace, fake_bin, log_dir, state_dir = _setup_workspace_and_bin(tmp_path)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")

    # Freeze timestamp to test same-second log filename collision safety
    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 12, 12, 17, 30, 0).astimezone(tz)

    monkeypatch.setattr("nostromo_hq.collectors.crew.datetime", _FrozenDatetime)

    tickets = {
        "17": _make_ticket(17, "nostromo-hq", "done"),
        "21": _make_ticket(21, "research", "done"),
    }
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: tickets[str(tid)],
    )

    spawned: list[dict[str, Any]] = []
    procs: list[_FakeProcess] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(pid=6000 + len(procs), returncode=None)
        procs.append(proc)
        spawned.append({"cmd": cmd, "cwd": kwargs.get("cwd")})
        kwargs["stdout"].write(f"log-body-{len(procs)}\n")
        kwargs["stdout"].flush()
        return proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=log_dir,
        crew_state_dir=state_dir,
    )
    client = TestClient(create_app(settings))

    # 1. Done ticket rejected by default (omitted body and explicit allow_done=False)
    r_omitted = client.post("/api/tickets/17/start-crew")
    assert r_omitted.status_code == 409
    assert "already done" in r_omitted.json()["detail"].lower()

    r_false = client.post("/api/tickets/17/start-crew", json={"allow_done": False})
    assert r_false.status_code == 409
    assert "already done" in r_false.json()["detail"].lower()

    # 2. Done code ticket accepted when allow_done=True
    r_done_code = client.post(
        "/api/tickets/17/start-crew",
        json={"allow_done": True, "skip_ui": True},
    )
    assert r_done_code.status_code == 202
    first_log = Path(r_done_code.json()["log_file"])
    assert first_log.name == "TKT-0017-20261212-173000.log"
    assert "--skip-ui" in spawned[0]["cmd"]

    # While still running, duplicate allow_done=True must still return 409!
    r_dup_live = client.post("/api/tickets/17/start-crew", json={"allow_done": True})
    assert r_dup_live.status_code == 409
    assert "already running" in r_dup_live.json()["detail"].lower()

    # 3. Done research ticket accepted when allow_done=True (occupies Crew 2)
    r_done_research = client.post(
        "/api/tickets/21/start-crew",
        json={"allow_done": True},
    )
    assert r_done_research.status_code == 202
    assert r_done_research.json()["project"] == "research"
    assert r_done_research.json()["ui_port"] is None
    assert "--research" in spawned[1]["cmd"]

    # 4. Finish first TKT-0017 run and rerun within the EXACT same second -> unique log file!
    procs[0].returncode = 1
    r_same_sec = client.post("/api/tickets/17/start-crew", json={"allow_done": True})
    assert r_same_sec.status_code == 202
    second_log = Path(r_same_sec.json()["log_file"])
    assert second_log != first_log
    assert second_log.name == "TKT-0017-20261212-173000-2.log"
    # First log was NOT overwritten!
    assert "log-body-1" in first_log.read_text(encoding="utf-8")
    assert "log-body-3" in second_log.read_text(encoding="utf-8")


def test_crew_start_request_default_and_direct_manager_suppression(tmp_path: Path) -> None:
    """Verify CrewStartRequest defaults allow_done=False and _collect_merged_runs_locked dedups."""
    req = CrewStartRequest()
    assert req.allow_done is False
    assert req.skip_ui is False
    assert req.max_cycles == 3

    workspace, fake_bin, log_dir, state_dir = _setup_workspace_and_bin(tmp_path)
    fake_proc_root = tmp_path / "empty-proc"
    fake_proc_root.mkdir()
    # Write a stale failed state file for TKT-0099 while in-memory has running TKT-0099
    (state_dir / "TKT-0099.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0099",
                "project": "nostromo-hq",
                "status": "failed",
                "exit_code": 143,
                "source": "cli",
                "started_at": "2026-12-12T08:00:00+01:00",
            }
        ),
        encoding="utf-8",
    )
    manager = CrewManager(
        DashboardSettings(
            workspace_dir=workspace,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_bin=str(fake_bin),
            crew_log_dir=log_dir,
            crew_state_dir=state_dir,
        ),
        proc_root=fake_proc_root,
    )
    from nostromo_hq.collectors.crew import _TrackedCrewRun

    manager._runs.append(
        _TrackedCrewRun(
            ticket_id=99,
            ticket_key="TKT-0099",
            project="nostromo-hq",
            started_at="2026-12-12T10:00:00+01:00",
            skip_ui=False,
            log_path=log_dir / "TKT-0099.log",
            command="nostromo-crew --ticket TKT-0099",
            process=_FakeProcess(pid=99999, returncode=None),
            crew_id="Crew 1",
            source="ui",
            ui_port=18082,
        )
    )
    payload = manager.list_runs()
    tkt99 = [r for r in payload.runs if r.ticket_key == "TKT-0099"]
    assert len(tkt99) == 1
    assert tkt99[0].status == "running"


# ---------------------------------------------------------------------------
# AC-4 & DES-1..DES-10: Static HTML, CSS, WCAG AA Contrast & Asset Hygiene
# ---------------------------------------------------------------------------


class _RerunHtmlAuditor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.primary_buttons: list[str | None] = []
        self.native_titles: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.crew_controls_children: list[str] = []
        self._controls_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        eid = amap.get("id")
        classes = (amap.get("class") or "").split()
        if eid:
            self.all_ids.append(eid)
            self.by_id[eid] = (lower, amap)
        if "title" in amap:
            self.native_titles.append(eid or lower)
        if lower == "button" and "btn-primary" in classes:
            self.primary_buttons.append(eid)
        if lower == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))
        if lower == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))

        if self._controls_depth > 0:
            if self._controls_depth == 1:
                self.crew_controls_children.append(eid or lower)
            if lower not in {"input", "br", "hr", "img", "meta", "link"}:
                self._controls_depth += 1
        elif "boss-crew-controls" in classes:
            self._controls_depth = 1

    def handle_endtag(self, tag: str) -> None:
        if self._controls_depth > 0 and tag.lower() not in {
            "input",
            "br",
            "hr",
            "img",
            "meta",
            "link",
        }:
            self._controls_depth -= 1


def test_static_html_css_wcag_accent_budget_and_v25_hygiene(tmp_path: Path) -> None:
    """AC-4 & DES-6/DES-9: Verify hash parity, accent budget, DOM slots, CSS rules, and WCAG AA."""
    client = _make_client(tmp_path)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text

    parser = _RerunHtmlAuditor()
    parser.feed(html)

    assert len(parser.all_ids) == len(set(parser.all_ids)), "Duplicate DOM IDs found"
    assert parser.native_titles == [], f"Native title attributes forbidden: {parser.native_titles}"
    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.crew_controls_children == [
        "boss-start-crew-btn",
        "boss-reopen-ticket-btn",
        "boss-rerun-done-wrap",
        "boss-crew-skip-toggle",
    ]

    for required_id in (
        "boss-rerun-done-wrap",
        "boss-rerun-done-btn",
        "boss-rerun-done-confirm",
        "boss-rerun-done-confirm-btn",
        "boss-rerun-done-cancel-btn",
        "boss-crew-friction-cta",
    ):
        assert required_id in parser.by_id, f"Missing required element #{required_id}"

    # Verify non-primary classes on done rerun controls
    for btn_id in (
        "boss-rerun-done-btn",
        "boss-rerun-done-confirm-btn",
        "boss-rerun-done-cancel-btn",
    ):
        tag, attrs = parser.by_id[btn_id]
        assert tag == "button"
        assert attrs.get("type") == "button"
        assert "btn-primary" not in (attrs.get("class") or "").split()

    # Exact byte parity and Cache-Control: no-cache for content-hashed assets
    for ver_path, raw_path in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(ver_path)
        r_raw = client.get(raw_path)
        assert r_ver.status_code == 200
        assert r_raw.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert r_raw.headers.get("cache-control") == "no-cache"
        assert ver_path == f"{raw_path}?v={hashlib.sha256(r_raw.content).hexdigest()[:8]}"
        assert r_ver.content == r_raw.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    assert css.count("{") == css.count("}")
    for selector in (
        ".boss-rerun-done-wrap",
        ".boss-rerun-done-confirm",
        ".boss-rerun-done-prompt",
        ".boss-rerun-done-confirm-btn",
        ".boss-rerun-done-cancel-btn",
        ".crew-friction-cta",
        ".crew-friction-rerun-btn",
        ".crew-friction-dismiss-btn",
    ):
        assert selector in css, f"Missing CSS selector {selector}"

    # Mobile tap targets >= 34px (36px target) and reduced-motion rules
    assert "min-height: 36px;" in css
    reduced_idx = css.index("@media (prefers-reduced-motion: reduce)")
    reduced_slice = css[reduced_idx : reduced_idx + 1200]
    for token in (
        ".crew-friction-rerun-btn",
        ".crew-friction-dismiss-btn",
        ".boss-rerun-done-confirm-btn",
        ".boss-rerun-done-cancel-btn",
    ):
        assert token in reduced_slice

    # Security: zero unsafe DOM sinks and zero native title assignments in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", 'setAttribute("title"'):
        assert forbidden not in js, f"Forbidden pattern {forbidden!r} found in app.js"
    assert not re.search(r"\bwindow\.(?:confirm|alert)\s*\(", js)

    # WCAG AA contrast checks (>= 4.5:1) for all new DESIGN.md Section 4 color pairs
    contrast_pairs = [
        ("#eef3f9", "#0e151f"),  # done Rerun ghost default
        ("#eef3f9", "#1d293b"),  # done Rerun ghost hover
        ("#93a7bf", "#0e151f"),  # done Rerun ghost disabled
        ("#fde047", "#36290c"),  # done confirm prompt on warn-bg
        ("#fef08a", "#241b08"),  # Confirm Rerun default
        ("#fef9c3", "#4a3811"),  # Confirm Rerun hover
        ("#d6c99a", "#2a200a"),  # Confirm Rerun disabled
        ("#eef3f9", "#36290c"),  # Cancel default
        ("#ffffff", "#4a3811"),  # Cancel hover
        ("#fee2e2", "#240c12"),  # Friction Rerun Crew default
        ("#ffffff", "#591a27"),  # Friction Rerun Crew hover
        ("#d6b4bb", "#2b1016"),  # Friction Rerun Crew disabled
        ("#fecaca", "#3b131b"),  # Friction Dismiss default
        ("#ffffff", "#521a25"),  # Friction Dismiss hover
    ]
    for fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {fg} on {bg}: {ratio:.2f}:1"


# ---------------------------------------------------------------------------
# AC-1, AC-2, AC-3, AC-5: Full Node DOM Interactive & GÖDEL Race Tests
# ---------------------------------------------------------------------------


def test_node_dom_rerun_crew_inline_friction_done_confirm_and_async_races(
    tmp_path: Path,
) -> None:
    """AC-1..AC-3 & AC-5: Full interactive Rerun Crew, Dismiss, Done confirm, busy & async races."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    client = _make_client(tmp_path)
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(owner) {
    this._owner = owner;
    this._set = new Set();
  }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _syncToOwner() {
    this._owner._className = Array.from(this._set).join(" ");
  }
  add(...names) {
    for (const n of names) if (n) this._set.add(n);
    this._syncToOwner();
  }
  remove(...names) {
    for (const n of names) this._set.delete(n);
    this._syncToOwner();
  }
  toggle(name, force) {
    const next = force === undefined ? !this._set.has(name) : Boolean(force);
    if (next) this._set.add(name);
    else this._set.delete(name);
    this._syncToOwner();
    return next;
  }
  contains(name) {
    return this._set.has(name);
  }
}

class MockElement {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag || "div").toUpperCase();
    this.id = id;
    this._className = "";
    this.classList = new MockClassList(this);
    this.attrs = Object.create(null);
    this.dataset = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.open = false;
    this.value = "";
    this.type = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this._textContent = "";
    this.focusedCount = 0;
  }
  get className() { return this._className; }
  set className(val) {
    this._className = String(val || "");
    this.classList._syncFromString(this._className);
  }
  get textContent() {
    if (this.children.length > 0 && !this._textContent) {
      return this.children.map((c) => c.textContent).join("");
    }
    return this._textContent;
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children = [];
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(child) {
    if (!child) return child;
    if (child.tagName === "#FRAGMENT") {
      for (const grand of child.children) {
        grand.parentNode = this;
        this.children.push(grand);
      }
      child.children = [];
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    if (child.id) byId[child.id] = child;
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
    if (k === "id") {
      this.id = String(v);
      byId[this.id] = this;
    }
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  hasAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k);
  }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  click() {
    if (this.disabled) return;
    const fns = this.listeners.click || [];
    for (const fn of fns) fn({ type: "click", target: this, preventDefault() {} });
  }
  focus() {
    this.focusedCount += 1;
    documentMock.activeElement = this;
  }
  closest() { return null; }
  querySelectorAll(selector) {
    const res = [];
    const walk = (n) => {
      for (const c of n.children) {
        if (selector.startsWith(".") && c.classList && c.classList.contains(selector.slice(1))) {
          res.push(c);
        }
        walk(c);
      }
    };
    walk(this);
    return res;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  getBoundingClientRect() {
    return { top: 0, left: 0, right: 120, bottom: 36, width: 120, height: 36 };
  }
}

const byId = Object.create(null);
function register(id, tag = "div", cls = "") {
  const el = new MockElement(tag, id);
  if (cls) el.className = cls;
  byId[id] = el;
  return el;
}

[
  ["overall-health-badge", "span"],
  ["last-updated", "time"],
  ["live-refresh-pill", "div"],
  ["live-refresh-toggle", "button"],
  ["live-refresh-label", "span"],
  ["refresh-interval", "select"],
  ["refresh-btn", "button"],
  ["global-error-banner", "div", "alert-banner alert-danger hidden"],
  ["panel-tab-overview", "div"],
  ["panel-tab-boss", "section"],
  ["panel-tab-ui-designer", "section"],
  ["panel-tab-dev", "section"],
  ["panel-tab-qa", "section"],
  ["panel-tab-ui-grader", "section"],
  ["boss-agent-core", "div"],
  ["tab-status-overview", "span"],
  ["tab-status-boss", "span"],
  ["tab-status-ui-designer", "span"],
  ["tab-status-dev", "span"],
  ["tab-status-qa", "span"],
  ["tab-status-ui-grader", "span"],
  ["overview-active-crews", "section"],
  ["overview-active-crews-badge", "span"],
  ["overview-active-crews-notice", "div", "alert-banner hidden"],
  ["overview-active-crews-grid", "div"],
  ["boss-active-crews", "div"],
  ["boss-active-crews-dot", "span"],
  ["boss-active-crews-summary", "span"],
  ["boss-active-crews-badge", "span"],
  ["boss-active-crews-notice", "div", "alert-banner hidden"],
  ["boss-active-crews-grid", "div"],
  ["boss-tickets-panel", "section"],
  ["boss-tickets-summary", "span"],
  ["boss-tickets-status-badge", "span"],
  ["boss-tickets-notice", "div", "alert-banner hidden"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div"],
  ["boss-mobile-detail-bar", "div"],
  ["boss-mobile-back-btn", "button"],
  ["boss-mobile-detail-ticket-key", "span"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-detail", "div", "hidden"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div", "hidden"],
  ["boss-start-crew-btn", "button", "btn-primary"],
  ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
  ["boss-rerun-done-wrap", "div", "boss-rerun-done-wrap hidden"],
  ["boss-rerun-done-btn", "button", "btn-ghost boss-rerun-done-btn"],
  ["boss-rerun-done-confirm", "div", "boss-rerun-done-confirm hidden"],
  ["boss-rerun-done-confirm-btn", "button", "boss-rerun-done-confirm-btn"],
  ["boss-rerun-done-cancel-btn", "button", "boss-rerun-done-cancel-btn"],
  ["boss-crew-skip-toggle", "label"],
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span", "badge badge-neutral"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol", "crew-stepper-list"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-friction-cta", "div", "crew-friction-cta hidden"],
  ["boss-crew-notice", "div", "alert-banner hidden"],
  ["boss-crew-log-box", "div", "hidden"],
  ["boss-crew-log-details", "details"],
  ["boss-crew-log-meta", "span"],
  ["boss-crew-log-tail", "pre"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-dialogue-mode-chat", "button"],
  ["boss-dialogue-mode-all", "button"],
  ["boss-dialogue-heading", "h4"],
  ["boss-dialogue-triage-status", "span", "hidden"],
  ["boss-dialogue-count", "span"],
  ["boss-dialogue-disclosure-bar", "div", "hidden"],
  ["boss-dialogue-thread", "ul"],
  ["boss-dialogue-error", "div", "alert-banner hidden"],
  ["boss-dialogue-form", "form"],
  ["boss-dialogue-role", "select"],
  ["boss-ask-reasoning-btn", "button"],
  ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"],
  ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div", "hidden"],
  ["boss-dialogue-submit-btn", "button", "btn-primary"],
  ["boss-agent-details", "details"],
  ["boss-agent-details-meta", "span"],
  ["metrics-source", "span"],
  ["metrics-status-badge", "span"],
  ["metrics-notice", "div", "hidden"],
  ["metrics-body", "div"],
  ["workspaces-summary", "span"],
  ["workspaces-status-badge", "span"],
  ["workspaces-notice", "div", "hidden"],
  ["workspaces-body", "div"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["kpi-card-shipped", "div"],
  ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"],
  ["kpi-card-velocity", "div"],
  ["kpi-velocity-value", "span"],
  ["kpi-velocity-sub", "span"],
  ["kpi-card-gates", "div"],
  ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"],
  ["kpi-card-friction", "div"],
  ["kpi-friction-value", "span"],
  ["kpi-friction-sub", "span"],
  ["filter-project", "select"],
  ["filter-role", "select"],
  ["filter-crew", "select"],
  ["filter-status", "select"],
  ["filter-reset-btn", "button"],
  ["telemetry-table-body", "tbody"],
  ["telemetry-disclosure-bar", "div", "hidden"],
  ["workloads-summary", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["workloads-body", "div"],
  ["footer-git-commit", "span"],
  ["footer-host-uptime", "span"],
].forEach(([id, tag, cls]) => register(id, tag, cls));

const docListeners = Object.create(null);
const documentMock = {
  activeElement: null,
  body: new MockElement("body"),
  getElementById(id) {
    if (!byId[id]) register(id, "div");
    return byId[id];
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return new MockElement(tag); },
  createTextNode(text) {
    return { nodeType: 3, tagName: "#TEXT", textContent: String(text ?? ""), children: [] };
  },
  createDocumentFragment() {
    return {
      nodeType: 11,
      tagName: "#FRAGMENT",
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
  addEventListener(type, fn) {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
  dispatchKeydown(key) {
    const evt = {
      key,
      target: documentMock.activeElement || documentMock.body,
      defaultPrevented: false,
      isComposing: false,
      keyCode: 0,
      repeat: false,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      preventDefault() { this.defaultPrevented = true; },
    };
    for (const fn of docListeners.keydown || []) fn(evt);
    return evt;
  },
};

const ticketsDb = {
  "1": {
    id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", type: "feature",
    status: "open", title: "Failed code ticket", description: "Desc 1", context: [],
  },
  "2": {
    id: 2, ticket_key: "TKT-0002", project: "research", type: "task",
    status: "open", title: "Failed research ticket", description: "Desc 2", context: [],
  },
  "3": {
    id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", type: "feature",
    status: "done", title: "Completed code ticket", description: "Desc 3", context: [],
  },
  "4": {
    id: 4, ticket_key: "TKT-0004", project: "nostromo-hq", type: "feature",
    status: "open", title: "Active fix loop ticket", description: "Desc 4",
    context: [
      {
        id: 41,
        role: "qa",
        kind: "qa_report",
        content: "Verdict: FAIL\nCycle: 1\nDEF-1: broken filter",
        created_at: "2026-12-12T10:05:00Z",
      },
    ],
  },
  "5": {
    id: 5, ticket_key: "TKT-0005", project: "nostromo-hq", type: "feature",
    status: "open", title: "Long merge conflict ticket", description: "Desc 5", context: [],
  },
  "6": {
    id: 6, ticket_key: "TKT-0006", project: "nostromo-hq", type: "feature",
    status: "open", title: "Ready open ticket", description: "Desc 6", context: [],
  },
  "7": {
    id: 7, ticket_key: "TKT-0007", project: "research", type: "task",
    status: "done", title: "Completed research ticket", description: "Desc 7", context: [],
  },
};

let currentDashboardCrewRuns = [
  {
    ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", status: "failed",
    pid: 1001, exit_code: 143,
    started_at: "2026-12-12T10:00:00Z", finished_at: "2026-12-12T10:02:00Z",
    current_stage: "DEV-C1", friction_summary: "Aborted: DEV-C1 exited with code 143",
    stage_history: [
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 143 },
    ],
  },
  {
    ticket_id: 2, ticket_key: "TKT-0002", project: "research", status: "failed",
    pid: 1002, exit_code: 1,
    started_at: "2026-12-12T10:01:00Z", finished_at: "2026-12-12T10:03:00Z",
    current_stage: "RESEARCH", friction_summary: "Aborted: RESEARCH exited with code 1",
    stage_history: [
      { stage: "RESEARCH", role: "boss", step: "boss", status: "failed", exit_code: 1 },
    ],
  },
  {
    ticket_id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", status: "succeeded",
    pid: 1003, exit_code: 0,
    started_at: "2026-12-12T09:00:00Z", finished_at: "2026-12-12T09:20:00Z",
    current_stage: "DONE", stage_history: [],
  },
  {
    ticket_id: 4, ticket_key: "TKT-0004", project: "nostromo-hq", status: "running",
    pid: 1004, crew_id: "Crew 1", ui_port: 18082, current_cycle: 2, max_cycles: 3,
    started_at: "2026-12-12T10:04:00Z", current_stage: "DEV-C2", active_roles: ["dev"],
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 -> Dev fixing",
    stage_history: [{ stage: "DEV-C2", role: "dev", step: "dev", cycle: 2, status: "running" }],
  },
  {
    ticket_id: 5, ticket_key: "TKT-0005", project: "nostromo-hq", status: "failed",
    pid: 1005, exit_code: 2,
    started_at: "2026-12-12T09:50:00Z", finished_at: "2026-12-12T09:55:00Z",
    current_stage: "MERGE-CONFLICT",
    failure_reason:
      "Non-tiny merge conflict against main in src/nostromo_hq/static/app.js and " +
      "src/nostromo_hq/static/styles.css while rebasing branch " +
      "feat/TKT-0005-long-conflict-description-exceeding-clamp-threshold-cleanly.",
    stage_history: [
      { stage: "BOSS-SHIP", role: "boss", step: "ship", status: "failed", exit_code: 2 },
    ],
  },
];

let postCrewController = null;
let dashboardFetchController = null;
const postCrewRequests = [];

function mkResp(ok, status, data) {
  return { ok, status, json: async () => data };
}

function makeDashboardPayload(runsOverride = null) {
  const runs = runsOverride || currentDashboardCrewRuns;
  return {
    generated_at: "2026-12-12T16:55:00+01:00",
    git_commit: "7c41ff5",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "test", total: Object.keys(ticketsDb).length,
      by_status: { open: 5, done: 2 }, projects: ["nostromo-hq", "research"],
      tickets: Object.values(ticketsDb),
    },
    crew: {
      status: "ok", error: null, max_concurrent_crews: 2,
      active_projects: runs.filter((r) => r.status === "running").map((r) => r.project),
      runs,
    },
    autopilot: {
      enabled: true,
      paused: false,
      timer_active: true,
      sweep_running: false,
      pause_file: "/tmp/p",
    },
  };
}

function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    if (dashboardFetchController) {
      const ctrl = dashboardFetchController;
      dashboardFetchController = null;
      return new Promise((resolve) => {
        ctrl.resolve = (runsOverride) =>
          resolve(mkResp(true, 200, makeDashboardPayload(runsOverride)));
      });
    }
    return Promise.resolve(mkResp(true, 200, makeDashboardPayload()));
  }
  const startMatch = u.match(/^\/api\/tickets\/([^/]+)\/start-crew$/);
  if (startMatch) {
    const tid = decodeURIComponent(startMatch[1]);
    const parsedBody = opts.body ? JSON.parse(opts.body) : {};
    postCrewRequests.push({ ticketId: tid, body: parsedBody });
    if (postCrewController) {
      const ctrl = postCrewController;
      postCrewController = null;
      return new Promise((resolve, reject) => {
        ctrl.resolve = resolve;
        ctrl.reject = reject;
      });
    }
    const tkt = ticketsDb[tid];
    return Promise.resolve(mkResp(true, 202, {
      ticket_id: tkt.id, ticket_key: tkt.ticket_key, project: tkt.project,
      status: "running", pid: 9000 + tkt.id, crew_id: "Crew 2",
      ui_port: tkt.project === "research" ? null : 18084,
      started_at: "2026-12-12T17:00:00Z",
      current_stage: tkt.project === "research" ? "RESEARCH" : "BOSS-PLAN",
      stage_history: [],
    }));
  }
  const detailMatch = u.match(/^\/api\/tickets\/([^/]+)$/);
  if (detailMatch) {
    const tid = decodeURIComponent(detailMatch[1]);
    return Promise.resolve(mkResp(true, 200, ticketsDb[tid]));
  }
  return Promise.resolve(mkResp(true, 200, {}));
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
    "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
    "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const instrumented = appJs.replace(
  bootTailRe,
  `setActiveTab("boss", { updateHash: false });
  bindEvents();
  globalThis.__hq = {
    state, els, selectBossTicket, refreshDashboard, renderCrewRuns, renderBossCrewControls,
  };
})();\n`
);

const sandbox = {
  window: {
    location: { hash: "#boss" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout,
    clearTimeout,
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    matchMedia() { return { matches: false }; },
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);

const flush = () => new Promise((r) => setTimeout(r, 0));

(async () => {
  const { state, els, selectBossTicket, refreshDashboard, renderCrewRuns } = sandbox.__hq;
  await refreshDashboard();
  await flush();
  assert.strictEqual(
    els.globalErrorBanner.classList.contains("hidden"),
    true,
    `Unexpected dashboard error: ${els.globalErrorBanner.textContent}`
  );

  // 1. AC-1 & AC-2: Failed non-research ticket (TKT-0001) -> Rerun Crew + inline CTA + Dismiss
  await selectBossTicket(1);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossStartCrewBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(els.bossStartCrewBtn.disabled, false);
  assert.strictEqual(els.bossRerunDoneWrap.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewFriction.classList.contains("is-danger"), true);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(els.bossCrewFrictionCta.classList.contains("hidden"), false);

  const frictionRerun1 = byId["boss-crew-friction-rerun-btn"];
  const frictionDismiss1 = byId["boss-crew-friction-dismiss-btn"];
  assert.ok(frictionRerun1 && frictionDismiss1, "Inline Rerun Crew and Dismiss must exist");
  assert.strictEqual(frictionRerun1.textContent, "Rerun Crew");
  assert.strictEqual(frictionRerun1.classList.contains("btn-primary"), false);
  assert.strictEqual(frictionRerun1.disabled, false);
  assert.strictEqual(frictionDismiss1.textContent, "Dismiss");

  // Dismiss hides banner across polls, keeps primary Rerun Crew enabled, isolates from Ticket 2
  frictionDismiss1.click();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(documentMock.activeElement, els.bossStartCrewBtn);

  // Background poll with same failed run MUST NOT resurrect dismissed banner
  await refreshDashboard();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");

  // Switching to failed research ticket (TKT-0002) -> shows its banner + Rerun Research
  await selectBossTicket(2);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Research");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(byId["boss-crew-friction-rerun-btn"].textContent, "Rerun Research");

  // Switching back to TKT-0001 -> still dismissed; then newer failed run resurrects banner!
  await selectBossTicket(1);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  currentDashboardCrewRuns = currentDashboardCrewRuns.map((r) =>
    r.ticket_id === 1
      ? {
          ...r,
          pid: 1999,
          finished_at: "2026-12-12T11:00:00Z",
          friction_summary: "Aborted: QA-C1 exited with code 1",
        }
      : r
  );
  await refreshDashboard();
  assert.strictEqual(
    els.bossCrewFriction.classList.contains("hidden"),
    false,
    "New failed run must resurface banner"
  );

  // 2. Ready open ticket (TKT-0006) -> Start Crew
  await selectBossTicket(6);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);

  // 3. Long MERGE-CONFLICT -> Show more in actions + Rerun/Dismiss in cta (no collision)
  await selectBossTicket(5);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossCrewFrictionActions.children.length, 1);
  assert.strictEqual(els.bossCrewFrictionActions.children[0].textContent, "Show more");
  assert.strictEqual(els.bossCrewFrictionCta.classList.contains("hidden"), false);
  assert.strictEqual(els.bossCrewFrictionCta.children.length, 2);

  // 4. Active Cycle 2+ Fix-Loop Spotlight (TKT-0004) -> NO Rerun Crew or Dismiss!
  await selectBossTicket(4);
  assert.strictEqual(els.bossCrewFriction.classList.contains("is-fix-loop-spotlight"), true);
  assert.strictEqual(els.bossCrewFrictionCta.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewFrictionCta.children.length, 0);
  const hasJumpBtn = els.bossCrewFrictionActions.children.some((c) =>
    c.classList.contains("crew-friction-jump-btn")
  );
  assert.ok(hasJumpBtn);

  // 5. Done ticket (TKT-0003) -> quiet Completed + Reopen + ghost Rerun -> inline confirm
  await selectBossTicket(3);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Completed");
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(els.bossReopenTicketBtn.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneWrap.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneBtn.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneBtn.disabled, false);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);

  // Open inline confirm -> focus lands on Cancel
  els.bossRerunDoneBtn.click();
  assert.strictEqual(els.bossRerunDoneBtn.classList.contains("hidden"), true);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), false);
  assert.strictEqual(documentMock.activeElement, els.bossRerunDoneCancelBtn);

  // Click Cancel -> closes and restores focus to Rerun
  els.bossRerunDoneCancelBtn.click();
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);
  assert.strictEqual(els.bossRerunDoneBtn.classList.contains("hidden"), false);
  assert.strictEqual(documentMock.activeElement, els.bossRerunDoneBtn);

  // Re-open -> Escape closes and restores focus to Rerun
  els.bossRerunDoneBtn.click();
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), false);
  documentMock.dispatchKeydown("Escape");
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);
  assert.strictEqual(documentMock.activeElement, els.bossRerunDoneBtn);

  // Re-open -> switch ticket closes confirm automatically
  els.bossRerunDoneBtn.click();
  assert.strictEqual(state.bossRerunDoneConfirmTicketId, "3");
  await selectBossTicket(1);
  assert.strictEqual(state.bossRerunDoneConfirmTicketId, null);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);

  const renderRuns = (runs, projects = ["nostromo-hq"]) =>
    renderCrewRuns({
      status: "ok",
      error: null,
      max_concurrent_crews: 2,
      active_projects: projects,
      runs,
    });

  // 6. All Crews Busy (2/2 live slots) -> synchronized disabled + custom data-tooltip
  const twoLiveRuns = [
    ...currentDashboardCrewRuns,
    {
      ticket_id: 99, ticket_key: "TKT-0099", project: "host-pulse", status: "running",
      pid: 9999, crew_id: "Crew 2", ui_port: 18084, started_at: "2026-12-12T10:10:00Z",
    },
  ];
  renderRuns(twoLiveRuns, ["nostromo-hq", "host-pulse"]);
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "All Crews Busy");
  const busyFrictionRerun = byId["boss-crew-friction-rerun-btn"];
  const busyFrictionDismiss = byId["boss-crew-friction-dismiss-btn"];
  assert.strictEqual(busyFrictionRerun.disabled, true);
  assert.ok(busyFrictionRerun.getAttribute("data-tooltip"), "Custom data-tooltip required");
  assert.strictEqual(busyFrictionRerun.getAttribute("title"), null);
  assert.strictEqual(busyFrictionDismiss.disabled, false, "Dismiss stays clickable when busy");

  // Done ticket while 2/2 busy -> Rerun ghost disabled with custom data-tooltip
  await selectBossTicket(3);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Completed");
  assert.strictEqual(els.bossRerunDoneBtn.disabled, true);
  assert.ok(els.bossRerunDoneBtn.getAttribute("data-tooltip"));
  assert.strictEqual(els.bossRerunDoneBtn.getAttribute("title"), null);

  // Restore 1/2 busy
  renderRuns(currentDashboardCrewRuns);

  // 7. Done ticket Confirm Rerun dispatches allow_done: true (code + research)
  els.bossCrewSkipUi.checked = true;
  els.bossRerunDoneBtn.click();
  els.bossRerunDoneConfirmBtn.click();
  await flush();
  const doneCodeReq = postCrewRequests[postCrewRequests.length - 1];
  assert.strictEqual(doneCodeReq.ticketId, "3");
  assert.deepStrictEqual(doneCodeReq.body, { skip_ui: true, allow_done: true });
  assert.strictEqual(els.bossRerunDoneWrap.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");

  // Restore slot before testing done research ticket
  renderRuns(currentDashboardCrewRuns);
  await selectBossTicket(7);
  els.bossRerunDoneBtn.click();
  els.bossRerunDoneConfirmBtn.click();
  await flush();
  const doneResReq = postCrewRequests[postCrewRequests.length - 1];
  assert.strictEqual(doneResReq.ticketId, "7");
  assert.deepStrictEqual(doneResReq.body, { allow_done: true });
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Research Running…");

  // 8. GÖDEL Races: Synchronous reset, double-click guard, mid-flight & stale polls
  renderRuns(currentDashboardCrewRuns);
  await selectBossTicket(1);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), false);

  // Start a dashboard poll BEFORE clicking Rerun (will resolve AFTER 202!)
  const preLaunchPollCtrl = {};
  dashboardFetchController = preLaunchPollCtrl;
  const preLaunchPollPromise = refreshDashboard();

  // Click inline Rerun Crew with held POST
  const postCtrl = {};
  postCrewController = postCtrl;
  const reqCountBefore = postCrewRequests.length;
  byId["boss-crew-friction-rerun-btn"].click();

  // Immediately (before POST settles): friction, stepper, notice cleared & button disabled
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Starting…");

  // Duplicate click while in-flight -> ignored (still only 1 POST!)
  els.bossStartCrewBtn.click();
  assert.strictEqual(postCrewRequests.length, reqCountBefore + 1);

  // Mid-flight poll resolving with OLD failed run MUST NOT resurrect stale friction or stepper!
  renderRuns(currentDashboardCrewRuns);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);

  // Resolve POST with 202 Accepted -> replaces prior TKT-0001 failed run cleanly
  postCtrl.resolve(mkResp(true, 202, {
    ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
    status: "running", pid: 7771, crew_id: "Crew 2", ui_port: 18084,
    started_at: "2026-12-12T17:05:00Z", current_stage: "BOSS-PLAN", stage_history: [],
  }));
  await flush();
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");
  const tkt1RunsInState = state.latestCrew.runs.filter((r) => r.ticket_key === "TKT-0001");
  assert.strictEqual(tkt1RunsInState.length, 1);
  assert.strictEqual(tkt1RunsInState[0].status, "running");

  // Stale pre-launch poll resolving AFTER 202 MUST NOT clobber fresh running state!
  preLaunchPollCtrl.resolve(currentDashboardCrewRuns);
  await preLaunchPollPromise;
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);

  // 9. GÖDEL Race: Switch tickets mid-flight while POST fails with 409 -> target untouched!
  renderRuns(currentDashboardCrewRuns);
  await selectBossTicket(1);
  const errPostCtrl = {};
  postCrewController = errPostCtrl;
  els.bossStartCrewBtn.click();
  await selectBossTicket(6);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), true);

  errPostCtrl.resolve(mkResp(false, 409, { detail: "All 2 crew slots are busy" }));
  await flush();
  // Ticket 6 MUST stay untouched (no Ticket 1 error banner leaking into Ticket 6!)
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");

  // Switching back to Ticket 1 shows Ticket 1's error notice cleanly and restores Rerun Crew
  await selectBossTicket(1);
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), false);
  assert.ok(els.bossCrewNotice.textContent.includes("All 2 crew slots are busy"));
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossStartCrewBtn.disabled, false);

  console.log("ALL_RERUN_CREW_DOM_TESTS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    script_path = tmp_path / "rerun_harness.js"
    script_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(script_path), str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node DOM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "ALL_RERUN_CREW_DOM_TESTS_PASSED" in proc.stdout
