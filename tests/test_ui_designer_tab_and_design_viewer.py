"""Deterministic unit and integration tests for TKT-0019 (UI-Designer tab & DESIGN.md viewer)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import (
    MAX_AGENT_RUNS,
    MAX_PREVIEW_CHARS,
    MAX_PREVIEW_LINES,
    _resolve_active_crew_stage_for_role,
    collect_agents,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentRole,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    ProcessWorkload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from tests._static_bundle import (
    materialized_app_js_path,
)


def _write_jsonl(path: Path, records: list[dict[str, str]]) -> None:
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )


def _find_node_binary() -> str | None:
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


class _AssetAndTabParser(HTMLParser):
    """Collect stylesheets, scripts, tab buttons, tab panels, and native title attrs."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.tabs: list[dict[str, str]] = []
        self.tab_panels: list[dict[str, str]] = []
        self.elements_with_title: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if tag == "button" and attr_map.get("role") == "tab":
            self.tabs.append(attr_map)
        if attr_map.get("role") == "tabpanel":
            self.tab_panels.append(attr_map)
        if "title" in attr_map:
            self.elements_with_title.append((tag, attr_map.get("id", "")))


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=0,
            by_status={"open": 0, "in_progress": 0, "in_review": 0, "blocked": 0, "done": 0},
        ),
    )
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "workspace",
            telemetry_file=tmp_path / "runs.jsonl",
            workload_user="agent",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            crew_state_dir=tmp_path / "crew-state",
        )
    )
    return TestClient(app)


# ---------------------------------------------------------------------------
# AC-1 & AC-2: Backend AgentRole, _AgentDefinition, DESIGN.md & Telemetry
# ---------------------------------------------------------------------------


