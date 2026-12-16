"""Deterministic unit tests for Boss Start Crew launcher and monitor."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDetailProxy


class _FakeProcess:
    def __init__(self, pid: int = 4242, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_ticket(
    ticket_id: int = 2,
    project: str = "nostromo-hq",
    status: str = "open",
) -> TicketDetailProxy:
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=f"TKT-{ticket_id:04d}",
        project=project,
        type="task",
        title="Add R keyboard shortcut",
        description="Minimal test ticket",
        status=status,
        branch=f"task/TKT-{ticket_id:04d}-add-r-keyboard-shortcut",
        commit_hash=None,
        created_at="2026-12-09T00:43:48Z",
        updated_at="2026-12-09T00:43:48Z",
        context=[],
    )


def test_start_crew_launch_concurrency_lock_and_log_tail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    project_dir = workspace / "nostromo-hq"
    project_dir.mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    log_dir = tmp_path / "crew-logs"

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _settings, ticket_id: _make_ticket(int(ticket_id), "nostromo-hq", "open"),
    )

    spawned: list[dict[str, Any]] = []
    fake_proc = _FakeProcess(pid=7788, returncode=None)

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        spawned.append({"cmd": cmd, "cwd": kwargs.get("cwd")})
        stdout = kwargs["stdout"]
        stdout.write("00:01:00 [INFO] Starting BOSS-PLAN\n00:02:00 [INFO] Finished BOSS-SHIP\n")
        stdout.flush()
        return fake_proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=log_dir,
        crew_state_dir=tmp_path / "crew-state",
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    client = TestClient(app)

    # Start crew on TKT-0002 with skip_ui=True -> Crew 1 on port 18082
    resp = client.post("/api/tickets/2/start-crew", json={"skip_ui": True, "max_cycles": 2})
    assert resp.status_code == 202
    data = resp.json()
    assert data["ticket_key"] == "TKT-0002"
    assert data["status"] == "running"
    assert data["pid"] == 7788
    assert data["skip_ui"] is True
    assert data["crew_id"] == "Crew 1"
    assert data["source"] == "ui"
    assert data["ui_port"] == 18082
    assert "Starting BOSS-PLAN" in data["log_tail"]
    assert spawned[0]["cwd"] == str(project_dir.resolve())
    assert spawned[0]["cmd"] == [
        str(fake_bin),
        str(project_dir.resolve()),
        "--ticket",
        "TKT-0002",
        "--max-cycles",
        "2",
        "--worktree",
        "--ui-port",
        "18082",
        "--crew-id",
        "Crew 1",
        "--source",
        "ui",
        "--skip-ui",
    ]

    # Duplicate launch on the SAME ticket must return 409 Conflict
    dup_conflict = client.post("/api/tickets/2/start-crew", json={})
    assert dup_conflict.status_code == 409
    assert "already running" in dup_conflict.json()["detail"]

    # Concurrent launch on a second ticket of the SAME project is allowed in Crew 2 (:18084)
    fake_proc_2 = _FakeProcess(pid=7789, returncode=None)

    def fake_popen_2(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        spawned.append({"cmd": cmd, "cwd": kwargs.get("cwd")})
        return fake_proc_2

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen_2)
    second = client.post("/api/tickets/3/start-crew", json={})
    assert second.status_code == 202
    second_data = second.json()
    assert second_data["crew_id"] == "Crew 2"
    assert second_data["ui_port"] == 18084
    assert "--worktree" in spawned[1]["cmd"]

    # Third concurrent launch on another ticket takes Crew 3 (:18086)
    fake_proc_3 = _FakeProcess(pid=7790, returncode=None)

    def fake_popen_3(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        spawned.append({"cmd": cmd, "cwd": kwargs.get("cwd")})
        return fake_proc_3

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen_3)
    third = client.post("/api/tickets/4/start-crew", json={})
    assert third.status_code == 202
    third_data = third.json()
    assert third_data["crew_id"] == "Crew 3"
    assert third_data["ui_port"] == 18086
    assert "--worktree" in spawned[2]["cmd"]

    # Fourth concurrent launch exceeds host-wide 3-crew balanced cap -> 409 Conflict
    cap_conflict = client.post("/api/tickets/5/start-crew", json={})
    assert cap_conflict.status_code == 409
    assert "busy" in cap_conflict.json()["detail"].lower()

    # Subsequent GET /api/crew reflects completion when processes exit 0
    fake_proc.returncode = 0
    fake_proc_2.returncode = 0
    fake_proc_3.returncode = 0
    crew_list = client.get("/api/crew")
    assert crew_list.status_code == 200
    body = crew_list.json()
    assert body["status"] == "ok"
    assert body["max_concurrent_crews"] == 3
    assert all(run["status"] == "succeeded" and run["exit_code"] == 0 for run in body["runs"])
    assert body["active_projects"] == []


def test_start_crew_rejects_done_ticket_path_traversal_and_missing_bin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    client = TestClient(app)

    # 1. Done ticket -> 409 Conflict
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, _tid: _make_ticket(1, "nostromo-hq", "done"),
    )
    done_resp = client.post("/api/tickets/1/start-crew", json={})
    assert done_resp.status_code == 409
    assert "already done" in done_resp.json()["detail"]

    # 2. Path traversal in project name -> 400 Bad Request
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, _tid: _make_ticket(2, "../etc", "open"),
    )
    trav_resp = client.post("/api/tickets/2/start-crew", json={})
    assert trav_resp.status_code == 400

    # 3. Missing project dir -> 400 Bad Request
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, _tid: _make_ticket(2, "unknown-repo", "open"),
    )
    missing_dir_resp = client.post("/api/tickets/2/start-crew", json={})
    assert missing_dir_resp.status_code == 400

    # 4. Missing crew binary -> 503 Service Unavailable
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, _tid: _make_ticket(2, "nostromo-hq", "open"),
    )
    monkeypatch.setattr("nostromo_hq.collectors.crew.resolve_crew_bin", lambda _s: None)
    no_bin_resp = client.post("/api/tickets/2/start-crew", json={})
    assert no_bin_resp.status_code == 503
