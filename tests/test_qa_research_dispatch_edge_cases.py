"""QA GÖDEL Check adversarial regression tests for TKT-0040 (Start Research dispatch)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.crew import CrewManager, _scan_proc_for_crews
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    CrewStartRequest,
    TelemetryPayload,
    TicketDetailProxy,
    TicketsOverviewPayload,
    TicketSummary,
    WorkloadsPayload,
    WorkspacesPayload,
)
from tests._static_bundle import (
    materialized_app_js_path,
)


class _FakeProcess:
    def __init__(self, pid: int = 8100, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_ticket(
    ticket_id: int,
    *,
    ticket_key: str | None = None,
    project: str = "research",
    status: str = "open",
    title: str | None = None,
    branch: str | None = None,
) -> TicketDetailProxy:
    key = ticket_key if ticket_key is not None else f"TKT-{ticket_id:04d}"
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=key,
        project=project,
        type="task",
        title=title or f"Ticket {key}",
        description="Adversarial QA research test ticket.",
        status=status,
        branch=branch,
        commit_hash=None,
        created_at="2026-12-12T12:00:00+01:00",
        updated_at="2026-12-12T12:05:00+01:00",
        context=[],
    )


def _make_settings(tmp_path: Path) -> DashboardSettings:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    crew_bin = tmp_path / "bin" / "nostromo-crew"
    crew_bin.parent.mkdir(parents=True, exist_ok=True)
    crew_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    crew_bin.chmod(0o755)
    return DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        crew_bin=str(crew_bin),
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


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Workspace Bypass, Flag Isolation, Option Injection & Logging
# ---------------------------------------------------------------------------


def test_godel_research_dispatch_workspace_bypass_option_injection_and_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GÖDEL-1: Workspace bypass, exact flags, safe INFO logging, option-injection & 400 guards."""
    settings = _make_settings(tmp_path)
    assert list(settings.workspace_dir.iterdir()) == []

    empty_proc = tmp_path / "empty-proc"
    empty_proc.mkdir()
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", empty_proc)

    tickets_by_id: dict[str, TicketDetailProxy] = {
        "38": _make_ticket(38, project=" Research ", status="open", branch="feat/stale-branch"),
        "39": _make_ticket(39, ticket_key="--help", project="research", status="open"),
        "40": _make_ticket(40, project="research-app", status="open"),
        "41": _make_ticket(41, project="research/sub", status="open"),
        "42": _make_ticket(42, project="../research", status="open"),
        "43": _make_ticket(43, project="missing-repo", status="open"),
    }
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _settings, tid: tickets_by_id[str(tid)],
    )

    captured: list[dict[str, Any]] = []

    def _fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        captured.append({"cmd": cmd, "cwd": kwargs.get("cwd")})
        return _FakeProcess(pid=8501)

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", _fake_popen)

    app = create_app(settings=settings)
    client = TestClient(app)

    with caplog.at_level(logging.INFO, logger="nostromo_hq.collectors.crew"):
        resp = client.post(
            "/api/tickets/38/start-crew",
            json={"skip_ui": True, "max_cycles": 5},
        )

    assert resp.status_code == 202, resp.text
    body = resp.json()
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
    assert body["ui_port"] is None
    assert body["worktree"] is None
    assert body["branch"] is None
    assert body["skip_ui"] is False
    assert body["max_cycles"] == 1
    assert body["project"] == "research"

    # logger.info MUST format cleanly with 'read-only' instead of crashing %d with None
    assert any(
        "read-only" in rec.getMessage() and "TKT-0038" in rec.getMessage() for rec in caplog.records
    )

    # Option injection on ticket_key MUST still be blocked with 400
    r_opt = client.post("/api/tickets/39/start-crew", json={})
    assert r_opt.status_code == 400
    assert len(captured) == 1

    # Near-miss & traversal non-research projects MUST still return 400 Bad Request
    for bad_id in ("40", "41", "42", "43"):
        r_bad = client.post(f"/api/tickets/{bad_id}/start-crew", json={})
        assert r_bad.status_code == 400, (
            f"Expected 400 for ticket {bad_id}, got {r_bad.status_code}"
        )
    assert len(captured) == 1


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: External /proc Contention, Dead State Reaping & Port Reuse
# ---------------------------------------------------------------------------


