"""QA GÖDEL Check adversarial regression tests for TKT-0039 Autopilot controls."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import collect_autopilot_status
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)

_DOM_HARNESS_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const js = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  _sync(cls) { this.set = new Set(String(cls || "").split(/\s+/).filter(Boolean)); }
  _write() { this.el._className = Array.from(this.set).join(" "); }
  add(...names) { names.forEach((n) => n && this.set.add(n)); this._write(); }
  remove(...names) { names.forEach((n) => n && this.set.delete(n)); this._write(); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) this.set.delete(name); else this.set.add(name);
    } else if (force) {
      this.set.add(name);
    } else {
      this.set.delete(name);
    }
    this._write();
    return this.set.has(name);
  }
  contains(name) { return this.set.has(name); }
}

class MockElement {
  constructor(tag, id = "") {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.id = id;
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.attrs = {};
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this._textContent = "";
    this._className = "";
    this.classList = new MockClassList(this);
    this.disabled = false;
    this.checked = false;
    this.value = "";
    this.hidden = false;
    this.tabIndex = 0;
    this.isConnected = true;
  }
  get className() { return this._className; }
  set className(val) {
    this._className = String(val || "");
    this.classList._sync(this._className);
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children.forEach((c) => { c.parentNode = null; c.parentElement = null; });
    this.children = [];
  }
  appendChild(child) {
    if (child.parentNode && child.parentNode !== this) {
      const idx = child.parentNode.children.indexOf(child);
      if (idx !== -1) child.parentNode.children.splice(idx, 1);
    }
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx !== -1) {
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(evt, fn) { (this.listeners[evt] = this.listeners[evt] || []).push(fn); }
  dispatchEvent(evt, payload = {}) {
    const fns = this.listeners[evt] || [];
    for (const fn of fns) fn({ target: this, preventDefault() {}, ...payload });
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent("click");
  }
  focus() { documentMock.activeElement = this; }
  getBoundingClientRect() {
    return { top: 100, left: 100, bottom: 134, right: 200, width: 100, height: 34 };
  }
}

const byId = new Map();
function makeEl(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  if (id) byId.set(id, node);
  return node;
}

const rootBody = makeEl("body", "body");
rootBody.appendChild(makeEl("nostromo-tooltip", "div", "nostromo-tooltip hidden"));

function buildAutopilotClusterDom(scope) {
  const controls = makeEl(`${scope}-autopilot-controls`, "div", "autopilot-controls");
  const toggleWrap = makeEl(
    `${scope}-autopilot-toggle-wrap`,
    "label",
    "toggle-control autopilot-toggle is-paused"
  );
  const dot = makeEl(`${scope}-autopilot-dot`, "span", "autopilot-dot is-paused");
  const label = makeEl(`${scope}-autopilot-label`, "span", "autopilot-label");
  const sw = makeEl(`${scope}-autopilot-switch`, "input", "autopilot-switch");
  sw.setAttribute("role", "switch");
  sw.disabled = true;
  toggleWrap.appendChild(dot);
  toggleWrap.appendChild(label);
  toggleWrap.appendChild(sw);

  const meta = makeEl(`${scope}-autopilot-meta`, "span", "autopilot-meta mono");
  const sweepWrap = makeEl(
    `${scope}-autopilot-sweep-wrap`,
    "span",
    "autopilot-sweep-wrap is-disabled"
  );
  const sweepBtn = makeEl(
    `${scope}-autopilot-sweep-btn`,
    "button",
    "btn-ghost autopilot-sweep-btn"
  );
  sweepBtn.disabled = true;
  sweepWrap.appendChild(sweepBtn);

  controls.appendChild(toggleWrap);
  controls.appendChild(meta);
  controls.appendChild(sweepWrap);
  return controls;
}

const ovSection = makeEl("overview-active-crews", "section", "panel overview-active-crews");
const ovHeader = makeEl("", "div", "overview-active-crews-header");
ovHeader.appendChild(makeEl("overview-active-crews-title", "h2", "panel-title"));
ovHeader.appendChild(makeEl("overview-active-crews-badge", "span", "badge badge-neutral"));
ovHeader.appendChild(buildAutopilotClusterDom("overview"));
ovSection.appendChild(ovHeader);
ovSection.appendChild(
  makeEl(
    "overview-active-crews-notice",
    "div",
    "alert-banner overview-active-crews-alert hidden"
  )
);
ovSection.appendChild(makeEl("overview-active-crews-grid", "div", "overview-active-crews-grid"));
rootBody.appendChild(ovSection);

const bossSection = makeEl("boss-active-crews", "section", "panel boss-active-crews is-idle");
const bossHeader = makeEl("", "div", "boss-active-crews-header");
const bossHeaderLeft = makeEl("", "div", "boss-active-crews-header-left");
bossHeaderLeft.appendChild(makeEl("boss-active-crews-dot", "span", "boss-active-crews-dot"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-title", "h2", "boss-active-crews-title"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-summary", "span", "panel-meta mono"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-badge", "span", "badge badge-neutral"));
bossHeader.appendChild(bossHeaderLeft);
bossHeader.appendChild(buildAutopilotClusterDom("boss"));
bossSection.appendChild(bossHeader);
bossSection.appendChild(
  makeEl("boss-active-crews-notice", "div", "alert-banner boss-active-crews-alert hidden")
);
bossSection.appendChild(makeEl("boss-active-crews-grid", "div", "boss-active-crews-grid hidden"));
rootBody.appendChild(bossSection);

const documentMock = {
  body: rootBody,
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) makeEl(id, "div");
    return byId.get(id);
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") {
      return makeEl("workloads-panel", "section", "panel panel-workloads");
    }
    return null;
  },
  querySelectorAll() { return []; },
  createElement(tag) { return new MockElement(tag); },
  createDocumentFragment() {
    return { children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  addEventListener() {},
};
"""


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime if installed (including playwright's bundled driver)."""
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


def _completed(stdout: str = "", stderr: str = "", returncode: int = 0) -> Any:
    return subprocess.CompletedProcess(
        args=["systemctl"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _make_settings(tmp_path: Path, autopilot_dir: Path | None = None) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        autopilot_state_dir=autopilot_dir if autopilot_dir is not None else tmp_path / "ap-state",
        subprocess_timeout=2.5,
    )


def _stub_non_autopilot_collectors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="http://127.0.0.1:8081"),
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Stale In-Flight /api/dashboard Poll Clobbering Race Condition
# ---------------------------------------------------------------------------


def test_godel_probe1_stale_dashboard_poll_does_not_clobber_newer_autopilot_mutation(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Slow /api/dashboard started before Pause/Sweep Now must not revert UI."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
let serverAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};

function buildDashboard(autopilotSnapshot) {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    autopilot: autopilotSnapshot,
  };
}

