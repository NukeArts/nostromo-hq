"""Deterministic unit, Node VM, and Playwright tests for TKT-0020 fixed-height workloads."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import socket
import subprocess
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentProgress,
    AgentsPayload,
    AutopilotStatus,
    ContainersSnapshot,
    ContainerWorkload,
    CpuMetrics,
    CrewRunsPayload,
    DashboardPayload,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    ProcessWorkload,
    TelemetryPayload,
    TelemetryRun,
    TicketsOverviewPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
                repo_dir=tmp_path / "repo",
                proc_uptime_path=tmp_path / "proc_uptime",
            )
        )
    )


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


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:\A|\}}\s*){re.escape(selector)}\s*\{{([^}}]*)\}}")
    match = pattern.search(css)
    assert match is not None, f"CSS rule {selector!r} not found in styles.css"
    return match.group(1)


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
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


class _WorkloadsHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.title_attrs: list[tuple[str, dict[str, str | None]]] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "title" in attr_map:
            self.title_attrs.append((tag, attr_map))
        if attr_map.get("id"):
            self.elements_by_id[str(attr_map["id"])] = (tag, attr_map)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


def _run_workloads_vm_probe(js: str, body_js: str) -> dict[str, Any]:
    """Run app.js inside a deterministic Node VM with controllable clock and timers."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let fakeNowMs = 1_700_000_000_000;
let nextTimerId = 1;
const activeIntervals = new Map();

class MockDate extends Date {
  constructor(...args) {
    if (args.length === 0) {
      super(fakeNowMs);
    } else {
      super(...args);
    }
  }
  static now() {
    return fakeNowMs;
  }
}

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
    type: "",
    href: "",
    target: "",
    rel: "",
    scrollTop: 0,
    scrollLeft: 0,
    scrollHeight: 400,
    clientHeight: 150,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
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
    get childNodes() { return this.children; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      child.isConnected = false;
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
        child.isConnected = true;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
      if (k === "tabindex") this.tabIndex = Number(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "tabindex") this.tabIndex = -1;
    },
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
    closest() { return null; },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    querySelectorAll(sel) {
      const results = [];
      const visit = (n) => {
        for (const child of n.children || []) {
          if (child.nodeType === 1) {
            if (matchesSimpleSelector(child, sel)) results.push(child);
            visit(child);
          }
        }
      };
      visit(this);
      return results;
    },
  };
  return node;
}

function matchesSimpleSelector(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const trimmed = selector.trim();
  if (trimmed === '.workloads-list:not([data-workload-frozen="true"]) [data-workload-exited-at]') {
    if (!node.hasAttribute("data-workload-exited-at")) return false;
    let cur = node.parentNode;
    while (cur) {
      if (cur.classList && cur.classList.contains("workloads-list")) {
        return cur.getAttribute("data-workload-frozen") !== "true";
      }
      cur = cur.parentNode;
    }
    return false;
  }
  if (trimmed.startsWith(".")) {
    return node.classList.contains(trimmed.slice(1));
  }
  if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
    const attr = trimmed.slice(1, -1);
    return node.hasAttribute(attr);
  }
  return node.tagName.toLowerCase() === trimmed.toLowerCase();
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") || id.endsWith("-toggle")
      ? "button"
      : id === "refresh-interval" || id.startsWith("filter-")
      ? "select"
      : "div";
    const el = createElementMock(tag, id);
    if (id === "refresh-interval") el.value = "15";
    byId.set(id, el);
  }
  return byId.get(id);
}

const bodyEl = createElementMock("body");
const workloadsPanelEl = createElementMock("section", "panel-workloads");
workloadsPanelEl.className = "panel panel-workloads";
const workloadsFreezeBtn = getOrCreateById("workloads-freeze-btn");
workloadsFreezeBtn.className = "workload-ctrl-btn workload-freeze-btn";
const workloadsClearBtn = getOrCreateById("workloads-clear-btn");
workloadsClearBtn.className = "workload-ctrl-btn workload-clear-btn";
workloadsClearBtn.disabled = true;
const workloadsListEl = getOrCreateById("workloads-list");
workloadsListEl.className = "workloads-list overview-workloads-list";
workloadsPanelEl.appendChild(workloadsFreezeBtn);
workloadsPanelEl.appendChild(workloadsClearBtn);
workloadsPanelEl.appendChild(workloadsListEl);
bodyEl.appendChild(workloadsPanelEl);

for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const panel = getOrCreateById(`panel-tab-${tab}`);
  bodyEl.appendChild(panel);
  const btn = createElementMock("button", `tab-${tab}`);
  btn.className = "tab-btn";
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  bodyEl.appendChild(btn);
}

const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) { return getOrCreateById(id); },
  querySelector(sel) {
    if (sel === ".panel-workloads") return workloadsPanelEl;
    return bodyEl.querySelector(sel);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") {
      return ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) =>
        byId.get(`tab-${t}`)
      );
    }
    return bodyEl.querySelectorAll(sel);
  },
  createElement(tag) { return createElementMock(tag); },
  createElementNS(_ns, tag) { return createElementMock(tag); },
  createDocumentFragment() {
    const f = createElementMock("#frag");
    f.nodeType = 11;
    return f;
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  addEventListener() {},
};

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "setActiveTab('overview', { updateHash: false }); bindEvents(); " +
  "globalThis.__hq = { state, els, renderWorkloads, renderAgentView, renderAgents, " +
  "setActiveTab, toggleWorkloadFreeze, clearRecentWorkloads, tickWorkloadExitedAges, " +
  "syncWorkloadBuffer, formatWorkloadExitAge, buildWorkloadIdentityKey };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: { replaceState() {} },
  addEventListener() {},
  setInterval(fn, ms) {
    const id = nextTimerId++;
    activeIntervals.set(id, { fn, ms });
    return id;
  },
  clearInterval(id) {
    activeIntervals.delete(id);
  },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  URL, URLSearchParams, Intl, Date: MockDate, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise, decodeURIComponent,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);
