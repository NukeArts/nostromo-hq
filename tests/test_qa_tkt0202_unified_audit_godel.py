"""Adversarial GÖDEL Check regression tests for TKT-0202 unified audit pipelines."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._audit_base import _BaseAuditManager
from nostromo_hq.collectors._audit_loop_base import _BaseAuditLoopManager
from nostromo_hq.collectors._loop_resume import NON_TERMINAL_PHASES
from nostromo_hq.collectors.refactor_audit import RefactorAuditError, RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import SecurityAuditError, SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import get_bundled_css, get_bundled_js

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

_REPORT_MD = """# Audit Report

#### [CRITICAL] Secret exposure in logs
- **Location:** `src/auth.py:19`
- **Category:** Sensitive Data
- **Root Cause:** Raw token logged on retry.
"""


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (Path.home() / ".cache" / "uv", Path("/usr/local/bin"), Path("/usr/bin")):
        if root.exists():
            for match in sorted(root.rglob("playwright/driver/node")):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def _make_settings(tmp_path: Path) -> DashboardSettings:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    return DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Restart-Resume at round == max_rounds Zombie Running Deadlock
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("loop_cls", "loops_dir_attr"),
    [
        (SecurityAuditLoopManager, "security_loops_dir"),
        (RefactorAuditLoopManager, "refactor_loops_dir"),
    ],
)
@pytest.mark.parametrize("resume_case", ["waiting_crews_at_cap", "fixing_at_cap"])
def test_godel_loop_resume_at_max_rounds_never_leaves_zombie_running_state(
    tmp_path: Path,
    loop_cls: type[_BaseAuditLoopManager],
    loops_dir_attr: str,
    resume_case: str,
) -> None:
    """Resuming a waiting_crews/fixing loop at round == max_rounds must finalize cleanly.

    Invariant: When _run_loop_worker exits, running MUST be False, phase MUST be terminal,
    is_running() MUST be False, and list_active_runs() MUST be empty (never a zombie 409 lock).
    """
    settings = _make_settings(tmp_path)
    loops_dir: Path = getattr(settings, loops_dir_attr)
    loops_dir.mkdir(parents=True, exist_ok=True)

    if resume_case == "waiting_crews_at_cap":
        # Also covers raw round > default max_rounds clamped by build_resumed_loop_state.
        persisted: dict[str, Any] = {
            "project": "demo-app",
            "running": True,
            "resume_on_restart": True,
            "round": 3,
            "max_rounds": 3,
            "phase": "waiting_crews",
            "target_severity": "high",
            "stop_on_no_progress": True,
            "active_ticket_keys": ["TKT-9101"],
            "history": [
                {
                    "round": 3,
                    "counts": {
                        "critical": 1,
                        "high": 0,
                        "medium": 0,
                        "low": 0,
                        "info": 0,
                        "total": 1,
                    },
                    "matching_count": 1,
                    "finding_ids": ["C01-deadbeef"],
                    "ticket_keys": ["TKT-9101"],
                }
            ],
            "stop_requested": False,
        }
    else:
        persisted = {
            "project": "demo-app",
            "running": True,
            "resume_on_restart": True,
            "round": 3,
            "max_rounds": 3,
            "phase": "fixing",
            "target_severity": "high",
            "stop_on_no_progress": True,
            "active_ticket_keys": [],
            "history": [
                {
                    "round": 3,
                    "counts": {
                        "critical": 1,
                        "high": 0,
                        "medium": 0,
                        "low": 0,
                        "info": 0,
                        "total": 1,
                    },
                    "matching_count": 1,
                    "finding_ids": ["C01-deadbeef"],
                    "ticket_keys": [],
                }
            ],
            "stop_requested": False,
        }

    (loops_dir / "demo-app.json").write_text(json.dumps(persisted), encoding="utf-8")

    mgr = loop_cls(
        settings,
        audit_runner=lambda _p, _d, _r: (0, ""),
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": ["TKT-9102"]},
        ticket_poller=lambda _p, keys: {k: "done" for k in keys},
        poll_interval_sec=0.01,
    )
    try:
        resumed = mgr.resume_interrupted_loops()
        assert resumed == ["demo-app"]

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            st = mgr.get_status("demo-app")
            if not st["running"]:
                break
            time.sleep(0.02)

        final_st = mgr.get_status("demo-app")
        assert final_st["running"] is False, (
            f"{loop_cls.__name__} ({resume_case}) left zombie running=True "
            f"in phase={final_st['phase']!r}"
        )
        assert final_st["phase"] not in NON_TERMINAL_PHASES
        assert mgr.is_running("demo-app") is False
        assert mgr.list_active_runs() == []
    finally:
        mgr.shutdown()


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: audit-loop-shared.js toggleLoop() Permanent busyAction Deadlock
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wrapper_js", "ui_name", "toggle_fn", "audit_ui_name"),
    [
        ("security-audit-loop.js", "secLoopUi", "toggleSecurityAuditLoop", "secAuditUi"),
        ("refactor-audit-loop.js", "refLoopUi", "toggleRefactorAuditLoop", "refAuditUi"),
    ],
)
def test_godel_audit_loop_toggle_never_deadlocks_busy_action_on_project_mismatch(
    wrapper_js: str,
    ui_name: str,
    toggle_fn: str,
    audit_ui_name: str,
) -> None:
    """toggleLoop() must sync ui.project and clear ui.busyAction on unset/stale project."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_loop_js = STATIC_DIR / "js" / "audit-loop-shared.js"
    domain_loop_js = STATIC_DIR / "js" / wrapper_js

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");
const uiName = process.argv[3];
const toggleFn = process.argv[4];
const auditUiName = process.argv[5];

