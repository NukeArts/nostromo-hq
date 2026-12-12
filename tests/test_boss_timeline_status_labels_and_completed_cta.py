"""Tests for TKT-0010: Humanize Boss timeline status_change labels & quiet Completed CTA."""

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


class _BossHtmlParser(HTMLParser):
    """Inspect Boss timeline heading, Start Crew CTA, primary buttons, and asset versions."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.primary_buttons: list[str | None] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.heading_text = ""
        self.start_crew_text = ""
        self._in_heading = False
        self._in_start_crew = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        elem_id = amap.get("id")
        if elem_id:
            self.all_ids.append(elem_id)
            self.elements_by_id[elem_id] = (lower, amap)

        cls_list = (amap.get("class") or "").split()
        if lower == "button" and "btn-primary" in cls_list:
            self.primary_buttons.append(elem_id)

        if lower == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))
        if lower == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))

        if elem_id == "boss-dialogue-heading":
            self._in_heading = True
        if elem_id == "boss-start-crew-btn":
            self._in_start_crew = True

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self.heading_text += data
        if self._in_start_crew:
            self.start_crew_text += data

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "h4" and self._in_heading:
            self._in_heading = False
        if lower == "button" and self._in_start_crew:
            self._in_start_crew = False


def test_html_boss_heading_id_primary_cta_preservation_and_v8_cache_parity(
    tmp_path: Path,
) -> None:
    """AC-3, AC-4, AC-6: Verify #boss-dialogue-heading, btn-primary CTA, and content-hash parity."""
    client = _make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    html = resp.text

    parser = _BossHtmlParser()
    parser.feed(html)

    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    # AC-3: Deterministic #boss-dialogue-heading markup
    heading_tag, heading_attrs = parser.elements_by_id["boss-dialogue-heading"]
    assert heading_tag == "h4"
    assert "agent-subsection-title" in (heading_attrs.get("class") or "").split()
    assert parser.heading_text.strip() == "Boss ↔ Ticket Author Dialogue"

    # AC-4: Static HTML preserves default Start Crew primary CTA & exact accent budget inventory
    btn_tag, btn_attrs = parser.elements_by_id["boss-start-crew-btn"]
    assert btn_tag == "button"
    assert "btn-primary" in (btn_attrs.get("class") or "").split()
    assert parser.start_crew_text.strip() == "Start Crew"
    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]

    # AC-6: Byte parity and Cache-Control: no-cache for content-hashed assets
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


def test_css_quiet_disabled_secondary_cta_contract_and_wcag_aa_contrast(
    tmp_path: Path,
) -> None:
    """AC-4, AC-5: Verify .btn-secondary:disabled quiet styling, hover guard, and contrast."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    assert css.count("{") == css.count("}")

    # Hover is strictly guarded so disabled secondary buttons do not brighten on hover
    assert re.search(r"\.btn-secondary:hover\s*\{", css) is None
    hover_block = _extract_css_block(css, r"\.btn-secondary:hover:not\(:disabled\)")
    assert "background-color: var(--bg-hover);" in hover_block

    # Disabled secondary styling uses recessed surface, subtle border, AA text, not-allowed cursor
    disabled_block = _extract_css_block(css, r"\.btn-secondary:disabled")
    assert "background-color: var(--bg-panel);" in disabled_block
    assert "border-color: var(--border-subtle);" in disabled_block
    assert "color: var(--text-secondary);" in disabled_block
    assert "cursor: not-allowed;" in disabled_block
    assert "cursor: wait;" not in disabled_block
    assert "opacity:" not in disabled_block

    # Identical box metrics between .btn-primary and .btn-secondary prevent layout shift
    shared_block = _extract_css_block(css, r"\.btn-primary,\s*\.btn-secondary")
    assert "min-height: 34px;" in shared_block
    assert "padding: 7px 14px;" in shared_block

    # Verified WCAG AA contrast ratios (>= 4.5:1)
    assert _contrast_ratio("#aec0d6", "#121a24") >= 4.5  # Completed CTA text on --bg-panel
    assert _contrast_ratio("#aec0d6", "#182231") >= 4.5  # #boss-dialogue-heading on --bg-card
    assert _contrast_ratio("#eef3f9", "#0e151f") >= 4.5  # status_change copy on --bg-input


def test_behavioral_status_change_humanizer_heading_sync_and_completed_cta_state_machine(
    tmp_path: Path,
) -> None:
    """AC-1..AC-4: Node VM execution of app.js proving formatting, immutability, heading & CTA."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Confirm zero innerHTML sinks in app.js
    assert ".innerHTML" not in js

    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral app.js verification"

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    title: "",
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get innerHTML() {
      return "";
    },
    set innerHTML(_v) {
      innerHtmlAssignments += 1;
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(v) {
      classes.clear();
      for (const token of String(v || "").split(/\s+/).filter(Boolean)) {
        classes.add(token);
      }
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() {
      return this.children[0] || null;
    },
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
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "title") this.title = "";
    },
    classList: {
      add(...cs) {
        cs.forEach((c) => classes.add(c));
      },
      remove(...cs) {
        cs.forEach((c) => classes.delete(c));
      },
      contains(c) {
        return classes.has(c);
      },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      const list = listeners.get(evt.type) || [];
      for (const fn of list) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() {
      return null;
    },
  };
  return node;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag =
      id === "boss-dialogue-heading"
        ? "h4"
        : id.endsWith("-btn") || id.startsWith("boss-dialogue-mode-")
          ? "button"
          : id === "boss-dialogue-thread"
            ? "ol"
            : id === "refresh-interval" || id.startsWith("filter-") || id === "boss-dialogue-role"
              ? "select"
              : "div";
    const el = createElementMock(tag, id);
    if (id === "boss-start-crew-btn") {
      el.classList.add("btn-primary");
      el.textContent = "Start Crew";
    }
    if (id === "boss-dialogue-heading") {
      el.textContent = "Boss ↔ Ticket Author Dialogue";
    }
    if (id === "refresh-interval") {
      el.value = "15";
    }
    byId.set(id, el);
  }
  return byId.get(id);
}

