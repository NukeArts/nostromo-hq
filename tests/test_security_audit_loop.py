"""Deterministic tests for the autonomous Security Audit <-> Fix feedback loop (TKT-0112)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.security_audit import SecurityAuditError
from nostromo_hq.collectors.security_audit_loop import (
    SecurityAuditLoopManager,
    merge_standalone_runs,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

AUDIT_2_MED_PLUS = """# Security Audit Report — `demo-app`

#### [HIGH] Missing Auth on Admin Endpoint
- **Location:** `src/api.py:40`
- **Category:** CWE-306

#### [MEDIUM] Missing Security Headers
- **Location:** `src/api.py:10`
- **Category:** CWE-693

#### [LOW] Verbose Server Banner
- **Location:** `src/api.py:5`
- **Category:** CWE-200

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""

AUDIT_1_MED_PLUS = """# Security Audit Report — `demo-app`

#### [MEDIUM] Missing Security Headers
- **Location:** `src/api.py:10`
- **Category:** CWE-693

#### [LOW] Verbose Server Banner
- **Location:** `src/api.py:5`
- **Category:** CWE-200
"""

AUDIT_ONLY_LOW_AND_INFO = """# Security Audit Report — `demo-app`

#### [LOW] Verbose Server Banner
- **Location:** `src/api.py:5`
- **Category:** CWE-200

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""

AUDIT_ONLY_INFO = """# Security Audit Report — `demo-app`

