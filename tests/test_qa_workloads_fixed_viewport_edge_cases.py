"""QA GÖDEL Check adversarial regression tests for TKT-0020 (Fixed-Height Workloads)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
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


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch_chromium(playwright_obj: Any, tmp_path: Path) -> Any:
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


def _build_payload(
    procs: list[ProcessWorkload],
    containers: list[ContainerWorkload] | None = None,
    *,
    dev_running: bool = False,
) -> DashboardPayload:
    ctr_list = containers or []
    run = TelemetryRun(
        ts="2026-12-12T18:00:00Z",
        project="nostromo-hq",
        role="dev",
        status="ok",
        notes="TKT-0020 QA probe",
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
            active_processes=procs,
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
        git_commit="1806f48",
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


def _run_cssom_aware_vm_probe(js: str, body_js: str) -> dict[str, Any]:
    """Run app.js in a Node VM where scrollTop returns 0 inside hidden ancestors (CSSOM View)."""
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
    if (args.length === 0) super(fakeNowMs);
    else super(...args);
  }
  static now() { return fakeNowMs; }
}

function isRendered(node) {
  let cur = node;
  while (cur) {
    if (cur.hidden === true || (cur.classList && cur.classList.contains("hidden"))) {
      return false;
    }
    cur = cur.parentNode;
  }
  return true;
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
    _scrollTop: 0,
    _scrollLeft: 0,
    scrollHeight: 400,
    clientHeight: 120,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get scrollTop() {
      return isRendered(this) ? this._scrollTop : 0;
    },
    set scrollTop(v) {
      const next = Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
      if (isRendered(this)) this._scrollTop = next;
    },
    get scrollLeft() {
      return isRendered(this) ? this._scrollLeft : 0;
    },
    set scrollLeft(v) {
      const next = Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
      if (isRendered(this)) this._scrollLeft = next;
    },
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
      (function markDisconnected(n) {
        n.isConnected = false;
        for (const c of n.children || []) markDisconnected(c);
      })(child);
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        const oldParent = child.parentNode;
        if (oldParent && oldParent !== this && typeof oldParent.removeChild === "function") {
          oldParent.removeChild(child);
        }
        child.parentNode = this;
        child.parentElement = this;
        (function markConnected(n) {
          n.isConnected = true;
          for (const c of n.children || []) markConnected(c);
        })(child);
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
    focus() { documentMock.activeElement = this; },
    closest() { return null; },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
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
  if (trimmed.startsWith(".")) return node.classList.contains(trimmed.slice(1));
  if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
    return node.hasAttribute(trimmed.slice(1, -1));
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

for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const panel = getOrCreateById(`panel-tab-${tab}`);
  if (tab === "overview") panel.appendChild(workloadsPanelEl);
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
  clearInterval(id) { activeIntervals.delete(id); },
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
        f"CSSOM-aware Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_qa_vm_partial_eviction_live_first_and_exited_recency_order(tmp_path: Path) -> None:
    """GÖDEL Probe: 15 live + 10 exited -> keeps all 15 live + 5 most-recently-exited."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkProc = (pid, cmd) => ({
  pid,
  category: "pytest",
  command: cmd,
  elapsed_seconds: 5,
  cpu_percent: 4.0,
  mem_percent: 1.0,
});
const mkPayload = (procs) => ({
  status: "ok", error: null, user: "agent",
  pytest_count: procs.length, chromium_count: 0, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: procs, containers: [],
});

// Wave 1 (oldest): 5 processes run and exit at t+1s
hq.renderWorkloads(mkPayload([1, 2, 3, 4, 5].map((i) => mkProc(100 + i, `old_${i}`))));
fakeNowMs += 1000;
// Wave 2 (newer): 5 processes arrive while wave 1 exits
hq.renderWorkloads(mkPayload([1, 2, 3, 4, 5].map((i) => mkProc(200 + i, `mid_${i}`))));
fakeNowMs += 2000;
// Wave 3: 15 live processes arrive while wave 2 exits -> 15 live + 5 mid + 5 old = 25 total
const live15 = Array.from({ length: 15 }, (_, i) => mkProc(300 + i, `live_${i}`));
hq.renderWorkloads(mkPayload(live15));

const rows = workloadsListEl.querySelectorAll(".workload-item").map((row) => ({
  status: row.getAttribute("data-workload-status"),
  cmd: row.querySelector(".workload-command-text").textContent,
}));

