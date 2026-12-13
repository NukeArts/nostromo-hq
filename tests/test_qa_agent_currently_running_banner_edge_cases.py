"""Adversarial QA GÖDEL Check regression tests for TKT-0032 (Currently Running Banner)."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import _find_active_crews_for_role, collect_agents
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    TelemetryPayload,
    TicketsOverviewPayload,
    TicketSummary,
    WorkloadsPayload,
    WorkspacesPayload,
)
from tests._static_bundle import (
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src" / "nostromo_hq"


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path.home() / ".local",
        Path("/usr/local"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            if matches:
                return str(matches[0])
    return None


def _make_settings(tmp_path: Path) -> DashboardSettings:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_text("", encoding="utf-8")
    return DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=telemetry_file,
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )


def _empty_sources(settings: DashboardSettings) -> dict[str, Any]:
    return {
        "workspaces": WorkspacesPayload(
            status="ok",
            workspace_dir=str(settings.workspace_dir),
            total_projects=0,
            dirty_projects=0,
            projects=[],
        ),
        "telemetry": TelemetryPayload(
            status="ok",
            telemetry_file=str(settings.telemetry_file),
            runs=[],
        ),
        "workloads": WorkloadsPayload(
            status="ok",
            user="agent",
            processes=[],
            containers=[],
        ),
    }


def _make_ticket(
    *,
    ticket_id: int,
    ticket_key: str,
    title: str,
    project: str = "nostromo-hq",
    status: str = "in_progress",
    branch: str | None = None,
) -> TicketSummary:
    return TicketSummary(
        id=ticket_id,
        ticket_key=ticket_key,
        project=project,
        type="feature",
        title=title,
        description="Details",
        status=status,
        branch=branch,
        created_at="2026-12-10T05:00:00+01:00",
        updated_at="2026-12-10T06:00:00+01:00",
    )


def _srgb_channel(hex_pair: str) -> float:
    c = int(hex_pair, 16) / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    fg = fg_hex.lstrip("#")
    bg = bg_hex.lstrip("#")
    l1 = (
        0.2126 * _srgb_channel(fg[0:2])
        + 0.7152 * _srgb_channel(fg[2:4])
        + 0.0722 * _srgb_channel(fg[4:6])
    )
    l2 = (
        0.2126 * _srgb_channel(bg[0:2])
        + 0.7152 * _srgb_channel(bg[2:4])
        + 0.0722 * _srgb_channel(bg[4:6])
    )
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Control-char-only inputs, Unicode preservation, bool/zero/float rejection
# ---------------------------------------------------------------------------


def test_godel_control_char_only_unicode_boolean_and_zero_cycle_sanitization(
    tmp_path: Path,
) -> None:
    """Control-char-only fields backfill cleanly; Unicode survives; bool/0/float rejected."""
    settings = _make_settings(tmp_path)
    sources = _empty_sources(settings)

    run_ctrl_only = CrewRunInfo.model_construct(
        ticket_id=False,  # type: ignore[arg-type]
        ticket_key="  tkt-0032  ",
        project="   ",
        status="running",
        started_at="2026-12-10T06:00:00+01:00",
        stage_started_at="2026-12-10T06:01:00+01:00",
        crew_id="Crew 1",
        source="autopilot",
        active_roles=["dev"],
        current_stage="DEV-C1",
        current_cycle=True,  # type: ignore[arg-type]
        max_cycles=0,
        stage_history=[
            CrewStageStep.model_construct(
                stage="DEV-C1",
                role="dev",
                step="dev",
                cycle=False,  # type: ignore[arg-type]
                status="running",
                started_at="   ",
            )
        ],
        title="\x00\x07\r\n\t\x1f",
        branch="\x1b\x00\n\x7f  ",
    )
    run_unicode_boss = CrewRunInfo.model_construct(
        ticket_id=44,
        ticket_key="TKT-0044",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:02:00+01:00",
        stage_started_at="2026-12-10T06:03:00+01:00",
        crew_id="Crew 2",
        source="ui",
        active_roles=["boss", "ui-designer"],
        current_stage="BOSS-PLAN+UI-DESIGNER",
        current_cycle=2,
        max_cycles=2.5,  # type: ignore[arg-type]
        stage_history=[],
        title="Fix 🚀\x00 Banner —\n日本語\tテスト",
        branch="feat/TKT-0044-日本語\x07",
    )

    tickets = TicketsOverviewPayload(
        status="ok",
        source="http://127.0.0.1:8081",
        total=1,
        tickets=[
            _make_ticket(
                ticket_id=32,
                ticket_key="  TKT-0032 ",
                project="nostromo-hq",
                title="Backfilled\x00 Title\tAfter\nControl-Only",
                branch="\x00feat/TKT-0032-clean\x07",
            )
        ],
    )

    payload = collect_agents(
        settings,
        crew=CrewRunsPayload(status="ok", runs=[run_ctrl_only, run_unicode_boss]),
        tickets=tickets,
        **sources,
    )
    assert payload.status == "ok"

    dev = next(a for a in payload.agents if a.role == "dev")
    assert len(dev.active_crews) == 1
    d = dev.active_crews[0]
    assert d.ticket_key == "tkt-0032"
    assert d.ticket_id == 32
    assert d.project == "nostromo-hq"
    assert d.title == "Backfilled Title After Control-Only"
    assert d.branch == "feat/TKT-0032-clean"
    assert d.cycle is None
    assert d.max_cycles is None
    # Blank step.started_at falls back to run.stage_started_at
    assert d.stage_started_at == "2026-12-10T06:01:00+01:00"

    boss = next(a for a in payload.agents if a.role == "boss")
    assert len(boss.active_crews) == 1
    b = boss.active_crews[0]
    assert b.title == "Fix 🚀 Banner — 日本語 テスト"
    assert b.branch == "feat/TKT-0044-日本語"
    assert b.stage == "BOSS-PLAN"
    assert b.cycle is None  # pre-cycle role never carries numeric cycle
    assert b.max_cycles is None  # float rejected

    designer = next(a for a in payload.agents if a.role == "ui-designer")
    assert len(designer.active_crews) == 1
    assert designer.active_crews[0].stage == "UI-DESIGNER"
    assert designer.active_crews[0].cycle is None


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Parallel QA + UI-Grader stage_started_at & Duplicate Merge Symmetry
# ---------------------------------------------------------------------------


def test_godel_parallel_qa_ui_grader_stage_started_at_and_duplicate_merge_symmetry() -> None:
    """Parallel roles get independent stage_started_at; duplicate merges are order-independent."""
    parallel_run = CrewRunInfo(
        ticket_id=55,
        ticket_key="TKT-0055",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:00:00+01:00",
        stage_started_at="2026-12-10T06:04:00+01:00",
        crew_id="Crew 1",
        source="autopilot",
        active_roles=["qa", "ui-grader"],
        current_stage="QA-C2+UI-GRADER-C2",
        current_cycle=2,
        max_cycles=3,
        title="Parallel Verification Run",
        branch="feat/TKT-0055-parallel",
        stage_history=[
            CrewStageStep(
                stage="QA-C2",
                role="qa",
                step="verify",
                cycle=2,
                status="running",
                started_at="2026-12-10T06:05:10+01:00",
            ),
            CrewStageStep(
                stage="UI-GRADER-C2",
                role="ui-grader",
                step="verify",
                cycle=2,
                status="running",
                started_at="2026-12-10T06:06:45+01:00",
            ),
        ],
    )
    completed_noise = CrewRunInfo(
        ticket_id=999,
        ticket_key="TKT-0055",
        project="wrong-project",
        status="succeeded",
        started_at="2026-12-09T01:00:00+01:00",
        crew_id="Crew 2",
        source="cli",
        active_roles=["qa", "ui-grader"],
        current_stage="QA-C1",
        current_cycle=1,
        max_cycles=3,
        title="Succeeded Historical Run Must Be Ignored",
        branch="feat/old-branch",
    )
    failed_noise = CrewRunInfo(
        ticket_id=998,
        ticket_key="TKT-0055",
        project="wrong-project-2",
        status="failed",
        started_at="2026-12-09T02:00:00+01:00",
        crew_id="Crew 2",
        source="cli",
        active_roles=["qa", "ui-grader"],
        current_stage="QA-C1",
        current_cycle=1,
        max_cycles=3,
        title="Failed Historical Run Must Be Ignored",
        branch="feat/failed-branch",
    )

    crew = CrewRunsPayload(status="ok", runs=[completed_noise, failed_noise, parallel_run])
    qa_crews = _find_active_crews_for_role(crew, "qa")
    uig_crews = _find_active_crews_for_role(crew, "ui-grader")

    assert len(qa_crews) == 1
    assert qa_crews[0].stage == "QA-C2"
    assert qa_crews[0].cycle == 2
    assert qa_crews[0].stage_started_at == "2026-12-10T06:05:10+01:00"
    assert qa_crews[0].title == "Parallel Verification Run"

    assert len(uig_crews) == 1
    assert uig_crews[0].stage == "UI-GRADER-C2"
    assert uig_crews[0].cycle == 2
    assert uig_crews[0].stage_started_at == "2026-12-10T06:06:45+01:00"

    # Symmetry check: two equal-rank duplicate runs with complementary ticket_id & max_cycles
    dup_a = CrewRunInfo.model_construct(
        ticket_id=None,
        ticket_key="TKT-0060",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:00:00+01:00",
        stage_started_at="2026-12-10T06:01:00+01:00",
        crew_id="Crew 1",
        source="autopilot",
        active_roles=["dev"],
        current_stage="DEV-C1",
        current_cycle=1,
        max_cycles=None,
        stage_history=[],
        title="Complementary Merge",
        branch="feat/TKT-0060",
    )
    dup_b = CrewRunInfo.model_construct(
        ticket_id=60,
        ticket_key="tkt-0060",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:00:00+01:00",
        stage_started_at="2026-12-10T06:01:00+01:00",
        crew_id="Crew 1",
        source="autopilot",
        active_roles=["dev"],
        current_stage="DEV-C1",
        current_cycle=1,
        max_cycles=4,
        stage_history=[],
        title="Complementary Merge",
        branch="feat/TKT-0060",
    )
    for ordering in ([dup_a, dup_b], [dup_b, dup_a]):
        merged = _find_active_crews_for_role(CrewRunsPayload(status="ok", runs=ordering), "dev")
        assert len(merged) == 1
        assert merged[0].ticket_id == 60
        assert merged[0].max_cycles == 4
        assert merged[0].title == "Complementary Merge"
        assert merged[0].branch == "feat/TKT-0060"


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Offline Tickets Service Parity Between /api/agents & /api/dashboard
# ---------------------------------------------------------------------------


def test_godel_offline_tickets_parity_between_api_agents_and_api_dashboard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When tickets API is down, /api/agents and /api/dashboard stay ok with identical crews."""
    crew_payload = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        runs=[
            CrewRunInfo(
                ticket_id=32,
                ticket_key="TKT-0032",
                project="nostromo-hq",
                status="running",
                started_at="2026-12-10T06:00:00+01:00",
                stage_started_at="2026-12-10T06:02:00+01:00",
                crew_id="Crew 2",
                source="autopilot",
                active_roles=["dev"],
                current_stage="DEV-C1",
                current_cycle=1,
                max_cycles=3,
                title="Crew-Sourced Title Survives Offline Tickets",
                branch="feat/TKT-0032-offline",
            )
        ],
    )
    offline_tickets = TicketsOverviewPayload(
        status="unavailable",
        error="Connection refused",
        source="http://127.0.0.1:8081",
        tickets=[],
    )

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.CrewManager.list_runs",
        lambda self: crew_payload,
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _settings: offline_tickets,
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _settings: WorkloadsPayload(status="ok", user="agent"),
    )

    client = TestClient(create_app(_make_settings(tmp_path)))
    agents_resp = client.get("/api/agents")
    dash_resp = client.get("/api/dashboard")
    assert agents_resp.status_code == 200
    assert dash_resp.status_code == 200

    agents_json = agents_resp.json()
    dash_json = dash_resp.json()

    assert agents_json["status"] == "ok"
    assert agents_json["error"] is None
    assert dash_json["agents"]["status"] == "ok"
    assert dash_json["tickets"]["status"] == "unavailable"

    dev_a = next(a for a in agents_json["agents"] if a["role"] == "dev")
    dev_d = next(a for a in dash_json["agents"]["agents"] if a["role"] == "dev")
    assert dev_a["active_crews"] == dev_d["active_crews"]
    assert dev_a["active_crews"][0]["title"] == "Crew-Sourced Title Survives Offline Tickets"
    assert dev_a["active_crews"][0]["branch"] == "feat/TKT-0032-offline"


