"""QA GÖDEL adversarial regression tests for TKT-0114 (Refactor Audit, Report Modal & Loop)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import _MAX_REPORT_BYTES
from nostromo_hq.collectors.security_audit_loop import (
    SecurityAuditLoopManager,
    merge_standalone_runs,
)
from nostromo_hq.collectors.timeline import collect_timeline
from nostromo_hq.collectors.workloads_proc import detect_standalone_agent_roots
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun
from tests._static_bundle import materialized_app_js_path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

REPORT_TWO_FINDINGS = """# Readability Audit

#### [HIGH] Alpha Giant Function
- **Location:** `src/app/alpha.py:1-400`
- **Category:** Complexity
- **Root Cause:** Monolithic handler.
- **Impact & Scenario:** Hard to maintain.
- **Remediation:** Extract helpers.

#### [MEDIUM] Beta Duplicate Validator
- **Location:** `src/app/beta.py:10-90`
- **Category:** Duplication
- **Root Cause:** Copy-pasted checks.
- **Impact & Scenario:** Drift risk.
- **Remediation:** Share validator.
"""

REPORT_TWO_FINDINGS_REORDERED = """# Readability Audit

#### [MEDIUM] Beta Duplicate Validator
- **Location:** `src/app/beta.py:10-90`
- **Category:** Duplication
- **Root Cause:** Copy-pasted checks.
- **Impact & Scenario:** Drift risk.
- **Remediation:** Share validator.

#### [HIGH] Alpha Giant Function
- **Location:** `src/app/alpha.py:1-400`
- **Category:** Complexity
- **Root Cause:** Monolithic handler.
- **Impact & Scenario:** Hard to maintain.
- **Remediation:** Extract helpers.
"""

REPORT_CLEAN = """# Readability Audit