let holdNextDashboard = false;
let releaseHeldDashboard = null;

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    const snapshot = { ...serverAutopilot };
    if (holdNextDashboard) {
      holdNextDashboard = false;
      return new Promise((resolve) => {
        releaseHeldDashboard = () =>
          resolve({ ok: true, status: 200, async json() { return buildDashboard(snapshot); } });
      });
    }
    return { ok: true, status: 200, async json() { return buildDashboard(snapshot); } };
  }
  if (method === "POST" && url === "/api/autopilot") {
    const body = JSON.parse(opts.body);
    serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 200, async json() { return snap; } };
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    serverAutopilot = { ...serverAutopilot, sweep_running: true };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 202, async json() { return snap; } };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
}

const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, _ms) { return setTimeout(fn, 10); },
  clearTimeout(id) { clearTimeout(id); },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const bossSwitch = byId.get("boss-autopilot-switch");
  const ovLabel = byId.get("overview-autopilot-label");
  const bossLabel = byId.get("boss-autopilot-label");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const bossSweep = byId.get("boss-autopilot-sweep-btn");
  const refreshBtn = byId.get("refresh-btn");

  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(bossSwitch.checked, true);

  // Scenario A: Background poll starts while Active -> User Pauses & POST completes ->
  // Earlier stale /api/dashboard resolves -> UI MUST stay Paused (not snap back to Active!)
  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected slow dashboard poll to be in flight");

  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");

  // Release stale poll that captured enabled=true before pause
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovSwitch.checked,
    false,
    "Stale in-flight /api/dashboard poll clobbered Overview switch back to Active!"
  );
  assert.strictEqual(
    bossSwitch.checked,
    false,
    "Stale in-flight /api/dashboard poll clobbered #boss switch back to Active!"
  );
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // Scenario B: Resume -> slow poll starts while sweep_running=false -> User clicks Sweep Now ->
  // POST /trigger resolves with sweep_running=true -> Stale poll resolves -> UI MUST stay Sweeping!
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovSweep.disabled, false);

  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard);

  bossSweep.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);

  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovLabel.textContent,
    "Autopilot · Sweeping",
    "Stale in-flight /api/dashboard poll clobbered Sweeping state back to Active!"
  );
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_stale_poll.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Stale-poll race regression failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Unreadable autopilot_state_dir (PermissionError -> Never 500)
# ---------------------------------------------------------------------------