"""
    proc = subprocess.run(
        [node_bin, "-e", preamble + "\n" + body_js],
        input=js,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_static_html_css_wcag_aa_and_cache_busting(tmp_path: Path) -> None:
    """AC-1, AC-3, AC-5: Fixed heights, invariant chrome, WCAG AA contrast & SHA-256 cache."""
    client = _make_client(tmp_path)

    root = client.get("/")
    assert root.status_code == 200
    assert root.headers.get("cache-control") == "no-cache"

    parser = _WorkloadsHtmlParser()
    parser.feed(root.text)

    # Zero native HTML title attributes anywhere in index.html.
    assert parser.title_attrs == []

    # Automatic SHA-256 content-hash cache busting preserved.
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_resp = client.get("/static/styles.css")
    js_resp = client.get("/static/app.js")
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_resp.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_resp.content).hexdigest()[:8]}"
    )

    # Unversioned asset links on disk.
    index_on_disk = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/index.html"
    assert "?v=" not in index_on_disk.read_text(encoding="utf-8")

    # Always-mounted Overview header controls.
    freeze_tag, freeze_attrs = parser.elements_by_id["workloads-freeze-btn"]
    assert freeze_tag == "button"
    assert freeze_attrs.get("type") == "button"
    assert freeze_attrs.get("aria-pressed") == "false"
    assert "title" not in freeze_attrs
    assert len(str(freeze_attrs.get("data-tooltip") or "")) <= 160

    clear_tag, clear_attrs = parser.elements_by_id["workloads-clear-btn"]
    assert clear_tag == "button"
    assert clear_attrs.get("type") == "button"
    assert "disabled" in clear_attrs
    assert clear_attrs.get("aria-disabled") == "true"
    assert "title" not in clear_attrs
    assert len(str(clear_attrs.get("data-tooltip") or "")) <= 160

    css = css_resp.text
    assert css.count("{") == css.count("}")

    # Removed idle padding/header shrinkage so panel height stays 100% invariant.
    assert ".panel-workloads.is-idle" not in css

    # Fixed viewport heights and single-column scrolling.
    wl_list = _extract_css_rule_block(css, ".workloads-list")
    assert "height: 150px;" in wl_list
    assert "overflow-y: auto;" in wl_list
    assert "overflow-x: hidden;" in wl_list

    agent_wl_list = _extract_css_rule_block(css, ".agent-workloads-list")
    assert "height: 120px;" in agent_wl_list

    freeze_btn_css = _extract_css_rule_block(css, ".workload-freeze-btn")
    assert "min-width: 82px;" in freeze_btn_css

    frozen_list_css = _extract_css_rule_block(css, ".workloads-list.is-frozen")
    assert "border-color: var(--warn-border);" in frozen_list_css

    disabled_clear_css = _extract_css_rule_block(
        css, ".workload-clear-btn:disabled,\n.workload-ctrl-btn:disabled"
    )
    assert "opacity: 1;" in disabled_clear_css

    # Mobile rules enforce >= 34px touch height on controls.
    mobile_css = css[css.index("@media (max-width: 640px)") :]
    assert ".workload-ctrl-btn" in mobile_css
    assert "min-height: 34px;" in mobile_css

    # WCAG AA contrast checks (>= 4.5:1) across every workload state.
    palette = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    contrast_pairs = [
        ("live cmd on card", palette["--text-primary"], palette["--bg-card"]),
        ("live cmd on input", palette["--text-primary"], palette["--bg-input"]),
        ("live pill", palette["--ok-text"], palette["--ok-bg"]),
        ("live category pill", palette["--info-text"], palette["--info-bg"]),
        ("live stats on card", palette["--text-secondary"], palette["--bg-card"]),
        ("exited cmd on exited card", palette["--text-secondary"], palette["--workload-exited-bg"]),
        ("exited cmd on input", palette["--text-secondary"], palette["--bg-input"]),
        ("exited pill", palette["--neutral-text"], palette["--neutral-bg"]),
        ("exited stats on exited card", palette["--text-muted"], palette["--workload-exited-bg"]),
        ("frozen toggle", palette["--warn-text"], palette["--warn-bg"]),
        ("disabled clear recent", palette["--text-muted"], palette["--bg-input"]),
        ("idle strip", palette["--text-muted"], palette["--bg-input"]),
        ("expand cue on input", palette["--accent"], palette["--bg-input"]),
    ]
    for label, fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA failure for {label}: {ratio:.2f}:1 < 4.5:1"

    # JS hygiene: zero innerHTML, zero native .title assignments, prototype-safe maps.
    js = js_resp.text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert re.search(r"\.title\s*=", js) is None
    for map_name in (
        "workloadsExpanded",
        "workloadBuffers",
        "workloadFrozen",
        "workloadFrozenSnapshot",
        "workloadScrollTop",
        "workloadLatestAgentPayloads",
    ):
        assert f"{map_name}: Object.create(null)" in js


def test_vm_ring_buffer_burst_ttl_pid_reuse_freeze_clear_expand_and_proto_safety(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, AC-4, AC-5 + GÖDEL Probes: Ring buffer, TTL, reuse, Freeze, proto keys."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

function mkProc(pid, category, command, elapsed = 10) {
  return {
    pid,
    category,
    command,
    elapsed_seconds: elapsed,
    cpu_percent: 12.5,
    mem_percent: 2.3,
  };
}

function mkCtr(id, name, image = "localhost/test:latest") {
  return {
    id,
    names: [name],
    image,
    status: "Up 2m",
    state: "running",
    created: "2026-12-12T18:00:00Z",
  };
}

function mkPayload(procs, ctrs = []) {
  return {
    status: "ok",
    error: null,
    user: "agent",
    pytest_count: procs.filter((p) => p.category === "pytest").length,
    chromium_count: procs.filter((p) => p.category === "chromium").length,
    podman_count: ctrs.length,
    processes_status: "ok",
    podman_status: "ok",
    processes: procs,
    containers: ctrs,
  };
}

function listSummary(listEl) {
  const rows = listEl.querySelectorAll(".workload-item");
  return rows.map((row) => {
    const badges = row.querySelectorAll(".badge");
    const stateBadge = row.querySelector(".workload-state-badge");
    const cmdBtn = row.querySelector(".workload-command");
    const cmdText = row.querySelector(".workload-command-text");
    return {
      status: row.getAttribute("data-workload-status"),
      key: row.getAttribute("data-workload-key"),
      badgeCount: badges.length,
      stateText: stateBadge ? stateBadge.textContent : "",
      cmdText: cmdText ? cmdText.textContent : "",
      cmdTooltip: cmdBtn ? cmdBtn.getAttribute("data-tooltip") : null,
      ariaExpanded: cmdBtn ? cmdBtn.getAttribute("aria-expanded") : null,
    };
  });
}

// 1. Start idle (0)
hq.renderWorkloads(mkPayload([]));
const idleHasStrip = workloadsListEl.querySelectorAll(".workload-idle-strip").length === 1;
const clearDisabledWhenIdle = workloadsClearBtn.disabled;

// 2. Transition 0 -> 1 -> 8 -> 25 -> 0 burst (cap 20, live-first eviction)
const longUnbroken = "uv run pytest --token=" + "X".repeat(420);
hq.renderWorkloads(mkPayload([mkProc(101, "pytest", longUnbroken)]));
const after1 = listSummary(workloadsListEl);

// Expand the 420+ char command in place and verify tooltip stays <= 160 chars
const firstCmdBtn = workloadsListEl.querySelector(".workload-command");
firstCmdBtn.click();
const expandedAfterClick = {
  ariaExpanded: firstCmdBtn.getAttribute("aria-expanded"),
  hasClass: firstCmdBtn.classList.contains("is-expanded"),
  tooltip: firstCmdBtn.getAttribute("data-tooltip"),
};

// Transition 1 -> 8 (PID 101 exits, 8 new live arrive -> 8 live first, 1 exited after)
fakeNowMs += 5000;
const batch8 = Array.from({ length: 8 }, (_, i) =>
  mkProc(200 + i, "pytest", `pytest test_${i}.py`)
);
hq.renderWorkloads(mkPayload(batch8));
const after8 = listSummary(workloadsListEl);

// Scroll preservation check across auto-refresh
workloadsListEl.scrollTop = 74;
fakeNowMs += 2000;
hq.renderWorkloads(mkPayload(batch8));
const scrollPreserved = workloadsListEl.scrollTop;

// Transition 8 -> 25 live burst (must cap to 20 live, evicting exited items first)
fakeNowMs += 2000;
const batch25 = Array.from({ length: 25 }, (_, i) =>
  mkProc(300 + i, "chromium", `chromium --job=${i}`)
);
hq.renderWorkloads(mkPayload(batch25));
const after25 = listSummary(workloadsListEl);

// Transition 25 -> 0 (20 capped entries all become Exited)
fakeNowMs += 1000;
const exitTimestamp = fakeNowMs;
hq.renderWorkloads(mkPayload([]));
const after25To0 = listSummary(workloadsListEl);
const clearEnabledWhenExited = !workloadsClearBtn.disabled;

// 3. Exact 60s TTL boundary: 59,999ms retained -> 60,000ms expired
fakeNowMs = exitTimestamp + 59999;
hq.tickWorkloadExitedAges();
const countAt59999 = workloadsListEl.querySelectorAll(".workload-item").length;
const badgeAt59999 = workloadsListEl.querySelector(".workload-state-badge").textContent;

fakeNowMs = exitTimestamp + 60000;
hq.tickWorkloadExitedAges();
const countAt60000 = workloadsListEl.querySelectorAll(".workload-item").length;
const idleAfterExpiry = workloadsListEl.querySelectorAll(".workload-idle-strip").length === 1;
const clearDisabledAfterExpiry = workloadsClearBtn.disabled;

// 4. PID & container identity reuse + prototype-key safety + XSS text-node safety
const xssCmd = '<img src=x onerror="window.__xss=1"> && pytest safe.py';
const xssCtrName = '<script>window.__xss=2</script>';
hq.renderWorkloads(
  mkPayload(
    [mkProc(500, "pytest", "pytest alpha.py"), mkProc(501, "pytest", xssCmd)],
    [mkCtr("__proto__", "toString"), mkCtr("constructor", xssCtrName)]
  )
);
const xssCmdRendered = listSummary(workloadsListEl).some((r) => r.cmdText === xssCmd);
const xssRawElements = workloadsListEl.querySelectorAll("img, script").length;
const protoPolluted =
  Object.prototype.toString !== Object.prototype.toString || "overview" in Object.prototype;
fakeNowMs += 3000;
// PID 500 exits, then is reused for chromium with DIFFERENT command -> both coexist cleanly
hq.renderWorkloads(mkPayload([mkProc(500, "chromium", "chromium --reused-pid")]));
const afterPidReuse = listSummary(workloadsListEl);

// Same PID 500 + same command revives cleanly without duplicating
fakeNowMs += 2000;
hq.renderWorkloads(
  mkPayload([
    mkProc(500, "pytest", "pytest alpha.py"),
    mkProc(500, "chromium", "chromium --reused-pid"),
  ])
);
const afterPidRevive = listSummary(workloadsListEl);

// 5. Clear recent purges exited entries while keeping live entries
hq.renderWorkloads(mkPayload([mkProc(601, "pytest", "pytest live_only.py")]));
const exitedBeforeClear = listSummary(workloadsListEl).filter((r) => r.status === "exited").length;
workloadsClearBtn.click();
const afterClear = listSummary(workloadsListEl);

// 6. Freeze across multiple polls + Resume catch-up (and Agent tab isolation!)
workloadsFreezeBtn.click();
const frozenBtnState = {
  text: workloadsFreezeBtn.textContent,
  ariaPressed: workloadsFreezeBtn.getAttribute("aria-pressed"),
  listFrozenClass: workloadsListEl.classList.contains("is-frozen"),
};
fakeNowMs += 5000;
hq.renderWorkloads(mkPayload([mkProc(701, "pytest", "pytest during_freeze_1.py")]));
fakeNowMs += 5000;
hq.renderWorkloads(mkPayload([mkProc(702, "chromium", "chromium --during-freeze-2")]));
const whileFrozen = listSummary(workloadsListEl);

// Expand a command while frozen works in-place
const frozenCmdBtn = workloadsListEl.querySelector(".workload-command");
frozenCmdBtn.click();
const expandedWhileFrozen = frozenCmdBtn.getAttribute("aria-expanded");

// Resume reconciles immediately with latest polled snapshot (702 live + 701/601 exited)
workloadsFreezeBtn.click();
const afterResume = listSummary(workloadsListEl);
const resumedBtnState = {
  text: workloadsFreezeBtn.textContent,
  ariaPressed: workloadsFreezeBtn.getAttribute("aria-pressed"),
  listFrozenClass: workloadsListEl.classList.contains("is-frozen"),
};

// 7. Agent tab independent Freeze/Resume + Clear recent + scrollTop preservation
const mkAgent = (role, procs) => ({
  role,
  label: role.toUpperCase(),
  description: `${role} role`,
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1,
  ok_count: 1,
  pass_count: 0,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: "ok",
  latest_run: {
    ts: "2026-12-12T18:00:00Z",
    project: "nostromo-hq",
    role,
    status: "ok",
    notes: "ok",
  },
  runs: [{
    ts: "2026-12-12T18:00:00Z",
    project: "nostromo-hq",
    role,
    status: "ok",
    notes: "ok",
  }],
  is_running: procs.length > 0,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent("dev", [mkProc(901, "pytest", "pytest dev_1.py")]));
const devContainer = hq.els.agentContainers.dev;
const devList1 = devContainer.querySelector(".agent-workloads-list");
devList1.scrollTop = 44;
hq.renderAgentView(mkAgent("dev", [mkProc(901, "pytest", "pytest dev_1.py")]));
const devScrollPreserved = devContainer.querySelector(".agent-workloads-list").scrollTop;

const devFreezeBtn = devContainer.querySelector(".workload-freeze-btn");
devFreezeBtn.click();
const devFrozenOverviewUnfrozen =
  hq.state.workloadFrozen.dev === true && Boolean(hq.state.workloadFrozen.overview) === false;
fakeNowMs += 4000;
hq.renderAgentView(mkAgent("dev", [mkProc(902, "pytest", "pytest dev_2.py")]));
const devWhileFrozen = listSummary(devContainer.querySelector(".agent-workloads-list"));
devContainer.querySelector(".workload-freeze-btn").click();
const devAfterResume = listSummary(devContainer.querySelector(".agent-workloads-list"));

// Global audit: zero [title] attrs and all [data-tooltip] <= 160 chars
const allEls = bodyEl.querySelectorAll("*");
const allNodes = [];
(function walk(n) {
  if (!n || n.nodeType !== 1) return;
  allNodes.push(n);
  for (const c of n.children || []) walk(c);
})(bodyEl);
const nativeTitleCount = allNodes.filter((n) => n.hasAttribute("title") || Boolean(n.title)).length;
const maxTooltipLen = allNodes.reduce(
  (max, n) => Math.max(max, String(n.getAttribute("data-tooltip") || "").length),
  0
);

console.log(JSON.stringify({
  innerHtmlAssignments,
  idleHasStrip,
  clearDisabledWhenIdle,
  after1,
  expandedAfterClick,
  after8Count: after8.length,
  after8LiveCount: after8.filter((r) => r.status === "live").length,
  after8ExitedCount: after8.filter((r) => r.status === "exited").length,
  after8FirstStatus: after8[0].status,
  after8LastStatus: after8[after8.length - 1].status,
  scrollPreserved,
  after25Count: after25.length,
  after25LiveCount: after25.filter((r) => r.status === "live").length,
  after25To0Count: after25To0.length,
  after25To0ExitedCount: after25To0.filter((r) => r.status === "exited").length,
  clearEnabledWhenExited,
  countAt59999,
  badgeAt59999,
  countAt60000,
  idleAfterExpiry,
  clearDisabledAfterExpiry,
  protoPolluted,
  xssCmdRendered,
  xssRawElements,
  afterPidReuseCount: afterPidReuse.length,
  afterPidReuseLiveCmds: afterPidReuse.filter((r) => r.status === "live").map((r) => r.cmdText),
  afterPidReuseExitedCmds: afterPidReuse.filter((r) => r.status === "exited").map((r) => r.cmdText),
  afterPidReviveLiveCount: afterPidRevive.filter((r) => r.status === "live").length,
  exitedBeforeClear,
  afterClearCount: afterClear.length,
  afterClearLiveOnly: afterClear.every((r) => r.status === "live"),
  frozenBtnState,
  whileFrozenCmds: whileFrozen.map((r) => r.cmdText),
  expandedWhileFrozen,
  afterResumeLiveCmds: afterResume.filter((r) => r.status === "live").map((r) => r.cmdText),
  afterResumeExitedCount: afterResume.filter((r) => r.status === "exited").length,
  resumedBtnState,
  devScrollPreserved,
  devFrozenOverviewUnfrozen,
  devWhileFrozenCmds: devWhileFrozen.map((r) => r.cmdText),
  devAfterResumeLiveCmds: devAfterResume.filter((r) => r.status === "live").map((r) => r.cmdText),
  nativeTitleCount,
  maxTooltipLen,
}));
"""
    res = _run_workloads_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert res["nativeTitleCount"] == 0
    assert res["maxTooltipLen"] <= 160
    assert res["idleHasStrip"] is True
    assert res["clearDisabledWhenIdle"] is True

    # 1-item row structure & badge restraint (<= 2 badges per row) + micro-hint tooltip
    assert len(res["after1"]) == 1
    assert res["after1"][0]["badgeCount"] == 2
    assert res["after1"][0]["status"] == "live"
    assert res["after1"][0]["stateText"] == "Live"
    assert res["after1"][0]["cmdTooltip"] == "Click to expand full command"
    assert res["expandedAfterClick"] == {
        "ariaExpanded": "true",
        "hasClass": True,
        "tooltip": "Click to collapse command",
    }

    # 1 -> 8: 8 live first, 1 exited after
    assert res["after8Count"] == 9
    assert res["after8LiveCount"] == 8
    assert res["after8ExitedCount"] == 1
    assert res["after8FirstStatus"] == "live"
    assert res["after8LastStatus"] == "exited"
    assert res["scrollPreserved"] == 74

    # 8 -> 25 -> 0 burst: capped at 20, live-first eviction
    assert res["after25Count"] == 20
    assert res["after25LiveCount"] == 20
    assert res["after25To0Count"] == 20
    assert res["after25To0ExitedCount"] == 20
    assert res["clearEnabledWhenExited"] is True

    # Exact 60s TTL boundary
    assert res["countAt59999"] == 20
    assert res["badgeAt59999"] == "Exited · 59s ago"
    assert res["countAt60000"] == 0
    assert res["idleAfterExpiry"] is True
    assert res["clearDisabledAfterExpiry"] is True

    # PID reuse, XSS text-node rendering & prototype-key safety
    assert res["protoPolluted"] is False
    assert res["xssCmdRendered"] is True
    assert res["xssRawElements"] == 0
    assert res["afterPidReuseLiveCmds"] == ["chromium --reused-pid"]
    assert "pytest alpha.py" in res["afterPidReuseExitedCmds"]
    assert res["afterPidReviveLiveCount"] == 2

    # Clear recent
    assert res["exitedBeforeClear"] >= 1
    assert res["afterClearCount"] == 1
    assert res["afterClearLiveOnly"] is True

    # Freeze across multiple polls + Resume catch-up
    assert res["frozenBtnState"] == {
        "text": "Resume",
        "ariaPressed": "true",
        "listFrozenClass": True,
    }
    assert res["whileFrozenCmds"] == ["pytest live_only.py"]
    assert res["expandedWhileFrozen"] == "true"
    assert res["afterResumeLiveCmds"] == ["chromium --during-freeze-2"]
    assert res["afterResumeExitedCount"] >= 2
    assert res["resumedBtnState"] == {
        "text": "Freeze",
        "ariaPressed": "false",
        "listFrozenClass": False,
    }

    # Agent tab isolation + scroll preservation
    assert res["devScrollPreserved"] == 44
    assert res["devFrozenOverviewUnfrozen"] is True
    assert res["devWhileFrozenCmds"] == ["pytest dev_1.py"]
    assert res["devAfterResumeLiveCmds"] == ["pytest dev_2.py"]