# ---------------------------------------------------------------------------
# GÖDEL Probes 4, 5, 6: Node/DOM Runtime Edge Cases
# ---------------------------------------------------------------------------


def _run_node_harness(tmp_path: Path, test_body_js: str) -> str:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for DOM runtime tests"

    client = TestClient(create_app(_make_settings(tmp_path)))
    app_js = client.get("/static/app.js").text
    app_js_file = tmp_path / "app_v19.js"
    app_js_file.write_text(app_js, encoding="utf-8")

    harness = (
        r"""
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
    renderAgents,
    renderAgentView,
    renderCrewRuns,
    renderBossTicketsOverview,
    refreshDashboard,
    setActiveTab,
    formatAgentRunningStageLabel,
    formatElapsedFromIso,
    syncAgentElapsedTicker,
    stopAgentElapsedTicker,
    tickAgentRunningElapsed,
    showDarkTooltip,
  };
})();`
);
assert(patchedJs.includes("window.__hq ="), "Failed to expose __hq hook");

const byId = new Map();
const allTabButtons = [];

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
        if (force) classes.add(n); else classes.delete(n);
        return Boolean(force);
      },
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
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
    setAttribute(k, v) {
      const s = String(v);
      attrMap.set(k, s);
      if (k === "id") { this.id = s; byId.set(s, this); }
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = s;
      }
    },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    hasAttribute(k) { return attrMap.has(k); },
    removeAttribute(k) { attrMap.delete(k); },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    click() {
      for (const fn of listeners.get("click") || []) fn({ target: this, preventDefault() {} });
    },
    focus() {},
    scrollIntoView() {},
    querySelector(sel) { return findAll(this, (n) => matchesSel(n, sel))[0] || null; },
    querySelectorAll(sel) { return findAll(this, (n) => matchesSel(n, sel)); },
    getBoundingClientRect() {
      return { top: 0, left: 0, bottom: 20, right: 100, width: 100, height: 20 };
    },
  };
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      node.dataset[camel] = String(v);
    }
  }
  if (id) byId.set(id, node);
  return node;
}

function matchesSel(node, sel) {
  if (!node || node.nodeType !== 1) return false;
  if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
  if (sel.startsWith("#")) return node.id === sel.slice(1);
  return node.tagName.toLowerCase() === sel.toLowerCase();
}

function findAll(root, pred, out = []) {
  if (!root || !root.children) return out;
  for (const child of root.children) {
    if (child.nodeType === 1) {
      if (pred(child)) out.push(child);
      findAll(child, pred, out);
    }
  }
  return out;
}

const ids = [
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "boss-agent-details",
  "boss-agent-details-meta", "overview-active-crews", "overview-active-crews-badge",
  "overview-active-crews-notice", "overview-active-crews-grid", "boss-active-crews",
  "boss-tickets-panel", "boss-tickets-summary", "boss-tickets-status-badge",
  "boss-tickets-notice", "boss-tickets-status-bar", "boss-ticket-list",
  "boss-ticket-list-disclosure", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-dialogue-empty", "boss-dialogue-detail",
  "boss-ticket-key", "boss-ticket-project", "boss-ticket-type", "boss-ticket-status",
  "boss-ticket-title", "boss-ticket-branch-row", "boss-start-crew-btn", "boss-reopen-ticket-btn",
  "boss-crew-skip-ui", "boss-crew-meta", "boss-crew-status-badge", "boss-crew-stepper",
  "boss-crew-stepper-list", "boss-crew-friction", "boss-crew-friction-label",
  "boss-crew-friction-text", "boss-crew-friction-actions", "boss-crew-notice",
  "boss-crew-log-box", "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-ticket-description", "boss-ticket-description-actions", "boss-dialogue-mode-chat",
  "boss-dialogue-mode-all", "boss-dialogue-heading", "boss-dialogue-count",
  "boss-dialogue-disclosure-bar", "boss-dialogue-thread", "boss-dialogue-error",
  "boss-dialogue-form", "boss-dialogue-role", "boss-ask-reasoning-btn",
  "boss-dialogue-mode-write", "boss-dialogue-mode-preview", "boss-dialogue-input",
  "boss-dialogue-preview", "boss-dialogue-submit-btn",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice", "telemetry-table-body",
  "telemetry-disclosure-bar", "filter-project", "filter-role", "filter-crew", "filter-status",
  "filter-reset-btn", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman",
  "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];
for (const id of ids) mkEl("div", id);
byId.get("boss-tickets-panel").setAttribute("data-mobile-view", "list");

const mockBody = mkEl("body", "body");
mockBody.appendChild(byId.get("nostromo-tooltip"));
byId.get("nostromo-tooltip").classList.add("hidden");
for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const btn = mkEl("button", `tab-${tab}`, "tab-btn", { "data-tab": tab });
  const badge = mkEl("span", `tab-status-${tab}`, "badge badge-neutral tab-badge");
  btn.appendChild(badge);
  allTabButtons.push(btn);
}

let nowMs = Date.parse("2026-12-10T06:16:00+01:00");
class MockDate extends Date {
  constructor(...args) {
    if (args.length === 0) super(nowMs);
    else super(...args);
  }
  static now() { return nowMs; }
}

let nextTimerId = 1;
const activeIntervals = new Map();
let totalIntervalsCreated = 0;
function fakeSetInterval(fn, ms) {
  const id = nextTimerId++;
  totalIntervalsCreated += 1;
  activeIntervals.set(id, { fn, ms });
  return id;
}
function fakeClearInterval(id) {
  activeIntervals.delete(id);
}

let viewportWidth = 1440;
const mockTicketDetails = new Map();
const fetchedUrls = [];
let mockDashboardResponse = null;

const sandbox = {
  console,
  URLSearchParams,
  Date: MockDate,
  Math,
  Number,
  String,
  Array,
  Object,
  Set,
  Map,
  RegExp,
  Promise,
  Error,
  setTimeout,
  clearTimeout,
  setInterval: fakeSetInterval,
  clearInterval: fakeClearInterval,
  window: {
    get innerWidth() { return viewportWidth; },
    innerHeight: 900,
    scrollY: 0,
    scrollTo() {},
    location: { hash: "#dev" },
    history: {
      replaceState(_s, _t, url) { sandbox.window.location.hash = String(url || ""); },
    },
    setInterval: fakeSetInterval,
    clearInterval: fakeClearInterval,
    addEventListener() {},
    matchMedia(q) {
      return { matches: q.includes("767px") && viewportWidth <= 767 };
    },
  },
  document: {
    body: mockBody,
    getElementById(id) { return byId.get(id) || null; },
    querySelectorAll(sel) {
      if (sel === ".tab-btn[data-tab]") return allTabButtons;
      return [];
    },
    querySelector() { return null; },
    createElement(tag) { return mkEl(tag); },
    createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
    createDocumentFragment() {
      return {
        nodeType: 11,
        children: [],
        appendChild(c) { this.children.push(c); return c; },
      };
    },
    addEventListener() {},
  },
  fetch: async (url) => {
    fetchedUrls.push(String(url));
    if (String(url).startsWith("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => mockDashboardResponse };
    }
    const m = String(url).match(/^\/api\/tickets\/([^?]+)/);
    if (m) {
      const tid = decodeURIComponent(m[1]);
      const detail = mockTicketDetails.get(tid);
      if (detail) return { ok: true, status: 200, json: async () => detail };
      return { ok: false, status: 404, json: async () => ({ detail: "Not found" }) };
    }
    throw new Error(`Unexpected fetch URL: ${url}`);
  },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

vm.createContext(sandbox);
vm.runInContext(patchedJs, sandbox);
const hq = sandbox.window.__hq;

function makeAgent(role, label, filename, activeCrews) {
  return {
    role,
    label,
    description: `${label} role`,
    artifact_filename: filename,
    latest_status: "ok",
    is_running: activeCrews.length > 0,
    active_ticket_key: activeCrews[0] ? activeCrews[0].ticket_key : null,
    active_cycle: activeCrews[0] ? activeCrews[0].cycle : null,
    active_stage: activeCrews[0] ? activeCrews[0].stage : null,
    active_crews: activeCrews,
    total_runs: 1,
    ok_count: 1,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: {
      ts: "2026-12-10T05:30:00+01:00",
      project: "nostromo-hq",
      role,
      status: "ok",
      notes: "Completed earlier",
      crew: "Crew 1",
    },
    runs: [],
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
}

(async () => {
"""
        + test_body_js
        + r"""
  console.log("GODEL_NODE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(app_js_file)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"Node GÖDEL test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "GODEL_NODE_OK" in proc.stdout
    return proc.stdout


def test_godel_runtime_clock_skew_partial_completion_and_self_healing_ticker(
    tmp_path: Path,
) -> None:
    """Future skew crosses into past; partial idle keeps ticker alive; DOM removal self-heals."""
    _run_node_harness(
        tmp_path,
        r"""
  // Future started_at (+5s ahead of nowMs) -> clamps to "0s", never negative
  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", []),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", []),
      makeAgent("qa", "QA", "QA_REPORT.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0032",
          title: "Future Clock Skew Probe",
          project: "nostromo-hq",
          stage: "QA-C1",
          cycle: 1,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T06:16:05+01:00",
        },
      ]),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0032",
          title: "Parallel Grader Probe",
          project: "nostromo-hq",
          stage: "UI-GRADER-C1",
          cycle: 1,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-99-99T99:99:99Z", // malformed -> fall back to stage_started_at
          stage_started_at: "2026-12-10T06:15:30+01:00", // 30s ago
        },
      ]),
    ],
  });

  const qaElapsed = hq.els.agentContainers.qa.querySelector(".agent-running-elapsed");
  const uigElapsed = hq.els.agentContainers["ui-grader"].querySelector(".agent-running-elapsed");
  assert.strictEqual(qaElapsed.textContent, "0s");
  assert.strictEqual(uigElapsed.textContent, "30s");
  assert.strictEqual(activeIntervals.size, 1);

  // Advance clock +8s: future timestamp crosses into past (3s), uig becomes 38s, same DOM node
  const timerFn = Array.from(activeIntervals.values())[0].fn;
  nowMs += 8000;
  timerFn();
  assert.strictEqual(hq.els.agentContainers.qa.querySelector(".agent-running-elapsed"), qaElapsed);
  assert.strictEqual(qaElapsed.textContent, "3s");
  assert.strictEqual(uigElapsed.textContent, "38s");

  // Partial completion: QA finishes (idle), UI-Grader still running -> interval MUST stay alive
  hq.renderAgentView(makeAgent("qa", "QA", "QA_REPORT.md", []));
  assert.strictEqual(hq.els.agentContainers.qa.querySelector(".agent-running-strip"), null);
  assert.strictEqual(activeIntervals.size, 1, "Interval must survive while UI-Grader still active");

  // Advance +2s: UI-Grader still ticks cleanly
  nowMs += 2000;
  timerFn();
  assert.strictEqual(uigElapsed.textContent, "40s");

  // Self-healing probe: corrupt data-started-at out-of-band -> next tick self-terminates timer
  uigElapsed.setAttribute("data-started-at", "corrupted-non-iso");
  timerFn();
  assert.strictEqual(
    activeIntervals.size,
    0,
    "Ticker must self-terminate when no valid nodes remain"
  );

  // NaN / Infinity safety on formatElapsedFromIso
  assert.strictEqual(hq.formatElapsedFromIso("2026-12-10T06:15:00+01:00", NaN), "—");
  assert.strictEqual(hq.formatElapsedFromIso("2026-12-10T06:15:00+01:00", Infinity), "—");
  assert.strictEqual(hq.formatElapsedFromIso(null, nowMs), "—");
  assert.strictEqual(hq.formatElapsedFromIso(12345, nowMs), "—");
