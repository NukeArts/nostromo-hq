"""Deterministic static, CSS, and Node DOM tests for TKT-0033 (Boss Tickets Summary Header)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
INDEX_HTML_PATH = materialized_index_html_path()
APP_JS_PATH = materialized_app_js_path()
STYLES_CSS_PATH = materialized_styles_css_path()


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

    def _linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    lum_fg = _relative_luminance(fg_hex)
    lum_bg = _relative_luminance(bg_hex)
    lighter, darker = max(lum_fg, lum_bg), min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


class _TitleAttrScanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements_with_title: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name.lower() == "title":
                self.elements_with_title.append((tag, value or ""))


def _extract_js_function_body(js_source: str, func_name: str) -> str:
    match = re.search(
        rf"(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
        js_source,
    )
    assert match is not None, f"Could not locate JS function {func_name}"
    start = match.end() - 1
    depth = 0
    for idx in range(start, len(js_source)):
        ch = js_source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js_source[match.start() : idx + 1]
    raise AssertionError(f"Unbalanced braces while parsing {func_name}")


def _assert_summary_invariants(summary_text: str) -> tuple[int, list[tuple[int, str]]]:
    """Parse #boss-tickets-summary and verify AC-2 invariants programmatically."""
    assert "_" not in summary_text, f"Raw underscore / snake_case leaked: {summary_text!r}"
    assert "undefined" not in summary_text.lower(), f"Leaked undefined: {summary_text!r}"
    assert "nan" not in summary_text.lower(), f"Leaked NaN: {summary_text!r}"

    parts = summary_text.split(" · ")
    assert len(parts) >= 3, f"Expected lead + open + done segments, got: {summary_text!r}"

    lead_match = re.fullmatch(r"(\d+) (ticket|tickets)", parts[0])
    assert lead_match is not None, f"Invalid lead segment: {parts[0]!r}"
    total = int(lead_match.group(1))
    unit = lead_match.group(2)
    assert unit == ("ticket" if total == 1 else "tickets"), (
        f"Singular/plural mismatch for total={total}: {parts[0]!r}"
    )

    buckets: list[tuple[int, str]] = []
    for segment in parts[1:]:
        bucket_match = re.fullmatch(r"(\d+) (.+)", segment)
        assert bucket_match is not None, f"Invalid bucket segment: {segment!r}"
        buckets.append((int(bucket_match.group(1)), bucket_match.group(2)))

    assert buckets[0][1] == "open", f"First bucket must be 'open': {summary_text!r}"
    assert buckets[-1][1] == "done", f"Last bucket must be 'done': {summary_text!r}"

    for count, label in buckets[1:-1]:
        assert count > 0, f"Middle bucket must never show 0: {count} {label!r} in {summary_text!r}"

    bucket_sum = sum(count for count, _ in buckets)
    assert bucket_sum == total, (
        f"Accounting invariant violated: sum({buckets}) == {bucket_sum} != {total} "
        f"in {summary_text!r}"
    )
    return total, buckets


def test_static_assets_cache_busting_parity_and_no_native_title(tmp_path: Path) -> None:
    """Verify content-hash cache-busting, Cache-Control: no-cache, parity, and tooltip hygiene."""
    client = _make_client(tmp_path)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "no-cache" in root_resp.headers.get("cache-control", "").lower()

    html = root_resp.text
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None, (
        "index.html must serve cache-busted /static/styles.css?v=<sha256[:8]>"
    )
    assert js_match is not None, "index.html must serve cache-busted /static/app.js?v=<sha256[:8]>"

    for asset_path, version in [
        ("/static/styles.css", css_match.group(1)),
        ("/static/app.js", js_match.group(1)),
    ]:
        versioned = client.get(f"{asset_path}?v={version}")
        unversioned = client.get(asset_path)
        assert versioned.status_code == 200
        assert unversioned.status_code == 200
        assert "no-cache" in versioned.headers.get("cache-control", "").lower()
        assert "no-cache" in unversioned.headers.get("cache-control", "").lower()
        assert versioned.content == unversioned.content
        assert version == hashlib.sha256(unversioned.content).hexdigest()[:8]

    scanner = _TitleAttrScanner()
    scanner.feed(html)
    assert scanner.elements_with_title == [], (
        f"Native title attributes forbidden by design system: {scanner.elements_with_title}"
    )


