/**
 * Reusable Boss-panel fake-DOM harness for nostromo-hq Node.js frontend tests
 * (reopen ticket, rerun crew, friction banner, and async race probes).
 *
 * Exports:
 *   - MockClassList
 *   - MockElement
 *   - createBossMockDom({ autoCreateOnGetById, extraNodes }):
 *       Returns { byId, register, tabButtons, documentMock, MockElement, MockClassList }.
 */
"use strict";

class MockClassList {
  constructor(owner) {
    this._owner = owner;
    this._set = new Set();
  }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _syncToOwner() {
    this._owner._className = Array.from(this._set).join(" ");
  }
  add(...names) {
    for (const n of names) if (n) this._set.add(n);
    this._syncToOwner();
  }
  remove(...names) {
    for (const n of names) this._set.delete(n);
    this._syncToOwner();
  }
  toggle(name, force) {
    const next = force === undefined ? !this._set.has(name) : Boolean(force);
    if (next) this._set.add(name);
    else this._set.delete(name);
    this._syncToOwner();
    return next;
  }
  contains(name) {
    return this._set.has(name);
  }
}

const DEFAULT_BOSS_NODES = [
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
  ["overview-active-crews-notice", "div", "alert-banner hidden"],
  ["overview-active-crews-grid", "div"],
  ["boss-active-crews", "section"],
  ["boss-active-crews-dot", "span"],
  ["boss-active-crews-summary", "span"],
  ["boss-active-crews-badge", "span"],
  ["boss-active-crews-notice", "div", "alert-banner hidden"],
  ["boss-active-crews-grid", "div"],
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
  ["boss-rerun-done-wrap", "div", "boss-rerun-done-wrap hidden"],
  ["boss-rerun-done-btn", "button", "btn-ghost boss-rerun-done-btn"],
  ["boss-rerun-done-confirm", "div", "boss-rerun-done-confirm hidden"],
  ["boss-rerun-done-confirm-btn", "button", "boss-rerun-done-confirm-btn"],
  ["boss-rerun-done-cancel-btn", "button", "boss-rerun-done-cancel-btn"],
  ["boss-crew-skip-toggle", "label"],
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span", "badge badge-neutral"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol", "crew-stepper-list"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-friction-cta", "div", "crew-friction-cta hidden"],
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
  ["boss-dialogue-triage-status", "span", "hidden"],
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
  ["workloads-summary", "span"],
  ["workloads-user", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["workloads-list", "div"],
  ["workloads-body", "div"],
  ["count-pytest", "span"],
  ["count-chromium", "span"],
  ["count-podman", "span"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["kpi-total-runs", "span"],
  ["kpi-ok-pass", "span"],
  ["kpi-ok-pass-detail", "span"],
  ["kpi-fail-runs", "span"],
  ["kpi-fail-detail", "span"],
  ["kpi-pass-rate", "span"],
  ["kpi-success-rate", "span"],
  ["kpi-card-shipped", "div"],
  ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"],
  ["kpi-card-velocity", "div"],
  ["kpi-velocity-value", "span"],
  ["kpi-velocity-sub", "span"],
  ["kpi-card-gates", "div"],
  ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"],
  ["kpi-card-friction", "div"],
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
];

function createBossMockDom({ autoCreateOnGetById = false, extraNodes = [] } = {}) {
  const byId = Object.create(null);
  const docListeners = Object.create(null);

  class MockElement {
    constructor(tag, id = "") {
      this.nodeType = 1;
      this.tagName = String(tag || "div").toUpperCase();
      this.id = id;
      this._className = "";
      this.classList = new MockClassList(this);
      this.attrs = Object.create(null);
      this.dataset = Object.create(null);
      this.style = Object.create(null);
      this.children = [];
      this.parentNode = null;
      this.listeners = Object.create(null);
      this.disabled = false;
      this.hidden = false;
      this.checked = false;
      this.open = false;
      this.value = "";
      this.type = "";
      this.scrollTop = 0;
      this.scrollHeight = 0;
      this._textContent = "";
      this.focusedCount = 0;
    }
    get className() {
      return this._className;
    }
    set className(val) {
      this._className = String(val || "");
      this.classList._syncFromString(this._className);
    }
    get textContent() {
      if (this.children.length > 0 && !this._textContent) {
        return this.children.map((c) => c.textContent).join("");
      }
      return this._textContent;
    }
    set textContent(val) {
      this._textContent = String(val ?? "");
      this.children = [];
    }
    get firstChild() {
      return this.children[0] || null;
    }
    get childNodes() {
      return this.children;
    }
    appendChild(child) {
      if (!child) return child;
      if (child.tagName === "#FRAGMENT") {
        for (const grand of child.children) {
          grand.parentNode = this;
          this.children.push(grand);
        }
        child.children = [];
        return child;
      }
      child.parentNode = this;
      this.children.push(child);
      if (child.id) byId[child.id] = child;
      return child;
    }
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
      }
      return child;
    }
    setAttribute(k, v) {
      this.attrs[k] = String(v);
      if (k === "class") this.className = v;
      if (k === "id") {
        this.id = String(v);
        byId[this.id] = this;
      }
    }
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
    }
    hasAttribute(k) {
      return Object.prototype.hasOwnProperty.call(this.attrs, k);
    }
    removeAttribute(k) {
      delete this.attrs[k];
    }
    addEventListener(type, fn) {
      if (!this.listeners[type]) this.listeners[type] = [];
      this.listeners[type].push(fn);
    }
    click() {
      if (this.disabled) return;
      const fns = this.listeners.click || [];
      for (const fn of fns) fn({ type: "click", target: this, preventDefault() {} });
    }
    focus() {
      this.focusedCount += 1;
      documentMock.activeElement = this;
    }
    querySelector(selector) {
      const all = this.querySelectorAll(selector);
      return all[0] || null;
    }
    querySelectorAll(selector) {
      const results = [];
      const walk = (node) => {
        for (const child of node.children) {
          if (selector === "button" && child.tagName === "BUTTON") results.push(child);
          else if (
            selector.startsWith(".") &&
            child.classList &&
            child.classList.contains(selector.slice(1))
          ) {
            results.push(child);
          }
          walk(child);
        }
      };
      walk(this);
      return results;
    }
    closest() {
      return null;
    }
    getBoundingClientRect() {
      return { top: 0, left: 0, right: 120, bottom: 36, width: 120, height: 36 };
    }
  }

  function register(id, tag = "div", cls = "") {
    const node = new MockElement(tag, id);
    if (cls) node.className = cls;
    byId[id] = node;
    return node;
  }

  for (const [id, tag, cls] of [...DEFAULT_BOSS_NODES, ...extraNodes]) {
    register(id, tag, cls);
  }

  const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
    const b = register(`tab-${t}`, "button", "tab-btn");
    b.dataset.tab = t;
    return b;
  });

  const documentMock = {
    activeElement: null,
    body: new MockElement("body"),
    documentElement: new MockElement("html"),
    getElementById(id) {
      if (!byId[id] && autoCreateOnGetById) register(id, "div");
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
      n.nodeType = 3;
      n.textContent = String(text ?? "");
      return n;
    },
    addEventListener(type, fn) {
      if (!docListeners[type]) docListeners[type] = [];
      docListeners[type].push(fn);
    },
    dispatchKeydown(key) {
      const evt = {
        key,
        target: documentMock.activeElement || documentMock.body,
        defaultPrevented: false,
        isComposing: false,
        keyCode: 0,
        repeat: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        preventDefault() {
          this.defaultPrevented = true;
        },
      };
      for (const fn of docListeners.keydown || []) fn(evt);
      return evt;
    },
  };

  return { byId, register, tabButtons, documentMock, MockElement, MockClassList };
}

module.exports = {
  MockClassList,
  createBossMockDom,
};