def test_godel_mixed_slot_concurrency_external_proc_dead_state_and_port_reuse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-2: Mixed slots across /proc, dead state files, 409 caps, and clean port recycling."""
    settings = _make_settings(tmp_path)
    (settings.workspace_dir / "nostromo-hq").mkdir(parents=True)
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", proc_root)

    # 1. External alive --research process in /proc occupying Crew 1 (no state file, no UI launch)
    _write_fake_proc(
        proc_root,
        pid=54321,
        argv=[
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "--research",
            "--ticket",
            "TKT-0900",
            "--crew-id",
            "Crew 1",
            "--source",
            "autopilot",
        ],
    )
    # 2. Stale crashed research state file whose PID is NOT alive -> must NOT occupy a slot
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0899.json",
        {
            "ticket_key": "TKT-0899",
            "project": "research",
            "status": "running",
            "pid": 999999,
            "crew_id": "Crew 2",
            "current_stage": "RESEARCH",
            "active_roles": ["boss"],
            "source": "autopilot",
            "started_at": "2026-12-12T10:00:00+01:00",
        },
    )

    tickets_by_id: dict[str, TicketDetailProxy] = {
        "900": _make_ticket(900, project="research", status="in_progress"),
        "901": _make_ticket(901, project="nostromo-hq", status="open", branch="feat/tkt-0901"),
        "902": _make_ticket(902, project="research", status="open"),
        "903": _make_ticket(903, project="nostromo-hq", status="open", branch="feat/tkt-0903"),
    }
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _settings, tid: tickets_by_id[str(tid)],
    )

    procs: list[_FakeProcess] = []

    def _fake_popen(_cmd: list[str], **_kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(pid=60000 + len(procs))
        procs.append(proc)
        return proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", _fake_popen)

    manager = CrewManager(settings=settings, proc_root=proc_root)

    # Duplicate UI launch on external /proc running research ticket -> 409 Conflict
    with pytest.raises(Exception) as dup_exc:
        manager.start_for_ticket("900", CrewStartRequest())
    assert getattr(dup_exc.value, "status_code", None) == 409

    # Code ticket allocates Crew 2 (dead state file did NOT block Crew 2) with port 18084
    code_run_1 = manager.start_for_ticket("901", CrewStartRequest(skip_ui=False, max_cycles=3))
    assert code_run_1.crew_id == "Crew 2"
    assert code_run_1.ui_port == 18084

    # 3rd launch (research) hits MAX_CONCURRENT_CREWS = 2 -> 409 Conflict
    with pytest.raises(Exception) as cap_exc:
        manager.start_for_ticket("902", CrewStartRequest())
    assert getattr(cap_exc.value, "status_code", None) == 409
    assert "All 2 crew slots are busy" in str(cap_exc.value)

    # Simulate external /proc research crew exiting -> Crew 1 frees up
    shutil.rmtree(proc_root / "54321")

    # Launching a second code ticket reclaims Crew 1 with port 18082 (no collision with 18084)
    code_run_2 = manager.start_for_ticket("903", CrewStartRequest(skip_ui=False, max_cycles=3))
    assert code_run_2.crew_id == "Crew 1"
    assert code_run_2.ui_port == 18082
    assert code_run_2.ui_port != code_run_1.ui_port


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: State-File & /proc Sanitization, Crash-Before-Log & Dual-Boss
# ---------------------------------------------------------------------------


def test_godel_state_file_proc_sanitization_crash_before_log_and_multi_boss_agents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-3: Research state/proc edge cases, zombie ignore, crash-before-log & multi-Boss."""
    settings = _make_settings(tmp_path)
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    # Alive PID for state-file research run with padded project, omitted active_roles & bogus cycle
    alive_pid = os.getpid()
    _write_fake_proc(
        proc_root,
        pid=alive_pid,
        argv=[
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "--research",
            "--ticket",
            "TKT-0038",
        ],
    )
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0038.json",
        {
            "ticket_key": "TKT-0038",
            "project": " RESEARCH ",
            "status": "running",
            "pid": alive_pid,
            "crew_id": "Crew 1",
            "source": "ui",
            "current_stage": "RESEARCH",
            "current_cycle": 3,
            "active_roles": [],
            "started_at": "2026-12-12T12:00:00+01:00",
        },
    )
    # Inconsistent terminal research state file: status="failed" with current_stage="DONE"
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0037.json",
        {
            "ticket_key": "TKT-0037",
            "project": "research",
            "status": "failed",
            "exit_code": 2,
            "crew_id": "Crew 2",
            "source": "autopilot",
            "current_stage": "DONE",
            "started_at": "2026-12-12T11:00:00+01:00",
            "finished_at": "2026-12-12T11:03:00+01:00",
        },
    )
    # Succeeded research state file with current_stage="DONE"
    _write_state_file(
        settings.crew_state_dir,
        "TKT-0036.json",
        {
            "ticket_key": "TKT-0036",
            "project": "research",
            "status": "succeeded",
            "exit_code": 0,
            "crew_id": "Crew 1",
            "source": "ui",
            "current_stage": "DONE",
            "started_at": "2026-12-12T10:00:00+01:00",
            "finished_at": "2026-12-12T10:02:00+01:00",
        },
    )
    # /proc --research process with spoofed code flags + equals syntax
    _write_fake_proc(
        proc_root,
        pid=77001,
        argv=[
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "--research",
            "--ticket=TKT-0901",
            "--crew-id=Crew 2",
            "--source=autopilot",
            "--ui-port",
            "18082",
            "--skip-ui",
            "--max-cycles",
            "5",
            "/tmp/fake-repo",
        ],
    )
    # Zombie /proc --research process MUST be ignored
    _write_fake_proc(
        proc_root,
        pid=77002,
        argv=[
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "--research",
            "--ticket",
            "TKT-0902",
        ],
        state_char="Z",
    )

    # 1. Verify /proc scanner sanitization & zombie filtering
    proc_runs = _scan_proc_for_crews(proc_root)
    proc_by_key = {r.ticket_key: r for r in proc_runs}
    assert "TKT-0902" not in proc_by_key
    assert "TKT-0901" in proc_by_key
    p901 = proc_by_key["TKT-0901"]
    assert p901.project == "research"
    assert p901.ui_port is None
    assert p901.skip_ui is False
    assert p901.max_cycles == 1
    assert p901.current_stage == "RESEARCH"
    assert p901.active_roles == ["boss"]
    assert p901.crew_id == "Crew 2"
    assert p901.source == "autopilot"

    # 2. Verify state file synthesis via CrewManager.list_runs()
    manager = CrewManager(settings=settings, proc_root=proc_root)
    runs_payload = manager.list_runs()
    by_key = {r.ticket_key: r for r in runs_payload.runs}

    r38 = by_key["TKT-0038"]
    assert r38.project == "research"
    assert r38.status == "running"
    assert r38.active_roles == ["boss"]
    assert len(r38.stage_history) == 1
    assert r38.stage_history[0].stage == "RESEARCH"
    assert r38.stage_history[0].status == "running"

    r37 = by_key["TKT-0037"]
    assert [s.stage for s in r37.stage_history] == ["RESEARCH"]
    assert r37.stage_history[0].status == "failed"

    r36 = by_key["TKT-0036"]
    assert [s.stage for s in r36.stage_history] == ["RESEARCH"]
    assert r36.stage_history[0].status == "passed"

    # 3. Verify collect_agents() with ONLY TKT-0038 running -> Boss lit up with active_cycle=None
    agents_single = collect_agents(
        settings,
        workspaces=WorkspacesPayload(
            status="ok",
            workspace_dir=str(settings.workspace_dir),
            projects=[],
        ),
        telemetry=TelemetryPayload(
            status="ok", telemetry_file=str(settings.telemetry_file), runs=[]
        ),
        workloads=WorkloadsPayload(status="ok", user="agent", processes=[], containers=[]),
        crew=CrewRunsPayload(status="ok", active_projects=["research"], runs=[r38]),
        tickets=TicketsOverviewPayload(
            status="ok",
            source="http",
            base_url="http://127.0.0.1:8000",
            total=1,
            counts_by_status={"in_progress": 1},
            tickets=[
                TicketSummary(
                    id=38,
                    ticket_key="TKT-0038",
                    project="research",
                    type="task",
                    title="Research audit",
                    status="in_progress",
                    branch=None,
                    created_at="2026-12-12T12:00:00+01:00",
                    updated_at="2026-12-12T12:00:00+01:00",
                )
            ],
        ),
    )
    agents_map = {a.role: a for a in agents_single.agents}
    assert agents_map["boss"].is_running is True
    assert agents_map["boss"].active_stage == "RESEARCH"
    assert agents_map["boss"].active_cycle is None
    assert len(agents_map["boss"].active_crews) == 1
    assert agents_map["boss"].active_crews[0].cycle is None
    assert agents_map["boss"].active_crews[0].branch is None
    for other_role in ("ui-designer", "dev", "qa", "ui-grader"):
        assert agents_map[other_role].is_running is False

    # 4. Dual-Boss simultaneous crews (RESEARCH + BOSS-PLAN) -> both in Boss.active_crews
    boss_plan_run = CrewRunInfo(
        ticket_id=41,
        ticket_key="TKT-0041",
        project="nostromo-hq",
        status="running",
        pid=77010,
        started_at="2026-12-12T12:01:00+01:00",
        crew_id="Crew 2",
        source="ui",
        current_stage="BOSS-PLAN",
        active_roles=["boss"],
        max_cycles=3,
    )
    agents_dual = collect_agents(
        settings,
        workspaces=WorkspacesPayload(
            status="ok",
            workspace_dir=str(settings.workspace_dir),
            projects=[],
        ),
        telemetry=TelemetryPayload(
            status="ok", telemetry_file=str(settings.telemetry_file), runs=[]
        ),
        workloads=WorkloadsPayload(status="ok", user="agent", processes=[], containers=[]),
        crew=CrewRunsPayload(
            status="ok",
            active_projects=["nostromo-hq", "research"],
            runs=[r38, boss_plan_run],
        ),
        tickets=None,
    )
    dual_map = {a.role: a for a in agents_dual.agents}
    assert dual_map["boss"].is_running is True
    assert [c.stage for c in dual_map["boss"].active_crews] == ["RESEARCH", "BOSS-PLAN"]
    assert all(c.cycle is None for c in dual_map["boss"].active_crews)
    for other_role in ("ui-designer", "dev", "qa", "ui-grader"):
        assert dual_map[other_role].is_running is False

    # 5. Crash-before-log: UI-launched research exits 1 with empty log -> clean failed state
    crash_proc = _FakeProcess(pid=77999, returncode=None)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen", lambda *_a, **_k: crash_proc
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, _tid: _make_ticket(99, project="research", status="open"),
    )
    empty_proc = tmp_path / "empty-proc-2"
    empty_proc.mkdir()
    crash_manager = CrewManager(settings=_make_settings(tmp_path / "crash"), proc_root=empty_proc)
    launched = crash_manager.start_for_ticket("99", CrewStartRequest())
    assert launched.status == "running"
    assert launched.current_stage == "RESEARCH"
    assert launched.active_roles == ["boss"]

    # Process crashes immediately before emitting any log marker
    crash_proc.returncode = 1
    after_crash = crash_manager.list_runs().runs[0]
    assert after_crash.status == "failed"
    assert after_crash.exit_code == 1
    assert after_crash.active_roles == []


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Ticket Switching, Busy-Reopen Focus Hygiene & Malformed Leaks
# ---------------------------------------------------------------------------


