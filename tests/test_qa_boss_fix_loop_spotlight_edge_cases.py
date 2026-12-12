"""QA GÖDEL adversarial edge-case regression tests for TKT-0035 Fix-Loop Feedback Spotlight."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _find_node_binary() -> str | None:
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


def test_qa_static_scoping_and_cache_revalidation_parity(tmp_path: Path) -> None:
    """Verify spotlight CSS rules stay strictly scoped and static assets send no-cache."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    html_resp = client.get("/")
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html_resp.text)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html_resp.text)
    assert css_match is not None
    assert js_match is not None

    css_resp = client.get(css_match.group(0))
    css_raw = client.get("/static/styles.css")
    js_resp = client.get(js_match.group(0))
    js_raw = client.get("/static/app.js")

    for resp in (html_resp, css_resp, css_raw, js_resp, js_raw):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert css_resp.content == css_raw.content
    assert js_resp.content == js_raw.content
    assert css_match.group(1) == hashlib.sha256(css_raw.content).hexdigest()[:8]
    assert js_match.group(1) == hashlib.sha256(js_raw.content).hexdigest()[:8]

    css = css_resp.text
    # Ensure spotlight desktop row-wrap layout never leaks onto generic .crew-friction / .is-danger
    body_rules = re.findall(r"([^{}\n]*\.crew-friction-body[^{}]*)\{([^}]+)\}", css)
    row_rules = [sel.strip() for sel, body in body_rules if "flex-direction: row" in body]
    assert row_rules, "Expected desktop row layout rule for spotlight .crew-friction-body"
    for sel in row_rules:
        assert ".is-fix-loop-spotlight" in sel, (
            f"flex-direction: row must be strictly scoped to .is-fix-loop-spotlight, found: {sel}"
        )


def test_qa_godel_adversarial_probes_node_dom(tmp_path: Path) -> None:
    """Adversarial QA GÖDEL probes outside Developer tests: degenerate cycles, multi-reopen,
    partial verify dismissal, code-fence spoofing, falsy entry.id=0, poll index shift,
    partial dual-fail headlines, Escalated/Aborted precedence, and rapid re-click timer cleanup.
    """
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for QA behavioral tests"

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;
const scrollCalls = [];

let nextTimerId = 500;
const activeTimers = new Map();
const clearedTimerIds = [];
function trackedSetTimeout(fn, delay) {
  if (delay === 0) return setTimeout(fn, 0);
  const id = nextTimerId++;
  activeTimers.set(id, { fn, delay });
  return id;
}
function trackedClearTimeout(id) {
  if (activeTimers.has(id)) {
    activeTimers.delete(id);
    clearedTimerIds.push(id);
  }
  clearTimeout(id);
}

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
      child.parentNode = null;
      child.parentElement = null;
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
    classList: {
      add(...names) { for (const n of names) if (n) classes.add(n); },
      remove(...names) { for (const n of names) classes.delete(n); },
      contains(n) { return classes.has(n); },
      toggle(n, force) {
        if (force === undefined) {
          if (classes.has(n)) { classes.delete(n); return false; }
          classes.add(n); return true;
        }
        if (force) classes.add(n); else classes.delete(n);
        return Boolean(force);
      },
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      const e = evt || {};
      e.target = this;
      e.currentTarget = this;
      e.preventDefault = e.preventDefault || (() => {});
      e.stopPropagation = e.stopPropagation || (() => {});
      for (const fn of listeners.get(e.type) || []) fn(e);
      return true;
    },
    click() { this.dispatchEvent({ type: "click" }); },
    focus() {},
    scrollIntoView(opts) {
      scrollCalls.push({
        tag: this.tagName,
        key: attrs.get("data-context-entry-key") || null,
        opts: opts || {},
      });
    },
    querySelectorAll(sel) {
      const out = [];
      const visit = (n) => {
        for (const c of n.children || []) {
          if (c.nodeType === 1) {
            if (sel === "button" && c.tagName === "BUTTON") out.push(c);
            visit(c);
          }
        }
      };
      visit(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 0, left: 0, right: 100, bottom: 24, width: 100, height: 24 };
    },
  };
}

