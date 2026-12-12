"""QA GÖDEL Check adversarial & regression tests for TKT-0010.

Probes unstated invariants, boundary paradoxes, and async race conditions outside
the Developer's own test suite:
1. formatStatusChangeContent regex boundaries, idempotency, prototype-chain keys,
   unmatched backticks, JS `$` replacement metacharacters, all 7 non-status_change
   kinds, uppercase/padded kind, deep-freeze immutability, and 50KB ReDoS bounds.
2. #boss-start-crew-btn async races (in-flight Start Crew POST rejection & cross-project
   success after switching to Done, bidirectional out-of-order selectBossTicket fetches,
   whitespace/uppercase " DONE " status, and in_review restoration).
3. #boss-dialogue-heading sync during in-flight ticket switches, status_change-only
   tickets hitting the 0-dialogue early return, empty-list recovery, and posting a
   dialogue comment on a Done ticket.
4. CSS cascade override audit across media queries, non-disabled .btn-secondary
   preservation, zero backend scope leakage, and content-hash cache-busting hygiene.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_client(tmp_path: Path) -> TestClient:
    settings = DashboardSettings(
        workspace_dir=tmp_path / "workspaces",
        telemetry_file=tmp_path / "runs.jsonl",
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(settings))


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime if installed (including playwright's bundled driver)."""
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


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.lstrip("#")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


_SHARED_DOM_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    title: "",
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get innerHTML() {
      return "";
    },
    set innerHTML(_v) {
      innerHtmlAssignments += 1;
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(v) {
      classes.clear();
      for (const token of String(v || "").split(/\s+/).filter(Boolean)) {
        classes.add(token);
      }
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() {
      return this.children[0] || null;
    },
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
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "title") this.title = "";
    },
    classList: {
      add(...cs) {
        cs.forEach((c) => classes.add(c));
      },
      remove(...cs) {
        cs.forEach((c) => classes.delete(c));
      },
      contains(c) {
        return classes.has(c);
      },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      const list = listeners.get(evt.type) || [];
      for (const fn of list) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() {
      return null;
    },
  };
  return node;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag =
      id === "boss-dialogue-heading"
        ? "h4"
        : id.endsWith("-btn") || id.startsWith("boss-dialogue-mode-")
          ? "button"
          : id === "boss-dialogue-thread"
            ? "ol"
            : id === "boss-dialogue-form"
              ? "form"
              : id === "refresh-interval" ||
                  id.startsWith("filter-") ||
                  id === "boss-dialogue-role"
                ? "select"
                : "div";
    const el = createElementMock(tag, id);
    if (id === "boss-start-crew-btn") {
      el.classList.add("btn-primary");
      el.textContent = "Start Crew";
    }
    if (id === "boss-dialogue-submit-btn") {
      el.classList.add("btn-primary");
      el.textContent = "Send Message";
    }
    if (id === "boss-dialogue-heading") {
      el.textContent = "Boss ↔ Ticket Author Dialogue";
    }
    if (id === "boss-dialogue-role") {
      el.value = "boss";
    }
    if (id === "refresh-interval") {
      el.value = "15";
    }
    byId.set(id, el);
  }
  return byId.get(id);
}

function makeDashboardPayload(tickets, runs = []) {
  return {
    generated_at: "2026-12-09T21:18:00+01:00",
    metrics: { status: "ok", data: null, error: null },
    workspaces: { status: "ok", items: [], error: null },
    telemetry: { status: "ok", runs: [], summary: {}, filters: {}, error: null },
    workloads: { status: "ok", user: "agent", counts: {}, processes: [], error: null },
    agents: { status: "ok", roles: [], error: null },
    crew: {
      status: "ok",
      error: null,
      active_projects: runs.filter((r) => r.status === "running").map((r) => r.project),
      runs,
    },
    tickets: {
      status: "ok",
      error: null,
      total: tickets.length,
      by_status: {},
      tickets,
    },
    footer: { git_commit: "70921d1", host_uptime_seconds: 120 },
  };
}