def test_godel_probe2_unreadable_autopilot_state_dir_never_causes_http_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 2: chmod 000 state_dir must not crash GET /api/autopilot or /dashboard."""
    if os.geteuid() == 0:
        pytest.skip("Root ignores chmod 000 permission restrictions")

    locked_dir = tmp_path / "locked-autopilot"
    locked_dir.mkdir()
    os.chmod(locked_dir, 0o000)

    try:
        settings = _make_settings(tmp_path, autopilot_dir=locked_dir)
        monkeypatch.setattr(
            "nostromo_hq.collectors.autopilot.subprocess.run",
            lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
        )
        _stub_non_autopilot_collectors(monkeypatch)

        client = TestClient(create_app(settings), raise_server_exceptions=False)

        r_ap = client.get("/api/autopilot")
        assert r_ap.status_code == 200, (
            f"Unreadable autopilot_state_dir caused HTTP {r_ap.status_code} on GET /api/autopilot"
        )

        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200, (
            f"Unreadable autopilot_state_dir crashed /api/dashboard with HTTP {r_dash.status_code}"
        )

        r_post = client.post("/api/autopilot", json={"enabled": False})
        assert r_post.status_code == 503, (
            f"Expected 503 on unwritable pause dir, got HTTP {r_post.status_code}"
        )
    finally:
        os.chmod(locked_dir, 0o700)


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: PAUSED Sentinel Paradoxes (Directory, File-as-Dir, Broken Symlink)
# ---------------------------------------------------------------------------


def test_godel_probe3_pause_sentinel_filesystem_paradoxes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 3: PAUSED dir, file-as-state-dir, and broken symlink must never return 500."""
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )

    # Case A: PAUSED is a directory
    dir_case = tmp_path / "case-dir"
    (dir_case / "PAUSED").mkdir(parents=True)
    client_a = TestClient(
        create_app(_make_settings(tmp_path, autopilot_dir=dir_case)),
        raise_server_exceptions=False,
    )
    r_get_a = client_a.get("/api/autopilot")
    assert r_get_a.status_code == 200
    assert r_get_a.json()["paused"] is True
    assert client_a.post("/api/autopilot/trigger").status_code == 409
    # Attempting to unlink a directory returns 503 (never 500)
    r_resume_a = client_a.post("/api/autopilot", json={"enabled": True})
    assert r_resume_a.status_code == 503

    # Case B: autopilot_state_dir itself is a regular file
    file_as_dir = tmp_path / "not-a-directory"
    file_as_dir.write_text("oops", encoding="utf-8")
    client_b = TestClient(
        create_app(_make_settings(tmp_path, autopilot_dir=file_as_dir)),
        raise_server_exceptions=False,
    )
    r_get_b = client_b.get("/api/autopilot")
    assert r_get_b.status_code == 200
    assert r_get_b.json()["paused"] is False
    r_pause_b = client_b.post("/api/autopilot", json={"enabled": False})
    assert r_pause_b.status_code == 503

    # Case C: PAUSED is a broken symlink pointing to a missing parent dir
    sym_case = tmp_path / "case-symlink"
    sym_case.mkdir()
    broken_link = sym_case / "PAUSED"
    broken_link.symlink_to(tmp_path / "nonexistent-parent" / "PAUSED")
    client_c = TestClient(
        create_app(_make_settings(tmp_path, autopilot_dir=sym_case)),
        raise_server_exceptions=False,
    )
    assert client_c.get("/api/autopilot").status_code == 200
    # Touching a broken symlink whose target parent does not exist -> 503 (never 500)
    assert client_c.post("/api/autopilot", json={"enabled": False}).status_code == 503
    # Resuming cleanly unlinks the dangling symlink -> 200
    r_resume_c = client_c.post("/api/autopilot", json={"enabled": True})
    assert r_resume_c.status_code == 200
    assert not broken_link.is_symlink()


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Foreign Timer Units, Weird JSON, Partial Systemctl Timeout & Timeout Forwarding
# ---------------------------------------------------------------------------