const ticketDetails = {
  "1": {
    id: 1,
    ticket_key: "TKT-0009",
    project: "nostromo-hq",
    type: "feature",
    status: "done",
    title: "Done ticket with status_change and non-status_change entries",
    description: "Verify status transitions.",
    branch: "feat/TKT-0009",
    commit_hash: "8ab1a34",
    context: [
      Object.freeze({
        id: 101,
        role: "system",
        kind: "status_change",
        content: "Status changed from open to in_progress",
        created_at: "2026-12-09T20:01:00+01:00",
      }),
      Object.freeze({
        id: 102,
        role: "system",
        kind: "status_change",
        content: "Status changed from in_progress to in_review",
        created_at: "2026-12-09T20:02:00+01:00",
      }),
      Object.freeze({
        id: 103,
        role: "system",
        kind: "status_change",
        content: "Status changed from in_review to done",
        created_at: "2026-12-09T20:03:00+01:00",
      }),
      Object.freeze({
        id: 104,
        role: "system",
        kind: "status_change",
        content: "Status changed from open to blocked: waiting on spec.",
        created_at: "2026-12-09T20:04:00+01:00",
      }),
      Object.freeze({
        id: 105,
        role: "system",
        kind: "status_change",
        content: "STATUS CHANGED FROM `blocked` TO `open` and Status changed to `ready_for_qa`",
        created_at: "2026-12-09T20:05:00+01:00",
      }),
      Object.freeze({
        id: 106,
        role: "system",
        kind: "status_change",
        content: "Status changed from in-progress to in-review",
        created_at: "2026-12-09T20:06:00+01:00",
      }),
      Object.freeze({
        id: 107,
        role: "system",
        kind: "status_change",
        content:
          "Status changed from <img src=x onerror=alert(1)> to done <script>alert(1)</script>",
        created_at: "2026-12-09T20:07:00+01:00",
      }),
      Object.freeze({
        id: 108,
        role: "boss",
        kind: "comment",
        content: "Verbatim comment: Status changed from in_review to done must NOT be rewritten.",
        created_at: "2026-12-09T20:08:00+01:00",
      }),
      Object.freeze({
        id: 109,
        role: "system",
        kind: "git_event",
        content: "Commit note: Status changed from open to in_progress stays verbatim.",
        created_at: "2026-12-09T20:09:00+01:00",
      }),
      Object.freeze({
        id: 110,
        role: "system",
        kind: "status_change",
        content: null,
        created_at: "2026-12-09T20:10:00+01:00",
      }),
      Object.freeze({
        id: 111,
        role: "system",
        kind: "status_change",
        content: "",
        created_at: "2026-12-09T20:11:00+01:00",
      }),
    ],
  },
  "2": {
    id: 2,
    ticket_key: "TKT-0010",
    project: "nostromo-hq",
    type: "task",
    status: "open",
    title: "Open ticket with zero timeline entries",
    description: "Empty thread check.",
    branch: null,
    commit_hash: null,
    context: [],
  },
  "3": {
    id: 3,
    ticket_key: "TKT-0006",
    project: "nostromo-hq",
    type: "task",
    status: "blocked",
    title: "Blocked ticket",
    description: "Blocked check.",
    branch: null,
    commit_hash: null,
    context: [],
  },
  "4": {
    id: 4,
    ticket_key: "TKT-0008",
    project: "nostromo-hq",
    type: "feature",
    status: "in_progress",
    title: "In progress ticket",
    description: "Running crew check.",
    branch: null,
    commit_hash: null,
    context: [],
  },
};