// Verify expanded key pruning when an expanded row is evicted from the ring buffer
const midCmdBtn = workloadsListEl.querySelectorAll(".workload-command")[16];
midCmdBtn.click();
const expandedKeysBeforeEviction = Object.keys(hq.state.workloadsExpanded).length;
fakeNowMs += 1000;
const live20 = Array.from({ length: 20 }, (_, i) => mkProc(400 + i, `burst_${i}`));
hq.renderWorkloads(mkPayload(live20));
const expandedKeysAfterEviction = Object.keys(hq.state.workloadsExpanded).length;

console.log(JSON.stringify({
  total: rows.length,
  liveCmds: rows.filter((r) => r.status === "live").map((r) => r.cmd),
  exitedCmds: rows.filter((r) => r.status === "exited").map((r) => r.cmd),
  first15AllLive: rows.slice(0, 15).every((r) => r.status === "live"),
  last5AllExited: rows.slice(15).every((r) => r.status === "exited"),
  expandedKeysBeforeEviction,
  expandedKeysAfterEviction,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["total"] == 20
    assert res["first15AllLive"] is True
    assert res["last5AllExited"] is True
    assert len(res["liveCmds"]) == 15
    assert sorted(res["exitedCmds"]) == [f"mid_{i}" for i in range(1, 6)]
    assert res["expandedKeysBeforeEviction"] == 1
    assert res["expandedKeysAfterEviction"] == 0


def test_qa_vm_expiry_during_freeze_and_age_ticker_lifecycle(tmp_path: Path) -> None:
    """GÖDEL Probe: Exited items held past 60s while frozen prune on Resume; zero timer leaks."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkPayload = (procs) => ({
  status: "ok", error: null, user: "agent",
  pytest_count: procs.length, chromium_count: 0, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: procs, containers: [],
});

hq.renderWorkloads(mkPayload([{
  pid: 55, category: "pytest", command: "pytest fast.py",
  elapsed_seconds: 1, cpu_percent: 2.0, mem_percent: 0.5,
}]));
const intervalsWhenLiveOnly = activeIntervals.size;

// Process exits -> 1s ticker starts
fakeNowMs += 1000;
hq.renderWorkloads(mkPayload([]));
const intervalsWhenExitedVisible = activeIntervals.size;

// Freeze at t+10s -> ticker stops and badge stays pinned at 10s
fakeNowMs += 10000;
hq.tickWorkloadExitedAges();
workloadsFreezeBtn.click();
const intervalsWhileFrozen = activeIntervals.size;
const frozenBadgeAt10s = workloadsListEl.querySelector(".workload-state-badge").textContent;

// Advance 120s (well past 60s TTL) and tick -> frozen DOM stays pinned at 10s
fakeNowMs += 120000;
hq.tickWorkloadExitedAges();
const frozenBadgeAt130s = workloadsListEl.querySelector(".workload-state-badge").textContent;
const frozenRowCountAt130s = workloadsListEl.querySelectorAll(".workload-item").length;

// Resume -> expired entry is pruned immediately, idle strip rendered, Clear disabled, 0 intervals
workloadsFreezeBtn.click();
const rowCountAfterResume = workloadsListEl.querySelectorAll(".workload-item").length;
const idleAfterResume = workloadsListEl.querySelectorAll(".workload-idle-strip").length === 1;
const clearDisabledAfterResume = workloadsClearBtn.disabled;
const intervalsAfterResume = activeIntervals.size;

// Tab switch away from visible exited Overview scope must stop the 1s ticker
hq.renderWorkloads(mkPayload([{
  pid: 56, category: "pytest", command: "pytest tab_switch.py",
  elapsed_seconds: 1, cpu_percent: 1.0, mem_percent: 0.5,
}]));
fakeNowMs += 1000;
hq.renderWorkloads(mkPayload([]));
const intervalsBeforeTabSwitch = activeIntervals.size;
hq.setActiveTab("dev", { updateHash: false });
const intervalsAfterTabSwitch = activeIntervals.size;
hq.setActiveTab("overview", { updateHash: false });
const intervalsAfterReturn = activeIntervals.size;

console.log(JSON.stringify({
  intervalsWhenLiveOnly,
  intervalsWhenExitedVisible,
  intervalsWhileFrozen,
  frozenBadgeAt10s,
  frozenBadgeAt130s,
  frozenRowCountAt130s,
  rowCountAfterResume,
  idleAfterResume,
  clearDisabledAfterResume,
  intervalsAfterResume,
  intervalsBeforeTabSwitch,
  intervalsAfterTabSwitch,
  intervalsAfterReturn,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["intervalsWhenLiveOnly"] == 0
    assert res["intervalsWhenExitedVisible"] == 1
    assert res["intervalsWhileFrozen"] == 0
    assert res["frozenBadgeAt10s"] == "Exited · 10s ago"
    assert res["frozenBadgeAt130s"] == "Exited · 10s ago"
    assert res["frozenRowCountAt130s"] == 1
    assert res["rowCountAfterResume"] == 0
    assert res["idleAfterResume"] is True
    assert res["clearDisabledAfterResume"] is True
    assert res["intervalsAfterResume"] == 0
    assert res["intervalsBeforeTabSwitch"] == 1
    assert res["intervalsAfterTabSwitch"] == 0
    assert res["intervalsAfterReturn"] == 1


def test_qa_vm_clock_skew_malformed_fields_and_huge_container_tooltip_clamp(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe: Backward clock skew, empty commands, huge container names & <= 2 badges."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const hugeName = "ctr_" + "N".repeat(450);
const hugeImage = "registry.example.com/" + "I".repeat(420) + ":latest";

hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 1, chromium_count: 0, podman_count: 1,
  processes_status: "ok", podman_status: "ok",
  processes: [{
    pid: 77, category: "pytest", command: "",
    elapsed_seconds: 0, cpu_percent: 0, mem_percent: 0,
  }],
  containers: [{
    id: "", names: [hugeName], image: hugeImage,
    status: "", state: "", created: "",
  }],
});

// Exit both, then jump clock BACKWARD by 30s to probe negative elapsed guard
fakeNowMs += 5000;
hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 0, chromium_count: 0, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: [], containers: [],
});
fakeNowMs -= 30000;
hq.tickWorkloadExitedAges();

const rows = workloadsListEl.querySelectorAll(".workload-item").map((row) => {
  const identTip = row.querySelector(".workload-item-ident").getAttribute("data-tooltip") || "";
  const cmdTip = row.querySelector(".workload-command").getAttribute("data-tooltip") || "";
  return {
    badgeCount: row.querySelectorAll(".badge").length,
    stateText: row.querySelector(".workload-state-badge").textContent,
    identTipLen: String(identTip).length,
    cmdTipLen: String(cmdTip).length,
  };
});

console.log(JSON.stringify({ rows, innerHtmlAssignments }));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert len(res["rows"]) == 2
    for row in res["rows"]:
        assert row["badgeCount"] <= 2
        assert row["stateText"] == "Exited · 0s ago"
        assert row["identTipLen"] <= 160
        assert row["cmdTipLen"] <= 160


def test_qa_vm_frozen_agent_workload_dom_preserved_across_poll(tmp_path: Path) -> None:
    """GÖDEL DEF-1 Regression: Freezing an Agent tab must pause DOM updates on polls."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const baseRun = {
  ts: "2026-12-12T18:00:00Z",
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes: "ok",
};
const mkAgent = (procs) => ({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1, ok_count: 1, pass_count: 0, fail_count: 0,
  success_rate_percent: 100.0, latest_status: "ok",
  latest_run: baseRun,
  runs: [baseRun],
  is_running: procs.length > 0,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});
const p1 = [{
  pid: 901, category: "pytest", command: "pytest frozen_target.py",
  elapsed_seconds: 5, cpu_percent: 5, mem_percent: 1,
}];
const p2 = [{
  pid: 902, category: "pytest", command: "pytest next_poll.py",
  elapsed_seconds: 2, cpu_percent: 3, mem_percent: 1,
}];

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent(p1));

const devContainer = hq.els.agentContainers.dev;
devContainer.querySelector(".workload-freeze-btn").click();
const listBefore = devContainer.querySelector(".agent-workloads-list");
const cmdBefore = listBefore.querySelector(".workload-command");
cmdBefore.focus();

// Simulate a 15s background poll arriving while Dev workloads are Frozen
fakeNowMs += 15000;
hq.renderAgentView(mkAgent(p2));

const listAfter = devContainer.querySelector(".agent-workloads-list");
const cmdAfter = listAfter.querySelector(".workload-command");

console.log(JSON.stringify({
  sameListNode: listAfter === listBefore,
  sameCmdNode: cmdAfter === cmdBefore,
  cmdStillConnected: cmdBefore.isConnected,
  focusPreserved: documentMock.activeElement === cmdBefore,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["sameListNode"] is True, (
        "DEF-1: renderAgentView destroyed and recreated .agent-workloads-list while Frozen"
    )
    assert res["sameCmdNode"] is True, (
        "DEF-1: frozen Agent workload command node was detached on poll"
    )
    assert res["cmdStillConnected"] is True
    assert res["focusPreserved"] is True


def test_qa_vm_agent_scroll_preserved_across_hidden_tab_refresh(tmp_path: Path) -> None:
    """GÖDEL DEF-2 Regression: Agent .agent-workloads-list scrollTop survives hidden-tab polls."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const baseRun = {
  ts: "2026-12-12T18:00:00Z",
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes: "ok",
};
const procs = Array.from({ length: 6 }, (_, i) => ({
  pid: 1200 + i, category: "pytest", command: `pytest suite_${i}.py`,
  elapsed_seconds: 10 + i, cpu_percent: 6, mem_percent: 1,
}));
const mkAgent = () => ({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1, ok_count: 1, pass_count: 0, fail_count: 0,
  success_rate_percent: 100.0, latest_status: "ok",
  latest_run: baseRun,
  runs: [baseRun],
  is_running: true,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent());

const devContainer = hq.els.agentContainers.dev;
const list1 = devContainer.querySelector(".agent-workloads-list");
list1.scrollTop = 72;
list1.dispatchEvent({ type: "scroll", target: list1 });
const savedBeforeSwitch = hq.state.workloadScrollTop.dev;

// Switch to Overview (hides #panel-tab-dev so CSSOM scrollTop reads 0), then poll refreshes Dev
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderAgentView(mkAgent());
const savedAfterHiddenPoll = hq.state.workloadScrollTop.dev;

// Switch back to Dev -> scrollTop must be restored to 72
hq.setActiveTab("dev", { updateHash: false });
const restoredScrollTop = devContainer.querySelector(".agent-workloads-list").scrollTop;

console.log(JSON.stringify({
  savedBeforeSwitch,
  savedAfterHiddenPoll,
  restoredScrollTop,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["savedBeforeSwitch"] == 72
    assert res["savedAfterHiddenPoll"] == 72, (
        "DEF-2: renderAgentView overwrote state.workloadScrollTop.dev with 0 while tab was hidden"
    )
    assert res["restoredScrollTop"] == 72


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_qa_playwright_stress_huge_container_3digit_counter_and_keyboard(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """Real Chromium GÖDEL Probe: Huge container overflow, 3-digit counters, keyboard expand."""
    sync_api = pytest.importorskip("playwright.sync_api")

    six_procs = [
        ProcessWorkload(
            pid=1000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/probe_{idx}.py --flag={'Z' * 60}",
            elapsed_seconds=10 + idx,
            cpu_percent=12.0,
            mem_percent=2.0,
        )
        for idx in range(6)
    ]
    huge_ctr = ContainerWorkload(
        id="abcdef0123456789deadbeef",
        names=["container_" + ("X" * 450)],
        image="registry.internal.example.com/org/" + ("Y" * 300) + ":latest",
        status="Up 42 minutes (" + ("S" * 200) + ")",
        state="running",
        created="2026-12-12T18:00:00Z",
    )
    payload_idle = _build_payload([])
    payload_stress = _build_payload(six_procs, [huge_ctr], dev_running=True)
    payload_stress.workloads.pytest_count = 105
    payload_stress.workloads.chromium_count = 12
    payload_stress.workloads.podman_count = 14

    state_box: dict[str, Any] = {"payload": payload_idle}
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-idle-strip")

            base_top = page.evaluate(
                "() => Math.round(document.getElementById('panel-containers')"
                ".getBoundingClientRect().top + window.scrollY)"
            )

            # Jump from 0 -> 105 pytest / 12 chromium / 14 podman + huge container
            state_box["payload"] = payload_stress
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item")

            page.locator("#workloads-list .workload-command").last.click()
            metrics = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    const ctr = document.getElementById('panel-containers');
                    return {
                        docScrollW: document.documentElement.scrollWidth,
                        innerW: window.innerWidth,
                        wlScrollW: wl.scrollWidth,
                        wlClientW: wl.clientWidth,
                        wlHeight: Math.round(wl.getBoundingClientRect().height),
                        containersTop: Math.round(ctr.getBoundingClientRect().top + window.scrollY),
                    };
                }"""
            )
            assert metrics["wlHeight"] == 150
            assert metrics["containersTop"] == base_top
            assert metrics["docScrollW"] <= metrics["innerW"]
            assert metrics["wlScrollW"] <= metrics["wlClientW"] + 1

            # Keyboard Enter / Space toggles aria-expanded on workload command button
            first_cmd = page.locator("#workloads-list .workload-command").first
            first_cmd.focus()
            page.keyboard.press("Enter")
            assert first_cmd.get_attribute("aria-expanded") == "true"
            page.keyboard.press("Space")
            assert first_cmd.get_attribute("aria-expanded") == "false"

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_qa_playwright_frozen_agent_dom_and_hidden_tab_scroll(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """Real Chromium GÖDEL Regression for DEF-1 (Frozen Agent DOM) & DEF-2 (Hidden-tab scroll)."""
    sync_api = pytest.importorskip("playwright.sync_api")

    six_procs = [
        ProcessWorkload(
            pid=1000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/probe_{idx}.py --flag={'Z' * 60}",
            elapsed_seconds=10 + idx,
            cpu_percent=12.0,
            mem_percent=2.0,
        )
        for idx in range(6)
    ]
    other_procs = [
        ProcessWorkload(
            pid=2000 + idx,
            category="pytest",
            command=f"uv run pytest -q tests/new_{idx}.py",
            elapsed_seconds=5 + idx,
            cpu_percent=9.0,
            mem_percent=1.5,
        )
        for idx in range(4)
    ]

    state_box: dict[str, Any] = {"payload": _build_payload(six_procs, dev_running=True)}
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page.add_init_script(
                """
                window.__capturedRefreshCb = null;
                const origSetInterval = window.setInterval.bind(window);
                window.setInterval = (fn, ms, ...rest) => {
                    if (ms >= 5000) window.__capturedRefreshCb = fn;
                    return origSetInterval(fn, ms, ...rest);
                };
                """
            )
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-item")

            # DEF-2: Dev scrollTop must survive Overview-tab background refresh + return
            page.click("#tab-dev")
            page.locator("#panel-tab-dev button[data-agent-view='history']").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item")
            page.evaluate(
                """() => {
                    const el = document.querySelector('#panel-tab-dev .agent-workloads-list');
                    el.scrollTop = 72;
                    el.dispatchEvent(new Event('scroll'));
                }"""
            )
            page.click("#tab-overview")
            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(200)
            page.click("#tab-dev")
            page.wait_for_timeout(100)
            dev_scroll_after = page.evaluate(
                "() => document.querySelector('#panel-tab-dev .agent-workloads-list').scrollTop"
            )
            assert dev_scroll_after == 72, (
                f"DEF-2: Dev scrollTop wiped to {dev_scroll_after} after hidden-tab refresh"
            )

            # DEF-1: Frozen Dev DOM, focus & text selection must survive auto-refresh
            page.locator("#panel-tab-dev .workload-freeze-btn").click()
            page.evaluate(
                """() => {
                    const sel = '#panel-tab-dev .agent-workloads-list .workload-command';
                    const btn = document.querySelector(sel);
                    window.__devBtn = btn;
                    btn.focus();
                    const s = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(btn.querySelector('.workload-command-text'));
                    s.removeAllRanges();
                    s.addRange(range);
                }"""
            )
            state_box["payload"] = _build_payload(other_procs, dev_running=True)
            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(250)
            dev_frozen = page.evaluate(
                """() => {
                    const sel = '#panel-tab-dev .agent-workloads-list .workload-command';
                    return {
                        sameNode: document.querySelector(sel) === window.__devBtn,
                        isConnected: window.__devBtn.isConnected,
                        stillFocused: document.activeElement === window.__devBtn,
                        selLen: window.getSelection().toString().length,
                    };
                }"""
            )
            assert dev_frozen["sameNode"] is True, (
                f"DEF-1: Frozen Dev DOM replaced on auto-refresh: {dev_frozen}"
            )
            assert dev_frozen["isConnected"] is True
            assert dev_frozen["stillFocused"] is True
            assert dev_frozen["selLen"] > 0

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


def test_qa_vm_cycle2_frozen_runs_disclosure_scroll_back_to_zero_and_multi_scope_isolation(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe: Frozen DOM survives Run History disclosure toggle, scroll 64->0,
    and multi-scope (Overview + Dev frozen, QA live) isolation across hidden-tab polls."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkRuns = (count, role) =>
  Array.from({ length: count }, (_, i) => ({
    ts: `2026-12-12T18:${String(i).padStart(2, "0")}:00Z`,
    project: "nostromo-hq",
    role,
    status: "ok",
    notes: `run-${i}`,
  }));

const mkProcs = (prefix, basePid, count) =>
  Array.from({ length: count }, (_, i) => ({
    pid: basePid + i,
    category: i % 2 === 0 ? "pytest" : "chromium",
    command: `uv run pytest tests/${prefix}_${i}.py --token=${"A".repeat(80)}`,
    elapsed_seconds: 10 + i,
    cpu_percent: 8.5,
    mem_percent: 1.5,
  }));

const mkAgent = (role, label, procs, runs) => ({
  role,
  label,
  description: label,
  artifact_filename: role === "dev" ? "DEV_HANDOFF.md" : "QA_REPORT.md",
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

const ovProcs1 = mkProcs("ov_a", 3000, 6);
const ovProcs2 = mkProcs("ov_b", 3100, 3);
const devProcs1 = mkProcs("dev_a", 4000, 6);
const devProcs2 = mkProcs("dev_b", 4100, 2);
const qaProcs1 = mkProcs("qa_a", 5000, 3);
const qaProcs2 = mkProcs("qa_b", 5100, 4);

// 1. Render Overview, scroll to 80px, and Freeze Overview
hq.setActiveTab("overview", { updateHash: false });
hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 3, chromium_count: 3, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: ovProcs1, containers: [],
});
workloadsListEl.scrollTop = 80;
workloadsListEl.dispatchEvent({ type: "scroll", target: workloadsListEl });
hq.toggleWorkloadFreeze("overview");
const ovFirstCmdBefore = workloadsListEl.querySelector(".workload-command");

// 2. Render Dev (12 runs so disclosure bar appears) & QA, open Dev -> Run History
hq.state.agentActiveView.dev = "history";
hq.state.agentActiveView.qa = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent("dev", "Dev", devProcs1, mkRuns(12, "dev")));
hq.renderAgentView(mkAgent("qa", "QA", qaProcs1, mkRuns(2, "qa")));

const devContainer = hq.els.agentContainers.dev;
const qaContainer = hq.els.agentContainers.qa;
const devListBefore = devContainer.querySelector(".agent-workloads-list");
devListBefore.scrollTop = 64;
devListBefore.dispatchEvent({ type: "scroll", target: devListBefore });

// Expand first command, then Freeze Dev
const devCmdBeforeFreeze = devListBefore.querySelector(".workload-command");
devCmdBeforeFreeze.click();
devContainer.querySelector(".workload-freeze-btn").click();
const devCmdFrozen = devListBefore.querySelector(".workload-command");
const devExpandedWhenFrozen = devCmdFrozen.getAttribute("aria-expanded");

// 3. Click "Show all 12 runs" while Dev is Frozen -> calls renderAgentView directly!
const disclosureBtn = devContainer.querySelector(".btn-disclosure");
disclosureBtn.click();
const devTable = devContainer.querySelector(".data-table");
const devRunsAfterDisclosure =
  devTable && devTable.children[1] ? devTable.children[1].children.length : 0;
const sameDevListAfterDisclosure =
  devContainer.querySelector(".agent-workloads-list") === devListBefore;
const sameDevCmdAfterDisclosure =
  devContainer.querySelector(".agent-workloads-list").querySelector(".workload-command") ===
  devCmdFrozen;

// 4. Switch Dev -> Report -> Overview -> poll all 3 scopes -> Dev -> Run History
const devSwitchBtns = devContainer.querySelectorAll(".agent-view-switch-btn");
const devReportBtn = devSwitchBtns[0];
const devHistoryBtn = devSwitchBtns[1];
devReportBtn.click();
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 2, chromium_count: 1, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: ovProcs2, containers: [],
});
hq.renderAgentView(mkAgent("dev", "Dev", devProcs2, mkRuns(13, "dev")));
hq.renderAgentView(mkAgent("qa", "QA", qaProcs2, mkRuns(3, "qa")));

// QA (unfrozen) must immediately reflect qaProcs2 (4 live + 3 exited = 7)
const qaRowsAfterPoll = qaContainer
  .querySelector(".agent-workloads-list")
  .querySelectorAll(".workload-item").length;
const ovSameCmdAfterPoll = workloadsListEl.querySelector(".workload-command") === ovFirstCmdBefore;
const ovScrollAfterReturn = workloadsListEl.scrollTop;

// Resume Overview -> must NOT unfreeze Dev!
hq.toggleWorkloadFreeze("overview");
const devStillFrozenAfterOvResume = Boolean(hq.state.workloadFrozen.dev);

// Return to Dev -> Run History -> frozen DOM & scrollTop 64 must be intact
hq.setActiveTab("dev", { updateHash: false });
devHistoryBtn.click();
const sameDevCmdAfterRoundTrip =
  devContainer.querySelector(".agent-workloads-list").querySelector(".workload-command") ===
  devCmdFrozen;
const devScrollAfterRoundTrip = devContainer.querySelector(".agent-workloads-list").scrollTop;

// 5. Resume Dev, then scroll BACK TO TOP (64 -> 0), switch tab, poll, return -> must stay 0!
devContainer.querySelector(".workload-freeze-btn").click();
const devListLive = devContainer.querySelector(".agent-workloads-list");
devListLive.scrollTop = 0;
devListLive.dispatchEvent({ type: "scroll", target: devListLive });
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderAgentView(mkAgent("dev", "Dev", devProcs2, mkRuns(13, "dev")));
hq.setActiveTab("dev", { updateHash: false });
const devScrollAfterResetToZero = devContainer.querySelector(".agent-workloads-list").scrollTop;

console.log(JSON.stringify({
  devExpandedWhenFrozen,
  devRunsAfterDisclosure,
  sameDevListAfterDisclosure,
  sameDevCmdAfterDisclosure,
  qaRowsAfterPoll,
  ovSameCmdAfterPoll,
  ovScrollAfterReturn,
  devStillFrozenAfterOvResume,
  sameDevCmdAfterRoundTrip,
  devScrollAfterRoundTrip,
  devScrollAfterResetToZero,
  innerHtmlAssignments,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert res["devExpandedWhenFrozen"] == "true"
    assert res["devRunsAfterDisclosure"] == 12
    assert res["sameDevListAfterDisclosure"] is True
    assert res["sameDevCmdAfterDisclosure"] is True
    assert res["qaRowsAfterPoll"] == 7
    assert res["ovSameCmdAfterPoll"] is True
    assert res["ovScrollAfterReturn"] == 80
    assert res["devStillFrozenAfterOvResume"] is True
    assert res["sameDevCmdAfterRoundTrip"] is True
    assert res["devScrollAfterRoundTrip"] == 64
    assert res["devScrollAfterResetToZero"] == 0


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_qa_playwright_cycle2_main_parity_uber_sidebar_window_scroll_and_boss_graph(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """Cycle 2 GÖDEL Probe: TKT-0081 Uber Agent sidebar, TKT-0034 window+viewport scroll,
    TKT-0049 Boss workflow graph, and Clear-recent shrink-then-grow parity in real Chromium."""
    sync_api = pytest.importorskip("playwright.sync_api")

    seven_procs = [
        ProcessWorkload(
            pid=3000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/parity_{idx}.py --arg={'P' * 50}",
            elapsed_seconds=12 + idx,
            cpu_percent=11.0,
            mem_percent=2.0,
        )
        for idx in range(7)
    ]
    one_proc = [seven_procs[0]]
    state_box: dict[str, Any] = {"payload": _build_payload(seven_procs, dev_running=True)}

    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page_errors: list[str] = []
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.add_init_script(
                """
                window.__capturedRefreshCb = null;
                const origSetInterval = window.setInterval.bind(window);
                window.setInterval = (fn, ms, ...rest) => {
                    if (ms >= 5000) window.__capturedRefreshCb = fn;
                    return origSetInterval(fn, ms, ...rest);
                };
                """
            )
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-item")

            # 1. TKT-0081: Open Uber Agent sidebar and verify 0px workload shift & 0px overflow
            page.click("#uber-agent-toggle-btn")
            page.wait_for_timeout(150)
            drawer_open = page.evaluate(
                "() => !document.getElementById('uber-agent-drawer').hidden"
            )
            assert drawer_open is True
            base_with_drawer = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    const ctr = document.getElementById('panel-containers');
                    const tel = document.getElementById('panel-telemetry-title');
                    return {
                        wlH: Math.round(wl.getBoundingClientRect().height),
                        ctrTop: Math.round(ctr.getBoundingClientRect().top + window.scrollY),
                        telTop: Math.round(tel.getBoundingClientRect().top + window.scrollY),
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                    };
                }"""
            )
            assert base_with_drawer["wlH"] == 150
            assert base_with_drawer["overflow"] <= 0

            # Transition 7 -> 1 (6 exited) while Uber Agent sidebar is open
            state_box["payload"] = _build_payload(one_proc, dev_running=True)
            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(200)
            after_with_drawer = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    const ctr = document.getElementById('panel-containers');
                    const tel = document.getElementById('panel-telemetry-title');
                    return {
                        wlH: Math.round(wl.getBoundingClientRect().height),
                        ctrTop: Math.round(ctr.getBoundingClientRect().top + window.scrollY),
                        telTop: Math.round(tel.getBoundingClientRect().top + window.scrollY),
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                    };
                }"""
            )
            assert after_with_drawer["wlH"] == 150
            assert after_with_drawer["ctrTop"] == base_with_drawer["ctrTop"]
            assert after_with_drawer["telTop"] == base_with_drawer["telTop"]
            assert after_with_drawer["overflow"] <= 0

            page.click("#uber-agent-close-btn")
            page.wait_for_timeout(100)

            # 2. TKT-0034: Preserve BOTH window.scrollY and #workloads-list.scrollTop across poll
            page.evaluate(
                """() => {
                    window.scrollTo(0, 140);
                    const wl = document.getElementById('workloads-list');
                    wl.scrollTop = 72;
                    wl.dispatchEvent(new Event('scroll'));
                }"""
            )
            page.wait_for_timeout(50)
            before_scroll = page.evaluate(
                """() => ({
                    winY: Math.round(window.scrollY),
                    wlTop: Math.round(document.getElementById('workloads-list').scrollTop),
                })"""
            )
            assert before_scroll["wlTop"] == 72

            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(200)
            after_scroll = page.evaluate(
                """() => ({
                    winY: Math.round(window.scrollY),
                    wlTop: Math.round(document.getElementById('workloads-list').scrollTop),
                })"""
            )
            assert after_scroll["winY"] == before_scroll["winY"]
            assert after_scroll["wlTop"] == 72

            # 3. Clear recent shrinks 7 -> 1 live row cleanly, disables Clear recent, keeps 150px
            page.click("#workloads-clear-btn")
            page.wait_for_timeout(100)
            cleared = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    return {
                        rows: wl.querySelectorAll('.workload-item').length,
                        liveRows: wl.querySelectorAll('.workload-item.is-live').length,
                        clearDisabled: document.getElementById('workloads-clear-btn').disabled,
                        wlH: Math.round(wl.getBoundingClientRect().height),
                        wlTop: Math.round(wl.scrollTop),
                    };
                }"""
            )
            assert cleared["rows"] == 1
            assert cleared["liveRows"] == 1
            assert cleared["clearDisabled"] is True
            assert cleared["wlH"] == 150
            assert cleared["wlTop"] == 0

            # 4. TKT-0049: Boss tab and workflow graph scaffold mount cleanly with zero errors
            page.click("#tab-boss")
            page.wait_for_selector("#panel-tab-boss:not(.hidden)")
            boss_ok = page.evaluate(
                """() => ({
                    panelVisible: !document.getElementById('panel-tab-boss').hidden,
                    hasGraphNode: Boolean(document.getElementById('boss-workflow-graph')),
                })"""
            )
            assert boss_ok["panelVisible"] is True
            assert boss_ok["hasGraphNode"] is True
            assert page_errors == []

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