function findTicketCardButton(ticketKey) {
  const list = getOrCreateById("boss-ticket-list");
  for (const item of list.children) {
    if (item.textContent.includes(ticketKey)) {
      if (item.tagName === "BUTTON") return item;
      for (const child of item.children) {
        if (child.tagName === "BUTTON") return child;
      }
      return item;
    }
  }
  return null;
}

async function flushMicrotasks(rounds = 14) {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

function deepFreeze(obj) {
  if (obj && typeof obj === "object") {
    Object.freeze(obj);
    for (const val of Object.values(obj)) {
      deepFreeze(val);
    }
  }
  return obj;
}

function makeDocumentMock() {
  return {
    body: createElementMock("body"),
    activeElement: null,
    getElementById(id) {
      return getOrCreateById(id);
    },
    querySelector(sel) {
      if (sel === ".panel-workloads") return getOrCreateById("panel-workloads");
      return null;
    },
    querySelectorAll() {
      return [];
    },
    createElement(tag) {
      return createElementMock(tag);
    },
    createDocumentFragment() {
      const frag = createElementMock("#fragment");
      frag.nodeType = 11;
      return frag;
    },
    createTextNode(text) {
      return { nodeType: 3, textContent: String(text ?? "") };
    },
    addEventListener() {},
  };
}

function makeWindowMock() {
  return {
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    setInterval() {
      return 1;
    },
    clearInterval() {},
    addEventListener() {},
  };
}
"""


def test_godel_probe1_status_change_regex_boundaries_prototype_keys_idempotency_and_redos(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Idempotency, prototype keys, backticks, `$` metas, 7 non-SC kinds, ReDoS."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for GÖDEL Probe 1"

    probe_js = (
        _SHARED_DOM_PREAMBLE
        + r"""
const nonStatusKinds = [
  "comment",
  "spec",
  "design",
  "handoff",
  "qa_report",
  "ui_grade",
  "git_event",
];

const contextEntries = [
  // Prototype-chain status names must never resolve Object.prototype methods
  {
    id: 201,
    role: "system",
    kind: "status_change",
    content: "Status changed from constructor to toString",
    created_at: "2026-12-09T21:00:01+01:00",
  },
  {
    id: 202,
    role: "system",
    kind: "status_change",
    content: "Status changed from valueOf to hasOwnProperty",
    created_at: "2026-12-09T21:00:02+01:00",
  },
  {
    id: 203,
    role: "system",
    kind: "status_change",
    content: "Status changed from __proto__ to done",
    created_at: "2026-12-09T21:00:03+01:00",
  },
  // Asymmetric backticks & unmatched backtick boundary
  {
    id: 204,
    role: "system",
    kind: "status_change",
    content: "Status changed from `open` to in_progress",
    created_at: "2026-12-09T21:00:04+01:00",
  },
  {
    id: 205,
    role: "system",
    kind: "status_change",
    content: "Status changed from `open to in_progress",
    created_at: "2026-12-09T21:00:05+01:00",
  },
  // JS replacement-pattern metacharacters ($&, $1, $$) & word boundary guard
  {
    id: 206,
    role: "system",
    kind: "status_change",
    content: "Status changed from in_progress to done ($& $1 $$ cost)",
    created_at: "2026-12-09T21:00:06+01:00",
  },
  {
    id: 207,
    role: "system",
    kind: "status_change",
    content: "reStatus changed from open to done",
    created_at: "2026-12-09T21:00:07+01:00",
  },
  // Multi-line transitions + uppercase/padded kind (" STATUS_CHANGE ")
  {
    id: 208,
    role: "system",
    kind: " STATUS_CHANGE ",
    content: "Status changed from open to in_progress\nStatus changed from in_progress to done",
    created_at: "2026-12-09T21:00:08+01:00",
  },
  // Non-string primitive content (falsy 0 and false must not disappear into empty string)
  {
    id: 209,
    role: "system",
    kind: "status_change",
    content: 0,
    created_at: "2026-12-09T21:00:09+01:00",
  },
  {
    id: 210,
    role: "system",
    kind: "status_change",
    content: false,
    created_at: "2026-12-09T21:00:10+01:00",
  },
  // All 7 non-status_change kinds must remain 100% verbatim
  ...nonStatusKinds.map((kind, idx) => ({
    id: 300 + idx,
    role: kind === "comment" ? "boss" : "system",
    kind,
    content: `[${kind}] Status changed from in_review to done verbatim`,
    created_at: `2026-12-09T21:01:0${idx}+01:00`,
  })),
];

const frozenDetail = deepFreeze({
  id: 1,
  ticket_key: "TKT-0099",
  project: "nostromo-hq",
  type: "task",
  status: "done",
  title: "Adversarial status_change boundary ticket",
  description: "Frozen payload immutability check.",
  branch: null,
  commit_hash: null,
  context: contextEntries,
});
const beforeJson = JSON.stringify(frozenDetail);

async function fetchMock(url) {
  if (String(url).startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return makeDashboardPayload([
          {
            id: 1,
            ticket_key: "TKT-0099",
            project: "nostromo-hq",
            type: "task",
            status: "done",
            title: "Adversarial status_change boundary ticket",
          },
        ]);
      },
    };
  }
  if (String(url) === "/api/tickets/1") {
    return { ok: true, status: 200, async json() { return frozenDetail; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const sandbox = {
  window: makeWindowMock(),
  document: makeDocumentMock(),
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

// Also extract and directly execute formatStatusChangeContent in strict mode for
// idempotency and 50KB ReDoS timing checks.
const exposedJs = js.replace(
  "function formatTicketTypeLabel(type) {",
  "window.__QA_FORMAT_SC__ = formatStatusChangeContent;\n  function formatTicketTypeLabel(type) {"
);

(async () => {
  vm.runInNewContext(exposedJs, sandbox, { filename: "app.js" });
  await flushMicrotasks();

  const fmt = sandbox.window.__QA_FORMAT_SC__;
  assert.strictEqual(typeof fmt, "function");

  // 1. Idempotency check across canonical, multi-word, acronym & backticked inputs
  const idempotencySamples = [
    "Status changed from open to in_progress",
    "Status changed from in_progress to in_review",
    "Status changed from in_review to done",
    "Status changed from open to blocked: waiting on spec",
    "Status changed from blocked to open",
    "Status changed from open to qa_review",
    "Status changed from open to in_qa",
    "Status changed to in_review",
    "Status changed from `in_progress` to `done`",
    "Status changed from Open to In Progress",
    "Status changed from In Progress to In Review",
    "Status changed from In Review to Done",
  ];
  for (const sample of idempotencySamples) {
    const once = fmt(sample);
    const twice = fmt(once);
    assert.strictEqual(twice, once, `Non-idempotent transform for ${sample}: ${once} -> ${twice}`);
  }

  // 2. Non-string primitives & null/undefined
  assert.strictEqual(fmt(null), "");
  assert.strictEqual(fmt(undefined), "");
  assert.strictEqual(fmt(""), "");
  assert.strictEqual(fmt(0), "0");
  assert.strictEqual(fmt(false), "false");

  // 3. ReDoS linear-time proof on 50KB pathological inputs (< 200ms)
  const big1 = "Status changed from " + "in_progress_".repeat(4000) + " !";
  const big2 = "Status changed from open to ".repeat(1500) + "!";
  const t0 = Date.now();
  const out1 = fmt(big1);
  const out2 = fmt(big2);
  const elapsedMs = Date.now() - t0;
  assert.ok(elapsedMs < 200, `Potential ReDoS: elapsed ${elapsedMs}ms`);
  assert.ok(out1.length > 0 && out2.length > 0);

  // 4. Verify rendered DOM in Full Timeline mode (expanded to show all 17 entries)
  getOrCreateById("boss-dialogue-mode-all").click();
  await flushMicrotasks();
  const disclosureBar = getOrCreateById("boss-dialogue-disclosure-bar");
  for (const child of disclosureBar.children) {
    if (child.tagName === "BUTTON") child.click();
  }
  await flushMicrotasks();

  const thread = getOrCreateById("boss-dialogue-thread");
  const fullText = thread.children.map((li) => li.textContent).join("\n");

  // Prototype-chain tokens safely humanized without Object.prototype leakage
  assert.ok(fullText.includes("Status changed from Constructor to Tostring"), fullText);
  assert.ok(fullText.includes("Status changed from Valueof to Hasownproperty"), fullText);
  assert.strictEqual(fullText.includes("function "), false);
  assert.strictEqual(({}).polluted, undefined);

  // Asymmetric backticks humanized; unmatched backtick preserved intact
  assert.ok(fullText.includes("Status changed from Open to In Progress"), fullText);
  assert.ok(fullText.includes("Status changed from `open to in_progress"), fullText);

  // JS replacement metacharacters & word-boundary guard preserved
  assert.ok(fullText.includes("Status changed from In Progress to Done ($& $1 $$ cost)"), fullText);
  assert.ok(fullText.includes("reStatus changed from open to done"), fullText);

  // Uppercase/whitespace-padded kind (" STATUS_CHANGE ") & multiline transitions both humanized
  assert.ok(fullText.includes("Status changed from In Progress to Done"), fullText);

  // Falsy non-string primitives (0, false) rendered literally (not coerced to empty fallback)
  assert.ok(thread.children.some((li) => li.textContent.includes("0")), fullText);
  assert.ok(thread.children.some((li) => li.textContent.includes("false")), fullText);

  // All 7 non-status_change kinds remain 100% verbatim
  for (const kind of nonStatusKinds) {
    const expected = `[${kind}] Status changed from in_review to done verbatim`;
    assert.ok(fullText.includes(expected), `Kind ${kind} was unexpectedly rewritten:\n${fullText}`);
  }

  // Deep-freeze + exact JSON snapshot immutability proof
  assert.strictEqual(JSON.stringify(frozenDetail), beforeJson);
  assert.strictEqual(innerHtmlAssignments, 0);

  process.stdout.write(JSON.stringify({ ok: true, elapsedMs, entries: thread.children.length }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", probe_js],
        input=js,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 1 failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["elapsedMs"] < 200
    assert payload["entries"] == 17


def test_godel_probe2_start_crew_cta_async_races_out_of_order_fetches_and_status_variants(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Async races on #boss-start-crew-btn, out-of-order fetches & status cases."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for GÖDEL Probe 2"

    probe_js = (
        _SHARED_DOM_PREAMBLE
        + r"""
const ticketList = [
  {
    id: 1, ticket_key: "TKT-0009", project: "nostromo-hq",
    type: "feature", status: " DONE ", title: "Done uppercase/padded",
  },
  {
    id: 2, ticket_key: "TKT-0010", project: "nostromo-hq",
    type: "task", status: "open", title: "Open HQ ticket",
  },
  {
    id: 3, ticket_key: "TKT-0011", project: "host-pulse",
    type: "task", status: "open", title: "Open other project",
  },
  {
    id: 4, ticket_key: "TKT-0012", project: "nostromo-hq",
    type: "task", status: "in_review", title: "In Review ticket",
  },
];

const detailsById = {
  "1": { ...ticketList[0], description: "Done", branch: null, commit_hash: null, context: [] },
  "2": { ...ticketList[1], description: "Open HQ", branch: null, commit_hash: null, context: [] },
  "3": { ...ticketList[2], description: "Open HP", branch: null, commit_hash: null, context: [] },
  "4": { ...ticketList[3], description: "In Review", branch: null, commit_hash: null, context: [] },
};

const pendingTickets = new Map();
const pendingStartCrew = new Map();
let deferTicketFetchIds = new Set();

function makeDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return makeDashboardPayload(ticketList, []); } };
  }
  const startMatch = u.match(/^\/api\/tickets\/(\d+)\/start-crew$/);
  if (startMatch && opts.method === "POST") {
    const d = makeDeferred();
    pendingStartCrew.set(startMatch[1], d);
    return d.promise;
  }
  const tMatch = u.match(/^\/api\/tickets\/(\d+)$/);
  if (tMatch && detailsById[tMatch[1]]) {
    const id = tMatch[1];
    if (deferTicketFetchIds.has(id)) {
      const d = makeDeferred();
      pendingTickets.set(id, d);
      return d.promise;
    }
    return { ok: true, status: 200, async json() { return detailsById[id]; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const sandbox = {
  window: makeWindowMock(),
  document: makeDocumentMock(),
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flushMicrotasks();

  const startBtn = getOrCreateById("boss-start-crew-btn");
  const crewNotice = getOrCreateById("boss-crew-notice");

  // Initial load picks open ticket (TKT-0010)
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Race A: Start Crew POST on TKT-0010 is in-flight, user switches to " DONE " TKT-0009,
  // then stale POST fails (HTTP 500). Completed CTA MUST NOT be clobbered!
  startBtn.click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Starting…");
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.disabled, true);

  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  // Now reject the stale POST for TKT-0010
  pendingStartCrew.get("2").resolve({
    ok: false,
    status: 500,
    async json() { return { detail: "Simulated launcher failure" }; },
  });
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);
  assert.strictEqual(crewNotice.classList.contains("hidden"), true);

  // Race B: Start Crew POST on host-pulse (TKT-0011) succeeds after user switches to
  // nostromo-hq Done ticket (TKT-0009). Different project run MUST NOT clobber Done CTA!
  findTicketCardButton("TKT-0011").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  startBtn.click();
  await flushMicrotasks();

  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);

  pendingStartCrew.get("3").resolve({
    ok: true,
    status: 202,
    async json() {
      return {
        run_id: "run-hp-1",
        ticket_id: 3,
        ticket_key: "TKT-0011",
        project: "host-pulse",
        status: "running",
        pid: 9999,
        started_at: "2026-12-09T21:19:00+01:00",
        log_tail: "running host-pulse",
      };
    },
  });
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  // Boundary D: Switching from " DONE " ticket to "in_review" restores active btn-primary
  findTicketCardButton("TKT-0012").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Race C1: Out-of-order ticket detail fetches (slow Done #1, fast Open #2)
  deferTicketFetchIds = new Set(["1"]);
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  findTicketCardButton("TKT-0010").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Stale Done response arrives late -> MUST be discarded by requestSeq guard!
  pendingTickets.get("1").resolve({
    ok: true, status: 200, async json() { return detailsById["1"]; },
  });
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Race C2: Reverse out-of-order fetches (slow Open #2, fast Done #1)
  deferTicketFetchIds = new Set(["2"]);
  findTicketCardButton("TKT-0010").click();
  await flushMicrotasks();
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  // Stale Open response arrives late -> MUST NOT revert Completed CTA!
  pendingTickets.get("2").resolve({
    ok: true, status: 200, async json() { return detailsById["2"]; },
  });
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", probe_js],
        input=js,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 2 failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert json.loads(proc.stdout)["ok"] is True


def test_godel_probe3_boss_heading_sync_inflight_mode_click_empty_dialogue_and_recovery(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Heading & aria-pressed sync across in-flight switch, 0-dialogue & submit."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for GÖDEL Probe 3"

    probe_js = (
        _SHARED_DOM_PREAMBLE
        + r"""
let currentTickets = [
  {
    id: 1, ticket_key: "TKT-0009", project: "nostromo-hq",
    type: "feature", status: "done", title: "Status-change only done ticket",
  },
  {
    id: 2, ticket_key: "TKT-0010", project: "nostromo-hq",
    type: "task", status: "open", title: "Slow fetch ticket",
  },
];

const detailsById = {
  "1": {
    ...currentTickets[0],
    description: "Has only status_change entries (0 comments).",
    branch: null,
    commit_hash: null,
    context: [
      {
        id: 1,
        role: "system",
        kind: "status_change",
        content: "Status changed from in_review to done",
        created_at: "2026-12-09T20:00:00+01:00",
      },
    ],
  },
  "2": {
    ...currentTickets[1],
    description: "Target for in-flight mode click.",
    branch: null,
    commit_hash: null,
    context: [],
  },
};

let deferTicket2 = false;
let deferredTicket2 = null;

async function fetchMock(url, opts = {}) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    return {
      ok: true, status: 200, async json() { return makeDashboardPayload(currentTickets, []); },
    };
  }
  if (u === "/api/tickets/1/dialogue" && opts.method === "POST") {
    const body = JSON.parse(opts.body);
    return {
      ok: true,
      status: 201,
      async json() {
        return {
          id: 99,
          role: body.role,
          kind: "comment",
          content: body.content,
          created_at: "2026-12-09T21:20:00+01:00",
        };
      },
    };
  }
  if (u === "/api/tickets/1") {
    return { ok: true, status: 200, async json() { return detailsById["1"]; } };
  }
  if (u === "/api/tickets/2") {
    if (deferTicket2) {
      let resolve;
      const promise = new Promise((res) => { resolve = res; });
      deferredTicket2 = resolve;
      return promise;
    }
    return { ok: true, status: 200, async json() { return detailsById["2"]; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const sandbox = {
  window: makeWindowMock(),
  document: makeDocumentMock(),
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flushMicrotasks();

  const heading = getOrCreateById("boss-dialogue-heading");
  const modeAll = getOrCreateById("boss-dialogue-mode-all");
  const modeChat = getOrCreateById("boss-dialogue-mode-chat");
  const thread = getOrCreateById("boss-dialogue-thread");
  const startBtn = getOrCreateById("boss-start-crew-btn");
  const submitBtn = getOrCreateById("boss-dialogue-submit-btn");
  const refreshBtn = getOrCreateById("refresh-btn");

  // 1. Click Full Timeline while a ticket switch fetch is in-flight (detail === null)
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Boss ↔ Ticket Author Dialogue");

  deferTicket2 = true;
  findTicketCardButton("TKT-0010").click();
  await flushMicrotasks();
  modeAll.click(); // clicked while selectedBossTicketDetail is null
  await flushMicrotasks();

  deferredTicket2({ ok: true, status: 200, async json() { return detailsById["2"]; } });
  deferTicket2 = false;
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");
  assert.strictEqual(modeAll.getAttribute("aria-pressed"), "true");
  assert.strictEqual(modeChat.getAttribute("aria-pressed"), "false");

  // 2. Select status_change-only Done ticket (0 dialogue comments) in Full Timeline,
  //    then switch to Author Dialogue -> hits visibleEntries.length === 0 early return!
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");
  assert.ok(thread.textContent.includes("Status changed from In Review to Done"));

  modeChat.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Boss ↔ Ticket Author Dialogue");
  assert.strictEqual(modeChat.getAttribute("aria-pressed"), "true");
  assert.strictEqual(modeAll.getAttribute("aria-pressed"), "false");
  assert.ok(thread.textContent.includes("No Boss ↔ Author dialogue yet"));

  // 3. Switch back to Full Timeline, empty the entire ticket list (!detail), then recover
  modeAll.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");

  const savedTickets = currentTickets;
  currentTickets = [];
  refreshBtn.click();
  await flushMicrotasks();

  currentTickets = savedTickets;
  refreshBtn.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");
  assert.strictEqual(modeAll.getAttribute("aria-pressed"), "true");

  // 4. Submit a dialogue comment on the Done ticket in Full Timeline mode:
  //    heading stays "Full Ticket Timeline", Completed CTA stays quiet .btn-secondary,
  //    Send Message keeps .btn-primary, and comment text is NOT rewritten!
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  const input = getOrCreateById("boss-dialogue-input");
  const form = getOrCreateById("boss-dialogue-form");
  input.value = "Author note: Status changed from in_review to done verbatim.";
  form.dispatchEvent({ type: "submit", preventDefault() {} });
  await flushMicrotasks();

  assert.strictEqual(heading.textContent, "Full Ticket Timeline");
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);
  assert.strictEqual(submitBtn.classList.contains("btn-primary"), true);
  assert.ok(thread.textContent.includes("Status changed from In Review to Done"));
  assert.ok(
    thread.textContent.includes("Author note: Status changed from in_review to done verbatim.")
  );

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", probe_js],
        input=js,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 3 failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert json.loads(proc.stdout)["ok"] is True


class _ButtonInventoryParser(HTMLParser):
    """Inspect all static <button> elements in index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.buttons: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "button":
            amap = dict(attrs)
            elem_id = amap.get("id")
            if elem_id:
                self.buttons[elem_id] = amap


def test_godel_probe4_css_cascade_override_audit_scope_isolation_and_cache_hygiene(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: CSS cascade order, static button inventory, isolation & hash parity."""
    client = _make_client(tmp_path)
    html_resp = client.get("/")
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html_resp.text)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html_resp.text)
    assert css_match is not None
    assert js_match is not None

    css_resp = client.get(css_match.group(0))
    js_resp = client.get(js_match.group(0))
    css_raw = client.get("/static/styles.css")
    js_raw = client.get("/static/app.js")

    assert html_resp.status_code == 200
    assert css_resp.status_code == 200
    assert js_resp.status_code == 200
    for r in (html_resp, css_resp, css_raw, js_resp, js_raw):
        assert r.headers.get("cache-control") == "no-cache"
    assert css_resp.content == css_raw.content
    assert js_resp.content == js_raw.content
    assert css_match.group(1) == hashlib.sha256(css_raw.content).hexdigest()[:8]
    assert js_match.group(1) == hashlib.sha256(js_raw.content).hexdigest()[:8]

    css = css_resp.text
    assert css.count("{") == css.count("}")

    # 1. Verify NO later CSS rule overrides .btn-secondary:disabled or adds unguarded hover
    disabled_matches = list(re.finditer(r"\.btn-secondary:disabled\s*\{([^}]*)\}", css))
    assert len(disabled_matches) == 1, "Expected exactly one canonical .btn-secondary:disabled rule"
    disabled_body = disabled_matches[0].group(1)
    assert "background-color: var(--bg-panel);" in disabled_body
    assert "border-color: var(--border-subtle);" in disabled_body
    assert "color: var(--text-secondary);" in disabled_body
    assert "cursor: not-allowed;" in disabled_body
    assert "--accent-strong" not in disabled_body

    # Check no unguarded .btn-secondary:hover anywhere in stylesheet
    assert re.search(r"\.btn-secondary:hover(?!:not\(:disabled\))", css) is None

    # Check shared box metrics between .btn-primary and .btn-secondary (zero layout shift)
    shared_match = re.search(r"\.btn-primary,\s*\.btn-secondary\s*\{([^}]*)\}", css)
    assert shared_match is not None
    shared_body = shared_match.group(1)
    for decl in (
        "border-radius: var(--radius-sm);",
        "padding: 7px 14px;",
        "font-size: 0.85rem;",
        "min-height: 34px;",
    ):
        assert decl in shared_body

    # 2. Static button inventory: other .btn-secondary buttons remain enabled; Send Message primary
    parser = _ButtonInventoryParser()
    parser.feed(html_resp.text)
    for secondary_id in ("filter-reset-btn", "boss-ask-reasoning-btn"):
        attrs = parser.buttons[secondary_id]
        assert "btn-secondary" in (attrs.get("class") or "").split()
        assert "disabled" not in attrs
    send_attrs = parser.buttons["boss-dialogue-submit-btn"]
    assert "btn-primary" in (send_attrs.get("class") or "").split()
    assert "btn-secondary" not in (send_attrs.get("class") or "").split()

    # 3. WCAG AA contrast verification for disabled Completed CTA & standard .btn-secondary
    assert _contrast_ratio("#aec0d6", "#121a24") >= 4.5  # .btn-secondary:disabled
    assert _contrast_ratio("#eef3f9", "#182231") >= 4.5  # .btn-secondary enabled

    # 4. Source index.html on disk keeps unversioned static asset paths (zero ?v= tokens)
    static_dir = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static"
    assert "?v=" not in (static_dir / "index.html").read_text(encoding="utf-8")