""",
    )


def test_godel_runtime_refresh_dashboard_hydration_and_no_interval_accumulation(
    tmp_path: Path,
) -> None:
    """refreshDashboard() hydrates crew state before renderAgents and never leaks intervals."""
    _run_node_harness(
        tmp_path,
        r"""
  mockDashboardResponse = {
    generated_at: "2026-12-10T06:16:00+01:00",
    git_commit: "80bedbf",
    metrics: {
      status: "ok",
      source: "host",
      cpu_percent: 12.0,
      memory_percent: 30.0,
      disk_percent: 25.0,
    },
    workspaces: {
      status: "ok",
      workspace_dir: "/ws",
      total_projects: 0,
      dirty_projects: 0,
      projects: [],
    },
    telemetry: { status: "ok", telemetry_file: "/runs.jsonl", total_runs: 0, runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    tickets: {
      status: "unavailable",
      error: "offline",
      source: "http://127.0.0.1:8081",
      total: 0,
      by_status: {},
      projects: [],
      tickets: [],
    },
    crew: {
      status: "ok",
      max_concurrent_crews: 2,
      runs: [
        {
          ticket_id: 32,
          ticket_key: "TKT-0032",
          project: "nostromo-hq",
          status: "running",
          crew_id: "Crew 2",
          source: "autopilot",
          title: "Hydrated From Crew On First Poll",
          branch: "feat/TKT-0032-hydrated",
          started_at: "2026-12-10T06:14:00+01:00",
        },
      ],
    },
    agents: {
      status: "ok",
      agents: [
        makeAgent("boss", "Boss", "SPEC.md", []),
        makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
        makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
          {
            crew_id: "Crew 2",
            ticket_key: "TKT-0032",
            ticket_id: null,
            title: null, // must hydrate from data.crew.runs on very first refreshDashboard()
            project: null,
            branch: null,
            stage: "DEV-C1",
            cycle: 1,
            max_cycles: 3,
            source: null,
            started_at: null,
            stage_started_at: null,
          },
        ]),
        makeAgent("qa", "QA", "QA_REPORT.md", []),
        makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
      ],
    },
  };

  await hq.refreshDashboard();
  const row = hq.els.agentContainers.dev.querySelector(".agent-running-row");
  assert(row !== null, "Strip must render on first refreshDashboard");
  assert.strictEqual(
    row.querySelector(".agent-running-title").textContent,
    "Hydrated From Crew On First Poll"
  );
  assert.strictEqual(
    row.querySelector(".agent-running-branch").textContent,
    "feat/TKT-0032-hydrated"
  );
  assert.strictEqual(row.querySelector(".agent-running-elapsed").textContent, "2m 0s");
  assert.strictEqual(row.querySelectorAll(".badge").length, 2);
  assert.strictEqual(
    hq.els.agentContainers.dev.querySelector(".agent-running-header").querySelectorAll(".badge").length,
    0
  );
  // Zero raw enum tokens in visible stage label
  assert.strictEqual(row.querySelector(".agent-running-stage").textContent, "Dev · C1/3");
  assert(!row.querySelector(".agent-running-stage").textContent.includes("DEV-C1"));

  assert.strictEqual(activeIntervals.size, 1);
  const createdAfterFirstPoll = totalIntervalsCreated;

  // Simulate two more 15s dashboard polls -> must NOT spawn duplicate intervals
  await hq.refreshDashboard();
  await hq.refreshDashboard();
  assert.strictEqual(activeIntervals.size, 1);
  assert.strictEqual(totalIntervalsCreated, createdAfterFirstPoll);