def test_godel_node_vm_ticket_switching_reopen_busy_focus_and_malformed_research_run(
    tmp_path: Path,
) -> None:
    """GÖDEL-4: Node VM verification of ticket switching, busy-reopen focus & malformed runs."""
    node_bin = _find_node_binary()
    if not node_bin:
        pytest.skip("Node.js binary not available in test environment")

    app_js_path = materialized_app_js_path()
    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...names) { names.forEach((n) => set.add(n)); },
    remove(...names) { names.forEach((n) => set.delete(n)); },
    toggle(name, force) {
      if (force === undefined) {
        if (set.has(name)) { set.delete(name); return false; }
        set.add(name); return true;
      }
      if (force) { set.add(name); return true; }
      set.delete(name); return false;
    },
    contains(name) { return set.has(name); },
    toString() { return Array.from(set).join(" "); },
  };
}

let activeFocusedElement = null;

function makeEl(tag, id = null) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const cl = makeClassList();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    id: id || "",
    type: "",
    name: "",
    value: "",
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    tabIndex: 0,
    textContent: "",
    dataset: {},
    style: {},
    children,
    parentNode: null,
    classList: cl,
    get className() { return cl.toString(); },
    set className(val) {
      const next = String(val || "").split(/\s+/).filter(Boolean);
      for (const cur of Array.from(cl.toString().split(/\s+/).filter(Boolean))) {
        cl.remove(cur);
      }
      next.forEach((n) => cl.add(n));
    },
    setAttribute(k, v) { attrs.set(String(k), String(v)); },
    getAttribute(k) { return attrs.has(String(k)) ? attrs.get(String(k)) : null; },
    hasAttribute(k) { return attrs.has(String(k)); },
    removeAttribute(k) { attrs.delete(String(k)); },
    appendChild(child) {
      if (child && child.tagName === "DOCUMENTFRAGMENT") {
        for (const c of child.children) {
          c.parentNode = node;
          children.push(c);
        }
        return child;
      }
      if (child) {
        child.parentNode = node;
        children.push(child);
      }
      return child;
    },
    replaceChildren(...nodes) {
      children.length = 0;
      nodes.forEach((n) => node.appendChild(n));
    },
    remove() {},
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatchEvent(ev) {
      const fns = listeners.get(ev.type) || [];
      fns.forEach((fn) => fn(ev));
    },
    click() {
      const fns = listeners.get("click") || [];
      const ev = { preventDefault() {}, stopPropagation() {}, currentTarget: node, target: node };
      return Promise.all(fns.map((fn) => fn(ev)));
    },
    focus() {
      activeFocusedElement = node;
    },
    closest() { return null; },
    querySelector(sel) {
      const all = node.querySelectorAll(sel);
      return all.length ? all[0] : null;
    },
    querySelectorAll(sel) {
      const out = [];
      const visit = (cur) => {
        for (const ch of cur.children || []) {
          if (sel.startsWith(".") && ch.classList && ch.classList.contains(sel.slice(1))) {
            out.push(ch);
          } else if (sel.startsWith("#") && ch.id === sel.slice(1)) {
            out.push(ch);
          } else if (ch.tagName && ch.tagName.toLowerCase() === sel.toLowerCase()) {
            out.push(ch);
          }
          visit(ch);
        }
      };
      visit(node);
      return out;
    },
    get firstChild() { return children[0] || null; },
    removeChild(ch) {
      const idx = children.indexOf(ch);
      if (idx >= 0) children.splice(idx, 1);
      return ch;
    },
  };
  return node;
}

