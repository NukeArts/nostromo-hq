"""QA GÖDEL Check adversarial regression tests for TKT-0019 (UI-Designer tab & DESIGN.md viewer)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import (
    _find_active_crew_for_role,
    _resolve_active_crew_stage_for_role,
    collect_agents,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from tests._static_bundle import (
    materialized_index_html_path,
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


def _make_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    proc_root: Path | None = None,
) -> TestClient:
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT",
        proc_root if proc_root is not None else tmp_path / "empty-proc",
    )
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
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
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
# GÖDEL Probe 1: Unmocked Persistent Crew State Files -> CrewManager -> /api/agents
# ---------------------------------------------------------------------------


def test_godel_probe1_unmocked_persistent_crew_state_files_live_and_dead_pids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real crew-state JSON files (missing active_roles, stray cycle, dead PID) end-to-end."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    crew_state_dir = tmp_path / "crew-state"
    crew_state_dir.mkdir()
    proc_root = tmp_path / "fake-proc"
    proc_root.mkdir()

    # Fake live /proc/<pid>/cmdline for Crew 1 (UI-DESIGNER) and Crew 2 (QA+UI-Grader)
    live_pid_design = 41001
    live_pid_verify = 41002
    dead_pid_aborted = 41999  # intentionally absent from fake-proc & os.kill
    alive_pids = {live_pid_design, live_pid_verify}

    def _fake_kill(pid: int, sig: int) -> None:
        if pid not in alive_pids:
            raise ProcessLookupError(pid)

    monkeypatch.setattr("nostromo_hq.collectors.crew.os.kill", _fake_kill)

    for pid, ticket_arg in (
        (live_pid_design, "TKT-0101"),
        (live_pid_verify, "TKT-0102"),
    ):
        pid_dir = proc_root / str(pid)
        pid_dir.mkdir()
        (pid_dir / "stat").write_text(f"{pid} (python3) S 1 1 1 0\n", encoding="utf-8")
        (pid_dir / "cmdline").write_bytes(f"python3\x00nostromo-crew\x00{ticket_arg}\x00".encode())

    # 1. Dead/aborted UI-DESIGNER state file (newer timestamp!) MUST NOT light up ui-designer
    (crew_state_dir / "TKT-0199.json").write_text(
        json.dumps(
            {
                "ticket_id": 199,
                "ticket_key": "TKT-0199",
                "project": "nostromo-hq",
                "crew_id": "Crew 1",
                "status": "running",
                "pid": dead_pid_aborted,
                "started_at": "2026-12-10T02:20:00+01:00",
                "updated_at": "2026-12-10T02:21:00+01:00",
                "current_stage": "UI-DESIGNER",
                "current_cycle": 1,
                "active_roles": ["ui-designer"],
            }
        ),
        encoding="utf-8",
    )

    # 2. Live UI-DESIGNER state file with EMPTY active_roles (must infer from current_stage)
    #    and a stray current_cycle=2 (must resolve active_cycle=None!)
    (crew_state_dir / "TKT-0101.json").write_text(
        json.dumps(
            {
                "ticket_id": 101,
                "ticket_key": "TKT-0101",
                "project": "nostromo-hq",
                "crew_id": "Crew 1",
                "status": "running",
                "pid": live_pid_design,
                "started_at": "2026-12-10T02:10:00+01:00",
                "updated_at": "2026-12-10T02:11:00+01:00",
                "current_stage": "UI-DESIGNER",
                "current_cycle": 2,
                "active_roles": [],
            }
        ),
        encoding="utf-8",
    )

    # 3. Live parallel QA-C2 + UI-GRADER-C2 state file on Crew 2
    (crew_state_dir / "TKT-0102.json").write_text(
        json.dumps(
            {
                "ticket_id": 102,
                "ticket_key": "TKT-0102",
                "project": "nostromo-tickets",
                "crew_id": "Crew 2",
                "status": "running",
                "pid": live_pid_verify,
                "started_at": "2026-12-10T02:12:00+01:00",
                "updated_at": "2026-12-10T02:13:00+01:00",
                "current_stage": "QA-C2 + UI-GRADER-C2",
                "current_cycle": 2,
                "active_roles": ["qa", "ui-grader"],
            }
        ),
        encoding="utf-8",
    )

    client = _make_client(tmp_path, monkeypatch, proc_root=proc_root)
    resp = client.get("/api/agents")
    assert resp.status_code == 200
    by_role = {a["role"]: a for a in resp.json()["agents"]}

    # Dead TKT-0199 is skipped; live TKT-0101 inferred ui-designer with active_cycle=None
    assert by_role["ui-designer"]["is_running"] is True
    assert by_role["ui-designer"]["active_ticket_key"] == "TKT-0101"
    assert by_role["ui-designer"]["active_stage"] == "UI-DESIGNER"
    assert by_role["ui-designer"]["active_cycle"] is None

    # Crew 2 attributes strictly to qa & ui-grader (cycle 2), never boss/dev
    assert by_role["qa"]["is_running"] is True
    assert by_role["qa"]["active_ticket_key"] == "TKT-0102"
    assert by_role["qa"]["active_stage"] == "QA-C2"
    assert by_role["qa"]["active_cycle"] == 2

    assert by_role["ui-grader"]["is_running"] is True
    assert by_role["ui-grader"]["active_ticket_key"] == "TKT-0102"
    assert by_role["ui-grader"]["active_stage"] == "UI-GRADER-C2"
    assert by_role["ui-grader"]["active_cycle"] == 2

    assert by_role["boss"]["is_running"] is False
    assert by_role["dev"]["is_running"] is False


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Stage Token Collisions, Stale History & Non-Running Crew Order
# ---------------------------------------------------------------------------


def test_godel_probe2_stage_token_paradoxes_stale_history_and_non_running_crews() -> None:
    """Probe passed-history non-resurrection, cross-role non-bleed, and non-running filtering."""
    # 1. History has passed UI-DESIGNER + running DEV-C1 -> ui-designer MUST NOT resurrect or bleed
    passed_design_now_dev = CrewRunInfo(
        ticket_id=10,
        ticket_key="TKT-0010",
        project="nostromo-hq",
        status="running",
        pid=5001,
        started_at="2026-12-10T01:00:00+01:00",
        active_roles=["dev"],
        current_stage="DEV-C1",
        current_cycle=1,
        stage_history=[
            CrewStageStep(stage="BOSS-PLAN", role="boss", step="boss", status="passed"),
            CrewStageStep(stage="UI-DESIGNER", role="ui-designer", step="design", status="passed"),
            CrewStageStep(stage="DEV-C1", role="dev", step="dev", cycle=1, status="running"),
        ],
    )
    assert _resolve_active_crew_stage_for_role(passed_design_now_dev, "ui-designer") == (
        None,
        None,
    )
    assert _resolve_active_crew_stage_for_role(passed_design_now_dev, "dev") == ("DEV-C1", 1)

    # 2. Lowercase + whitespace stage token in synthetic fallback still matches ui-designer
    lowercase_design = CrewRunInfo(
        ticket_id=11,
        ticket_key="TKT-0011",
        project="nostromo-hq",
        status="running",
        pid=5002,
        started_at="2026-12-10T01:05:00+01:00",
        active_roles=["ui-designer"],
        current_stage="  ui-designer  ",
        current_cycle=3,
        stage_history=[],
    )
    stage, cycle = _resolve_active_crew_stage_for_role(lowercase_design, "ui-designer")
    assert stage is not None and stage.upper() == "UI-DESIGNER"
    assert cycle is None

    # 3. Single-token BOSS-PLAN / DEV-C2 / QA-C1 / UI-GRADER-C3 NEVER bleed into ui-designer
    for foreign_stage in ("BOSS-PLAN", "BOSS-SHIP", "DEV-C2", "QA-C1", "UI-GRADER-C3"):
        foreign_run = CrewRunInfo(
            ticket_id=12,
            ticket_key="TKT-0012",
            project="nostromo-hq",
            status="running",
            pid=5003,
            started_at="2026-12-10T01:06:00+01:00",
            active_roles=["dev"],
            current_stage=foreign_stage,
            current_cycle=2,
            stage_history=[],
        )
        assert _resolve_active_crew_stage_for_role(foreign_run, "ui-designer") == (None, None)

    # 4. Non-running crew with stale active_roles=["ui-designer"] MUST be skipped in favor of live
    stale_failed = CrewRunInfo(
        ticket_id=13,
        ticket_key="TKT-STALE",
        project="nostromo-hq",
        status="failed",
        pid=5004,
        started_at="2026-12-10T02:00:00+01:00",
        active_roles=["ui-designer"],
        current_stage="UI-DESIGNER",
        current_cycle=None,
        stage_history=[],
    )
    live_design = CrewRunInfo(
        ticket_id=14,
        ticket_key="TKT-LIVE",
        project="nostromo-hq",
        status="running",
        pid=5005,
        started_at="2026-12-10T01:50:00+01:00",
        active_roles=["ui-designer"],
        current_stage="UI-DESIGNER",
        current_cycle=2,
        stage_history=[],
    )
    crew_payload = CrewRunsPayload(status="ok", runs=[stale_failed, live_design])
    assert _find_active_crew_for_role(crew_payload, "ui-designer") == (
        "TKT-LIVE",
        None,
        "UI-DESIGNER",
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: DESIGN.md Symlinks (Internal, Escaped, Dangling), Directory, Empty & Unicode
# ---------------------------------------------------------------------------


def test_godel_probe3_design_md_filesystem_boundaries_symlinks_directory_empty_unicode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe internal symlink, relative escape, dangling symlink, directory trap, 0-byte & UTF-8."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    workspace = tmp_path / "workspace"

    # 1. Internal symlink inside .agent-board/ -> MUST be refused under TKT-0131 (CWE-59)
    proj_internal = workspace / "proj-internal-link"
    (proj_internal / ".agent-board").mkdir(parents=True)
    target_inside = proj_internal / ".agent-board" / "design-v2.md"
    target_inside.write_text("# Internal Symlink Design\r\nINTERNAL_SECRET\r\n", encoding="utf-8")
    (proj_internal / ".agent-board" / "DESIGN.md").symlink_to("design-v2.md")

    # 1b. Regular file with CRLF + Unicode -> MUST succeed and preserve Unicode
    proj_unicode = workspace / "proj-unicode"
    (proj_unicode / ".agent-board").mkdir(parents=True)
    (proj_unicode / ".agent-board" / "DESIGN.md").write_text(
        "# Regular Unicode Design\r\n日本語 🎨\r\n",
        encoding="utf-8",
    )

    # 2. Relative symlink escaping .agent-board/ via ../../ -> MUST be refused
    secret_file = tmp_path / "secret-outside.txt"
    secret_file.write_text("TOP_SECRET_MARKER_999", encoding="utf-8")
    proj_rel_escape = workspace / "proj-rel-escape"
    (proj_rel_escape / ".agent-board").mkdir(parents=True)
    (proj_rel_escape / ".agent-board" / "DESIGN.md").symlink_to("../../../secret-outside.txt")

    # 3. Dangling symlink -> MUST be refused before exists() under TKT-0131 (empty preview)
    proj_dangling = workspace / "proj-dangling"
    (proj_dangling / ".agent-board").mkdir(parents=True)
    (proj_dangling / ".agent-board" / "DESIGN.md").symlink_to("does-not-exist.md")

    # 4. Directory masquerading as DESIGN.md -> MUST be refused safely (no IsADirectoryError)
    proj_dir_trap = workspace / "proj-dir-trap"
    (proj_dir_trap / ".agent-board" / "DESIGN.md").mkdir(parents=True)

    # 5. 0-byte empty DESIGN.md -> MUST return clean metadata without error
    proj_empty = workspace / "proj-empty"
    (proj_empty / ".agent-board").mkdir(parents=True)
    (proj_empty / ".agent-board" / "DESIGN.md").write_text("", encoding="utf-8")

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    payload = collect_agents(settings, workloads=WorkloadsPayload(status="ok", user="agent"))
    designer = next(a for a in payload.agents if a.role == "ui-designer")
    by_proj = {art.project: art for art in designer.artifacts}

    # Internal symlink refused without reading target contents (TKT-0131 CWE-59 hardening)
    assert by_proj["proj-internal-link"].error is not None
    assert "outside .agent-board" in by_proj["proj-internal-link"].error
    assert by_proj["proj-internal-link"].preview == ""
    assert "INTERNAL_SECRET" not in payload.model_dump_json()

    # Regular file works and preserves Unicode + CRLF
    assert by_proj["proj-unicode"].error is None
    assert "Regular Unicode Design" in by_proj["proj-unicode"].preview
    assert "日本語 🎨" in by_proj["proj-unicode"].preview

    # Relative escape refused & secret never leaked
    assert by_proj["proj-rel-escape"].error is not None
    assert "outside .agent-board" in by_proj["proj-rel-escape"].error
    assert by_proj["proj-rel-escape"].preview == ""
    assert "TOP_SECRET_MARKER_999" not in payload.model_dump_json()

    # Dangling symlink refused cleanly without crashing
    assert by_proj["proj-dangling"].error is not None
    assert "outside .agent-board" in by_proj["proj-dangling"].error
    assert by_proj["proj-dangling"].preview == ""

    # Directory masquerading as file refused without crashing
    assert by_proj["proj-dir-trap"].error is not None
    assert by_proj["proj-dir-trap"].preview == ""

    # 0-byte empty file handled cleanly
    assert by_proj["proj-empty"].error is None
    assert by_proj["proj-empty"].line_count == 0
    assert by_proj["proj-empty"].size_bytes == 0
    assert by_proj["proj-empty"].preview == ""
    assert by_proj["proj-empty"].truncated is False


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Frontend Transitions, Tooltip Clearing, Raw Scroll, Disappearing Project & XSS
# ---------------------------------------------------------------------------


def test_godel_probe4_frontend_state_transitions_tooltip_clear_raw_scroll_xss_and_wraparound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify uppercase hash, tooltip cleanup on idle, zero-runs copy, Raw scrollLeft/Top,
    deleted-project fallback, XSS sanitization, and 6-tab wrap-around keyboard nav.
    """
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client(tmp_path, monkeypatch)
    app_js_file = tmp_path / "app_runtime.js"
    app_js_file.write_text(client.get("/static/app.js").text, encoding="utf-8")

    def _base_snap() -> dict[str, object]:
        return {
            "generated_at": "2026-12-10T03:00:00+01:00",
            "git_commit": "abc1234",
            "metrics": {
                "status": "ok",
                "error": None,
                "source": "host-pulse",
                "cpu": None,
                "memory": None,
                "disk": None,
                "cgroup": None,
                "uptime_seconds": 60,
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
                "total_runs": 2,
                "filtered_runs": 2,
                "ok_count": 2,
                "pass_count": 0,
                "fail_count": 0,
                "other_count": 0,
                "pass_rate_percent": None,
                "success_rate_percent": 100.0,
                "malformed_lines_count": 0,
                "available_projects": ["nostromo-hq"],
                "available_roles": ["ui-designer", "custom-bot"],
                "available_statuses": ["ok"],
                "runs": [
                    {
                        "ts": "2026-12-10T02:59:00+01:00",
                        "project": "nostromo-hq",
                        "role": "  UI-Designer  ",
                        "status": "ok",
                        "notes": "Padded mixed-case role",
                    },
                    {
                        "ts": "2026-12-10T02:58:00+01:00",
                        "project": "nostromo-hq",
                        "role": "custom-bot",
                        "status": "ok",
                        "notes": "Unknown role stays non-clickable",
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
                        "role": "ui-designer",
                        "label": "UI-Designer",
                        "description": "UI/UX Architecture & Visual Hierarchy — authors DESIGN.md",
                        "artifact_filename": "DESIGN.md",
                        "latest_status": "pass",
                        "is_running": True,
                        "active_ticket_key": "TKT-0019",
                        "active_cycle": None,
                        "active_stage": "UI-DESIGNER",
                        "total_runs": 1,
                        "ok_count": 0,
                        "pass_count": 1,
                        "fail_count": 0,
                        "other_count": 0,
                        "success_rate_percent": 100.0,
                        "latest_run": {
                            "ts": "2026-12-10T02:59:00+01:00",
                            "project": "nostromo-hq",
                            "role": "ui-designer",
                            "status": "pass",
                            "notes": "Design approved",
                        },
                        "runs": [
                            {
                                "ts": "2026-12-10T02:59:00+01:00",
                                "project": "nostromo-hq",
                                "role": "ui-designer",
                                "status": "pass",
                                "notes": "Design approved",
                            }
                        ],
                        "workload_categories": [],
                        "active_processes": [],
                        "active_containers": [],
                        "artifacts": [
                            {
                                "project": "nostromo-hq",
                                "filename": "DESIGN.md",
                                "relative_path": ".agent-board/DESIGN.md",
                                "updated_at": "2026-12-10T02:59:00+01:00",
                                "size_bytes": 200,
                                "line_count": 5,
                                "preview": (
                                    "# XSS Probe\r\n"
                                    "<script>alert(1)</script>\r\n"
                                    "<img src=x onerror=alert(2)>\r\n"
                                    "[evil](javascript:alert(3))\r\n"
                                    "[safe](https://example.com)"
                                ),
                                "truncated": False,
                                "related_files": [],
                                "error": None,
                            },
                            {
                                "project": "ephemeral-proj",
                                "filename": "DESIGN.md",
                                "relative_path": ".agent-board/DESIGN.md",
                                "updated_at": "2026-12-10T02:50:00+01:00",
                                "size_bytes": 120,
                                "line_count": 3,
                                "preview": "# Ephemeral Project\n\nWide code line " + ("x" * 120),
                                "truncated": False,
                                "related_files": [],
                                "error": None,
                            },
                        ],
                    }
                ],
            },
        }

    # Snap 1: running UI-DESIGNER with 2 projects + XSS payload in nostromo-hq
    snap1 = _base_snap()

    # Snap 2: still running -> verifies Raw scrollTop + scrollLeft preservation on ephemeral-proj
    snap2 = json.loads(json.dumps(snap1))

    # Snap 3: transitions to IDLE (is_running=False) AND ephemeral-proj disappears!
    snap3 = json.loads(json.dumps(snap1))
    snap3_designer = snap3["agents"]["agents"][0]
    snap3_designer["is_running"] = False
    snap3_designer["active_ticket_key"] = None
    snap3_designer["active_stage"] = None
    snap3_designer["artifacts"] = [snap3_designer["artifacts"][0]]

    # Snap 4: Zero runs + 0-byte empty DESIGN.md
    snap4 = json.loads(json.dumps(snap3))
    snap4_designer = snap4["agents"]["agents"][0]
    snap4_designer["latest_status"] = None
    snap4_designer["total_runs"] = 0
    snap4_designer["pass_count"] = 0
    snap4_designer["success_rate_percent"] = None
    snap4_designer["latest_run"] = None
    snap4_designer["runs"] = []
    snap4_designer["artifacts"][0]["preview"] = ""
    snap4_designer["artifacts"][0]["line_count"] = 0
    snap4_designer["artifacts"][0]["size_bytes"] = 0

    snapshots_path = tmp_path / "godel_snapshots.json"
    snapshots_path.write_text(json.dumps([snap1, snap2, snap3, snap4]), encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");

let focusedNode = null;
const docListeners = new Map();
const winListeners = new Map();

function mkNode(tag, id = "", cls = "") {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  return {
    nodeType: tag === "#text" ? 3 : 1,
    tagName: tag.toUpperCase(),
    id,
    type: "",
    value: "",
    href: "",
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
      if (k === "href") this.href = sv;
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        this.dataset[camel] = sv;
      }
    },
    getAttribute(k) {
      if (k === "id" && this.id) return this.id;
      if (k === "href" && this.href) return this.href;
      return attrs.has(k) ? attrs.get(k) : null;
    },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.tagName === "#FRAG") {
        for (const c of child.children) { c.parent = this; this.children.push(c); }
      } else {
        child.parent = this;
        this.children.push(child);
      }
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) { this.children.splice(idx, 1); child.parent = null; }
      return child;
    },
    replaceWith(next) {
      if (this.parent) {
        const idx = this.parent.children.indexOf(this);
        if (idx !== -1) { next.parent = this.parent; this.parent.children[idx] = next; }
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
    click() { this.dispatchEvent("click", { target: this, preventDefault() {} }); },
    focus() { focusedNode = this; },
  };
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
  if (t !== "overview") reg("span", `tab-status-${t}`, "badge badge-neutral tab-badge");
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

// Start with UPPERCASE hash #UI-DESIGNER to verify case-insensitive deep-linking!
let currentHash = "#UI-DESIGNER";
const mockWindow = {
  innerWidth: 390,
  innerHeight: 844,
  location: {
    get hash() { return currentHash; },
    set hash(v) { currentHash = v; },
    href: "http://127.0.0.1:8080/#UI-DESIGNER",
  },
  history: {
    replaceState(_s, _t, url) { currentHash = url; },
  },
  setInterval() { return 1; },
  clearInterval() {},
  addEventListener(evt, fn) {
    if (!winListeners.has(evt)) winListeners.set(evt, []);
    winListeners.get(evt).push(fn);
  },
  dispatchHashChange(nextHash) {
    currentHash = nextHash;
    for (const fn of winListeners.get("hashchange") || []) fn({});
  },
};

const mockDocument = {
  body: bodyEl,
  get activeElement() { return focusedNode; },
  getElementById(id) { return byId.get(id) || null; },
  querySelectorAll(sel) { return sel === ".tab-btn[data-tab]" ? tabButtons : []; },
  querySelector(sel) { return sel === ".panel-workloads" ? workloadsPanel : null; },
  createElement(tag) { return mkNode(tag); },
  createElementNS(_ns, tag) { return mkNode(tag); },
  createDocumentFragment() { return mkNode("#frag"); },
  createTextNode(t) { const n = mkNode("#text"); n._text = String(t); return n; },
  addEventListener(evt, fn) {
    if (!docListeners.has(evt)) docListeners.set(evt, []);
    docListeners.get(evt).push(fn);
  },
};

const snapshots = JSON.parse(fs.readFileSync(process.env.SNAPSHOTS_PATH, "utf8"));
let fetchIdx = 0;
async function mockFetch() {
  const payload = snapshots[Math.min(fetchIdx, snapshots.length - 1)];
  fetchIdx += 1;
  return { ok: true, status: 200, async json() { return payload; } };
}

const ctx = {
  window: mockWindow, document: mockDocument, fetch: mockFetch,
  URL, URLSearchParams, console, Math, Date, RegExp, Map, Set,
  Array, Object, String, Number, Boolean, Error, Intl, Promise,
  isFinite, parseInt, parseFloat,
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx);

(async () => {
  await new Promise((r) => setTimeout(r, 20));
  const panelDesigner = byId.get("panel-tab-ui-designer");
  const tabBadge = byId.get("tab-status-ui-designer");

  // 1. Uppercase #UI-DESIGNER resolved to ui-designer
  const uppercaseHashOk =
    panelDesigner.hidden === false &&
    byId.get("tab-ui-designer").getAttribute("aria-selected") === "true";

  // 2. XSS safety + zero native title attrs inside rendered DESIGN.md
  const scriptTags = findAll(panelDesigner, (n) => n.tagName === "SCRIPT");
  const imgTags = findAll(panelDesigner, (n) => n.tagName === "IMG");
  const jsLinks = findAll(
    panelDesigner,
    (n) =>
      n.tagName === "A" &&
      String(n.getAttribute("href") || "").toLowerCase().startsWith("javascript:")
  );
  const titleNodes = findAll(panelDesigner, (n) => n.hasAttribute("title"));

  // 3. Running state Run History copy: active crew context + Design role, zero Boss copy
  const runningText = panelDesigner.textContent;
  const runningCopyOk =
    runningText.includes("Design role") &&
    runningText.includes("Active in crew (TKT-0019 · UI-DESIGNER) — no child workloads running") &&
    !runningText.includes("Orchestrator role") &&
    !runningText.includes("SPEC.md");

  // 4. Switch to ephemeral-proj, switch to Raw mode, set scrollTop + scrollLeft, refresh (Snap 2)
  const ephBtn = findOne(
    panelDesigner,
    (n) => n.classList.contains("artifact-project-btn") && n.textContent === "ephemeral-proj"
  );
  ephBtn.click();
  findOne(panelDesigner, (n) => n.getAttribute("data-preview-mode") === "raw").click();
  const rawPreviewBefore = findOne(panelDesigner, (n) => n.classList.contains("artifact-preview"));
  rawPreviewBefore.scrollTop = 185;
  rawPreviewBefore.scrollLeft = 42;

  byId.get("refresh-btn").click();
  await new Promise((r) => setTimeout(r, 20));
  const rawPreviewAfter = findOne(panelDesigner, (n) => n.classList.contains("artifact-preview"));
  const rawScrollPreserved = {
    mode: rawPreviewAfter.getAttribute("data-preview-mode"),
    project: rawPreviewAfter.getAttribute("data-artifact-project"),
    scrollTop: rawPreviewAfter.scrollTop,
    scrollLeft: rawPreviewAfter.scrollLeft,
  };

  // 5. Refresh to Snap 3: transitions to IDLE (clears data-tooltip!) + ephemeral-proj disappears!
  byId.get("refresh-btn").click();
  await new Promise((r) => setTimeout(r, 20));
  const afterDisappearPreview = findOne(
    panelDesigner,
    (n) => n.classList.contains("artifact-preview")
  );
  const idleTransitionState = {
    tabText: tabBadge.textContent,
    tabLiveClass: tabBadge.classList.contains("is-live-running"),
    tabTooltipAfterIdle: tabBadge.getAttribute("data-tooltip"),
    fallbackProject: afterDisappearPreview.getAttribute("data-artifact-project"),
    fallbackScrollTop: afterDisappearPreview.scrollTop,
    fallbackScrollLeft: afterDisappearPreview.scrollLeft,
  };

  // 6. Refresh to Snap 4: zero runs + 0-byte empty DESIGN.md (still in Raw mode -> "(Empty file)")
  byId.get("refresh-btn").click();
  await new Promise((r) => setTimeout(r, 20));
  const noRunsLatestMsg = "No UI-Designer runs recorded in runs.jsonl yet.";
  const zeroRunsState = {
    tabText: tabBadge.textContent,
    hasNoRunsLatest: panelDesigner.textContent.includes(noRunsLatestMsg),
    hasNoRunsTable: panelDesigner.textContent.includes("No UI-Designer runs recorded yet."),
    hasEmptyFilePlaceholder: panelDesigner.textContent.includes("(Empty file)"),
    leaksBossCopy:
      panelDesigner.textContent.includes("Orchestrator role") ||
      panelDesigner.textContent.includes("SPEC.md"),
  };

  // 7. Overview Telemetry padded mixed-case role link vs unknown custom-bot non-link
  const telBody = byId.get("telemetry-table-body");
  const clickableLinks = findAll(telBody, (n) => n.classList.contains("badge-link"));
  const paddedLink = clickableLinks.find(
    (b) => b.textContent.trim().toLowerCase() === "ui-designer"
  );
  const customBotButtons = clickableLinks.filter((b) => b.textContent.includes("custom-bot"));
  byId.get("tab-overview").click();
  paddedLink.click();
  const paddedLinkNav = {
    clickableCount: clickableLinks.length,
    customBotIsButton: customBotButtons.length > 0,
    hashAfterClick: currentHash,
    focusedId: focusedNode ? focusedNode.id : null,
  };

  // 8. 6-tab wrap-around keyboard nav & hashchange listener
  byId.get("tab-overview").click();
  byId.get("tab-overview").dispatchEvent("keydown", { key: "ArrowLeft", preventDefault() {} });
  const wrapLeftFromOverview = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };
  byId.get("tab-ui-grader").dispatchEvent("keydown", { key: "ArrowRight", preventDefault() {} });
  const wrapRightFromGrader = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };
  byId.get("tab-ui-designer").click();
  byId.get("tab-ui-designer").dispatchEvent("keydown", { key: "ArrowLeft", preventDefault() {} });
  const leftFromDesigner = { hash: currentHash, focused: focusedNode ? focusedNode.id : null };

  mockWindow.dispatchHashChange("#ui-designer");
  const hashChangeToDesigner = panelDesigner.hidden === false;
  mockWindow.dispatchHashChange("#overview");
  const hashChangeToOverview =
    panelDesigner.hidden === true && byId.get("panel-tab-overview").hidden === false;

  console.log(JSON.stringify({
    uppercaseHashOk,
    xss: {
      scripts: scriptTags.length,
      imgs: imgTags.length,
      jsLinks: jsLinks.length,
      nativeTitles: titleNodes.length,
    },
    runningCopyOk,
    rawScrollPreserved,
    idleTransitionState,
    zeroRunsState,
    paddedLinkNav,
    wrapNav: {
      wrapLeftFromOverview,
      wrapRightFromGrader,
      leftFromDesigner,
      hashChangeToDesigner,
      hashChangeToOverview,
    },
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

    assert out["uppercaseHashOk"] is True
    assert out["xss"] == {"scripts": 0, "imgs": 0, "jsLinks": 0, "nativeTitles": 0}
    assert out["runningCopyOk"] is True
    assert out["rawScrollPreserved"] == {
        "mode": "raw",
        "project": "ephemeral-proj",
        "scrollTop": 185,
        "scrollLeft": 42,
    }
    assert out["idleTransitionState"] == {
        "tabText": "PASS",
        "tabLiveClass": False,
        "tabTooltipAfterIdle": None,
        "fallbackProject": "nostromo-hq",
        "fallbackScrollTop": 0,
        "fallbackScrollLeft": 0,
    }
    assert out["zeroRunsState"] == {
        "tabText": "Idle",
        "hasNoRunsLatest": True,
        "hasNoRunsTable": True,
        "hasEmptyFilePlaceholder": True,
        "leaksBossCopy": False,
    }
    assert out["paddedLinkNav"] == {
        "clickableCount": 1,
        "customBotIsButton": False,
        "hashAfterClick": "#ui-designer",
        "focusedId": "tab-ui-designer",
    }
    assert out["wrapNav"] == {
        "wrapLeftFromOverview": {"hash": "#ui-grader", "focused": "tab-ui-grader"},
        "wrapRightFromGrader": {"hash": "#overview", "focused": "tab-overview"},
        "leftFromDesigner": {"hash": "#boss", "focused": "tab-boss"},
        "hashChangeToDesigner": True,
        "hashChangeToOverview": True,
    }


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Global Static Hygiene, Unique IDs & CSS Mobile Cascade Integrity
# ---------------------------------------------------------------------------


def test_godel_probe5_global_src_hygiene_unique_ids_and_css_cascade_integrity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify clean unversioned index.html on disk, globally unique HTML IDs, no unsafe DOM sinks,
    and no later @media block clobbering the <=640px mobile 6-tab bar rules.
    """
    index_on_disk = materialized_index_html_path()

    # 1. Source index.html on disk keeps unversioned static asset paths (zero hardcoded ?v=)
    assert "?v=" not in index_on_disk.read_text(encoding="utf-8")

    client = _make_client(tmp_path, monkeypatch)
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # 2. Globally unique HTML IDs after adding UI-Designer tab/badge/panel
    class _IdAudit(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.ids: list[str] = []

        def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
            for k, v in attrs:
                if k == "id" and v:
                    self.ids.append(v)

    audit = _IdAudit()
    audit.feed(html)
    assert len(audit.ids) == len(set(audit.ids)), "Duplicate HTML IDs detected in index.html"
    for required_id in ("tab-ui-designer", "tab-status-ui-designer", "panel-tab-ui-designer"):
        assert required_id in audit.ids

    # 3. Zero unsafe HTML sinks or direct .title / setAttribute("title") writes in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write("):
        assert forbidden not in js, f"Forbidden DOM sink {forbidden} found in app.js"
    assert not re.search(r'\.setAttribute\(\s*["\']title["\']', js)

    # 4. No CSS block AFTER @media (max-width: 640px) clobbers .tab-bar/.tab-btn/.tab-badge
    idx_640 = css.find("@media (max-width: 640px)")
    idx_767 = css.find("@media (max-width: 767px)")
    assert idx_640 != -1 and idx_767 != -1 and idx_640 < idx_767
    after_767 = css[idx_767:]
    for selector in (".tab-bar", ".tab-btn", ".tab-badge"):
        assert selector not in after_767, (
            f"Mobile 6-tab rule {selector} overridden after @media (max-width: 640px)"
        )
