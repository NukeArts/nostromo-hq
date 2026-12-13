"""Deterministic unit tests for TKT-0054: Compact Fixed-Height Boss Chat Viewport & Modal."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = materialized_app_js_path()
INDEX_HTML_PATH = materialized_index_html_path()
STYLES_CSS_PATH = materialized_styles_css_path()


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


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"Expected CSS rule block for {selector!r}"
    return "\n".join(matches)


def _relative_luminance(hex_color: str) -> float:
    raw = hex_color.lstrip("#")
    r, g, b = (int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _chan(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class _BossViewportDomParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str, set[str]]] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None], list[str]]] = {}
        self.id_order: list[str] = []
        self.native_title_tags: list[tuple[str, str | None]] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        el_id = attr_map.get("id") or ""
        cls_tokens = set((attr_map.get("class") or "").split())

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if "title" in attr_map:
            self.native_title_tags.append((tag, el_id or None))

        ancestor_markers = [
            f"#{aid}" if aid else f".{'.'.join(sorted(acls))}" for _, aid, acls in self.stack
        ]
        if el_id:
            self.elements_by_id[el_id] = (tag, attr_map, ancestor_markers)
            self.id_order.append(el_id)

        self.stack.append((tag, el_id, cls_tokens))

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == tag:
                del self.stack[idx:]
                break


def test_index_html_bounded_viewport_docked_composer_and_modal_structure(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4: Verify DOM nesting, docked composer order, Expand modal, and safety."""
    client = _make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"

    parser = _BossViewportDomParser()
    parser.feed(resp.text)

    # Zero native HTML title attributes
    assert parser.native_title_tags == []

    # Dynamic content-hash cache busting preserved
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    # Viewport wraps disclosure bar & thread inside .boss-dialogue-chat-shell
    vp_tag, vp_attrs, vp_ancestors = parser.elements_by_id["boss-dialogue-viewport"]
    assert vp_tag == "div"
    assert "boss-dialogue-viewport" in (vp_attrs.get("class") or "").split()
    assert any("boss-dialogue-chat-shell" in m for m in vp_ancestors)

    disc_tag, _, disc_ancestors = parser.elements_by_id["boss-dialogue-disclosure-bar"]
    assert disc_tag == "div"
    assert "#boss-dialogue-viewport" in disc_ancestors

    thread_tag, _, thread_ancestors = parser.elements_by_id["boss-dialogue-thread"]
    assert thread_tag == "ol"
    assert "#boss-dialogue-viewport" in thread_ancestors

    # Floating jump-to-latest pill sits inside .boss-dialogue-chat-shell (not inside scrolling vp)
    jump_tag, jump_attrs, jump_ancestors = parser.elements_by_id["boss-dialogue-jump-latest"]
    assert jump_tag == "button"
    assert "hidden" in (jump_attrs.get("class") or "").split()
    assert any("boss-dialogue-chat-shell" in m for m in jump_ancestors)
    assert "#boss-dialogue-viewport" not in jump_ancestors

    # Expand button in dialogue header with custom tooltip + aria-label
    exp_tag, exp_attrs, exp_ancestors = parser.elements_by_id["boss-dialogue-expand-btn"]
    assert exp_tag == "button"
    assert exp_attrs.get("type") == "button"
    assert exp_attrs.get("aria-label")
    assert exp_attrs.get("data-tooltip")
    assert "title" not in exp_attrs
    assert any("boss-dialogue-thread-header" in m for m in exp_ancestors)

    # Composer is docked directly after the chat viewport & jump-latest pill
    assert parser.id_order.index("boss-dialogue-viewport") < parser.id_order.index(
        "boss-dialogue-form"
    )
    assert parser.id_order.index("boss-dialogue-jump-latest") < parser.id_order.index(
        "boss-dialogue-form"
    )

    # Expand deep-reading modal structure & accessibility attributes
    bd_tag, bd_attrs, _ = parser.elements_by_id["boss-dialogue-modal-backdrop"]
    assert bd_tag == "div"
    assert "hidden" in (bd_attrs.get("class") or "").split()
    assert bd_attrs.get("aria-hidden") == "true"

    modal_tag, modal_attrs, modal_ancestors = parser.elements_by_id["boss-dialogue-modal"]
    assert modal_tag == "div"
    assert modal_attrs.get("role") == "dialog"
    assert modal_attrs.get("aria-modal") == "true"
    assert modal_attrs.get("aria-labelledby") == "boss-dialogue-modal-title"
    assert "#boss-dialogue-modal-backdrop" in modal_ancestors

    for required_modal_id in (
        "boss-dialogue-modal-key",
        "boss-dialogue-modal-title",
        "boss-dialogue-modal-mode-chat",
        "boss-dialogue-modal-mode-all",
        "boss-dialogue-modal-count",
        "boss-dialogue-modal-close",
        "boss-dialogue-modal-body",
        "boss-dialogue-modal-thread",
    ):
        assert required_modal_id in parser.elements_by_id
        assert "#boss-dialogue-modal" in parser.elements_by_id[required_modal_id][2]

    # Security: zero innerHTML / outerHTML / insertAdjacentHTML in app.js
    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    assert "innerHTML" not in app_js
    assert "outerHTML" not in app_js
    assert "insertAdjacentHTML" not in app_js