""",
    )


def test_godel_runtime_jump_to_boss_ticket_id_fallback_desktop_mobile_and_boss_self_jump(
    tmp_path: Path,
) -> None:
    """Jump-to-Boss handles ticket_id fallback, desktop vs mobile, and Boss 2-crew."""
    _run_node_harness(
        tmp_path,
        r"""
  // Ticket 42 is NOT in state.latestTickets, only reachable via /api/tickets/42
  mockTicketDetails.set("42", {
    id: 42,
    ticket_key: "TKT-0042",
    project: "nostromo-hq",
    type: "bug",
    title: "Ticket Absent From Cached Overview",
    description: "Fetched directly by ticket_id",
    status: "in_progress",
    branch: "fix/tkt-0042",
    created_at: "2026-12-10T05:00:00+01:00",
    updated_at: "2026-12-10T06:00:00+01:00",
    context: [],
  });
  mockTicketDetails.set("101", {
    id: 101,
    ticket_key: "TKT-0101",
    project: "nostromo-hq",
    type: "feature",
    title: "Boss Plan Ticket",
    description: "Plan phase",
    status: "open",
    branch: null,
    created_at: "2026-12-10T05:00:00+01:00",
    updated_at: "2026-12-10T06:00:00+01:00",
    context: [],
  });
  mockTicketDetails.set("102", {
    id: 102,
    ticket_key: "TKT-0102",
    project: "nostromo-hq",
    type: "feature",
    title: "Boss Ship Ticket",
    description: "Ship phase",
    status: "in_review",
    branch: "feat/tkt-0102",
    created_at: "2026-12-10T05:00:00+01:00",
    updated_at: "2026-12-10T06:00:00+01:00",
    context: [],
  });

  const cachedTickets = [];
  for (let i = 1; i <= 10; i += 1) {
    cachedTickets.push({
      id: i,
      ticket_key: `TKT-00${String(i).padStart(2, "0")}`,
      project: "nostromo-hq",
      type: "feature",
      title: `Filler Ticket ${i}`,
      description: "Filler",
      status: "done",
      branch: null,
      created_at: "2026-12-10T05:00:00+01:00",
      updated_at: "2026-12-10T06:00:00+01:00",
    });
  }
  cachedTickets.push(mockTicketDetails.get("101"), mockTicketDetails.get("102"));
  hq.state.latestTickets = {
    status: "ok",
    source: "http://127.0.0.1:8081",
    total: cachedTickets.length,
    by_status: { open: 1, in_progress: 0, in_review: 1, blocked: 0, done: 10 },
    projects: ["nostromo-hq"],
    tickets: cachedTickets,
  };

  const longBranch = "feat/TKT-0042-" + "very-long-unbroken-branch-name-".repeat(5);
  const xss = '<img src=x onerror=alert(1)>';

  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", [
        {
          crew_id: "Crew 2",
          ticket_key: "TKT-0102",
          ticket_id: 102,
          title: "Boss Ship Ticket",
          project: "nostromo-hq",
          branch: "feat/tkt-0102",
          stage: "BOSS-SHIP",
          cycle: null,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T06:10:00+01:00",
        },
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0101",
          ticket_id: 101,
          title: "Boss Plan Ticket",
          project: "nostromo-hq",
          branch: null,
          stage: "BOSS-PLAN",
          cycle: null,
          max_cycles: 3,
          source: "ui",
          started_at: "2026-12-10T06:12:00+01:00",
        },
      ]),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0042",
          ticket_id: 42,
          title: `${xss} Absent From List`,
          project: "nostromo-hq",
          branch: longBranch,
          stage: "DEV-C1",
          cycle: 1,
          max_cycles: 3,
          source: "cli",
          started_at: "2026-12-10T06:13:00+01:00",
        },
      ]),
      makeAgent("qa", "QA", "QA_REPORT.md", []),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
    ],
  });

  // 1. Mobile click on ticket absent from state.latestTickets -> falls back to ticket_id 42
  viewportWidth = 390;
  hq.setActiveTab("dev");
  const devRow = hq.els.agentContainers.dev.querySelector(".agent-running-row");
  assert.strictEqual(
    findAll(devRow, (n) => n.tagName === "IMG" || n.tagName === "SCRIPT").length,
    0
  );
  assert.strictEqual(devRow.querySelector(".agent-running-branch").textContent, longBranch);
  assert.strictEqual(devRow.hasAttribute("title"), false);

  // Open dark tooltip properly before click to ensure click hides it and clears aria-describedby
  hq.showDarkTooltip(devRow);
  assert.strictEqual(byId.get("nostromo-tooltip").classList.contains("hidden"), false);
  devRow.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert.strictEqual(String(hq.state.selectedBossTicketId), "42");
  assert(
    fetchedUrls.includes("/api/tickets/42"),
    "Must fetch /api/tickets/42 via ticket_id fallback"
  );
  assert.strictEqual(byId.get("boss-tickets-panel").getAttribute("data-mobile-view"), "detail");
  assert.strictEqual(byId.get("nostromo-tooltip").classList.contains("hidden"), true);
  assert.strictEqual(devRow.hasAttribute("aria-describedby"), false);

  // 2. Desktop click on 2 simultaneous crews inside #boss tab itself
  viewportWidth = 1440;
  byId.get("boss-tickets-panel").setAttribute("data-mobile-view", "list");
  hq.state.bossTicketStatusFilter = "done";
  hq.state.bossTicketsExpanded = false;

  const bossRows = hq.els.agentContainers.boss.querySelectorAll(".agent-running-row");
  assert.strictEqual(bossRows.length, 2);
  assert.strictEqual(bossRows[0].getAttribute("data-crew-slot"), "Crew 1");
  assert.strictEqual(bossRows[0].querySelector(".agent-running-stage").textContent, "Boss · Plan");
  assert.strictEqual(bossRows[1].getAttribute("data-crew-slot"), "Crew 2");
  assert.strictEqual(bossRows[1].querySelector(".agent-running-stage").textContent, "Boss · Ship");
  assert.strictEqual(bossRows[0].querySelectorAll(".badge").length, 2);
  assert.strictEqual(bossRows[1].querySelectorAll(".badge").length, 2);

  // Desktop click Crew 1 -> selects 101, clears filter, expands list, stays list view
  bossRows[0].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(String(hq.state.selectedBossTicketId), "101");
  assert.strictEqual(hq.state.bossTicketStatusFilter, "");
  assert.strictEqual(hq.state.bossTicketsExpanded, true);
  assert.strictEqual(byId.get("boss-tickets-panel").getAttribute("data-mobile-view"), "list");

  // Click Crew 2 on desktop -> independently selects 102
  bossRows[1].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(String(hq.state.selectedBossTicketId), "102");
