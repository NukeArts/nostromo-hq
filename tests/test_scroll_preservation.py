"""Deterministic tests for TKT-0034: Preserve Window & Preview Scroll Position Across Polls."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = materialized_app_js_path()
INDEX_HTML_PATH = materialized_index_html_path()


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (including Playwright's bundled driver)."""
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


# Rich Chromium-faithful DOM simulation harness:
# - Tracks live document connectivity (`isConnected`), detach counts (`detachCount`),
#   and clears simulated `window.getSelection()` + resets `scrollTop = 0` whenever a node
#   OR ANY ANCESTOR is detached from the live document tree (matching Chromium behavior!).
# - Simulates window height collapse clamping: if a major mounted panel drops to 0 children
#   via `removeChild` (non-atomic clearNode), `window.scrollY` clamps downward immediately,
#   whereas atomic `replaceChildren(fragment)` swaps in 1 step with 0 collapse!
_SIMULATED_BROWSER_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function createBrowserEnv({ viewportWidth = 1440, viewportHeight = 900 } = {}) {
  const byId = new Map();
  let currentWindowScrollX = 0;
  let currentWindowScrollY = 0;
  let minWindowScrollYDuringPoll = null;
  let trackingWindowFloor = false;
  let activeSelection = { anchorNode: null, isCollapsed: true };
  let scrollToCalls = [];
  let clearNodeCollapseCount = 0;

  function checkSelectionIntact() {
    if (activeSelection.anchorNode && !activeSelection.anchorNode.isConnected) {
      activeSelection = { anchorNode: null, isCollapsed: true };
    }
  }

  function propagateConnected(node, connected) {
    if (!node || typeof node !== "object") return;
    const wasConnected = Boolean(node._isConnected);
    node._isConnected = connected;
    if (wasConnected && !connected) {
      node.detachCount = (node.detachCount || 0) + 1;
      // Chromium resets scrollTop & clears selection when a node is detached!
      node._scrollTop = 0;
      node._scrollLeft = 0;
    }
    for (const child of node.childNodes || []) {
      propagateConnected(child, connected);
    }
    if (wasConnected && !connected) {
      checkSelectionIntact();
    }
  }

  function createClassList(node) {
    const getTokens = () =>
      String(node._className || "")
        .split(/\s+/)
        .filter(Boolean);
    const setTokens = (tokens) => {
      node._className = Array.from(new Set(tokens)).join(" ");
    };
    return {
      add(...cls) {
        setTokens([...getTokens(), ...cls.filter(Boolean)]);
      },
      remove(...cls) {
        const drop = new Set(cls);
        setTokens(getTokens().filter((t) => !drop.has(t)));
      },
      contains(cls) {
        return getTokens().includes(cls);
      },
      toggle(cls, force) {
        const has = getTokens().includes(cls);
        const next = force !== undefined ? Boolean(force) : !has;
        if (next) this.add(cls);
        else this.remove(cls);
        return next;
      },
    };
  }

  function matchesSimpleSelector(node, selector) {
    if (!node || node.nodeType !== 1) return false;
    const s = selector.trim();
    if (!s) return false;
    if (s === "[id]") return Boolean(node.id);
    if (s.startsWith("#")) return node.id === s.slice(1);
    if (s.startsWith(".")) {
      const m = s.match(/^\.([a-zA-Z0-9_-]+)(?:\[([a-zA-Z0-9_-]+)\])?$/);
      if (m) {
        const hasCls = node.classList.contains(m[1]);
        if (!hasCls) return false;
        return m[2] ? node.getAttribute(m[2]) !== null : true;
      }
      return node.classList.contains(s.slice(1));
    }
    return node.tagName === s.toUpperCase();
  }

  function matchesSelectorList(node, selectorList) {
    return String(selectorList || "")
      .split(",")
      .some((part) => matchesSimpleSelector(node, part));
  }

  function createNode(tag, id = "") {
    const isFrag = tag === "#fragment";
    const isText = tag === "#text";
    const attrs = new Map();
    const listeners = new Map();
    const node = {
      tagName: isFrag ? "#DOCUMENT-FRAGMENT" : isText ? "#TEXT" : String(tag).toUpperCase(),
      nodeType: isFrag ? 11 : isText ? 3 : 1,
      _id: id || "",
      _className: "",
      _textContent: "",
      _isConnected: false,
      _scrollTop: 0,
      _scrollLeft: 0,
      scrollHeight: 0,
      clientHeight: 0,
      scrollWidth: 0,
      clientWidth: 0,
      detachCount: 0,
      textContentWriteCount: 0,
      replaceChildrenCount: 0,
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
      colSpan: 1,
      scope: "",
      get id() {
        return this._id;
      },
      set id(val) {
        if (this._id && byId.get(this._id) === this) byId.delete(this._id);
        this._id = String(val || "");
        if (this._id) byId.set(this._id, this);
      },
      get isConnected() {
        return Boolean(this._isConnected);
      },
      get className() {
        return this._className;
      },
      set className(val) {
        this._className = String(val || "");
      },
      get children() {
        return this.childNodes.filter((c) => c.nodeType === 1);
      },
      get firstChild() {
        return this.childNodes[0] || null;
      },
      get scrollTop() {
        return this._scrollTop;
      },
      set scrollTop(val) {
        const n = Number(val);
        this._scrollTop = Number.isFinite(n) ? Math.max(0, n) : 0;
      },
      get scrollLeft() {
        return this._scrollLeft;
      },
      set scrollLeft(val) {
        const n = Number(val);
        this._scrollLeft = Number.isFinite(n) ? Math.max(0, n) : 0;
      },
      get textContent() {
        if (this.nodeType === 3) return this._textContent;
        if (this.childNodes.length === 0) return this._textContent;
        return this.childNodes.map((c) => c.textContent).join("");
      },
      set textContent(val) {
        this.textContentWriteCount += 1;
        this._textContent = val === null || val === undefined ? "" : String(val);
        while (this.childNodes.length > 0) {
          this.removeChild(this.childNodes[0]);
        }
      },
      setAttribute(k, v) {
        attrs.set(String(k), String(v));
        if (k === "id") this.id = v;
        if (k === "class") this._className = String(v);
        if (String(k).startsWith("data-")) {
          const camel = String(k)
            .slice(5)
            .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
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
          const camel = String(k)
            .slice(5)
            .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          delete this.dataset[camel];
        }
      },
      appendChild(child) {
        if (!child) return child;
        if (child.nodeType === 11) {
          const kids = child.childNodes.slice();
          child.childNodes.length = 0;
          for (const kid of kids) {
            kid.parentNode = null;
            kid.parentElement = null;
            this.appendChild(kid);
          }
          return child;
        }
        if (child.parentNode) {
          child.parentNode.removeChild(child);
        }
        child.parentNode = this;
        child.parentElement = this.nodeType === 1 ? this : null;
        this.childNodes.push(child);
        if (this._isConnected) {
          propagateConnected(child, true);
        }
        return child;
      },
      insertBefore(newChild, refNode) {
        if (!refNode) return this.appendChild(newChild);
        const idx = this.childNodes.indexOf(refNode);
        if (idx === -1) return this.appendChild(newChild);
        if (newChild.nodeType === 11) {
          const kids = newChild.childNodes.slice();
          newChild.childNodes.length = 0;
          for (const kid of kids) {
            kid.parentNode = null;
            kid.parentElement = null;
            this.insertBefore(kid, refNode);
          }
          return newChild;
        }
        if (newChild.parentNode) {
          newChild.parentNode.removeChild(newChild);
        }
        const curIdx = this.childNodes.indexOf(refNode);
        newChild.parentNode = this;
        newChild.parentElement = this.nodeType === 1 ? this : null;
        this.childNodes.splice(curIdx, 0, newChild);
        if (this._isConnected) {
          propagateConnected(newChild, true);
        }
        return newChild;
      },
      removeChild(child) {
        const idx = this.childNodes.indexOf(child);
        if (idx !== -1) {
          this.childNodes.splice(idx, 1);
          child.parentNode = null;
          child.parentElement = null;
          if (this._isConnected) {
            propagateConnected(child, false);
          }
          // Simulate browser height-collapse clamping if a major live container becomes empty!
          if (
            this._isConnected &&
            this.childNodes.length === 0 &&
            (this.id === "panel-tab-qa" ||
              this.id === "panel-tab-dev" ||
              this.id === "panel-tab-ui-designer" ||
              this.id === "panel-tab-ui-grader" ||
              this.id === "boss-agent-core" ||
              this.id === "boss-dialogue-thread" ||
              this.id === "boss-ticket-description" ||
              this.id === "telemetry-table-body" ||
              this.id === "workspaces-body" ||
              this.id === "metrics-body")
          ) {
            clearNodeCollapseCount += 1;
            if (currentWindowScrollY > 0) {
              currentWindowScrollY = Math.max(0, currentWindowScrollY - 250);
              if (trackingWindowFloor) {
                minWindowScrollYDuringPoll = Math.min(
                  minWindowScrollYDuringPoll,
                  currentWindowScrollY
                );
              }
            }
          }
        }
        return child;
      },
      replaceChildren(...items) {
        this.replaceChildrenCount += 1;
        // Atomic swap: gather new kids FIRST, detach old, insert new in one step.
        const incoming = [];
        for (const item of items) {
          if (item === null || item === undefined) continue;
          if (item.nodeType === 11) {
            const kids = item.childNodes.slice();
            item.childNodes.length = 0;
            for (const kid of kids) {
              kid.parentNode = null;
              kid.parentElement = null;
              incoming.push(kid);
            }
          } else {
            incoming.push(item);
          }
        }
        const incomingSet = new Set(incoming);
        const oldKids = this.childNodes.slice();
        this.childNodes.length = 0;
        for (const old of oldKids) {
          old.parentNode = null;
          old.parentElement = null;
          if (this._isConnected && !incomingSet.has(old)) {
            propagateConnected(old, false);
          }
        }
        for (const kid of incoming) {
          if (kid.parentNode && kid.parentNode !== this) {
            kid.parentNode.removeChild(kid);
          }
          kid.parentNode = this;
          kid.parentElement = this.nodeType === 1 ? this : null;
          this.childNodes.push(kid);
          if (this._isConnected && !kid._isConnected) {
            propagateConnected(kid, true);
          }
        }
      },
      replaceWith(next) {
        if (!this.parentNode) return;
        const parent = this.parentNode;
        const idx = parent.childNodes.indexOf(this);
        if (idx === -1) return;
        this.parentNode = null;
        this.parentElement = null;
        if (parent._isConnected) {
          propagateConnected(this, false);
        }
        next.parentNode = parent;
        next.parentElement = parent.nodeType === 1 ? parent : null;
        parent.childNodes[idx] = next;
        if (parent._isConnected) {
          propagateConnected(next, true);
        }
      },
      contains(other) {
        let cur = other;
        while (cur) {
          if (cur === this) return true;
          cur = cur.parentNode;
        }
        return false;
      },
      closest(selector) {
        let cur = this;
        while (cur && cur.nodeType === 1) {
          if (matchesSelectorList(cur, selector)) return cur;
          cur = cur.parentNode;
        }
        return null;
      },
      querySelectorAll(selector) {
        const out = [];
        const walk = (n) => {
          for (const c of n.childNodes) {
            if (c.nodeType === 1) {
              if (matchesSelectorList(c, selector)) out.push(c);
              walk(c);
            }
          }
        };
        walk(this);
        return out;
      },
      querySelector(selector) {
        return this.querySelectorAll(selector)[0] || null;
      },
      addEventListener(evt, fn) {
        if (!listeners.has(evt)) listeners.set(evt, []);
        listeners.get(evt).push(fn);
      },
      dispatchEvent(evtName, evtObj = {}) {
        for (const fn of listeners.get(evtName) || []) fn(evtObj);
      },
      click() {
        this.dispatchEvent("click", { target: this, preventDefault() {}, stopPropagation() {} });
      },
      focus() {},
      scrollIntoView() {},
      getBoundingClientRect() {
        return { top: 0, left: 0, bottom: 20, right: 100, width: 100, height: 20 };
      },
    };
    node.classList = createClassList(node);
    if (id) byId.set(id, node);
    return node;
  }

  const body = createNode("body");
  body._isConnected = true;

  function ensureId(id, tag = "div", className = "", parent = body) {
    if (byId.has(id)) return byId.get(id);
    const n = createNode(tag, id);
    if (className) n.className = className;
    if (parent) parent.appendChild(n);
    return n;
  }

  // Build real tab structure and key containers matching index.html
  const tabBar = createNode("div");
  tabBar.className = "tab-bar";
  body.appendChild(tabBar);
  for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    const btn = ensureId(`tab-${tab}`, "button", "tab-btn", tabBar);
    btn.setAttribute("data-tab", tab);
    ensureId(`tab-status-${tab}`, "span", "badge", btn);
  }
  const overviewPanel = ensureId("panel-tab-overview", "section", "tab-panel", body);
  const overviewTableScroll = createNode("div");
  overviewTableScroll.className = "table-scroll";
  overviewPanel.appendChild(overviewTableScroll);
  const telTable = createNode("table");
  overviewTableScroll.appendChild(telTable);
  ensureId("telemetry-table-body", "tbody", "", telTable);
  ensureId("telemetry-disclosure-bar", "div", "table-disclosure-bar hidden", overviewPanel);
  ensureId("metrics-body", "div", "", overviewPanel);
  ensureId("workspaces-body", "div", "", overviewPanel);
  ensureId("workloads-list", "div", "workloads-list", overviewPanel);
  ensureId("panel-containers", "section", "panel", overviewPanel);
  ensureId("containers-body", "div", "", byId.get("panel-containers"));

  const bossPanel = ensureId("panel-tab-boss", "section", "tab-panel hidden", body);
  ensureId("boss-tickets-panel", "section", "panel", bossPanel);
  const bossTicketsPanel = byId.get("boss-tickets-panel");
  ensureId("boss-tickets-status-bar", "div", "", bossTicketsPanel);
  ensureId("boss-ticket-list", "div", "boss-ticket-list", bossTicketsPanel);
  ensureId(
    "boss-ticket-list-disclosure",
    "div",
    "table-disclosure-bar hidden",
    bossTicketsPanel
  );
  ensureId("boss-dialogue-empty", "div", "", bossTicketsPanel);
  const bossDetail = ensureId("boss-dialogue-detail", "div", "hidden", bossTicketsPanel);
  ensureId("boss-ticket-key", "span", "", bossDetail);
  ensureId("boss-ticket-project", "span", "", bossDetail);
  ensureId("boss-ticket-type", "span", "", bossDetail);
  ensureId("boss-ticket-status", "span", "", bossDetail);
  ensureId("boss-ticket-title", "h3", "", bossDetail);
  ensureId("boss-ticket-branch-row", "div", "hidden", bossDetail);
  ensureId("boss-start-crew-btn", "button", "", bossDetail);
  ensureId("boss-crew-status-badge", "span", "", bossDetail);
  ensureId("boss-crew-stepper", "div", "hidden", bossDetail);
  ensureId("boss-crew-stepper-list", "ol", "", byId.get("boss-crew-stepper"));
  ensureId("boss-crew-log-box", "div", "hidden", bossDetail);
  const logBox = byId.get("boss-crew-log-box");
  const logDetails = ensureId("boss-crew-log-details", "details", "", logBox);
  ensureId("boss-crew-log-meta", "span", "", logDetails);
  ensureId("boss-crew-log-tail", "pre", "boss-crew-log mono", logDetails);
  ensureId("boss-ticket-description", "div", "md-prose", bossDetail);
  ensureId("boss-ticket-description-actions", "div", "", bossDetail);
  ensureId("boss-dialogue-mode-chat", "button", "", bossDetail);
  ensureId("boss-dialogue-mode-all", "button", "", bossDetail);
  ensureId("boss-dialogue-heading", "h4", "", bossDetail);
  ensureId("boss-dialogue-triage-status", "span", "hidden", bossDetail);
  ensureId("boss-dialogue-count", "span", "", bossDetail);
  ensureId("boss-dialogue-disclosure-bar", "div", "hidden", bossDetail);
  ensureId("boss-dialogue-thread", "ol", "boss-dialogue-thread", bossDetail);
  ensureId("boss-dialogue-error", "div", "hidden", bossDetail);
  ensureId("boss-agent-details", "details", "", bossPanel);
  ensureId("boss-agent-details-meta", "span", "", byId.get("boss-agent-details"));
  ensureId("boss-agent-core", "div", "", byId.get("boss-agent-details"));

  for (const role of ["ui-designer", "dev", "qa", "ui-grader"]) {
    ensureId(`panel-tab-${role}`, "section", "tab-panel hidden", body);
  }

  const documentMock = {
    body,
    activeElement: null,
    getElementById(id) {
      if (!byId.has(id)) {
        const tag = id.endsWith("-btn") ? "button" : id.startsWith("filter-") ? "select" : "div";
        ensureId(id, tag, "", body);
      }
      return byId.get(id);
    },
    querySelector(sel) {
      return body.querySelector(sel);
    },
    querySelectorAll(sel) {
      return body.querySelectorAll(sel);
    },
    createElement(tag) {
      return createNode(tag);
    },
    createDocumentFragment() {
      return createNode("#fragment");
    },
    createTextNode(text) {
      const t = createNode("#text");
      t._textContent = String(text);
      return t;
    },
    addEventListener() {},
  };

  const windowMock = {
    innerWidth: viewportWidth,
    innerHeight: viewportHeight,
    get scrollX() {
      return currentWindowScrollX;
    },
    get scrollY() {
      return currentWindowScrollY;
    },
    get pageXOffset() {
      return currentWindowScrollX;
    },
    get pageYOffset() {
      return currentWindowScrollY;
    },
    scrollTo(xOrOpts, y) {
      if (typeof xOrOpts === "object" && xOrOpts !== null) {
        if (typeof xOrOpts.left === "number") currentWindowScrollX = Math.max(0, xOrOpts.left);
        if (typeof xOrOpts.top === "number") currentWindowScrollY = Math.max(0, xOrOpts.top);
      } else {
        currentWindowScrollX = Math.max(0, Number(xOrOpts) || 0);
        currentWindowScrollY = Math.max(0, Number(y) || 0);
      }
      scrollToCalls.push({ x: currentWindowScrollX, y: currentWindowScrollY });
    },
    matchMedia(query) {
      if (query.includes("max-width: 767px")) {
        return { matches: viewportWidth <= 767 };
      }
      return { matches: false };
    },
    getSelection() {
      checkSelectionIntact();
      return activeSelection;
    },
    location: { hash: "#overview", origin: "http://127.0.0.1:8787" },
    history: { replaceState() {}, pushState() {} },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout() { return 1; },
    clearTimeout() {},
  };

  return {
    byId,
    documentMock,
    windowMock,
    setWindowScroll(x, y) {
      currentWindowScrollX = x;
      currentWindowScrollY = y;
    },
    beginPollTracking() {
      trackingWindowFloor = true;
      minWindowScrollYDuringPoll = currentWindowScrollY;
    },
    endPollTracking() {
      trackingWindowFloor = false;
      return minWindowScrollYDuringPoll;
    },
    setSelectionOn(node) {
      activeSelection = { anchorNode: node, isCollapsed: false };
    },
    getSelectionState() {
      checkSelectionIntact();
      return { intact: activeSelection.anchorNode !== null && !activeSelection.isCollapsed };
    },
    getCollapseCount() {
      return clearNodeCollapseCount;
    },
    getScrollToCalls() {
      return scrollToCalls.slice();
    },
  };
}

