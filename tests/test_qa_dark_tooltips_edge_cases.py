"""QA GÖDEL Check adversarial regression tests for dark-mode tooltips (TKT-0015)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import DashboardSettings, create_app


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
    raise AssertionError("Node.js runtime not found for deterministic QA JS probes")


class _FullHtmlAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title_attrs: list[tuple[str, dict[str, str | None]]] = []
        self.svg_title_tags: int = 0
        self.head_title_tags: int = 0
        self._in_svg = 0
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "svg":
            self._in_svg += 1
        if tag == "title":
            if self._in_svg > 0:
                self.svg_title_tags += 1
            else:
                self.head_title_tags += 1
        if "title" in attr_map:
            self.title_attrs.append((tag, attr_map))
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))

    def handle_endtag(self, tag: str) -> None:
        if tag == "svg" and self._in_svg > 0:
            self._in_svg -= 1


def _run_qa_vm_probe(js: str, body_js: str) -> dict[str, object]:
    """Run full app.js in an adversarial Node VM with realistic CSS shrink-to-fit layout."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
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
    type: "",
    href: "",
    target: "",
    rel: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    _rect: { top: 120, left: 200, bottom: 150, right: 360, width: 160, height: 30 },
    _focusVisible: true,
    _matchesMode: "normal",
    _shrinkToFitLayout: false,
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
    matches(sel) {
      if (this._matchesMode === "throw") {
        throw new Error("Unsupported selector");
      }
      if (sel === ":focus-visible") {
        return Boolean(this._focusVisible);
      }
      return false;
    },
    getBoundingClientRect() {
      if (!this._shrinkToFitLayout) {
        return this._rect;
      }
      // Realistic CSS 2.1 §10.3.7 shrink-to-fit model for position: fixed; left: X; right: auto
      // with max-width: min(360px, calc(100vw - 24px)), padding: 6px 10px, border: 1px,
      // 7.5px average char width, 18px line height.
      const vw = windowMock.innerWidth;
      const curLeft = Number.parseFloat(this.style.left || "0") || 0;
      const curTop = Number.parseFloat(this.style.top || "0") || 0;
      const cssMaxWidth = Math.min(360, vw - 24);
      const availWidth = Math.max(44, Math.min(cssMaxWidth, vw - curLeft));
      const padX = 22;
      const padY = 14;
      const charW = 7.5;
      const lineH = 18;
      const rawLines = String(this.textContent || "").split("\n");
      let totalLines = 0;
      let maxContentW = 0;
      const innerAvail = Math.max(22, availWidth - padX);
      for (const line of rawLines) {
        const prefW = line.length * charW;
        if (prefW <= innerAvail) {
          totalLines += 1;
          maxContentW = Math.max(maxContentW, prefW);
        } else {
          const wrapped = Math.ceil(prefW / innerAvail);
          totalLines += wrapped;
          maxContentW = Math.max(maxContentW, innerAvail);
        }
      }
      totalLines = Math.max(1, totalLines);
      const width = Math.min(availWidth, maxContentW + padX);
      const height = totalLines * lineH + padY;
      return {
        left: curLeft,
        top: curTop,
        right: curLeft + width,
        bottom: curTop + height,
        width,
        height,
      };
    },
  };
  return node;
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

const docListeners = new Map();
const winListeners = new Map();
const bodyEl = createElementMock("body");

const tabButtons = ["overview", "boss", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.className = "tab-btn";
  btn.dataset.tab = tab;
  if (tab !== "overview") {
    const badge = getOrCreateById(`tab-status-${tab}`);
    btn.appendChild(badge);
  }
  byId.set(btn.id, btn);
  bodyEl.appendChild(btn);
  return btn;
});

const documentMock = {
  body: bodyEl,
  activeElement: bodyEl,
  getElementById(id) { return getOrCreateById(id); },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return tabButtons;
    return [];
  },
  createElement(tag) { return createElementMock(tag); },
  createElementNS(_ns, tag) { return createElementMock(tag); },
  createDocumentFragment() {
    const f = createElementMock("#frag");
    f.nodeType = 11;
    return f;
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  addEventListener(type, fn, capture) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push({ fn, capture: Boolean(capture) });
  },
  dispatch(type, evt) {
    for (const entry of docListeners.get(type) || []) entry.fn(evt);
  },
};

const tooltipNode = getOrCreateById("nostromo-tooltip");
tooltipNode.className = "nostromo-tooltip hidden";
tooltipNode.setAttribute("role", "tooltip");
tooltipNode._rect = { top: 0, left: 0, bottom: 32, right: 180, width: 180, height: 32 };
bodyEl.appendChild(tooltipNode);

const liveToggle = getOrCreateById("live-refresh-toggle");
liveToggle.setAttribute("aria-pressed", "true");
liveToggle.setAttribute("aria-label", "Pause auto-refresh");
liveToggle.setAttribute("data-tooltip", "Pause auto-refresh");
const refreshInterval = getOrCreateById("refresh-interval");
refreshInterval.setAttribute("aria-label", "Auto-refresh interval");
refreshInterval.setAttribute("data-tooltip", "Auto-refresh interval");
const refreshBtn = getOrCreateById("refresh-btn");
refreshBtn.setAttribute("aria-label", "Refresh dashboard");
refreshBtn.setAttribute("data-tooltip", "Refresh dashboard (R)");
refreshBtn.setAttribute("aria-keyshortcuts", "r");

