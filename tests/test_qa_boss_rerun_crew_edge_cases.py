"""QA GÖDEL Check adversarial regression tests for TKT-0017 (Rerun Crew)."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDetailProxy


class _FakeProcess:
    def __init__(self, pid: int = 5100, returncode: int | None = None) -> None:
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
        title=f"Ticket {ticket_id}",
        description="Adversarial QA probe ticket.",
        status=status,
        branch=None if project == "research" else f"feat/TKT-{ticket_id:04d}-qa-probe",
        commit_hash=None,
        created_at="2026-12-12T10:00:00Z",
        updated_at="2026-12-12T10:05:00Z",
        context=[],
    )


def _setup_env(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    log_dir = tmp_path / "crew-logs"
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir(parents=True)
    return workspace, fake_bin, log_dir, state_dir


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


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: /proc-only live conflict, allow_done slot saturation,
#                adversarial state-dir entries, & ticket-key/null payload edge cases
# ---------------------------------------------------------------------------


def test_qa_proc_only_live_conflict_and_allow_done_cannot_bypass_max_slots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-1: /proc-only live crew blocks rerun (409) and allow_done respects 2/2 slot cap."""
    workspace, fake_bin, log_dir, state_dir = _setup_env(tmp_path)
    fake_proc_root = tmp_path / "proc"
    fake_proc_root.mkdir()

    proc_live_17 = 77117
    proc_live_18 = 77118
    for pid, key in ((proc_live_17, "TKT-0017"), (proc_live_18, "TKT-0018")):
        pdir = fake_proc_root / str(pid)
        pdir.mkdir()
        (pdir / "stat").write_text(f"{pid} (nostromo-crew) S 1 1 1 0\n", encoding="utf-8")
        cmd_bytes = (
            "python3\x00/home/agent/.local/bin/nostromo-crew\x00"
            f"/tmp/ws/nostromo-hq\x00--ticket\x00{key}\x00"
        ).encode()
        (pdir / "cmdline").write_bytes(cmd_bytes)

    def fake_kill(pid: int, _sig: int) -> None:
        if pid not in {proc_live_17, proc_live_18}:
            raise ProcessLookupError(f"dead: {pid}")

    monkeypatch.setattr("nostromo_hq.collectors.crew.os.kill", fake_kill)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", fake_proc_root)

    # Stale failed state file for TKT-0017 exists alongside a live /proc-only run for TKT-0017
    stale_17 = state_dir / "TKT-0017-stale.json"
    stale_17.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "failed",
                "exit_code": 143,
                "started_at": "2026-12-12T08:00:00+01:00",
            }
        ),
        encoding="utf-8",
    )

    tickets = {
        "17": _make_ticket(17, "nostromo-hq", "open"),
        "TKT-0017": _make_ticket(17, "nostromo-hq", "open"),
        "19": _make_ticket(19, "nostromo-hq", "done"),
        "TKT-0019": _make_ticket(19, "nostromo-hq", "done"),
    }
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: tickets[str(tid)],
    )
    popen_called = {"count": 0}

    def fail_if_popen(_cmd: list[str], **_kw: Any) -> _FakeProcess:
        popen_called["count"] += 1
        return _FakeProcess(pid=99900)

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fail_if_popen)

    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=workspace,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_bin=str(fake_bin),
                crew_log_dir=log_dir,
                crew_state_dir=state_dir,
            )
        )
    )

    # 1. /proc-only live run on TKT-0017 MUST block relaunch with 409 and NOT delete state file
    resp_live = client.post("/api/tickets/TKT-0017/start-crew", json={})
    assert resp_live.status_code == 409
    assert "already running" in resp_live.json()["detail"].lower()
    assert stale_17.exists()
    assert popen_called["count"] == 0

    # 2. allow_done=True on done TKT-0019 MUST still be blocked (409) when 2/2 slots are live
    resp_full = client.post("/api/tickets/TKT-0019/start-crew", json={"allow_done": True})
    assert resp_full.status_code == 409
    assert "busy" in resp_full.json()["detail"].lower()
    assert popen_called["count"] == 0

    # 3. Invalid allow_done=null must be rejected with 422 (never coerced truthy)
    resp_null = client.post("/api/tickets/19/start-crew", json={"allow_done": None})
    assert resp_null.status_code == 422