def test_godel_probe4_foreign_timer_units_corrupt_json_partial_timeout_and_stdout_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 4: Never borrow foreign unit timestamps; preserve state on partial timeout."""
    settings = _make_settings(tmp_path)

    # Case 1: list-timers contains ONLY an unrelated timer unit -> must NOT borrow its timestamps
    def foreign_unit_run(cmd: list[str], **kwargs: Any) -> Any:
        assert kwargs.get("timeout") == settings.subprocess_timeout
        if "list-timers" in cmd:
            return _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "unrelated-backup.timer",
                            "next": 1797078300_000000,
                            "last": 1797077560_000000,
                        }
                    ]
                )
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(
                stdout=(
                    "ActiveState=active\n"
                    "SubState=waiting\n"
                    "LastTriggerUSec=n/a\n"
                    "NextElapseUSecRealtime=0\n"
                )
            )
        if "nostromo-autopilot.service" in cmd:
            return _completed(
                stdout="ActiveState=inactive\nSubState=dead\nExecMainStartTimestamp=@1797077560\n"
            )
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", foreign_unit_run)
    status = collect_autopilot_status(settings)
    assert status.timer_active is True
    assert status.next_run_at is None, "Must not borrow timestamps from unrelated-backup.timer"
    assert status.last_run_at is not None
    assert datetime.fromisoformat(status.last_run_at).tzinfo is not None

    # Case 2: Non-list JSON, boolean/negative epoch us, and partial list-timers timeout
    for bad_json in (
        json.dumps({"unit": "nostromo-autopilot.timer", "next": 1797078300_000000}),
        "null",
        "42",
        json.dumps(
            [
                None,
                "noise",
                {"unit": "nostromo-autopilot.timer", "next": True, "last": -500},
            ]
        ),
    ):

        def bad_json_run(cmd: list[str], _payload: str = bad_json, **_kw: Any) -> Any:
            if "list-timers" in cmd:
                return _completed(stdout=_payload)
            if "nostromo-autopilot.timer" in cmd:
                return _completed(stdout="ActiveState=active\nSubState=waiting\n")
            if "nostromo-autopilot.service" in cmd:
                return _completed(stdout="ActiveState=inactive\nSubState=dead\n")
            raise AssertionError(cmd)

        monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", bad_json_run)
        s = collect_autopilot_status(settings)
        assert s.timer_active is True
        assert s.next_run_at is None
        assert s.last_run_at is None

    # Case 3: list-timers times out AFTER timer & service show succeeded -> preserves sweep_running
    def partial_timeout_run(cmd: list[str], **_kw: Any) -> Any:
        if "list-timers" in cmd:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=settings.subprocess_timeout)
        if "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=running\n")
        if "nostromo-autopilot.service" in cmd:
            return _completed(stdout="ActiveState=activating\nSubState=start\n")
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", partial_timeout_run)
    s_partial = collect_autopilot_status(settings)
    assert s_partial.timer_active is True
    assert s_partial.sweep_running is True

    # Case 4: trigger fails with empty stderr + stdout message, forwarding subprocess_timeout
    seen_timeouts: list[float] = []

    def start_stdout_error_run(cmd: list[str], **kwargs: Any) -> Any:
        seen_timeouts.append(kwargs.get("timeout"))
        if "start" in cmd:
            return _completed(
                stdout="Unit nostromo-autopilot.service is masked.",
                stderr="",
                returncode=1,
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=waiting\n")
        if "nostromo-autopilot.service" in cmd:
            return _completed(stdout="ActiveState=inactive\nSubState=dead\n")
        if "list-timers" in cmd:
            return _completed(stdout="[]")
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", start_stdout_error_run)
    client = TestClient(create_app(settings))
    r_trig = client.post("/api/autopilot/trigger")
    assert r_trig.status_code == 503
    assert "masked" in r_trig.json()["detail"]
    assert all(t == settings.subprocess_timeout for t in seen_timeouts)


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Notice Coexistence, Non-JSON 502/Network Errors & 202 Triggered Feedback
# ---------------------------------------------------------------------------


def test_godel_probe5_notice_coexistence_non_json_errors_and_202_triggered_timer(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Crew+Autopilot notice coexistence, non-JSON 502 & 202 Triggered timer."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
const currentAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};

let nextPostHandler = null;
const scheduledTimers = [];

function buildDashboard() {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: {
      status: "degraded",
      error: "Crew log directory degraded",
      active_projects: [],
      max_concurrent_crews: 2,
      runs: [],
    },
    autopilot: { ...currentAutopilot },
  };
}

async function fetchMock(url, opts = {}) {
  if (url.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboard(); } };
  }
  if (nextPostHandler) {
    const h = nextPostHandler;
    nextPostHandler = null;
    return await h(url, opts);
  }
  throw new Error(`Unexpected fetch: ${url}`);
}

const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, ms) {
    const entry = { id: scheduledTimers.length + 1, fn, ms, cleared: false };
    scheduledTimers.push(entry);
    return entry.id;
  },
  clearTimeout(id) {
    const entry = scheduledTimers.find((t) => t.id === id);
    if (entry) entry.cleared = true;
  },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const ovNotice = byId.get("overview-active-crews-notice");
  const bossNotice = byId.get("boss-active-crews-notice");
  const ovMeta = byId.get("overview-autopilot-meta");
  const bossMeta = byId.get("boss-autopilot-meta");
  const ovDot = byId.get("overview-autopilot-dot");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const refreshBtn = byId.get("refresh-btn");

  // 1. Initial degraded crew notice (role="status", non-danger)
  assert.strictEqual(ovNotice.classList.contains("hidden"), false);
  assert.strictEqual(ovNotice.classList.contains("alert-danger"), false);
  assert.strictEqual(ovNotice.getAttribute("role"), "status");
  assert.ok(ovNotice.textContent.includes("Crew log directory degraded"));

  // 2. Non-JSON 502 Bad Gateway error from POST /api/autopilot combines with crew notice
  nextPostHandler = async () => ({
    ok: false,
    status: 502,
    async json() { throw new SyntaxError("Unexpected token < in JSON"); },
  });
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();

  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovNotice.classList.contains("alert-danger"), true);
  assert.strictEqual(ovNotice.getAttribute("role"), "alert");
  assert.ok(ovNotice.textContent.includes("Crew log directory degraded"));
  assert.ok(ovNotice.textContent.includes("HTTP 502"));
  assert.strictEqual(bossNotice.textContent, ovNotice.textContent);

  // 3. Subsequent poll preserves combined error notice without clearing Autopilot error
  refreshBtn.click();
  await flush();
  assert.ok(ovNotice.textContent.includes("HTTP 502"));

  // 4. Network TypeError (same-realm as browser fetch) on Sweep Now updates error cleanly
  nextPostHandler = async () => {
    throw vm.runInContext('new TypeError("Failed to fetch")', ctx);
  };
  ovSweep.click();
  await flush();
  assert.ok(ovNotice.textContent.includes("Failed to fetch"));
  assert.strictEqual(ovSweep.disabled, false);

  // 5. 202 Accepted with sweep_running=false clears Autopilot error (preserving crew warning)
  //    and shows "Triggered" feedback until timeout elapses
  nextPostHandler = async () => ({
    ok: true,
    status: 202,
    async json() { return { ...currentAutopilot, sweep_running: false }; },
  });
  ovSweep.click();
  await flush();

  assert.strictEqual(ovNotice.classList.contains("alert-danger"), false);
  assert.strictEqual(ovNotice.getAttribute("role"), "status");
  assert.strictEqual(ovNotice.textContent, "Crew log directory degraded");
  assert.strictEqual(ovMeta.textContent, "Triggered");
  assert.strictEqual(bossMeta.textContent, "Triggered");
  assert.strictEqual(ovDot.classList.contains("is-sweeping"), true);

  // Fire the 4000ms Triggered feedback timer
  const feedbackTimer = scheduledTimers.find((t) => t.ms === 4000 && !t.cleared);
  assert.ok(feedbackTimer, "Expected 4000ms Triggered feedback timeout");
  feedbackTimer.fn();
  assert.match(ovMeta.textContent, /^Next \d{2}:\d{2}$/);
  assert.strictEqual(bossMeta.textContent, ovMeta.textContent);
  assert.strictEqual(ovDot.classList.contains("is-active"), true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_notice_and_202.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Notice/202 feedback probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 6 (Cycle 2): Mid-Mutation Concurrent /api/dashboard Poll Race
# ---------------------------------------------------------------------------


def test_godel_probe6_mid_mutation_dashboard_poll_does_not_clobber_autopilot_state(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6: /api/dashboard started WHILE POST is in flight must not revert state."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
let serverAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};

function buildDashboard(autopilotSnapshot) {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    autopilot: autopilotSnapshot,
  };
}

let holdNextPost = false;
let releaseHeldPost = null;
let holdNextDashboard = false;
let releaseHeldDashboard = null;

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    const snapshot = { ...serverAutopilot };
    if (holdNextDashboard) {
      holdNextDashboard = false;
      return new Promise((resolve) => {
        releaseHeldDashboard = () =>
          resolve({ ok: true, status: 200, async json() { return buildDashboard(snapshot); } });
      });
    }
    return { ok: true, status: 200, async json() { return buildDashboard(snapshot); } };
  }
  if (method === "POST" && url === "/api/autopilot") {
    const body = JSON.parse(opts.body);
    if (holdNextPost) {
      holdNextPost = false;
      return new Promise((resolve) => {
        releaseHeldPost = () => {
          serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
          const snap = { ...serverAutopilot };
          resolve({ ok: true, status: 200, async json() { return snap; } });
        };
      });
    }
    serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 200, async json() { return snap; } };
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    if (holdNextPost) {
      holdNextPost = false;
      return new Promise((resolve) => {
        releaseHeldPost = () => {
          serverAutopilot = { ...serverAutopilot, sweep_running: true };
          const snap = { ...serverAutopilot };
          resolve({ ok: true, status: 202, async json() { return snap; } });
        };
      });
    }
    serverAutopilot = { ...serverAutopilot, sweep_running: true };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 202, async json() { return snap; } };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
}

const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, _ms) { return setTimeout(fn, 10); },
  clearTimeout(id) { clearTimeout(id); },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const bossSwitch = byId.get("boss-autopilot-switch");
  const ovLabel = byId.get("overview-autopilot-label");
  const bossLabel = byId.get("boss-autopilot-label");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const bossSweep = byId.get("boss-autopilot-sweep-btn");
  const refreshBtn = byId.get("refresh-btn");

  // Scenario A: POST /api/autopilot (Pause) starts and is in flight ->
  // WHILE POST is in flight (server still has enabled=true), /api/dashboard poll starts ->
  // POST completes FIRST (UI -> Paused) ->
  // Concurrent /api/dashboard poll resolves AFTER POST -> UI MUST stay Paused!
  holdNextPost = true;
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.ok(releaseHeldPost, "Expected POST /api/autopilot to be in flight");

  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected mid-mutation /api/dashboard poll to be in flight");

  // POST completes first and updates authoritative state to Paused
  releaseHeldPost();
  releaseHeldPost = null;
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");

  // Mid-mutation dashboard poll (which captured pre-pause enabled=true) resolves last
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovSwitch.checked,
    false,
    "Mid-mutation /api/dashboard poll clobbered Overview switch from Paused back to Active!"
  );
  assert.strictEqual(
    bossSwitch.checked,
    false,
    "Mid-mutation /api/dashboard poll clobbered #boss switch from Paused back to Active!"
  );
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // Scenario B: Resume, then Sweep Now POST starts -> mid-mutation poll starts ->
  // Trigger POST completes (Sweeping) -> mid-mutation poll resolves (Active) -> MUST stay Sweeping!
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovSweep.disabled, false);

  holdNextPost = true;
  bossSweep.click();
  await flush();
  assert.ok(releaseHeldPost, "Expected POST /api/autopilot/trigger to be in flight");

  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected mid-trigger /api/dashboard poll to be in flight");

  releaseHeldPost();
  releaseHeldPost = null;
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);

  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();

  assert.strictEqual(
    ovLabel.textContent,
    "Autopilot · Sweeping",
    "Mid-trigger /api/dashboard poll clobbered Sweeping state back to Active!"
  );
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // Scenario C: Subsequent fresh poll (started AFTER mutation finished) MUST update state normally
  serverAutopilot = { ...serverAutopilot, sweep_running: false };
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");
  assert.strictEqual(ovSweep.disabled, false);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_mid_mutation_poll.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Mid-mutation poll race regression failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 7 (Cycle 2): Real OS Symlink Loop (ELOOP) Across All Endpoints
# ---------------------------------------------------------------------------


def test_godel_probe7_real_symlink_loop_state_dir_never_returns_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 7: Real Linux symlink loop (ELOOP) degrades cleanly across all endpoints."""
    loop_a = tmp_path / "ap-loop-a"
    loop_b = tmp_path / "ap-loop-b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)

    settings = _make_settings(tmp_path, autopilot_dir=loop_a)
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )
    _stub_non_autopilot_collectors(monkeypatch)

    client = TestClient(create_app(settings), raise_server_exceptions=False)

    r_get = client.get("/api/autopilot")
    assert r_get.status_code == 200, f"ELOOP crashed GET /api/autopilot: {r_get.status_code}"
    body = r_get.json()
    assert body["paused"] is False
    assert body["enabled"] is True
    assert body["pause_file"].endswith("/ap-loop-a/PAUSED")

    r_dash = client.get("/api/dashboard")
    assert r_dash.status_code == 200, f"ELOOP crashed GET /api/dashboard: {r_dash.status_code}"
    assert r_dash.json()["autopilot"]["pause_file"] == body["pause_file"]

    r_pause = client.post("/api/autopilot", json={"enabled": False})
    assert r_pause.status_code == 503, f"Expected 503 on ELOOP pause, got {r_pause.status_code}"

    r_resume = client.post("/api/autopilot", json={"enabled": True})
    assert r_resume.status_code == 503, f"Expected 503 on ELOOP resume, got {r_resume.status_code}"


