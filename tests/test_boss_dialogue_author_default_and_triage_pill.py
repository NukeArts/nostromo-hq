"""Deterministic static contract, WCAG contrast, and Node VM DOM tests for TKT-0036.

Covers:
- AC-1: Human-first `Speak as` default (`user` / `Ticket Author (You)`), Boss option & reasoning
  helper preservation, cross-ticket reset to `user`, same-ticket poll preservation.
- AC-2: Deterministic comment triage state derivation (`none` | `awaiting` | `handled`) across
  all ticket statuses, comment-only scanning, multi-turn cycles, non-boss comment edge guard,
  live submit/poll/reopen transitions, and view-mode/truncation invariance.
- AC-3: Calm triage status pill rendering in `#boss-dialogue-thread` header, zero stale state
  across early returns and null detail, dark custom tooltip synchronization.
- AC-4 & DES-1..DES-8: WCAG AA contrast >= 4.5:1, zero native `title`, zero unsafe HTML sinks,
  responsive mobile CSS rules, and content-hash asset cache-busting parity.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
        )
    )
    return TestClient(app)


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (system or playwright bundled driver)."""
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


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.lstrip("#")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_css_tokens(css: str) -> dict[str, str]:
    root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    assert root_match is not None, ":root block not found in styles.css"
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_match.group(1)):
        tokens[name.strip()] = value.strip()
    return tokens