const byId = new Map();
function reg(tag, id) {
  const el = makeEl(tag, id);
  byId.set(id, el);
  return el;
}

[
  ["button", "boss-start-crew-btn"],
  ["button", "boss-reopen-ticket-btn"],
  ["label", "boss-crew-skip-toggle"],
  ["input", "boss-crew-skip-ui"],
  ["span", "boss-crew-meta"],
  ["span", "boss-crew-status-badge"],
  ["div", "boss-crew-notice"],
  ["div", "boss-crew-stepper"],
  ["ol", "boss-crew-stepper-list"],
  ["div", "boss-crew-friction"],
  ["span", "boss-crew-friction-label"],
  ["span", "boss-crew-friction-text"],
  ["div", "boss-crew-log-box"],
  ["details", "boss-crew-log-details"],
  ["span", "boss-crew-log-meta"],
  ["pre", "boss-crew-log-tail"],
  ["h3", "boss-ticket-title"],
  ["span", "boss-ticket-key"],
  ["span", "boss-ticket-project"],
  ["span", "boss-ticket-type"],
  ["span", "boss-ticket-status"],
  ["div", "boss-ticket-desc"],
  ["span", "boss-ticket-branch"],
  ["div", "boss-ticket-branch-row"],
  ["div", "boss-ticket-detail-card"],
  ["div", "boss-ticket-empty"],
  ["div", "boss-active-crews"],
  ["div", "boss-active-crews-grid"],
  ["span", "boss-active-crews-badge"],
  ["div", "overview-active-crews"],
  ["div", "overview-active-crews-grid"],
  ["span", "overview-active-crews-badge"],
  ["span", "tab-status-overview"],
  ["span", "tab-status-boss"],
  ["div", "agent-panel-boss"],
  ["div", "boss-ticket-list"],
  ["div", "nostromo-tooltip"],
].forEach(([tag, id]) => reg(tag, id));

