"""QA GÖDEL Check Cycle 3 adversarial regression tests for TKT-0112 Security Harden Loop."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

AUDIT_TWO_HIGH_V1 = """# Security Audit Report — `demo-app`

#### [HIGH] Hardcoded Admin Bypass
- **Location:** `src/auth.py:12`
- **Category:** CWE-287

#### [HIGH] Unvalidated Redirect
- **Location:** `src/views.py:44`
- **Category:** CWE-601
"""

AUDIT_TWO_HIGH_V2 = """# Security Audit Report — `demo-app`

#### [HIGH] Hardcoded Admin Bypass
- **Location:** `src/auth.py:12`
- **Category:** CWE-287

#### [HIGH] SQL Injection in Search
- **Location:** `src/search.py:88`
- **Category:** CWE-89
"""

AUDIT_CLEAN = """# Security Audit Report — `demo-app`

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for match in sorted(cache_root.rglob("playwright/driver/node")):
            if match.is_file() and os.access(match, os.X_OK):
                return str(match)
    return None


def _wait_done(
    mgr: SecurityAuditLoopManager, project_name: str, *, timeout: float = 4.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = mgr.get_status(project_name)
        if not st["running"]:
            return st
        time.sleep(0.01)
    raise AssertionError(f"Loop did not finish within {timeout}s: {mgr.get_status(project_name)}")


def _make_settings(tmp_path: Path, *projects: str) -> DashboardSettings:
    workspace = tmp_path / "workspace"
    for name in projects:
        (workspace / name).mkdir(parents=True, exist_ok=True)
    return DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
    )