# ---------------------------------------------------------------------------
# GÖDEL Probe 8 (Cycle 2): 409 Conflict Recovery + Env Whitespace/Tilde Edge Cases
# ---------------------------------------------------------------------------


def test_godel_probe8_env_whitespace_tilde_and_409_drift_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 8: Whitespace/tilde env parsing + 409 drift recovery via subsequent poll."""
    from nostromo_hq.config import DEFAULT_AUTOPILOT_STATE_DIR

    # 1. Whitespace-only env falls back to default; tilde + spaces expands cleanly
    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", "   \t  ")
    assert DashboardSettings.from_env().autopilot_state_dir == DEFAULT_AUTOPILOT_STATE_DIR

    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", "  ~/custom-autopilot-dir  ")
    expected_expanded = Path("~/custom-autopilot-dir").expanduser()
    assert DashboardSettings.from_env().autopilot_state_dir == expected_expanded

    # 2. UI 409 Conflict drift recovery: subsequent fresh poll updates state without stalling
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
let serverAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};

function buildDashboard() {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    autopilot: { ...serverAutopilot },
  };
}

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboard(); } };
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    serverAutopilot = { ...serverAutopilot, sweep_running: true };
    return {
      ok: false,
      status: 409,
      async json() { return { detail: "An Autopilot sweep is already running." }; },
    };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
}

const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, _ms) { return setTimeout(fn, 10); },
  clearTimeout(id) { clearTimeout(id); },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const ovLabel = byId.get("overview-autopilot-label");
  const bossLabel = byId.get("boss-autopilot-label");
  const ovNotice = byId.get("overview-active-crews-notice");
  const refreshBtn = byId.get("refresh-btn");

  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");
  assert.strictEqual(ovSweep.disabled, false);

  // Trigger returns 409 because sweep already started externally
  ovSweep.click();
  await flush();
  assert.ok(ovNotice.textContent.includes("already running"));

  // Next fresh dashboard poll must NOT be stalled by autopilotMutationSeq and must sync to Sweeping
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovSweep.disabled, true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_409_recovery.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"409 drift recovery probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 9 (Cycle 3): Timestamp/JSON Paradoxes, Service Timeout & 422s
# ---------------------------------------------------------------------------


def test_godel_probe9_timestamp_and_systemd_boundary_paradoxes_and_strict_422(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 9: Boolean/overflow epochs, mid-flight service timeout, & non-mutating 422s."""
    settings = _make_settings(tmp_path)

    # Case 1: list-timers emits JSON booleans (True is int in Python!), overflow, etc.
    # Must NOT treat True as 1us (1970) or raise OverflowError; fall back to show timestamps.
    def boolean_and_overflow_json_run(cmd: list[str], **_kw: Any) -> Any:
        if "list-timers" in cmd:
            return _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "nostromo-autopilot.timer",
                            "next": True,
                            "last": 10**30,
                        }
                    ]
                )
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(
                stdout=(
                    "ActiveState=active\n"
                    "SubState=waiting\n"
                    "LastTriggerUSec=n/a\n"
                    "NextElapseUSecRealtime=Sat 2026-12-12 13:12:40 UTC\n"
                )
            )
        return _completed(
            stdout=(
                "ActiveState=inactive\n"
                "SubState=dead\n"
                "ExecMainStartTimestamp=Sat 2026-12-12 12:30:00 +05:30\n"
            )
        )

    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run", boolean_and_overflow_json_run
    )
    status_1 = collect_autopilot_status(settings)
    assert status_1.timer_active is True
    assert status_1.sweep_running is False
    assert status_1.next_run_at is not None
    assert datetime.fromisoformat(status_1.next_run_at).year == 2026
    assert status_1.last_run_at is not None
    assert datetime.fromisoformat(status_1.last_run_at).year == 2026

    # Case 2: Pathological @-epoch strings (@nan, @1e30, @-42) and negative/string JSON epochs
    def pathological_ts_run(cmd: list[str], **_kw: Any) -> Any:
        if "list-timers" in cmd:
            return _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "nostromo-autopilot.timer",
                            "next": -5_000_000,
                            "last": "1797077560000000",
                        }
                    ]
                )
            )
        if "nostromo-autopilot.timer" in cmd:
            return _completed(
                stdout=(
                    "ActiveState=active\n"
                    "SubState=waiting\n"
                    "LastTriggerUSec=@nan\n"
                    "NextElapseUSecRealtime=@1e30\n"
                )
            )
        return _completed(
            stdout=("ActiveState=failed\nSubState=failed\nExecMainStartTimestamp=@-42\n")
        )

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", pathological_ts_run)
    status_2 = collect_autopilot_status(settings)
    assert status_2.timer_active is True
    assert status_2.sweep_running is False
    assert status_2.next_run_at is None
    assert status_2.last_run_at is None

    # Case 3: Mid-flight TimeoutExpired on 2nd subprocess call (service show) after timer succeeded
    def midflight_service_timeout_run(cmd: list[str], **_kw: Any) -> Any:
        if "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=waiting\n")
        if "nostromo-autopilot.service" in cmd:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=settings.subprocess_timeout)
        raise AssertionError("Should not invoke list-timers after service show timed out")

    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run", midflight_service_timeout_run
    )
    status_3 = collect_autopilot_status(settings)
    assert status_3.timer_active is False
    assert status_3.sweep_running is False
    assert status_3.next_run_at is None
    assert status_3.last_run_at is None

    # Case 4: Malformed / strict-bool-violating payloads to POST /api/autopilot return 422
    # and NEVER create or delete the PAUSED file on disk.
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )
    client = TestClient(create_app(settings))
    pause_file = settings.autopilot_state_dir / "PAUSED"
    assert not pause_file.exists()

    bad_payloads: list[Any] = [
        {},
        {"enabled": None},
        {"enabled": 0},
        {"enabled": 1},
        {"enabled": "false"},
        {"enabled": "true"},
        {"enabled": False, "unexpected": True},
        [],
    ]
    for bad in bad_payloads:
        resp = client.post("/api/autopilot", json=bad)
        assert resp.status_code == 422, f"Payload {bad!r} expected 422, got {resp.status_code}"
        assert not pause_file.exists(), f"422 payload {bad!r} mutated PAUSED sentinel!"


