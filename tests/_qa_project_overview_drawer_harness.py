"""QA GÖDEL Check adversarial & edge-case regression tests for TKT-0053."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import find_node_binary as _find_node_binary


def _make_client(tmp_path: Path, workspace_dir: Path | None = None) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=workspace_dir or tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
                allow_insecure_bind=True,
            )
        )
    )


def _run_app_js_vm(js: str, test_body_js: str) -> dict[str, Any]:
    node_bin = _find_node_binary()
    preamble = (
        r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let activeElementRef = null;
const docListeners = new Map();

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
    type: "",
    href: "",
    target: "",
    rel: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(val) {
      this._text = String(val ?? "");
      this.children = [];
    },
    get innerHTML() {
      return this.textContent;
    },
    set innerHTML(_val) {
      innerHtmlAssignments += 1;
    },
    get childNodes() {
      return this.children;
    },
    get firstChild() {
      return this.children[0] || null;
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(val) {
      classes.clear();
      String(val || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add(...items) { items.forEach((i) => classes.add(i)); },
      remove(...items) { items.forEach((i) => classes.delete(i)); },
      toggle(item, force) {
        if (force === undefined) {
          if (classes.has(item)) { classes.delete(item); return false; }
          classes.add(item); return true;
        }
        if (force) classes.add(item); else classes.delete(item);
        return Boolean(force);
      },
      contains(item) { return classes.has(item); },
    },
    setAttribute(name, value) {
      const strVal = String(value);
      attrs.set(name, strVal);
      if (name === "id") this.id = strVal;
      if (name === "href") this.href = strVal;
      if (name === "target") this.target = strVal;
      if (name === "rel") this.rel = strVal;
      if (name === "tabindex") this.tabIndex = Number(strVal);
      if (name.startsWith("data-")) {
        const camel = name.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = strVal;
      }
    },
    getAttribute(name) {
      return attrs.has(name) ? attrs.get(name) : null;
    },
    hasAttribute(name) {
      return attrs.has(name);
    },
    removeAttribute(name) {
      attrs.delete(name);
      if (name === "href") this.href = "";
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11 && Array.isArray(child.children)) {
        for (const grand of child.children) this.appendChild(grand);
        child.children = [];
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
        markDisconnected(child);
      }
      return child;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      const e = evt || {};
      if (!e.target) e.target = this;
      let stopped = false;
      e.stopPropagation = () => { stopped = true; };
      e.preventDefault = () => { e.defaultPrevented = true; };
      let cur = this;
      while (cur) {
        const fns = cur._listeners ? cur._listeners.get(e.type) || [] : [];
        for (const fn of fns) fn(e);
        if (stopped) break;
        cur = cur.parentNode;
      }
    },
    click() {
      this.dispatchEvent({ type: "click", target: this });
    },
    focus() {
      activeElementRef = this;
    },
    scrollIntoView() {},
    getBoundingClientRect() {
      return { left: 10, top: 10, right: 120, bottom: 40, width: 110, height: 30 };
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (c.nodeType === 1) {
            if (matchesSelector(c, sel)) out.push(c);
            walk(c);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (cur.nodeType === 1 && matchesSelector(cur, sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    _listeners: listeners,
    _attrs: attrs,
  };
  return node;
}

function markDisconnected(node) {
  if (!node) return;
  node.isConnected = false;
  for (const c of node.children || []) markDisconnected(c);
}

function matchesSelector(node, sel) {
  return sel.split(",").some((part) => {
    const s = part.trim();
    if (s.startsWith(".")) return node.classList.contains(s.slice(1));
    if (s.startsWith("#")) return node.id === s.slice(1);
    return node.tagName.toLowerCase() === s.toLowerCase();
  });
}

const byId = new Map();
const body = createElementMock("body");
function registerEl(tag, id, cls = "") {
  const node = createElementMock(tag, id);
  if (cls) node.className = cls;
  if (id) byId.set(id, node);
  body.appendChild(node);
  return node;
}

const tabIds = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"];
const tabButtons = tabIds.map((t) => {
  const b = registerEl("button", `tab-${t}`, "tab-btn");
  b.setAttribute("data-tab", t);
  registerEl("div", `panel-tab-${t}`, "tab-panel");
  registerEl("span", `tab-status-${t}`, "badge");
  return b;
});

[
  ["span", "overall-health-badge"], ["time", "last-updated"],
  ["div", "live-refresh-pill"], ["button", "live-refresh-toggle"], ["span", "live-refresh-label"],
  ["select", "refresh-interval"], ["button", "refresh-btn"], ["div", "global-error-banner"],
  ["div", "boss-agent-core"], ["details", "boss-agent-details"],
  ["span", "boss-agent-details-meta"],
  ["div", "boss-tickets-panel"], ["span", "boss-tickets-summary"],
  ["span", "boss-tickets-status-badge"],
  ["div", "boss-tickets-notice"], ["div", "boss-tickets-status-bar"], ["div", "boss-ticket-list"],
  ["div", "boss-ticket-list-disclosure"], ["div", "boss-dialogue-empty"],
  ["div", "boss-dialogue-detail"],
  ["span", "boss-ticket-key"], ["span", "boss-ticket-project"], ["span", "boss-ticket-type"],
  ["span", "boss-ticket-status"], ["h3", "boss-ticket-title"], ["div", "boss-ticket-branch-row"],
  ["div", "boss-dialogue-thread"], ["span", "boss-dialogue-count"], ["div", "boss-dialogue-error"],
  ["div", "boss-ticket-description"], ["div", "boss-ticket-description-actions"],
  ["span", "workspaces-summary"], ["span", "workspaces-status-badge"], ["div", "workspaces-notice"],
  ["div", "workspaces-body"],
  ["span", "metrics-source"], ["span", "metrics-status-badge"],
  ["div", "metrics-notice"], ["div", "metrics-body"],
  ["span", "telemetry-summary"], ["span", "telemetry-status-badge"], ["div", "telemetry-notice"],
  ["select", "filter-project"], ["select", "filter-role"],
  ["select", "filter-crew"], ["select", "filter-status"],
  ["button", "filter-reset-btn"], ["tbody", "telemetry-table-body"],
  ["div", "telemetry-disclosure-bar"],
  ["span", "workloads-user"], ["span", "workloads-status-badge"], ["div", "workloads-notice"],
  ["span", "count-pytest"], ["span", "count-chromium"],
  ["span", "count-podman"], ["div", "workloads-list"],
  ["span", "footer-git-commit"], ["span", "footer-host-uptime"],
  ["div", "nostromo-tooltip", "nostromo-tooltip hidden"],
  ["div", "project-overview-backdrop", "project-modal-backdrop hidden"],
  ["div", "project-overview-modal", "project-modal"],
  ["h2", "project-modal-title"],
  ["span", "project-modal-service-badge", "badge badge-neutral"],
  ["a", "project-modal-open-app", "btn-primary project-modal-open-app hidden"],
  ["button", "project-modal-close", "btn-icon-ghost project-modal-close-btn"],
  ["div", "project-modal-error", "alert-banner alert-danger project-modal-error hidden"],
  ["div", "project-modal-body"],
  ["p", "project-modal-description"],
  ["div", "project-modal-git-body"],
  ["div", "project-modal-tickets-body"],
  ["button", "project-modal-view-boss"],
  ["div", "project-modal-crew-strip", "project-modal-crew-strip hidden"],
  ["div", "project-modal-downloads-body"],
].forEach(([tag, id, cls]) => registerEl(tag, id, cls || ""));

const documentMock = {
  body,
  get activeElement() { return activeElementRef; },
  getElementById(id) { return byId.get(id) || null; },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? ""), children: [] }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return body.querySelectorAll(sel);
  },
  querySelector(sel) {
    return body.querySelector(sel);
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};

let fetchMockImpl = async () => ({
  ok: false,
  status: 500,
  json: async () => ({ detail: "stub" }),
});

const windowMock = {
  document: documentMock,
  location: { hash: "#overview" },
  history: { replaceState(_s, _t, h) { windowMock.location.hash = String(h || ""); } },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  matchMedia: () => ({ matches: false }),
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout() { return 1; },
  clearTimeout() {},
  scrollTo() {},
  navigator: { userAgent: "node-test" },
};

const context = {
  window: windowMock,
  document: documentMock,
  console,
  URLSearchParams,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
  fetch: async (url, opts) => fetchMockImpl(String(url), opts),
};

const instrumentedJs = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, renderWorkspaces, renderBossTicketList, renderBossTicketsOverview,
    openProjectOverviewModal, closeProjectOverviewModal, navigateToBossProjectFilter,
    renderProjectModalData,
  };
})();`
);

vm.runInNewContext(instrumentedJs, context);
const hq = windowMock.__hq;

(async () => {
"""
        + test_body_js
        + r"""
})().then((res) => {
  process.stdout.write(JSON.stringify({ ...res, innerHtmlAssignments }));
}).catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", preamble],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node VM failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout)