def test_app_js_single_formatter_contract_and_no_inline_templates() -> None:
    """Verify AC-1: single pure formatter wired across all 3 update sites with null guards."""
    js_source = APP_JS_PATH.read_text(encoding="utf-8")

    # Zero remaining legacy hardcoded templates anywhere in app.js.
    assert "in_progress || 0} in progress · ${byStatus.done || 0} done" not in js_source
    assert "bossTicketsSummary.innerHTML" not in js_source

    formatter_body = _extract_js_function_body(js_source, "formatBossTicketsSummary")
    assert "recomputeTicketsByStatus" in formatter_body
    assert "other" in formatter_body

    for fn_name in (
        "applyUpdatedTicketToOverview",
        "refreshTicketsOverviewOnly",
        "renderBossTicketsOverview",
    ):
        body = _extract_js_function_body(js_source, fn_name)
        assert "if (els.bossTicketsSummary)" in body, f"{fn_name} missing null guard"
        assert "formatBossTicketsSummary(" in body, f"{fn_name} must call formatBossTicketsSummary"
        assert "els.bossTicketsSummary.textContent" in body
        assert "innerHTML" not in body


def test_css_and_html_header_contract_and_wcag_contrast() -> None:
    """Verify DES-2/DES-3/DES-4/DES-5 CSS rules, single header badge, and WCAG AA contrast."""
    css_source = STYLES_CSS_PATH.read_text(encoding="utf-8")
    html_source = INDEX_HTML_PATH.read_text(encoding="utf-8")

    # Panel header HTML structure: strictly 1 badge and plain span summary.
    header_match = re.search(
        r'<section[^>]*id="boss-tickets-panel"[^>]*>.*?'
        r'<div class="panel-header">(.*?)</div>\s*<div id="boss-tickets-notice"',
        html_source,
        re.DOTALL,
    )
    assert header_match is not None
    header_html = header_match.group(1)
    assert 'id="boss-tickets-summary"' in header_html
    assert len(re.findall(r'class="[^"]*\bbadge\b', header_html)) == 1

    # Tabular numerals & wrapping on #boss-tickets-summary.
    summary_rule = re.search(r"#boss-tickets-summary\s*\{([^}]*)\}", css_source)
    assert summary_rule is not None
    assert "font-variant-numeric: tabular-nums" in summary_rule.group(1)
    assert "line-height: 1.45" in summary_rule.group(1)
    assert "overflow-wrap: break-word" in summary_rule.group(1)

    # Mobile 2-row header grid scoped with :not([data-mobile-view="detail"]).
    mobile_block_match = re.search(
        r"@media\s*\(max-width:\s*767px\)\s*\{(.*?)\n\}\s*\n\s*@media\s*\(max-width:\s*720px\)",
        css_source,
        re.DOTALL,
    )
    assert mobile_block_match is not None
    mobile_css = mobile_block_match.group(1)
    assert '#boss-tickets-panel:not([data-mobile-view="detail"]) > .panel-header' in mobile_css
    assert "display: grid;" in mobile_css
    assert "grid-template-columns: minmax(0, 1fr) auto;" in mobile_css
    assert (
        '#boss-tickets-panel:not([data-mobile-view="detail"]) > .panel-header > .panel-title-wrap'
        in mobile_css
    )
    assert "display: contents;" in mobile_css
    assert '#boss-tickets-panel[data-mobile-view="detail"] > .panel-header' in mobile_css

    # WCAG AA contrast on dark panel surface (--text-secondary on --bg-panel).
    panel_bg = re.search(r"--bg-panel:\s*(#[0-9a-fA-F]{6})", css_source)
    text_secondary = re.search(r"--text-secondary:\s*(#[0-9a-fA-F]{6})", css_source)
    assert panel_bg is not None and text_secondary is not None
    ratio = _contrast_ratio(text_secondary.group(1), panel_bg.group(1))
    assert ratio >= 4.5, f"Expected WCAG AA >= 4.5:1, got {ratio:.2f}:1"


