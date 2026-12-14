"""Deterministic backend & frontend tests for TKT-0040: one-click Start Research dispatch."""

from __future__ import annotations

import hashlib
import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.crew import CrewManager, _scan_proc_for_crews, parse_crew_log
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
from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._test_helpers import make_settings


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


def _parse_css_tokens(css: str) -> dict[str, str]:
    root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    assert root_match is not None, ":root block not found in styles.css"
    return {
        name.strip(): value.strip()
        for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_match.group(1))
    }


# ---------------------------------------------------------------------------
# AC-1: Backend Research Dispatch & Concurrency / Guard Parity
# ---------------------------------------------------------------------------


def test_start_research_dispatch_bypasses_workspace_and_isolates_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1: Research dispatch bypasses missing workspace/research dir and strips code flags."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        create_crew_bin=True,
        tickets_base_url="http://127.0.0.1:18081",
    )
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
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        create_crew_bin=True,
        tickets_base_url="http://127.0.0.1:18081",
    )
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
        "45": _make_ticket(45, project="research", status="open"),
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

    # 3. Third launch (research) -> Crew 3 (balanced cap = 3, ui_port=None)
    r3 = client.post("/api/tickets/41/start-crew", json={})
    assert r3.status_code == 202
    assert r3.json()["crew_id"] == "Crew 3"
    assert r3.json()["ui_port"] is None

    # 3b. Fourth launch (research) -> 409 Conflict (All 3 crew slots busy)
    r4 = client.post("/api/tickets/45/start-crew", json={})
    assert r4.status_code == 409
    assert "All 3 crew slots are busy" in r4.json()["detail"]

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
    no_bin_settings = make_settings(
        tmp_path / "nobin",
        ensure_workspace=True,
        crew_bin="",
        tickets_base_url="http://127.0.0.1:18081",
    )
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
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        create_crew_bin=True,
        tickets_base_url="http://127.0.0.1:18081",
    )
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
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        create_crew_bin=True,
        tickets_base_url="http://127.0.0.1:18081",
    )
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