""",
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 7: Exhaustive CSS Contrast, Touch Targets, Reduced Motion & Cache Hygiene
# ---------------------------------------------------------------------------


def test_godel_static_css_v19_contrast_reduced_motion_and_touch_target_contracts(
    tmp_path: Path,
) -> None:
    """Verify full contrast matrix (hover/focus), touch heights, reduced motion & hash parity."""
    client = TestClient(create_app(_make_settings(tmp_path)))
    root = client.get("/")
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", root.text)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", root.text)
    assert css_match is not None
    assert js_match is not None

    css_v19 = client.get(css_match.group(0))
    css_raw = client.get("/static/styles.css")
    js_v19 = client.get(js_match.group(0))
    js_raw = client.get("/static/app.js")

    for resp in (root, css_v19, css_raw, js_v19, js_raw):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert css_v19.content == css_raw.content
    assert js_v19.content == js_raw.content
    assert css_match.group(1) == hashlib.sha256(css_raw.content).hexdigest()[:8]
    assert js_match.group(1) == hashlib.sha256(js_raw.content).hexdigest()[:8]

    css = css_v19.text
    tokens = dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;", css))

    # Exhaustive WCAG AA (>= 4.5:1) check including focus-visible jump cue on resting card
    pairs = [
        ("kicker on strip", tokens["--info-text"], "#122134"),
        ("hint on strip", tokens["--text-secondary"], "#122134"),
        ("crew badge", tokens["--info-text"], tokens["--info-bg"]),
        ("key chip", tokens["--neutral-text"], tokens["--neutral-bg"]),
        ("title rest", tokens["--text-primary"], tokens["--bg-card"]),
        ("title hover", tokens["--text-primary"], tokens["--bg-hover"]),
        ("stage rest", tokens["--info-text"], tokens["--bg-card"]),
        ("stage hover", tokens["--info-text"], tokens["--bg-hover"]),
        ("elapsed rest", tokens["--text-primary"], tokens["--bg-card"]),
        ("elapsed hover", tokens["--text-primary"], tokens["--bg-hover"]),
        ("jump rest", tokens["--text-secondary"], tokens["--bg-card"]),
        ("jump focus rest", tokens["--accent"], tokens["--bg-card"]),
        ("jump hover", tokens["--accent"], tokens["--bg-hover"]),
        ("project rest", tokens["--text-secondary"], tokens["--bg-card"]),
        ("project hover", tokens["--text-secondary"], tokens["--bg-hover"]),
        ("branch rest", tokens["--text-muted"], tokens["--bg-card"]),
        ("branch hover", tokens["--text-muted"], tokens["--bg-hover"]),
    ]
    for label, fg, bg in pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"Contrast failed for {label} ({fg} on {bg}): {ratio:.2f}:1"

    # Desktop touch target >= 44px and mobile touch target >= 48px
    desktop_row = re.search(r"\.agent-running-row\s*\{([^}]*)\}", css)
    assert desktop_row is not None
    assert "min-height: 44px;" in desktop_row.group(1)

    mobile_block = css[css.index("@media (max-width: 767px)") :]
    mobile_row = re.search(r"\.agent-running-row\s*\{([^}]*)\}", mobile_block)
    assert mobile_row is not None
    assert "min-height: 48px;" in mobile_row.group(1)

    # Reduced motion coverage
    reduced_motion = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{([\s\S]*?)\n\}", css)
    assert reduced_motion is not None
    assert ".agent-running-live-dot" in reduced_motion.group(1)
    assert ".agent-running-row" in reduced_motion.group(1)
    assert ".agent-running-jump" in reduced_motion.group(1)

    # Truncation rules for long titles and 140-char unbroken branches
    branch_rule = re.search(r"\.agent-running-branch\s*\{([^}]*)\}", css)
    assert branch_rule is not None
    for prop in (
        "min-width: 0;",
        "overflow: hidden;",
        "text-overflow: ellipsis;",
        "white-space: nowrap;",
    ):
        assert prop in branch_rule.group(1)


# ---------------------------------------------------------------------------
# GÖDEL Probe 8: Post-Rebase TKT-0023 + TKT-0032 Run History Coexistence &
#                Malformed active_crews / Offline Jump Notice Boundaries
# ---------------------------------------------------------------------------


def test_godel_probe8_post_rebase_tkt0023_coexistence_refresh_persistence_and_css_isolation(
    tmp_path: Path,
) -> None:
    """Active Run History preserves TKT-0023 expanded notes & chips across 15s polls + ticker."""
    _run_node_harness(
        tmp_path,
        r"""
  const longNote =
    "TKT-0023 (af1001f): Full-width 14px activity notes and structured chip rail across " +
    "Overview and Agent Run History with expanded detail persistence verified cleanly across " +
    "desktop 1440x900 and mobile 390x844 viewports without truncation debris; 384/384 tests pass.";

  const devRun = {
    ts: "2026-12-10T05:45:00+01:00",
    project: "nostromo-hq",
    role: "dev",
    status: "ok",
    crew: "Crew 1",
    notes: longNote,
  };

  function makeCoexistenceDashboard() {
    const devAgent = makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      {
        crew_id: "Crew 2",
        ticket_key: "TKT-0033",
        ticket_id: 33,
        title: "Parallel Dev Work",
        project: "nostromo-hq",
        branch: "fix/TKT-0033-header",
        stage: "DEV-C2",
        cycle: 2,
        max_cycles: 3,
        source: "ui",
        started_at: "2026-12-10T06:12:00+01:00",
      },
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0032",
        ticket_id: 32,
        title: "Currently Running Banner Coexistence",
        project: "nostromo-hq",
        branch: "feat/TKT-0032-show-clear-currently-running-banner-crew",
        stage: "DEV-C1",
        cycle: 1,
        max_cycles: 3,
        source: "autopilot",
        started_at: "2026-12-10T06:10:00+01:00",
      },
    ]);
    devAgent.latest_run = devRun;
    devAgent.runs = [devRun];
    return {
      generated_at: "2026-12-10T06:16:00+01:00",
      git_commit: "30790a1",
      metrics: {
        status: "ok",
        source: "host",
        cpu_percent: 10.0,
        memory_percent: 25.0,
        disk_percent: 20.0,
      },
      workspaces: {
        status: "ok",
        workspace_dir: "/ws",
        total_projects: 0,
        dirty_projects: 0,
        projects: [],
      },
      telemetry: { status: "ok", telemetry_file: "/runs.jsonl", total_runs: 1, runs: [devRun] },
      workloads: { status: "ok", user: "agent", processes: [], containers: [] },
      tickets: {
        status: "ok",
        source: "http://127.0.0.1:8081",
        total: 0,
        by_status: {},
        projects: [],
        tickets: [],
      },
      crew: { status: "ok", max_concurrent_crews: 2, runs: [] },
      agents: {
        status: "ok",
        agents: [
          makeAgent("boss", "Boss", "SPEC.md", []),
          makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
          devAgent,
          makeAgent("qa", "QA", "QA_REPORT.md", []),
          makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
        ],
      },
    };
  }

  mockDashboardResponse = makeCoexistenceDashboard();
  await hq.refreshDashboard();

  // Switch Dev to Run History
  const devContainer = hq.els.agentContainers.dev;
  devContainer.querySelector("#agent-dev-tab-history").click();

  const histPanelBefore = devContainer.querySelector("#agent-dev-panel-history");
  const noteRowBefore = histPanelBefore.querySelector(".note-activity-row");
  assert(noteRowBefore !== null, "TKT-0023 .note-activity-row must render in Run History");
  assert.strictEqual(noteRowBefore.querySelector(".note-lead-ticket").textContent, "TKT-0023");
  assert.strictEqual(noteRowBefore.querySelector(".note-token-sha").textContent, "af1001f");
  assert.strictEqual(
    noteRowBefore.querySelector(".note-token-tests").textContent,
    "384/384 tests pass"
  );

  // Expand the clamped TKT-0023 note, then fire a 15s refreshDashboard() poll
  const expandBtn = histPanelBefore.querySelector(".btn-text-toggle");
  assert(expandBtn !== null, "Long TKT-0023 note should expose clamp toggle");
  expandBtn.click();
  assert.strictEqual(expandBtn.getAttribute("aria-expanded"), "true");

  const intervalsBeforePoll = totalIntervalsCreated;
  nowMs += 15000;
  mockDashboardResponse = makeCoexistenceDashboard();
  await hq.refreshDashboard();

  // After poll: Run History stays active, strip stays visible, latest-box stays hidden,
  // ticker interval did not multiply, and TKT-0023 expanded note state persists.
  const stripAfter = devContainer.querySelector(".agent-running-strip");
  const latestAfter = devContainer.querySelector(".agent-latest-box");
  const histPanelAfter = devContainer.querySelector("#agent-dev-panel-history");
  assert(stripAfter !== null && !stripAfter.hidden, "Strip must remain visible after poll");
  assert.strictEqual(latestAfter.hidden, true, "Latest Activity must stay hidden on Run History");
  assert.strictEqual(histPanelAfter.hidden, false, "Run History panel must remain active");
  assert.strictEqual(activeIntervals.size, 1);
  assert.strictEqual(totalIntervalsCreated, intervalsBeforePoll);

  const noteRowAfter = histPanelAfter.querySelector(".note-activity-row");
  assert(noteRowAfter !== null);
  assert.strictEqual(noteRowAfter.querySelector(".note-lead-ticket").textContent, "TKT-0023");
  assert.strictEqual(noteRowAfter.querySelector(".note-token-sha").textContent, "af1001f");
  assert.strictEqual(
    histPanelAfter.querySelector(".btn-text-toggle").getAttribute("aria-expanded"),
    "true"
  );
  assert.strictEqual(
    histPanelAfter.querySelector(".note-structured").classList.contains("hidden"),
    false
  );