def test_styles_css_viewport_cap_modal_typography_wcag_aa_and_invariants(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4 & DES-1..7: Verify bounded viewport CSS, modal sizing, mobile, WCAG AA."""
    client = _make_client(tmp_path)
    resp = client.get("/static/styles.css")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    css = resp.text

    # Bounded chat shell & viewport rules
    shell_block = _extract_css_rule_block(css, ".boss-dialogue-chat-shell")
    assert "position: relative;" in shell_block
    assert "var(--bg-panel)" in shell_block

    vp_block = _extract_css_rule_block(css, ".boss-dialogue-viewport")
    assert "max-height: clamp(280px, 46vh, 460px);" in vp_block
    assert "overflow-y: auto;" in vp_block
    assert "overscroll-behavior: contain;" in vp_block

    # Declutter invariants preserved: no nested overflow-y: auto on thread or ticket list
    assert "overflow-y: auto" not in _extract_css_rule_block(css, ".boss-dialogue-thread")
    assert "overflow-y: auto" not in _extract_css_rule_block(css, ".boss-ticket-list")

    # Floating Jump to latest pill centered at bottom edge
    jump_block = _extract_css_rule_block(css, ".boss-dialogue-jump-latest")
    assert "position: absolute;" in jump_block
    assert "left: 50%;" in jump_block
    assert "bottom: 10px;" in jump_block
    assert "transform: translateX(-50%);" in jump_block
    assert "min-height: 34px;" in jump_block

    # Quiet secondary button styling + >= 34px touch targets
    expand_block = _extract_css_rule_block(css, ".boss-dialogue-expand-btn")
    assert "min-height: 34px;" in expand_block
    assert "var(--bg-card)" in expand_block
    assert "var(--accent-strong)" not in expand_block

    disc_btn_block = _extract_css_rule_block(css, ".boss-dialogue-disclosure-btn")
    assert "min-height: 34px;" in disc_btn_block
    assert "var(--bg-card)" in disc_btn_block

    # Deep-reading modal dimensions, scroll containment & 15px-16px / 78ch reading typography
    modal_block = _extract_css_rule_block(css, ".boss-dialogue-modal")
    assert "width: min(860px, calc(100vw - 32px));" in modal_block
    assert "max-height: calc(100dvh - 40px);" in modal_block
    assert "overflow: hidden;" in modal_block

    modal_body_block = _extract_css_rule_block(css, ".boss-dialogue-modal-body")
    assert "overflow-y: auto;" in modal_body_block
    assert "overscroll-behavior: contain;" in modal_body_block

    modal_msg_body = _extract_css_rule_block(
        css, "#boss-dialogue-modal-thread .boss-dialogue-msg-body"
    )
    assert "font-size: 15.5px;" in modal_msg_body
    assert "line-height: 1.65;" in modal_msg_body
    assert "max-width: 78ch;" in modal_msg_body

    # Mobile rules exist inside the TKT-0054 CSS section
    tkt54_start = css.index("TKT-0054")
    tkt81_idx = css.find("TKT-0081", tkt54_start)
    tkt54_section = css[tkt54_start:tkt81_idx] if tkt81_idx != -1 else css[tkt54_start:]
    assert "@media (max-width: 640px)" in tkt54_section
    mobile_section = tkt54_section[tkt54_section.index("@media (max-width: 640px)") :]
    assert "max-height: clamp(240px, 42dvh, 380px);" in mobile_section
    assert "width: calc(100vw - 16px);" in mobile_section
    assert "max-height: calc(100dvh - 16px);" in mobile_section
    assert "min-height: 34px;" in mobile_section

    # WCAG AA contrast >= 4.5:1 on all new control & modal text/surface pairs
    palette: dict[str, str] = {}
    for var_name, hex_val in re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css):
        palette[var_name] = hex_val

    for label, fg_key, bg_key in (
        ("Expand / Earlier label on card", "--text-secondary", "--bg-card"),
        ("Jump-to-latest label on card", "--text-primary", "--bg-card"),
        ("Control hover text on hover surface", "--text-primary", "--bg-hover"),
        ("Modal prose text on panel", "--text-primary", "--bg-panel"),
        ("Modal muted metadata on panel", "--text-muted", "--bg-panel"),
    ):
        ratio = _contrast_ratio(palette[fg_key], palette[bg_key])
        assert ratio >= 4.5, f"{label} contrast {ratio:.2f} < 4.5:1"


_VIEWPORT_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function createBossViewportEnv({
  viewportWidth = 1440,
  viewportHeight = 900,
  viewportClientHeight = 400,
  modalClientHeight = 600,
  msgHeight = 120,
} = {}) {
  const byId = new Map();
  const docListeners = new Map();
  const winListeners = new Map();
  let activeElement = null;
  let scrollIntoViewCalls = [];
  let viewportScrollToCalls = [];
  const historyStack = [{ idx: 0, state: null, hash: "#boss" }];
  let historyIndex = 0;
  let pushStateCount = 0;
  let backCount = 0;

  function makeClassList(node) {
    const set = new Set();
    const sync = () => {
      node._className = Array.from(set).join(" ");
    };
    return {
      add(...names) { names.forEach((n) => n && set.add(String(n))); sync(); },
      remove(...names) { names.forEach((n) => set.delete(String(n))); sync(); },
      toggle(name, force) {
        const key = String(name);
        if (force === undefined) {
          if (set.has(key)) set.delete(key); else set.add(key);
        } else if (force) {
          set.add(key);
        } else {
          set.delete(key);
        }
        sync();
        return set.has(key);
      },
      contains(name) { return set.has(String(name)); },
      _setFromString(str) {
        set.clear();
        String(str || "").split(/\s+/).filter(Boolean).forEach((n) => set.add(n));
        sync();
      },
    };
  }

  function createNode(tag, id = "", cls = "") {
    const isFrag = tag === "#fragment";
    const isText = tag === "#text";
    const attrs = new Map();
    const listeners = new Map();
    const node = {
      tagName: isFrag ? "#DOCUMENT-FRAGMENT" : isText ? "#TEXT" : String(tag).toUpperCase(),
      nodeType: isFrag ? 11 : isText ? 3 : 1,
      _id: "",
      _className: "",
      _textContent: "",
      _isConnected: true,
      _scrollTop: 0,
      _scrollLeft: 0,
      _clientHeightOverride: null,
      _scrollHeightOverride: null,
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
      focusCount: 0,
      get id() { return this._id; },
      set id(val) {
        if (this._id && byId.get(this._id) === this) byId.delete(this._id);
        this._id = String(val || "");
        if (this._id) byId.set(this._id, this);
      },
      get isConnected() { return this._isConnected; },
      get className() { return this._className; },
      set className(val) { this.classList._setFromString(val); },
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
      get clientHeight() {
        if (this._clientHeightOverride !== null) return this._clientHeightOverride;
        if (this._id === "boss-dialogue-viewport") {
          const bossPanel = byId.get("panel-tab-boss");
          const detail = byId.get("boss-dialogue-detail");
          if (
            (bossPanel && bossPanel.classList.contains("hidden")) ||
            (detail && detail.classList.contains("hidden"))
          ) {
            return 0;
          }
          return Math.min(viewportClientHeight, this.scrollHeight);
        }
        if (this._id === "boss-dialogue-modal-body") {
          const bd = byId.get("boss-dialogue-modal-backdrop");
          if (bd && bd.classList.contains("hidden")) return 0;
          return modalClientHeight;
        }
        return 0;
      },
      set clientHeight(val) { this._clientHeightOverride = val; },
      get scrollHeight() {
        if (this._scrollHeightOverride !== null) return this._scrollHeightOverride;
        if (this._id === "boss-dialogue-viewport") {
          const bossPanel = byId.get("panel-tab-boss");
          const detail = byId.get("boss-dialogue-detail");
          if (
            (bossPanel && bossPanel.classList.contains("hidden")) ||
            (detail && detail.classList.contains("hidden"))
          ) {
            return 0;
          }
          const thread = byId.get("boss-dialogue-thread");
          const disc = byId.get("boss-dialogue-disclosure-bar");
          const count = thread ? thread.children.length : 0;
          const isIdle =
            count === 1 && thread.children[0].classList.contains("workload-idle-strip");
          const discH = disc && !disc.classList.contains("hidden") ? 42 : 0;
          return isIdle ? 52 : count * msgHeight + discH + 20;
        }
        if (this._id === "boss-dialogue-modal-body") {
          const bd = byId.get("boss-dialogue-modal-backdrop");
          if (bd && bd.classList.contains("hidden")) return 0;
          const thread = byId.get("boss-dialogue-modal-thread");
          const count = thread ? thread.children.length : 0;
          return count * (msgHeight + 24) + 32;
        }
        return 0;
      },
      set scrollHeight(val) { this._scrollHeightOverride = val; },
      get textContent() {
        if (this.nodeType === 3) return this._textContent;
        if (this.childNodes.length === 0) return this._textContent;
        return this.childNodes.map((c) => c.textContent).join("");
      },
      set textContent(val) {
        this._textContent = val === null || val === undefined ? "" : String(val);
        while (this.childNodes.length > 0) this.removeChild(this.childNodes[0]);
      },
      setAttribute(k, v) {
        attrs.set(String(k), String(v));
        if (k === "id") this.id = v;
        if (k === "class") this.classList._setFromString(v);
        if (String(k).startsWith("data-")) {
          const camel = String(k).slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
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
          const camel = String(k).slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          delete this.dataset[camel];
        }
      },
      appendChild(child) {
        if (!child) return child;
        if (child.nodeType === 11) {
          const moved = child.childNodes.slice();
          child.childNodes = [];
          for (const m of moved) this.appendChild(m);
          return child;
        }
        if (child.parentNode && child.parentNode !== this) {
          child.parentNode.removeChild(child);
        }
        child.parentNode = this;
        child.parentElement = this;
        this.childNodes.push(child);
        return child;
      },
      removeChild(child) {
        const idx = this.childNodes.indexOf(child);
        if (idx >= 0) {
          this.childNodes.splice(idx, 1);
          child.parentNode = null;
          child.parentElement = null;
        }
        return child;
      },
      replaceChildren(...nodes) {
        while (this.childNodes.length > 0) this.removeChild(this.childNodes[0]);
        for (const n of nodes) {
          if (n !== null && n !== undefined) this.appendChild(n);
        }
      },
      contains(target) {
        let cur = target;
        while (cur) {
          if (cur === this) return true;
          cur = cur.parentNode;
        }
        return false;
      },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      dispatchEvent(ev) {
        const evt = Object.assign(
          { type: "", target: this, currentTarget: this, defaultPrevented: false,
            preventDefault() { this.defaultPrevented = true; },
            stopPropagation() {} },
          ev || {}
        );
        for (const fn of (listeners.get(evt.type) || []).slice()) fn(evt);
        return !evt.defaultPrevented;
      },
      click() { return this.dispatchEvent({ type: "click", target: this }); },
      focus() { activeElement = this; this.focusCount += 1; },
      scrollTo(arg1, arg2) {
        const top =
          typeof arg1 === "object" && arg1 !== null
            ? Number(arg1.top || 0)
            : Number(arg2 || 0);
        if (this._id === "boss-dialogue-viewport") {
          viewportScrollToCalls.push(arg1);
        }
        this.scrollTop = top;
      },
      scrollIntoView(opts) {
        scrollIntoViewCalls.push({
          key: this.getAttribute("data-context-entry-key"),
          id: this._id,
          opts,
        });
      },
      matches(sel) {
        for (const part of String(sel).split(",").map((s) => s.trim()).filter(Boolean)) {
          if (part.startsWith("#") && this._id === part.slice(1)) return true;
          if (part.startsWith(".") && this.classList.contains(part.slice(1))) return true;
          if (part === this.tagName.toLowerCase()) return true;
          if (part === "[id]" && Boolean(this._id)) return true;
          if (
            part === ".tab-btn[data-tab]" &&
            this.classList.contains("tab-btn") &&
            this.dataset.tab
          ) {
            return true;
          }
        }
        return false;
      },
      closest(sel) {
        let cur = this;
        while (cur) {
          if (typeof cur.matches === "function" && cur.matches(sel)) return cur;
          cur = cur.parentNode;
        }
        return null;
      },
      querySelectorAll(sel) {
        const out = [];
        const walk = (n) => {
          for (const c of n.children) {
            if (c.matches(sel)) out.push(c);
            walk(c);
          }
        };
        walk(this);
        return out;
      },
      querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    };
    node.classList = makeClassList(node);
    if (id) node.id = id;
    if (cls) node.classList._setFromString(cls);
    return node;
  }

  const root = createNode("html");
  const body = createNode("body");
  root.appendChild(body);
  const ensure = (id, tag = "div", cls = "", parent = body) => {
    let n = byId.get(id);
    if (!n) {
      n = createNode(tag, id, cls);
      parent.appendChild(n);
    }
    return n;
  };

  // Minimal chrome & tabs
  for (const id of [
    "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
    "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
    "tab-status-overview", "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
    "tab-status-qa", "tab-status-ui-grader",
    "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
    "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
    "telemetry-summary", "telemetry-status-badge", "telemetry-notice", "telemetry-tbody",
    "telemetry-disclosure-bar", "filter-project", "filter-role", "filter-crew", "filter-status",
    "filter-reset-btn", "workloads-summary", "workloads-status-badge", "workloads-notice",
    "workloads-user", "count-pytest", "count-chromium", "count-podman",
    "workloads-list", "workloads-disclosure-bar",
    "footer-generated-at", "footer-git-commit", "footer-host-uptime",
  ]) ensure(id);

  for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    const btn = ensure(`tab-btn-${tab}`, "button", "tab-btn");
    btn.dataset.tab = tab;
    const panel = ensure(`panel-tab-${tab}`, "section", tab === "overview" ? "" : "hidden");
    panel.hidden = tab !== "overview";
  }

  const bossPanel = byId.get("panel-tab-boss");
  const ticketsPanel = ensure("boss-tickets-panel", "section", "", bossPanel);
  for (const id of [
    "boss-tickets-summary", "boss-tickets-status-badge", "boss-tickets-notice",
    "boss-tickets-status-bar", "boss-ticket-list", "boss-ticket-list-disclosure",
    "boss-mobile-detail-bar", "boss-mobile-back-btn", "boss-mobile-detail-ticket-key",
    "boss-dialogue-empty", "boss-agent-core", "boss-agent-details", "boss-agent-details-meta",
  ]) ensure(id, "div", "", ticketsPanel);

  const detail = ensure("boss-dialogue-detail", "div", "boss-dialogue-detail hidden", ticketsPanel);
  for (const [id, tag, cls] of [
    ["boss-ticket-key", "span", ""],
    ["boss-ticket-project", "span", ""],
    ["boss-ticket-type", "span", ""],
    ["boss-ticket-status", "span", ""],
    ["boss-ticket-title", "h3", ""],
    ["boss-ticket-branch-row", "div", "hidden"],
    ["boss-start-crew-btn", "button", "btn-primary"],
    ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
    ["boss-crew-skip-toggle", "label", ""],
    ["boss-crew-skip-ui", "input", ""],
    ["boss-crew-meta", "span", "hidden"],
    ["boss-crew-status-badge", "span", ""],
    ["boss-crew-stepper", "div", "hidden"],
    ["boss-crew-stepper-list", "ol", ""],
    ["boss-workflow-graph", "div", "hidden"],
    ["boss-crew-friction", "div", "crew-friction hidden"],
    ["boss-crew-friction-label", "span", ""],
    ["boss-crew-friction-text", "span", ""],
    ["boss-crew-friction-actions", "div", ""],
    ["boss-crew-friction-cta", "div", "hidden"],
    ["boss-crew-notice", "div", "hidden"],
    ["boss-crew-log-box", "div", "hidden"],
    ["boss-crew-log-details", "details", ""],
    ["boss-crew-log-meta", "span", ""],
    ["boss-crew-log-tail", "pre", ""],
    ["boss-ticket-description", "div", ""],
    ["boss-ticket-description-actions", "div", ""],
    ["boss-dialogue-mode-chat", "button", "is-active"],
    ["boss-dialogue-mode-all", "button", ""],
    ["boss-dialogue-heading", "h4", ""],
    ["boss-dialogue-triage-status", "span", "boss-triage-pill hidden"],
    ["boss-dialogue-count", "span", ""],
    ["boss-dialogue-expand-btn", "button", "btn-ghost boss-dialogue-expand-btn"],
  ]) ensure(id, tag, cls, detail);

  const shell = createNode("div", "", "boss-dialogue-chat-shell");
  detail.appendChild(shell);
  const viewport = ensure("boss-dialogue-viewport", "div", "boss-dialogue-viewport", shell);
  ensure(
    "boss-dialogue-disclosure-bar",
    "div",
    "table-disclosure-bar boss-dialogue-disclosure-bar hidden",
    viewport
  );
  ensure("boss-dialogue-thread", "ol", "boss-dialogue-thread", viewport);
  ensure("boss-dialogue-jump-latest", "button", "boss-dialogue-jump-latest hidden", shell);

  ensure("boss-dialogue-error", "div", "alert-banner alert-danger hidden", detail);
  const form = ensure("boss-dialogue-form", "form", "boss-dialogue-form", detail);
  const roleSel = ensure("boss-dialogue-role", "select", "", form);
  roleSel.value = "user";
  ensure("boss-ask-reasoning-btn", "button", "", form);
  ensure("boss-dialogue-mode-write", "button", "is-active", form);
  ensure("boss-dialogue-mode-preview", "button", "", form);
  ensure("boss-dialogue-input", "textarea", "", form);
  ensure("boss-dialogue-preview", "div", "hidden", form);
  ensure("boss-dialogue-submit-btn", "button", "btn-primary", form);

  // Modal nodes
  const modalBackdrop = ensure(
    "boss-dialogue-modal-backdrop",
    "div",
    "boss-dialogue-modal-backdrop hidden",
    body
  );
  modalBackdrop.setAttribute("aria-hidden", "true");
  const modalEl = ensure("boss-dialogue-modal", "div", "boss-dialogue-modal", modalBackdrop);
  ensure("boss-dialogue-modal-key", "span", "badge badge-info mono", modalEl);
  ensure("boss-dialogue-modal-title", "h2", "boss-dialogue-modal-title", modalEl);
  ensure("boss-dialogue-modal-mode-chat", "button", "artifact-project-btn is-active", modalEl);
  ensure("boss-dialogue-modal-mode-all", "button", "artifact-project-btn", modalEl);
  ensure("boss-dialogue-modal-count", "span", "panel-meta mono", modalEl);
  ensure(
    "boss-dialogue-modal-close",
    "button",
    "btn-icon-ghost boss-dialogue-modal-close-btn",
    modalEl
  );
  const modalBody = ensure("boss-dialogue-modal-body", "div", "boss-dialogue-modal-body", modalEl);
  ensure("boss-dialogue-modal-thread", "ol", "boss-dialogue-modal-thread", modalBody);

  const documentMock = {
    body,
    documentElement: root,
    get activeElement() { return activeElement; },
    getElementById(id) { return byId.get(id) || null; },
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
    querySelector(sel) { return body.querySelector(sel); },
    createElement(tag) { return createNode(tag); },
    createTextNode(text) {
      const n = createNode("#text");
      n._textContent = String(text ?? "");
      return n;
    },
    createDocumentFragment() { return createNode("#fragment"); },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    dispatchEvent(ev) {
      const evt = Object.assign(
        { type: "", defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } },
        ev || {}
      );
      for (const fn of (docListeners.get(evt.type) || []).slice()) fn(evt);
    },
  };

  const windowMock = {
    innerWidth: viewportWidth,
    innerHeight: viewportHeight,
    scrollX: 0,
    scrollY: 0,
    location: { hash: "#boss" },
    history: {
      get state() { return historyStack[historyIndex].state; },
      pushState(st, _title, url) {
        pushStateCount += 1;
        historyStack.splice(historyIndex + 1);
        historyStack.push({ state: st, hash: url || windowMock.location.hash });
        historyIndex = historyStack.length - 1;
        if (url) windowMock.location.hash = url;
      },
      replaceState(st, _title, url) {
        historyStack[historyIndex] = { state: st, hash: url || historyStack[historyIndex].hash };
        if (url) windowMock.location.hash = url;
      },
      back() {
        backCount += 1;
        if (historyIndex > 0) {
          historyIndex -= 1;
          windowMock.dispatchEvent({ type: "popstate", state: historyStack[historyIndex].state });
        }
      },
    },
    scrollTo(a, b) {
      if (typeof a === "object" && a !== null) {
        if (typeof a.left === "number") this.scrollX = a.left;
        if (typeof a.top === "number") this.scrollY = a.top;
      } else {
        this.scrollX = Number(a || 0);
        this.scrollY = Number(b || 0);
      }
    },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    dispatchEvent(ev) {
      for (const fn of (winListeners.get(ev.type) || []).slice()) fn(ev);
    },
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout(fn) { return 1; },
    clearTimeout() {},
    requestAnimationFrame(fn) { fn(); return 1; },
    cancelAnimationFrame() {},
  };

  return {
    byId,
    documentMock,
    windowMock,
    getActiveElement: () => activeElement,
    getScrollIntoViewCalls: () => scrollIntoViewCalls,
    clearScrollIntoViewCalls: () => { scrollIntoViewCalls = []; },
    getViewportScrollToCalls: () => viewportScrollToCalls,
    getHistoryStats: () => ({
      pushStateCount,
      backCount,
      index: historyIndex,
      currentState: historyStack[historyIndex].state,
    }),
    simulateBrowserBack() {
      if (historyIndex > 0) {
        historyIndex -= 1;
        windowMock.dispatchEvent({ type: "popstate", state: historyStack[historyIndex].state });
      }
    },
  };
}

function loadApp(env, fetchImpl) {
  let src = fs.readFileSync(APP_JS_PATH, "utf8");
  const marker = "  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });";
  const idx = src.lastIndexOf(marker);
  assert.ok(idx !== -1, "Expected bootstrap marker in app.js");
  src =
    src.slice(0, idx) +
    "  globalThis.__hq = {\n" +
    "    state, els, setActiveTab, refreshDashboard, selectBossTicket,\n" +
    "    renderBossTicketDetail, jumpToBossTimelineEntry, openBossDialogueModal,\n" +
    "    closeBossDialogueModal, updateBossDialogueJumpLatest, setBossMobileView,\n" +
    "  };\n" +
    src.slice(idx);

  const ctx = {
    window: env.windowMock,
    document: env.documentMock,
    fetch: fetchImpl,
    URLSearchParams,
    console,
    setTimeout: env.windowMock.setTimeout,
    clearTimeout: env.windowMock.clearTimeout,
    setInterval: env.windowMock.setInterval,
    clearInterval: env.windowMock.clearInterval,
    requestAnimationFrame: env.windowMock.requestAnimationFrame,
    cancelAnimationFrame: env.windowMock.cancelAnimationFrame,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    Set,
    Map,
    RegExp,
    JSON,
    Error,
    Promise,
    encodeURIComponent,
    decodeURIComponent,
  };
  ctx.globalThis = ctx;
  vm.runInNewContext(src, ctx, { filename: "app.js" });
  return ctx.__hq;
}

function makeEntries(count, { includeSystem = false } = {}) {
  const out = [];
  for (let i = 1; i <= count; i += 1) {
    const isSys = includeSystem && i % 3 === 0;
    out.push({
      id: 100 + i,
      role: isSys ? "qa" : i % 2 === 0 ? "boss" : "user",
      kind: isSys ? "qa_report" : "comment",
      artifact_path: isSys ? ".agent-board/QA_REPORT.md" : null,
      created_at: `2026-12-12T10:${String(i).padStart(2, "0")}:00Z`,
      content: isSys
        ? `QA Cycle report #${i}: FAIL on edge case`
        : `Message number ${i} from thread.`,
    });
  }
  return out;
}

function makeDashboard(tickets) {
  return {
    generated_at: "2026-12-12T22:00:00Z",
    git_commit: "9fb3619",
    host_uptime_seconds: 3600,
    metrics: {
      status: "ok", source: "host-pulse",
      cpu: null, memory: null, disk: null, cgroup: null,
    },
    workspaces: { status: "ok", total_projects: 1, dirty_projects: 0, projects: [] },
    telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [], summary: {} },
    workloads: {
      status: "ok", user: "agent",
      pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    containers: { available: true, running_count: 0, total_count: 0, containers: [] },
    agents: { status: "ok", agents: [] },
    crew: { runs: [], max_concurrent_crews: 2 },
    autopilot: { enabled: false, paused: false, sweep_running: false },
    tickets: { status: "ok", total: tickets.length, by_status: {}, tickets },
  };
}

async function flush() {
  for (let i = 0; i < 24; i += 1) await Promise.resolve();
}
"""


def test_auto_anchor_on_ticket_open_mode_switch_reply_submit_and_hidden_tab() -> None:
    """AC-2: Auto-anchor on ticket open, mode switch, reply submit, and hidden tab show."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  env.windowMock.location.hash = "#overview";
  const ticket1 = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Bounded Boss Chat Viewport", description: "Desc",
    context: makeEntries(12, { includeSystem: true }),
  };
  let nextPostId = 900;

  const hq = loadApp(env, async (url, opts) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket1]) };
    }
    if (String(url).endsWith("/dialogue") && opts && opts.method === "POST") {
      const body = JSON.parse(opts.body);
      nextPostId += 1;
      const entry = {
        id: nextPostId, role: body.role, kind: "comment", artifact_path: null,
        created_at: "2026-12-12T22:10:00Z", content: body.content,
      };
      ticket1.context = [...ticket1.context, entry];
      return { ok: true, status: 201, json: async () => entry };
    }
    return { ok: true, status: 200, json: async () => ({ ...ticket1 }) };
  });
  await flush();

  // Rendered while on Overview tab -> switching to Boss tab anchors to bottom immediately
  hq.setActiveTab("boss", { updateHash: false });
  await flush();
  const vp = env.byId.get("boss-dialogue-viewport");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");
  const afterTabShow = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  // Scroll up, then switch mode to Full Timeline -> auto-anchors to bottom
  vp.scrollTop = 20;
  vp.dispatchEvent({ type: "scroll" });
  const jumpVisibleAfterScrollUp = !jumpBtn.classList.contains("hidden");
  env.byId.get("boss-dialogue-mode-all").click();
  const afterModeSwitch = {
    mode: hq.state.bossDialogueMode,
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  // Scroll up, then submit a new reply -> appends & auto-anchors to bottom
  vp.scrollTop = 10;
  vp.dispatchEvent({ type: "scroll" });
  env.byId.get("boss-dialogue-input").value = "Confirmed compact viewport behavior.";
  env.byId.get("boss-dialogue-form").dispatchEvent({ type: "submit" });
  await flush();
  const afterSubmit = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
    lastMsgText: env.byId.get("boss-dialogue-thread").children.slice(-1)[0].textContent,
  };

  process.stdout.write(JSON.stringify({
    afterTabShow,
    jumpVisibleAfterScrollUp,
    afterModeSwitch,
    afterSubmit,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterTabShow"]["maxScrollTop"] > 0
    assert res["afterTabShow"]["scrollTop"] == res["afterTabShow"]["maxScrollTop"]
    assert res["afterTabShow"]["jumpHidden"] is True
    assert res["jumpVisibleAfterScrollUp"] is True
    assert res["afterModeSwitch"]["mode"] == "all"
    assert res["afterModeSwitch"]["scrollTop"] == res["afterModeSwitch"]["maxScrollTop"]
    assert res["afterModeSwitch"]["jumpHidden"] is True
    assert res["afterSubmit"]["scrollTop"] == res["afterSubmit"]["maxScrollTop"]
    assert res["afterSubmit"]["jumpHidden"] is True
    assert "Confirmed compact viewport behavior." in res["afterSubmit"]["lastMsgText"]


def test_live_poll_scroll_preservation_scrolled_up_vs_pinned_bottom() -> None:
    """AC-2 & GÖDEL 1: Poll preserves scrollTop when scrolled up; auto-follows when pinned."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  let entries = makeEntries(12);
  const makeTicket = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Live Poll Scroll", description: "Desc",
    context: entries.slice(),
  });

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket()]) };
    }
    return { ok: true, status: 200, json: async () => makeTicket() };
  });
  await flush();
  hq.state.bossThreadExpanded[1] = true;
  hq.renderBossTicketDetail(hq.state.selectedBossTicketDetail);

  const vp = env.byId.get("boss-dialogue-viewport");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");

  // 1) User scrolls up to read older history (scrollTop = 180)
  vp.scrollTop = 180;
  vp.dispatchEvent({ type: "scroll" });
  const jumpBeforePoll = !jumpBtn.classList.contains("hidden");

  // Poll 1: unchanged content -> exact scrollTop preserved
  await hq.refreshDashboard();
  await flush();
  const afterUnchangedPoll = {
    scrollTop: vp.scrollTop,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
  };

  // Poll 2: new message arrives while scrolled up -> NO scroll jump, Jump to latest stays visible!
  entries = [
    ...entries,
    {
      id: 501, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:15:00Z", content: "Fresh poll message 1",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterNewMsgScrolledUp = {
    scrollTop: vp.scrollTop,
    count: env.byId.get("boss-dialogue-thread").children.length,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
  };

  // Poll 3: user scrolled all the way to scrollTop = 0 -> new message MUST NOT jump to bottom!
  vp.scrollTop = 0;
  vp.dispatchEvent({ type: "scroll" });
  entries = [
    ...entries,
    {
      id: 502, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:16:00Z", content: "Fresh poll message 2",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterNewMsgAtZero = {
    scrollTop: vp.scrollTop,
    count: env.byId.get("boss-dialogue-thread").children.length,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
  };

  // Poll 4: user scrolls within 30px of bottom (<= 48px threshold) -> auto-follows new message!
  const maxBeforePin = vp.scrollHeight - vp.clientHeight;
  vp.scrollTop = maxBeforePin - 30;
  vp.dispatchEvent({ type: "scroll" });
  entries = [
    ...entries,
    {
      id: 503, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:17:00Z", content: "Fresh poll message 3",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterNewMsgPinned = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    count: env.byId.get("boss-dialogue-thread").children.length,
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({
    jumpBeforePoll,
    afterUnchangedPoll,
    afterNewMsgScrolledUp,
    afterNewMsgAtZero,
    afterNewMsgPinned,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["jumpBeforePoll"] is True
    assert res["afterUnchangedPoll"] == {"scrollTop": 180, "jumpVisible": True}
    assert res["afterNewMsgScrolledUp"] == {"scrollTop": 180, "count": 13, "jumpVisible": True}
    assert res["afterNewMsgAtZero"] == {"scrollTop": 0, "count": 14, "jumpVisible": True}
    assert res["afterNewMsgPinned"]["count"] == 15
    assert res["afterNewMsgPinned"]["scrollTop"] == res["afterNewMsgPinned"]["maxScrollTop"]
    assert res["afterNewMsgPinned"]["jumpHidden"] is True


def test_earlier_messages_anchor_jump_latest_and_empty_short_threads() -> None:
    """AC-2 & GÖDEL 4: Earlier messages anchor preservation, Jump to latest, empty/short."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  const ticketLong = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Long Thread", description: "Desc",
    context: makeEntries(15),
  };
  const ticketShort = {
    id: 2, ticket_key: "TKT-0055", project: "nostromo-hq", type: "task",
    status: "open", title: "Short Thread", description: "Desc",
    context: makeEntries(2),
  };
  const ticketEmpty = {
    id: 3, ticket_key: "TKT-0056", project: "nostromo-hq", type: "task",
    status: "open", title: "Empty Thread", description: "Desc",
    context: [],
  };
  const byTicketId = { "1": ticketLong, "2": ticketShort, "3": ticketEmpty };

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      const tickets = [ticketLong, ticketShort, ticketEmpty];
      return { ok: true, status: 200, json: async () => makeDashboard(tickets) };
    }
    const m = /\/api\/tickets\/(\d+)/.exec(String(url));
    return { ok: true, status: 200, json: async () => byTicketId[m[1]] };
  });
  await flush();

  const vp = env.byId.get("boss-dialogue-viewport");
  const discBar = env.byId.get("boss-dialogue-disclosure-bar");
  const thread = env.byId.get("boss-dialogue-thread");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");

  // Default collapsed view on 15-message ticket: single compact "Earlier messages (10)" button
  const discChildrenBefore = discBar.children.map((c) => ({
    tag: c.tagName,
    text: c.textContent,
    expanded: c.getAttribute("aria-expanded"),
  }));
  const countBefore = thread.children.length;

  // Scroll to top of collapsed view (scrollTop = 25), then click Earlier messages (10)
  vp.scrollTop = 25;
  const scrollHeightBefore = vp.scrollHeight;
  discBar.children[0].click();
  const scrollHeightAfter = vp.scrollHeight;
  const expectedAnchoredTop = 25 + (scrollHeightAfter - scrollHeightBefore);
  const afterExpand = {
    count: thread.children.length,
    buttonText: discBar.children[0].textContent,
    ariaExpanded: discBar.children[0].getAttribute("aria-expanded"),
    scrollTop: vp.scrollTop,
    expectedAnchoredTop,
  };

  // Scroll up (> 80px) -> Jump to latest visible; click -> smoothly scrolls to bottom & hides
  vp.scrollTop = 40;
  vp.dispatchEvent({ type: "scroll" });
  const jumpVisibleUp = !jumpBtn.classList.contains("hidden");
  jumpBtn.click();
  const afterJumpClick = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
    scrollToCallCount: env.getViewportScrollToCalls().length,
  };

  // Collapse back via "Show latest 5"
  discBar.children[0].click();
  const afterCollapse = {
    count: thread.children.length,
    buttonText: discBar.children[0].textContent,
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
  };

  // Switch to short (2 messages, no overflow) -> both controls hidden
  await hq.selectBossTicket(2);
  await flush();
  const shortState = {
    count: thread.children.length,
    discHidden: discBar.classList.contains("hidden"),
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  // Switch to empty (0 messages) -> both controls hidden
  await hq.selectBossTicket(3);
  await flush();
  const emptyState = {
    discHidden: discBar.classList.contains("hidden"),
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({
    discChildrenBefore,
    countBefore,
    afterExpand,
    jumpVisibleUp,
    afterJumpClick,
    afterCollapse,
    shortState,
    emptyState,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["countBefore"] == 5
    assert res["discChildrenBefore"] == [
        {"tag": "BUTTON", "text": "Earlier messages (10)", "expanded": "false"}
    ]
    assert res["afterExpand"]["count"] == 15
    assert res["afterExpand"]["buttonText"] == "Show latest 5"
    assert res["afterExpand"]["ariaExpanded"] == "true"
    assert res["afterExpand"]["scrollTop"] == res["afterExpand"]["expectedAnchoredTop"]
    assert res["jumpVisibleUp"] is True
    assert res["afterJumpClick"]["scrollToCallCount"] == 1
    assert res["afterJumpClick"]["scrollTop"] == res["afterJumpClick"]["maxScrollTop"]
    assert res["afterJumpClick"]["jumpHidden"] is True
    assert res["afterCollapse"]["count"] == 5
    assert res["afterCollapse"]["buttonText"] == "Earlier messages (10)"
    assert res["afterCollapse"]["scrollTop"] == res["afterCollapse"]["maxScrollTop"]
    assert res["shortState"] == {"count": 2, "discHidden": True, "jumpHidden": True}
    assert res["emptyState"] == {"discHidden": True, "jumpHidden": True}


def test_fix_loop_spotlight_expands_hidden_entry_without_bottom_override() -> None:
    """GÖDEL Probe 3: Spotlight jump expands hidden older entry & scrolls it without bottom jump."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  const entries = makeEntries(15, { includeSystem: true });
  const ticket = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "in_progress", title: "Fix Loop Spotlight", description: "Desc",
    context: entries,
  };

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket]) };
    }
    return { ok: true, status: 200, json: async () => ticket };
  });
  await flush();

  const vp = env.byId.get("boss-dialogue-viewport");
  // Set viewport scrollTop to a known mid value and clear scrollIntoView log
  vp.scrollTop = 100;
  env.clearScrollIntoViewCalls();

  // Jump to older QA report at contextIndex 2 (hidden behind Earlier messages)
  hq.jumpToBossTimelineEntry(ticket, { entry: entries[2], contextIndex: 2 });

  const thread = env.byId.get("boss-dialogue-thread");
  const targetLi = thread.children[2];
  const maxScrollAfter = vp.scrollHeight - vp.clientHeight;

  process.stdout.write(JSON.stringify({
    mode: hq.state.bossDialogueMode,
    expanded: Boolean(hq.state.bossThreadExpanded[1]),
    renderedCount: thread.children.length,
    targetHighlighted: targetLi.classList.contains("is-spotlight-target"),
    scrollIntoViewCalls: env.getScrollIntoViewCalls(),
    didNotClobberToBottom: vp.scrollTop !== maxScrollAfter,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["mode"] == "all"
    assert res["expanded"] is True
    assert res["renderedCount"] == 15
    assert res["targetHighlighted"] is True
    assert len(res["scrollIntoViewCalls"]) == 1
    assert "|103|" in res["scrollIntoViewCalls"][0]["key"]
    assert res["didNotClobberToBottom"] is True


def test_expand_modal_lifecycle_poll_sync_history_and_ticket_switch_race() -> None:
    """AC-3 & GÖDEL 2: Expand modal open/switch/poll-sync/close & ticket switch race."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportClientHeight: 360,
    modalClientHeight: 500,
    msgHeight: 120,
  });
  let ticket1Entries = makeEntries(12, { includeSystem: true });
  const ticket2 = {
    id: 2, ticket_key: "TKT-0099", project: "nostromo-hq", type: "bug",
    status: "open", title: "Second Ticket Clean Switch", description: "Desc 2",
    context: makeEntries(3),
  };
  let holdTicket1 = null;

  const makeTicket1 = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "First Ticket Deep Reader", description: "Desc 1",
    context: ticket1Entries.slice(),
  });

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket1(), ticket2]) };
    }
    if (String(url).includes("/api/tickets/1")) {
      if (holdTicket1 === "ARM") {
        return await new Promise((resolve) => {
          holdTicket1 = () => resolve({ ok: true, status: 200, json: async () => makeTicket1() });
        });
      }
      return { ok: true, status: 200, json: async () => makeTicket1() };
    }
    return { ok: true, status: 200, json: async () => ticket2 };
  });
  await flush();

  const expandBtn = env.byId.get("boss-dialogue-expand-btn");
  const backdrop = env.byId.get("boss-dialogue-modal-backdrop");
  const closeBtn = env.byId.get("boss-dialogue-modal-close");
  const modalBody = env.byId.get("boss-dialogue-modal-body");
  const modalThread = env.byId.get("boss-dialogue-modal-thread");

  // 1) Open Expand modal -> shows all Author Dialogue entries, pushes history, locks body
  expandBtn.click();
  const afterOpen = {
    open: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    key: env.byId.get("boss-dialogue-modal-key").textContent,
    title: env.byId.get("boss-dialogue-modal-title").textContent,
    count: modalThread.children.length,
    focusedId: env.getActiveElement() && env.getActiveElement().id,
    history: env.getHistoryStats(),
  };

  // 2) Switch mode inside modal to Full Timeline -> renders all 12 entries & syncs main view
  env.byId.get("boss-dialogue-modal-mode-all").click();
  const afterModalModeAll = {
    mode: hq.state.bossDialogueMode,
    modalCount: modalThread.children.length,
    mainAllActive: env.byId.get("boss-dialogue-mode-all").classList.contains("is-active"),
    modalAllActive: env.byId.get("boss-dialogue-modal-mode-all").classList.contains("is-active"),
  };

  // 3) Scroll modal down & live poll with new message -> preserves scrollTop & no history push
  modalBody.scrollTop = 320;
  ticket1Entries = [
    ...ticket1Entries,
    {
      id: 777, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:25:00Z", content: "Live poll entry inside modal.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterModalPoll = {
    modalCount: modalThread.children.length,
    modalScrollTop: modalBody.scrollTop,
    pushCountAfterPoll: env.getHistoryStats().pushStateCount,
  };

  // 4) Close via Escape -> restores focus to Expand button & unlocks body
  env.documentMock.dispatchEvent({ type: "keydown", key: "Escape" });
  const afterEscClose = {
    open: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    focusedId: env.getActiveElement() && env.getActiveElement().id,
  };

  // 5) Reopen & close via backdrop click
  expandBtn.click();
  backdrop.dispatchEvent({ type: "click", target: backdrop });
  const closedByBackdrop =
    !hq.state.bossDialogueModalOpen &&
    env.getActiveElement().id === "boss-dialogue-expand-btn";

  // 6) Reopen & close via close × button
  expandBtn.click();
  closeBtn.click();
  const closedByButton =
    !hq.state.bossDialogueModalOpen &&
    env.getActiveElement().id === "boss-dialogue-expand-btn";

  // 7) Reopen & close via browser/Android popstate Back gesture
  expandBtn.click();
  const backCountBeforePop = env.getHistoryStats().backCount;
  env.simulateBrowserBack();
  const afterPopstate = {
    open: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    focusedId: env.getActiveElement() && env.getActiveElement().id,
    noExtraHistoryBack: env.getHistoryStats().backCount === backCountBeforePop,
  };

  // 8) GÖDEL Probe 2: Open modal on Ticket 1, arm slow poll, switch to Ticket 2, resolve stale poll
  expandBtn.click();
  holdTicket1 = "ARM";
  const stalePollPromise = hq.selectBossTicket(1);
  await flush();
  await hq.selectBossTicket(2);
  await flush();
  holdTicket1();
  await stalePollPromise;
  await flush();
  const afterTicketSwitchRace = {
    modalOpen: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    selectedTicketId: hq.state.selectedBossTicketId,
    renderedKey: env.byId.get("boss-ticket-key").textContent,
    renderedTitle: env.byId.get("boss-ticket-title").textContent,
  };

  process.stdout.write(JSON.stringify({
    afterOpen,
    afterModalModeAll,
    afterModalPoll,
    afterEscClose,
    closedByBackdrop,
    closedByButton,
    afterPopstate,
    afterTicketSwitchRace,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterOpen"]["open"] is True
    assert res["afterOpen"]["backdropHidden"] is False
    assert res["afterOpen"]["bodyLocked"] is True
    assert res["afterOpen"]["key"] == "TKT-0054"
    assert res["afterOpen"]["title"] == "First Ticket Deep Reader"
    assert res["afterOpen"]["count"] == 8
    assert res["afterOpen"]["focusedId"] == "boss-dialogue-modal-close"
    assert res["afterOpen"]["history"]["pushStateCount"] == 1
    assert res["afterOpen"]["history"]["currentState"] == {"__bossDialogueModal": True}

    assert res["afterModalModeAll"] == {
        "mode": "all",
        "modalCount": 12,
        "mainAllActive": True,
        "modalAllActive": True,
    }
    assert res["afterModalPoll"] == {
        "modalCount": 13,
        "modalScrollTop": 320,
        "pushCountAfterPoll": 1,
    }
    assert res["afterEscClose"] == {
        "open": False,
        "backdropHidden": True,
        "bodyLocked": False,
        "focusedId": "boss-dialogue-expand-btn",
    }
    assert res["closedByBackdrop"] is True
    assert res["closedByButton"] is True
    assert res["afterPopstate"] == {
        "open": False,
        "backdropHidden": True,
        "bodyLocked": False,
        "focusedId": "boss-dialogue-expand-btn",
        "noExtraHistoryBack": True,
    }
    assert res["afterTicketSwitchRace"] == {
        "modalOpen": False,
        "backdropHidden": True,
        "bodyLocked": False,
        "selectedTicketId": 2,
        "renderedKey": "TKT-0099",
        "renderedTitle": "Second Ticket Clean Switch",
    }


def test_mobile_return_to_list_and_reopen_same_ticket_reanchors_viewport() -> None:
    """Leaving mobile detail to list sets re-anchor flag so reopening same ticket re-anchors."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportWidth: 390,
    viewportHeight: 844,
    viewportClientHeight: 340,
    msgHeight: 120,
  });
  env.windowMock.matchMedia = (query) => ({
    matches: String(query || "").includes("max-width: 767px"),
    addEventListener() {},
  });
  const vp = env.byId.get("boss-dialogue-viewport");
  const panel = env.byId.get("boss-tickets-panel");
  const origClientH = Object.getOwnPropertyDescriptor(vp, "clientHeight").get;
  const origScrollH = Object.getOwnPropertyDescriptor(vp, "scrollHeight").get;
  Object.defineProperty(vp, "clientHeight", {
    get() {
      if (panel.dataset.mobileView === "list") return 0;
      return origClientH.call(this);
    },
  });
  Object.defineProperty(vp, "scrollHeight", {
    get() {
      if (panel.dataset.mobileView === "list") return 0;
      return origScrollH.call(this);
    },
  });

  const ticket = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Mobile Re-anchor", description: "Desc",
    context: makeEntries(10),
  };
  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket]) };
    }
    return { ok: true, status: 200, json: async () => ticket };
  });
  await flush();

  // Drill into detail on mobile -> anchors to bottom
  await hq.selectBossTicket(1, { openMobileDetail: true, ticketKey: "TKT-0054" });
  await flush();
  const maxScroll = vp.scrollHeight - vp.clientHeight;
  const anchoredFirstOpen = vp.scrollTop === maxScroll && maxScroll > 0;

  // Open Expand modal, then return to list -> closes modal & marks re-anchor needed;
  // simulate browser CSS display:none resetting scrollTop to 0.
  env.byId.get("boss-dialogue-expand-btn").click();
  hq.setBossMobileView("list");
  vp.scrollTop = 0;
  const afterBackToList = {
    modalOpen: hq.state.bossDialogueModalOpen,
    needsAnchor: hq.state.bossDialogueNeedsAnchorOnTabShow,
  };

  // Re-open the same ticket on mobile -> re-anchors to latest message
  await hq.selectBossTicket(1, { openMobileDetail: true, ticketKey: "TKT-0054" });
  await flush();
  const afterReopenSameTicket = {
    needsAnchor: hq.state.bossDialogueNeedsAnchorOnTabShow,
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: env.byId.get("boss-dialogue-jump-latest").classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({
    anchoredFirstOpen,
    afterBackToList,
    afterReopenSameTicket,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["anchoredFirstOpen"] is True
    assert res["afterBackToList"] == {"modalOpen": False, "needsAnchor": True}
    assert res["afterReopenSameTicket"]["needsAnchor"] is False
    assert res["afterReopenSameTicket"]["maxScrollTop"] > 0
    assert res["afterReopenSameTicket"]["scrollTop"] == res["afterReopenSameTicket"]["maxScrollTop"]
    assert res["afterReopenSameTicket"]["jumpHidden"] is True
