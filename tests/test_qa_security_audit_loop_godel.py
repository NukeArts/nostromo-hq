"""QA GÖDEL Check adversarial regression tests for TKT-0112 Security Harden Loop."""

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
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import get_bundled_css, get_bundled_js

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

AUDIT_ONE_HIGH = """# Security Audit Report — `demo-app`

#### [HIGH] Hardcoded Admin Bypass
- **Location:** `src/auth.py:12`
- **Category:** CWE-287
"""

AUDIT_CLEAN_INFO = """# Security Audit Report — `demo-app`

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
        f"Loop for {project_name} did not finish within {timeout}s: {mgr.get_status(project_name)}"
    )


def _relative_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1, l2 = sorted((_relative_luminance(fg_hex), _relative_luminance(bg_hex)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def test_godel_symlink_and_traversal_resistance(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Symlink/traversal resistance on project names, loop JSON, and audit files."""
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    loops_dir.mkdir(parents=True)
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=loops_dir,
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    # 1. Invalid / traversal / option-injection project names rejected across all 3 endpoints
    for bad_name in ("..", ".", "bad name", "bad;name", "bad\\name"):
        assert client.get(f"/api/projects/{bad_name}/security-audit/loop").status_code in {400, 404}
        assert client.post(
            f"/api/projects/{bad_name}/security-audit/loop", json={}
        ).status_code in {400, 404}
        assert client.post(f"/api/projects/{bad_name}/security-audit/loop/stop").status_code in {
            400,
            404,
        }

    # 2. Dangling symlink at <security_loops_dir>/<project>.json is rejected cleanly
    dangling_target = tmp_path / "should-never-be-created.json"
    (workspace / "dangling-proj").mkdir()
    (loops_dir / "dangling-proj.json").symlink_to(dangling_target)
    mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=lambda _p, _cwd, _r: (0, ""),
        poll_interval_sec=0.01,
    )
    with pytest.raises(SecurityAuditError) as exc_dangling:
        mgr.get_status("dangling-proj")
    assert exc_dangling.value.status_code == 400
    assert not dangling_target.exists()

    # 3. Symlinked security_loops_dir pointing to existing external dir is rejected
    real_outside = tmp_path / "outside-loops"
    real_outside.mkdir()
    sym_loops_dir = tmp_path / "sym-loops"
    sym_loops_dir.symlink_to(real_outside)
    sym_mgr = SecurityAuditLoopManager(
        DashboardSettings(workspace_dir=workspace, security_loops_dir=sym_loops_dir)
    )
    with pytest.raises(SecurityAuditError) as exc_dir:
        sym_mgr.get_status("demo-app")
    assert exc_dir.value.status_code == 400

    # 4. Symlinked .agent-board or SECURITY_AUDIT.md inside project fails cleanly without reading
    secret_file = tmp_path / "host-secret.md"
    secret_file.write_text(AUDIT_ONE_HIGH, encoding="utf-8")

    sym_board_proj = workspace / "sym-board-proj"
    sym_board_proj.mkdir()
    outside_board = tmp_path / "outside-board"
    outside_board.mkdir()
    (outside_board / "SECURITY_AUDIT.md").write_text(AUDIT_ONE_HIGH, encoding="utf-8")
    (sym_board_proj / ".agent-board").symlink_to(outside_board)

    mgr.start_loop("sym-board-proj", target_severity="medium", max_rounds=2)
    sym_board_final = _wait_until_stopped(mgr, "sym-board-proj")
    assert sym_board_final["phase"] == "failed"
    assert sym_board_final["history"] == []
    assert "symlink" in (sym_board_final["last_error"] or "").lower()

    sym_report_proj = workspace / "sym-report-proj"
    (sym_report_proj / ".agent-board").mkdir(parents=True)
    (sym_report_proj / ".agent-board" / "SECURITY_AUDIT.md").symlink_to(secret_file)

    mgr.start_loop("sym-report-proj", target_severity="medium", max_rounds=2)
    sym_report_final = _wait_until_stopped(mgr, "sym-report-proj")
    assert sym_report_final["phase"] == "failed"
    assert sym_report_final["history"] == []


