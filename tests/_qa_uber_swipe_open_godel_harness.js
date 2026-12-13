const fs = require("fs");
const vm = require("vm");

const appPath = process.argv[2];
const scenario = process.argv[3];
const code = fs.readFileSync(appPath, "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { for (const c of cls) if (c) set.add(c); },
    remove(...cls) { for (const c of cls) set.delete(c); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) { set.add(c); return true; }
      set.delete(c); return false;
    },
    toArray() { return Array.from(set); },
  };
}

const byId = Object.create(null);
const docListeners = new Map();
const winListeners = new Map();
let currentScrollY = 0;
const scrollToCalls = [];
let inputFocusCount = 0;
let backMode = "sync"; // "sync" | "async" | "silent"
let pendingAsyncBackTimer = null;

const historyStack = [null];
let historyIndex = 0;
const historyLog = [];

function makeNode(tag, id = "", classes = []) {
  const listeners = new Map();
  const attrs = new Map();
  const children = [];
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    classList: makeClassList(classes),
    style: { transform: "" },
    dataset: {},
    children,
    childNodes: children,
    parentElement: null,
    parentNode: null,
    hidden: false,
    disabled: false,
    value: "",
    type: "",
    textContent: "",
    scrollTop: 0,
    scrollHeight: 200,
    scrollWidth: 200,
    clientHeight: 200,
    clientWidth: 200,
    offsetWidth: 0,
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const sub of [...(child.childNodes || [])]) node.appendChild(sub);
        child.childNodes.length = 0;
        return child;
      }
      child.parentElement = node;
      child.parentNode = node;
      children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = children.indexOf(child);
      if (idx >= 0) {
        children.splice(idx, 1);
        child.parentElement = null;
        child.parentNode = null;
      }
      return child;
    },
    setAttribute(k, v) {
      const strVal = String(v);
      attrs.set(k, strVal);
      if (k === "class") {
        for (const c of strVal.split(/\s+/).filter(Boolean)) node.classList.add(c);
      }
      if (k === "type") node.type = strVal;
    },
    getAttribute(k) {
      if (k === "class" && !attrs.has("class")) return node.classList.toArray().join(" ");
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(event) {
      const e = Object.assign({
        target: node,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() {},
      }, event || {});
      for (const fn of listeners.get(e.type) || []) fn(e);
      return !e.defaultPrevented;
    },
    click() { node.dispatchEvent({ type: "click" }); },
    focus() {
      documentMock.activeElement = node;
      if (id === "uber-agent-input") inputFocusCount += 1;
    },
    blur() {
      if (documentMock.activeElement === node) documentMock.activeElement = null;
    },
    querySelector(sel) {
      const all = node.querySelectorAll(sel);
      return all.length > 0 ? all[0] : null;
    },
    querySelectorAll(sel) {
      const found = [];
      function matchesSimple(el, s) {
        const trimmed = s.trim();
        if (trimmed.startsWith(".")) return el.classList && el.classList.contains(trimmed.slice(1));
        if (trimmed.startsWith("#")) return el.id === trimmed.slice(1);
        if (trimmed === '[role="dialog"][aria-modal="true"]') {
          return el.getAttribute("role") === "dialog" && el.getAttribute("aria-modal") === "true";
        }
        return el.tagName === trimmed.toUpperCase();
      }
      const parts = String(sel || "").split(",").map((s) => s.trim()).filter(Boolean);
      function walk(curr) {
        for (const c of curr.children || []) {
          if (c && c.nodeType === 1) {
            if (parts.some((p) => matchesSimple(c, p))) found.push(c);
            walk(c);
          }
        }
      }
      walk(node);
      return found;
    },
  };
  if (id) byId[id] = node;
  return node;
}

const documentElementMock = makeNode("html");
const bodyMock = makeNode("body");
documentElementMock.appendChild(bodyMock);

