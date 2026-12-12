"""QA GÖDEL Check adversarial edge-case & regression tests for TKT-0016."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import MAX_STATE_FILE_BYTES, MAX_TRACKED_RUNS, CrewManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewStartRequest,
    MetricsPayload,
    TicketDetailProxy,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


class _FakeProcess:
    def __init__(self, pid: int = 5000, returncode: int | None = None) -> None:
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
        description="Adversarial QA test ticket",
        status=status,
        branch=f"feat/{key.lower()}-qa",
        commit_hash=None,
        created_at="2026-12-09T23:00:00+01:00",
        updated_at="2026-12-09T23:05:00+01:00",
        context=[],
    )


def _write_state(state_dir: Path, filename: str, payload: Any) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / filename
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_proc(
    proc_root: Path,
    pid: int,
    argv: list[str],
    *,
    stat_line: str | None = None,
    state_char: str = "S",
) -> Path:
    pid_dir = proc_root / str(pid)
    pid_dir.mkdir(parents=True, exist_ok=True)
    (pid_dir / "stat").write_text(
        stat_line if stat_line is not None else f"{pid} (python3) {state_char} 1 1 1 0 -1\n",
        encoding="utf-8",
    )
    (pid_dir / "cmdline").write_bytes(
        b"\x00".join(arg.encode("utf-8") for arg in argv) + b"\x00" if argv else b""
    )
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


def test_godel_pid_liveness_zombie_comm_parens_nonpositive_bool_and_slot_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 1: Invalid/nonpositive/bool/zombie/reused PIDs fail cleanly & free all slots."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    # Zombie whose comm contains nested parentheses & spaces
    _write_proc(
        proc_root,
        7101,
        ["python3", "/home/agent/.local/bin/nostromo-crew", "--ticket", "TKT-0201"],
        stat_line="7101 (python3 (crew) bg) Z 1 1 1 0 -1\n",
    )
    # Dead 'X' state
    _write_proc(
        proc_root,
        7102,
        ["python3", "/home/agent/.local/bin/nostromo-crew", "--ticket", "TKT-0202"],
        state_char="X",
    )
    # PID reuse by python -c mentioning nostromo-crew inline
    _write_proc(
        proc_root,
        7103,
        ["python3", "-c", "print('nostromo-crew --ticket TKT-0203')"],
        state_char="S",
    )
    # PID reuse by node -e mentioning nostromo-crew inline
    _write_proc(
        proc_root,
        7104,
        ["node", "-e", "console.log('nostromo-crew')"],
        state_char="S",
    )

    killed_pids: list[int] = []

    def guarded_kill(pid: int, sig: int) -> None:
        assert not isinstance(pid, bool), f"os.kill called with bool {pid!r}"
        assert pid > 0, f"os.kill called with non-positive pid {pid!r} (signals process group!)"
        assert sig == 0
        killed_pids.append(pid)
        if pid in {7101, 7102, 7103, 7104}:
            return None
        raise ProcessLookupError(pid)

    monkeypatch.setattr(os, "kill", guarded_kill)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    bad_records: list[tuple[str, Any]] = [
        ("TKT-0201", 7101),
        ("TKT-0202", 7102),
        ("TKT-0203", 7103),
        ("TKT-0204", 7104),
        ("TKT-0205", -1),
        ("TKT-0206", 0),
        ("TKT-0207", True),
        ("TKT-0208", False),
        ("TKT-0209", 42.5),
        ("TKT-0210", "7101"),
        ("TKT-0211", None),
    ]
    for idx, (tkey, bad_pid) in enumerate(bad_records):
        _write_state(
            state_dir,
            f"{tkey}.json",
            {
                "crew_id": "Crew 1" if idx % 2 == 0 else "Crew 2",
                "source": "autopilot",
                "pid": bad_pid,
                "ticket_key": tkey,
                "project": "nostromo-hq",
                "status": "running",
                "current_stage": "DEV-C1",
                "active_roles": ["dev"],
                "started_at": f"2026-12-09T22:{idx:02d}:00+01:00",
                "updated_at": f"2026-12-09T22:{idx:02d}:30+01:00",
            },
        )

    manager = CrewManager(
        DashboardSettings(
            workspace_dir=workspace,
            crew_bin=str(fake_bin),
            crew_log_dir=tmp_path / "logs",
            crew_state_dir=state_dir,
        ),
        proc_root=proc_root,
    )
    payload = manager.list_runs()
    assert [r for r in payload.runs if r.status == "running"] == []
    assert len(payload.runs) == len(bad_records)
    for run in payload.runs:
        assert run.status == "failed"
        assert run.active_roles == []
        assert run.finished_at is not None
        assert run.friction_summary is not None
        assert "\n" not in run.friction_summary
        assert len(run.friction_summary) <= 140

    # Because every invalid/dead/zombie/reused run was released, BOTH Crew 1 and Crew 2 can launch
    pids = iter([9101, 9102])
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: _FakeProcess(pid=next(pids), returncode=None),
    )
    r1 = manager.start_for_ticket("201", CrewStartRequest())
    r2 = manager.start_for_ticket("202", CrewStartRequest())
    assert (r1.crew_id, r1.ui_port) == ("Crew 1", 18082)
    assert (r2.crew_id, r2.ui_port) == ("Crew 2", 18084)


def test_godel_corrupt_symlink_loop_oversized_binary_and_active_retention(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 2: Corrupt/oversized/looped files stay 200 OK & active runs stay pinned."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir(parents=True)
    proc_root = tmp_path / "proc"

    # Adversarial invalid files
    (state_dir / ".TKT-9999.12345.tmp").write_text(
        '{"ticket_key": "TKT-9999", "status": "running", "pid": 8001}', encoding="utf-8"
    )
    (state_dir / "empty.json").write_bytes(b"")
    (state_dir / "binary.json").write_bytes(b"\xff\xfe\x00\x01not-utf8")
    (state_dir / "oversized.json").write_bytes(b" " * (MAX_STATE_FILE_BYTES + 64))
    (state_dir / "null_payload.json").write_text("null", encoding="utf-8")
    (state_dir / "number_payload.json").write_text("12345", encoding="utf-8")
    (state_dir / "array_payload.json").write_text("[]", encoding="utf-8")
    (state_dir / "bad_status.json").write_text(
        json.dumps({"ticket_key": "TKT-8888", "status": "paused", "pid": 8001}),
        encoding="utf-8",
    )
    (state_dir / "broken_link.json").symlink_to(state_dir / "does-not-exist.json")
    (state_dir / "loop_a.json").symlink_to(state_dir / "loop_b.json")
    (state_dir / "loop_b.json").symlink_to(state_dir / "loop_a.json")
    outside = tmp_path / "escape.json"
    outside.write_text(
        json.dumps({"ticket_key": "TKT-7777", "status": "running", "pid": 8001}),
        encoding="utf-8",
    )
    (state_dir / "escape_link.json").symlink_to(outside)

    # 30 terminal files (exceeding MAX_TRACKED_RUNS=25) + 2 live runs
    for idx in range(1, 31):
        _write_state(
            state_dir,
            f"TKT-{idx:04d}.json",
            {
                "ticket_key": f"TKT-{idx:04d}",
                "project": "nostromo-hq",
                "status": "succeeded",
                "current_stage": "DONE",
                "started_at": f"2026-12-09T20:{idx:02d}:00+01:00",
                "finished_at": f"2026-12-09T21:{idx:02d}:00+01:00",
                "exit_code": 0,
            },
        )

    for slot, tkey, pid, port in (
        ("Crew 1", "TKT-0501", 8001, 18082),
        ("Crew 2", "TKT-0502", 8002, 18084),
    ):
        _write_proc(
            proc_root,
            pid,
            ["/usr/bin/python3", "/home/agent/.local/bin/nostromo-crew", "--ticket", tkey],
        )
        _write_state(
            state_dir,
            f"{tkey}.json",
            {
                "crew_id": slot,
                "source": "autopilot",
                "pid": pid,
                "ticket_key": tkey,
                "project": "nostromo-hq",
                "ui_port": port,
                "status": "running",
                "current_stage": "DEV-C1",
                "current_cycle": 1,
                "active_roles": ["dev"],
                "started_at": "2026-12-09T19:00:00+01:00",
                "updated_at": "2026-12-09T19:05:00+01:00",
            },
        )

    monkeypatch.setattr(os, "kill", lambda pid, _sig: None)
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

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
    )
    client = TestClient(create_app(settings))
    crew_resp = client.get("/api/crew")
    dash_resp = client.get("/api/dashboard")
    assert crew_resp.status_code == 200
    assert dash_resp.status_code == 200

    runs = crew_resp.json()["runs"]
    assert len(runs) == MAX_TRACKED_RUNS
    # Active runs stay pinned at [0, 1] even when older than terminal runs
    assert [r["ticket_key"] for r in runs[:2]] == ["TKT-0501", "TKT-0502"]
    assert all(r["status"] == "running" for r in runs[:2])
    assert all(r["ticket_key"] not in {"TKT-9999", "TKT-8888", "TKT-7777"} for r in runs)


def test_godel_three_source_dedup_uv_wrapper_child_pid_and_malformed_proc_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 3a: UI uv-wrapper PID + child state PID + dual /proc entries collapse to 1."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    # Malformed /proc entries that must be safely ignored or sanitized
    _write_proc(
        proc_root,
        6100,
        ["/usr/bin/python3", "/home/agent/.local/bin/nostromo-crew", "--ticket"],
    )
    _write_proc(
        proc_root,
        6101,
        ["/usr/bin/python3", "/home/agent/.local/bin/nostromo-crew", "--ticket=--flag-inject"],
    )
    _write_proc(
        proc_root,
        6102,
        [
            "/usr/bin/python3",
            "/home/agent/.local/bin/nostromo-crew",
            "/tmp/nostromo-hq",
            "--ticket",
            "TKT-0612",
            "--ui-port",
            "99999",
            "--max-cycles",
            "0",
        ],
    )

    monkeypatch.setattr(os, "kill", lambda _pid, _sig: None)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    manager = CrewManager(
        DashboardSettings(
            workspace_dir=workspace,
            crew_bin=str(fake_bin),
            crew_log_dir=tmp_path / "logs",
            crew_state_dir=state_dir,
        ),
        proc_root=proc_root,
    )

    # Verify malformed /proc args: only TKT-0612 appears with sanitized defaults
    initial = manager.list_runs().runs
    assert [r.ticket_key for r in initial] == ["TKT-0612"]
    assert initial[0].ui_port is None
    assert initial[0].max_cycles == 3

    # Clear /proc and test 3-source collapse where UI spawned uv wrapper (5000) and child wrote 5001
    for child in list(proc_root.iterdir()):
        shutil.rmtree(child)

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: _FakeProcess(pid=5000, returncode=None),
    )
    started = manager.start_for_ticket("16", CrewStartRequest())
    assert started.crew_id == "Crew 1"

    _write_state(
        state_dir,
        "TKT-0016.json",
        {
            "crew_id": "Crew 1",
            "source": "ui",
            "pid": 5001,
            "ticket_key": "TKT-0016",
            "project": "nostromo-hq",
            "worktree": "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0016",
            "ui_port": 18082,
            "status": "running",
            "current_stage": "DEV-C1",
            "current_cycle": 1,
            "active_roles": ["dev"],
            "started_at": started.started_at,
            "updated_at": "2026-12-10T00:05:00+01:00",
        },
    )
    _write_proc(
        proc_root,
        5000,
        ["uv", "run", "--script", "/home/agent/.local/bin/nostromo-crew", "--ticket", "TKT-0016"],
    )
    _write_proc(
        proc_root,
        5001,
        ["/usr/bin/python3", "/home/agent/.local/bin/nostromo-crew", "--ticket", "TKT-0016"],
    )

    merged = manager.list_runs().runs
    assert len(merged) == 1
    assert merged[0].ticket_key == "TKT-0016"
    assert merged[0].ticket_id == 16
    assert merged[0].worktree is not None and merged[0].worktree.endswith("/TKT-0016")

    # Because all 3 sources collapsed to 1, Crew 2 MUST still be launchable on the same project!
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: _FakeProcess(pid=5002, returncode=None),
    )
    second = manager.start_for_ticket("17", CrewStartRequest())
    assert (second.crew_id, second.ui_port) == ("Crew 2", 18084)


def test_godel_succeeded_ui_run_must_not_inherit_dead_pid_aborted_friction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 3b: Clean exit-0 UI run must never inherit dead-PID 'Aborted' friction."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    fake_proc = _FakeProcess(pid=5500, returncode=None)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: fake_proc,
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    manager = CrewManager(
        DashboardSettings(
            workspace_dir=workspace,
            crew_bin=str(fake_bin),
            crew_log_dir=tmp_path / "logs",
            crew_state_dir=state_dir,
        ),
        proc_root=proc_root,
    )
    started = manager.start_for_ticket("16", CrewStartRequest())

    # State file still reports status="running" for PID 5500 when process exits cleanly with code 0
    _write_state(
        state_dir,
        "TKT-0016.json",
        {
            "crew_id": "Crew 1",
            "source": "ui",
            "pid": 5500,
            "ticket_key": "TKT-0016",
            "project": "nostromo-hq",
            "worktree": "/tmp/wt/TKT-0016",
            "ui_port": 18082,
            "status": "running",
            "current_stage": "BOSS-SHIP",
            "active_roles": ["boss"],
            "started_at": started.started_at,
            "updated_at": "2026-12-10T00:05:00+01:00",
        },
    )

    # Process exits 0 cleanly; PID 5500 is now gone from the OS
    fake_proc.returncode = 0

    def dead_kill(pid: int, _sig: int) -> None:
        raise ProcessLookupError(pid)

    monkeypatch.setattr(os, "kill", dead_kill)

    runs = manager.list_runs().runs
    assert len(runs) == 1
    run = runs[0]
    assert run.status == "succeeded"
    assert run.exit_code == 0
    # Soundness invariant: a cleanly succeeded (exit 0) run must NOT carry an "Aborted: ..." banner!
    assert run.friction_summary is None


def test_godel_case_insensitive_crew_slot_allocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 4 (Slot Uniqueness): Lowercase external 'crew 1' must reserve Crew 1 slot."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    state_dir = tmp_path / "crew-state"
    proc_root = tmp_path / "proc"

    _write_state(
        state_dir,
        "TKT-0014.json",
        {
            "crew_id": "crew 1",  # lowercase CLI flag
            "source": "cli",
            "pid": 6600,
            "ticket_key": "TKT-0014",
            "project": "nostromo-hq",
            "ui_port": 18082,
            "status": "running",
            "current_stage": "DEV-C1",
            "active_roles": ["dev"],
            "started_at": "2026-12-09T23:55:00+01:00",
        },
    )
    monkeypatch.setattr(os, "kill", lambda _pid, _sig: None)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: _FakeProcess(pid=6601, returncode=None),
    )

    manager = CrewManager(
        DashboardSettings(
            workspace_dir=workspace,
            crew_bin=str(fake_bin),
            crew_log_dir=tmp_path / "logs",
            crew_state_dir=state_dir,
        ),
        proc_root=proc_root,
    )
    launched = manager.start_for_ticket("16", CrewStartRequest())
    assert launched.crew_id == "Crew 2"
    assert launched.ui_port == 18084


def _run_node_harness(tmp_path: Path, body_js: str) -> subprocess.CompletedProcess[str]:
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    js = client.get("/static/app.js?v=22").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral frontend tests"

    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
const fetchedUrls = [];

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
    _rect: { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 },
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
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
    getBoundingClientRect() { return this._rect; },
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
tooltipNode._rect = { top: 0, left: 0, bottom: 40, right: 220, width: 220, height: 40 };
documentMock.body.appendChild(tooltipNode);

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
"""
    return subprocess.run(
        [node_bin, "-e", preamble + "\n" + body_js],
        input=js,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


def test_godel_frontend_pagination_missing_ticket_reopen_boundaries_and_tooltip_bounds(
    tmp_path: Path,
) -> None:
    """GÖDEL Probes 5 & 6: Pagination/missing-ticket clicks, reopen boundaries & tooltip clamp."""
    body_js = r"""
let crewRuns = [];
const tickets = [];
const ticketDetails = {};
for (let i = 1; i <= 12; i += 1) {
  const key = `TKT-${String(i).padStart(4, "0")}`;
  const item = {
    id: i,
    ticket_key: key,
    project: "nostromo-hq",
    type: "task",
    status: i === 1 ? "done" : i === 11 ? "in_progress" : "open",
    title: i === 11 ? "Deep paginated <script>alert(1)</script> ticket" : `Ticket ${key}`,
    branch: i === 11 ? "feat/<img src=x onerror=alert(2)>" : `task/${key.toLowerCase()}`,
    updated_at: "2026-12-10T00:12:00+01:00",
    description: "desc",
    context: [],
  };
  tickets.push(item);
  ticketDetails[String(i)] = item;
}

function makeDashboard() {
  return {
    generated_at: "2026-12-10T00:15:00+01:00",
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
      total: tickets.length,
      by_status: { open: 10, in_progress: 1, done: 1 },
      tickets,
    },
  };
}

async function fetchMock(url) {
  const u = String(url);
  fetchedUrls.push(u);
  if (u.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return makeDashboard(); } };
  }
  const m = u.match(/^\/api\/tickets\/(\d+)$/);
  if (m && ticketDetails[m[1]]) {
    return { ok: true, status: 200, async json() { return ticketDetails[m[1]]; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const sandbox = {
  window: {
    innerWidth: 390,
    innerHeight: 844,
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
  const ticketsNotice = getOrCreateById("boss-tickets-notice");
  const crewBadge = getOrCreateById("boss-crew-status-badge");
  const crewFriction = getOrCreateById("boss-crew-friction");
  const refreshBtn = getOrCreateById("refresh-btn");

  // 1. Single crew running in Crew 2 slot -> Crew 1 Open Slot on left, Crew 2 on right
  crewRuns = [
    {
      ticket_id: null,
      ticket_key: "tkt-0011", // lowercase ticket_key!
      project: "nostromo-hq",
      crew_id: "Crew 2",
      source: "autopilot",
      worktree: "/tmp/wt/<svg onload=alert(3)>",
      ui_port: 18084,
      status: "running",
      pid: 7777,
      current_stage: "DEV-C1",
      current_cycle: 1,
      max_cycles: 3,
      active_roles: ["dev"],
      started_at: "2026-12-10T00:05:00+01:00",
      log_file: "",
      log_tail: "",
    },
  ];
  refreshBtn.click();
  await flush();

  const grid = walkElements(strip).find((e) => e.classList.contains("boss-active-crews-grid"));
  assert.ok(grid && grid.children.length === 2);
  assert.strictEqual(grid.children[0].classList.contains("crew-slot-card-idle"), true);
  assert.ok(grid.children[0].textContent.includes("Crew 1 · Open Slot"));
  assert.strictEqual(grid.children[1].classList.contains("crew-slot-card"), true);

  // Filter to Done (hiding TKT-0011, which is ALSO beyond 8-item pagination at index 10)
  const doneBtn = statusBar.children.find((b) => b.getAttribute("data-status") === "done");
  doneBtn.click();
  await flush();
  assert.strictEqual(ticketList.children.length, 1);

  // Clicking Crew 2 card must clear filter, expand pagination, and load TKT-0011
  grid.children[1].click();
  await flush();
  assert.strictEqual(getOrCreateById("boss-ticket-key").textContent, "TKT-0011");
  assert.strictEqual(ticketList.children.length, 12);

  // 2. Tooltip viewport clamping at top-left (flips below & clamps left >= 8) and bottom-right
  const cardTrigger = walkElements(strip).find((e) => e.classList.contains("crew-slot-card"));
  cardTrigger._rect = { top: 2, left: 0, bottom: 24, right: 40, width: 40, height: 22 };
  documentMock.dispatch("focusin", { target: cardTrigger });
  assert.strictEqual(tooltipNode.classList.contains("hidden"), false);
  assert.strictEqual(tooltipNode.style.top, "32px"); // flipped below: 24 + 8
  assert.strictEqual(tooltipNode.style.left, "8px"); // clamped to margin
  assert.ok(tooltipNode.textContent.includes("<svg onload=alert(3)>"));
  assert.strictEqual(tooltipNode.children.length, 0);

  cardTrigger._rect = { top: 820, left: 360, bottom: 842, right: 390, width: 30, height: 22 };
  documentMock.dispatch("mouseover", { target: cardTrigger });
  assert.strictEqual(parseInt(tooltipNode.style.left, 10) + 220 <= 390 - 8, true);
  assert.strictEqual(parseInt(tooltipNode.style.top, 10) >= 8, true);
  documentMock.dispatch("focusout", { relatedTarget: null });
  assert.strictEqual(tooltipNode.classList.contains("hidden"), true);

  // 3. Clicking an Active Crew card whose ticket_key is absent from latestTickets & ticket_id=null
  crewRuns = [
    {
      ticket_id: null,
      ticket_key: "TKT-9999",
      project: "other-proj",
      crew_id: "Crew 1",
      source: "cli",
      status: "running",
      pid: 7778,
      current_stage: "BOSS-PLAN",
      active_roles: ["boss"],
      started_at: "2026-12-10T00:06:00+01:00",
    },
  ];
  refreshBtn.click();
  await flush();
  const prevFetchCount = fetchedUrls.length;
  const ghostCard = walkElements(strip).find((e) => e.classList.contains("crew-slot-card"));
  ghostCard.click();
  await flush();
  assert.strictEqual(fetchedUrls.length, prevFetchCount); // no /api/tickets/null fetch
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), false);
  assert.ok(ticketsNotice.textContent.includes("TKT-9999"));

  // 4. Reopen timestamp boundaries on TKT-0002 (status="open", updated_at=00:12:00)
  // 4a. Equal timestamp (00:12:00 === 00:12:00) is NOT strictly newer -> failure MUST stay visible
  crewRuns = [
    {
      ticket_id: 2,
      ticket_key: "TKT-0002",
      project: "nostromo-hq",
      status: "failed",
      exit_code: 1,
      started_at: "2026-12-10T00:05:00+01:00",
      finished_at: "2026-12-10T00:12:00+01:00",
      friction_summary: "Aborted: DEV-C1 exited with code 1",
    },
  ];
  refreshBtn.click();
  await flush();
  const tkt2Card = ticketList.children.find((c) => c.textContent.includes("TKT-0002"));
  tkt2Card.click();
  await flush();
  assert.ok(crewBadge.textContent.includes("Last run failed"), crewBadge.textContent);
  assert.strictEqual(crewFriction.classList.contains("hidden"), false);

  // 4b. Status "in_progress" with strictly newer updated_at -> failure MUST stay visible
  ticketDetails["2"].status = "in_progress";
  ticketDetails["2"].updated_at = "2026-12-10T00:20:00+01:00";
  refreshBtn.click();
  await flush();
  assert.ok(crewBadge.textContent.includes("Last run failed"), crewBadge.textContent);

  // 4c. Status "open" with newer updated_at AND a brand-new running run -> running stays visible
  ticketDetails["2"].status = "open";
  crewRuns = [
    {
      ticket_id: 2,
      ticket_key: "TKT-0002",
      project: "nostromo-hq",
      crew_id: "Crew 1",
      source: "ui",
      status: "running",
      pid: 8888,
      current_stage: "BOSS-PLAN",
      active_roles: ["boss"],
      started_at: "2026-12-10T00:10:00+01:00",
    },
  ];
  refreshBtn.click();
  await flush();
  assert.ok(crewBadge.textContent.includes("Crew 1"), crewBadge.textContent);
  assert.strictEqual(innerHtmlAssignments, 0);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = _run_node_harness(tmp_path, body_js)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_godel_frontend_optimistic_crew2_launch_preserves_slot_order(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7 (Layout Stability): Launching Crew 2 via UI keeps Crew 1 left, Crew 2 right."""
    body_js = r"""
let crewRuns = [
  {
    ticket_id: 14,
    ticket_key: "TKT-0014",
    project: "nostromo-hq",
    crew_id: "Crew 1",
    source: "autopilot",
    worktree: "/tmp/wt/TKT-0014",
    ui_port: 18082,
    status: "running",
    pid: 698033,
    current_stage: "DEV-C1",
    current_cycle: 1,
    max_cycles: 3,
    active_roles: ["dev"],
    started_at: "2026-12-10T00:00:00+01:00",
  },
];
const ticketDetails = {
  "14": {
    id: 14, ticket_key: "TKT-0014", project: "nostromo-hq", type: "feature",
    status: "in_progress", title: "Crew 1 ticket", branch: "feat/14",
    updated_at: "2026-12-10T00:00:00+01:00", description: "d", context: [],
  },
  "16": {
    id: 16, ticket_key: "TKT-0016", project: "nostromo-hq", type: "feature",
    status: "open", title: "Crew 2 ticket", branch: "feat/16",
    updated_at: "2026-12-10T00:01:00+01:00", description: "d", context: [],
  },
};

async function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    return {
      ok: true, status: 200,
      async json() {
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
            status: "ok", error: null, max_concurrent_crews: 2,
            active_projects: ["nostromo-hq"], runs: crewRuns,
          },
          tickets: {
            status: "ok", error: null, total: 2,
            by_status: { open: 1, in_progress: 1 },
            tickets: Object.values(ticketDetails),
          },
        };
      },
    };
  }
  if (u === "/api/tickets/16/start-crew" && opts.method === "POST") {
    return {
      ok: true, status: 202,
      async json() {
        return {
          ticket_id: 16, ticket_key: "TKT-0016", project: "nostromo-hq",
          crew_id: "Crew 2", source: "ui", ui_port: 18084, status: "running",
          pid: 698099, started_at: "2026-12-10T00:06:00+01:00",
          log_file: "/tmp/tkt16.log", log_tail: "",
        };
      },
    };
  }
  const m = u.match(/^\/api\/tickets\/(\d+)$/);
  if (m && ticketDetails[m[1]]) {
    return { ok: true, status: 200, async json() { return ticketDetails[m[1]]; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const sandbox = {
  window: {
    innerWidth: 1440, innerHeight: 900,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    setInterval() { return 1; }, clearInterval() {}, addEventListener() {},
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams, console, setTimeout, clearTimeout,
};

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const strip = getOrCreateById("boss-active-crews");
  const startBtn = getOrCreateById("boss-start-crew-btn");
  assert.strictEqual(getOrCreateById("boss-ticket-key").textContent, "TKT-0016");

  // Launch Crew 2 while Crew 1 is already running
  startBtn.click();
  await flush();

  const cards = walkElements(strip).filter((e) => e.classList.contains("crew-slot-card"));
  assert.strictEqual(cards.length, 2);
  assert.strictEqual(cards[0].getAttribute("data-crew-slot"), "Crew 1");
  assert.strictEqual(cards[1].getAttribute("data-crew-slot"), "Crew 2");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = _run_node_harness(tmp_path, body_js)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
