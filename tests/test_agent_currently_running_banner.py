"""Deterministic tests for TKT-0032: Currently Running Banner on Active Agent Tabs."""

from __future__ import annotations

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
from nostromo_hq.collectors.agents import _find_active_crews_for_role, collect_agents
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ActiveRoleCrew,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    ProcessWorkload,
    TelemetryPayload,
    TicketsOverviewPayload,
    TicketSummary,
    WorkloadsPayload,
    WorkspacesPayload,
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


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(_make_settings(tmp_path)))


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


def _make_run(
    *,
    ticket_key: str,
    ticket_id: int | None = None,
    project: str = "nostromo-hq",
    status: str = "running",
    crew_id: str | None = "Crew 1",
    source: str = "autopilot",
    active_roles: list[str] | None = None,
    current_stage: str | None = None,
    current_cycle: int | None = None,
    max_cycles: int = 3,
    stage_history: list[CrewStageStep] | None = None,
    started_at: str = "2026-12-10T06:00:00+01:00",
    stage_started_at: str | None = None,
    title: str | None = None,
    branch: str | None = None,
) -> CrewRunInfo:
    return CrewRunInfo(
        ticket_id=ticket_id,
        ticket_key=ticket_key,
        project=project,
        status=status,  # type: ignore[arg-type]
        started_at=started_at,
        stage_started_at=stage_started_at,
        crew_id=crew_id,
        source=source,  # type: ignore[arg-type]
        active_roles=active_roles or [],
        current_stage=current_stage,
        current_cycle=current_cycle,
        max_cycles=max_cycles,
        stage_history=stage_history or [],
        title=title,
        branch=branch,
    )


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
# AC-1: Backend ActiveRoleCrew Metadata, Sanitization, Merging & Backfill
# ---------------------------------------------------------------------------


def test_active_role_crew_model_additive_defaults() -> None:
    """AC-1: ActiveRoleCrew retains backward compatibility and exposes all 6 additive fields."""
    minimal = ActiveRoleCrew(ticket_key="TKT-0032")
    assert minimal.ticket_key == "TKT-0032"
    assert minimal.crew_id is None
    assert minimal.ticket_id is None
    assert minimal.title is None
    assert minimal.project is None
    assert minimal.branch is None
    assert minimal.stage is None
    assert minimal.cycle is None
    assert minimal.max_cycles is None
    assert minimal.source is None
    assert minimal.started_at is None
    assert minimal.stage_started_at is None


def test_collect_agents_populates_rich_active_crews_sanitizes_and_validates(
    tmp_path: Path,
) -> None:
    """AC-1: Populates fields, strips control chars, validates max_cycles, stage_started_at."""
    settings = _make_settings(tmp_path)
    sources = _empty_sources(settings)

    run_clean = _make_run(
        ticket_id=32,
        ticket_key="  TKT-0032 ",
        project=" nostromo-hq ",
        crew_id=" Crew 1 ",
        source="autopilot",
        active_roles=["dev"],
        current_stage="DEV-C2",
        current_cycle=2,
        max_cycles=3,
        started_at=" 2026-12-10T06:00:00+01:00 ",
        stage_started_at="2026-12-10T06:04:00+01:00",
        title="  Show\x00 Banner\n\tfor\x07 Agents  ",
        branch="  feat/TKT-0032-\x1b[31mbanner\x00\n ",
        stage_history=[
            CrewStageStep(
                stage="DEV-C1",
                role="dev",
                step="dev",
                cycle=1,
                status="completed",
                started_at="2026-12-10T06:00:10+01:00",
                finished_at="2026-12-10T06:03:00+01:00",
            ),
            CrewStageStep(
                stage="DEV-C2",
                role="dev",
                step="dev",
                cycle=2,
                status="running",
                started_at="2026-12-10T06:05:30+01:00",
            ),
        ],
    )
    run_bad_max_cycles = CrewRunInfo.model_construct(
        ticket_id=True,  # type: ignore[arg-type]
        ticket_key="TKT-0099",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:02:00+01:00",
        stage_started_at="2026-12-10T06:03:00+01:00",
        crew_id="Crew 2",
        source="cli",
        active_roles=["dev"],
        current_stage="DEV-C1",
        current_cycle=1,
        max_cycles=True,  # type: ignore[arg-type]
        stage_history=[],
        title="Boolean max_cycles probe",
        branch="feat/TKT-0099",
    )
    run_negative_max_cycles = CrewRunInfo.model_construct(
        ticket_id=88,
        ticket_key="TKT-0088",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-10T06:01:00+01:00",
        stage_started_at="2026-12-10T06:02:00+01:00",
        crew_id="Crew 1",
        source="ui",
        active_roles=["qa"],
        current_stage="QA-C1",
        current_cycle=1,
        max_cycles=-2,
        stage_history=[],
        title="Negative max_cycles probe",
        branch=None,
    )

    crew = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        runs=[run_bad_max_cycles, run_clean, run_negative_max_cycles],
    )
    payload = collect_agents(settings, crew=crew, **sources)
    assert payload.status == "ok"

    dev_agent = next(a for a in payload.agents if a.role == "dev")
    assert [c.crew_id for c in dev_agent.active_crews] == ["Crew 1", "Crew 2"]

    c1 = dev_agent.active_crews[0]
    assert c1.ticket_key == "TKT-0032"
    assert c1.ticket_id == 32
    assert c1.project == "nostromo-hq"
    assert c1.title == "Show Banner for Agents"
    assert c1.branch == "feat/TKT-0032-[31mbanner"
    assert c1.stage == "DEV-C2"
    assert c1.cycle == 2
    assert c1.max_cycles == 3
    assert c1.source == "autopilot"
    assert c1.started_at == "2026-12-10T06:00:00+01:00"
    assert c1.stage_started_at == "2026-12-10T06:05:30+01:00"

    c2 = dev_agent.active_crews[1]
    assert c2.ticket_key == "TKT-0099"
    assert c2.ticket_id is None
    assert c2.max_cycles is None
    assert c2.stage_started_at == "2026-12-10T06:03:00+01:00"

    qa_agent = next(a for a in payload.agents if a.role == "qa")
    assert len(qa_agent.active_crews) == 1
    assert qa_agent.active_crews[0].max_cycles is None
    assert qa_agent.active_crews[0].stage_started_at == "2026-12-10T06:02:00+01:00"