def test_vm_agent_frozen_dom_run_history_update_and_hidden_subview_scroll(
    tmp_path: Path,
) -> None:
    """DEF-1 & DEF-2 regressions: frozen Agent DOM + Run History updates + hidden subview scroll."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkRun = (ts, notes) => ({
  ts,
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes,
});
const mkProc = (pid, cmd) => ({
  pid,
  category: "pytest",
  command: cmd,
  elapsed_seconds: 5,
  cpu_percent: 4.0,
  mem_percent: 1.0,
});
const mkAgent = (procs, runs) => ({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: runs.length,
  ok_count: runs.length,
  pass_count: 0,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: "ok",
  latest_run: runs[0],
  runs,
  is_running: procs.length > 0,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});

const run1 = mkRun("2026-12-12T18:00:00Z", "cycle 1 run");
const run2 = mkRun("2026-12-12T18:05:00Z", "cycle 2 run");

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent([mkProc(101, "pytest wave1.py")], [run1]));

// Transition wave1 to exited while adding wave2 so we have both live + exited
fakeNowMs += 2000;
hq.renderAgentView(mkAgent([mkProc(102, "pytest wave2.py")], [run1]));

const devContainer = hq.els.agentContainers.dev;
const wlListBefore = devContainer.querySelector(".agent-workloads-list");
wlListBefore.scrollTop = 58;
devContainer.querySelector(".workload-freeze-btn").click();
const cmdBefore = wlListBefore.querySelector(".workload-command");

// Poll arrives with new workload AND new Run History row while Frozen
fakeNowMs += 15000;
hq.renderAgentView(mkAgent([mkProc(103, "pytest wave3.py")], [run2, run1]));

const wlListAfterPoll = devContainer.querySelector(".agent-workloads-list");
const cmdAfterPoll = wlListAfterPoll.querySelector(".workload-command");
const historyRowsAfterPoll = devContainer.querySelector("tbody").querySelectorAll("tr").length;

// Switch away to Overview, run another poll, and return to Dev while still Frozen
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderAgentView(mkAgent([mkProc(104, "pytest wave4.py")], [run2, run1]));
hq.setActiveTab("dev", { updateHash: false });

const wlListAfterTabSwitch = devContainer.querySelector(".agent-workloads-list");
const cmdAfterTabSwitch = wlListAfterTabSwitch.querySelector(".workload-command");
const scrollAfterFrozenReturn = wlListAfterTabSwitch.scrollTop;

// Clear recent while Frozen must update DOM to drop exited wave1 while staying frozen
devContainer.querySelector(".workload-clear-btn").click();
const itemsAfterClearWhileFrozen = wlListAfterTabSwitch
  .querySelectorAll(".workload-item")
  .map((el) => ({
    status: el.getAttribute("data-workload-status"),
    cmd: el.querySelector(".workload-command-text").textContent,
  }));
const stillFrozenAfterClear = hq.state.workloadFrozen.dev === true;

// Resume must immediately flush latest background buffer (wave4 live)
devContainer.querySelector(".workload-freeze-btn").click();
const liveCmdsAfterResume = wlListAfterTabSwitch
  .querySelectorAll(".workload-item")
  .filter((el) => el.classList.contains("is-live"))
  .map((el) => el.querySelector(".workload-command-text").textContent);

// Hidden subview scroll: Run History (scrollTop=64) -> Report -> poll -> Run History
wlListAfterTabSwitch.scrollTop = 64;
const viewBtns = devContainer.querySelectorAll(".agent-view-switch-btn");
const reportBtn = viewBtns.find((b) => b.getAttribute("data-agent-view") === "report");
const historyBtn = viewBtns.find((b) => b.getAttribute("data-agent-view") === "history");
reportBtn.click();
fakeNowMs += 15000;
hq.renderAgentView(mkAgent([mkProc(104, "pytest wave4.py")], [run2, run1]));
const savedScrollWhileOnReport = hq.state.workloadScrollTop.dev;
historyBtn.click();
const restoredScrollOnHistory = devContainer.querySelector(".agent-workloads-list").scrollTop;

console.log(JSON.stringify({
  sameListAfterPoll: wlListAfterPoll === wlListBefore,
  sameCmdAfterPoll: cmdAfterPoll === cmdBefore,
  historyRowsAfterPoll,
  sameListAfterTabSwitch: wlListAfterTabSwitch === wlListBefore,
  sameCmdAfterTabSwitch: cmdAfterTabSwitch === cmdBefore,
  scrollAfterFrozenReturn,
  itemsAfterClearWhileFrozen,
  stillFrozenAfterClear,
  liveCmdsAfterResume,
  savedScrollWhileOnReport,
  restoredScrollOnHistory,
}));
"""
    res = _run_workloads_vm_probe(js, body_js)
    assert res["sameListAfterPoll"] is True
    assert res["sameCmdAfterPoll"] is True
    assert res["historyRowsAfterPoll"] == 2
    assert res["sameListAfterTabSwitch"] is True
    assert res["sameCmdAfterTabSwitch"] is True
    assert res["scrollAfterFrozenReturn"] == 58
    assert res["stillFrozenAfterClear"] is True
    assert res["itemsAfterClearWhileFrozen"] == [{"status": "live", "cmd": "pytest wave2.py"}]
    assert res["liveCmdsAfterResume"] == ["pytest wave4.py"]
    assert res["savedScrollWhileOnReport"] == 64
    assert res["restoredScrollOnHistory"] == 64


