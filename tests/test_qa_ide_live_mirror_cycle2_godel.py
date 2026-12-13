"""QA Cycle 2 GÖDEL Check adversarial regression tests for TKT-0113."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests._static_bundle import materialized_app_js_path


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


_NODE_CYCLE2_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const scenario = process.argv[3];
const code = fs.readFileSync(appJsPath, "utf8");

const byId = Object.create(null);
const fetchLog = [];
const activeIntervals = new Map();
let nextIntervalId = 1;

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set); },
  };
}

function isHiddenInAncestors(node) {
  let curr = node;
  while (curr) {
    if (curr.classList && curr.classList.contains("hidden")) return true;
    curr = curr.parentElement;
  }
  return false;
}

function collectNodes(root, predicate, out = []) {
  if (!root || !Array.isArray(root.childNodes)) return out;
  for (const child of root.childNodes) {
    if (predicate(child)) out.push(child);
    collectNodes(child, predicate, out);
  }
  return out;
}

function makeNode(tag, id = "", classes = []) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    value: "",
    disabled: false,
    _scrollTop: 0,
    _visibleScrollHeight: 2400,
    _visibleClientHeight: 500,
    style: {},
    dataset: {},
    parentElement: null,
    parentNode: null,
    classList: makeClassList(classes),
    children,
    childNodes: children,
    get scrollHeight() {
      return isHiddenInAncestors(node) ? 0 : node._visibleScrollHeight;
    },
    set scrollHeight(v) { node._visibleScrollHeight = v; },
    get clientHeight() {
      return isHiddenInAncestors(node) ? 0 : node._visibleClientHeight;
    },
    set clientHeight(v) { node._visibleClientHeight = v; },
    get scrollTop() { return node._scrollTop; },
    set scrollTop(v) {
      const maxTop = Math.max(0, node.scrollHeight - node.clientHeight);
      node._scrollTop = Math.max(0, Math.min(Number(v) || 0, maxTop));
    },
    get className() { return node.classList.toArray().join(" "); },
    set className(v) {
      node.classList = makeClassList(String(v || "").split(/\s+/).filter(Boolean));
    },
    get textContent() {
      if (node._text !== undefined) return node._text;
      return children.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      children.length = 0;
      node._text = String(v === null || v === undefined ? "" : v);
    },
    get firstChild() { return children[0] || null; },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const sub of [...child.childNodes]) node.appendChild(sub);
        child.childNodes.length = 0;
        return child;
      }
      if (node._text !== undefined) delete node._text;
      child.parentNode = node;
      child.parentElement = node;
      children.push(child);
      if (child.id) byId[child.id] = child;
      return child;
    },
    removeChild(child) {
      const idx = children.indexOf(child);
      if (idx >= 0) {
        children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") { node.id = String(v); byId[node.id] = node; }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(event) {
      const e = Object.assign({
        target: node,
        currentTarget: node,
        preventDefault() {},
        stopPropagation() {},
      }, event || {});
      for (const fn of listeners.get(e.type) || []) fn(e);
    },
    focus() { documentMock.activeElement = node; },
    click() { node.dispatchEvent({ type: "click" }); },
    scrollTo(opts) { if (opts && typeof opts.top === "number") node.scrollTop = opts.top; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  if (id) byId[id] = node;
  return node;
}

const domIds = [
  ["div", "overall-health-badge"], ["time", "last-updated"], ["div", "live-refresh-pill"],
  ["button", "live-refresh-toggle"], ["span", "live-refresh-label"], ["select", "refresh-interval"],
  ["button", "refresh-btn"], ["div", "global-error-banner"],
  ["select", "filter-project"], ["select", "filter-role"], ["select", "filter-crew"],
  ["select", "filter-status"], ["button", "filter-reset-btn"], ["tbody", "telemetry-table-body"],
  ["div", "panel-tab-overview"], ["section", "panel-tab-boss"],
  ["section", "panel-tab-ui-designer"], ["section", "panel-tab-dev"],
  ["section", "panel-tab-qa"], ["section", "panel-tab-ui-grader"],
  ["div", "boss-agent-core"], ["div", "nostromo-tooltip", ["hidden"]],
  ["button", "uber-agent-toggle-btn"], ["span", "uber-agent-trigger-dot", ["hidden"]],
  ["aside", "uber-agent-drawer", ["uber-drawer", "hidden"]],
  ["span", "uber-agent-chat-title", ["hidden"]],
  ["button", "uber-agent-new-chat-btn"], ["button", "uber-agent-close-btn"],
  ["div", "uber-agent-reset-confirm", ["hidden"]], ["button", "uber-agent-reset-confirm-btn"],
  ["button", "uber-agent-reset-cancel-btn"],
  ["div", "uber-chat-thread-wrap"], ["div", "uber-agent-thread"],
  ["button", "uber-agent-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-agent-error", ["hidden"]],
  ["span", "uber-agent-error-text"], ["button", "uber-agent-error-dismiss"],
  ["div", "uber-composer-dock"], ["form", "uber-agent-composer-form"],
  ["input", "uber-agent-file-input"], ["div", "uber-agent-attachments-preview", ["hidden"]],
  ["textarea", "uber-agent-input"], ["button", "uber-agent-attach-btn"],
  ["button", "uber-agent-context-btn"], ["span", "uber-agent-context-label"],
  ["button", "uber-agent-submit-btn"], ["span", "uber-agent-submit-icon"],
  ["div", "uber-agent-lightbox", ["hidden"]], ["button", "uber-agent-lightbox-close"],
  ["img", "uber-agent-lightbox-img"],
  ["div", "uber-mode-switcher"], ["button", "uber-mode-tab-chat", ["is-active"]],
  ["button", "uber-mode-tab-ide"], ["span", "uber-ide-live-dot", ["hidden"]],
  ["div", "uber-ide-pane", ["hidden"]], ["div", "uber-ide-session-bar"],
  ["span", "uber-ide-session-title"], ["select", "uber-ide-session-select", ["hidden"]],
  ["span", "uber-ide-status-meta"], ["div", "uber-ide-activity-bar", ["hidden"]],
  ["span", "uber-ide-activity-text"], ["div", "uber-ide-thread"],
  ["button", "uber-ide-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-ide-action-dock", ["hidden"]], ["button", "uber-ide-handoff-btn"],
];
for (const [tag, id, cls] of domIds) makeNode(tag, id, cls || []);
byId["uber-agent-drawer"].appendChild(byId["uber-ide-pane"]);
byId["uber-ide-pane"].appendChild(byId["uber-ide-thread"]);

const documentMock = {
  body: makeNode("body"),
  documentElement: makeNode("html"),
  activeElement: null,
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(t) { return { nodeType: 3, textContent: String(t) }; },
  createDocumentFragment() {
    const childNodes = [];
    return { nodeType: 11, childNodes, appendChild(c) { childNodes.push(c); return c; } };
  },
  addEventListener() {},
};

const sessionsList = [
  {
    conversation_id: "session-A",
    snippet: "Session A",
    updated_at: "2026-12-13T19:00:00Z",
    status: "idle",
  },
  {
    conversation_id: "session-B",
    snippet: "Session B",
    updated_at: "2026-12-13T18:55:00Z",
    status: "idle",
  },
  {
    conversation_id: "session-C",
    snippet: "Session C",
    updated_at: "2026-12-13T18:50:00Z",
    status: "idle",
  },
];

let sessionAMsgCount = 10;
const heldResolvers = new Map();
let holdForConvId = null;

function makePayload(cid) {
  if (cid === "session-A") {
    return {
      available: true,
      status: "running",
      conversation_id: "session-A",
      session_title: "Session A",
      updated_at: "2026-12-13T19:00:00Z",
      activity_ticker: "Running tests…",
      messages: Array.from({ length: sessionAMsgCount }, (_, idx) => ({
        id: `a-${idx}`,
        role: idx % 2 === 0 ? "user" : "assistant",
        content: `Session A message ${idx}`,
        timestamp: "2026-12-13T19:00:00Z",
        steps: [],
      })),
      available_sessions: sessionsList,
    };
  }
  return {
    available: true,
    status: "idle",
    conversation_id: cid,
    session_title: cid,
    updated_at: "2026-12-13T18:55:00Z",
    activity_ticker: null,
    messages: [
      {
        id: `${cid}-0`,
        role: "user",
        content: `${cid} unique prompt`,
        timestamp: "2026-12-13T18:55:00Z",
        steps: [],
      },
    ],
    available_sessions: sessionsList,
  };
}

let mockUberState = { status: "idle", messages: [] };

const setIntervalMock = (fn, ms) => {
  const id = nextIntervalId++;
  activeIntervals.set(id, { fn, ms });
  return id;
};
const clearIntervalMock = (id) => { activeIntervals.delete(id); };

const sandbox = {
  console,
  document: documentMock,
  window: {
    innerWidth: 390,
    innerHeight: 844,
    scrollY: 0,
    location: { hash: "", pathname: "/", search: "", hostname: "localhost", protocol: "http:" },
    history: { state: null, pushState() {}, replaceState() {}, back() {} },
    addEventListener() {},
    scrollTo() {},
    matchMedia: () => ({ matches: false }),
    setTimeout, clearTimeout,
    setInterval: setIntervalMock,
    clearInterval: clearIntervalMock,
  },
  localStorage: { getItem: () => null, setItem() {} },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async (url, opts = {}) => {
    fetchLog.push({ url, method: opts.method || "GET", body: opts.body || null });
    if (url.startsWith("/api/uber-agent/ide-live")) {
      const qs = url.includes("?") ? url.split("?")[1] : "";
      const params = new URLSearchParams(qs);
      const cid = params.get("conversation_id") || "session-A";
      const data = makePayload(cid);
      if (holdForConvId === cid) {
        holdForConvId = null;
        await new Promise((resolve) => { heldResolvers.set(cid, resolve); });
      }
      return { ok: true, status: 200, json: async () => data };
    }
    if (url === "/api/uber-agent/handoff-from-ide") {
      return { ok: true, status: 200, json: async () => mockUberState };
    }
    if (url === "/api/uber-agent/state") {
      return { ok: true, status: 200, json: async () => mockUberState };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math, JSON,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
  setInterval: setIntervalMock,
  clearInterval: clearIntervalMock,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

async function flush() {
  for (let i = 0; i < 16; i += 1) await Promise.resolve();
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();

  if (scenario === "double-switch-out-of-order") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    byId["uber-mode-tab-ide"].click();
    await flush();

    // Switch A -> B while B is held in flight
    holdForConvId = "session-B";
    const sel = byId["uber-ide-session-select"];
    sel.value = "session-B";
    sel.dispatchEvent({ type: "change" });
    await flush();

    const disabledWhilePending = byId["uber-ide-handoff-btn"].disabled;
    // Attempt click while B is still pending -> must NOT post session-A
    byId["uber-ide-handoff-btn"].click();
    await flush();
    const postsDuringPending = fetchLog.filter(
      (f) => f.url === "/api/uber-agent/handoff-from-ide"
    ).length;

    // Before B returns, switch to C (resolves immediately)
    sel.value = "session-C";
    sel.dispatchEvent({ type: "change" });
    await flush();

    // Now release stale B AFTER C already rendered
    if (heldResolvers.has("session-B")) heldResolvers.get("session-B")();
    await flush();

    const disabledAfterC = byId["uber-ide-handoff-btn"].disabled;
    byId["uber-ide-handoff-btn"].click();
    await flush();
    const finalPost = fetchLog.find((f) => f.url === "/api/uber-agent/handoff-from-ide");

    console.log(JSON.stringify({
      disabledWhilePending,
      postsDuringPending,
      disabledAfterC,
      selectValue: sel.value,
      threadText: byId["uber-ide-thread"].textContent,
      finalPostedBody: finalPost ? JSON.parse(finalPost.body) : null,
    }));
    return;
  }

  if (scenario === "reopen-unpinned-scroll") {
    byId["uber-agent-toggle-btn"].click();
    await flush();
    byId["uber-mode-tab-ide"].click();
    await flush();

    const thread = byId["uber-ide-thread"];
    const jumpBtn = byId["uber-ide-scroll-bottom-btn"];
    const scrollAfterOpen = thread.scrollTop;

    // User scrolls up to inspect older messages
    thread.scrollTop = 300;
    thread.dispatchEvent({ type: "scroll" });
    const jumpVisibleAfterScrollUp = !jumpBtn.classList.contains("hidden");

    // 3s poll delivers a new message -> must preserve scrollTop=300
    sessionAMsgCount = 12;
    const pollEntry = Array.from(activeIntervals.values()).find((i) => i.ms === 3000);
    pollEntry.fn();
    await flush();
    const scrollAfterLivePoll = thread.scrollTop;
    const jumpVisibleAfterPoll = !jumpBtn.classList.contains("hidden");

    // Close drawer -> 3s IDE polling stops
    byId["uber-agent-close-btn"].click();
    await flush();
    const intervalsAfterClose = Array.from(activeIntervals.values()).filter(
      (i) => i.ms === 3000
    ).length;

    // Reopen drawer while still in IDE Live mode
    documentMock.activeElement = null;
    byId["uber-agent-toggle-btn"].click();
    await flush();
    const intervalsAfterReopen = Array.from(activeIntervals.values()).filter(
      (i) => i.ms === 3000
    ).length;
    const inputFocusedInIdeMode = documentMock.activeElement === byId["uber-agent-input"];
    const scrollAfterReopen = thread.scrollTop;
    const jumpVisibleAfterReopen = !jumpBtn.classList.contains("hidden");

    // Clicking jump button returns cleanly to bottom
    jumpBtn.click();
    await flush();
    const scrollAfterJumpClick = thread.scrollTop;
    const jumpHiddenAfterJumpClick = jumpBtn.classList.contains("hidden");

    console.log(JSON.stringify({
      scrollAfterOpen,
      jumpVisibleAfterScrollUp,
      scrollAfterLivePoll,
      jumpVisibleAfterPoll,
      intervalsAfterClose,
      intervalsAfterReopen,
      inputFocusedInIdeMode,
      scrollAfterReopen,
      jumpVisibleAfterReopen,
      scrollAfterJumpClick,
      jumpHiddenAfterJumpClick,
    }));
    return;
  }

  if (scenario === "handoff-card-edges") {
    mockUberState = {
      status: "idle",
      messages: [
        {
          id: "legacy-1",
          role: "assistant",
          is_handoff: true,
          timestamp: "2026-12-13T19:00:00Z",
          content: "Imported IDE session `legacy01` — 1 recent turn ready for your next message.",
        },
        {
          id: "xss-1",
          role: "assistant",
          is_handoff: true,
          timestamp: "2026-12-13T19:01:00Z",
          content: [
            "Imported IDE session `xss12345` — 2 recent turns ready for your next message.",
            "",
            "- **Session:** <script>alert(1)</script> title",
            "- **Last user prompt:** <img src=x onerror=alert(1)> check",
          ].join("\n"),
        },
      ],
    };
    byId["uber-agent-toggle-btn"].click();
    await flush();

    const thread = byId["uber-agent-thread"];
    const cards = collectNodes(
      thread,
      (n) => n.classList && n.classList.contains("uber-handoff-card")
    );
    const legacyCard = cards[0];
    const xssCard = cards[1];
    const legacyDetails = collectNodes(legacyCard, (n) => n.tagName === "DETAILS");
    const xssDetailsBody = collectNodes(
      xssCard,
      (n) => n.classList && n.classList.contains("uber-handoff-details-body")
    )[0];
    const xssChevron = collectNodes(
      xssCard,
      (n) => n.classList && n.classList.contains("uber-handoff-chevron")
    );
    const dangerousNodes = collectNodes(
      xssCard,
      (n) => n.tagName === "SCRIPT" || n.tagName === "IMG"
    );
    const headlineNode = collectNodes(
      xssCard,
      (n) => n.classList && n.classList.contains("uber-handoff-headline")
    )[0];

    console.log(JSON.stringify({
      cardCount: cards.length,
      legacyDetailsCount: legacyDetails.length,
      xssChevronCount: xssChevron.length,
      dangerousNodeCount: dangerousNodes.length,
      headlineText: headlineNode ? headlineNode.textContent : "",
      detailsBodyText: xssDetailsBody ? xssDetailsBody.textContent : "",
    }));
  }
})();
"""


