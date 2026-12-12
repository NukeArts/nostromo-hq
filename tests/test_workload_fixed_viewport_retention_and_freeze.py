"""Tests for TKT-0020: Fixed-height workload viewports, 60s recent retention & Freeze toggle."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_client(tmp_path: Path) -> TestClient:
    ws_dir = tmp_path / "workspaces"
    ws_dir.mkdir(exist_ok=True)
    settings = DashboardSettings(
        workspaces_dir=ws_dir,
        telemetry_path=tmp_path / "runs.jsonl",
        host_pulse_bin=str(tmp_path / "missing-host-pulse"),
        workload_user="agent",
    )
    return TestClient(create_app(settings))


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path.home() / ".antigravity-ide-server",
        Path("/usr/local"),
        Path("/opt"),
    ):
        if not root.exists():
            continue
        for candidate in root.rglob("node"):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?m)^[ \t]*{re.escape(selector)}[ \t]*\{{([^}}]*)\}}")
    matches = [
        m.group(1) for m in pattern.finditer(css) if not css[: m.start()].rstrip().endswith(",")
    ]
    assert matches, f"CSS rule {selector!r} not found in styles.css"
    return "\n".join(matches)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6, f"Expected 6-digit hex color, got {hex_color!r}"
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
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class _IndexAssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []
        self.elements_by_id: dict[str, dict[str, str | None]] = {}
        self.workloads_section_classes: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if "title" in attr_map:
            self.title_attrs.append((tag, str(attr_map["title"])))
        elem_id = attr_map.get("id")
        if elem_id:
            self.elements_by_id[elem_id] = attr_map
        if tag == "section" and "panel-workloads" in str(attr_map.get("class") or "").split():
            self.workloads_section_classes = str(attr_map.get("class") or "").split()


def test_static_html_css_fixed_viewport_controls_wcag_and_v25_parity(tmp_path: Path) -> None:
    """AC-1, AC-4 & DES-1..DES-8: HTML markup, CSS fixed bays, WCAG AA contrast & ?v=25 parity."""
    client = _make_client(tmp_path)

    index_resp = client.get("/")
    css_resp = client.get("/static/styles.css?v=25")
    css_raw = client.get("/static/styles.css")
    js_resp = client.get("/static/app.js?v=25")
    js_raw = client.get("/static/app.js")

    for resp in (index_resp, css_resp, css_raw, js_resp, js_raw):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert css_resp.content == css_raw.content
    assert js_resp.content == js_raw.content

    parser = _IndexAssetParser()
    parser.feed(index_resp.text)

    assert parser.stylesheets == ["/static/styles.css?v=25"]
    assert parser.scripts == ["/static/app.js?v=25"]
    assert parser.title_attrs == [], f"Native HTML title attrs found: {parser.title_attrs}"
    assert "panel-workloads" in parser.workloads_section_classes
    assert "is-idle" not in parser.workloads_section_classes

    # Overview Freeze / Clear recent controls are permanently mounted with zero native title
    freeze_attrs = parser.elements_by_id["workloads-freeze-btn"]
    assert freeze_attrs["type"] == "button"
    assert freeze_attrs["aria-pressed"] == "false"
    assert freeze_attrs["data-workload-scope"] == "overview"
    assert freeze_attrs["data-tooltip"]
    assert "btn-ghost" in str(freeze_attrs["class"])
    assert "btn-primary" not in str(freeze_attrs["class"])

    clear_attrs = parser.elements_by_id["workloads-clear-btn"]
    assert clear_attrs["type"] == "button"
    assert "disabled" in clear_attrs
    assert clear_attrs["aria-disabled"] == "true"
    assert clear_attrs["data-workload-scope"] == "overview"
    assert clear_attrs["data-tooltip"]
    assert "hidden" not in str(clear_attrs["class"]).split()

    wl_list_attrs = parser.elements_by_id["workloads-list"]
    assert wl_list_attrs["data-workload-scope"] == "overview"
    assert wl_list_attrs["data-frozen"] == "false"

    css = css_resp.text
    js = js_resp.text

    # Zero unsafe DOM sinks in app.js
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert sink not in js, f"Unsafe DOM sink {sink} found in app.js"

    # CSS brace balance
    assert css.count("{") == css.count("}") and css.count("{") > 0

    # Zero .panel-workloads.is-idle spacing shift overrides & zero .workloads-active-grid
    assert ".panel-workloads.is-idle" not in css
    assert ".workloads-active-grid" not in css

    # Fixed-height bounded viewports
    overview_bay = _extract_css_rule_block(css, ".workloads-list")
    assert "height: 150px;" in overview_bay
    assert "min-height: 150px;" in overview_bay
    assert "max-height: 150px;" in overview_bay

    agent_bay = _extract_css_rule_block(css, ".agent-workloads-list")
    assert "height: 120px;" in agent_bay
    assert "min-height: 120px;" in agent_bay
    assert "max-height: 120px;" in agent_bay

    shared_bay = _extract_css_rule_block(css, ".workloads-list,\n.agent-workloads-list")
    assert "overflow-y: auto;" in shared_bay
    assert "overflow-x: hidden;" in shared_bay
    assert "overscroll-behavior: auto;" in shared_bay
    assert "scrollbar-width: thin;" in shared_bay

    # Zero-reflow controls & tabular counters
    freeze_css = _extract_css_rule_block(css, ".workload-freeze-btn")
    assert "min-width: 86px;" in freeze_css
    assert "min-height: 34px;" in freeze_css
    assert "white-space: nowrap;" in freeze_css

    clear_css = _extract_css_rule_block(css, ".workload-clear-btn")
    assert "min-width: 98px;" in clear_css
    assert "min-height: 34px;" in clear_css
    assert "white-space: nowrap;" in clear_css

    counter_val_css = _extract_css_rule_block(css, ".counter-value")
    assert "font-variant-numeric: tabular-nums;" in counter_val_css
    assert "min-width: 2ch;" in counter_val_css

    # Scoped idle bay fill leaves base .workload-idle-strip (used by Boss dialogue) intact
    scoped_idle_css = _extract_css_rule_block(
        css, ".workloads-list > .workload-idle-strip,\n.agent-workloads-list > .workload-idle-strip"
    )
    assert "height: 100%;" in scoped_idle_css
    assert "justify-content: center;" in scoped_idle_css
    base_idle_css = _extract_css_rule_block(css, ".workload-idle-strip")
    assert "height: 100%;" not in base_idle_css

    # Exited rows use recessed surface, never opacity < 1 fade
    exited_row_css = _extract_css_rule_block(css, ".workload-row.is-exited")
    assert "background-color: var(--bg-panel);" in exited_row_css
    assert "opacity:" not in exited_row_css

    # Tooltip size discipline (design-system.md §2: max 320px, 3-line safety clamp)
    tooltip_css = _extract_css_rule_block(css, ".nostromo-tooltip")
    assert "max-width: min(320px, calc(100vw - 24px));" in tooltip_css
    assert "-webkit-line-clamp: 3;" in tooltip_css
    assert "overflow: hidden;" in tooltip_css

    # Agent summary header & KPI subtext stay single-line invariant across workload spikes
    agent_status_css = _extract_css_rule_block(css, ".agent-summary-status")
    assert "flex-wrap: nowrap;" in agent_status_css
    agent_ctx_css = _extract_css_rule_block(css, ".agent-live-context")
    assert "white-space: nowrap;" in agent_ctx_css
    assert "text-overflow: ellipsis;" in agent_ctx_css
    agent_kpi_sub_css = _extract_css_rule_block(css, ".agent-summary-panel .kpi-sub")
    assert "white-space: nowrap;" in agent_kpi_sub_css
    assert "text-overflow: ellipsis;" in agent_kpi_sub_css

    # WCAG AA contrast checks (>= 4.5:1)
    contrast_pairs = {
        "category_badge": ("#7dd3fc", "#122943"),
        "live_pill": ("#86efac", "#103222"),
        "exited_pill": ("#d6e2f0", "#1f2b3d"),
        "frozen_resume_btn": ("#fde047", "#36290c"),
        "live_row_primary": ("#eef3f9", "#182231"),
        "live_row_meta": ("#aec0d6", "#182231"),
        "exited_row_cmd": ("#cbd7e6", "#0d141d"),
        "exited_row_meta": ("#aec0d6", "#121a24"),
        "disabled_clear_recent": ("#93a7bf", "#121a24"),
        "idle_strip_in_bay": ("#aec0d6", "#0e151f"),
    }
    for name, (fg, bg) in contrast_pairs.items():
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"{name} contrast ratio {ratio:.2f}:1 is below WCAG AA 4.5:1"

    # Node syntax check on app.js
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for runtime DOM tests"
    js_file = tmp_path / "app_v25.js"
    js_file.write_text(js, encoding="utf-8")
    syntax = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True)
    assert syntax.returncode == 0, f"app.js syntax error:\n{syntax.stderr}"


_RUNTIME_HARNESS_PREFIX = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const appJs = fs.readFileSync(process.env.APP_JS_PATH, "utf8");
const bootRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);"
);
const patchedJs = appJs.replace(
  bootRe,
  `window.__hq = {
    state,
    els,
    bindEvents,
    setActiveTab,
    renderWorkloads,
    renderAgents,
    renderAgentView,
    renderBossTicketDetail,
    refreshDashboard,
    reconcileWorkloadScope,
    getDisplayedWorkloadEntries,
    setWorkloadScopeFrozen,
    clearWorkloadScopeRecent,
    tickWorkloadExitedLabels,
    syncWorkloadExitedTicker,
    stopWorkloadExitedTicker,
    buildWorkloadEntryKey,
    formatWorkloadExitedLabel,
  };
})();`
);
assert(patchedJs.includes("window.__hq ="), "Failed to expose __hq hook");

const byId = new Map();
const allNodesCreated = [];

function mkEl(tag, id = "", cls = "", attrs = {}) {
  const attrMap = new Map();
  const listeners = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  for (const [k, v] of Object.entries(attrs)) attrMap.set(k, String(v));
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    id,
    type: "",
    value: "",
    disabled: false,
    checked: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    scope: "",
    colSpan: 1,
    scrollTop: 0,
    scrollLeft: 0,
    scrollHeight: 600,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    _text: "",
    get childNodes() { return this.children; },
    get firstChild() { return this.children[0] || null; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      add(...names) { for (const n of names) if (n) classes.add(n); },
      remove(...names) { for (const n of names) classes.delete(n); },
      contains(n) { return classes.has(n); },
      toggle(n, force) {
        if (force === undefined) {
          if (classes.has(n)) { classes.delete(n); return false; }
          classes.add(n); return true;
        }
        if (force) classes.add(n);
        else classes.delete(n);
        return Boolean(force);
      },
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v === undefined || v === null ? "" : v);
      this.children = [];
    },
    setAttribute(k, v) {
      const sv = String(v);
      attrMap.set(k, sv);
      if (k === "id") {
        this.id = sv;
        byId.set(sv, this);
      }
    },
    getAttribute(k) {
      if (k === "id" && this.id) return this.id;
      return attrMap.has(k) ? attrMap.get(k) : null;
    },
    hasAttribute(k) { return attrMap.has(k); },
    removeAttribute(k) { attrMap.delete(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.tagName === "#FRAG") {
        for (const c of child.children) {
          c.parentNode = this;
          this.children.push(c);
        }
        child.children = [];
        return child;
      }
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) {
        this.children.splice(idx, 1);
        child.parentNode = null;
      }
      return child;
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    dispatchEvent(evtName, evtObj = {}) {
      for (const fn of listeners.get(evtName) || []) fn(evtObj);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent("click", { target: this, preventDefault() {} });
    },
    focus() {},
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    matches(sel) {
      const trimmed = String(sel || "").trim();
      if (trimmed.startsWith(".")) {
        const parts = trimmed.split(".").filter(Boolean);
        return parts.length > 0 && parts.every((c) => classes.has(c));
      }
      if (trimmed.startsWith("#")) return this.id === trimmed.slice(1);
      if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
        const inner = trimmed.slice(1, -1);
        const eqIdx = inner.indexOf("=");
        if (eqIdx === -1) return attrMap.has(inner);
        const key = inner.slice(0, eqIdx);
        const val = inner.slice(eqIdx + 1).replace(/^"|"$/g, "");
        return attrMap.get(key) === val;
      }
      return this.tagName === trimmed.toUpperCase();
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (c.matches && c.matches(sel)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
  };
  if (id) byId.set(id, node);
  allNodesCreated.push(node);
  return node;
}

const bodyEl = mkEl("body");
const workloadsPanel = mkEl("section", "", "panel panel-workloads");
const workloadsList = mkEl("div", "workloads-list", "workloads-list", {
  "data-workload-scope": "overview",
  "data-frozen": "false",
});
const workloadsFreezeBtn = mkEl("button", "workloads-freeze-btn", "btn-ghost workload-freeze-btn", {
  "aria-pressed": "false",
  "data-workload-scope": "overview",
});
workloadsFreezeBtn.textContent = "Freeze";
const workloadsClearBtn = mkEl("button", "workloads-clear-btn", "btn-ghost workload-clear-btn", {
  "aria-disabled": "true",
  "data-workload-scope": "overview",
});
workloadsClearBtn.disabled = true;
workloadsClearBtn.textContent = "Clear recent";
workloadsPanel.appendChild(workloadsFreezeBtn);
workloadsPanel.appendChild(workloadsClearBtn);
workloadsPanel.appendChild(workloadsList);
bodyEl.appendChild(workloadsPanel);

const requiredIds = [
  "overall-health-badge", "last-updated", "global-error-banner",
  "live-refresh-pill", "live-refresh-toggle", "live-refresh-label",
  "refresh-interval", "refresh-btn", "nostromo-tooltip",
  "overview-active-crews", "overview-active-crews-badge",
  "overview-active-crews-notice", "overview-active-crews-grid",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "workloads-user", "workloads-status-badge", "workloads-notice",
  "count-pytest", "count-chromium", "count-podman",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice", "telemetry-kpis",
  "kpi-card-shipped", "kpi-shipped-value", "kpi-shipped-sub",
  "kpi-card-velocity", "kpi-velocity-value", "kpi-velocity-sub",
  "kpi-card-gates", "kpi-gates-value", "kpi-gates-sub",
  "kpi-card-friction", "kpi-friction-value", "kpi-friction-sub",
  "filter-project", "filter-role", "filter-crew", "filter-status", "filter-reset-btn",
  "telemetry-table-body", "telemetry-disclosure-bar",
  "boss-tickets-panel", "boss-tickets-summary", "boss-tickets-status-badge",
  "boss-tickets-notice", "boss-tickets-status-bar", "boss-ticket-list",
  "boss-ticket-list-disclosure", "boss-dialogue-empty", "boss-dialogue-detail",
  "boss-ticket-key", "boss-ticket-status", "boss-ticket-project", "boss-ticket-type",
  "boss-ticket-title", "boss-ticket-branch-row", "boss-ticket-description",
  "boss-ticket-description-actions", "boss-dialogue-heading", "boss-dialogue-count",
  "boss-dialogue-triage-status", "boss-dialogue-disclosure-bar", "boss-dialogue-thread",
  "boss-dialogue-error", "boss-dialogue-form", "boss-dialogue-role",
  "boss-dialogue-input", "boss-dialogue-preview", "boss-dialogue-submit-btn",
  "boss-dialogue-mode-chat", "boss-dialogue-mode-all",
  "boss-dialogue-mode-write", "boss-dialogue-mode-preview",
  "boss-ask-reasoning-btn", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-start-crew-btn", "boss-reopen-ticket-btn",
  "boss-crew-skip-toggle", "boss-crew-skip-ui", "boss-crew-meta",
  "boss-crew-status-badge", "boss-crew-stepper", "boss-crew-stepper-list",
  "boss-crew-friction", "boss-crew-friction-label", "boss-crew-friction-text",
  "boss-crew-friction-actions", "boss-crew-notice", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-active-crews", "boss-active-crews-dot", "boss-active-crews-summary",
  "boss-active-crews-badge", "boss-active-crews-notice", "boss-active-crews-grid",
  "boss-agent-details", "boss-agent-details-meta", "boss-agent-core",
  "footer-git-commit", "footer-host-uptime",
];
for (const id of requiredIds) {
  if (!byId.has(id)) {
    const node = mkEl("div", id);
    bodyEl.appendChild(node);
  }
}

const roles = ["boss", "ui-designer", "dev", "qa", "ui-grader"];
const tabButtons = [];
for (const tab of ["overview", ...roles]) {
  const btn = mkEl("button", `tab-${tab}`, "tab-btn", { "data-tab": tab });
  btn.dataset.tab = tab;
  tabButtons.push(btn);
  bodyEl.appendChild(btn);
  const badge = mkEl("span", `tab-status-${tab}`, "badge tab-badge");
  bodyEl.appendChild(badge);
  const panel = mkEl("section", `panel-tab-${tab}`, "tab-panel");
  bodyEl.appendChild(panel);
}

let fakeNowMs = Date.parse("2026-12-12T16:00:00Z");
const RealDate = Date;
function FakeDate(...args) {
  if (!(this instanceof FakeDate)) return new RealDate(fakeNowMs).toString();
  if (args.length === 0) return new RealDate(fakeNowMs);
  return new RealDate(...args);
}
FakeDate.now = () => fakeNowMs;
FakeDate.parse = RealDate.parse;
FakeDate.UTC = RealDate.UTC;
FakeDate.prototype = RealDate.prototype;

let nextIntervalId = 1;
const activeIntervals = new Map();
let currentSelectionText = "";
let currentScrollY = 0;
let scrollToCalls = [];

const doc = {
  body: bodyEl,
  documentElement: { clientWidth: 1440, clientHeight: 900 },
  getElementById(id) { return byId.get(id) || null; },
  querySelector(sel) {
    if (sel === ".panel-workloads") return workloadsPanel;
    return bodyEl.querySelector(sel);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return tabButtons;
    return bodyEl.querySelectorAll(sel);
  },
  createElement(tag) { return mkEl(tag); },
  createDocumentFragment() { return mkEl("#frag"); },
  createTextNode(txt) { return mkEl("#text", "", "", {}); },
  addEventListener() {},
};

const win = {
  document: doc,
  location: { hash: "" },
  innerWidth: 1440,
  innerHeight: 900,
  get scrollY() { return currentScrollY; },
  set scrollY(v) { currentScrollY = v; },
  scrollTo(x, y) {
    scrollToCalls.push({ x, y });
    currentScrollY = y;
  },
  getSelection() {
    return { toString() { return currentSelectionText; } };
  },
  setInterval(fn, ms) {
    const id = nextIntervalId++;
    activeIntervals.set(id, { fn, ms });
    return id;
  },
  clearInterval(id) {
    activeIntervals.delete(id);
  },
  setTimeout(fn) { return 1; },
  clearTimeout() {},
  addEventListener() {},
  history: { replaceState() {} },
  matchMedia: () => ({ matches: false }),
};

let mockDashboardResponse = null;
const sandbox = {
  window: win,
  document: doc,
  Date: FakeDate,
  console,
  URLSearchParams,
  fetch: async (url) => {
    if (String(url).startsWith("/api/dashboard") && mockDashboardResponse) {
      return { ok: true, status: 200, json: async () => mockDashboardResponse };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

vm.createContext(sandbox);
vm.runInContext(patchedJs, sandbox);
const hq = sandbox.window.__hq;
hq.bindEvents();

function mkProc(pid, category, command, elapsed = 10) {
  return {
    pid,
    category,
    command,
    elapsed_seconds: elapsed,
    cpu_percent: 4.5,
    mem_percent: 1.2,
  };
}

function mkCtr(id, name, image = "docker.io/library/python:3.13") {
  return {
    id,
    names: [name],
    image,
    status: "Up 2 minutes",
    state: "running",
    created: "2026-12-12 15:58:00",
  };
}

function mkWorkloads(procs, ctrs = []) {
  return {
    status: "ok",
    user: "agent",
    error: null,
    pytest_count: procs.filter((p) => p.category === "pytest").length,
    chromium_count: procs.filter((p) => p.category === "chromium").length,
    podman_count: ctrs.length,
    processes: procs,
    containers: ctrs,
  };
}

function mkAgent(role, cats, procs = [], ctrs = []) {
  return {
    role,
    label: role.toUpperCase(),
    description: `${role} agent`,
    artifact_filename: `${role.toUpperCase()}.md`,
    latest_status: "ok",
    is_running: false,
    active_ticket_key: null,
    active_cycle: null,
    active_stage: null,
    active_crews: [],
    total_runs: 1,
    ok_count: 1,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: null,
    runs: [],
    workload_categories: cats,
    active_processes: procs,
    active_containers: ctrs,
    artifacts: [],
  };
}
"""


