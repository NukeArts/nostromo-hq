"""Deterministic tests for TKT-0025: Overview Active Crews Strip & Multi-Crew Nav Badges."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from html.parser import HTMLParser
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
    ProcessWorkload,
    TelemetryPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)
from tests._static_bundle import (
    materialized_app_js_path,
)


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


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(_make_settings(tmp_path)))


def _make_run(
    *,
    ticket_key: str,
    project: str = "nostromo-hq",
    status: str = "running",
    crew_id: str | None = "Crew 1",
    source: str = "autopilot",
    active_roles: list[str] | None = None,
    current_stage: str | None = None,
    current_cycle: int | None = None,
    stage_history: list[CrewStageStep] | None = None,
    started_at: str = "2026-12-10T04:00:00+01:00",
    title: str | None = None,
    ui_port: int | None = 18082,
    worktree: str | None = "/tmp/wt",
) -> CrewRunInfo:
    return CrewRunInfo(
        ticket_key=ticket_key,
        project=project,
        status=status,  # type: ignore[arg-type]
        started_at=started_at,
        crew_id=crew_id,
        source=source,  # type: ignore[arg-type]
        active_roles=active_roles or [],
        current_stage=current_stage,
        current_cycle=current_cycle,
        stage_history=stage_history or [],
        title=title,
        ui_port=ui_port,
        worktree=worktree,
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


def _empty_sources(settings: DashboardSettings) -> dict[str, Any]:
    return {
        "workspaces": WorkspacesPayload(
            status="ok",
            workspace_dir=str(settings.workspace_dir),
            projects=[],
        ),
        "telemetry": TelemetryPayload(
            status="ok",
            telemetry_file=str(settings.telemetry_file),
            runs=[],
        ),
        "workloads": WorkloadsPayload(status="ok", user="agent"),
    }


# ---------------------------------------------------------------------------
# AC-4: Backend Multi-Crew Aggregation in collect_agents() & API endpoints
# ---------------------------------------------------------------------------


def test_collect_agents_aggregates_two_crews_in_same_role_and_orders_deterministically(
    tmp_path: Path,
) -> None:
    """AC-4: Two crews in the same role (ui-grader & boss) populate active_crews sorted by slot."""
    settings = _make_settings(tmp_path)
    sources = _empty_sources(settings)

    # Put Crew 2 before Crew 1 and include an unslotted run to verify deterministic sorting.
    crew = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        active_projects=["nostromo-hq", "nostromo-tickets"],
        runs=[
            _make_run(
                ticket_key="TKT-0014",
                project="nostromo-tickets",
                crew_id="Crew 2",
                source="ui",
                active_roles=["qa", "ui-grader"],
                current_stage="QA-C2 + UI-GRADER-C2",
                current_cycle=2,
                stage_history=[
                    CrewStageStep(
                        stage="QA-C2",
                        role="qa",
                        step="verify",
                        cycle=2,
                        status="running",
                    ),
                    CrewStageStep(
                        stage="UI-GRADER-C2",
                        role="ui-grader",
                        step="verify",
                        cycle=2,
                        status="running",
                    ),
                ],
            ),
            _make_run(
                ticket_key="TKT-0016",
                project="nostromo-hq",
                crew_id="Crew 1",
                source="autopilot",
                active_roles=["ui-grader"],
                current_stage="UI-GRADER-C1",
                current_cycle=1,
            ),
            _make_run(
                ticket_key="TKT-0099",
                project="nostromo-hq",
                crew_id=None,
                source="cli",
                active_roles=["ui-grader"],
                current_stage="UI-GRADER-C3",
                current_cycle=3,
            ),
            # Terminal run must be ignored
            _make_run(
                ticket_key="TKT-0001",
                project="nostromo-hq",
                status="succeeded",
                crew_id="Crew 1",
                active_roles=["ui-grader"],
                current_stage="UI-GRADER-C1",
                current_cycle=1,
            ),
        ],
    )

    payload = collect_agents(settings, crew=crew, **sources)
    by_role = {agent.role: agent for agent in payload.agents}

    ui_grader = by_role["ui-grader"]
    assert ui_grader.is_running is True
    grader_summary = [
        (c.crew_id, c.ticket_key, c.stage, c.cycle, c.source) for c in ui_grader.active_crews
    ]
    assert grader_summary == [
        ("Crew 1", "TKT-0016", "UI-GRADER-C1", 1, "autopilot"),
        ("Crew 2", "TKT-0014", "UI-GRADER-C2", 2, "ui"),
        (None, "TKT-0099", "UI-GRADER-C3", 3, "cli"),
    ]
    # Backward-compatible scalar fields mirror active_crews[0]
    assert ui_grader.active_ticket_key == "TKT-0016"
    assert ui_grader.active_cycle == 1
    assert ui_grader.active_stage == "UI-GRADER-C1"

    qa = by_role["qa"]
    assert qa.is_running is True
    assert len(qa.active_crews) == 1
    assert qa.active_crews[0].crew_id == "Crew 2"
    assert qa.active_crews[0].ticket_key == "TKT-0014"
    assert qa.active_crews[0].stage == "QA-C2"
    assert qa.active_crews[0].cycle == 2

    dev = by_role["dev"]
    assert dev.is_running is False
    assert dev.active_crews == []
    assert dev.active_ticket_key is None
    assert dev.active_cycle is None
    assert dev.active_stage is None


def test_collect_agents_deduplicates_ticket_key_and_preserves_pre_cycle_none(
    tmp_path: Path,
) -> None:
    """AC-4: Duplicate ticket_key collapses to richest entry; boss/ui-designer cycle=None."""
    settings = _make_settings(tmp_path)
    sources = _empty_sources(settings)

    crew = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        runs=[
            # Duplicate ticket_key in lowercase without crew_id/stage
            _make_run(
                ticket_key="tkt-0025",
                project="nostromo-hq",
                crew_id=None,
                source="cli",
                active_roles=["boss"],
                current_stage=None,
                current_cycle=2,
            ),
            # Richer entry for same ticket_key with explicit crew_id + BOSS-PLAN
            _make_run(
                ticket_key="TKT-0025",
                project="nostromo-hq",
                crew_id="Crew 2",
                source="autopilot",
                active_roles=["boss"],
                current_stage="BOSS-PLAN",
                current_cycle=2,
            ),
            # Second distinct ticket also in boss (BOSS-SHIP)
            _make_run(
                ticket_key="TKT-0020",
                project="nostromo-hq",
                crew_id="Crew 1",
                source="ui",
                active_roles=["boss"],
                current_stage="BOSS-SHIP",
                current_cycle=1,
            ),
            # UI-Designer must always report cycle=None
            _make_run(
                ticket_key="TKT-0030",
                project="nostromo-hq",
                crew_id="Crew 1",
                source="autopilot",
                active_roles=["ui-designer"],
                current_stage="UI-DESIGNER",
                current_cycle=1,
            ),
        ],
    )

    payload = collect_agents(settings, crew=crew, **sources)
    by_role = {agent.role: agent for agent in payload.agents}

    boss = by_role["boss"]
    assert len(boss.active_crews) == 2
    assert [(c.crew_id, c.ticket_key, c.stage, c.cycle) for c in boss.active_crews] == [
        ("Crew 1", "TKT-0020", "BOSS-SHIP", None),
        ("Crew 2", "TKT-0025", "BOSS-PLAN", None),
    ]
    assert boss.active_ticket_key == "TKT-0020"
    assert boss.active_stage == "BOSS-SHIP"
    assert boss.active_cycle is None

    designer = by_role["ui-designer"]
    assert len(designer.active_crews) == 1
    assert designer.active_crews[0].cycle is None
    assert designer.active_crews[0].stage == "UI-DESIGNER"

    # Workload-only active role keeps active_crews=[] and is_running=True
    workloads_with_pytest = WorkloadsPayload(
        status="ok",
        user="agent",
        pytest_count=1,
        processes=[
            ProcessWorkload(
                pid=999,
                category="pytest",
                command="uv run pytest",
                elapsed_seconds=5,
                cpu_percent=10.0,
                mem_percent=1.0,
            )
        ],
    )
    payload_wl = collect_agents(
        settings,
        crew=CrewRunsPayload(status="ok", runs=[]),
        workspaces=sources["workspaces"],
        telemetry=sources["telemetry"],
        workloads=workloads_with_pytest,
    )
    qa_wl = next(a for a in payload_wl.agents if a.role == "qa")
    assert qa_wl.is_running is True
    assert qa_wl.active_crews == []
    assert qa_wl.active_ticket_key is None
    assert _find_active_crews_for_role(None, "qa") == []


def test_api_agents_and_dashboard_expose_multi_crew_active_crews(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4: GET /api/agents and GET /api/dashboard serialize active_crews consistently."""
    crew_payload = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        active_projects=["nostromo-hq"],
        runs=[
            _make_run(
                ticket_key="TKT-0025",
                crew_id="Crew 2",
                active_roles=["dev"],
                current_stage="DEV-C1",
                current_cycle=1,
                ui_port=18084,
            ),
            _make_run(
                ticket_key="TKT-0022",
                crew_id="Crew 1",
                active_roles=["dev"],
                current_stage="DEV-C2",
                current_cycle=2,
                ui_port=18082,
            ),
        ],
    )

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.CrewManager.list_runs",
        lambda self: crew_payload,
    )

    client = _make_client(tmp_path)
    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    dev_agent = next(a for a in agents_resp.json()["agents"] if a["role"] == "dev")
    assert [c["crew_id"] for c in dev_agent["active_crews"]] == ["Crew 1", "Crew 2"]
    assert [c["ticket_key"] for c in dev_agent["active_crews"]] == ["TKT-0022", "TKT-0025"]
    assert dev_agent["active_ticket_key"] == "TKT-0022"

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash = dash_resp.json()
    dash_dev = next(a for a in dash["agents"]["agents"] if a["role"] == "dev")
    assert dash_dev["active_crews"] == dev_agent["active_crews"]
    assert dash["crew"]["max_concurrent_crews"] == 2
    assert len(dash["crew"]["runs"]) == 2


