"""Shared Node DOM harness for QA Boss reopen-ticket edge-case tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def _run_node_harness(
    tmp_path: Path,
    script_name: str,
    body: str,
) -> subprocess.CompletedProcess[str]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")
    script_path = tmp_path / script_name
    script_path.write_text(body, encoding="utf-8")
    return subprocess.run(
        [node_bin, str(script_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# Shared Node DOM Mock Prelude for Frontend GÖDEL Probes
# ---------------------------------------------------------------------------

_NODE_DOM_PRELUDE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(owner) {
    this._owner = owner;
    this._set = new Set();
  }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _syncToOwner() {
    this._owner._className = Array.from(this._set).join(" ");
  }
  add(...names) {
    for (const n of names) if (n) this._set.add(n);
    this._syncToOwner();
  }
  remove(...names) {
    for (const n of names) this._set.delete(n);
    this._syncToOwner();
  }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) {
        this._set.delete(name);
        this._syncToOwner();
        return false;
      }
      this._set.add(name);
      this._syncToOwner();
      return true;
    }
    if (force) this._set.add(name);
    else this._set.delete(name);
    this._syncToOwner();
    return Boolean(force);
  }
  contains(name) {
    return this._set.has(name);
  }
}

class MockElement {
  constructor(tag, id = "") {
    this.tagName = String(tag || "div").toUpperCase();
    this.id = id;
    this._className = "";
    this.classList = new MockClassList(this);
    this.attrs = Object.create(null);
    this.dataset = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.open = false;
    this.value = "";
    this.type = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this._textContent = "";
    this.focusedCount = 0;
  }
  get className() { return this._className; }
  set className(val) {
    this._className = String(val || "");
    this.classList._syncFromString(this._className);
  }
  get textContent() {
    if (this.children.length > 0 && !this._textContent) {
      return this.children.map((c) => c.textContent).join("");
    }
    return this._textContent;
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children = [];
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(child) {
    if (!child) return child;
    if (child.tagName === "#FRAGMENT") {
      for (const grand of child.children) {
        grand.parentNode = this;
        this.children.push(grand);
      }
      child.children = [];
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  hasAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k);
  }
  removeAttribute(k) {
    delete this.attrs[k];
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  click() {
    if (this.disabled) return;
    const fns = this.listeners.click || [];
    for (const fn of fns) fn({ type: "click", target: this, preventDefault() {} });
  }
  focus() {
    this.focusedCount += 1;
    documentMock.activeElement = this;
  }
  scrollIntoView() {}
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    const results = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (selector === "button" && child.tagName === "BUTTON") results.push(child);
        else if (selector.startsWith(".") && child.classList.contains(selector.slice(1))) {
          results.push(child);
        }
        walk(child);
      }
    };
    walk(this);
    return results;
  }
  closest() { return null; }
  getBoundingClientRect() {
    return { top: 0, left: 0, right: 120, bottom: 36, width: 120, height: 36 };
  }
}

function makeTicket(id, key, status, title) {
  return {
    id,
    ticket_key: key,
    project: "nostromo-hq",
    type: "feature",
    title,
    description: `Description for ${key}`,
    status,
    branch: `feat/${key}`,
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [],
  };
}

function makeDashboard(tickets, runs, maxCrews = 2) {
  return {
    generated_at: "2026-12-10T04:00:00Z",
    git_commit: "d9732f4",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/r.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets,
    crew: {
      status: "ok",
      error: null,
      active_projects: [],
      max_concurrent_crews: maxCrews,
      runs,
    },
  };
}

function buildOverview(ticketsById) {
  const list = Object.values(ticketsById).map(({ context, ...s }) => ({ ...s }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

function createHarness({ includeReopenBtn = true, innerWidth = 1440, innerHeight = 900 } = {}) {
  const byId = Object.create(null);
  function register(id, tag = "div", cls = "") {
    const node = new MockElement(tag, id);
    if (cls) node.className = cls;
    byId[id] = node;
    return node;
  }

  const baseNodes = [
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
    ["tab-status-boss", "span"],
    ["tab-status-ui-designer", "span"],
    ["tab-status-dev", "span"],
    ["tab-status-qa", "span"],
    ["tab-status-ui-grader", "span"],
    ["boss-active-crews", "section"],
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
    ["kpi-total-runs", "span"],
    ["kpi-ok-pass", "span"],
    ["kpi-ok-pass-detail", "span"],
    ["kpi-fail-runs", "span"],
    ["kpi-fail-detail", "span"],
    ["kpi-pass-rate", "span"],
    ["kpi-success-rate", "span"],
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
  ];
  if (includeReopenBtn) {
    baseNodes.push(["boss-reopen-ticket-btn", "button", "btn-secondary hidden"]);
  }
  baseNodes.forEach(([id, tag, cls]) => register(id, tag, cls));

  const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
    const b = register(`tab-${t}`, "button", "tab-btn");
    b.dataset.tab = t;
    return b;
  });

  const documentMock = {
    activeElement: null,
    body: new MockElement("body"),
    documentElement: new MockElement("html"),
    getElementById(id) { return byId[id] || null; },
    querySelector() { return null; },
    querySelectorAll(sel) {
      if (sel === ".tab-btn[data-tab]") return tabButtons;
      return [];
    },
    createElement(tag) { return new MockElement(tag); },
    createDocumentFragment() { return new MockElement("#FRAGMENT"); },
    createTextNode(text) {
      const n = new MockElement("#TEXT");
      n.textContent = text;
      return n;
    },
    addEventListener() {},
  };
  global.documentMock = documentMock;

  let nextTimerId = 1;
  const activeTimers = new Map();
  function mockSetTimeout(fn, ms) {
    const id = nextTimerId++;
    activeTimers.set(id, { fn, ms });
    return id;
  }
  function mockClearTimeout(id) {
    activeTimers.delete(id);
  }
  function runScheduledTimers(minMs = 0) {
    for (const [id, entry] of Array.from(activeTimers.entries())) {
      if (entry.ms >= minMs) {
        activeTimers.delete(id);
        entry.fn();
      }
    }
  }
  function countScheduledTimers(minMs = 0) {
    return Array.from(activeTimers.values()).filter((entry) => entry.ms >= minMs).length;
  }

  function makeSandbox(fetchMock) {
    const sandbox = {
      window: {
        innerWidth,
        innerHeight,
        scrollY: 0,
        scrollTo() {},
        location: { hash: "#boss", pathname: "/", search: "" },
        history: { replaceState() {} },
        addEventListener() {},
        setTimeout: mockSetTimeout,
        clearTimeout: mockClearTimeout,
        setInterval() { return 1; },
        clearInterval() {},
        requestAnimationFrame(fn) { fn(); },
        matchMedia(q) {
          const isMobile = q.includes("max-width") && innerWidth <= 900;
          return { matches: isMobile, addEventListener() {} };
        },
        getSelection() { return { isCollapsed: true }; },
      },
      document: documentMock,
      fetch: fetchMock,
      console,
      setTimeout: mockSetTimeout,
      clearTimeout: mockClearTimeout,
      setInterval() { return 1; },
      clearInterval() {},
      requestAnimationFrame(fn) { fn(); },
      URLSearchParams,
      AbortController,
    };
    sandbox.window.document = documentMock;
    return sandbox;
  }

  async function flush() {
    for (let i = 0; i < 10; i += 1) {
      await new Promise((r) => setTimeout(r, 0));
    }
  }

  function getTicketCardByKey(key) {
    return byId["boss-ticket-list"].children.find((c) => c.textContent.includes(key));
  }
  function getStatusFilterButton(statusKey) {
    return byId["boss-tickets-status-bar"].children.find(
      (b) => b.getAttribute("data-status") === statusKey
    );
  }

  return {
    byId,
    documentMock,
    activeTimers,
    runScheduledTimers,
    countScheduledTimers,
    makeSandbox,
    flush,
    getTicketCardByKey,
    getStatusFilterButton,
  };
}
"""
