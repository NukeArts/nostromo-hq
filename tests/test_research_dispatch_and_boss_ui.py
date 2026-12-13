"""Deterministic backend & frontend tests for TKT-0040: one-click Start Research dispatch."""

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
from nostromo_hq.collectors.crew import CrewManager, _scan_proc_for_crews, parse_crew_log
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    TelemetryPayload,
    TicketDetailProxy,
    TicketsOverviewPayload,
    TicketSummary,
    WorkloadsPayload,
    WorkspacesPayload,
)


class _FakeProcess:
    def __init__(self, pid: int = 7100, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_ticket(
    ticket_id: int,
    *,
    project: str = "research",
    status: str = "open",
    ticket_type: str = "task",
    title: str | None = None,
    branch: str | None = None,
) -> TicketDetailProxy:
    key = f"TKT-{ticket_id:04d}"
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=key,
        project=project,
        type=ticket_type,
        title=title or f"Ticket {key}",
        description="Investigate read-only research pipeline behavior.",
        status=status,
        branch=branch,
        commit_hash=None,
        created_at="2026-12-12T12:00:00+01:00",
        updated_at="2026-12-12T12:05:00+01:00",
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
    for pattern in (
        Path.home() / ".cache" / "uv" / "archive-v0",
        Path.home() / ".antigravity-ide-server" / "bin",
    ):
        if not pattern.exists():
            continue
        glob_expr = (
            "*/lib/python*/site-packages/playwright/driver/node"
            if pattern.name == "archive-v0"
            else "*/node"
        )
        for candidate in pattern.glob(glob_expr):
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


def _parse_css_tokens(css: str) -> dict[str, str]:
    root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    assert root_match is not None, ":root block not found in styles.css"
    return {
        name.strip(): value.strip()
        for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_match.group(1))
    }


def _make_settings(tmp_path: Path, *, create_crew_bin: bool = True) -> DashboardSettings:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    crew_bin_path = ""
    if create_crew_bin:
        fake_bin = tmp_path / "bin" / "nostromo-crew"
        fake_bin.parent.mkdir(parents=True, exist_ok=True)
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o755)
        crew_bin_path = str(fake_bin)
    return DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        crew_bin=crew_bin_path,
        tickets_base_url="http://127.0.0.1:18081",
    )


# ---------------------------------------------------------------------------
# AC-1: Backend Research Dispatch & Concurrency / Guard Parity
# ---------------------------------------------------------------------------


def test_start_research_dispatch_bypasses_workspace_and_isolates_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1: Research dispatch bypasses missing workspace/research dir and strips code flags."""
    settings = _make_settings(tmp_path)
    assert not (settings.workspace_dir / "research").exists()
    empty_proc = tmp_path / "empty-proc"
    empty_proc.mkdir()
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", empty_proc)

    ticket = _make_ticket(38, project=" Research ", status="open", branch="stale-branch")
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _settings, _tid: ticket,
    )

    captured: list[dict[str, Any]] = []

    def _fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        captured.append({"cmd": cmd, "cwd": kwargs.get("cwd")})
        return _FakeProcess(pid=8421)

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", _fake_popen)

    app = create_app(settings=settings)
    client = TestClient(app)

    resp = client.post(
        "/api/tickets/38/start-crew",
        json={"skip_ui": True, "max_cycles": 5},
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()

    assert len(captured) == 1
    assert captured[0]["cmd"] == [
        settings.crew_bin,
        "--research",
        "--ticket",
        "TKT-0038",
        "--crew-id",
        "Crew 1",
        "--source",
        "ui",
    ]
    assert captured[0]["cwd"] == str(settings.crew_log_dir)
    for forbidden in ("--worktree", "--ui-port", "--skip-ui", "--max-cycles"):
        assert forbidden not in captured[0]["cmd"]

    assert body["project"] == "research"
    assert body["ticket_key"] == "TKT-0038"
    assert body["status"] == "running"
    assert body["crew_id"] == "Crew 1"
    assert body["source"] == "ui"
    assert body["ui_port"] is None
    assert body["worktree"] is None
    assert body["branch"] is None
    assert body["skip_ui"] is False
    assert body["max_cycles"] == 1
    assert body["current_stage"] == "RESEARCH"
    assert body["active_roles"] == ["boss"]
    assert len(body["stage_history"]) == 1
    assert body["stage_history"][0]["stage"] == "RESEARCH"
    assert body["stage_history"][0]["role"] == "boss"
    assert body["stage_history"][0]["status"] == "running"


def test_research_concurrency_mixed_slots_port_safety_and_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1: Mixed research + code slots avoid port collision; 409/400/503 guards stay intact."""
    settings = _make_settings(tmp_path)
    (settings.workspace_dir / "nostromo-hq").mkdir(parents=True)
    empty_proc = tmp_path / "empty-proc"
    empty_proc.mkdir()
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", empty_proc)

    tickets_by_id: dict[str, TicketDetailProxy] = {
        "38": _make_ticket(38, project="research", status="open"),
        "40": _make_ticket(40, project="nostromo-hq", status="open", branch="feat/tkt-0040"),
        "41": _make_ticket(41, project="research", status="open"),
        "42": _make_ticket(42, project="research", status="done"),
        "43": _make_ticket(43, project="research-app", status="open"),
        "44": _make_ticket(44, project="../etc", status="open"),
    }
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _settings, tid: tickets_by_id[str(tid)],
    )

    launched_cmds: list[list[str]] = []
    next_pid = 9100

    def _fake_popen(cmd: list[str], **_kwargs: Any) -> _FakeProcess:
        nonlocal next_pid
        launched_cmds.append(cmd)
        next_pid += 1
        return _FakeProcess(pid=next_pid)

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", _fake_popen)

    app = create_app(settings=settings)
    client = TestClient(app)

    # 1. Launch research ticket in Crew 1 (ui_port=None)
    r1 = client.post("/api/tickets/38/start-crew", json={})
    assert r1.status_code == 202
    assert r1.json()["crew_id"] == "Crew 1"
    assert r1.json()["ui_port"] is None

    # Duplicate launch on same research ticket -> 409 Conflict
    r_dup = client.post("/api/tickets/38/start-crew", json={})
    assert r_dup.status_code == 409
    assert "already running" in r_dup.json()["detail"].lower()

    # 2. Launch code ticket in Crew 2 -> succeeds cleanly with its own UI port & --worktree
    r2 = client.post("/api/tickets/40/start-crew", json={"skip_ui": True, "max_cycles": 2})
    assert r2.status_code == 202
    b2 = r2.json()
    assert b2["crew_id"] == "Crew 2"
    assert b2["ui_port"] == 18084
    assert b2["skip_ui"] is True
    assert "--worktree" in launched_cmds[-1]
    assert "--ui-port" in launched_cmds[-1]
    assert "--skip-ui" in launched_cmds[-1]

    # 3. Third launch (research) -> 409 Conflict (All 2 crew slots busy)
    r3 = client.post("/api/tickets/41/start-crew", json={})
    assert r3.status_code == 409
    assert "All 2 crew slots are busy" in r3.json()["detail"]

    # 4. Done research ticket -> 409 Conflict
    r_done = client.post("/api/tickets/42/start-crew", json={})
    assert r_done.status_code == 409
    assert "already done" in r_done.json()["detail"].lower()

    # 5. Missing non-research project ("research-app") & traversal ("../etc") -> 400 Bad Request
    r_missing = client.post("/api/tickets/43/start-crew", json={})
    assert r_missing.status_code == 400
    r_traversal = client.post("/api/tickets/44/start-crew", json={})
    assert r_traversal.status_code == 400

    # 6. Missing nostromo-crew binary -> 503 Service Unavailable
    no_bin_settings = _make_settings(tmp_path / "nobin", create_crew_bin=False)
    monkeypatch.setattr("nostromo_hq.collectors.crew.resolve_crew_bin", lambda _s: None)
    no_bin_client = TestClient(create_app(settings=no_bin_settings))
    r_503 = no_bin_client.post("/api/tickets/38/start-crew", json={})
    assert r_503.status_code == 503


