/**
 * Reusable fake-DOM and VM harness for nostromo-hq Node.js frontend tests.
 *
 * Exports:
 *   - createBrowserEnv({ viewportWidth, viewportHeight }):
 *       Chromium-faithful DOM simulation with live connectivity tracking,
 *       detach/scroll reset semantics, selection invalidation, window
 *       height-collapse clamping, and core index.html containers.
 *   - createSimpleNode(tag, id, { onInnerHtmlWrite, clientWidth, clientHeight }):
 *       Lightweight DOM element stub for focused widget/timeline VM tests.
 *   - loadAppJs(env, fetchHandler, { appJsPath, expose }):
 *       Loads the assembled app.js bundle into a Node vm context.
 *   - flushMicrotasks(rounds):
 *       Drains pending Promise microtasks deterministically.
 */
"use strict";

const fs = require("fs");
const vm = require("vm");

const COLLAPSE_SENSITIVE_IDS = new Set([
  "panel-tab-qa",
  "panel-tab-dev",
  "panel-tab-ui-designer",
  "panel-tab-ui-grader",
  "boss-agent-core",
  "boss-dialogue-thread",
  "boss-ticket-description",
  "telemetry-table-body",
  "workspaces-body",
  "metrics-body",
]);

function matchesSimpleSelector(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const s = String(selector || "").trim();
  if (!s) return false;
  if (s === "[id]") return Boolean(node.id);
  if (s.startsWith("#")) return node.id === s.slice(1);
  if (s.startsWith(".")) {
    const m = s.match(/^\.([a-zA-Z0-9_-]+)(?:\[([a-zA-Z0-9_-]+)\])?$/);
    if (m) {
      if (!node.classList.contains(m[1])) return false;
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

function setDataAttr(dataset, key, val) {
  if (String(key).startsWith("data-")) {
    const camel = String(key)
      .slice(5)
      .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
    dataset[camel] = String(val);
  }
}

function deleteDataAttr(dataset, key) {
  if (String(key).startsWith("data-")) {
    const camel = String(key)
      .slice(5)
      .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
    delete dataset[camel];
  }
}

function createClassList(node, onChange = null) {
  const getTokens = () =>
    String(node._className || "")
      .split(/\s+/)
      .filter(Boolean);
  const setTokens = (tokens) => {
    node._className = Array.from(new Set(tokens)).join(" ");
    if (typeof onChange === "function") onChange(node);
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

function createBrowserEnv({ viewportWidth = 1440, viewportHeight = 900 } = {}) {
  const byId = new Map();
  let currentWindowScrollX = 0;
  let currentWindowScrollY = 0;
  let minWindowScrollYDuringPoll = null;
  let trackingWindowFloor = false;
  let activeSelection = { anchorNode: null, isCollapsed: true };
  const scrollToCalls = [];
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
      get id() { return this._id; },
      set id(val) {
        if (this._id && byId.get(this._id) === this) byId.delete(this._id);
        this._id = String(val || "");
        if (this._id) byId.set(this._id, this);
      },
      get isConnected() { return Boolean(this._isConnected); },
      get className() { return this._className; },
      set className(val) { this._className = String(val || ""); },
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
        setDataAttr(this.dataset, k, v);
      },
      getAttribute(k) {
        if (k === "id") return this._id || null;
        if (k === "class") return this._className || null;
        return attrs.has(String(k)) ? attrs.get(String(k)) : null;
      },
      removeAttribute(k) {
        attrs.delete(String(k));
        deleteDataAttr(this.dataset, k);
      },
      hasAttribute(k) {
        return attrs.has(String(k));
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
          if (
            this._isConnected &&
            this.childNodes.length === 0 &&
            COLLAPSE_SENSITIVE_IDS.has(this.id)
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
  for (const [id, tag, cls] of [
    ["telemetry-disclosure-bar", "div", "table-disclosure-bar hidden"],
    ["metrics-body", "div", ""],
    ["workspaces-body", "div", ""],
    ["workloads-list", "div", "workloads-list"],
    ["panel-containers", "section", "panel"],
  ]) {
    ensureId(id, tag, cls, overviewPanel);
  }
  ensureId("containers-body", "div", "", byId.get("panel-containers"));

  const bossPanel = ensureId("panel-tab-boss", "section", "tab-panel hidden", body);
  const bossTicketsPanel = ensureId("boss-tickets-panel", "section", "panel", bossPanel);
  for (const [id, tag, cls] of [
    ["boss-tickets-status-bar", "div", ""],
    ["boss-ticket-list", "div", "boss-ticket-list"],
    ["boss-ticket-list-disclosure", "div", "table-disclosure-bar hidden"],
    ["boss-dialogue-empty", "div", ""],
  ]) {
    ensureId(id, tag, cls, bossTicketsPanel);
  }
  const bossDetail = ensureId("boss-dialogue-detail", "div", "hidden", bossTicketsPanel);
  for (const [id, tag, cls] of [
    ["boss-ticket-key", "span", ""],
    ["boss-ticket-project", "span", ""],
    ["boss-ticket-type", "span", ""],
    ["boss-ticket-status", "span", ""],
    ["boss-ticket-title", "h3", ""],
    ["boss-ticket-branch-row", "div", "hidden"],
    ["boss-start-crew-btn", "button", ""],
    ["boss-crew-status-badge", "span", ""],
    ["boss-crew-stepper", "div", "hidden"],
    ["boss-crew-log-box", "div", "hidden"],
    ["boss-ticket-description", "div", "md-prose"],
    ["boss-ticket-description-actions", "div", ""],
    ["boss-dialogue-mode-chat", "button", ""],
    ["boss-dialogue-mode-all", "button", ""],
    ["boss-dialogue-heading", "h4", ""],
    ["boss-dialogue-triage-status", "span", "hidden"],
    ["boss-dialogue-count", "span", ""],
    ["boss-dialogue-disclosure-bar", "div", "hidden"],
    ["boss-dialogue-thread", "ol", "boss-dialogue-thread"],
    ["boss-dialogue-error", "div", "hidden"],
  ]) {
    ensureId(id, tag, cls, bossDetail);
  }
  ensureId("boss-crew-stepper-list", "ol", "", byId.get("boss-crew-stepper"));
  const logDetails = ensureId("boss-crew-log-details", "details", "", byId.get("boss-crew-log-box"));
  ensureId("boss-crew-log-meta", "span", "", logDetails);
  ensureId("boss-crew-log-tail", "pre", "boss-crew-log mono", logDetails);
  const bossAgentDetails = ensureId("boss-agent-details", "details", "", bossPanel);
  ensureId("boss-agent-details-meta", "span", "", bossAgentDetails);
  ensureId("boss-agent-core", "div", "", bossAgentDetails);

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
    querySelector(sel) { return body.querySelector(sel); },
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
    createElement(tag) { return createNode(tag); },
    createDocumentFragment() { return createNode("#fragment"); },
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
    get scrollX() { return currentWindowScrollX; },
    get scrollY() { return currentWindowScrollY; },
    get pageXOffset() { return currentWindowScrollX; },
    get pageYOffset() { return currentWindowScrollY; },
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
      return { matches: query.includes("max-width: 767px") && viewportWidth <= 767 };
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
    ensureId,
    createNode,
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

function createSimpleNode(
  tag,
  id = "",
  {
    onInnerHtmlWrite = null,
    clientWidth = 1200,
    clientHeight = 100,
    getClientWidth = null,
    isHidden = null,
    onClassListChange = null,
  } = {}
) {
  const attrs = new Map();
  const listeners = new Map();
  const hiddenNow = (n) => typeof isHidden === "function" && Boolean(isHidden(n));
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    nodeType: 1,
    id,
    hidden: false,
    _className: "",
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    _textContent: "",
    _scrollLeft: 0,
    _scrollTop: 0,
    clientHeight,
    get clientWidth() {
      if (hiddenNow(this)) return 0;
      return typeof getClientWidth === "function" ? getClientWidth(this) : clientWidth;
    },
    get scrollWidth() {
      if (hiddenNow(this)) return 0;
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() {
      return hiddenNow(this) ? 0 : this._scrollLeft;
    },
    set scrollLeft(v) {
      if (hiddenNow(this)) {
        this._scrollLeft = 0;
        return;
      }
      this._scrollLeft = Math.max(0, Number(v) || 0);
    },
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) { this._scrollTop = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      this._textContent = String(v == null ? "" : v);
      this.childNodes = [];
    },
    get innerHTML() { return ""; },
    set innerHTML(v) {
      if (typeof onInnerHtmlWrite === "function") onInnerHtmlWrite(v, this);
    },
    get className() { return this._className; },
    set className(v) { this._className = String(v || ""); },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "class") this._className = String(v);
      setDataAttr(this.dataset, k, v);
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
      deleteDataAttr(this.dataset, k);
    },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) {
      this.childNodes = [];
      items.forEach((item) => this.appendChild(item));
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      for (const fn of listeners.get(type) || []) fn(event);
    },
    getBoundingClientRect() {
      return {
        left: 0,
        top: 0,
        right: this.clientWidth,
        bottom: this.clientHeight,
        width: this.clientWidth,
        height: this.clientHeight,
      };
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.childNodes || []) {
          if (matchesSelectorList(ch, sel)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    focus() {},
    scrollIntoView() {},
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
  };
  node.classList = createClassList(node, onClassListChange);
  return node;
}

const DEFAULT_HQ_EXPORTS = [
  "state",
  "els",
  "setActiveTab",
  "renderAgentView",
  "renderAgents",
  "renderBossTicketDetail",
  "renderBossTicketList",
  "renderBossTicketsOverview",
  "renderBossCrewControls",
  "selectBossTicket",
  "refreshDashboard",
  "refreshTelemetryOnly",
  "snapshotScrollPositions",
  "restoreScrollPositions",
];

function loadAppJs(env, fetchHandler, { appJsPath, expose = DEFAULT_HQ_EXPORTS } = {}) {
  const raw = fs.readFileSync(appJsPath, "utf8");
  const patched = raw.replace(
    /(\}\)\(\);\s*)$/,
    `\nwindow.__hq = { ${expose.join(", ")} };\n$1`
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

async function flushMicrotasks(rounds = 6) {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((r) => setImmediate(r));
  }
}

module.exports = {
  createBrowserEnv,
  createSimpleNode,
  loadAppJs,
  flushMicrotasks,
};