""",
    )

    # Verify zero CSS token/selector interference between TKT-0032 and TKT-0023 rules
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    assert ".agent-running-strip {" in css
    assert ".note-activity-row {" in css
    assert ".note-activity-meta {" in css
    assert ".note-lead-ticket {" in css
    assert ".agent-latest-box.hidden" not in css or ".hidden {" in css


def test_godel_malformed_active_crews_filtering_and_offline_jump_without_ticket_id(
    tmp_path: Path,
) -> None:
    """Malformed active_crews entries are ignored; click without ticket_id shows graceful notice."""
    _run_node_harness(
        tmp_path,
        r"""
  // 1. All-malformed active_crews with is_running=true must omit strip and stop ticker
  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", []),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
        null,
        {},
        { ticket_key: "" },
        { ticket_key: "   " },
        { ticket_key: 999 },
      ]),
      makeAgent("qa", "QA", "QA_REPORT.md", []),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
    ],
  });
  assert.strictEqual(hq.els.agentContainers.dev.querySelector(".agent-running-strip"), null);
  assert.strictEqual(activeIntervals.size, 0);

  // 2. Mixed valid + malformed entries render only the valid row ("1 active crew")
  hq.state.latestTickets = { status: "unavailable", tickets: [] };
  hq.renderAgentView(
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      null,
      { ticket_key: "  " },
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0777",
        ticket_id: null,
        title: "Offline CLI-Only Crew Run",
        project: "nostromo-hq",
        branch: null,
        stage: "DEV-C1",
        cycle: 1,
        max_cycles: null,
        source: "cli",
        started_at: "2026-12-10T06:14:00+01:00",
      },
    ])
  );
  const strip = hq.els.agentContainers.dev.querySelector(".agent-running-strip");
  assert(strip !== null);
  assert.strictEqual(strip.querySelectorAll(".agent-running-row").length, 1);
  assert.strictEqual(strip.querySelector(".agent-running-count").textContent, "1 active crew");

  // 3. Clicking row when ticket is missing from latestTickets AND ticket_id is null
  //    must switch to Boss and show graceful notice without throwing.
  const row = strip.querySelector(".agent-running-row");
  row.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  const notice = byId.get("boss-tickets-notice");
  assert(
    notice.textContent.includes("TKT-0777"),
    `Expected graceful missing-ticket notice, got: ${notice.textContent}`
  );
