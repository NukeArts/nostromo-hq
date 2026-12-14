"""Shared Node VM harness for Boss dialogue author-default & triage pill tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings

# ---------------------------------------------------------------------------
# Node VM Behavioral Tests (AC-1, AC-2, AC-3, AC-5)
# ---------------------------------------------------------------------------


_VM_HARNESS_PRELUDE = r"""
const assert = require("assert");
const vm = require("vm");
const fs = require("fs");

const appSource = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(owner) {
    this._owner = owner;
    this._set = new Set();
  }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  add(...tokens) {
    for (const t of tokens) if (t) this._set.add(t);
  }
  remove(...tokens) {
    for (const t of tokens) this._set.delete(t);
  }
  toggle(token, force) {
    if (force === undefined) {
      if (this._set.has(token)) {
        this._set.delete(token);
        return false;
      }
      this._set.add(token);
      return true;
    }
    if (force) this._set.add(token);
    else this._set.delete(token);
    return Boolean(force);
  }
  contains(token) {
    return this._set.has(token);
  }
  toString() {
    return Array.from(this._set).join(" ");
  }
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
    this.classList = new MockClassList(this);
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
  get className() {
    return this.classList.toString();
  }
  set className(val) {
    this.classList._syncFromString(val);
  }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this.children = [];
    this._textContent = val === null || val === undefined ? "" : String(val);
  }
  get firstChild() {
    return this.children.length > 0 ? this.children[0] : null;
  }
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
      const camel = name
        .slice(5)
        .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = strVal;
    }
  }
  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name)
      ? this.attributes[name]
      : null;
  }
  hasAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name);
  }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name.startsWith("data-")) {
      const camel = name
        .slice(5)
        .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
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
    for (const fn of this.listeners[type] || []) {
      fn.call(this, ev);
    }
  }
  click() {
    this.dispatchEvent({ type: "click" });
  }
  focus() {
    documentMock.activeElement = this;
  }
  matches(selector) {
    if (selector === ":focus-visible") return true;
    return false;
  }
  querySelectorAll() {
    return [];
  }
  querySelector() {
    return null;
  }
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

// Mirror HTML initial default selection (`<option value="user" selected>`)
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
  getElementById(id) {
    return byId[id] || null;
  },
  querySelector() {
    return null;
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return [];
  },
  createElement(tag) {
    return new MockElement(tag);
  },
  createDocumentFragment() {
    return new MockElement("#FRAGMENT");
  },
  createTextNode(text) {
    const n = new MockElement("#TEXT");
    n.textContent = text;
    return n;
  },
  addEventListener(type, fn) {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
  dispatchEvent(ev) {
    for (const fn of docListeners[ev.type] || []) fn(ev);
  },
};

const flushMicrotasks = async () => {
  for (let i = 0; i < 12; i += 1) {
    await new Promise((r) => setImmediate(r));
  }
};
"""


def _run_node_scenario(tmp_path: Path, scenario_js: str) -> None:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for DOM behavioral tests"
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))
    app_js = client.get("/static/app.js").text
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(app_js, encoding="utf-8")

    runner_path = tmp_path / "runner.js"
    runner_path.write_text(_VM_HARNESS_PRELUDE + "\n" + scenario_js, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(runner_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, (
        f"Node VM scenario failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