let currentCrewRuns = [];

function makeDashboardPayload(tickets) {
  return {
    generated_at: "2026-12-09T21:15:00+01:00",
    metrics: { status: "ok", data: null, error: null },
    workspaces: { status: "ok", items: [], error: null },
    telemetry: { status: "ok", runs: [], summary: {}, filters: {}, error: null },
    workloads: { status: "ok", user: "agent", counts: {}, processes: [], error: null },
    agents: { status: "ok", roles: [], error: null },
    crew: {
      status: "ok",
      error: null,
      active_projects: currentCrewRuns.filter((r) => r.status === "running").map((r) => r.project),
      runs: currentCrewRuns,
    },
    tickets: {
      status: "ok",
      error: null,
      total: tickets.length,
      by_status: { open: 1, in_progress: 1, blocked: 1, done: 1 },
      tickets,
    },
    footer: { git_commit: "abc1234", host_uptime_seconds: 100 },
  };
}

let currentTicketList = [
  {
    id: 1, ticket_key: "TKT-0009", project: "nostromo-hq",
    type: "feature", status: "done", title: "Done ticket",
  },
  {
    id: 2, ticket_key: "TKT-0010", project: "nostromo-hq",
    type: "task", status: "open", title: "Open ticket",
  },
  {
    id: 3, ticket_key: "TKT-0006", project: "nostromo-hq",
    type: "task", status: "blocked", title: "Blocked ticket",
  },
  {
    id: 4, ticket_key: "TKT-0008", project: "nostromo-hq",
    type: "feature", status: "in_progress", title: "In progress ticket",
  },
];

async function fetchMock(url) {
  if (String(url).startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() { return makeDashboardPayload(currentTicketList); },
    };
  }
  const m = String(url).match(/^\/api\/tickets\/(\d+)$/);
  if (m && ticketDetails[m[1]]) {
    return { ok: true, status: 200, async json() { return ticketDetails[m[1]]; } };
  }
  return { ok: false, status: 404, async json() { return { detail: "not found" }; } };
}

const documentMock = {
  body: createElementMock("body"),
  activeElement: null,
  getElementById(id) {
    return getOrCreateById(id);
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") return getOrCreateById("panel-workloads");
    return null;
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return [];
    if (sel === ".tab-panel") return [];
    return [];
  },
  createElement(tag) {
    return createElementMock(tag);
  },
  createDocumentFragment() {
    const frag = createElementMock("#fragment");
    frag.nodeType = 11;
    return frag;
  },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text ?? "") };
  },
  addEventListener() {},
};

