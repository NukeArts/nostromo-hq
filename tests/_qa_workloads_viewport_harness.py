"""QA GÖDEL Check adversarial regression tests for TKT-0020 (Fixed-Height Workloads)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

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
from tests._test_helpers import find_node_binary as _find_node_binary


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
                allow_insecure_bind=True,
            )
        )
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch_chromium(playwright_obj: Any, tmp_path: Path) -> Any:
    launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
    launch_env: dict[str, str] | None = None
    if (
        sys.platform == "linux"
        and not Path("/etc/fonts/fonts.conf").is_file()
        and not any(os.environ.get(name) for name in ("FONTCONFIG_FILE", "FONTCONFIG_PATH"))
    ):
        fc_path = tmp_path / "fonts.conf"
        fc_path.write_text(
            '<?xml version="1.0"?>\n'
            '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
            "<fontconfig>\n"
            "  <dir>/usr/share/fonts</dir>\n"
            "  <dir>/usr/local/share/fonts</dir>\n"
            '  <dir prefix="xdg">fonts</dir>\n'
            '  <cachedir prefix="xdg">fontconfig</cachedir>\n'
            "  <alias><family>sans-serif</family>"
            "<prefer><family>DejaVu Sans</family></prefer></alias>\n"
            "  <alias><family>monospace</family>"
            "<prefer><family>DejaVu Sans Mono</family></prefer></alias>\n"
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


def _require_chromium_glyphs(page: Any) -> None:
    page.evaluate("document.fonts.ready")
    glyph_width = page.evaluate(
        "document.createElement('canvas').getContext('2d').measureText('MMMM').width"
    )
    assert glyph_width >= 10, (
        "Chromium cannot measure text glyphs. Install a usable font such as DejaVu Sans "
        "and DejaVu Sans Mono in a system or XDG font directory (see README Development)."
    )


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