## Summary
No actionable refactoring findings remain.
"""


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def _wait_loop_done(
    manager: RefactorAuditLoopManager, project: str, timeout: float = 5.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = manager.get_status(project)
        if not st["running"]:
            return st
        time.sleep(0.015)
    return manager.get_status(project)


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Path traversal, symlinks, type-confusion payloads, oversize
# ---------------------------------------------------------------------------


def test_godel_type_confusion_symlinks_and_oversized_report(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    proj = ws / "demo-app"
    proj.mkdir(parents=True)

    outside_dir = tmp_path / "outside-board"
    outside_dir.mkdir()
    outside_md = outside_dir / "REFACTOR_AUDIT.md"
    outside_md.write_text(REPORT_TWO_FINDINGS, encoding="utf-8")

    # Symlinked project escaping workspace -> 404
    (ws / "escape-proj").symlink_to(outside_dir)

    loops_dir = tmp_path / "refactor-loops"
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=loops_dir)
    app = create_app(settings=settings)
    client = TestClient(app)

    assert client.get("/api/projects/escape-proj/refactor-audit").status_code == 404
    assert client.get("/api/projects/escape-proj/refactor-audit/loop").status_code == 404

    # Symlinked .agent-board directory refused on status, report, and loop worker
    (proj / ".agent-board").symlink_to(outside_dir)
    st_sym = client.get("/api/projects/demo-app/refactor-audit")
    assert st_sym.status_code == 200
    assert st_sym.json()["report_exists"] is False
    assert client.get("/api/projects/demo-app/refactor-audit/report").status_code == 400

    # Replace with real .agent-board + oversized report (> _MAX_REPORT_BYTES)
    (proj / ".agent-board").unlink()
    board = proj / ".agent-board"
    board.mkdir()
    padding = "x" * (_MAX_REPORT_BYTES + 40_000)
    (board / "REFACTOR_AUDIT.md").write_text(
        REPORT_TWO_FINDINGS + "\n## Appendix\n" + padding,
        encoding="utf-8",
    )
    rep_big = client.get("/api/projects/demo-app/refactor-audit/report")
    assert rep_big.status_code == 200
    rep_json = rep_big.json()
    assert len(rep_json["content"].encode("utf-8")) <= _MAX_REPORT_BYTES
    assert len(rep_json["findings"]) == 2

    # Clean/empty report -> fix returns 400
    (board / "REFACTOR_AUDIT.md").write_text(REPORT_CLEAN, encoding="utf-8")
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/fix",
            json={"scope": "high_plus"},
        ).status_code
        == 400
    )

    # Restore findings and probe fix validation matrix
    (board / "REFACTOR_AUDIT.md").write_text(REPORT_TWO_FINDINGS, encoding="utf-8")
    for bad_fix_payload in (
        {"all_high_plus": "true"},
        {"start_crew": 1},
        {"scope": 123},
        {"scope": "unknown_scope"},
        {},
    ):
        resp = client.post("/api/projects/demo-app/refactor-audit/fix", json=bad_fix_payload)
        assert resp.status_code == 400, f"Expected 400 for fix payload {bad_fix_payload!r}"

    # Nonexistent finding_id -> 404
    assert (
        client.post(
            "/api/projects/demo-app/refactor-audit/fix",
            json={"finding_ids": ["H99-deadbeef"]},
        ).status_code
        == 404
    )

    # Loop start type-confusion matrix (bool-as-int True/False, float, string, out-of-range)
    for bad_loop_payload in (
        {"max_rounds": True},
        {"max_rounds": False},
        {"max_rounds": 2.0},
        {"max_rounds": "3"},
        {"max_rounds": 0},
        {"max_rounds": 6},
        {"target_severity": 123},
        {"target_severity": "critical"},
        {"stop_on_no_progress": "yes"},
        ["not", "a", "dict"],
    ):
        assert (
            client.post(
                "/api/projects/demo-app/refactor-audit/loop/start",
                json=bad_loop_payload,
            ).status_code
            == 400
        ), f"Expected 400 for loop payload {bad_loop_payload!r}"

    # Symlinked per-project loop state file refused (400)
    loops_dir.mkdir(parents=True, exist_ok=True)
    outside_state = tmp_path / "outside.json"
    outside_state.write_text('{"phase": "clean"}', encoding="utf-8")
    (loops_dir / "demo-app.json").symlink_to(outside_state)
    assert client.get("/api/projects/demo-app/refactor-audit/loop").status_code == 400


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Loop races, token isolation, stall reordering, corrupt state
# ---------------------------------------------------------------------------


def test_godel_loop_stop_during_audit_race_and_stale_worker_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "race-proj").mkdir(parents=True)
    loops_dir = tmp_path / "loops"
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=loops_dir)

    entered_a = threading.Event()
    release_a = threading.Event()
    call_idx = 0

    def racing_audit(_proj: str, project_dir: Path, _round_num: int) -> tuple[int, str]:
        nonlocal call_idx
        call_idx += 1
        my_call = call_idx
        if my_call == 1:
            entered_a.set()
            release_a.wait(timeout=5.0)
            # Simulate stale worker crashing AFTER stop + restart!
            raise RuntimeError("Stale worker A crashed after cancellation")
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "REFACTOR_AUDIT.md").write_text(REPORT_CLEAN, encoding="utf-8")
        return 0, ""

    mgr = RefactorAuditLoopManager(
        settings,
        audit_runner=racing_audit,
        poll_interval_sec=0.01,
    )

    # Start Loop A, wait until blocked inside _execute_audit
    mgr.start_loop("race-proj", target_severity="medium", max_rounds=3)
    assert entered_a.wait(timeout=3.0)

    # Stop Loop A -> immediately start Loop B BEFORE Worker A finishes
    stopped = mgr.stop_loop("race-proj")
    assert stopped["phase"] == "stopped"
    assert stopped["running"] is False

    mgr.start_loop("race-proj", target_severity="high", max_rounds=2)
    final_b = _wait_loop_done(mgr, "race-proj")
    assert final_b["phase"] == "clean"
    assert final_b["running"] is False

    # Now release stale Worker A so it throws RuntimeError — must NOT clobber Loop B's clean state
    release_a.set()
    time.sleep(0.08)
    after_stale_crash = mgr.get_status("race-proj")
    assert after_stale_crash["phase"] == "clean"
    assert after_stale_crash["last_error"] is None

    # Idempotent stop_loop on terminal clean state must NOT overwrite phase to "stopped"
    after_noop_stop = mgr.stop_loop("race-proj")
    assert after_noop_stop["phase"] == "clean"


def test_godel_loop_reordered_stall_max_rounds_1_corrupt_state_and_shutdown(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    for name in ("reorder-proj", "cap1-proj", "corrupt-proj", "shutdown-proj"):
        (ws / name).mkdir(parents=True)
    loops_dir = tmp_path / "loops"
    settings = DashboardSettings(workspace_dir=ws, refactor_loops_dir=loops_dir)

    # 1. Stall detection catches identical findings even when reordered (renumbered IDs!)
    def reordered_audit(_proj: str, project_dir: Path, round_num: int) -> tuple[int, str]:
        board = project_dir / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        md = REPORT_TWO_FINDINGS if round_num == 1 else REPORT_TWO_FINDINGS_REORDERED
        (board / "REFACTOR_AUDIT.md").write_text(md, encoding="utf-8")
        return 0, ""

    mgr = RefactorAuditLoopManager(
        settings,
        audit_runner=reordered_audit,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-0801"]},
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr.start_loop("reorder-proj", target_severity="medium", max_rounds=4)
    st_stall = _wait_loop_done(mgr, "reorder-proj")
    assert st_stall["phase"] == "stalled"
    assert len(st_stall["history"]) == 2

    # 2. max_rounds=1 terminates at max_rounds_reached WITHOUT dispatching any fix tickets
    fix_calls: list[str] = []
    mgr_cap1 = RefactorAuditLoopManager(
        settings,
        audit_runner=reordered_audit,
        fix_dispatcher=lambda _p, _s, ids: (fix_calls.extend(ids), {"ticket_keys": ["TKT-0802"]})[
            1
        ],
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    mgr_cap1.start_loop("cap1-proj", target_severity="high", max_rounds=1)
    st_cap1 = _wait_loop_done(mgr_cap1, "cap1-proj")
    assert st_cap1["phase"] == "max_rounds_reached"
    assert fix_calls == []

    # 3. Corrupt JSON / non-dict JSON on disk recovers cleanly to idle
    loops_dir.mkdir(parents=True, exist_ok=True)
    (loops_dir / "corrupt-proj.json").write_text("{truncated json", encoding="utf-8")
    fresh_mgr = RefactorAuditLoopManager(settings)
    st_corrupt = fresh_mgr.get_status("corrupt-proj")
    assert st_corrupt["phase"] == "idle"
    assert st_corrupt["running"] is False

    # 4. shutdown() cleanly stops running loops and persists state to disk
    gate = threading.Event()
    entered = threading.Event()
    mgr_sd = RefactorAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (entered.set(), gate.wait(timeout=5.0), (0, ""))[2],
        poll_interval_sec=0.01,
    )
    mgr_sd.start_loop("shutdown-proj", target_severity="medium", max_rounds=3)
    assert entered.wait(timeout=3.0)
    mgr_sd.shutdown()
    gate.set()
    persisted = json.loads((loops_dir / "shutdown-proj.json").read_text(encoding="utf-8"))
    assert persisted["running"] is False
    assert persisted["phase"] == "stopped"


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Concurrent Security + Refactor standalone visibility isolation
# ---------------------------------------------------------------------------


def test_godel_concurrent_security_and_refactor_loops_and_proc_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "demo-app").mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=ws,
        security_loops_dir=tmp_path / "sec-loops",
        refactor_loops_dir=tmp_path / "ref-loops",
    )

    sec_gate = threading.Event()
    ref_gate = threading.Event()
    sec_entered = threading.Event()
    ref_entered = threading.Event()

    sec_loop = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (sec_entered.set(), sec_gate.wait(timeout=5.0), (0, ""))[2],
    )
    ref_loop = RefactorAuditLoopManager(
        settings,
        audit_runner=lambda _p, _d, _r: (ref_entered.set(), ref_gate.wait(timeout=5.0), (0, ""))[2],
    )

    try:
        sec_loop.start_loop("demo-app", target_severity="high", max_rounds=2)
        ref_loop.start_loop("demo-app", target_severity="medium", max_rounds=3)
        assert sec_entered.wait(timeout=3.0)
        assert ref_entered.wait(timeout=3.0)

        cli_runs = [
            StandaloneAgentRun(
                run_id="security-auditor:demo-app:5100",
                agent_type="security-auditor",
                agent_label="Security Auditor",
                project="demo-app",
                pid=5100,
                source="cli",
                summary="Running via CLI",
            ),
            StandaloneAgentRun(
                run_id="refactor-auditor:demo-app:5200",
                agent_type="refactor-auditor",
                agent_label="Refactor Auditor",
                project="demo-app",
                pid=5200,
                source="cli",
                summary="Running via CLI",
            ),
        ]
        merged = merge_standalone_runs(
            cli_runs,
            RefactorAuditManager(settings).list_active_runs(include_proc_scan=False),
            sec_loop.list_active_runs(),
            ref_loop.list_active_runs(),
        )
        assert len(merged) == 2
        by_type = {r.agent_type: r for r in merged}
        assert by_type["security-auditor"].agent_label == "Security Harden Loop"
        assert by_type["security-auditor"].pid == 5100
        assert by_type["refactor-auditor"].agent_label == "Refactor Loop"
        assert by_type["refactor-auditor"].pid == 5200

        # Stopping Refactor Loop must NOT affect Security Harden Loop
        ref_loop.stop_loop("demo-app")
        assert ref_loop.is_running("demo-app") is False
        assert sec_loop.is_running("demo-app") is True

        # CLI --project= flag + runs.jsonl alias ("refactor-audit")
        procs = {
            6100: {
                "pid": 6100,
                "ppid": 1,
                "cpu": 1.0,
                "mem": 0.5,
                "rss_kb": 10240,
                "comm": "python3",
                "args": "nostromo-refactor-audit --file-tickets --project=demo-app",
            }
        }
        roots = detect_standalone_agent_roots(procs, ws)
        assert len(roots) == 1
        assert roots[0]["agent_type"] == "refactor-auditor"
        assert roots[0]["project"] == "demo-app"

        now_dt = datetime.now(UTC)
        runs_jsonl = tmp_path / "runs.jsonl"
        runs_jsonl.write_text(
            json.dumps(
                {
                    "ts": (now_dt - timedelta(minutes=15)).isoformat(),
                    "project": "demo-app",
                    "role": "refactor-audit",
                    "status": "ok",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        tl = collect_timeline(
            settings,
            hours=2,
            now=now_dt,
            crew_timeline_path=tmp_path / "missing.jsonl",
            crew_state_dir=tmp_path / "missing-state",
            runs_jsonl_path=runs_jsonl,
            transcripts_dir=tmp_path / "missing-tr",
            proc_net_dev_path=tmp_path / "missing-net",
            net_counters_path=tmp_path / "net.jsonl",
            standalone_runs=merged,
        )
        lane = next((ln for ln in tl.lanes if ln.crew_id == "Standalone"), None)
        assert lane is not None
        assert any(sp.stage == "REFACTOR-AUDIT" and not sp.is_live for sp in lane.spans)
        assert any(sp.stage == "REFACTOR-AUDIT" and sp.is_live for sp in lane.spans)
        assert any(sp.stage == "SECURITY-AUDIT" and sp.is_live for sp in lane.spans)
    finally:
        sec_loop.shutdown()
        ref_loop.shutdown()
        sec_gate.set()
        ref_gate.set()


# ---------------------------------------------------------------------------
# GÖDEL Probes 4 & 5: XSS-safe DOM, Escape stack, Maximize/Restore,
# Scroll Lock, Polling Teardown & CSS/Modularity Guardrails
# ---------------------------------------------------------------------------


def test_godel_frontend_xss_escape_stack_maximize_scroll_lock_and_poll_teardown() -> None:
    # Static hygiene checks: zero innerHTML/eval/keydown/title=/hardcoded colors, <= 800 lines
    ref_js = (STATIC_DIR / "js" / "refactor-audit.js").read_text(encoding="utf-8")
    loop_js = (STATIC_DIR / "js" / "refactor-audit-loop.js").read_text(encoding="utf-8")
    ref_css = (STATIC_DIR / "css" / "refactor-audit.css").read_text(encoding="utf-8")
    proj_html = (STATIC_DIR / "partials" / "04-modals-projects.html").read_text(encoding="utf-8")
    ref_html = (STATIC_DIR / "partials" / "05b-modal-refactor-audit.html").read_text(
        encoding="utf-8"
    )

    for src_text in (ref_js, loop_js):
        assert len(src_text.splitlines()) <= 800
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "keydown", "eval("):
            assert forbidden not in src_text

    assert len(ref_css.splitlines()) <= 800
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", ref_css) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", ref_css) is None
    assert " title=" not in ref_html
    ref_strip_html = proj_html.split('id="project-modal-refactor-strip"', 1)[1].split(
        "</section>", 1
    )[0]
    assert " title=" not in ref_strip_html

    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js = materialized_app_js_path()
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
}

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

class TextNode {
  constructor(text) { this.nodeType = 3; this.textContent = String(text); }
}

class Fragment {
  constructor() { this.nodeType = 11; this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
}

class Elem {
  constructor(tag, className = "", text = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.classList = new ClassList(className);
    this.textContent = text;
    this.attrs = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.disabled = false;
    this.type = "";
    this.hidden = false;
    this.isConnected = true;
    this.focused = false;
  }
  get className() { return Array.from(this.classList._set).join(" "); }
  set className(val) { this.classList = new ClassList(val); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  appendChild(child) {
    if (child && child.nodeType === 11) {
      for (const c of child.children) this.appendChild(c);
      return child;
    }
    if (child) child.parentNode = this;
    this.children.push(child);
    return child;
  }
  insertBefore(newNode, refNode) {
    newNode.parentNode = this;
    const idx = this.children.indexOf(refNode);
    if (idx === -1) this.children.push(newNode);
    else this.children.splice(idx, 0, newNode);
    return newNode;
  }
  addEventListener(evt, fn) { (this.listeners[evt] ||= []).push(fn); }
  dispatchEvent(evt, payload = {}) {
    (this.listeners[evt] || []).forEach((fn) => fn(payload));
  }
  click() { this.dispatchEvent("click", { stopPropagation() {} }); }
  focus() { this.focused = true; }
  getBoundingClientRect() { return { left: 100, top: 60, width: 1000, height: 700 }; }
  closest() { return null; }
  querySelectorAll(sel) {
    const out = [];
    const matchOne = (node, s) => {
      if (!node || node.nodeType !== 1) return false;
      if (s.startsWith("#")) return node.attrs.id === s.slice(1);
      if (s.startsWith(".")) return node.classList.contains(s.slice(1));
      const m = /^\[([a-z0-9-]+)\]$/.exec(s);
      if (m) return Object.prototype.hasOwnProperty.call(node.attrs, m[1]);
      return false;
    };
    const parts = sel.split(",").map((p) => p.trim());
    const walk = (n) => {
      for (const c of n.children || []) {
        if (parts.some((p) => matchOne(c, p))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const docRoot = new Elem("html");
const bodyEl = new Elem("body");
const projBackdrop = new Elem("div", "project-modal-backdrop hidden");
projBackdrop.setAttribute("id", "project-overview-backdrop");
const refBackdrop = new Elem("div", "project-modal-backdrop hidden");
refBackdrop.setAttribute("id", "ref-audit-backdrop");
const refModal = new Elem("div", "project-modal ref-audit-modal");
refModal.setAttribute("id", "ref-audit-modal");
const refHeader = new Elem("div", "project-modal-header");
const refHeaderActions = new Elem("div", "project-modal-header-actions");
const refClose = new Elem("button", "btn-icon-ghost project-modal-close-btn", "×");
refClose.setAttribute("id", "ref-audit-close");
refHeaderActions.appendChild(refClose);
refHeader.appendChild(refHeaderActions);
refModal.appendChild(refHeader);
refBackdrop.appendChild(refModal);
bodyEl.appendChild(projBackdrop);
bodyEl.appendChild(refBackdrop);

const refBody = new Elem("div", "project-modal-body ref-audit-body");
const refFeedback = new Elem("div", "alert-banner hidden");
const refProjBadge = new Elem("span", "badge", "—");
const refUpdatedMeta = new Elem("span", "panel-meta", "");

function buildLoopStrip(surface) {
  const root = new Elem("div", "ref-loop-strip");
  root.setAttribute("data-ref-loop-surface", surface);
  const badge = new Elem("span", "ref-loop-phase-badge is-idle", "Idle");
  badge.setAttribute("data-ref-loop-badge", "");
  const trend = new Elem("span", "ref-loop-trend hidden", "");
  trend.setAttribute("data-ref-loop-trend", "");
  const toggle = new Elem("button", "btn-accent ref-loop-toggle-btn", "Start Refactor Loop");
  toggle.setAttribute("data-ref-loop-toggle", "");
  const subrow = new Elem("div", "ref-loop-subrow hidden");
  subrow.setAttribute("data-ref-loop-subrow", "");
  const graph = new Elem("div", "workflow-graph ref-loop-workflow-graph hidden");
  graph.setAttribute("data-ref-loop-graph", "");
  const tickets = new Elem("div", "ref-loop-tickets hidden");
  tickets.setAttribute("data-ref-loop-tickets", "");
  const friction = new Elem("div", "ref-loop-friction hidden");
  friction.setAttribute("data-ref-loop-friction", "");
  subrow.appendChild(graph);
  subrow.appendChild(tickets);
  subrow.appendChild(friction);
  root.appendChild(badge);
  root.appendChild(trend);
  root.appendChild(toggle);
  root.appendChild(subrow);
  return { root, badge, graph, friction };
}

const projLoopStrip = buildLoopStrip("project");
const modalLoopStrip = buildLoopStrip("audit");
const activeTimers = new Set();
let nextTimerId = 1;
const winListeners = Object.create(null);

const sandbox = {
  SVG_NS: "http://www.w3.org/2000/svg",
  modalWindowsInitialized: false,
  lastModalWindowInteractAt: 0,
  els: {
    projectOverviewBackdrop: projBackdrop,
    projectModalRefLoopStrip: projLoopStrip.root,
    refAuditLoopStrip: modalLoopStrip.root,
    refAuditBackdrop: refBackdrop,
    refAuditModal: refModal,
    refAuditClose: refClose,
    refAuditBody: refBody,
    refAuditFeedback: refFeedback,
    refAuditProjectBadge: refProjBadge,
    refAuditUpdatedMeta: refUpdatedMeta,
  },
  state: {
    projectModalOpen: false,
    projectModalProject: null,
    bossDialogueModalOpen: false,
  },
  document: {
    documentElement: docRoot,
    body: bodyEl,
    createElement(tag) { return new Elem(tag); },
    createElementNS(_ns, tag) { return new Elem(tag); },
    createTextNode(t) { return new TextNode(t); },
    createDocumentFragment() { return new Fragment(); },
    querySelector(sel) { return bodyEl.querySelector(sel); },
    querySelectorAll(sel) { return bodyEl.querySelectorAll(sel); },
    addEventListener() {},
  },
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    setInterval(_fn, _ms) {
      const id = nextTimerId++;
      activeTimers.add(id);
      return id;
    },
    clearInterval(id) { activeTimers.delete(id); },
    addEventListener(evt, fn) { (winListeners[evt] ||= []).push(fn); },
    removeEventListener() {},
  },
  el(tag, cls, text) { return new Elem(tag, cls, text); },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...kids) { n.children = []; kids.forEach((k) => n.appendChild(k)); },
  setCustomTooltip(n, tip) { n.setAttribute("data-tooltip", tip); },
  hideDarkTooltip() {},
  getLiveCrewRuns() { return []; },
  refreshCalls: 0,
  refreshDashboard() { sandbox.refreshCalls += 1; },
  closeProjectOverviewModal() {
    sandbox.state.projectModalOpen = false;
    sandbox.state.projectModalProject = null;
    projBackdrop.classList.add("hidden");
    qa.stopProjectRefactorAuditPoll();
    qa.teardownRefactorAuditLoopIfClosed();
    qa.syncModalBodyLock();
    qa.syncModalBodyScrollLock();
  },
  async fetch() {
    return {
      ok: true,
      status: 200,
      async json() { return { phase: "idle", running: false, history: [] }; },
    };
  },
};

const refSrc =
  fs.readFileSync(process.argv[2], "utf8") + "\n" + fs.readFileSync(process.argv[3], "utf8");
const loopSrc =
  fs.readFileSync(process.argv[4], "utf8") + "\n" + fs.readFileSync(process.argv[5], "utf8");
const mdConstsMatch = fullJs.match(
  /  const MAX_MD_BLOCK_DEPTH[\s\S]*?MD_TABLE_SEP_CELL_RE[^\n]*\n/
);
const mdConsts = mdConstsMatch ? mdConstsMatch[0] : "";
const mdHelpers = mdConsts + "\n" + [
  "normalizeMarkdownInput",
  "measureMarkdownIndent",
  "parseMarkdownListItem",
  "splitMarkdownTableRow",
  "parseMarkdownTableAlignments",
  "isMarkdownTableStart",
  "isMarkdownBlockBoundary",
  "indexBacktickRuns",
  "findNextBacktickRun",
  "findClosingBold",
  "findClosingItalic",
  "classifyMarkdownLinkUrl",
  "formatFileLinkLabel",
  "indexMarkdownLinkDelimiters",
  "parseMarkdownLinkAt",
  "renderInlineMarkdown",
  "buildMarkdownTable",
  "buildMarkdownList",
  "parseMarkdownBlocks",
  "renderMarkdownToFragment",
  "renderSecAuditMarkdown",
  "syncModalBodyLock",
  "syncModalBodyScrollLock",
  "initDraggableResizableModals",
  "handleGlobalKeydown",
].map((fn) => {
  try { return extractFn(fn); } catch (_e) { return ""; }
}).join("\n\n");

vm.createContext(sandbox);
vm.runInContext(
  mdHelpers + "\n" + refSrc + "\n" + loopSrc + `
this.__qa = {
  refAuditUi,
  refLoopUi,
  renderRefactorAuditModalBody,
  closeRefactorAuditModal,
  applyRefactorAuditStatus,
  applyRefactorAuditLoopData,
  loadProjectRefactorAuditLoop,
  teardownRefactorAuditLoopIfClosed,
  stopProjectRefactorAuditPoll,
  syncModalBodyLock,
  syncModalBodyScrollLock,
  initDraggableResizableModals,
  handleGlobalKeydown,
};`,
  sandbox
);
const qa = sandbox.__qa;

// --- PROBE 4: XSS-safe rendering of untrusted report markdown & finding fields ---
qa.refAuditUi.project = "demo-app";
qa.refAuditUi.modalOpen = true;
qa.refAuditUi.viewMode = "findings";
qa.refAuditUi.reportData = {
  project: "demo-app",
  content:
    "# Audit\n<script>alert(1)</script>\n" +
    "[evil](javascript:alert(2))\n[data](data:text/html,<b>x</b>)",
  severity_counts: { critical: 1, high: 0, medium: 0, low: 0, info: 0, total: 1 },
  findings: [
    {
      id: "C01-12345678",
      severity: "critical",
      title: '<script>alert("t")</script><img src=x onerror=alert(1)>',
      location: "`src/<svg onload=alert(2)>.py:1-9`",
      category: '<iframe src="javascript:alert(3)">Cat</iframe>',
      body_markdown: 'Bad [link](javascript:alert(4)) and <script>alert(5)</script>',
    },
  ],
};
qa.renderRefactorAuditModalBody();

function collectAllNodes(root, acc = []) {
  for (const c of root.children || []) {
    acc.push(c);
    collectAllNodes(c, acc);
  }
  return acc;
}

for (const mode of ["findings", "full"]) {
  qa.refAuditUi.viewMode = mode;
  qa.renderRefactorAuditModalBody();
  const nodes = collectAllNodes(refBody);
  const badTags = nodes.filter(
    (n) => n.nodeType === 1 && ["SCRIPT", "IFRAME", "IMG", "SVG"].includes(n.tagName)
  );
  assert.strictEqual(
    badTags.length,
    0,
    `Unsafe tags rendered in ${mode}: ${badTags.map((b) => b.tagName)}`
  );
  const badLinks = nodes.filter(
    (n) =>
      n.nodeType === 1 &&
      n.tagName === "A" &&
      /^(javascript|data):/i.test(String(n.getAttribute("href") || ""))
  );
  assert.strictEqual(badLinks.length, 0, `Unsafe link href rendered in ${mode}`);
}

// Hostile friction summary rendered as inert textContent
qa.refLoopUi.project = "demo-app";
qa.applyRefactorAuditLoopData("demo-app", {
  project: "demo-app",
  running: false,
  round: 1,
  max_rounds: 3,
  phase: "failed",
  friction_summary: "<img src=x onerror=alert(9)>",
  history: [],
  active_ticket_keys: [],
});
assert.strictEqual(projLoopStrip.friction.textContent, "<img src=x onerror=alert(9)>");
assert.strictEqual(projLoopStrip.friction.children.length, 0);

// --- PROBE 5A: Maximize / Restore injection & toggle ---
qa.initDraggableResizableModals();
const maxBtn = refHeaderActions.querySelector(".modal-window-max-btn");
assert.ok(maxBtn, "Maximize button was not injected into #ref-audit-modal");
assert.strictEqual(refHeaderActions.children[0], maxBtn);
assert.strictEqual(refHeaderActions.children[1], refClose);
maxBtn.click();
assert.strictEqual(refModal.classList.contains("is-window-maximized"), true);
assert.strictEqual(maxBtn.getAttribute("aria-pressed"), "true");
maxBtn.click();
assert.strictEqual(refModal.classList.contains("is-window-maximized"), false);
assert.strictEqual(maxBtn.getAttribute("aria-pressed"), "false");
refHeader.dispatchEvent("dblclick", { target: refHeader });
assert.strictEqual(refModal.classList.contains("is-window-maximized"), true);
refHeader.dispatchEvent("dblclick", { target: refHeader });
assert.strictEqual(refModal.classList.contains("is-window-maximized"), false);

// --- PROBE 5B: Layered scroll lock & synchronized polling teardown ---
sandbox.state.projectModalOpen = true;
sandbox.state.projectModalProject = "demo-app";
projBackdrop.classList.remove("hidden");
refBackdrop.classList.remove("hidden");
qa.refAuditUi.modalOpen = true;
qa.refAuditUi.project = "demo-app";
qa.syncModalBodyLock();
qa.syncModalBodyScrollLock();
assert.strictEqual(docRoot.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("has-open-modal"), true);

// Start both single-audit poll and loop poll
qa.applyRefactorAuditStatus({ running: true, report_exists: true, severity_counts: { total: 1 } });
qa.applyRefactorAuditLoopData("demo-app", {
  project: "demo-app",
  running: true,
  round: 1,
  max_rounds: 3,
  phase: "auditing",
  history: [],
  active_ticket_keys: [],
});
assert.strictEqual(activeTimers.size, 2);

// Press 'r' while Report Modal is open -> refresh shortcut MUST be suppressed
qa.handleGlobalKeydown({ key: "r", target: bodyEl });
assert.strictEqual(sandbox.refreshCalls, 0);

// First Escape closes Report modal ONLY (Project Overview stays open & locked)
qa.handleGlobalKeydown({ key: "Escape", target: bodyEl });
assert.strictEqual(qa.refAuditUi.modalOpen, false);
assert.strictEqual(refBackdrop.classList.contains("hidden"), true);
assert.strictEqual(sandbox.state.projectModalOpen, true);
assert.strictEqual(docRoot.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("is-modal-open"), true);
assert.strictEqual(bodyEl.classList.contains("has-open-modal"), true);
assert.strictEqual(activeTimers.size, 2);

// Second Escape closes Project Overview -> scroll lock removed & BOTH poll timers torn down!
qa.handleGlobalKeydown({ key: "Escape", target: bodyEl });
assert.strictEqual(sandbox.state.projectModalOpen, false);
assert.strictEqual(docRoot.classList.contains("is-modal-open"), false);
assert.strictEqual(bodyEl.classList.contains("is-modal-open"), false);
assert.strictEqual(bodyEl.classList.contains("has-open-modal"), false);
assert.strictEqual(activeTimers.size, 0);

console.log("GODEL_FRONTEND_PROBES_OK");
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(app_js),
            str(STATIC_DIR / "js" / "audit-modal-shared.js"),
            str(STATIC_DIR / "js" / "refactor-audit.js"),
            str(STATIC_DIR / "js" / "audit-loop-shared.js"),
            str(STATIC_DIR / "js" / "refactor-audit-loop.js"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node GÖDEL harness failed:\n{proc.stdout}\n{proc.stderr}"
    assert "GODEL_FRONTEND_PROBES_OK" in proc.stdout