function walkElements(node, out = []) {
  if (!node || node.nodeType !== 1) return out;
  out.push(node);
  for (const child of node.children || []) walkElements(child, out);
  return out;
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "setActiveTab('overview', { updateHash: false }); bindEvents(); applyAutoRefreshSchedule(); " +
  "globalThis.__hq = { state, els, renderFooter, renderMetrics, renderWorkspaces, " +
  "renderTelemetry, renderWorkloads, renderAgentView, renderBossActiveCrews, " +
  "renderBossCrewControls, renderBossTicketList, buildActiveCrewSlotCard, " +
  "syncLiveRefreshUi, toggleLiveRefresh, setRefreshIntervalSeconds, setActiveTab, " +
  "setCustomTooltip, showDarkTooltip, hideDarkTooltip, positionDarkTooltip, clearNode, " +
  "handleGlobalKeydown };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);
if (instrumented === js) throw new Error("Failed to instrument app.js boot tail");

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: { replaceState() {} },
  addEventListener(type, fn, capture) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push({ fn, capture: Boolean(capture) });
  },
  dispatch(type, evt) {
    for (const entry of winListeners.get(type) || []) entry.fn(evt);
  },
  setInterval() { return 1; },
  clearInterval() {},
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  URL, URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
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
        f"QA Node VM probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_godel_probe1_full_five_tab_dom_zero_native_title_sweep(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Zero native HTML/SVG/JS title attrs across all 5 tabs & all 20 sites."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    js = client.get("/static/app.js").text

    # Static HTML & SVG <title> audit
    parser = _FullHtmlAuditParser()
    parser.feed(html)
    assert parser.head_title_tags == 1
    assert parser.svg_title_tags == 0
    assert parser.title_attrs == []

    # Static JS audit: zero .title =, setAttribute("title"), or ["title"] = writes
    assert re.search(r"\.title\s*=", js) is None
    assert re.search(r"""setAttribute\(\s*["']title["']""", js) is None
    assert re.search(r"""\[\s*["']title["']\s*\]\s*=""", js) is None

    # Runtime 5-tab sweep: Overview + Boss (Active Crews, stepper, ticket list) + Dev/QA/UI-Grader
    body_js = r"""
const hq = sandbox.__hq;

// Pre-seed a legacy native title attribute to ensure setCustomTooltip strips it cleanly
const legacyNode = createElementMock("span", "legacy-node");
legacyNode.setAttribute("title", "Old Win95 Tooltip");
hq.setCustomTooltip(legacyNode, "New Dark Tooltip");
const legacyTitleStripped =
  !legacyNode.hasAttribute("title") &&
  legacyNode.getAttribute("data-tooltip") === "New Dark Tooltip";

// Overview: footer, metrics (CPU sparkline + cgroup), workspaces, telemetry, workloads
hq.renderFooter({
  git_commit: "7627a5f",
  metrics: { uptime_seconds: 12345, uptime_source: "/proc/uptime" },
});
hq.renderMetrics({
  status: "ok",
  error: null,
  cpu: { load_1m: 1.2, load_5m: 1.0, load_15m: 0.8, core_count: 8, used_percent: 15.0 },
  memory: { total_bytes: 16e9, used_bytes: 8e9, available_bytes: 8e9, used_percent: 50.0 },
  disk: { mount: "/", total_bytes: 100e9, used_bytes: 40e9, free_bytes: 60e9, used_percent: 40.0 },
  cgroup: {
    available: true,
    path: "/sys/fs/cgroup/user.slice",
    memory_current_bytes: 1e9,
    memory_max_bytes: 4e9,
    memory_high_bytes: 3e9,
    memory_used_percent: 25.0,
    cpu_max_cores: 4.0,
    pids_current: 12,
    pids_max: 256,
  },
});
hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 1,
  dirty_projects: 1,
  projects: [{
    name: "nostromo-hq",
    is_git_repo: true,
    branch: "task/TKT-0015-replace-native-browser-title-tooltips-wi",
    dirty: true,
    dirty_files_count: 2,
    last_commit: {
      sha: "7627a5f",
      subject: "Replace native title tooltips",
      author: "agent",
      timestamp: "2026-12-10T01:20:00Z",
    },
    agent_board_files: ["SPEC.md"],
  }],
});
hq.renderTelemetry({
  status: "ok",
  error: null,
  total_runs: 2,
  runs: [
    {
      ts: "2026-12-10T01:20:00Z",
      project: "nostromo-hq",
      role: "dev",
      status: "pass",
      notes: "See [app.js](file:///src/app.js)",
    },
    {
      ts: "2026-12-10T01:25:00Z",
      project: "nostromo-hq",
      role: "qa",
      status: "fail",
      notes: "Check [styles.css](file:///src/styles.css)",
    },
  ],
  filters: { projects: ["nostromo-hq"], roles: ["dev", "qa"], statuses: ["pass", "fail"] },
});
hq.renderWorkloads({
  status: "ok",
  error: null,
  total_active: 2,
  processes: [{
    category: "pytest",
    pid: 5555,
    elapsed_seconds: 10,
    cpu_percent: 10.0,
    mem_percent: 1.0,
    command: "uv run pytest -q",
  }],
  containers: [{
    id: "1234567890abcdef",
    state: "running",
    status: "Up 2m",
    names: ["nostromo-qa-worker"],
    image: "localhost/nostromo:latest",
    created: "2026-12-10",
  }],
});

// Boss tab: Active Crews cards, stepper, bossCrewMeta, bossCrewStatusBadge, ticket list
const activeRun = {
  run_id: "run-15",
  slot: "crew-2",
  slot_label: "Crew 2",
  ticket_key: "TKT-0015",
  ticket_title: "Replace native browser title tooltips",
  project: "nostromo-hq",
  branch: "task/TKT-0015-replace-native-browser-title-tooltips-wi",
  worktree_path: "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0015",
  running: true,
  status: "running",
  stage: "QA",
  cycle: 1,
  origin: "boss-ui",
  started_at: "2026-12-10T01:15:00Z",
  log_tail: ["[QA] Running GÖDEL Check"],
  stage_history: [
    { step: "boss", role: "boss", cycle: 0, status: "passed", started_at: "2026-12-10T01:14:00Z" },
    { step: "dev", role: "dev", cycle: 1, status: "passed", started_at: "2026-12-10T01:16:00Z" },
    { step: "verify", role: "qa", cycle: 1, status: "running", started_at: "2026-12-10T01:25:00Z" },
    {
      step: "verify",
      role: "ui-grader",
      cycle: 1,
      status: "running",
      started_at: "2026-12-10T01:26:00Z",
    },
  ],
};
hq.state.latestCrew = {
  status: "ok",
  max_concurrent_crews: 2,
  runs: [activeRun],
};
const ticketItem = {
  id: 15,
  ticket_key: "TKT-0015",
  title: "Replace native browser title tooltips",
  status: "in_progress",
  type: "task",
  project: "nostromo-hq",
  branch: "task/TKT-0015-replace-native-browser-title-tooltips-wi",
  updated_at: "2026-12-10T01:25:00Z",
};
hq.state.latestTickets = { status: "ok", error: null, tickets: [ticketItem] };
hq.state.selectedBossTicketId = "TKT-0015";
hq.state.selectedBossTicketDetail = ticketItem;
hq.renderBossActiveCrews(hq.state.latestCrew);
hq.renderBossTicketList(hq.state.latestTickets);
hq.renderBossCrewControls(ticketItem);

// All 4 agent tabs: Boss, Dev, QA, UI-Grader
for (const [role, label, artifact] of [
  ["boss", "Boss", "SPEC.md"],
  ["dev", "Dev", "DEV_HANDOFF.md"],
  ["qa", "QA", "QA_REPORT.md"],
  ["ui-grader", "UI-Grader", "UI_GRADE.md"],
]) {
  hq.renderAgentView({
    role,
    label,
    description: `${label} role`,
    artifact_filename: artifact,
    is_running: role === "qa",
    active_ticket_key: role === "qa" ? "TKT-0015" : null,
    active_stage: role === "qa" ? "QA" : null,
    active_cycle: role === "qa" ? 1 : null,
    running_count: role === "qa" ? 1 : 0,
    active_processes: [],
    active_containers: [],
    latest_status: "pass",
    total_runs: 1,
    success_rate_percent: 100.0,
    runs: [],
    artifacts: [{
      project: "nostromo-hq",
      filename: artifact,
      exists: true,
      size_bytes: 80,
      updated_at: "2026-12-10T01:20:00Z",
      preview: `Inspect [app.js](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/app.js)`,
      screenshots: [],
    }],
  });
}

const roots = [
  bodyEl,
  ...Array.from(byId.values()),
];
const allNodes = [];
const seen = new Set();
for (const r of roots) {
  for (const n of walkElements(r)) {
    if (!seen.has(n)) {
      seen.add(n);
      allNodes.push(n);
    }
  }
}

const nativeTitles = allNodes
  .filter((n) => n.hasAttribute("title") || Boolean(n.title))
  .map((n) => ({
    id: n.id,
    tag: n.tagName,
    className: n.className,
    title: n.getAttribute("title"),
  }));
const tooltipNodes = allNodes.filter((n) => n.hasAttribute("data-tooltip"));

console.log(JSON.stringify({
  legacyTitleStripped,
  innerHtmlAssignments,
  totalDomNodes: allNodes.length,
  nativeTitles,
  tooltipNodeCount: tooltipNodes.length,
  hasCpuSparklineTooltip: tooltipNodes.some((n) => n.className.includes("cpu-sparkline-frame")),
  hasCrewStepTooltip: tooltipNodes.some((n) => n.className.includes("crew-step")),
  hasCrewCardTooltip: tooltipNodes.some((n) => n.className.includes("crew-slot-card")),
  hasCrewWorktreeTooltip: tooltipNodes.some((n) => n.className.includes("crew-slot-env")),
  hasTicketBranchTooltip: tooltipNodes.some((n) =>
    (n.getAttribute("data-tooltip") || "").startsWith("Branch:")
  ),
  hasFileChipTooltip: tooltipNodes.some((n) => n.className.includes("md-file-link")),
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["legacyTitleStripped"] is True
    assert res["innerHtmlAssignments"] == 0
    assert res["nativeTitles"] == []
    assert int(res["tooltipNodeCount"]) >= 16
    assert res["hasCpuSparklineTooltip"] is True
    assert res["hasCrewStepTooltip"] is True
    assert res["hasCrewCardTooltip"] is True
    assert res["hasCrewWorktreeTooltip"] is True
    assert res["hasTicketBranchTooltip"] is True
    assert res["hasFileChipTooltip"] is True


def test_godel_probe2_aria_describedby_token_boundary_nested_swap_and_isolation(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Substring-trap aria-describedby tokens, nested triggers & isolation."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

// Substring-trap pre-existing token: "nostromo-tooltip-extra" must NEVER be corrupted
const trapTrigger = createElementMock("button", "trap-trigger");
trapTrigger.setAttribute("aria-describedby", "  nostromo-tooltip-extra\t hint-1  ");
hq.setCustomTooltip(trapTrigger, "Trap tooltip");

// Repeated show on same trigger must NOT duplicate "nostromo-tooltip"
hq.showDarkTooltip(trapTrigger);
hq.showDarkTooltip(trapTrigger);
const trapWhileActive = trapTrigger.getAttribute("aria-describedby");

// Mutating a DIFFERENT inactive trigger must NOT clobber the active tooltip or aria-describedby
const bystander = createElementMock("span", "bystander");
hq.setCustomTooltip(bystander, "Bystander update");
const tipTextStillTrap = tooltipNode.textContent === "Trap tooltip";
const trapStillActiveAria = trapTrigger.getAttribute("aria-describedby");

// Nested triggers (matching Active Crews card -> worktree envEl)
const parentCard = createElementMock("button", "nested-card");
parentCard.setAttribute("aria-describedby", "card-meta");
hq.setCustomTooltip(parentCard, "Card live tooltip");

const childEnv = createElementMock("span", "nested-env");
hq.setCustomTooltip(childEnv, "Worktree path tooltip");
parentCard.appendChild(childEnv);

// Swap trapTrigger -> parentCard -> childEnv -> parentCard -> body
documentMock.dispatch("mouseover", { target: parentCard });
const trapRestoredAfterSwap = trapTrigger.getAttribute("aria-describedby");
const cardAriaOnEnter = parentCard.getAttribute("aria-describedby");

documentMock.dispatch("mouseout", { target: parentCard, relatedTarget: childEnv });
documentMock.dispatch("mouseover", { target: childEnv });
const cardAriaWhenOnChild = parentCard.getAttribute("aria-describedby");
const childAriaWhenOnChild = childEnv.getAttribute("aria-describedby");
const tipTextOnChild = tooltipNode.textContent;

documentMock.dispatch("mouseout", { target: childEnv, relatedTarget: parentCard });
documentMock.dispatch("mouseover", { target: parentCard });
const childAriaAfterBackToCard = childEnv.getAttribute("aria-describedby");
const cardAriaAfterBackToCard = parentCard.getAttribute("aria-describedby");
const tipTextBackOnCard = tooltipNode.textContent;

documentMock.dispatch("mouseout", { target: parentCard, relatedTarget: bodyEl });
const cardAriaAfterLeave = parentCard.getAttribute("aria-describedby");
const hiddenAfterLeave = tooltipNode.classList.contains("hidden");

console.log(JSON.stringify({
  trapWhileActive,
  tipTextStillTrap,
  trapStillActiveAria,
  trapRestoredAfterSwap,
  cardAriaOnEnter,
  cardAriaWhenOnChild,
  childAriaWhenOnChild,
  tipTextOnChild,
  childAriaAfterBackToCard,
  cardAriaAfterBackToCard,
  tipTextBackOnCard,
  cardAriaAfterLeave,
  hiddenAfterLeave,
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["trapWhileActive"] == "nostromo-tooltip-extra hint-1 nostromo-tooltip"
    assert res["tipTextStillTrap"] is True
    assert res["trapStillActiveAria"] == "nostromo-tooltip-extra hint-1 nostromo-tooltip"
    assert res["trapRestoredAfterSwap"] == "nostromo-tooltip-extra hint-1"
    assert res["cardAriaOnEnter"] == "card-meta nostromo-tooltip"
    assert res["cardAriaWhenOnChild"] == "card-meta"
    assert res["childAriaWhenOnChild"] == "nostromo-tooltip"
    assert res["tipTextOnChild"] == "Worktree path tooltip"
    assert res["childAriaAfterBackToCard"] is None
    assert res["cardAriaAfterBackToCard"] == "card-meta nostromo-tooltip"
    assert res["tipTextBackOnCard"] == "Card live tooltip"
    assert res["cardAriaAfterLeave"] == "card-meta"
    assert res["hiddenAfterLeave"] is True


def test_godel_probe3_live_mutation_whitespace_detach_and_tab_teardown(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Live toggle sync, whitespace clear, deep detach & footer uptime teardown."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

// Live-refresh toggle cycle across interval change (15s -> paused -> 30s -> paused)
documentMock.dispatch("focusin", { target: liveToggle });
const initialTip = tooltipNode.textContent;
hq.toggleLiveRefresh();
const paused15Tip = tooltipNode.textContent;
hq.setRefreshIntervalSeconds(30);
const live30Tip = tooltipNode.textContent;
hq.toggleLiveRefresh();
const paused30Tip = tooltipNode.textContent;
const paused30Aria = liveToggle.getAttribute("aria-label");

// Whitespace-only tooltip clears active tooltip & aria-describedby immediately
hq.setCustomTooltip(liveToggle, "   \t\n  ");
const hiddenAfterWhitespace = tooltipNode.classList.contains("hidden");
const ariaAfterWhitespace = liveToggle.getAttribute("aria-describedby");

// Footer uptime: hover while present, then refresh drops uptime_source -> hides + drops tabindex
hq.renderFooter({
  git_commit: "7627a5f",
  metrics: { uptime_seconds: 500, uptime_source: "/proc/uptime" },
});
const footerNode = byId.get("footer-host-uptime");
documentMock.dispatch("mouseover", { target: footerNode });
const footerVisible = !tooltipNode.classList.contains("hidden");
const footerTabindexBefore = footerNode.getAttribute("tabindex");
hq.renderFooter({ git_commit: "7627a5f", metrics: { uptime_seconds: 500, uptime_source: null } });
const footerHiddenAfterDrop = tooltipNode.classList.contains("hidden");
const footerTabindexAfter = footerNode.getAttribute("tabindex");
const footerAriaAfterDrop = footerNode.getAttribute("aria-describedby");

// Deeply nested clearNode(grandparent) teardown
const gp = createElementMock("div", "gp");
const p = createElementMock("div", "p");
const leaf = createElementMock("code", "leaf");
hq.setCustomTooltip(leaf, "/very/deep/path.py");
p.appendChild(leaf);
gp.appendChild(p);
documentMock.dispatch("mouseover", { target: leaf });
const visibleBeforeGrandparentClear = !tooltipNode.classList.contains("hidden");
hq.clearNode(gp);
const hiddenAfterGrandparentClear = tooltipNode.classList.contains("hidden");
const leafAriaAfterGrandparentClear = leaf.getAttribute("aria-describedby");

// Tab switch dismissal cleans aria-describedby too
const tabTrigger = createElementMock("button", "tab-trig");
hq.setCustomTooltip(tabTrigger, "Before tab switch");
documentMock.dispatch("mouseover", { target: tabTrigger });
hq.setActiveTab("qa", { updateHash: false });
const hiddenAfterTabSwitch = tooltipNode.classList.contains("hidden");
const ariaAfterTabSwitch = tabTrigger.getAttribute("aria-describedby");

console.log(JSON.stringify({
  initialTip,
  paused15Tip,
  live30Tip,
  paused30Tip,
  paused30Aria,
  hiddenAfterWhitespace,
  ariaAfterWhitespace,
  footerVisible,
  footerTabindexBefore,
  footerHiddenAfterDrop,
  footerTabindexAfter,
  footerAriaAfterDrop,
  visibleBeforeGrandparentClear,
  hiddenAfterGrandparentClear,
  leafAriaAfterGrandparentClear,
  hiddenAfterTabSwitch,
  ariaAfterTabSwitch,
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["initialTip"] == "Pause auto-refresh"
    assert res["paused15Tip"] == "Resume auto-refresh (15s)"
    assert res["live30Tip"] == "Pause auto-refresh"
    assert res["paused30Tip"] == "Resume auto-refresh (30s)"
    assert res["paused30Aria"] == "Resume auto-refresh (30s)"
    assert res["hiddenAfterWhitespace"] is True
    assert res["ariaAfterWhitespace"] is None
    assert res["footerVisible"] is True
    assert res["footerTabindexBefore"] == "0"
    assert res["footerHiddenAfterDrop"] is True
    assert res["footerTabindexAfter"] is None
    assert res["footerAriaAfterDrop"] is None
    assert res["visibleBeforeGrandparentClear"] is True
    assert res["hiddenAfterGrandparentClear"] is True
    assert res["leafAriaAfterGrandparentClear"] is None
    assert res["hiddenAfterTabSwitch"] is True
    assert res["ariaAfterTabSwitch"] is None


def test_godel_probe4_shrink_to_fit_repositioning_xss_and_viewport_clamping(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4 (DEF-1 Regression): Real CSS shrink-to-fit layout must never breach bounds.

    In real browsers (CSS 2.1 §10.3.7), an auto-width `position: fixed` tooltip measured
    while `style.left` is still stuck near the right edge from a previous tooltip gets
    artificially squeezed to `vw - prevLeft`, then re-expands after repositioning — causing:
      1. Right-edge overflow (`rect.right > vw - 8`, violating AC-5), and
      2. Detached 35px+ vertical floating gaps when moving from right-edge to left-edge triggers.
    `positionDarkTooltip` must reset `tip.style.left = "0px"` and `tip.style.top = "0px"`
    before calling `tip.getBoundingClientRect()`.
    """
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
tooltipNode._shrinkToFitLayout = true;

