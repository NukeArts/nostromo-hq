"""QA GÖDEL Check adversarial regression tests for TKT-0026 Boss merge conflict banner."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import find_node_binary as _find_node_binary


def _run_node_harness(app_js: str, harness_js: str) -> subprocess.CompletedProcess[str]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for QA frontend adversarial probes"
    return subprocess.run(
        [node_bin, "-e", harness_js],
        input=app_js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Poll Persistence, Identical-Text Ticket Isolation & Reopen Clear
# ---------------------------------------------------------------------------


def test_qa_godel_poll_persistence_same_text_isolation_and_reopen_suppression(
    tmp_path: Path,
) -> None:
    """Probe 1 & 5: Same-text tickets isolate expand state; reopened tickets suppress stale fail."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    app_js = client.get("/static/app.js").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() { return attrs.get("title") || ""; },
    set title(v) { nativeTitleAssignments += 1; attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) { this._text = String(v ?? ""); this.children = []; },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 };
    },
  };
}

function walkNodes(root, acc = []) {
  if (!root) return acc;
  acc.push(root);
  if (Array.isArray(root.children)) {
    for (const c of root.children) walkNodes(c, acc);
  }
  return acc;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id.endsWith("-input") ? "textarea" : "div";
    byId.set(id, createElementMock(tag, id));
  }
  return byId.get(id);
}

const tabBtns = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  return btn;
});
const tabPanels = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const panel = createElementMock("section", `panel-tab-${tab}`);
  byId.set(panel.id, panel);
  return panel;
});

const documentMock = {
  body: createElementMock("body"),
  documentElement: { clientWidth: 1440, clientHeight: 900, scrollWidth: 1440 },
  activeElement: null,
  getElementById(id) { return getOrCreateById(id); },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const c of child.children) this.children.push(c);
          child.children = [];
          return child;
        }
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return tabBtns;
    if (sel === ".tab-panel") return tabPanels;
    return [];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const sharedLongReason =
  "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews (TKT-0016)): " +
  "2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), 48 line(s)) — " +
  "10 hunk(s), 668 line(s) total; aborted so you can review.";

const ticketsById = {
  "50": {
    id: 50,
    ticket_key: "TKT-0050",
    project: "nostromo-hq",
    type: "feature",
    title: "Ticket A same reason",
    description: "A",
    status: "in_progress",
    branch: "feat/TKT-0050",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:05:00+01:00",
    context: [],
  },
  "51": {
    id: 51,
    ticket_key: "TKT-0051",
    project: "nostromo-hq",
    type: "feature",
    title: "Ticket B identical reason",
    description: "B",
    status: "in_progress",
    branch: "feat/TKT-0051",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:05:00+01:00",
    context: [],
  },
  "52": {
    id: 52,
    ticket_key: "TKT-0052",
    project: "nostromo-hq",
    type: "feature",
    title: "Reopened ticket after stale conflict",
    description: "C",
    status: "open",
    branch: "feat/TKT-0052",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 300,
        ticket_id: 52,
        role: "boss",
        kind: "comment",
        content: "**Merge conflict needs your review:**\n- Non-tiny merge conflict in app.js",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },
};