const fetchCalls = [];
let nextReopenDetail = null;
let nextStartResponse = null;

async function fakeFetch(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const body = opts.body ? JSON.parse(opts.body) : null;
  fetchCalls.push({ url, method, body });

  if (url.endsWith("/start-crew") && method === "POST") {
    return {
      ok: true,
      status: 202,
      async json() { return nextStartResponse; },
    };
  }
  if (url.endsWith("/status") && method === "PATCH") {
    return {
      ok: true,
      status: 200,
      async json() { return nextReopenDetail; },
    };
  }
  return {
    ok: true,
    status: 200,
    async json() {
      return {
        generated_at: "2026-12-12T12:30:00+01:00",
        metrics: { status: "ok", disks: [], load_avg: [0.5, 0.5, 0.5] },
        workspaces: { status: "ok", projects: [] },
        telemetry: { status: "ok", runs: [], by_role: {}, by_status: {} },
        workloads: { status: "ok", processes: [], containers: [] },
        tickets: { status: "ok", total: 0, counts_by_status: {}, tickets: [] },
        agents: { status: "ok", agents: [] },
        crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
        autopilot: { status: "ok", state: "idle" },
      };
    },
  };
}

const document = {
  getElementById(id) {
    if (!byId.has(id)) {
      byId.set(id, makeEl("div", id));
    }
    return byId.get(id);
  },
  createElement(tag) { return makeEl(tag); },
  createDocumentFragment() { return makeEl("DOCUMENTFRAGMENT"); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text || "") }; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  body: makeEl("body"),
  documentElement: makeEl("html"),
  get activeElement() { return activeFocusedElement; },
};

