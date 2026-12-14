"""Frontend guardrail and Node VM tests for the Security Audit <-> Fix loop (TKT-0112)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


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


def test_frontend_static_guardrails_and_file_size_budgets() -> None:
    loop_py = REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "security_audit_loop.py"
    loop_js = STATIC_DIR / "js" / "security-audit-loop.js"
    loop_css = STATIC_DIR / "css" / "security-audit-loop.css"
    proj_html = STATIC_DIR / "partials" / "modals-projects.html"
    audit_html = STATIC_DIR / "partials" / "modals-audit-dialogue.html"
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