# ---------------------------------------------------------------------------
# AC-1, AC-3, AC-6: HTML, CSS Fixed-Height Contracts, WCAG AA & Content-Hash Hygiene
# ---------------------------------------------------------------------------


class _OverviewHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []
        self.ids_in_order: list[str] = []
        self.attrs_by_id: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"] or "")
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"] or "")
        if "title" in attr_map:
            self.native_titles.append((tag, attr_map.get("title") or ""))
        el_id = attr_map.get("id")
        if el_id:
            self.ids_in_order.append(el_id)
            self.attrs_by_id[el_id] = attr_map


def test_html_css_v16_cache_fixed_height_wcag_aa_and_hygiene(tmp_path: Path) -> None:
    """AC-1, AC-3, AC-6: Verify HTML structure, hash parity, fixed heights, WCAG AA & security."""
    client = _make_client(tmp_path)
    html_resp = client.get("/")
    assert html_resp.status_code == 200
    assert html_resp.headers.get("cache-control") == "no-cache"
    html = html_resp.text

    parser = _OverviewHtmlParser()
    parser.feed(html)

    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.native_titles == []

    # Overview tab live pill starts hidden with aria-hidden="true"
    assert "tab-status-overview" in parser.attrs_by_id
    overview_pill = parser.attrs_by_id["tab-status-overview"]
    assert "hidden" in (overview_pill.get("class") or "").split()
    assert overview_pill.get("aria-hidden") == "true"

    # Overview active crews strip sits inside #panel-tab-overview BEFORE Host & Cgroup Metrics
    idx_panel = parser.ids_in_order.index("panel-tab-overview")
    idx_crews = parser.ids_in_order.index("overview-active-crews")
    idx_grid = parser.ids_in_order.index("overview-active-crews-grid")
    idx_metrics = parser.ids_in_order.index("panel-metrics-title")
    assert idx_panel < idx_crews < idx_grid < idx_metrics

    # Exact byte parity and Cache-Control: no-cache for content-hashed assets
    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200
        assert r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert versioned == f"{plain}?v={hashlib.sha256(r_plain.content).hexdigest()[:8]}"
        assert r_ver.content == r_plain.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Balanced CSS braces & exact fixed-height locks for 0px layout shift
    assert css.count("{") == css.count("}")
    for token in (
        ".panel.overview-active-crews",
        ".overview-active-crews-header",
        ".overview-active-crews-grid",
        ".overview-crew-slot-card",
        ".overview-crew-slot-idle",
        "height: 82px;",
        "height: 80px;",
        ".agent-live-context-sep",
    ):
        assert token in css

    # Ensure mobile Overview rules appear AFTER @media (max-width: 767px) Boss collapse rules
    idx_767 = css.index("@media (max-width: 767px)")
    idx_overview_mobile = css.rindex("@media (max-width: 720px)")
    assert idx_overview_mobile > idx_767

    # WCAG AA contrast >= 4.5:1 across all new/touched surfaces
    palette = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    for label, fg, bg in (
        ("occupied title/key", palette["--text-primary"], palette["--bg-card"]),
        ("occupied project/port", palette["--text-secondary"], palette["--bg-card"]),
        ("occupied stage", palette["--info-text"], palette["--bg-card"]),
        ("idle slot text", palette["--text-secondary"], palette["--bg-input"]),
        ("live pills", palette["--info-text"], palette["--info-bg"]),
        ("neutral badges", palette["--neutral-text"], palette["--neutral-bg"]),
        ("multi-crew role header", palette["--info-text"], palette["--bg-panel"]),
        ("multi-crew role separator", palette["--text-muted"], palette["--bg-panel"]),
    ):
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA failure for {label}: {ratio:.2f}:1"

    # Security & DOM hygiene
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert re.search(r'\.setAttribute\(\s*["\']title["\']', js) is None
    assert re.search(r"\b[a-zA-Z_$][\w$]*\.title\s*=", js) is None

    # Valid JS syntax
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for JS verification"
    proc = subprocess.run(
        [node_bin, "--check", str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"JS syntax check failed: {proc.stderr}"


# ---------------------------------------------------------------------------
# AC-1, AC-2, AC-3, AC-5, AC-6: Full Node VM Behavioral & Edge-Case Tests
# ---------------------------------------------------------------------------


_VM_TEST_DRIVER = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const rawJs = fs.readFileSync(appJsPath, "utf8");

const bootBlock = [
  "  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });",
  "  bindEvents();",
  "  applyAutoRefreshSchedule();",
  "  void refreshDashboard();",
].join("\n");
assert(rawJs.includes(bootBlock), "Expected app.js bootstrap block");

const patchedJs = rawJs.replace(
  bootBlock,
  `  globalThis.__hq = {
    state,
    els,
    refreshDashboard,
    renderCrewRuns,
    renderOverviewActiveCrews,
    renderOverviewTabCrewPill,
    renderBossActiveCrews,
    renderBossTicketsOverview,
    renderAgents,
    renderAgentView,
    agentStatusBadgeMeta,
    formatAgentLiveContext,
    buildActiveCrewSlotCard,
    setActiveTab,
    selectBossTicketByRun,
  };`
);

const byId = new Map();
const allTabButtons = [];

function createClassList(initial = "") {
  const set = new Set(String(initial || "").split(/\s+/).filter(Boolean));
  return {
    _set: set,
    add(...cls) { for (const c of cls) if (c) set.add(c); },
    remove(...cls) { for (const c of cls) set.delete(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toString() { return Array.from(set).join(" "); },
  };
}

function mkEl(tag, id = "", cls = "", attrs = {}) {
  const listeners = new Map();
  const attrMap = new Map(Object.entries(attrs));
  const classList = createClassList(cls);
  const node = {
    tagName: tag.toUpperCase(),
    nodeType: 1,
    id,
    type: "",
    disabled: false,
    hidden: classList.contains("hidden"),
    tabIndex: 0,
    open: false,
    value: "",
    checked: false,
    scrollTop: 0,
    scrollLeft: 0,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    _text: "",
    classList,
    get childNodes() { return this.children; },
    get firstChild() { return this.children[0] || null; },
    get className() { return classList.toString(); },
    set className(val) {
      classList._set.clear();
      for (const c of String(val || "").split(/\s+/).filter(Boolean)) classList._set.add(c);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(val) {
      this.children = [];
      this._text = val === null || val === undefined ? "" : String(val);
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        return child;
      }
      if (child) {
        child.parentNode = this;
        this.children.push(child);
      }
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
  "boss-ticket-title", "boss-ticket-branch-row", "boss-start-crew-btn", "boss-crew-skip-ui",
  "boss-crew-meta", "boss-crew-status-badge", "boss-crew-stepper", "boss-crew-stepper-list",
  "boss-crew-friction", "boss-crew-friction-label", "boss-crew-friction-text",
  "boss-crew-friction-actions", "boss-crew-notice", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-ticket-description", "boss-ticket-description-actions", "boss-dialogue-mode-chat",
  "boss-dialogue-mode-all", "boss-dialogue-heading", "boss-dialogue-count",
  "boss-dialogue-disclosure-bar", "boss-dialogue-thread", "boss-dialogue-error",
  "boss-dialogue-form", "boss-dialogue-role", "boss-ask-reasoning-btn",
  "boss-dialogue-mode-write", "boss-dialogue-mode-preview", "boss-dialogue-input",
  "boss-dialogue-preview", "boss-dialogue-submit-btn",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice", "telemetry-table-body",
  "telemetry-disclosure-bar", "kpi-total-runs", "kpi-ok-pass", "kpi-ok-pass-detail",
  "kpi-fail-runs", "kpi-fail-detail", "kpi-pass-rate", "kpi-success-rate",
  "filter-project", "filter-role", "filter-status", "filter-reset-btn",
  "workloads-user", "workloads-status-badge", "workloads-notice", "workloads-list",
  "count-pytest", "count-chromium", "count-podman",
  "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];
for (const id of ids) mkEl("div", id);
byId.get("boss-tickets-panel").setAttribute("data-mobile-view", "list");

for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const btn = mkEl("button", `tab-${tab}`, "tab-btn", { "data-tab": tab });
  const badgeCls = tab === "overview"
    ? "badge badge-info tab-badge is-live-running hidden"
    : "badge badge-neutral tab-badge";
  const badge = mkEl("span", `tab-status-${tab}`, badgeCls);
  if (tab === "overview") badge.setAttribute("aria-hidden", "true");
  btn.appendChild(badge);
  allTabButtons.push(btn);
}

const fetchUrls = [];
let mockDashboardResponse = null;
const mockTicketDetails = new Map();
let viewportWidth = 1440;

const sandbox = {
  console,
  URLSearchParams,
  Date,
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
  setInterval,
  clearInterval,
  window: {
    get innerWidth() { return viewportWidth; },
    innerHeight: 900,
    scrollY: 0,
    scrollTo() {},
    location: { hash: "#overview" },
    history: {
      replaceState(_s, _t, url) {
        sandbox.window.location.hash = String(url || "");
      },
    },
    addEventListener() {},
    matchMedia(q) {
      return { matches: q.includes("767px") && viewportWidth <= 767 };
    },
  },
  document: {
    body: mkEl("body", "body"),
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
    fetchUrls.push(String(url));
    if (String(url).startsWith("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => mockDashboardResponse };
    }
    const ticketMatch = String(url).match(/^\/api\/tickets\/([^?]+)/);
    if (ticketMatch) {
      const tid = decodeURIComponent(ticketMatch[1]);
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

const hq = sandbox.__hq;

(async () => {
  // 1. Initial refreshDashboard(): /proc run lacking title & crew_id resolves title immediately
  mockTicketDetails.set("25", {
    id: 25,
    ticket_key: "TKT-0025",
    project: "nostromo-hq",
    type: "feature",
    title: "Add 2-Slot Active Crews Strip to Overview",
    description: "Details",
    status: "in_progress",
    branch: "feat/TKT-0025",
    created_at: "2026-12-10T03:00:00+01:00",
    updated_at: "2026-12-10T04:00:00+01:00",
    context: [],
  });
  mockTicketDetails.set("16", {
    id: 16,
    ticket_key: "TKT-0016",
    project: "nostromo-hq",
    type: "feature",
    title: "Parallel 2-Crew Worktree Dispatch",
    description: "Details",
    status: "in_progress",
    branch: "feat/TKT-0016",
    created_at: "2026-12-10T02:00:00+01:00",
    updated_at: "2026-12-10T04:00:00+01:00",
    context: [],
  });

  mockDashboardResponse = {
    generated_at: "2026-12-10T04:10:00+01:00",
    git_commit: "bc816a5",
    metrics: { status: "ok", cpu: null, memory: null, disk: null, cgroup: null },
    workspaces: {
      status: "ok",
      workspace_dir: "/tmp",
      total_projects: 0,
      dirty_projects: 0,
      projects: [],
    },
    telemetry: {
      status: "ok",
      telemetry_file: "/tmp/runs.jsonl",
      total_runs: 0,
      filtered_runs: 0,
      ok_count: 0,
      pass_count: 0,
      fail_count: 0,
      other_count: 0,
      runs: [],
    },
    workloads: {
      status: "ok",
      user: "agent",
      pytest_count: 0,
      chromium_count: 0,
      podman_count: 0,
      processes: [],
      containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok",
      source: "http://127.0.0.1:8090",
      total: 2,
      by_status: { in_progress: 2 },
      projects: ["nostromo-hq"],
      tickets: [
        {
          id: 25,
          ticket_key: "TKT-0025",
          project: "nostromo-hq",
          type: "feature",
          title: "Add 2-Slot Active Crews Strip to Overview",
          description: "Details",
          status: "in_progress",
          created_at: "2026-12-10T03:00:00+01:00",
          updated_at: "2026-12-10T04:00:00+01:00",
        },
        {
          id: 16,
          ticket_key: "TKT-0016",
          project: "nostromo-hq",
          type: "feature",
          title: "Parallel 2-Crew Worktree Dispatch",
          description: "Details",
          status: "in_progress",
          created_at: "2026-12-10T02:00:00+01:00",
          updated_at: "2026-12-10T04:00:00+01:00",
        },
      ],
    },
    crew: {
      status: "ok",
      max_concurrent_crews: 2,
      active_projects: ["nostromo-hq"],
      runs: [
        {
          ticket_id: null,
          ticket_key: "TKT-0025",
          project: "nostromo-hq",
          status: "running",
          pid: 41234,
          started_at: "2026-12-10T04:05:00+01:00",
          crew_id: null,
          source: "cli",
          title: null,
          worktree: null,
          ui_port: null,
          active_roles: ["dev"],
          current_stage: "DEV-C1",
          current_cycle: 1,
          max_cycles: 3,
          stage_history: [],
        },
      ],
    },
  };

  await hq.refreshDashboard();
  assert.strictEqual(fetchUrls.filter((u) => u.startsWith("/api/dashboard")).length, 1);
  assert.strictEqual(
    fetchUrls.filter((u) => u.startsWith("/api/crew") || u.startsWith("/api/agents")).length,
    0
  );

  const grid = byId.get("overview-active-crews-grid");
  assert.strictEqual(grid.children.length, 2);
  assert.strictEqual(grid.children[0].classList.contains("overview-crew-slot-card"), true);
  assert.strictEqual(grid.children[0].getAttribute("data-crew-slot"), "Crew 1");
  assert.strictEqual(
    grid.children[0].querySelector(".crew-slot-title").textContent,
    "Add 2-Slot Active Crews Strip to Overview"
  );
  assert.strictEqual(grid.children[0].querySelector(".crew-slot-env").textContent, "direct");
  assert.strictEqual(grid.children[0].textContent.includes("null"), false);
  assert.strictEqual(grid.children[0].textContent.includes("undefined"), false);
  assert.strictEqual(grid.children[1].classList.contains("overview-crew-slot-idle"), true);
  assert.strictEqual(grid.children[1].textContent, "Crew 2 · Idle — ready for next ticket");

  // 2. State transitions: 0 crews -> Crew 2 only -> 2 crews -> degraded error
  hq.renderCrewRuns({ status: "ok", max_concurrent_crews: 2, active_projects: [], runs: [] });
  assert.strictEqual(byId.get("overview-active-crews-badge").textContent, "Idle");
  assert.strictEqual(
    byId.get("overview-active-crews-badge").classList.contains("badge-neutral"),
    true
  );
  assert.strictEqual(byId.get("tab-status-overview").classList.contains("hidden"), true);
  assert.strictEqual(byId.get("tab-status-overview").getAttribute("aria-hidden"), "true");
  assert.strictEqual(grid.children.length, 2);
  assert.strictEqual(grid.children[0].textContent, "Crew 1 · Idle — ready for next ticket");
  assert.strictEqual(grid.children[1].textContent, "Crew 2 · Idle — ready for next ticket");

  const runCrew2 = {
    ticket_id: 25,
    ticket_key: "TKT-0025",
    project: "nostromo-hq",
    status: "running",
    pid: 55111,
    started_at: "2026-12-10T04:08:00+01:00",
    crew_id: "Crew 2",
    source: "autopilot",
    title: "Add 2-Slot Active Crews Strip to Overview",
    worktree: "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0025",
    branch: "feat/TKT-0025",
    ui_port: 18084,
    active_roles: ["qa", "ui-grader"],
    current_stage: "QA-C2 + UI-GRADER-C2",
    current_cycle: 2,
    max_cycles: 3,
    stage_history: [],
  };
  hq.renderCrewRuns({
    status: "ok",
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [runCrew2],
  });
  const ovBadge = byId.get("overview-active-crews-badge");
  const ovPill = byId.get("tab-status-overview");
  assert.strictEqual(ovBadge.textContent, "1 / 2 Active");
  assert.strictEqual(ovBadge.classList.contains("is-live-running"), true);
  assert.strictEqual(ovPill.classList.contains("hidden"), false);
  assert.strictEqual(ovPill.getAttribute("aria-hidden"), "false");
  assert.strictEqual(ovPill.textContent, "1/2");
  assert.strictEqual(ovPill.textContent.includes("•"), false);
  assert(ovPill.getAttribute("data-tooltip").includes("Crew 2 · TKT-0025 · QA + UI · C2/3"));
  assert.strictEqual(grid.children[0].classList.contains("overview-crew-slot-idle"), true);
  assert.strictEqual(grid.children[0].textContent, "Crew 1 · Idle — ready for next ticket");
  assert.strictEqual(grid.children[1].classList.contains("overview-crew-slot-card"), true);
  assert.strictEqual(grid.children[1].getAttribute("data-crew-slot"), "Crew 2");
  assert.strictEqual(
    grid.children[1].querySelector(".crew-slot-stage").textContent,
    "QA + UI · C2/3"
  );
  assert.strictEqual(
    grid.children[1].querySelector(".crew-slot-env").textContent,
    "worktree · :18084"
  );
  assert.strictEqual(findAll(grid.children[1], (n) => n.classList.contains("badge")).length, 2);
  assert.strictEqual(grid.children[1].hasAttribute("title"), false);
  const crew2Tip = grid.children[1].getAttribute("data-tooltip");
  assert(crew2Tip.includes("PID 55111"));
  assert(crew2Tip.includes("Branch: feat/TKT-0025"));
  assert(
    crew2Tip.includes("Worktree: /home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0025")
  );

  const runCrew1 = {
    ticket_id: 16,
    ticket_key: "TKT-0016",
    project: "nostromo-hq",
    status: "running",
    pid: 55000,
    started_at: "2026-12-10T04:01:00+01:00",
    crew_id: "Crew 1",
    source: "ui",
    title: "Parallel 2-Crew Worktree Dispatch",
    worktree: "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/TKT-0016",
    branch: "feat/TKT-0016",
    ui_port: 18082,
    active_roles: ["dev"],
    current_stage: "DEV-C1",
    current_cycle: 1,
    max_cycles: 3,
    stage_history: [],
  };
  hq.renderCrewRuns({
    status: "ok",
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [runCrew2, runCrew1],
  });
  assert.strictEqual(ovBadge.textContent, "2 / 2 Active");
  assert.strictEqual(ovPill.textContent, "2/2");
  assert.strictEqual(grid.children[0].getAttribute("data-crew-slot"), "Crew 1");
  assert.strictEqual(grid.children[1].getAttribute("data-crew-slot"), "Crew 2");
  assert.strictEqual(ovPill.getAttribute("data-tooltip").split("\n").length, 2);

  hq.renderCrewRuns({
    status: "degraded",
    error: "crew-state unreadable",
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [],
  });
  const ovNotice = byId.get("overview-active-crews-notice");
  assert.strictEqual(ovNotice.classList.contains("hidden"), false);
  assert.strictEqual(ovNotice.textContent, "crew-state unreadable");
  assert.strictEqual(grid.children.length, 2);

  // 3. Click-to-Boss navigation (mobile 390px + conflicting filter + missing ticket)
  hq.renderCrewRuns({
    status: "ok",
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [runCrew1, runCrew2],
  });
  hq.setActiveTab("overview");
  hq.state.bossTicketStatusFilter = "open";
  viewportWidth = 390;
  grid.children[1].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert.strictEqual(sandbox.window.location.hash, "#boss");
  assert.strictEqual(hq.state.bossTicketStatusFilter, "");
  assert.strictEqual(String(hq.state.selectedBossTicketId), "25");
  assert.strictEqual(hq.state.bossMobileView, "detail");
  assert.strictEqual(byId.get("boss-tickets-panel").getAttribute("data-mobile-view"), "detail");

  const ghostRun = {
    ticket_id: null,
    ticket_key: "TKT-9999",
    project: "nostromo-hq",
    status: "running",
    started_at: "2026-12-10T04:09:00+01:00",
    crew_id: "Crew 1",
    source: "cli",
    active_roles: ["boss"],
    current_stage: "BOSS-PLAN",
    stage_history: [],
  };
  hq.renderCrewRuns({
    status: "ok",
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [ghostRun],
  });
  hq.setActiveTab("overview");
  grid.children[0].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert(byId.get("boss-tickets-notice").textContent.includes("TKT-9999"));

  // 4. Multi-Crew Role Tab Pills & Role Headers (AC-5)
  const multiUiGrader = {
    role: "ui-grader",
    label: "UI-Grader",
    description: "Headless Browser & Accessibility Audit",
    artifact_filename: "UI_GRADE.md",
    latest_status: "pass",
    is_running: true,
    active_ticket_key: "TKT-0016",
    active_cycle: 1,
    active_stage: "UI-GRADER-C1",
    active_crews: [
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0016",
        project: "nostromo-hq",
        stage: "UI-GRADER-C1",
        cycle: 1,
        source: "autopilot",
      },
      {
        crew_id: "Crew 2",
        ticket_key: "TKT-0014",
        project: "nostromo-tickets",
        stage: "UI-GRADER-C2",
        cycle: 2,
        source: "ui",
      },
    ],
    total_runs: 4,
    ok_count: 0,
    pass_count: 4,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: null,
    runs: [],
    workload_categories: ["chromium"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
  hq.renderAgentView(multiUiGrader);
  const graderTabBadge = byId.get("tab-status-ui-grader");
  assert.strictEqual(graderTabBadge.textContent, "2 Running");
  assert.strictEqual(graderTabBadge.textContent.includes("•"), false);
  assert.strictEqual(graderTabBadge.classList.contains("is-live-running"), true);
  assert.strictEqual(
    graderTabBadge.getAttribute("data-tooltip"),
    "Crew 1 · TKT-0016 · UI-GRADER-C1\nCrew 2 · TKT-0014 · UI-GRADER-C2"
  );

  const graderRoot = byId.get("panel-tab-ui-grader");
  const statusCluster = graderRoot.querySelector(".agent-summary-status");
  assert.strictEqual(findAll(statusCluster, (n) => n.classList.contains("badge")).length, 1);
  assert.strictEqual(statusCluster.querySelector(".badge").textContent, "2 Running");
  const liveCtx = statusCluster.querySelector(".agent-live-context");
  assert.strictEqual(liveCtx.textContent, "Crew 1 · TKT-0016 · C1|Crew 2 · TKT-0014 · C2");
  assert.strictEqual(
    findAll(liveCtx, (n) => n.classList.contains("agent-live-context-sep")).length,
    1
  );

  const kpiSubs = findAll(graderRoot, (n) => n.classList.contains("kpi-sub")).map(
    (n) => n.textContent
  );
  assert.strictEqual(kpiSubs[3], "2 active crews");
  const idleStrip = graderRoot.querySelector(".workload-idle-strip");
  const expectedIdle =
    "Active in 2 crews " +
    "(Crew 1 · TKT-0016 · UI-GRADER-C1 | Crew 2 · TKT-0014 · UI-GRADER-C2)" +
    " — no child workloads running";
  assert.strictEqual(idleStrip.textContent, expectedIdle);

  const multiBoss = {
    role: "boss",
    label: "Boss",
    description: "Tech Lead",
    artifact_filename: "SPEC.md",
    latest_status: "ok",
    is_running: true,
    active_ticket_key: "TKT-0020",
    active_cycle: null,
    active_stage: "BOSS-SHIP",
    active_crews: [
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0020",
        project: "nostromo-hq",
        stage: "BOSS-SHIP",
        cycle: null,
        source: "ui",
      },
      {
        crew_id: "Crew 2",
        ticket_key: "TKT-0025",
        project: "nostromo-hq",
        stage: "BOSS-PLAN",
        cycle: null,
        source: "autopilot",
      },
    ],
    total_runs: 2,
    ok_count: 2,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: null,
    runs: [],
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
  hq.renderAgentView(multiBoss);
  assert.strictEqual(byId.get("tab-status-boss").textContent, "2 Running");
  assert.strictEqual(
    hq.formatAgentLiveContext(multiBoss, 0),
    "Crew 1 · TKT-0020 · Ship | Crew 2 · TKT-0025 · Plan"
  );

  const singleDev = {
    role: "dev",
    label: "Dev",
    description: "Impl",
    artifact_filename: "DEV_HANDOFF.md",
    latest_status: "ok",
    is_running: true,
    active_ticket_key: "TKT-0025",
    active_cycle: 2,
    active_stage: "DEV-C2",
    active_crews: [
      {
        crew_id: "Crew 2",
        ticket_key: "TKT-0025",
        project: "nostromo-hq",
        stage: "DEV-C2",
        cycle: 2,
        source: "autopilot",
      },
    ],
    total_runs: 1,
    ok_count: 1,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: null,
    runs: [],
    workload_categories: ["pytest"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
  hq.renderAgentView(singleDev);
  assert.strictEqual(byId.get("tab-status-dev").textContent, "Crew 2 · C2");
  assert.strictEqual(
    byId.get("tab-status-dev").getAttribute("data-tooltip"),
    "Crew 2 · TKT-0025 · DEV-C2"
  );
  assert.strictEqual(
    byId.get("panel-tab-dev").querySelector(".agent-live-context").textContent,
    "Crew 2 · TKT-0025 · DEV-C2"
  );

  const legacyQa = {
    role: "qa",
    label: "QA",
    description: "QA",
    artifact_filename: "QA_REPORT.md",
    latest_status: "pass",
    is_running: true,
    active_ticket_key: "TKT-0010",
    active_cycle: 1,
    active_stage: "QA-C1",
    total_runs: 1,
    ok_count: 0,
    pass_count: 1,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: null,
    runs: [],
    workload_categories: ["pytest"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
  hq.renderAgentView(legacyQa);
  assert.strictEqual(byId.get("tab-status-qa").textContent, "Running · C1");
  assert.strictEqual(
    byId.get("panel-tab-qa").querySelector(".agent-live-context").textContent,
    "TKT-0010 · QA-C1"
  );

  // 5. XSS Payload Injection Safety (Probe 6)
  const xss = '<img src=x onerror=alert(1)>';
  hq.renderCrewRuns({
    status: "ok",
    max_concurrent_crews: 2,
    active_projects: [xss],
    runs: [
      {
        ticket_id: 77,
        ticket_key: xss,
        project: xss,
        status: "running",
        pid: 777,
        started_at: "2026-12-10T04:09:00+01:00",
        crew_id: xss,
        source: "cli",
        title: xss,
        active_roles: ["dev"],
        current_stage: xss,
        stage_history: [],
      },
    ],
  });
  assert.strictEqual(findAll(grid, (n) => n.tagName === "IMG").length, 0);
  assert.strictEqual(grid.children[0].querySelector(".crew-slot-title").textContent, xss);

  hq.renderAgentView({
    ...multiUiGrader,
    active_crews: [
      { crew_id: xss, ticket_key: xss, project: xss, stage: xss, cycle: 1, source: "cli" },
      { crew_id: "Crew 2", ticket_key: "TKT-2", project: xss, stage: xss, cycle: 2, source: "cli" },
    ],
  });
  const graderPanel = byId.get("panel-tab-ui-grader");
  assert.strictEqual(findAll(graderPanel, (n) => n.tagName === "IMG").length, 0);
  assert(graderPanel.querySelector(".agent-live-context").textContent.includes(xss));

  console.log("OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""


def test_frontend_behavioral_overview_crews_slot_pinning_navigation_and_multi_crew_tabs(
    tmp_path: Path,
) -> None:
    """AC-1..AC-3, AC-5, AC-6: End-to-end Node VM verification of Overview & multi-crew tabs."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required for behavioral JS tests"

    driver_file = tmp_path / "verify_tkt_0025.js"
    driver_file.write_text(_VM_TEST_DRIVER, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(driver_file), str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"VM behavioral tests failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert proc.stdout.strip() == "OK"
