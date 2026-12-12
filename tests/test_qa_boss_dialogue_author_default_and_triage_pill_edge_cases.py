"""Adversarial QA / GÖDEL Check regression tests for TKT-0036.

Probes unstated invariants and boundary paradoxes beyond the Developer test suite:
1. Out-of-order async GET & in-flight POST (success + failure) races across ticket switches.
2. Live dark custom tooltip synchronization & teardown when triage state transitions
   (`awaiting` -> `handled` -> `none`) occur while the pill is actively hovered/focused.
3. Dirty/case-variant/malformed context payloads & 8-step non-boss comment interleaving.
4. Empty-ticket-list -> repopulation role reset, string/int ID coercion on same-ticket polls,
   and early-return (`visibleEntries.length === 0`) stale-pill hygiene.
5. Backend dialogue proxy parity (`role="user"` and `role="boss"`) & static invariant audit.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings

_QA_VM_PRELUDE = r"""
const assert = require("assert");
const vm = require("vm");
const fs = require("fs");

const appSource = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor() { this._set = new Set(); }
  _sync(str) { this._set = new Set(String(str || "").split(/\s+/).filter(Boolean)); }
  add(...tokens) { for (const t of tokens) if (t) this._set.add(t); }
  remove(...tokens) { for (const t of tokens) this._set.delete(t); }
  toggle(token, force) {
    if (force === undefined) {
      if (this._set.has(token)) { this._set.delete(token); return false; }
      this._set.add(token); return true;
    }
    if (force) this._set.add(token); else this._set.delete(token);
    return Boolean(force);
  }
  contains(token) { return this._set.has(token); }
  toString() { return Array.from(this._set).join(" "); }
}

class MockElement {
  constructor(tagName = "div", id = "") {
    this.tagName = String(tagName).toUpperCase();
    this.nodeType = this.tagName === "#TEXT" ? 3 : this.tagName === "#FRAGMENT" ? 11 : 1;
    this.id = id;
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.attributes = Object.create(null);
    this.dataset = Object.create(null);
    this.style = Object.create(null);
    this.listeners = Object.create(null);
    this.classList = new MockClassList();
    this._textContent = "";
    this.value = "";
    this.disabled = false;
    this.checked = false;
    this.open = false;
    this.tabIndex = 0;
    this.isConnected = true;
    this.offsetWidth = 140;
    this.offsetHeight = 24;
  }
  get className() { return this.classList.toString(); }
  set className(val) { this.classList._sync(val); }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this.children = [];
    this._textContent = val === null || val === undefined ? "" : String(val);
  }
  get firstChild() { return this.children.length > 0 ? this.children[0] : null; }
  appendChild(child) {
    if (!child) return child;
    if (child.tagName === "#FRAGMENT") {
      for (const grand of child.children) {
        grand.parentNode = this;
        grand.parentElement = this;
        this.children.push(grand);
      }
      child.children = [];
      return child;
    }
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
    }
    return child;
  }
  setAttribute(name, value) {
    const strVal = String(value);
    this.attributes[name] = strVal;
    if (name === "class") this.className = strVal;
    if (name === "id") this.id = strVal;
    if (name.startsWith("data-")) {
      const camel = name.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = strVal;
    }
  }
  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name)
      ? this.attributes[name]
      : null;
  }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name); }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name.startsWith("data-")) {
      const camel = name.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      delete this.dataset[camel];
    }
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(event) {
    const type = event && event.type ? event.type : String(event);
    const ev =
      typeof event === "object"
        ? { preventDefault() {}, stopPropagation() {}, target: this, ...event }
        : { type, preventDefault() {}, stopPropagation() {}, target: this };
    for (const fn of this.listeners[type] || []) fn.call(this, ev);
  }
  click() { this.dispatchEvent({ type: "click" }); }
  focus() { documentMock.activeElement = this; }
  matches(selector) { return selector === ":focus-visible"; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
  getBoundingClientRect() {
    return { top: 40, left: 120, right: 260, bottom: 64, width: 140, height: 24 };
  }
}

const byId = Object.create(null);
function register(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  byId[id] = node;
  return node;
}