const requiredIds = [
  ["div", "overall-health-badge"], ["time", "last-updated"], ["div", "live-refresh-pill"],
  ["button", "live-refresh-toggle"], ["span", "live-refresh-label"], ["select", "refresh-interval"],
  ["button", "refresh-btn"], ["div", "global-error-banner"],
  ["select", "filter-project"], ["select", "filter-role"], ["select", "filter-crew"],
  ["select", "filter-status"], ["button", "filter-reset-btn"], ["tbody", "telemetry-table-body"],
  ["div", "panel-tab-overview"], ["section", "panel-tab-boss"],
  ["section", "panel-tab-ui-designer"], ["section", "panel-tab-dev"],
  ["section", "panel-tab-qa"], ["section", "panel-tab-ui-grader"],
  ["div", "boss-agent-core"], ["div", "boss-dialogue-detail"], ["button", "boss-mobile-back-btn"],
  ["div", "nostromo-tooltip", ["hidden"]],
  ["button", "uber-agent-toggle-btn"], ["span", "uber-agent-trigger-dot", ["hidden"]],
  ["aside", "uber-agent-drawer", ["uber-drawer", "hidden"]],
  ["span", "uber-agent-chat-title", ["hidden"]],
  ["button", "uber-agent-new-chat-btn"], ["button", "uber-agent-close-btn"],
  ["div", "uber-agent-reset-confirm", ["hidden"]], ["button", "uber-agent-reset-confirm-btn"],
  ["button", "uber-agent-reset-cancel-btn"], ["div", "uber-agent-thread"],
  ["button", "uber-agent-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-agent-error", ["hidden"]],
  ["span", "uber-agent-error-text"], ["button", "uber-agent-error-dismiss"],
  ["form", "uber-agent-composer-form"], ["input", "uber-agent-file-input"],
  ["div", "uber-agent-attachments-preview", ["hidden"]], ["textarea", "uber-agent-input"],
  ["button", "uber-agent-attach-btn"], ["button", "uber-agent-context-btn"],
  ["span", "uber-agent-context-label"], ["button", "uber-agent-submit-btn"],
  ["span", "uber-agent-submit-icon"],
  ["div", "uber-agent-lightbox", ["uber-lightbox", "hidden"]],
  ["button", "uber-agent-lightbox-close"], ["img", "uber-agent-lightbox-img"],
  ["div", "board-screenshot-lightbox", ["board-lightbox", "hidden"]],
  ["div", "project-overview-backdrop", ["project-modal-backdrop", "hidden"]],
  ["div", "boss-dialogue-modal-backdrop", ["boss-dialogue-modal-backdrop", "hidden"]],
  ["div", "design-studio-backdrop", ["ds-backdrop", "hidden"]],
  ["div", "metrics-report-backdrop", ["project-modal-backdrop", "hidden"]],
  ["div", "archived-projects-backdrop", ["project-modal-backdrop", "hidden"]],
  ["div", "sec-audit-backdrop", ["project-modal-backdrop", "hidden"]],
  ["div", "ref-audit-backdrop", ["project-modal-backdrop", "hidden"]],
  ["div", "overnight-window-popover", ["overnight-window-popover", "hidden"]],
];
for (const [tag, id, cls] of requiredIds) bodyMock.appendChild(makeNode(tag, id, cls || []));
byId["uber-agent-drawer"].setAttribute("aria-hidden", "true");

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = makeNode("button", `tab-${t}`, ["tab-btn"]);
  b.dataset.tab = t;
  return b;
});