def _run_node_harness(script_body: str) -> dict[str, Any]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    harness = r"""
const fs = require("fs");
const vm = require("vm");

class MockClassList {
  constructor(owner, initial = "") {
    this._owner = owner;
    this._set = new Set(initial.split(/\s+/).filter(Boolean));
  }
  add(...names) { for (const n of names) if (n) this._set.add(n); }
  remove(...names) { for (const n of names) this._set.delete(n); }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) { this._set.delete(name); return false; }
      this._set.add(name); return true;
    }
    if (force) this._set.add(name); else this._set.delete(name);
    return Boolean(force);
  }
  contains(name) { return this._set.has(name); }
  toString() { return Array.from(this._set).join(" "); }
}

class MockElement {
  constructor(tag, id = "", cls = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.classList = new MockClassList(this, cls);
    this.children = [];
    this.attrs = {};
    this.dataset = {};
    this.listeners = {};
    this.style = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
    this._textContent = "";
    this.textContentSetCount = 0;
    this.innerHTMLSetCount = 0;
  }
  get className() { return this.classList.toString(); }
  set className(val) { this.classList = new MockClassList(this, String(val || "")); }
  get textContent() { return this._textContent; }
  set textContent(val) {
    this._textContent = val === null || val === undefined ? "" : String(val);
    this.textContentSetCount += 1;
    this.children = [];
  }
  get innerHTML() { return this._textContent; }
  set innerHTML(val) {
    this.innerHTMLSetCount += 1;
    this._textContent = val === null || val === undefined ? "" : String(val);
    this.children = [];
  }
  appendChild(child) {
    if (child && child.tagName === "#FRAGMENT") {
      for (const c of child.children) this.children.push(c);
      child.children = [];
    } else if (child) {
      this.children.push(child);
    }
    return child;
  }
  replaceChildren(...nodes) {
    this.children = [];
    for (const n of nodes) this.appendChild(n);
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatch(type, evt = {}) {
    const fns = this.listeners[type] || [];
    for (const fn of fns) {
      fn({
        preventDefault() {},
        stopPropagation() {},
        currentTarget: this,
        target: this,
        ...evt,
      });
    }
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return null; }
  focus() {}
  scrollIntoView() {}
}

function createRuntime({
  omitSummaryEl = false,
  initialTicketsPayload,
  initialTicketDetails = {},
  patchHandler,
  ticketsFetchHandler,
} = {}) {
  const byId = Object.create(null);
  function register(id, tag = "div", cls = "") {
    if (omitSummaryEl && id === "boss-tickets-summary") return null;
    const node = new MockElement(tag, id, cls);
    byId[id] = node;
    return node;
  }

  [
    ["overall-health-badge", "span"],
    ["live-refresh-pill", "div"],
    ["live-refresh-toggle", "button"],
    ["live-refresh-dot", "span"],
    ["live-refresh-label", "span"],
    ["refresh-interval", "select"],
    ["refresh-btn", "button"],
    ["last-updated", "span"],
    ["global-error-banner", "div", "alert-banner hidden"],
    ["tab-status-overview", "span"],
    ["overview-active-crews", "section"],
    ["overview-active-crews-badge", "span"],
    ["overview-active-crews-notice", "div", "hidden"],
    ["overview-active-crews-summary", "span"],
    ["overview-active-crews-grid", "div"],
    ["boss-active-crews-summary", "span"],
    ["boss-active-crews-grid", "div"],
    ["panel-tab-overview", "section"],
    ["panel-tab-boss", "section"],
    ["panel-tab-ui-designer", "section"],
    ["panel-tab-dev", "section"],
    ["panel-tab-qa", "section"],
    ["panel-tab-ui-grader", "section"],
    ["boss-agent-core", "div"],
    ["tab-status-boss", "span"],
    ["tab-status-ui-designer", "span"],
    ["tab-status-dev", "span"],
    ["tab-status-qa", "span"],
    ["tab-status-ui-grader", "span"],
    ["boss-active-crews", "section"],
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
  ].forEach(([id, tag, cls]) => register(id, tag, cls));

  const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
    const b = register(`tab-${t}`, "button", "tab-btn");
    b.dataset.tab = t;
    return b;
  });

  let currentTicketsPayload = initialTicketsPayload;
  const ticketDetails = { ...initialTicketDetails };

  const documentMock = {
    activeElement: null,
    body: new MockElement("body"),
    documentElement: new MockElement("html"),
    getElementById(id) { return byId[id] || null; },
    querySelector() { return null; },
    querySelectorAll(sel) {
      if (sel === ".tab-btn[data-tab]") return tabButtons;
      return [];
    },
    createElement(tag) { return new MockElement(tag); },
    createDocumentFragment() { return new MockElement("#FRAGMENT"); },
    createTextNode(text) {
      const n = new MockElement("#TEXT");
      n.textContent = text;
      return n;
    },
    addEventListener() {},
  };

  async function fetchMock(url, opts = {}) {
    const path = String(url);
    const method = String(opts.method || "GET").toUpperCase();
    if (path.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            generated_at: "2026-12-10T06:45:00Z",
            git_commit: "abc1234",
            metrics: { status: "ok", source: "test" },
            workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
            telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
            workloads: { status: "ok", user: "agent", processes: [], containers: [] },
            agents: { status: "ok", agents: [] },
            tickets: currentTicketsPayload,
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
      if (ticketsFetchHandler) return ticketsFetchHandler();
      return { ok: true, status: 200, async json() { return currentTicketsPayload; } };
    }
    const statusMatch = /^\/api\/tickets\/(\d+)\/status$/.exec(path);
    if (statusMatch && method === "PATCH") {
      const id = statusMatch[1];
      const body = JSON.parse(opts.body || "{}");
      if (patchHandler) return patchHandler(id, body);
      const prev = ticketDetails[id];
      const updated = { ...prev, status: body.status, updated_at: "2026-12-10T06:46:00Z" };
      ticketDetails[id] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    const detailMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
    if (detailMatch && method === "GET") {
      const id = detailMatch[1];
      return { ok: true, status: 200, async json() { return ticketDetails[id] || null; } };
    }
    return { ok: true, status: 200, async json() { return {}; } };
  }

  const windowMock = {
    location: { hash: "#boss" },
    innerWidth: 1440,
    scrollY: 0,
    history: { replaceState() {} },
    localStorage: { getItem() { return null; }, setItem() {} },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout() { return 1; },
    clearTimeout() {},
    getSelection() { return { isCollapsed: true, toString() { return ""; } }; },
  };

  const sandbox = {
    window: windowMock,
    document: documentMock,
    fetch: fetchMock,
    localStorage: windowMock.localStorage,
    setInterval: windowMock.setInterval,
    clearInterval: windowMock.clearInterval,
    setTimeout: windowMock.setTimeout,
    clearTimeout: windowMock.clearTimeout,
    URLSearchParams,
    Intl,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    Map,
    Set,
    JSON,
    Promise,
    Error,
    console,
  };

  const appSrc = fs.readFileSync(APP_JS_PATH, "utf8");
  vm.runInNewContext(appSrc, sandbox, { filename: "app.js" });

  return {
    byId,
    setTicketsPayload(p) { currentTicketsPayload = p; },
    async flush() {
      for (let i = 0; i < 12; i += 1) {
        await Promise.resolve();
      }
    },
    async triggerRefresh() {
      byId["refresh-btn"].dispatch("click");
      await this.flush();
    },
  };
}
"""
    full_script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + harness
        + "\n(async () => {\n"
        + script_body
        + "\n})().catch((err) => { console.error(err); process.exit(1); });\n"
    )
    proc = subprocess.run(
        [node_bin, "-e", full_script],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_summary_exact_examples_and_exhaustive_32_status_matrix() -> None:
    """Verify AC-2 exact examples and full 2^5 = 32 zero/non-zero canonical status matrix."""
    result = _run_node_harness(
        r"""
const basePayload = {
  status: "ok",
  error: null,
  source: "test",
  total: 0,
  by_status: {},
  projects: [],
  tickets: [],
};
const rt = createRuntime({ initialTicketsPayload: basePayload });
await rt.flush();

async function evalPayload(ticketsPayload) {
  rt.setTicketsPayload(ticketsPayload);
  await rt.triggerRefresh();
  return {
    text: rt.byId["boss-tickets-summary"].textContent,
    innerHTMLSetCount: rt.byId["boss-tickets-summary"].innerHTMLSetCount,
    badge: rt.byId["boss-tickets-status-badge"].textContent,
  };
}

const exactCases = [
  {
    name: "screenshot_regression",
    payload: {
      status: "ok",
      total: 32,
      by_status: { open: 14, in_progress: 0, in_review: 2, blocked: 1, done: 15 },
      tickets: [],
    },
    expected: "32 tickets · 14 open · 2 in review · 1 blocked · 15 done",
  },
  {
    name: "all_five_active",
    payload: {
      status: "ok",
      total: 36,
      by_status: { open: 4, in_progress: 1, in_review: 2, blocked: 3, done: 26 },
      tickets: [],
    },
    expected: "36 tickets · 4 open · 1 in progress · 2 in review · 3 blocked · 26 done",
  },
  {
    name: "all_zeros",
    payload: {
      status: "ok",
      total: 0,
      by_status: { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      tickets: [],
    },
    expected: "0 tickets · 0 open · 0 done",
  },
  {
    name: "single_ticket_in_review",
    payload: {
      status: "ok",
      total: 1,
      by_status: { open: 0, in_progress: 0, in_review: 1, blocked: 0, done: 0 },
      tickets: [],
    },
    expected: "1 ticket · 0 open · 1 in review · 0 done",
  },
  {
    name: "active_in_progress_only",
    payload: {
      status: "ok",
      total: 5,
      by_status: { open: 2, in_progress: 1, in_review: 0, blocked: 0, done: 2 },
      tickets: [],
    },
    expected: "5 tickets · 2 open · 1 in progress · 2 done",
  },
  {
    name: "single_ticket_open",
    payload: {
      status: "ok",
      total: 1,
      by_status: { open: 1, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      tickets: [],
    },
    expected: "1 ticket · 1 open · 0 done",
  },
];

const exactResults = [];
for (const c of exactCases) {
  const res = await evalPayload(c.payload);
  exactResults.push({
    name: c.name,
    expected: c.expected,
    actual: res.text,
    innerHTMLSetCount: res.innerHTMLSetCount,
  });
}

// Exhaustive 2^5 = 32 combinations of (open, in_progress, in_review, blocked, done)
const matrixResults = [];
for (let mask = 0; mask < 32; mask += 1) {
  const open = (mask & 1) ? 3 : 0;
  const in_progress = (mask & 2) ? 2 : 0;
  const in_review = (mask & 4) ? 1 : 0;
  const blocked = (mask & 8) ? 4 : 0;
  const done = (mask & 16) ? 5 : 0;
  const total = open + in_progress + in_review + blocked + done;
  const res = await evalPayload({
    status: "ok",
    total,
    by_status: { open, in_progress, in_review, blocked, done },
    tickets: [],
  });
  matrixResults.push({
    mask,
    counts: { open, in_progress, in_review, blocked, done, total },
    text: res.text,
    innerHTMLSetCount: res.innerHTMLSetCount,
  });
}

// Steady-poll no-op DOM write check (CLS = 0)
const steadyPayload = {
  status: "ok",
  total: 32,
  by_status: { open: 14, in_progress: 0, in_review: 2, blocked: 1, done: 15 },
  tickets: [],
};
await evalPayload(steadyPayload);
const writesAfterFirst = rt.byId["boss-tickets-summary"].textContentSetCount;
await evalPayload(steadyPayload);
const writesAfterSecond = rt.byId["boss-tickets-summary"].textContentSetCount;

console.log(JSON.stringify({ exactResults, matrixResults, writesAfterFirst, writesAfterSecond }));
"""
    )

    for case in result["exactResults"]:
        assert case["actual"] == case["expected"], f"{case['name']} mismatch: {case}"
        assert case["innerHTMLSetCount"] == 0
        _assert_summary_invariants(case["actual"])

    assert len(result["matrixResults"]) == 32
    for row in result["matrixResults"]:
        counts = row["counts"]
        text = row["text"]
        assert row["innerHTMLSetCount"] == 0
        total, buckets = _assert_summary_invariants(text)
        assert total == counts["total"]
        labels = [label for _, label in buckets]
        assert ("in progress" in labels) == (counts["in_progress"] > 0)
        assert ("in review" in labels) == (counts["in_review"] > 0)
        assert ("blocked" in labels) == (counts["blocked"] > 0)

    # Steady-poll identical payload must not trigger redundant DOM textContent writes.
    assert result["writesAfterSecond"] == result["writesAfterFirst"]


def test_summary_malformed_adversarial_and_unknown_status_payloads() -> None:
    """Verify fallback, sanitization, drift reconciliation, proto-safety, and XSS safety."""
    result = _run_node_harness(
        r"""
const rt = createRuntime({
  initialTicketsPayload: { status: "ok", total: 0, by_status: {}, tickets: [] },
});
await rt.flush();

async function evalPayload(ticketsPayload) {
  rt.setTicketsPayload(ticketsPayload);
  await rt.triggerRefresh();
  return {
    text: rt.byId["boss-tickets-summary"].textContent,
    childrenCount: rt.byId["boss-tickets-summary"].children.length,
    innerHTMLSetCount: rt.byId["boss-tickets-summary"].innerHTMLSetCount,
    badge: rt.byId["boss-tickets-status-badge"].textContent,
  };
}

// 1. Missing / null by_status falls back to recomputeTicketsByStatus(tickets)
const fallbackNull = await evalPayload({
  status: "ok",
  by_status: null,
  tickets: [
    { id: 1, ticket_key: "TKT-0001", project: "p", title: "a", status: "in_review" },
    { id: 2, ticket_key: "TKT-0002", project: "p", title: "b", status: "blocked" },
    { id: 3, ticket_key: "TKT-0003", project: "p", title: "c", status: "done" },
  ],
});

// 2. status: "unavailable"
const unavailable = await evalPayload({
  status: "unavailable",
  error: "tickets service unreachable",
  total: 0,
  by_status: {},
  tickets: [],
});

// 3. Negative, NaN, Infinity, stringified, float, boolean bucket values
const sanitized = await evalPayload({
  status: "ok",
  total: 6,
  by_status: {
    open: "2",
    in_progress: -4,
    in_review: 1.9,
    blocked: NaN,
    done: "3.7",
    bogus_inf: Infinity,
    bogus_bool: true,
    bogus_str: "abc",
  },
  tickets: [],
});

// 4. Upstream total > sum(by_status) -> appends <unaccounted> other before done
const driftHigh = await evalPayload({
  status: "ok",
  total: 10,
  by_status: { open: 2, in_review: 1, done: 4 },
  tickets: [],
});

// 5. Upstream total < sum(by_status) -> derives total = sum(buckets)
const driftLow = await evalPayload({
  status: "ok",
  total: 2,
  by_status: { open: 2, in_review: 1, blocked: 1, done: 3 },
  tickets: [],
});

// 6. Unknown non-canonical statuses sorted deterministically before done, zero omitted
const unknownStatuses = await evalPayload({
  status: "ok",
  total: 6,
  by_status: {
    open: 1,
    zzz_wait: 1,
    needs_triage: 2,
    alpha_zero: 0,
    "beta-hold": 1,
    done: 1,
  },
  tickets: [],
});

// 7. Prototype-pollution own keys + inherited prototype keys ignored
const protoBase = { inherited_bucket: 99 };
const protoByStatus = Object.create(protoBase);
protoByStatus.open = 2;
protoByStatus.done = 1;
Object.defineProperty(protoByStatus, "__proto__", { value: 7, enumerable: true });
Object.defineProperty(protoByStatus, "constructor", { value: 5, enumerable: true });
Object.defineProperty(protoByStatus, "toString", { value: 4, enumerable: true });
Object.defineProperty(protoByStatus, "prototype", { value: 3, enumerable: true });
const protoSafe = await evalPayload({
  status: "ok",
  total: 3,
  by_status: protoByStatus,
  tickets: [],
});

// 8. XSS payload in unknown status key -> rendered safely via textContent, zero underscores
const xssSafe = await evalPayload({
  status: "ok",
  total: 2,
  by_status: {
    open: 1,
    "bad_key<img src=x onerror=alert(1)>": 1,
    done: 0,
  },
  tickets: [],
});

console.log(JSON.stringify({
  fallbackNull,
  unavailable,
  sanitized,
  driftHigh,
  driftLow,
  unknownStatuses,
  protoSafe,
  xssSafe,
}));
"""
    )

    assert result["fallbackNull"]["text"] == "3 tickets · 0 open · 1 in review · 1 blocked · 1 done"
    _assert_summary_invariants(result["fallbackNull"]["text"])

    assert result["unavailable"]["text"] == "0 tickets · 0 open · 0 done"
    assert result["unavailable"]["badge"] == "Unavailable"
    _assert_summary_invariants(result["unavailable"]["text"])

    assert result["sanitized"]["text"] == "6 tickets · 2 open · 1 in review · 3 done"
    _assert_summary_invariants(result["sanitized"]["text"])

    assert result["driftHigh"]["text"] == "10 tickets · 2 open · 1 in review · 3 other · 4 done"
    _assert_summary_invariants(result["driftHigh"]["text"])

    assert result["driftLow"]["text"] == "7 tickets · 2 open · 1 in review · 1 blocked · 3 done"
    _assert_summary_invariants(result["driftLow"]["text"])

    assert (
        result["unknownStatuses"]["text"]
        == "6 tickets · 1 open · 1 beta hold · 2 needs triage · 1 zzz wait · 1 done"
    )
    _assert_summary_invariants(result["unknownStatuses"]["text"])

    assert result["protoSafe"]["text"] == "3 tickets · 2 open · 1 done"
    _assert_summary_invariants(result["protoSafe"]["text"])

    assert (
        result["xssSafe"]["text"]
        == "2 tickets · 1 open · 1 bad key<img src=x onerror=alert(1)> · 0 done"
    )
    assert result["xssSafe"]["childrenCount"] == 0
    assert result["xssSafe"]["innerHTMLSetCount"] == 0
    _assert_summary_invariants(result["xssSafe"]["text"])


def test_all_three_update_paths_and_null_guard_safety() -> None:
    """Verify all three summary write paths and null-guard safety."""
    result = _run_node_harness(
        r"""
let resolvePendingOverviewSync = null;
let serverOverviewAfterSync = null;

const ticket1 = {
  id: 1,
  ticket_key: "TKT-0001",
  project: "nostromo-hq",
  type: "bug",
  title: "Sole blocked ticket",
  description: "Blocked ticket",
  status: "blocked",
  branch: "fix/tkt-1",
  commit_hash: null,
  created_at: "2026-12-10T01:00:00Z",
  updated_at: "2026-12-10T02:00:00Z",
  context: [],
};
const ticket2 = {
  id: 2,
  ticket_key: "TKT-0002",
  project: "nostromo-hq",
  type: "feature",
  title: "Sole done ticket",
  description: "Done ticket",
  status: "done",
  branch: "feat/tkt-2",
  commit_hash: "abc1234",
  created_at: "2026-12-10T01:05:00Z",
  updated_at: "2026-12-10T02:05:00Z",
  context: [],
};
const ticket3 = {
  id: 3,
  ticket_key: "TKT-0003",
  project: "nostromo-hq",
  type: "feature",
  title: "In review ticket",
  description: "In review",
  status: "in_review",
  branch: "feat/tkt-3",
  commit_hash: null,
  created_at: "2026-12-10T01:10:00Z",
  updated_at: "2026-12-10T02:10:00Z",
  context: [],
};

const initialTicketsPayload = {
  status: "ok",
  error: null,
  source: "test",
  total: 3,
  by_status: { open: 0, in_progress: 0, in_review: 1, blocked: 1, done: 1 },
  projects: ["nostromo-hq"],
  tickets: [
    { ...ticket1 },
    { ...ticket2 },
    { ...ticket3 },
  ],
};

const rt = createRuntime({
  initialTicketsPayload,
  initialTicketDetails: { 1: ticket1, 2: ticket2, 3: ticket3 },
  ticketsFetchHandler() {
    return new Promise((resolve) => {
      resolvePendingOverviewSync = () =>
        resolve({
          ok: true,
          status: 200,
          async json() {
            return serverOverviewAfterSync;
          },
        });
    });
  },
});

await rt.flush();

// Path 1: renderBossTicketsOverview on initial load
const afterInitialRender = rt.byId["boss-tickets-summary"].textContent;

// Path 2a: Reopen the sole blocked ticket (ticket 1 is auto-selected as first ticket since 0 open)
// Hold /api/tickets sync pending so we strictly inspect applyUpdatedTicketToOverview()
rt.byId["boss-reopen-ticket-btn"].dispatch("click");
await rt.flush();
const afterOptimisticReopenBlocked = rt.byId["boss-tickets-summary"].textContent;

// Path 3: Resolve background refreshTicketsOverviewOnly() with updated server counts
serverOverviewAfterSync = {
  status: "ok",
  error: null,
  source: "test",
  total: 4,
  by_status: { open: 1, in_progress: 1, in_review: 1, blocked: 0, done: 1 },
  projects: ["nostromo-hq"],
  tickets: [
    { ...ticket1, status: "open" },
    { ...ticket2 },
    { ...ticket3 },
    { ...ticket3, id: 4, ticket_key: "TKT-0004", status: "in_progress" },
  ],
};
resolvePendingOverviewSync();
await rt.flush();
const afterBackgroundOverviewSync = rt.byId["boss-tickets-summary"].textContent;

// Path 2b: Reopen sole done ticket -> must preserve "0 done" while incrementing open
const rtDone = createRuntime({
  initialTicketsPayload: {
    status: "ok",
    error: null,
    source: "test",
    total: 2,
    by_status: { open: 0, in_progress: 0, in_review: 1, blocked: 0, done: 1 },
    projects: ["nostromo-hq"],
    tickets: [{ ...ticket2 }, { ...ticket3 }],
  },
  initialTicketDetails: { 2: { ...ticket2 }, 3: { ...ticket3 } },
  ticketsFetchHandler() {
    return new Promise(() => {}); // keep pending to isolate optimistic update
  },
});
await rtDone.flush();
const beforeReopenDone = rtDone.byId["boss-tickets-summary"].textContent;
rtDone.byId["boss-reopen-ticket-btn"].dispatch("click");
await rtDone.flush();
const afterReopenDone = rtDone.byId["boss-tickets-summary"].textContent;

// Null-guard check: omitting #boss-tickets-summary must not throw across all 3 paths
const rtNull = createRuntime({
  omitSummaryEl: true,
  initialTicketsPayload,
  initialTicketDetails: { 1: { ...ticket1 }, 2: { ...ticket2 }, 3: { ...ticket3 } },
});
await rtNull.flush();
rtNull.byId["boss-reopen-ticket-btn"].dispatch("click");
await rtNull.flush();

console.log(JSON.stringify({
  afterInitialRender,
  afterOptimisticReopenBlocked,
  afterBackgroundOverviewSync,
  beforeReopenDone,
  afterReopenDone,
  nullGuardSurvived: rtNull.byId["boss-tickets-summary"] === undefined,
}));
"""
    )

    assert result["afterInitialRender"] == "3 tickets · 0 open · 1 in review · 1 blocked · 1 done"
    _assert_summary_invariants(result["afterInitialRender"])

    assert result["afterOptimisticReopenBlocked"] == "3 tickets · 1 open · 1 in review · 1 done"
    _assert_summary_invariants(result["afterOptimisticReopenBlocked"])

    assert (
        result["afterBackgroundOverviewSync"]
        == "4 tickets · 1 open · 1 in progress · 1 in review · 1 done"
    )
    _assert_summary_invariants(result["afterBackgroundOverviewSync"])

    assert result["beforeReopenDone"] == "2 tickets · 0 open · 1 in review · 1 done"
    assert result["afterReopenDone"] == "2 tickets · 1 open · 1 in review · 0 done"
    _assert_summary_invariants(result["afterReopenDone"])

    assert result["nullGuardSurvived"] is True