function walkNodes(node, out = []) {
  if (!node) return out;
  out.push(node);
  for (const child of node.children || []) walkNodes(child, out);
  return out;
}

const byId = new Map();
function getOrCreateById(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createElementMock(tag, id));
  return byId.get(id);
}

for (const [id, tag] of [
  ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div"],
  ["boss-dialogue-detail", "div"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-error", "div"],
  ["boss-dialogue-thread", "ul"],
  ["boss-dialogue-disclosure", "div"],
  ["boss-dialogue-mode-chat", "button"],
  ["boss-dialogue-mode-all", "button"],
  ["boss-dialogue-heading", "h4"],
  ["boss-dialogue-count", "span"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-start-crew-btn", "button"],
  ["boss-reopen-ticket-btn", "button"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-meta", "div"],
  ["boss-crew-notice", "div"],
  ["boss-crew-stepper", "div"],
  ["boss-crew-friction", "div"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "div"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-log-box", "div"],
  ["boss-crew-log-details", "details"],
  ["boss-crew-log-meta", "span"],
  ["boss-crew-log-tail", "pre"],
  ["boss-active-crews", "div"],
  ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div"],
  ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"],
  ["boss-tickets-summary", "span"],
  ["boss-project-filter", "select"],
  ["boss-status-filter", "select"],
  ["refresh-btn", "button"],
  ["nostromo-tooltip", "div"],
]) {
  getOrCreateById(id, tag);
}

const bossTabPanel = createElementMock("section", "tab-boss");
bossTabPanel.dataset.tabPanel = "boss";
const bossTabBtn = createElementMock("button");
bossTabBtn.dataset.tab = "boss";

const documentMock = {
  body: createElementMock("body"),
  documentElement: createElementMock("html"),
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
        } else if (child) {
          this.children.push(child);
        }
        return child;
      },
    };
  },
  querySelectorAll(sel) {
    if (sel === "[data-tab]") return [bossTabBtn];
    if (sel === "[data-tab-panel]") return [bossTabPanel];
    return [];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const fillerLines = Array.from(
  { length: 12 },
  (_, i) => `- Check ${i + 1}: verified cleanly.`
).join("\n");

function mkEntry(id, tid, role, kind, content, ts) {
  return { id, ticket_id: tid, role, kind, content, created_at: ts };
}

function mkTicket(id, key, title, status, context) {
  return {
    id,
    ticket_key: key,
    project: "nostromo-hq",
    type: "feature",
    title,
    description: title,
    status,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context,
  };
}

function mkRun(id, key, overrides) {
  return Object.assign(
    {
      ticket_id: id,
      ticket_key: key,
      project: "nostromo-hq",
      status: "running",
      source: "autopilot",
      current_cycle: 2,
      max_cycles: 3,
      current_stage: "DEV-C2",
      active_roles: ["dev"],
      skip_ui: false,
      friction_summary: null,
      failure_reason: null,
      stage_history: [],
      started_at: "2026-12-10T01:00:00Z",
    },
    overrides
  );
}

const ticketsById = {
  // Probe A1: current_cycle = 0 -> hidden
  "201": mkTicket(201, "TKT-0201", "Zero cycle", "in_progress", [
    mkEntry(1, 201, "qa", "qa_report", "Verdict: FAIL\n### DEF-1: No show", "2026-12-10T01:10:00Z"),
  ]),
  // Probe A2: current_cycle = -2 -> hidden
  "202": mkTicket(202, "TKT-0202", "Negative cycle", "in_progress", []),
  // Probe A3: current_cycle = "2" (string) + null friction -> hidden
  "203": mkTicket(203, "TKT-0203", "String cycle", "in_progress", [
    mkEntry(2, 203, "qa", "qa_report", "Verdict: FAIL\n### DEF-1: Str", "2026-12-10T01:10:00Z"),
  ]),
  // Probe A4: Cycle 12/15 + null fields + falsy entry.id === 0 at index 0 of 9 entries
  "204": mkTicket(204, "TKT-0204", "Cycle 12 falsy id=0", "in_progress", [
    mkEntry(
      0,
      204,
      "qa",
      "qa_report",
      "# QA Report (Cycle 11)\n\nVerdict: FAIL\n\n### DEF-11: Falsy ID zero target\n\n" +
        fillerLines,
      "2026-12-10T01:10:00Z"
    ),
    mkEntry(9, 204, null, null, null, null),
    mkEntry(10, 204, "dev", "note", null, "2026-12-10T01:11:00Z"),
    mkEntry(11, 204, "dev", "note", "Note 3", "2026-12-10T01:12:00Z"),
    mkEntry(12, 204, "dev", "note", "Note 4", "2026-12-10T01:13:00Z"),
    mkEntry(13, 204, "dev", "note", "Note 5", "2026-12-10T01:14:00Z"),
    mkEntry(14, 204, "dev", "note", "Note 6", "2026-12-10T01:15:00Z"),
    mkEntry(15, 204, "dev", "note", "Note 7", "2026-12-10T01:16:00Z"),
    mkEntry(16, 204, "user", "comment", "Author comment", "2026-12-10T01:17:00Z"),
  ]),
  // Probe B1: Multi-reopen + fake comment reopen quote ignored
  "205": mkTicket(205, "TKT-0205", "Multi-reopen slicing", "in_progress", [
    mkEntry(501, 205, "qa", "qa_report", "Verdict: FAIL\n### DEF-1: Run 1", "2026-12-10T01:01:00Z"),
    mkEntry(
      502,
      205,
      "system",
      "status_change",
      "Status changed from done to open",
      "2026-12-10T01:05:00Z"
    ),
    mkEntry(503, 205, "qa", "qa_report", "Verdict: FAIL\n### DEF-2: Run 2", "2026-12-10T01:10:00Z"),
    mkEntry(
      504,
      205,
      "system",
      "status_change",
      "Status changed from `done` to `in_progress`",
      "2026-12-10T01:20:00Z"
    ),
    mkEntry(
      505,
      205,
      "qa",
      "qa_report",
      "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-3: Current run 3 defect",
      "2026-12-10T01:25:00Z"
    ),
    mkEntry(
      506,
      205,
      "boss",
      "comment",
      "Quoting Status changed from done to open in a comment must NOT slice",
      "2026-12-10T01:26:00Z"
    ),
  ]),
  // Probe B2: Partial verify in stage_history (QA passed, UI still running) -> no dismiss
  "206": mkTicket(206, "TKT-0206", "Partial verify non-dismissal", "in_progress", [
    mkEntry(
      601,
      206,
      "ui_grader",
      "ui_grade",
      "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n### UI-7: Cycle 1 mobile overflow",
      "2026-12-10T01:10:00Z"
    ),
    mkEntry(
      602,
      206,
      "qa",
      "qa_report",
      "# QA Report (Cycle 2)\n\nVerdict: PASS\n\nAll C2 QA checks pass.",
      "2026-12-10T01:30:00Z"
    ),
  ]),
  // Probe C: Code fence spoofing + heading-only verdict + unicode truncation
  "207": mkTicket(207, "TKT-0207", "Code fence & unicode", "in_progress", [
    mkEntry(
      701,
      207,
      "qa",
      "qa_report",
      "# QA Report (Cycle 1)\n\n" +
        "## Overall Verdict\n\nFAIL\n\n" +
        "```markdown\n### DEF-999: Fenced decoy heading must be ignored\n```\n\n" +
        "- **AC-1:** PASS (confirming FAIL keyword in prose is ignored)\n" +
        "- **Blocker:** Unicode café 🚀 defect headline exceeding eighty-five " +
        "chars around `very_long_token_identifier_here` end\n",
      "2026-12-10T01:10:00Z"
    ),
    mkEntry(
      702,
      207,
      "ui_grader",
      "ui_grade",
      "# UI Grade (Cycle 1)\n\n" +
        "```markdown\nVerdict: FAIL\n### UI-999: Fenced decoy fail\n```\n\n" +
        "Verdict: PASS\n\nAll checks passed.\n",
      "2026-12-10T01:12:00Z"
    ),
  ]),
  // Probe D1: Partial dual-fail (QA structured, UI unstructured) + poll index shift
  "208": mkTicket(208, "TKT-0208", "Partial dual-fail & index shift", "in_progress", [
    mkEntry(
      801,
      208,
      "qa",
      "qa_report",
      "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Missing guard\n\n" + fillerLines,
      "2026-12-10T01:10:00Z"
    ),
    mkEntry(
      802,
      208,
      "ui_grader",
      "ui_grade",
      "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\nUnstructured visual note only.\n\n" + fillerLines,
      "2026-12-10T01:12:00Z"
    ),
  ]),
  // Probe D2: Terminal failed with Escalated on Cycle 2 -> strict red .is-danger
  "209": mkTicket(209, "TKT-0209", "Escalated terminal precedence", "blocked", [
    mkEntry(901, 209, "qa", "qa_report", "Verdict: FAIL\n### DEF-1: Fail", "2026-12-10T01:10:00Z"),
  ]),
  // Probe D3: Reverse partial dual-fail (UI structured, QA unstructured)
  "210": mkTicket(210, "TKT-0210", "Reverse partial dual-fail", "in_progress", [
    mkEntry(
      1001,
      210,
      "qa",
      "qa_report",
      "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\nFreeform failure.",
      "2026-12-10T01:10:00Z"
    ),
    mkEntry(
      1002,
      210,
      "ui_grader",
      "ui_grade",
      "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n### UI-4: Clipped label",
      "2026-12-10T01:12:00Z"
    ),
  ]),
};

const crewRuns = [
  mkRun(201, "TKT-0201", { current_cycle: 0, current_stage: "DEV-C0" }),
  mkRun(202, "TKT-0202", { current_cycle: -2, current_stage: "DEV" }),
  mkRun(203, "TKT-0203", { current_cycle: "2" }),
  mkRun(204, "TKT-0204", {
    source: "cli",
    current_cycle: 12,
    max_cycles: 15,
    current_stage: "DEV-C12",
  }),
  mkRun(205, "TKT-0205", {}),
  mkRun(206, "TKT-0206", {
    source: "ui",
    current_stage: "UI-GRADER-C2",
    active_roles: ["ui-grader"],
    stage_history: [
      { stage: "QA-C2", role: "qa", step: "verify", cycle: 2, status: "passed", verdict: "pass" },
      {
        stage: "UI-GRADER-C2",
        role: "ui-grader",
        step: "verify",
        cycle: 2,
        status: "running",
        verdict: null,
      },
    ],
  }),
  mkRun(207, "TKT-0207", {}),
  mkRun(208, "TKT-0208", {}),
  mkRun(209, "TKT-0209", {
    status: "failed",
    source: "ui",
    max_cycles: 2,
    exit_code: 1,
    current_stage: "QA-C2",
    active_roles: [],
    friction_summary: "Escalated after 2 cycles: QA still failing",
    failure_reason: "Escalated: max cycles (2) reached without passing QA",
  }),
  mkRun(210, "TKT-0210", {}),
];

function buildDashboardPayload() {
  return {
    generated_at: "2026-12-10T03:15:00Z",
    git_commit: "2b0672e",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok",
      source: "test",
      total: Object.keys(ticketsById).length,
      by_status: { in_progress: 9, blocked: 1 },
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
}

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  const m = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (m) {
    const detail = ticketsById[m[1]];
    return {
      ok: Boolean(detail),
      status: detail ? 200 : 404,
      async json() { return detail || { detail: "Not found" }; },
    };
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
    setTimeout: trackedSetTimeout,
    clearTimeout: trackedClearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: trackedSetTimeout,
  clearTimeout: trackedClearTimeout,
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
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function findTicketButtonByKey(ticketList, key) {
  return walkNodes(ticketList).find(
    (n) => n.tagName === "BUTTON" && n.textContent.includes(key)
  );
}

function getJumpButtons(actionsSlot) {
  return walkNodes(actionsSlot).filter(
    (n) => n.tagName === "BUTTON" && n.classList.contains("crew-friction-jump-btn")
  );
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ticketList = getOrCreateById("boss-ticket-list");
  const ticketListDisclosure = getOrCreateById("boss-ticket-list-disclosure");
  const friction = getOrCreateById("boss-crew-friction");
  const frictionLabel = getOrCreateById("boss-crew-friction-label");
  const frictionText = getOrCreateById("boss-crew-friction-text");
  const frictionActions = getOrCreateById("boss-crew-friction-actions");
  const dialogueThread = getOrCreateById("boss-dialogue-thread");
  const refreshBtn = getOrCreateById("refresh-btn");

  const showAllBtn = walkNodes(ticketListDisclosure).find((n) => n.tagName === "BUTTON");
  if (showAllBtn) { showAllBtn.click(); await flush(); }

  // Probe A1-A3: Degenerate cycles (0, -2, "2") must stay hidden without crashing
  for (const key of ["TKT-0201", "TKT-0202", "TKT-0203"]) {
    findTicketButtonByKey(ticketList, key).click();
    await flush();
    assert.strictEqual(
      friction.classList.contains("hidden"),
      true,
      `Degenerate cycle ${key} must hide spotlight`
    );
  }

  // Probe A4: Double-digit Cycle 12/15 + null fields + falsy entry.id === 0 jump
  findTicketButtonByKey(ticketList, "TKT-0204").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 12");
  assert.strictEqual(frictionText.textContent, "QA C11 Fail: DEF-11: Falsy ID zero target");
  const pA4Btns = getJumpButtons(frictionActions);
  assert.strictEqual(pA4Btns.length, 1);
  assert.strictEqual(pA4Btns[0].textContent, "View C11 Report");
  assert.strictEqual(
    pA4Btns[0].getAttribute("aria-label"),
    "View Cycle 11 QA Report in Full Timeline"
  );
  pA4Btns[0].click();
  assert.strictEqual(
    dialogueThread.children[0].getAttribute("data-context-entry-key"),
    "ticket-msg|204|0|2026-12-10T01:10:00Z"
  );
  assert.strictEqual(dialogueThread.children[0].classList.contains("is-spotlight-target"), true);
  const id0Body = walkNodes(dialogueThread.children[0]).find((n) =>
    n.classList.contains("boss-dialogue-msg-body")
  );
  assert.strictEqual(
    id0Body.classList.contains("md-clamped-msg"),
    false,
    "Falsy id=0 report must be expanded"
  );

  // Probe B1: Multi-reopen slices strictly after latest reopen
  findTicketButtonByKey(ticketList, "TKT-0205").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(frictionText.textContent, "QA C1 Fail: DEF-3: Current run 3 defect");
  assert.ok(!frictionText.textContent.includes("DEF-1"));
  assert.ok(!frictionText.textContent.includes("DEF-2"));

  // Probe B2: Partial verify (QA C2 passed, UI C2 still running) must NOT dismiss
  findTicketButtonByKey(ticketList, "TKT-0206").click();
  await flush();
  assert.strictEqual(
    friction.classList.contains("hidden"),
    false,
    "Must not dismiss while UI C2 is still running"
  );
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.ok(frictionText.textContent.includes("UI-7: Cycle 1 mobile overflow"));

  // Probe C: Code fence spoofing + heading-only verdict + unicode truncation
  findTicketButtonByKey(ticketList, "TKT-0207").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.ok(!frictionText.textContent.includes("DEF-999"), "Must ignore fenced defect heading");
  assert.ok(!frictionText.textContent.includes("UI-999"), "Must ignore fenced UI defect");
  assert.ok(!frictionText.textContent.includes("AC-1"), "Must ignore PASS-before-FAIL AC bullet");
  assert.ok(frictionText.textContent.includes("Unicode café 🚀"), "Must preserve unicode cleanly");
  assert.ok(
    frictionText.textContent.includes("UI Grader C1: Pass"),
    "Fenced FAIL must not override real PASS"
  );
  assert.ok(frictionText.textContent.includes("…"), "Oversized headline must truncate");
  const qaPart = frictionText.textContent.split(" · ")[0].replace(/^QA C1 Fail: /, "");
  assert.ok(qaPart.length <= 85, `QA headline must be <= 85 chars, got ${qaPart.length}`);
  assert.strictEqual(
    (qaPart.match(/`/g) || []).length % 2,
    0,
    "Truncated headline must have balanced backticks"
  );

  // Probe D1: Partial dual-fail + poll index shift + rapid re-click timer cleanup
  findTicketButtonByKey(ticketList, "TKT-0208").click();
  await flush();
  assert.strictEqual(
    frictionText.textContent,
    "QA C1 Fail: DEF-1: Missing guard · UI Grader C1: Fail"
  );
  const d1Btns = getJumpButtons(frictionActions);
  assert.strictEqual(d1Btns.length, 2);
  assert.strictEqual(d1Btns[0].textContent, "View QA Report");
  assert.strictEqual(d1Btns[1].textContent, "View UI Grade");

  d1Btns[0].click();
  const clearedBeforeReclick = clearedTimerIds.length;
  const activeAfterFirst = Array.from(activeTimers.values()).filter((t) => t.delay === 2600).length;
  assert.strictEqual(activeAfterFirst, 1);

  // Background poll prepends 2 earlier entries (shifting id 802 from idx 1 to idx 3)
  ticketsById["208"] = {
    ...ticketsById["208"],
    context: [
      mkEntry(799, 208, "user", "comment", "Prepended 1", "2026-12-10T01:01:00Z"),
      mkEntry(800, 208, "boss", "comment", "Prepended 2", "2026-12-10T01:02:00Z"),
      ...ticketsById["208"].context,
    ],
  };
  refreshBtn.click();
  await flush();

  // Click cached d1Btns[1] (old contextIndex=1, entry.id=802) -> re-resolves to idx 3
  d1Btns[1].click();
  assert.ok(
    clearedTimerIds.length > clearedBeforeReclick,
    "Re-click must cancel prior highlight timer"
  );
  const activeAfterSecond = Array.from(activeTimers.values()).filter(
    (t) => t.delay === 2600
  ).length;
  assert.strictEqual(activeAfterSecond, 1, "Only 1 active highlight timer permitted");
  assert.strictEqual(dialogueThread.children.length, 4);
  assert.strictEqual(
    dialogueThread.children[3].getAttribute("data-context-entry-key"),
    "ticket-msg|208|802|2026-12-10T01:12:00Z"
  );
  assert.strictEqual(
    dialogueThread.children[3].classList.contains("is-spotlight-target"),
    true,
    "Must re-resolve shifted target entry by entry.id"
  );

  // Probe D2: Terminal failed with Escalated on Cycle 2 -> strict red .is-danger
  findTicketButtonByKey(ticketList, "TKT-0209").click();
  await flush();
  assert.strictEqual(friction.classList.contains("is-danger"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), false);
  assert.strictEqual(friction.getAttribute("role"), "alert");
  assert.strictEqual(frictionLabel.textContent, "✕ Escalated");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // Probe D3: Reverse partial dual-fail (UI structured + QA unstructured)
  findTicketButtonByKey(ticketList, "TKT-0210").click();
  await flush();
  assert.strictEqual(
    frictionText.textContent,
    "UI Grader C1 Fail: UI-4: Clipped label · QA C1: Fail"
  );
  const d3Btns = getJumpButtons(frictionActions);
  assert.strictEqual(d3Btns.length, 2);
  assert.strictEqual(d3Btns[0].textContent, "View QA Report");
  assert.strictEqual(d3Btns[1].textContent, "View UI Grade");

  assert.strictEqual(innerHtmlAssignments, 0);
  assert.strictEqual(nativeTitleAssignments, 0);
  console.log("ALL_QA_GODEL_SPOTLIGHT_PROBES_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    result = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, (
        f"QA GÖDEL Node DOM probes failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_QA_GODEL_SPOTLIGHT_PROBES_PASSED" in result.stdout
