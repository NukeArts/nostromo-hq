"""QA GÖDEL Cycle 3 adversarial regression tests for TKT-0114.

Probes unstated invariants around the Cycle 3 fixes:
1. Full materialized `/static/styles.css` cascade & specificity audit: verifies
   `refactor-audit.css` loads after `flow-markdown-prose.css`, `Large`/`XL`
   selectors outrank `html[data-text-size="large"] .md-prose`, headings/tables/
   code blocks scale monotonically, CSS braces are balanced with zero color
   literals, and `@media (max-width: 720px)` wrap/34px tap rules are not
   overridden later in the bundle.
2. `dispatchRefactorAuditFix()` cross-project switch, modal-close, and
   mid-refresh async races (testing the Cycle 3 guards omitted from dev tests):
   ensures stale POST success/error/rejection and stale follow-up GET report
   responses never corrupt another project's modal or strand `busyAction`.
3. Runtime `A+` font-step cycling (`Normal` -> `Large` -> `XL` -> `Normal`)
   across view-mode switches (`Actionable Findings` <-> `Full Report`), proving
   both rendered DOM trees place `.md-prose` under `#ref-audit-body` so the
   Cycle 3 CSS rules match live elements without conflicting class states.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import DashboardSettings, create_app
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def _css_specificity(selector: str) -> tuple[int, int, int]:
    """Compute CSS (id, class/attr/pseudo-class, element) specificity for a selector."""
    clean = re.sub(r"::[a-zA-Z0-9_-]+", "", selector)
    ids = len(re.findall(r"#[a-zA-Z0-9_-]+", clean))
    classes_attrs = len(re.findall(r"\.[a-zA-Z0-9_-]+|\[[^\]]+\]|:[a-zA-Z0-9_-]+", clean))
    stripped = re.sub(r"#[a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[^\]]+\]|:[a-zA-Z0-9_-]+", " ", clean)
    types = len(re.findall(r"\b[a-zA-Z][a-zA-Z0-9_-]*\b", stripped))
    return (ids, classes_attrs, types)


def test_godel_c3_materialized_css_cascade_specificity_and_mobile_rules() -> None:
    """Audit live /static/styles.css cascade order, A+ specificity & mobile wrap/tap rules."""
    client = TestClient(create_app(DashboardSettings(allow_insecure_bind=True)))
    resp = client.get("/static/styles.css")
    assert resp.status_code == 200
    assert "no-cache" in resp.headers.get("cache-control", "").lower()
    bundle_css = resp.text

    ref_css = (
        (STATIC_DIR / "css" / "audit-loop-shared.css").read_text(encoding="utf-8")
        + "\n"
        + (STATIC_DIR / "css" / "refactor-audit.css").read_text(encoding="utf-8")
    )

    # 1. Balanced braces and zero hard-coded color literals in refactor-audit.css
    assert ref_css.count("{") == ref_css.count("}"), "Unbalanced braces in refactor-audit.css"
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", ref_css)
    assert not re.search(r"\b(?:rgba?|hsla?)\(", ref_css)

    # 2. Cascade order in materialized bundle: refactor-audit after flow-markdown-prose
    idx_global_large = bundle_css.find('html[data-text-size="large"] .md-prose')
    idx_ref_base = bundle_css.find(".ref-audit-body .md-prose")
    idx_ref_lg = bundle_css.find(".ref-audit-body.is-font-lg .md-prose")
    idx_ref_xl = bundle_css.find(".ref-audit-body.is-font-xl .md-prose")
    assert 0 < idx_global_large < idx_ref_base < idx_ref_lg < idx_ref_xl

    # 3. Selector specificity: Large and XL rules strictly beat html[data-text-size="large"]
    global_prose_spec = _css_specificity('html[data-text-size="large"] .md-prose')
    lg_prose_spec = _css_specificity(".ref-audit-body.is-font-lg .md-prose")
    xl_prose_spec = _css_specificity(".ref-audit-body.is-font-xl .md-prose")
    assert lg_prose_spec > global_prose_spec
    assert xl_prose_spec > global_prose_spec

    global_table_spec = _css_specificity('html[data-text-size="large"] .md-prose .md-table')
    lg_table_spec = _css_specificity(".ref-audit-body.is-font-lg .md-prose .md-table")
    xl_table_spec = _css_specificity(".ref-audit-body.is-font-xl .md-prose .md-table")
    assert lg_table_spec > global_table_spec
    assert xl_table_spec > global_table_spec

    # 4. Monotonic scaling across headings (h1-h4), tables, and code blocks
    base_md_css = (STATIC_DIR / "css" / "flow-markdown-prose.css").read_text(encoding="utf-8")

    def _px(css_text: str, pattern: str) -> float:
        m = re.search(pattern, css_text)
        assert m is not None, f"Missing CSS pattern: {pattern}"
        return float(m.group(1))

    for heading in ("h1", "h2", "h3", "h4"):
        base_pat = (
            r"\.md-prose\s+h4,\s*\.md-prose\s+h5,\s*\.md-prose\s+h6\s*\{[^}]*font-size:\s*([\d.]+)px"
            if heading == "h4"
            else rf"\.md-prose\s+{heading}\s*\{{[^}}]*font-size:\s*([\d.]+)px"
        )
        lg_pat = (
            r"\.ref-audit-body\.is-font-lg\s+\.md-prose\s+h4[^\{]*\{[^}]*font-size:\s*([\d.]+)px"
            if heading == "h4"
            else (
                rf"\.ref-audit-body\.is-font-lg\s+\.md-prose\s+{heading}"
                r"\s*\{[^}]*font-size:\s*([\d.]+)px"
            )
        )
        xl_pat = (
            r"\.ref-audit-body\.is-font-xl\s+\.md-prose\s+h4[^\{]*\{[^}]*font-size:\s*([\d.]+)px"
            if heading == "h4"
            else (
                rf"\.ref-audit-body\.is-font-xl\s+\.md-prose\s+{heading}"
                r"\s*\{[^}]*font-size:\s*([\d.]+)px"
            )
        )
        b_px = _px(base_md_css, base_pat)
        l_px = _px(ref_css, lg_pat)
        x_px = _px(ref_css, xl_pat)
        assert b_px < l_px < x_px, f"{heading} not monotonic: {b_px} -> {l_px} -> {x_px}"

    assert (
        _px(base_md_css, r"\.md-prose\s+\.md-table\s*\{[^}]*font-size:\s*([\d.]+)px")
        < _px(
            ref_css,
            r"\.ref-audit-body\.is-font-lg\s+\.md-prose\s+\.md-table\s*\{[^}]*font-size:\s*([\d.]+)px",
        )
        < _px(
            ref_css,
            r"\.ref-audit-body\.is-font-xl\s+\.md-prose\s+\.md-table\s*\{[^}]*font-size:\s*([\d.]+)px",
        )
    )

    # 5. Mobile wrap & tap-target rules appear at tail of bundle without later override
    mobile_pos = bundle_css.rfind("@media (max-width: 720px)")
    assert mobile_pos > idx_ref_xl
    tail_mobile = bundle_css[mobile_pos:]
    assert re.search(
        r"\.project-modal-ref-actions\s*\{[^}]*flex:\s*1 1 100%"
        r"[^}]*width:\s*100%[^}]*max-width:\s*100%",
        tail_mobile,
    )
    assert re.search(r"\.ref-audit-font-btn[^\{]*\{[^}]*min-height:\s*34px", tail_mobile)
    assert re.search(
        r"\.ref-finding-actions\s+\.workload-resource-ticket[^\{]*\{[^}]*display:\s*inline-flex[^}]*min-height:\s*34px",
        tail_mobile,
    )
    assert re.search(
        r"\.ref-audit-feedback-links\s+\.workload-resource-ticket[^\{]*\{[^}]*display:\s*inline-flex[^}]*min-height:\s*34px",
        tail_mobile,
    )
    # Header action group stays non-shrinking (wraps to next row instead of colliding with badges),
    # while finding action groups remain shrinkable/wrappable.
    ref_actions_match = re.search(r"\.project-modal-ref-actions\s*\{([^}]+)\}", ref_css)
    assert ref_actions_match is not None
    assert "flex: 0 0 auto" in ref_actions_match.group(1)
    assert "flex-wrap: wrap" in ref_actions_match.group(1)
    assert "min-width: 0" in ref_actions_match.group(1)
    assert "max-width: 100%" in ref_actions_match.group(1)

    finding_actions_match = re.search(r"\.ref-finding-actions\s*\{([^}]+)\}", ref_css)
    assert finding_actions_match is not None
    assert "flex: 0 0 auto" not in finding_actions_match.group(1)
    assert "flex: 0 1 auto" in finding_actions_match.group(1)
    assert "min-width: 0" in finding_actions_match.group(1)


def test_godel_c3_dispatch_fix_cross_project_and_mid_refresh_races() -> None:
    """Verify Cycle 3 stale-project guards in dispatchRefactorAuditFix across 4 race paths."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_modal_js = STATIC_DIR / "js" / "audit-modal-shared.js"
    ref_js = STATIC_DIR / "js" / "refactor-audit.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const refSrc =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");