# ---------------------------------------------------------------------------
# AC-2: RESEARCH Stage Parsing, State Files, /proc Fallback & Agents Collector
# ---------------------------------------------------------------------------


def test_parse_crew_log_handles_research_start_pass_and_fail() -> None:
    """AC-2: parse_crew_log parses RESEARCH start/pass/fail markers cleanly."""
    running_log = (
        "13:00:01 [INFO] ==> Starting RESEARCH in /home/agent/.local/share/nostromo-hq/crew-logs\n"
    )
    parsed_running = parse_crew_log(
        running_log,
        started_at="2026-12-12T13:00:00+01:00",
        run_status="running",
        max_cycles=1,
    )
    assert parsed_running.current_stage == "RESEARCH"
    assert parsed_running.active_roles == ["boss"]
    assert parsed_running.current_cycle is None
    assert parsed_running.max_cycles == 1
    assert len(parsed_running.stage_history) == 1
    assert parsed_running.stage_history[0].stage == "RESEARCH"
    assert parsed_running.stage_history[0].role == "boss"
    assert parsed_running.stage_history[0].step == "boss"
    assert parsed_running.stage_history[0].cycle is None
    assert parsed_running.stage_history[0].status == "running"

    passed_log = running_log + "13:04:15 [INFO] <== Finished RESEARCH (exit=0)\n"
    parsed_passed = parse_crew_log(
        passed_log,
        started_at="2026-12-12T13:00:00+01:00",
        run_status="succeeded",
        run_exit_code=0,
        max_cycles=1,
    )
    assert parsed_passed.stage_history[0].status == "passed"
    assert parsed_passed.stage_history[0].exit_code == 0
    assert parsed_passed.friction_summary is None

    failed_log = running_log + "13:02:10 [INFO] <== Finished RESEARCH (exit=1)\n"
    parsed_failed = parse_crew_log(
        failed_log,
        started_at="2026-12-12T13:00:00+01:00",
        run_status="failed",
        run_exit_code=1,
        max_cycles=1,
    )
    assert parsed_failed.stage_history[0].status == "failed"
    assert parsed_failed.stage_history[0].exit_code == 1
    assert parsed_failed.friction_summary == "Aborted: RESEARCH exited with code 1"