def test_godel_restart_recovery_and_corrupt_state_resilience(tmp_path: Path) -> None:
    """GÖDEL Probe 2: Restart recovery and malformed persisted history JSON resilience."""
    workspace = tmp_path / "workspace"
    for name in ("truncated-proj", "half-state-proj", "malformed-history-proj"):
        (workspace / name).mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    loops_dir.mkdir(parents=True)

    # Case A: Truncated / invalid JSON falls back cleanly to idle
    (loops_dir / "truncated-proj.json").write_text("{corrupt-json", encoding="utf-8")

    # Case B: running=False but non-terminal phase="auditing" heals to stopped on disk
    (loops_dir / "half-state-proj.json").write_text(
        json.dumps({"project": "half-state-proj", "running": False, "phase": "auditing"}),
        encoding="utf-8",
    )

    # Case C (Adversarial): Valid JSON with non-integer/non-list history fields must NOT raise 500
    (loops_dir / "malformed-history-proj.json").write_text(
        json.dumps(
            {
                "project": "malformed-history-proj",
                "running": False,
                "phase": "clean",
                "history": [
                    {
                        "round": "not-an-int",
                        "matching_count": "oops",
                        "counts": {"high": "NaN", "medium": [1, 2]},
                        "finding_ids": 42,
                        "ticket_keys": 99,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=loops_dir,
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    r_trunc = client.get("/api/projects/truncated-proj/security-audit/loop")
    assert r_trunc.status_code == 200
    assert r_trunc.json()["phase"] == "idle"
    assert r_trunc.json()["running"] is False

    r_half = client.get("/api/projects/half-state-proj/security-audit/loop")
    assert r_half.status_code == 200
    assert r_half.json()["phase"] == "stopped"
    assert r_half.json()["running"] is False
    healed = json.loads((loops_dir / "half-state-proj.json").read_text(encoding="utf-8"))
    assert healed["phase"] == "stopped"

    # Must gracefully sanitize malformed history fields instead of crashing with HTTP 500
    r_malformed = client.get("/api/projects/malformed-history-proj/security-audit/loop")
    assert r_malformed.status_code == 200, (
        f"Malformed persisted history crashed GET loop endpoint: {r_malformed.text}"
    )
    payload = r_malformed.json()
    assert payload["running"] is False
    assert isinstance(payload["history"], list)


def test_godel_bidirectional_conflict_and_concurrent_start_races(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Bidirectional 409 conflict, simultaneous start barrier race, and shutdown."""
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=loops_dir,
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
    )
    app = create_app(settings=settings)

    # 1. Bidirectional 409: active standalone audit blocks loop start with 409
    audit_entered = threading.Event()
    audit_release = threading.Event()

    def slow_standalone(_cmd: list[str], _cwd: Path) -> tuple[int, str]:
        audit_entered.set()
        audit_release.wait(timeout=3.0)
        return 0, ""

    app.state.security_audit_manager._command_runner = slow_standalone
    app.state.security_audit_loop_manager._audit_runner = lambda _p, _cwd, _r: (0, "")
    client = TestClient(app)

    try:
        r_audit = client.post("/api/projects/demo-app/security-audit", json={})
        assert r_audit.status_code == 200
        assert audit_entered.wait(timeout=3.0)

        r_loop_conflict = client.post(
            "/api/projects/demo-app/security-audit/loop",
            json={"target_severity": "medium", "max_rounds": 3},
        )
        assert r_loop_conflict.status_code == 409
    finally:
        audit_release.set()

    # Wait for standalone audit to clear
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not app.state.security_audit_manager.get_status("demo-app")["running"]:
            break
        time.sleep(0.01)

    # 2. Simultaneous multi-thread start_loop barrier race: exactly 1 wins, rest get 409
    loop_gate = threading.Event()
    loop_entered = threading.Event()

    def gated_audit(_proj: str, cwd: Path, _rnd: int) -> tuple[int, str]:
        loop_entered.set()
        loop_gate.wait(timeout=3.0)
        board = cwd / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "SECURITY_AUDIT.md").write_text(AUDIT_CLEAN_INFO, encoding="utf-8")
        return 0, ""

    race_mgr = SecurityAuditLoopManager(
        settings,
        audit_runner=gated_audit,
        poll_interval_sec=0.01,
    )
    barrier = threading.Barrier(5)
    outcomes: list[int] = []
    out_lock = threading.Lock()

    def worker() -> None:
        barrier.wait(timeout=3.0)
        try:
            race_mgr.start_loop("demo-app", target_severity="medium", max_rounds=2)
            code = 200
        except SecurityAuditError as exc:
            code = exc.status_code
        with out_lock:
            outcomes.append(code)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        assert outcomes.count(200) == 1
        assert outcomes.count(409) == 4
        assert loop_entered.wait(timeout=3.0)

        # 3. shutdown() transitions active loop cleanly to stopped and persists to disk
        race_mgr.shutdown()
        assert race_mgr.list_active_runs() == []
        st_after = race_mgr.get_status("demo-app")
        assert st_after["running"] is False
        assert st_after["phase"] == "stopped"
        persisted = json.loads((loops_dir / "demo-app.json").read_text(encoding="utf-8"))
        assert persisted["running"] is False
        assert persisted["phase"] == "stopped"
    finally:
        loop_gate.set()


def test_godel_frontend_concurrent_polls_and_modal_teardown() -> None:
    """GÖDEL Probe 4: Bundle syntax, dual-modal poll retention, and out-of-order polls."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    # 1. Verify full assembled app.js bundle parses cleanly under Node syntax checker
    js_bytes, _ = get_bundled_js(STATIC_DIR)
    syntax_proc = subprocess.run(
        [node, "--check"],
        input=js_bytes.decode("utf-8"),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert syntax_proc.returncode == 0, f"Bundled app.js syntax error: {syntax_proc.stderr}"

    # 2. Adversarial Node VM probes for concurrent out-of-order polls and dual-modal teardown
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
const activeTimers = new Map();
let nextTimerId = 1;
const pendingFetches = [];

const sandbox = {
  els: {
    projectModalSecLoopStrip: projectStrip.root,
    secAuditLoopStrip: auditStrip.root,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  secAuditUi: { modalOpen: true, project: "proj-a" },
  window: {
    setInterval(fn, _ms) {
      const id = nextTimerId++;
      activeTimers.set(id, fn);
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
  fetch(url, opts) {
    return new Promise((resolve) => {
      pendingFetches.push({ url, opts, resolve });
    });
  },
};

vm.createContext(sandbox);
const exportTail = `
this.__api = {
  secLoopUi,
  applySecurityAuditLoopData,
  fetchSecurityAuditLoopStatus,
  loadProjectSecurityAuditLoop,
  teardownSecurityAuditLoopIfClosed,
};`;
vm.runInContext(src + exportTail, sandbox);
const api = sandbox.__api;

async function main() {
  // Part A: Dual-modal open keeps poll alive when Audit modal closes
  api.secLoopUi.project = "proj-a";
  api.applySecurityAuditLoopData("proj-a", {
    project: "proj-a",
    running: true,
    round: 1,
    max_rounds: 3,
    phase: "auditing",
    target_severity: "medium",
    history: [],
    active_ticket_keys: [],
  });
  assert.strictEqual(activeTimers.size, 1);

  sandbox.secAuditUi.modalOpen = false;
  api.teardownSecurityAuditLoopIfClosed();
  assert.strictEqual(activeTimers.size, 1, "Poll must stay active while Project modal stays open");

  // Part B (Adversarial): Concurrent out-of-order polls MUST NOT revert Clean back to Auditing
  // Launch Poll 1 (slow) and Poll 2 (fast) while modal is open
  const poll1 = api.fetchSecurityAuditLoopStatus("proj-a", { fromPoll: true });
  const poll2 = api.fetchSecurityAuditLoopStatus("proj-a", { fromPoll: true });
  assert.strictEqual(pendingFetches.length, 2);

  // Resolve Poll 2 FIRST with terminal Clean state
  pendingFetches[1].resolve({
    ok: true,
    status: 200,
    async json() {
      return {
        project: "proj-a",
        running: false,
        round: 2,
        max_rounds: 3,
        phase: "clean",
        target_severity: "medium",
        history: [
          { round: 1, matching_count: 2 },
          { round: 2, matching_count: 0 },
        ],
        active_ticket_keys: [],
      };
    },
  });
  await poll2;
  assert.strictEqual(projectStrip.badge.textContent, "Clean ✓");
  assert.strictEqual(projectStrip.trend.textContent, "R1: 2 → R2: 0");
  assert.strictEqual(activeTimers.size, 0, "Terminal Clean state must stop poll timer");

  // Now resolve stale Poll 1 SECOND with outdated running=true state
  pendingFetches[0].resolve({
    ok: true,
    status: 200,
    async json() {
      return {
        project: "proj-a",
        running: true,
        round: 1,
        max_rounds: 3,
        phase: "auditing",
        target_severity: "medium",
        history: [],
        active_ticket_keys: [],
      };
    },
  });
  await poll1;

  // Invariant: stale Poll 1 must NOT revert Clean ✓ or resurrect the poll timer!
  assert.strictEqual(
    projectStrip.badge.textContent,
    "Clean ✓",
    "Stale out-of-order poll regressed Clean ✓ back to " + projectStrip.badge.textContent
  );
  assert.strictEqual(
    projectStrip.trend.textContent,
    "R1: 2 → R2: 0",
    "Stale out-of-order poll wiped round trend"
  );
  assert.strictEqual(
    activeTimers.size,
    0,
    "Stale out-of-order poll resurrected stopped poll timer"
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
        "Frontend concurrent-poll GÖDEL probe failed:\n"
        f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )


def test_godel_light_dark_contrast_and_zero_hover_cls() -> None:
    """GÖDEL Probe 5: Light/Dark WCAG AA contrast (>= 4.5:1) and 0px hover CLS on loop strip."""
    tokens_css = (STATIC_DIR / "css" / "tokens-and-header.css").read_text(encoding="utf-8")
    loop_css = (
        (STATIC_DIR / "css" / "audit-loop-shared.css").read_text(encoding="utf-8")
        + "\n"
        + (STATIC_DIR / "css" / "security-audit-loop.css").read_text(encoding="utf-8")
    )
    bundled_css_bytes, _ = get_bundled_css(STATIC_DIR)
    bundled_css = bundled_css_bytes.decode("utf-8")

    # Brace balance across bundled CSS and loop CSS
    assert loop_css.count("{") == loop_css.count("}")
    assert bundled_css.count("{") == bundled_css.count("}")

    light_match = re.search(r'html\[data-theme="light"\]\s*\{([^}]+)\}', tokens_css)
    dark_match = re.search(r":root\s*\{([^}]+)\}", tokens_css)
    assert light_match and dark_match

    def _parse_hex_tokens(block: str) -> dict[str, str]:
        return {
            m.group(1): m.group(2).strip()
            for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\b", block)
        }

    light = _parse_hex_tokens(light_match.group(1))
    dark = _parse_hex_tokens(dark_match.group(1))

    pairs = [
        ("title on panel", "--text-primary", "--bg-panel"),
        ("title on card", "--text-primary", "--bg-card"),
        ("trend on panel", "--text-secondary", "--bg-panel"),
        ("trend on card", "--text-secondary", "--bg-card"),
        ("tickets label on panel", "--text-muted", "--bg-panel"),
        ("tickets label on card", "--text-muted", "--bg-card"),
        ("idle/stopped badge", "--neutral-text", "--neutral-bg"),
        ("running badge", "--info-text", "--info-bg"),
        ("clean badge", "--ok-text", "--ok-bg"),
        ("stalled/max-rounds/friction", "--warn-text", "--warn-bg"),
        ("failed/danger friction/stop CTA", "--danger-text", "--danger-bg"),
        ("segment button default", "--text-secondary", "--bg-input"),
        ("segment button hover", "--text-primary", "--bg-hover"),
        ("segment button active", "--text-primary", "--bg-card"),
        ("start CTA default", "--accent-ink", "--accent-strong"),
        ("start CTA hover", "--accent-ink", "--accent-strong-hover"),
    ]
    for theme_name, palette in (("light", light), ("dark", dark)):
        for label, fg_tok, bg_tok in pairs:
            ratio = _contrast_ratio(palette[fg_tok], palette[bg_tok])
            assert ratio >= 4.5, (
                f"{theme_name} theme WCAG AA failure for {label} "
                f"({fg_tok} on {bg_tok}): {ratio:.2f}:1 < 4.5:1"
            )

    # Zero hover CLS: no layout-mutating properties in any :hover rule inside loop CSS
    # or the shared button classes used by the loop strip
    forbidden_hover_props = (
        "border-width",
        "padding",
        "margin",
        "font-size",
        "line-height",
        "height",
        "width",
        "display",
    )
    for m in re.finditer(r"([^{}]*:hover[^{}]*)\{([^}]*)\}", loop_css):
        selector, body = m.group(1).strip(), m.group(2)
        for prop in forbidden_hover_props:
            assert not re.search(rf"\b{re.escape(prop)}\s*:", body), (
                f"Hover CLS violation in {selector}: mutates {prop}"
            )

    # Mobile touch targets >= 34px inside @media (max-width: 720px)
    assert "@media (max-width: 720px)" in loop_css
    assert "min-height: 34px" in loop_css


def test_godel_rapid_start_stop_start_worker_token_fencing(tmp_path: Path) -> None:
    """GÖDEL Probe 6 (Cycle 2): Stale Worker 1 waking after Stop->Start cannot corrupt Loop 2."""
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    loops_dir = tmp_path / "security-loops"
    settings = DashboardSettings(workspace_dir=workspace, security_loops_dir=loops_dir)

    w1_entered = threading.Event()
    w1_release = threading.Event()
    w2_entered = threading.Event()
    w2_release = threading.Event()
    call_count = 0
    call_lock = threading.Lock()

    def fenced_audit(_proj: str, cwd: Path, _rnd: int) -> tuple[int, str]:
        nonlocal call_count
        with call_lock:
            call_count += 1
            idx = call_count
        if idx == 1:
            w1_entered.set()
            w1_release.wait(timeout=3.0)
            # Stale Worker 1 fails loudly after Loop 2 has already taken over
            return 1, "stale worker 1 error"
        w2_entered.set()
        w2_release.wait(timeout=3.0)
        board = cwd / ".agent-board"
        board.mkdir(parents=True, exist_ok=True)
        (board / "SECURITY_AUDIT.md").write_text(AUDIT_CLEAN_INFO, encoding="utf-8")
        return 0, ""

    mgr = SecurityAuditLoopManager(settings, audit_runner=fenced_audit, poll_interval_sec=0.01)
    try:
        mgr.start_loop("demo-app", target_severity="medium", max_rounds=3)
        assert w1_entered.wait(timeout=3.0)

        stopped = mgr.stop_loop("demo-app")
        assert stopped["phase"] == "stopped"
        assert stopped["running"] is False

        # Start Loop 2 while Worker 1 is still blocked in audit
        started2 = mgr.start_loop("demo-app", target_severity="high", max_rounds=2)
        assert started2["running"] is True
        assert started2["target_severity"] == "high"
        assert w2_entered.wait(timeout=3.0)

        # Release stale Worker 1 first; it must NOT overwrite Loop 2's active state
        w1_release.set()
        time.sleep(0.05)
        mid = mgr.get_status("demo-app")
        assert mid["running"] is True
        assert mid["phase"] == "auditing"
        assert mid["target_severity"] == "high"
        assert mid["last_error"] is None

        # Now release Worker 2 and verify clean completion
        w2_release.set()
        final = _wait_until_stopped(mgr, "demo-app")
        assert final["phase"] == "clean"
        assert final["last_error"] is None
        persisted = json.loads((loops_dir / "demo-app.json").read_text(encoding="utf-8"))
        assert persisted["phase"] == "clean"
        assert persisted["target_severity"] == "high"
    finally:
        w1_release.set()
        w2_release.set()
        mgr.shutdown()


def test_godel_extreme_corrupt_json_types_and_mobile_scroll_rules(tmp_path: Path) -> None:
    """GÖDEL Probe 7 (Cycle 2): Non-dict/bool/negative persisted JSON and mobile scroll CSS."""
    workspace = tmp_path / "workspace"
    cases = {
        "list-root": "[]",
        "null-root": "null",
        "bool-nums": json.dumps(
            {
                "project": "bool-nums",
                "running": True,
                "phase": "clean",
                "round": True,
                "max_rounds": False,
                "target_severity": {"bad": 1},
                "active_ticket_keys": "TKT-1",
                "history": [
                    "not-a-dict",
                    {
                        "round": -5,
                        "matching_count": True,
                        "counts": {"critical": True, "high": -2, "medium": "4", "low": 1.5},
                        "finding_ids": [None, 123, "H01-deadbeef"],
                        "ticket_keys": {"k": "v"},
                    },
                ],
            }
        ),
    }
    loops_dir = tmp_path / "security-loops"
    loops_dir.mkdir(parents=True)
    for name, body in cases.items():
        (workspace / name).mkdir(parents=True)
        (loops_dir / f"{name}.json").write_text(body, encoding="utf-8")

    settings = DashboardSettings(
        workspace_dir=workspace,
        security_loops_dir=loops_dir,
        crew_state_dir=tmp_path / "crew-state",
        telemetry_file=tmp_path / "runs.jsonl",
    )
    client = TestClient(create_app(settings=settings))

    for name in ("list-root", "null-root"):
        r = client.get(f"/api/projects/{name}/security-audit/loop")
        assert r.status_code == 200
        assert r.json()["phase"] == "idle"
        assert r.json()["running"] is False

    r_bool = client.get("/api/projects/bool-nums/security-audit/loop")
    assert r_bool.status_code == 200
    d = r_bool.json()
    assert d["running"] is False
    assert d["phase"] == "clean"
    assert d["round"] == 0 and d["max_rounds"] == 3
    assert d["target_severity"] == "medium"
    assert d["active_ticket_keys"] == []
    assert len(d["history"]) == 1
    assert d["history"][0]["round"] == 1
    assert d["history"][0]["matching_count"] == 0
    assert d["history"][0]["counts"]["critical"] == 0
    assert d["history"][0]["counts"]["high"] == 0
    assert d["history"][0]["counts"]["medium"] == 4
    assert d["history"][0]["counts"]["low"] == 0
    assert d["history"][0]["finding_ids"] == ["H01-deadbeef"]
    assert d["history"][0]["ticket_keys"] == []

    # Verify mobile CSS unifies scroll on .sec-audit-modal without mid-word title breaks
    loop_css = (
        (STATIC_DIR / "css" / "audit-loop-shared.css").read_text(encoding="utf-8")
        + "\n"
        + (STATIC_DIR / "css" / "security-audit-loop.css").read_text(encoding="utf-8")
    )
    mobile_block = loop_css.split("@media (max-width: 720px)", 1)[1]
    assert "overflow-y: auto;" in mobile_block
    assert "overscroll-behavior: contain;" in mobile_block
    assert "overflow-y: visible;" in mobile_block
    assert "word-break: normal;" in mobile_block
    assert "overflow-wrap: normal;" in mobile_block


def test_godel_same_project_modal_open_during_inflight_start() -> None:
    """GÖDEL Probe 8 (Cycle 2): Opening Audit modal during in-flight Start must not lock UI."""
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
  return { root, badge, toggle };
}

const projectStrip = buildStrip("project");
const auditStrip = buildStrip("audit");
const activeTimers = new Map();
let nextTimerId = 1;
const pendingFetches = [];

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
  fetch(url, opts) {
    return new Promise((resolve) => { pendingFetches.push({ url, opts, resolve }); });
  },
};

vm.createContext(sandbox);
vm.runInContext(
  src + `
  this.__api = {
    secLoopUi,
    loadProjectSecurityAuditLoop,
    toggleSecurityAuditLoop,
  };`,
  sandbox
);
const api = sandbox.__api;

async function main() {
  api.secLoopUi.project = "proj-a";
  api.secLoopUi.loopData = {
    project: "proj-a", running: false, round: 0, max_rounds: 3, phase: "idle",
    target_severity: "medium", history: [], active_ticket_keys: [],
  };

  // 1. User clicks Start Harden Loop in Project Detail modal (POST in flight)
  const startPromise = api.toggleSecurityAuditLoop("project");
  assert.strictEqual(api.secLoopUi.busyAction, "starting");
  assert.strictEqual(pendingFetches.length, 1);

  // 2. While POST is still in flight, user clicks "View Report" for the SAME project
  sandbox.secAuditUi.modalOpen = true;
  sandbox.secAuditUi.project = "proj-a";
  api.loadProjectSecurityAuditLoop("proj-a");

  // 3. Resolve all pending fetches (POST + any GET) with running=true
  const runningPayload = {
    project: "proj-a", running: true, round: 1, max_rounds: 3, phase: "auditing",
    target_severity: "medium", history: [], active_ticket_keys: [],
  };
  for (const req of pendingFetches.splice(0)) {
    req.resolve({ ok: true, status: 200, async json() { return runningPayload; } });
  }
  await startPromise;
  await new Promise((r) => setImmediate(r));

  // Invariant: UI MUST NOT remain permanently locked in "Starting…" with busyAction stuck
  assert.strictEqual(
    api.secLoopUi.busyAction,
    null,
    "busyAction remained permanently stuck as " + api.secLoopUi.busyAction
  );
  assert.strictEqual(
    auditStrip.toggle.disabled,
    false,
    "Toggle button stayed permanently disabled"
  );
  assert.strictEqual(auditStrip.toggle.textContent, "Stop Loop");

  // And background polling must actually execute when the interval ticks
  assert.strictEqual(activeTimers.size, 1, "Poll timer should be active for running loop");
  const [tickFn] = activeTimers.values();
  tickFn();
  assert.strictEqual(
    pendingFetches.length,
    1,
    "Background poll tick was suppressed by stuck busyAction"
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
        "Same-project modal open during in-flight Start locked UI:\n"
        f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