# ---------------------------------------------------------------------------
# GÖDEL Probe 10 (Cycle 3): Failed POST + Mid-Mutation Poll & Rapid Chain + Triggered Timer Cancel
# ---------------------------------------------------------------------------


def test_godel_probe10_failed_post_mid_mutation_poll_and_triggered_timer_cancellation(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 10: Failed POST + mid-mutation poll preserves error & cancels Triggered timer."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = (
        _DOM_HARNESS_PREAMBLE
        + r"""
let serverAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};
let dashboardCrewRuns = [];

function buildDashboard(autopilotSnapshot, crewRuns) {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: crewRuns },
    autopilot: autopilotSnapshot,
  };
}

let holdNextPost = false;
let failNextPost = false;
let releaseHeldPost = null;
let holdNextDashboard = false;
let releaseHeldDashboard = null;
let nextTriggerReturnsSweeping = false;

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  if (url.startsWith("/api/dashboard")) {
    const snap = { ...serverAutopilot };
    const crewSnap = [...dashboardCrewRuns];
    if (holdNextDashboard) {
      holdNextDashboard = false;
      return new Promise((resolve) => {
        releaseHeldDashboard = () =>
          resolve({
            ok: true,
            status: 200,
            async json() { return buildDashboard(snap, crewSnap); },
          });
      });
    }
    return { ok: true, status: 200, async json() { return buildDashboard(snap, crewSnap); } };
  }
  if (method === "POST" && url === "/api/autopilot") {
    const body = JSON.parse(opts.body);
    const shouldFail = failNextPost;
    failNextPost = false;
    const respond = () => {
      if (shouldFail) {
        return {
          ok: false,
          status: 503,
          async json() { return { detail: "Disk read-only while writing PAUSED" }; },
        };
      }
      serverAutopilot = { ...serverAutopilot, enabled: body.enabled, paused: !body.enabled };
      const snap = { ...serverAutopilot };
      return { ok: true, status: 200, async json() { return snap; } };
    };
    if (holdNextPost) {
      holdNextPost = false;
      return new Promise((resolve) => {
        releaseHeldPost = () => resolve(respond());
      });
    }
    return respond();
  }
  if (method === "POST" && url === "/api/autopilot/trigger") {
    serverAutopilot = { ...serverAutopilot, sweep_running: nextTriggerReturnsSweeping };
    const snap = { ...serverAutopilot };
    return { ok: true, status: 202, async json() { return snap; } };
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
}

let pendingTimers = new Map();
let nextTimerId = 1;
const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, _ms) {
    const id = nextTimerId++;
    pendingTimers.set(id, fn);
    return id;
  },
  clearTimeout(id) {
    pendingTimers.delete(id);
  },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(js, ctx, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const bossSwitch = byId.get("boss-autopilot-switch");
  const ovLabel = byId.get("overview-autopilot-label");
  const ovMeta = byId.get("overview-autopilot-meta");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const ovNotice = byId.get("overview-active-crews-notice");
  const bossNotice = byId.get("boss-active-crews-notice");
  const ovBadge = byId.get("overview-active-crews-badge");
  const refreshBtn = byId.get("refresh-btn");

  // Scenario A: Failing POST + mid-mutation poll capturing drifted autopilot + active crew
  holdNextPost = true;
  failNextPost = true;
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.ok(releaseHeldPost, "Expected failing POST to be in flight");

  // While POST is in flight, server drifts externally (paused=true) and a crew becomes active
  serverAutopilot = { ...serverAutopilot, enabled: false, paused: true };
  dashboardCrewRuns = [
    {
      ticket_key: "TKT-0039",
      project: "nostromo-hq",
      status: "running",
      crew_id: "Crew 1",
      started_at: "2026-12-12T13:19:00+01:00",
    },
  ];
  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected mid-mutation poll to be in flight");

  // Failing POST completes -> UI reverts to Active, displays 503 error notice
  releaseHeldPost();
  releaseHeldPost = null;
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(bossSwitch.checked, true);
  assert.ok(ovNotice.textContent.includes("Disk read-only"));
  assert.ok(bossNotice.textContent.includes("Disk read-only"));

  // Mid-mutation poll now resolves -> autopilot snapshot MUST be discarded,
  // crew panel MUST still update to 1/2 Active, and error notice MUST survive!
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();
  assert.strictEqual(
    ovSwitch.checked,
    true,
    "Mid-mutation poll after failed POST clobbered reverted switch state!"
  );
  assert.strictEqual(ovBadge.textContent, "1 / 2 Active");
  assert.ok(ovNotice.textContent.includes("Disk read-only"));
  assert.ok(bossNotice.textContent.includes("Disk read-only"));

  // Next fresh poll (started AFTER mutation finished) MUST sync to authoritative server state
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");

  // Scenario B: Slow pre-mutation poll across a rapid Resume -> Pause -> Resume chain
  holdNextDashboard = true;
  refreshBtn.click();
  await flush();
  assert.ok(releaseHeldDashboard, "Expected slow pre-chain poll in flight");

  // Resume -> Pause -> Resume rapidly
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  await flush();
  ovSwitch.checked = true;
  ovSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");

  // Pre-chain slow poll (captured Paused) resolves last -> must NOT revert Active
  releaseHeldDashboard();
  releaseHeldDashboard = null;
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");

  // Scenario C: 202 "Triggered" feedback timer cancels when fresh poll sees sweep_running=true
  nextTriggerReturnsSweeping = false;
  pendingTimers.clear();
  ovSweep.click();
  await flush();
  assert.strictEqual(ovMeta.textContent, "Triggered");
  assert.strictEqual(pendingTimers.size, 1, "Expected 4s Triggered feedback timer to be armed");

  serverAutopilot = { ...serverAutopilot, sweep_running: true };
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(
    pendingTimers.size,
    0,
    "Expected Triggered timer to be cancelled once sweep_running=true arrived"
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    harness_path = tmp_path / "test_godel_failed_post_and_timers.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Failed-POST/timer probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 11 (Cycle 3): End-to-End HTML/JS/CSS Contract Parity & Host State Isolation
# ---------------------------------------------------------------------------


def test_godel_probe11_e2e_contract_parity_no_cache_and_zero_host_state_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 11: Live HTTP asset parity, HTML/JS ID wiring, dashboard parity, & isolation."""
    from nostromo_hq.config import DEFAULT_AUTOPILOT_STATE_DIR

    real_host_pause = DEFAULT_AUTOPILOT_STATE_DIR / "PAUSED"
    existed_before = real_host_pause.exists()
    mtime_before = real_host_pause.stat().st_mtime_ns if existed_before else None

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda cmd, **_kw: (
            _completed(
                stdout=json.dumps(
                    [
                        {
                            "unit": "nostromo-autopilot.timer",
                            "next": 1797080400000000,
                            "last": 1797079800000000,
                        }
                    ]
                )
            )
            if "list-timers" in cmd
            else _completed(stdout="ActiveState=active\nSubState=waiting\n")
            if "nostromo-autopilot.timer" in cmd
            else _completed(stdout="ActiveState=inactive\nSubState=dead\n")
        ),
    )
    _stub_non_autopilot_collectors(monkeypatch)

    client = TestClient(create_app(settings))

    # 1. Cache-Control: no-cache + content-hash asset parity over real HTTP routes
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert r_index.headers.get("cache-control") == "no-cache"
    html = r_index.text
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None
    assert js_match is not None

    r_css = client.get(css_match.group(0))
    r_css_raw = client.get("/static/styles.css")
    assert r_css.status_code == 200
    assert r_css.headers.get("cache-control") == "no-cache"
    assert r_css_raw.headers.get("cache-control") == "no-cache"
    assert r_css.content == r_css_raw.content
    assert css_match.group(1) == hashlib.sha256(r_css_raw.content).hexdigest()[:8]
    assert r_css.text.count("{") == r_css.text.count("}")

    r_js = client.get(js_match.group(0))
    r_js_raw = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert r_js.headers.get("cache-control") == "no-cache"
    assert r_js_raw.headers.get("cache-control") == "no-cache"
    assert r_js.content == r_js_raw.content
    assert js_match.group(1) == hashlib.sha256(r_js_raw.content).hexdigest()[:8]
    js_text = r_js.text

    # 2. Every Autopilot element ID referenced via getElementById in app.js exists in index.html
    referenced_ids = set(
        re.findall(r'getElementById\("((?:overview|boss)-autopilot-[a-z0-9-]+)"\)', js_text)
    )
    assert len(referenced_ids) == 16, f"Expected 16 Autopilot DOM IDs, found {len(referenced_ids)}"
    for elem_id in sorted(referenced_ids):
        assert f'id="{elem_id}"' in html, f"app.js references #{elem_id} missing from index.html"

    # Zero native title= in HTML and zero unsafe DOM sinks in JS
    assert re.search(r"\btitle=", html) is None
    unsafe_sink_re = r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b"
    assert re.search(unsafe_sink_re, js_text) is None

    # 3. GET /api/autopilot and GET /api/dashboard.autopilot return identical payloads
    # and preserve all legacy top-level keys
    ap_body = client.get("/api/autopilot").json()
    dash_body = client.get("/api/dashboard").json()
    expected_top_keys = {
        "generated_at",
        "git_commit",
        "metrics",
        "workspaces",
        "telemetry",
        "workloads",
        "agents",
        "tickets",
        "crew",
        "autopilot",
    }
    assert expected_top_keys.issubset(dash_body.keys())
    assert dash_body["autopilot"] == ap_body

    # 4. Pause/resume via API using tmp_path settings must never touch host PAUSED sentinel
    assert client.post("/api/autopilot", json={"enabled": False}).status_code == 200
    assert client.post("/api/autopilot", json={"enabled": True}).status_code == 200
    assert real_host_pause.exists() == existed_before
    if existed_before:
        assert real_host_pause.stat().st_mtime_ns == mtime_before
