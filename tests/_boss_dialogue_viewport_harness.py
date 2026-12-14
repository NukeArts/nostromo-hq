"""Shared Node DOM harness for Boss dialogue viewport and modal tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(make_settings(tmp_path, workspace_dir=tmp_path)))


def _run_node_harness(script: str) -> dict:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )
    return json.loads(proc.stdout)


_VIEWPORT_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function createBossViewportEnv({
  viewportWidth = 1440,
  viewportHeight = 900,
  viewportClientHeight = 400,
  modalClientHeight = 600,
  msgHeight = 120,
} = {}) {
  const byId = new Map();
  const docListeners = new Map();
  const winListeners = new Map();
  let activeElement = null;
  let scrollIntoViewCalls = [];
  let viewportScrollToCalls = [];
  const historyStack = [{ idx: 0, state: null, hash: "#boss" }];
  let historyIndex = 0;
  let pushStateCount = 0;
  let backCount = 0;

  function makeClassList(node) {
    const set = new Set();
    const sync = () => {
      node._className = Array.from(set).join(" ");
    };
    return {
      add(...names) { names.forEach((n) => n && set.add(String(n))); sync(); },
      remove(...names) { names.forEach((n) => set.delete(String(n))); sync(); },
      toggle(name, force) {
        const key = String(name);
        if (force === undefined) {
          if (set.has(key)) set.delete(key); else set.add(key);
        } else if (force) {
          set.add(key);
        } else {
          set.delete(key);
        }
        sync();
        return set.has(key);
      },
      contains(name) { return set.has(String(name)); },
      _setFromString(str) {
        set.clear();
        String(str || "").split(/\s+/).filter(Boolean).forEach((n) => set.add(n));
        sync();
      },
    };
  }

  function createNode(tag, id = "", cls = "") {
    const isFrag = tag === "#fragment";
    const isText = tag === "#text";
    const attrs = new Map();
    const listeners = new Map();
    const node = {
      tagName: isFrag ? "#DOCUMENT-FRAGMENT" : isText ? "#TEXT" : String(tag).toUpperCase(),
      nodeType: isFrag ? 11 : isText ? 3 : 1,
      _id: "",
      _className: "",
      _textContent: "",
      _isConnected: true,
      _scrollTop: 0,
      _scrollLeft: 0,
      _clientHeightOverride: null,
      _scrollHeightOverride: null,
      parentNode: null,
      parentElement: null,
      childNodes: [],
      dataset: {},
      style: {},
      hidden: false,
      disabled: false,
      open: false,
      value: "",
      type: "",
      tabIndex: 0,
      focusCount: 0,
      get id() { return this._id; },
      set id(val) {
        if (this._id && byId.get(this._id) === this) byId.delete(this._id);
        this._id = String(val || "");
        if (this._id) byId.set(this._id, this);
      },
      get isConnected() { return this._isConnected; },
      get className() { return this._className; },
      set className(val) { this.classList._setFromString(val); },
      get children() { return this.childNodes.filter((c) => c.nodeType === 1); },
      get firstChild() { return this.childNodes[0] || null; },
      get scrollTop() { return this._scrollTop; },
      set scrollTop(val) {
        const n = Number(val);
        this._scrollTop = Number.isFinite(n) ? Math.max(0, n) : 0;
      },
      get scrollLeft() { return this._scrollLeft; },
      set scrollLeft(val) {
        const n = Number(val);
        this._scrollLeft = Number.isFinite(n) ? Math.max(0, n) : 0;
      },
      get clientHeight() {
        if (this._clientHeightOverride !== null) return this._clientHeightOverride;
        if (this._id === "boss-dialogue-viewport") {
          const bossPanel = byId.get("panel-tab-boss");
          const detail = byId.get("boss-dialogue-detail");
          if (
            (bossPanel && bossPanel.classList.contains("hidden")) ||
            (detail && detail.classList.contains("hidden"))
          ) {
            return 0;
          }
          return Math.min(viewportClientHeight, this.scrollHeight);
        }
        if (this._id === "boss-dialogue-modal-body") {
          const bd = byId.get("boss-dialogue-modal-backdrop");
          if (bd && bd.classList.contains("hidden")) return 0;
          return modalClientHeight;
        }
        return 0;
      },
      set clientHeight(val) { this._clientHeightOverride = val; },
      get scrollHeight() {
        if (this._scrollHeightOverride !== null) return this._scrollHeightOverride;
        if (this._id === "boss-dialogue-viewport") {
          const bossPanel = byId.get("panel-tab-boss");
          const detail = byId.get("boss-dialogue-detail");
          if (
            (bossPanel && bossPanel.classList.contains("hidden")) ||
            (detail && detail.classList.contains("hidden"))
          ) {
            return 0;
          }
          const thread = byId.get("boss-dialogue-thread");
          const disc = byId.get("boss-dialogue-disclosure-bar");
          const count = thread ? thread.children.length : 0;
          const isIdle =
            count === 1 && thread.children[0].classList.contains("workload-idle-strip");
          const discH = disc && !disc.classList.contains("hidden") ? 42 : 0;
          return isIdle ? 52 : count * msgHeight + discH + 20;
        }
        if (this._id === "boss-dialogue-modal-body") {
          const bd = byId.get("boss-dialogue-modal-backdrop");
          if (bd && bd.classList.contains("hidden")) return 0;
          const thread = byId.get("boss-dialogue-modal-thread");
          const count = thread ? thread.children.length : 0;
          return count * (msgHeight + 24) + 32;
        }
        return 0;
      },
      set scrollHeight(val) { this._scrollHeightOverride = val; },
      get textContent() {
        if (this.nodeType === 3) return this._textContent;
        if (this.childNodes.length === 0) return this._textContent;
        return this.childNodes.map((c) => c.textContent).join("");
      },
      set textContent(val) {
        this._textContent = val === null || val === undefined ? "" : String(val);
        while (this.childNodes.length > 0) this.removeChild(this.childNodes[0]);
      },
      setAttribute(k, v) {
        attrs.set(String(k), String(v));
        if (k === "id") this.id = v;
        if (k === "class") this.classList._setFromString(v);
        if (String(k).startsWith("data-")) {
          const camel = String(k).slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          this.dataset[camel] = String(v);
        }
      },
      getAttribute(k) {
        if (k === "id") return this._id || null;
        if (k === "class") return this._className || null;
        return attrs.has(String(k)) ? attrs.get(String(k)) : null;
      },
      removeAttribute(k) {
        attrs.delete(String(k));
        if (String(k).startsWith("data-")) {
          const camel = String(k).slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          delete this.dataset[camel];
        }
      },
      appendChild(child) {
        if (!child) return child;
        if (child.nodeType === 11) {
          const moved = child.childNodes.slice();
          child.childNodes = [];
          for (const m of moved) this.appendChild(m);
          return child;
        }
        if (child.parentNode && child.parentNode !== this) {
          child.parentNode.removeChild(child);
        }
        child.parentNode = this;
        child.parentElement = this;
        this.childNodes.push(child);
        return child;
      },
      removeChild(child) {
        const idx = this.childNodes.indexOf(child);
        if (idx >= 0) {
          this.childNodes.splice(idx, 1);
          child.parentNode = null;
          child.parentElement = null;
        }
        return child;
      },
      replaceChildren(...nodes) {
        while (this.childNodes.length > 0) this.removeChild(this.childNodes[0]);
        for (const n of nodes) {
          if (n !== null && n !== undefined) this.appendChild(n);
        }
      },
      contains(target) {
        let cur = target;
        while (cur) {
          if (cur === this) return true;
          cur = cur.parentNode;
        }
        return false;
      },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      dispatchEvent(ev) {
        const evt = Object.assign(
          { type: "", target: this, currentTarget: this, defaultPrevented: false,
            preventDefault() { this.defaultPrevented = true; },
            stopPropagation() {} },
          ev || {}
        );
        for (const fn of (listeners.get(evt.type) || []).slice()) fn(evt);
        return !evt.defaultPrevented;
      },
      click() { return this.dispatchEvent({ type: "click", target: this }); },
      focus() { activeElement = this; this.focusCount += 1; },
      scrollTo(arg1, arg2) {
        const top =
          typeof arg1 === "object" && arg1 !== null
            ? Number(arg1.top || 0)
            : Number(arg2 || 0);
        if (this._id === "boss-dialogue-viewport") {
          viewportScrollToCalls.push(arg1);
        }
        this.scrollTop = top;
      },
      scrollIntoView(opts) {
        scrollIntoViewCalls.push({
          key: this.getAttribute("data-context-entry-key"),
          id: this._id,
          opts,
        });
      },
      matches(sel) {
        for (const part of String(sel).split(",").map((s) => s.trim()).filter(Boolean)) {
          if (part.startsWith("#") && this._id === part.slice(1)) return true;
          if (part.startsWith(".") && this.classList.contains(part.slice(1))) return true;
          if (part === this.tagName.toLowerCase()) return true;
          if (part === "[id]" && Boolean(this._id)) return true;
          if (
            part === ".tab-btn[data-tab]" &&
            this.classList.contains("tab-btn") &&
            this.dataset.tab
          ) {
            return true;
          }
        }
        return false;
      },
      closest(sel) {
        let cur = this;
        while (cur) {
          if (typeof cur.matches === "function" && cur.matches(sel)) return cur;
          cur = cur.parentNode;
        }
        return null;
      },
      querySelectorAll(sel) {
        const out = [];
        const walk = (n) => {
          for (const c of n.children) {
            if (c.matches(sel)) out.push(c);
            walk(c);
          }
        };
        walk(this);
        return out;
      },
      querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    };
    node.classList = makeClassList(node);
    if (id) node.id = id;
    if (cls) node.classList._setFromString(cls);
    return node;
  }

  const root = createNode("html");
  const body = createNode("body");
  root.appendChild(body);
  const ensure = (id, tag = "div", cls = "", parent = body) => {
    let n = byId.get(id);
    if (!n) {
      n = createNode(tag, id, cls);
      parent.appendChild(n);
    }
    return n;
  };

  // Minimal chrome & tabs
  for (const id of [
    "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
    "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
    "tab-status-overview", "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
    "tab-status-qa", "tab-status-ui-grader",
    "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
    "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
    "telemetry-summary", "telemetry-status-badge", "telemetry-notice", "telemetry-tbody",
    "telemetry-disclosure-bar", "filter-project", "filter-role", "filter-crew", "filter-status",
    "filter-reset-btn", "workloads-summary", "workloads-status-badge", "workloads-notice",
    "workloads-user", "count-pytest", "count-chromium", "count-podman",
    "workloads-list", "workloads-disclosure-bar",
    "footer-generated-at", "footer-git-commit", "footer-host-uptime",
  ]) ensure(id);

  for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    const btn = ensure(`tab-btn-${tab}`, "button", "tab-btn");
    btn.dataset.tab = tab;
    const panel = ensure(`panel-tab-${tab}`, "section", tab === "overview" ? "" : "hidden");
    panel.hidden = tab !== "overview";
  }

  const bossPanel = byId.get("panel-tab-boss");
  const ticketsPanel = ensure("boss-tickets-panel", "section", "", bossPanel);
  for (const id of [
    "boss-tickets-summary", "boss-tickets-status-badge", "boss-tickets-notice",
    "boss-tickets-status-bar", "boss-ticket-list", "boss-ticket-list-disclosure",
    "boss-mobile-detail-bar", "boss-mobile-back-btn", "boss-mobile-detail-ticket-key",
    "boss-dialogue-empty", "boss-agent-core", "boss-agent-details", "boss-agent-details-meta",
  ]) ensure(id, "div", "", ticketsPanel);

  const detail = ensure("boss-dialogue-detail", "div", "boss-dialogue-detail hidden", ticketsPanel);
  for (const [id, tag, cls] of [
    ["boss-ticket-key", "span", ""],
    ["boss-ticket-project", "span", ""],
    ["boss-ticket-type", "span", ""],
    ["boss-ticket-status", "span", ""],
    ["boss-ticket-title", "h3", ""],
    ["boss-ticket-branch-row", "div", "hidden"],
    ["boss-start-crew-btn", "button", "btn-primary"],
    ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
    ["boss-crew-skip-toggle", "label", ""],
    ["boss-crew-skip-ui", "input", ""],
    ["boss-crew-meta", "span", "hidden"],
    ["boss-crew-status-badge", "span", ""],
    ["boss-crew-stepper", "div", "hidden"],
    ["boss-crew-stepper-list", "ol", ""],
    ["boss-workflow-graph", "div", "hidden"],
    ["boss-crew-friction", "div", "crew-friction hidden"],
    ["boss-crew-friction-label", "span", ""],
    ["boss-crew-friction-text", "span", ""],
    ["boss-crew-friction-actions", "div", ""],
    ["boss-crew-friction-cta", "div", "hidden"],
    ["boss-crew-notice", "div", "hidden"],
    ["boss-crew-log-box", "div", "hidden"],
    ["boss-crew-log-details", "details", ""],
    ["boss-crew-log-meta", "span", ""],
    ["boss-crew-log-tail", "pre", ""],
    ["boss-ticket-description", "div", ""],
    ["boss-ticket-description-actions", "div", ""],
    ["boss-dialogue-mode-chat", "button", "is-active"],
    ["boss-dialogue-mode-all", "button", ""],
    ["boss-dialogue-heading", "h4", ""],
    ["boss-dialogue-triage-status", "span", "boss-triage-pill hidden"],
    ["boss-dialogue-count", "span", ""],
    ["boss-dialogue-expand-btn", "button", "btn-ghost boss-dialogue-expand-btn"],
  ]) ensure(id, tag, cls, detail);

  const shell = createNode("div", "", "boss-dialogue-chat-shell");
  detail.appendChild(shell);
  const viewport = ensure("boss-dialogue-viewport", "div", "boss-dialogue-viewport", shell);
  ensure(
    "boss-dialogue-disclosure-bar",
    "div",
    "table-disclosure-bar boss-dialogue-disclosure-bar hidden",
    viewport
  );
  ensure("boss-dialogue-thread", "ol", "boss-dialogue-thread", viewport);
  ensure("boss-dialogue-jump-latest", "button", "boss-dialogue-jump-latest hidden", shell);

  ensure("boss-dialogue-error", "div", "alert-banner alert-danger hidden", detail);
  const form = ensure("boss-dialogue-form", "form", "boss-dialogue-form", detail);
  const roleSel = ensure("boss-dialogue-role", "select", "", form);
  roleSel.value = "user";
  ensure("boss-ask-reasoning-btn", "button", "", form);
  ensure("boss-dialogue-mode-write", "button", "is-active", form);
  ensure("boss-dialogue-mode-preview", "button", "", form);
  ensure("boss-dialogue-input", "textarea", "", form);
  ensure("boss-dialogue-preview", "div", "hidden", form);
  ensure("boss-dialogue-submit-btn", "button", "btn-primary", form);

  // Modal nodes
  const modalBackdrop = ensure(
    "boss-dialogue-modal-backdrop",
    "div",
    "boss-dialogue-modal-backdrop hidden",
    body
  );
  modalBackdrop.setAttribute("aria-hidden", "true");
  const modalEl = ensure("boss-dialogue-modal", "div", "boss-dialogue-modal", modalBackdrop);
  ensure("boss-dialogue-modal-key", "span", "badge badge-info mono", modalEl);
  ensure("boss-dialogue-modal-title", "h2", "boss-dialogue-modal-title", modalEl);
  ensure("boss-dialogue-modal-mode-chat", "button", "artifact-project-btn is-active", modalEl);
  ensure("boss-dialogue-modal-mode-all", "button", "artifact-project-btn", modalEl);
  ensure("boss-dialogue-modal-count", "span", "panel-meta mono", modalEl);
  ensure(
    "boss-dialogue-modal-close",
    "button",
    "btn-icon-ghost boss-dialogue-modal-close-btn",
    modalEl
  );
  const modalBody = ensure("boss-dialogue-modal-body", "div", "boss-dialogue-modal-body", modalEl);
  ensure("boss-dialogue-modal-thread", "ol", "boss-dialogue-modal-thread", modalBody);

  const documentMock = {
    body,
    documentElement: root,
    get activeElement() { return activeElement; },
    getElementById(id) { return byId.get(id) || null; },
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
    querySelector(sel) { return body.querySelector(sel); },
    createElement(tag) { return createNode(tag); },
    createTextNode(text) {
      const n = createNode("#text");
      n._textContent = String(text ?? "");
      return n;
    },
    createDocumentFragment() { return createNode("#fragment"); },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    dispatchEvent(ev) {
      const evt = Object.assign(
        { type: "", defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } },
        ev || {}
      );
      for (const fn of (docListeners.get(evt.type) || []).slice()) fn(evt);
    },
  };

  const windowMock = {
    innerWidth: viewportWidth,
    innerHeight: viewportHeight,
    scrollX: 0,
    scrollY: 0,
    location: { hash: "#boss" },
    history: {
      get state() { return historyStack[historyIndex].state; },
      pushState(st, _title, url) {
        pushStateCount += 1;
        historyStack.splice(historyIndex + 1);
        historyStack.push({ state: st, hash: url || windowMock.location.hash });
        historyIndex = historyStack.length - 1;
        if (url) windowMock.location.hash = url;
      },
      replaceState(st, _title, url) {
        historyStack[historyIndex] = { state: st, hash: url || historyStack[historyIndex].hash };
        if (url) windowMock.location.hash = url;
      },
      back() {
        backCount += 1;
        if (historyIndex > 0) {
          historyIndex -= 1;
          windowMock.dispatchEvent({ type: "popstate", state: historyStack[historyIndex].state });
        }
      },
    },
    scrollTo(a, b) {
      if (typeof a === "object" && a !== null) {
        if (typeof a.left === "number") this.scrollX = a.left;
        if (typeof a.top === "number") this.scrollY = a.top;
      } else {
        this.scrollX = Number(a || 0);
        this.scrollY = Number(b || 0);
      }
    },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    dispatchEvent(ev) {
      for (const fn of (winListeners.get(ev.type) || []).slice()) fn(ev);
    },
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout(fn) { return 1; },
    clearTimeout() {},
    requestAnimationFrame(fn) { fn(); return 1; },
    cancelAnimationFrame() {},
  };

  return {
    byId,
    documentMock,
    windowMock,
    getActiveElement: () => activeElement,
    getScrollIntoViewCalls: () => scrollIntoViewCalls,
    clearScrollIntoViewCalls: () => { scrollIntoViewCalls = []; },
    getViewportScrollToCalls: () => viewportScrollToCalls,
    getHistoryStats: () => ({
      pushStateCount,
      backCount,
      index: historyIndex,
      currentState: historyStack[historyIndex].state,
    }),
    simulateBrowserBack() {
      if (historyIndex > 0) {
        historyIndex -= 1;
        windowMock.dispatchEvent({ type: "popstate", state: historyStack[historyIndex].state });
      }
    },
  };
}

function loadApp(env, fetchImpl) {
  let src = fs.readFileSync(APP_JS_PATH, "utf8");
  const marker = "  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });";
  const idx = src.lastIndexOf(marker);
  assert.ok(idx !== -1, "Expected bootstrap marker in app.js");
  src =
    src.slice(0, idx) +
    "  globalThis.__hq = {\n" +
    "    state, els, setActiveTab, refreshDashboard, selectBossTicket,\n" +
    "    renderBossTicketDetail, jumpToBossTimelineEntry, openBossDialogueModal,\n" +
    "    closeBossDialogueModal, updateBossDialogueJumpLatest, setBossMobileView,\n" +
    "  };\n" +
    src.slice(idx);

  const ctx = {
    window: env.windowMock,
    document: env.documentMock,
    fetch: fetchImpl,
    URLSearchParams,
    console,
    setTimeout: env.windowMock.setTimeout,
    clearTimeout: env.windowMock.clearTimeout,
    setInterval: env.windowMock.setInterval,
    clearInterval: env.windowMock.clearInterval,
    requestAnimationFrame: env.windowMock.requestAnimationFrame,
    cancelAnimationFrame: env.windowMock.cancelAnimationFrame,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    Set,
    Map,
    RegExp,
    JSON,
    Error,
    Promise,
    encodeURIComponent,
    decodeURIComponent,
  };
  ctx.globalThis = ctx;
  vm.runInNewContext(src, ctx, { filename: "app.js" });
  return ctx.__hq;
}

function makeEntries(count, { includeSystem = false } = {}) {
  const out = [];
  for (let i = 1; i <= count; i += 1) {
    const isSys = includeSystem && i % 3 === 0;
    out.push({
      id: 100 + i,
      role: isSys ? "qa" : i % 2 === 0 ? "boss" : "user",
      kind: isSys ? "qa_report" : "comment",
      artifact_path: isSys ? ".agent-board/QA_REPORT.md" : null,
      created_at: `2026-12-12T10:${String(i).padStart(2, "0")}:00Z`,
      content: isSys
        ? `QA Cycle report #${i}: FAIL on edge case`
        : `Message number ${i} from thread.`,
    });
  }
  return out;
}

function makeDashboard(tickets) {
  return {
    generated_at: "2026-12-12T22:00:00Z",
    git_commit: "9fb3619",
    host_uptime_seconds: 3600,
    metrics: {
      status: "ok", source: "host-pulse",
      cpu: null, memory: null, disk: null, cgroup: null,
    },
    workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
    telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [], summary: {} },
    workloads: {
      status: "ok", user: "agent",
      pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    containers: { available: true, running_count: 0, total_count: 0, containers: [] },
    agents: { status: "ok", agents: [] },
    crew: { runs: [], max_concurrent_crews: 2 },
    autopilot: { enabled: false, paused: false, sweep_running: false },
    tickets: { status: "ok", total: tickets.length, by_status: {}, tickets },
  };
}

async function flush() {
  for (let i = 0; i < 24; i += 1) await Promise.resolve();
}
"""