const documentMock = {
  documentElement: documentElementMock,
  body: bodyMock,
  activeElement: null,
  getElementById(id) { return byId[id] || null; },
  querySelector(sel) { return bodyMock.querySelector(sel); },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return bodyMock.querySelectorAll(sel);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(t) {
    return { nodeType: 3, textContent: String(t), parentElement: null, parentNode: null };
  },
  createDocumentFragment() {
    const frag = {
      nodeType: 11,
      childNodes: [],
      appendChild(child) { frag.childNodes.push(child); return child; },
    };
    return frag;
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchEvent(event) {
    const e = Object.assign({
      target: bodyMock,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
    }, event || {});
    for (const fn of docListeners.get(e.type) || []) fn(e);
    return !e.defaultPrevented;
  },
};

let coarsePointer = false;
let matchMediaThrows = false;
const windowMock = {
  innerWidth: 390,
  innerHeight: 844,
  get scrollY() { return currentScrollY; },
  scrollTo(x, y) { scrollToCalls.push([x, y]); currentScrollY = y; },
  location: { hash: "#overview" },
  matchMedia(query) {
    if (matchMediaThrows) throw new Error("matchMedia unavailable");
    const q = String(query || "");
    if (q.includes("pointer: coarse")) return { matches: coarsePointer };
    if (q.includes("max-width: 640px")) return { matches: windowMock.innerWidth <= 640 };
    return { matches: false };
  },
  getComputedStyle(el) {
    return {
      display: el && el.style && el.style.display ? el.style.display : "block",
      visibility: el && el.style && el.style.visibility ? el.style.visibility : "visible",
      overflowX: el && el.style && el.style.overflowX ? el.style.overflowX : "visible",
    };
  },
  history: {
    get state() { return historyStack[historyIndex]; },
    pushState(s) {
      historyStack.splice(historyIndex + 1);
      historyStack.push(s);
      historyIndex = historyStack.length - 1;
      historyLog.push(["pushState", s]);
    },
    replaceState(s) {
      historyStack[historyIndex] = s;
      historyLog.push(["replaceState", s]);
    },
    back() {
      historyLog.push(["back"]);
      if (backMode === "async") {
        pendingAsyncBackTimer = setTimeout(() => {
          pendingAsyncBackTimer = null;
          if (historyIndex > 0) historyIndex -= 1;
          const st = historyStack[historyIndex];
          for (const fn of winListeners.get("popstate") || []) fn({ state: st });
        }, 5);
        return;
      }
      if (historyIndex > 0) historyIndex -= 1;
      if (backMode === "sync") {
        const st = historyStack[historyIndex];
        for (const fn of winListeners.get("popstate") || []) fn({ state: st });
      }
    },
  },
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  setInterval() { return 1; },
  clearInterval() {},
};

function emitPopstateBack() {
  if (historyIndex > 0) historyIndex -= 1;
  const st = historyStack[historyIndex];
  for (const fn of winListeners.get("popstate") || []) fn({ state: st });
}

const sandbox = {
  window: windowMock,
  document: documentMock,
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async (url) => {
    if (String(url) === "/api/uber-agent/state") {
      return {
        ok: true, status: 200,
        json: async () => ({
          conversation_id: null, status: "idle", activity_ticker: null,
          started_at: null, partial_reply: "", active_steps: [], messages: [], error: null,
        }),
      };
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        generated_at: "2026-12-14T00:00:00Z",
        metrics: { status: "ok" },
        workspaces: { status: "ok", projects: [] },
        telemetry: {
          status: "ok", runs: [], available_projects: [], available_roles: [],
          available_statuses: [], available_crews: [],
        },
        workloads: { status: "ok", processes: [], containers: [] },
        agents: { status: "ok", agents: [] },
        tickets: { status: "ok", tickets: [], by_status: {}, projects: [] },
        crew: { status: "ok", runs: [], active_projects: [] },
        autopilot: {
          enabled: true, paused: false, timer_active: true,
          sweep_running: false, pause_file: "/tmp/p",
        },
        containers: { available: true, containers: [] },
      }),
    };
  },
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math, JSON,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

async function flush() {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
}

function waitMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function dispatchDocTouch(type, target, points = [], changed = []) {
  const toTouches = (pts) => pts.map(([clientX, clientY]) => ({ clientX, clientY }));
  documentMock.dispatchEvent({
    type, target, touches: toTouches(points), changedTouches: toTouches(changed),
  });
}

function swipeLeftDoc(target, startX, startY, endX, endY, { includeMove = true } = {}) {
  dispatchDocTouch("touchstart", target, [[startX, startY]]);
  if (includeMove) {
    dispatchDocTouch("touchmove", target, [[Math.round((startX + endX) / 2), Math.round((startY + endY) / 2)]]);
    dispatchDocTouch("touchmove", target, [[endX, endY]]);
  }
  dispatchDocTouch("touchend", target, [], [[endX, endY]]);
}

function swipeRightDrawer(startX, endX, y = 240) {
  const drawer = byId["uber-agent-drawer"];
  drawer.dispatchEvent({ type: "touchstart", target: drawer, touches: [{ clientX: startX, clientY: y }] });
  drawer.dispatchEvent({ type: "touchmove", target: drawer, touches: [{ clientX: endX, clientY: y + 2 }] });
  drawer.dispatchEvent({ type: "touchend", target: drawer });
}