""",
    )


def test_godel_stage_history_running_step_beats_succeeded_and_preserves_falsy_zero_ticket_id() -> (
    None
):
    """Running stage_history step wins over earlier succeeded step; ticket_id=0 is not clobbered."""
    run = CrewRunInfo.model_construct(
        ticket_id=0,
        ticket_key="TKT-0088",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:00:00+01:00",
        stage_started_at="2026-12-10T06:01:00+01:00",
        crew_id="Crew 1",
        source="autopilot",
        active_roles=["dev"],
        current_stage="DEV-C2",
        current_cycle=2,
        max_cycles=3,
        title="Existing Crew Title Must Win",
        branch="feat/TKT-0088-crew",
        stage_history=[
            CrewStageStep(
                stage="DEV-C1",
                role="dev",
                step="dev",
                cycle=1,
                status="completed",
                started_at="2026-12-10T06:00:30+01:00",
            ),
            CrewStageStep(
                stage="DEV-C2",
                role="dev",
                step="dev",
                cycle=2,
                status="running",
                started_at="2026-12-10T06:05:00+01:00",
            ),
        ],
    )
    tickets_by_key = {
        "TKT-0088": _make_ticket(
            ticket_id=88,
            ticket_key="TKT-0088",
            title="Tickets Title Must Not Clobber Crew Title",
            branch="feat/TKT-0088-tickets",
        )
    }
    crews = _find_active_crews_for_role(
        CrewRunsPayload(status="ok", runs=[run]),
        "dev",
        tickets_by_key=tickets_by_key,
    )
    assert len(crews) == 1
    item = crews[0]
    assert item.ticket_id == 0
    assert item.title == "Existing Crew Title Must Win"
    assert item.branch == "feat/TKT-0088-crew"
    assert item.stage == "DEV-C2"
    assert item.cycle == 2
    assert item.stage_started_at == "2026-12-10T06:05:00+01:00"