def test_qa_cleanup_handles_adversarial_state_dir_entries_and_lowercase_ticket_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-1b: Adversarial dir/hidden/0-byte/oversized/non-dict/null-PID/lowercase entries."""
    workspace, fake_bin, log_dir, state_dir = _setup_env(tmp_path)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.subprocess.Popen",
        lambda _cmd, **_kw: _FakeProcess(pid=72017, returncode=None),
    )

    # Entries that MUST be skipped without crashing and NEVER deleted:
    dir_entry = state_dir / "TKT-0017-dir.json"
    dir_entry.mkdir()
    hidden_file = state_dir / ".TKT-0017.json"
    hidden_file.write_text(
        json.dumps({"ticket_key": "TKT-0017", "status": "failed"}),
        encoding="utf-8",
    )
    zero_byte = state_dir / "TKT-0017-zero.json"
    zero_byte.write_bytes(b"")
    oversized = state_dir / "TKT-0017-oversized.json"
    oversized.write_text("{" + (" " * 300_000) + "}", encoding="utf-8")
    non_dict = state_dir / "TKT-0017-list.json"
    non_dict.write_text('["TKT-0017", "failed"]', encoding="utf-8")
    unknown_status = state_dir / "TKT-0017-unknown.json"
    unknown_status.write_text(
        json.dumps({"ticket_key": "TKT-0017", "status": "paused"}),
        encoding="utf-8",
    )

    # Valid stale entries that MUST be cleaned:
    lowercase_stale = state_dir / "tkt-0017-lower.json"
    lowercase_stale.write_text(
        json.dumps({"ticket_key": "  tkt-0017  ", "status": "failed", "exit_code": 1}),
        encoding="utf-8",
    )
    null_pid_running = state_dir / "TKT-0017-nullpid.json"
    null_pid_running.write_text(
        json.dumps({"ticket_key": "TKT-0017", "status": "running", "pid": None}),
        encoding="utf-8",
    )
    neg_pid_running = state_dir / "TKT-0017-negpid.json"
    neg_pid_running.write_text(
        json.dumps({"ticket_key": "TKT-0017", "status": "running", "pid": -42}),
        encoding="utf-8",
    )

    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=workspace,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_bin=str(fake_bin),
                crew_log_dir=log_dir,
                crew_state_dir=state_dir,
            )
        )
    )

    resp = client.post("/api/tickets/17/start-crew", json={})
    assert resp.status_code == 202
    assert resp.json()["pid"] == 72017

    # Cleaned stale entries
    assert not lowercase_stale.exists()
    assert not null_pid_running.exists()
    assert not neg_pid_running.exists()

    # Untouched adversarial entries
    assert dir_entry.is_dir()
    assert hidden_file.exists()
    assert zero_byte.exists()
    assert oversized.exists()
    assert non_dict.exists()
    assert unknown_status.exists()


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Popen OSError recovery & 3-way same-second log collision safety
# ---------------------------------------------------------------------------


def test_qa_popen_oserror_does_not_leak_phantom_slot_and_retry_allocates_unique_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL-2: Failed Popen returns 500 without leaking a running slot; retry succeeds safely."""
    workspace, fake_bin, log_dir, state_dir = _setup_env(tmp_path)
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid), "nostromo-hq", "open"),
    )

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 12, 12, 18, 0, 0).astimezone(tz)

    monkeypatch.setattr("nostromo_hq.collectors.crew.datetime", _FrozenDatetime)

    call_num = {"n": 0}
    procs: list[_FakeProcess] = []

    def flaky_popen(_cmd: list[str], **kwargs: Any) -> _FakeProcess:
        call_num["n"] += 1
        if call_num["n"] == 1:
            raise OSError("Simulated exec permission denied")
        proc = _FakeProcess(pid=73000 + call_num["n"], returncode=None)
        procs.append(proc)
        kwargs["stdout"].write(f"attempt-{call_num['n']}\n")
        kwargs["stdout"].flush()
        return proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", flaky_popen)

    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=workspace,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_bin=str(fake_bin),
                crew_log_dir=log_dir,
                crew_state_dir=state_dir,
            )
        )
    )

    # Attempt 1: Popen fails -> 500, zero running runs leaked
    r1 = client.post("/api/tickets/17/start-crew", json={})
    assert r1.status_code == 500
    assert client.get("/api/crew").json()["runs"] == []

    # Attempt 2 (same second): recovers with -2.log, Crew 1 slot intact
    r2 = client.post("/api/tickets/17/start-crew", json={})
    assert r2.status_code == 202
    assert r2.json()["crew_id"] == "Crew 1"
    log2 = Path(r2.json()["log_file"])
    assert log2.name == "TKT-0017-20261212-180000-2.log"

    # Finish attempt 2 -> Attempt 3 (exact same second): gets -3.log without clobbering -2.log
    procs[0].returncode = 1
    r3 = client.post("/api/tickets/17/start-crew", json={})
    assert r3.status_code == 202
    log3 = Path(r3.json()["log_file"])
    assert log3.name == "TKT-0017-20261212-180000-3.log"
    assert "attempt-2" in log2.read_text(encoding="utf-8")
    assert "attempt-3" in log3.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# GÖDEL Probes 3, 4 & 5: Node DOM adversarial races, CLI null-id dismiss,
