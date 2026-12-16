"""Deterministic backend, static contract, WCAG, and Node DOM tests for TKT-0017 (Rerun Crew)."""

from __future__ import annotations

import hashlib
import json
import re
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
from tests._test_helpers import contrast_ratio as _contrast_ratio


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
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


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
        allow_insecure_bind=True,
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
        allow_insecure_bind=True,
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
        allow_insecure_bind=True,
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
        allow_insecure_bind=True,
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
            allow_insecure_bind=True,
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