[
  ["overall-health-badge", "span"],
  ["last-updated", "time"],
  ["live-refresh-pill", "div"],
  ["live-refresh-toggle", "button"],
  ["live-refresh-label", "span"],
  ["refresh-interval", "select"],
  ["refresh-btn", "button"],
  ["global-error-banner", "div", "alert-banner alert-danger hidden"],
  ["panel-tab-overview", "div"],
  ["panel-tab-boss", "section"],
  ["panel-tab-ui-designer", "section"],
  ["panel-tab-dev", "section"],
  ["panel-tab-qa", "section"],
  ["panel-tab-ui-grader", "section"],
  ["boss-agent-core", "div"],
  ["tab-status-overview", "span"],
  ["tab-status-boss", "span"],
  ["tab-status-ui-designer", "span"],
  ["tab-status-dev", "span"],
  ["tab-status-qa", "span"],
  ["tab-status-ui-grader", "span"],
  ["overview-active-crews", "section"],
  ["overview-active-crews-badge", "span"],
  ["overview-active-crews-notice", "div", "hidden"],
  ["overview-active-crews-grid", "div"],
  ["boss-active-crews", "section"],
  ["boss-active-crews-summary", "span"],
  ["boss-active-crews-badge", "span"],
  ["boss-tickets-panel", "section"],
  ["boss-tickets-summary", "span"],
  ["boss-tickets-status-badge", "span"],
  ["boss-tickets-notice", "div", "alert-banner hidden"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div", "hidden"],
  ["boss-mobile-detail-bar", "div"],
  ["boss-mobile-back-btn", "button"],
  ["boss-mobile-detail-ticket-key", "span"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-detail", "div", "boss-dialogue-detail hidden"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div", "hidden"],
  ["boss-start-crew-btn", "button", "btn-primary"],
  ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-notice", "div", "alert-banner hidden"],
  ["boss-crew-log-box", "div", "hidden"],
  ["boss-crew-log-details", "details"],
  ["boss-crew-log-meta", "span"],
  ["boss-crew-log-tail", "pre"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-dialogue-mode-chat", "button"],
  ["boss-dialogue-mode-all", "button"],
  ["boss-dialogue-heading", "h4"],
  ["boss-dialogue-triage-status", "span", "boss-triage-pill hidden"],
  ["boss-dialogue-count", "span"],
  ["boss-dialogue-disclosure-bar", "div", "hidden"],
  ["boss-dialogue-thread", "ol"],
  ["boss-dialogue-error", "div", "alert-banner alert-danger hidden"],
  ["boss-dialogue-form", "form"],
  ["boss-dialogue-role", "select"],
  ["boss-ask-reasoning-btn", "button"],
  ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"],
  ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div", "hidden"],
  ["boss-dialogue-submit-btn", "button", "btn-primary"],
  ["boss-agent-details", "details"],
  ["boss-agent-details-meta", "span"],
  ["metrics-source", "span"],
  ["metrics-status-badge", "span"],
  ["metrics-notice", "div", "hidden"],
  ["metrics-body", "div"],
  ["workspaces-summary", "span"],
  ["workspaces-status-badge", "span"],
  ["workspaces-notice", "div", "hidden"],
  ["workspaces-body", "div"],
  ["workloads-user", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["workloads-list", "div"],
  ["count-pytest", "span"],
  ["count-chromium", "span"],
  ["count-podman", "span"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"],
  ["kpi-velocity-value", "span"],
  ["kpi-velocity-sub", "span"],
  ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"],
  ["kpi-friction-value", "span"],
  ["kpi-friction-sub", "span"],
  ["filter-project", "select"],
  ["filter-role", "select"],
  ["filter-crew", "select"],
  ["filter-status", "select"],
  ["filter-reset-btn", "button"],
  ["telemetry-table-body", "tbody"],
  ["telemetry-disclosure-bar", "div", "hidden"],
  ["footer-git-commit", "span"],
  ["footer-host-uptime", "span"],
  ["nostromo-tooltip", "div", "nostromo-tooltip hidden"],
].forEach(([id, tag, cls]) => register(id, tag, cls));

byId["boss-dialogue-role"].value = "user";
byId["refresh-interval"].value = "15";
byId["boss-dialogue-triage-status"].setAttribute("data-triage-state", "none");

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = register(`tab-${t}`, "button", "tab-btn");
  b.dataset.tab = t;
  return b;
});

const docListeners = Object.create(null);
const documentBody = new MockElement("body");
documentBody.appendChild(byId["nostromo-tooltip"]);
const documentMock = {
  activeElement: null,
  body: documentBody,
  documentElement: new MockElement("html"),
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll(sel) { return sel === ".tab-btn[data-tab]" ? tabButtons : []; },
  createElement(tag) { return new MockElement(tag); },
  createDocumentFragment() { return new MockElement("#FRAGMENT"); },
  createTextNode(text) { const n = new MockElement("#TEXT"); n.textContent = text; return n; },
  addEventListener(type, fn) {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
  dispatchEvent(ev) { for (const fn of docListeners[ev.type] || []) fn(ev); },
};

const flushMicrotasks = async () => {
  for (let i = 0; i < 12; i += 1) {
    await new Promise((r) => setImmediate(r));
  }
};
"""


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
        )
    )
    return TestClient(app)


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


def _run_node_scenario(tmp_path: Path, scenario_js: str) -> None:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for QA adversarial DOM tests"
    client = _make_client(tmp_path)
    app_js = client.get("/static/app.js").text
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(app_js, encoding="utf-8")

    runner_path = tmp_path / "qa_runner.js"
    runner_path.write_text(_QA_VM_PRELUDE + "\n" + scenario_js, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(runner_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, (
        f"QA Node VM scenario failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_godel_async_out_of_order_get_and_inflight_post_isolation(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Slow GET/POST from Ticket 1 must never poison Ticket 2 pill or role."""
    scenario = r"""
let seq = 1;
function mkEntry(tid, role, kind, content) {
  const id = seq++;
  return {
    id,
    ticket_id: tid,
    role,
    kind,
    content,
    artifact_path: null,
    created_at: `2026-12-10T08:${String(id).padStart(2, "0")}:00Z`,
  };
}

const ticketsById = {
  1: {
    id: 1,
    ticket_key: "TKT-0101",
    project: "nostromo-hq",
    type: "feature",
    title: "Blocked ticket with awaiting user comment",
    description: "Slow ticket.",
    status: "blocked",
    branch: "feat/TKT-0101",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [mkEntry(1, "user", "comment", "Waiting for triage")],
  },
  2: {
    id: 2,
    ticket_key: "TKT-0102",
    project: "nostromo-hq",
    type: "task",
    title: "Done ticket with zero dialogue",
    description: "Fast ticket.",
    status: "done",
    branch: null,
    commit_hash: "abc1234",
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [mkEntry(2, "system", "status_change", "Status changed to done")],
  },
};

let deferNextGet1 = false;
let resolveDeferredGet1 = null;
let deferNextPost = false;
let resolveDeferredPost = null;

function buildTicketsPayload() {
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  return {
    status: "ok",
    error: null,
    source: "qa",
    total: list.length,
    by_status: { open: 0, in_progress: 0, in_review: 0, blocked: 1, done: 1 },
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T08:00:00Z",
          git_commit: "fa6bfc2",
          metrics: { status: "ok", source: "qa" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: buildTicketsPayload(),
          crew: {
            status: "ok",
            error: null,
            active_projects: [],
            max_concurrent_crews: 2,
            runs: [],
          },
        };
      },
    };
  }
  const dlgMatch = /^\/api\/tickets\/(\d+)\/dialogue$/.exec(path);
  if (dlgMatch && method === "POST") {
    const tid = Number(dlgMatch[1]);
    const body = JSON.parse(opts.body || "{}");
    if (deferNextPost) {
      deferNextPost = false;
      return await new Promise((resolve) => {
        resolveDeferredPost = (mode) => {
          if (mode === "fail") {
            resolve({
              ok: false,
              status: 500,
              async json() { return { detail: "Late failure" }; },
            });
          } else {
            const entry = mkEntry(tid, body.role, "comment", body.content);
            ticketsById[tid].context.push(entry);
            resolve({ ok: true, status: 201, async json() { return entry; } });
          }
        };
      });
    }
    const entry = mkEntry(tid, body.role, "comment", body.content);
    ticketsById[tid].context.push(entry);
    return { ok: true, status: 201, async json() { return entry; } };
  }
  const detailMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (detailMatch && method === "GET") {
    const tid = Number(detailMatch[1]);
    if (tid === 1 && deferNextGet1) {
      deferNextGet1 = false;
      return await new Promise((resolve) => {
        resolveDeferredGet1 = () =>
          resolve({
            ok: true,
            status: 200,
            async json() { return JSON.parse(JSON.stringify(ticketsById[1])); },
          });
      });
    }
    return {
      ok: true,
      status: 200,
      async json() { return JSON.parse(JSON.stringify(ticketsById[tid])); },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  console,
  document: documentMock,
  window: {
    location: { hash: "#boss" },
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    history: { replaceState() {} },
    addEventListener() {},
    scrollTo() {},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  },
  location: { hash: "#boss" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: fetchMock,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  URLSearchParams,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSource, sandbox);

(async () => {
  await flushMicrotasks();

  const pill = byId["boss-dialogue-triage-status"];
  const roleSelect = byId["boss-dialogue-role"];
  const input = byId["boss-dialogue-input"];
  const form = byId["boss-dialogue-form"];
  const errBanner = byId["boss-dialogue-error"];

  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0101");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // 1. Race: slow GET for Ticket 1 resolves AFTER switching to Ticket 2 (0 dialogue entries)
  byId["boss-ticket-list"].children[1].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0102");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  deferNextGet1 = true;
  byId["boss-ticket-list"].children[0].click(); // starts slow GET 1
  byId["boss-ticket-list"].children[1].click(); // immediately switches back to fast GET 2
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0102");
  assert.strictEqual(pill.classList.contains("hidden"), true);

  // Now resolve stale GET 1 -> MUST be dropped; Ticket 2 stays clean ("none")
  assert.ok(resolveDeferredGet1);
  resolveDeferredGet1();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0102");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");

  // 2. Race: slow POST (success) on Ticket 1 resolves AFTER switching to Ticket 2
  byId["boss-ticket-list"].children[0].click();
  await flushMicrotasks();
  byId["boss-ask-reasoning-btn"].click();
  assert.strictEqual(roleSelect.value, "boss");

  deferNextPost = true;
  form.dispatchEvent({ type: "submit" }); // starts slow boss POST on Ticket 1
  byId["boss-ticket-list"].children[1].click(); // switch to Ticket 2 before POST resolves
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0102");
  assert.strictEqual(roleSelect.value, "user"); // reset to user
  assert.strictEqual(pill.classList.contains("hidden"), true);

  resolveDeferredPost("ok");
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0102");
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // 3. Race: slow POST (failure) on Ticket 1 resolves AFTER switching to Ticket 2
  byId["boss-ticket-list"].children[0].click();
  await flushMicrotasks();
  input.value = "Will fail late";
  deferNextPost = true;
  form.dispatchEvent({ type: "submit" });
  byId["boss-ticket-list"].children[1].click();
  await flushMicrotasks();

  resolveDeferredPost("fail");
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0102");
  assert.strictEqual(errBanner.classList.contains("hidden"), true);
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(byId["boss-dialogue-submit-btn"].disabled, false);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_scenario(tmp_path, scenario)


def test_godel_active_tooltip_live_sync_and_teardown_on_background_poll(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Active tooltip must live-update on awaiting->handled and close on ->none."""
    scenario = r"""
let seq = 1;
function mkEntry(tid, role, kind, content) {
  const id = seq++;
  return {
    id,
    ticket_id: tid,
    role,
    kind,
    content,
    artifact_path: null,
    created_at: `2026-12-10T08:${String(id).padStart(2, "0")}:00Z`,
  };
}

let ticket1 = {
  id: 1,
  ticket_key: "TKT-0201",
  project: "nostromo-hq",
  type: "feature",
  title: "Live tooltip transition test",
  description: "Tests active tooltip during polls.",
  status: "blocked",
  branch: "feat/TKT-0201",
  commit_hash: null,
  created_at: "2026-12-10T01:00:00Z",
  updated_at: "2026-12-10T02:00:00Z",
  context: [mkEntry(1, "user", "comment", "Author asks for reopen")],
};

let useStringIdInPoll = false;
let emptyTicketsMode = false;

function buildTicketsPayload() {
  if (emptyTicketsMode) {
    return {
      status: "ok",
      error: null,
      source: "qa",
      total: 0,
      by_status: { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      projects: [],
      tickets: [],
    };
  }
  const { context, ...summary } = ticket1;
  const idVal = useStringIdInPoll ? String(summary.id) : summary.id;
  return {
    status: "ok",
    error: null,
    source: "qa",
    total: 1,
    by_status: {
      open: ticket1.status === "open" ? 1 : 0,
      in_progress: 0,
      in_review: 0,
      blocked: ticket1.status === "blocked" ? 1 : 0,
      done: ticket1.status === "done" ? 1 : 0,
    },
    projects: ["nostromo-hq"],
    tickets: [{ ...summary, id: idVal }],
  };
}

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T08:00:00Z",
          git_commit: "fa6bfc2",
          metrics: { status: "ok", source: "qa" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: buildTicketsPayload(),
          crew: {
            status: "ok",
            error: null,
            active_projects: [],
            max_concurrent_crews: 2,
            runs: [],
          },
        };
      },
    };
  }
  if (/^\/api\/tickets\/1$/.test(path)) {
    return {
      ok: true,
      status: 200,
      async json() {
        const clone = JSON.parse(JSON.stringify(ticket1));
        if (useStringIdInPoll) clone.id = "1";
        return clone;
      },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  console,
  document: documentMock,
  window: {
    location: { hash: "#boss" },
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    history: { replaceState() {} },
    addEventListener() {},
    scrollTo() {},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  },
  location: { hash: "#boss" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: fetchMock,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  URLSearchParams,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSource, sandbox);

(async () => {
  await flushMicrotasks();

  const pill = byId["boss-dialogue-triage-status"];
  const tooltip = byId["nostromo-tooltip"];
  const roleSelect = byId["boss-dialogue-role"];
  const input = byId["boss-dialogue-input"];

  // 1. Hover/focus visible awaiting pill -> tooltip shows awaiting text
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  documentMock.dispatchEvent({ type: "mouseover", target: pill });
  assert.strictEqual(tooltip.classList.contains("hidden"), false);
  assert.ok(tooltip.textContent.includes("Boss Comment Watcher"));

  // Also set role="boss" + draft and switch API ID type to string "1" (GÖDEL Probe 4a)
  byId["boss-ask-reasoning-btn"].click();
  assert.strictEqual(roleSelect.value, "boss");
  const draft = input.value;
  useStringIdInPoll = true;

  // 2. Background poll transitions awaiting -> handled while tooltip stays active
  ticket1.context.push(mkEntry(1, "boss", "comment", "Boss replied"));
  byId["refresh-btn"].click();
  await flushMicrotasks();

  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");
  assert.strictEqual(tooltip.classList.contains("hidden"), false);
  assert.ok(tooltip.textContent.includes("already replied"));
  // String/number ID coercion kept isTicketSwitch === false, preserving role & draft
  assert.strictEqual(roleSelect.value, "boss");
  assert.strictEqual(input.value, draft);

  // 3. Background poll transitions status blocked -> open while tooltip is still active
  ticket1.status = "open";
  byId["refresh-btn"].click();
  await flushMicrotasks();

  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);
  assert.strictEqual(tooltip.classList.contains("hidden"), true);
  assert.strictEqual(tooltip.textContent, "");

  // 4. Empty list -> repopulation resets role back to "user" (GÖDEL Probe 4b)
  assert.strictEqual(roleSelect.value, "boss");
  emptyTicketsMode = true;
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-dialogue-detail"].classList.contains("hidden"), true);

  emptyTicketsMode = false;
  ticket1.status = "blocked";
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0201");
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_scenario(tmp_path, scenario)


def test_godel_dirty_payloads_case_variants_and_8_step_interleaving(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Malformed payloads, case/whitespace variants, and 8-step interleaving."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required"
    client = _make_client(tmp_path)
    app_js = client.get("/static/app.js").text

    # Extract deriveBossDialogueTriageState and its constants to test on adversarial inputs
    fn_match = re.search(
        r"(const BOSS_TRIAGE_WATCHED_STATUSES\s*=[\s\S]*?"
        r"function deriveBossDialogueTriageState\(detail\)\s*\{[\s\S]*?\n  \})",
        app_js,
    )
    assert fn_match is not None, "deriveBossDialogueTriageState not found in app.js"
    snippet = fn_match.group(1)

    probe_js = f"""
const assert = require("assert");
{snippet}

// 1. Null, undefined, primitives, malformed context, unknown statuses -> "none"
for (const bad of [
  null,
  undefined,
  "",
  "blocked",
  42,
  [],
  {{}},
  {{ status: null, context: [] }},
  {{ status: "blocked", context: null }},
  {{ status: "done", context: "not-an-array" }},
  {{ status: "archived", context: [{{ role: "user", kind: "comment" }}] }},
  {{ status: "open", context: [{{ role: "user", kind: "comment" }}] }},
  {{ status: "in_progress", context: [{{ role: "user", kind: "comment" }}] }},
  {{ status: "in_review", context: [{{ role: "user", kind: "comment" }}] }},
  {{ status: "blocked", context: [null, undefined, 0, "x", {{}}] }},
]) {{
  assert.strictEqual(
    deriveBossDialogueTriageState(bad),
    "none",
    `Failed for ${{JSON.stringify(bad)}}`
  );
}}

// 2. Uppercase & whitespace-padded status, kind, role + null entry tolerance
assert.strictEqual(
  deriveBossDialogueTriageState({{
    status: " BLOCKED ",
    context: [null, {{ role: " USER ", kind: " COMMENT ", content: "" }}],
  }}),
  "awaiting"
);
assert.strictEqual(
  deriveBossDialogueTriageState({{
    status: " Done ",
    context: [
      {{ role: " USER ", kind: " COMMENT " }},
      undefined,
      {{ role: " BOSS ", kind: " COMMENT " }},
    ],
  }}),
  "handled"
);

// 3. Complete 8-step interleaved timeline on a Done ticket
const ctx = [];
const check = (expected, label) => {{
  assert.strictEqual(
    deriveBossDialogueTriageState({{ status: "done", context: ctx }}),
    expected,
    `Step failed: ${{label}}`
  );
}};

ctx.push({{ role: "boss", kind: "comment" }});
check("none", "1. boss-only comment");

ctx.push({{ role: "user", kind: "comment" }});
check("awaiting", "2. user replies");

ctx.push({{ role: "qa", kind: "comment" }});
check("none", "3. non-boss qa comment after user (edge guard)");

ctx.push({{ role: "boss", kind: "comment" }});
check("handled", "4. boss replies after user + qa");

ctx.push({{ role: "dev", kind: "comment" }});
check("handled", "5. dev comment after boss keeps handled (lastBossIdx > lastUserIdx)");

ctx.push({{ role: "user", kind: "comment" }});
check("awaiting", "6. new user comment flips back to awaiting");

for (const nonCommentKind of [
  "status_change",
  "git_event",
  "spec",
  "design",
  "handoff",
  "qa_report",
  "ui_grade",
]) {{
  ctx.push({{ role: "boss", kind: nonCommentKind }});
}}
check("awaiting", "7. all 7 non-comment kinds (even authored by boss) preserve awaiting");

ctx.push({{ role: "boss", kind: "comment" }});
check("handled", "8. subsequent boss comment flips to handled");
"""
    script_path = tmp_path / "godel_pure_probe.js"
    script_path.write_text(probe_js, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(script_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Pure state-machine probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_godel_backend_dialogue_proxy_accepts_user_and_boss_and_static_hygiene(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 5: Verify FastAPI dialogue proxy forwards role=user/boss & static invariants."""
    forwarded: list[dict[str, Any]] = []

    def fake_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        assert method.upper() == "POST"
        assert url.endswith("/api/tickets/36/context")
        assert body is not None
        assert timeout > 0
        forwarded.append(dict(body))
        return {
            "id": len(forwarded),
            "ticket_id": 36,
            "role": body["role"],
            "kind": body.get("kind", "comment"),
            "content": body["content"],
            "artifact_path": None,
            "created_at": "2026-12-10T08:15:00Z",
        }

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)

    client = _make_client(tmp_path)
    for role, text in (
        ("user", "Human author follow-up"),
        ("boss", "Boss reasoning check"),
    ):
        resp = client.post("/api/tickets/36/dialogue", json={"role": role, "content": text})
        assert resp.status_code == 201
        body = resp.json()
        assert body["role"] == role
        assert body["kind"] == "comment"
        assert body["content"] == text

    assert forwarded == [
        {"role": "user", "kind": "comment", "content": "Human author follow-up"},
        {"role": "boss", "kind": "comment", "content": "Boss reasoning check"},
    ]

    # Invalid role MUST still be rejected by Pydantic validation (422)
    bad_resp = client.post(
        "/api/tickets/36/dialogue",
        json={"role": "system", "content": "Disallowed role"},
    )
    assert bad_resp.status_code == 422

    # Verify static assets use content-hash URLs and zero alarm animation keyframes on triage pill
    html = client.get("/").text
    css_resp = client.get("/static/styles.css")
    js_resp = client.get("/static/app.js")
    css = css_resp.text
    js = js_resp.text
    css_hash = hashlib.sha256(css_resp.content).hexdigest()[:8]
    js_hash = hashlib.sha256(js_resp.content).hexdigest()[:8]
    assert f"/static/styles.css?v={css_hash}" in html
    assert f"/static/app.js?v={js_hash}" in html
    assert re.search(r"\.boss-triage-pill[^{]*\{[^}]*animation", css, re.DOTALL) is None
    assert "No Boss ↔ Author dialogue yet" in js
    assert 'id="boss-dialogue-triage-status"' in html
    assert json.loads(resp.text)["role"] == "boss"