def test_collect_agents_merges_duplicates_and_backfills_from_tickets_without_degrading(
    tmp_path: Path,
) -> None:
    """AC-1: Duplicate merge preserves metadata; ticket backfill works; offline never degrades."""
    settings = _make_settings(tmp_path)
    sources = _empty_sources(settings)

    partial_run = _make_run(
        ticket_key="tkt-0032",
        ticket_id=None,
        project="nostromo-hq",
        crew_id="Crew 1",
        active_roles=["dev"],
        current_stage="DEV-C1",
        current_cycle=1,
        max_cycles=3,
        started_at="2026-12-10T06:00:00+01:00",
        stage_started_at="2026-12-10T06:01:00+01:00",
        title=None,
        branch=None,
    )
    complementary_run = _make_run(
        ticket_key="TKT-0032",
        ticket_id=32,
        project="nostromo-hq",
        crew_id=None,
        active_roles=["dev"],
        current_stage=None,
        current_cycle=None,
        max_cycles=3,
        started_at="",
        title="Merged Title From Second Entry",
        branch="feat/TKT-0032-merged",
    )
    needs_ticket_backfill = _make_run(
        ticket_key="tkt-0040",
        ticket_id=None,
        project="",
        crew_id="Crew 2",
        active_roles=["dev"],
        current_stage="DEV-C2",
        current_cycle=2,
        max_cycles=3,
        started_at="2026-12-10T06:05:00+01:00",
        title=None,
        branch=None,
    )

    crew = CrewRunsPayload(
        status="ok",
        runs=[partial_run, complementary_run, needs_ticket_backfill],
    )
    tickets_ok = TicketsOverviewPayload(
        status="ok",
        source="http://127.0.0.1:8081",
        total=2,
        tickets=[
            _make_ticket(
                ticket_id=32,
                ticket_key="TKT-0032",
                title="Ticket Title Should Not Overwrite Crew Title",
                branch="feat/should-not-overwrite",
            ),
            _make_ticket(
                ticket_id=40,
                ticket_key="TKT-0040",
                project="nostromo-tickets",
                title="Backfilled\x00 Ticket\nTitle",
                branch="feat/TKT-0040-backfilled\x07",
            ),
        ],
    )

    payload = collect_agents(settings, crew=crew, tickets=tickets_ok, **sources)
    assert payload.status == "ok"
    dev_agent = next(a for a in payload.agents if a.role == "dev")
    assert len(dev_agent.active_crews) == 2

    c1, c2 = dev_agent.active_crews
    assert c1.crew_id == "Crew 1"
    assert c1.ticket_id == 32
    assert c1.title == "Merged Title From Second Entry"
    assert c1.branch == "feat/TKT-0032-merged"
    assert c1.stage == "DEV-C1"
    assert c1.cycle == 1
    assert c1.started_at == "2026-12-10T06:00:00+01:00"
    assert c1.stage_started_at == "2026-12-10T06:01:00+01:00"

    assert c2.crew_id == "Crew 2"
    assert c2.ticket_id == 40
    assert c2.project == "nostromo-tickets"
    assert c2.title == "Backfilled Ticket Title"
    assert c2.branch == "feat/TKT-0040-backfilled"

    # Unavailable tickets service must NEVER degrade AgentsPayload.status
    tickets_down = TicketsOverviewPayload(
        status="unavailable",
        error="Tickets service unreachable at http://127.0.0.1:8081/api/tickets",
        source="http://127.0.0.1:8081",
        tickets=[],
    )
    payload_down = collect_agents(settings, crew=crew, tickets=tickets_down, **sources)
    assert payload_down.status == "ok"
    assert payload_down.error is None
    dev_down = next(a for a in payload_down.agents if a.role == "dev")
    assert dev_down.active_crews[0].title == "Merged Title From Second Entry"
    assert dev_down.active_crews[1].title is None

    # Backward compatibility: direct helper call without tickets_by_key works
    direct = _find_active_crews_for_role(crew, "dev")
    assert len(direct) == 2


