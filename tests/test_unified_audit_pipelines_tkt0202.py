"""Regression and GÖDEL Check tests for TKT-0202 unified Security & Refactor Audit pipelines."""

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
from nostromo_hq.collectors import (
    _audit_base,
    _audit_loop_base,
    refactor_audit,
    refactor_audit_loop,
    security_audit,
    security_audit_loop,
)
from nostromo_hq.collectors._audit_base import AuditSpec, _BaseAuditManager
from nostromo_hq.collectors._audit_loop_base import AuditLoopConfig, _BaseAuditLoopManager
from nostromo_hq.collectors.refactor_audit import RefactorAuditError, RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import SecurityAuditError, SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.routes import register_refactor_audit_routes, register_security_audit_routes
from nostromo_hq.static_assets import get_bundled_css, get_bundled_js

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src" / "nostromo_hq"
STATIC_DIR = SRC_DIR / "static"

_SAMPLE_REPORT = """# Audit Report

#### [CRITICAL] Unsafe path handling
- **Location:** `src/app.py:42`
- **Category:** Path Traversal
- **Root Cause:** Unvalidated relative segment.

#### [MEDIUM] Repeated helper logic
- **Location:** `src/utils.py:10`
- **Category:** Duplication
- **Root Cause:** Copy-pasted parser.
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


def _srgb_channel(hex_byte: int) -> float:
    c = hex_byte / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    def _lum(h: str) -> float:
        h = h.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return 0.2126 * _srgb_channel(r) + 0.7152 * _srgb_channel(g) + 0.0722 * _srgb_channel(b)

    l1, l2 = _lum(fg_hex), _lum(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------------------
# 1. Shared Backend Architecture & Symlink Parity
# ---------------------------------------------------------------------------


def test_shared_base_inheritance_and_no_duplicate_loop_state_helpers() -> None:
    """Both managers and loops inherit shared bases; refactor_audit_loop has no inline copies."""
    assert issubclass(SecurityAuditManager, _BaseAuditManager)
    assert issubclass(RefactorAuditManager, _BaseAuditManager)
    assert isinstance(SecurityAuditManager.AUDIT_SPEC, AuditSpec)
    assert isinstance(RefactorAuditManager.AUDIT_SPEC, AuditSpec)
    assert SecurityAuditManager.AUDIT_SPEC.bump_high_plus is True
    assert RefactorAuditManager.AUDIT_SPEC.bump_high_plus is False

    assert issubclass(SecurityAuditLoopManager, _BaseAuditLoopManager)
    assert issubclass(RefactorAuditLoopManager, _BaseAuditLoopManager)
    assert isinstance(SecurityAuditLoopManager.LOOP_CONFIG, AuditLoopConfig)
    assert isinstance(RefactorAuditLoopManager.LOOP_CONFIG, AuditLoopConfig)

    # Ensure decomposed worker methods exist on base and duplicate inline helpers are gone.
    for method_name in (
        "_resume_previous_round",
        "_run_audit_round",
        "_dispatch_and_wait_round",
    ):
        assert hasattr(_BaseAuditLoopManager, method_name)

    ref_loop_src = Path(refactor_audit_loop.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "def _utc_iso(",
        "def _default_state(",
        "def _sanitize_loaded_state(",
        "def resume_interrupted_loops(",
    ):
        assert forbidden not in ref_loop_src

    # Security routes moved out of routes/projects.py into routes/security_audit.py.
    assert callable(register_security_audit_routes)
    assert callable(register_refactor_audit_routes)
    projects_routes_src = (SRC_DIR / "routes" / "projects.py").read_text(encoding="utf-8")
    assert "/security-audit" not in projects_routes_src


@pytest.mark.parametrize(
    ("mgr_cls", "err_cls", "report_name", "slug"),
    [
        (SecurityAuditManager, SecurityAuditError, "SECURITY_AUDIT.md", "security-audit"),
        (RefactorAuditManager, RefactorAuditError, "REFACTOR_AUDIT.md", "refactor-audit"),
    ],
)
def test_symlinked_agent_board_rejected_identically_for_security_and_refactor(
    tmp_path: Path,
    mgr_cls: type[_BaseAuditManager],
    err_cls: type[Exception],
    report_name: str,
    slug: str,
) -> None:
    """Both Security and Refactor managers reject symlinked .agent-board in status & report."""
    settings = _make_settings(tmp_path)
    outside = tmp_path / "outside-board"
    outside.mkdir()
    (outside / report_name).write_text(_SAMPLE_REPORT, encoding="utf-8")

    proj_dir = settings.workspace_dir / "demo-app"
    os.symlink(outside, proj_dir / ".agent-board")

    mgr = mgr_cls(settings)
    status = mgr.get_status("demo-app")
    assert status["report_exists"] is False
    assert status["severity_counts"] is None

    with pytest.raises(err_cls) as exc_info:
        mgr.get_report("demo-app")
    assert exc_info.value.status_code == 400

    # Verify via HTTP routes as well.
    client = TestClient(create_app(settings))
    st_resp = client.get(f"/api/projects/demo-app/{slug}")
    assert st_resp.status_code == 200
    assert st_resp.json()["report_exists"] is False

    rep_resp = client.get(f"/api/projects/demo-app/{slug}/report")
    assert rep_resp.status_code == 400
    assert "symlinked .agent-board" in rep_resp.json()["detail"].lower()


def test_auto_bump_restricted_to_security_critical_high_only(tmp_path: Path) -> None:
    """Only Security Critical/High auto-bumps; Security Medium and all Refactor stay unbumped."""
    settings = _make_settings(tmp_path)
    board = settings.workspace_dir / "demo-app" / ".agent-board"
    board.mkdir(parents=True)
    (board / "SECURITY_AUDIT.md").write_text(_SAMPLE_REPORT, encoding="utf-8")
    (board / "REFACTOR_AUDIT.md").write_text(_SAMPLE_REPORT, encoding="utf-8")

    seq = 0

    def fake_creator(**_kwargs: Any) -> Any:
        nonlocal seq
        seq += 1

        class _Tkt:
            ticket_key = f"TKT-90{seq:02d}"

        return _Tkt()

    sec_bumped: list[str] = []
    sec_mgr = SecurityAuditManager(settings)
    sec_res = sec_mgr.create_fix_tickets(
        "demo-app",
        scope="all",
        start_crew=True,
        tickets_loader=list,
        ticket_creator=fake_creator,
        ticket_bumper=lambda key: sec_bumped.append(key),
    )
    assert len(sec_res["items"]) == 2
    assert sec_bumped == [sec_res["items"][0]["ticket_key"]]

    ref_bumped: list[str] = []
    ref_mgr = RefactorAuditManager(settings)
    ref_res = ref_mgr.create_fix_tickets(
        "demo-app",
        scope="all",
        start_crew=True,
        tickets_loader=list,
        ticket_creator=fake_creator,
        ticket_bumper=lambda key: ref_bumped.append(key),
    )
    assert len(ref_res["items"]) == 2
    assert ref_bumped == []


# ---------------------------------------------------------------------------
# 2. Strict HTTP 400 Payload Validation Parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("slug", ["security-audit", "refactor-audit"])
def test_strict_http_400_validation_parity_across_security_and_refactor_routes(
    tmp_path: Path,
    slug: str,
) -> None:
    """Invalid field types return HTTP 400 identically on Security and Refactor endpoints."""
    settings = _make_settings(tmp_path)
    board = settings.workspace_dir / "demo-app" / ".agent-board"
    board.mkdir(parents=True)
    (board / "SECURITY_AUDIT.md").write_text(_SAMPLE_REPORT, encoding="utf-8")
    (board / "REFACTOR_AUDIT.md").write_text(_SAMPLE_REPORT, encoding="utf-8")

    client = TestClient(create_app(settings))

    # POST /{slug}/fix strict type validation
    bad_fix_payloads: list[dict[str, Any]] = [
        {"finding_ids": "C01-deadbeef"},
        {"finding_ids": 123},
        {"all_high_plus": "false"},
        {"all_high_plus": 1},
        {"scope": 42},
        {"scope": ["all"]},
        {"start_crew": "true"},
        {"start_crew": 0},
    ]
    for payload in bad_fix_payloads:
        resp = client.post(f"/api/projects/demo-app/{slug}/fix", json=payload)
        assert resp.status_code == 400, (
            f"Expected 400 for {slug}/fix {payload!r}, got {resp.status_code}"
        )

    # POST /{slug} strict file_tickets boolean validation
    for bad_val in ("true", 1, ["yes"]):
        resp = client.post(f"/api/projects/demo-app/{slug}", json={"file_tickets": bad_val})
        assert resp.status_code == 400

    # POST loop start strict stop_on_no_progress boolean validation (preserving distinct URLs!)
    loop_start_url = (
        "/api/projects/demo-app/security-audit/loop"
        if slug == "security-audit"
        else "/api/projects/demo-app/refactor-audit/loop/start"
    )
    for bad_stop in ("false", 0, []):
        resp = client.post(loop_start_url, json={"stop_on_no_progress": bad_stop})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. Decomposed Loop Round Transitions & Restart-Resume for Both Subclasses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("loop_cls", "report_name", "loops_dir_attr"),
    [
        (SecurityAuditLoopManager, "SECURITY_AUDIT.md", "security_loops_dir"),
        (RefactorAuditLoopManager, "REFACTOR_AUDIT.md", "refactor_loops_dir"),
    ],
)
def test_decomposed_loop_round_transitions_and_fixing_restart_resume(
    tmp_path: Path,
    loop_cls: type[_BaseAuditLoopManager],
    report_name: str,
    loops_dir_attr: str,
) -> None:
    """Verify _resume_previous_round, _run_audit_round, and _dispatch_and_wait_round."""
    settings = _make_settings(tmp_path)
    board = settings.workspace_dir / "demo-app" / ".agent-board"
    board.mkdir(parents=True)

    # Seed a persisted loop interrupted mid-`fixing` before any tickets were created.
    loops_dir: Path = getattr(settings, loops_dir_attr)
    loops_dir.mkdir(parents=True, exist_ok=True)
    persisted = {
        "project": "demo-app",
        "running": True,
        "resume_on_restart": True,
        "round": 1,
        "max_rounds": 3,
        "phase": "fixing",
        "target_severity": "high",
        "stop_on_no_progress": True,
        "active_ticket_keys": [],
        "history": [
            {
                "round": 1,
                "counts": {"critical": 1, "high": 0, "medium": 0, "low": 0, "info": 0, "total": 1},
                "matching_count": 1,
                "finding_ids": ["C01-deadbeef"],
                "ticket_keys": [],
            }
        ],
        "stop_requested": False,
        "started_at": "2026-12-14T10:00:00Z",
        "updated_at": "2026-12-14T10:01:00Z",
    }
    (loops_dir / "demo-app.json").write_text(json.dumps(persisted), encoding="utf-8")

    dispatched: list[tuple[str, str, list[str]]] = []
    audited_rounds: list[int] = []

    def fake_dispatch(proj: str, sev: str, fids: list[str]) -> dict[str, Any]:
        dispatched.append((proj, sev, list(fids)))
        return {"ticket_keys": ["TKT-7777"]}

    def fake_audit(_proj: str, proj_dir: Path, round_num: int) -> tuple[int, str]:
        audited_rounds.append(round_num)
        # Round 2 re-audit comes back clean!
        (proj_dir / ".agent-board" / report_name).write_text(
            "# Clean\nNo findings.\n", encoding="utf-8"
        )
        return 0, ""

    def fake_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        return {k: "done" for k in keys}

    mgr = loop_cls(
        settings,
        audit_runner=fake_audit,
        fix_dispatcher=fake_dispatch,
        ticket_poller=fake_poll,
        poll_interval_sec=0.01,
    )
    try:
        resumed = mgr.resume_interrupted_loops()
        assert resumed == ["demo-app"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            st = mgr.get_status("demo-app")
            if not st["running"]:
                break
            time.sleep(0.02)

        final_st = mgr.get_status("demo-app")
        assert final_st["running"] is False
        assert final_st["phase"] == "clean"
        assert dispatched == [("demo-app", "high", ["C01-deadbeef"])]
        assert audited_rounds == [2]
        assert final_st["history"][0]["ticket_keys"] == ["TKT-7777"]
        assert final_st["history"][1]["round"] == 2
        assert final_st["history"][1]["matching_count"] == 0
    finally:
        mgr.shutdown()


def test_direct_base_round_helpers_fail_cleanly_on_empty_dispatch(tmp_path: Path) -> None:
    """_dispatch_and_wait_round finalizes to failed with domain-specific ticket noun."""
    settings = _make_settings(tmp_path)
    mgr = SecurityAuditLoopManager(
        settings,
        fix_dispatcher=lambda _p, _s, _ids: {"ticket_keys": []},
        poll_interval_sec=0.01,
    )
    with mgr._lock:
        mgr._states["demo-app"] = {
            "project": "demo-app",
            "running": True,
            "round": 1,
            "max_rounds": 3,
            "phase": "auditing",
            "target_severity": "high",
            "stop_on_no_progress": True,
            "history": [],
            "active_ticket_keys": [],
            "stop_requested": False,
        }
        mgr._active_tokens["demo-app"] = "tok-1"

    ok = mgr._dispatch_and_wait_round(
        "demo-app",
        "tok-1",
        1,
        "high",
        ["C01-deadbeef"],
        threading.Event(),
    )
    assert ok is False
    st = mgr.get_status("demo-app")
    assert st["phase"] == "failed"
    assert "remediation tickets" in str(st["last_error"])


def test_resumed_cap_allows_restart_and_preserve_shutdown_survives_finally(
    tmp_path: Path,
) -> None:
    """Resuming at max_rounds finalizes cleanly without locking future runs or breaking preserve."""
    settings = _make_settings(tmp_path)
    settings.security_loops_dir.mkdir(parents=True, exist_ok=True)
    persisted_in = {
        "project": "demo-app",
        "running": True,
        "resume_on_restart": True,
        "round": 3,
        "max_rounds": 3,
        "phase": "waiting_crews",
        "target_severity": "high",
        "active_ticket_keys": ["TKT-9001"],
        "history": [],
        "stop_requested": False,
    }
    (settings.security_loops_dir / "demo-app.json").write_text(
        json.dumps(persisted_in), encoding="utf-8"
    )
    entered_wait, release_wait = threading.Event(), threading.Event()

    def gated_poll(_proj: str, keys: list[str]) -> dict[str, str]:
        entered_wait.set()
        return {k: ("done" if release_wait.is_set() else "in_progress") for k in keys}

    mgr1 = SecurityAuditLoopManager(settings, ticket_poller=gated_poll, poll_interval_sec=0.01)
    try:
        assert mgr1.resume_interrupted_loops() == ["demo-app"]
        assert entered_wait.wait(timeout=2.0)
        mgr1.shutdown(preserve_for_resume=True)
        time.sleep(0.05)
        saved = json.loads((settings.security_loops_dir / "demo-app.json").read_text("utf-8"))
        assert saved["running"] is True and saved["resume_on_restart"] is True
    finally:
        mgr1.shutdown(preserve_for_resume=True)

    release_wait.set()
    (settings.workspace_dir / "demo-app" / ".agent-board").mkdir(parents=True, exist_ok=True)

    def clean_audit(_proj: str, pdir: Path, _rnd: int) -> tuple[int, str]:
        (pdir / ".agent-board" / "SECURITY_AUDIT.md").write_text("# Clean\n", encoding="utf-8")
        return 0, ""

    mgr2 = SecurityAuditLoopManager(
        settings,
        audit_runner=clean_audit,
        ticket_poller=lambda _p, ks: {k: "done" for k in ks},
        poll_interval_sec=0.01,
    )
    try:
        assert mgr2.resume_interrupted_loops() == ["demo-app"]
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and mgr2.get_status("demo-app")["running"]:
            time.sleep(0.02)
        st = mgr2.get_status("demo-app")
        assert st["running"] is False and st["phase"] == "max_rounds_reached"
        mgr2.start_loop("demo-app", target_severity="high", max_rounds=2)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and mgr2.get_status("demo-app")["running"]:
            time.sleep(0.02)
        assert mgr2.get_status("demo-app")["phase"] == "clean"
    finally:
        mgr2.shutdown()


# ---------------------------------------------------------------------------
# 4. Frontend Security Modal Parity (Scroll Lock, Title Case, Stale Fetch, A+)
# ---------------------------------------------------------------------------


def test_security_audit_modal_scroll_lock_title_case_stale_fetch_and_font_cycle() -> None:
    """Verify DES-4, DES-5, and DES-8 on the unified Security Audit modal in Node VM."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_modal_js = STATIC_DIR / "js" / "audit-modal-shared.js"
    sec_modal_js = STATIC_DIR / "js" / "security-audit-modal.js"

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
  constructor(tag = "div", cls = "", text = "") {
    this.tagName = tag.toUpperCase();
    this.classList = new ClassList(cls);
    this.textContent = text;
    this.attrs = Object.create(null);
    this.children = [];
    this.listeners = Object.create(null);
    this.disabled = false;
    this.isConnected = true;
  }
  get className() { return Array.from(this.classList._set).join(" "); }
  set className(v) { this.classList = new ClassList(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener(e, fn) { (this.listeners[e] ||= []).push(fn); }
  click() { (this.listeners.click || []).forEach((fn) => fn()); }
  focus() { this.focused = true; }
  querySelectorAll() { return []; }
}

function collectTexts(node, out = []) {
  if (!node) return out;
  if (node.textContent) out.push(node.textContent);
  for (const c of node.children || []) collectTexts(c, out);
  return out;
}

const pending = [];
let bodyLockCalls = 0;
let scrollLockCalls = 0;
let hideTooltipCalls = 0;

const backdrop = new Elem("div", "project-modal-backdrop hidden");
const modal = new Elem("div", "project-modal sec-audit-modal");
const badge = new Elem("span");
const updated = new Elem("span");
const feedback = new Elem("div", "alert-banner hidden");
const body = new Elem("div", "sec-audit-body");
const fontBtn = new Elem("button", "", "A+");

const sandbox = {
  els: {
    secAuditBackdrop: backdrop,
    secAuditModal: modal,
    secAuditProjectBadge: badge,
    secAuditUpdatedMeta: updated,
    secAuditFeedback: feedback,
    secAuditBody: body,
    secAuditFontBtn: fontBtn,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  lastModalWindowInteractAt: 0,
  document: { createElement: (t) => new Elem(t) },
  window: { setInterval: () => 1, clearInterval() {} },
  el: (t, c, x) => new Elem(t, c, x),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  replaceNodeChildren: (n, ...kids) => { n.children = kids; },
  renderMarkdownToFragment: (md) => new Elem("div", "", md),
  setCustomTooltip(n, tip) { n.setAttribute("data-tooltip", tip); },
  hideDarkTooltip() { hideTooltipCalls += 1; },
  syncModalBodyLock() { bodyLockCalls += 1; },
  syncModalBodyScrollLock() { scrollLockCalls += 1; },
  getLiveCrewRuns: () => [],
  fetch: (url) => new Promise((resolve, reject) => pending.push({ url, resolve, reject })),
};

vm.createContext(sandbox);
vm.runInContext(
  src + `
this.__api = {
  secAuditUi,
  openProjectSecurityAuditReport,
  closeSecurityAuditModal,
  bindSecurityAuditEvents,
  renderSecurityAuditModalBody,
};`,
  sandbox
);
const api = sandbox.__api;
api.bindSecurityAuditEvents();

const makeResp = (project) => ({
  ok: true,
  status: 200,
  json: async () => ({
    project,
    updated_at: "2026-12-14T10:00:00Z",
    content: "# Security Report",
    severity_counts: { critical: 1, high: 0, medium: 0, low: 0, info: 0, total: 1 },
    findings: [
      {
        id: "C01-deadbeef",
        severity: "critical",
        title: `Critical issue in ${project}`,
        body_markdown: "Fix details",
        existing_ticket_id: "TKT-0123",
        existing_ticket_status: "in_progress",
      },
    ],
  }),
});

(async () => {
  // 1. Out-of-order stale project switch: proj-a opens, switches to proj-b, proj-a resolves late
  const pA = api.openProjectSecurityAuditReport("proj-a");
  assert.strictEqual(bodyLockCalls, 1);
  assert.strictEqual(scrollLockCalls, 1);
  assert.strictEqual(hideTooltipCalls, 1);

  const pB = api.openProjectSecurityAuditReport("proj-b");
  pending[0].resolve(makeResp("proj-a"));
  pending[1].resolve(makeResp("proj-b"));
  await Promise.all([pA, pB]);

  assert.strictEqual(api.secAuditUi.reportData.project, "proj-b");
  assert.strictEqual(badge.textContent, "proj-b");

  // 2. Title Case ticket status (DES-5) - never raw snake_case
  const texts = collectTexts(body);
  assert.ok(texts.includes("TKT-0123 · In Progress ↗"), "Got: " + JSON.stringify(texts));
  assert.ok(!texts.some((t) => t.includes("in_progress")), "Raw snake_case leaked");

  // 3. A+ / A++ / A font cycling on Security Audit modal (DES-5)
  fontBtn.click();
  assert.strictEqual(fontBtn.textContent, "A++");
  assert.strictEqual(body.classList.contains("is-font-lg"), true);
  fontBtn.click();
  assert.strictEqual(fontBtn.textContent, "A");
  assert.strictEqual(body.classList.contains("is-font-xl"), true);
  fontBtn.click();
  assert.strictEqual(fontBtn.textContent, "A+");
  assert.strictEqual(body.classList.contains("is-font-lg"), false);
  assert.strictEqual(body.classList.contains("is-font-xl"), false);

  // 4. Close modal invokes scroll locks + tooltip dismissal (DES-4)
  const locksBeforeClose = bodyLockCalls;
  const scrollBeforeClose = scrollLockCalls;
  api.closeSecurityAuditModal({ restoreFocus: false });
  assert.strictEqual(bodyLockCalls, locksBeforeClose + 1);
  assert.strictEqual(scrollLockCalls, scrollBeforeClose + 1);
  assert.strictEqual(backdrop.classList.contains("hidden"), true);

  console.log("SEC_MODAL_PARITY_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_modal_js), str(sec_modal_js)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Node VM check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "SEC_MODAL_PARITY_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 5. CSS Parity, Domain Differentiation, WCAG AA Contrast, Zero Hover CLS & Hygiene
# ---------------------------------------------------------------------------


def test_audit_css_parity_tokens_contrast_zero_hover_cls_and_file_size_budgets() -> None:
    """Verify DES-1, DES-2, DES-3, DES-4, DES-5, DES-6, DES-7, and <= 800-line budgets."""
    shared_css = (STATIC_DIR / "css" / "audit-loop-shared.css").read_text(encoding="utf-8")
    sec_css = (STATIC_DIR / "css" / "security-audit-loop.css").read_text(encoding="utf-8")
    ref_css = (STATIC_DIR / "css" / "refactor-audit.css").read_text(encoding="utf-8")
    tokens_css = (STATIC_DIR / "css" / "tokens-and-header.css").read_text(encoding="utf-8")

    # Zero hard-coded colors, zero 999px pills, balanced braces across all audit CSS files
    for name, css in (
        ("audit-loop-shared.css", shared_css),
        ("security-audit-loop.css", sec_css),
        ("refactor-audit.css", ref_css),
    ):
        assert css.count("{") == css.count("}"), f"Unbalanced braces in {name}"
        assert re.search(r"#[0-9a-fA-F]{3,8}\b", css) is None, f"Hard-coded hex in {name}"
        assert re.search(r"\b(?:rgba?|hsla?)\s*\(", css) is None, f"Hard-coded rgb/hsl in {name}"
        assert "999px" not in css, f"999px pill radius forbidden in {name}"

    # Domain differentiation (DES-2): Security cyan (--info-*) vs Refactor violet (--meta-*)
    assert "var(--info-bg)" in sec_css and "var(--info-text)" in sec_css
    assert "var(--meta-bg)" in ref_css and "var(--meta-text)" in ref_css
    assert ".ref-loop-workflow-graph" in ref_css

    # WCAG AA (>= 4.5:1) for --info-* and --meta-* in both Light and Dark themes (DES-1)
    light_m = re.search(r'html\[data-theme="light"\]\s*\{([^}]+)\}', tokens_css)
    dark_m = re.search(r":root\s*\{([^}]+)\}", tokens_css)
    assert light_m and dark_m
    for theme_name, block in (("light", light_m.group(1)), ("dark", dark_m.group(1))):
        toks = {
            m.group(1): m.group(2)
            for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\b", block)
        }
        assert _contrast_ratio(toks["--info-text"], toks["--info-bg"]) >= 4.5, (
            f"{theme_name} --info contrast < 4.5"
        )
        assert _contrast_ratio(toks["--meta-text"], toks["--meta-bg"]) >= 4.5, (
            f"{theme_name} --meta contrast < 4.5"
        )

    # Scroll containment & A+ prose scaling parity on BOTH Security & Refactor modals (DES-4, DES-5)
    assert ".sec-audit-body, .ref-audit-body" in shared_css
    assert "overscroll-behavior: contain;" in shared_css
    assert ".sec-audit-body.is-font-lg .md-prose" in shared_css
    assert ".sec-audit-body.is-font-xl .md-prose" in shared_css

    # Concentric geometry contract (DES-3)
    assert ".audit-loop-switch" in shared_css and "border-radius: 6px;" in shared_css
    assert ".audit-loop-seg-btn" in shared_css and "border-radius: 4px;" in shared_css
    assert ".audit-loop-toggle-btn" in shared_css
    assert ".audit-loop-phase-badge" in shared_css

    # Zero hover layout shift (DES-6)
    forbidden_hover = (
        "border-width",
        "padding",
        "margin",
        "font-size",
        "line-height",
        "height",
        "width",
        "display",
    )
    for m in re.finditer(r"([^{}]*:hover[^{}]*)\{([^}]*)\}", shared_css + sec_css + ref_css):
        body = m.group(2)
        for prop in forbidden_hover:
            assert not re.search(rf"\b{re.escape(prop)}\s*:", body), (
                f"Hover CLS violation on {m.group(1).strip()}: {prop}"
            )

    # Zero native title= in audit HTML partials & zero innerHTML/eval in shared JS
    for partial in (
        "04-modals-projects.html",
        "05-modals-audit-dialogue.html",
        "05b-modal-refactor-audit.html",
    ):
        html = (STATIC_DIR / "partials" / partial).read_text(encoding="utf-8")
        assert " title=" not in html, f"Native title= found in {partial}"

    for js_name in ("audit-loop-shared.js", "audit-modal-shared.js"):
        js_src = (STATIC_DIR / "js" / js_name).read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "keydown"):
            assert forbidden not in js_src, f"Forbidden token {forbidden} in {js_name}"

    # Modularity ceiling: every new and modified source file <= 800 lines
    checked_files = (
        Path(_audit_base.__file__),
        Path(_audit_loop_base.__file__),
        Path(security_audit.__file__),
        Path(refactor_audit.__file__),
        Path(security_audit_loop.__file__),
        Path(refactor_audit_loop.__file__),
        SRC_DIR / "routes" / "_audit_routes.py",
        SRC_DIR / "routes" / "security_audit.py",
        SRC_DIR / "routes" / "refactor_audit.py",
        SRC_DIR / "routes" / "projects.py",
        STATIC_DIR / "js" / "audit-loop-shared.js",
        STATIC_DIR / "js" / "audit-modal-shared.js",
        STATIC_DIR / "js" / "security-audit-loop.js",
        STATIC_DIR / "js" / "refactor-audit-loop.js",
        STATIC_DIR / "js" / "security-audit-modal.js",
        STATIC_DIR / "js" / "refactor-audit.js",
        STATIC_DIR / "js" / "design-studio-modal.js",
        STATIC_DIR / "js" / "design-studio-events.js",
        STATIC_DIR / "css" / "audit-loop-shared.css",
        STATIC_DIR / "css" / "security-audit-loop.css",
        STATIC_DIR / "css" / "refactor-audit.css",
    )
    for path in checked_files:
        n_lines = len(path.read_text(encoding="utf-8").splitlines())
        assert n_lines <= 800, f"{path.name} exceeded 800 lines ({n_lines})"

    # Bundled assets assemble cleanly
    assert get_bundled_js(STATIC_DIR) is not None
    assert get_bundled_css(STATIC_DIR) is not None
