"""Shared Node DOM harness for clickable ticket and artifact jump-link tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(make_settings(tmp_path, workspace_dir=tmp_path)))


_DOM_HARNESS_PRELUDE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function createDomHarness(options = {}) {
  const initialHash = options.initialHash || "";
  let currentHash = initialHash;
  let viewportWidth = options.viewportWidth ?? 1440;
  let reducedMotion = Boolean(options.reducedMotion);
  const removeUiDesignerPanel = Boolean(options.removeUiDesignerPanel);

  const historyReplaceCalls = [];
  const scrollIntoViewCalls = [];
  const windowScrollToCalls = [];
  let innerHtmlWrites = 0;
  let nativeTitleWrites = 0;

  const byId = Object.create(null);

  function createClassList(node) {
    return {
      add(...xs) {
        for (const x of xs) if (x) node._classes.add(x);
      },
      remove(...xs) {
        for (const x of xs) node._classes.delete(x);
      },
      contains(x) {
        return node._classes.has(x);
      },
      toggle(x, force) {
        if (force === undefined) {
          if (node._classes.has(x)) { node._classes.delete(x); return false; }
          node._classes.add(x);
          return true;
        }
        if (force) node._classes.add(x);
        else node._classes.delete(x);
        return Boolean(force);
      },
    };
  }

  function makeNode(tag, cls = "", txt = "") {
    const upperTag = String(tag || "").toUpperCase();
    const node = {
      nodeType: upperTag === "#TEXT" ? 3 : upperTag === "#FRAG" ? 11 : 1,
      tagName: upperTag,
      _classes: new Set((cls || "").split(/\s+/).filter(Boolean)),
      _attrs: Object.create(null),
      _listeners: Object.create(null),
      _text: txt === undefined || txt === null ? "" : String(txt),
      childNodes: [],
      parentNode: null,
      style: {},
      dataset: Object.create(null),
      type: "",
      value: "",
      checked: false,
      disabled: false,
      hidden: false,
      open: false,
      tabIndex: 0,
      colSpan: 1,
      scope: "",
      href: "",
      target: "",
      rel: "",
      scrollTop: 0,
      scrollLeft: 0,
      scrollWidth: 0,
      clientWidth: 0,
      offsetLeft: 0,
      offsetWidth: 0,
      _id: "",
      get id() { return this._id; },
      set id(v) {
        if (this._id && byId[this._id] === this) delete byId[this._id];
        this._id = String(v || "");
        if (this._id) byId[this._id] = this;
      },
      get className() { return Array.from(this._classes).join(" "); },
      set className(v) {
        this._classes = new Set(String(v || "").split(/\s+/).filter(Boolean));
      },
      get children() {
        return this.childNodes.filter((c) => c && c.nodeType === 1);
      },
      get firstChild() {
        return this.childNodes.length > 0 ? this.childNodes[0] : null;
      },
      get nodeValue() {
        return this.nodeType === 3 ? this._text : null;
      },
      set nodeValue(v) {
        this._text = String(v ?? "");
      },
      get textContent() {
        if (this.nodeType === 3) return this._text;
        if (this.childNodes.length === 0) return this._text;
        return this.childNodes.map((c) => c.textContent).join("");
      },
      set textContent(v) {
        this._text = v === undefined || v === null ? "" : String(v);
        this.childNodes = [];
      },
      get innerHTML() { return ""; },
      set innerHTML(_v) {
        innerHtmlWrites += 1;
        throw new Error("innerHTML assignment forbidden");
      },
      get title() { return this._attrs.title || ""; },
      set title(v) {
        if (v) nativeTitleWrites += 1;
        this._attrs.title = String(v || "");
      },
      setAttribute(k, v) {
        const key = String(k);
        const val = String(v);
        if (key === "title") nativeTitleWrites += 1;
        this._attrs[key] = val;
        if (key === "id") this.id = val;
        if (key === "class") this.className = val;
        if (key.startsWith("data-")) {
          const camel = key.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          this.dataset[camel] = val;
        }
      },
      getAttribute(k) {
        return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null;
      },
      hasAttribute(k) {
        return Object.prototype.hasOwnProperty.call(this._attrs, k);
      },
      removeAttribute(k) {
        delete this._attrs[k];
        if (String(k).startsWith("data-")) {
          const camel = String(k).slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          delete this.dataset[camel];
        }
      },
      appendChild(child) {
        if (!child) return child;
        if (child.nodeType === 11) {
          for (const item of child.childNodes.slice()) {
            item.parentNode = this;
            this.childNodes.push(item);
          }
          child.childNodes = [];
          return child;
        }
        child.parentNode = this;
        this.childNodes.push(child);
        return child;
      },
      removeChild(child) {
        const idx = this.childNodes.indexOf(child);
        if (idx >= 0) {
          this.childNodes.splice(idx, 1);
          child.parentNode = null;
        }
        return child;
      },
      replaceChild(nextNode, oldNode) {
        const idx = this.childNodes.indexOf(oldNode);
        if (idx < 0) return oldNode;
        oldNode.parentNode = null;
        if (nextNode && nextNode.nodeType === 11) {
          const items = nextNode.childNodes.slice();
          for (const item of items) item.parentNode = this;
          this.childNodes.splice(idx, 1, ...items);
          nextNode.childNodes = [];
        } else {
          if (nextNode) nextNode.parentNode = this;
          this.childNodes.splice(idx, 1, nextNode);
        }
        return oldNode;
      },
      replaceWith(nextNode) {
        if (this.parentNode) this.parentNode.replaceChild(nextNode, this);
      },
      addEventListener(ev, fn) {
        (this._listeners[ev] ||= []).push(fn);
      },
      removeEventListener(ev, fn) {
        if (!this._listeners[ev]) return;
        this._listeners[ev] = this._listeners[ev].filter((f) => f !== fn);
      },
      dispatchEvent(evObj) {
        const ev = Object.assign(
          {
            type: "click",
            target: this,
            currentTarget: this,
            bubbles: true,
            defaultPrevented: false,
            _stopped: false,
            preventDefault() { this.defaultPrevented = true; },
            stopPropagation() { this._stopped = true; },
          },
          evObj || {}
        );
        let cur = this;
        while (cur) {
          ev.currentTarget = cur;
          const handlers = (cur._listeners[ev.type] || []).slice();
          for (const fn of handlers) fn.call(cur, ev);
          if (!ev.bubbles || ev._stopped) break;
          cur = cur.parentNode;
        }
        if (ev.bubbles && !ev._stopped) {
          for (const fn of (documentListeners[ev.type] || []).slice()) {
            fn.call(documentObj, ev);
          }
        }
        return ev;
      },
      click() {
        return this.dispatchEvent({ type: "click", bubbles: true });
      },
      focus() {},
      blur() {},
      contains(other) {
        let cur = other;
        while (cur) {
          if (cur === this) return true;
          cur = cur.parentNode;
        }
        return false;
      },
      closest(sel) {
        let cur = this;
        while (cur && cur.nodeType === 1) {
          if (matchesSelector(cur, sel)) return cur;
          cur = cur.parentNode;
        }
        return null;
      },
      querySelector(sel) {
        return querySelectorAll(this, sel)[0] || null;
      },
      querySelectorAll(sel) {
        return querySelectorAll(this, sel);
      },
      getBoundingClientRect() {
        return { top: 20, left: 20, right: 120, bottom: 44, width: 100, height: 24 };
      },
      scrollIntoView(opts) {
        scrollIntoViewCalls.push({
          id: this.id || "",
          className: this.className,
          opts: opts || null,
          detailHidden: byId["boss-dialogue-detail"]
            ? byId["boss-dialogue-detail"].classList.contains("hidden")
            : null,
        });
      },
    };
    node.classList = createClassList(node);
    return node;
  }

  function matchesSimpleSelector(node, part) {
    if (!node || node.nodeType !== 1) return false;
    let rest = part.trim();
    if (!rest) return false;
    const attrChecks = [];
    rest = rest.replace(/\[([^\]=]+)(?:="([^"]*)")?\]/g, (_, k, v) => {
      attrChecks.push([k.trim(), v]);
      return "";
    });
    const tagMatch = /^[a-zA-Z0-9_-]+/.exec(rest);
    if (tagMatch) {
      if (node.tagName !== tagMatch[0].toUpperCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    const idMatches = rest.match(/#[a-zA-Z0-9_-]+/g) || [];
    for (const idTok of idMatches) {
      if (node.id !== idTok.slice(1)) return false;
    }
    const clsMatches = rest.match(/\.[a-zA-Z0-9_-]+/g) || [];
    for (const clsTok of clsMatches) {
      if (!node.classList.contains(clsTok.slice(1))) return false;
    }
    for (const [k, expected] of attrChecks) {
      if (expected === undefined) {
        if (!node.hasAttribute(k)) return false;
      } else if (node.getAttribute(k) !== expected) {
        return false;
      }
    }
    return true;
  }

  function matchesSelector(node, selector) {
    const groups = String(selector || "").split(",");
    for (const grp of groups) {
      const tokens = grp.trim().split(/\s+/).filter(Boolean);
      if (tokens.length === 0) continue;
      if (!matchesSimpleSelector(node, tokens[tokens.length - 1])) continue;
      let ok = true;
      let cur = node.parentNode;
      for (let i = tokens.length - 2; i >= 0; i -= 1) {
        let found = false;
        while (cur && cur.nodeType === 1) {
          if (matchesSimpleSelector(cur, tokens[i])) {
            found = true;
            cur = cur.parentNode;
            break;
          }
          cur = cur.parentNode;
        }
        if (!found) { ok = false; break; }
      }
      if (ok) return true;
    }
    return false;
  }

  function querySelectorAll(root, selector) {
    const out = [];
    const walk = (n) => {
      for (const c of n.childNodes || []) {
        if (c.nodeType === 1) {
          if (matchesSelector(c, selector)) out.push(c);
          walk(c);
        }
      }
    };
    walk(root);
    return out;
  }

  function findAll(root, pred, out = []) {
    if (!root) return out;
    if (pred(root)) out.push(root);
    for (const c of root.childNodes || []) findAll(c, pred, out);
    return out;
  }

  const rootDoc = makeNode("html");
  const body = makeNode("body");
  rootDoc.appendChild(body);

  function addEl(parent, tag, id, cls = "") {
    const n = makeNode(tag, cls);
    if (id) n.id = id;
    parent.appendChild(n);
    return n;
  }

  // Header & tab bar
  addEl(body, "span", "overall-health-badge");
  addEl(body, "time", "last-updated");
  addEl(body, "div", "live-refresh-pill");
  addEl(body, "button", "live-refresh-toggle");
  addEl(body, "span", "live-refresh-label");
  const refreshInterval = addEl(body, "select", "refresh-interval");
  refreshInterval.value = "15";
  addEl(body, "button", "refresh-btn");
  addEl(body, "div", "global-error-banner", "hidden");

  const tabBar = addEl(body, "nav", "tab-bar");
  const tabDefs = [
    ["overview", "Overview", null],
    ["boss", "Boss", "tab-badge-boss"],
    ...(removeUiDesignerPanel ? [] : [["ui-designer", "UI-Designer", "tab-badge-ui-designer"]]),
    ["dev", "Dev", "tab-badge-dev"],
    ["qa", "QA", "tab-badge-qa"],
    ["ui-grader", "UI-Grader", "tab-badge-ui-grader"],
  ];
  for (const [tabId, label, badgeId] of tabDefs) {
    const btn = addEl(tabBar, "button", `tab-${tabId}`, "tab-btn");
    btn.setAttribute("data-tab", tabId);
    btn.appendChild(makeNode("span", "", label));
    if (badgeId) addEl(btn, "span", badgeId, "badge tab-badge");
  }

  // Overview panel
  const overviewPanel = addEl(body, "section", "panel-tab-overview", "tab-panel");
  addEl(overviewPanel, "span", "metrics-status-badge");
  addEl(overviewPanel, "span", "metrics-source");
  addEl(overviewPanel, "div", "metrics-notice", "hidden");
  addEl(overviewPanel, "div", "metrics-body");
  addEl(overviewPanel, "span", "workspaces-status-badge");
  addEl(overviewPanel, "span", "workspaces-summary");
  addEl(overviewPanel, "div", "workspaces-notice", "hidden");
  addEl(overviewPanel, "div", "workspaces-body");
  addEl(overviewPanel, "span", "telemetry-status-badge");
  addEl(overviewPanel, "span", "telemetry-summary");
  addEl(overviewPanel, "div", "telemetry-notice", "hidden");
  addEl(overviewPanel, "div", "telemetry-kpis");
  addEl(overviewPanel, "select", "filter-project");
  addEl(overviewPanel, "select", "filter-role");
  addEl(overviewPanel, "select", "filter-crew");
  addEl(overviewPanel, "select", "filter-status");
  addEl(overviewPanel, "button", "filter-reset-btn");
  addEl(overviewPanel, "tbody", "telemetry-table-body");
  addEl(overviewPanel, "div", "telemetry-disclosure-bar", "hidden");
  addEl(overviewPanel, "span", "workloads-status-badge");
  addEl(overviewPanel, "span", "workloads-user");
  addEl(overviewPanel, "div", "workloads-notice", "hidden");
  addEl(overviewPanel, "span", "count-pytest");
  addEl(overviewPanel, "span", "count-chromium");
  addEl(overviewPanel, "span", "count-podman");
  addEl(overviewPanel, "div", "workloads-list");
  addEl(overviewPanel, "div", "overview-active-crews-grid");
  addEl(overviewPanel, "div", "overview-active-crews-notice", "hidden");

  // Boss panel
  const bossPanel = addEl(body, "section", "panel-tab-boss", "tab-panel hidden");
  bossPanel.hidden = true;
  addEl(bossPanel, "div", "boss-active-crews-panel");
  addEl(bossPanel, "div", "boss-active-crews-grid");
  addEl(bossPanel, "div", "boss-active-crews-notice", "hidden");
  const bossTicketsPanel = addEl(bossPanel, "section", "boss-tickets-panel");
  bossTicketsPanel.setAttribute("data-mobile-view", "list");
  addEl(bossTicketsPanel, "span", "boss-tickets-status-badge");
  addEl(bossTicketsPanel, "span", "boss-tickets-summary");
  addEl(bossTicketsPanel, "div", "boss-tickets-notice", "hidden");
  addEl(bossTicketsPanel, "div", "boss-tickets-status-bar");
  addEl(bossTicketsPanel, "div", "boss-ticket-list");
  addEl(bossTicketsPanel, "div", "boss-ticket-list-disclosure", "hidden");

  const mobileDetailBar = addEl(
    bossTicketsPanel,
    "div",
    "boss-mobile-detail-bar",
    "boss-mobile-detail-bar"
  );
  addEl(mobileDetailBar, "button", "boss-mobile-back-btn");
  addEl(mobileDetailBar, "span", "boss-mobile-detail-ticket-key");

  addEl(bossTicketsPanel, "div", "boss-dialogue-empty");
  const detailEl = addEl(
    bossTicketsPanel,
    "div",
    "boss-dialogue-detail",
    "boss-dialogue-detail hidden"
  );
  const detailHdr = addEl(detailEl, "div", "", "boss-dialogue-header");
  addEl(detailHdr, "span", "boss-ticket-key");
  addEl(detailHdr, "span", "boss-ticket-status");
  addEl(detailHdr, "span", "boss-ticket-project");
  addEl(detailHdr, "span", "boss-ticket-type");
  addEl(detailHdr, "button", "boss-dialogue-mode-chat");
  addEl(detailHdr, "button", "boss-dialogue-mode-all");
  addEl(detailEl, "h3", "boss-ticket-title");
  addEl(detailEl, "div", "boss-ticket-branch-row", "hidden");
  addEl(detailEl, "button", "boss-start-crew-btn");
  addEl(detailEl, "button", "boss-reopen-ticket-btn", "hidden");
  addEl(detailEl, "label", "boss-crew-skip-toggle");
  addEl(detailEl, "input", "boss-crew-skip-ui");
  addEl(detailEl, "span", "boss-crew-meta", "hidden");
  addEl(detailEl, "span", "boss-crew-status-badge");
  addEl(detailEl, "div", "boss-crew-stepper", "hidden");
  addEl(detailEl, "ol", "boss-crew-stepper-list");
  addEl(detailEl, "div", "boss-crew-friction", "crew-friction hidden");
  addEl(detailEl, "span", "boss-crew-friction-label");
  addEl(detailEl, "span", "boss-crew-friction-text");
  addEl(detailEl, "div", "boss-crew-friction-actions");
  addEl(detailEl, "div", "boss-crew-notice", "hidden");
  addEl(detailEl, "div", "boss-crew-log-box", "hidden");
  addEl(detailEl, "details", "boss-crew-log-details");
  addEl(detailEl, "span", "boss-crew-log-meta");
  addEl(detailEl, "pre", "boss-crew-log-tail");
  addEl(detailEl, "div", "boss-ticket-description");
  addEl(detailEl, "div", "boss-ticket-description-actions");
  addEl(detailEl, "h4", "boss-dialogue-heading");
  addEl(detailEl, "span", "boss-dialogue-triage-status", "hidden");
  addEl(detailEl, "span", "boss-dialogue-count");
  addEl(detailEl, "div", "boss-dialogue-disclosure-bar", "hidden");
  addEl(detailEl, "ol", "boss-dialogue-thread", "boss-dialogue-thread");
  addEl(detailEl, "div", "boss-dialogue-error", "hidden");
  const dialogueForm = addEl(detailEl, "form", "boss-dialogue-form");
  const roleSel = addEl(dialogueForm, "select", "boss-dialogue-role");
  roleSel.value = "user";
  addEl(dialogueForm, "button", "boss-ask-reasoning-btn");
  addEl(dialogueForm, "button", "boss-dialogue-mode-write");
  addEl(dialogueForm, "button", "boss-dialogue-mode-preview");
  addEl(dialogueForm, "textarea", "boss-dialogue-input");
  addEl(dialogueForm, "div", "boss-dialogue-preview", "hidden");
  addEl(dialogueForm, "button", "boss-dialogue-submit-btn");

  const bossAgentDetails = addEl(bossPanel, "details", "boss-agent-details");
  addEl(bossAgentDetails, "span", "boss-agent-details-meta");
  addEl(bossAgentDetails, "div", "boss-agent-core");

  // Agent tab panels
  if (!removeUiDesignerPanel) {
    const p = addEl(body, "section", "panel-tab-ui-designer", "tab-panel hidden");
    p.hidden = true;
  }
  for (const role of ["dev", "qa", "ui-grader"]) {
    const p = addEl(body, "section", `panel-tab-${role}`, "tab-panel hidden");
    p.hidden = true;
  }

  addEl(body, "span", "footer-git-commit");
  addEl(body, "span", "footer-host-uptime");
  addEl(body, "div", "nostromo-tooltip", "nostromo-tooltip hidden");

  const windowListeners = Object.create(null);
  const documentListeners = Object.create(null);
  let nextTimerId = 1;
  const pendingTimers = new Map();

  const documentObj = {
    body,
    documentElement: rootDoc,
    activeElement: null,
    getElementById: (id) => byId[id] || null,
    querySelector: (sel) => querySelectorAll(rootDoc, sel)[0] || null,
    querySelectorAll: (sel) => querySelectorAll(rootDoc, sel),
    createElement: (tag) => makeNode(tag),
    createTextNode: (t) => makeNode("#text", "", t),
    createDocumentFragment: () => makeNode("#frag"),
    addEventListener: (ev, fn) => { (documentListeners[ev] ||= []).push(fn); },
    removeEventListener: () => {},
  };

  const windowObj = {
    innerWidth: viewportWidth,
    innerHeight: 900,
    scrollY: 0,
    pageYOffset: 0,
    location: {
      get hash() { return currentHash; },
      set hash(v) { currentHash = String(v || ""); },
    },
    history: {
      replaceState(_st, _title, url) {
        currentHash = String(url || "");
        historyReplaceCalls.push(currentHash);
      },
    },
    matchMedia(query) {
      const q = String(query || "");
      let matches = false;
      if (q.includes("prefers-reduced-motion")) matches = reducedMotion;
      else if (q.includes("max-width: 767px")) matches = viewportWidth <= 767;
      return { matches, media: q, addEventListener() {}, removeEventListener() {} };
    },
    scrollTo(opts) {
      windowScrollToCalls.push(opts || null);
    },
    addEventListener(ev, fn) {
      (windowListeners[ev] ||= []).push(fn);
    },
    removeEventListener() {},
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: (fn, delay = 0) => {
      const id = nextTimerId++;
      pendingTimers.set(id, { fn, delay: Number(delay) || 0 });
      return id;
    },
    clearTimeout: (id) => {
      pendingTimers.delete(id);
    },
    requestAnimationFrame: (fn) => { fn(); return 1; },
    getComputedStyle: () => ({}),
  };

  const fetchImpl = options.fetchImpl || (async (url) => ({
    ok: false,
    status: 404,
    async json() { return { detail: `Not found: ${url}` }; },
  }));

  const rawJs = fs.readFileSync(process.env.APP_JS_PATH, "utf8");
  const bootMarker = "  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });";
  assert.ok(rawJs.includes(bootMarker), "Boot marker missing in app.js");
  const instrumentedJs = rawJs.replace(
    bootMarker,
    "  globalThis.__hq = { state, els, setActiveTab, parseHashRoute, resolveInitialTabFromHash, " +
    "navigateToTicketKey, navigateToBoardArtifact, renderTelemetry, renderAgents, " +
    "renderAgentView, renderBossTicketsOverview, renderBossTicketDetail, selectBossTicket, " +
    "createClampableNote, createClampableMarkdown, hideDarkTooltip, refreshDashboard };\n" +
    bootMarker
  );

  const sandbox = {
    window: windowObj,
    document: documentObj,
    navigator: { userAgent: "node-test" },
    URL,
    URLSearchParams,
    fetch: fetchImpl,
    console,
    setTimeout: windowObj.setTimeout,
    clearTimeout: windowObj.clearTimeout,
    setInterval: windowObj.setInterval,
    clearInterval: windowObj.clearInterval,
    requestAnimationFrame: windowObj.requestAnimationFrame,
    Map, Set, RegExp, Math, Date, JSON, Promise, Error, Array, Object, String, Number, Boolean,
    encodeURIComponent, decodeURIComponent, parseInt, parseFloat, isNaN, isFinite,
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(instrumentedJs, sandbox);

  return {
    hq: sandbox.__hq,
    window: windowObj,
    document: documentObj,
    byId,
    findAll,
    historyReplaceCalls,
    scrollIntoViewCalls,
    windowScrollToCalls,
    getCurrentHash: () => currentHash,
    setViewportWidth: (w) => { viewportWidth = w; windowObj.innerWidth = w; },
    setReducedMotion: (v) => { reducedMotion = Boolean(v); },
    flushTimers: () => {
      const entries = Array.from(pendingTimers.entries());
      pendingTimers.clear();
      for (const [, entry] of entries) {
        if (typeof entry.fn === "function") entry.fn();
      }
    },
    triggerHashChange: (nextHash) => {
      currentHash = nextHash;
      for (const fn of windowListeners.hashchange || []) fn();
    },
    getHygieneStats: () => ({ innerHtmlWrites, nativeTitleWrites }),
  };
}
"""


def _run_node_harness(tmp_path: Path, js_path: Path, body_script: str) -> dict:
    node_bin = _find_node_binary()
    full_script = _DOM_HARNESS_PRELUDE + "\n" + body_script
    proc = subprocess.run(
        [node_bin, "-e", full_script],
        env={"APP_JS_PATH": str(js_path)},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)
