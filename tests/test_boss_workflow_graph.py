"""Deterministic tests for TKT-0049: Graphical Crew Workflow & Cycle Bounce Visualizer."""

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
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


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


class _WorkflowHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.all_ids: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []
        self.svg_title_tags: int = 0
        self._in_svg: int = 0
        self._stack: list[tuple[str, str]] = []
        self.workflow_graph_ancestors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        node_id = str(attr_map.get("id") or "")
        if node_id:
            self.all_ids.append(node_id)
        if node_id == "boss-workflow-graph":
            self.workflow_graph_ancestors = [anc_id for _, anc_id in self._stack if anc_id]
        if tag == "svg":
            self._in_svg += 1
        if tag == "title" and self._in_svg > 0:
            self.svg_title_tags += 1
        if "title" in attr_map:
            self.native_titles.append((tag, str(attr_map.get("title") or "")))
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if tag not in {"meta", "link", "input", "br", "hr", "img"}:
            self._stack.append((tag, node_id))

    def handle_endtag(self, tag: str) -> None:
        if tag == "svg" and self._in_svg > 0:
            self._in_svg -= 1
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag:
                del self._stack[idx:]
                break


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )


def _run_node_vm_script(js: str, body_js: str) -> dict[str, object]:
    """Execute app.js in a deterministic Node VM with DOM, SVG, tooltip & scroll mocks."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const rawJs = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let svgNsCreateCount = 0;
let scrollIntoViewCalls = [];
const scheduledTimeouts = [];

function createNode(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: String(tagName || "div").toUpperCase(),
    id,
    type: "",
    value: "",
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    tabIndex: 0,
    isConnected: true,
    dataset: Object.create(null),
    style: Object.create(null),
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    _scrollTop: 0,
    _scrollLeft: 0,
    scrollHeight: 0,
    scrollWidth: 400,
    clientHeight: 200,
    clientWidth: 400,
    _rect: { top: 100, left: 100, bottom: 136, right: 170, width: 70, height: 36 },
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) {
      this._scrollTop = Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
    },
    get scrollLeft() { return this._scrollLeft; },
    set scrollLeft(v) {
      this._scrollLeft = Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
    },
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get outerHTML() { return ""; },
    set outerHTML(_v) { innerHtmlAssignments += 1; },
    insertAdjacentHTML() { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(val) {
      classes.clear();
      for (const token of String(val || "").split(/\s+/)) {
        if (token) classes.add(token);
      }
      attrs.set("class", Array.from(classes).join(" "));
    },
    classList: {
      add(...items) {
        for (const item of items) if (item) classes.add(item);
        attrs.set("class", Array.from(classes).join(" "));
      },
      remove(...items) {
        for (const item of items) classes.delete(item);
        attrs.set("class", Array.from(classes).join(" "));
      },
      toggle(item, force) {
        const next = force === undefined ? !classes.has(item) : Boolean(force);
        if (next) classes.add(item);
        else classes.delete(item);
        attrs.set("class", Array.from(classes).join(" "));
        return next;
      },
      contains(item) { return classes.has(item); },
    },
    get textContent() {
      if (this.children.length > 0 && !this._text) {
        return this.children.map((c) => c.textContent).join("");
      }
      return this._text;
    },
    set textContent(v) {
      this._text = v === null || v === undefined ? "" : String(v);
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    get childNodes() { return this.children; },
    setAttribute(k, v) {
      const str = String(v);
      attrs.set(k, str);
      if (k === "id") this.id = str;
      if (k === "class") this.className = str;
      if (k === "tabindex") this.tabIndex = Number(str);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const grand of child.children) {
          grand.parentNode = this;
          grand.parentElement = this;
          this.children.push(grand);
        }
        child.children = [];
        return child;
      }
      if (child.parentNode && Array.isArray(child.parentNode.children)) {
        const idx = child.parentNode.children.indexOf(child);
        if (idx >= 0) child.parentNode.children.splice(idx, 1);
      }
      child.parentNode = this;
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    replaceChildren(...items) {
      for (const existing of this.children) {
        existing.parentNode = null;
        existing.parentElement = null;
      }
      this.children = [];
      this._text = "";
      for (const item of items) {
        if (item !== null && item !== undefined) this.appendChild(item);
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(event) {
      const ev = event || {};
      ev.target = ev.target || this;
      ev.currentTarget = this;
      ev.preventDefault = ev.preventDefault || (() => {});
      ev.stopPropagation = ev.stopPropagation || (() => {});
      for (const fn of listeners.get(ev.type) || []) fn(ev);
      return true;
    },
    click() { this.dispatchEvent({ type: "click" }); },
    focus() { documentMock.activeElement = this; },
    scrollIntoView(opts) { scrollIntoViewCalls.push({ node: this, opts }); },
    getBoundingClientRect() { return { ...this._rect }; },
    matches(sel) {
      if (sel === ":focus-visible") return true;
      return matchesSimple(this, sel);
    },
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSimple(cur, sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const parts = String(sel).split(",").map((s) => s.trim()).filter(Boolean);
      const out = [];
      const walk = (n) => {
        for (const ch of n.children || []) {
          if (ch.nodeType === 1) {
            if (parts.some((p) => matchesSimple(ch, p))) out.push(ch);
            walk(ch);
          }
        }
      };
      walk(this);
      return out;
    },
  };
  return node;
}

function matchesSimple(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const s = String(selector || "").trim();
  if (!s) return false;
  if (s.startsWith("#")) return node.id === s.slice(1);
  if (s.startsWith(".")) return node.classList.contains(s.slice(1));
  const attrMatch = /^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/.exec(s);
  if (attrMatch) {
    if (!node.hasAttribute(attrMatch[1])) return false;
    return attrMatch[2] === undefined
      ? true
      : node.getAttribute(attrMatch[1]) === attrMatch[2];
  }
  return node.tagName.toLowerCase() === s.toLowerCase();
}

function walkAll(root, out = []) {
  if (!root || root.nodeType !== 1) return out;
  out.push(root);
  for (const ch of root.children || []) walkAll(ch, out);
  return out;
}

const byId = new Map();
function ensureId(id, tag = "div", cls = "", parent = null) {
  let node = byId.get(id);
  if (!node) {
    node = createNode(tag, id);
    if (cls) node.className = cls;
    byId.set(id, node);
  }
  if (parent && node.parentNode !== parent) {
    parent.appendChild(node);
  }
  return node;
}

const bodyEl = createNode("body");
const detailEl = ensureId("boss-dialogue-detail", "div", "boss-dialogue-detail hidden", bodyEl);
ensureId("boss-dialogue-empty", "div", "empty-state", bodyEl);
ensureId("boss-ticket-key", "span", "badge", detailEl);
ensureId("boss-ticket-status", "span", "badge", detailEl);
ensureId("boss-ticket-project", "span", "meta-inline", detailEl);
ensureId("boss-ticket-type", "span", "meta-inline", detailEl);
ensureId("boss-ticket-title", "h3", "", detailEl);
ensureId("boss-ticket-branch-row", "div", "hidden", detailEl);
ensureId("boss-ticket-description", "div", "", detailEl);
ensureId("boss-ticket-description-actions", "div", "", detailEl);
ensureId("boss-dialogue-mode-chat", "button", "is-active", detailEl);
ensureId("boss-dialogue-mode-all", "button", "", detailEl);
ensureId("boss-dialogue-heading", "h4", "", detailEl);
ensureId("boss-dialogue-triage-status", "span", "hidden", detailEl);
ensureId("boss-dialogue-count", "span", "", detailEl);
ensureId("boss-dialogue-disclosure-bar", "div", "hidden", detailEl);
ensureId("boss-dialogue-thread", "ol", "boss-dialogue-thread", detailEl);
ensureId("boss-dialogue-error", "div", "hidden", detailEl);
ensureId("boss-start-crew-btn", "button", "btn-primary", detailEl);
ensureId("boss-reopen-ticket-btn", "button", "btn-secondary hidden", detailEl);
ensureId("boss-rerun-done-wrap", "div", "hidden", detailEl);
ensureId("boss-rerun-done-btn", "button", "", detailEl);
ensureId("boss-rerun-done-confirm", "div", "hidden", detailEl);
ensureId("boss-rerun-done-confirm-btn", "button", "", detailEl);
ensureId("boss-rerun-done-cancel-btn", "button", "", detailEl);
ensureId("boss-crew-skip-toggle", "label", "boss-crew-skip-toggle", detailEl);
ensureId("boss-crew-skip-ui", "input", "", detailEl);
ensureId("boss-crew-meta", "span", "hidden", detailEl);
ensureId("boss-crew-status-badge", "span", "badge", detailEl);
const stepperEl = ensureId("boss-crew-stepper", "div", "crew-stepper hidden", detailEl);
ensureId("boss-crew-stepper-list", "ol", "crew-stepper-list", stepperEl);
ensureId("boss-workflow-graph", "div", "workflow-graph hidden", stepperEl);
ensureId("boss-crew-friction", "div", "crew-friction hidden", detailEl);
ensureId("boss-crew-friction-label", "span", "", detailEl);
ensureId("boss-crew-friction-text", "span", "", detailEl);
ensureId("boss-crew-friction-actions", "div", "", detailEl);
ensureId("boss-crew-friction-cta", "div", "hidden", detailEl);
ensureId("boss-crew-notice", "div", "hidden", detailEl);
ensureId("boss-crew-log-box", "div", "hidden", detailEl);
ensureId("boss-crew-log-details", "details", "", detailEl);
ensureId("boss-crew-log-meta", "span", "", detailEl);
ensureId("boss-crew-log-tail", "pre", "", detailEl);

const docListeners = new Map();
const documentMock = {
  body: bodyEl,
  documentElement: createNode("html"),
  activeElement: null,
  getElementById(id) {
    if (byId.has(id)) return byId.get(id);
    for (const n of walkAll(bodyEl)) {
      if (n.id === id) return n;
    }
    return null;
  },
  createElement(tag) { return createNode(tag); },
  createElementNS(_ns, tag) {
    svgNsCreateCount += 1;
    return createNode(tag);
  },
  createTextNode(text) {
    return {
      nodeType: 3,
      textContent: String(text ?? ""),
      parentNode: null,
      parentElement: null,
    };
  },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelector(sel) { return bodyEl.querySelector(sel); },
  querySelectorAll(sel) { return bodyEl.querySelectorAll(sel); },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatch(type, ev) {
    for (const fn of docListeners.get(type) || []) fn(ev || {});
  },
};

const instrumentedJs = rawJs.replace(
  "setActiveTab(resolveInitialTabFromHash(), { updateHash: false });",
  `globalThis.__hq = {
    state, els, deriveBossWorkflowGraph, formatWorkflowNodeTooltip,
    buildWorkflowGraphFingerprint, renderBossWorkflowGraph, renderBossCrewStepper,
    renderBossCrewControls, renderBossTicketDetail, jumpToBossTimelineEntry,
    showDarkTooltip, hideDarkTooltip, alignWorkflowBounceSvg,
  };
  return;`
);

const sandbox = {
  console,
  document: documentMock,
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollX: 0,
    scrollY: 0,
    location: { hash: "", pathname: "/", search: "" },
    history: { pushState() {}, replaceState() {} },
    addEventListener() {},
    matchMedia() { return { matches: false }; },
    scrollTo() {},
  },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async () => ({ ok: true, status: 200, async json() { return {}; } }),
  setTimeout(fn, ms) {
    const id = scheduledTimeouts.length + 1;
    scheduledTimeouts.push({ id, fn, ms, cleared: false });
    return id;
  },
  clearTimeout(id) {
    const entry = scheduledTimeouts.find((t) => t.id === id);
    if (entry) entry.cleared = true;
  },
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
  assert,
  byId,
  bodyEl,
  documentMock,
  walkAll,
  getCounters() {
    const lastCall =
      scrollIntoViewCalls.length > 0
        ? scrollIntoViewCalls[scrollIntoViewCalls.length - 1]
        : null;
    return {
      innerHtmlAssignments,
      svgNsCreateCount,
      scrollIntoViewCount: scrollIntoViewCalls.length,
      lastScrollIntoViewKey: lastCall
        ? lastCall.node.getAttribute("data-context-entry-key")
        : null,
    };
  },
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

vm.runInNewContext(instrumentedJs, sandbox, { filename: "app.js" });
"""
    script = preamble + "\n" + body_js
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# AC-2 & AC-4 & DES-1..DES-6: Static HTML, CSS, WCAG AA, Security & Cache Parity
# ---------------------------------------------------------------------------