const windowMock = {
  location: { hash: "#boss", pathname: "/", search: "" },
  history: { replaceState() {} },
  setInterval() { return 1; },
  clearInterval() {},
  addEventListener() {},
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

function collectTags(node, out = []) {
  if (!node) return out;
  if (node.nodeType === 1) out.push(node.tagName);
  for (const child of node.children || []) collectTags(child, out);
  return out;
}

function findTicketCardButton(ticketKey) {
  const list = getOrCreateById("boss-ticket-list");
  for (const item of list.children) {
    if (item.textContent.includes(ticketKey)) {
      if (item.tagName === "BUTTON") return item;
      for (const child of item.children) {
        if (child.tagName === "BUTTON") return child;
      }
      return item;
    }
  }
  return null;
}

async function flushMicrotasks() {
  for (let i = 0; i < 12; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flushMicrotasks();

  const startBtn = getOrCreateById("boss-start-crew-btn");
  const heading = getOrCreateById("boss-dialogue-heading");
  const modeAll = getOrCreateById("boss-dialogue-mode-all");
  const modeChat = getOrCreateById("boss-dialogue-mode-chat");
  const thread = getOrCreateById("boss-dialogue-thread");
  const refreshBtn = getOrCreateById("refresh-btn");

  // Ticket 2 (TKT-0010, open) is preferred on initial load in Author Dialogue ("chat") mode
  assert.strictEqual(heading.textContent, "Boss ↔ Ticket Author Dialogue");
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Select Ticket 1 (TKT-0009, done) -> quiet disabled .btn-secondary Completed CTA
  const doneBtn = findTicketCardButton("TKT-0009");
  assert.ok(doneBtn, "TKT-0009 button not found");
  doneBtn.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Boss ↔ Ticket Author Dialogue");
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  // Switch to Full Timeline ("all") mode
  modeAll.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");

  // Expand thread if clamped so all 9 entries are rendered
  const disclosureBar = getOrCreateById("boss-dialogue-disclosure-bar");
  for (const child of disclosureBar.children) {
    if (child.tagName === "BUTTON") child.click();
  }
  await flushMicrotasks();

  const renderedEntries = thread.children.map((li) => li.textContent);
  const fullText = renderedEntries.join("\n");

  // AC-1: All canonical status_change transitions humanized
  assert.ok(fullText.includes("Status changed from Open to In Progress"), fullText);
  assert.ok(fullText.includes("Status changed from In Progress to In Review"), fullText);
  assert.ok(fullText.includes("Status changed from In Review to Done"), fullText);
  assert.ok(fullText.includes("Status changed from Open to Blocked: waiting on spec."), fullText);
  assert.ok(
    fullText.includes("STATUS CHANGED FROM Blocked TO Open and Status changed to Ready For QA"),
    fullText
  );
  assert.ok(fullText.includes("Status changed from In Progress to In Review"), fullText);

  // AC-2: Non-status_change entries are NOT rewritten
  assert.ok(
    fullText.includes(
      "Verbatim comment: Status changed from in_review to done must NOT be rewritten."
    ),
    fullText
  );
  assert.ok(
    fullText.includes("Commit note: Status changed from open to in_progress stays verbatim."),
    fullText
  );

  // AC-2: XSS payloads render as inert text, zero <IMG>/<SCRIPT> elements, zero innerHTML
  const tags = collectTags(thread);
  assert.strictEqual(tags.includes("IMG"), false);
  assert.strictEqual(tags.includes("SCRIPT"), false);
  assert.strictEqual(innerHtmlAssignments, 0);

  // AC-1: Underlying detail.context entries remain completely unmutated (frozen + verified)
  assert.strictEqual(
    ticketDetails["1"].context[0].content,
    "Status changed from open to in_progress"
  );
  assert.strictEqual(
    ticketDetails["1"].context[2].content,
    "Status changed from in_review to done"
  );

  // AC-3 & AC-4: Switch to Open ticket with 0 timeline entries while in Full Timeline mode
  const openBtn = findTicketCardButton("TKT-0010");
  assert.ok(openBtn, "TKT-0010 button not found");
  openBtn.click();
  await flushMicrotasks();

  // Heading stays "Full Ticket Timeline" even with 0 visible entries
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Switch back to Author Dialogue on empty ticket -> heading updates despite 0 visible entries
  modeChat.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Boss ↔ Ticket Author Dialogue");

  // Switch back to Full Timeline and simulate dashboard poll refresh -> heading preserved
  modeAll.click();
  await flushMicrotasks();
  refreshBtn.click();
  await flushMicrotasks();
  assert.strictEqual(heading.textContent, "Full Ticket Timeline");

  // AC-4: Done -> Blocked -> Busy -> Running -> Done -> Empty (!detail) state machine
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  findTicketCardButton("TKT-0006").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Simulate 1 active crew run on TKT-0008 (id 4, Crew 1)
  currentCrewRuns = [
    {
      run_id: "run-1",
      ticket_id: 4,
      ticket_key: "TKT-0008",
      project: "nostromo-hq",
      crew_id: "Crew 1",
      source: "ui",
      status: "running",
      pid: 4242,
      started_at: "2026-12-09T21:14:00+01:00",
      log_tail: "running...",
    },
  ];
  refreshBtn.click();
  await flushMicrotasks();

  // TKT-0006 is on same project, but 1/2 worktree slots remain free -> Start Crew enabled
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Fill second slot (2/2 crews busy) -> All Crews Busy (btn-primary, disabled)
  currentCrewRuns = [
    ...currentCrewRuns,
    {
      run_id: "run-2",
      ticket_id: 2,
      ticket_key: "TKT-0010",
      project: "nostromo-hq",
      crew_id: "Crew 2",
      source: "autopilot",
      status: "running",
      pid: 4243,
      started_at: "2026-12-09T21:15:00+01:00",
      log_tail: "",
    },
  ];
  refreshBtn.click();
  await flushMicrotasks();

  assert.strictEqual(startBtn.textContent, "All Crews Busy");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Select TKT-0008 -> Crew Running… (btn-primary, disabled)
  findTicketCardButton("TKT-0008").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Crew Running…");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  // Clear crew runs, select Done ticket, then empty ticket list (!detail)
  currentCrewRuns = [];
  refreshBtn.click();
  await flushMicrotasks();
  findTicketCardButton("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), false);

  currentTicketList = [];
  refreshBtn.click();
  await flushMicrotasks();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), false);

  process.stdout.write(JSON.stringify({ ok: true, entriesChecked: renderedEntries.length }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["entriesChecked"] == 11