function isCleanHidden(drawer) {
  return (
    drawer.classList.contains("hidden") &&
    drawer.getAttribute("aria-hidden") === "true" &&
    !drawer.classList.contains("is-dragging") &&
    drawer.style.transform === ""
  );
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();
  const drawer = byId["uber-agent-drawer"];
  const card = makeNode("div", "probe-card", ["card"]);
  bodyMock.appendChild(card);

  if (scenario === "godel_overlays_mid_drag_and_visibility") {
    const out = {};
    for (const id of [
      "overnight-window-popover",
      "metrics-report-backdrop",
      "archived-projects-backdrop",
      "sec-audit-backdrop",
      "ref-audit-backdrop",
    ]) {
      byId[id].classList.remove("hidden");
      swipeLeftDoc(card, 310, 350, 210, 352);
      out[`blocked_${id}`] = isCleanHidden(drawer);
      byId[id].classList.add("hidden");
    }

    // Dynamic [role="dialog"][aria-modal="true"] outside hardcoded IDs
    const dynDialog = makeNode("div", "custom-ephemeral-dialog");
    dynDialog.setAttribute("role", "dialog");
    dynDialog.setAttribute("aria-modal", "true");
    bodyMock.appendChild(dynDialog);
    swipeLeftDoc(card, 310, 350, 210, 352);
    out.blockedDynamicDialog = isCleanHidden(drawer);

    // Same dialog WITHOUT .hidden class, hidden via display:none, visibility:hidden, or hidden=true
    dynDialog.style.display = "none";
    swipeLeftDoc(card, 310, 350, 210, 352);
    await flush();
    out.openedWhenDialogDisplayNone = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();

    dynDialog.style.display = "block";
    dynDialog.style.visibility = "hidden";
    swipeLeftDoc(card, 310, 350, 210, 352);
    await flush();
    out.openedWhenDialogVisibilityHidden = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();

    dynDialog.style.visibility = "visible";
    dynDialog.hidden = true;
    swipeLeftDoc(card, 310, 350, 210, 352);
    await flush();
    out.openedWhenDialogHiddenProp = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();
    bodyMock.removeChild(dynDialog);

    // Overlay opens MID-DRAG before next touchmove
    dispatchDocTouch("touchstart", card, [[310, 350]]);
    dispatchDocTouch("touchmove", card, [[250, 352]]);
    out.draggingBeforeOverlayMove = drawer.classList.contains("is-dragging");
    byId["overnight-window-popover"].classList.remove("hidden");
    dispatchDocTouch("touchmove", card, [[200, 352]]);
    out.cleanAfterMidDragOverlayOnMove = isCleanHidden(drawer);
    dispatchDocTouch("touchend", card, [], [[200, 352]]);
    out.stillCleanAfterEnd = isCleanHidden(drawer);
    byId["overnight-window-popover"].classList.add("hidden");

    // Overlay opens MID-DRAG right before touchend (no extra touchmove)
    dispatchDocTouch("touchstart", card, [[310, 350]]);
    dispatchDocTouch("touchmove", card, [[230, 352]]);
    out.draggingBeforeOverlayEnd = drawer.classList.contains("is-dragging");
    byId["metrics-report-backdrop"].classList.remove("hidden");
    dispatchDocTouch("touchend", card, [], [[220, 352]]);
    out.cleanAfterMidDragOverlayOnEnd = isCleanHidden(drawer);
    byId["metrics-report-backdrop"].classList.add("hidden");

    // Programmatic open (toggle click) MID-DRAG must NOT be hidden by subsequent touchcancel/touchend
    dispatchDocTouch("touchstart", card, [[310, 350]]);
    dispatchDocTouch("touchmove", card, [[260, 352]]);
    byId["uber-agent-toggle-btn"].click();
    await flush();
    dispatchDocTouch("touchmove", card, [[240, 352]]);
    dispatchDocTouch("touchcancel", card);
    out.stayedOpenAfterMidDragToggleAndCancel =
      !drawer.classList.contains("hidden") &&
      drawer.getAttribute("aria-hidden") === "false" &&
      !drawer.classList.contains("is-dragging") &&
      drawer.style.transform === "";

    console.log(JSON.stringify(out));
    return;
  }

  if (scenario === "godel_boundaries_malformed_and_non_overflow") {
    const out = {};

    // Exact 960 vs 961 viewport boundary
    windowMock.innerWidth = 961;
    coarsePointer = false;
    swipeLeftDoc(card, 800, 300, 700, 302);
    out.blockedAt961Fine = isCleanHidden(drawer);

    matchMediaThrows = true;
    swipeLeftDoc(card, 800, 300, 700, 302);
    out.blockedAt961MatchMediaThrows = isCleanHidden(drawer);
    matchMediaThrows = false;

    windowMock.innerWidth = Number.NaN;
    swipeLeftDoc(card, 310, 300, 210, 302);
    out.blockedAtNaNWidthFine = isCleanHidden(drawer);

    windowMock.innerWidth = 960;
    swipeLeftDoc(card, 800, 300, 700, 302);
    await flush();
    out.openedAt960Fine = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();

    windowMock.innerWidth = 390;

    // Single-frame flick (touchstart -> touchend with ZERO touchmove)
    swipeLeftDoc(card, 310, 300, 240, 300, { includeMove: false });
    await flush();
    out.openedSingleFrameFlick =
      !drawer.classList.contains("hidden") &&
      !drawer.classList.contains("is-dragging") &&
      drawer.style.transform === "";
    swipeRightDrawer(30, 160);
    await flush();

    // Rightward drag (+14) locks out even if finger later reverses far left (-110)
    dispatchDocTouch("touchstart", card, [[250, 300]]);
    dispatchDocTouch("touchmove", card, [[264, 300]]);
    dispatchDocTouch("touchmove", card, [[140, 300]]);
    dispatchDocTouch("touchend", card, [], [[140, 300]]);
    out.blockedAfterRightwardLockout = isCleanHidden(drawer);

    // Non-overflowing <code>, <pre>, <table>, contenteditable="false", and icon <svg> MUST open
    const shortCode = makeNode("code");
    shortCode.scrollWidth = 80; shortCode.clientWidth = 80;
    bodyMock.appendChild(shortCode);
    swipeLeftDoc(shortCode, 310, 300, 220, 302);
    await flush();
    out.openedOnShortCode = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();

    const nonEditable = makeNode("div");
    nonEditable.setAttribute("contenteditable", "false");
    bodyMock.appendChild(nonEditable);
    swipeLeftDoc(nonEditable, 310, 300, 220, 302);
    await flush();
    out.openedOnContentEditableFalse = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();

    const iconSvg = makeNode("svg", "", ["theme-svg"]);
    const iconPath = makeNode("path");
    iconSvg.appendChild(iconPath);
    bodyMock.appendChild(iconSvg);
    swipeLeftDoc(iconPath, 310, 300, 220, 302);
    await flush();
    out.openedOnNonChartIconSvg = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await flush();

    // Text node inside sparkline SVG <text> and [data-pan-zoom="true"] MUST suppress
    const sparkSvg = makeNode("svg", "", ["cpu-sparkline-svg"]);
    const svgTextEl = makeNode("text");
    sparkSvg.appendChild(svgTextEl);
    bodyMock.appendChild(sparkSvg);
    const svgTextNode = { nodeType: 3, textContent: "1.2", parentElement: svgTextEl, parentNode: svgTextEl };
    swipeLeftDoc(svgTextNode, 310, 300, 210, 302);
    out.blockedOnSparklineSvgTextNode = isCleanHidden(drawer);

    const panZoomEl = makeNode("div");
    panZoomEl.setAttribute("data-pan-zoom", "true");
    bodyMock.appendChild(panZoomEl);
    swipeLeftDoc(panZoomEl, 310, 300, 210, 302);
    out.blockedOnDataPanZoom = isCleanHidden(drawer);

    // Malformed / detached touch events must never throw
    let threw = false;
    try {
      const detachedText = { nodeType: 3, textContent: "orphan", parentElement: null, parentNode: null };
      documentMock.dispatchEvent({ type: "touchstart", target: null, touches: null });
      documentMock.dispatchEvent({ type: "touchstart", target: detachedText, touches: [{ clientX: Number.NaN, clientY: 10 }] });
      documentMock.dispatchEvent({ type: "touchmove", target: detachedText, touches: [{ clientX: 10, clientY: 10 }] });
      documentMock.dispatchEvent({ type: "touchend", target: detachedText, touches: [], changedTouches: null });
      documentMock.dispatchEvent({ type: "touchcancel", target: null });
    } catch (_err) {
      threw = true;
    }
    out.malformedEventsNoThrow = !threw && isCleanHidden(drawer);

    console.log(JSON.stringify(out));
    return;
  }

  if (scenario === "godel_coexistence_and_scroll_integrity") {
    const out = {};
    const bossCore = byId["boss-agent-core"];
    const bossDetail = byId["boss-dialogue-detail"];
    bossCore.classList.add("is-mobile-detail");
    // Simulate entering mobile boss detail view by dispatching on bossDetail + document
    // First verify cancelled drags never touch scrollTo or history
    const scrollBefore = scrollToCalls.length;
    const histBefore = historyLog.length;
    dispatchDocTouch("touchstart", card, [[310, 400]]);
    dispatchDocTouch("touchmove", card, [[260, 400]]);
    dispatchDocTouch("touchend", card, [], [[260, 400]]);
    out.cancelledDragZeroScrollTo = scrollToCalls.length === scrollBefore;
    out.cancelledDragZeroHistory = historyLog.length === histBefore;

    // Swipe-right on bossDetail does NOT trigger Uber drawer drag/open
    dispatchDocTouch("touchstart", bossDetail, [[40, 300]]);
    dispatchDocTouch("touchmove", bossDetail, [[140, 302]]);
    dispatchDocTouch("touchend", bossDetail, [], [[140, 302]]);
    out.bossSwipeRightDoesNotTouchUber = isCleanHidden(drawer);

    // Swipe-left on bossDetail opens Uber drawer cleanly
    swipeLeftDoc(bossDetail, 310, 300, 210, 302);
    await flush();
    out.bossSwipeLeftOpensUber = !drawer.classList.contains("hidden");

    // Swipe-left starting inside the open Uber drawer never re-drags or corrupts state
    const histCountOpen = historyLog.length;
    swipeLeftDoc(byId["uber-agent-thread"], 310, 300, 180, 302);
    await flush();
    out.swipeLeftInsideOpenDrawerNoOp =
      !drawer.classList.contains("hidden") &&
      !drawer.classList.contains("is-dragging") &&
      drawer.style.transform === "" &&
      historyLog.length === histCountOpen;

    console.log(JSON.stringify(out));
    return;
  }

  if (scenario === "godel_async_popstate_and_tab_nav_cycles") {
    const out = {};
    backMode = "async";

    // Cycle A: swipe-left -> swipe-right (async popstate) -> wait -> swipe-left -> Android Back
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    out.cycleAOpen1 = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await waitMs(20);
    out.cycleAClosed1 = isCleanHidden(drawer);
    out.cycleAHistIdxAfterAsyncBack = historyIndex;

    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    out.cycleAOpen2 = !drawer.classList.contains("hidden");
    emitPopstateBack();
    await flush();
    out.cycleAClosedByBack = isCleanHidden(drawer);
    out.cycleAHistIdxFinal = historyIndex;

    // Cycle B: navigate tabs while drawer is open -> swipe-right uses replaceState -> re-open -> Back
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    tabButtons[1].click(); // switch to boss tab while drawer is open
    await flush();
    swipeRightDrawer(30, 160);
    await waitMs(20);
    out.cycleBClosedAfterTabNav = isCleanHidden(drawer);
    out.cycleBCleanedDrawerFlagOnReplace = !(historyStack[historyIndex] && historyStack[historyIndex].__uberAgentDrawer);

    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    out.cycleBReopened = !drawer.classList.contains("hidden");
    out.cycleBDrawerStateCount = historyStack.filter((s) => s && s.__uberAgentDrawer).length;
    emitPopstateBack();
    await flush();
    out.cycleBClosedByBack = isCleanHidden(drawer);

    // Cycle C (Adversarial async race probe): close via swipe-right, then re-open BEFORE async popstate fires
    const cycleCStartHistoryIndex = historyIndex;
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    swipeRightDrawer(30, 160);
    // Re-open synchronously before the 5ms async popstate fires
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    const openBeforeDelayedPopstate = !drawer.classList.contains("hidden");
    await waitMs(20);
    const openAfterDelayedPopstate = !drawer.classList.contains("hidden");
    // A subsequent real Android Back press must still close the re-opened drawer cleanly
    emitPopstateBack();
    await flush();
    const closedBySubsequentBack = isCleanHidden(drawer);
    out.cycleCStartHistoryIndex = cycleCStartHistoryIndex;
    out.cycleCOpenBeforeDelayedPopstate = openBeforeDelayedPopstate;
    out.cycleCOpenAfterDelayedPopstate = openAfterDelayedPopstate;
    out.cycleCClosedBySubsequentBack = closedBySubsequentBack;
    out.cycleCFinalHistoryIndex = historyIndex;
    out.cycleCFinalStateHasDrawerFlag = Boolean(
      historyStack[historyIndex] && historyStack[historyIndex].__uberAgentDrawer
    );

    if (pendingAsyncBackTimer) clearTimeout(pendingAsyncBackTimer);
    console.log(JSON.stringify(out));
  }
})();