const windowObj = {
  document,
  location: { hash: "", search: "", href: "http://127.0.0.1/" },
  history: { replaceState() {} },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  addEventListener() {},
  setInterval: () => 1,
  clearInterval() {},
  setTimeout: () => 1,
  clearTimeout() {},
  requestAnimationFrame: (cb) => cb(),
  fetch: fakeFetch,
  innerWidth: 1440,
  innerHeight: 900,
};

let source = fs.readFileSync(process.argv[2], "utf8");
const hook = `
  window.__QA_HOOK__ = {
    state,
    els,
    renderBossCrewControls,
    renderBossTicketDetail,
    renderBossActiveCrews,
    renderOverviewActiveCrews,
    handleStartCrewClick,
    handleReopenTicketClick,
    agentStatusBadgeMeta,
    formatAgentLiveContext,
    formatAgentRunningStageLabel,
    formatCrewEnvLabel,
    formatCrewOriginPortMeta,
    formatCrewRunLiveTooltip,
    formatCrewWorktreeTooltip,
    computeCrewPipelineSteps,
    buildActiveCrewSlotCard,
  };
`;
const lastClose = source.lastIndexOf("})();");
if (lastClose === -1) throw new Error("Could not locate IIFE end in app.js");
source = source.slice(0, lastClose) + hook + source.slice(lastClose);

const ctx = vm.createContext({
  window: windowObj,
  document,
  fetch: fakeFetch,
  console,
  URLSearchParams,
  Intl,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Set,
  Map,
  RegExp,
  JSON,
  Error,
  Promise,
  setTimeout: windowObj.setTimeout,
  clearTimeout: windowObj.clearTimeout,
  setInterval: windowObj.setInterval,
  clearInterval: windowObj.clearInterval,
  requestAnimationFrame: windowObj.requestAnimationFrame,
  navigator: { clipboard: { writeText: async () => {} } },
  localStorage: windowObj.localStorage,
  location: windowObj.location,
  history: windowObj.history,
});

vm.runInContext(source, ctx);
const H = windowObj.__QA_HOOK__;