const crewRuns = [
  {
    ticket_id: 50,
    ticket_key: "TKT-0050",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: sharedLongReason,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 51,
    ticket_key: "TKT-0051",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: sharedLongReason,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 52,
    ticket_key: "TKT-0052",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: sharedLongReason,
    stage_history: [],
    active_roles: [],
  },
];

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T03:15:00+01:00",
          git_commit: "9085869",
          metrics: { status: "ok", source: "test" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: {
            status: "ok",
            source: "test",
            total: 3,
            by_status: { in_progress: 2, open: 1 },
            projects: ["nostromo-hq"],
            tickets: Object.values(ticketsById).map(({ context, ...summary }) => summary),
          },
          crew: {
            status: "ok",
            active_projects: ["nostromo-hq"],
            max_concurrent_crews: 2,
            runs: crewRuns,
          },
        };
      },
    };
  }
  const m = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (m && ticketsById[m[1]]) {
    return { ok: true, status: 200, async json() { return ticketsById[m[1]]; } };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout,
    clearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout,
  clearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

function findTicketButtonByKey(ticketList, key) {
  return walkNodes(ticketList).find((n) => n.tagName === "BUTTON" && n.textContent.includes(key));
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ticketList = getOrCreateById("boss-ticket-list");
  const friction = getOrCreateById("boss-crew-friction");
  const frictionText = getOrCreateById("boss-crew-friction-text");
  const frictionActions = getOrCreateById("boss-crew-friction-actions");
  const refreshBtn = getOrCreateById("refresh-btn");

  // Expand TKT-0050 and poll refresh
  findTicketButtonByKey(ticketList, "TKT-0050").click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), true);
  frictionActions.children[0].click();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "true");

  refreshBtn.click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "true");

  // Switch to TKT-0051 with IDENTICAL long text -> MUST start collapsed
  findTicketButtonByKey(ticketList, "TKT-0051").click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), true);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "false");
  assert.strictEqual(frictionActions.children[0].textContent, "Show more");

  // Switch to TKT-0052 (reopened after stale failure) -> banner MUST be hidden with 0 toggles
  findTicketButtonByKey(ticketList, "TKT-0052").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), true);
  assert.strictEqual(friction.getAttribute("role"), "status");
  assert.strictEqual(frictionActions.children.length, 0);

  assert.strictEqual(innerHtmlAssignments, 0);
  assert.strictEqual(nativeTitleAssignments, 0);
  console.log("ALL_POLL_ISOLATION_AND_REOPEN_PROBES_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Poll/isolation probe failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_POLL_ISOLATION_AND_REOPEN_PROBES_PASSED" in result.stdout


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 8: Label Precedence, Exact Clamp Boundary & Legacy DOM
# ---------------------------------------------------------------------------


def test_qa_godel_cycle2_label_precedence_clamp_boundary_and_legacy_dom_idempotency(
    tmp_path: Path,
) -> None:
    """Cycle 2 Probe 8: Label precedence paradoxes, 150/151 boundary, hash change & legacy DOM."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    app_js = client.get("/static/app.js").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

function makeEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    type: "",
    children: [],
    _text: "",
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const c of String(v || "").split(/\s+/).filter(Boolean)) classes.add(c);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) { this._text = String(v ?? ""); this.children = []; },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) this.children.push(child);
      return child;
    },
    removeChild(child) {
      const i = this.children.indexOf(child);
      if (i !== -1) this.children.splice(i, 1);
      return child;
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    classList: {
      contains(c) { return classes.has(c); },
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    click() {
      for (const fn of listeners.get("click") || []) fn({ type: "click" });
    },
  };
}

const btStart = js.indexOf("function indexBacktickRuns(");
const btEnd = js.indexOf("function findClosingBold(", btStart);
const spanStart = js.indexOf("function forEachInlineBacktickSpan(");
const spanEnd = js.indexOf("function unwrapVerdictParenthetical(", spanStart);
const hashStart = js.indexOf("function shortHash(");
const hashEnd = js.indexOf("function buildRunSignature(", hashStart);
const frStart = js.indexOf("const BOSS_FRICTION_CLAMP_CHARS =");
const frEnd = js.indexOf("function syncBossCrewNotice(", frStart);
assert.ok(btStart !== -1 && btEnd !== -1 && spanStart !== -1 && spanEnd !== -1);
assert.ok(hashStart !== -1 && hashEnd !== -1 && frStart !== -1 && frEnd !== -1);

const els = {
  bossCrewFriction: makeEl("div", "boss-crew-friction"),
  bossCrewFrictionLabel: makeEl("span", "boss-crew-friction-label"),
  bossCrewFrictionText: makeEl("span", "boss-crew-friction-text"),
  bossCrewFrictionActions: null, // Intentionally omit to test legacy DOM fallback path!
};

const documentMock = {
  getElementById() { return null; },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
};

function el(tag, className, text) {
  const node = makeEl(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  node._text = "";
}

const state = { expandedNotes: new Set() };
const mod = { exports: {} };
vm.runInNewContext(
  "const MAX_EXPANDED_NOTES = 200;\n" +
    "const RUN_NOTE_TICKET_RE = /^TKT-\\d+$/;\n" +
    "const RUN_NOTE_SHA_RE = " +
    "/^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;\n" +
    js.slice(btStart, btEnd) + "\n" +
    js.slice(spanStart, spanEnd) + "\n" +
    js.slice(hashStart, hashEnd) + "\n" +
    js.slice(frStart, frEnd) + "\n" +
    "module.exports = { renderBossCrewFriction, " +
    "renderBossFrictionTokens, cleanMergeConflictCommentLine };",
  { module: mod, exports: mod.exports, els, document: documentMock, el, clearNode, state }
);

const {
  renderBossCrewFriction,
  renderBossFrictionTokens,
  cleanMergeConflictCommentLine,
} = mod.exports;

// 1. Non-MERGE-CONFLICT stage + merge conflict text in failure_reason -> "✕ Merge Conflict"
renderBossCrewFriction(
  {
    ticket_key: "TKT-0301",
    status: "failed",
    current_stage: "DEV-C2",
    friction_summary: "Escalated: max cycles",
    failure_reason:
      "Non-tiny merge conflict against main (2283e07) in src/nostromo_hq/__init__.py.",
  },
  null
);
assert.strictEqual(els.bossCrewFrictionLabel.textContent, "✕ Merge Conflict");
assert.strictEqual(els.bossCrewFriction.getAttribute("role"), "alert");
const initChips = els.bossCrewFrictionText.children
  .filter((n) => n.tagName === "CODE")
  .map((n) => n.textContent);
assert.ok(
  initChips.includes("src/nostromo_hq/__init__.py"),
  `Expected clean path without dot: ${initChips}`
);
assert.ok(
  !initChips.includes("src/nostromo_hq/__init__.py."),
  "Trailing dot must be stripped from chip"
);

// 2. Non-conflict Escalated failure with non-conflict failure_reason -> "✕ Escalated"
renderBossCrewFriction(
  {
    ticket_key: "TKT-0302",
    status: "failed",
    current_stage: "DEV-C3",
    friction_summary: "Escalated: QA failed 3 cycles",
    failure_reason: "Post-check lint failure in src/nostromo_hq/models.py",
  },
  null
);
assert.strictEqual(els.bossCrewFrictionLabel.textContent, "✕ Escalated");
assert.strictEqual(
  els.bossCrewFrictionText.textContent,
  "Post-check lint failure in src/nostromo_hq/models.py"
);

// 3. Lowercase opaque friction_summary on MERGE-CONFLICT with empty context -> default fallback
renderBossCrewFriction(
  {
    ticket_key: "TKT-0303",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "aborted: merge-conflict exited with code 2",
    failure_reason: null,
  },
  { id: 303, ticket_key: "TKT-0303", context: [] }
);
assert.strictEqual(els.bossCrewFrictionLabel.textContent, "✕ Merge Conflict");
assert.ok(!/aborted:\s*merge-conflict/i.test(els.bossCrewFrictionText.textContent));
assert.ok(els.bossCrewFrictionText.textContent.includes("Merge conflict while rebasing onto main"));

// 4. Non-opaque custom friction_summary on MERGE-CONFLICT with no comment fallback -> preserved
renderBossCrewFriction(
  {
    ticket_key: "TKT-0304",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Rebase halted on src/nostromo_hq/static/app.js",
    failure_reason: null,
  },
  { id: 304, ticket_key: "TKT-0304", context: [] }
);
assert.strictEqual(
  els.bossCrewFrictionText.textContent,
  "Rebase halted on src/nostromo_hq/static/app.js"
);

// 5. Exact 150-char vs 151-char clamp boundary + legacy DOM toggle idempotency across 5 polls
const exact150 = "a".repeat(150);
renderBossCrewFriction(
  {
    ticket_key: "TKT-0305",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    failure_reason: exact150,
  },
  null
);
assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), false);
assert.strictEqual(els.bossCrewFriction.children.filter((c) => c.tagName === "BUTTON").length, 0);

const exact151 = "a".repeat(151);
for (let poll = 0; poll < 5; poll += 1) {
  renderBossCrewFriction(
    {
      ticket_key: "TKT-0305",
      status: "failed",
      current_stage: "MERGE-CONFLICT",
      failure_reason: exact151,
    },
    null
  );
  const toggles = els.bossCrewFriction.children.filter((c) => c.tagName === "BUTTON");
  assert.strictEqual(toggles.length, 1, `Poll ${poll} must not duplicate legacy toggles`);
  if (poll === 0) {
    assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), true);
    toggles[0].click(); // Expand on poll 0
  } else {
    assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), false);
  }
}

// Content hash change on same ticket resets clamp to collapsed
const newReason151 = "b".repeat(151);
renderBossCrewFriction(
  {
    ticket_key: "TKT-0305",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    failure_reason: newReason151,
  },
  null
);
assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), true);

// Hiding banner clears legacy toggle cleanly
renderBossCrewFriction(null, null);
assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
assert.strictEqual(els.bossCrewFriction.children.filter((c) => c.tagName === "BUTTON").length, 0);

// 6. Bold-wrapped dunder path strips ** while preserving __init__.py & tokenizes cleanly
const cleanedDunder = cleanMergeConflictCommentLine(
  "  > - **Non-tiny merge conflict** in **src/nostromo_hq/__init__.py** and `tests/test__x__.py`"
);
assert.strictEqual(
  cleanedDunder,
  "Non-tiny merge conflict in src/nostromo_hq/__init__.py and `tests/test__x__.py`"
);
const dunderFrag = renderBossFrictionTokens(cleanedDunder);
const dunderCodes = dunderFrag.children
  .filter((n) => n.tagName === "CODE")
  .map((n) => n.textContent);
assert.deepStrictEqual(dunderCodes, ["src/nostromo_hq/__init__.py", "tests/test__x__.py"]);

console.log("ALL_CYCLE2_LABEL_CLAMP_LEGACY_PROBES_PASSED");
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Cycle 2 probe 8 failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_CYCLE2_LABEL_CLAMP_LEGACY_PROBES_PASSED" in result.stdout