def test_godel_rapid_double_session_switch_and_disabled_handoff_while_pending(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6: Rapid A -> B -> C switch with out-of-order resolution & pending guard."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "godel_double_switch.js"
    harness.write_text(_NODE_CYCLE2_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "double-switch-out-of-order"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["disabledWhilePending"] is True
    assert res["postsDuringPending"] == 0
    assert res["disabledAfterC"] is False
    assert res["selectValue"] == "session-C"
    assert "session-C unique prompt" in res["threadText"]
    assert "session-B unique prompt" not in res["threadText"]
    assert res["finalPostedBody"] == {"conversation_id": "session-C"}


def test_godel_reopen_drawer_in_ide_mode_preserves_unpinned_scroll_and_resumes_polling(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7: Unpinned scroll preservation across live polls and drawer close/reopen."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "godel_reopen_unpinned.js"
    harness.write_text(_NODE_CYCLE2_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "reopen-unpinned-scroll"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["scrollAfterOpen"] >= 1900 - 48
    assert res["jumpVisibleAfterScrollUp"] is True
    assert res["scrollAfterLivePoll"] == 300
    assert res["jumpVisibleAfterPoll"] is True
    assert res["intervalsAfterClose"] == 0
    assert res["intervalsAfterReopen"] == 1
    assert res["inputFocusedInIdeMode"] is False
    assert res["scrollAfterReopen"] == 300
    assert res["jumpVisibleAfterReopen"] is True
    assert res["scrollAfterJumpClick"] >= 1900 - 48
    assert res["jumpHiddenAfterJumpClick"] is True


def test_godel_handoff_card_single_line_xss_and_mobile_css_budget(tmp_path: Path) -> None:
    """GÖDEL Probe 8: Single-line legacy card, XSS escaping, non-duplication & mobile CSS budget."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "godel_handoff_edges.js"
    harness.write_text(_NODE_CYCLE2_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js), "handoff-card-edges"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["cardCount"] == 2
    assert res["legacyDetailsCount"] == 0, "Single-line handoff card must not render empty details."
    assert res["xssChevronCount"] == 1
    assert res["dangerousNodeCount"] == 0, "Hostile HTML must never create <script> or <img> nodes."
    assert "Imported IDE session xss12345 — 2 recent turns" in res["headlineText"]
    assert "Imported IDE session" not in res["detailsBodyText"]
    assert "ready for your next message" not in res["detailsBodyText"]

    css_path = Path("src/nostromo_hq/static/css/23-uber-ide-mirror.css")
    css = css_path.read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
    assert not re.search(r"\brgba?\s*\(", css, re.IGNORECASE)
    assert "999px" not in css
    assert ".uber-handoff-details[open] .uber-handoff-chevron" in css
    assert "rotate(90deg)" in css

    mobile_section = css.split("@media (max-width: 640px)", 1)[1]
    assert "height: 41px;" in mobile_section  # tray height yielding 37px tap targets (>= 36px)
    assert "height: 36px;" in mobile_section  # session select >= 36px
    assert "height: 38px;" in mobile_section  # Continue button >= 36px