(async () => {
  const codeTicket = {
    id: 40,
    ticket_key: "TKT-0040",
    project: "nostromo-hq",
    type: "feature",
    title: "Code feature",
    description: "Code desc",
    status: "open",
    branch: "feat/tkt-0040",
    context: [],
  };
  const researchOpen = {
    id: 38,
    ticket_key: "TKT-0038",
    project: " Research ",
    type: "task",
    title: "Research audit",
    description: "Research desc",
    status: "open",
    branch: null,
    context: [],
  };
  const researchBlocked = {
    ...researchOpen,
    id: 39,
    ticket_key: "TKT-0039",
    status: "blocked",
  };

  // 1. Select code ticket & check Skip UI Grader
  H.state.latestCrew = { status: "ok", max_concurrent_crews: 2, active_projects: [], runs: [] };
  H.state.selectedBossTicketId = codeTicket.id;
  H.state.selectedBossTicketDetail = codeTicket;
  H.renderBossCrewControls(codeTicket);
  H.els.bossCrewSkipUi.checked = true;

  if (H.els.bossCrewSkipToggle.hidden || H.els.bossCrewSkipToggle.classList.contains("hidden")) {
    throw new Error("Skip UI Grader should be visible on code ticket");
  }
  if (H.els.bossStartCrewBtn.textContent !== "Start Crew") {
    throw new Error("Expected Start Crew on code ticket");
  }

  // 2. Switch to open research ticket (mixed case/ws) -> hidden toggle, Start Research, POST {}
  H.state.selectedBossTicketId = researchOpen.id;
  H.state.selectedBossTicketDetail = researchOpen;
  H.renderBossCrewControls(researchOpen);
  if (!H.els.bossCrewSkipToggle.hidden || !H.els.bossCrewSkipToggle.classList.contains("hidden")) {
    throw new Error("Skip UI Grader MUST be hidden on research ticket");
  }
  if (H.els.bossStartCrewBtn.textContent !== "Start Research") {
    throw new Error("Expected Start Research, got " + H.els.bossStartCrewBtn.textContent);
  }

  fetchCalls.length = 0;
  nextStartResponse = {
    ticket_id: 38,
    ticket_key: "TKT-0038",
    project: "research",
    status: "running",
    pid: 9901,
    crew_id: "Crew 1",
    source: "ui",
    current_stage: "RESEARCH",
    active_roles: ["boss"],
    ui_port: null,
    worktree: null,
    branch: null,
    max_cycles: 1,
    skip_ui: false,
    stage_history: [{ stage: "RESEARCH", role: "boss", step: "boss", status: "running" }],
  };
  await H.handleStartCrewClick();
  const researchPost = fetchCalls.find((c) => c.url.includes("/38/start-crew"));
  if (!researchPost || JSON.stringify(researchPost.body) !== "{}") {
    throw new Error(
      "Research POST must send {} without skip_ui, got: " + JSON.stringify(researchPost)
    );
  }

  // 3. Reopen blocked research ticket while 2 slots are busy -> focus must skip hidden checkbox!
  H.state.latestCrew = {
    status: "ok",
    max_concurrent_crews: 2,
    active_projects: ["research", "nostromo-hq"],
    runs: [
      nextStartResponse,
      {
        ticket_id: 41,
        ticket_key: "TKT-0041",
        project: "nostromo-hq",
        status: "running",
        pid: 9902,
        crew_id: "Crew 2",
        source: "ui",
        current_stage: "DEV-C1",
        active_roles: ["dev"],
        ui_port: 18084,
        worktree: "/tmp/wt",
        branch: "feat/41",
        max_cycles: 3,
      },
      {
        ticket_id: 39,
        ticket_key: "TKT-0039",
        project: "research",
        status: "failed",
        exit_code: 2,
        crew_id: "Crew 1",
        source: "ui",
        current_stage: "RESEARCH",
        active_roles: [],
        stage_history: [
          { stage: "RESEARCH", role: "boss", step: "boss", status: "failed", exit_code: 2 },
        ],
      },
    ],
  };
  H.state.selectedBossTicketId = researchBlocked.id;
  H.state.selectedBossTicketDetail = researchBlocked;
  H.renderBossCrewControls(researchBlocked);
  if (H.els.bossStartCrewBtn.textContent !== "All Crews Busy" || !H.els.bossStartCrewBtn.disabled) {
    throw new Error("Expected All Crews Busy disabled CTA");
  }
  const stepsFailed = H.computeCrewPipelineSteps(H.state.latestCrew.runs[2]);
  if (
    stepsFailed.length !== 2 ||
    stepsFailed[0].sub !== "Exit 2" ||
    stepsFailed[1].sub !== "Skipped"
  ) {
    throw new Error("Unexpected failed research stepper: " + JSON.stringify(stepsFailed));
  }

  // Focus reopen button before clicking reopen
  H.els.bossReopenTicketBtn.focus();
  nextReopenDetail = { ...researchBlocked, status: "open" };
  await H.handleReopenTicketClick();
  if (activeFocusedElement === H.els.bossCrewSkipUi) {
    throw new Error("Focus leaked onto hidden #boss-crew-skip-ui checkbox!");
  }
  if (
    activeFocusedElement !== H.els.bossTicketTitle ||
    H.els.bossTicketTitle.getAttribute("tabindex") !== "-1"
  ) {
    throw new Error("Expected busy-reopen focus fallback to #boss-ticket-title with tabindex=-1");
  }
  const noticeMsg = H.els.bossCrewNotice.textContent;
  if (!noticeMsg.includes("Start Research")) {
    throw new Error("Expected reopen notice to mention Start Research, got: " + noticeMsg);
  }

  // 4. Switch back to code ticket (slots free) -> Skip UI Grader visible & checked preserved!
  H.state.latestCrew = { status: "ok", max_concurrent_crews: 2, active_projects: [], runs: [] };
  H.state.selectedBossTicketId = codeTicket.id;
  H.state.selectedBossTicketDetail = codeTicket;
  H.renderBossCrewControls(codeTicket);
  if (H.els.bossCrewSkipToggle.hidden || H.els.bossCrewSkipToggle.classList.contains("hidden")) {
    throw new Error("Skip UI Grader MUST be restored when switching back to code ticket");
  }
  if (!H.els.bossCrewSkipUi.checked) {
    throw new Error("Code ticket Skip UI Grader checkbox state should be preserved");
  }
  fetchCalls.length = 0;
  nextStartResponse = {
    ticket_id: 40,
    ticket_key: "TKT-0040",
    project: "nostromo-hq",
    status: "running",
    pid: 9903,
    crew_id: "Crew 1",
    source: "ui",
    ui_port: 18082,
    skip_ui: true,
    max_cycles: 3,
  };
  await H.handleStartCrewClick();
  const codePost = fetchCalls.find((c) => c.url.includes("/40/start-crew"));
  if (!codePost || codePost.body.skip_ui !== true) {
    throw new Error(
      "Code ticket POST must preserve skip_ui: true, got: " + JSON.stringify(codePost)
    );
  }

  // 5. Switch to null detail -> toggle resets visible & CTA Start Crew disabled
  H.renderBossCrewControls(null);
  if (H.els.bossCrewSkipToggle.hidden || H.els.bossStartCrewBtn.textContent !== "Start Crew") {
    throw new Error("Null detail should restore default code controls");
  }

  // 6. Malformed research run carrying stray worktree/branch/ui_port -> ZERO leakage!
  const malformedResearchRun = {
    ticket_id: 38,
    ticket_key: "TKT-0038",
    project: "research",
    status: "running",
    pid: 9999,
    crew_id: "Crew 1",
    source: "autopilot",
    current_stage: "RESEARCH",
    active_roles: ["boss"],
    worktree: "/tmp/should-not-leak",
    branch: "feat/should-not-leak",
    ui_port: 18082,
    max_cycles: 1,
  };
  const envLabel = H.formatCrewEnvLabel(malformedResearchRun);
  const originMeta = H.formatCrewOriginPortMeta(malformedResearchRun);
  const liveTip = H.formatCrewRunLiveTooltip(malformedResearchRun);
  const wtTip = H.formatCrewWorktreeTooltip(malformedResearchRun);
  if (envLabel !== "read-only") throw new Error("Expected read-only env, got " + envLabel);
  if (originMeta !== "Autopilot · read-only") {
    throw new Error("Unexpected originMeta: " + originMeta);
  }
  for (const text of [liveTip, wtTip]) {
    if (!text.includes("Read-only research mode")) {
      throw new Error("Missing read-only copy: " + text);
    }
    if (
      text.includes("should-not-leak") ||
      text.includes("18082") ||
      text.includes("Direct workspace")
    ) {
      throw new Error("Leaked code metadata into research tooltip: " + text);
    }
  }

  // 7. Dual-Boss active crews (RESEARCH + BOSS-PLAN) badge & labels
  const dualBossAgent = {
    role: "boss",
    is_running: true,
    active_stage: "RESEARCH",
    active_cycle: null,
    active_ticket_key: "TKT-0038",
    active_crews: [
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0038",
        stage: "RESEARCH",
        cycle: null,
        project: "research",
      },
      {
        crew_id: "Crew 2",
        ticket_key: "TKT-0041",
        stage: "BOSS-PLAN",
        cycle: null,
        project: "nostromo-hq",
      },
    ],
  };
  const badgeMeta = H.agentStatusBadgeMeta(dualBossAgent);
  const liveCtx = H.formatAgentLiveContext(dualBossAgent);
  const stageRes = H.formatAgentRunningStageLabel("boss", dualBossAgent.active_crews[0]);
  const stagePlan = H.formatAgentRunningStageLabel("boss", dualBossAgent.active_crews[1]);
  if (badgeMeta.label !== "2 Running" || !badgeMeta.title.includes("Research")) {
    throw new Error("Unexpected dual-Boss badgeMeta: " + JSON.stringify(badgeMeta));
  }
  if (!liveCtx.includes("TKT-0038 · Research") || !liveCtx.includes("TKT-0041 · Plan")) {
    throw new Error("Unexpected dual-Boss liveCtx: " + liveCtx);
  }
  if (stageRes !== "Boss · Research" || stagePlan !== "Boss · Plan") {
    throw new Error("Unexpected stage labels: " + stageRes + " / " + stagePlan);
  }

  console.log("GODEL_NODE_VM_PASS");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    script_path = tmp_path / "godel_vm_probe.js"
    script_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(script_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "GODEL_NODE_VM_PASS" in proc.stdout