def test_state_files_proc_fallback_and_agents_research_visibility(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2: State files, /proc fallback, and collect_agents handle RESEARCH without code stages."""
    settings = _make_settings(tmp_path)
    proc_root = tmp_path / "proc"

    # Running research state file (PID alive in fake /proc, active_roles omitted for inference)
    live_pid = os.getpid()
    _write_fake_proc(
        proc_root,
        live_pid,
        [
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "--research",
            "--ticket",
            "TKT-0038",
            "--crew-id",
            "Crew 1",
            "--source",
            "ui",
        ],
    )
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0038.json",
        {
            "ticket_key": "TKT-0038",
            "ticket_id": 38,
            "project": "research",
            "status": "running",
            "pid": live_pid,
            "crew_id": "Crew 1",
            "source": "ui",
            "current_stage": "RESEARCH",
            "active_roles": [],
            "max_cycles": 1,
            "ui_port": None,
            "worktree": None,
            "branch": None,
            "title": "Evaluate local embeddings models",
            "started_at": "2026-12-12T13:00:00+01:00",
            "updated_at": "2026-12-12T13:01:00+01:00",
        },
    )

    # Succeeded research state file (DONE -> must synthesize ONLY single RESEARCH passed step)
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0012.json",
        {
            "ticket_key": "TKT-0012",
            "ticket_id": 12,
            "project": "research",
            "status": "succeeded",
            "pid": 999991,
            "crew_id": "Crew 2",
            "source": "autopilot",
            "current_stage": "DONE",
            "active_roles": [],
            "max_cycles": 1,
            "ui_port": None,
            "worktree": None,
            "branch": None,
            "exit_code": 0,
            "started_at": "2026-12-12T11:00:00+01:00",
            "finished_at": "2026-12-12T11:05:00+01:00",
        },
    )

    # Failed research state file (RESEARCH -> must preserve stage="RESEARCH", never "BOSS-PLAN")
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0015.json",
        {
            "ticket_key": "TKT-0015",
            "ticket_id": 15,
            "project": "research",
            "status": "failed",
            "pid": 999992,
            "crew_id": "Crew 1",
            "source": "ui",
            "current_stage": "RESEARCH",
            "active_roles": [],
            "max_cycles": 1,
            "ui_port": None,
            "exit_code": 2,
            "started_at": "2026-12-12T10:00:00+01:00",
            "finished_at": "2026-12-12T10:03:00+01:00",
        },
    )

    manager = CrewManager(settings, proc_root=proc_root)
    crew_payload = manager.list_runs()
    by_key = {run.ticket_key: run for run in crew_payload.runs}

    run_live = by_key["TKT-0038"]
    assert run_live.status == "running"
    assert run_live.project == "research"
    assert run_live.current_stage == "RESEARCH"
    assert run_live.active_roles == ["boss"]
    assert run_live.ui_port is None
    assert run_live.max_cycles == 1
    assert [s.stage for s in run_live.stage_history] == ["RESEARCH"]
    assert run_live.stage_history[0].status == "running"

    run_done = by_key["TKT-0012"]
    assert run_done.status == "succeeded"
    assert [s.stage for s in run_done.stage_history] == ["RESEARCH"]
    assert run_done.stage_history[0].status == "passed"
    assert run_done.stage_history[0].exit_code == 0

    run_failed = by_key["TKT-0015"]
    assert run_failed.status == "failed"
    assert [s.stage for s in run_failed.stage_history] == ["RESEARCH"]
    assert run_failed.stage_history[0].status == "failed"
    assert run_failed.stage_history[0].exit_code == 2

    # Verify /proc fallback directly (without state file)
    proc_only_root = tmp_path / "proc-only"
    _write_fake_proc(
        proc_only_root,
        55123,
        [
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "--research",
            "--ticket",
            "TKT-0099",
            "--crew-id",
            "Crew 2",
            "--source",
            "cli",
        ],
    )
    proc_runs = _scan_proc_for_crews(proc_only_root)
    assert len(proc_runs) == 1
    proc_run = proc_runs[0]
    assert proc_run.ticket_key == "TKT-0099"
    assert proc_run.project == "research"
    assert proc_run.current_stage == "RESEARCH"
    assert proc_run.active_roles == ["boss"]
    assert proc_run.ui_port is None
    assert proc_run.max_cycles == 1
    assert proc_run.skip_ui is False

    # Verify collect_agents lights up ONLY Boss with stage="RESEARCH", cycle=None
    agents_payload = collect_agents(
        settings,
        workspaces=WorkspacesPayload(
            status="ok",
            workspace_dir=str(settings.workspace_dir),
            projects=[],
        ),
        telemetry=TelemetryPayload(
            status="ok",
            telemetry_file=str(settings.telemetry_file),
            runs=[],
        ),
        workloads=WorkloadsPayload(status="ok", user="agent", processes=[], containers=[]),
        crew=crew_payload,
        tickets=TicketsOverviewPayload(
            status="ok",
            source="test",
            total=1,
            tickets=[
                TicketSummary(
                    id=38,
                    ticket_key="TKT-0038",
                    project="research",
                    type="task",
                    title="Evaluate local embeddings models",
                    status="in_progress",
                    branch=None,
                    created_at="2026-12-12T12:00:00+01:00",
                    updated_at="2026-12-12T13:01:00+01:00",
                )
            ],
        ),
    )
    agents_by_role = {agent.role: agent for agent in agents_payload.agents}

    boss = agents_by_role["boss"]
    assert boss.is_running is True
    assert boss.active_ticket_key == "TKT-0038"
    assert boss.active_stage == "RESEARCH"
    assert boss.active_cycle is None
    assert len(boss.active_crews) == 1
    assert boss.active_crews[0].stage == "RESEARCH"
    assert boss.active_crews[0].project == "research"
    assert boss.active_crews[0].branch is None
    assert boss.active_crews[0].cycle is None

    for other_role in ("ui-designer", "dev", "qa", "ui-grader"):
        assert agents_by_role[other_role].is_running is False
        assert agents_by_role[other_role].active_crews == []

    # Also verify synthetic CrewRunInfo (stage_history=[]) still resolves RESEARCH -> boss only
    synthetic_crew = CrewRunsPayload(
        status="ok",
        runs=[
            CrewRunInfo(
                ticket_id=38,
                ticket_key="TKT-0038",
                project="research",
                status="running",
                started_at="2026-12-12T13:00:00+01:00",
                crew_id="Crew 1",
                source="ui",
                current_stage="RESEARCH",
                active_roles=["boss"],
                max_cycles=1,
            )
        ],
    )
    synth_agents = collect_agents(
        settings,
        workspaces=WorkspacesPayload(
            status="ok",
            workspace_dir=str(settings.workspace_dir),
            projects=[],
        ),
        telemetry=TelemetryPayload(
            status="ok",
            telemetry_file=str(settings.telemetry_file),
            runs=[],
        ),
        workloads=WorkloadsPayload(status="ok", user="agent", processes=[], containers=[]),
        crew=synthetic_crew,
    )
    synth_boss = next(a for a in synth_agents.agents if a.role == "boss")
    assert synth_boss.is_running is True
    assert synth_boss.active_stage == "RESEARCH"
    assert synth_boss.active_cycle is None


# ---------------------------------------------------------------------------
# AC-4: Static HTML, CSS, Security, WCAG AA Contrast & Content-Hash Cache Parity
# ---------------------------------------------------------------------------


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.ids: set[str] = set()
        self.native_titles: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if attr_map.get("id"):
            self.ids.add(str(attr_map["id"]))
        if "title" in attr_map:
            self.native_titles.append(f"<{tag} title={attr_map['title']!r}>")
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


def test_static_assets_v22_security_css_and_wcag_aa(tmp_path: Path) -> None:
    """AC-4 & DES-4..DES-8: hash parity, #boss-crew-skip-toggle, 2-step CSS, zero XSS/titles."""
    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings=settings))

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "no-cache" in index_resp.headers.get("cache-control", "").lower()
    html = index_resp.text

    parser = _AssetParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert "boss-crew-skip-toggle" not in parser.ids
    assert "boss-crew-skip-ui" not in parser.ids
    assert parser.native_titles == []

    for versioned, raw in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        r_resp = client.get(raw)
        assert v_resp.status_code == 200
        assert r_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert r_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == r_resp.content
        assert versioned == f"{raw}?v={hashlib.sha256(r_resp.content).hexdigest()[:8]}"
        assert "no-cache" in v_resp.headers.get("cache-control", "").lower()

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Zero unsafe DOM sinks or native title assignments
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert re.search(r'\btitle\s*=\s*"', html) is None
    assert re.search(r"\.title\s*=", js) is None

    # 2-step research stepper CSS rules & balanced braces
    assert css.count("{") == css.count("}")
    assert ".crew-stepper-list.is-research" in css
    assert ".crew-stepper-list.is-research .crew-step:last-child" in css
    assert "grid-column: auto;" in css

    # Verify WCAG AA contrast >= 4.5:1 for research UI tokens
    tokens = _parse_css_tokens(css)
    pairs = [
        ("#ffffff", tokens["--accent-strong"]),
        (tokens["--text-secondary"], tokens["--bg-panel"]),
        (tokens["--info-text"], tokens["--info-bg"]),
        (tokens["--ok-text"], tokens["--ok-bg"]),
        (tokens["--danger-text"], tokens["--danger-bg"]),
        (tokens["--warn-text"], tokens["--warn-bg"]),
        (tokens["--neutral-text"], tokens["--neutral-bg"]),
        (tokens["--info-text"], tokens["--bg-card"]),
        (tokens["--text-secondary"], tokens["--bg-card"]),
        (tokens["--text-primary"], tokens["--bg-panel"]),
    ]
    for fg, bg in pairs:
        assert _contrast_ratio(fg, bg) >= 4.5, f"Low contrast for {fg} on {bg}"


