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
let toggleFocusCount = 0;
let suppressPopstateOnBack = false;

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
        for (const sub of [...(child.childNodes || [])]) {
          node.appendChild(sub);
        }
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
      if (k === "class" && !attrs.has("class")) {
        return node.classList.toArray().join(" ");
      }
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
      if (id === "uber-agent-toggle-btn") toggleFocusCount += 1;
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
  ["div", "boss-agent-core"], ["div", "nostromo-tooltip", ["hidden"]],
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
  ["div", "overnight-window-popover", ["overnight-window-popover", "hidden"]],
];
for (const [tag, id, cls] of requiredIds) {
  const n = makeNode(tag, id, cls || []);
  bodyMock.appendChild(n);
}
byId["uber-agent-drawer"].setAttribute("aria-hidden", "true");
byId["uber-agent-lightbox"].setAttribute("aria-hidden", "true");
byId["board-screenshot-lightbox"].setAttribute("aria-hidden", "true");
// Inner dialog inside hidden backdrop (mirrors real HTML partials!)
const innerProjectDialog = makeNode("div", "project-overview-modal", ["project-modal"]);
innerProjectDialog.setAttribute("role", "dialog");
innerProjectDialog.setAttribute("aria-modal", "true");
byId["project-overview-backdrop"].appendChild(innerProjectDialog);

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
      appendChild(child) {
        frag.childNodes.push(child);
        return child;
      },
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
const windowMock = {
  innerWidth: 390,
  innerHeight: 844,
  get scrollY() { return currentScrollY; },
  scrollTo(x, y) { scrollToCalls.push([x, y]); currentScrollY = y; },
  location: { hash: "#overview" },
  matchMedia(query) {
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
      if (historyIndex > 0) {
        historyIndex -= 1;
      }
      if (!suppressPopstateOnBack) {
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

function dispatchDocTouch(type, target, points = [], changed = []) {
  const toTouches = (pts) => pts.map(([clientX, clientY]) => ({ clientX, clientY }));
  documentMock.dispatchEvent({
    type, target, touches: toTouches(points), changedTouches: toTouches(changed),
  });
}

function isDrawerCleanlyHidden(drawer) {
  return (
    drawer.classList.contains("hidden") &&
    drawer.getAttribute("aria-hidden") === "true" &&
    !drawer.classList.contains("is-dragging") &&
    drawer.style.transform === ""
  );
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
  drawer.dispatchEvent({ type: "touchmove", target: drawer, touches: [{ clientX: endX, clientY: y + 4 }] });
  drawer.dispatchEvent({ type: "touchend", target: drawer });
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();
  const drawer = byId["uber-agent-drawer"];
  const toggleBtn = byId["uber-agent-toggle-btn"];

  if (scenario === "ac1_ac2_activation_and_preview") {
    // 1. Mobile 390px: start inside right half away from 20px Android edge (x=310 -> 280 -> 220)
    const card = makeNode("div", "safe-card", ["card"]);
    bodyMock.appendChild(card);

    documentMock.dispatchEvent({
      type: "touchstart", target: card, touches: [{ clientX: 310, clientY: 400 }],
    });
    documentMock.dispatchEvent({
      type: "touchmove", target: card, touches: [{ clientX: 280, clientY: 403 }],
    });
    const previewVisible = !drawer.classList.contains("hidden");
    const previewDragging = drawer.classList.contains("is-dragging");
    const previewTransform = drawer.style.transform;

    documentMock.dispatchEvent({
      type: "touchmove", target: card, touches: [{ clientX: 220, clientY: 405 }],
    });
    documentMock.dispatchEvent({
      type: "touchend", target: card, touches: [], changedTouches: [{ clientX: 220, clientY: 405 }],
    });
    await flush();

    const openedMobile = !drawer.classList.contains("hidden");
    const ariaHiddenOpen = drawer.getAttribute("aria-hidden");
    const toggleIsOpen = toggleBtn.classList.contains("is-open");
    const toggleExpanded = toggleBtn.getAttribute("aria-expanded");
    const draggingClearedOnOpen = !drawer.classList.contains("is-dragging");
    const transformClearedOnOpen = drawer.style.transform === "";
    const focusCountAfterMobileSwipe = inputFocusCount;

    // Close via swipe right, then test 768px tablet (where max-width:640px is FALSE)
    swipeRightDrawer(30, 160);
    await flush();
    windowMock.innerWidth = 768;
    swipeLeftDoc(card, 620, 400, 520, 404);
    await flush();
    const openedTablet = !drawer.classList.contains("hidden");
    const focusCountAfterTabletSwipe = inputFocusCount;

    // Close, then test coarse pointer on wide viewport (1024px)
    swipeRightDrawer(30, 160);
    await flush();
    windowMock.innerWidth = 1024;
    coarsePointer = true;
    swipeLeftDoc(card, 800, 400, 700, 404);
    await flush();
    const openedCoarseWide = !drawer.classList.contains("hidden");
    const focusCountAfterCoarseWide = inputFocusCount;

    console.log(JSON.stringify({
      previewVisible,
      previewDragging,
      previewTransform,
      openedMobile,
      ariaHiddenOpen,
      toggleIsOpen,
      toggleExpanded,
      draggingClearedOnOpen,
      transformClearedOnOpen,
      focusCountAfterMobileSwipe,
      openedTablet,
      focusCountAfterTabletSwipe,
      openedCoarseWide,
      focusCountAfterCoarseWide,
    }));
    return;
  }

  if (scenario === "ac3_scrollers_charts_controls_and_text_nodes") {
    const results = {};

    function checkSuppressed(name, target) {
      swipeLeftDoc(target, 310, 300, 200, 304);
      results[name] = drawer.classList.contains("hidden");
      if (!drawer.classList.contains("hidden")) {
        swipeRightDrawer(30, 160);
      }
    }

    // Timeline scroller (even at zoom=1 where scrollWidth===clientWidth) + Text node inside it
    const tlScroller = makeNode("div", "", ["timeline-scroller"]);
    tlScroller.scrollWidth = 360; tlScroller.clientWidth = 360;
    const tlSpan = makeNode("span");
    tlScroller.appendChild(tlSpan);
    const tlText = {
      nodeType: 3, textContent: "Crew 1", parentElement: tlSpan, parentNode: tlSpan,
    };
    bodyMock.appendChild(tlScroller);
    checkSuppressed("timelineScrollerZoom1", tlScroller);
    checkSuppressed("timelineScrollerTextNode", tlText);

    // Timeline viewport
    const tlViewport = makeNode("div", "", ["timeline-viewport"]);
    bodyMock.appendChild(tlViewport);
    checkSuppressed("timelineViewport", tlViewport);

    // Overflowing tab-bar
    const tabBar = makeNode("nav", "", ["tab-bar"]);
    tabBar.scrollWidth = 600; tabBar.clientWidth = 360;
    const tabItem = makeNode("button", "", ["tab-btn"]);
    tabBar.appendChild(tabItem);
    bodyMock.appendChild(tabBar);
    checkSuppressed("overflowTabBar", tabItem);

    // Wide table-scroll + Text node inside <td>
    const tableScroll = makeNode("div", "", ["table-scroll"]);
    tableScroll.scrollWidth = 900; tableScroll.clientWidth = 340;
    const tbl = makeNode("table");
    const td = makeNode("td");
    tbl.appendChild(td);
    tableScroll.appendChild(tbl);
    bodyMock.appendChild(tableScroll);
    const tdText = { nodeType: 3, textContent: "TKT-0141", parentElement: td, parentNode: td };
    checkSuppressed("tableScrollTdTextNode", tdText);

    // Wide md-table-wrap
    const mdWrap = makeNode("div", "", ["md-table-wrap"]);
    mdWrap.scrollWidth = 820; mdWrap.clientWidth = 340;
    bodyMock.appendChild(mdWrap);
    checkSuppressed("mdTableWrap", mdWrap);

    // Wide workflow-graph-rail
    const wfRail = makeNode("div", "", ["workflow-graph-rail"]);
    wfRail.scrollWidth = 760; wfRail.clientWidth = 340;
    bodyMock.appendChild(wfRail);
    checkSuppressed("workflowGraphRail", wfRail);

    // Wide <pre><code> with Text node target
    const pre = makeNode("pre");
    pre.scrollWidth = 800; pre.clientWidth = 320;
    const codeEl = makeNode("code");
    pre.appendChild(codeEl);
    bodyMock.appendChild(pre);
    const codeText = {
      nodeType: 3, textContent: "const x = 1;", parentElement: codeEl, parentNode: codeEl,
    };
    checkSuppressed("widePreCodeTextNode", codeText);

    // Standalone overflowing <code>
    const wideCode = makeNode("code");
    wideCode.scrollWidth = 500; wideCode.clientWidth = 280;
    bodyMock.appendChild(wideCode);
    const wideCodeText = {
      nodeType: 3, textContent: "long_token", parentElement: wideCode, parentNode: wideCode,
    };
    checkSuppressed("wideStandaloneCodeTextNode", wideCodeText);

    // Custom div with overflow-x: auto
    const customScroller = makeNode("div");
    customScroller.style.overflowX = "auto";
    customScroller.scrollWidth = 700; customScroller.clientWidth = 300;
    bodyMock.appendChild(customScroller);
    checkSuppressed("customOverflowXAuto", customScroller);

    // Interactive chart SVG & child <path>
    const chartSvg = makeNode("svg", "", ["metrics-chart-svg"]);
    const chartPath = makeNode("path");
    chartSvg.appendChild(chartPath);
    bodyMock.appendChild(chartSvg);
    checkSuppressed("metricsChartSvgChild", chartPath);

    // Form controls
    const inp = makeNode("input");
    const ta = makeNode("textarea");
    const sel = makeNode("select");
    const rangeBtn = makeNode("button");
    rangeBtn.setAttribute("type", "range");
    const slider = makeNode("div");
    slider.setAttribute("role", "slider");
    const editable = makeNode("div");
    editable.setAttribute("contenteditable", "true");
    const editableText = {
      nodeType: 3, textContent: "edit me", parentElement: editable, parentNode: editable,
    };
    for (const el of [inp, ta, sel, rangeBtn, slider, editable]) bodyMock.appendChild(el);
    checkSuppressed("inputControl", inp);
    checkSuppressed("textareaControl", ta);
    checkSuppressed("selectControl", sel);
    checkSuppressed("rangeButtonControl", rangeBtn);
    checkSuppressed("sliderRoleControl", slider);
    checkSuppressed("contentEditableTextNode", editableText);

    // Positive control: ellipsized span with overflow-x: hidden MUST NOT suppress swipe-left
    const ellipsisSpan = makeNode("span", "", ["crew-title"]);
    ellipsisSpan.style.overflowX = "hidden";
    ellipsisSpan.scrollWidth = 500; ellipsisSpan.clientWidth = 200;
    bodyMock.appendChild(ellipsisSpan);
    swipeLeftDoc(ellipsisSpan, 310, 300, 210, 304);
    await flush();
    results.openedOnEllipsizedHiddenOverflow = !drawer.classList.contains("hidden");

    console.log(JSON.stringify(results));
    return;
  }

  if (scenario === "ac4_modals_lightboxes_and_multitouch") {
    const card = makeNode("div", "", ["card"]);
    bodyMock.appendChild(card);
    const out = {};

    // 1. html.is-modal-open
    documentElementMock.classList.add("is-modal-open");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByHtmlModalOpen = drawer.classList.contains("hidden");
    documentElementMock.classList.remove("is-modal-open");

    // 2. body.has-open-modal
    bodyMock.classList.add("has-open-modal");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByBodyHasOpenModal = drawer.classList.contains("hidden");
    bodyMock.classList.remove("has-open-modal");

    // 3. Unflagged #board-screenshot-lightbox (no is-modal-open class, aria-hidden left "true")
    byId["board-screenshot-lightbox"].classList.remove("hidden");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByUnflaggedBoardLightbox = drawer.classList.contains("hidden");
    byId["board-screenshot-lightbox"].classList.add("hidden");

    // 4. Unflagged #uber-agent-lightbox
    byId["uber-agent-lightbox"].classList.remove("hidden");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByUnflaggedUberLightbox = drawer.classList.contains("hidden");
    byId["uber-agent-lightbox"].classList.add("hidden");

    // 5. Unflagged .project-modal-backdrop
    byId["project-overview-backdrop"].classList.remove("hidden");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByProjectBackdrop = drawer.classList.contains("hidden");
    byId["project-overview-backdrop"].classList.add("hidden");

    // 6. Unflagged .boss-dialogue-modal-backdrop
    byId["boss-dialogue-modal-backdrop"].classList.remove("hidden");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByBossDialogueBackdrop = drawer.classList.contains("hidden");
    byId["boss-dialogue-modal-backdrop"].classList.add("hidden");

    // 7. Unflagged .ds-backdrop
    byId["design-studio-backdrop"].classList.remove("hidden");
    swipeLeftDoc(card, 310, 350, 200, 353);
    out.blockedByDesignStudioBackdrop = drawer.classList.contains("hidden");
    byId["design-studio-backdrop"].classList.add("hidden");

    // 8. Multi-touch start (2 fingers)
    documentMock.dispatchEvent({
      type: "touchstart", target: card,
      touches: [{ clientX: 310, clientY: 350 }, { clientX: 150, clientY: 350 }],
    });
    documentMock.dispatchEvent({
      type: "touchmove", target: card,
      touches: [{ clientX: 200, clientY: 350 }, { clientX: 100, clientY: 350 }],
    });
    documentMock.dispatchEvent({ type: "touchend", target: card, touches: [] });
    out.blockedByMultiTouchStart = drawer.classList.contains("hidden");

    // 9. Second finger joining mid-drag aborts and restores clean hidden state
    documentMock.dispatchEvent({
      type: "touchstart", target: card, touches: [{ clientX: 310, clientY: 350 }],
    });
    documentMock.dispatchEvent({
      type: "touchmove", target: card, touches: [{ clientX: 240, clientY: 352 }],
    });
    const wasDraggingBeforeSecondFinger = drawer.classList.contains("is-dragging");
    documentMock.dispatchEvent({
      type: "touchstart", target: card,
      touches: [{ clientX: 240, clientY: 352 }, { clientX: 100, clientY: 352 }],
    });
    out.wasDraggingBeforeSecondFinger = wasDraggingBeforeSecondFinger;
    out.cleanAfterSecondFinger =
      drawer.classList.contains("hidden") &&
      drawer.getAttribute("aria-hidden") === "true" &&
      !drawer.classList.contains("is-dragging") &&
      drawer.style.transform === "";

    console.log(JSON.stringify(out));
    return;
  }

  if (scenario === "ac5_desktop_vertical_short_and_cancel") {
    const card = makeNode("div", "", ["card"]);
    bodyMock.appendChild(card);

    // 1. Desktop (1440px, fine pointer) never opens
    windowMock.innerWidth = 1440;
    coarsePointer = false;
    swipeLeftDoc(card, 1200, 400, 1000, 405);
    const blockedOnDesktop = drawer.classList.contains("hidden");

    // Back to mobile 390px
    windowMock.innerWidth = 390;

    // 2. Vertical scroll locks out gesture even if finger later moves left
    dispatchDocTouch("touchstart", card, [[310, 400]]);
    dispatchDocTouch("touchmove", card, [[300, 440]]);
    dispatchDocTouch("touchmove", card, [[200, 445]]);
    dispatchDocTouch("touchend", card, [], [[200, 445]]);
    const blockedOnVerticalThenHorizontal = isDrawerCleanlyHidden(drawer);

    // 3. Diagonal scroll at exact 1.4 boundary (dx=-70, dy=50 -> |dx| == |dy|*1.4)
    swipeLeftDoc(card, 310, 400, 240, 450);
    const blockedAtExactSlopeBoundary = isDrawerCleanlyHidden(drawer);

    // 4. Short swipe (-55px, just under -56px threshold) cancels preview cleanly
    swipeLeftDoc(card, 310, 400, 255, 400);
    const blockedAtMinus55 = isDrawerCleanlyHidden(drawer);

    // 5. Partial drag reversed back to +10 cancels cleanly
    dispatchDocTouch("touchstart", card, [[310, 400]]);
    dispatchDocTouch("touchmove", card, [[230, 402]]);
    dispatchDocTouch("touchmove", card, [[320, 402]]);
    dispatchDocTouch("touchend", card, [], [[320, 402]]);
    const cleanAfterReversal = isDrawerCleanlyHidden(drawer);

    // 6. touchcancel mid-drag restores clean state
    dispatchDocTouch("touchstart", card, [[310, 400]]);
    dispatchDocTouch("touchmove", card, [[230, 402]]);
    dispatchDocTouch("touchcancel", card);
    const cleanAfterTouchCancel = isDrawerCleanlyHidden(drawer);

    // 7. Exact threshold dx=-56, dy=0 opens cleanly
    swipeLeftDoc(card, 310, 400, 254, 400);
    await flush();
    const openedAtMinus56 = !drawer.classList.contains("hidden");

    console.log(JSON.stringify({
      blockedOnDesktop, blockedOnVerticalThenHorizontal, blockedAtExactSlopeBoundary,
      blockedAtMinus55, cleanAfterReversal, cleanAfterTouchCancel, openedAtMinus56,
    }));
    return;
  }

  if (scenario === "ac6_repeated_cycles_and_history_hygiene") {
    const card = makeNode("div", "", ["card"]);
    bodyMock.appendChild(card);

    // Cycle 1: swipe-left open -> swipe-right close
    currentScrollY = 320;
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    const c1Open = !drawer.classList.contains("hidden");
    const c1HistIdxOpen = historyIndex;
    currentScrollY = 0;
    swipeRightDrawer(30, 160);
    await flush();
    const c1Closed = drawer.classList.contains("hidden");
    const c1ScrollRestored = currentScrollY;
    const c1HistIdxClosed = historyIndex;

    // Cycle 2: swipe-left open -> Android Back (popstate) close
    currentScrollY = 510;
    swipeLeftDoc(card, 320, 420, 220, 422);
    await flush();
    const c2Open = !drawer.classList.contains("hidden");
    const c2HistIdxOpen = historyIndex;
    currentScrollY = 0;
    emitPopstateBack();
    await flush();
    const c2Closed = drawer.classList.contains("hidden");
    const c2ScrollRestored = currentScrollY;
    const c2HistIdxClosed = historyIndex;

    // Cycle 3: swipe-left -> swipe-right (where back() does NOT emit popstate!) ->
    // swipe-left -> Android Back (popstate) MUST NOT be swallowed by stale ignoringPopstate
    suppressPopstateOnBack = true;
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    swipeRightDrawer(30, 160);
    await flush();
    suppressPopstateOnBack = false;

    const pushCountBeforeC4 = historyLog.filter((e) => e[0] === "pushState").length;
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    const c4Open = !drawer.classList.contains("hidden");
    const drawerStateCountInStack = historyStack.filter(
      (s) => s && typeof s === "object" && s.__uberAgentDrawer
    ).length;
    emitPopstateBack();
    await flush();
    const c4ClosedByBackAfterSilentClose = drawer.classList.contains("hidden");
    const finalTransform = drawer.style.transform;
    const finalDragging = drawer.classList.contains("is-dragging");
    const pushCountAfterC4 = historyLog.filter((e) => e[0] === "pushState").length;

    console.log(JSON.stringify({
      c1Open, c1HistIdxOpen, c1Closed, c1ScrollRestored, c1HistIdxClosed,
      c2Open, c2HistIdxOpen, c2Closed, c2ScrollRestored, c2HistIdxClosed,
      c4Open, drawerStateCountInStack, c4ClosedByBackAfterSilentClose,
      finalTransform, finalDragging, pushCountBeforeC4, pushCountAfterC4,
      finalHistoryIndex: historyIndex,
    }));
  }
})();