def test_api_agents_and_dashboard_parity_and_tickets_offline_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1: GET /api/agents and GET /api/dashboard serialize identical active_crews."""
    crew_payload = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        active_projects=["nostromo-hq"],
        runs=[
            _make_run(
                ticket_key="TKT-0032",
                ticket_id=None,
                crew_id="Crew 2",
                source="autopilot",
                active_roles=["dev"],
                current_stage="DEV-C1",
                current_cycle=1,
                max_cycles=3,
                started_at="2026-12-10T06:00:00+01:00",
                stage_started_at="2026-12-10T06:01:00+01:00",
                title=None,
                branch=None,
            ),
        ],
    )
    tickets_ok = TicketsOverviewPayload(
        status="ok",
        source="http://127.0.0.1:8081",
        total=1,
        tickets=[
            _make_ticket(
                ticket_id=32,
                ticket_key="TKT-0032",
                title="Show Clear Currently Running Banner on Active Agent Tabs",
                branch="feat/TKT-0032-show-clear-currently-running-banner-crew",
            )
        ],
    )

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.CrewManager.list_runs",
        lambda self: crew_payload,
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _settings: tickets_ok,
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _settings: WorkloadsPayload(status="ok", user="agent"),
    )

    client = _make_client(tmp_path)
    agents_resp = client.get("/api/agents")
    dash_resp = client.get("/api/dashboard")
    assert agents_resp.status_code == 200
    assert dash_resp.status_code == 200

    agents_data = agents_resp.json()
    dash_data = dash_resp.json()
    assert agents_data["status"] == "ok"

    dev_from_agents = next(a for a in agents_data["agents"] if a["role"] == "dev")
    dev_from_dash = next(a for a in dash_data["agents"]["agents"] if a["role"] == "dev")
    assert dev_from_agents["active_crews"] == dev_from_dash["active_crews"]
    assert dev_from_agents["active_crews"][0]["ticket_id"] == 32
    assert (
        dev_from_agents["active_crews"][0]["title"]
        == "Show Clear Currently Running Banner on Active Agent Tabs"
    )
    assert (
        dev_from_agents["active_crews"][0]["branch"]
        == "feat/TKT-0032-show-clear-currently-running-banner-crew"
    )
    assert dev_from_agents["active_crews"][0]["max_cycles"] == 3

    # Now simulate tickets service unreachable
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _settings: TicketsOverviewPayload(
            status="unavailable",
            error="Connection refused",
            source="http://127.0.0.1:8081",
        ),
    )
    offline_resp = client.get("/api/agents")
    assert offline_resp.status_code == 200
    assert offline_resp.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# AC-6 & DES-1..DES-8: HTML, CSS, WCAG AA Contrast, Security & ?v=25 Parity
# ---------------------------------------------------------------------------


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map and attr_map["title"] is not None:
            self.native_titles.append((tag, attr_map["title"]))


def test_static_v19_parity_css_wcag_aa_contrast_and_security_hygiene(tmp_path: Path) -> None:
    """AC-6 & DES-1..DES-8: ?v=25 parity, zero stale ?v=18 in src/, WCAG AA >= 4.5:1, safe DOM."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    css_resp = client.get("/static/styles.css?v=25")
    css_raw_resp = client.get("/static/styles.css")
    js_resp = client.get("/static/app.js?v=25")
    js_raw_resp = client.get("/static/app.js")

    for resp in (root_resp, css_resp, js_resp):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert css_resp.content == css_raw_resp.content
    assert js_resp.content == js_raw_resp.content

    parser = _AssetParser()
    parser.feed(root_resp.text)
    assert parser.stylesheets == ["/static/styles.css?v=25"]
    assert parser.scripts == ["/static/app.js?v=25"]
    assert parser.native_titles == []

    # Zero stale ?v=18 references anywhere in src/
    for src_file in SRC_DIR.rglob("*"):
        if src_file.is_file() and src_file.suffix in {".py", ".html", ".js", ".css"}:
            assert "?v=18" not in src_file.read_text(encoding="utf-8"), (
                f"Stale ?v=18 found in {src_file}"
            )

    css = css_resp.text
    js = js_resp.text
    assert css.count("{") == css.count("}")
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "insertAdjacentHTML" not in js
    assert re.search(r"\.title\s*=", js) is None
    assert 'setAttribute("title"' not in js
    assert "setAttribute('title'" not in js

    # Key CSS contracts for .agent-running-strip
    assert ".agent-running-strip {" in css
    assert "background-color: #122134;" in css
    assert "border-left: 3px solid var(--accent);" in css
    assert "font-variant-numeric: tabular-nums;" in css
    assert ".agent-running-live-dot" in css
    assert ".agent-running-row:focus-visible" in css
    assert "@media (max-width: 767px)" in css
    assert "@media (max-width: 519px)" in css

    # No nested vertical scroll trap on .agent-running-strip
    strip_block_match = re.search(r"\.agent-running-strip\s*\{([^}]*)\}", css)
    assert strip_block_match is not None
    assert "overflow-y" not in strip_block_match.group(1)

    # Programmatic WCAG AA contrast audit (>= 4.5:1) using parsed :root CSS tokens
    tokens = dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;", css))
    strip_bg = "#122134"
    card_bg = tokens["--bg-card"]
    hover_bg = tokens["--bg-hover"]
    info_bg = tokens["--info-bg"]
    neutral_bg = tokens["--neutral-bg"]

    pairs = [
        ("strip kicker", tokens["--info-text"], strip_bg),
        ("strip hint", tokens["--text-secondary"], strip_bg),
        ("crew slot badge", tokens["--info-text"], info_bg),
        ("ticket key chip", tokens["--neutral-text"], neutral_bg),
        ("ticket title rest", tokens["--text-primary"], card_bg),
        ("ticket title hover", tokens["--text-primary"], hover_bg),
        ("stage label rest", tokens["--info-text"], card_bg),
        ("stage label hover", tokens["--info-text"], hover_bg),
        ("elapsed rest", tokens["--text-primary"], card_bg),
        ("elapsed hover", tokens["--text-primary"], hover_bg),
        ("project rest", tokens["--text-secondary"], card_bg),
        ("project hover", tokens["--text-secondary"], hover_bg),
        ("branch rest", tokens["--text-muted"], card_bg),
        ("branch hover", tokens["--text-muted"], hover_bg),
        ("jump cue hover", tokens["--accent"], hover_bg),
    ]
    for label, fg, bg in pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {label}: {fg} on {bg} = {ratio:.2f}:1"


