"""Adversarial QA GÖDEL Check regression tests for TKT-0032 (Currently Running Banner)."""

from __future__ import annotations

import hashlib
import re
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
from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._test_helpers import make_settings

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src" / "nostromo_hq"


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


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Control-char-only inputs, Unicode preservation, bool/zero/float rejection
# ---------------------------------------------------------------------------


def test_godel_control_char_only_unicode_boolean_and_zero_cycle_sanitization(
    tmp_path: Path,
) -> None:
    """Control-char-only fields backfill cleanly; Unicode survives; bool/0/float rejected."""
    settings = make_settings(
        tmp_path, ensure_workspace=True, telemetry_text="", workload_user="agent"
    )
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

    client = TestClient(
        create_app(
            make_settings(tmp_path, ensure_workspace=True, telemetry_text="", workload_user="agent")
        )
    )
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
# GÖDEL Probe 7: Exhaustive CSS Contrast, Touch Targets, Reduced Motion & Cache Hygiene
# ---------------------------------------------------------------------------


def test_godel_static_css_v19_contrast_reduced_motion_and_touch_target_contracts(
    tmp_path: Path,
) -> None:
    """Verify full contrast matrix (hover/focus), touch heights, reduced motion & hash parity."""
    client = TestClient(
        create_app(
            make_settings(tmp_path, ensure_workspace=True, telemetry_text="", workload_user="agent")
        )
    )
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