def test_workflow_graph_static_html_css_wcag_and_cache_parity(tmp_path: Path) -> None:
    """Verify HTML consolidation, token-only CSS, WCAG AA contrast, and hash cache busting."""
    client = _make_client(tmp_path)
    html_resp = client.get("/")
    parser = _WorkflowHtmlParser()
    parser.feed(html_resp.text)

    assert len(parser.all_ids) == len(set(parser.all_ids)), "Duplicate HTML IDs found"
    assert parser.native_titles == [], f"Native HTML title attributes: {parser.native_titles}"
    assert parser.svg_title_tags == 0, "SVG <title> tags must not be used"
    assert "boss-crew-stepper" in parser.workflow_graph_ancestors
    assert "boss-dialogue-detail" in parser.workflow_graph_ancestors

    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_resp = client.get(parser.stylesheets[0])
    css_plain = client.get("/static/styles.css")
    js_resp = client.get(parser.scripts[0])
    js_plain = client.get("/static/app.js")
    for resp in (html_resp, css_resp, css_plain, js_resp, js_plain):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    css_hash = hashlib.sha256(css_plain.content).hexdigest()[:8]
    js_hash = hashlib.sha256(js_plain.content).hexdigest()[:8]
    assert parser.stylesheets[0] == f"/static/styles.css?v={css_hash}"
    assert parser.scripts[0] == f"/static/app.js?v={js_hash}"

    html = html_resp.text
    css = css_resp.text
    js = js_resp.text

    # Preserved DOM order inside #boss-dialogue-detail
    assert html.index('class="boss-crew-bar"') < html.index('id="boss-crew-stepper"')
    assert html.index('id="boss-crew-stepper"') < html.index('id="boss-workflow-graph"')
    assert html.index('id="boss-crew-stepper"') < html.index('id="boss-crew-friction"')
    assert html.index('id="boss-crew-friction"') < html.index('id="boss-crew-log-box"')
    assert 'id="boss-crew-stepper-list"' in html

    # Balanced CSS braces & token-only styling for workflow graph block
    assert css.count("{") == css.count("}")
    wf_start = css.index("/* Graphical Crew Workflow & Cycle Bounce Visualizer (TKT-0049) */")
    wf_end = css.index(".crew-friction {")
    wf_css_block = css[wf_start:wf_end]
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", wf_css_block) is None, (
        "Hard-coded hex colors are forbidden inside workflow graph CSS"
    )
    assert "--accent-strong" not in wf_css_block, "Strict accent budget: never use --accent-strong"
    assert "overscroll-behavior-x: contain;" in wf_css_block
    assert "min-height: 36px;" in wf_css_block

    # Reduced motion covers workflow active pulse and transitions
    rm_match = re.search(
        r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]+?)\n\}",
        css,
    )
    assert rm_match is not None
    assert ".wf-node.is-active .wf-node-glyph" in rm_match.group(1)
    assert ".wf-node," in rm_match.group(1)

    # WCAG AA >= 4.5:1 on every workflow graph token pair
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    contrast_pairs = [
        ("wf passed head", palette["--ok-text"], palette["--ok-bg"]),
        ("wf passed status", palette["--text-primary"], palette["--ok-bg"]),
        ("wf failed text", palette["--danger-text"], palette["--danger-bg"]),
        ("wf active head", palette["--text-primary"], palette["--info-bg"]),
        ("wf active status", palette["--info-text"], palette["--info-bg"]),
        ("wf pending head", palette["--text-secondary"], palette["--bg-card"]),
        ("wf pending status", palette["--text-muted"], palette["--bg-card"]),
        ("wf skipped text", palette["--text-muted"], palette["--bg-input"]),
        ("wf cycle tag", palette["--text-muted"], palette["--bg-panel"]),
        ("wf bounce label", palette["--danger-text"], palette["--bg-input"]),
        ("wf header title", palette["--text-secondary"], palette["--bg-input"]),
        ("wf header meta", palette["--text-muted"], palette["--bg-input"]),
    ]
    for label, fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {label}: {ratio:.2f}:1"

    # Zero unsafe HTML sinks across app.js
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in js


