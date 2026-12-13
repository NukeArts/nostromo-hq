"""Tests for TKT-0029: Clickable TKT-XXXX chips, .agent-board/*.md jump links & #boss/TKT-XXXX."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
)


class _HtmlAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map and tag != "title":
            self.title_attrs.append((tag, attr_map["title"] or ""))


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


def _find_node_binary() -> str:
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
    raise AssertionError("Node.js runtime not found for DOM harness verification")


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def _extract_media_block(css: str, media_query: str) -> str:
    marker = f"@media {media_query}"
    start = css.index(marker)
    brace_start = css.index("{", start)
    depth = 0
    for idx in range(brace_start, len(css)):
        ch = css[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[brace_start + 1 : idx]
    raise AssertionError(f"Unbalanced braces for {marker}")


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    cleaned = hex_color.lstrip("#")
    return (
        float(int(cleaned[0:2], 16)),
        float(int(cleaned[2:4], 16)),
        float(int(cleaned[4:6], 16)),
    )


def _blend_rgba(
    fg_rgb: tuple[float, float, float], alpha: float, bg_rgb: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        fg_rgb[0] * alpha + bg_rgb[0] * (1.0 - alpha),
        fg_rgb[1] * alpha + bg_rgb[1] * (1.0 - alpha),
        fg_rgb[2] * alpha + bg_rgb[2] * (1.0 - alpha),
    )


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    def _lin(ch: float) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = _lin(rgb[0]), _lin(rgb[1]), _lin(rgb[2])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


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
    setTimeout: (fn) => { return 1; },
    clearTimeout: () => {},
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


def test_static_v24_cache_busting_security_hygiene_and_wcag_aa_contrast(tmp_path: Path) -> None:
    """AC-4, AC-5, DES-1..DES-3, DES-8: content-hash parity, zero innerHTML/title, CSS & WCAG AA."""
    client = _make_client(tmp_path)
    root = client.get("/")
    assert root.status_code == 200
    assert root.headers.get("cache-control") == "no-cache"

    parser = _HtmlAuditParser()
    parser.feed(root.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.title_attrs == []

    for versioned, bare in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_v = client.get(versioned)
        r_b = client.get(bare)
        assert r_v.status_code == 200
        assert r_b.status_code == 200
        assert r_v.headers.get("cache-control") == "no-cache"
        assert r_b.headers.get("cache-control") == "no-cache"
        assert r_v.text == r_b.text
        assert versioned == f"{bare}?v={hashlib.sha256(r_b.content).hexdigest()[:8]}"

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Zero unsafe innerHTML sinks & zero native title="..." assignments
    assert "innerHTML" not in js
    assert re.search(r'\.title\s*=\s*["\']|\bsetAttribute\(\s*["\']title["\']', js) is None

    # Core interactive token CSS mechanics (DES-1, DES-2, DES-3, DES-5, DES-8)
    btn_reset = _extract_css_rule_block(css, "button.note-token-link")
    assert "appearance: none;" in btn_reset
    assert "display: inline;" in btn_reset
    assert "cursor: pointer;" in btn_reset
    assert "text-decoration: underline;" in btn_reset
    assert "text-underline-offset: 2px;" in btn_reset

    focus_block = _extract_css_rule_block(css, ".note-token-link:focus-visible")
    assert "outline: 2px solid var(--accent);" in focus_block

    tkt_link = _extract_css_rule_block(css, ".note-token-ticket.note-token-link")
    assert "rgba(56, 189, 248, 0.14)" in tkt_link
    assert "white-space: nowrap;" in tkt_link
    assert "#1763b0" not in tkt_link and "var(--accent-strong)" not in tkt_link

    art_link = _extract_css_rule_block(css, ".note-token-artifact.note-token-link")
    assert "#d8b4fe" in art_link
    assert "rgba(168, 85, 247, 0.14)" in art_link
    assert "#1763b0" not in art_link and "var(--accent-strong)" not in art_link

    # Scroll margin landing targets (DES-6, DES-7)
    for sel in (
        ".boss-dialogue-detail",
        ".boss-mobile-detail-bar",
        "#boss-agent-details",
        ".agent-artifact-panel",
    ):
        assert "scroll-margin-top: 12px;" in _extract_css_rule_block(css, sel)

    # Reduced motion includes .note-token-link
    reduced_css = _extract_media_block(css, "(prefers-reduced-motion: reduce)")
    assert ".note-token-link" in reduced_css

    # Boss dialogue selector parity & artifact wrapping
    assert "font-size: 0.82em;" in _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body button.note-token-link"
    )
    assert "overflow-wrap: anywhere;" in _extract_css_rule_block(
        css,
        "#boss-dialogue-thread .boss-dialogue-msg-body button.note-token-artifact.note-token-link",
    )

    # Mobile <= 640px padding, wrapping, and comfortable prose line-height
    mobile_css = _extract_media_block(css, "(max-width: 640px)")
    assert "padding: 3px 7px;" in mobile_css
    assert "overflow-wrap: anywhere;" in _extract_css_rule_block(
        mobile_css, "button.note-token-artifact.note-token-link"
    )
    assert "line-height: 1.65;" in mobile_css

    # Crew-friction solid chip overrides
    assert "#24162c" in _extract_css_rule_block(
        css, ".crew-friction.is-danger .note-token-artifact"
    )
    assert "#241a2b" in _extract_css_rule_block(css, ".crew-friction.is-warn .note-token-artifact")

    # Programmatic WCAG AA (>= 4.5:1, target >= 6.5:1) across all 5 dark surfaces
    surfaces = {
        "canvas": _hex_to_rgb("#0b1017"),
        "input": _hex_to_rgb("#0e151f"),
        "panel": _hex_to_rgb("#121a24"),
        "card": _hex_to_rgb("#182231"),
        "hover": _hex_to_rgb("#1d293b"),
    }
    chip_states = {
        "ticket-default": (_hex_to_rgb("#7dd3fc"), (56.0, 189.0, 248.0), 0.14),
        "ticket-hover": (_hex_to_rgb("#e0f2fe"), (56.0, 189.0, 248.0), 0.24),
        "artifact-default": (_hex_to_rgb("#d8b4fe"), (168.0, 85.0, 247.0), 0.14),
        "artifact-hover": (_hex_to_rgb("#f3e8ff"), (168.0, 85.0, 247.0), 0.24),
    }
    for surf_name, surf_rgb in surfaces.items():
        for state_name, (fg_rgb, tint_rgb, alpha) in chip_states.items():
            ratio = _contrast_ratio(fg_rgb, _blend_rgba(tint_rgb, alpha, surf_rgb))
            assert ratio >= 6.5, f"Contrast too low for {state_name} on {surf_name}: {ratio:.2f}:1"

    # Crew-friction solid dark overrides
    for label, fg_hex, bg_hex in (
        ("friction-danger-ticket", "#7dd3fc", "#161d2b"),
        ("friction-warn-ticket", "#7dd3fc", "#18232d"),
        ("friction-danger-artifact", "#e9d5ff", "#24162c"),
        ("friction-warn-artifact", "#e9d5ff", "#241a2b"),
    ):
        ratio = _contrast_ratio(_hex_to_rgb(fg_hex), _hex_to_rgb(bg_hex))
        assert ratio >= 9.0, f"Contrast too low for {label}: {ratio:.2f}:1"


def test_node_dom_all_four_surfaces_ticket_and_artifact_tokens_and_exclusions(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4, AC-5: All 4 surfaces render jump buttons with exclusions & clamping."""
    js_path = materialized_app_js_path()
    script = r"""
(async () => {
  const h = createDomHarness();
  const isJumpBtn = (n) => n.tagName === "BUTTON" && n.classList.contains("note-token-link");

  // 1. Overview Agent Telemetry (concise + clamped expanded + multiline markdown)
  h.hq.renderTelemetry({
    status: "ok",
    total_runs: 3,
    filtered_runs: 3,
    available_projects: ["nostromo-hq"],
    available_roles: ["dev", "qa"],
    available_crews: ["Crew 2"],
    available_statuses: ["ok", "pass"],
    runs: [
      {
        ts: "2026-12-12T15:00:00+01:00",
        project: "nostromo-hq",
        role: "dev",
        crew: "Crew 2",
        status: "ok",
        notes:
          "TKT-0029 C1 (ab12cd3): follows TKT-0018; updated .agent-board/DEV_HANDOFF.md " +
          "and `QA_REPORT.md` (not docs/SPEC.md or QA_REPORT.md.bak); 456/456 pytest pass.",
      },
      {
        ts: "2026-12-12T14:55:00+01:00",
        project: "nostromo-hq",
        role: "qa",
        crew: "Crew 2",
        status: "pass",
        notes:
          "QA Cycle 1 for TKT-0029: verified SPEC.md, .agent-board/DESIGN.md, and " +
          "`TKT-0015`; ignored docs/SPEC.md, src/SPEC.md, MY_SPEC.md, and QA_REPORT.md.bak; " +
          "confirmed clamp safety and full suite 460/460 pytest pass.",
      },
      {
        ts: "2026-12-12T14:50:00+01:00",
        project: "nostromo-hq",
        role: "boss",
        crew: "Crew 1",
        status: "ok",
        notes:
          "- Checked `TKT-0029` and `.agent-board/UI_GRADE.md`\n" +
          "- Link [TKT-0099 SPEC.md](https://example.com) must stay plain\n" +
          "```txt\nTKT-0088 SPEC.md\n```",
      },
    ],
  });

  const ovRows = h.byId["telemetry-table-body"].children;
  assert.strictEqual(ovRows.length, 3);

  // Row 0: lead TKT-0029 button + inline TKT-0018 button + artifact buttons; zero false positives
  const row0Btns = h.findAll(ovRows[0], isJumpBtn);
  const row0Meta = row0Btns.map((b) => ({
    text: b.textContent,
    cls: b.className,
    type: b.type,
    ticketKey: b.getAttribute("data-ticket-key"),
    artifact: b.getAttribute("data-artifact"),
    project: b.getAttribute("data-project"),
    tooltip: b.getAttribute("data-tooltip"),
    aria: b.getAttribute("aria-label"),
    hasTitle: b.hasAttribute("title"),
  }));
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === "TKT-0029" &&
        m.cls.includes("note-lead-ticket") &&
        m.ticketKey === "TKT-0029"
    )
  );
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === "TKT-0018" &&
        m.ticketKey === "TKT-0018" &&
        m.tooltip === "Open TKT-0018 in Boss tab"
    )
  );
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === ".agent-board/DEV_HANDOFF.md" &&
        m.artifact === "DEV_HANDOFF.md" &&
        m.project === "nostromo-hq" &&
        m.tooltip === "Open DEV_HANDOFF.md for nostromo-hq in Dev tab"
    )
  );
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === "QA_REPORT.md" &&
        m.artifact === "QA_REPORT.md" &&
        m.tooltip === "Open QA_REPORT.md for nostromo-hq in QA tab"
    )
  );
  assert.ok(row0Meta.every((m) => m.type === "button" && !m.hasTitle && m.tooltip === m.aria));
  assert.ok(!row0Meta.some((m) => m.text.includes("docs/SPEC") || m.text.includes(".bak")));

  // Row 1: Expand Show more -> verify expanded structured tokens + exclusions
  const row1Toggle = h.findAll(ovRows[1], (n) => n.classList.contains("btn-text-toggle"))[0];
  assert.ok(row1Toggle, "Row 1 should be clamped with Show more");
  row1Toggle.click();
  const row1Struct = h.findAll(ovRows[1], (n) => n.classList.contains("note-structured"))[0];
  const row1ExpandedBtns = h.findAll(row1Struct, isJumpBtn);
  const row1ExpTexts = row1ExpandedBtns.map((b) => b.textContent);
  assert.ok(row1ExpTexts.includes("TKT-0029"));
  assert.ok(row1ExpTexts.includes("TKT-0015"));
  assert.ok(row1ExpTexts.includes("SPEC.md"));
  assert.ok(row1ExpTexts.includes(".agent-board/DESIGN.md"));
  assert.strictEqual(
    row1ExpandedBtns.filter((b) => b.textContent === "SPEC.md").length,
    1,
    "docs/SPEC.md, src/SPEC.md, MY_SPEC.md must not become SPEC.md buttons"
  );
  assert.ok(!row1ExpTexts.some((t) => t.includes("QA_REPORT")));

  // Row 2: Expanded multiline markdown -> links and <pre> fences never get nested <button>
  const row2Toggle = h.findAll(ovRows[2], (n) => n.classList.contains("btn-text-toggle"))[0];
  if (row2Toggle) row2Toggle.click();
  const row2Struct = h.findAll(ovRows[2], (n) => n.classList.contains("note-structured"))[0];
  const row2AnchorBtns = h.findAll(row2Struct, (n) => n.tagName === "A")
    .flatMap((a) => h.findAll(a, (n) => n.tagName === "BUTTON"));
  const row2PreBtns = h.findAll(row2Struct, (n) => n.tagName === "PRE")
    .flatMap((p) => h.findAll(p, (n) => n.tagName === "BUTTON"));
  assert.strictEqual(row2AnchorBtns.length, 0, "Zero buttons inside <a>");
  assert.strictEqual(row2PreBtns.length, 0, "Zero buttons inside <pre>");
  const row2LinkBtns = h.findAll(row2Struct, isJumpBtn).map((b) => b.textContent);
  assert.ok(row2LinkBtns.includes("TKT-0029"));
  assert.ok(row2LinkBtns.includes(".agent-board/UI_GRADE.md"));
  assert.ok(!row2LinkBtns.includes("TKT-0088"));
  assert.ok(!row2LinkBtns.includes("TKT-0099"));

  // 2. Agent tab: Latest Activity & Run History
  const qaNote =
    "TKT-0029 PASS: wrote .agent-board/QA_REPORT.md & checked SPEC.md (not docs/SPEC.md).";
  h.hq.renderAgents({
    status: "ok",
    agents: [
      {
        role: "qa",
        label: "QA",
        artifact_filename: "QA_REPORT.md",
        total_runs: 1,
        ok_count: 0,
        pass_count: 1,
        fail_count: 0,
        success_rate_percent: 100,
        is_running: false,
        latest_status: "pass",
        artifacts: [],
        active_processes: [],
        active_containers: [],
        latest_run: {
          ts: "2026-12-12T15:01:00+01:00",
          project: "nostromo-hq",
          role: "qa",
          status: "pass",
          notes: qaNote,
        },
        runs: [
          {
            ts: "2026-12-12T15:01:00+01:00",
            project: "nostromo-hq",
            role: "qa",
            status: "pass",
            notes: qaNote,
          },
        ],
      },
    ],
  });

  const qaPanel = h.byId["panel-tab-qa"];
  const latestBox = h.findAll(qaPanel, (n) => n.classList.contains("agent-latest-box"))[0];
  const latestBtns = h.findAll(latestBox, isJumpBtn).map((b) => [
    b.textContent,
    b.getAttribute("data-tooltip"),
  ]);
  assert.deepStrictEqual(latestBtns, [
    ["TKT-0029", "Open TKT-0029 in Boss tab"],
    [".agent-board/QA_REPORT.md", "Open QA_REPORT.md for nostromo-hq in QA tab"],
    ["SPEC.md", "Open SPEC.md for nostromo-hq in Boss tab"],
  ]);

  const historyPanel = h.findAll(qaPanel, (n) => n.classList.contains("agent-activity-panel"))[0];
  const historyBtns = h.findAll(historyPanel, isJumpBtn).map((b) => b.textContent);
  assert.deepStrictEqual(historyBtns, ["TKT-0029", ".agent-board/QA_REPORT.md", "SPEC.md"]);

  // 3. Boss Dialogue & Full Timeline (bare + standalone backticked + exclusions)
  h.hq.state.bossDialogueMode = "all";
  h.hq.renderBossTicketDetail({
    id: 29,
    ticket_key: "TKT-0029",
    project: "nostromo-hq",
    type: "feature",
    status: "in_progress",
    title: "Clickable chips",
    description: "Initial desc",
    context: [
      {
        id: 1,
        role: "boss",
        kind: "comment",
        created_at: "2026-12-12T15:02:00+01:00",
        content: [
          "Review TKT-0018 and `TKT-0015`, plus .agent-board/SPEC.md, `DEV_HANDOFF.md`, " +
            "and UI_GRADE.md.",
          "Keep `TKT-0018 SPEC.md` as static code, ignore docs/SPEC.md and QA_REPORT.md.bak " +
            "and [SPEC.md](file:///repo/.agent-board/SPEC.md) and " +
            "[TKT-0077 QA_REPORT.md](https://example.com).",
          "",
          "```md",
          "TKT-0066 .agent-board/DESIGN.md",
          "```",
        ].join("\n"),
      },
    ],
  });

  const thread = h.byId["boss-dialogue-thread"];
  const dlgBtns = h.findAll(thread, isJumpBtn);
  assert.deepStrictEqual(
    dlgBtns.map((b) => [
      b.textContent,
      b.getAttribute("data-ticket-key"),
      b.getAttribute("data-artifact"),
      b.getAttribute("data-project"),
    ]),
    [
      ["TKT-0018", "TKT-0018", null, null],
      ["TKT-0015", "TKT-0015", null, null],
      [".agent-board/SPEC.md", null, "SPEC.md", "nostromo-hq"],
      ["DEV_HANDOFF.md", null, "DEV_HANDOFF.md", "nostromo-hq"],
      ["UI_GRADE.md", null, "UI_GRADE.md", "nostromo-hq"],
    ]
  );
  // Zero nested buttons inside <a> or <pre>
  const dlgAnchorBtns = h.findAll(thread, (n) => n.tagName === "A")
    .flatMap((a) => h.findAll(a, (n) => n.tagName === "BUTTON"));
  const dlgPreBtns = h.findAll(thread, (n) => n.tagName === "PRE")
    .flatMap((p) => h.findAll(p, (n) => n.tagName === "BUTTON"));
  assert.strictEqual(dlgAnchorBtns.length, 0);
  assert.strictEqual(dlgPreBtns.length, 0);

  // Clicking a token button stops propagation so parent click listeners do not fire
  let parentClicked = 0;
  ovRows[0].addEventListener("click", () => { parentClicked += 1; });
  row0Btns[0].click();
  assert.strictEqual(parentClicked, 0, "Clicking token button must stopPropagation()");

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);
  console.log(JSON.stringify({ ok: true, row0Count: row0Btns.length, dlgCount: dlgBtns.length }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, js_path, script)
    assert res["ok"] is True


def test_node_dom_ticket_chip_jump_deep_link_routing_and_edge_cases(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-5 (GÖDEL a,b,c,f,g): Ticket jump, filter reset, list expand, races, mobile."""
    js_path = materialized_app_js_path()
    script = r"""
(async () => {
  // Build 10 tickets so ticket #10 (TKT-0015) is beyond DEFAULT_BOSS_TICKETS_LIMIT (8)
  const tickets = [];
  for (let i = 1; i <= 10; i += 1) {
    const num = i === 10 ? 15 : i;
    const key = `TKT-${String(num).padStart(4, "0")}`;
    tickets.push({
      id: num,
      ticket_key: key,
      project: "nostromo-hq",
      type: "feature",
      status: i === 10 ? "done" : "open",
      title: `Ticket ${key} title`,
      branch: `feat/${key}`,
    });
  }

  let slowResolve15 = null;
  let delayTicket15 = false;

  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            generated_at: "2026-12-12T15:05:00+01:00",
            git_commit: "eeea5bf",
            metrics: { status: "ok" },
            workspaces: { status: "ok", projects: [] },
            telemetry: {
              status: "ok",
              total_runs: 1,
              filtered_runs: 1,
              available_projects: ["nostromo-hq"],
              available_roles: ["dev"],
              available_crews: ["Crew 2"],
              available_statuses: ["ok"],
              runs: [
                {
                  ts: "2026-12-12T15:00:00+01:00",
                  project: "nostromo-hq",
                  role: "dev",
                  status: "ok",
                  notes: "TKT-0015 shipped; also see TKT-0002 and TKT-9999 and TKT-0099.",
                },
              ],
            },
            workloads: { status: "ok", processes: [], containers: [] },
            agents: { status: "ok", agents: [] },
            tickets: {
              status: "ok",
              total: tickets.length,
              by_status: { open: 9, done: 1 },
              tickets,
            },
            crew: { status: "ok", runs: [] },
          };
        },
      };
    }
    const detailMatch = /^\/api\/tickets\/([^/?#]+)$/.exec(u);
    if (detailMatch) {
      const idOrKey = decodeURIComponent(detailMatch[1]);
      if (idOrKey === "15" && delayTicket15) {
        await new Promise((resolve) => { slowResolve15 = resolve; });
      }
      if (idOrKey === "TKT-9999") {
        return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
      }
      if (idOrKey === "TKT-0099") {
        return {
          ok: true,
          status: 200,
          async json() {
            return {
              id: 99,
              ticket_key: "TKT-0099",
              project: "nostromo-hq",
              type: "bug",
              status: "open",
              title: "Direct fetched TKT-0099",
              description: "Fetched directly",
              context: [],
            };
          },
        };
      }
      const found = tickets.find((t) => String(t.id) === idOrKey || t.ticket_key === idOrKey);
      if (found) {
        return {
          ok: true,
          status: 200,
          async json() {
            return { ...found, description: `Desc for ${found.ticket_key}`, context: [] };
          },
        };
      }
      return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
    }
    return { ok: false, status: 404, async json() { return {}; } };
  };

  // 1. Initial load deep-link #boss/tkt-0015/ (lowercase + trailing slash)
  const h = createDomHarness({ initialHash: "#boss/tkt-0015/", fetchImpl });
  const findTicketBtn = (root, key) =>
    h.findAll(root, (n) => n.tagName === "BUTTON" && n.getAttribute("data-ticket-key") === key)[0];
  assert.strictEqual(h.hq.state.activeTab, "boss", "Deep-link activates #boss immediately");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015", "Hash normalized to uppercase");
  assert.strictEqual(
    h.hq.state.pendingDeepLinkTicketKey,
    "TKT-0015",
    "Pending deep-link queued pre-load"
  );

  // Wait for initial refreshDashboard + pending deep-link ticket fetch
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(h.hq.state.pendingDeepLinkTicketKey, null);
  assert.strictEqual(h.hq.state.selectedBossTicketId, 15);
  assert.strictEqual(
    h.hq.state.bossTicketsExpanded,
    true,
    "List auto-expanded for ticket #10 (> 8)"
  );
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0015");
  assert.strictEqual(h.byId["boss-ticket-title"].textContent, "Ticket TKT-0015 title");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015");

  // 2. Top-level tab switch clears /TKT-XXXX from hash
  h.byId["tab-overview"].click();
  assert.strictEqual(h.hq.state.activeTab, "overview");
  assert.strictEqual(h.getCurrentHash(), "#overview");

  // 3. Reset mismatched Boss filter, expand list, verify tooltip lifecycle & re-click
  h.hq.state.bossTicketStatusFilter = "open";
  h.hq.state.bossTicketsExpanded = false;
  const ovRow0 = h.byId["telemetry-table-body"].children[0];
  const tkt15Btn = findTicketBtn(ovRow0, "TKT-0015");
  assert.ok(tkt15Btn, "TKT-0015 button must exist in Overview telemetry");
  tkt15Btn.dispatchEvent({ type: "mouseover", bubbles: true });
  assert.strictEqual(
    h.byId["nostromo-tooltip"].classList.contains("hidden"),
    false,
    "Tooltip opens on hover"
  );
  assert.strictEqual(h.byId["nostromo-tooltip"].textContent, "Open TKT-0015 in Boss tab");
  const scrollsBeforeReclick = h.scrollIntoViewCalls.length;
  tkt15Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015");
  assert.strictEqual(h.hq.state.bossTicketStatusFilter, "", "Mismatched filter reset to All");
  assert.strictEqual(h.hq.state.bossTicketsExpanded, true, "Ticket list auto-expanded");
  assert.strictEqual(
    h.byId["nostromo-tooltip"].classList.contains("hidden"),
    true,
    "Tooltip hidden on click"
  );
  assert.strictEqual(
    h.byId["boss-dialogue-detail"].classList.contains("hidden"),
    false,
    "Re-clicking already-selected ticket must not blank detail"
  );
  assert.ok(
    h.scrollIntoViewCalls.length > scrollsBeforeReclick,
    "Re-clicking still scrolls detail into view"
  );
  assert.strictEqual(
    h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1].opts.behavior,
    "smooth"
  );

  // 4. Reduced motion uses behavior: "auto"
  h.setReducedMotion(true);
  const tkt02Btn = findTicketBtn(ovRow0, "TKT-0002");
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0002");
  assert.strictEqual(h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1].opts.behavior, "auto");
  h.setReducedMotion(false);

  // 5. GÖDEL (b): Stale async race when rapidly clicking TKT-0015 (slow) then TKT-0002 (fast)
  delayTicket15 = true;
  tkt15Btn.click();
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.ok(slowResolve15, "Slow fetch for TKT-0015 should be in flight");
  slowResolve15();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(
    h.byId["boss-ticket-key"].textContent,
    "TKT-0002",
    "Stale TKT-0015 response must not overwrite TKT-0002"
  );
  delayTicket15 = false;

  // 6. GÖDEL (a): Missing ticket TKT-9999 (404) -> calm notice, preserves selection
  const tkt9999Btn = findTicketBtn(ovRow0, "TKT-9999");
  tkt9999Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(
    h.hq.state.selectedBossTicketId,
    2,
    "404 must not corrupt existing selected ticket"
  );
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));
  assert.strictEqual(h.byId["boss-tickets-notice"].classList.contains("hidden"), false);

  // Direct fetch succeeds for TKT-0099 not in cached list and clears stale TKT-9999 notice
  const tkt0099Btn = findTicketBtn(ovRow0, "TKT-0099");
  tkt0099Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0099");
  assert.strictEqual(
    h.byId["boss-tickets-notice"].classList.contains("hidden"),
    true,
    "Stale TKT-9999 not-found notice must clear after selecting valid TKT-0099"
  );
  assert.strictEqual(h.byId["boss-tickets-notice"].textContent, "");

  // When underlying tickets list has an offline error, clearing a transient 404 restores it
  const prevLatestTickets = h.hq.state.latestTickets;
  h.hq.state.latestTickets = {
    ...prevLatestTickets,
    status: "unavailable",
    error: "Tickets service offline",
  };
  tkt9999Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-tickets-notice"].classList.contains("hidden"), false);
  assert.strictEqual(h.byId["boss-tickets-notice"].textContent, "Tickets service offline");
  h.hq.state.latestTickets = prevLatestTickets;
  h.hq.renderBossTicketsOverview(prevLatestTickets);
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // 7. hashchange routing: #qa, #boss/tkt-0015, and XSS malformed hash #boss/TKT-<img onerror=...>
  h.triggerHashChange("#qa");
  assert.strictEqual(h.hq.state.activeTab, "qa");
  h.triggerHashChange("#boss/tkt-0015");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0015");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015");

  h.triggerHashChange("#boss/TKT-<img onerror=alert(1)>");
  assert.strictEqual(
    h.hq.state.activeTab,
    "overview",
    "Malformed XSS hash safely falls back to #overview"
  );

  // 8. GÖDEL (g): Mobile < 768px drill-down + Back-to-tickets return flow
  h.setViewportWidth(390);
  h.byId["tab-overview"].click();
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "detail");
  assert.strictEqual(h.byId["boss-mobile-detail-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(
    h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1].id,
    "boss-mobile-detail-bar"
  );

  h.byId["boss-mobile-back-btn"].click();
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "list");

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);
  console.log(JSON.stringify({ ok: true, scrolls: h.scrollIntoViewCalls.length }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, js_path, script)
    assert res["ok"] is True


def test_node_dom_board_artifact_jump_navigation_and_fallbacks(tmp_path: Path) -> None:
    """AC-3, AC-5 (GÖDEL e): Clicking board artifacts, Report switch, project & fallback."""
    js_path = materialized_app_js_path()
    script = r"""