def _run_node_runtime(tmp_path: Path, body_js: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for DOM runtime tests"
    client = _make_client(tmp_path)
    app_js = client.get("/static/app.js?v=25").text
    app_js_file = tmp_path / "app_runtime.js"
    app_js_file.write_text(app_js, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, "-e", _RUNTIME_HARNESS_PREFIX + "\n" + body_js],
        env={**os.environ, "APP_JS_PATH": str(app_js_file)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"Node runtime failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_runtime_ring_buffer_retention_ttl_cap_sorting_pid_reuse_and_xss(tmp_path: Path) -> None:
    """AC-2, AC-3, GÖDEL 1-3: 60s retention, 20-item cap, PID reuse, clock skew & prototype/XSS."""
    body_js = r"""
// 1. Live -> Exited retention, 1s ticker, 59s retained vs 60s pruned, live-only counters
const p1 = mkProc(1001, "pytest", "uv run pytest tests/test_alpha.py");
const c1 = mkCtr("abcdef1234567890", "nostromo-worker-1");
hq.renderWorkloads(mkWorkloads([p1], [c1]), fakeNowMs);

assert.strictEqual(byId.get("count-pytest").textContent, "1");
assert.strictEqual(byId.get("count-podman").textContent, "1");
assert.strictEqual(workloadsClearBtn.disabled, true);
assert.strictEqual(workloadsClearBtn.getAttribute("aria-disabled"), "true");
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 2);

// Disappear on next poll -> both move to Exited, live counters drop to 0, Clear recent enables
fakeNowMs += 10000;
hq.renderWorkloads(mkWorkloads([], []), fakeNowMs);
assert.strictEqual(byId.get("count-pytest").textContent, "0");
assert.strictEqual(byId.get("count-podman").textContent, "0");
assert.strictEqual(workloadsClearBtn.disabled, false);
assert.strictEqual(workloadsClearBtn.getAttribute("aria-disabled"), "false");
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 2);
assert.strictEqual(activeIntervals.size, 1, "1s exited ticker must start");

// Advance 59s: still retained, ticker updates label in place without negative age
const exitedPillBefore = workloadsList.querySelector("[data-workload-exited-at]");
fakeNowMs += 59000;
hq.tickWorkloadExitedLabels(fakeNowMs);
assert.strictEqual(
  workloadsList.querySelector("[data-workload-exited-at]"),
  exitedPillBefore,
  "Ticker updates exited pill textContent in place without rebuilding DOM"
);
assert.strictEqual(exitedPillBefore.textContent, "Exited · 59s ago");
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 2);

// Clock skew backward must never render negative age
assert.strictEqual(hq.formatWorkloadExitedLabel(fakeNowMs + 5000, fakeNowMs), "Exited · 0s ago");

// Advance +1s (60s): pruned, transitions to idle strip, Clear recent disables, timer stops
fakeNowMs += 1000;
hq.tickWorkloadExitedLabels(fakeNowMs);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 0);
assert.ok(workloadsList.querySelector(".workload-idle-strip"));
assert.strictEqual(workloadsClearBtn.disabled, true);
assert.strictEqual(activeIntervals.size, 0, "Ticker stops once no exited rows remain");

// 2. PID reuse edge cases (GÖDEL Probe 1):
// Same PID + same command within 60s -> Exited transitions cleanly back to Live without duplicates
const pSame = mkProc(2002, "pytest", "uv run pytest tests/test_same.py");
hq.renderWorkloads(mkWorkloads([pSame]), fakeNowMs);
fakeNowMs += 5000;
hq.renderWorkloads(mkWorkloads([]), fakeNowMs);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 1);
fakeNowMs += 5000;
hq.renderWorkloads(mkWorkloads([pSame]), fakeNowMs);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row").length, 1);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 1);

// Same PID reused for a DIFFERENT command -> distinct entry without overwriting prior exited cmd
fakeNowMs += 5000;
hq.renderWorkloads(mkWorkloads([]), fakeNowMs); // pSame exits
fakeNowMs += 5000;
const pReused = mkProc(2002, "pytest", "uv run pytest tests/test_different.py");
hq.renderWorkloads(mkWorkloads([pReused]), fakeNowMs);
const reuseRows = workloadsList.querySelectorAll(".workload-row");
assert.strictEqual(reuseRows.length, 2);
assert.strictEqual(reuseRows[0].getAttribute("data-workload-state"), "live");
assert.ok(reuseRows[0].textContent.includes("test_different.py"));
assert.strictEqual(reuseRows[1].getAttribute("data-workload-state"), "exited");
assert.ok(reuseRows[1].textContent.includes("test_same.py"));

// Clear overview before cap test
hq.clearWorkloadScopeRecent("overview", fakeNowMs);
hq.renderWorkloads(mkWorkloads([]), fakeNowMs);
hq.clearWorkloadScopeRecent("overview", fakeNowMs);

// 3. Cap (20) eviction & sorting (GÖDEL Probe 3):
// Create 10 exited entries with staggered exit timestamps (oldest=1..newest=10)
for (let i = 1; i <= 10; i += 1) {
  fakeNowMs += 1000;
  hq.reconcileWorkloadScope(
    "cap-test",
    [{ kind: "process", data: mkProc(3000 + i, "pytest", `cmd-exited-${i}`) }],
    fakeNowMs
  );
  fakeNowMs += 1000;
  hq.reconcileWorkloadScope("cap-test", [], fakeNowMs);
}
// Now add 15 live entries -> total must be 20 (15 live + 5 most-recently-exited: 10,9,8,7,6)
const live15 = [];
for (let i = 1; i <= 15; i += 1) {
  live15.push({ kind: "process", data: mkProc(4000 + i, "pytest", `cmd-live-${i}`) });
}
fakeNowMs += 1000;
const cap15Plus10 = hq.reconcileWorkloadScope("cap-test", live15, fakeNowMs);
assert.strictEqual(cap15Plus10.length, 20);
assert.strictEqual(cap15Plus10.filter((e) => e.status === "live").length, 15);
const keptExitedCmds = cap15Plus10
  .filter((e) => e.status === "exited")
  .map((e) => e.data.command);
assert.deepStrictEqual(Array.from(keptExitedCmds), [
  "cmd-exited-10",
  "cmd-exited-9",
  "cmd-exited-8",
  "cmd-exited-7",
  "cmd-exited-6",
]);

// 22 live workloads + prior exited -> live items are NEVER displaced by exited ones
const live22 = [];
for (let i = 1; i <= 22; i += 1) {
  live22.push({ kind: "process", data: mkProc(5000 + i, "chromium", `cmd-live22-${i}`) });
}
fakeNowMs += 1000;
const cap22Live = hq.reconcileWorkloadScope("cap-test", live22, fakeNowMs);
assert.strictEqual(cap22Live.filter((e) => e.status === "live").length, 22);
assert.strictEqual(cap22Live.filter((e) => e.status === "exited").length, 0);

// 4. Prototype keys & XSS payload safety
const xssCmd = "__proto__ constructor <script>alert(1)</script> <img src=x onerror=alert(2)>";
const xssCtr = mkCtr("__proto__ctr", "constructor <img onerror=1>", "<script>bad()</script>");
hq.renderWorkloads(mkWorkloads([mkProc(9001, "pytest", xssCmd)], [xssCtr]), fakeNowMs);
assert.strictEqual(workloadsList.querySelectorAll("script").length, 0);
assert.strictEqual(workloadsList.querySelectorAll("img").length, 0);
assert.ok(workloadsList.textContent.includes(xssCmd));

// Zero native title attrs & <= 2 colored badges per row
for (const row of workloadsList.querySelectorAll(".workload-row")) {
  assert.ok(row.querySelectorAll(".badge").length <= 2, "Row must have <= 2 badges");
}
const nativeTitles = workloadsList.querySelectorAll("[title]");
assert.strictEqual(nativeTitles.length, 0);

console.log(
  JSON.stringify({
    ok: true,
    cap15Plus10Count: cap15Plus10.length,
    cap22LiveCount: cap22Live.length,
  })
);
"""
    out = _run_node_runtime(tmp_path, body_js)
    assert out["ok"] is True
    assert out["cap15Plus10Count"] == 20
    assert out["cap22LiveCount"] == 22


def test_runtime_freeze_resume_clear_scope_isolation_expand_selection_scroll_and_boss_regression(
    tmp_path: Path,
) -> None:
    """AC-2..AC-4, GÖDEL 4, 6, 7: Freeze isolation, Clear recent, expand+selection, scroll, Boss."""
    body_js = r"""
// 1. Scope isolation: Freezing Overview leaves Dev/QA live; freezing QA leaves Overview/Dev live
const ovProc1 = mkProc(
  1101,
  "pytest",
  "pytest tests/test_overview_1.py --very-long-arg=" + "x".repeat(260)
);
const ovProc2 = mkProc(1102, "chromium", "chromium --headless about:blank");
const qaProc1 = mkProc(2101, "pytest", "pytest tests/test_qa_1.py");
const devProc1 = mkProc(3101, "pytest", "pytest tests/test_dev_1.py");

hq.renderWorkloads(mkWorkloads([ovProc1, ovProc2]), fakeNowMs);
hq.renderAgents({
  status: "ok",
  agents: [
    mkAgent("boss", []),
    mkAgent("ui-designer", []),
    mkAgent("dev", ["pytest", "podman"], [devProc1]),
    mkAgent("qa", ["pytest", "chromium"], [qaProc1]),
    mkAgent("ui-grader", ["chromium"], []),
  ],
});

// Freeze Overview
workloadsFreezeBtn.click();
assert.strictEqual(workloadsFreezeBtn.textContent, "Resume");
assert.strictEqual(workloadsFreezeBtn.getAttribute("aria-pressed"), "true");
assert.strictEqual(workloadsList.getAttribute("data-frozen"), "true");

// Poll removes ovProc2 & adds ovProc3; changes Dev to devProc2 and QA to empty (exited)
fakeNowMs += 15000;
const ovProc3 = mkProc(1103, "pytest", "pytest tests/test_overview_3.py");
const devProc2 = mkProc(3102, "pytest", "pytest tests/test_dev_2.py");
hq.renderWorkloads(mkWorkloads([ovProc1, ovProc3]), fakeNowMs);
hq.renderAgents({
  status: "ok",
  agents: [
    mkAgent("boss", []),
    mkAgent("ui-designer", []),
    mkAgent("dev", ["pytest", "podman"], [devProc2]),
    mkAgent("qa", ["pytest", "chromium"], []),
    mkAgent("ui-grader", ["chromium"], []),
  ],
});

// Overview DOM stays frozen at [ovProc1, ovProc2], while live counters still update live
assert.ok(workloadsList.textContent.includes("test_overview_1.py"));
assert.ok(workloadsList.textContent.includes("chromium --headless"));
assert.ok(!workloadsList.textContent.includes("test_overview_3.py"));
assert.strictEqual(byId.get("count-pytest").textContent, "2");
assert.strictEqual(byId.get("count-chromium").textContent, "0");

// Dev & QA updated live while Overview was frozen
const devContainer = byId.get("panel-tab-dev");
const qaContainer = byId.get("panel-tab-qa");
assert.ok(devContainer.querySelector(".agent-workloads-list").textContent.includes("test_dev_2.py"));
assert.strictEqual(
  qaContainer.querySelector(".agent-workloads-list").querySelectorAll(".workload-row.is-exited").length,
  1
);
// QA summary live count remains live-only ("No active workloads") despite 1 exited row
assert.ok(qaContainer.textContent.includes("No active workloads"));

// Freeze QA while it has 1 exited row -> advance 65s (> 60s retention) -> QA stays frozen!
const qaFreezeBtn = qaContainer.querySelector(".workload-freeze-btn");
const qaClearBtn = qaContainer.querySelector(".workload-clear-btn");
assert.strictEqual(qaClearBtn.disabled, false);
qaFreezeBtn.click();
assert.strictEqual(qaFreezeBtn.textContent, "Resume");
assert.strictEqual(qaFreezeBtn.getAttribute("aria-pressed"), "true");

fakeNowMs += 65000;
hq.tickWorkloadExitedLabels(fakeNowMs);
assert.strictEqual(
  qaContainer.querySelector(".agent-workloads-list").querySelectorAll(".workload-row.is-exited").length,
  1,
  "Frozen QA viewport must not prune exited rows while frozen"
);

// Resume QA after > 60s frozen -> immediately prunes expired (> 60s) items and shows idle strip
qaFreezeBtn.click();
assert.strictEqual(qaFreezeBtn.textContent, "Freeze");
const qaWlListAfterResume = qaContainer.querySelector(".agent-workloads-list");
assert.strictEqual(qaWlListAfterResume.querySelectorAll(".workload-row").length, 0);
assert.ok(qaWlListAfterResume.querySelector(".workload-idle-strip"));
assert.strictEqual(qaClearBtn.disabled, true);

// Resume Overview -> immediately reconciles with [ovProc1, ovProc3] (ovProc2 expired > 60s ago!)
workloadsFreezeBtn.click();
assert.strictEqual(workloadsFreezeBtn.textContent, "Freeze");
assert.strictEqual(workloadsList.getAttribute("data-frozen"), "false");
assert.ok(workloadsList.textContent.includes("test_overview_3.py"));
assert.ok(!workloadsList.textContent.includes("chromium --headless"));

// 2. Clear recent while frozen vs unfrozen (keeps live rows, clears exited, Resume intact)
fakeNowMs += 5000;
hq.renderWorkloads(mkWorkloads([ovProc1]), fakeNowMs); // ovProc3 becomes exited, ovProc1 stays live
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 1);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 1);
assert.strictEqual(workloadsClearBtn.disabled, false);

// Freeze, then click Clear recent -> removes exited ovProc3, keeps live ovProc1
workloadsFreezeBtn.click();
workloadsClearBtn.click();
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 1);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 0);
assert.strictEqual(workloadsClearBtn.disabled, true);
// Resume afterwards keeps ovProc1 live and does NOT resurrect cleared ovProc3
workloadsFreezeBtn.click();
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-live").length, 1);
assert.strictEqual(workloadsList.querySelectorAll(".workload-row.is-exited").length, 0);

// 3. In-viewport command expand, short tooltip hint, poll persistence, and selection guard
const longRawCmd = "chromium --headless " + "--disable-feature-flag=value ".repeat(70);
const longProc = mkProc(5999, "chromium", longRawCmd);
hq.renderWorkloads(mkWorkloads([ovProc1, longProc]), fakeNowMs);
const longCmdBtn = workloadsList.querySelectorAll(".workload-cmd-btn")[1];
assert.strictEqual(
  longCmdBtn.getAttribute("data-tooltip"),
  "Click to expand full command",
  "Command button tooltip must be a short micro-hint, never raw 1800-char command"
);
assert.ok(longCmdBtn.getAttribute("data-tooltip").length <= 160);
hq.renderWorkloads(mkWorkloads([ovProc1]), fakeNowMs);
workloadsClearBtn.click();

const cmdBtn = workloadsList.querySelector(".workload-cmd-btn");
assert.strictEqual(cmdBtn.getAttribute("aria-expanded"), "false");
assert.strictEqual(cmdBtn.getAttribute("data-tooltip"), "Click to expand full command");
assert.strictEqual(workloadsList.querySelector(".workload-cmd-full"), null);
cmdBtn.click();
const expandedCmdBtn = workloadsList.querySelector(".workload-cmd-btn");
assert.strictEqual(expandedCmdBtn.getAttribute("aria-expanded"), "true");
assert.strictEqual(expandedCmdBtn.getAttribute("data-tooltip"), "Click to collapse command");
assert.ok(workloadsList.querySelector(".workload-cmd-full"));

// Persists across background poll
fakeNowMs += 5000;
hq.renderWorkloads(mkWorkloads([ovProc1]), fakeNowMs);
const polledCmdBtn = workloadsList.querySelector(".workload-cmd-btn");
assert.strictEqual(polledCmdBtn.getAttribute("aria-expanded"), "true");
assert.strictEqual(polledCmdBtn.getAttribute("data-tooltip"), "Click to collapse command");
assert.ok(workloadsList.querySelector(".workload-cmd-full"));

// Non-empty text selection suppresses accidental click-to-collapse
currentSelectionText = "test_overview_1.py";
workloadsList.querySelector(".workload-cmd-btn").click();
assert.strictEqual(
  workloadsList.querySelector(".workload-cmd-btn").getAttribute("aria-expanded"),
  "true",
  "Active text selection must suppress collapse"
);
assert.ok(workloadsList.querySelector(".workload-cmd-full"));

// Empty selection allows normal collapse
currentSelectionText = "";
workloadsList.querySelector(".workload-cmd-btn").click();
const collapsedCmdBtn = workloadsList.querySelector(".workload-cmd-btn");
assert.strictEqual(collapsedCmdBtn.getAttribute("aria-expanded"), "false");
assert.strictEqual(collapsedCmdBtn.getAttribute("data-tooltip"), "Click to expand full command");
assert.strictEqual(workloadsList.querySelector(".workload-cmd-full"), null);

// Frozen exited-age pin: manually expanding a frozen exited row after >60s keeps frozen age label
fakeNowMs += 5000;
hq.renderWorkloads(mkWorkloads([]), fakeNowMs); // ovProc1 exits
fakeNowMs += 12000;
hq.tickWorkloadExitedLabels(fakeNowMs);
workloadsFreezeBtn.click(); // freeze at Exited · 12s ago
fakeNowMs += 90000; // advance > 60s while frozen
workloadsList.querySelector(".workload-cmd-btn").click(); // triggers rerender while frozen
assert.strictEqual(
  workloadsList.querySelector("[data-workload-exited-at]").textContent,
  "Exited · 12s ago",
  "Manual expand while frozen must preserve frozen exited age instead of ticking past 60s"
);
workloadsFreezeBtn.click(); // resume -> prunes expired ovProc1
hq.renderWorkloads(mkWorkloads([ovProc1]), fakeNowMs);

// 4. Scroll preservation: #workloads-list, .agent-workloads-list & window.scrollY
workloadsList.scrollTop = 72;
const devWlList = devContainer.querySelector(".agent-workloads-list");
devWlList.scrollTop = 44;
currentScrollY = 320;

mockDashboardResponse = {
  generated_at: "2026-12-12T16:05:00Z",
  git_commit: "abc1234",
  host_uptime_seconds: 3600,
  metrics: { status: "ok" },
  workspaces: { status: "ok", projects: [] },
  telemetry: { status: "ok", total_runs: 0, runs: [], filters: {} },
  workloads: mkWorkloads([ovProc1]),
  agents: {
    status: "ok",
    agents: [
      mkAgent("boss", []),
      mkAgent("ui-designer", []),
      mkAgent("dev", ["pytest", "podman"], [devProc2]),
      mkAgent("qa", ["pytest", "chromium"], []),
      mkAgent("ui-grader", ["chromium"], []),
    ],
  },
  crew: { status: "ok", runs: [] },
  tickets: { status: "ok", tickets: [], counts: {} },
};

(async () => {
  await hq.refreshDashboard();
  assert.strictEqual(workloadsList.scrollTop, 72, "Overview workloads scrollTop must persist");
  assert.strictEqual(
    byId.get("panel-tab-dev").querySelector(".agent-workloads-list").scrollTop,
    44,
    "Agent workloads scrollTop must persist"
  );
  assert.strictEqual(currentScrollY, 320, "window.scrollY must persist across background polls");

  // Returning to Overview tab restores saved Overview scrollTop after reset while hidden
  workloadsList.scrollTop = 0;
  hq.setActiveTab("overview", { updateHash: false });
  assert.strictEqual(
    workloadsList.scrollTop,
    72,
    "Switching back to Overview must restore saved workloads scrollTop"
  );

  // 5. Boss dialogue empty state regression: bare .workload-idle-strip inside thread
  hq.renderBossTicketDetail({
    id: 20,
    ticket_key: "TKT-0020",
    title: "Fix workload layout shift",
    project: "nostromo-hq",
    type: "bug",
    status: "in_progress",
    description: "Prevent CLS",
    context: [],
  });
  const bossEmptyStrip = byId.get("boss-dialogue-thread").querySelector(".workload-idle-strip");
  assert.ok(bossEmptyStrip, "Boss dialogue empty state must still render .workload-idle-strip");
  assert.strictEqual(bossEmptyStrip.parentNode, byId.get("boss-dialogue-thread"));

  // Zero external workload disclosure bars anywhere
  assert.strictEqual(workloadsList.querySelectorAll(".table-disclosure-bar").length, 0);
  const devWlAfter = byId.get("panel-tab-dev").querySelector(".agent-workloads-list");
  assert.strictEqual(devWlAfter.querySelectorAll(".table-disclosure-bar").length, 0);

  console.log(JSON.stringify({ ok: true, overviewScrollTop: workloadsList.scrollTop }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    out = _run_node_runtime(tmp_path, body_js)
    assert out["ok"] is True
    assert out["overviewScrollTop"] == 72