def test_ac1_agent_role_literal_and_definition_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1: AgentRole and collect_agents() expose 5 roles in canonical pipeline order."""
    assert list(get_args(AgentRole)) == ["boss", "ui-designer", "dev", "qa", "ui-grader"]

    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq" / ".agent-board" / "screenshots").mkdir(parents=True)
    (workspace / "nostromo-hq" / ".agent-board" / "DESIGN.md").write_text(
        "# Design Spec\n\nPrimary focus above the fold.\n",
        encoding="utf-8",
    )
    (workspace / "nostromo-hq" / ".agent-board" / "screenshots" / "shot.png").write_bytes(
        b"\x89PNG\r\n"
    )

    workloads = WorkloadsPayload(
        status="ok",
        user="agent",
        pytest_count=1,
        chromium_count=1,
        processes=[
            ProcessWorkload(
                pid=101,
                category="pytest",
                command="uv run pytest",
                elapsed_seconds=5,
                cpu_percent=12.0,
                mem_percent=1.5,
            ),
            ProcessWorkload(
                pid=202,
                category="chromium",
                command="chromium --headless",
                elapsed_seconds=3,
                cpu_percent=8.0,
                mem_percent=2.5,
            ),
        ],
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    payload = collect_agents(settings, workloads=workloads)
    assert [a.role for a in payload.agents] == [
        "boss",
        "ui-designer",
        "dev",
        "qa",
        "ui-grader",
    ]

    designer = payload.agents[1]
    assert designer.role == "ui-designer"
    assert designer.label == "UI-Designer"
    assert designer.description == "UI/UX Architecture & Visual Hierarchy — authors DESIGN.md"
    assert designer.artifact_filename == "DESIGN.md"
    assert designer.workload_categories == []
    assert designer.active_processes == []
    assert designer.active_containers == []
    assert designer.is_running is False
    assert len(designer.artifacts) == 1
    assert designer.artifacts[0].filename == "DESIGN.md"
    assert designer.artifacts[0].related_files == []  # include_screenshots=False


def test_ac2_design_md_sorting_truncation_symlink_utf8_and_telemetry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2: DESIGN.md previews sort newest-first, guard symlinks/UTF-8, and aggregate runs."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    workspace = tmp_path / "workspace"
    proj_old = workspace / "alpha"
    proj_new = workspace / "beta"
    proj_lines = workspace / "gamma"
    proj_chars = workspace / "delta"
    proj_escape = workspace / "escape"
    proj_bad_utf8 = workspace / "badutf8"

    for p in (proj_old, proj_new, proj_lines, proj_chars, proj_escape, proj_bad_utf8):
        (p / ".agent-board").mkdir(parents=True)

    old_doc = proj_old / ".agent-board" / "DESIGN.md"
    new_doc = proj_new / ".agent-board" / "DESIGN.md"
    old_doc.write_text("# Old Design\n", encoding="utf-8")
    new_doc.write_text("# New Design\n", encoding="utf-8")
    os.utime(old_doc, (1_700_000_000, 1_700_000_000))
    os.utime(new_doc, (1_700_010_000, 1_700_010_000))

    lines_doc = proj_lines / ".agent-board" / "DESIGN.md"
    lines_doc.write_text(
        "\n".join(f"Line {idx}" for idx in range(1, MAX_PREVIEW_LINES + 25)),
        encoding="utf-8",
    )
    os.utime(lines_doc, (1_700_005_000, 1_700_005_000))

    chars_doc = proj_chars / ".agent-board" / "DESIGN.md"
    chars_doc.write_text("z" * (MAX_PREVIEW_CHARS + 300), encoding="utf-8")
    os.utime(chars_doc, (1_700_004_000, 1_700_004_000))

    secret = tmp_path / "host-secret.txt"
    secret.write_text("DO_NOT_LEAK_SECRET", encoding="utf-8")
    (proj_escape / ".agent-board" / "DESIGN.md").symlink_to(secret)

    (proj_bad_utf8 / ".agent-board" / "DESIGN.md").write_bytes(b"\xff\xfe\xfd broken")

    records: list[dict[str, str]] = []
    # Create MAX_AGENT_RUNS + 5 ui-designer records (including mixed-case role)
    for idx in range(MAX_AGENT_RUNS + 5):
        status = (
            "ok" if idx % 4 == 0 else "pass" if idx % 4 == 1 else "fail" if idx % 4 == 2 else "warn"
        )
        role = "UI-Designer" if idx % 3 == 0 else "ui-designer"
        records.append(
            {
                "ts": f"2026-12-09T10:{idx // 60:02d}:{idx % 60:02d}+01:00",
                "project": "beta",
                "role": role,
                "status": status,
                "notes": f"Design run #{idx}",
            }
        )
    telemetry_file = tmp_path / "runs.jsonl"
    _write_jsonl(telemetry_file, records)

    client = _make_client(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )

    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    agents_json = agents_resp.json()
    assert agents_json["status"] == "degraded"
    assert [a["role"] for a in agents_json["agents"]] == [
        "boss",
        "ui-designer",
        "dev",
        "qa",
        "ui-grader",
    ]

    designer = agents_json["agents"][1]
    assert designer["total_runs"] == MAX_AGENT_RUNS + 5
    assert len(designer["runs"]) == MAX_AGENT_RUNS
    assert (
        designer["ok_count"]
        + designer["pass_count"]
        + designer["fail_count"]
        + designer["other_count"]
        == MAX_AGENT_RUNS + 5
    )
    expected_rate = round(
        ((designer["ok_count"] + designer["pass_count"]) / (MAX_AGENT_RUNS + 5)) * 100.0, 1
    )
    assert designer["success_rate_percent"] == expected_rate
    assert designer["latest_run"]["notes"] == f"Design run #{MAX_AGENT_RUNS + 4}"

    by_project = {art["project"]: art for art in designer["artifacts"]}
    # Newest valid doc is beta, older is alpha
    valid_order = [art["project"] for art in designer["artifacts"] if art["error"] is None]
    assert valid_order == ["beta", "gamma", "delta", "alpha"]

    assert by_project["gamma"]["truncated"] is True
    assert by_project["gamma"]["line_count"] == MAX_PREVIEW_LINES + 24
    assert len(by_project["gamma"]["preview"].splitlines()) == MAX_PREVIEW_LINES

    assert by_project["delta"]["truncated"] is True
    assert len(by_project["delta"]["preview"]) <= MAX_PREVIEW_CHARS

    assert by_project["escape"]["error"] is not None
    assert "outside .agent-board" in by_project["escape"]["error"]
    assert by_project["escape"]["preview"] == ""
    assert "DO_NOT_LEAK_SECRET" not in json.dumps(agents_json)

    assert by_project["badutf8"]["error"] is not None
    assert "Failed to read" in by_project["badutf8"]["error"]
    assert by_project["badutf8"]["preview"] == ""

    # Overview telemetry filters on /api/dashboard must not alter dashboard.agents ui-designer stats
    filtered_dash = client.get("/api/dashboard?role=qa&status=fail")
    assert filtered_dash.status_code == 200
    dash_json = filtered_dash.json()
    assert dash_json["telemetry"]["runs"] == []
    dash_designer = next(a for a in dash_json["agents"]["agents"] if a["role"] == "ui-designer")
    assert dash_designer["total_runs"] == MAX_AGENT_RUNS + 5


# ---------------------------------------------------------------------------
# AC-3 & GÖDEL Probe 1: Live UI-DESIGNER Crew Stage Mapping & Isolation
# ---------------------------------------------------------------------------


def test_ac3_and_godel_pre_cycle_fallback_and_multi_crew_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3 & GÖDEL #1: UI-DESIGNER maps strictly to ui-designer with active_cycle=None."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    settings = DashboardSettings(
        workspace_dir=tmp_path / "workspace",
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    (tmp_path / "workspace").mkdir()
    empty_workloads = WorkloadsPayload(status="ok", user="agent")

    # 1. Synthetic fallback: stage_history=[] + stray current_cycle=2 -> active_cycle MUST be None
    synthetic_design_run = CrewRunInfo(
        ticket_id=19,
        ticket_key="TKT-0019",
        project="nostromo-hq",
        status="running",
        pid=9101,
        started_at="2026-12-10T02:00:00+01:00",
        active_roles=["ui-designer"],
        current_stage="UI-DESIGNER",
        current_cycle=2,
        stage_history=[],
    )
    assert _resolve_active_crew_stage_for_role(synthetic_design_run, "ui-designer") == (
        "UI-DESIGNER",
        None,
    )

    # Even if a synthetic CrewStageStep carries a stray cycle, ui-designer still resolves cycle=None
    history_design_run = CrewRunInfo(
        ticket_id=20,
        ticket_key="TKT-0020",
        project="nostromo-hq",
        status="running",
        pid=9102,
        started_at="2026-12-10T02:01:00+01:00",
        active_roles=["ui-designer"],
        current_stage="UI-DESIGNER",
        current_cycle=3,
        stage_history=[
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                cycle=3,
                status="running",
            )
        ],
    )
    assert _resolve_active_crew_stage_for_role(history_design_run, "ui-designer") == (
        "UI-DESIGNER",
        None,
    )

    # 2. Parallel verification stage QA-C1 + UI-GRADER-C1 MUST NOT collide with ui-designer
    verify_only_run = CrewRunInfo(
        ticket_id=21,
        ticket_key="TKT-0021",
        project="nostromo-tickets",
        status="running",
        pid=9103,
        started_at="2026-12-10T02:02:00+01:00",
        active_roles=["qa", "ui-grader"],
        current_stage="QA-C1 + UI-GRADER-C1",
        current_cycle=1,
        stage_history=[],
    )
    assert _resolve_active_crew_stage_for_role(verify_only_run, "ui-designer") == (None, None)

    # Single-token UI-GRADER-C1 MUST NOT collide with ui-designer (no prefix overlap)
    single_ui_grader_run = CrewRunInfo(
        ticket_id=22,
        ticket_key="TKT-0022",
        project="nostromo-tickets",
        status="running",
        pid=9104,
        started_at="2026-12-10T02:03:00+01:00",
        active_roles=["ui-grader"],
        current_stage="UI-GRADER-C1",
        current_cycle=1,
        stage_history=[],
    )
    assert _resolve_active_crew_stage_for_role(single_ui_grader_run, "ui-designer") == (None, None)
    assert _resolve_active_crew_stage_for_role(single_ui_grader_run, "ui-grader") == (
        "UI-GRADER-C1",
        1,
    )

    # Verify via collect_agents() when only QA+UI-Grader run
    verify_payload = collect_agents(
        settings,
        workloads=empty_workloads,
        crew=CrewRunsPayload(status="ok", runs=[verify_only_run]),
    )
    verify_by_role = {a.role: a for a in verify_payload.agents}
    assert verify_by_role["ui-designer"].is_running is False
    assert verify_by_role["ui-designer"].active_ticket_key is None
    assert verify_by_role["ui-designer"].active_stage is None
    assert verify_by_role["qa"].is_running is True
    assert verify_by_role["ui-grader"].is_running is True

    # 3. Concurrent multi-crew: Crew 1 in UI-DESIGNER (TKT-A), Crew 2 in QA+UI (TKT-B)
    crew_a = CrewRunInfo(
        ticket_id=101,
        ticket_key="TKT-A",
        project="nostromo-hq",
        crew_id="Crew 1",
        status="running",
        pid=9201,
        started_at="2026-12-10T02:05:00+01:00",
        active_roles=["ui-designer"],
        current_stage="UI-DESIGNER",
        current_cycle=2,  # stray cycle to prove fallback strips it
        stage_history=[],
    )
    crew_b = CrewRunInfo(
        ticket_id=102,
        ticket_key="TKT-B",
        project="nostromo-tickets",
        crew_id="Crew 2",
        status="running",
        pid=9202,
        started_at="2026-12-10T02:06:00+01:00",
        active_roles=["qa", "ui-grader"],
        current_stage="QA-C2 + UI-GRADER-C2",
        current_cycle=2,
        stage_history=[
            CrewStageStep(stage="QA-C2", role="qa", step="verify", cycle=2, status="running"),
            CrewStageStep(
                stage="UI-GRADER-C2",
                role="ui-grader",
                step="verify",
                cycle=2,
                status="running",
            ),
        ],
    )
    multi = collect_agents(
        settings,
        workloads=empty_workloads,
        crew=CrewRunsPayload(status="ok", runs=[crew_a, crew_b]),
    )
    by_role = {a.role: a for a in multi.agents}

    assert by_role["ui-designer"].is_running is True
    assert by_role["ui-designer"].active_ticket_key == "TKT-A"
    assert by_role["ui-designer"].active_stage == "UI-DESIGNER"
    assert by_role["ui-designer"].active_cycle is None

    assert by_role["qa"].is_running is True
    assert by_role["qa"].active_ticket_key == "TKT-B"
    assert by_role["qa"].active_stage == "QA-C2"
    assert by_role["qa"].active_cycle == 2

    assert by_role["ui-grader"].is_running is True
    assert by_role["ui-grader"].active_ticket_key == "TKT-B"
    assert by_role["ui-grader"].active_stage == "UI-GRADER-C2"
    assert by_role["ui-grader"].active_cycle == 2

    assert by_role["boss"].is_running is False
    assert by_role["dev"].is_running is False


# ---------------------------------------------------------------------------
# AC-4 & AC-6: Static HTML, CSS, Content-Hash Cache-Busting, & Hygiene Contracts
# ---------------------------------------------------------------------------


def test_ac4_ac6_html_tab_order_css_mobile_rules_and_v14_cache_hygiene(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4 & AC-6: 6-tab pipeline order, zero native titles, content-hash parity, balanced CSS."""
    client = _make_client(tmp_path, monkeypatch)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text

    parser = _AssetAndTabParser()
    parser.feed(html)

    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.elements_with_title == []

    # Exact 6-tab pipeline order
    assert [tab["data-tab"] for tab in parser.tabs] == [
        "overview",
        "boss",
        "ui-designer",
        "dev",
        "qa",
        "ui-grader",
    ]
    assert [tab["id"] for tab in parser.tabs] == [
        "tab-overview",
        "tab-boss",
        "tab-ui-designer",
        "tab-dev",
        "tab-qa",
        "tab-ui-grader",
    ]

    designer_tab = parser.tabs[2]
    assert designer_tab["aria-controls"] == "panel-tab-ui-designer"
    assert designer_tab["aria-selected"] == "false"
    assert designer_tab["tabindex"] == "-1"
    assert 'id="tab-status-ui-designer"' in html

    assert [panel["id"] for panel in parser.tab_panels] == [
        "panel-tab-overview",
        "panel-tab-boss",
        "panel-tab-ui-designer",
        "panel-tab-dev",
        "panel-tab-qa",
        "panel-tab-ui-grader",
    ]
    designer_panel = parser.tab_panels[2]
    assert designer_panel["aria-labelledby"] == "tab-ui-designer"
    assert designer_panel["data-agent-role"] == "ui-designer"
    assert "hidden" in designer_panel

    # Asset byte parity & Cache-Control: no-cache
    for versioned, unversioned in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        u_resp = client.get(unversioned)
        assert v_resp.status_code == 200
        assert u_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert u_resp.headers.get("cache-control") == "no-cache"
        assert versioned == f"{unversioned}?v={hashlib.sha256(u_resp.content).hexdigest()[:8]}"
        assert v_resp.content == u_resp.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Zero innerHTML, zero native title assignments
    assert "innerHTML" not in js
    assert not re.search(r'\.setAttribute\(\s*["\']title["\']', js)

    # Balanced CSS braces and tightened mobile <=640px tab-bar rules
    assert css.count("{") == css.count("}")
    mobile_block_match = re.search(
        r"@media\s*\(max-width:\s*640px\)\s*\{(.+?)@media\s*\(max-width:\s*767px\)", css, re.S
    )
    assert mobile_block_match is not None
    mobile_block = mobile_block_match.group(1)
    assert "padding: 5px;" in mobile_block
    assert "gap: 5px;" in mobile_block
    assert "min-height: 36px;" in mobile_block
    assert ".tab-badge" in mobile_block

    # Valid JS syntax check
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"
    js_path = materialized_app_js_path()
    syntax_proc = subprocess.run(
        [node_bin, "--check", str(js_path)], capture_output=True, text=True
    )
    assert syntax_proc.returncode == 0, f"app.js syntax error: {syntax_proc.stderr}"