function loadAppJs(env, fetchHandler) {
  const raw = fs.readFileSync(APP_JS_PATH, "utf8");
  const patched = raw.replace(
    /(\}\)\(\);\s*)$/,
    "\nwindow.__hq = { state, els, setActiveTab, renderAgentView, renderAgents,\n" +
      "  renderBossTicketDetail, renderBossTicketList, renderBossTicketsOverview,\n" +
      "  renderBossCrewControls, selectBossTicket, refreshDashboard, refreshTelemetryOnly,\n" +
      "  snapshotScrollPositions, restoreScrollPositions };\n$1"
  );
  const ctx = {
    window: env.windowMock,
    document: env.documentMock,
    fetch: fetchHandler,
    URLSearchParams,
    Intl,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    Boolean,
    Set,
    Map,
    RegExp,
    JSON,
    Error,
    Promise,
    console,
    encodeURIComponent,
    setTimeout: env.windowMock.setTimeout,
    clearTimeout: env.windowMock.clearTimeout,
    setInterval: env.windowMock.setInterval,
    clearInterval: env.windowMock.clearInterval,
  };
  vm.runInNewContext(patched, ctx);
  return env.windowMock.__hq;
}

async function flushMicrotasks() {
  for (let i = 0; i < 6; i += 1) {
    await new Promise((r) => setImmediate(r));
  }
}
"""


def test_agent_tabs_scroll_node_identity_selection_and_nav_resets() -> None:
    """AC 1-3 & DES-1/DES-2/DES-5: All 5 Agent tabs keep live .artifact-preview mounted in place."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollCounter = 0;
  let qaPreviewText =
    "# QA Report\n\n## Cycle 1\n\n" +
    Array.from({ length: 40 }, (_, i) => `- Check ${i + 1}: PASS`).join("\n");
  let qaUpdatedAt = "2026-12-12T18:00:00Z";

  function makeAgentsPayload() {
    const roles = [
      ["boss", "Boss", "SPEC.md"],
      ["ui-designer", "UI Designer", "DESIGN.md"],
      ["dev", "Dev", "DEV_HANDOFF.md"],
      ["qa", "QA", "QA_REPORT.md"],
      ["ui-grader", "UI Grader", "UI_GRADE.md"],
    ];
    return {
      status: "ok",
      agents: roles.map(([role, label, filename]) => ({
        role,
        label,
        description: `${label} role`,
        artifact_filename: filename,
        total_runs: 10 + pollCounter,
        ok_count: 9 + pollCounter,
        pass_count: 1,
        fail_count: 0,
        success_rate_percent: 100.0,
        latest_status: "pass",
        latest_run: {
          ts: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
          project: "nostromo-hq",
          role,
          crew: "Crew 1",
          status: "pass",
          notes: `Poll ${pollCounter} telemetry update`,
        },
        runs: [
          {
            ts: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
            project: "nostromo-hq",
            role,
            crew: "Crew 1",
            status: "pass",
            notes: `Poll ${pollCounter} telemetry update`,
          },
        ],
        is_running: false,
        active_processes: [],
        active_containers: [],
        active_crews: [],
        artifacts: [
          {
            project: "nostromo-hq",
            relative_path: `.agent-board/${filename}`,
            updated_at: role === "qa" ? qaUpdatedAt : "2026-12-12T18:00:00Z",
            line_count: 45,
            size_bytes: 1800,
            truncated: false,
            error: null,
            related_files: [],
            preview: role === "qa" ? qaPreviewText : `# ${filename}\n\nStable body for ${role}.`,
          },
          {
            project: "nostromo-tickets",
            relative_path: `.agent-board/${filename}`,
            updated_at: "2026-12-12T17:00:00Z",
            line_count: 12,
            size_bytes: 400,
            truncated: false,
            error: null,
            related_files: [],
            preview: `# ${filename} (tickets)\n\nSecond project document.`,
          },
        ],
      })),
    };
  }

  function makeDashboard() {
    return {
      generated_at: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:15Z`,
      git_commit: "3e5a959",
      host_uptime_seconds: 3600 + pollCounter * 15,
      metrics: {
        status: "ok", source: "host-pulse",
        cpu: null, memory: null, disk: null, cgroup: null,
      },
      workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
      telemetry: {
        status: "ok",
        total_runs: 10 + pollCounter,
        filtered_runs: 1,
        runs: [
          {
            ts: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
            project: "nostromo-hq",
            role: "qa",
            crew: "Crew 1",
            status: "pass",
            notes: `Poll ${pollCounter} telemetry note`,
          },
        ],
      },
      workloads: {
        status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
        podman_count: 0, processes: [], containers: [],
      },
      containers: { available: true, running_count: 0, total_count: 0, containers: [] },
      agents: makeAgentsPayload(),
      crew: { runs: [], max_concurrent_crews: 2 },
      autopilot: { enabled: false, paused: false, sweep_running: false },
      tickets: { status: "ok", total: 0, by_status: {}, tickets: [] },
    };
  }

  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => makeDashboard(),
  }));
  await flushMicrotasks();

  // Switch to #qa tab and scroll window + QA_REPORT.md preview
  hq.setActiveTab("qa", { updateHash: false });
  const roleNames = ["boss", "ui-designer", "dev", "qa", "ui-grader"];
  const initialPreviews = {};
  for (const r of roleNames) {
    const p = hq.els.agentContainers[r].querySelector(".artifact-preview");
    assert.ok(p, `Expected initial preview for ${r}`);
    p.scrollTop = 300;
    p.scrollLeft = 18;
    initialPreviews[r] = p;
  }

  const qaPreviewBefore = initialPreviews.qa;
  const qaTextAnchor = qaPreviewBefore.childNodes[0];
  env.setSelectionOn(qaTextAnchor);
  env.setWindowScroll(12, 420);

  // 1) Identical-content poll (pollCounter stays 0)
  env.beginPollTracking();
  await hq.refreshDashboard();
  const minYIdentical = env.endPollTracking();

  const identicalResults = {
    windowY: env.windowMock.scrollY,
    windowX: env.windowMock.scrollX,
    minYIdentical,
    qaScrollTop: qaPreviewBefore.scrollTop,
    qaScrollLeft: qaPreviewBefore.scrollLeft,
    allSameIdentity: roleNames.every(
      (r) => hq.els.agentContainers[r].querySelector(".artifact-preview") === initialPreviews[r]
    ),
    allZeroDetaches: roleNames.every((r) => initialPreviews[r].detachCount === 0),
    selectionIntact: env.getSelectionState().intact,
  };

  // 2) Updated-telemetry poll (pollCounter = 1, timestamps/runs/KPIs mutate, preview unchanged)
  pollCounter = 1;
  env.beginPollTracking();
  await hq.refreshDashboard();
  const minYTelemetry = env.endPollTracking();

  const telemetryUpdatedResults = {
    windowY: env.windowMock.scrollY,
    qaScrollTop: qaPreviewBefore.scrollTop,
    qaScrollLeft: qaPreviewBefore.scrollLeft,
    minYTelemetry,
    allSameIdentity: roleNames.every(
      (r) => hq.els.agentContainers[r].querySelector(".artifact-preview") === initialPreviews[r]
    ),
    allZeroDetaches: roleNames.every((r) => initialPreviews[r].detachCount === 0),
    selectionIntact: env.getSelectionState().intact,
  };

  // 3) Changed QA_REPORT.md content poll (atomic swap preserves scrollTop & windowY)
  pollCounter = 2;
  qaPreviewText += "\n- Check 41: PASS (live update)";
  qaUpdatedAt = "2026-12-12T18:02:00Z";
  env.beginPollTracking();
  await hq.refreshDashboard();
  const minYChanged = env.endPollTracking();
  const qaPreviewChanged = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const changedContentResults = {
    windowY: env.windowMock.scrollY,
    minYChanged,
    replacedNode: qaPreviewChanged !== qaPreviewBefore,
    preservedScrollTop: qaPreviewChanged.scrollTop,
    preservedScrollLeft: qaPreviewChanged.scrollLeft,
    collapseCount: env.getCollapseCount(),
  };

  // 4) Explicit project-pill switch resets preview scrollTop to 0
  const projBtns = hq.els.agentContainers.qa.querySelectorAll(".artifact-project-btn");
  const ticketsBtn = projBtns.find((b) => b.textContent === "nostromo-tickets");
  assert.ok(ticketsBtn, "Expected second project pill");
  ticketsBtn.click();
  const qaAfterProjectSwitch = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const projectSwitchScrollTop = qaAfterProjectSwitch.scrollTop;

  // 5) Explicit top-level tab switch resets preview scrollTop to 0
  qaAfterProjectSwitch.scrollTop = 275;
  hq.setActiveTab("dev", { updateHash: false });
  const devPreviewAfterTabSwitch = hq.els.agentContainers.dev.querySelector(".artifact-preview");
  hq.setActiveTab("qa", { updateHash: false });
  const qaPreviewAfterReturnTab = hq.els.agentContainers.qa.querySelector(".artifact-preview");

  process.stdout.write(JSON.stringify({
    identicalResults,
    telemetryUpdatedResults,
    changedContentResults,
    projectSwitchScrollTop,
    devTabResetScrollTop: devPreviewAfterTabSwitch.scrollTop,
    qaReturnTabResetScrollTop: qaPreviewAfterReturnTab.scrollTop,
  }));
})();
"""
    )
    res = _run_node_harness(script)

    assert res["identicalResults"] == {
        "windowY": 420,
        "windowX": 12,
        "minYIdentical": 420,
        "qaScrollTop": 300,
        "qaScrollLeft": 18,
        "allSameIdentity": True,
        "allZeroDetaches": True,
        "selectionIntact": True,
    }
    assert res["telemetryUpdatedResults"] == {
        "windowY": 420,
        "qaScrollTop": 300,
        "qaScrollLeft": 18,
        "minYTelemetry": 420,
        "allSameIdentity": True,
        "allZeroDetaches": True,
        "selectionIntact": True,
    }
    assert res["changedContentResults"] == {
        "windowY": 420,
        "minYChanged": 420,
        "replacedNode": True,
        "preservedScrollTop": 300,
        "preservedScrollLeft": 18,
        "collapseCount": 0,
    }
    assert res["projectSwitchScrollTop"] == 0
    assert res["devTabResetScrollTop"] == 0
    assert res["qaReturnTabResetScrollTop"] == 0


@pytest.mark.parametrize("viewport", [(1440, 900), (390, 844)])
def test_boss_description_timeline_and_ticket_switch_desktop_and_mobile(
    viewport: tuple[int, int],
) -> None:
    """AC 1-3 & DES-2/DES-3/DES-5: Boss description & timeline stay mounted (desktop + mobile)."""
    vw, vh = viewport
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + f"const VW = {vw}; const VH = {vh};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: VW, viewportHeight: VH });
  let pollCounter = 0;

  const longDesc =
    "Line 1 of ticket specification.\n\n" +
    Array.from(
      { length: 12 },
      (_, i) => `- Requirement ${i + 1}: keep scroll steady across polls`
    ).join("\n");

  const baseContext = [
    {
      id: 101, role: "boss", kind: "spec", artifact_path: ".agent-board/SPEC.md",
      created_at: "2026-12-12T17:00:00Z", content: "# SPEC\n\nDetailed spec body.",
    },
    {
      id: 102, role: "dev", kind: "handoff", artifact_path: ".agent-board/DEV_HANDOFF.md",
      created_at: "2026-12-12T17:10:00Z", content: "# DEV HANDOFF\n\nSummary of changes.",
    },
    {
      id: 103, role: "qa", kind: "qa_report", artifact_path: ".agent-board/QA_REPORT.md",
      created_at: "2026-12-12T17:20:00Z", content: "# QA REPORT\n\nAll probes PASS.",
    },
    {
      id: 104, role: "user", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T17:25:00Z", content: "Looks good, check mobile scrolling too.",
    },
    {
      id: 105, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T17:30:00Z", content: "Confirmed on desktop and mobile viewports.",
    },
    {
      id: 106, role: "ui-grader", kind: "ui_grade", artifact_path: ".agent-board/UI_GRADE.md",
      created_at: "2026-12-12T17:35:00Z", content: "# UI GRADE\n\nVerdict: PASS.",
    },
  ];
  let ticket1Context = baseContext.slice();

  const ticket2Detail = {
    id: 2,
    ticket_key: "TKT-0035",
    project: "nostromo-hq",
    type: "feature",
    status: "open",
    title: "Second ticket for switch reset",
    branch: "feat/TKT-0035",
    description: "Second ticket description.",
    context: [
      {
        id: 201, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:40:00Z", content: "Second ticket entry.",
      },
    ],
  };

  const ticketsSummary = [
    {
      id: 1, ticket_key: "TKT-0034", project: "nostromo-hq",
      type: "bugfix", status: "in_progress", title: "Preserve scroll", branch: "fix/TKT-0034",
    },
    {
      id: 2, ticket_key: "TKT-0035", project: "nostromo-hq",
      type: "feature", status: "open", title: "Second ticket", branch: "feat/TKT-0035",
    },
  ];

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/1")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 1,
          ticket_key: "TKT-0034",
          project: "nostromo-hq",
          type: "bugfix",
          status: "in_progress",
          title: "Preserve scroll",
          branch: "fix/TKT-0034",
          description: longDesc,
          context: ticket1Context,
        }),
      };
    }
    if (url.includes("/api/tickets/2")) {
      return { ok: true, status: 200, json: async () => ticket2Detail };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: `2026-12-12T18:${String(pollCounter).padStart(2, "0")}:00Z`,
        git_commit: "3e5a959",
        metrics: {
          status: "ok", source: "host-pulse",
          cpu: null, memory: null, disk: null, cgroup: null,
        },
        workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
        telemetry: { status: "ok", total_runs: 5 + pollCounter, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: { status: "ok", agents: [] },
        crew: { runs: [], max_concurrent_crews: 2 },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok", total: 2, by_status: { open: 1, in_progress: 1 },
          tickets: ticketsSummary,
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossDialogueMode = "all";
  hq.state.bossThreadExpanded[1] = true;
  await hq.selectBossTicket(1, { openMobileDetail: VW <= 767, scrollToDetail: false });
  await flushMicrotasks();

  // Expand ticket description via Show more button
  const descToggle = hq.els.bossTicketDescriptionActions.querySelector("button");
  assert.ok(descToggle, "Expected description Show more button");
  descToggle.click();

  const descFirstChildBefore = hq.els.bossTicketDescription.childNodes[0];
  const threadItemsBefore = hq.els.bossDialogueThread.children.slice();
  assert.strictEqual(threadItemsBefore.length, 6, "Expected all 6 Full Timeline entries");

  // Scroll window + inner containers + anchor text selection inside timeline
  env.setWindowScroll(0, 420);
  hq.els.bossTicketDescription.scrollTop = 115;
  hq.els.bossDialogueThread.scrollTop = 260;
  hq.els.bossTicketList.scrollTop = 140;
  env.setSelectionOn(threadItemsBefore[2]);

  // 1) Poll with identical ticket detail + mutated telemetry timestamp
  pollCounter = 1;
  env.beginPollTracking();
  await hq.refreshDashboard();
  await flushMicrotasks();
  const minYPoll1 = env.endPollTracking();

  const afterPoll1 = {
    windowY: env.windowMock.scrollY,
    minYPoll1,
    descScrollTop: hq.els.bossTicketDescription.scrollTop,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    listScrollTop: hq.els.bossTicketList.scrollTop,
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descFirstChildBefore,
    descZeroDetaches: descFirstChildBefore.detachCount === 0,
    descStillExpanded: !hq.els.bossTicketDescription.classList.contains("md-clamped-desc"),
    threadAllSameNodes:
      hq.els.bossDialogueThread.children.length === threadItemsBefore.length &&
      hq.els.bossDialogueThread.children.every((li, i) => li === threadItemsBefore[i]),
    threadZeroDetaches: threadItemsBefore.every((li) => li.detachCount === 0),
    selectionIntact: env.getSelectionState().intact,
    collapseCount: env.getCollapseCount(),
  };

  // 2) Poll where a new timeline entry arrives -> atomic swap preserves thread scrollTop & windowY
  pollCounter = 2;
  ticket1Context = [
    ...ticket1Context,
    {
      id: 107, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T18:02:00Z", content: "New timeline entry.",
    },
  ];
  env.beginPollTracking();
  await hq.refreshDashboard();
  await flushMicrotasks();
  const minYPoll2 = env.endPollTracking();

  const afterNewEntryPoll = {
    windowY: env.windowMock.scrollY,
    minYPoll2,
    threadCount: hq.els.bossDialogueThread.children.length,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descFirstChildBefore,
    collapseCount: env.getCollapseCount(),
  };

  // 3) Explicit switch to Ticket 2 resets thread & description scrollTop to 0
  await hq.selectBossTicket(2, { openMobileDetail: VW <= 767, scrollToDetail: false });
  await flushMicrotasks();

  process.stdout.write(JSON.stringify({
    afterPoll1,
    afterNewEntryPoll,
    switchedTicketThreadScrollTop: hq.els.bossDialogueThread.scrollTop,
    switchedTicketDescScrollTop: hq.els.bossTicketDescription.scrollTop,
  }));
})();
"""
    )
    res = _run_node_harness(script)

    assert res["afterPoll1"] == {
        "windowY": 420,
        "minYPoll1": 420,
        "descScrollTop": 115,
        "threadScrollTop": 260,
        "listScrollTop": 140,
        "descSameNode": True,
        "descZeroDetaches": True,
        "descStillExpanded": True,
        "threadAllSameNodes": True,
        "threadZeroDetaches": True,
        "selectionIntact": True,
        "collapseCount": 0,
    }
    assert res["afterNewEntryPoll"] == {
        "windowY": 420,
        "minYPoll2": 420,
        "threadCount": 7,
        "threadScrollTop": 260,
        "descSameNode": True,
        "collapseCount": 0,
    }
    assert res["switchedTicketThreadScrollTop"] == 0
    assert res["switchedTicketDescScrollTop"] == 0


def test_boss_crew_log_tail_smart_scroll_and_skip_unchanged() -> None:
    """AC 1 & DES-4: #boss-crew-log-tail skips unchanged writes & only auto-follows within 24px."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  const hq = loadAppJs(env, async () => ({ ok: true, status: 200, json: async () => ({}) }));

  const detail1 = { id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", status: "in_progress" };
  const detail2 = { id: 35, ticket_key: "TKT-0035", project: "nostromo-hq", status: "in_progress" };
  const logEl = hq.els.bossCrewLogTail;

  // Initial render for ticket 34 -> auto-scrolls to bottom
  hq.state.bossCrewLogExpanded["34"] = true;
  logEl.scrollHeight = 1000;
  logEl.clientHeight = 200;
  hq.state.latestCrew = {
    max_concurrent_crews: 2,
    runs: [{
      ticket_id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", crew_id: "Crew 1",
      status: "running", pid: 4242, started_at: "2026-12-12T18:00:00Z",
      log_file: "/tmp/crew1.log", log_tail: "Line 1\nLine 2\n",
    }],
  };
  hq.renderBossCrewControls(detail1);
  const initialScrollTop = logEl.scrollTop;
  const writesAfterInitial = logEl.textContentWriteCount;

  // User scrolls UP to read earlier lines (distance from bottom = 1000 - 120 - 200 = 680 > 24)
  logEl.scrollTop = 120;

  // 1) Poll with identical log tail -> must NOT overwrite textContent or move scrollTop
  hq.renderBossCrewControls(detail1);
  const unchangedWritesDelta = logEl.textContentWriteCount - writesAfterInitial;
  const scrollAfterUnchanged = logEl.scrollTop;

  // 2) Poll with NEW log lines while user is scrolled up -> updates text, stays at scrollTop=120
  hq.state.latestCrew.runs[0].log_tail = "Line 1\nLine 2\nLine 3\n";
  // Simulate real browser: scrollHeight grows when textContent is updated
  let pendingNextScrollHeight = 1200;
  const origDesc = Object.getOwnPropertyDescriptor(logEl, "textContent");
  Object.defineProperty(logEl, "textContent", {
    get() { return origDesc.get.call(this); },
    set(val) {
      origDesc.set.call(this, val);
      if (pendingNextScrollHeight !== null) {
        this.scrollHeight = pendingNextScrollHeight;
        pendingNextScrollHeight = null;
      }
    },
    configurable: true,
  });
  hq.renderBossCrewControls(detail1);
  const scrollAfterUpdateWhileScrolledUp = logEl.scrollTop;

  // 3) User scrolls back within 24px of bottom (1200 - 980 - 200 = 20 <= 24)
  logEl.scrollTop = 980;
  hq.state.latestCrew.runs[0].log_tail = "Line 1\nLine 2\nLine 3\nLine 4\n";
  pendingNextScrollHeight = 1400;
  hq.renderBossCrewControls(detail1);
  const scrollAfterUpdateNearBottom = logEl.scrollTop;

  // 4) Explicit ticket switch -> scrolls to bottom for new ticket even if previously scrolled up
  logEl.scrollTop = 50;
  hq.state.bossCrewLogExpanded["35"] = true;
  hq.state.latestCrew.runs.push({
    ticket_id: 35, ticket_key: "TKT-0035", project: "nostromo-hq", crew_id: "Crew 2",
    status: "running", pid: 4343, started_at: "2026-12-12T18:05:00Z",
    log_file: "/tmp/crew2.log", log_tail: "Ticket 35 line 1\n",
  });
  pendingNextScrollHeight = 900;
  hq.renderBossCrewControls(detail2);
  const scrollAfterTicketSwitch = logEl.scrollTop;

  process.stdout.write(JSON.stringify({
    initialScrollTop,
    unchangedWritesDelta,
    scrollAfterUnchanged,
    scrollAfterUpdateWhileScrolledUp,
    scrollAfterUpdateNearBottom,
    scrollAfterTicketSwitch,
  }));
})();
"""
    )
    res = _run_node_harness(script)

    assert res["initialScrollTop"] == 1000
    assert res["unchangedWritesDelta"] == 0
    assert res["scrollAfterUnchanged"] == 120
    assert res["scrollAfterUpdateWhileScrolledUp"] == 120
    assert res["scrollAfterUpdateNearBottom"] == 1400
    assert res["scrollAfterTicketSwitch"] == 900


def test_refresh_telemetry_only_preserves_window_and_table_scroll() -> None:
    """AC 2: refreshTelemetryOnly() snapshots & restores window.scrollY and .table-scroll."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      status: "ok",
      total_runs: 3,
      filtered_runs: 3,
      available_projects: ["nostromo-hq"],
      available_roles: ["dev"],
      available_crews: ["Crew 1"],
      available_statuses: ["ok"],
      runs: [
        {
          ts: "2026-12-12T18:01:00Z", project: "nostromo-hq",
          role: "dev", crew: "Crew 1", status: "ok", notes: "Run 1",
        },
        {
          ts: "2026-12-12T18:02:00Z", project: "nostromo-hq",
          role: "dev", crew: "Crew 1", status: "ok", notes: "Run 2",
        },
        {
          ts: "2026-12-12T18:03:00Z", project: "nostromo-hq",
          role: "dev", crew: "Crew 1", status: "ok", notes: "Run 3",
        },
      ],
    }),
  }));
  await flushMicrotasks();

  const tableScroll = env.byId.get("panel-tab-overview").querySelector(".table-scroll");
  env.setWindowScroll(0, 380);
  tableScroll.scrollTop = 95;
  tableScroll.scrollLeft = 40;

  env.beginPollTracking();
  await hq.refreshTelemetryOnly();
  const minY = env.endPollTracking();

  process.stdout.write(JSON.stringify({
    windowY: env.windowMock.scrollY,
    minY,
    tableScrollTop: tableScroll.scrollTop,
    tableScrollLeft: tableScroll.scrollLeft,
    replaceChildrenCount: hq.els.telemetryTableBody.replaceChildrenCount,
    collapseCount: env.getCollapseCount(),
  }));
})();
"""
    )
    res = _run_node_harness(script)

    assert res["windowY"] == 380
    assert res["minY"] == 380
    assert res["tableScrollTop"] == 95
    assert res["tableScrollLeft"] == 40
    assert res["replaceChildrenCount"] >= 1
    assert res["collapseCount"] == 0


def test_raw_toggle_chrome_update_and_crew_log_autofollow_across_full_poll() -> None:
    """Verify Rendered/Raw toggle, chrome-only updates, and full-poll log autofollow."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollNum = 0;
  let extraProjectVisible = false;
  let logTailText = "Booting Crew 1...\nRunning tests...\n";

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/34")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 34,
          ticket_key: "TKT-0034",
          project: "nostromo-hq",
          type: "bugfix",
          status: "in_progress",
          title: "Scroll stability",
          description: "Short description",
          context: [],
        }),
      };
    }
    const artifacts = [
      {
        project: "nostromo-hq",
        relative_path: ".agent-board/QA_REPORT.md",
        updated_at: "2026-12-12T18:00:00Z",
        line_count: 10,
        size_bytes: 320,
        truncated: false,
        error: null,
        related_files: extraProjectVisible ? ["screenshots/qa.png"] : [],
        preview: "# QA Report\n\nStable markdown content.",
      },
    ];
    if (extraProjectVisible) {
      artifacts.push({
        project: "nostromo-tickets",
        relative_path: ".agent-board/QA_REPORT.md",
        updated_at: "2026-12-12T18:00:00Z",
        line_count: 5,
        size_bytes: 120,
        truncated: false,
        error: null,
        related_files: [],
        preview: "# Other project",
      });
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: `2026-12-12T18:0${pollNum}:00Z`,
        git_commit: "3e5a959",
        metrics: {
          status: "ok", source: "host-pulse",
          cpu: null, memory: null, disk: null, cgroup: null,
        },
        workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
        telemetry: { status: "ok", total_runs: 1, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: {
          status: "ok",
          agents: [{
            role: "qa",
            label: "QA",
            description: "QA role",
            artifact_filename: "QA_REPORT.md",
            total_runs: 1 + pollNum,
            ok_count: 1 + pollNum,
            pass_count: 0,
            fail_count: 0,
            success_rate_percent: 100.0,
            latest_status: "pass",
            latest_run: null,
            runs: [],
            is_running: false,
            active_processes: [],
            active_containers: [],
            active_crews: [],
            artifacts,
          }],
        },
        crew: {
          max_concurrent_crews: 2,
          runs: [{
            ticket_id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", crew_id: "Crew 1",
            status: "running", pid: 4242, started_at: "2026-12-12T18:00:00Z",
            log_file: "/tmp/crew1.log", log_tail: logTailText,
          }],
        },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok",
          total: 1,
          by_status: { in_progress: 1 },
          tickets: [{
            id: 34, ticket_key: "TKT-0034", project: "nostromo-hq",
            type: "bugfix", status: "in_progress", title: "Scroll stability",
          }],
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("qa", { updateHash: false });
  const qaPreviewInitial = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  qaPreviewInitial.scrollTop = 210;

  // 1) Sibling chrome changes (2nd project + screenshot added) while preview fingerprint matches:
  //    live .artifact-preview MUST stay mounted in place (zero detaches, scrollTop preserved).
  pollNum = 1;
  extraProjectVisible = true;
  await hq.refreshDashboard();
  const qaPreviewAfterChromeUpdate = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const chromeUpdateResult = {
    sameNode: qaPreviewAfterChromeUpdate === qaPreviewInitial,
    detachCount: qaPreviewInitial.detachCount,
    scrollTop: qaPreviewInitial.scrollTop,
    projectPillsCount: hq.els.agentContainers.qa.querySelectorAll(".artifact-project-btn").length,
  };

  // 2) Toggle to Raw mode and run another poll -> Raw preview stays mounted in place
  const rawBtn = hq.els.agentContainers.qa.querySelector(".artifact-mode-btn[data-preview-mode]");
  const modeBtns = hq.els.agentContainers.qa.querySelectorAll(".artifact-mode-btn");
  const actualRawBtn = modeBtns.find((b) => b.getAttribute("data-preview-mode") === "raw");
  assert.ok(actualRawBtn && rawBtn, "Expected mode buttons");
  actualRawBtn.click();
  const rawPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  assert.strictEqual(rawPreview.getAttribute("data-preview-mode"), "raw");
  rawPreview.scrollTop = 145;
  pollNum = 2;
  await hq.refreshDashboard();
  const rawPreviewAfterPoll = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const rawModeResult = {
    sameNode: rawPreviewAfterPoll === rawPreview,
    detachCount: rawPreview.detachCount,
    scrollTop: rawPreview.scrollTop,
    mode: rawPreviewAfterPoll.getAttribute("data-preview-mode"),
  };

  // 3) Full refreshDashboard() poll when pinned within 24px of #boss-crew-log-tail bottom:
  //    restoreScrollPositions MUST NOT undo auto-follow!
  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossCrewLogExpanded["34"] = true;
  await hq.selectBossTicket(34, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();

  const logEl = hq.els.bossCrewLogTail;
  logEl.scrollHeight = 1000;
  logEl.clientHeight = 200;
  logEl.scrollTop = 790; // 10px from bottom (<= 24)
  let nextScrollH = 1350;
  const origDesc = Object.getOwnPropertyDescriptor(logEl, "textContent");
  Object.defineProperty(logEl, "textContent", {
    get() { return origDesc.get.call(this); },
    set(val) {
      origDesc.set.call(this, val);
      if (nextScrollH !== null) {
        this.scrollHeight = nextScrollH;
        nextScrollH = null;
      }
    },
    configurable: true,
  });
  pollNum = 3;
  logTailText += "All 568 tests passed!\n";
  await hq.refreshDashboard();
  await flushMicrotasks();

  process.stdout.write(JSON.stringify({
    chromeUpdateResult,
    rawModeResult,
    crewLogAutoFollowedScrollTop: logEl.scrollTop,
  }));
})();
"""
    )
    res = _run_node_harness(script)

    assert res["chromeUpdateResult"] == {
        "sameNode": True,
        "detachCount": 0,
        "scrollTop": 210,
        "projectPillsCount": 2,
    }
    assert res["rawModeResult"] == {
        "sameNode": True,
        "detachCount": 0,
        "scrollTop": 145,
        "mode": "raw",
    }
    assert res["crewLogAutoFollowedScrollTop"] == 1350


def test_design_system_hygiene_and_automatic_cache_busting(tmp_path: Path) -> None:
    """AC 3: Zero innerHTML, zero native title attributes, automatic ?v=<hash> + no-cache intact."""
    js = APP_JS_PATH.read_text(encoding="utf-8")
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")

    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert re.search(r"\btitle\s*=", html) is None

    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert re.search(r"/static/app\.js\?v=[0-9a-f]{8,}", root_resp.text) is not None

    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert "no-cache" in js_resp.headers.get("cache-control", "").lower()


def test_godel_crew_log_exact_24px_boundary_and_scroll_top_zero_paradox() -> None:
    """GÖDEL Probe: exact 24px vs 25px threshold & scrollTop===0 top-of-log paradox across polls."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollNum = 0;
  let logTailText = "Line 1\nLine 2\n";

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/34")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 34, ticket_key: "TKT-0034", project: "nostromo-hq",
          type: "bugfix", status: "in_progress", title: "Log boundary probe",
          description: "Desc", context: [],
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: `2026-12-12T18:0${pollNum}:00Z`,
        git_commit: "3e5a959",
        metrics: {
          status: "ok", source: "host-pulse",
          cpu: null, memory: null, disk: null, cgroup: null,
        },
        workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
        telemetry: { status: "ok", total_runs: 1 + pollNum, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: { status: "ok", agents: [] },
        crew: {
          max_concurrent_crews: 2,
          runs: [{
            ticket_id: 34, ticket_key: "TKT-0034", project: "nostromo-hq", crew_id: "Crew 1",
            status: "running", pid: 4242, started_at: "2026-12-12T18:00:00Z",
            log_file: "/tmp/crew1.log", log_tail: logTailText,
          }],
        },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok", total: 1, by_status: { in_progress: 1 },
          tickets: [{
            id: 34, ticket_key: "TKT-0034", project: "nostromo-hq",
            type: "bugfix", status: "in_progress", title: "Log boundary probe",
          }],
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossCrewLogExpanded["34"] = true;
  const logEl = hq.els.bossCrewLogTail;
  logEl.scrollHeight = 1000;
  logEl.clientHeight = 200;
  await hq.selectBossTicket(34, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();

  let pendingHeight = null;
  const origDesc = Object.getOwnPropertyDescriptor(logEl, "textContent");
  Object.defineProperty(logEl, "textContent", {
    get() { return origDesc.get.call(this); },
    set(val) {
      origDesc.set.call(this, val);
      if (pendingHeight !== null) {
        this.scrollHeight = pendingHeight;
        pendingHeight = null;
      }
    },
    configurable: true,
  });

  // 1) Boundary: distance === 25 (1000 - 775 - 200 = 25 > 24) -> MUST NOT auto-follow
  logEl.scrollTop = 775;
  pollNum = 1;
  logTailText += "Line 3 (at 25px)\n";
  pendingHeight = 1150;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const scrollAt25px = logEl.scrollTop;

  // 2) Boundary: distance === 24 (1150 - 926 - 200 = 24 <= 24) -> MUST auto-follow to 1300
  logEl.scrollTop = 926;
  pollNum = 2;
  logTailText += "Line 4 (at 24px)\n";
  pendingHeight = 1300;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const scrollAt24px = logEl.scrollTop;

  // 3) Paradox: user scrolls ALL THE WAY to top (scrollTop === 0, distance === 1100 > 24)
  //    snapshotScrollPositions omits scrollTop===0; poll with new lines MUST keep scrollTop===0!
  logEl.scrollTop = 0;
  pollNum = 3;
  logTailText += "Line 5 (at top=0)\n";
  pendingHeight = 1450;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const scrollAtZero = logEl.scrollTop;

  process.stdout.write(JSON.stringify({ scrollAt25px, scrollAt24px, scrollAtZero }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res == {"scrollAt25px": 775, "scrollAt24px": 1300, "scrollAtZero": 0}


def test_godel_agent_error_empty_recovery_and_stale_header_raw_toggle() -> None:
    """GÖDEL Probe: reused Raw toggle reads fresh v2; error/empty recovery & same-pill click."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let phase = "v1";

  function makeArtifacts() {
    if (phase === "empty") return [];
    if (phase === "error") {
      return [{
        project: "nostromo-hq", relative_path: ".agent-board/QA_REPORT.md",
        updated_at: "2026-12-12T18:03:00Z", line_count: 0, size_bytes: 0,
        truncated: false, error: "Permission denied reading QA_REPORT.md",
        related_files: [], preview: "",
      }];
    }
    const body =
      phase === "v1" ? "# QA v1\n\nInitial version." : "# QA v2\n\nUpdated live version.";
    const updated = phase === "v1" ? "2026-12-12T18:00:00Z" : "2026-12-12T18:02:00Z";
    return [
      {
        project: "nostromo-hq", relative_path: ".agent-board/QA_REPORT.md",
        updated_at: updated, line_count: 3, size_bytes: body.length,
        truncated: false, error: null, related_files: [], preview: body,
      },
      {
        // Identical body & timestamp under a DIFFERENT project -> must still reset scrollTop!
        project: "nostromo-clone", relative_path: ".agent-board/QA_REPORT.md",
        updated_at: updated, line_count: 3, size_bytes: body.length,
        truncated: false, error: null, related_files: [], preview: body,
      },
    ];
  }

  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      generated_at: "2026-12-12T18:00:00Z",
      git_commit: "3e5a959",
      metrics: {
        status: "ok", source: "host-pulse",
        cpu: null, memory: null, disk: null, cgroup: null,
      },
      workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
      telemetry: { status: "ok", total_runs: 1, filtered_runs: 0, runs: [] },
      workloads: {
        status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
        podman_count: 0, processes: [], containers: [],
      },
      containers: { available: true, running_count: 0, total_count: 0, containers: [] },
      agents: {
        status: "ok",
        agents: [{
          role: "qa", label: "QA", description: "QA role", artifact_filename: "QA_REPORT.md",
          total_runs: 1, ok_count: 1, pass_count: 1, fail_count: 0,
          success_rate_percent: 100.0, latest_status: "pass", latest_run: null, runs: [],
          is_running: false, active_processes: [], active_containers: [], active_crews: [],
          artifacts: makeArtifacts(),
        }],
      },
      crew: { runs: [], max_concurrent_crews: 2 },
      autopilot: { enabled: false, paused: false, sweep_running: false },
      tickets: { status: "ok", total: 0, by_status: {}, tickets: [] },
    }),
  }));
  await flushMicrotasks();

  hq.setActiveTab("qa", { updateHash: false });
  const rawBtnBefore = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-mode-btn")
    .find((b) => b.getAttribute("data-preview-mode") === "raw");
  assert.ok(rawBtnBefore, "Expected initial Raw button");

  // 1) Content changes v1 -> v2 (header fingerprint unchanged -> rawBtnBefore reused!).
  //    Clicking reused rawBtnBefore MUST display v2, NOT stale closed-over v1!
  phase = "v2";
  await hq.refreshDashboard();
  const rawBtnAfterV2 = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-mode-btn")
    .find((b) => b.getAttribute("data-preview-mode") === "raw");
  const headerReused = rawBtnAfterV2 === rawBtnBefore;
  rawBtnAfterV2.click();
  const rawPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const rawShowsFreshV2 = rawPreview.textContent.includes("Updated live version.");
  rawPreview.scrollTop = 190;

  // Clicking the ALREADY-SELECTED project pill must NOT reset scrollTop or detach preview
  const samePill = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-project-btn")
    .find((b) => b.textContent === "nostromo-hq");
  samePill.click();
  const samePillPreservedScroll = rawPreview.scrollTop;
  const samePillZeroDetaches = rawPreview.detachCount === 0;

  // Clicking a DIFFERENT project pill with IDENTICAL body MUST reset scrollTop to 0
  const clonePill = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-project-btn")
    .find((b) => b.textContent === "nostromo-clone");
  clonePill.click();
  const clonePreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const diffProjectIdenticalBodyScroll = clonePreview.scrollTop;

  // Switch back to nostromo-hq in rendered mode
  const renderedBtn = hq.els.agentContainers.qa
    .querySelectorAll(".artifact-mode-btn")
    .find((b) => b.getAttribute("data-preview-mode") === "rendered");
  renderedBtn.click();
  hq.els.agentContainers.qa
    .querySelectorAll(".artifact-project-btn")
    .find((b) => b.textContent === "nostromo-hq")
    .click();

  // 2) State transitions: ok -> error -> empty -> ok recovery
  phase = "error";
  await hq.refreshDashboard();
  const errorBannerPresent = Boolean(hq.els.agentContainers.qa.querySelector(".alert-danger"));
  const modeToggleHiddenOnError =
    hq.els.agentContainers.qa.querySelectorAll(".artifact-mode-btn").length === 0;

  phase = "empty";
  await hq.refreshDashboard();
  const emptyStatePresent = Boolean(
    hq.els.agentContainers.qa
      .querySelector(".agent-artifact-panel")
      .querySelector(".empty-state")
  );

  phase = "v2";
  await hq.refreshDashboard();
  const recoveredPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  const modeToggleRestored =
    hq.els.agentContainers.qa.querySelectorAll(".artifact-mode-btn").length === 2;
  recoveredPreview.scrollTop = 240;
  await hq.refreshDashboard();
  const recoveredAfterPoll = hq.els.agentContainers.qa.querySelector(".artifact-preview");

  process.stdout.write(JSON.stringify({
    headerReused,
    rawShowsFreshV2,
    samePillPreservedScroll,
    samePillZeroDetaches,
    diffProjectIdenticalBodyScroll,
    errorBannerPresent,
    modeToggleHiddenOnError,
    emptyStatePresent,
    modeToggleRestored,
    recoveredSameNode: recoveredAfterPoll === recoveredPreview,
    recoveredZeroDetaches: recoveredPreview.detachCount === 0,
    recoveredScrollTop: recoveredPreview.scrollTop,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res == {
        "headerReused": True,
        "rawShowsFreshV2": True,
        "samePillPreservedScroll": 190,
        "samePillZeroDetaches": True,
        "diffProjectIdenticalBodyScroll": 0,
        "errorBannerPresent": True,
        "modeToggleHiddenOnError": True,
        "emptyStatePresent": True,
        "modeToggleRestored": True,
        "recoveredSameNode": True,
        "recoveredZeroDetaches": True,
        "recoveredScrollTop": 240,
    }


def test_godel_agent_run_history_subview_and_screenshots_disclosure_stability() -> None:
    """GÖDEL Probe: Run History subview table scroll & Screenshots disclosure chrome updates."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let pollNum = 0;

  const hq = loadAppJs(env, async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      generated_at: `2026-12-12T18:0${pollNum}:00Z`,
      git_commit: "3e5a959",
      metrics: {
        status: "ok", source: "host-pulse",
        cpu: null, memory: null, disk: null, cgroup: null,
      },
      workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
      telemetry: { status: "ok", total_runs: 2 + pollNum, filtered_runs: 0, runs: [] },
      workloads: {
        status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
        podman_count: 0, processes: [], containers: [],
      },
      containers: { available: true, running_count: 0, total_count: 0, containers: [] },
      agents: {
        status: "ok",
        agents: [{
          role: "qa", label: "QA", description: "QA role", artifact_filename: "QA_REPORT.md",
          total_runs: 2 + pollNum, ok_count: 2 + pollNum, pass_count: 2, fail_count: 0,
          success_rate_percent: 100.0, latest_status: "pass",
          latest_run: {
            ts: `2026-12-12T18:0${pollNum}:00Z`, project: "nostromo-hq",
            role: "qa", crew: "Crew 1", status: "pass", notes: `Run ${pollNum}`,
          },
          runs: [
            {
              ts: `2026-12-12T18:0${pollNum}:00Z`, project: "nostromo-hq",
              role: "qa", crew: "Crew 1", status: "pass", notes: `Run ${pollNum}`,
            },
          ],
          is_running: false, active_processes: [], active_containers: [], active_crews: [],
          artifacts: [{
            project: "nostromo-hq", relative_path: ".agent-board/QA_REPORT.md",
            updated_at: "2026-12-12T18:00:00Z", line_count: 20, size_bytes: 500,
            truncated: false, error: null,
            related_files: ["screenshots/desktop.png", "screenshots/mobile.png"],
            preview: "# QA Report\n\nStable body text for selection anchor.",
          }],
        }],
      },
      crew: { runs: [], max_concurrent_crews: 2 },
      autopilot: { enabled: false, paused: false, sweep_running: false },
      tickets: { status: "ok", total: 0, by_status: {}, tickets: [] },
    }),
  }));
  await flushMicrotasks();

  hq.setActiveTab("qa", { updateHash: false });
  const qaPreview = hq.els.agentContainers.qa.querySelector(".artifact-preview");
  qaPreview.scrollTop = 260;
  env.setSelectionOn(qaPreview.childNodes[0]);

  // 1) User toggles Screenshots <details> open -> chrome fingerprint updates on next poll
  //    while live .artifact-preview MUST stay strictly mounted with intact selection & scrollTop.
  const shotDetails = hq.els.agentContainers.qa.querySelector(".artifact-screenshots-disclosure");
  assert.ok(shotDetails, "Expected screenshots disclosure");
  shotDetails.open = true;
  shotDetails.dispatchEvent("toggle");

  pollNum = 1;
  await hq.refreshDashboard();
  const shotDetailsAfter = hq.els.agentContainers.qa.querySelector(
    ".artifact-screenshots-disclosure"
  );
  const afterShotPoll = {
    samePreviewNode: hq.els.agentContainers.qa.querySelector(".artifact-preview") === qaPreview,
    zeroDetaches: qaPreview.detachCount === 0,
    scrollTop: qaPreview.scrollTop,
    selectionIntact: env.getSelectionState().intact,
    screenshotsStillOpen: Boolean(shotDetailsAfter && shotDetailsAfter.open),
  };

  // 2) Switch to Run History subview, scroll table & window, run poll -> preserve scroll
  const historyBtn = hq.els.agentContainers.qa
    .querySelectorAll(".agent-view-switch-btn")
    .find((b) => b.getAttribute("data-agent-view") === "history");
  historyBtn.click();
  const tableScroll = hq.els.agentContainers.qa
    .querySelector(".agent-activity-panel")
    .querySelector(".table-scroll");
  tableScroll.scrollLeft = 180;
  tableScroll.scrollTop = 90;
  env.setWindowScroll(0, 340);

  pollNum = 2;
  await hq.refreshDashboard();
  const tableScrollAfter = hq.els.agentContainers.qa
    .querySelector(".agent-activity-panel")
    .querySelector(".table-scroll");
  const afterHistoryPoll = {
    stillHistoryView: hq.state.agentActiveView.qa === "history",
    windowY: env.windowMock.scrollY,
    tableScrollLeft: tableScrollAfter.scrollLeft,
    tableScrollTop: tableScrollAfter.scrollTop,
    previewStillSameNode:
      hq.els.agentContainers.qa.querySelector(".artifact-preview") === qaPreview,
    previewStillZeroDetaches: qaPreview.detachCount === 0,
  };

  process.stdout.write(JSON.stringify({ afterShotPoll, afterHistoryPoll }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterShotPoll"] == {
        "samePreviewNode": True,
        "zeroDetaches": True,
        "scrollTop": 260,
        "selectionIntact": True,
        "screenshotsStillOpen": True,
    }
    assert res["afterHistoryPoll"] == {
        "stillHistoryView": True,
        "windowY": 340,
        "tableScrollLeft": 180,
        "tableScrollTop": 90,
        "previewStillSameNode": True,
        "previewStillZeroDetaches": True,
    }


def test_godel_boss_transient_fetch_error_stale_race_and_falsy_id_zero() -> None:
    """GÖDEL Probe: HTTP 500 poll error, stale async ticket race, and falsy id:0 / null."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _SIMULATED_BROWSER_PREAMBLE
        + r"""
(async () => {
  const env = createBrowserEnv({ viewportWidth: 1440, viewportHeight: 900 });
  let failTicket1 = false;
  let holdTicket1Resolve = null;

  const ticket1Detail = {
    id: 1, ticket_key: "TKT-0034", project: "nostromo-hq",
    type: "bugfix", status: "in_progress", title: "Edge case ticket",
    description: "Unicode 🚀 café & NUL \u0000 safe description.",
    context: [
      {
        id: 0, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:00:00Z", content: null,
      },
      {
        id: 1, role: "user", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:01:00Z", content: "Emoji 🎉 & NUL \u0000 safe entry.",
      },
    ],
  };
  const ticket2Detail = {
    id: 2, ticket_key: "TKT-0035", project: "nostromo-hq",
    type: "feature", status: "open", title: "Ticket 2 target",
    description: "Second ticket body.",
    context: [
      {
        id: 20, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T17:10:00Z", content: "Ticket 2 live entry.",
      },
    ],
  };

  const hq = loadAppJs(env, async (url) => {
    if (url.includes("/api/tickets/1")) {
      if (failTicket1) {
        return { ok: false, status: 500, json: async () => ({ detail: "transient" }) };
      }
      if (holdTicket1Resolve === "ARM") {
        return await new Promise((resolve) => {
          holdTicket1Resolve = () =>
            resolve({ ok: true, status: 200, json: async () => ticket1Detail });
        });
      }
      return { ok: true, status: 200, json: async () => ticket1Detail };
    }
    if (url.includes("/api/tickets/2")) {
      return { ok: true, status: 200, json: async () => ticket2Detail };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: "2026-12-12T18:00:00Z",
        git_commit: "3e5a959",
        metrics: {
          status: "ok", source: "host-pulse",
          cpu: null, memory: null, disk: null, cgroup: null,
        },
        workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
        telemetry: { status: "ok", total_runs: 1, filtered_runs: 0, runs: [] },
        workloads: {
          status: "ok", user: "agent", pytest_count: 0, chromium_count: 0,
          podman_count: 0, processes: [], containers: [],
        },
        containers: { available: true, running_count: 0, total_count: 0, containers: [] },
        agents: { status: "ok", agents: [] },
        crew: { runs: [], max_concurrent_crews: 2 },
        autopilot: { enabled: false, paused: false, sweep_running: false },
        tickets: {
          status: "ok", total: 2, by_status: { in_progress: 1, open: 1 },
          tickets: [
            {
              id: 1, ticket_key: "TKT-0034", project: "nostromo-hq",
              type: "bugfix", status: "in_progress", title: "Edge case ticket",
            },
            {
              id: 2, ticket_key: "TKT-0035", project: "nostromo-hq",
              type: "feature", status: "open", title: "Ticket 2 target",
            },
          ],
        },
      }),
    };
  });
  await flushMicrotasks();

  hq.setActiveTab("boss", { updateHash: false });
  hq.state.bossDialogueMode = "all";
  await hq.selectBossTicket(1, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();

  const descNodeBefore = hq.els.bossTicketDescription.childNodes[0];
  const threadItemsBefore = hq.els.bossDialogueThread.children.slice();
  env.setWindowScroll(0, 390);
  hq.els.bossDialogueThread.scrollTop = 210;
  env.setSelectionOn(threadItemsBefore[1]);

  // 1) Identical poll with falsy id:0, null content, Unicode & NUL -> zero teardown!
  await hq.refreshDashboard();
  await flushMicrotasks();
  const afterEdgePoll = {
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descNodeBefore,
    threadSameNodes: threadItemsBefore.every(
      (n, idx) => hq.els.bossDialogueThread.children[idx] === n && n.detachCount === 0
    ),
    windowY: env.windowMock.scrollY,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    selectionIntact: env.getSelectionState().intact,
  };

  // 2) Transient HTTP 500 on /api/tickets/1 during poll -> MUST NOT collapse DOM or scroll!
  failTicket1 = true;
  await hq.refreshDashboard();
  await flushMicrotasks();
  const afterHttp500 = {
    descSameNode: hq.els.bossTicketDescription.childNodes[0] === descNodeBefore,
    threadSameNodes: threadItemsBefore.every(
      (n, idx) => hq.els.bossDialogueThread.children[idx] === n && n.detachCount === 0
    ),
    windowY: env.windowMock.scrollY,
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    selectionIntact: env.getSelectionState().intact,
    errorShown: !hq.els.bossDialogueError.classList.contains("hidden"),
  };

  // 3) Out-of-order stale /api/tickets/1 response after switching to Ticket 2 -> ignored!
  failTicket1 = false;
  holdTicket1Resolve = "ARM";
  const stalePromise = hq.selectBossTicket(1, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();
  // Now user switches to Ticket 2 while Ticket 1 poll is still in flight
  await hq.selectBossTicket(2, { openMobileDetail: false, scrollToDetail: false });
  await flushMicrotasks();
  assert.strictEqual(typeof holdTicket1Resolve, "function", "Expected held Ticket 1 fetch");
  holdTicket1Resolve();
  await stalePromise;
  await flushMicrotasks();

  const afterStaleRace = {
    selectedId: hq.state.selectedBossTicketId,
    renderedTicketId: hq.els.bossDialogueThread.getAttribute("data-rendered-ticket-id"),
    threadScrollTop: hq.els.bossDialogueThread.scrollTop,
    title: hq.els.bossTicketTitle.textContent,
  };

  process.stdout.write(JSON.stringify({ afterEdgePoll, afterHttp500, afterStaleRace }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterEdgePoll"] == {
        "descSameNode": True,
        "threadSameNodes": True,
        "windowY": 390,
        "threadScrollTop": 210,
        "selectionIntact": True,
    }
    assert res["afterHttp500"] == {
        "descSameNode": True,
        "threadSameNodes": True,
        "windowY": 390,
        "threadScrollTop": 210,
        "selectionIntact": True,
        "errorShown": True,
    }
    assert res["afterStaleRace"] == {
        "selectedId": 2,
        "renderedTicketId": "2",
        "threadScrollTop": 0,
        "title": "Ticket 2 target",
    }
