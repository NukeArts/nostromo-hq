"""Deterministic unit tests for the per-agent progress collector."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from nostromo_hq.collectors.agents import (
    MAX_PREVIEW_CHARS,
    MAX_PREVIEW_LINES,
    collect_agents,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ContainerWorkload,
    ProcessWorkload,
    WorkloadsPayload,
)


def _write_jsonl(path: Path, records: list[dict[str, str]]) -> None:
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )


def test_collect_agents_aggregates_runs_workloads_and_board_docs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    workspace = tmp_path / "workspace"
    proj_alpha = workspace / "alpha"
    proj_beta = workspace / "beta"

    (proj_alpha / ".agent-board" / "screenshots").mkdir(parents=True)
    (proj_beta / ".agent-board").mkdir(parents=True)

    alpha_spec = proj_alpha / ".agent-board" / "SPEC.md"
    beta_spec = proj_beta / ".agent-board" / "SPEC.md"
    alpha_dev = proj_alpha / ".agent-board" / "DEV_HANDOFF.md"
    alpha_qa = proj_alpha / ".agent-board" / "QA_REPORT.md"
    alpha_ui = proj_alpha / ".agent-board" / "UI_GRADE.md"
    alpha_shot = proj_alpha / ".agent-board" / "screenshots" / "desktop-1440x900.png"

    alpha_spec.write_text("# Alpha Spec\nLine 2\n", encoding="utf-8")
    beta_spec.write_text("# Beta Spec\nNewer spec\n", encoding="utf-8")
    alpha_dev.write_text("# Dev Handoff\nImplemented feature\n", encoding="utf-8")
    alpha_qa.write_text("# QA Report\nPASS\n", encoding="utf-8")
    alpha_ui.write_text("# UI Grade\nPASS\n", encoding="utf-8")
    alpha_shot.write_bytes(b"\x89PNG\r\n")

    # Make beta's SPEC.md strictly newer than alpha's SPEC.md
    os.utime(alpha_spec, (1_700_000_000, 1_700_000_000))
    os.utime(beta_spec, (1_700_005_000, 1_700_005_000))

    telemetry_file = tmp_path / "runs.jsonl"
    _write_jsonl(
        telemetry_file,
        [
            {
                "ts": "2026-12-08T20:00:00+01:00",
                "project": "alpha",
                "role": "boss",
                "status": "ok",
                "notes": "Wrote spec",
            },
            {
                "ts": "2026-12-08T20:10:00+01:00",
                "project": "alpha",
                "role": "dev",
                "status": "ok",
                "notes": "Built feature",
            },
            {
                "ts": "2026-12-08T20:20:00+01:00",
                "project": "alpha",
                "role": "qa",
                "status": "fail",
                "notes": "Found defect",
            },
            {
                "ts": "2026-12-08T20:30:00+01:00",
                "project": "alpha",
                "role": "qa",
                "status": "pass",
                "notes": "Verified fix",
            },
            {
                "ts": "2026-12-08T20:40:00+01:00",
                "project": "alpha",
                "role": "ui-grader",
                "status": "pass",
                "notes": "WCAG AA pass",
            },
        ],
    )

    workloads = WorkloadsPayload(
        status="ok",
        user="agent",
        pytest_count=1,
        chromium_count=1,
        podman_count=1,
        processes=[
            ProcessWorkload(
                pid=101,
                category="pytest",
                command="uv run pytest",
                elapsed_seconds=12,
                cpu_percent=18.5,
                mem_percent=2.1,
            ),
            ProcessWorkload(
                pid=202,
                category="chromium",
                command="chromium --headless http://127.0.0.1:8080",
                elapsed_seconds=8,
                cpu_percent=11.0,
                mem_percent=4.3,
            ),
        ],
        containers=[
            ContainerWorkload(
                id="abcdef1234567890",
                names=["dev-db"],
                image="docker.io/library/postgres:16",
                status="Up 5 minutes",
                state="running",
                created="2026-12-08T20:00:00+01:00",
            )
        ],
    )

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=telemetry_file,
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    payload = collect_agents(settings, workloads=workloads)

    assert payload.status == "ok"
    assert payload.error is None
    assert [agent.role for agent in payload.agents] == [
        "boss",
        "ui-designer",
        "dev",
        "qa",
        "ui-grader",
    ]

    by_role = {agent.role: agent for agent in payload.agents}

    boss = by_role["boss"]
    assert boss.is_running is False
    assert boss.total_runs == 1
    assert boss.ok_count == 1
    assert boss.success_rate_percent == 100.0
    assert boss.latest_status == "ok"
    assert [artifact.project for artifact in boss.artifacts] == ["beta", "alpha"]
    assert "Newer spec" in boss.artifacts[0].preview

    dev = by_role["dev"]
    assert dev.is_running is True
    assert [p.pid for p in dev.active_processes] == [101]
    assert [c.id for c in dev.active_containers] == ["abcdef1234567890"]
    assert len(dev.artifacts) == 1
    assert dev.artifacts[0].filename == "DEV_HANDOFF.md"

    qa = by_role["qa"]
    assert qa.is_running is True
    assert [p.pid for p in qa.active_processes] == [101]
    assert qa.active_containers == []
    assert qa.total_runs == 2
    assert qa.pass_count == 1
    assert qa.fail_count == 1
    assert qa.success_rate_percent == 50.0
    assert qa.latest_run is not None
    assert qa.latest_run.status == "pass"

    ui_grader = by_role["ui-grader"]
    assert ui_grader.is_running is True
    assert [p.pid for p in ui_grader.active_processes] == [202]
    assert ui_grader.artifacts[0].related_files == ["screenshots/desktop-1440x900.png"]


def test_collect_agents_truncates_large_artifacts_and_guards_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    workspace = tmp_path / "workspace"
    proj = workspace / "demo"
    board = proj / ".agent-board"
    board.mkdir(parents=True)

    # Oversized SPEC.md exceeds MAX_PREVIEW_LINES
    many_lines = "\n".join(f"Line {idx}" for idx in range(1, MAX_PREVIEW_LINES + 40))
    (board / "SPEC.md").write_text(many_lines, encoding="utf-8")

    # Oversized single-line DEV_HANDOFF.md exceeds MAX_PREVIEW_CHARS
    (board / "DEV_HANDOFF.md").write_text("x" * (MAX_PREVIEW_CHARS + 500), encoding="utf-8")

    # Symlink escaping .agent-board/
    secret = tmp_path / "outside-secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    (board / "QA_REPORT.md").symlink_to(secret)

    # Invalid UTF-8 bytes in UI_GRADE.md
    (board / "UI_GRADE.md").write_bytes(b"\xff\xfe\xfd invalid utf-8")

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "missing-runs.jsonl",
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    payload = collect_agents(
        settings,
        workloads=WorkloadsPayload(status="ok", user="agent"),
    )

    assert payload.status == "degraded"
    assert payload.error is not None

    by_role = {agent.role: agent for agent in payload.agents}

    spec_art = by_role["boss"].artifacts[0]
    assert spec_art.truncated is True
    assert spec_art.line_count == MAX_PREVIEW_LINES + 39
    assert len(spec_art.preview.splitlines()) == MAX_PREVIEW_LINES

    dev_art = by_role["dev"].artifacts[0]
    assert dev_art.truncated is True
    assert len(dev_art.preview) <= MAX_PREVIEW_CHARS

    qa_art = by_role["qa"].artifacts[0]
    assert qa_art.error is not None
    assert "outside .agent-board" in qa_art.error
    assert qa_art.preview == ""

    ui_art = by_role["ui-grader"].artifacts[0]
    assert ui_art.error is not None
    assert "Failed to read" in ui_art.error
    assert ui_art.preview == ""


def test_collect_agents_handles_unavailable_sources_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    settings = DashboardSettings(
        workspace_dir=tmp_path / "does-not-exist",
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )
    # Force telemetry unreadable by creating a directory at telemetry_file
    (tmp_path / "runs.jsonl").mkdir()

    payload = collect_agents(
        settings,
        workloads=WorkloadsPayload(status="unavailable", error="ps unavailable", user="agent"),
    )

    assert payload.status == "unavailable"
    assert payload.error is not None
    assert len(payload.agents) == 5
    assert all(agent.total_runs == 0 and not agent.artifacts for agent in payload.agents)
