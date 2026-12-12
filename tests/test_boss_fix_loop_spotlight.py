"""Deterministic tests for TKT-0035: Fix-Loop Feedback Spotlight on Cycle 2+ & Report Jump."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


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


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


class _SpotlightHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.all_ids: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "id" in attr_map and attr_map["id"]:
            self.all_ids.append(attr_map["id"])
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if "title" in attr_map:
            self.native_titles.append((tag, str(attr_map.get("title") or "")))


# ---------------------------------------------------------------------------
# AC-4 & DES-1..DES-8: Static HTML, CSS, WCAG AA Contrast, Security & Content-Hash Parity
# ---------------------------------------------------------------------------


def test_static_html_css_wcag_aa_and_v20_parity(tmp_path: Path) -> None:
    """Verify HTML consolidation, spotlight CSS, WCAG AA >= 4.5:1, XSS hygiene & hash parity."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    html_resp = client.get("/")
    parser = _SpotlightHtmlParser()
    parser.feed(html_resp.text)
    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.native_titles == []

    css_v20 = client.get(parser.stylesheets[0])
    css_plain = client.get("/static/styles.css")
    js_v20 = client.get(parser.scripts[0])
    js_plain = client.get("/static/app.js")

    for resp in (html_resp, css_v20, css_plain, js_v20, js_plain):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_plain.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_plain.content).hexdigest()[:8]}"
    )

    assert css_v20.content == css_plain.content
    assert js_v20.content == js_plain.content

    html = html_resp.text
    css = css_v20.text
    js = js_v20.text

    # Consolidated inside existing #boss-crew-friction directly below #boss-crew-stepper
    assert html.index('id="boss-crew-stepper"') < html.index('id="boss-crew-friction"')
    assert html.index('id="boss-crew-friction"') < html.index('id="boss-crew-log-box"')
    assert 'id="boss-crew-friction-label"' in html
    assert 'id="boss-crew-friction-text"' in html
    assert 'id="boss-crew-friction-actions"' in html

    # Balanced CSS braces and required spotlight/jump/beacon selectors
    assert css.count("{") == css.count("}")
    for selector in (
        ".crew-friction.is-fix-loop-spotlight .crew-friction-body",
        ".crew-friction.is-fix-loop-spotlight .crew-friction-text",
        ".crew-friction.is-fix-loop-spotlight #boss-crew-friction-actions",
        ".crew-friction-jump-btn",
        ".crew-friction-jump-btn:hover",
        ".crew-friction-jump-btn:focus-visible",
        ".boss-dialogue-msg.is-spotlight-target",
    ):
        assert selector in css, f"Missing expected CSS rule: {selector}"

    # Jump button respects strict accent budget (never --accent-strong)
    jump_rule = re.search(r"\.crew-friction-jump-btn\s*\{([^}]+)\}", css)
    assert jump_rule is not None
    assert "--accent-strong" not in jump_rule.group(1)

    # Scroll margin breathing room on timeline cards
    msg_rule = re.search(r"\.boss-dialogue-msg\s*\{([^}]+)\}", css)
    assert msg_rule is not None
    assert "scroll-margin-top: 12px;" in msg_rule.group(1)

    # Reduced motion covers jump button and target beacon
    rm_match = re.search(r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]+?)\n\}", css)
    assert rm_match is not None
    assert ".crew-friction-jump-btn" in rm_match.group(1)
    assert ".boss-dialogue-msg.is-spotlight-target" in rm_match.group(1)

    # Mobile (@media (max-width: 767px)) vertical stacking & >= 34px touch target
    mobile_match = re.search(r"@media\s*\(max-width:\s*767px\)\s*\{([\s\S]+?)\n\}", css)
    assert mobile_match is not None
    mobile_css = mobile_match.group(1)
    assert ".crew-friction.is-fix-loop-spotlight" in mobile_css
    assert re.search(r"\.crew-friction-jump-btn\s*\{[^}]*min-height:\s*36px;", mobile_css)

    # WCAG AA >= 4.5:1 across all spotlight tokens from DESIGN.md
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    warn_bg = palette["--warn-bg"]
    for label, fg, bg in (
        ("spotlight prose", palette["--text-primary"], warn_bg),
        ("spotlight label", palette["--warn-text"], warn_bg),
        ("spotlight inline code", palette["--info-text"], "#221907"),
        ("spotlight ticket chip", palette["--info-text"], "#18232d"),
        ("spotlight sha chip", palette["--text-primary"], "#241b08"),
        ("jump button default", "#fef08a", "#241b08"),
        ("jump button hover", "#fef9c3", "#4a3811"),
        ("toggle default", "#93d5ff", warn_bg),
        ("toggle hover", "#bae6fd", "#4a3811"),
        ("focus-visible ring on warn", palette["--accent"], warn_bg),
        ("target beacon primary", palette["--text-primary"], "#1a1912"),
        ("target beacon muted", palette["--text-muted"], "#1a1912"),
    ):
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {label}: {ratio:.2f}:1 ({fg} on {bg})"

    # Zero XSS sinks or native .title assignments in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert ".title =" not in js


# ---------------------------------------------------------------------------
# AC-1, AC-2, AC-3, AC-5 & GÖDEL Probes 1..6: End-to-End Node VM DOM Suite
# ---------------------------------------------------------------------------