const xssAndLongPath =
  "<img src=x onerror=alert(1)>/home/agent/workspace/nostromo-hq/" + "seg_".repeat(38) + "file.py";
const mediumSingleLine = "This medium tooltip fits on one line at left 0px";

const results = {};
for (const [label, vw, vh] of [["desktop", 1440, 900], ["mobile", 390, 844]]) {
  windowMock.innerWidth = vw;
  windowMock.innerHeight = vh;

  // Reset tooltip styles for clean start of viewport scenario
  tooltipNode.style.left = "0px";
  tooltipNode.style.top = "0px";

  // 1) Hover right-edge #refresh-btn ("Refresh dashboard (R)")
  refreshBtn._rect = { top: 12, left: vw - 48, bottom: 48, right: vw - 12, width: 36, height: 36 };
  hq.showDarkTooltip(refreshBtn);
  const refreshRect = tooltipNode.getBoundingClientRect();

  // 2) Immediately hover right-side trigger with XSS + 200-char unbroken path
  const rightLong = createElementMock("code", `right-long-${label}`);
  hq.setCustomTooltip(rightLong, xssAndLongPath);
  rightLong._rect = {
    top: 220,
    left: vw - 100,
    bottom: 250,
    right: vw - 16,
    width: 84,
    height: 30,
  };
  hq.showDarkTooltip(rightLong);
  const rightLongRect = tooltipNode.getBoundingClientRect();
  const xssChildren = tooltipNode.children.length;
  const xssExact = tooltipNode.textContent === xssAndLongPath;

  // 3) Hover right-edge #refresh-btn, hide via mouseout, then hover left-side single-line trigger
  hq.showDarkTooltip(refreshBtn);
  hq.hideDarkTooltip();
  const leftTrig = createElementMock("button", `left-trig-${label}`);
  hq.setCustomTooltip(leftTrig, mediumSingleLine);
  leftTrig._rect = { top: 300, left: 20, bottom: 330, right: 100, width: 80, height: 30 };
  hq.showDarkTooltip(leftTrig);
  const leftRect = tooltipNode.getBoundingClientRect();

  // 4) Hover right-edge live toggle with short text, then live-update to longer text!
  liveToggle._rect = { top: 12, left: vw - 92, bottom: 48, right: vw - 12, width: 80, height: 36 };
  hq.setCustomTooltip(liveToggle, "Pause auto-refresh", "Pause auto-refresh");
  hq.showDarkTooltip(liveToggle);
  hq.setCustomTooltip(liveToggle, "Resume auto-refresh (15s)", "Resume auto-refresh (15s)");
  const liveGrowRect = tooltipNode.getBoundingClientRect();

  results[label] = {
    vw,
    vh,
    refreshRightMargin: vw - refreshRect.right,
    rightLong: {
      left: rightLongRect.left,
      right: rightLongRect.right,
      top: rightLongRect.top,
      bottom: rightLongRect.bottom,
      rightMargin: vw - rightLongRect.right,
      xssChildren,
      xssExact,
    },
    leftAfterRightHide: {
      left: leftRect.left,
      top: leftRect.top,
      bottom: leftRect.bottom,
      height: leftRect.height,
      gapAboveTrigger: leftTrig._rect.top - leftRect.bottom,
    },
    liveGrow: {
      left: liveGrowRect.left,
      right: liveGrowRect.right,
      rightMargin: vw - liveGrowRect.right,
      height: liveGrowRect.height,
    },
  };
}