def _build_demo_dashboard_payload(
    procs: list[ProcessWorkload],
    containers: list[ContainerWorkload] | None = None,
    *,
    dev_procs: list[ProcessWorkload] | None = None,
    dev_running: bool = False,
) -> DashboardPayload:
    ctr_list = containers or []
    dev_proc_list = dev_procs if dev_procs is not None else procs
    run = TelemetryRun(
        ts="2026-12-12T18:00:00Z",
        project="nostromo-hq",
        role="dev",
        status="ok",
        notes="TKT-0020 fixed-height workloads verification",
    )
    agents = [
        AgentProgress(
            role="boss",
            label="Boss",
            description="Orchestrator",
            artifact_filename="SPEC.md",
            total_runs=1,
            ok_count=1,
            success_rate_percent=100.0,
            latest_status="ok",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
        AgentProgress(
            role="ui-designer",
            label="UI-Designer",
            description="Designer",
            artifact_filename="DESIGN.md",
            total_runs=1,
            ok_count=1,
            success_rate_percent=100.0,
            latest_status="ok",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
        AgentProgress(
            role="dev",
            label="Dev",
            description="Developer",
            artifact_filename="DEV_HANDOFF.md",
            total_runs=2,
            ok_count=2,
            success_rate_percent=100.0,
            latest_status="ok",
            latest_run=run,
            runs=[run],
            is_running=dev_running,
            active_stage="DEV" if dev_running else None,
            active_ticket_key="TKT-0020" if dev_running else None,
            workload_categories=["pytest", "chromium", "podman"],
            active_processes=dev_proc_list,
            active_containers=ctr_list,
        ),
        AgentProgress(
            role="qa",
            label="QA",
            description="QA",
            artifact_filename="QA_REPORT.md",
            total_runs=1,
            pass_count=1,
            success_rate_percent=100.0,
            latest_status="pass",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
        AgentProgress(
            role="ui-grader",
            label="UI-Grader",
            description="UI Grader",
            artifact_filename="UI_GRADE.md",
            total_runs=1,
            pass_count=1,
            success_rate_percent=100.0,
            latest_status="pass",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
    ]
    return DashboardPayload(
        generated_at="2026-12-12T18:15:00Z",
        git_commit="e385925",
        metrics=MetricsPayload(
            status="ok",
            uptime_seconds=3600,
            cpu=CpuMetrics(
                load_1m=0.5,
                load_5m=0.4,
                load_15m=0.3,
                running_tasks=1,
                total_tasks=120,
                cpu_count=8,
            ),
            memory=MemoryMetrics(
                total_bytes=16_000_000_000,
                used_bytes=4_000_000_000,
                available_bytes=12_000_000_000,
                free_bytes=10_000_000_000,
                used_percent=25.0,
            ),
            disk=DiskMetrics(
                mount="/",
                total_bytes=100_000_000_000,
                used_bytes=20_000_000_000,
                free_bytes=80_000_000_000,
                used_percent=20.0,
            ),
        ),
        workspaces=WorkspacesPayload(status="ok", workspace_dir="/tmp", projects=[]),
        telemetry=TelemetryPayload(
            status="ok",
            telemetry_file="/tmp/runs.jsonl",
            total_runs=1,
            filtered_runs=1,
            runs=[run],
            available_projects=["nostromo-hq"],
            available_roles=["dev"],
            available_statuses=["ok"],
        ),
        workloads=WorkloadsPayload(
            status="ok",
            user="agent",
            pytest_count=sum(1 for p in procs if p.category == "pytest"),
            chromium_count=sum(1 for p in procs if p.category == "chromium"),
            podman_count=len(ctr_list),
            processes=procs,
            containers=ctr_list,
        ),
        containers=ContainersSnapshot(status="ok", available=True, containers=[]),
        agents=AgentsPayload(status="ok", agents=agents),
        tickets=TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=0,
            tickets=[],
        ),
        crew=CrewRunsPayload(status="ok", runs=[]),
        autopilot=AutopilotStatus(
            status="ok",
            enabled=False,
            paused=True,
            timer_active=False,
            sweep_running=False,
            pause_file="/tmp/paused",
        ),
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch_chromium(playwright_obj: Any, tmp_path: Path) -> Any:
    """Launch headless Chromium, providing a minimal Fontconfig file if none exists."""
    import os

    launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
    launch_env: dict[str, str] | None = None
    if not Path("/etc/fonts/fonts.conf").is_file() and not os.environ.get("FONTCONFIG_FILE"):
        font_dir: Path | None = None
        cache_uv = Path.home() / ".cache" / "uv"
        if cache_uv.is_dir():
            for ttf in cache_uv.glob("**/playwright/**/*.ttf"):
                if ttf.is_file():
                    font_dir = ttf.parent
                    break
        fc_path = tmp_path / "fonts.conf"
        fc_cache = tmp_path / "fc-cache"
        dir_entry = f"  <dir>{font_dir}</dir>\n" if font_dir else ""
        fc_path.write_text(
            '<?xml version="1.0"?>\n'
            '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
            "<fontconfig>\n"
            f"{dir_entry}"
            f"  <cachedir>{fc_cache}</cachedir>\n"
            "</fontconfig>\n",
            encoding="utf-8",
        )
        launch_env = {**os.environ, "FONTCONFIG_FILE": str(fc_path)}

    try:
        return playwright_obj.chromium.launch(args=launch_args, env=launch_env)
    except Exception:
        cache_root = Path.home() / ".cache" / "ms-playwright"
        if cache_root.is_dir():
            for pattern in (
                "chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell",
                "chromium-*/chrome-linux*/chrome",
            ):
                for candidate in sorted(cache_root.glob(pattern), reverse=True):
                    if candidate.is_file():
                        return playwright_obj.chromium.launch(
                            executable_path=str(candidate),
                            headless=True,
                            args=launch_args,
                            env=launch_env,
                        )
        raise


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_playwright_zero_layout_shift_scroll_freeze_clear_and_expand(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """AC-1..AC-6 Playwright proof: 0px CLS on Overview & Agent tabs, expand, Freeze & mobile."""
    sync_api = pytest.importorskip("playwright.sync_api")

    long_token = "uv run pytest tests/test_workloads.py --arg=" + ("A" * 420)
    xss_cmd = '<img src=x onerror="window.__xss=1"> uv run pytest tests/test_xss.py'
    xss_ctr = ContainerWorkload(
        id="deadbeef12345678",
        names=["<script>window.__xss=2</script>"],
        image="localhost/xss-probe:latest",
        status="Up 1m",
        state="running",
        created="2026-12-12T18:00:00Z",
    )
    one_proc = [
        ProcessWorkload(
            pid=999,
            category="pytest",
            command=xss_cmd,
            elapsed_seconds=4,
            cpu_percent=5.0,
            mem_percent=1.0,
        )
    ]
    six_procs = [
        ProcessWorkload(
            pid=1000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=long_token if idx == 0 else f"uv run pytest -q tests/suite_{idx}.py",
            elapsed_seconds=12 + idx,
            cpu_percent=14.2,
            mem_percent=2.1,
        )
        for idx in range(6)
    ]
    eight_procs = [
        ProcessWorkload(
            pid=1500 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/rapid_{idx}.py",
            elapsed_seconds=8 + idx,
            cpu_percent=9.5,
            mem_percent=1.5,
        )
        for idx in range(8)
    ]
    burst_25 = [
        ProcessWorkload(
            pid=2000 + idx,
            category="pytest",
            command=f"uv run pytest -q tests/burst_{idx}.py",
            elapsed_seconds=5 + idx,
            cpu_percent=8.0,
            mem_percent=1.1,
        )
        for idx in range(25)
    ]

    state_box: dict[str, Any] = {
        "payload": _build_demo_dashboard_payload([]),
    }

    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept_dashboard(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "Ephemeral test server failed to start"

    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[str] = []

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on(
                "requestfailed",
                lambda req: failed_requests.append(f"{req.url}: {req.failure}"),
            )

            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-idle-strip")

            def measure_overview() -> dict[str, float]:
                return page.evaluate(
                    """() => {
                        const wlEl = document.getElementById('workloads-list');
                        const wl = wlEl.getBoundingClientRect();
                        const wlHdrEl = document.querySelector('.panel-workloads .panel-header');
                        const wlHdr = wlHdrEl.getBoundingClientRect();
                        const ctr = document.getElementById('panel-containers')
                            .getBoundingClientRect();
                        const tel = document.getElementById('panel-telemetry-title')
                            .getBoundingClientRect();
                        const freeze = document.getElementById('workloads-freeze-btn')
                            .getBoundingClientRect();
                        const clear = document.getElementById('workloads-clear-btn')
                            .getBoundingClientRect();
                        return {
                            wlHeight: Math.round(wl.height),
                            wlHeaderHeight: Math.round(wlHdr.height),
                            containersTop: Math.round(ctr.top + window.scrollY),
                            telemetryTop: Math.round(tel.top + window.scrollY),
                            freezeHeight: Math.round(freeze.height),
                            clearHeight: Math.round(clear.height),
                            scrollWidth: document.documentElement.scrollWidth,
                            innerWidth: window.innerWidth,
                            wlScrollWidth: wlEl.scrollWidth,
                            wlClientWidth: wlEl.clientWidth,
                        };
                    }"""
                )

            base_ov = measure_overview()
            assert base_ov["wlHeight"] == 150
            assert base_ov["scrollWidth"] <= base_ov["innerWidth"]
            if viewport["width"] <= 640:
                assert base_ov["freezeHeight"] >= 34
                assert base_ov["clearHeight"] >= 34

            # Transition 0 -> 1 -> 8 -> 0 rapid transitions + XSS safety -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload(one_proc, [xss_ctr])
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-live")
            m1 = measure_overview()
            assert m1["wlHeight"] == 150
            assert m1["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m1["containersTop"] == base_ov["containersTop"]
            assert m1["telemetryTop"] == base_ov["telemetryTop"]
            assert page.evaluate("() => typeof window.__xss === 'undefined'") is True
            assert page.locator("#workloads-list img, #workloads-list script").count() == 0

            state_box["payload"] = _build_demo_dashboard_payload(eight_procs)
            page.click("#refresh-btn")
            page.wait_for_timeout(150)
            m8 = measure_overview()
            assert m8["wlHeight"] == 150
            assert m8["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m8["containersTop"] == base_ov["containersTop"]
            assert m8["telemetryTop"] == base_ov["telemetryTop"]

            state_box["payload"] = _build_demo_dashboard_payload([])
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-exited")
            m8_0 = measure_overview()
            assert m8_0["wlHeight"] == 150
            assert m8_0["containersTop"] == base_ov["containersTop"]
            assert m8_0["telemetryTop"] == base_ov["telemetryTop"]

            page.click("#workloads-clear-btn")
            page.wait_for_selector("#workloads-list .workload-idle-strip")

            # Transition 0 -> 6 workloads -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload(six_procs)
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-live")
            m6 = measure_overview()
            assert m6["wlHeight"] == 150
            assert m6["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m6["containersTop"] == base_ov["containersTop"]
            assert m6["telemetryTop"] == base_ov["telemetryTop"]
            assert m6["scrollWidth"] <= m6["innerWidth"]

            # Expand 420+ char unbroken token in-viewport -> 0px outer height growth & 0px overflow
            page.locator("#workloads-list .workload-command").first.click()
            assert (
                page.locator("#workloads-list .workload-command").first.get_attribute(
                    "aria-expanded"
                )
                == "true"
            )
            m_exp = measure_overview()
            assert m_exp["wlHeight"] == 150
            assert m_exp["containersTop"] == base_ov["containersTop"]
            assert m_exp["telemetryTop"] == base_ov["telemetryTop"]
            assert m_exp["scrollWidth"] <= m_exp["innerWidth"]
            assert m_exp["wlScrollWidth"] <= m_exp["wlClientWidth"] + 1

            # Scroll preservation across refresh
            page.evaluate("() => { document.getElementById('workloads-list').scrollTop = 64; }")
            page.click("#refresh-btn")
            page.wait_for_timeout(200)
            preserved_scroll = page.evaluate(
                "() => document.getElementById('workloads-list').scrollTop"
            )
            assert preserved_scroll == 64

            # Freeze -> burst 25 -> Resume -> 0px shift & header invariance
            page.click("#workloads-freeze-btn")
            assert page.locator("#workloads-freeze-btn").text_content() == "Resume"
            assert page.locator("#workloads-freeze-btn").get_attribute("aria-pressed") == "true"
            m_frozen = measure_overview()
            assert m_frozen["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m_frozen["containersTop"] == base_ov["containersTop"]
            assert m_frozen["telemetryTop"] == base_ov["telemetryTop"]

            state_box["payload"] = _build_demo_dashboard_payload(burst_25)
            page.click("#refresh-btn")
            page.wait_for_timeout(200)
            # Still frozen at 6 items, while Overview live counter & background polling stay active
            assert page.locator("#workloads-list .workload-item").count() == 6
            assert page.locator("#count-pytest").text_content() == "25"

            # TKT-0034 window scroll preservation across background refresh poll
            page.evaluate("() => { window.scrollTo(0, 120); }")
            win_y_before = page.evaluate("() => Math.round(window.scrollY)")
            assert win_y_before > 0
            page.evaluate("() => { document.getElementById('refresh-btn').click(); }")
            page.wait_for_timeout(150)
            win_y_after = page.evaluate("() => Math.round(window.scrollY)")
            assert abs(win_y_after - win_y_before) <= 2
            page.evaluate("() => { window.scrollTo(0, 0); }")

            # Resume catches up immediately to 20 capped live items
            page.click("#workloads-freeze-btn")
            assert page.locator("#workloads-list .workload-item").count() == 20
            m_resumed = measure_overview()
            assert m_resumed["containersTop"] == base_ov["containersTop"]
            assert m_resumed["telemetryTop"] == base_ov["telemetryTop"]

            # Drop to 0 -> 20 exited retained -> Clear recent -> back to idle, 0px shift throughout
            state_box["payload"] = _build_demo_dashboard_payload([])
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-exited")
            assert page.locator("#workloads-list .workload-item.is-exited").count() == 20
            assert not page.locator("#workloads-clear-btn").is_disabled()
            m_exited = measure_overview()
            assert m_exited["containersTop"] == base_ov["containersTop"]
            assert m_exited["telemetryTop"] == base_ov["telemetryTop"]

            page.click("#workloads-clear-btn")
            page.wait_for_selector("#workloads-list .workload-idle-strip")
            assert page.locator("#workloads-clear-btn").is_disabled()
            m_cleared = measure_overview()
            assert m_cleared["wlHeight"] == 150
            assert m_cleared["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m_cleared["containersTop"] == base_ov["containersTop"]
            assert m_cleared["telemetryTop"] == base_ov["telemetryTop"]

            # Agent tab (Dev -> Run History): Dev retains its own independent 20 exited items.
            # Clear Dev first to verify scope isolation, then test 0 -> 6 -> 0 -> Clear.
            page.click("#tab-dev")
            page.locator("#panel-tab-dev button[data-agent-view='history']").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-exited")
            page.locator("#panel-tab-dev .workload-clear-btn").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-idle-strip")

            def measure_agent() -> dict[str, float]:
                return page.evaluate(
                    """() => {
                        const root = document.getElementById('panel-tab-dev');
                        const wl = root.querySelector('.agent-workloads-list')
                            .getBoundingClientRect();
                        const wlHdr = root.querySelector('.agent-workloads-header')
                            .getBoundingClientRect();
                        const headings = Array.from(
                            root.querySelectorAll('h4.agent-subsection-title')
                        );
                        const runHistH4 = headings.find(
                            (h) => h.textContent.trim() === 'Run History'
                        );
                        const runHistRect = runHistH4.getBoundingClientRect();
                        const table = root.querySelector('table.data-table')
                            .getBoundingClientRect();
                        const freeze = root.querySelector('.workload-freeze-btn')
                            .getBoundingClientRect();
                        const clear = root.querySelector('.workload-clear-btn')
                            .getBoundingClientRect();
                        return {
                            wlHeight: Math.round(wl.height),
                            wlHeaderHeight: Math.round(wlHdr.height),
                            runHistoryTop: Math.round(runHistRect.top + window.scrollY),
                            tableTop: Math.round(table.top + window.scrollY),
                            freezeHeight: Math.round(freeze.height),
                            clearHeight: Math.round(clear.height),
                            scrollWidth: document.documentElement.scrollWidth,
                            innerWidth: window.innerWidth,
                        };
                    }"""
                )

            base_ag = measure_agent()
            assert base_ag["wlHeight"] == 120
            assert base_ag["scrollWidth"] <= base_ag["innerWidth"]
            if viewport["width"] <= 640:
                assert base_ag["freezeHeight"] >= 34
                assert base_ag["clearHeight"] >= 34

            # Transition 0 -> 1 -> 8 -> 0 with is_running toggling on Agent tab -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload(one_proc, dev_running=True)
            page.click("#refresh-btn")
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-live")
            ag1 = measure_agent()
            assert ag1["wlHeight"] == 120
            assert ag1["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag1["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag1["tableTop"] == base_ag["tableTop"]

            state_box["payload"] = _build_demo_dashboard_payload(eight_procs, dev_running=True)
            page.click("#refresh-btn")
            page.wait_for_timeout(150)
            ag8 = measure_agent()
            assert ag8["wlHeight"] == 120
            assert ag8["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag8["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag8["tableTop"] == base_ag["tableTop"]

            # Agent Freeze / Resume header height invariance
            page.locator("#panel-tab-dev .workload-freeze-btn").click()
            ag_frozen = measure_agent()
            assert ag_frozen["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag_frozen["runHistoryTop"] == base_ag["runHistoryTop"]
            page.locator("#panel-tab-dev .workload-freeze-btn").click()

            state_box["payload"] = _build_demo_dashboard_payload(six_procs, dev_running=True)
            page.click("#refresh-btn")
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-live")
            ag6 = measure_agent()
            assert ag6["wlHeight"] == 120
            assert ag6["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag6["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag6["tableTop"] == base_ag["tableTop"]
            assert ag6["scrollWidth"] <= ag6["innerWidth"]

            # Expand 420+ char command inside Agent tab -> 0px shift & 0px overflow
            page.locator("#panel-tab-dev .agent-workloads-list .workload-command").first.click()
            ag_exp = measure_agent()
            assert ag_exp["wlHeight"] == 120
            assert ag_exp["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag_exp["tableTop"] == base_ag["tableTop"]
            assert ag_exp["scrollWidth"] <= ag_exp["innerWidth"]

            # Drop to 0 -> exited -> Clear recent -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload([])
            page.click("#refresh-btn")
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-exited")
            ag0 = measure_agent()
            assert ag0["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag0["tableTop"] == base_ag["tableTop"]

            page.locator("#panel-tab-dev .workload-clear-btn").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-idle-strip")
            ag_cleared = measure_agent()
            assert ag_cleared["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag_cleared["tableTop"] == base_ag["tableTop"]

            # Main-branch parity: TKT-0081 Uber Agent sidebar toggle works cleanly
            page.click("#uber-agent-toggle-btn")
            page.wait_for_selector("#uber-agent-drawer:not(.hidden)")
            assert page.locator("#uber-agent-drawer").is_visible()
            page.click("#uber-agent-close-btn")

            # Global DOM hygiene check: zero [title], all [data-tooltip] <= 160 chars
            dom_audit = page.evaluate(
                """() => {
                    const titles = document.querySelectorAll('[title]').length;
                    const tips = Array.from(document.querySelectorAll('[data-tooltip]'))
                        .map((el) => (el.getAttribute('data-tooltip') || '').length);
                    return { titles, maxTip: tips.length ? Math.max(...tips) : 0 };
                }"""
            )
            assert dom_audit["titles"] == 0
            assert dom_audit["maxTip"] <= 160

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

    assert console_errors == []
    assert page_errors == []
    assert failed_requests == []