def test_frontend_node_dom_fix_loop_spotlight_and_one_click_jump(tmp_path: Path) -> None:
    """Comprehensive Node VM behavioral verification of TKT-0035 spotlight & one-click jump."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral frontend tests"

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;
let reducedMotion = false;
const scrollCalls = [];

// Track timers so Probe 6 can verify timer cancellation deterministically
let nextTimerId = 100;
const activeTimers = new Map();
const clearedTimerIds = [];
function trackedSetTimeout(fn, delay) {
  if (delay === 0) {
    return setTimeout(fn, 0);
  }
  const id = nextTimerId++;
  activeTimers.set(id, { fn, delay });
  return id;
}
function trackedClearTimeout(id) {
  if (activeTimers.has(id)) {
    activeTimers.delete(id);
    clearedTimerIds.push(id);
  }
  clearTimeout(id);
}

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() {
      return attrs.get("title") || "";
    },
    set title(v) {
      nativeTitleAssignments += 1;
      attrs.set("title", String(v));
    },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    scrollIntoView(opts) {
      scrollCalls.push({
        key: attrs.get("data-context-entry-key") || this.id || this.tagName,
        opts,
      });
    },
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 };
    },
  };
}

function walkNodes(root, acc = []) {
  if (!root) return acc;
  acc.push(root);
  if (Array.isArray(root.children)) {
    for (const c of root.children) walkNodes(c, acc);
  }
  return acc;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id.endsWith("-input") ? "textarea" : "div";
    byId.set(id, createElementMock(tag, id));
  }
  return byId.get(id);
}

const tabBtns = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  return btn;
});
const tabPanels = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const panel = createElementMock("section", `panel-tab-${tab}`);
  byId.set(panel.id, panel);
  return panel;
});

const documentMock = {
  body: createElementMock("body"),
  documentElement: { clientWidth: 1440, clientHeight: 900, scrollWidth: 1440 },
  activeElement: null,
  getElementById(id) { return getOrCreateById(id); },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const c of child.children) this.children.push(c);
          child.children = [];
          return child;
        }
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]" || sel === ".tab-btn") return tabBtns;
    if (sel === ".tab-panel") return tabPanels;
    return [];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const longPaddingLines = [
  "Line 1: Full reproduction steps and stack trace details for developer review.",
  "Line 2: Checked desktop 1440x900 and mobile 390x844 viewports thoroughly.",
  "Line 3: Verified contrast ratios and ARIA landmarks across active states.",
  "Line 4: Verified polling behavior does not reset state or scroll position.",
  "Line 5: Extra diagnostic evidence ensuring clamped markdown exceeds 4 lines and 280 chars.",
].join("\n\n");

function mkEntry(id, ticketId, role, kind, content, createdAt, extra = {}) {
  return { id, ticket_id: ticketId, role, kind, content, created_at: createdAt, ...extra };
}

// Build rich multi-ticket dataset covering all ACs & GÖDEL Probes 1..6
const ticketsById = {
  // 1. Cycle 1 running -> NO spotlight
  "1": {
    id: 1,
    ticket_key: "TKT-0101",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 1 clean run",
    description: "Initial Cycle 1 development.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:05:00+01:00",
    context: [
      mkEntry(101, 1, "boss", "comment", "Spec ready.", "2026-12-10T01:01:00+01:00"),
    ],
  },

  // 2. Cycle 2 (autopilot, friction_summary: null), QA FAIL + UI PASS, 12 entries (Probe 4)
  "2": {
    id: 2,
    ticket_key: "TKT-0102",
    project: "nostromo-hq",
    type: "feature",
    title: "Autopilot C2 QA fail + deep timeline",
    description: "Deep timeline test.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      mkEntry(200, 2, "boss", "comment", "Kickoff discussion.", "2026-12-10T01:00:00+01:00"),
      mkEntry(
        201, 2, "system", "status_change",
        "Status changed from open to in_progress", "2026-12-10T01:02:00+01:00"
      ),
      mkEntry(202, 2, "dev", "dev_handoff", "Cycle 1 handoff.", "2026-12-10T01:10:00+01:00"),
      // Index 3: Failing QA report hidden behind DEFAULT_BOSS_DIALOGUE_LIMIT = 5 & clamped
      {
        id: 203,
        ticket_id: 2,
        role: "qa",
        kind: "qa_report",
        artifact_path: ".agent-board/QA_REPORT.md",
        content:
          "# QA Report — TKT-0102 (Cycle 1)\n\n" +
          "- **Verdict:** **Verdict: FAIL**\n\n" +
          "## Blocking Defects\n\n" +
          "### DEF-1 (Blocking — High): Jump handler missing in `app.js` when truncated\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:20:00+01:00",
      },
      {
        id: 204,
        ticket_id: 2,
        role: "ui_grader",
        kind: "ui_grade",
        artifact_path: ".agent-board/UI_GRADE.md",
        content:
          "# UI Grade (Cycle 1)\n\n**Verdict: PASS**\n\n" +
          "All visual checks green; no fail states found.",
        created_at: "2026-12-10T01:25:00+01:00",
      },
      mkEntry(205, 2, "system", "git_event", "Commit 1a2b3c4", "2026-12-10T01:30:00+01:00"),
      mkEntry(206, 2, "system", "note", "Progress log 1", "2026-12-10T01:35:00+01:00"),
      mkEntry(207, 2, "system", "note", "Progress log 2", "2026-12-10T01:40:00+01:00"),
      mkEntry(208, 2, "system", "note", "Progress log 3", "2026-12-10T01:45:00+01:00"),
      mkEntry(209, 2, "system", "note", "Progress log 4", "2026-12-10T01:50:00+01:00"),
      mkEntry(210, 2, "system", "note", "Progress log 5", "2026-12-10T01:55:00+01:00"),
      mkEntry(211, 2, "user", "comment", "Thanks for fixing!", "2026-12-10T01:59:00+01:00"),
    ],
  },

  // 3. Cycle 2 (cli, friction_summary: null), QA PASS + UI FAIL (Tier 2 list item)
  "3": {
    id: 3,
    ticket_key: "TKT-0103",
    project: "nostromo-hq",
    type: "feature",
    title: "CLI C2 UI fail + QA pass",
    description: "CLI run test.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [
      {
        id: 301,
        ticket_id: 3,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\nVerdict: PASS\n\n" +
          "All tests passed; checked FAIL recovery path.",
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 302,
        ticket_id: 3,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\n- **Verdict:** **FAIL**\n\n" +
          "- **Defect (Blocking — Mobile):** Jump button tap target is 24px on `390x844`" +
          " viewport\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:20:00+01:00",
      },
    ],
  },

  // 4. Cycle 2 (ui, generic friction_summary), BOTH QA FAIL & UI FAIL (Tier 3 + Tier 1)
  "4": {
    id: 4,
    ticket_key: "TKT-0104",
    project: "nostromo-hq",
    type: "feature",
    title: "UI C2 dual fail",
    description: "Both gates failed.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [
      {
        id: 401,
        ticket_id: 4,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\n**Verdict: FAIL**\n\n" +
          "| Criterion | Status | Notes |\n" +
          "| --- | --- | --- |\n" +
          "| **AC-1** | **PASS** | Verified failure state |\n" +
          "| **AC-2** | **FAIL** | Missing defect headline extractor for table rows |\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 402,
        ticket_id: 4,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### UI-DEF-1: Spotlight exceeds desktop height budget and clips secondary button" +
          " label\n\n" +
          longPaddingLines,
        created_at: "2026-12-10T01:20:00+01:00",
      },
    ],
  },

  // 5. GÖDEL Probe 1: Cycle 3 (max_cycles: 4), C1 QA FAIL + C1 UI PASS -> C2 QA PASS + C2 UI FAIL
  "5": {
    id: 5,
    ticket_key: "TKT-0105",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 1 multi-cycle stale report",
    description: "Must never resurrect C1 QA FAIL.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 501,
        ticket_id: 5,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### DEF-1: Old Cycle 1 QA bug must never resurrect",
        created_at: "2026-12-10T01:10:00+01:00",
      },
      {
        id: 502,
        ticket_id: 5,
        role: "ui_grader",
        kind: "ui_grade",
        content: "# UI Grade (Cycle 1)\n\nVerdict: PASS\n\nClean Cycle 1 UI.",
        created_at: "2026-12-10T01:12:00+01:00",
      },
      {
        id: 503,
        ticket_id: 5,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 2)\n\nVerdict: PASS\n\nCycle 1 QA bug fixed; zero failures.",
        created_at: "2026-12-10T01:40:00+01:00",
      },
      {
        id: 504,
        ticket_id: 5,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 2)\n\nVerdict: FAIL\n\n" +
          "### UI-2: Cycle 2 horizontal overflow on 390px",
        created_at: "2026-12-10T01:45:00+01:00",
      },
    ],
  },

  // 6. Arbitrary high cycle: Cycle 4 (max_cycles: 5)
  "6": {
    id: 6,
    ticket_key: "TKT-0106",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 4 arbitrary max_cycles 5",
    description: "Dynamic prevCycle=3.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 601,
        ticket_id: 6,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 3)\n\nVerdict: FAIL\n\n" +
          "### Probe 3 (FAIL): Timer race on Cycle 3",
        created_at: "2026-12-10T01:50:00+01:00",
      },
    ],
  },

  // 7. Arbitrary high cycle: Cycle 5 (max_cycles: 6), unstructured FAIL -> fallback + jump btn
  "7": {
    id: 7,
    ticket_key: "TKT-0107",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 5 fallback with unstructured fail report",
    description: "Dynamic prevCycle=4.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 701,
        ticket_id: 7,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 4)\n\nVerdict: FAIL\n\n" +
          "General prose without any structured defect heading or table.",
        created_at: "2026-12-10T01:50:00+01:00",
      },
    ],
  },

  // 8. Cycle 2 with NO failing report at all -> fallback + 0 jump buttons
  "8": {
    id: 8,
    ticket_key: "TKT-0108",
    project: "nostromo-hq",
    type: "feature",
    title: "Cycle 2 no failing report",
    description: "Fallback with 0 jump buttons.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      mkEntry(801, 8, "boss", "comment", "Spec attached.", "2026-12-10T01:00:00+01:00"),
    ],
  },

  // 9. GÖDEL Probe 2: Reopened ticket + skip_ui: true
  "9": {
    id: 9,
    ticket_key: "TKT-0109",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 2 reopened ticket + skip_ui",
    description: "Ignore pre-reopen reports and ui_grade when skip_ui=true.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T03:00:00+01:00",
    context: [
      {
        id: 901,
        ticket_id: 9,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### DEF-9: Pre-reopen QA defect must be ignored",
        created_at: "2026-12-10T01:10:00+01:00",
      },
      {
        id: 902,
        ticket_id: 9,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### UI-9: Pre-reopen UI defect must be ignored",
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 903,
        ticket_id: 9,
        role: "system",
        kind: "status_change",
        content: "Status changed from done to open",
        created_at: "2026-12-10T02:00:00+01:00",
      },
      {
        id: 904,
        ticket_id: 9,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\nVerdict: FAIL\n\n" +
          "### UI-10: Post-reopen UI defect must be ignored when skip_ui=true",
        created_at: "2026-12-10T02:20:00+01:00",
      },
    ],
  },

  // 10. GÖDEL Probe 3a: BOSS-SHIP active on Cycle 2 -> dismissed
  "10": {
    id: 10,
    ticket_key: "TKT-0110",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 BOSS-SHIP dismissal",
    description: "Dismissed when BOSS-SHIP is active.",
    status: "in_review",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1001,
        ticket_id: 10,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 11. GÖDEL Probe 3b: stage_history verify passed for current_cycle -> dismissed
  "11": {
    id: 11,
    ticket_key: "TKT-0111",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 stage_history verify passed",
    description: "Dismissed when Cycle 2 verify passed.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1101,
        ticket_id: 11,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 12. GÖDEL Probe 3c: detail.status === "done" -> dismissed
  "12": {
    id: 12,
    ticket_key: "TKT-0112",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 done status dismissal",
    description: "Dismissed when ticket is done.",
    status: "done",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1201,
        ticket_id: 12,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 13. GÖDEL Probe 3d: status === "failed" on Cycle 2 -> strict red .is-danger precedence
  "13": {
    id: 13,
    ticket_key: "TKT-0113",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 failed terminal precedence",
    description: "Failed run on Cycle 2 keeps red danger banner.",
    status: "blocked",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1301,
        ticket_id: 13,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },

  // 14. GÖDEL Probe 3e: context has passing Cycle 2 QA + UI reports -> dismissed
  "14": {
    id: 14,
    ticket_key: "TKT-0114",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 3 context current-cycle pass dismissal",
    description: "Dismissed when C2 QA + UI both pass in context.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1401,
        ticket_id: 14,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report — TKT-0114 (Cycle 2)\n\nVerdict: PASS\n\nAll tests green.",
        created_at: "2026-12-10T01:40:00+01:00",
      },
      {
        id: 1402,
        ticket_id: 14,
        role: "ui_grader",
        kind: "ui_grade",
        content: "# UI Grade — TKT-0114 (Cycle 2)\n\nVerdict: PASS\n\nAll visual checks green.",
        created_at: "2026-12-10T01:42:00+01:00",
      },
    ],
  },

  // 15. GÖDEL Probe 5: Adversarial XSS, unbalanced backticks, Non-Blocking skip, PASS w/ FAIL
  "15": {
    id: 15,
    ticket_key: "TKT-0115",
    project: "nostromo-hq",
    type: "feature",
    title: "Probe 5 adversarial XSS & Non-Blocking",
    description: "Adversarial content safety.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1501,
        ticket_id: 15,
        role: "qa",
        kind: "qa_report",
        content:
          "# QA Report (Cycle 1)\n\n**Verdict: FAIL**\n\n" +
          "## Non-Blocking Suggestions\n\n" +
          "### DEF-0: Non-blocking nit must be skipped\n\n" +
          "## Blocking Defects\n\n" +
          "### DEF-1 (Blocking): Handle <img src=x onerror=alert(1)> " +
          "<script>alert(2)</script> `unbalanced\n",
        created_at: "2026-12-10T01:20:00+01:00",
      },
      {
        id: 1502,
        ticket_id: 15,
        role: "ui_grader",
        kind: "ui_grade",
        content:
          "# UI Grade (Cycle 1)\n\n- **Verdict:** **PASS**\n\n" +
          "Checked that FAIL and DEF-99 prose mentions never trigger false failures.",
        created_at: "2026-12-10T01:22:00+01:00",
      },
    ],
  },

  // 16. Legacy running run with missing current_cycle + friction_summary -> preserves "⚠ Fix Loop"
  "16": {
    id: 16,
    ticket_key: "TKT-0116",
    project: "nostromo-hq",
    type: "feature",
    title: "Legacy fix-loop fallback",
    description: "Missing current_cycle preserves legacy banner.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [],
  },
  // 17. Succeeded run on Cycle 2 with stale friction_summary -> dismissed
  "17": {
    id: 17,
    ticket_key: "TKT-0117",
    project: "nostromo-hq",
    type: "feature",
    title: "Succeeded run dismissal",
    description: "Succeeded run hides spotlight.",
    status: "in_review",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1701,
        ticket_id: 17,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 1)\n\nVerdict: FAIL\n\n### DEF-1: Earlier fail",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },
  // 18. skip_ui: true with passing Cycle 2 QA verdict in context -> dismissed
  "18": {
    id: 18,
    ticket_key: "TKT-0118",
    project: "nostromo-hq",
    type: "feature",
    title: "skip_ui C2 QA pass dismissal",
    description: "Dismissed when skip_ui=true and Cycle 2 QA passed.",
    status: "in_progress",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 1801,
        ticket_id: 18,
        role: "qa",
        kind: "qa_report",
        content: "# QA Report (Cycle 2)\n\n- **Verdict:** **PASS**\n\nAll tests pass.",
        created_at: "2026-12-10T01:40:00+01:00",
      },
    ],
  },
};

const crewRuns = [
  {
    ticket_id: 1, ticket_key: "TKT-0101", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 1, max_cycles: 3,
    current_stage: "DEV-C1", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 2, ticket_key: "TKT-0102", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 3, ticket_key: "TKT-0103", project: "nostromo-hq",
    status: "running", source: "cli", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 4, ticket_key: "TKT-0104", project: "nostromo-hq",
    status: "running", source: "ui", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: "Fix loop 2/3: QA & UI Grader failed Cycle 1 → Dev fixing",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 5, ticket_key: "TKT-0105", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 3, max_cycles: 4,
    current_stage: "DEV-C3", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 6, ticket_key: "TKT-0106", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 4, max_cycles: 5,
    current_stage: "DEV-C4", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 7, ticket_key: "TKT-0107", project: "nostromo-hq",
    status: "running", source: "cli", current_cycle: 5, max_cycles: 6,
    current_stage: "DEV-C5", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 8, ticket_key: "TKT-0108", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 9, ticket_key: "TKT-0109", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: true,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T02:05:00+01:00",
  },
  {
    ticket_id: 10, ticket_key: "TKT-0110", project: "nostromo-hq",
    status: "running", source: "ui", current_cycle: 2, max_cycles: 3,
    current_stage: "BOSS-SHIP", active_roles: ["boss"], skip_ui: false,
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 → Dev fixing",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 11, ticket_key: "TKT-0111", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "QA-C2", active_roles: [], skip_ui: false,
    friction_summary: null, failure_reason: null,
    stage_history: [
      { stage: "QA-C2", role: "qa", step: "verify", cycle: 2, status: "passed", verdict: "pass" },
      {
        stage: "UI-GRADER-C2", role: "ui-grader", step: "verify",
        cycle: 2, status: "passed", verdict: "pass",
      },
    ],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 12, ticket_key: "TKT-0112", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 13, ticket_key: "TKT-0113", project: "nostromo-hq",
    status: "failed", source: "autopilot", current_cycle: 2, max_cycles: 3,
    exit_code: 2, current_stage: "MERGE-CONFLICT", active_roles: [], skip_ui: false,
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: "Non-tiny merge conflict on src/nostromo_hq/static/app.js",
    stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 14, ticket_key: "TKT-0114", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "QA-C2", active_roles: ["qa"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 15, ticket_key: "TKT-0115", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 16, ticket_key: "TKT-0116", project: "nostromo-hq",
    status: "running", source: "ui",
    current_stage: "DEV-C2", active_roles: ["dev"], skip_ui: false,
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 → Dev fixing",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 17, ticket_key: "TKT-0117", project: "nostromo-hq",
    status: "succeeded", source: "ui", current_cycle: 2, max_cycles: 3,
    current_stage: "DONE", active_roles: [], skip_ui: false,
    friction_summary: "Resolved on Cycle 2 (after Cycle 1 QA failure)",
    failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
  {
    ticket_id: 18, ticket_key: "TKT-0118", project: "nostromo-hq",
    status: "running", source: "autopilot", current_cycle: 2, max_cycles: 3,
    current_stage: "QA-C2", active_roles: ["qa"], skip_ui: true,
    friction_summary: null, failure_reason: null, stage_history: [],
    started_at: "2026-12-10T01:00:00+01:00",
  },
];

function buildDashboardPayload() {
  return {
    generated_at: "2026-12-10T03:15:00+01:00",
    git_commit: "9c7a34a",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok",
      source: "test",
      total: Object.keys(ticketsById).length,
      by_status: { in_progress: 13, in_review: 1, blocked: 1, done: 1 },
      projects: ["nostromo-hq"],
      tickets: Object.values(ticketsById).map(({ context, ...summary }) => summary),
    },
    crew: {
      status: "ok",
      active_projects: ["nostromo-hq"],
      max_concurrent_crews: 2,
      runs: crewRuns,
    },
  };
}

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  const ticketMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (ticketMatch) {
    const detail = ticketsById[ticketMatch[1]];
    return {
      ok: Boolean(detail),
      status: detail ? 200 : 404,
      async json() { return detail || { detail: "Not found" }; },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout: trackedSetTimeout,
    clearTimeout: trackedClearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia(q) {
      return {
        matches: q.includes("prefers-reduced-motion") ? reducedMotion : false,
        addEventListener() {},
      };
    },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: trackedSetTimeout,
  clearTimeout: trackedClearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function findTicketButtonByKey(ticketList, key) {
  return walkNodes(ticketList).find((n) => n.tagName === "BUTTON" && n.textContent.includes(key));
}

function getJumpButtons(actionsSlot) {
  return walkNodes(actionsSlot).filter(
    (n) => n.tagName === "BUTTON" && n.classList.contains("crew-friction-jump-btn")
  );
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ticketList = getOrCreateById("boss-ticket-list");
  const ticketListDisclosure = getOrCreateById("boss-ticket-list-disclosure");
  const friction = getOrCreateById("boss-crew-friction");
  const frictionLabel = getOrCreateById("boss-crew-friction-label");
  const frictionText = getOrCreateById("boss-crew-friction-text");
  const frictionActions = getOrCreateById("boss-crew-friction-actions");
  const modeChat = getOrCreateById("boss-dialogue-mode-chat");
  const modeAll = getOrCreateById("boss-dialogue-mode-all");
  const dialogueHeading = getOrCreateById("boss-dialogue-heading");
  const dialogueThread = getOrCreateById("boss-dialogue-thread");
  const refreshBtn = getOrCreateById("refresh-btn");

  // Expand ticket list so all 16 fixtures are clickable
  const showAllBtn = walkNodes(ticketListDisclosure).find((n) => n.tagName === "BUTTON");
  if (showAllBtn) {
    showAllBtn.click();
    await flush();
  }

  // 1. Cycle 1 -> NO spotlight
  findTicketButtonByKey(ticketList, "TKT-0101").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), true, "Cycle 1 must hide spotlight");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 2. Cycle 2 (autopilot, friction_summary=null), QA FAIL + UI PASS, deep timeline jump (Probe 4)
  findTicketButtonByKey(ticketList, "TKT-0102").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), false);
  assert.strictEqual(friction.classList.contains("is-warn"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), true);
  assert.strictEqual(friction.getAttribute("role"), "status");
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(
    frictionText.textContent,
    "QA C1 Fail: DEF-1: Jump handler missing in app.js when truncated · UI Grader C1: Pass"
  );
  // Inline code chip rendered safely via DOM node
  const t2CodeNodes = walkNodes(frictionText).filter((n) => n.tagName === "CODE");
  assert.ok(
    t2CodeNodes.some((n) => n.textContent === "app.js"),
    "app.js must render as inline code chip"
  );
  // Zero raw enum strings
  assert.ok(!frictionText.textContent.includes("qa_report"));
  assert.ok(!frictionText.textContent.includes("ui_grade"));
  assert.ok(!frictionText.textContent.includes("ui_grader"));

  const t2JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t2JumpBtns.length, 1);
  assert.strictEqual(t2JumpBtns[0].textContent, "View C1 Report");
  assert.strictEqual(
    t2JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 1 QA Report in Full Timeline"
  );

  // Initially in Author Dialogue mode (only 2 dialogue messages)
  assert.strictEqual(modeChat.classList.contains("is-active"), true);
  assert.strictEqual(modeAll.classList.contains("is-active"), false);
  assert.strictEqual(dialogueThread.children.length, 2);

  // Click View C1 Report -> atomic switch + expand thread + expand report + scroll + highlight
  const scrollBefore = scrollCalls.length;
  t2JumpBtns[0].click();
  assert.strictEqual(modeChat.classList.contains("is-active"), false);
  assert.strictEqual(modeChat.getAttribute("aria-pressed"), "false");
  assert.strictEqual(modeAll.classList.contains("is-active"), true);
  assert.strictEqual(modeAll.getAttribute("aria-pressed"), "true");
  assert.strictEqual(dialogueHeading.textContent, "Full Ticket Timeline");
  assert.strictEqual(dialogueThread.children.length, 12, "Must expand truncated 12-entry thread");

  const targetQaLi = dialogueThread.children[3];
  const targetQaKey = targetQaLi.getAttribute("data-context-entry-key");
  assert.ok(targetQaKey && targetQaKey.includes("203"), `Unexpected target key: ${targetQaKey}`);
  assert.strictEqual(targetQaLi.classList.contains("is-spotlight-target"), true);
  assert.strictEqual(scrollCalls.length, scrollBefore + 1);
  assert.strictEqual(scrollCalls[scrollCalls.length - 1].key, targetQaKey);
  assert.strictEqual(scrollCalls[scrollCalls.length - 1].opts.behavior, "smooth");
  assert.strictEqual(scrollCalls[scrollCalls.length - 1].opts.block, "start");

  // Target report's clamped markdown body is expanded (Show less, aria-expanded=true)
  const targetQaToggle = walkNodes(targetQaLi).find(
    (n) => n.tagName === "BUTTON" && n.classList.contains("btn-text-toggle")
  );
  assert.ok(targetQaToggle, "Clamped QA report must have toggle button");
  assert.strictEqual(targetQaToggle.textContent, "Show less");
  assert.strictEqual(targetQaToggle.getAttribute("aria-expanded"), "true");
  const targetQaBody = walkNodes(targetQaLi).find((n) =>
    n.classList.contains("boss-dialogue-msg-body")
  );
  assert.strictEqual(targetQaBody.classList.contains("md-clamped-msg"), false);

  // Background poll MUST NOT re-scroll or re-collapse expanded report (Probe 4)
  const scrollAfterJump = scrollCalls.length;
  refreshBtn.click();
  await flush();
  assert.strictEqual(scrollCalls.length, scrollAfterJump, "Poll must never hijack scroll");
  const polledQaLi = dialogueThread.children[3];
  const polledToggle = walkNodes(polledQaLi).find(
    (n) => n.tagName === "BUTTON" && n.classList.contains("btn-text-toggle")
  );
  assert.strictEqual(polledToggle.textContent, "Show less", "Poll must preserve expanded report");
  assert.strictEqual(
    polledQaLi.classList.contains("is-spotlight-target"),
    false,
    "Poll must not re-fire highlight"
  );

  // Rapid ticket switch before timer fires MUST cancel timer & never leak highlight (Probe 6)
  reducedMotion = true;
  const t2JumpBtnsAgain = getJumpButtons(frictionActions);
  t2JumpBtnsAgain[0].click();
  assert.strictEqual(
    scrollCalls[scrollCalls.length - 1].opts.behavior,
    "auto",
    "Must respect reduced motion"
  );
  const pendingTimerCount = activeTimers.size;
  assert.ok(pendingTimerCount >= 1, "Highlight clear timer must be active");
  const clearedBeforeSwitch = clearedTimerIds.length;

  // Switch immediately to TKT-0103 BEFORE firing the timer
  findTicketButtonByKey(ticketList, "TKT-0103").click();
  await flush();
  assert.ok(
    clearedTimerIds.length > clearedBeforeSwitch,
    "Ticket switch must cancel pending highlight timer"
  );
  assert.strictEqual(
    dialogueThread.children.some((li) => li.classList.contains("is-spotlight-target")),
    false,
    "Highlight must never leak onto newly selected ticket"
  );
  reducedMotion = false;

  // 3. Cycle 2 (cli, friction_summary=null), QA PASS + UI FAIL (Tier 2 list item)
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(
    frictionText.textContent,
    "UI Grader C1 Fail: Defect: Jump button tap target is 24px on 390x844 viewport · QA C1: Pass"
  );
  const t3JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t3JumpBtns.length, 1);
  assert.strictEqual(t3JumpBtns[0].textContent, "View C1 Report");
  assert.strictEqual(
    t3JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 1 UI Grade in Full Timeline"
  );

  // 4. Cycle 2 (ui), BOTH QA FAIL (Tier 3 table) & UI FAIL (Tier 1 heading) -> 2 jump buttons
  findTicketButtonByKey(ticketList, "TKT-0104").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.ok(
    frictionText.textContent.includes(
      "QA C1 Fail: AC-2: Missing defect headline extractor for table rows"
    ),
    frictionText.textContent
  );
  assert.ok(
    frictionText.textContent.includes(
      "UI Grader C1 Fail: UI-DEF-1: Spotlight exceeds desktop height budget"
    ),
    frictionText.textContent
  );
  const t4JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t4JumpBtns.length, 2);
  assert.strictEqual(t4JumpBtns[0].textContent, "View QA Report");
  assert.strictEqual(t4JumpBtns[1].textContent, "View UI Grade");
  assert.strictEqual(
    t4JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 1 QA Report in Full Timeline"
  );
  assert.strictEqual(
    t4JumpBtns[1].getAttribute("aria-label"),
    "View Cycle 1 UI Grade in Full Timeline"
  );

  // Clicking View QA Report then View UI Grade targets each card; Show more coexists if clamped
  const t4Toggle = walkNodes(frictionActions).find(
    (n) => n.tagName === "BUTTON" && n.classList.contains("btn-text-toggle")
  );
  assert.ok(
    t4Toggle,
    "Long dual-fail summary should include Show more toggle alongside jump buttons"
  );
  assert.strictEqual(t4Toggle.textContent, "Show more");
  t4Toggle.click();
  assert.strictEqual(t4Toggle.textContent, "Show less");

  t4JumpBtns[0].click();
  assert.strictEqual(dialogueThread.children[0].classList.contains("is-spotlight-target"), true);
  assert.strictEqual(dialogueThread.children[1].classList.contains("is-spotlight-target"), false);
  getJumpButtons(frictionActions)[1].click();
  assert.strictEqual(dialogueThread.children[0].classList.contains("is-spotlight-target"), false);
  assert.strictEqual(dialogueThread.children[1].classList.contains("is-spotlight-target"), true);

  // Firing the highlight timeout clears .is-spotlight-target cleanly
  for (const [tid, rec] of Array.from(activeTimers.entries())) {
    if (rec.delay === 2600) {
      activeTimers.delete(tid);
      rec.fn();
    }
  }
  assert.strictEqual(
    dialogueThread.children[1].classList.contains("is-spotlight-target"),
    false,
    "Highlight timeout must clear .is-spotlight-target"
  );

  // 5. GÖDEL Probe 1: Cycle 3 (max_cycles=4) -> C2 UI FAIL + C2 QA PASS, never resurrect C1
  findTicketButtonByKey(ticketList, "TKT-0105").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 3");
  assert.strictEqual(
    frictionText.textContent,
    "UI Grader C2 Fail: UI-2: Cycle 2 horizontal overflow on 390px · QA C2: Pass"
  );
  assert.ok(!frictionText.textContent.includes("DEF-1"), "Must never resurrect stale C1 QA FAIL");
  const t5JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t5JumpBtns.length, 1);
  assert.strictEqual(t5JumpBtns[0].textContent, "View C2 Report");
  assert.strictEqual(
    t5JumpBtns[0].getAttribute("aria-label"),
    "View Cycle 2 UI Grade in Full Timeline"
  );
  t5JumpBtns[0].click();
  assert.strictEqual(
    dialogueThread.children[3].classList.contains("is-spotlight-target"),
    true,
    "Must jump to C2 UI Grade (index 3), not C1 QA Report (index 0)"
  );

  // 6. Cycle 4 (max_cycles=5) -> dynamic Fix Cycle 4 & View C3 Report
  findTicketButtonByKey(ticketList, "TKT-0106").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 4");
  assert.strictEqual(frictionText.textContent, "QA C3 Fail: Probe 3: Timer race on Cycle 3");
  const t6JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t6JumpBtns.length, 1);
  assert.strictEqual(t6JumpBtns[0].textContent, "View C3 Report");

  // 7. Cycle 5 (max_cycles=6), unstructured failing report -> fallback copy + jump button kept
  findTicketButtonByKey(ticketList, "TKT-0107").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 5");
  assert.strictEqual(frictionText.textContent, "Looping to Cycle 5 after Cycle 4 review");
  const t7JumpBtns = getJumpButtons(frictionActions);
  assert.strictEqual(t7JumpBtns.length, 1, "Fallback with failing report must keep jump button");
  assert.strictEqual(t7JumpBtns[0].textContent, "View C4 Report");

  // 8. Cycle 2 with NO failing report -> fallback copy + 0 jump buttons
  findTicketButtonByKey(ticketList, "TKT-0108").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(frictionText.textContent, "Looping to Cycle 2 after Cycle 1 review");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 9. GÖDEL Probe 2: Reopened ticket + skip_ui: true -> ignores pre-reopen & ui_grade
  findTicketButtonByKey(ticketList, "TKT-0109").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.strictEqual(frictionText.textContent, "Looping to Cycle 2 after Cycle 1 review");
  assert.ok(!frictionText.textContent.includes("Pre-reopen"), "Must ignore pre-reopen reports");
  assert.ok(!frictionText.textContent.includes("UI-10"), "Must ignore ui_grade when skip_ui=true");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 10-14, 17-18. GÖDEL Probe 3: Dismissal & Terminal Precedence Matrix
  for (const key of ["TKT-0110", "TKT-0111", "TKT-0112", "TKT-0114", "TKT-0117", "TKT-0118"]) {
    findTicketButtonByKey(ticketList, key).click();
    await flush();
    assert.strictEqual(
      friction.classList.contains("hidden"),
      true,
      `Spotlight must dismiss cleanly for ${key}`
    );
  }

  // 13. Failed run with current_cycle=2 -> strict red .is-danger precedence
  findTicketButtonByKey(ticketList, "TKT-0113").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), false);
  assert.strictEqual(friction.classList.contains("is-danger"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), false);
  assert.strictEqual(friction.getAttribute("role"), "alert");
  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.strictEqual(getJumpButtons(frictionActions).length, 0);

  // 15. GÖDEL Probe 5: Adversarial XSS, unbalanced backticks, Non-Blocking skip, PASS w/ FAIL
  findTicketButtonByKey(ticketList, "TKT-0115").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "Fix Cycle 2");
  assert.ok(!frictionText.textContent.includes("DEF-0"), "Must skip Non-Blocking heading");
  assert.ok(frictionText.textContent.includes("DEF-1: Handle <img src=x onerror=alert(1)>"));
  assert.ok(frictionText.textContent.includes("<script>alert(2)</script>"));
  assert.ok(frictionText.textContent.includes("`unbalanced"));
  assert.ok(
    frictionText.textContent.includes("UI Grader C1: Pass"),
    "PASS mentioning FAIL must stay Pass"
  );
  const xssNodes = walkNodes(frictionText);
  assert.strictEqual(
    xssNodes.some((n) => n.tagName === "IMG" || n.tagName === "SCRIPT"),
    false,
    "XSS tags must never instantiate DOM elements"
  );

  // 16. Legacy fallback when current_cycle is undefined
  findTicketButtonByKey(ticketList, "TKT-0116").click();
  await flush();
  assert.strictEqual(friction.classList.contains("is-warn"), true);
  assert.strictEqual(friction.classList.contains("is-fix-loop-spotlight"), false);
  assert.strictEqual(frictionLabel.textContent, "⚠ Fix Loop");
  assert.strictEqual(frictionText.textContent, "Fix loop 2/3: QA failed Cycle 1 → Dev fixing");

  assert.strictEqual(innerHtmlAssignments, 0, "Zero innerHTML assignments permitted");
  assert.strictEqual(nativeTitleAssignments, 0, "Zero native title assignments permitted");

  console.log("ALL_FIX_LOOP_SPOTLIGHT_NODE_DOM_ASSERTIONS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    result = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, (
        f"Node DOM test failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_FIX_LOOP_SPOTLIGHT_NODE_DOM_ASSERTIONS_PASSED" in result.stdout