console.log(JSON.stringify({ innerHtmlAssignments, results }));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0

    for viewport_key in ("desktop", "mobile"):
        vp = res["results"][viewport_key]
        assert vp["refreshRightMargin"] >= 8, f"{viewport_key} refresh breached right margin: {vp}"

        rl = vp["rightLong"]
        assert rl["xssChildren"] == 0
        assert rl["xssExact"] is True
        assert rl["left"] >= 8
        assert rl["top"] >= 8
        assert rl["rightMargin"] >= 8, (
            f"DEF-1 ({viewport_key}): right-long tooltip breached 8px right margin after "
            f"right-edge trigger (right={rl['right']}, vw={vp['vw']}, margin={rl['rightMargin']})"
        )

        la = vp["leftAfterRightHide"]
        assert la["left"] >= 8
        assert 7 <= la["gapAboveTrigger"] <= 10, (
            f"DEF-1 ({viewport_key}): left tooltip floated at {la['gapAboveTrigger']}px above "
            f"trigger due to stale right-edge style.left shrink-to-fit measurement"
        )

        lg = vp["liveGrow"]
        assert lg["left"] >= 8
        assert lg["rightMargin"] >= 8, (
            f"DEF-1 ({viewport_key}): live-updated #live-refresh-toggle tooltip breached 8px "
            f"right margin (right={lg['right']}, vw={vp['vw']}, margin={lg['rightMargin']})"
        )