# ---------------------------------------------------------------------------
# AC-1 & AC-5: Pure Graph Derivation Across All Lifecycle & Edge Scenarios
# ---------------------------------------------------------------------------


def test_node_vm_workflow_graph_derivation_scenarios(tmp_path: Path) -> None:
    """Verify deriveBossWorkflowGraph across clean pass, bounces, live, historical & edge cases."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at, artifact_path = null) => ({
  id, role, kind, content, created_at, artifact_path,
});

// 1. Single-cycle clean pass (historical Done ticket, no CrewRunInfo)
const cleanDoneDetail = {
  id: 101,
  ticket_key: "TKT-0101",
  project: "nostromo-hq",
  status: "done",
  updated_at: "2026-12-12T10:15:00Z",
  context: [
    mk(1, "boss", "spec", "# Spec", "2026-12-12T10:00:00Z"),
    mk(2, "ui-designer", "artifact", "# Design", "2026-12-12T10:02:00Z", ".agent-board/DESIGN.md"),
    mk(3, "dev", "handoff", "# Dev Handoff\n- Cycle: 1", "2026-12-12T10:06:00Z"),
    mk(
      4,
      "qa",
      "qa_report",
      "# QA Report (Cycle 1)\nOverall Verdict: PASS",
      "2026-12-12T10:09:00Z",
    ),
    mk(5, "ui-grader", "ui_grade", "# UI Grade (Cycle 1)\nVerdict: PASS", "2026-12-12T10:10:00Z"),
    mk(6, "boss", "git_event", "Squash-merged to main", "2026-12-12T10:12:00Z"),
  ],
};
const gClean = hq.deriveBossWorkflowGraph(cleanDoneDetail, null);
assert.ok(gClean);
assert.deepStrictEqual(
  Array.from(gClean.initialNodes.map((n) => n.id)),
  ["spec", "design"]
);
assert.strictEqual(gClean.cycles.length, 1);
assert.strictEqual(gClean.cycles[0].verifiers.length, 2);
assert.strictEqual(gClean.cycles[0].verifiers[0].state, "passed");
assert.strictEqual(gClean.cycles[0].verifiers[1].state, "passed");
assert.strictEqual(gClean.bounces.length, 0);
assert.strictEqual(gClean.terminal.state, "passed");
assert.strictEqual(gClean.terminal.statusText, "Done");
assert.strictEqual(gClean.summary.text, "1 cycle · Clean pass");

// 2. 2-cycle bounce (C1 QA FAIL + UI PASS -> Dev C2 -> C2 PASS -> Ship Done)
const bounce2Detail = {
  id: 102,
  ticket_key: "TKT-0102",
  project: "nostromo-hq",
  status: "done",
  context: [
    mk(10, "boss", "spec", "# Spec", "2026-12-12T11:00:00Z"),
    mk(11, "dev", "handoff", "# Handoff Cycle 1", "2026-12-12T11:05:00Z"),
    mk(12, "qa", "qa_report", "# QA C1\nVerdict: FAIL\n## DEF-1: Edge", "2026-12-12T11:08:00Z"),
    mk(13, "ui-grader", "ui_grade", "# UI C1\nVerdict: PASS", "2026-12-12T11:09:00Z"),
    mk(14, "dev", "handoff", "# Handoff Cycle 2", "2026-12-12T11:15:00Z"),
    mk(15, "qa", "qa_report", "# QA C2\nVerdict: PASS", "2026-12-12T11:18:00Z"),
    mk(16, "ui-grader", "ui_grade", "# UI C2\nVerdict: PASS", "2026-12-12T11:19:00Z"),
  ],
};
const gBounce2 = hq.deriveBossWorkflowGraph(bounce2Detail, null);
assert.strictEqual(gBounce2.hasDesign, false);
assert.strictEqual(gBounce2.cycles.length, 2);
assert.strictEqual(gBounce2.cycles[0].verifiers[0].state, "failed");
assert.strictEqual(gBounce2.cycles[0].verifiers[1].state, "passed");
assert.strictEqual(gBounce2.cycles[1].verifiers[0].state, "passed");
assert.strictEqual(gBounce2.bounces.length, 1);
assert.strictEqual(gBounce2.bounces[0].fromNodeId, "qa-c1");
assert.strictEqual(gBounce2.bounces[0].toNodeId, "dev-c2");
assert.deepStrictEqual(Array.from(gBounce2.bounces[0].reasons), ["QA"]);
assert.strictEqual(gBounce2.summary.text, "2 cycles · 1 bounce");

// 3. 3-cycle double bounce (C1 QA FAIL -> C2 UI FAIL -> C3 PASS)
const bounce3Detail = {
  id: 103,
  ticket_key: "TKT-0103",
  project: "nostromo-hq",
  status: "done",
  context: [
    mk(20, "boss", "spec", "# Spec", "2026-12-12T12:00:00Z"),
    mk(21, "dev", "handoff", "Handoff 1", "2026-12-12T12:05:00Z"),
    mk(22, "qa", "qa_report", "Verdict: FAIL", "2026-12-12T12:07:00Z"),
    mk(23, "ui-grader", "ui_grade", "Verdict: PASS", "2026-12-12T12:08:00Z"),
    mk(24, "dev", "handoff", "Handoff 2", "2026-12-12T12:12:00Z"),
    mk(25, "qa", "qa_report", "Verdict: PASS", "2026-12-12T12:15:00Z"),
    mk(26, "ui-grader", "ui_grade", "Verdict: FAIL", "2026-12-12T12:16:00Z"),
    mk(27, "dev", "handoff", "Handoff 3", "2026-12-12T12:20:00Z"),
    mk(28, "qa", "qa_report", "Verdict: PASS", "2026-12-12T12:24:00Z"),
    mk(29, "ui-grader", "ui_grade", "Verdict: PASS", "2026-12-12T12:25:00Z"),
  ],
};
const gBounce3 = hq.deriveBossWorkflowGraph(bounce3Detail, null);
assert.strictEqual(gBounce3.cycles.length, 3);
assert.strictEqual(gBounce3.bounces.length, 2);
assert.strictEqual(gBounce3.bounces[0].fromNodeId, "qa-c1");
assert.strictEqual(gBounce3.bounces[0].toNodeId, "dev-c2");
assert.strictEqual(gBounce3.bounces[1].fromNodeId, "ui-c2");
assert.strictEqual(gBounce3.bounces[1].toNodeId, "dev-c3");
assert.strictEqual(gBounce3.summary.text, "3 cycles · 2 bounces");

// 4. Active live run with parallel verifiers (QA + UI-Grader both running)
const parallelRun = {
  ticket_id: 104,
  ticket_key: "TKT-0104",
  project: "nostromo-hq",
  status: "running",
  skip_ui: false,
  current_stage: "QA-C1 + UI-GRADER-C1",
  current_cycle: 1,
  active_roles: ["qa", "ui-grader"],
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "UI-DESIGNER", role: "ui-designer", step: "design", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "running" },
    { stage: "UI-GRADER-C1", role: "ui-grader", step: "verify", cycle: 1, status: "running" },
  ],
};
const liveTicket104 = {
  id: 104,
  ticket_key: "TKT-0104",
  project: "nostromo-hq",
  status: "in_progress",
  context: [],
};
const gParallel = hq.deriveBossWorkflowGraph(liveTicket104, parallelRun);
assert.strictEqual(gParallel.hasDesign, true);
assert.strictEqual(gParallel.cycles[0].verifiers[0].state, "active");
assert.strictEqual(gParallel.cycles[0].verifiers[1].state, "active");
assert.strictEqual(gParallel.isLive, true);

// 5. skip_ui omits UI-Grader when no ui_grade exists, keeps UI-Grader when ui_grade exists
const skipUiRun = {
  ticket_id: 105,
  ticket_key: "TKT-0105",
  project: "nostromo-hq",
  status: "running",
  skip_ui: true,
  current_stage: "QA-C1",
  current_cycle: 1,
  active_roles: ["qa"],
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "running" },
  ],
};
const liveTicket105 = {
  id: 105,
  ticket_key: "TKT-0105",
  project: "nostromo-hq",
  status: "in_progress",
  context: [],
};
const gSkipNoUi = hq.deriveBossWorkflowGraph(liveTicket105, skipUiRun);
assert.strictEqual(gSkipNoUi.skipUi, true);
assert.strictEqual(gSkipNoUi.cycles[0].verifiers.length, 1);

const gSkipWithUi = hq.deriveBossWorkflowGraph(
  {
    ...liveTicket105,
    context: [mk(50, "ui-grader", "ui_grade", "Verdict: PASS", "2026-12-12T13:00:00Z")],
  },
  skipUiRun
);
assert.strictEqual(gSkipWithUi.skipUi, false);
assert.strictEqual(gSkipWithUi.cycles[0].verifiers.length, 2);

// 6. Historical Blocked ticket without CrewRunInfo & Aborted failed run
const blockedDetail = {
  id: 106,
  ticket_key: "TKT-0106",
  project: "nostromo-hq",
  status: "blocked",
  context: [
    mk(60, "boss", "spec", "# Spec", "2026-12-12T14:00:00Z"),
    mk(61, "dev", "handoff", "Handoff", "2026-12-12T14:05:00Z"),
    mk(62, "qa", "qa_report", "Verdict: FAIL", "2026-12-12T14:10:00Z"),
  ],
};
const gBlocked = hq.deriveBossWorkflowGraph(blockedDetail, null);
assert.strictEqual(gBlocked.terminal.label, "Blocked");
assert.strictEqual(gBlocked.terminal.state, "failed");
assert.strictEqual(gBlocked.cycles[0].verifiers.length, 1);

const abortedRun = {
  ticket_id: 107,
  ticket_key: "TKT-0107",
  project: "nostromo-hq",
  status: "failed",
  exit_code: 2,
  current_stage: "DEV-C1",
  failure_reason: "Agent crashed <script>alert(1)</script>",
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed", exit_code: 2 },
  ],
};
const gAborted = hq.deriveBossWorkflowGraph(
  { id: 107, ticket_key: "TKT-0107", project: "nostromo-hq", status: "in_progress", context: [] },
  abortedRun
);
assert.strictEqual(gAborted.terminal.label, "Aborted");
assert.strictEqual(gAborted.terminal.statusText, "Exit 2");
assert.ok(gAborted.terminal.tooltip.length <= 160);
assert.ok(gAborted.terminal.tooltip.split("\n").length <= 3);

// 7. Brand-new open ticket & freshly reopened open tickets (done->open & blocked->open) -> null
assert.strictEqual(
  hq.deriveBossWorkflowGraph(
    {
      id: 108,
      ticket_key: "TKT-0108",
      project: "nostromo-hq",
      status: "open",
      context: [mk(80, "user", "comment", "Please build this", "2026-12-12T15:00:00Z")],
    },
    null
  ),
  null
);
assert.strictEqual(
  hq.deriveBossWorkflowGraph(
    {
      id: 109,
      ticket_key: "TKT-0109",
      project: "nostromo-hq",
      status: "open",
      context: [
        mk(90, "boss", "spec", "# Old Spec", "2026-12-12T15:00:00Z"),
        mk(91, "qa", "qa_report", "Verdict: PASS", "2026-12-12T15:10:00Z"),
        mk(
          92,
          "system",
          "status_change",
          "Status changed from done to open",
          "2026-12-12T15:20:00Z",
        ),
      ],
    },
    null
  ),
  null
);
assert.strictEqual(
  hq.deriveBossWorkflowGraph(
    {
      id: 110,
      ticket_key: "TKT-0110",
      project: "nostromo-hq",
      status: "open",
      context: [
        mk(100, "boss", "spec", "# Blocked Spec", "2026-12-12T15:00:00Z"),
        mk(
          101,
          "system",
          "status_change",
          "Status changed from blocked to open",
          "2026-12-12T15:20:00Z"
        ),
      ],
    },
    null
  ),
  null
);

// 8. Reopened multi-attempt ticket with Attempt 2 artifacts -> scopes strictly to Attempt 2
const multiAttempt = {
  id: 111,
  ticket_key: "TKT-0111",
  project: "nostromo-hq",
  status: "done",
  context: [
    mk(201, "boss", "spec", "# Attempt 1 Spec", "2026-12-12T08:00:00Z"),
    mk(202, "ui-designer", "artifact", "# Old Design", "2026-12-12T08:02:00Z", "DESIGN.md"),
    mk(203, "qa", "qa_report", "Verdict: FAIL", "2026-12-12T08:10:00Z"),
    mk(204, "system", "status_change", "Status changed from done to open", "2026-12-12T09:00:00Z"),
    mk(205, "boss", "spec", "# Attempt 2 Spec", "2026-12-12T09:05:00Z"),
    mk(206, "dev", "handoff", "# Attempt 2 Handoff", "2026-12-12T09:10:00Z"),
    mk(207, "qa", "qa_report", "Verdict: PASS", "2026-12-12T09:15:00Z"),
  ],
};
const gMulti = hq.deriveBossWorkflowGraph(multiAttempt, null);
assert.strictEqual(gMulti.hasDesign, false, "Pre-reopen DESIGN.md must not bleed into Attempt 2");
assert.strictEqual(gMulti.cycles.length, 1);
assert.strictEqual(gMulti.initialNodes[0].entryMeta.entry.id, 205);
assert.strictEqual(gMulti.initialNodes[0].entryMeta.contextIndex, 4);
assert.strictEqual(gMulti.cycles[0].verifiers[0].entryMeta.entry.id, 207);

// 9. Out-of-order reports, missing handoff, and adversarial huge cycle number (Cycle: 999999)
const outOfOrder = {
  id: 112,
  ticket_key: "TKT-0112",
  project: "nostromo-hq",
  status: "done",
  context: [
    mk(301, "qa", "qa_report", "# QA Cycle 2\nVerdict: PASS", "2026-12-12T16:10:00Z"),
    mk(302, "qa", "qa_report", "# QA Cycle 1\nVerdict: FAIL", "2026-12-12T16:05:00Z"),
    mk(303, "qa", "qa_report", "Cycle: 999999\nVerdict: PASS", "bad<img src=x onerror=1>"),
  ],
};
const gOoo = hq.deriveBossWorkflowGraph(outOfOrder, null);
assert.ok(gOoo.cycles.length <= 4, "Adversarial Cycle: 999999 must not cause cycle explosion");
assert.strictEqual(gOoo.cycles[0].cycle, 1);
assert.strictEqual(gOoo.cycles[0].verifiers[0].state, "failed");
assert.strictEqual(gOoo.cycles[1].cycle, 2);
assert.strictEqual(gOoo.cycles[1].verifiers[0].state, "passed");

// 10. Research ticket returns null from deriveBossWorkflowGraph
assert.strictEqual(
  hq.deriveBossWorkflowGraph(
    {
      id: 113,
      ticket_key: "TKT-0113",
      project: "research",
      status: "done",
      context: [mk(401, "boss", "spec", "# R", "2026-12-12T17:00:00Z")],
    },
    null
  ),
  null
);

// 11. Post-reopen Attempt 2 CrewRunInfo is retained; missing-ts pre-reopen run is ignored;
//     skipped UI-DESIGNER emits no phantom Design node; pending Ship ignores Dev git_event
const postReopenRun = {
  ticket_id: 111,
  ticket_key: "TKT-0111",
  project: "nostromo-hq",
  status: "succeeded",
  skip_ui: true,
  started_at: "2026-12-12T09:04:00Z",
  finished_at: "2026-12-12T09:20:00Z",
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "UI-DESIGNER", role: "ui-designer", step: "design", status: "skipped" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "passed", verdict: "pass" },
    { stage: "UI-GRADER-C1", role: "ui-grader", step: "verify", cycle: 1, status: "skipped" },
    { stage: "BOSS-SHIP", role: "boss", step: "ship", status: "passed" },
  ],
};
const gPostReopen = hq.deriveBossWorkflowGraph(multiAttempt, postReopenRun);
assert.strictEqual(gPostReopen.hasDesign, false, "Skipped UI-DESIGNER must not emit Design node");
assert.strictEqual(gPostReopen.skipUi, true, "Skipped UI-GRADER under skip_ui must keep skipUi");
assert.strictEqual(gPostReopen.terminal.state, "passed");

const missingTsRun = {
  ticket_id: 111,
  ticket_key: "TKT-0111",
  project: "nostromo-hq",
  status: "failed",
  stage_history: [{ stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" }],
};
const gMissingTs = hq.deriveBossWorkflowGraph(multiAttempt, missingTsRun);
assert.strictEqual(
  gMissingTs.cycles[0].dev.state,
  "passed",
  "Non-running run with missing timestamps must be ignored after a reopen boundary"
);

const inReviewWithDevGitEvent = {
  id: 114,
  ticket_key: "TKT-0114",
  project: "nostromo-hq",
  status: "in_review",
  context: [
    mk(501, "boss", "spec", "# Spec", "2026-12-12T18:00:00Z"),
    mk(502, "dev", "git_event", "Branch feat/x pushed", "2026-12-12T18:05:00Z"),
    mk(503, "dev", "handoff", "# Handoff", "2026-12-12T18:06:00Z"),
  ],
};
const gPendingShip = hq.deriveBossWorkflowGraph(inReviewWithDevGitEvent, null);
assert.strictEqual(gPendingShip.terminal.state, "pending");
assert.strictEqual(
  gPendingShip.terminal.entryMeta,
  null,
  "Pending Ship node must not prematurely bind a Dev git_event"
);

console.log(JSON.stringify({ ok: true, scenariosVerified: 11 }));
"""
    res = _run_node_vm_script(js, body_js)
    assert res == {"ok": True, "scenariosVerified": 11}


# ---------------------------------------------------------------------------
# AC-2, AC-3, AC-4, AC-5: Pure DOM/SVG Render, Click-to-Jump, Tooltips & Scroll Stability
# ---------------------------------------------------------------------------


def test_node_vm_workflow_graph_dom_jump_tooltips_and_scroll_stability(tmp_path: Path) -> None:
    """Verify SVG/DOM render, click-to-jump into Full Timeline, tooltips & scrollLeft stability."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mk = (id, role, kind, content, created_at, artifact_path = null) => ({
  id, role, kind, content, created_at, artifact_path,
});

// 2-cycle bounce ticket with > 5 entries so early Spec is hidden behind default timeline limit
const bounceTicket = {
  id: 49,
  ticket_key: "TKT-0049",
  project: "nostromo-hq",
  type: "feature",
  title: "Graphical Crew Workflow Visualizer",
  description: "Build workflow & bounce visualizer.",
  status: "in_progress",
  branch: "feat/TKT-0049-add-graphical-crew-workflow-and-dev-qa-u",
  created_at: "2026-12-12T20:00:00Z",
  updated_at: "2026-12-12T20:25:00Z",
  context: [
    mk(1, "boss", "spec", "# Spec\nWorkflow spec details...", "2026-12-12T20:01:00Z"),
    mk(
      2,
      "ui-designer",
      "artifact",
      "# Design\nCompact layout",
      "2026-12-12T20:03:00Z",
      "DESIGN.md",
    ),
    mk(3, "dev", "handoff", "# Dev Handoff\n- Cycle: 1\nv1", "2026-12-12T20:08:00Z"),
    mk(4, "qa", "qa_report", "# QA (Cycle 1)\nVerdict: FAIL", "2026-12-12T20:12:00Z"),
    mk(5, "ui-grader", "ui_grade", "# UI (Cycle 1)\nVerdict: PASS", "2026-12-12T20:13:00Z"),
    mk(6, "dev", "handoff", "# Dev Handoff\n- Cycle: 2\nFixed", "2026-12-12T20:18:00Z"),
    mk(7, "user", "comment", "Looks much better!", "2026-12-12T20:20:00Z"),
    mk(8, "boss", "comment", "Running Cycle 2 verification.", "2026-12-12T20:21:00Z"),
  ],
};

const liveRun = {
  ticket_id: 49,
  ticket_key: "TKT-0049",
  project: "nostromo-hq",
  status: "running",
  skip_ui: false,
  current_stage: "QA-C2 + UI-GRADER-C2",
  current_cycle: 2,
  max_cycles: 3,
  active_roles: ["qa", "ui-grader"],
  started_at: "2026-12-12T20:00:00Z",
  stage_history: [
    { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
    { stage: "UI-DESIGNER", role: "ui-designer", step: "design", status: "passed" },
    { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "passed" },
    { stage: "QA-C1", role: "qa", step: "verify", cycle: 1, status: "failed", verdict: "fail" },
    {
      stage: "UI-GRADER-C1",
      role: "ui-grader",
      step: "verify",
      cycle: 1,
      status: "passed",
      verdict: "pass",
    },
    { stage: "DEV-C2", role: "dev", step: "dev", cycle: 2, status: "passed" },
    { stage: "QA-C2", role: "qa", step: "verify", cycle: 2, status: "running" },
    { stage: "UI-GRADER-C2", role: "ui-grader", step: "verify", cycle: 2, status: "running" },
  ],
};

hq.state.latestCrew = { status: "ok", max_concurrent_crews: 2, runs: [liveRun] };
hq.state.selectedBossTicketId = 49;
hq.state.selectedBossTicketDetail = bounceTicket;
hq.state.bossDialogueMode = "chat";
hq.renderBossTicketDetail(bounceTicket);

const stepperNode = byId.get("boss-crew-stepper");
const stepperList = byId.get("boss-crew-stepper-list");
const graphEl = byId.get("boss-workflow-graph");

// Consolidation: stepper visible, legacy list hidden, workflow graph visible
assert.strictEqual(stepperNode.classList.contains("hidden"), false);
assert.strictEqual(stepperNode.classList.contains("is-workflow-graph"), true);
assert.strictEqual(stepperList.classList.contains("hidden"), true);
assert.strictEqual(graphEl.classList.contains("hidden"), false);

// SVG bounce arrow rendered with valid path & label
const bouncePaths = graphEl.querySelectorAll(".workflow-bounce-path");
assert.strictEqual(bouncePaths.length, 1);
assert.ok(bouncePaths[0].getAttribute("d").startsWith("M "));
const bounceHeads = graphEl.querySelectorAll(".workflow-bounce-head");
assert.strictEqual(bounceHeads.length, 1);

// Verify node types: artifact-backed are <BUTTON>, pending/live non-artifact are <DIV tabindex=0>
const specBtn = graphEl.querySelector('[data-node-id="spec"]');
const designBtn = graphEl.querySelector('[data-node-id="design"]');
const qaC1Btn = graphEl.querySelector('[data-node-id="qa-c1"]');
const qaC2Node = graphEl.querySelector('[data-node-id="qa-c2"]');
const uiC2Node = graphEl.querySelector('[data-node-id="ui-c2"]');
const shipNode = graphEl.querySelector('[data-node-id="ship"]');

assert.strictEqual(specBtn.tagName, "BUTTON");
assert.strictEqual(designBtn.tagName, "BUTTON");
assert.strictEqual(qaC1Btn.tagName, "BUTTON");
assert.strictEqual(qaC1Btn.getAttribute("data-state"), "failed");
assert.strictEqual(qaC2Node.tagName, "DIV");
assert.strictEqual(qaC2Node.tabIndex, 0);
assert.strictEqual(qaC2Node.getAttribute("aria-current"), "step");
assert.strictEqual(uiC2Node.getAttribute("aria-current"), "step");
assert.strictEqual(shipNode.tagName, "DIV");

// Tooltips: <= 160 chars, <= 3 lines, zero native title, zero raw snake_case
const allWfNodes = graphEl.querySelectorAll(".wf-node");
assert.ok(allWfNodes.length >= 9);
const rawSnakeRe = /\b(?:qa_report|ui_grade|status_change|git_event|in_progress)\b/;
for (const n of allWfNodes) {
  assert.strictEqual(n.hasAttribute("title"), false);
  const tip = n.getAttribute("data-tooltip") || "";
  assert.ok(tip.length > 0 && tip.length <= 160, `Tooltip out of bounds: ${tip}`);
  assert.ok(tip.split("\n").length <= 3, `Tooltip > 3 lines: ${tip}`);
  assert.strictEqual(rawSnakeRe.test(tip), false);
}

// Custom tooltip activates on showDarkTooltip
hq.showDarkTooltip(qaC1Btn);
const tooltipEl = documentMock.getElementById("nostromo-tooltip");
assert.ok(tooltipEl && !tooltipEl.classList.contains("hidden"));
assert.ok(tooltipEl.textContent.includes("QA · Cycle 1"));

// Click-to-jump on Spec (hidden earlier entry index 0 while in Author Dialogue mode)
specBtn.click();
assert.strictEqual(hq.state.bossDialogueMode, "all", "Click must switch to Full Timeline");
assert.strictEqual(hq.state.bossThreadExpanded[49], true, "Click must reveal older entries");
const threadEl = byId.get("boss-dialogue-thread");
let spotlightItems = threadEl.children.filter((li) => li.classList.contains("is-spotlight-target"));
assert.strictEqual(spotlightItems.length, 1);
assert.ok(spotlightItems[0].getAttribute("data-context-entry-key").includes("|1|"));

// Click-to-jump on QA C1 spotlights entry #4
qaC1Btn.click();
spotlightItems = threadEl.children.filter((li) => li.classList.contains("is-spotlight-target"));
assert.strictEqual(spotlightItems.length, 1);
assert.ok(spotlightItems[0].getAttribute("data-context-entry-key").includes("|4|"));

// Poll & scroll stability: unchanged poll must NOT rebuild rail or reset scrollLeft
const railBefore = graphEl.querySelector(".workflow-graph-rail");
railBefore.scrollLeft = 145;
hq.renderBossCrewControls(bounceTicket);
const railAfterUnchanged = graphEl.querySelector(".workflow-graph-rail");
assert.strictEqual(railAfterUnchanged, railBefore, "Unchanged poll must reuse rail DOM");
assert.strictEqual(railAfterUnchanged.scrollLeft, 145, "Unchanged poll keeps scrollLeft");

// Changed poll on same ticket (QA C2 passes) rebuilds cleanly while preserving scrollLeft
const updatedTicket = {
  ...bounceTicket,
  context: [
    ...bounceTicket.context,
    mk(9, "qa", "qa_report", "# QA C2\nVerdict: PASS", "2026-12-12T20:26:00Z"),
  ],
};
hq.state.selectedBossTicketDetail = updatedTicket;
hq.renderBossCrewControls(updatedTicket);
const railAfterChanged = graphEl.querySelector(".workflow-graph-rail");
assert.strictEqual(railAfterChanged.scrollLeft, 145, "Changed poll preserves scrollLeft");
assert.strictEqual(graphEl.querySelector('[data-node-id="qa-c2"]').tagName, "BUTTON");

// Switching to a Research ticket hides #boss-workflow-graph and restores 2-step stepper list
const researchRun = {
  ticket_id: 88,
  ticket_key: "TKT-0088",
  project: "research",
  status: "running",
  current_stage: "RESEARCH",
  active_roles: ["boss"],
  stage_history: [{ stage: "RESEARCH", role: "boss", step: "boss", status: "running" }],
};
const researchDetail = {
  id: 88,
  ticket_key: "TKT-0088",
  project: "research",
  type: "task",
  title: "Compare tools",
  status: "in_progress",
  context: [],
};
hq.state.latestCrew = { status: "ok", max_concurrent_crews: 2, runs: [researchRun] };
hq.state.selectedBossTicketId = 88;
hq.state.selectedBossTicketDetail = researchDetail;
hq.renderBossCrewControls(researchDetail);
assert.strictEqual(graphEl.classList.contains("hidden"), true);
assert.strictEqual(stepperList.classList.contains("hidden"), false);
assert.strictEqual(stepperList.classList.contains("is-research"), true);
assert.strictEqual(stepperList.children.length, 2);

const counters = sandbox.getCounters();
assert.strictEqual(counters.innerHtmlAssignments, 0, "Zero innerHTML assignments allowed");
assert.ok(counters.svgNsCreateCount > 0, "SVG elements must be created via createElementNS");
assert.ok(counters.scrollIntoViewCount >= 1);

console.log(JSON.stringify({ ok: true, ...counters }));
"""
    res = _run_node_vm_script(js, body_js)
    assert res["ok"] is True
    assert res["innerHtmlAssignments"] == 0
    assert int(res["svgNsCreateCount"]) > 0