# ---------------------------------------------------------------------------
# AC-3 & AC-5: Full Interactive Node VM Behavioral Tests for Research Boss UI
# ---------------------------------------------------------------------------


def test_node_vm_research_dispatch_cta_cards_badges_stepper_and_reopen(tmp_path: Path) -> None:
    """AC-3 & AC-5: Verify end-to-end research UI state machine & code ticket switching in Node."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required to run frontend VM verification"

    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings=settings))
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
    if (force === undefined) {
      if (this._set.has(name)) {
        this._set.delete(name);
        this._syncToOwner();
        return false;
      }
      this._set.add(name);
      this._syncToOwner();
      return true;
    }
    if (force) this._set.add(name);
    else this._set.delete(name);
    this._syncToOwner();
    return Boolean(force);
  }
  contains(name) {
    return this._set.has(name);
  }
}

class MockElement {
  constructor(tag, id = "") {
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
  get className() {
    return this._className;
  }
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
  get firstChild() {
    return this.children[0] || null;
  }
  get childNodes() {
    return this.children;
  }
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
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  hasAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k);
  }
  removeAttribute(k) {
    delete this.attrs[k];
  }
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
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  querySelectorAll(selector) {
    const results = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (selector === "button" && child.tagName === "BUTTON") results.push(child);
        else if (selector.startsWith(".") && child.classList.contains(selector.slice(1))) {
          results.push(child);
        }
        walk(child);
      }
    };
    walk(this);
    return results;
  }
  closest() {
    return null;
  }
  getBoundingClientRect() {
    return { top: 0, left: 0, right: 120, bottom: 36, width: 120, height: 36 };
  }
}

const byId = Object.create(null);
function register(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  byId[id] = node;
  return node;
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
  ["tab-overview", "button"],
  ["tab-boss", "button"],
  ["tab-ui-designer", "button"],
  ["tab-dev", "button"],
  ["tab-qa", "button"],
  ["tab-ui-grader", "button"],
  ["tab-status-overview", "span", "badge badge-info tab-badge is-live-running hidden"],
  ["tab-status-boss", "span", "badge badge-neutral tab-badge"],
  ["tab-status-ui-designer", "span", "badge badge-neutral tab-badge"],
  ["tab-status-dev", "span", "badge badge-neutral tab-badge"],
  ["tab-status-qa", "span", "badge badge-neutral tab-badge"],
  ["tab-status-ui-grader", "span", "badge badge-neutral tab-badge"],
  ["overview-active-crews", "section"],
  ["overview-active-crews-badge", "span"],
  ["overview-active-crews-notice", "div", "hidden"],
  ["overview-active-crews-grid", "div"],
  ["metrics-source", "span"],
  ["metrics-body", "div"],
  ["metrics-status-badge", "span"],
  ["metrics-notice", "div", "hidden"],
  ["workspaces-body", "div"],
  ["workspaces-summary", "span"],
  ["workspaces-status-badge", "span"],
  ["workspaces-notice", "div", "hidden"],
  ["workloads-list", "div"],
  ["workloads-user", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["count-pytest", "span"],
  ["count-chromium", "span"],
  ["count-podman", "span"],
  ["telemetry-table-body", "tbody"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["telemetry-disclosure-bar", "div", "hidden"],
  ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"],
  ["kpi-velocity-value", "span"],
  ["kpi-velocity-sub", "span"],
  ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"],
  ["kpi-friction-value", "span"],
  ["kpi-friction-sub", "span"],
  ["filter-project", "select"],
  ["filter-role", "select"],
  ["filter-crew", "select"],
  ["filter-status", "select"],
  ["filter-reset-btn", "button"],
  ["boss-active-crews", "section"],
  ["boss-tickets-panel", "section"],
  ["boss-tickets-summary", "span"],
  ["boss-tickets-status-badge", "span"],
  ["boss-tickets-notice", "div", "hidden"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div", "hidden"],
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
  ["boss-crew-skip-toggle", "label", "toggle-control boss-crew-skip-toggle"],
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol", "crew-stepper-list"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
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
  ["boss-dialogue-thread", "ol"],
  ["boss-dialogue-error", "div", "hidden"],
  ["boss-dialogue-form", "form"],
  ["boss-dialogue-role", "select"],
  ["boss-ask-reasoning-btn", "button"],
  ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"],
  ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div", "hidden"],
  ["boss-dialogue-submit-btn", "button"],
  ["boss-agent-details", "details"],
  ["boss-agent-details-meta", "span"],
  ["boss-agent-core", "div"],
  ["footer-git-commit", "span"],
  ["footer-host-uptime", "span"],
  ["nostromo-tooltip", "div", "nostromo-tooltip hidden"],
].forEach(([id, tag, cls]) => register(id, tag, cls));

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = byId[`tab-${t}`];
  b.className = "tab-btn";
  b.dataset.tab = t;
  return b;
});

const bodyEl = new MockElement("body", "body");
const documentMock = {
  body: bodyEl,
  documentElement: new MockElement("html"),
  activeElement: bodyEl,
  visibilityState: "visible",
  getElementById: (id) => byId[id] || null,
  createElement: (tag) => new MockElement(tag),
  createTextNode: (txt) => {
    const n = new MockElement("#TEXT");
    n._textContent = String(txt ?? "");
    return n;
  },
  createDocumentFragment: () => new MockElement("#FRAGMENT"),
  querySelector: () => null,
  querySelectorAll: (sel) => {
    if (sel === ".tab-btn" || sel === ".tab-btn[data-tab]") {
      return tabButtons;
    }
    return [];
  },
  addEventListener() {},
};

const researchTicket = {
  id: 38,
  ticket_key: "TKT-0038",
  project: "research",
  type: "task",
  title: "Compare local embeddings runtimes",
  description: "Read-only research comparison.",
  status: "open",
  branch: null,
  commit_hash: null,
  created_at: "2026-12-12T12:00:00+01:00",
  updated_at: "2026-12-12T12:05:00+01:00",
  context: [],
};

const codeTicket = {
  id: 41,
  ticket_key: "TKT-0041",
  project: "nostromo-hq",
  type: "feature",
  title: "Regular code feature ticket",
  description: "Code repo ticket.",
  status: "open",
  branch: "feat/tkt-0041-code",
  commit_hash: null,
  created_at: "2026-12-12T12:00:00+01:00",
  updated_at: "2026-12-12T12:05:00+01:00",
  context: [],
};

function makeAgent(role, label, description, artifact_filename, workload_categories = []) {
  return {
    role,
    label,
    description,
    artifact_filename,
    is_running: false,
    active_crews: [],
    runs: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
    workload_categories,
    total_runs: 0,
    ok_count: 0,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: null,
  };
}

let currentTickets = [researchTicket, codeTicket];
let currentCrew = {
  status: "ok",
  error: null,
  max_concurrent_crews: 2,
  active_projects: [],
  runs: [],
};
let currentAgents = {
  status: "ok",
  error: null,
  agents: [
    makeAgent("boss", "Boss", "Tech Lead", "SPEC.md"),
    makeAgent("ui-designer", "UI-Designer", "UI/UX", "DESIGN.md"),
    makeAgent("dev", "Dev", "Implementation", "DEV_HANDOFF.md", ["pytest", "podman"]),
    makeAgent("qa", "QA", "Verification", "QA_REPORT.md", ["pytest"]),
    makeAgent("ui-grader", "UI-Grader", "Browser audit", "UI_GRADE.md", ["chromium"]),
  ],
};

const startRequests = [];
let resolveStartPost = null;

function makeJsonResp(data, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() { return JSON.parse(JSON.stringify(data)); },
  };
}

async function fetchMock(url, opts = {}) {
  if (url.startsWith("/api/dashboard")) {
    return makeJsonResp({
      generated_at: "2026-12-12T13:00:00+01:00",
      git_commit: "abc1234",
      metrics: { status: "ok", error: null, source: "test" },
      workspaces: { status: "ok", error: null, workspace_dir: "/tmp", projects: [] },
      telemetry: { status: "ok", error: null, telemetry_file: "/tmp/runs.jsonl", runs: [] },
      workloads: { status: "ok", error: null, user: "agent", processes: [], containers: [] },
      agents: currentAgents,
      tickets: {
        status: "ok",
        error: null,
        source: "test",
        total: currentTickets.length,
        by_status: { open: 2 },
        projects: ["research", "nostromo-hq"],
        tickets: currentTickets,
      },
      crew: currentCrew,
    });
  }
  if (url === "/api/tickets" || url.startsWith("/api/tickets?")) {
    return makeJsonResp({
      status: "ok",
      error: null,
      source: "test",
      total: currentTickets.length,
      by_status: {},
      projects: ["research", "nostromo-hq"],
      tickets: currentTickets,
    });
  }
  if (url === "/api/tickets/38") {
    return makeJsonResp(researchTicket);
  }
  if (url === "/api/tickets/41") {
    return makeJsonResp(codeTicket);
  }
  if (url === "/api/tickets/38/start-crew" && opts.method === "POST") {
    startRequests.push({ url, body: JSON.parse(opts.body) });
    return await new Promise((resolve) => {
      resolveStartPost = resolve;
    });
  }
  if (url === "/api/tickets/38/status" && opts.method === "PATCH") {
    researchTicket.status = "open";
    researchTicket.updated_at = "2026-12-12T13:20:00+01:00";
    return makeJsonResp(researchTicket);
  }
  return makeJsonResp({}, 404);
}

const windowMock = {
  location: { hash: "#boss", pathname: "/", search: "" },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  getSelection: () => ({ isCollapsed: true }),
  addEventListener() {},
  setTimeout: () => 1,
  clearTimeout() {},
  setInterval: () => 1,
  clearInterval() {},
  requestAnimationFrame: (fn) => { fn(); return 1; },
  scrollTo() {},
  history: { replaceState() {} },
  document: documentMock,
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
  requestAnimationFrame: windowMock.requestAnimationFrame,
  URLSearchParams,
  AbortController,
};

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

(async () => {
  vm.runInNewContext(appJs, sandbox);
  await flush();
  await flush();
  await flush();

  // 1. Auto-selected first ticket is researchTicket (TKT-0038)
  if (byId["global-error-banner"].textContent) {
    throw new Error("Global error banner: " + byId["global-error-banner"].textContent);
  }
  const startBtn = byId["boss-start-crew-btn"];
  const skipToggle = byId["boss-crew-skip-toggle"];
  const skipInput = byId["boss-crew-skip-ui"];
  const statusBadge = byId["boss-crew-status-badge"];
  const crewMeta = byId["boss-crew-meta"];
  const stepper = byId["boss-crew-stepper"];
  const stepperList = byId["boss-crew-stepper-list"];
  const crewNotice = byId["boss-crew-notice"];
  const reopenBtn = byId["boss-reopen-ticket-btn"];

  assert.strictEqual(startBtn.textContent, "Start Research");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(skipToggle.classList.contains("hidden"), true);
  assert.strictEqual(skipToggle.hidden, true);
  assert.strictEqual(statusBadge.textContent, "Ready");

  // 2. Switch to code ticket -> Skip UI Grader restored, CTA = Start Crew, check toggle
  const ticketCards = byId["boss-ticket-list"].querySelectorAll(".boss-ticket-card");
  assert.strictEqual(ticketCards.length, 2);
  ticketCards[1].click();
  await flush();
  await flush();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(skipToggle.classList.contains("hidden"), false);
  assert.strictEqual(skipToggle.hidden, false);
  skipInput.checked = true;

  // 3. Switch back to research ticket -> Skip UI Grader hidden again; click Start Research
  ticketCards[0].click();
  await flush();
  await flush();
  assert.strictEqual(startBtn.textContent, "Start Research");
  assert.strictEqual(skipToggle.classList.contains("hidden"), true);
  assert.strictEqual(skipToggle.hidden, true);

  startBtn.click();
  await flush();
  // In-flight state
  assert.strictEqual(startBtn.textContent, "Starting Research…");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startRequests.length, 1);
  assert.deepStrictEqual(startRequests[0].body, {});

  // Resolve 202 response for running research crew
  const runningResearchRun = {
    ticket_id: 38,
    ticket_key: "TKT-0038",
    project: "research",
    status: "running",
    pid: 8421,
    crew_id: "Crew 1",
    source: "ui",
    ui_port: null,
    worktree: null,
    branch: null,
    skip_ui: false,
    max_cycles: 1,
    current_stage: "RESEARCH",
    active_roles: ["boss"],
    title: "Compare local embeddings runtimes",
    started_at: "2026-12-12T13:01:00+01:00",
    stage_history: [
      {
        stage: "RESEARCH",
        role: "boss",
        step: "boss",
        cycle: null,
        status: "running",
        started_at: "2026-12-12T13:01:00+01:00",
      },
    ],
    log_file: "/tmp/TKT-0038.log",
    log_tail: "13:01:00 [INFO] ==> Starting RESEARCH",
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: ["research"],
    runs: [runningResearchRun],
  };
  currentAgents.agents[0].is_running = true;
  currentAgents.agents[0].active_ticket_key = "TKT-0038";
  currentAgents.agents[0].active_stage = "RESEARCH";
  currentAgents.agents[0].active_cycle = null;
  currentAgents.agents[0].active_crews = [
    {
      crew_id: "Crew 1",
      ticket_key: "TKT-0038",
      ticket_id: 38,
      title: "Compare local embeddings runtimes",
      project: "research",
      branch: null,
      stage: "RESEARCH",
      cycle: null,
      max_cycles: 1,
      source: "ui",
      started_at: "2026-12-12T13:01:00+01:00",
      stage_started_at: "2026-12-12T13:01:00+01:00",
    },
  ];

  resolveStartPost(makeJsonResp(runningResearchRun, 202));
  await flush();
  await flush();

  // Verify running research UI across controls, stepper, Active Crews cards, and Boss tab
  assert.strictEqual(startBtn.textContent, "Research Running…");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(statusBadge.textContent, "Crew 1 · Research");
  assert.strictEqual(statusBadge.classList.contains("is-live-running"), true);
  assert.strictEqual(crewMeta.textContent, "Boss UI · read-only");
  assert.ok(
    (crewMeta.getAttribute("data-tooltip") || "").includes("Read-only research mode"),
    "Crew meta tooltip must explain read-only research mode"
  );
  assert.ok(!(crewMeta.getAttribute("data-tooltip") || "").includes("Direct workspace checkout"));
  assert.ok(crewNotice.textContent.includes("Launched read-only research for TKT-0038"));

  // 2-step research stepper
  assert.strictEqual(stepper.classList.contains("hidden"), false);
  assert.strictEqual(stepperList.classList.contains("is-research"), true);
  assert.strictEqual(stepperList.children.length, 2);
  assert.strictEqual(stepperList.children[0].getAttribute("data-step"), "research");
  assert.strictEqual(stepperList.children[0].getAttribute("data-state"), "active");
  assert.ok(stepperList.children[0].textContent.includes("Research"));
  assert.ok(stepperList.children[0].textContent.includes("read-only"));
  assert.strictEqual(stepperList.children[1].getAttribute("data-step"), "report");
  assert.strictEqual(stepperList.children[1].getAttribute("data-state"), "pending");
  assert.ok(stepperList.children[1].textContent.includes("Report"));
  assert.ok(stepperList.children[1].textContent.includes("Pending"));

  // Active Crews cards on both Overview and Boss
  for (const containerId of ["overview-active-crews-grid", "boss-active-crews"]) {
    const slotCard = byId[containerId].querySelector(".crew-slot-card");
    assert.ok(slotCard, `Missing active crew slot card in #${containerId}`);
    const cardText = slotCard.textContent;
    assert.ok(cardText.includes("Crew 1"), cardText);
    assert.ok(cardText.includes("TKT-0038"), cardText);
    assert.ok(cardText.includes("research"), cardText);
    assert.ok(cardText.includes("Research"), cardText);
    assert.ok(cardText.includes("read-only"), cardText);
    assert.ok(!cardText.includes("worktree"), cardText);
    assert.ok(!cardText.includes("direct"), cardText);
    assert.ok(!cardText.includes(":18082"), cardText);
  }

  // Trigger overview refresh to verify Boss tab badge & Boss running strip
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  const bossTabBadge = byId["tab-status-boss"];
  assert.strictEqual(bossTabBadge.textContent, "Crew 1 · Research");
  assert.strictEqual(bossTabBadge.classList.contains("is-live-running"), true);
  assert.strictEqual(byId["tab-status-dev"].classList.contains("is-live-running"), false);
  const bossCoreText = byId["boss-agent-core"].textContent;
  assert.ok(bossCoreText.includes("Boss · Research"), bossCoreText);

  // 4. Failed research run -> Rerun Research + failed stepper + friction banner
  researchTicket.status = "blocked";
  const failedResearchRun = {
    ...runningResearchRun,
    status: "failed",
    exit_code: 1,
    active_roles: [],
    friction_summary: "Aborted: RESEARCH exited with code 1",
    stage_history: [
      {
        stage: "RESEARCH",
        role: "boss",
        step: "boss",
        cycle: null,
        status: "failed",
        exit_code: 1,
      },
    ],
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [failedResearchRun],
  };
  currentAgents.agents[0].is_running = false;
  currentAgents.agents[0].active_crews = [];
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  assert.strictEqual(startBtn.textContent, "Rerun Research");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(statusBadge.textContent, "Last run failed (exit 1)");
  assert.strictEqual(stepperList.classList.contains("is-research"), true);
  assert.strictEqual(stepperList.children[0].getAttribute("data-state"), "failed");
  assert.ok(stepperList.children[0].textContent.includes("Exit 1"));
  assert.strictEqual(stepperList.children[1].getAttribute("data-state"), "skipped");
  assert.ok(stepperList.children[1].textContent.includes("Skipped"));
  assert.ok(
    byId["boss-crew-friction-text"].textContent.includes("Aborted: RESEARCH exited with code 1")
  );

  // 5. Reopen failed research ticket when 2/2 slots busy -> never focus hidden skip checkbox
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [
      {
        ticket_id: 90,
        ticket_key: "TKT-0090",
        project: "nostromo-hq",
        status: "running",
        crew_id: "Crew 1",
        source: "ui",
        current_stage: "DEV-C1",
        active_roles: ["dev"],
      },
      {
        ticket_id: 91,
        ticket_key: "TKT-0091",
        project: "nostromo-hq",
        status: "running",
        crew_id: "Crew 2",
        source: "ui",
        current_stage: "QA-C1",
        active_roles: ["qa"],
      },
      failedResearchRun,
    ],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  assert.strictEqual(startBtn.textContent, "All Crews Busy");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false);

  reopenBtn.focus();
  reopenBtn.click();
  await flush();
  await flush();
  await flush();

  assert.ok(crewNotice.textContent.includes("ready for autopilot or Start Research."));
  assert.notStrictEqual(
    documentMock.activeElement,
    skipInput,
    "Focus must NEVER land on hidden skip checkbox"
  );
  assert.strictEqual(documentMock.activeElement, byId["boss-ticket-title"]);

  // Clear busy crews -> CTA resets to Start Research (failed run suppressed by reopen)
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [failedResearchRun],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();
  assert.strictEqual(startBtn.textContent, "Start Research");
  assert.strictEqual(startBtn.disabled, false);

  // 6. Done + succeeded research ticket -> Completed, Research Done (exit 0), 2-step passed
  researchTicket.status = "done";
  const doneResearchRun = {
    ...runningResearchRun,
    status: "succeeded",
    exit_code: 0,
    active_roles: [],
    current_stage: "DONE",
    stage_history: [
      {
        stage: "RESEARCH",
        role: "boss",
        step: "boss",
        cycle: null,
        status: "passed",
        exit_code: 0,
      },
    ],
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [doneResearchRun],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(statusBadge.textContent, "Research Done (exit 0)");
  assert.strictEqual(stepperList.classList.contains("is-research"), true);
  assert.strictEqual(stepperList.children.length, 2);
  assert.strictEqual(stepperList.children[0].getAttribute("data-state"), "passed");
  assert.ok(stepperList.children[0].textContent.includes("Done"));
  assert.strictEqual(stepperList.children[1].getAttribute("data-state"), "passed");
  assert.ok(stepperList.children[1].textContent.includes("Attached"));

  // 7. Switch to code ticket with code run -> 5-step stepper & Skip UI Grader restored
  const codeRun = {
    ticket_id: 41,
    ticket_key: "TKT-0041",
    project: "nostromo-hq",
    status: "running",
    crew_id: "Crew 1",
    source: "ui",
    ui_port: 18082,
    worktree: "/tmp/wt/TKT-0041",
    current_stage: "DEV-C1",
    active_roles: ["dev"],
    max_cycles: 3,
    stage_history: [
      { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "running" },
    ],
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [codeRun],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  const refreshedCards = byId["boss-ticket-list"].querySelectorAll(".boss-ticket-card");
  refreshedCards[1].click();
  await flush();
  await flush();
  assert.strictEqual(skipToggle.classList.contains("hidden"), false);
  assert.strictEqual(skipToggle.hidden, false);
  assert.strictEqual(startBtn.textContent, "Crew Running…");
  assert.strictEqual(stepperList.classList.contains("is-research"), false);
  assert.strictEqual(stepperList.children.length, 5);
  assert.strictEqual(crewMeta.textContent, "Boss UI · :18082");

  console.log("NODE_VM_RESEARCH_UI_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    script_path = tmp_path / "verify_research_ui.js"
    script_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(script_path), str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_VM_RESEARCH_UI_OK" in proc.stdout