def test_godel_probe5_pointer_touch_focus_visible_and_all_dismissal_modalities(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Capture-phase pointerdown/scroll, focus-visible gating & focusout rules."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

const pointerdownCapture = (docListeners.get("pointerdown") || []).some((e) => e.capture === true);
const scrollCapture = (winListeners.get("scroll") || []).some((e) => e.capture === true);

const trigA = createElementMock("button", "mod-a");
const trigB = createElementMock("button", "mod-b");
const childOfA = createElementMock("span", "mod-a-child");
hq.setCustomTooltip(trigA, "Mod A");
hq.setCustomTooltip(trigB, "Mod B");
trigA.appendChild(childOfA);

// Focus with :focus-visible=true shows tooltip
trigA._focusVisible = true;
documentMock.dispatch("focusin", { target: trigA });
const shownOnKeyFocus = !tooltipNode.classList.contains("hidden");

// focusout to a child inside the SAME trigger keeps tooltip open
documentMock.dispatch("focusout", { target: trigA, relatedTarget: childOfA });
const staysOpenWithinSameTrigger = !tooltipNode.classList.contains("hidden");

// focusout to a DIFFERENT trigger hides cleanly (next focusin decides based on :focus-visible)
documentMock.dispatch("focusout", { target: trigA, relatedTarget: trigB });
const hiddenOnFocusoutToDifferentTrigger = tooltipNode.classList.contains("hidden");
const ariaClearedOnFocusout = trigA.getAttribute("aria-describedby");

// Mouse-focus (:focus-visible=false) on trigB dismisses hovered trigA & stays hidden
documentMock.dispatch("mouseover", { target: trigA });
trigB._focusVisible = false;
documentMock.dispatch("focusin", { target: trigB });
const hiddenOnNonVisibleFocus = tooltipNode.classList.contains("hidden");
const trigAAriaAfterNonVisibleFocus = trigA.getAttribute("aria-describedby");

// pointerdown immediately dismisses hovered tooltip + clears aria-describedby
documentMock.dispatch("mouseover", { target: trigA });
documentMock.dispatch("pointerdown", { target: trigA });
const hiddenOnPointerdown = tooltipNode.classList.contains("hidden");
const ariaAfterPointerdown = trigA.getAttribute("aria-describedby");

// .matches throwing or absent still works cleanly on focusin
trigB._matchesMode = "throw";
documentMock.dispatch("focusin", { target: trigB });
const shownOnMatchesThrow = !tooltipNode.classList.contains("hidden");

windowMock.dispatch("scroll", {});
const hiddenOnScroll = tooltipNode.classList.contains("hidden");

delete trigB.matches;
documentMock.dispatch("focusin", { target: trigB });
const shownWithoutMatches = !tooltipNode.classList.contains("hidden");

windowMock.dispatch("resize", {});
const hiddenOnResize = tooltipNode.classList.contains("hidden");

documentMock.dispatch("mouseover", { target: trigA });
hq.handleGlobalKeydown({ key: "Escape" });
const hiddenOnEscape = tooltipNode.classList.contains("hidden");

console.log(JSON.stringify({
  pointerdownCapture,
  scrollCapture,
  shownOnKeyFocus,
  staysOpenWithinSameTrigger,
  hiddenOnFocusoutToDifferentTrigger,
  ariaClearedOnFocusout,
  hiddenOnNonVisibleFocus,
  trigAAriaAfterNonVisibleFocus,
  hiddenOnPointerdown,
  ariaAfterPointerdown,
  shownOnMatchesThrow,
  hiddenOnScroll,
  shownWithoutMatches,
  hiddenOnResize,
  hiddenOnEscape,
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["pointerdownCapture"] is True
    assert res["scrollCapture"] is True
    assert res["shownOnKeyFocus"] is True
    assert res["staysOpenWithinSameTrigger"] is True
    assert res["hiddenOnFocusoutToDifferentTrigger"] is True
    assert res["ariaClearedOnFocusout"] is None
    assert res["hiddenOnNonVisibleFocus"] is True
    assert res["trigAAriaAfterNonVisibleFocus"] is None
    assert res["hiddenOnPointerdown"] is True
    assert res["ariaAfterPointerdown"] is None
    assert res["shownOnMatchesThrow"] is True
    assert res["hiddenOnScroll"] is True
    assert res["shownWithoutMatches"] is True
    assert res["hiddenOnResize"] is True
    assert res["hiddenOnEscape"] is True


def test_godel_probe6_cache_bust_v13_no_stale_v12_css_balance_and_helper_parity(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6: content-hash cache parity, clean index.html, CSS balance & helper parity."""
    client = _make_client(tmp_path)
    root = client.get("/")
    parser = _FullHtmlAuditParser()
    parser.feed(root.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_v13 = client.get(parser.stylesheets[0])
    css_bare = client.get("/static/styles.css")
    js_v13 = client.get(parser.scripts[0])
    js_bare = client.get("/static/app.js")

    for resp in (root, css_v13, css_bare, js_v13, js_bare):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_bare.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_bare.content).hexdigest()[:8]}"
    )

    assert css_v13.content == css_bare.content
    assert js_v13.content == js_bare.content

    # Source index.html on disk keeps unversioned static asset paths (zero hardcoded ?v= pins)
    index_on_disk = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/index.html"
    assert "?v=" not in index_on_disk.read_text(encoding="utf-8")

    # CSS brace balance, border-box invariant, and no external URLs
    css = css_v13.text
    assert css.count("{") == css.count("}") and css.count("{") > 0
    assert "box-sizing: border-box;" in css
    assert re.search(r"https?://", css) is None

    # All 9 TKT-0016 / TKT-0024 tooltip helper names preserved intact
    js = js_v13.text
    for fn_name in (
        "ensureDarkTooltipElement",
        "hideDarkTooltip",
        "positionDarkTooltip",
        "showDarkTooltip",
        "findTooltipTrigger",
        "setCustomTooltip",
        "initDarkTooltipController",
        "clearNode",
        "handleGlobalKeydown",
    ):
        assert f"function {fn_name}(" in js


def test_godel_probe7_cycle2_pre_measure_reset_order_subpixel_and_extreme_bounds(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7 (Cycle 2): Reset-before-measure order, subpixel math & extreme bounds."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

const observedDuringMeasure = [];
const origGetRect = tooltipNode.getBoundingClientRect.bind(tooltipNode);
let forcedTipRect = null;
tooltipNode.getBoundingClientRect = () => {
  observedDuringMeasure.push({
    left: tooltipNode.style.left,
    top: tooltipNode.style.top,
    text: tooltipNode.textContent,
  });
  if (forcedTipRect) {
    return forcedTipRect;
  }
  return origGetRect();
};

const rightTrig = createElementMock("button", "c2-right");
rightTrig._rect = { top: 20, left: 1396.4, bottom: 56, right: 1432.4, width: 36, height: 36 };
hq.setCustomTooltip(rightTrig, "Refresh dashboard (R)");

const longTrig = createElementMock("button", "c2-long");
longTrig._rect = { top: 180, left: 1396.4, bottom: 212, right: 1432.4, width: 36, height: 32 };
hq.setCustomTooltip(longTrig, "Long tooltip after right-edge trigger");

windowMock.innerWidth = 1440;
windowMock.innerHeight = 900;

// 1. Subpixel fractional width/height near right edge
forcedTipRect = { top: 0, left: 0, width: 213.73, height: 47.89, right: 213.73, bottom: 47.89 };
hq.showDarkTooltip(rightTrig);
const subpixelLeftDesktop = parseFloat(tooltipNode.style.left);
const subpixelTopDesktop = parseFloat(tooltipNode.style.top);
const subpixelRightDesktop = subpixelLeftDesktop + 213.73;

// 2. Direct swap with stale left (~1218px) -> MUST reset to 0px/0px before measuring
forcedTipRect = { top: 0, left: 0, width: 359.6, height: 63.4, right: 359.6, bottom: 63.4 };
hq.showDarkTooltip(longTrig);
const swapRightDesktop = parseFloat(tooltipNode.style.left) + 359.6;

// 3. Live setCustomTooltip update while active -> MUST reset to 0px/0px before measuring
hq.setCustomTooltip(longTrig, "Expanded live tooltip text on right edge");

// 4. hideDarkTooltip() resets style.left and style.top back to 0px
hq.hideDarkTooltip();
const afterHideLeft = tooltipNode.style.left;
const afterHideTop = tooltipNode.style.top;

// 5. Extreme oversized tooltip on mobile clamps safely to margin=8 (never negative)
windowMock.innerWidth = 390;
windowMock.innerHeight = 844;
const mobileTrig = createElementMock("button", "c2-mob");
mobileTrig._rect = { top: 400, left: 340, bottom: 436, right: 376, width: 36, height: 36 };
hq.setCustomTooltip(mobileTrig, "Oversized test");
forcedTipRect = { top: 0, left: 0, width: 420.5, height: 920.5, right: 420.5, bottom: 920.5 };
hq.showDarkTooltip(mobileTrig);
const extremeTop = parseFloat(tooltipNode.style.top);
const extremeLeft = parseFloat(tooltipNode.style.left);

// 6. hideDarkTooltip does not throw even if style property is temporarily absent
const savedStyle = tooltipNode.style;
tooltipNode.style = null;
let hideWithoutStyleThrew = false;
try {
  hq.hideDarkTooltip();
} catch (_err) {
  hideWithoutStyleThrew = true;
}
tooltipNode.style = savedStyle;

console.log(JSON.stringify({
  observedDuringMeasure,
  subpixelLeftDesktop,
  subpixelTopDesktop,
  subpixelRightDesktop,
  swapRightDesktop,
  afterHideLeft,
  afterHideTop,
  extremeTop,
  extremeLeft,
  hideWithoutStyleThrew,
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    measures = res["observedDuringMeasure"]
    assert isinstance(measures, list) and len(measures) == 4
    for entry in measures:
        assert entry["left"] == "0px", f"Expected left='0px' prior to measurement, got {entry}"
        assert entry["top"] == "0px", f"Expected top='0px' prior to measurement, got {entry}"

    assert float(res["subpixelLeftDesktop"]).is_integer()
    assert float(res["subpixelTopDesktop"]).is_integer()
    assert res["subpixelLeftDesktop"] >= 8
    assert res["subpixelRightDesktop"] <= 1440 - 8
    assert res["swapRightDesktop"] <= 1440 - 8
    assert res["afterHideLeft"] == "0px"
    assert res["afterHideTop"] == "0px"
    assert res["extremeTop"] == 8
    assert res["extremeLeft"] == 8
    assert res["hideWithoutStyleThrew"] is False


def test_godel_probe8_cycle2_whitespace_shadowing_and_hostile_event_targets(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 8 (Cycle 2): Whitespace child never shadows parent; non-element targets safe."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

const parentCard = createElementMock("div", "c2-ws-parent");
hq.setCustomTooltip(parentCard, "Parent crew tooltip");
const wsChild = createElementMock("span", "c2-ws-child");
wsChild.setAttribute("data-tooltip", "   \t\n  ");
parentCard.appendChild(wsChild);

const soloWs = createElementMock("button", "c2-ws-solo");
soloWs.setAttribute("data-tooltip", "   \n\t ");

// 1. Hovering whitespace-only child resolves to valid parent tooltip instead of blank box
documentMock.dispatch("mouseover", { target: wsChild });
const childBubblesToParent =
  !tooltipNode.classList.contains("hidden") && tooltipNode.textContent === "Parent crew tooltip";
const parentAriaOnChildHover = parentCard.getAttribute("aria-describedby");

// 2. Moving from parentCard into wsChild keeps parent tooltip open (same resolved trigger)
documentMock.dispatch("mouseout", { target: parentCard, relatedTarget: wsChild });
const staysOpenInsideWsChild =
  !tooltipNode.classList.contains("hidden") && tooltipNode.textContent === "Parent crew tooltip";

// 3. Moving from parentCard to standalone whitespace trigger hides tooltip & cleans parent aria
documentMock.dispatch("mouseout", { target: parentCard, relatedTarget: soloWs });
const hiddenOnMoveToSoloWs = tooltipNode.classList.contains("hidden");
const parentAriaClearedOnSoloWs = parentCard.getAttribute("aria-describedby");

// 4. Direct showDarkTooltip(soloWs) while parentCard active hides, clears aria & resets coords
hq.showDarkTooltip(parentCard);
tooltipNode.style.left = "1280px";
tooltipNode.style.top = "400px";
hq.showDarkTooltip(soloWs);
const directSoloWsHidden = tooltipNode.classList.contains("hidden");
const directSoloWsParentAria = parentCard.getAttribute("aria-describedby");
const directSoloWsResetLeft = tooltipNode.style.left;
const directSoloWsResetTop = tooltipNode.style.top;

// 5. Non-element / hostile event targets never throw
let hostileTargetThrew = false;
try {
  const textNode = { nodeType: 3, parentElement: parentCard, parentNode: parentCard };
  const docNode = { nodeType: 9 };
  for (const target of [null, undefined, textNode, docNode, {}]) {
    documentMock.dispatch("mouseover", { target });
    documentMock.dispatch("mouseout", { target, relatedTarget: null });
    documentMock.dispatch("focusin", { target });
    documentMock.dispatch("focusout", { target, relatedTarget: null });
  }
} catch (_err) {
  hostileTargetThrew = true;
}

console.log(JSON.stringify({
  childBubblesToParent,
  parentAriaOnChildHover,
  staysOpenInsideWsChild,
  hiddenOnMoveToSoloWs,
  parentAriaClearedOnSoloWs,
  directSoloWsHidden,
  directSoloWsParentAria,
  directSoloWsResetLeft,
  directSoloWsResetTop,
  hostileTargetThrew,
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["childBubblesToParent"] is True
    assert res["parentAriaOnChildHover"] == "nostromo-tooltip"
    assert res["staysOpenInsideWsChild"] is True
    assert res["hiddenOnMoveToSoloWs"] is True
    assert res["parentAriaClearedOnSoloWs"] is None
    assert res["directSoloWsHidden"] is True
    assert res["directSoloWsParentAria"] is None
    assert res["directSoloWsResetLeft"] == "0px"
    assert res["directSoloWsResetTop"] == "0px"
    assert res["hostileTargetThrew"] is False


def test_godel_probe9_cycle2_no_ghost_resurrection_and_set_custom_tooltip_edge_values(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 9 (Cycle 2): No ghost resurrection after pointerdown & edge tooltip values."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const toggleBtn = byId.get("live-refresh-toggle");
toggleBtn._rect = { top: 20, left: 200, bottom: 56, right: 270, width: 70, height: 36 };
toggleBtn._focusVisible = true;

// 1. Mouse click sequence: mouseover -> pointerdown (hides) -> click triggers setCustomTooltip
// Tooltip MUST NOT resurrect after pointerdown dismissed it!
documentMock.dispatch("mouseover", { target: toggleBtn });
const shownBeforeClick = !tooltipNode.classList.contains("hidden");
documentMock.dispatch("pointerdown", { target: toggleBtn });
hq.setCustomTooltip(toggleBtn, "Resume auto-refresh (15s)", "Resume auto-refresh (15s)");
const staysHiddenAfterPointerdownUpdate = tooltipNode.classList.contains("hidden");
const attrUpdatedWhileHidden = toggleBtn.getAttribute("data-tooltip");
const ariaLabelUpdatedWhileHidden = toggleBtn.getAttribute("aria-label");
const ariaDescribedByWhileHidden = toggleBtn.getAttribute("aria-describedby");

// 2. Keyboard Space/Enter sequence: focusin (:focus-visible) -> live update without pointerdown
documentMock.dispatch("focusin", { target: toggleBtn });
hq.setCustomTooltip(toggleBtn, "Pause auto-refresh", "Pause auto-refresh");
const visibleAfterKeyboardLiveUpdate = !tooltipNode.classList.contains("hidden");
const textAfterKeyboardLiveUpdate = tooltipNode.textContent;
const describedByAfterKeyboardLiveUpdate = toggleBtn.getAttribute("aria-describedby");

// 3. Edge values: numeric 0, whitespace ariaLabel keeps prior label, multiline preserved
const edgeBtn = createElementMock("button", "c2-edge");
edgeBtn.setAttribute("aria-label", "Preserved label");
hq.setCustomTooltip(edgeBtn, 0, "   ");
const zeroTooltip = edgeBtn.getAttribute("data-tooltip");
const preservedAriaLabel = edgeBtn.getAttribute("aria-label");

hq.setCustomTooltip(edgeBtn, "\n  QA/UI · Cycle 2\nAll 9 probes pass  \n");
const multilineTooltip = edgeBtn.getAttribute("data-tooltip");

console.log(JSON.stringify({
  shownBeforeClick,
  staysHiddenAfterPointerdownUpdate,
  attrUpdatedWhileHidden,
  ariaLabelUpdatedWhileHidden,
  ariaDescribedByWhileHidden,
  visibleAfterKeyboardLiveUpdate,
  textAfterKeyboardLiveUpdate,
  describedByAfterKeyboardLiveUpdate,
  zeroTooltip,
  preservedAriaLabel,
  multilineTooltip,
}));
"""
    res = _run_qa_vm_probe(js, body_js)
    assert res["shownBeforeClick"] is True
    assert res["staysHiddenAfterPointerdownUpdate"] is True
    assert res["attrUpdatedWhileHidden"] == "Resume auto-refresh (15s)"
    assert res["ariaLabelUpdatedWhileHidden"] == "Resume auto-refresh (15s)"
    assert res["ariaDescribedByWhileHidden"] is None
    assert res["visibleAfterKeyboardLiveUpdate"] is True
    assert res["textAfterKeyboardLiveUpdate"] == "Pause auto-refresh"
    assert res["describedByAfterKeyboardLiveUpdate"] == "nostromo-tooltip"
    assert res["zeroTooltip"] == "0"
    assert res["preservedAriaLabel"] == "Preserved label"
    assert res["multilineTooltip"] == "QA/UI · Cycle 2\nAll 9 probes pass"