def test_godel_c3_failure_modes_and_progress_invariants(tmp_path: Path) -> None:
    """GÖDEL Probe 9 (Cycle 3): Audit failures, empty dispatch, max_rounds=1, and non-stall."""
    settings = _make_settings(
        tmp_path,
        "fail-exit",
        "fail-missing",
        "fail-empty-dispatch",
        "same-count-progress",
        "cap-one",
        "no-stall-guard",
    )

    # 1. Non-zero audit exit code with oversized error output -> failed cleanly, error capped <=240
    mgr_exit = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (2, "E" * 400),
        poll_interval_sec=0.005,
    )
    mgr_exit.start_loop("fail-exit", target_severity="high", max_rounds=3)
    st_exit = _wait_done(mgr_exit, "fail-exit")
    assert st_exit["phase"] == "failed"
    assert st_exit["running"] is False
    assert st_exit["active_ticket_keys"] == []
    assert st_exit["last_error"] == "E" * 240
    assert st_exit["friction_summary"] == "E" * 240
    assert mgr_exit.list_active_runs() == []

    # 2. Audit exits 0 but fails to write SECURITY_AUDIT.md -> failed cleanly, never stuck running
    mgr_missing = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (0, ""),
        poll_interval_sec=0.005,
    )
    mgr_missing.start_loop("fail-missing", target_severity="medium", max_rounds=2)
    st_missing = _wait_done(mgr_missing, "fail-missing")
    assert st_missing["phase"] == "failed"
    assert st_missing["running"] is False
    assert "SECURITY_AUDIT.md" in (st_missing["last_error"] or "")

    # 3. Fix dispatcher returns empty ticket list -> failed cleanly (never hangs in waiting_crews)
    def write_v1(_p: str, project_dir: Path, _r: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "SECURITY_AUDIT.md").write_text(AUDIT_TWO_HIGH_V1, encoding="utf-8")
        return 0, ""

    mgr_empty = SecurityAuditLoopManager(
        settings,
        audit_runner=write_v1,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": [], "items": []},
        poll_interval_sec=0.005,
    )
    mgr_empty.start_loop("fail-empty-dispatch", target_severity="high", max_rounds=3)
    st_empty = _wait_done(mgr_empty, "fail-empty-dispatch")
    assert st_empty["phase"] == "failed"
    assert st_empty["running"] is False
    assert "no remediation tickets" in (st_empty["friction_summary"] or "").lower()

    # 4. Same count (2 -> 2) with DIFFERENT finding IDs must NOT falsely stall; converges clean
    poll_calls = 0

    def audit_progress(_p: str, project_dir: Path, round_num: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        content = (
            AUDIT_TWO_HIGH_V1
            if round_num == 1
            else AUDIT_TWO_HIGH_V2
            if round_num == 2
            else AUDIT_CLEAN
        )
        (board / "SECURITY_AUDIT.md").write_text(content, encoding="utf-8")
        return 0, ""

    def poll_gradual(_p: str, keys: list[str]) -> dict[str, str]:
        nonlocal poll_calls
        poll_calls += 1
        # Mixed-case ticket keys, progressive completion
        if poll_calls % 2 == 1 and len(keys) >= 2:
            return {keys[0].lower(): "done", keys[1].upper(): "in_progress"}
        return {k.lower(): "done" for k in keys}

    mgr_prog = SecurityAuditLoopManager(
        settings,
        audit_runner=audit_progress,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["tkt-101", "TKT-102"]},
        ticket_poller=poll_gradual,
        poll_interval_sec=0.005,
    )
    mgr_prog.start_loop("same-count-progress", target_severity="high", max_rounds=3)
    st_prog = _wait_done(mgr_prog, "same-count-progress")
    assert st_prog["phase"] == "clean"
    assert [h["matching_count"] for h in st_prog["history"]] == [2, 2, 0]

    # 5. max_rounds=1 with findings remaining -> max_rounds_reached with ZERO fix dispatches
    fix_dispatches = 0

    def count_dispatch(_p: str, _s: str, _ids: list[str]) -> dict[str, Any]:
        nonlocal fix_dispatches
        fix_dispatches += 1
        return {"ticket_keys": ["TKT-999"]}

    mgr_cap1 = SecurityAuditLoopManager(
        settings,
        audit_runner=write_v1,
        fix_dispatcher=count_dispatch,
        poll_interval_sec=0.005,
    )
    mgr_cap1.start_loop("cap-one", target_severity="high", max_rounds=1)
    st_cap1 = _wait_done(mgr_cap1, "cap-one")
    assert st_cap1["phase"] == "max_rounds_reached"
    assert fix_dispatches == 0
    assert "max 1 round" in (st_cap1["friction_summary"] or "")

    # 6. stop_on_no_progress=False allows repeated identical finding sets until max_rounds_reached
    dispatches_no_guard = 0

    def count_no_guard(_p: str, _s: str, _ids: list[str]) -> dict[str, Any]:
        nonlocal dispatches_no_guard
        dispatches_no_guard += 1
        return {"ticket_keys": [f"TKT-20{dispatches_no_guard}"]}

    mgr_no_guard = SecurityAuditLoopManager(
        settings,
        audit_runner=write_v1,
        fix_dispatcher=count_no_guard,
        ticket_poller=lambda _p, keys: {k: "blocked" for k in keys},
        poll_interval_sec=0.005,
    )
    mgr_no_guard.start_loop(
        "no-stall-guard",
        target_severity="high",
        max_rounds=3,
        stop_on_no_progress=False,
    )
    st_ng = _wait_done(mgr_no_guard, "no-stall-guard")
    assert st_ng["phase"] == "max_rounds_reached"
    assert len(st_ng["history"]) == 3
    assert dispatches_no_guard == 2