class FakeClassList {
  constructor(owner) {
    this.owner = owner;
    this.set = new Set();
  }
  add(...names) { for (const n of names) this.set.add(n); }
  remove(...names) { for (const n of names) this.set.delete(n); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) { this.set.delete(name); return false; }
      this.set.add(name); return true;
    }
    if (force) this.set.add(name); else this.set.delete(name);
    return Boolean(force);
  }
  contains(name) { return this.set.has(name); }
}

class FakeEl {
  constructor(tag = "div", cls = "", text = "") {
    this.tagName = tag.toUpperCase();
    this.className = cls;
    this.textContent = text;
    this.children = [];
    this.attrs = {};
    this.disabled = false;
    this.classList = new FakeClassList(this);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
  focus() {}
}

const pending = [];
let refreshCalls = 0;
let renderBodySnapshot = [];

const badge = new FakeEl("span");
const feedback = new FakeEl("div", "alert-banner hidden");
const body = new FakeEl("div");
const fixBtn = new FakeEl("button");
const ticketsBtn = new FakeEl("button");

const sandbox = {
  els: {
    refAuditBackdrop: new FakeEl(),
    refAuditModal: new FakeEl(),
    refAuditProjectBadge: badge,
    refAuditUpdatedMeta: new FakeEl("span"),
    refAuditFeedback: feedback,
    refAuditBody: body,
    refAuditFixBtn: fixBtn,
    refAuditTicketsBtn: ticketsBtn,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-a" },
  document: { createElement: (t) => new FakeEl(t) },
  window: { setInterval: () => 1, clearInterval() {} },
  el: (t, c, x) => new FakeEl(t, c, x),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  replaceNodeChildren: (n, ...k) => { n.children = k; renderBodySnapshot.push(k); },
  setCustomTooltip() {},
  hideDarkTooltip() {},
  getLiveCrewRuns: () => [],
  renderSecAuditMarkdown() {},
  refreshDashboard: async () => { refreshCalls += 1; },
  fetch: (url, opts) =>
    new Promise((resolve, reject) => pending.push({ url, opts, resolve, reject })),
};

vm.createContext(sandbox);
const tail = `
this.__t = {
  refAuditUi,
  dispatchRefactorAuditFix,
  openProjectRefactorAuditReport,
  closeRefactorAuditModal,
};`;
vm.runInContext(refSrc + tail, sandbox);
const {
  refAuditUi,
  dispatchRefactorAuditFix,
  openProjectRefactorAuditReport,
  closeRefactorAuditModal,
} = sandbox.__t;

const reportPayload = (project) => ({
  ok: true,
  status: 200,
  json: async () => ({
    project,
    updated_at: "2026-12-13T20:00:00Z",
    findings: [
      {
        id: `${project}-1`,
        severity: "high",
        title: `Finding in ${project}`,
        body_markdown: "Details",
      },
    ],
    severity_counts: { critical: 0, high: 1, medium: 0, low: 0, info: 0, total: 1 },
    content: `# Report ${project}`,
  }),
});

(async () => {
  // Race 1: Start fix on proj-a -> switch to proj-b -> proj-a POST succeeds
  const openA = openProjectRefactorAuditReport("proj-a");
  pending.shift().resolve(reportPayload("proj-a"));
  await openA;
  assert.strictEqual(refAuditUi.project, "proj-a");

  const fixA = dispatchRefactorAuditFix({ findingIds: ["proj-a-1"], startCrew: true });
  assert.strictEqual(refAuditUi.busyAction, true);
  assert.strictEqual(pending.length, 1);
  const postFixA = pending.shift();
  assert.ok(postFixA.url.includes("/proj-a/refactor-audit/fix"));

  // Switch to proj-b while proj-a POST is still in-flight
  const openB = openProjectRefactorAuditReport("proj-b");
  pending.shift().resolve(reportPayload("proj-b"));
  await openB;
  assert.strictEqual(refAuditUi.project, "proj-b");
  assert.strictEqual(feedback.className, "alert-banner hidden");

  // Resolve stale proj-a POST 200 OK
  postFixA.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      created_count: 1,
      reused_count: 0,
      started_count: 1,
      queued_count: 0,
      items: [{ ticket_key: "TKT-9001", crew_started: true, crew_slot: "Crew 1" }],
    }),
  });
  await fixA;

  assert.strictEqual(refAuditUi.project, "proj-b");
  assert.strictEqual(refAuditUi.reportData.project, "proj-b");
  assert.strictEqual(badge.textContent, "proj-b");
  assert.strictEqual(feedback.className, "alert-banner hidden");
  assert.strictEqual(refAuditUi.justStartedSlots["TKT-9001"], undefined);
  assert.strictEqual(refAuditUi.busyAction, false);
  assert.strictEqual(fixBtn.disabled, false, "proj-b Fix button must not stay disabled");
  assert.strictEqual(refreshCalls, 1, "Successful background fix should trigger refresh");

  // Race 2: Start fix on proj-b -> switch to proj-c -> proj-b POST rejects (network error)
  const fixB = dispatchRefactorAuditFix({ findingIds: ["proj-b-1"], startCrew: false });
  const postFixB = pending.shift();
  const openC = openProjectRefactorAuditReport("proj-c");
  pending.shift().resolve(reportPayload("proj-c"));
  await openC;
  postFixB.reject(new Error("proj-b network timeout"));
  await fixB;

  assert.strictEqual(refAuditUi.project, "proj-c");
  assert.strictEqual(feedback.className, "alert-banner hidden");
  assert.strictEqual(refAuditUi.busyAction, false);
  assert.strictEqual(fixBtn.disabled, false);

  // Race 3: Start fix on proj-c -> close modal -> POST returns 409 Conflict
  const fixC = dispatchRefactorAuditFix({ findingIds: ["proj-c-1"], startCrew: false });
  const postFixC = pending.shift();
  closeRefactorAuditModal({ restoreFocus: false });
  const rendersBeforeCloseResolve = renderBodySnapshot.length;
  const refreshesBefore409 = refreshCalls;
  postFixC.resolve({
    ok: false,
    status: 409,
    json: async () => ({ detail: "Loop active" }),
  });
  await fixC;

  assert.strictEqual(refAuditUi.modalOpen, false);
  assert.strictEqual(refAuditUi.busyAction, false);
  assert.strictEqual(refreshCalls, refreshesBefore409, "Failed 409 must not refresh dashboard");
  assert.strictEqual(
    renderBodySnapshot.length,
    rendersBeforeCloseResolve,
    "Closed modal must not re-render"
  );

  // Race 4: Mid-refresh switch (POST resolves on proj-d, then switch to proj-e)
  const openD = openProjectRefactorAuditReport("proj-d");
  pending.shift().resolve(reportPayload("proj-d"));
  await openD;
  const fixD = dispatchRefactorAuditFix({ findingIds: ["proj-d-1"], startCrew: false });
  const postFixD = pending.shift();
  postFixD.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      created_count: 1,
      reused_count: 0,
      started_count: 0,
      queued_count: 0,
      items: [{ ticket_key: "TKT-9002" }],
    }),
  });
  // Yield microtasks so dispatchRefactorAuditFix reaches follow-up GET report
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(pending.length, 1);
  const refreshGetD = pending.shift();
  assert.ok(refreshGetD.url.includes("/proj-d/refactor-audit/report"));

  const openE = openProjectRefactorAuditReport("proj-e");
  pending.shift().resolve(reportPayload("proj-e"));
  await openE;
  refreshGetD.resolve(reportPayload("proj-d"));
  await fixD;

  assert.strictEqual(refAuditUi.reportData.project, "proj-e");
  assert.strictEqual(badge.textContent, "proj-e");
  assert.strictEqual(refAuditUi.busyAction, false);

  console.log("OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_modal_js), str(ref_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout


def test_godel_c3_font_cycling_view_persistence_and_prose_dom_matching() -> None:
    """Verify A+ cycling, view-switch persistence & .md-prose DOM structure in both views."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_modal_js = STATIC_DIR / "js" / "audit-modal-shared.js"
    ref_js = STATIC_DIR / "js" / "refactor-audit.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const refSrc =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...xs) { for (const x of xs) this.set.add(x); }
  remove(...xs) { for (const x of xs) this.set.delete(x); }
  toggle(x, force) {
    if (force === undefined) {
      if (this.set.has(x)) { this.set.delete(x); return false; }
      this.set.add(x); return true;
    }
    if (force) this.set.add(x); else this.set.delete(x);
    return Boolean(force);
  }
  contains(x) { return this.set.has(x); }
}

class FakeEl {
  constructor(tag = "div", cls = "", text = "") {
    this.tagName = tag.toUpperCase();
    this.className = cls;
    this.textContent = text;
    this.children = [];
    this.attrs = {};
    this.listeners = {};
    this.classList = new FakeClassList();
    for (const part of String(cls || "").split(/\s+/).filter(Boolean)) {
      this.classList.add(part);
    }
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener(evt, fn) { (this.listeners[evt] ||= []).push(fn); }
  click() { for (const fn of (this.listeners.click || [])) fn({ target: this }); }
  querySelectorAll(sel) {
    const out = [];
    const attrMatch = sel.match(/^\[([^\]]+)\]$/);
    const walk = (n) => {
      for (const c of n.children || []) {
        if (attrMatch && c.attrs && attrMatch[1] in c.attrs) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  focus() {}
}

function findDescendantsByClass(root, clsName) {
  const out = [];
  const walk = (n) => {
    const parts = String(n.className || "").split(/\s+/);
    if (parts.includes(clsName)) out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}

const body = new FakeEl("div", "project-modal-body ref-audit-body");
const fontBtn = new FakeEl("button", "btn-ghost ref-audit-font-btn", "A+");
const viewSwitch = new FakeEl("div");
const findingsBtn = new FakeEl("button", "metrics-window-btn is-active", "Actionable Findings");
findingsBtn.setAttribute("data-ref-view", "findings");
const fullBtn = new FakeEl("button", "metrics-window-btn", "Full Report");
fullBtn.setAttribute("data-ref-view", "full");
viewSwitch.appendChild(findingsBtn);
viewSwitch.appendChild(fullBtn);

const mdRenderCalls = [];
const sandbox = {
  els: {
    refAuditBackdrop: new FakeEl(),
    refAuditModal: new FakeEl(),
    refAuditProjectBadge: new FakeEl("span"),
    refAuditUpdatedMeta: new FakeEl("span"),
    refAuditFeedback: new FakeEl("div"),
    refAuditBody: body,
    refAuditFontBtn: fontBtn,
    refAuditViewSwitch: viewSwitch,
  },
  state: { projectModalOpen: true, projectModalProject: "proj-x" },
  lastModalWindowInteractAt: 0,
  document: { createElement: (t) => new FakeEl(t) },
  window: { setInterval: () => 1, clearInterval() {} },
  el: (t, c, x) => new FakeEl(t, c, x),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  replaceNodeChildren: (n, ...k) => { n.children = k; },
  setCustomTooltip() {},
  hideDarkTooltip() {},
  getLiveCrewRuns: () => [],
  renderSecAuditMarkdown: (container, mdText) => {
    mdRenderCalls.push({ cls: container.className, mdText });
    container.textContent = mdText;
  },
  fetch: async () => ({
    ok: true,
    json: async () => ({
      project: "proj-x",
      updated_at: "2026-12-13T20:10:00Z",
      findings: [
        {
          id: "f1",
          severity: "high",
          title: "<script>alert(1)</script> God class",
          location: "`src/app.py:1-500`",
          category: "Modularity",
          existing_ticket_id: "TKT-0888",
          existing_ticket_status: "in_review",
          body_markdown: "## Root Cause\nToo many concerns.",
        },
      ],
      severity_counts: { critical: 0, high: 1, medium: 0, low: 0, info: 0, total: 1 },
      content: "# Full Report\n| Col | Val |\n| --- | --- |\n| A | 1 |",
    }),
  }),
};

vm.createContext(sandbox);
const tail = `
this.__t = { refAuditUi, bindRefactorAuditEvents, openProjectRefactorAuditReport };`;
vm.runInContext(refSrc + tail, sandbox);
const { refAuditUi, bindRefactorAuditEvents, openProjectRefactorAuditReport } = sandbox.__t;

(async () => {
  bindRefactorAuditEvents();
  await openProjectRefactorAuditReport("proj-x");

  // Default state: Normal (step 0) -> findings view has .ref-finding-prose > .md-prose
  assert.strictEqual(refAuditUi.fontStep, 0);
  assert.strictEqual(fontBtn.textContent, "A+");
  assert.strictEqual(body.classList.contains("is-font-lg"), false);
  assert.strictEqual(body.classList.contains("is-font-xl"), false);
  const findingProse = findDescendantsByClass(body, "ref-finding-prose");
  assert.strictEqual(findingProse.length, 1);
  assert.strictEqual(findDescendantsByClass(findingProse[0], "md-prose").length, 1);
  const ticketBtns = findDescendantsByClass(body, "workload-resource-ticket");
  assert.strictEqual(ticketBtns.length, 1);
  assert.strictEqual(ticketBtns[0].textContent, "TKT-0888 · In Review ↗");

  // Click A+ -> step 1 (Large), button shows A++, mutually exclusive classes
  fontBtn.click();
  assert.strictEqual(refAuditUi.fontStep, 1);
  assert.strictEqual(fontBtn.textContent, "A++");
  assert.strictEqual(body.classList.contains("is-font-lg"), true);
  assert.strictEqual(body.classList.contains("is-font-xl"), false);

  // Switch to Full Report -> Large persists & .ref-audit-full-report > .md-prose matches
  fullBtn.click();
  assert.strictEqual(refAuditUi.viewMode, "full");
  assert.strictEqual(body.classList.contains("is-font-lg"), true);
  assert.strictEqual(body.classList.contains("is-font-xl"), false);
  const fullWrap = findDescendantsByClass(body, "ref-audit-full-report");
  assert.strictEqual(fullWrap.length, 1);
  assert.strictEqual(findDescendantsByClass(fullWrap[0], "md-prose").length, 1);

  // Click A+ -> step 2 (XL), button shows A
  fontBtn.click();
  assert.strictEqual(refAuditUi.fontStep, 2);
  assert.strictEqual(fontBtn.textContent, "A");
  assert.strictEqual(body.classList.contains("is-font-lg"), false);
  assert.strictEqual(body.classList.contains("is-font-xl"), true);

  // Switch back to Actionable Findings -> XL persists
  findingsBtn.click();
  assert.strictEqual(refAuditUi.viewMode, "findings");
  assert.strictEqual(body.classList.contains("is-font-xl"), true);
  assert.strictEqual(body.classList.contains("is-font-lg"), false);

  // Click A+ -> wraps cleanly back to step 0 (Normal)
  fontBtn.click();
  assert.strictEqual(refAuditUi.fontStep, 0);
  assert.strictEqual(fontBtn.textContent, "A+");
  assert.strictEqual(body.classList.contains("is-font-lg"), false);
  assert.strictEqual(body.classList.contains("is-font-xl"), false);

  console.log("OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_modal_js), str(ref_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout
