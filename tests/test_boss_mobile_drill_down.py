"""Tests for TKT-0027: Mobile Drill-Down View (List <-> Detail) for Boss Tab."""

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
    """Locate a local Node.js runtime if installed (including playwright's bundled driver)."""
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


def _extract_css_block(css: str, header_pattern: str) -> str:
    match = re.search(rf"{header_pattern}\s*\{{", css)
    assert match is not None, f"CSS block matching {header_pattern!r} not found"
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
    raise AssertionError(f"Unclosed CSS block for {header_pattern!r}")


class _MobileBossHtmlParser(HTMLParser):
    """Inspect Boss mobile drill-down markup, IDs, primary CTA cap, titles, and asset versions."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.primary_buttons: list[str | None] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.back_btn_text = ""
        self._in_back_btn = False
        self._stack: list[tuple[str, str | None, str]] = []
        self.detail_bar_parent_class: str | None = None
        self.boss_elements_with_title: list[tuple[str, str | None]] = []
        self._boss_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        elem_id = amap.get("id")
        cls = amap.get("class") or ""

        if elem_id == "panel-tab-boss" or self._boss_depth > 0:
            self._boss_depth += 1

        if self._boss_depth > 0 and "title" in amap:
            self.boss_elements_with_title.append((lower, elem_id))

        if elem_id:
            self.all_ids.append(elem_id)
            self.elements_by_id[elem_id] = (lower, amap)

        if elem_id == "boss-mobile-detail-bar" and self._stack:
            self.detail_bar_parent_class = self._stack[-1][2]

        cls_list = cls.split()
        if lower == "button" and "btn-primary" in cls_list:
            self.primary_buttons.append(elem_id)

        if lower == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))
        if lower == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))

        if elem_id == "boss-mobile-back-btn":
            self._in_back_btn = True

        if lower not in {"meta", "link", "input", "br", "hr", "img"}:
            self._stack.append((lower, elem_id, cls))

    def handle_data(self, data: str) -> None:
        if self._in_back_btn:
            self.back_btn_text += data

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "button" and self._in_back_btn:
            self._in_back_btn = False
        if self._stack and self._stack[-1][0] == lower:
            self._stack.pop()
        if self._boss_depth > 0:
            self._boss_depth -= 1


def test_html_css_contracts_accessibility_contrast_and_v13_cache_parity(
    tmp_path: Path,
) -> None:
    """AC-1..AC-3, AC-5 & DES-1..DES-8: HTML structure, CSS cascade, contrast, and hash parity."""
    client = _make_client(tmp_path)
    html_resp = client.get("/")
    assert html_resp.status_code == 200
    assert html_resp.headers.get("cache-control") == "no-cache"
    html = html_resp.text

    # AC-5: Content-hash cache-busting with byte parity
    parser = _MobileBossHtmlParser()
    parser.feed(html)
    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]
    assert parser.boss_elements_with_title == []

    css_resp = client.get(parser.stylesheets[0])
    js_resp = client.get(parser.scripts[0])
    css = css_resp.text
    js = js_resp.text

    for versioned_url, bare_url in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned_url)
        b_resp = client.get(bare_url)
        assert v_resp.status_code == 200
        assert b_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert versioned_url == f"{bare_url}?v={hashlib.sha256(b_resp.content).hexdigest()[:8]}"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == b_resp.content
        assert "http://" not in v_resp.text
        assert "https://" not in v_resp.text

    # AC-1 & AC-2: Boss panel default data-mobile-view="list" and mobile detail bar placement
    panel_tag, panel_attrs = parser.elements_by_id["boss-tickets-panel"]
    assert panel_tag == "section"
    assert panel_attrs.get("data-mobile-view") == "list"

    bar_tag, bar_attrs = parser.elements_by_id["boss-mobile-detail-bar"]
    assert bar_tag == "div"
    assert "boss-mobile-detail-bar" in (bar_attrs.get("class") or "").split()
    assert parser.detail_bar_parent_class == "boss-ticket-dialogue-col"
    assert html.index('id="boss-mobile-detail-bar"') < html.index('id="boss-dialogue-empty"')
    assert html.index('id="boss-mobile-detail-bar"') < html.index('id="boss-dialogue-detail"')

    back_tag, back_attrs = parser.elements_by_id["boss-mobile-back-btn"]
    assert back_tag == "button"
    assert back_attrs.get("type") == "button"
    assert "btn-primary" not in (back_attrs.get("class") or "").split()
    assert parser.back_btn_text.strip() == "← Back to tickets"

    key_tag, key_attrs = parser.elements_by_id["boss-mobile-detail-ticket-key"]
    assert key_tag == "span"
    key_classes = (key_attrs.get("class") or "").split()
    assert "badge" in key_classes
    assert "badge-neutral" in key_classes
    assert "mono" in key_classes

    # CSS brace balance, desktop hidden bar, and @media (max-width: 767px) cascade after 640px
    assert css.count("{") == css.count("}")
    base_bar = _extract_css_block(css, r"\.boss-mobile-detail-bar")
    assert "display: none;" in base_bar
    assert "scroll-margin-top:" in base_bar

    back_btn_css = _extract_css_block(css, r"\.boss-mobile-back-btn")
    assert "min-height: 40px;" in back_btn_css
    assert "background-color: var(--bg-card);" in back_btn_css
    assert "color: var(--text-primary);" in back_btn_css

    back_focus_css = _extract_css_block(css, r"\.boss-mobile-back-btn:focus-visible")
    assert "outline: 2px solid var(--accent);" in back_focus_css

    reduced_motion_css = _extract_css_block(css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
    assert ".boss-mobile-back-btn" in reduced_motion_css

    idx_640 = css.index("@media (max-width: 640px)")
    idx_767 = css.index("@media (max-width: 767px)")
    assert idx_767 > idx_640, "@media (max-width: 767px) must follow @media (max-width: 640px)"

    mobile_767_css = _extract_css_block(css, r"@media\s*\(max-width:\s*767px\)")
    for expected_selector in (
        '#boss-tickets-panel[data-mobile-view="list"] .boss-ticket-dialogue-col',
        '#boss-tickets-panel[data-mobile-view="detail"] > .panel-header',
        '#boss-tickets-panel[data-mobile-view="detail"] #boss-tickets-status-bar',
        '#boss-tickets-panel[data-mobile-view="detail"] .boss-ticket-list-col',
        '#boss-tickets-panel[data-mobile-view="detail"] .boss-ticket-dialogue-col',
        '#boss-tickets-panel[data-mobile-view="detail"] .boss-mobile-detail-bar',
        ".crew-slot-card-idle",
        "display: flex;",
        "min-height: 48px;",
    ):
        assert expected_selector in mobile_767_css
    for hidden_sel in (
        ".crew-slot-project",
        ".crew-slot-origin",
        ".crew-slot-title",
        ".crew-slot-env",
    ):
        assert hidden_sel in mobile_767_css

    # WCAG AA contrast (>= 4.5:1) on all new/touched surfaces
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    for label, fg, bg in (
        ("back btn default", palette["--text-primary"], palette["--bg-card"]),
        ("back btn hover", palette["--text-primary"], palette["--bg-hover"]),
        ("detail key chip", palette["--neutral-text"], palette["--neutral-bg"]),
        ("mobile crew card key", palette["--text-primary"], palette["--bg-card"]),
        ("mobile crew card stage", palette["--info-text"], palette["--bg-hover"]),
    ):
        assert _contrast_ratio(fg, bg) >= 4.5, f"Contrast failed for {label}"

    # Zero XSS sinks in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js


def _run_node_harness(js_source: str, harness_script: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral app.js verification"
    proc = subprocess.run(
        [node_bin, "-e", harness_script],
        input=js_source,
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


def test_mobile_drill_down_state_machine_polling_errors_and_reduced_motion(
    tmp_path: Path,
) -> None:
    """AC-1..AC-4 & Probes 1..5: Mobile 390x844 full drill-down behavioral suite in Node VM."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let mobileMatches = true;
let reducedMotion = false;
let currentScrollY = 0;
const scrollToCalls = [];
const scrollIntoViewCalls = [];
const focusedElements = [];

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: tagName === "#fragment" ? 11 : 1,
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
    get textContent() {
      if (this.children.length > 0) {
        return this.children.map((c) => c.textContent).join("");
      }
      return this._text;
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(v) {
      classes.clear();
      for (const c of String(v || "").split(/\s+/).filter(Boolean)) {
        classes.add(c);
      }
    },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      toggle(c, force) {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
      contains(c) { return classes.has(c); },
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        const kids = child.children.splice(0);
        for (const kid of kids) {
          node.appendChild(kid);
        }
        return child;
      }
      if (child && typeof child === "object") {
        child.parentNode = node;
        child.parentElement = node;
        node.children.push(child);
      }
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx >= 0) {
        node.children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    get firstChild() { return node.children[0] || null; },
    setAttribute(k, v) {
      const val = String(v);
      attrs.set(k, val);
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = val;
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    getListenerCount(type) {
      return (listeners.get(type) || []).length;
    },
    click() {
      for (const fn of (listeners.get("click") || []).slice()) {
        fn({ type: "click", target: node, currentTarget: node, preventDefault() {} });
      }
    },
    focus(opts) {
      focusedElements.push({ id: node.id, className: node.className, opts: opts || null });
    },
    scrollIntoView(opts) {
      const detailEl = byId.get("boss-dialogue-detail");
      scrollIntoViewCalls.push({
        id: node.id,
        opts: opts || null,
        detailHidden: detailEl ? detailEl.classList.contains("hidden") : true,
      });
    },
    querySelector(sel) {
      const all = [];
      (function walk(n) {
        for (const c of n.children || []) {
          all.push(c);
          walk(c);
        }
      })(node);
      if (sel === ".boss-ticket-card.is-selected") {
        return (
          all.find(
            (el) =>
              el.classList.contains("boss-ticket-card") &&
              el.classList.contains("is-selected")
          ) || null
        );
      }
      if (sel === "button") {
        return all.find((el) => el.tagName === "BUTTON") || null;
      }
      return null;
    },
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 20, left: 10, bottom: 60, right: 200, width: 190, height: 40 };
    },
  };
  return node;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : "div";
    byId.set(id, createElementMock(tag, id));
  }
  return byId.get(id);
}

const bossPanel = getOrCreateById("boss-tickets-panel");
bossPanel.setAttribute("data-mobile-view", "list");
getOrCreateById("boss-dialogue-detail").classList.add("hidden");
getOrCreateById("boss-tickets-notice").classList.add("hidden");
getOrCreateById("boss-dialogue-error").classList.add("hidden");
getOrCreateById("nostromo-tooltip").classList.add("hidden");

const tabButtons = ["overview", "boss", "dev", "qa", "ui-grader"].map((tab) => {
  const b = getOrCreateById(`tab-${tab}`);
  b.dataset.tab = tab;
  return b;
});

const documentMock = {
  activeElement: null,
  body: createElementMock("body"),
  getElementById(id) { return getOrCreateById(id); },
  querySelector() { return createElementMock("section"); },
  querySelectorAll(sel) { return sel === ".tab-btn[data-tab]" ? tabButtons : []; },
  createElement(tag) { return createElementMock(tag); },
  createDocumentFragment() { return createElementMock("#fragment"); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text) }; },
  addEventListener() {},
};

let ticketsList = [
  {
    id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
    type: "feature", status: "open", title: "First open ticket", branch: "feat/t1",
  },
  {
    id: 2, ticket_key: "TKT-0002", project: "nostromo-hq",
    type: "bug", status: "in_progress", title: "Second ticket", branch: "feat/t2",
  },
  {
    id: 3, ticket_key: "TKT-0003", project: "nostromo-hq",
    type: "feature", status: "done", title: "Completed ticket", branch: "feat/t3",
  },
];
let crewRuns = [
  {
    ticket_id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", crew_id: "Crew 1",
    source: "boss_ui", status: "running", pid: 101, current_stage: "DEV-C1",
    current_cycle: 1, max_cycles: 3, active_roles: ["dev"], started_at: "2026-12-10T01:00:00Z",
  },
  {
    ticket_id: 2, ticket_key: "TKT-0002", project: "nostromo-hq", crew_id: "Crew 2",
    source: "autopilot", status: "running", pid: 102, current_stage: "QA-C1",
    current_cycle: 1, max_cycles: 3, active_roles: ["qa"], started_at: "2026-12-10T01:05:00Z",
  },
];

let failTicketIds = new Set();
let pendingResolvers = [];
let deferTicketFetch = false;

function buildDashboardPayload() {
  const byStatus = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of ticketsList) {
    byStatus[t.status] = (byStatus[t.status] || 0) + 1;
  }
  return {
    generated_at: "2026-12-10T01:10:00Z",
    metrics: { status: "ok", error: null, cpu: {}, memory: {}, disk: {}, load_avg: {} },
    workspaces: { status: "ok", error: null, projects: [] },
    telemetry: {
      status: "ok", error: null, summary: {}, runs: [],
      projects: [], roles: [], statuses: [],
    },
    workloads: {
      status: "ok", error: null, user: "agent",
      counts: { pytest: 0, chromium: 0, podman: 0 }, processes: [],
    },
    agents: { status: "ok", error: null, roles: {} },
    crew: {
      status: "ok", error: null, max_concurrent_crews: 2,
      active_projects: ["nostromo-hq"], runs: crewRuns,
    },
    tickets: {
      status: "ok", error: null, total: ticketsList.length,
      by_status: byStatus, tickets: ticketsList,
    },
    git_commit: "abc1234",
    host_uptime_seconds: 1200,
  };
}

async function fetchMock(url) {
  const u = String(url);
  if (u.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  const m = u.match(/^\/api\/tickets\/(\d+)$/);
  if (m) {
    const tid = Number(m[1]);
    if (deferTicketFetch) {
      await new Promise((resolve) => pendingResolvers.push(resolve));
    }
    if (failTicketIds.has(tid)) {
      return { ok: false, status: 503, async json() { return { detail: "ticket service down" }; } };
    }
    const found = ticketsList.find((t) => t.id === tid) || {
      id: tid,
      ticket_key: `TKT-000${tid}`,
      project: "nostromo-hq",
      type: "feature",
      status: "open",
      title: `Ticket ${tid}`,
    };
    return {
      ok: true,
      status: 200,
      async json() {
        return { ...found, description: `Description for ${found.ticket_key}`, context: [] };
      },
    };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const sandbox = {
  window: {
    get scrollY() { return currentScrollY; },
    innerWidth: 390,
    innerHeight: 844,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    matchMedia(query) {
      if (query.includes("max-width: 767px")) return { matches: mobileMatches };
      if (query.includes("prefers-reduced-motion")) return { matches: reducedMotion };
      return { matches: false };
    },
    scrollTo(opts) {
      scrollToCalls.push(opts);
      if (opts && typeof opts.top === "number") currentScrollY = opts.top;
    },
    setInterval() { return 1; },
    clearInterval() {},
    addEventListener() {},
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

function walk(el) {
  const out = [];
  (function visit(n) {
    for (const c of n.children || []) {
      out.push(c);
      visit(c);
    }
  })(el);
  return out;
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const panel = getOrCreateById("boss-tickets-panel");
  const ticketList = getOrCreateById("boss-ticket-list");
  const statusBar = getOrCreateById("boss-tickets-status-bar");
  const backBtn = getOrCreateById("boss-mobile-back-btn");
  const detailKeyChip = getOrCreateById("boss-mobile-detail-ticket-key");
  const ticketsNotice = getOrCreateById("boss-tickets-notice");
  const dialogueError = getOrCreateById("boss-dialogue-error");
  const activeCrews = getOrCreateById("boss-active-crews");
  const refreshBtn = getOrCreateById("refresh-btn");

  // 1. Initial mobile load stays in "list" despite background auto-select of TKT-0001
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(panel.getAttribute("data-mobile-view"), "list");
  assert.strictEqual(scrollIntoViewCalls.length, 0);
  assert.strictEqual(getOrCreateById("boss-ticket-key").textContent, "TKT-0001");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(backBtn.getListenerCount("click"), 1);

  // 2. Probe 1: Re-tapping the ALREADY-selected TKT-0001 card MUST open "detail" synchronously
  currentScrollY = 180;
  deferTicketFetch = true;
  const firstCard = ticketList.children[0];
  assert.strictEqual(firstCard.classList.contains("is-selected"), true);
  firstCard.click();
  // Synchronous before fetch resolves!
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0001");
  assert.strictEqual(scrollIntoViewCalls.length, 1);
  assert.strictEqual(scrollIntoViewCalls[0].id, "boss-mobile-detail-bar");
  assert.strictEqual(scrollIntoViewCalls[0].opts.behavior, "smooth");
  assert.strictEqual(scrollIntoViewCalls[0].opts.block, "start");
  assert.strictEqual(scrollIntoViewCalls[0].detailHidden, false);
  deferTicketFetch = false;
  pendingResolvers.splice(0).forEach((r) => r());
  await flush();
  // Same-ticket re-tap with visible detail must NOT trigger a redundant post-render scroll
  assert.strictEqual(scrollIntoViewCalls.length, 1);

  // 3. Probe 2a: Background refresh while in "detail" stays in "detail" with zero scroll jump
  const scrollsBeforeRefreshDetail = scrollIntoViewCalls.length;
  const scrollTosBeforeRefreshDetail = scrollToCalls.length;
  refreshBtn.click();
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeRefreshDetail);
  assert.strictEqual(scrollToCalls.length, scrollTosBeforeRefreshDetail);
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(backBtn.getListenerCount("click"), 1);

  // 4. Back button restores "list", saved scroll (180), and focus
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(scrollToCalls.length, 1);
  assert.strictEqual(scrollToCalls[0].top, 180);
  assert.strictEqual(scrollToCalls[0].behavior, "smooth");
  assert.ok(focusedElements.length >= 1);
  assert.strictEqual(focusedElements[focusedElements.length - 1].opts.preventScroll, true);

  // 5. Probe 2b: Background refresh while in "list" stays in "list" with zero scroll jump
  const scrollsBeforeRefreshList = scrollIntoViewCalls.length;
  refreshBtn.click();
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeRefreshList);

  // 6. Probe 3: HTTP 503 fetch error escape hatch + no stale detail + single visible error banner
  const detailPane = getOrCreateById("boss-dialogue-detail");
  failTicketIds.add(2);
  currentScrollY = 95;
  ticketList.children[1].click();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0002");
  assert.strictEqual(detailPane.classList.contains("hidden"), true);
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailPane.classList.contains("hidden"), true);
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), false);
  assert.ok(ticketsNotice.textContent.includes("503"));
  // Exactly one visibly rendered error banner (dialogueError is inside hidden detailPane)
  const visibleErrorCount =
    (!ticketsNotice.classList.contains("hidden") ? 1 : 0) +
    (!detailPane.classList.contains("hidden") && !dialogueError.classList.contains("hidden")
      ? 1
      : 0);
  assert.strictEqual(visibleErrorCount, 1);
  // Clicking Back returns to "list" and clears detail fetch error notice
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);

  // Slow fetch: tap Ticket 2, immediately click Back before 503 arrives -> List stays clean!
  deferTicketFetch = true;
  ticketList.children[1].click();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  deferTicketFetch = false;
  pendingResolvers.splice(0).forEach((r) => r());
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), true);
  failTicketIds.delete(2);

  // UI-001 Regression: Same-ticket retry after 503 recovery (detailHiddenBeforeFetch === true)
  // MUST re-scroll AFTER renderBossTicketDetail unhides #boss-dialogue-detail!
  const scrollsBeforeRecovery = scrollIntoViewCalls.length;
  ticketList.children[1].click(); // TKT-0002 (same selected ID, detail still hidden from 503)
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeRecovery + 1);
  assert.strictEqual(scrollIntoViewCalls[scrollIntoViewCalls.length - 1].detailHidden, true);
  await flush();
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeRecovery + 2);
  const lastRecoveryScroll = scrollIntoViewCalls[scrollIntoViewCalls.length - 1];
  assert.strictEqual(lastRecoveryScroll.id, "boss-mobile-detail-bar");
  assert.strictEqual(lastRecoveryScroll.detailHidden, false);
  assert.strictEqual(detailPane.classList.contains("hidden"), false);
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");

  // UI-001 Regression: Slow ticket switch -> user taps Back before fetch succeeds ->
  // late resolve MUST NOT trigger post-render scrollIntoView while user is in "list".
  deferTicketFetch = true;
  ticketList.children[2].click(); // TKT-0003
  assert.strictEqual(panel.dataset.mobileView, "detail");
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  const scrollsAfterEarlyBack = scrollIntoViewCalls.length;
  deferTicketFetch = false;
  pendingResolvers.splice(0).forEach((r) => r());
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(scrollIntoViewCalls.length, scrollsAfterEarlyBack);

  // 7. Probe 4a: Filter preservation ("done") & scroll restore on Back
  const doneFilterBtn = statusBar.children.find((b) => b.getAttribute("data-status") === "done");
  doneFilterBtn.click();
  assert.strictEqual(ticketList.children.length, 1);
  currentScrollY = 260;
  ticketList.children[0].click();
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0003");
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  const doneAfterBack = statusBar.children.find((b) => b.getAttribute("data-status") === "done");
  assert.strictEqual(doneAfterBack.getAttribute("aria-pressed"), "true");
  assert.strictEqual(ticketList.children.length, 1);
  assert.strictEqual(scrollToCalls[scrollToCalls.length - 1].top, 260);

  // Reset filter to All
  statusBar.children[0].click();
  assert.strictEqual(ticketList.children.length, 3);

  // 8. Probe 4b: Active Crew tap (List -> Detail) & Crew 1 <-> Crew 2 switch preserves list scrollY
  // and fires post-render scrollIntoView after #boss-dialogue-detail is unhidden (UI-001).
  currentScrollY = 240;
  let crewCards = walk(activeCrews).filter((n) => n.classList.contains("crew-slot-card"));
  assert.strictEqual(crewCards.length, 2);
  const scrollsBeforeCrew1 = scrollIntoViewCalls.length;
  crewCards[0].click(); // Crew 1 (TKT-0001, switches from TKT-0003)
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeCrew1 + 1);
  assert.strictEqual(scrollIntoViewCalls[scrollIntoViewCalls.length - 1].detailHidden, true);
  await flush();
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeCrew1 + 2);
  assert.strictEqual(scrollIntoViewCalls[scrollIntoViewCalls.length - 1].detailHidden, false);
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0001");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  // Simulate being scrolled inside Detail view
  currentScrollY = 55;
  crewCards = walk(activeCrews).filter((n) => n.classList.contains("crew-slot-card"));
  const scrollsBeforeCrew2 = scrollIntoViewCalls.length;
  crewCards[1].click(); // Crew 2 (TKT-0002) while already in "detail"
  await flush();
  assert.strictEqual(scrollIntoViewCalls.length, scrollsBeforeCrew2 + 2);
  assert.strictEqual(scrollIntoViewCalls[scrollIntoViewCalls.length - 1].detailHidden, false);
  assert.strictEqual(panel.dataset.mobileView, "detail");
  assert.strictEqual(detailKeyChip.textContent, "TKT-0002");
  assert.strictEqual(getOrCreateById("boss-ticket-key").textContent, "TKT-0002");
  assert.strictEqual(dialogueError.classList.contains("hidden"), true);
  assert.strictEqual(backBtn.getListenerCount("click"), 1);
  // Back must restore 240 (NOT 55!)
  backBtn.click();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(scrollToCalls[scrollToCalls.length - 1].top, 240);

  // 9. Reduced motion preference switches scrollIntoView & scrollTo to behavior: "auto"
  reducedMotion = true;
  currentScrollY = 310;
  ticketList.children[1].click();
  await flush();
  assert.strictEqual(scrollIntoViewCalls[scrollIntoViewCalls.length - 1].opts.behavior, "auto");
  assert.strictEqual(scrollIntoViewCalls[scrollIntoViewCalls.length - 1].opts.block, "start");
  backBtn.click();
  assert.strictEqual(scrollToCalls[scrollToCalls.length - 1].top, 310);
  assert.strictEqual(scrollToCalls[scrollToCalls.length - 1].behavior, "auto");
  reducedMotion = false;

  // 10. Probe 5a: Deleted active ticket on refresh resets mobile "detail" -> "list"
  ticketList.children[1].click(); // TKT-0002
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  ticketsList = ticketsList.filter((t) => t.id !== 2);
  refreshBtn.click();
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(getOrCreateById("boss-ticket-key").textContent, "TKT-0001");

  // 11. Probe 5b: Empty ticket list on refresh resets mobile "detail" -> "list"
  ticketList.children[0].click(); // TKT-0001
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "detail");
  ticketsList = [];
  refreshBtn.click();
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(detailKeyChip.textContent, "—");

  // 12. Probe 5c: Ghost Crew card (not in tickets & ticket_id=null) stays in "list" with notice
  crewRuns = [
    {
      ticket_id: null, ticket_key: "TKT-9999", project: "other-proj", crew_id: "Crew 1",
      source: "cli", status: "running", pid: 999, current_stage: "DEV-C1",
      active_roles: ["dev"], started_at: "2026-12-10T01:15:00Z",
    },
  ];
  refreshBtn.click();
  await flush();
  const ghostCard = walk(activeCrews).find((n) => n.classList.contains("crew-slot-card"));
  assert.ok(ghostCard);
  ghostCard.click();
  await flush();
  assert.strictEqual(panel.dataset.mobileView, "list");
  assert.strictEqual(ticketsNotice.classList.contains("hidden"), false);
  assert.ok(ticketsNotice.textContent.includes("TKT-9999"));

  console.log(JSON.stringify({
    status: "ok",
    scrollIntoViewCount: scrollIntoViewCalls.length,
    scrollToCount: scrollToCalls.length,
  }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    result = _run_node_harness(js, harness_js)
    assert result["status"] == "ok"
    assert int(result["scrollIntoViewCount"]) >= 5
    assert int(result["scrollToCount"]) >= 5


def test_desktop_and_tablet_non_regression_and_breakpoint_boundary(tmp_path: Path) -> None:
    """AC-1, AC-4 & Probe 6: Desktop (1440px) & Tablet (768px) never trigger mobile drill-down."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

function runScenario({ width, useMatchMedia }) {
  const scrollIntoViewCalls = [];
  const scrollToCalls = [];

  function createElementMock(tagName, id = "") {
    const attrs = new Map();
    const classes = new Set();
    const listeners = new Map();
    const node = {
      nodeType: tagName === "#fragment" ? 11 : 1,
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
      _text: "",
      get textContent() {
        return this.children.length
          ? this.children.map((c) => c.textContent).join("")
          : this._text;
      },
      set textContent(v) { this._text = String(v ?? ""); this.children = []; },
      get className() { return Array.from(classes).join(" "); },
      set className(v) {
        classes.clear();
        String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
      },
      classList: {
        add(...cs) { cs.forEach((c) => classes.add(c)); },
        remove(...cs) { cs.forEach((c) => classes.delete(c)); },
        toggle(c, force) {
          if (force === undefined) {
            if (classes.has(c)) { classes.delete(c); return false; }
            classes.add(c);
            return true;
          }
          if (force) classes.add(c); else classes.delete(c);
          return Boolean(force);
        },
        contains(c) { return classes.has(c); },
      },
      appendChild(child) {
        if (child && child.nodeType === 11) {
          const kids = child.children.splice(0);
          for (const kid of kids) {
            node.appendChild(kid);
          }
          return child;
        }
        node.children.push(child);
        return child;
      },
      removeChild(child) {
        const i = node.children.indexOf(child);
        if (i >= 0) node.children.splice(i, 1);
        return child;
      },
      get firstChild() { return node.children[0] || null; },
      setAttribute(k, v) {
        attrs.set(k, String(v));
        if (k.startsWith("data-")) {
          const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          node.dataset[camel] = String(v);
        }
      },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      removeAttribute(k) { attrs.delete(k); },
      hasAttribute(k) { return attrs.has(k); },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      click() {
        for (const fn of listeners.get("click") || []) {
          fn({ type: "click", target: node, preventDefault() {} });
        }
      },
      scrollIntoView(opts) { scrollIntoViewCalls.push({ id: node.id, opts }); },
      closest() { return null; },
      getBoundingClientRect() {
        return { top: 0, left: 0, bottom: 40, right: 200, width: 200, height: 40 };
      },
    };
    return node;
  }

  const byId = new Map();
  const getOrCreate = (id) => {
    if (!byId.has(id)) byId.set(id, createElementMock("div", id));
    return byId.get(id);
  };
  getOrCreate("boss-tickets-panel").setAttribute("data-mobile-view", "list");
  getOrCreate("nostromo-tooltip").classList.add("hidden");
  const tabButtons = ["overview", "boss", "dev", "qa", "ui-grader"].map((t) => {
    const b = getOrCreate(`tab-${t}`);
    b.dataset.tab = t;
    return b;
  });

  const tickets = [
    {
      id: 1, ticket_key: "TKT-0001", project: "nostromo-hq",
      type: "feature", status: "open", title: "Alpha",
    },
    {
      id: 2, ticket_key: "TKT-0002", project: "nostromo-hq",
      type: "bug", status: "in_progress", title: "Beta",
    },
  ];
  const winObj = {
    innerWidth: width,
    innerHeight: 900,
    scrollY: 150,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    scrollTo(opts) { scrollToCalls.push(opts); },
    setInterval() { return 1; },
    clearInterval() {},
    addEventListener() {},
  };
  if (useMatchMedia) {
    winObj.matchMedia = (q) => ({ matches: q.includes("max-width: 767px") ? width <= 767 : false });
  }

  const sandbox = {
    window: winObj,
    document: {
      activeElement: null,
      body: createElementMock("body"),
      getElementById: getOrCreate,
      querySelector() { return createElementMock("section"); },
      querySelectorAll(sel) { return sel === ".tab-btn[data-tab]" ? tabButtons : []; },
      createElement: (tag) => createElementMock(tag),
      createDocumentFragment: () => createElementMock("#fragment"),
      createTextNode: (text) => ({ nodeType: 3, textContent: String(text) }),
      addEventListener() {},
    },
    fetch: async (url) => {
      const u = String(url);
      if (u.startsWith("/api/dashboard")) {
        return {
          ok: true, status: 200,
          async json() {
            return {
              generated_at: "2026-12-10T01:10:00Z",
              metrics: { status: "ok", error: null, cpu: {}, memory: {}, disk: {}, load_avg: {} },
              workspaces: { status: "ok", error: null, projects: [] },
              telemetry: {
                status: "ok", error: null, summary: {}, runs: [],
                projects: [], roles: [], statuses: [],
              },
              workloads: {
                status: "ok", error: null, user: "agent",
                counts: { pytest: 0, chromium: 0, podman: 0 }, processes: [],
              },
              agents: { status: "ok", error: null, roles: {} },
              crew: {
                status: "ok", error: null, max_concurrent_crews: 2,
                active_projects: ["nostromo-hq"],
                runs: [{
                  ticket_id: 2, ticket_key: "TKT-0002", project: "nostromo-hq", crew_id: "Crew 1",
                  source: "boss_ui", status: "running", pid: 401, current_stage: "DEV-C1",
                  active_roles: ["dev"], started_at: "2026-12-10T01:00:00Z",
                }],
              },
              tickets: {
                status: "ok", error: null, total: 2,
                by_status: { open: 1, in_progress: 1 }, tickets,
              },
              git_commit: "abc1234",
              host_uptime_seconds: 1200,
            };
          },
        };
      }
      const m = u.match(/^\/api\/tickets\/(\d+)$/);
      const found = tickets.find((t) => String(t.id) === m[1]);
      return {
        ok: true,
        status: 200,
        async json() { return { ...found, description: "Desc", context: [] }; },
      };
    },
    URLSearchParams,
    console,
    setTimeout,
    clearTimeout,
  };

  return (async () => {
    vm.runInNewContext(js, sandbox, { filename: "app.js" });
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setTimeout(r, 0));
    const list = getOrCreate("boss-ticket-list");
    list.children[1].click();
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setTimeout(r, 0));
    return {
      mobileView: getOrCreate("boss-tickets-panel").dataset.mobileView,
      ticketKey: getOrCreate("boss-ticket-key").textContent,
      dialogueErrorHidden: getOrCreate("boss-dialogue-error").classList.contains("hidden"),
      scrollIntoViewCount: scrollIntoViewCalls.length,
      scrollToCount: scrollToCalls.length,
    };
  })();
}

(async () => {
  const desktop1440 = await runScenario({ width: 1440, useMatchMedia: true });
  assert.strictEqual(desktop1440.mobileView, "list");
  assert.strictEqual(desktop1440.ticketKey, "TKT-0002");
  assert.strictEqual(desktop1440.dialogueErrorHidden, true);
  assert.strictEqual(desktop1440.scrollIntoViewCount, 0);
  assert.strictEqual(desktop1440.scrollToCount, 0);

  const tablet768 = await runScenario({ width: 768, useMatchMedia: true });
  assert.strictEqual(tablet768.mobileView, "list");
  assert.strictEqual(tablet768.ticketKey, "TKT-0002");
  assert.strictEqual(tablet768.dialogueErrorHidden, true);
  assert.strictEqual(tablet768.scrollIntoViewCount, 0);

  const fallback768 = await runScenario({ width: 768, useMatchMedia: false });
  assert.strictEqual(fallback768.mobileView, "list");
  assert.strictEqual(fallback768.dialogueErrorHidden, true);
  assert.strictEqual(fallback768.scrollIntoViewCount, 0);

  const fallback767 = await runScenario({ width: 767, useMatchMedia: false });
  assert.strictEqual(fallback767.mobileView, "detail");
  assert.strictEqual(fallback767.ticketKey, "TKT-0002");
  assert.strictEqual(fallback767.dialogueErrorHidden, true);
  // Ticket switch triggers pre-fetch scroll + post-render scroll after detail unhides (UI-001).
  assert.strictEqual(fallback767.scrollIntoViewCount, 2);

  console.log(JSON.stringify({ status: "ok", desktop1440, tablet768, fallback768, fallback767 }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    result = _run_node_harness(js, harness_js)
    assert result["status"] == "ok"