def test_godel_c3_api_fuzzing_and_live_standalone_visibility(tmp_path: Path) -> None:
    """GÖDEL Probe 10 (Cycle 3): Strict JSON type-confusion rejection + live endpoint wiring."""
    settings = _make_settings(tmp_path, "demo-app")
    app = create_app(settings=settings)

    started = threading.Event()
    release = threading.Event()

    def blocked_audit(_p: str, project_dir: Path, _r: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "SECURITY_AUDIT.md").write_text(AUDIT_CLEAN, encoding="utf-8")
        started.set()
        release.wait(timeout=3.0)
        return 0, ""

    app.state.security_audit_loop_manager._audit_runner = blocked_audit
    app.state.security_audit_loop_manager._poll_interval_sec = 0.005

    with TestClient(app) as client:
        try:
            # 1. Idempotent stop on idle project leaves phase="idle" (does not fabricate stopped)
            r_idle_stop = client.post("/api/projects/demo-app/security-audit/loop/stop")
            assert r_idle_stop.status_code == 200
            assert r_idle_stop.json()["phase"] == "idle"
            assert r_idle_stop.json()["running"] is False

            # 2. Strict type-confusion & malformed payload fuzzing
            bad_payloads: list[Any] = [
                {"max_rounds": True},
                {"max_rounds": False},
                {"max_rounds": 3.0},
                {"max_rounds": "3"},
                {"max_rounds": 0},
                {"max_rounds": 6},
                {"max_rounds": -2},
                {"target_severity": ""},
                {"target_severity": "info"},
                {"target_severity": "critical"},
                {"target_severity": ["high"]},
                {"target_severity": 42},
                {"stop_on_no_progress": "false"},
                {"stop_on_no_progress": 0},
                {"stop_on_no_progress": []},
                [],
                "medium",
                123,
            ]
            for payload in bad_payloads:
                resp = client.post("/api/projects/demo-app/security-audit/loop", json=payload)
                assert resp.status_code == 400, f"Expected 400 for payload {payload!r}, got {resp}"

            raw_null = client.post(
                "/api/projects/demo-app/security-audit/loop",
                content=b"null",
                headers={"Content-Type": "application/json"},
            )
            assert raw_null.status_code == 400

            raw_bad = client.post(
                "/api/projects/demo-app/security-audit/loop",
                content=b"{not-valid-json",
                headers={"Content-Type": "application/json"},
            )
            assert raw_bad.status_code == 400

            # 3. Whitespace-only body defaults cleanly and surfaces in /api/crew & /api/timeline
            r_start = client.post(
                "/api/projects/demo-app/security-audit/loop",
                content=b"   ",
                headers={"Content-Type": "application/json"},
            )
            assert r_start.status_code == 200
            assert started.wait(timeout=2.0)

            crew_resp = client.get("/api/crew")
            assert crew_resp.status_code == 200
            standalone = crew_resp.json().get("standalone_runs") or []
            loop_runs = [r for r in standalone if r["run_id"] == "security-harden-loop:demo-app"]
            assert len(loop_runs) == 1
            assert loop_runs[0]["agent_label"] == "Security Harden Loop"
            assert "Cycle 1/3" in (loop_runs[0]["summary"] or "")

            timeline_resp = client.get("/api/timeline?hours=1")
            assert timeline_resp.status_code == 200
            lanes = timeline_resp.json().get("lanes") or []
            standalone_lanes = [lane for lane in lanes if lane.get("crew_id") == "Standalone"]
            assert len(standalone_lanes) == 1
            live_spans = [
                sp
                for sp in (standalone_lanes[0].get("spans") or [])
                if sp.get("project") == "demo-app"
                and sp.get("stage") == "SECURITY-AUDIT"
                and sp.get("is_live") is True
            ]
            assert len(live_spans) == 1

            # 4. Stop clears live standalone_runs cleanly and second stop is idempotent
            r_stop1 = client.post("/api/projects/demo-app/security-audit/loop/stop")
            assert r_stop1.status_code == 200
            assert r_stop1.json()["phase"] == "stopped"
            assert r_stop1.json()["running"] is False

            r_stop2 = client.post("/api/projects/demo-app/security-audit/loop/stop")
            assert r_stop2.status_code == 200
            assert r_stop2.json()["phase"] == "stopped"

            crew_after = client.get("/api/crew").json().get("standalone_runs") or []
            assert not any(r["run_id"] == "security-harden-loop:demo-app" for r in crew_after)
            lanes_after = client.get("/api/timeline?hours=1").json().get("lanes") or []
            live_after = [
                sp
                for lane in lanes_after
                if lane.get("crew_id") == "Standalone"
                for sp in (lane.get("spans") or [])
                if sp.get("project") == "demo-app" and sp.get("is_live") is True
            ]
            assert live_after == []
        finally:
            release.set()
            app.state.security_audit_loop_manager.shutdown()