# ---------------------------------------------------------------------------
# AC-4, AC-5, DES-4..DES-8: Real JS Runtime Verification in Node VM
# ---------------------------------------------------------------------------


def test_ac4_ac5_frontend_ui_designer_panel_telemetry_links_keyboard_and_scroll(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify live badges, Design/Run History switcher, copy isolation, scroll preservation,
    Overview Telemetry clickable ui-designer links, hash routing, and 6-tab keyboard nav.
    """
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client(tmp_path, monkeypatch)
    js_src = client.get("/static/app.js").text
    app_js_file = tmp_path / "app_runtime.js"
    app_js_file.write_text(js_src, encoding="utf-8")

    snapshots_path = tmp_path / "dashboard_snapshots.json"
    snap1: dict[str, object] = {
        "generated_at": "2026-12-10T02:10:00+01:00",
        "git_commit": "abc1234",
        "metrics": {
            "status": "ok",
            "error": None,
            "source": "host-pulse",
            "cpu": None,
            "memory": None,
            "disk": None,
            "cgroup": None,
            "uptime_seconds": 120,
            "uptime_source": "host-pulse",
        },
        "workspaces": {
            "status": "ok",
            "error": None,
            "workspace_dir": "/tmp",
            "total_projects": 2,
            "dirty_projects": 0,
            "projects": [],
        },
        "telemetry": {
            "status": "ok",
            "error": None,
            "telemetry_file": "/tmp/runs.jsonl",
            "total_runs": 3,
            "filtered_runs": 3,
            "ok_count": 3,
            "pass_count": 0,
            "fail_count": 0,
            "other_count": 0,
            "pass_rate_percent": None,
            "success_rate_percent": 100.0,
            "malformed_lines_count": 0,
            "available_projects": ["nostromo-hq", "nostromo-tickets"],
            "available_roles": ["boss", "ui-designer"],
            "available_statuses": ["ok"],
            "runs": [
                {
                    "ts": "2026-12-10T02:09:00+01:00",
                    "project": "nostromo-hq",
                    "role": "ui-designer",
                    "status": "ok",
                    "notes": "Authored DESIGN.md for TKT-0019",
                },
                {
                    "ts": "2026-12-10T02:05:00+01:00",
                    "project": "nostromo-tickets",
                    "role": "UI-Designer",
                    "status": "ok",
                    "notes": "Mixed case role check",
                },
                {
                    "ts": "2026-12-10T02:00:00+01:00",
                    "project": "nostromo-hq",
                    "role": "boss",
                    "status": "ok",
                    "notes": "Authored SPEC.md",
                },
            ],
        },
        "workloads": {
            "status": "ok",
            "error": None,
            "user": "agent",
            "pytest_count": 0,
            "chromium_count": 0,
            "podman_count": 0,
            "processes": [],
            "containers": [],
        },
        "tickets": {
            "status": "ok",
            "error": None,
            "source": "http://127.0.0.1:8081",
            "total": 0,
            "by_status": {},
            "projects": [],
            "tickets": [],
        },
        "crew": {
            "status": "ok",
            "error": None,
            "active_projects": [],
            "max_concurrent_crews": 2,
            "runs": [],
        },
        "agents": {
            "status": "ok",
            "error": None,
            "agents": [
                {
                    "role": "boss",
                    "label": "Boss",
                    "description": "Tech Lead & Orchestrator — specs, reviews, and merges",
                    "artifact_filename": "SPEC.md",
                    "latest_status": "ok",
                    "is_running": False,
                    "active_ticket_key": None,
                    "active_cycle": None,
                    "active_stage": None,
                    "total_runs": 1,
                    "ok_count": 1,
                    "pass_count": 0,
                    "fail_count": 0,
                    "other_count": 0,
                    "success_rate_percent": 100.0,
                    "latest_run": {
                        "ts": "2026-12-10T02:00:00+01:00",
                        "project": "nostromo-hq",
                        "role": "boss",
                        "status": "ok",
                        "notes": "Authored SPEC.md",
                    },
                    "runs": [
                        {
                            "ts": "2026-12-10T02:00:00+01:00",
                            "project": "nostromo-hq",
                            "role": "boss",
                            "status": "ok",
                            "notes": "Authored SPEC.md",
                        }
                    ],
                    "workload_categories": [],
                    "active_processes": [],
                    "active_containers": [],
                    "artifacts": [],
                },
                {
                    "role": "ui-designer",
                    "label": "UI-Designer",
                    "description": "UI/UX Architecture & Visual Hierarchy — authors DESIGN.md",
                    "artifact_filename": "DESIGN.md",
                    "latest_status": "ok",
                    "is_running": True,
                    "active_ticket_key": "TKT-0019",
                    "active_cycle": None,
                    "active_stage": "UI-DESIGNER",
                    "total_runs": 2,
                    "ok_count": 2,
                    "pass_count": 0,
                    "fail_count": 0,
                    "other_count": 0,
                    "success_rate_percent": 100.0,
                    "latest_run": {
                        "ts": "2026-12-10T02:09:00+01:00",
                        "project": "nostromo-hq",
                        "role": "ui-designer",
                        "status": "ok",
                        "notes": "Authored DESIGN.md for TKT-0019",
                    },
                    "runs": [
                        {
                            "ts": "2026-12-10T02:09:00+01:00",
                            "project": "nostromo-hq",
                            "role": "ui-designer",
                            "status": "ok",
                            "notes": "Authored DESIGN.md for TKT-0019",
                        },
                        {
                            "ts": "2026-12-10T02:05:00+01:00",
                            "project": "nostromo-tickets",
                            "role": "ui-designer",
                            "status": "ok",
                            "notes": "Earlier design spec",
                        },
                    ],
                    "workload_categories": [],
                    "active_processes": [],
                    "active_containers": [],
                    "artifacts": [
                        {
                            "project": "nostromo-hq",
                            "filename": "DESIGN.md",
                            "relative_path": ".agent-board/DESIGN.md",
                            "updated_at": "2026-12-10T02:09:00+01:00",
                            "size_bytes": 512,
                            "line_count": 14,
                            "preview": "# HQ Design\n\n## Layout\n\nPrimary document first.",
                            "truncated": False,
                            "related_files": [],
                            "error": None,
                        },
                        {
                            "project": "nostromo-tickets",
                            "filename": "DESIGN.md",
                            "relative_path": ".agent-board/DESIGN.md",
                            "updated_at": "2026-12-10T01:00:00+01:00",
                            "size_bytes": 256,
                            "line_count": 8,
                            "preview": "# Tickets Design\n\nCompact board.",
                            "truncated": False,
                            "related_files": [],
                            "error": None,
                        },
                    ],
                },
            ],
        },
    }
    snap2 = json.loads(json.dumps(snap1))
    snap2["agents"]["agents"][1]["is_running"] = False
    snap2["agents"]["agents"][1]["active_ticket_key"] = None
    snap2["agents"]["agents"][1]["active_stage"] = None

    snap3 = json.loads(json.dumps(snap2))
    snap3["agents"]["agents"][1]["artifacts"] = []

    snap4 = json.loads(json.dumps(snap2))
    snap4["agents"]["agents"][1]["artifacts"] = [
        {
            "project": "nostromo-hq",
            "filename": "DESIGN.md",
            "relative_path": ".agent-board/DESIGN.md",
            "updated_at": None,
            "size_bytes": 0,
            "line_count": 0,
            "preview": "",
            "truncated": False,
            "related_files": [],
            "error": "Refused to read path outside .agent-board for nostromo-hq",
        }
    ]
    snapshots_path.write_text(json.dumps([snap1, snap2, snap3, snap4]), encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");

let focusedNode = null;
const hashHistory = [];
const docListeners = new Map();
const winListeners = new Map();

function mkNode(tag, id = "", cls = "") {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  const node = {
    nodeType: tag === "#text" ? 3 : 1,
    tagName: tag.toUpperCase(),
    id,
    type: "",
    value: "",
    hidden: false,
    disabled: false,
    checked: false,
    open: false,
    tabIndex: 0,
    scope: "",
    colSpan: 1,
    scrollTop: 0,
    scrollLeft: 0,
    scrollHeight: 0,
    dataset: {},
    style: {},
    children: [],
    parent: null,
    _text: "",
    get parentNode() { return this.parent; },
    get parentElement() { return this.parent; },
    get firstChild() { return this.children[0] || null; },
    get childNodes() { return this.children; },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v);
      this.children = [];
    },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      toggle(name, force) {
        if (force === undefined) {
          if (classes.has(name)) { classes.delete(name); return false; }
          classes.add(name); return true;
        }
        if (force) classes.add(name);
        else classes.delete(name);
        return Boolean(force);
      },
      add(name) { classes.add(name); },
      remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
    },
    setAttribute(k, v) {
      const sv = String(v);
      attrs.set(k, sv);
      if (k === "id") this.id = sv;
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        this.dataset[camel] = sv;
      }
    },
    getAttribute(k) {
      if (k === "id" && this.id) return this.id;
      return attrs.has(k) ? attrs.get(k) : null;
    },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.tagName === "#FRAG") {
        for (const c of child.children) {
          c.parent = this;
          this.children.push(c);
        }
      } else {
        child.parent = this;
        this.children.push(child);
      }
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) {
        this.children.splice(idx, 1);
        child.parent = null;
      }
      return child;
    },
    replaceWith(next) {
      if (this.parent) {
        const idx = this.parent.children.indexOf(this);
        if (idx !== -1) {
          next.parent = this.parent;
          this.parent.children[idx] = next;
        }
      }
      return next;
    },
    querySelector(selector) {
      const clsName = selector.startsWith(".") ? selector.slice(1) : null;
      const walkFind = (n) => {
        for (const child of n.children || []) {
          if (clsName && child.classList && child.classList.contains(clsName)) return child;
          const nested = walkFind(child);
          if (nested) return nested;
        }
        return null;
      };
      return walkFind(this);
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    dispatchEvent(evtName, evtObj = {}) {
      for (const fn of listeners.get(evtName) || []) fn(evtObj);
    },
    click() {
      this.dispatchEvent("click", { target: this, preventDefault() {} });
    },
    focus() {
      focusedNode = this;
    },
  };
  return node;
}

function findAll(root, pred) {
  const res = [];
  const walk = (n) => {
    if (pred(n)) res.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return res;
}
function findOne(root, pred) { return findAll(root, pred)[0] || null; }

const byId = new Map();
function reg(tag, id, cls = "") {
  const n = mkNode(tag, id, cls);
  byId.set(id, n);
  return n;
}

const tabIds = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"];
const tabButtons = tabIds.map((t) => {
  const btn = reg("button", `tab-${t}`, "tab-btn");
  btn.setAttribute("data-tab", t);
  btn.setAttribute("role", "tab");
  btn.setAttribute("aria-selected", t === "overview" ? "true" : "false");
  btn.tabIndex = t === "overview" ? 0 : -1;
  return btn;
});
for (const t of tabIds) {
  const panel = reg("section", `panel-tab-${t}`, "tab-panel");
  panel.hidden = t !== "overview";
  if (t !== "overview") {
    reg("span", `tab-status-${t}`, "badge badge-neutral tab-badge");
  }
}
reg("div", "boss-agent-core");
reg("span", "overall-health-badge");
reg("time", "last-updated");
reg("div", "live-refresh-pill");
reg("button", "live-refresh-toggle");
reg("span", "live-refresh-label");
reg("select", "refresh-interval");
reg("button", "refresh-btn");
reg("div", "global-error-banner");
reg("span", "metrics-source");
reg("span", "metrics-status-badge");
reg("div", "metrics-notice");
reg("div", "metrics-body");
reg("span", "workspaces-summary");
reg("span", "workspaces-status-badge");
reg("div", "workspaces-notice");
reg("div", "workspaces-body");
reg("span", "telemetry-summary");
reg("span", "telemetry-status-badge");
reg("div", "telemetry-notice");
reg("span", "kpi-total-runs");
reg("span", "kpi-ok-pass");
reg("span", "kpi-ok-pass-detail");
reg("span", "kpi-fail-runs");
reg("span", "kpi-pass-rate");
reg("span", "kpi-success-rate");
reg("select", "filter-project");
reg("select", "filter-role");
reg("select", "filter-status");
reg("button", "filter-reset-btn");
reg("tbody", "telemetry-table-body");
reg("div", "telemetry-disclosure-bar");
const workloadsPanel = mkNode("section", "", "panel panel-workloads");
reg("span", "workloads-user");
reg("span", "workloads-status-badge");
reg("div", "workloads-notice");
reg("span", "count-pytest");
reg("span", "count-chromium");
reg("span", "count-podman");
reg("div", "workloads-list");
reg("span", "footer-git-commit");
reg("span", "footer-host-uptime");
const tooltipEl = reg("div", "nostromo-tooltip", "nostromo-tooltip hidden");
const bodyEl = mkNode("body");
bodyEl.appendChild(tooltipEl);

let currentHash = "#ui-designer";
const mockWindow = {
  innerWidth: 1440,
  innerHeight: 900,
  location: {
    get hash() { return currentHash; },
    set hash(v) { currentHash = v; },
    href: "http://127.0.0.1:8080/#ui-designer",
  },
  history: {
    replaceState(_s, _t, url) {
      currentHash = url;
      hashHistory.push(url);
    },
  },
  setInterval() { return 1; },
  clearInterval() {},
  addEventListener(evt, fn) {
    if (!winListeners.has(evt)) winListeners.set(evt, []);
    winListeners.get(evt).push(fn);
  },
};

const mockDocument = {
  body: bodyEl,
  get activeElement() { return focusedNode; },
  getElementById(id) { return byId.get(id) || null; },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return [];
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") return workloadsPanel;
    return null;
  },
  createElement(tag) { return mkNode(tag); },
  createElementNS(_ns, tag) { return mkNode(tag); },
  createDocumentFragment() { return mkNode("#frag"); },
  createTextNode(t) {
    const n = mkNode("#text");
    n._text = String(t);
    return n;
  },
  addEventListener(evt, fn) {
    if (!docListeners.has(evt)) docListeners.set(evt, []);
    docListeners.get(evt).push(fn);
  },
};

const dashboardSnapshots = JSON.parse(
  fs.readFileSync(process.env.SNAPSHOTS_PATH, "utf8")
);

let fetchIdx = 0;
async function mockFetch() {
  const payload = dashboardSnapshots[Math.min(fetchIdx, dashboardSnapshots.length - 1)];
  fetchIdx += 1;
  return {
    ok: true,
    status: 200,
    async json() { return payload; },
  };
}

const ctx = {
  window: mockWindow,
  document: mockDocument,
  fetch: mockFetch,
  URL,
  URLSearchParams,
  console,
  Math,
  Date,
  RegExp,
  Map,
  Set,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Error,
  Intl,
  Promise,
  isFinite,
  parseInt,
  parseFloat,
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx);

(async () => {
  // Wait for initial async refreshDashboard()
  await new Promise((r) => setTimeout(r, 20));

  const panelDesigner = byId.get("panel-tab-ui-designer");
  const tabDesigner = byId.get("tab-ui-designer");
  const tabBadgeDesigner = byId.get("tab-status-ui-designer");

  // 1. Hash routing (#ui-designer) activated panel on load
  const initialHashActivated =
    panelDesigner.hidden === false &&
    tabDesigner.getAttribute("aria-selected") === "true" &&
    tabDesigner.tabIndex === 0;

  // 2. Live badge when running UI-DESIGNER
  const liveBadgeState = {
    tabText: tabBadgeDesigner.textContent,
    tabLiveClass: tabBadgeDesigner.classList.contains("is-live-running"),
    tabTooltip: tabBadgeDesigner.getAttribute("data-tooltip"),
    tabHasTitleAttr: tabBadgeDesigner.hasAttribute("title"),
  };

  // 3. Inline view switcher labels ("Design" | "Run History (2)") & Rendered default
  const repTab = findOne(panelDesigner, (n) => n.getAttribute("data-agent-view") === "report");
  const histTab = findOne(panelDesigner, (n) => n.getAttribute("data-agent-view") === "history");
  const switcherLabels = {
    reportLabel: repTab ? repTab.textContent : null,
    historyLabel: histTab ? histTab.textContent : null,
    reportActiveByDefault: repTab ? repTab.getAttribute("aria-selected") === "true" : false,
  };

  // 4. Multi-project switcher & Rendered <-> Raw toggle
  const projBtns = findAll(panelDesigner, (n) => n.classList.contains("artifact-project-btn"));
  const getPreview = () =>
    findOne(panelDesigner, (n) => n.classList.contains("artifact-preview"));
  const previewBeforeScroll = getPreview();
  const initialPreviewMode = previewBeforeScroll.getAttribute("data-preview-mode");
  const initialProject = previewBeforeScroll.getAttribute("data-artifact-project");

  // Simulate user scrolling midway down DESIGN.md before a live poll refresh!
  previewBeforeScroll.scrollTop = 240;
  byId.get("refresh-btn").click();
  await new Promise((r) => setTimeout(r, 20));

  const previewAfterPoll = getPreview();
  const scrollPreservedAfterPoll = previewAfterPoll.scrollTop;

  // Switch project to nostromo-tickets -> scroll resets to 0 & content updates
  const ticketsProjBtn = findOne(
    panelDesigner,
    (n) => n.classList.contains("artifact-project-btn") && n.textContent === "nostromo-tickets"
  );
  ticketsProjBtn.click();
  const previewAfterProjectSwitch = getPreview();
  const projectSwitchState = {
    project: previewAfterProjectSwitch.getAttribute("data-artifact-project"),
    scrollTop: previewAfterProjectSwitch.scrollTop,
    hasTicketsHeading: previewAfterProjectSwitch.textContent.includes("Tickets Design"),
  };

  // Toggle Raw and back to Rendered
  const rawBtn = findOne(panelDesigner, (n) => n.getAttribute("data-preview-mode") === "raw");
  rawBtn.click();
  const modeAfterRaw = getPreview().getAttribute("data-preview-mode");

  // 5. Switch to Run History (idle snapshot #2) and verify zero Boss copy leakage
  const histTab2 = findOne(panelDesigner, (n) => n.getAttribute("data-agent-view") === "history");
  histTab2.click();
  const designerTextIdle = panelDesigner.textContent;
  const bossCoreText = byId.get("boss-agent-core").textContent;
  const expectedDesignIdle =
    "Idle — design runs tracked via telemetry and DESIGN.md";
  const expectedBossIdle =
    "Idle — orchestration runs tracked via telemetry and SPEC.md";
  const copyIsolation = {
    designerHasDesignRole: designerTextIdle.includes("Design role"),
    designerHasIdleDesignMsg: designerTextIdle.includes(expectedDesignIdle),
    designerLeaksOrchestrator: designerTextIdle.includes("Orchestrator role"),
    designerLeaksSpecMd: designerTextIdle.includes("SPEC.md"),
    bossKeepsOrchestrator: bossCoreText.includes("Orchestrator role"),
    bossKeepsSpecMd: bossCoreText.includes(expectedBossIdle),
  };

  // 6. Overview Telemetry clickable ui-designer links (both lowercase & mixed-case)
  const telBody = byId.get("telemetry-table-body");
  const roleLinkBtns = findAll(telBody, (n) => n.classList.contains("badge-link"));
  const designerLinks = roleLinkBtns.filter((b) => b.textContent.toLowerCase() === "ui-designer");
  // Navigate away to overview first, then click the mixed-case UI-Designer badge link
  byId.get("tab-overview").click();
  const mixedCaseLink = designerLinks.find((b) => b.textContent === "UI-Designer");
  mixedCaseLink.click();
  const linkNavState = {
    designerLinkCount: designerLinks.length,
    mixedTooltip: mixedCaseLink.getAttribute("data-tooltip"),
    mixedHasTitleAttr: mixedCaseLink.hasAttribute("title"),
    activeHashAfterClick: currentHash,
    focusedIdAfterClick: focusedNode ? focusedNode.id : null,
    panelVisibleAfterClick: byId.get("panel-tab-ui-designer").hidden === false,
  };

  // 7. 6-tab keyboard traversal in pipeline order
  const keyNav = {};
  byId.get("tab-boss").click();
  byId.get("tab-boss").dispatchEvent("keydown", { key: "ArrowRight", preventDefault() {} });
  keyNav.afterBossRight = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };
  byId.get("tab-ui-designer").dispatchEvent("keydown", { key: "ArrowRight", preventDefault() {} });
  keyNav.afterDesignerRight = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };
  byId.get("tab-dev").dispatchEvent("keydown", { key: "ArrowLeft", preventDefault() {} });
  keyNav.afterDevLeft = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };
  byId.get("tab-ui-designer").dispatchEvent("keydown", { key: "Home", preventDefault() {} });
  keyNav.afterHome = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };
  byId.get("tab-overview").dispatchEvent("keydown", { key: "End", preventDefault() {} });
  keyNav.afterEnd = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };

  // 8. Missing DESIGN.md empty state (snapshot #3)
  byId.get("tab-ui-designer").click();
  findOne(panelDesigner, (n) => n.getAttribute("data-agent-view") === "report").click();
  byId.get("refresh-btn").click();
  await new Promise((r) => setTimeout(r, 20));
  const hasModeToggle = () =>
    findOne(panelDesigner, (n) => n.classList.contains("artifact-mode-toggle")) !== null;
  const expectedEmptyCopy =
    "No workspace project currently has .agent-board/DESIGN.md";
  const emptyDocState = {
    hasNoDocumentText: panelDesigner.textContent.includes("No Document"),
    hasEmptyCopy: panelDesigner.textContent.includes(expectedEmptyCopy),
    hasModeToggle: hasModeToggle(),
  };

  // 9. Error state (symlink escape, snapshot #4)
  byId.get("refresh-btn").click();
  await new Promise((r) => setTimeout(r, 20));
  const errorBanner = findOne(panelDesigner, (n) => n.classList.contains("alert-danger"));
  const errorDocState = {
    bannerText: errorBanner ? errorBanner.textContent : null,
    hasModeToggle: hasModeToggle(),
  };

  console.log(JSON.stringify({
    initialHashActivated,
    liveBadgeState,
    switcherLabels,
    projBtnLabels: projBtns.map((b) => b.textContent),
    initialPreviewMode,
    initialProject,
    scrollPreservedAfterPoll,
    projectSwitchState,
    modeAfterRaw,
    copyIsolation,
    linkNavState,
    keyNav,
    emptyDocState,
    errorDocState,
  }));
})();
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={
            **os.environ,
            "APP_JS_PATH": str(app_js_file),
            "SNAPSHOTS_PATH": str(snapshots_path),
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Node harness failed: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["initialHashActivated"] is True
    assert out["liveBadgeState"] == {
        "tabText": "Running · Design",
        "tabLiveClass": True,
        "tabTooltip": "TKT-0019 · UI-DESIGNER",
        "tabHasTitleAttr": False,
    }
    assert out["switcherLabels"] == {
        "reportLabel": "Design",
        "historyLabel": "Run History (2)",
        "reportActiveByDefault": True,
    }
    assert out["projBtnLabels"] == ["nostromo-hq", "nostromo-tickets"]
    assert out["initialPreviewMode"] == "rendered"
    assert out["initialProject"] == "nostromo-hq"
    assert out["scrollPreservedAfterPoll"] == 240
    assert out["projectSwitchState"] == {
        "project": "nostromo-tickets",
        "scrollTop": 0,
        "hasTicketsHeading": True,
    }
    assert out["modeAfterRaw"] == "raw"
    assert out["copyIsolation"] == {
        "designerHasDesignRole": True,
        "designerHasIdleDesignMsg": True,
        "designerLeaksOrchestrator": False,
        "designerLeaksSpecMd": False,
        "bossKeepsOrchestrator": True,
        "bossKeepsSpecMd": True,
    }
    assert out["linkNavState"] == {
        "designerLinkCount": 2,
        "mixedTooltip": "Open UI-Designer tab",
        "mixedHasTitleAttr": False,
        "activeHashAfterClick": "#ui-designer",
        "focusedIdAfterClick": "tab-ui-designer",
        "panelVisibleAfterClick": True,
    }
    assert out["keyNav"] == {
        "afterBossRight": {"hash": "#ui-designer", "focused": "tab-ui-designer"},
        "afterDesignerRight": {"hash": "#dev", "focused": "tab-dev"},
        "afterDevLeft": {"hash": "#ui-designer", "focused": "tab-ui-designer"},
        "afterHome": {"hash": "#overview", "focused": "tab-overview"},
        "afterEnd": {"hash": "#ui-grader", "focused": "tab-ui-grader"},
    }
    assert out["emptyDocState"] == {
        "hasNoDocumentText": True,
        "hasEmptyCopy": True,
        "hasModeToggle": False,
    }
    assert out["errorDocState"] == {
        "bannerText": "Refused to read path outside .agent-board for nostromo-hq",
        "hasModeToggle": False,
    }
