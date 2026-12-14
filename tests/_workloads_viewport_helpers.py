"""Shared VM probe and HTML/CSS helpers for TKT-0020 fixed-height workloads tests."""

from __future__ import annotations

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            make_settings(
                tmp_path,
                workspace_dir=tmp_path,
                autopilot_state_dir=tmp_path / "autopilot-state",
            )
        )
    )


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:\A|\}}\s*){re.escape(selector)}\s*\{{([^}}]*)\}}")
    match = pattern.search(css)
    assert match is not None, f"CSS rule {selector!r} not found in styles.css"
    return match.group(1)


class _WorkloadsHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.title_attrs: list[tuple[str, dict[str, str | None]]] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "title" in attr_map:
            self.title_attrs.append((tag, attr_map))
        if attr_map.get("id"):
            self.elements_by_id[str(attr_map["id"])] = (tag, attr_map)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


def _run_workloads_vm_probe(js: str, body_js: str) -> dict[str, Any]:
    """Run app.js inside a deterministic Node VM with controllable clock and timers."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let fakeNowMs = 1_700_000_000_000;
let nextTimerId = 1;
const activeIntervals = new Map();

class MockDate extends Date {
  constructor(...args) {
    if (args.length === 0) {
      super(fakeNowMs);
    } else {
      super(...args);
    }
  }
  static now() {
    return fakeNowMs;
  }
}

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
    scrollLeft: 0,
    scrollHeight: 400,
    clientHeight: 150,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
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
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    get childNodes() { return this.children; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      child.isConnected = false;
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
        child.isConnected = true;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
      if (k === "tabindex") this.tabIndex = Number(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "tabindex") this.tabIndex = -1;
    },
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
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    querySelectorAll(sel) {
      const results = [];
      const visit = (n) => {
        for (const child of n.children || []) {
          if (child.nodeType === 1) {
            if (matchesSimpleSelector(child, sel)) results.push(child);
            visit(child);
          }
        }
      };
      visit(this);
      return results;
    },
  };
  return node;
}

function matchesSimpleSelector(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const trimmed = selector.trim();
  if (trimmed === '.workloads-list:not([data-workload-frozen="true"]) [data-workload-exited-at]') {
    if (!node.hasAttribute("data-workload-exited-at")) return false;
    let cur = node.parentNode;
    while (cur) {
      if (cur.classList && cur.classList.contains("workloads-list")) {
        return cur.getAttribute("data-workload-frozen") !== "true";
      }
      cur = cur.parentNode;
    }
    return false;
  }
  if (trimmed.startsWith(".")) {
    return node.classList.contains(trimmed.slice(1));
  }
  if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
    const attr = trimmed.slice(1, -1);
    return node.hasAttribute(attr);
  }
  return node.tagName.toLowerCase() === trimmed.toLowerCase();
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") || id.endsWith("-toggle")
      ? "button"
      : id === "refresh-interval" || id.startsWith("filter-")
      ? "select"
      : "div";
    const el = createElementMock(tag, id);
    if (id === "refresh-interval") el.value = "15";
    byId.set(id, el);
  }
  return byId.get(id);
}

const bodyEl = createElementMock("body");
const workloadsPanelEl = createElementMock("section", "panel-workloads");
workloadsPanelEl.className = "panel panel-workloads";
const workloadsFreezeBtn = getOrCreateById("workloads-freeze-btn");
workloadsFreezeBtn.className = "workload-ctrl-btn workload-freeze-btn";
const workloadsClearBtn = getOrCreateById("workloads-clear-btn");
workloadsClearBtn.className = "workload-ctrl-btn workload-clear-btn";
workloadsClearBtn.disabled = true;
const workloadsListEl = getOrCreateById("workloads-list");
workloadsListEl.className = "workloads-list overview-workloads-list";
workloadsPanelEl.appendChild(workloadsFreezeBtn);
workloadsPanelEl.appendChild(workloadsClearBtn);
workloadsPanelEl.appendChild(workloadsListEl);
bodyEl.appendChild(workloadsPanelEl);

for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const panel = getOrCreateById(`panel-tab-${tab}`);
  bodyEl.appendChild(panel);
  const btn = createElementMock("button", `tab-${tab}`);
  btn.className = "tab-btn";
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  bodyEl.appendChild(btn);
}

const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) { return getOrCreateById(id); },
  querySelector(sel) {
    if (sel === ".panel-workloads") return workloadsPanelEl;
    return bodyEl.querySelector(sel);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") {
      return ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) =>
        byId.get(`tab-${t}`)
      );
    }
    return bodyEl.querySelectorAll(sel);
  },
  createElement(tag) { return createElementMock(tag); },
  createElementNS(_ns, tag) { return createElementMock(tag); },
  createDocumentFragment() {
    const f = createElementMock("#frag");
    f.nodeType = 11;
    return f;
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  addEventListener() {},
};

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "setActiveTab('overview', { updateHash: false }); bindEvents(); " +
  "globalThis.__hq = { state, els, renderWorkloads, renderAgentView, renderAgents, " +
  "setActiveTab, toggleWorkloadFreeze, clearRecentWorkloads, tickWorkloadExitedAges, " +
  "syncWorkloadBuffer, formatWorkloadExitAge, buildWorkloadIdentityKey };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: { replaceState() {} },
  addEventListener() {},
  setInterval(fn, ms) {
    const id = nextTimerId++;
    activeIntervals.set(id, { fn, ms });
    return id;
  },
  clearInterval(id) {
    activeIntervals.delete(id);
  },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  URL, URLSearchParams, Intl, Date: MockDate, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise, decodeURIComponent,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);
"""
    proc = subprocess.run(
        [node_bin, "-e", preamble + "\n" + body_js],
        input=js,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)