def _extract_css_block(css: str, selector_pattern: str) -> str:
    match = re.search(rf"{selector_pattern}\s*\{{", css)
    assert match is not None, f"CSS rule matching {selector_pattern!r} not found"
    idx = match.end() - 1
    depth = 0
    for pos in range(idx, len(css)):
        ch = css[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[match.start() : pos + 1]
    raise AssertionError(f"Unclosed CSS block for {selector_pattern!r}")


class _BossDialogueHTMLInspector(HTMLParser):
    """Inspect Boss dialogue role select, triage pill placement, assets, and native titles."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_title_tags: list[tuple[str, str]] = []
        self.role_options: list[dict[str, Any]] = []
        self._in_role_select = False
        self._current_option: dict[str, Any] | None = None
        self.ask_reasoning_btn: dict[str, Any] | None = None
        self._in_ask_btn = False
        self.triage_pill_attrs: dict[str, str | None] | None = None
        self.triage_pill_text: list[str] = []
        self._in_triage_pill = False
        self._thread_meta_depth = 0
        self.thread_meta_child_ids: list[str] = []
        self._thread_wrap_depth = 0
        self.triage_pill_inside_thread_wrap = False
        self.thread_header_classes: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls_tokens = set((attr_map.get("class") or "").split())

        if "title" in attr_map and tag != "title":
            self.native_title_tags.append((tag, str(attr_map.get("id") or "")))

        if tag == "link" and attr_map.get("rel") == "stylesheet":
            href = attr_map.get("href")
            if href:
                self.stylesheets.append(href)
        if tag == "script":
            src = attr_map.get("src")
            if src:
                self.scripts.append(src)

        if "boss-dialogue-thread-wrap" in cls_tokens:
            self._thread_wrap_depth += 1
        elif self._thread_wrap_depth > 0:
            self._thread_wrap_depth += 1
            if "agent-subsection-header" in cls_tokens:
                self.thread_header_classes = list(cls_tokens)

        if "boss-dialogue-thread-meta" in cls_tokens:
            self._thread_meta_depth += 1
        elif self._thread_meta_depth > 0:
            self._thread_meta_depth += 1
            if attr_map.get("id"):
                self.thread_meta_child_ids.append(str(attr_map["id"]))

        if tag == "span" and attr_map.get("id") == "boss-dialogue-triage-status":
            self.triage_pill_attrs = attr_map
            self._in_triage_pill = True
            self.triage_pill_inside_thread_wrap = self._thread_wrap_depth > 0

        if tag == "select" and attr_map.get("id") == "boss-dialogue-role":
            self._in_role_select = True
        elif self._in_role_select and tag == "option":
            self._current_option = {
                "value": attr_map.get("value"),
                "selected": "selected" in attr_map,
                "label": "",
            }

        if tag == "button" and attr_map.get("id") == "boss-ask-reasoning-btn":
            self.ask_reasoning_btn = {
                "classes": sorted(cls_tokens),
                "label": "",
            }
            self._in_ask_btn = True

    def handle_endtag(self, tag: str) -> None:
        if self._thread_meta_depth > 0:
            self._thread_meta_depth -= 1
        if self._thread_wrap_depth > 0:
            self._thread_wrap_depth -= 1
        if tag == "span" and self._in_triage_pill:
            self._in_triage_pill = False
        if tag == "option" and self._in_role_select and self._current_option is not None:
            self._current_option["label"] = self._current_option["label"].strip()
            self.role_options.append(self._current_option)
            self._current_option = None
        if tag == "select" and self._in_role_select:
            self._in_role_select = False
        if tag == "button" and self._in_ask_btn:
            if self.ask_reasoning_btn is not None:
                self.ask_reasoning_btn["label"] = self.ask_reasoning_btn["label"].strip()
            self._in_ask_btn = False

    def handle_data(self, data: str) -> None:
        if self._current_option is not None:
            self._current_option["label"] += data
        if self._in_ask_btn and self.ask_reasoning_btn is not None:
            self.ask_reasoning_btn["label"] += data
        if self._in_triage_pill:
            self.triage_pill_text.append(data)


# ---------------------------------------------------------------------------
# AC-1, AC-3, AC-4: Static HTML Markup, Security & Cache-Busting Parity
# ---------------------------------------------------------------------------


def test_static_html_boss_dialogue_role_order_triage_pill_and_asset_parity(
    tmp_path: Path,
) -> None:
    """Verify Speak As default order, triage pill markup, security, and content-hash parity."""
    client = _make_client(tmp_path)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    html = index_resp.text

    parser = _BossDialogueHTMLInspector()
    parser.feed(html)

    # AC-1.1: Speak as option order & default selection
    assert parser.role_options == [
        {"value": "user", "selected": True, "label": "Ticket Author (You)"},
        {"value": "boss", "selected": False, "label": "Boss (ask / clarify reasoning)"},
    ]

    # AC-1.2: Secondary reasoning helper button preserved
    assert parser.ask_reasoning_btn is not None
    assert parser.ask_reasoning_btn["label"] == "Ask author about reasoning"
    assert "btn-secondary" in parser.ask_reasoning_btn["classes"]
    assert "btn-primary" not in parser.ask_reasoning_btn["classes"]

    # AC-3.1: Triage pill placed inside .boss-dialogue-thread-wrap header beside count
    assert parser.triage_pill_inside_thread_wrap is True
    assert "boss-dialogue-thread-header" in parser.thread_header_classes
    assert parser.thread_meta_child_ids == [
        "boss-dialogue-triage-status",
        "boss-dialogue-count",
    ]
    assert parser.triage_pill_attrs is not None
    pill_classes = set((parser.triage_pill_attrs.get("class") or "").split())
    assert {"boss-triage-pill", "hidden"}.issubset(pill_classes)
    assert parser.triage_pill_attrs.get("role") == "status"
    assert parser.triage_pill_attrs.get("aria-live") == "polite"
    assert parser.triage_pill_attrs.get("data-triage-state") == "none"
    assert parser.triage_pill_attrs.get("tabindex") == "0"
    assert "title" not in parser.triage_pill_attrs
    assert "".join(parser.triage_pill_text).strip() == ""

    # AC-4.1: Zero native title attributes in HTML
    assert parser.native_title_tags == []

    # AC-4.2: Static asset version uses content-hash ?v=<sha256[:8]> with byte parity & no-cache
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    for versioned, unversioned in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        u_resp = client.get(unversioned)
        assert v_resp.status_code == 200
        assert u_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert u_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == u_resp.content
        assert versioned == f"{unversioned}?v={hashlib.sha256(u_resp.content).hexdigest()[:8]}"
        assert "no-cache" in v_resp.headers.get("cache-control", "").lower()

    # AC-4.1: Zero unsafe HTML sinks or native `.title =` assignments in app.js
    js = client.get("/static/app.js").text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js, f"Unsafe HTML sink {forbidden!r} found in app.js"
    assert re.search(r"\.title\s*=", js) is None, "Native .title assignment found in app.js"
    assert "deriveBossDialogueTriageState" in js
    assert "renderBossDialogueTriageStatus" in js


def test_css_triage_pill_tokens_wcag_contrast_and_mobile_wrapping(tmp_path: Path) -> None:
    """AC-4 & DES-2..DES-7: Verify WCAG AA >= 4.5:1, calm static cues, and mobile layout."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    assert css.count("{") == css.count("}"), "Unbalanced braces in styles.css"

    tokens = _parse_css_tokens(css)
    # Awaiting pill: --info-text on --info-bg
    awaiting_ratio = _contrast_ratio(tokens["--info-text"], tokens["--info-bg"])
    assert awaiting_ratio >= 4.5, f"Awaiting pill contrast {awaiting_ratio:.2f} < 4.5"

    # Handled pill: --ok-text on --ok-bg
    handled_ratio = _contrast_ratio(tokens["--ok-text"], tokens["--ok-bg"])
    assert handled_ratio >= 4.5, f"Handled pill contrast {handled_ratio:.2f} < 4.5"

    # Speak as select: --text-primary on --bg-input
    select_ratio = _contrast_ratio(tokens["--text-primary"], tokens["--bg-input"])
    assert select_ratio >= 4.5, f"Select contrast {select_ratio:.2f} < 4.5"

    # Dialogue count: --text-secondary on --bg-card
    count_ratio = _contrast_ratio(tokens["--text-secondary"], tokens["--bg-card"])
    assert count_ratio >= 4.5, f"Count contrast {count_ratio:.2f} < 4.5"

    # Custom tooltip: --text-primary on --bg-panel
    tooltip_ratio = _contrast_ratio(tokens["--text-primary"], tokens["--bg-panel"])
    assert tooltip_ratio >= 4.5, f"Tooltip contrast {tooltip_ratio:.2f} < 4.5"

    # Pill rules use shared tokens, static ::before indicators, and zero alarm animations
    pill_base = _extract_css_block(css, r"\.boss-triage-pill")
    assert "white-space: nowrap;" in pill_base
    assert "animation" not in pill_base

    pill_focus = _extract_css_block(css, r"\.boss-triage-pill:focus-visible")
    assert "outline: 2px solid var(--accent);" in pill_focus

    awaiting_block = _extract_css_block(css, r"\.boss-triage-pill\.is-awaiting")
    assert "var(--info-bg)" in awaiting_block
    assert "var(--info-border)" in awaiting_block
    assert "var(--info-text)" in awaiting_block
    assert "animation" not in awaiting_block

    awaiting_before = _extract_css_block(css, r"\.boss-triage-pill\.is-awaiting::before")
    assert "width: 6px;" in awaiting_before
    assert "height: 6px;" in awaiting_before
    assert "border-radius: 50%;" in awaiting_before
    assert "animation" not in awaiting_before

    handled_block = _extract_css_block(css, r"\.boss-triage-pill\.is-handled")
    assert "var(--ok-bg)" in handled_block
    assert "var(--ok-border)" in handled_block
    assert "var(--ok-text)" in handled_block

    handled_before = _extract_css_block(css, r"\.boss-triage-pill\.is-handled::before")
    assert 'content: "✓";' in handled_before

    # Mobile (@media max-width: 640px) left-aligns thread meta & preserves >=34px touch targets
    mobile_640 = _extract_css_block(css, r"@media\s*\(max-width:\s*640px\)")
    assert ".boss-dialogue-thread-meta" in mobile_640
    assert "justify-content: flex-start;" in mobile_640
    assert ".boss-role-select-wrap" in mobile_640
    assert "min-height: 36px;" in mobile_640
    assert "min-height: 34px;" in mobile_640


# ---------------------------------------------------------------------------
# Node VM Behavioral Tests (AC-1, AC-2, AC-3, AC-5)
# ---------------------------------------------------------------------------


_VM_HARNESS_PRELUDE = r"""
const assert = require("assert");
const vm = require("vm");
const fs = require("fs");

const appSource = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(owner) {
    this._owner = owner;
    this._set = new Set();
  }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  add(...tokens) {
    for (const t of tokens) if (t) this._set.add(t);
  }
  remove(...tokens) {
    for (const t of tokens) this._set.delete(t);
  }
  toggle(token, force) {
    if (force === undefined) {
      if (this._set.has(token)) {
        this._set.delete(token);
        return false;
      }
      this._set.add(token);
      return true;
    }
    if (force) this._set.add(token);
    else this._set.delete(token);
    return Boolean(force);
  }
  contains(token) {
    return this._set.has(token);
  }
  toString() {
    return Array.from(this._set).join(" ");
  }
}

class MockElement {
  constructor(tagName = "div", id = "") {
    this.tagName = String(tagName).toUpperCase();
    this.nodeType = this.tagName === "#TEXT" ? 3 : this.tagName === "#FRAGMENT" ? 11 : 1;
    this.id = id;
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.attributes = Object.create(null);
    this.dataset = Object.create(null);
    this.style = Object.create(null);
    this.listeners = Object.create(null);
    this.classList = new MockClassList(this);
    this._textContent = "";
    this.value = "";
    this.disabled = false;
    this.checked = false;
    this.open = false;
    this.tabIndex = 0;
    this.isConnected = true;
    this.offsetWidth = 140;
    this.offsetHeight = 24;
  }
  get className() {
    return this.classList.toString();
  }
  set className(val) {
    this.classList._syncFromString(val);
  }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this.children = [];
    this._textContent = val === null || val === undefined ? "" : String(val);
  }
  get firstChild() {
    return this.children.length > 0 ? this.children[0] : null;
  }
  appendChild(child) {
    if (!child) return child;
    if (child.tagName === "#FRAGMENT") {
      for (const grand of child.children) {
        grand.parentNode = this;
        grand.parentElement = this;
        this.children.push(grand);
      }
      child.children = [];
      return child;
    }
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
    }
    return child;
  }
  setAttribute(name, value) {
    const strVal = String(value);
    this.attributes[name] = strVal;
    if (name === "class") this.className = strVal;
    if (name === "id") this.id = strVal;
    if (name.startsWith("data-")) {
      const camel = name
        .slice(5)
        .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = strVal;
    }
  }
  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name)
      ? this.attributes[name]
      : null;
  }
  hasAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name);
  }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name.startsWith("data-")) {
      const camel = name
        .slice(5)
        .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      delete this.dataset[camel];
    }
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(event) {
    const type = event && event.type ? event.type : String(event);
    const ev =
      typeof event === "object"
        ? { preventDefault() {}, stopPropagation() {}, target: this, ...event }
        : { type, preventDefault() {}, stopPropagation() {}, target: this };
    for (const fn of this.listeners[type] || []) {
      fn.call(this, ev);
    }
  }
  click() {
    this.dispatchEvent({ type: "click" });
  }
  focus() {
    documentMock.activeElement = this;
  }
  matches(selector) {
    if (selector === ":focus-visible") return true;
    return false;
  }
  querySelectorAll() {
    return [];
  }
  querySelector() {
    return null;
  }
  getBoundingClientRect() {
    return { top: 40, left: 120, right: 260, bottom: 64, width: 140, height: 24 };
  }
}

const byId = Object.create(null);
function register(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  byId[id] = node;
  return node;
}

[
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
  ["overview-active-crews-notice", "div", "hidden"],
  ["overview-active-crews-grid", "div"],
  ["boss-active-crews", "section"],
  ["boss-active-crews-summary", "span"],
  ["boss-active-crews-badge", "span"],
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
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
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
  ["boss-dialogue-triage-status", "span", "boss-triage-pill hidden"],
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
  ["workloads-user", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["workloads-list", "div"],
  ["count-pytest", "span"],
  ["count-chromium", "span"],
  ["count-podman", "span"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"],
  ["kpi-velocity-value", "span"],
  ["kpi-velocity-sub", "span"],
  ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"],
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
].forEach(([id, tag, cls]) => register(id, tag, cls));

// Mirror HTML initial default selection (`<option value="user" selected>`)
byId["boss-dialogue-role"].value = "user";
byId["refresh-interval"].value = "15";
byId["boss-dialogue-triage-status"].setAttribute("data-triage-state", "none");

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = register(`tab-${t}`, "button", "tab-btn");
  b.dataset.tab = t;
  return b;
});

const docListeners = Object.create(null);
const documentBody = new MockElement("body");
documentBody.appendChild(byId["nostromo-tooltip"]);
const documentMock = {
  activeElement: null,
  body: documentBody,
  documentElement: new MockElement("html"),
  getElementById(id) {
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
    n.textContent = text;
    return n;
  },
  addEventListener(type, fn) {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
  dispatchEvent(ev) {
    for (const fn of docListeners[ev.type] || []) fn(ev);
  },
};

const flushMicrotasks = async () => {
  for (let i = 0; i < 12; i += 1) {
    await new Promise((r) => setImmediate(r));
  }
};
"""


def _run_node_scenario(tmp_path: Path, scenario_js: str) -> None:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for DOM behavioral tests"
    client = _make_client(tmp_path)
    app_js = client.get("/static/app.js").text
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(app_js, encoding="utf-8")

    runner_path = tmp_path / "runner.js"
    runner_path.write_text(_VM_HARNESS_PRELUDE + "\n" + scenario_js, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(runner_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, (
        f"Node VM scenario failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_node_vm_speak_as_default_submit_switch_reset_and_poll_preservation(
    tmp_path: Path,
) -> None:
    """AC-1 & AC-3: Default author submit, Boss override, reasoning helper, switch & poll."""
    scenario = r"""
const ticketsById = {
  1: {
    id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    type: "feature",
    title: "Blocked ticket A",
    description: "Needs author clarification.",
    status: "blocked",
    branch: "feat/TKT-0001",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [],
  },
  2: {
    id: 2,
    ticket_key: "TKT-0002",
    project: "nostromo-hq",
    type: "bug",
    title: "Blocked ticket B",
    description: "Second blocked ticket.",
    status: "blocked",
    branch: "fix/TKT-0002",
    commit_hash: null,
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [],
  },
};

const dialoguePosts = [];
let nextCommentId = 100;
let failNextPost = false;

function buildTicketsPayload() {
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T08:00:00Z",
          git_commit: "ae5ffbf",
          metrics: { status: "ok", source: "test" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: buildTicketsPayload(),
          crew: {
            status: "ok",
            error: null,
            active_projects: [],
            max_concurrent_crews: 2,
            runs: [],
          },
        };
      },
    };
  }
  const dlgMatch = /^\/api\/tickets\/(\d+)\/dialogue$/.exec(path);
  if (dlgMatch && method === "POST") {
    const id = Number(dlgMatch[1]);
    const body = JSON.parse(opts.body || "{}");
    dialoguePosts.push({ id, body });
    if (failNextPost) {
      failNextPost = false;
      return { ok: false, status: 502, async json() { return { detail: "Upstream failure" }; } };
    }
    const entry = {
      id: nextCommentId++,
      ticket_id: id,
      role: body.role,
      kind: "comment",
      content: body.content,
      artifact_path: null,
      created_at: "2026-12-10T08:05:00Z",
    };
    ticketsById[id].context.push(entry);
    return { ok: true, status: 201, async json() { return entry; } };
  }
  const detailMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (detailMatch && method === "GET") {
    const id = Number(detailMatch[1]);
    const item = ticketsById[id];
    return { ok: true, status: 200, async json() { return JSON.parse(JSON.stringify(item)); } };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  console,
  document: documentMock,
  window: {
    location: { hash: "#boss" },
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    history: { replaceState() {} },
    addEventListener() {},
    scrollTo() {},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  },
  location: { hash: "#boss" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: fetchMock,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  URLSearchParams,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSource, sandbox);

(async () => {
  await flushMicrotasks();

  const roleSelect = byId["boss-dialogue-role"];
  const input = byId["boss-dialogue-input"];
  const form = byId["boss-dialogue-form"];
  const pill = byId["boss-dialogue-triage-status"];
  const askBtn = byId["boss-ask-reasoning-btn"];
  const errBanner = byId["boss-dialogue-error"];

  // 1. Initial load: Ticket 1 selected, default role is "user", pill hidden (0 comments)
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);

  // 2. Submit without touching dropdown -> posts role: "user" & flips pill to Awaiting Boss triage…
  input.value = "Please reopen this with the updated requirement.";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();

  assert.strictEqual(dialoguePosts.length, 1);
  assert.deepStrictEqual(dialoguePosts[0], {
    id: 1,
    body: { role: "user", content: "Please reopen this with the updated requirement." },
  });
  assert.strictEqual(input.value, "");
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.classList.contains("is-awaiting"), true);
  assert.strictEqual(pill.classList.contains("is-handled"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.ok(pill.getAttribute("data-tooltip").includes("Boss Comment Watcher"));
  assert.strictEqual(pill.hasAttribute("title"), false);

  // 3. Submit failure preserves role, draft, and triage pill untouched
  roleSelect.value = "boss";
  input.value = "Draft that fails";
  failNextPost = true;
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();

  assert.strictEqual(errBanner.classList.contains("hidden"), false);
  assert.strictEqual(roleSelect.value, "boss");
  assert.strictEqual(input.value, "Draft that fails");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");

  // 4. Successful submit with manually chosen "boss" role -> posts role: "boss" & flips to Handled
  input.value = "Triaged: reopening now.";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();

  assert.strictEqual(dialoguePosts[dialoguePosts.length - 1].body.role, "boss");
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.classList.contains("is-handled"), true);
  assert.strictEqual(pill.classList.contains("is-awaiting"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");
  assert.ok(pill.getAttribute("data-tooltip").includes("already replied"));
  assert.strictEqual(pill.hasAttribute("title"), false);

  // 5. Fallback safety: if roleSelect.value is unexpected/blank, fallback resolves to "user"
  roleSelect.value = "";
  input.value = "Follow-up after unexpected select state";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();
  assert.strictEqual(dialoguePosts[dialoguePosts.length - 1].body.role, "user");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // 6. Click "Ask author about reasoning" -> sets role="boss", prefills prompt, focuses input
  askBtn.click();
  assert.strictEqual(roleSelect.value, "boss");
  assert.ok(input.value.includes("Reasoning check for TKT-0001:"));
  assert.strictEqual(documentMock.activeElement, input);
  assert.strictEqual(byId["boss-dialogue-mode-write"].getAttribute("aria-pressed"), "true");

  // 7. Same-ticket background refresh poll MUST preserve role="boss" and typed draft
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(roleSelect.value, "boss");
  assert.ok(input.value.includes("Reasoning check for TKT-0001:"));

  // 8. Switch to Ticket 2 -> resets role to "user", clears pill cleanly, next submit sends "user"
  const ticketCards = byId["boss-ticket-list"].children;
  assert.strictEqual(ticketCards.length, 2);
  ticketCards[1].click();
  // Immediately upon switch (before fetch resolves), role is reset & pill is hidden
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);

  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);

  input.value = "Author reply on Ticket 2";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();
  assert.deepStrictEqual(dialoguePosts[dialoguePosts.length - 1], {
    id: 2,
    body: { role: "user", content: "Author reply on Ticket 2" },
  });
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_scenario(tmp_path, scenario)


def test_node_vm_triage_state_matrix_edge_guards_modes_reopen_and_tooltips(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, AC-5: State matrix, non-comment isolation, multi-turn, reopen, null detail."""
    scenario = r"""
let commentSeq = 1;
function makeEntry(ticketId, role, kind, content) {
  return {
    id: commentSeq++,
    ticket_id: ticketId,
    role,
    kind,
    content,
    artifact_path: null,
    created_at: `2026-12-10T08:${String(commentSeq).padStart(2, "0")}:00Z`,
  };
}

let ticketsById = {
  // 1: Blocked with 8 multi-turn comments ending in user (tests truncation + mode toggle + reopen)
  1: {
    id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    type: "feature",
    title: "Multi-turn blocked ticket",
    description: "Has 8 dialogue entries.",
    status: "blocked",
    branch: "feat/TKT-0001",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [
      makeEntry(1, "user", "comment", "Turn 1 user"),
      makeEntry(1, "boss", "comment", "Turn 2 boss"),
      makeEntry(1, "user", "comment", "Turn 3 user"),
      makeEntry(1, "boss", "comment", "Turn 4 boss"),
      makeEntry(1, "user", "comment", "Turn 5 user"),
      makeEntry(1, "boss", "comment", "Turn 6 boss"),
      makeEntry(1, "system", "status_change", "Status changed from in_review to blocked"),
      makeEntry(1, "user", "comment", "Turn 7 latest user"),
      makeEntry(1, "system", "git_event", "Commit abc1234"),
      makeEntry(1, "qa", "qa_report", "QA failed cycle 1"),
    ],
  },
  // 2: Done ticket with 0 dialogue entries (tests visibleEntries.length === 0 early return)
  2: {
    id: 2,
    ticket_key: "TKT-0002",
    project: "nostromo-hq",
    type: "task",
    title: "Done ticket with zero dialogue",
    description: "No comments.",
    status: "done",
    branch: null,
    commit_hash: "abc1234",
    created_at: "2026-12-10T01:01:00Z",
    updated_at: "2026-12-10T02:01:00Z",
    context: [
      makeEntry(2, "system", "status_change", "Status changed from in_review to done"),
    ],
  },
  // 3: Done ticket with boss-only comments (0 user comments -> MUST be none)
  3: {
    id: 3,
    ticket_key: "TKT-0003",
    project: "nostromo-hq",
    type: "bug",
    title: "Done with boss-only comments",
    description: "Boss notes only.",
    status: "done",
    branch: null,
    commit_hash: "def5678",
    created_at: "2026-12-10T01:02:00Z",
    updated_at: "2026-12-10T02:02:00Z",
    context: [
      makeEntry(3, "boss", "comment", "Merged and verified."),
    ],
  },
  // 4: Done ticket with user comment followed by non-comment entries -> awaiting
  4: {
    id: 4,
    ticket_key: "TKT-0004",
    project: "nostromo-hq",
    type: "feature",
    title: "Done with user comment + non-comment timeline",
    description: "Non-comments must not clear awaiting.",
    status: "done",
    branch: null,
    commit_hash: "fed9876",
    created_at: "2026-12-10T01:03:00Z",
    updated_at: "2026-12-10T02:03:00Z",
    context: [
      makeEntry(4, "user", "comment", "Actually one tweak needed!"),
      makeEntry(4, "system", "status_change", "Status changed from in_review to done"),
      makeEntry(4, "dev", "git_event", "Pushed branch"),
      makeEntry(4, "boss", "spec", "SPEC.md"),
      makeEntry(4, "ui-designer", "design", "DESIGN.md"),
      makeEntry(4, "dev", "handoff", "DEV_HANDOFF.md"),
      makeEntry(4, "qa", "qa_report", "QA_REPORT.md"),
      makeEntry(4, "ui-grader", "ui_grade", "UI_GRADE.md"),
    ],
  },
  // 5: Done ticket with user comment followed by system comment (no boss reply) -> none
  5: {
    id: 5,
    ticket_key: "TKT-0005",
    project: "nostromo-hq",
    type: "bug",
    title: "Done with system comment after user",
    description: "Edge guard.",
    status: "done",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:04:00Z",
    updated_at: "2026-12-10T02:04:00Z",
    context: [
      makeEntry(5, "boss", "comment", "Earlier boss note"),
      makeEntry(5, "user", "comment", "Author comment"),
      makeEntry(5, "system", "comment", "Automated system audit note"),
    ],
  },
  // 6: Done ticket with user -> boss -> system comment -> handled (lastBossIdx > lastUserIdx)
  6: {
    id: 6,
    ticket_key: "TKT-0006",
    project: "nostromo-hq",
    type: "task",
    title: "Done with user -> boss -> system",
    description: "Boss already replied after latest user comment.",
    status: "done",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [
      makeEntry(6, "user", "comment", "Question"),
      makeEntry(6, "boss", "comment", "Answered"),
      makeEntry(6, "system", "comment", "Post-triage log"),
    ],
  },
  // 7: Open ticket with latest user comment -> none
  7: {
    id: 7,
    ticket_key: "TKT-0007",
    project: "nostromo-hq",
    type: "feature",
    title: "Open ticket with user comment",
    description: "Not watched.",
    status: "open",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:06:00Z",
    updated_at: "2026-12-10T02:06:00Z",
    context: [makeEntry(7, "user", "comment", "Note on open ticket")],
  },
  // 8: In-progress ticket with user -> boss -> none
  8: {
    id: 8,
    ticket_key: "TKT-0008",
    project: "nostromo-hq",
    type: "feature",
    title: "In-progress ticket",
    description: "Not watched.",
    status: "in_progress",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:07:00Z",
    updated_at: "2026-12-10T02:07:00Z",
    context: [
      makeEntry(8, "user", "comment", "User"),
      makeEntry(8, "boss", "comment", "Boss"),
    ],
  },
  // 9: In-review ticket with user comment -> none
  9: {
    id: 9,
    ticket_key: "TKT-0009",
    project: "nostromo-hq",
    type: "feature",
    title: "In-review ticket",
    description: "Not watched.",
    status: "in_review",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:08:00Z",
    updated_at: "2026-12-10T02:08:00Z",
    context: [makeEntry(9, "user", "comment", "Checking in")],
  },
};

let emptyTicketListMode = false;

function buildTicketsPayload() {
  if (emptyTicketListMode) {
    return {
      status: "ok",
      error: null,
      source: "test",
      total: 0,
      by_status: { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      projects: [],
      tickets: [],
    };
  }
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T08:00:00Z",
          git_commit: "ae5ffbf",
          metrics: { status: "ok", source: "test" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: buildTicketsPayload(),
          crew: {
            status: "ok",
            error: null,
            active_projects: [],
            max_concurrent_crews: 2,
            runs: [],
          },
        };
      },
    };
  }
  if (path === "/api/tickets" && method === "GET") {
    return { ok: true, status: 200, async json() { return buildTicketsPayload(); } };
  }
  const statusMatch = /^\/api\/tickets\/(\d+)\/status$/.exec(path);
  if (statusMatch && method === "PATCH") {
    const id = Number(statusMatch[1]);
    const body = JSON.parse(opts.body || "{}");
    ticketsById[id].status = body.status;
    ticketsById[id].context.push(
      makeEntry(id, "system", "status_change", `Status changed from blocked to ${body.status}`)
    );
    return {
      ok: true,
      status: 200,
      async json() { return JSON.parse(JSON.stringify(ticketsById[id])); },
    };
  }
  const detailMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (detailMatch && method === "GET") {
    const id = Number(detailMatch[1]);
    return {
      ok: true,
      status: 200,
      async json() { return JSON.parse(JSON.stringify(ticketsById[id])); },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  console,
  document: documentMock,
  window: {
    location: { hash: "#boss" },
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    history: { replaceState() {} },
    addEventListener() {},
    scrollTo() {},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  },
  location: { hash: "#boss" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: fetchMock,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  URLSearchParams,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSource, sandbox);

function findTicketCard(key) {
  // Expand ticket list if disclosure toggle is present
  const disclosure = byId["boss-ticket-list-disclosure"];
  if (!disclosure.classList.contains("hidden")) {
    const btn = disclosure.children.find((c) => c.tagName === "BUTTON");
    if (btn && btn.textContent.startsWith("Show all")) btn.click();
  }
  return byId["boss-ticket-list"].children.find((c) => c.textContent.includes(key));
}

(async () => {
  await flushMicrotasks();

  const pill = byId["boss-dialogue-triage-status"];
  const tooltip = byId["nostromo-tooltip"];

  // Open ticket TKT-0007 is auto-selected first -> MUST be hidden ("none")
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0007");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // Select TKT-0001 (Blocked, 7 comments ending in user + trailing non-comments, collapsed to 5)
  findTicketCard("TKT-0001").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(byId["boss-dialogue-thread"].children.length, 5);

  // Keyboard focusin on visible pill triggers dark custom tooltip
  documentMock.dispatchEvent({ type: "focusin", target: pill });
  assert.strictEqual(tooltip.classList.contains("hidden"), false);
  assert.ok(tooltip.textContent.includes("Boss Comment Watcher"));

  // Expand thread from 5 to all 7 entries -> pill stays Awaiting Boss triage…
  const expandBtn = byId["boss-dialogue-disclosure-bar"].children.find(
    (c) => c.tagName === "BUTTON"
  );
  assert.ok(expandBtn);
  expandBtn.click();
  assert.strictEqual(byId["boss-dialogue-thread"].children.length, 7);
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // Switch to Full Timeline mode -> pill stays Awaiting Boss triage…
  byId["boss-dialogue-mode-all"].click();
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // Switch back to Author Dialogue mode -> pill stays Awaiting Boss triage…
  byId["boss-dialogue-mode-chat"].click();
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");

  // Background poll appends boss reply -> pill transitions immediately to Handled by Boss
  ticketsById[1].context.push(makeEntry(1, "boss", "comment", "Boss triage reply"));
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.classList.contains("is-handled"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");

  // Reopen TKT-0001 -> status becomes "open" -> pill hides immediately & tooltip closes
  byId["boss-reopen-ticket-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-status"].textContent, "Open");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);
  assert.strictEqual(tooltip.classList.contains("hidden"), true);

  // Select TKT-0004 (Done, user comment + 7 non-comment entries) -> Awaiting Boss triage…
  findTicketCard("TKT-0004").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");

  // Switch directly from awaiting TKT-0004 to TKT-0002 (Done, 0 dialogue entries -> early return!)
  findTicketCard("TKT-0002").click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.ok(byId["boss-dialogue-thread"].textContent.includes("No Boss ↔ Author dialogue yet"));
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);

  // TKT-0003 (Done, boss-only comments) -> none
  findTicketCard("TKT-0003").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // TKT-0005 (Done, boss -> user -> system comment, no boss after user) -> none
  findTicketCard("TKT-0005").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // TKT-0006 (Done, user -> boss -> system comment) -> handled
  findTicketCard("TKT-0006").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");

  // TKT-0008 (In Progress) -> none
  findTicketCard("TKT-0008").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // TKT-0009 (In Review) -> none
  findTicketCard("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // Select awaiting TKT-0004 again, then poll empty ticket list (detail === null) -> pill cleared
  findTicketCard("TKT-0004").click();
  await flushMicrotasks();
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  emptyTicketListMode = true;
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-dialogue-detail"].classList.contains("hidden"), true);
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_scenario(tmp_path, scenario)