# ---------------------------------------------------------------------------
# AC-2, AC-3, AC-4, AC-5, AC-6: Full Real app.js Node/DOM Runtime Verification
# ---------------------------------------------------------------------------


def test_runtime_currently_running_strip_ticker_jump_multicrew_and_xss(tmp_path: Path) -> None:
    """Full end-to-end Node/DOM test of strip rendering, 1s ticker, jump-to-Boss, 2 crews & XSS."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required for DOM runtime tests"

    client = _make_client(tmp_path)
    app_js = client.get("/static/app.js?v=25").text
    app_js_file = tmp_path / "app_v19.js"
    app_js_file.write_text(app_js, encoding="utf-8")

    # Also verify Node syntax check cleanly
    syntax_check = subprocess.run(
        [node_bin, "--check", str(app_js_file)],
        capture_output=True,
        text=True,
    )
    assert syntax_check.returncode == 0, f"app.js syntax check failed: {syntax_check.stderr}"

    # Verify real collect_agents() payload structure integrates smoothly too
    settings = _make_settings(tmp_path)
    sources = _empty_sources(settings)
    sources["workloads"] = WorkloadsPayload(
        status="ok",
        user="agent",
        pytest_count=1,
        processes=[
            ProcessWorkload(
                pid=999,
                category="pytest",
                command="pytest -q",
                elapsed_seconds=12,
                cpu_percent=5.0,
                mem_percent=1.0,
            )
        ],
    )
    real_workload_only = collect_agents(
        settings,
        crew=CrewRunsPayload(status="ok", runs=[]),
        **sources,
    ).model_dump(mode="json")

    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const appJs = fs.readFileSync(process.env.APP_JS_PATH, "utf8");
const workloadOnlyAgents = JSON.parse(process.env.WORKLOAD_ONLY_AGENTS);

// Patch IIFE to expose internal helpers without auto-fetching on boot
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

for (const tab of ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"]) {
  const btn = mkEl("button", `tab-${tab}`, "tab-btn", { "data-tab": tab });
  const badge = mkEl("span", `tab-status-${tab}`, "badge badge-neutral tab-badge");
  btn.appendChild(badge);
  allTabButtons.push(btn);
}

// Controlled clock & interval tracking
let nowMs = Date.parse("2026-12-10T06:16:12+01:00");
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

function makeAgent(role, label, filename, activeCrews, opts = {}) {
  return {
    role,
    label,
    description: `${label} role`,
    artifact_filename: filename,
    latest_status: "ok",
    is_running: activeCrews.length > 0 || Boolean(opts.is_running),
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
      notes: "TKT-0023 (af1001f): Full-width 14px activity notes; 384/384 tests pass.",
      crew: "Crew 1",
    },
    runs: [
      {
        ts: "2026-12-10T05:30:00+01:00",
        project: "nostromo-hq",
        role,
        status: "ok",
        notes: "TKT-0023 (af1001f): Full-width 14px activity notes; 384/384 tests pass.",
        crew: "Crew 1",
      },
    ],
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
}

(async () => {
  // 1. Idle, workload-only without crew, and malformed active_crews -> strip omitted & 0 timers
  hq.renderAgents(workloadOnlyAgents);
  for (const role of ["boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    const root = hq.els.agentContainers[role];
    assert.strictEqual(
      root.querySelector(".agent-running-strip"),
      null,
      `Strip must be absent on ${role}`
    );
  }
  assert.strictEqual(activeIntervals.size, 0, "No elapsed timer when idle");

  hq.renderAgentView(
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      null,
      { ticket_key: "   ", crew_id: "Crew 1" },
      { ticket_key: 12345, crew_id: "Crew 2" },
    ])
  );
  assert.strictEqual(hq.els.agentContainers.dev.querySelector(".agent-running-strip"), null);
  assert.strictEqual(hq.state.agentElapsedTimerId, null);
  for (const role of ["boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    const clearBtn = hq.els.agentContainers[role].querySelector(".workload-clear-btn");
    if (clearBtn && !clearBtn.disabled) {
      clearBtn.click();
    }
  }
  assert.strictEqual(activeIntervals.size, 0);

  // 2. Active across all 5 roles, labels, placement & Report/History persistence
  const ticketsList = [];
  for (let i = 1; i <= 12; i += 1) {
    const key = `TKT-${String(i).padStart(4, "0")}`;
    ticketsList.push({
      id: i,
      ticket_key: key,
      project: "nostromo-hq",
      type: "feature",
      title: `Ticket ${key} Title From Tickets Overview`,
      description: `Reasoning for ${key}`,
      status: i === 10 ? "in_progress" : i === 11 ? "in_review" : "open",
      branch: `feat/${key.toLowerCase()}-branch`,
      created_at: "2026-12-10T05:00:00+01:00",
      updated_at: "2026-12-10T06:00:00+01:00",
    });
    mockTicketDetails.set(String(i), {
      ...ticketsList[ticketsList.length - 1],
      context: [],
    });
  }

  hq.state.latestTickets = {
    status: "ok",
    source: "http://127.0.0.1:8081",
    total: ticketsList.length,
    by_status: { open: 10, in_progress: 1, in_review: 1, blocked: 0, done: 0 },
    projects: ["nostromo-hq"],
    tickets: ticketsList,
  };
  hq.state.latestCrew = {
    status: "ok",
    max_concurrent_crews: 2,
    runs: [
      {
        ticket_id: 12,
        ticket_key: "TKT-0012",
        project: "nostromo-hq",
        status: "running",
        title: "Fallback Title From Crew State",
        branch: "feat/tkt-0012-from-crew",
        started_at: "2026-12-10T06:15:27+01:00",
        source: "ui",
      },
    ],
  };

  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", [
        {
          crew_id: "Crew 2",
          ticket_key: "TKT-0011",
          ticket_id: 11,
          title: "Ship Completed Branch",
          project: "nostromo-hq",
          branch: "feat/tkt-0011",
          stage: "BOSS-SHIP",
          cycle: 2,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T06:10:00+01:00",
        },
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0010",
          ticket_id: 10,
          title: null, // fallback to latestTickets
          project: "nostromo-hq",
          branch: null, // fallback to latestTickets
          stage: "BOSS-PLAN",
          cycle: 1,
          max_cycles: 3,
          source: "ui",
          started_at: "2026-12-10T06:11:12+01:00",
        },
      ]),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0012",
          project: "nostromo-hq",
          stage: "UI-DESIGNER",
          cycle: 1,
          max_cycles: 3,
          source: "cli",
          started_at: "not-a-valid-date",
          stage_started_at: "2026-12-10T06:15:27+01:00",
        },
      ]),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
        {
          crew_id: "Crew 2",
          ticket_key: "TKT-0011",
          ticket_id: 11,
          title: "Second Active Dev Ticket",
          project: "nostromo-hq",
          branch: "feat/tkt-0011-second",
          stage: "DEV-C2",
          cycle: 2,
          max_cycles: true, // invalid bool -> omit /N
          source: "autopilot",
          started_at: "2026-12-10T06:20:00+01:00", // future clock skew -> clamp 0s
        },
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0010",
          ticket_id: 10,
          title: "Primary Active Dev Ticket",
          project: "nostromo-hq",
          branch: "feat/tkt-0010-primary",
          stage: "DEV-C1",
          cycle: 1,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T06:10:00+01:00", // exactly 6m 12s ago
        },
      ]),
      makeAgent("qa", "QA", "QA_REPORT.md", [
        {
          crew_id: null, // fallback to "Crew"
          ticket_key: "TKT-9999", // absent everywhere -> fallback to ticket_key
          project: null,
          branch: null,
          stage: "QA-C2",
          cycle: 2,
          max_cycles: -1, // invalid negative -> omit /N
          source: "cli",
          started_at: null,
          stage_started_at: null, // neither valid -> "—"
        },
      ]),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", [
        {
          crew_id: "Crew 1",
          ticket_key: "TKT-0010",
          ticket_id: 10,
          title: "Audit Visual Contrast",
          project: "nostromo-hq",
          branch: "feat/tkt-0010-primary",
          stage: "UI-GRADER-C1",
          cycle: 1,
          max_cycles: 3,
          source: "autopilot",
          started_at: "2026-12-10T05:11:12+01:00", // 1h 5m ago
        },
      ]),
    ],
  });

  // Verify placement directly above .agent-latest-box inside .agent-summary-body
  const devBody = hq.els.agentContainers.dev.querySelector(".agent-summary-body");
  assert.strictEqual(devBody.children[0].classList.contains("kpi-strip"), true);
  assert.strictEqual(devBody.children[1].classList.contains("agent-running-strip"), true);
  assert.strictEqual(devBody.children[2].classList.contains("agent-latest-box"), true);

  // Verify strip remains visible on Run History subview while Latest Activity hides,
  // and coexists cleanly with TKT-0023 full-width structured-chip activity notes.
  const devHistoryBtn = hq.els.agentContainers.dev.querySelector("#agent-dev-tab-history");
  devHistoryBtn.click();
  assert.strictEqual(devBody.children[1].hidden, false);
  assert.strictEqual(devBody.children[1].classList.contains("hidden"), false);
  assert.strictEqual(devBody.children[2].hidden, true);
  const devHistoryPanel = hq.els.agentContainers.dev.querySelector("#agent-dev-panel-history");
  assert.strictEqual(devHistoryPanel.hidden, false);
  const devNoteRow = devHistoryPanel.querySelector(".note-activity-row");
  assert(devNoteRow, "TKT-0023 structured activity note row must render inside Run History");
  assert.strictEqual(devNoteRow.querySelector(".note-lead-ticket").textContent, "TKT-0023");
  assert.strictEqual(devNoteRow.querySelector(".note-token-sha").textContent, "af1001f");
  assert.strictEqual(
    devNoteRow.querySelector(".note-token-tests").textContent,
    "384/384 tests pass"
  );

  // Verify 2-crew slot sorting & labels on Dev
  const devRows = devBody.children[1].querySelectorAll(".agent-running-row");
  assert.strictEqual(devRows.length, 2);
  assert.strictEqual(devRows[0].getAttribute("data-crew-slot"), "Crew 1");
  assert.strictEqual(devRows[0].getAttribute("data-ticket-key"), "TKT-0010");
  assert.strictEqual(devRows[0].querySelector(".agent-running-stage").textContent, "Dev · C1/3");
  assert.strictEqual(devRows[0].querySelector(".agent-running-elapsed").textContent, "6m 12s");
  assert.strictEqual(
    devRows[0].querySelector(".agent-running-branch").textContent,
    "feat/tkt-0010-primary"
  );
  assert.strictEqual(devRows[0].querySelectorAll(".badge").length, 2);
  const devStripHeader = devBody.children[1].querySelector(".agent-running-header");
  assert.strictEqual(devStripHeader.querySelectorAll(".badge").length, 0);

  // Row 2: invalid bool max_cycles omitted, future clock skew clamped to 0s
  assert.strictEqual(devRows[1].getAttribute("data-crew-slot"), "Crew 2");
  assert.strictEqual(devRows[1].querySelector(".agent-running-stage").textContent, "Dev · C2");
  assert.strictEqual(devRows[1].querySelector(".agent-running-elapsed").textContent, "0s");

  // Boss pre-cycle stages (slot sorted, never appends cycle)
  const bossRows = hq.els.agentContainers.boss.querySelectorAll(".agent-running-row");
  assert.strictEqual(bossRows.length, 2);
  assert.strictEqual(bossRows[0].querySelector(".agent-running-stage").textContent, "Boss · Plan");
  assert.strictEqual(
    bossRows[0].querySelector(".agent-running-title").textContent,
    "Ticket TKT-0010 Title From Tickets Overview"
  );
  assert.strictEqual(bossRows[1].querySelector(".agent-running-stage").textContent, "Boss · Ship");

  // UI-Designer: fallback to stage_started_at on invalid started_at -> 45s, never appends cycle
  const designRow = hq.els.agentContainers["ui-designer"].querySelector(".agent-running-row");
  assert.strictEqual(designRow.querySelector(".agent-running-stage").textContent, "UI-Designer");
  assert.strictEqual(designRow.querySelector(".agent-running-elapsed").textContent, "45s");

  // QA: missing crew_id -> "Crew", missing timestamps -> "—", no .agent-running-meta
  const qaRow = hq.els.agentContainers.qa.querySelector(".agent-running-row");
  assert.strictEqual(qaRow.getAttribute("data-crew-slot"), "Crew");
  assert.strictEqual(qaRow.querySelector(".agent-running-title").textContent, "TKT-9999");
  assert.strictEqual(qaRow.querySelector(".agent-running-stage").textContent, "QA · C2");
  const qaElapsed = qaRow.querySelector(".agent-running-elapsed");
  assert.strictEqual(qaElapsed.textContent, "—");
  assert.strictEqual(qaElapsed.hasAttribute("data-started-at"), false);
  assert.strictEqual(qaRow.querySelector(".agent-running-meta"), null);

  // UI-Grader: 1h 5m elapsed & human-readable stage
  const uigRow = hq.els.agentContainers["ui-grader"].querySelector(".agent-running-row");
  assert.strictEqual(uigRow.querySelector(".agent-running-stage").textContent, "UI-Grader · C1/3");
  assert.strictEqual(uigRow.querySelector(".agent-running-elapsed").textContent, "1h 5m");

  // Tooltip & zero native title check
  assert.strictEqual(devRows[0].hasAttribute("title"), false);
  const devTip = devRows[0].getAttribute("data-tooltip");
  assert(devTip.includes("TKT-0010: Primary Active Dev Ticket"));
  assert(devTip.includes("Autopilot"));
  assert(devTip.includes("DEV-C1"));
  assert(devTip.includes("Branch: feat/tkt-0010-primary"));
  assert(devTip.includes("Started:"));
  assert(devRows[0].getAttribute("aria-label").includes("open in Boss tab"));

  // 3. Live 1s elapsed ticker: single agentElapsedTimerId interval, mutates .textContent in place
  for (const role of ["boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    const clearBtn = hq.els.agentContainers[role].querySelector(".workload-clear-btn");
    if (clearBtn && !clearBtn.disabled) {
      clearBtn.click();
    }
  }
  assert.strictEqual(activeIntervals.size, 1, "Exactly one 1s elapsed interval active");
  const firstTimerEntry = Array.from(activeIntervals.values())[0];
  assert.strictEqual(firstTimerEntry.ms, 1000);
  const elapsedNodeBeforeTick = devRows[0].querySelector(".agent-running-elapsed");
  nowMs += 3000;
  firstTimerEntry.fn();
  assert.strictEqual(devRows[0].querySelector(".agent-running-elapsed"), elapsedNodeBeforeTick);
  assert.strictEqual(elapsedNodeBeforeTick.textContent, "6m 15s");
  assert.strictEqual(designRow.querySelector(".agent-running-elapsed").textContent, "48s");

  // Re-render (simulating 15s dashboard poll) must NOT create duplicate intervals
  const createdBeforePoll = totalIntervalsCreated;
  hq.renderAgentView(makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
    {
      crew_id: "Crew 1",
      ticket_key: "TKT-0010",
      ticket_id: 10,
      title: "Primary Active Dev Ticket",
      project: "nostromo-hq",
      branch: "feat/tkt-0010-primary",
      stage: "DEV-C1",
      cycle: 1,
      max_cycles: 3,
      source: "autopilot",
      started_at: "2026-12-10T06:10:00+01:00",
    },
  ]));
  assert.strictEqual(activeIntervals.size, 1);
  assert.strictEqual(totalIntervalsCreated, createdBeforePoll);

  // 4. Click jump to #boss: clears mismatched status filter, expands >8 list, opens mobile detail
  hq.state.bossTicketStatusFilter = "done";
  hq.state.bossTicketsExpanded = false;
  viewportWidth = 390;
  devRows[0].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert.strictEqual(hq.state.bossTicketStatusFilter, "");
  assert.strictEqual(hq.state.bossTicketsExpanded, true);
  assert.strictEqual(String(hq.state.selectedBossTicketId), "10");
  assert.strictEqual(byId.get("boss-tickets-panel").getAttribute("data-mobile-view"), "detail");

  // Clicking row 2 independently selects ticket 11
  hq.setActiveTab("dev");
  devRows[1].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert.strictEqual(String(hq.state.selectedBossTicketId), "11");

  // Clicking QA row absent from latestTickets & without ticket_id -> clean notice
  hq.setActiveTab("qa");
  qaRow.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(hq.state.activeTab, "boss");
  assert(byId.get("boss-tickets-notice").textContent.includes("TKT-9999"));

  // 5. XSS safety: HTML payloads render strictly as inert text
  const xss = '<img src=x onerror=alert(1)>';
  hq.renderAgentView(
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      {
        crew_id: xss,
        ticket_key: `TKT-7777 ${xss}`,
        title: xss,
        project: xss,
        branch: `feat/${xss}`,
        stage: "DEV-C1",
        cycle: 1,
        max_cycles: 3,
        source: "cli",
        started_at: "2026-12-10T06:15:00+01:00",
      },
    ])
  );
  const xssStrip = hq.els.agentContainers.dev.querySelector(".agent-running-strip");
  const badTags = findAll(xssStrip, (n) => n.tagName === "IMG" || n.tagName === "SCRIPT");
  assert.strictEqual(badTags.length, 0);
  assert.strictEqual(xssStrip.querySelector(".agent-running-title").textContent, xss);
  assert.strictEqual(xssStrip.querySelector(".agent-running-branch").textContent, `feat/${xss}`);

  // 6. Active -> Idle lifecycle clears the 1s interval cleanly
  hq.renderAgents({
    status: "ok",
    agents: [
      makeAgent("boss", "Boss", "SPEC.md", []),
      makeAgent("ui-designer", "UI-Designer", "DESIGN.md", []),
      makeAgent("dev", "Dev", "DEV_HANDOFF.md", []),
      makeAgent("qa", "QA", "QA_REPORT.md", []),
      makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", []),
    ],
  });
  assert.strictEqual(
    activeIntervals.size,
    0,
    "Elapsed interval must clear when all agents become idle"
  );

  // Idle -> Active starts a single fresh interval
  hq.renderAgentView(
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", [
      {
        crew_id: "Crew 1",
        ticket_key: "TKT-0010",
        title: "Reactivated Run",
        project: "nostromo-hq",
        stage: "DEV-C1",
        cycle: 1,
        max_cycles: 3,
        source: "autopilot",
        started_at: "2026-12-10T06:16:00+01:00",
      },
    ])
  );
  assert.strictEqual(activeIntervals.size, 1, "Single fresh interval starts on idle -> active");

  console.log("ALL_DOM_ASSERTIONS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script],
        env={
            "APP_JS_PATH": str(app_js_file),
            "WORKLOAD_ONLY_AGENTS": json.dumps(real_workload_only),
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"Node DOM test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "ALL_DOM_ASSERTIONS_PASSED" in proc.stdout