(async () => {
  const mkAgent = (role, label, filename, projects) => ({
    role,
    label,
    artifact_filename: filename,
    total_runs: 1,
    ok_count: 1,
    pass_count: 0,
    fail_count: 0,
    success_rate_percent: 100,
    is_running: false,
    latest_status: "ok",
    active_processes: [],
    active_containers: [],
    artifacts: projects.map((p) => ({
      project: p,
      relative_path: `.agent-board/${filename}`,
      content: `# ${filename} for ${p}`,
      line_count: 1,
      size_bytes: 24,
      truncated: false,
      updated_at: "2026-12-12T15:00:00+01:00",
    })),
    runs: [],
  });

  const h = createDomHarness();
  const findArtBtn = (root, name) =>
    h.findAll(root, (n) => n.tagName === "BUTTON" && n.getAttribute("data-artifact") === name)[0];

  h.hq.renderAgents({
    status: "ok",
    agents: [
      mkAgent("boss", "Boss", "SPEC.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("ui-designer", "UI-Designer", "DESIGN.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("dev", "Dev", "DEV_HANDOFF.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("qa", "QA", "QA_REPORT.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("ui-grader", "UI-Grader", "UI_GRADE.md", ["alpha-repo"]),
    ],
  });

  // Put all roles onto "history" view and select "alpha-repo" first
  for (const r of ["boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    h.hq.state.agentActiveView[r] = "history";
    h.hq.state.selectedArtifactProject[r] = "alpha-repo";
  }
  h.hq.state.bossAgentCoreExpanded = false;
  h.byId["boss-agent-details"].open = false;

  h.hq.renderTelemetry({
    status: "ok",
    total_runs: 2,
    filtered_runs: 2,
    available_projects: ["nostromo-hq"],
    available_roles: ["dev"],
    available_crews: [],
    available_statuses: ["ok"],
    runs: [
      {
        ts: "2026-12-12T15:00:00+01:00",
        project: "nostromo-hq",
        role: "dev",
        status: "ok",
        notes:
          "Updated SPEC.md, .agent-board/DESIGN.md, DEV_HANDOFF.md, " +
          ".agent-board/QA_REPORT.md, and UI_GRADE.md.",
      },
      {
        ts: "2026-12-12T14:55:00+01:00",
        project: "",
        role: "dev",
        status: "ok",
        notes: "No-project mention of QA_REPORT.md.",
      },
    ],
  });

  const row0 = h.byId["telemetry-table-body"].children[0];
  const row1 = h.byId["telemetry-table-body"].children[1];

  // Verify empty-project tooltip format
  const noProjBtn = findArtBtn(row1, "QA_REPORT.md");
  assert.strictEqual(noProjBtn.getAttribute("data-tooltip"), "Open QA_REPORT.md in QA tab");
  assert.strictEqual(noProjBtn.getAttribute("data-project"), null);

  // 1. Click SPEC.md -> #boss, opens #boss-agent-details, switches to Report, selects nostromo-hq
  findArtBtn(row0, "SPEC.md").click();
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.getCurrentHash(), "#boss");
  assert.strictEqual(h.hq.state.bossAgentCoreExpanded, true);
  assert.strictEqual(h.byId["boss-agent-details"].open, true);
  assert.strictEqual(h.hq.state.agentActiveView.boss, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.boss, "nostromo-hq");

  // 2. Click .agent-board/DESIGN.md -> #ui-designer, Report view, nostromo-hq
  findArtBtn(row0, "DESIGN.md").click();
  assert.strictEqual(h.hq.state.activeTab, "ui-designer");
  assert.strictEqual(h.getCurrentHash(), "#ui-designer");
  assert.strictEqual(h.hq.state.agentActiveView["ui-designer"], "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject["ui-designer"], "nostromo-hq");

  // 3. Click DEV_HANDOFF.md -> #dev
  findArtBtn(row0, "DEV_HANDOFF.md").click();
  assert.strictEqual(h.hq.state.activeTab, "dev");
  assert.strictEqual(h.getCurrentHash(), "#dev");
  assert.strictEqual(h.hq.state.agentActiveView.dev, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.dev, "nostromo-hq");

  // 4. Click .agent-board/QA_REPORT.md -> #qa + scrolls .agent-artifact-panel into view
  const qaScrollsBefore = h.scrollIntoViewCalls.length;
  findArtBtn(row0, "QA_REPORT.md").click();
  assert.strictEqual(h.hq.state.activeTab, "qa");
  assert.strictEqual(h.getCurrentHash(), "#qa");
  assert.strictEqual(h.hq.state.agentActiveView.qa, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.qa, "nostromo-hq");
  assert.ok(h.scrollIntoViewCalls.length > qaScrollsBefore);
  const lastScroll = h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1];
  assert.ok(lastScroll.className.includes("agent-artifact-panel"));

  // 5. GÖDEL (e): Missing project artifact falls back to first available project
  findArtBtn(row0, "UI_GRADE.md").click();
  assert.strictEqual(h.hq.state.activeTab, "ui-grader");
  assert.strictEqual(h.hq.state.agentActiveView["ui-grader"], "report");
  assert.strictEqual(
    h.hq.state.selectedArtifactProject["ui-grader"],
    "alpha-repo",
    "Missing project artifact gracefully falls back to first available project"
  );

  // 6. DESIGN.md fallback to #boss when #panel-tab-ui-designer is absent
  const hNoDesigner = createDomHarness({ removeUiDesignerPanel: true });
  const wrap = hNoDesigner.hq.createClampableNote({
    text: "Reviewed .agent-board/DESIGN.md",
    project: "nostromo-hq",
  });
  const fallbackDesignBtn = hNoDesigner.findAll(
    wrap,
    (n) => n.tagName === "BUTTON" && n.getAttribute("data-artifact") === "DESIGN.md"
  )[0];
  assert.strictEqual(
    fallbackDesignBtn.getAttribute("data-tooltip"),
    "Open DESIGN.md for nostromo-hq in Boss tab"
  );
  fallbackDesignBtn.click();
  assert.strictEqual(hNoDesigner.hq.state.activeTab, "boss");
  assert.strictEqual(hNoDesigner.byId["boss-agent-details"].open, true);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, js_path, script)
    assert res["ok"] is True