const fetchCalls = [];
const sandbox = {
  els: {},
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  [auditUiName]: { modalOpen: true, project: "proj-b" },
  window: { setInterval: () => 1, clearInterval() {} },
  el: () => ({}),
  clearNode: () => {},
  replaceNodeChildren: () => {},
  setCustomTooltip: () => {},
  fetch: async (url, opts) => {
    fetchCalls.push({ url, method: opts && opts.method });
    const isStop = url.endsWith("/stop");
    const project = url.includes("proj-b") ? "proj-b" : "proj-a";
    return {
      ok: true,
      status: 200,
      json: async () => ({
        project,
        running: !isStop,
        phase: isStop ? "stopped" : "auditing",
        round: 1,
        max_rounds: 3,
        target_severity: "medium",
        history: [],
        active_ticket_keys: [],
      }),
    };
  },
};

vm.createContext(sandbox);
vm.runInContext(src + `\nthis.__api = { ui: ${uiName}, toggle: ${toggleFn} };`, sandbox);
const api = sandbox.__api;

(async () => {
  // Case A: toggleLoop() invoked before loadLoop() set ui.project
  assert.strictEqual(api.ui.project, null);
  await api.toggle();
  assert.strictEqual(
    api.ui.busyAction,
    null,
    "Case A deadlocked: ui.busyAction remained " + api.ui.busyAction
  );
  assert.strictEqual(api.ui.project, "proj-a");
  assert.ok(api.ui.loopData && api.ui.loopData.running === true, "Case A dropped server loopData");

  // Case B: surfaceHint === 'audit' with auditUi.project ('proj-b') != ui.project ('proj-a')
  await api.toggle("audit");
  assert.strictEqual(
    api.ui.busyAction,
    null,
    "Case B deadlocked: ui.busyAction remained " + api.ui.busyAction
  );
  assert.strictEqual(api.ui.project, "proj-b");
  assert.ok(api.ui.loopData && api.ui.loopData.project === "proj-b", "Case B dropped proj-b data");

  console.log("LOOP_TOGGLE_NO_DEADLOCK_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(shared_loop_js),
            str(domain_loop_js),
            ui_name,
            toggle_fn,
            audit_ui_name,
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Node VM check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "LOOP_TOGGLE_NO_DEADLOCK_OK" in proc.stdout


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Symlink Race During Active Loop + Symlinked Report & Fix Guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mgr_cls", "loop_cls", "err_cls", "report_name"),
    [
        (SecurityAuditManager, SecurityAuditLoopManager, SecurityAuditError, "SECURITY_AUDIT.md"),
        (RefactorAuditManager, RefactorAuditLoopManager, RefactorAuditError, "REFACTOR_AUDIT.md"),
    ],
)
def test_godel_symlink_race_during_active_loop_and_report_symlink_rejection(
    tmp_path: Path,
    mgr_cls: type[_BaseAuditManager],
    loop_cls: type[_BaseAuditLoopManager],
    err_cls: type[Exception],
    report_name: str,
) -> None:
    """Symlink swaps mid-loop or symlinked report files must be rejected without leaking content."""
    settings = _make_settings(tmp_path)
    proj_dir = settings.workspace_dir / "demo-app"
    outside = tmp_path / "outside-secret"
    outside.mkdir()
    outside_report = outside / report_name
    outside_report.write_text(_REPORT_MD, encoding="utf-8")

    # (a) Symlinked report file inside a real .agent-board directory
    board = proj_dir / ".agent-board"
    board.mkdir()
    os.symlink(outside_report, board / report_name)

    mgr = mgr_cls(settings)
    st = mgr.get_status("demo-app")
    assert st["report_exists"] is False
    assert st["severity_counts"] is None

    with pytest.raises(err_cls) as rep_exc:
        mgr.get_report("demo-app")
    assert rep_exc.value.status_code == 404

    created_tickets: list[str] = []
    with pytest.raises(err_cls) as fix_exc:
        mgr.create_fix_tickets(
            "demo-app",
            scope="all",
            tickets_loader=list,
            ticket_creator=lambda **kw: created_tickets.append(str(kw)),
        )
    assert fix_exc.value.status_code == 404
    assert created_tickets == []

    # (b) Symlinked .agent-board blocks create_fix_tickets with HTTP 400 and creates 0 tickets
    (board / report_name).unlink()
    board.rmdir()
    os.symlink(outside, board)
    with pytest.raises(err_cls) as board_exc:
        mgr.create_fix_tickets(
            "demo-app",
            scope="all",
            tickets_loader=list,
            ticket_creator=lambda **kw: created_tickets.append(str(kw)),
        )
    assert board_exc.value.status_code == 400
    assert created_tickets == []

    # (c) Mid-loop symlink race: .agent-board starts real, gets swapped to symlink during audit
    board.unlink()
    board.mkdir()

    def race_audit(_proj: str, pdir: Path, _round: int) -> tuple[int, str]:
        target_board = pdir / ".agent-board"
        if target_board.is_dir() and not target_board.is_symlink():
            target_board.rmdir()
            os.symlink(outside, target_board)
        return 0, ""

    loop_mgr = loop_cls(
        settings,
        audit_runner=race_audit,
        fix_dispatcher=lambda *_a: {"ticket_keys": ["TKT-SHOULD-NOT-RUN"]},
        ticket_poller=lambda _p, ks: {k: "done" for k in ks},
        poll_interval_sec=0.01,
    )
    try:
        loop_mgr.start_loop("demo-app", target_severity="high", max_rounds=2)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            lst = loop_mgr.get_status("demo-app")
            if not lst["running"]:
                break
            time.sleep(0.02)

        final_lst = loop_mgr.get_status("demo-app")
        assert final_lst["running"] is False
        assert final_lst["phase"] == "failed"
        assert "symlink" in str(final_lst["last_error"]).lower()
        assert final_lst["history"] == []
    finally:
        loop_mgr.shutdown()


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Strict HTTP 400/413/415 Boundary Paradoxes (bool-as-int, JSON)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slug", "loop_start_path"),
    [
        ("security-audit", "/api/projects/demo-app/security-audit/loop"),
        ("refactor-audit", "/api/projects/demo-app/refactor-audit/loop/start"),
    ],
)
def test_godel_strict_http_validation_boundary_paradoxes(
    tmp_path: Path,
    slug: str,
    loop_start_path: str,
) -> None:
    """Verify bool-as-int max_rounds, invalid JSON, non-object JSON, 415, and 413 on both stacks."""
    settings = _make_settings(tmp_path)
    board = settings.workspace_dir / "demo-app" / ".agent-board"
    board.mkdir(parents=True)
    (board / "SECURITY_AUDIT.md").write_text(_REPORT_MD, encoding="utf-8")
    (board / "REFACTOR_AUDIT.md").write_text(_REPORT_MD, encoding="utf-8")

    client = TestClient(create_app(settings))

    # Malformed JSON & non-object JSON array must be HTTP 400 (no silent fallback)
    resp_bad_json = client.post(
        f"/api/projects/demo-app/{slug}",
        content=b"{not-valid-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp_bad_json.status_code == 400

    resp_array = client.post(f"/api/projects/demo-app/{slug}", json=["file_tickets"])
    assert resp_array.status_code == 400

    # Wrong Content-Type with non-empty body -> HTTP 415
    resp_415 = client.post(
        f"/api/projects/demo-app/{slug}/fix",
        content=b"scope=all",
        headers={"Content-Type": "text/plain"},
    )
    assert resp_415.status_code == 415

    # Oversized >64 KiB payload -> HTTP 413
    oversized = json.dumps({"scope": "a" * (65 * 1024)}).encode("utf-8")
    resp_413 = client.post(
        f"/api/projects/demo-app/{slug}/fix",
        content=oversized,
        headers={"Content-Type": "application/json"},
    )
    assert resp_413.status_code == 413

    # Empty body or whitespace-only scope on /fix -> HTTP 400
    assert client.post(f"/api/projects/demo-app/{slug}/fix").status_code == 400
    assert (
        client.post(f"/api/projects/demo-app/{slug}/fix", json={"scope": "   "}).status_code == 400
    )

    # Python bool subclass-of-int paradox: max_rounds: True MUST be rejected with HTTP 400
    for bad_loop in (
        {"max_rounds": True},
        {"max_rounds": False},
        {"max_rounds": 0},
        {"max_rounds": 6},
        {"target_severity": ""},
        {"target_severity": "critical"},
        {"stop_on_no_progress": "false"},
    ):
        resp = client.post(loop_start_path, json=bad_loop)
        assert resp.status_code == 400, f"Expected 400 for {loop_start_path} {bad_loop!r}"


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Frontend Modal Out-of-Order Error Race & Mid-Flight Fix Switch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wrapper_js", "ui_name", "open_fn", "close_fn", "dispatch_fn", "dom_prefix"),
    [
        (
            "security-audit-modal.js",
            "secAuditUi",
            "openProjectSecurityAuditReport",
            "closeSecurityAuditModal",
            "dispatchSecurityAuditFix",
            "secAudit",
        ),
        (
            "refactor-audit.js",
            "refAuditUi",
            "openProjectRefactorAuditReport",
            "closeRefactorAuditModal",
            "dispatchRefactorAuditFix",
            "refAudit",
        ),
    ],
)
def test_godel_modal_async_error_race_and_mid_flight_fix_project_switch(
    wrapper_js: str,
    ui_name: str,
    open_fn: str,
    close_fn: str,
    dispatch_fn: str,
    dom_prefix: str,
) -> None:
    """Late errors or mid-flight fix replies from a prior project must not corrupt the modal."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_modal_js = STATIC_DIR / "js" / "audit-modal-shared.js"
    domain_modal_js = STATIC_DIR / "js" / wrapper_js

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");
const uiName = process.argv[3];
const openFn = process.argv[4];
const closeFn = process.argv[5];
const dispatchFn = process.argv[6];
const domPrefix = process.argv[7];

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
  constructor(tag = "div", cls = "", text = "") {
    this.tagName = tag.toUpperCase();
    this.classList = new ClassList(cls);
    this.textContent = text;
    this.attrs = Object.create(null);
    this.children = [];
    this.disabled = false;
  }
  get className() { return Array.from(this.classList._set).join(" "); }
  set className(v) { this.classList = new ClassList(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
  focus() {}
  querySelectorAll() { return []; }
}

const pending = [];
const backdrop = new Elem("div", "project-modal-backdrop hidden");
const modal = new Elem("div", "project-modal");
const badge = new Elem("span");
const updated = new Elem("span");
const feedback = new Elem("div", "alert-banner hidden");
const body = new Elem("div");

const sandbox = {
  els: {
    [domPrefix + "Backdrop"]: backdrop,
    [domPrefix + "Modal"]: modal,
    [domPrefix + "ProjectBadge"]: badge,
    [domPrefix + "UpdatedMeta"]: updated,
    [domPrefix + "Feedback"]: feedback,
    [domPrefix + "Body"]: body,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  lastModalWindowInteractAt: 0,
  document: { createElement: (t) => new Elem(t) },
  window: { setInterval: () => 1, clearInterval() {} },
  el: (t, c, x) => new Elem(t, c, x),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  replaceNodeChildren: (n, ...kids) => { n.children = kids; },
  renderMarkdownToFragment: (md) => new Elem("div", "", md),
  setCustomTooltip() {},
  hideDarkTooltip() {},
  syncModalBodyLock() {},
  syncModalBodyScrollLock() {},
  getLiveCrewRuns: () => [],
  fetch: (url, opts) =>
    new Promise((resolve, reject) => pending.push({ url, opts, resolve, reject })),
};

vm.createContext(sandbox);
vm.runInContext(
  src +
    `\nthis.__api = { ui: ${uiName}, open: ${openFn}, close: ${closeFn}, ` +
    `dispatch: ${dispatchFn} };`,
  sandbox
);
const api = sandbox.__api;

const okReport = (project) => ({
  ok: true,
  status: 200,
  json: async () => ({
    project,
    updated_at: "2026-12-14T11:00:00Z",
    content: "# Report " + project,
    severity_counts: { critical: 1, high: 0, medium: 0, low: 0, info: 0, total: 1 },
    findings: [
      {
        id: "C01-deadbeef",
        severity: "critical",
        title: "Issue in " + project,
        body_markdown: "Fix",
      },
    ],
  }),
});

(async () => {
  // 1. proj-a opens, switches to proj-b, proj-b succeeds, THEN proj-a rejects with HTTP 500
  const pA = api.open("proj-a");
  const pB = api.open("proj-b");
  pending[1].resolve(okReport("proj-b"));
  await pB;
  pending[0].resolve({
    ok: false,
    status: 500,
    json: async () => ({ detail: "Stale proj-a failure" }),
  });
  await pA;

  assert.strictEqual(api.ui.project, "proj-b");
  assert.strictEqual(api.ui.reportData.project, "proj-b");
  assert.strictEqual(
    feedback.classList.contains("hidden"),
    true,
    "Stale error leaked into feedback banner"
  );

  // 2. Mid-flight dispatchFix on proj-b while switching to proj-c
  const pFix = api.dispatch({ findingIds: ["C01-deadbeef"], startCrew: false });
  assert.strictEqual(api.ui.busyAction, true);
  const pC = api.open("proj-c");
  const fixReq = pending[2];
  const cReq = pending[3];
  cReq.resolve(okReport("proj-c"));
  await pC;
  fixReq.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      created_count: 1,
      reused_count: 0,
      started_count: 0,
      queued_count: 0,
      items: [{ ticket_key: "TKT-OLD" }],
    }),
  });
  await pFix;

  assert.strictEqual(api.ui.project, "proj-c");
  assert.strictEqual(api.ui.reportData.project, "proj-c");
  assert.strictEqual(api.ui.busyAction, false, "busyAction leaked after project switch");
  assert.strictEqual(
    feedback.classList.contains("hidden"),
    true,
    "Stale fix banner leaked into proj-c"
  );

  // 3. Open then close BEFORE fetch resolves -> reportData remains null
  const pD = api.open("proj-d");
  api.close({ restoreFocus: false });
  pending[4].resolve(okReport("proj-d"));
  await pD;
  assert.strictEqual(api.ui.modalOpen, false);
  assert.strictEqual(api.ui.reportData, null);

  console.log("MODAL_RACE_GUARDS_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [
            node,
            "-e",
            script,
            str(shared_modal_js),
            str(domain_modal_js),
            ui_name,
            open_fn,
            close_fn,
            dispatch_fn,
            dom_prefix,
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Node VM check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "MODAL_RACE_GUARDS_OK" in proc.stdout


# ---------------------------------------------------------------------------
# GÖDEL Probe 6: Assembled CSS Cascade Order & Assembled JS Syntax/Symbols
# ---------------------------------------------------------------------------


def test_godel_assembled_css_cascade_order_and_js_bundle_syntax(tmp_path: Path) -> None:
    """Assembled CSS preserves Refactor violet override order; assembled JS passes node --check."""
    bundled_css = get_bundled_css(STATIC_DIR)
    assert bundled_css is not None
    css_text = bundled_css[0].decode("utf-8")

    shared_idx = css_text.index(".audit-loop-phase-badge.is-running")
    sec_idx = css_text.index(".sec-loop-phase-badge.is-running")
    ref_idx = css_text.index(".ref-loop-phase-badge.is-running")
    assert shared_idx < sec_idx < ref_idx, "CSS cascade order broken for loop phase badge accents"

    shared_filter_idx = css_text.index(
        ".sec-audit-filter-btn.is-active, .ref-audit-filter-btn.is-active"
    )
    ref_filter_idx = css_text.index(".ref-audit-filter-btn.is-active {")
    assert shared_filter_idx < ref_filter_idx, (
        "CSS cascade order broken for refactor filter active accent"
    )

    bundled_js = get_bundled_js(STATIC_DIR)
    assert bundled_js is not None
    js_text = bundled_js[0].decode("utf-8")
    for required_symbol in (
        "function createAuditLoopController(",
        "function createAuditModalController(",
        "function openProjectSecurityAuditReport(",
        "function closeSecurityAuditModal(",
        "function loadProjectSecurityAuditLoop(",
        "function toggleSecurityAuditLoop(",
        "function openProjectRefactorAuditReport(",
        "function closeRefactorAuditModal(",
        "function loadProjectRefactorAuditLoop(",
        "function toggleRefactorAuditLoop(",
    ):
        assert required_symbol in js_text, f"Missing symbol in assembled app.js: {required_symbol}"

    node = _find_node_binary()
    if node is not None:
        js_tmp = tmp_path / "assembled-app.js"
        js_tmp.write_text(js_text, encoding="utf-8")
        proc = subprocess.run(
            [node, "--check", str(js_tmp)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert proc.returncode == 0, f"Assembled app.js syntax check failed:\n{proc.stderr}"