def test_godel_c3_frontend_inflight_error_close_reopen_and_ticket_jump() -> None:
    """GÖDEL Probe 11 (Cycle 3): Stress-test Cycle 3 busyAction fix across error/close/switch."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_loop_js_path = STATIC_DIR / "js" / "audit-loop-shared.js"
    loop_js_path = STATIC_DIR / "js" / "security-audit-loop.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");

class ClassList {
  constructor(initial = "") {
    this._set = new Set(String(initial).split(/\s+/).filter(Boolean));
  }
  add(...xs) { xs.forEach((x) => x && this._set.add(x)); }
  remove(...xs) { xs.forEach((x) => this._set.delete(x)); }
  toggle(x, force) {
    const on = force === undefined ? !this._set.has(x) : Boolean(force);
    if (on) this._set.add(x); else this._set.delete(x);
    return on;
  }
  contains(x) { return this._set.has(x); }
}

class Elem {
  constructor(tag, className = "", text = "") {
    this.tagName = tag.toUpperCase();
    this.classList = new ClassList(className);
    this.textContent = text;
    this.attrs = Object.create(null);
    this.children = [];
    this.listeners = Object.create(null);
    this.disabled = false;
    this.type = "";
  }
  get className() { return Array.from(this.classList._set).join(" "); }
  set className(val) { this.classList = new ClassList(val); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  appendChild(child) { this.children.push(child); return child; }
  addEventListener(evt, fn) { (this.listeners[evt] ||= []).push(fn); }
  click() { (this.listeners.click || []).forEach((fn) => fn()); }
  querySelectorAll(sel) {
    const m = /^\[([a-z0-9-]+)\]$/.exec(sel);
    if (!m) return [];
    const attr = m[1];
    const out = [];
    const walk = (node) => {
      for (const c of node.children) {
        if (Object.prototype.hasOwnProperty.call(c.attrs, attr)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function buildStrip(surface) {
  const root = new Elem("div", "sec-loop-strip");
  root.setAttribute("data-sec-loop-surface", surface);
  const badge = new Elem("span", "sec-loop-phase-badge is-idle", "Idle");
  badge.setAttribute("data-sec-loop-badge", "");
  root.appendChild(badge);
  const toggle = new Elem("button", "btn-accent sec-loop-toggle-btn", "Start Harden Loop");
  toggle.setAttribute("data-sec-loop-toggle", "");
  root.appendChild(toggle);
  const subrow = new Elem("div", "sec-loop-subrow hidden");
  subrow.setAttribute("data-sec-loop-subrow", "");
  const tickets = new Elem("div", "sec-loop-tickets hidden");
  tickets.setAttribute("data-sec-loop-tickets", "");
  const friction = new Elem("div", "sec-loop-friction hidden");
  friction.setAttribute("data-sec-loop-friction", "");
  subrow.appendChild(tickets);
  subrow.appendChild(friction);
  root.appendChild(subrow);
  return { root, badge, toggle, subrow, tickets, friction };
}

const projectStrip = buildStrip("project");
const auditStrip = buildStrip("audit");
const activeTimers = new Map();
let nextTimerId = 1;
const pendingFetches = [];
const navLog = [];

const sandbox = {
  els: { projectModalSecLoopStrip: projectStrip.root, secAuditLoopStrip: auditStrip.root },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  secAuditUi: { modalOpen: false, project: null },
  window: {
    setInterval(fn, _ms) {
      const id = nextTimerId++;
      activeTimers.set(id, fn);
      return id;
    },
    clearInterval(id) { activeTimers.delete(id); },
  },
  el(tag, cls, text) { return new Elem(tag, cls, text); },
  clearNode(node) { node.children = []; node.textContent = ""; },
  replaceNodeChildren(node, ...kids) { node.children = kids; },
  setCustomTooltip(node, tip) { node.setAttribute("data-tooltip", tip); },
  closeSecurityAuditModal(opts) {
    sandbox.secAuditUi.modalOpen = false;
    navLog.push(["closeAudit", opts]);
  },
  closeProjectOverviewModal(opts) {
    sandbox.state.projectModalOpen = false;
    navLog.push(["closeProject", opts]);
  },
  setActiveTab(tab) { navLog.push(["tab", tab]); },
  navigateToTicketKey(key) { navLog.push(["ticket", key]); },
  fetch(url, opts) {
    return new Promise((resolve, reject) => {
      pendingFetches.push({ url, opts, resolve, reject });
    });
  },
};

vm.createContext(sandbox);
vm.runInContext(
  src + `
  this.__api = {
    secLoopUi,
    loadProjectSecurityAuditLoop,
    teardownSecurityAuditLoopIfClosed,
    toggleSecurityAuditLoop,
    applySecurityAuditLoopData,
  };`,
  sandbox
);
const api = sandbox.__api;

async function main() {
  // Scenario A: In-flight Start + same-project Audit open + HTTP 409 must unlock & show error
  api.secLoopUi.project = "proj-a";
  api.secLoopUi.loopData = {
    project: "proj-a", running: false, round: 0, max_rounds: 3, phase: "idle",
    target_severity: "medium", history: [], active_ticket_keys: [],
  };
  const pStart409 = api.toggleSecurityAuditLoop("project");
  sandbox.secAuditUi.modalOpen = true;
  sandbox.secAuditUi.project = "proj-a";
  api.loadProjectSecurityAuditLoop("proj-a");
  assert.strictEqual(pendingFetches.length, 1, "Same-project open must not fire conflicting GET");
  assert.strictEqual(auditStrip.toggle.textContent, "Starting…");
  assert.strictEqual(auditStrip.toggle.disabled, true);

  pendingFetches.shift().resolve({
    ok: false,
    status: 409,
    async json() { return { detail: "Standalone audit already running." }; },
  });
  await pStart409;
  assert.strictEqual(api.secLoopUi.busyAction, null);
  assert.strictEqual(auditStrip.toggle.disabled, false);
  assert.strictEqual(projectStrip.toggle.disabled, false);
  assert.strictEqual(auditStrip.friction.textContent, "Standalone audit already running.");
  assert.ok(auditStrip.friction.classList.contains("is-danger"));
  assert.strictEqual(activeTimers.size, 0);

  // Scenario B: Close BOTH modals mid-POST, reopen same project -> stale POST must be discarded
  const pStale = api.toggleSecurityAuditLoop("project");
  const staleReq = pendingFetches.shift();
  sandbox.secAuditUi.modalOpen = false;
  sandbox.state.projectModalOpen = false;
  api.teardownSecurityAuditLoopIfClosed();
  assert.strictEqual(api.secLoopUi.busyAction, null);

  sandbox.state.projectModalOpen = true;
  sandbox.state.projectModalProject = "proj-a";
  api.loadProjectSecurityAuditLoop("proj-a");
  const freshGet = pendingFetches.shift();

  // Resolve stale POST with running=true FIRST, then fresh GET with idle
  staleReq.resolve({
    ok: true,
    status: 200,
    async json() {
      return {
        project: "proj-a", running: true, round: 1, max_rounds: 3, phase: "auditing",
        target_severity: "medium", history: [], active_ticket_keys: [],
      };
    },
  });
  await pStale;
  freshGet.resolve({
    ok: true,
    status: 200,
    async json() {
      return {
        project: "proj-a", running: false, round: 0, max_rounds: 3, phase: "idle",
        target_severity: "medium", history: [], active_ticket_keys: [],
      };
    },
  });
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(api.secLoopUi.loopData.phase, "idle");
  assert.strictEqual(activeTimers.size, 0);

  // Scenario C: In-flight Start on proj-a -> switch directly to proj-b -> proj-a late POST ignored
  const pProjA = api.toggleSecurityAuditLoop("project");
  const reqProjA = pendingFetches.shift();
  sandbox.state.projectModalProject = "proj-b";
  api.loadProjectSecurityAuditLoop("proj-b");
  assert.strictEqual(api.secLoopUi.project, "proj-b");
  assert.strictEqual(api.secLoopUi.busyAction, null);
  const reqProjB = pendingFetches.shift();

  reqProjA.resolve({
    ok: true,
    status: 200,
    async json() {
      return {
        project: "proj-a", running: true, round: 1, max_rounds: 3, phase: "auditing",
        target_severity: "medium", history: [], active_ticket_keys: [],
      };
    },
  });
  await pProjA;
  reqProjB.resolve({
    ok: true,
    status: 200,
    async json() {
      return {
        project: "proj-b", running: true, round: 1, max_rounds: 3, phase: "waiting_crews",
        target_severity: "high", history: [], active_ticket_keys: ["TKT-0112"],
      };
    },
  });
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(api.secLoopUi.project, "proj-b");
  assert.strictEqual(api.secLoopUi.loopData.project, "proj-b");
  assert.strictEqual(api.secLoopUi.loopData.phase, "waiting_crews");

  // Scenario D: Clicking active ticket jump chip closes modals and navigates to Boss tab
  sandbox.secAuditUi.modalOpen = true;
  sandbox.secAuditUi.project = "proj-b";
  const ticketBtns = projectStrip.tickets.children.filter((c) => c.tagName === "BUTTON");
  assert.strictEqual(ticketBtns.length, 1);
  assert.strictEqual(ticketBtns[0].textContent, "TKT-0112 ↗");
  ticketBtns[0].click();
  assert.strictEqual(
    JSON.stringify(navLog),
    JSON.stringify([
      ["closeAudit", { restoreFocus: false }],
      ["closeProject", { restoreFocus: false }],
      ["tab", "boss"],
      ["ticket", "TKT-0112"],
    ])
  );
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_loop_js_path), str(loop_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Cycle 3 frontend adversarial probe failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