#                        done-with-failed-run confirmation integrity, & reopen flow
# ---------------------------------------------------------------------------


def test_qa_node_dom_godel_midflight_poll_done_failed_cli_dismiss_and_reopen(
    tmp_path: Path,
) -> None:
    """GÖDEL-3/4/5: Mid-flight poll, 202 slot saturation, CLI dismiss, done+failed & reopen."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                repo_dir=tmp_path / "repo",
                proc_uptime_path=tmp_path / "proc_uptime",
                crew_log_dir=tmp_path / "crew-logs",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js?v=26").text, encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(owner) { this._owner = owner; this._set = new Set(); }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _syncToOwner() { this._owner._className = Array.from(this._set).join(" "); }
  add(...names) { for (const n of names) if (n) this._set.add(n); this._syncToOwner(); }
  remove(...names) { for (const n of names) this._set.delete(n); this._syncToOwner(); }
  toggle(name, force) {
    const next = force === undefined ? !this._set.has(name) : Boolean(force);
    if (next) this._set.add(name); else this._set.delete(name);
    this._syncToOwner();
    return next;
  }
  contains(name) { return this._set.has(name); }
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
  set textContent(val) { this._textContent = String(val ?? ""); this.children = []; }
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
    if (idx >= 0) { this.children.splice(idx, 1); child.parentNode = null; }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
    if (k === "id") { this.id = String(v); byId[this.id] = this; }
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  click() {
    if (this.disabled) return;
    for (const fn of this.listeners.click || []) {
      fn({ type: "click", target: this, preventDefault() {} });
    }
  }
  focus() { documentMock.activeElement = this; }
  closest() { return null; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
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
  ["overall-health-badge", "span"], ["last-updated", "time"],
  ["live-refresh-pill", "div"], ["live-refresh-toggle", "button"],
  ["live-refresh-label", "span"], ["refresh-interval", "select"],
  ["refresh-btn", "button"],
  ["global-error-banner", "div", "alert-banner alert-danger hidden"],
  ["panel-tab-overview", "div"], ["panel-tab-boss", "section"],
  ["panel-tab-ui-designer", "section"], ["panel-tab-dev", "section"],
  ["panel-tab-qa", "section"], ["panel-tab-ui-grader", "section"],
  ["boss-agent-core", "div"],
  ["tab-status-overview", "span"], ["tab-status-boss", "span"],
  ["tab-status-ui-designer", "span"], ["tab-status-dev", "span"],
  ["tab-status-qa", "span"], ["tab-status-ui-grader", "span"],
  ["overview-active-crews", "section"], ["overview-active-crews-badge", "span"],
  ["overview-active-crews-notice", "div", "alert-banner hidden"],
  ["overview-active-crews-grid", "div"],
  ["boss-active-crews", "div"], ["boss-active-crews-dot", "span"],
  ["boss-active-crews-summary", "span"], ["boss-active-crews-badge", "span"],
  ["boss-active-crews-notice", "div", "alert-banner hidden"],
  ["boss-active-crews-grid", "div"],
  ["boss-tickets-panel", "section"], ["boss-tickets-summary", "span"],
  ["boss-tickets-status-badge", "span"],
  ["boss-tickets-notice", "div", "alert-banner hidden"],
  ["boss-tickets-status-bar", "div"], ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div"],
  ["boss-mobile-detail-bar", "div"], ["boss-mobile-back-btn", "button"],
  ["boss-mobile-detail-ticket-key", "span"],
  ["boss-dialogue-empty", "div"], ["boss-dialogue-detail", "div", "hidden"],
  ["boss-ticket-key", "span"], ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"], ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"], ["boss-ticket-branch-row", "div", "hidden"],
  ["boss-start-crew-btn", "button", "btn-primary"],
  ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
  ["boss-rerun-done-wrap", "div", "boss-rerun-done-wrap hidden"],
  ["boss-rerun-done-btn", "button", "btn-ghost boss-rerun-done-btn"],
  ["boss-rerun-done-confirm", "div", "boss-rerun-done-confirm hidden"],
  ["boss-rerun-done-confirm-btn", "button", "boss-rerun-done-confirm-btn"],
  ["boss-rerun-done-cancel-btn", "button", "boss-rerun-done-cancel-btn"],
  ["boss-crew-skip-toggle", "label"], ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span", "badge badge-neutral"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol", "crew-stepper-list"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"], ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-friction-cta", "div", "crew-friction-cta hidden"],
  ["boss-crew-notice", "div", "alert-banner hidden"],
  ["boss-crew-log-box", "div", "hidden"], ["boss-crew-log-details", "details"],
  ["boss-crew-log-meta", "span"], ["boss-crew-log-tail", "pre"],
  ["boss-ticket-description", "div"], ["boss-ticket-description-actions", "div"],
  ["boss-dialogue-mode-chat", "button"], ["boss-dialogue-mode-all", "button"],
  ["boss-dialogue-heading", "h4"], ["boss-dialogue-triage-status", "span", "hidden"],
  ["boss-dialogue-count", "span"], ["boss-dialogue-disclosure-bar", "div", "hidden"],
  ["boss-dialogue-thread", "ul"], ["boss-dialogue-error", "div", "alert-banner hidden"],
  ["boss-dialogue-form", "form"], ["boss-dialogue-role", "select"],
  ["boss-ask-reasoning-btn", "button"], ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"], ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div", "hidden"],
  ["boss-dialogue-submit-btn", "button", "btn-primary"],
  ["boss-agent-details", "details"], ["boss-agent-details-meta", "span"],
  ["metrics-source", "span"], ["metrics-status-badge", "span"],
  ["metrics-notice", "div", "hidden"], ["metrics-body", "div"],
  ["workspaces-summary", "span"], ["workspaces-status-badge", "span"],
  ["workspaces-notice", "div", "hidden"], ["workspaces-body", "div"],
  ["telemetry-summary", "span"], ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["kpi-card-shipped", "div"], ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"], ["kpi-card-velocity", "div"],
  ["kpi-velocity-value", "span"], ["kpi-velocity-sub", "span"],
  ["kpi-card-gates", "div"], ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"], ["kpi-card-friction", "div"],
  ["kpi-friction-value", "span"], ["kpi-friction-sub", "span"],
  ["filter-project", "select"], ["filter-role", "select"],
  ["filter-crew", "select"], ["filter-status", "select"],
  ["filter-reset-btn", "button"], ["telemetry-table-body", "tbody"],
  ["telemetry-disclosure-bar", "div", "hidden"],
  ["workloads-summary", "span"], ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"], ["workloads-body", "div"],
  ["footer-git-commit", "span"], ["footer-host-uptime", "span"],
].forEach(([id, tag, cls]) => register(id, tag, cls));

const docListeners = Object.create(null);
const documentMock = {
  activeElement: null,
  body: new MockElement("body"),
  getElementById(id) { if (!byId[id]) register(id, "div"); return byId[id]; },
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
};

const ticketsDb = {
  "1": {
    id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", type: "feature",
    status: "open", title: "CLI-failed ticket", description: "Desc 1",
    updated_at: "2026-12-12T09:00:00Z", context: [],
  },
  "3": {
    id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", type: "feature",
    status: "done", title: "Done ticket whose rerun failed", description: "Desc 3",
    updated_at: "2026-12-12T09:00:00Z", context: [],
  },
  "8": {
    id: 8, ticket_key: "TKT-0008", project: "nostromo-hq", type: "bug",
    status: "blocked", title: "Blocked failed ticket", description: "Desc 8",
    updated_at: "2026-12-12T09:00:00Z", context: [],
  },
};

let dashboardRuns = [
  {
    ticket_id: 99, ticket_key: "TKT-0099", project: "host-pulse", status: "running",
    pid: 9900, crew_id: "Crew 1", ui_port: 18082, started_at: "2026-12-12T10:00:00Z",
    current_stage: "DEV-C1", active_roles: ["dev"], stage_history: [],
  },
  {
    ticket_id: null, ticket_key: "TKT-0001", project: "nostromo-hq", status: "failed",
    pid: 4001, exit_code: 143, source: "cli",
    started_at: "2026-12-12T09:10:00Z", finished_at: "2026-12-12T09:15:00Z",
    current_stage: "DEV-C1", friction_summary: "Aborted: DEV-C1 exited with code 143",
    stage_history: [
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 143 },
    ],
  },
  {
    ticket_id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", status: "failed",
    pid: 4003, exit_code: 1, source: "ui",
    started_at: "2026-12-12T09:20:00Z", finished_at: "2026-12-12T09:25:00Z",
    current_stage: "QA-C1", friction_summary: "Aborted: QA-C1 exited with code 1",
    stage_history: [
      { stage: "QA-C1", role: "qa", step: "qa", cycle: 1, status: "failed", exit_code: 1 },
    ],
  },
  {
    ticket_id: 8, ticket_key: "TKT-0008", project: "nostromo-hq", status: "failed",
    pid: 4008, exit_code: 143, source: "ui",
    started_at: "2026-12-12T09:30:00Z", finished_at: "2026-12-12T09:35:00Z",
    current_stage: "DEV-C1", friction_summary: "Aborted: DEV-C1 exited with code 143",
    stage_history: [
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 143 },
    ],
  },
];

let postCrewCtrl = null;
const startCrewCalls = [];

function mkResp(ok, status, data) { return { ok, status, json: async () => data }; }

function makeDashboardPayload() {
  return {
    generated_at: "2026-12-12T17:10:00+01:00",
    git_commit: "d7fd609",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "test", total: Object.keys(ticketsDb).length,
      by_status: { open: 1, blocked: 1, done: 1 }, projects: ["nostromo-hq"],
      tickets: Object.values(ticketsDb),
    },
    crew: {
      status: "ok", error: null, max_concurrent_crews: 2,
      active_projects: dashboardRuns
        .filter((r) => r.status === "running")
        .map((r) => r.project),
      runs: dashboardRuns,
    },
    autopilot: {
      enabled: true, paused: false, timer_active: true,
      sweep_running: false, pause_file: "/tmp/p",
    },
  };
}

function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    return Promise.resolve(mkResp(true, 200, makeDashboardPayload()));
  }
  if (u === "/api/tickets") {
    return Promise.resolve(mkResp(true, 200, makeDashboardPayload().tickets));
  }
  const startMatch = u.match(/^\/api\/tickets\/([^/]+)\/start-crew$/);
  if (startMatch) {
    const tid = decodeURIComponent(startMatch[1]);
    const body = opts.body ? JSON.parse(opts.body) : {};
    startCrewCalls.push({ ticketId: tid, body });
    if (postCrewCtrl) {
      const ctrl = postCrewCtrl;
      postCrewCtrl = null;
      return new Promise((resolve, reject) => {
        ctrl.resolve = resolve;
        ctrl.reject = reject;
      });
    }
    const tkt = ticketsDb[tid];
    return Promise.resolve(mkResp(true, 202, {
      ticket_id: tkt.id, ticket_key: tkt.ticket_key, project: tkt.project,
      status: "running", pid: 8800 + tkt.id, crew_id: "Crew 2", ui_port: 18084,
      started_at: "2026-12-12T17:11:00Z", current_stage: "BOSS-PLAN", stage_history: [],
    }));
  }
  const patchMatch = u.match(/^\/api\/tickets\/([^/]+)\/status$/);
  if (patchMatch) {
    const tid = decodeURIComponent(patchMatch[1]);
    ticketsDb[tid] = {
      ...ticketsDb[tid],
      status: "open",
      updated_at: "2026-12-12T17:15:00Z",
    };
    return Promise.resolve(mkResp(true, 200, ticketsDb[tid]));
  }
  const detailMatch = u.match(/^\/api\/tickets\/([^/]+)$/);
  if (detailMatch) {
    return Promise.resolve(mkResp(true, 200, ticketsDb[decodeURIComponent(detailMatch[1])]));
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
  globalThis.__hq = { state, els, selectBossTicket, refreshDashboard, renderCrewRuns };
})();\n`
);

const sandbox = {
  window: {
    location: { hash: "#boss" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout, clearTimeout,
    innerWidth: 1440, innerHeight: 900, scrollY: 0,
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
  const { state, els, selectBossTicket, refreshDashboard } = sandbox.__hq;
  await refreshDashboard();
  await flush();

  // --- GÖDEL Probe 4A: CLI-originated failed run (ticket_id: null) dismiss lifecycle ---
  await selectBossTicket(1);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  byId["boss-crew-friction-dismiss-btn"].click();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);

  await refreshDashboard();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);

  // External CLI rerun starts (ticket_id: null, status: running) -> clears dismissed state
  dashboardRuns = dashboardRuns.map((r) =>
    r.ticket_key === "TKT-0001"
      ? {
          ...r, status: "running", pid: 4999, crew_id: "Crew 2",
          started_at: "2026-12-12T17:12:00Z", finished_at: null,
        }
      : r
  );
  await refreshDashboard();
  assert.strictEqual(state.bossDismissedFrictionRuns["1"], undefined);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");

  // External CLI rerun later fails -> banner automatically reappears
  dashboardRuns = dashboardRuns.map((r) =>
    r.ticket_key === "TKT-0001"
      ? {
          ...r, status: "failed", pid: 4999, exit_code: 2,
          finished_at: "2026-12-12T17:13:00Z",
          friction_summary: "Aborted: QA-C1 exited with code 2",
        }
      : r
  );
  await refreshDashboard();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Rerun Crew");

  // --- GÖDEL Probe 4B: Done ticket with failed rerun cannot bypass inline confirmation ---
  await selectBossTicket(3);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Completed");
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossStartCrewBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(
    els.bossCrewFrictionCta.classList.contains("hidden"),
    true,
    "Done ticket must never expose inline friction Rerun Crew bypass"
  );
  assert.strictEqual(els.bossCrewFrictionCta.children.length, 0);
  assert.strictEqual(els.bossRerunDoneBtn.disabled, false);

  // --- GÖDEL Probe 3A & 3B: Mid-flight refreshDashboard + 202 ticket-switch saturation ---
  await selectBossTicket(1);
  const ctrl = {};
  postCrewCtrl = ctrl;
  els.bossStartCrewBtn.click();
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Starting…");
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), true);

  // Mid-flight poll started & settled while POST is still in-flight (crewFresh === true)
  await refreshDashboard();
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Starting…");
  assert.strictEqual(els.bossStartCrewBtn.disabled, true);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossCrewStepper.classList.contains("hidden"), true);

  // Switch to done Ticket 3 mid-flight and open inline confirmation
  await selectBossTicket(3);
  els.bossRerunDoneBtn.click();
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneConfirmBtn.disabled, false);

  // Ticket 1 POST resolves 202 -> occupies slot 2/2
  ctrl.resolve(mkResp(true, 202, {
    ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
    status: "running", pid: 8801, crew_id: "Crew 2", ui_port: 18084,
    started_at: "2026-12-12T17:14:00Z", current_stage: "BOSS-PLAN", stage_history: [],
  }));
  await flush();

  // Ticket 3 must not leak Ticket 1's notice; open Confirm Rerun auto-disables under 2/2
  assert.strictEqual(els.bossCrewNotice.classList.contains("hidden"), true);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), false);
  assert.strictEqual(els.bossRerunDoneConfirmBtn.disabled, true);
  assert.ok(els.bossRerunDoneConfirmBtn.getAttribute("data-tooltip"));
  assert.strictEqual(els.bossRerunDoneConfirmBtn.getAttribute("title"), null);
  assert.strictEqual(els.bossRerunDoneCancelBtn.disabled, false);

  const tkt1Runs = state.latestCrew.runs.filter((r) => r.ticket_key === "TKT-0001");
  assert.strictEqual(tkt1Runs.length, 1);
  assert.strictEqual(tkt1Runs[0].status, "running");

  // Free slot 2 -> Confirm Rerun on done Ticket 3 clears its failed banner synchronously
  dashboardRuns = dashboardRuns.filter((r) => r.ticket_key !== "TKT-0001");
  await refreshDashboard();
  assert.strictEqual(els.bossRerunDoneConfirmBtn.disabled, false);
  const doneCtrl = {};
  postCrewCtrl = doneCtrl;
  els.bossRerunDoneConfirmBtn.click();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossRerunDoneConfirm.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Starting…");
  doneCtrl.resolve(mkResp(true, 202, {
    ticket_id: 3, ticket_key: "TKT-0003", project: "nostromo-hq",
    status: "running", pid: 8803, crew_id: "Crew 2", ui_port: 18084,
    started_at: "2026-12-12T17:14:30Z", current_stage: "BOSS-PLAN", stage_history: [],
  }));
  await flush();
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Crew Running…");
  const lastCall = startCrewCalls[startCrewCalls.length - 1];
  assert.strictEqual(lastCall.ticketId, "3");
  assert.strictEqual(lastCall.body.allow_done, true);

  // --- GÖDEL Probe 5: Reopen blocked ticket after dismissing its failed banner ---
  await refreshDashboard();
  await selectBossTicket(8);
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), false);
  byId["boss-crew-friction-dismiss-btn"].click();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  els.bossReopenTicketBtn.click();
  await flush();
  assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
  assert.strictEqual(els.bossStartCrewBtn.textContent, "Start Crew");
  assert.strictEqual(els.bossStartCrewBtn.disabled, false);
  assert.strictEqual(els.bossReopenTicketBtn.classList.contains("hidden"), true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    harness_path = tmp_path / "qa_godel_rerun_harness.js"
    harness_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"QA Node GÖDEL harness failed:\n{proc.stderr}\n{proc.stdout}"