#### [INFO] Informational Note
- **Location:** `README.md:1`
- **Category:** Info
"""


def _write_report(project_dir: Path, markdown: str) -> None:
    board = project_dir / ".agent-board"
    board.mkdir(parents=True, exist_ok=True)
    (board / "SECURITY_AUDIT.md").write_text(markdown, encoding="utf-8")


def _wait_until_stopped(
    mgr: SecurityAuditLoopManager,
    project_name: str,
    *,
    timeout: float = 4.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = mgr.get_status(project_name)
        if not st["running"]:
            return st
        time.sleep(0.01)
    raise AssertionError(
        f"Loop for {project_name} did not finish in {timeout}s: {mgr.get_status(project_name)}"
    )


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


def test_clean_convergence_records_round_history_and_excludes_info(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj_dir = workspace / "demo-app"
    proj_dir.mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    settings = DashboardSettings(workspace_dir=workspace, security_loops_dir=loops_dir)

    dispatched_calls: list[tuple[str, str, list[str]]] = []
    poll_count = [0]

    def fake_audit(_proj: str, cwd: Path, round_num: int) -> tuple[int, str]:
        if round_num == 1:
            _write_report(cwd, AUDIT_2_MED_PLUS)
        else:
            _write_report(cwd, AUDIT_ONLY_LOW_AND_INFO)
        return 0, ""

    def fake_fix(proj: str, sev: str, finding_ids: list[str]) -> dict[str, Any]:
        dispatched_calls.append((proj, sev, list(finding_ids)))
        return {
            "items": [
                {"finding_id": fid, "ticket_key": f"TKT-{100 + idx:04d}"}
                for idx, fid in enumerate(finding_ids)
            ]
        }

    def fake_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        poll_count[0] += 1
        if poll_count[0] == 1:
            return {keys[0]: "done", keys[1]: "in_progress"}
        return {k: "done" for k in keys}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=fake_poll,
        poll_interval_sec=0.01,
    )

    started = mgr.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert started["running"] is True
    assert started["round"] == 1
    assert started["phase"] == "auditing"

    final = _wait_until_stopped(mgr, "demo-app")
    assert final["running"] is False
    assert final["phase"] == "clean"
    assert final["round"] == 2
    assert final["friction_summary"] is None
    assert final["active_ticket_keys"] == []
    assert len(final["history"]) == 2
    assert final["history"][0]["round"] == 1
    assert final["history"][0]["matching_count"] == 2
    assert final["history"][0]["ticket_keys"] == ["TKT-0100", "TKT-0101"]
    assert final["history"][1]["round"] == 2
    assert final["history"][1]["matching_count"] == 0
    assert len(dispatched_calls) == 1
    assert dispatched_calls[0][1] == "medium"
    assert len(dispatched_calls[0][2]) == 2

    # Persisted atomically and reloadable across manager restarts
    reloaded = SecurityAuditLoopManager(settings)
    persisted = reloaded.get_status("demo-app")
    assert persisted["phase"] == "clean"
    assert persisted["history"] == final["history"]

    # target_severity="low" matches low+ and excludes info -> clean when only info exists
    mgr_low = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, cwd, _r: (_write_report(cwd, AUDIT_ONLY_INFO), (0, ""))[1],
        poll_interval_sec=0.01,
    )
    mgr_low.start_loop("demo-app", target_severity="low", max_rounds=2)
    low_final = _wait_until_stopped(mgr_low, "demo-app")
    assert low_final["phase"] == "clean"
    assert low_final["history"][0]["matching_count"] == 0
    assert low_final["history"][0]["counts"]["info"] == 1


def test_stall_protection_terminates_without_infinite_dispatch(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
    )

    fix_rounds: list[int] = []
    audit_rounds: list[int] = []

    def fake_audit(_proj: str, cwd: Path, round_num: int) -> tuple[int, str]:
        audit_rounds.append(round_num)
        _write_report(cwd, AUDIT_2_MED_PLUS)
        return 0, ""

    def fake_fix(_proj: str, _sev: str, _fids: list[str]) -> dict[str, Any]:
        fix_rounds.append(len(fix_rounds) + 1)
        return {"ticket_keys": ["TKT-0200", "TKT-0201"]}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=lambda _p, keys: {k: "blocked" for k in keys},
        poll_interval_sec=0.01,
    )

    mgr.start_loop("demo-app", target_severity="medium", max_rounds=5, stop_on_no_progress=True)
    final = _wait_until_stopped(mgr, "demo-app")

    assert final["phase"] == "stalled"
    assert final["running"] is False
    assert final["round"] == 2
    assert audit_rounds == [1, 2]
    assert fix_rounds == [1]
    assert final["friction_summary"] is not None
    assert "Stalled" in final["friction_summary"]
    assert "unchanged" in final["friction_summary"]


def test_max_rounds_bound_caps_execution_and_reports_friction(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
    )

    fix_calls = [0]

    def fake_audit(_proj: str, cwd: Path, round_num: int) -> tuple[int, str]:
        _write_report(cwd, AUDIT_2_MED_PLUS if round_num == 1 else AUDIT_1_MED_PLUS)
        return 0, ""

    def fake_fix(_proj: str, _sev: str, _fids: list[str]) -> dict[str, Any]:
        fix_calls[0] += 1
        return {"ticket_keys": [f"TKT-030{fix_calls[0]}"]}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_fix,
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )

    mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
    final = _wait_until_stopped(mgr, "demo-app")

    assert final["phase"] == "max_rounds_reached"
    assert final["running"] is False
    assert final["round"] == 2
    assert fix_calls[0] == 1
    assert [h["matching_count"] for h in final["history"]] == [2, 1]
    assert final["friction_summary"] is not None
    assert "max 2 rounds" in final["friction_summary"]


def test_prompt_stop_cancellation_during_waiting_and_rapid_restart_race(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
    )

    entered_wait = threading.Event()
    audit_calls = [0]

    def fake_audit(_proj: str, cwd: Path, _round_num: int) -> tuple[int, str]:
        audit_calls[0] += 1
        _write_report(cwd, AUDIT_2_MED_PLUS)
        return 0, ""

    def fake_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        entered_wait.set()
        return {k: "in_progress" for k in keys}

    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0400"]},
        ticket_poller=fake_poll,
        poll_interval_sec=5.0,
    )

    mgr.start_loop("demo-app", target_severity="medium", max_rounds=3)
    assert entered_wait.wait(timeout=3.0), "Loop never reached waiting_crews"

    t0 = time.monotonic()
    stopped = mgr.stop_loop("demo-app")
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    assert stopped["phase"] == "stopped"
    assert stopped["running"] is False
    assert stopped["stop_requested"] is True
    assert stopped["active_ticket_keys"] == []
    assert audit_calls[0] == 1

    # Idempotent stop when already stopped
    stopped_again = mgr.stop_loop("demo-app")
    assert stopped_again["phase"] == "stopped"
    assert stopped_again["running"] is False

    # Rapid Start -> Stop -> Start race: Run 1 blocked in audit cannot clobber Run 2's clean state
    run1_entered = threading.Event()
    run1_release = threading.Event()
    run_counter = [0]

    def race_audit(_proj: str, cwd: Path, _round_num: int) -> tuple[int, str]:
        run_counter[0] += 1
        if run_counter[0] == 1:
            run1_entered.set()
            run1_release.wait(timeout=3.0)
            return 1, "stale run 1 error"
        _write_report(cwd, AUDIT_ONLY_INFO)
        return 0, ""

    race_mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=race_audit,
        poll_interval_sec=0.01,
    )
    race_mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
    assert run1_entered.wait(timeout=3.0)

    race_mgr.stop_loop("demo-app")
    race_mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
    run2_final = _wait_until_stopped(race_mgr, "demo-app")
    assert run2_final["phase"] == "clean"

    # Now unblock lingering Run 1 thread and verify Run 2's state stays untouched
    run1_release.set()
    time.sleep(0.05)
    after = race_mgr.get_status("demo-app")
    assert after["phase"] == "clean"
    assert after["last_error"] is None


def test_stale_running_recovery_and_symlink_traversal_resistance(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    loops_dir.mkdir(parents=True)
    settings = DashboardSettings(workspace_dir=workspace, security_loops_dir=loops_dir)

    # Write a stale running=True state simulating a hard crash/restart
    stale_payload = {
        "project": "demo-app",
        "running": True,
        "round": 2,
        "phase": "waiting_crews",
        "target_severity": "high",
        "max_rounds": 3,
        "history": [
            {
                "round": 1,
                "counts": {"critical": 0, "high": 1, "medium": 0, "low": 0, "info": 0, "total": 1},
                "matching_count": 1,
                "finding_ids": ["H01-deadbeef"],
                "ticket_keys": ["TKT-0500"],
            }
        ],
        "active_ticket_keys": ["TKT-0500"],
        "stop_requested": False,
        "started_at": "2026-12-13T18:00:00Z",
        "updated_at": "2026-12-13T18:05:00Z",
    }
    (loops_dir / "demo-app.json").write_text(json.dumps(stale_payload), encoding="utf-8")

    mgr = SecurityAuditLoopManager(settings)
    assert mgr.list_active_runs() == []
    recovered = mgr.get_status("demo-app")
    assert recovered["running"] is False
    assert recovered["phase"] == "stopped"
    assert recovered["active_ticket_keys"] == []
    assert recovered["friction_summary"] is not None
    assert "restart" in recovered["friction_summary"].lower()

    # Persisted file was healed on disk
    on_disk = json.loads((loops_dir / "demo-app.json").read_text(encoding="utf-8"))
    assert on_disk["running"] is False
    assert on_disk["phase"] == "stopped"

    # Symlinked project escaping workspace is rejected
    outside = tmp_path / "outside-secret"
    outside.mkdir()
    (workspace / "escape-proj").symlink_to(outside)
    with pytest.raises(SecurityAuditError) as exc_esc:
        mgr.get_status("escape-proj")
    assert exc_esc.value.status_code == 404

    # Symlinked persisted loop JSON is rejected without reading or overwriting target
    (workspace / "sym-proj").mkdir()
    victim = tmp_path / "victim.json"
    victim.write_text('{"secret": true}\n', encoding="utf-8")
    (loops_dir / "sym-proj.json").symlink_to(victim)
    with pytest.raises(SecurityAuditError) as exc_sym:
        mgr.get_status("sym-proj")
    assert exc_sym.value.status_code == 400
    assert victim.read_text(encoding="utf-8") == '{"secret": true}\n'


def test_api_endpoints_validation_conflict_and_standalone_deduplication(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
    )
    app = create_app(settings=settings)

    gate = threading.Event()
    entered = threading.Event()

    def slow_audit(_proj: str, cwd: Path, _round_num: int) -> tuple[int, str]:
        entered.set()
        gate.wait(timeout=3.0)
        _write_report(cwd, AUDIT_ONLY_INFO)
        return 0, ""

    app.state.security_audit_loop_manager._audit_runner = slow_audit
    app.state.security_audit_loop_manager._poll_interval_sec = 0.01
    client = TestClient(app)

    # Idle GET returns default idle state
    st0 = client.get("/api/projects/demo-app/security-audit/loop")
    assert st0.status_code == 200
    assert st0.json()["phase"] == "idle"
    assert st0.json()["running"] is False

    # Unknown & invalid project names
    assert client.get("/api/projects/missing-proj/security-audit/loop").status_code == 404
    assert client.post("/api/projects/missing-proj/security-audit/loop", json={}).status_code == 404
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "critical", "max_rounds": 3},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": 6},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": 0},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": True},
        ).status_code
        == 400
    )

    # Start loop
    res = client.post(
        "/api/projects/demo-app/security-audit/loop",
        json={"target_severity": "high", "max_rounds": 4},
    )
    assert res.status_code == 200
    assert res.json()["running"] is True
    assert res.json()["target_severity"] == "high"
    assert res.json()["max_rounds"] == 4
    assert entered.wait(timeout=3.0)

    # Concurrent loop start and overlapping manual audit both return 409
    assert client.post("/api/projects/demo-app/security-audit/loop", json={}).status_code == 409
    assert client.post("/api/projects/demo-app/security-audit", json={}).status_code == 409

    # Active loop surfaces in /api/crew and /api/timeline standalone_runs
    crew_json = client.get("/api/crew").json()
    standalone = crew_json["standalone_runs"]
    assert any(
        r["project"] == "demo-app"
        and r["agent_label"] == "Security Harden Loop"
        and "Cycle 1/4" in (r.get("summary") or "")
        for r in standalone
    )
    tl_json = client.get("/api/timeline?hours=2").json()
    standalone_lane = next(lane for lane in tl_json["lanes"] if lane["crew_id"] == "Standalone")
    assert any(s["project"] == "demo-app" and s["is_live"] for s in standalone_lane["spans"])

    # Deduplication helper merges CLI PID onto Harden Loop card without duplicate project rows
    deduped = merge_standalone_runs(
        [
            StandaloneAgentRun(
                run_id="security-auditor:demo-app:999",
                agent_type="security-auditor",
                agent_label="Security Auditor",
                project="demo-app",
                pid=999,
                source="cli",
                summary="Running via CLI",
            )
        ],
        app.state.security_audit_loop_manager.list_active_runs(),
    )
    assert len(deduped) == 1
    assert deduped[0].agent_label == "Security Harden Loop"
    assert deduped[0].pid == 999

    # Stop via API
    stop_resp = client.post("/api/projects/demo-app/security-audit/loop/stop")
    assert stop_resp.status_code == 200
    assert stop_resp.json()["phase"] == "stopped"
    assert stop_resp.json()["running"] is False
    gate.set()


def test_frontend_static_guardrails_and_file_size_budgets() -> None:
    loop_py = REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "security_audit_loop.py"
    loop_js = STATIC_DIR / "js" / "security-audit-loop.js"
    loop_css = STATIC_DIR / "css" / "security-audit-loop.css"
    proj_html = STATIC_DIR / "partials" / "04-modals-projects.html"
    audit_html = STATIC_DIR / "partials" / "05-modals-audit-dialogue.html"
    design_js = STATIC_DIR / "js" / "design-studio-modal.js"

    # Line count budgets
    assert len(loop_py.read_text(encoding="utf-8").splitlines()) <= 600
    assert len(loop_js.read_text(encoding="utf-8").splitlines()) <= 500
    assert len(loop_css.read_text(encoding="utf-8").splitlines()) <= 300
    assert len(design_js.read_text(encoding="utf-8").splitlines()) <= 750
    for touched in (
        STATIC_DIR / "js" / "state.js",
        STATIC_DIR / "js" / "dom-refs.js",
        STATIC_DIR / "js" / "tooltips.js",
        STATIC_DIR / "js" / "project-modal.js",
        STATIC_DIR / "js" / "security-audit-modal.js",
        STATIC_DIR / "js" / "design-studio-events.js",
        proj_html,
        audit_html,
    ):
        assert len(touched.read_text(encoding="utf-8").splitlines()) <= 800

    js_text = (
        (STATIC_DIR / "js" / "audit-loop-shared.js").read_text(encoding="utf-8")
        + "\n"
        + loop_js.read_text(encoding="utf-8")
    )
    css_text = (
        (STATIC_DIR / "css" / "audit-loop-shared.css").read_text(encoding="utf-8")
        + "\n"
        + loop_css.read_text(encoding="utf-8")
    )
    proj_text = proj_html.read_text(encoding="utf-8")
    audit_text = audit_html.read_text(encoding="utf-8")

    # Both surfaces present and properly integrated
    assert 'id="project-modal-sec-loop-strip"' in proj_text
    assert 'id="sec-audit-loop-strip"' in audit_text
    # Project Detail loop strip is nested inside #project-modal-security-strip
    sec_section = proj_text.split('id="project-modal-security-strip"', 1)[1].split("</section>", 1)[
        0
    ]
    assert 'id="project-modal-sec-loop-strip"' in sec_section

    # Extract loop strip HTML blocks for strict guardrail checks
    for html_block in (
        sec_section.split('id="project-modal-sec-loop-strip"', 1)[1],
        audit_text.split('id="sec-audit-loop-strip"', 1)[1].split('id="sec-audit-feedback"', 1)[0],
    ):
        assert "<input" not in html_block
        assert "btn-primary" not in html_block
        assert "title=" not in html_block
        for label in ("High+", "Med+", "All", "Start Harden Loop"):
            assert label in html_block
        for rounds in (
            'data-sec-loop-rounds="2"',
            'data-sec-loop-rounds="3"',
            'data-sec-loop-rounds="5"',
        ):
            assert rounds in html_block

    # JS guardrails: no dynamic <input>/<a>, no btn-primary, no keydown, no title=
    assert 'createElement("input")' not in js_text
    assert 'createElement("a")' not in js_text
    assert 'el("input"' not in js_text
    assert 'el("a"' not in js_text
    assert "btn-primary" not in js_text
    assert "keydown" not in js_text
    assert ".title =" not in js_text
    assert 'setAttribute("title"' not in js_text

    # CSS guardrails: custom properties ONLY (zero hex/rgb/hsl), zero 999px pills, tabular-nums
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css_text), "Hard-coded hex found in loop CSS"
    assert not re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_text), (
        "Hard-coded rgb/hsl in loop CSS"
    )
    assert "999px" not in css_text, "Stadium 999px pill radius forbidden in rectangular loop strip"
    assert "tabular-nums" in css_text
    assert "var(--info-bg)" in css_text
    assert "var(--ok-bg)" in css_text
    assert "var(--warn-bg)" in css_text
    assert "var(--danger-bg)" in css_text
    assert ".sec-audit-modal .project-modal-header" in css_text
    assert "overflow-y: visible;" in css_text
    assert "overscroll-behavior: contain;" in css_text


def test_frontend_loop_vm_rendering_phase_labels_and_poll_teardown() -> None:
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
    this._className = className;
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
  const trend = new Elem("span", "sec-loop-trend mono hidden", "");
  trend.setAttribute("data-sec-loop-trend", "");
  root.appendChild(badge);
  root.appendChild(trend);
  for (const s of ["high", "medium", "low"]) {
    const b = new Elem("button", "metrics-window-btn sec-loop-seg-btn");
    b.setAttribute("data-sec-loop-scope", s);
    root.appendChild(b);
  }
  for (const r of ["2", "3", "5"]) {
    const b = new Elem("button", "metrics-window-btn sec-loop-seg-btn");
    b.setAttribute("data-sec-loop-rounds", r);
    root.appendChild(b);
  }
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
  return { root, badge, trend, toggle, subrow, tickets, friction };
}

const projectStrip = buildStrip("project");
const auditStrip = buildStrip("audit");
const activeTimers = new Set();
let nextTimerId = 1;
const fetchLog = [];
let mockResponses = Object.create(null);

const sandbox = {
  els: {
    projectModalSecLoopStrip: projectStrip.root,
    secAuditLoopStrip: auditStrip.root,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  secAuditUi: { modalOpen: false, project: null },
  window: {
    setInterval(fn, _ms) {
      const id = nextTimerId++;
      activeTimers.add(id);
      return id;
    },
    clearInterval(id) {
      activeTimers.delete(id);
    },
  },
  el(tag, cls, text) { return new Elem(tag, cls, text); },
  clearNode(node) { node.children = []; node.textContent = ""; },
  replaceNodeChildren(node, ...kids) { node.children = kids; },
  setCustomTooltip(node, tip) { node.setAttribute("data-tooltip", tip); },
  async fetch(url, opts) {
    fetchLog.push({ url, method: (opts && opts.method) || "GET" });
    const fallback = {
      ok: true,
      status: 200,
      data: { phase: "idle", running: false, history: [], active_ticket_keys: [] },
    };
    const resp = mockResponses[url] || fallback;
    return { ok: resp.ok, status: resp.status, async json() { return resp.data; } };
  },
};

vm.createContext(sandbox);
const exportTail = `
this.__api = {
  secLoopUi,
  formatSecLoopPhaseBadge,
  formatSecLoopTrend,
  applySecurityAuditLoopData,
  loadProjectSecurityAuditLoop,
  teardownSecurityAuditLoopIfClosed,
  bindSecurityAuditLoopEvents,
};`;
vm.runInContext(src + exportTail, sandbox);
const api = sandbox.__api;
api.bindSecurityAuditLoopEvents();

// 1. Human-readable phase labels (zero snake_case)
const cases = [
  [{ phase: "idle" }, "Idle"],
  [{ phase: "auditing", round: 1, max_rounds: 3 }, "Cycle 1/3 · Auditing…"],
  [{ phase: "auditing", round: 2, max_rounds: 3 }, "Cycle 2/3 · Re-auditing…"],
  [{ phase: "fixing", round: 1, max_rounds: 3 }, "Cycle 1/3 · Dispatching…"],
  [{ phase: "waiting_crews", round: 2, max_rounds: 3 }, "Cycle 2/3 · Fixing…"],
  [{ phase: "clean" }, "Clean ✓"],
  [{ phase: "stalled" }, "Stalled"],
  [{ phase: "max_rounds_reached" }, "Max Rounds"],
  [{ phase: "stopped" }, "Stopped"],
  [{ phase: "failed" }, "Failed"],
];
for (const [payload, expected] of cases) {
  const res = api.formatSecLoopPhaseBadge(payload);
  assert.strictEqual(res.text, expected);
  assert.strictEqual(res.text.includes("_"), false);
}

// 2. Round trend formatting
assert.strictEqual(
  api.formatSecLoopTrend([
    { round: 1, matching_count: 5 },
    { round: 2, matching_count: 1 },
    { round: 3, matching_count: 0 },
  ]),
  "R1: 5 → R2: 1 → R3: 0"
);

// 3. Active loop locks selectors, swaps CTA to Stop Loop, renders ticket chips, starts poll timer
api.secLoopUi.project = "proj-a";
api.applySecurityAuditLoopData("proj-a", {
  project: "proj-a",
  running: true,
  round: 2,
  max_rounds: 3,
  phase: "waiting_crews",
  target_severity: "high",
  history: [{ round: 1, matching_count: 3 }, { round: 2, matching_count: 1 }],
  active_ticket_keys: ["TKT-0123"],
  friction_summary: null,
});
assert.strictEqual(projectStrip.badge.textContent, "Cycle 2/3 · Fixing…");
assert.strictEqual(auditStrip.badge.textContent, "Cycle 2/3 · Fixing…");
assert.strictEqual(projectStrip.trend.textContent, "R1: 3 → R2: 1");
assert.strictEqual(projectStrip.toggle.textContent, "Stop Loop");
assert.strictEqual(projectStrip.toggle.classList.contains("btn-danger-outline"), true);
assert.strictEqual(projectStrip.subrow.classList.contains("hidden"), false);
assert.strictEqual(projectStrip.tickets.children.length, 2); // label + 1 button chip
assert.strictEqual(projectStrip.tickets.children[1].tagName, "BUTTON");
assert.strictEqual(activeTimers.size, 1);

// 4. Cross-project modal switch clears poll timer and prevents stale data leak
sandbox.state.projectModalProject = "proj-b";
api.loadProjectSecurityAuditLoop("proj-b");
assert.strictEqual(activeTimers.size, 0);
assert.strictEqual(api.secLoopUi.project, "proj-b");
assert.strictEqual(projectStrip.badge.textContent, "Idle");
assert.strictEqual(projectStrip.subrow.classList.contains("hidden"), true);

// 5. Same-project modal open during in-flight Stop preserves poll & mirrors busy state
api.applySecurityAuditLoopData("proj-b", {
  project: "proj-b",
  running: true,
  round: 1,
  max_rounds: 3,
  phase: "auditing",
  target_severity: "medium",
  history: [],
  active_ticket_keys: [],
});
assert.strictEqual(activeTimers.size, 1);
const seqBeforeBusy = api.secLoopUi.fetchSeq;
const fetchesBeforeBusy = fetchLog.length;
api.secLoopUi.busyAction = "stopping";
api.loadProjectSecurityAuditLoop("proj-b");
assert.strictEqual(api.secLoopUi.fetchSeq, seqBeforeBusy);
assert.strictEqual(fetchLog.length, fetchesBeforeBusy);
assert.strictEqual(activeTimers.size, 1);
assert.strictEqual(auditStrip.toggle.textContent, "Stopping…");
assert.strictEqual(auditStrip.toggle.disabled, true);
api.secLoopUi.busyAction = null;

// 6. Modal close tears down poll timer cleanly
sandbox.state.projectModalOpen = false;
sandbox.state.projectModalProject = null;
api.teardownSecurityAuditLoopIfClosed();
assert.strictEqual(activeTimers.size, 0);
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_loop_js_path), str(loop_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node VM check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
