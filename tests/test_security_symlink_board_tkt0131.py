"""Deterministic security regression tests for TKT-0131 (CWE-59 symlink containment)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._git_trust import GIT_HARDENING_FLAGS
from nostromo_hq.collectors.agents import _read_board_artifact, collect_agents
from nostromo_hq.collectors.workspaces import _list_agent_board_files, collect_workspaces
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    ContainersSnapshot,
    CpuMetrics,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


def _sample_metrics() -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="/usr/bin/host-pulse",
        cpu=CpuMetrics(
            load_1m=0.1,
            load_5m=0.2,
            load_15m=0.3,
            running_tasks=1,
            total_tasks=100,
            cpu_count=4,
        ),
        memory=MemoryMetrics(
            total_bytes=8_000_000_000,
            used_bytes=2_000_000_000,
            available_bytes=6_000_000_000,
            free_bytes=4_000_000_000,
            used_percent=25.0,
        ),
        disk=DiskMetrics(
            mount="/",
            total_bytes=100_000_000_000,
            used_bytes=20_000_000_000,
            free_bytes=80_000_000_000,
            used_percent=20.0,
        ),
        cgroup=CgroupMetrics(available=True, memory_current_bytes=512_000_000),
        uptime_seconds=3600.0,
        uptime_source="host-pulse",
    )


def test_list_agent_board_files_blocks_symlinked_board_dirs(tmp_path: Path) -> None:
    outside = tmp_path / "outside-secret-dir"
    outside.mkdir()
    (outside / "SPEC.md").write_text("SECRET OUTSIDE", encoding="utf-8")
    (outside / "nested").mkdir()
    (outside / "nested" / "leak.txt").write_text("LEAK", encoding="utf-8")

    # 1. Symlinked .agent-board pointing outside project_dir
    proj_ext = tmp_path / "proj-ext"
    proj_ext.mkdir()
    (proj_ext / ".agent-board").symlink_to(outside, target_is_directory=True)
    assert _list_agent_board_files(proj_ext) == []

    # 2. Symlinked .agent-board pointing inside project_dir
    proj_int = tmp_path / "proj-int"
    internal_target = proj_int / "real-board"
    internal_target.mkdir(parents=True)
    (internal_target / "SPEC.md").write_text("INTERNAL", encoding="utf-8")
    (proj_int / ".agent-board").symlink_to(internal_target, target_is_directory=True)
    assert _list_agent_board_files(proj_int) == []

    # 3. Dangling .agent-board symlink
    proj_dangling = tmp_path / "proj-dangling"
    proj_dangling.mkdir()
    (proj_dangling / ".agent-board").symlink_to(tmp_path / "does-not-exist")
    assert _list_agent_board_files(proj_dangling) == []


def test_list_agent_board_files_skips_symlink_descendants_and_cycles(tmp_path: Path) -> None:
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("TOP SECRET", encoding="utf-8")

    proj = tmp_path / "proj"
    board = proj / ".agent-board"
    (board / "screenshots").mkdir(parents=True)
    (board / "nested" / "deep").mkdir(parents=True)

    # Real files that MUST be listed in sorted POSIX order
    (board / "SPEC.md").write_text("# Real spec", encoding="utf-8")
    (board / "screenshots" / "desktop.png").write_bytes(b"\x89PNG")
    (board / "nested" / "deep" / "notes.md").write_text("notes", encoding="utf-8")

    # Symlinked files (external, internal, dangling) that MUST be skipped
    (board / "external-leak.md").symlink_to(outside_file)
    (board / "internal-alias.md").symlink_to(board / "SPEC.md")
    (board / "dangling-file.md").symlink_to(tmp_path / "missing-file.md")

    # Symlinked subdirectories (external, internal, cycle, self-loop, dangling)
    (board / "ext-dir").symlink_to(outside_dir, target_is_directory=True)
    (board / "shots-alias").symlink_to(board / "screenshots", target_is_directory=True)
    (board / "cycle-parent").symlink_to(board, target_is_directory=True)
    (board / "nested" / "cycle-up").symlink_to(board / "nested", target_is_directory=True)
    (board / "dangling-dir").symlink_to(tmp_path / "missing-dir", target_is_directory=True)

    files = _list_agent_board_files(proj)
    assert files == [
        "SPEC.md",
        "nested/deep/notes.md",
        "screenshots/desktop.png",
    ]


def test_list_agent_board_files_handles_resolve_oserror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj = tmp_path / "proj"
    (proj / ".agent-board").mkdir(parents=True)

    orig_resolve = Path.resolve

    def fail_board_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == ".agent-board":
            raise OSError("permission denied")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fail_board_resolve)
    assert _list_agent_board_files(proj) == []


def test_collect_workspaces_omits_symlinked_top_level_entries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside_repo = tmp_path / "outside-secret-repo"
    (outside_repo / ".git").mkdir(parents=True)
    (outside_repo / ".agent-board").mkdir(parents=True)
    (outside_repo / ".agent-board" / "SPEC.md").write_text("SECRET REPO", encoding="utf-8")

    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # Legitimate project
    legit = workspace / "legit-app"
    (legit / ".git").mkdir(parents=True)
    (legit / ".agent-board").mkdir(parents=True)
    (legit / ".agent-board" / "SPEC.md").write_text("# Legit", encoding="utf-8")

    # Symlinked workspace roots: external, sibling alias, and dangling
    (workspace / "evil-external").symlink_to(outside_repo, target_is_directory=True)
    (workspace / "sibling-alias").symlink_to(legit, target_is_directory=True)
    (workspace / "broken-link").symlink_to(tmp_path / "no-such-dir")

    git_targets: list[str] = []

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        repo_path = cmd[2]
        git_targets.append(repo_path)
        assert Path(repo_path).name == "legit-app"
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(cmd, 0, "main\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if subcmd[0] == "log":
            return subprocess.CompletedProcess(
                cmd,
                0,
                "1234567890abcdef\x1fInit\x1f2026-12-14T00:00:00+01:00\x1fDev\n",
                "",
            )
        raise AssertionError(f"Unexpected git command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    payload = collect_workspaces(
        DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    )
    assert payload.status == "ok"
    assert payload.total_projects == 1
    assert [p.name for p in payload.projects] == ["legit-app"]
    assert payload.projects[0].agent_board_files == ["SPEC.md"]
    assert str(outside_repo) not in payload.projects[0].path
    assert all(str(outside_repo) not in target for target in git_targets)


def test_collect_workspaces_handles_workspace_and_child_resolve_oserror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "good-proj").mkdir(parents=True)
    (workspace / "flaky-proj").mkdir(parents=True)

    orig_resolve = Path.resolve

    # 1. Single child resolve OSError -> skipped while good-proj remains
    def fail_flaky(self: Path, strict: bool = False) -> Path:
        if self.name == "flaky-proj":
            raise OSError("stale mount")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fail_flaky)
    partial = collect_workspaces(
        DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    )
    assert partial.status == "ok"
    assert [p.name for p in partial.projects] == ["good-proj"]

    # 2. Workspace root resolve OSError -> graceful unavailable
    def fail_root(self: Path, strict: bool = False) -> Path:
        if self == workspace:
            raise OSError("unreadable root")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fail_root)
    unavailable = collect_workspaces(
        DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    )
    assert unavailable.status == "unavailable"
    assert unavailable.error is not None
    assert "Failed to resolve workspace directory" in unavailable.error
    assert unavailable.projects == []


def test_read_board_artifact_blocks_symlinked_board_and_files(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SPEC.md").write_text("SECRET_BOARD_SPEC", encoding="utf-8")
    (outside / "QA_REPORT.md").write_text("SECRET_BOARD_QA", encoding="utf-8")

    # 1. Symlinked .agent-board -> outside directory (contains matching SPEC.md)
    proj_ext_board = tmp_path / "proj-ext-board"
    proj_ext_board.mkdir()
    (proj_ext_board / ".agent-board").symlink_to(outside, target_is_directory=True)
    assert _read_board_artifact(proj_ext_board, "proj-ext-board", "SPEC.md", []) is None
    assert _read_board_artifact(proj_ext_board, "proj-ext-board", "QA_REPORT.md", []) is None

    # 2. Symlinked .agent-board -> internal sibling dir inside project
    proj_int_board = tmp_path / "proj-int-board"
    alt_dir = proj_int_board / "alt-board"
    alt_dir.mkdir(parents=True)
    (alt_dir / "SPEC.md").write_text("INTERNAL_ALT_SPEC", encoding="utf-8")
    (proj_int_board / ".agent-board").symlink_to(alt_dir, target_is_directory=True)
    assert _read_board_artifact(proj_int_board, "proj-int-board", "SPEC.md", []) is None

    # 3. Dangling .agent-board symlink
    proj_dangling_board = tmp_path / "proj-dangling-board"
    proj_dangling_board.mkdir()
    (proj_dangling_board / ".agent-board").symlink_to(tmp_path / "missing-board")
    assert _read_board_artifact(proj_dangling_board, "proj-dangling-board", "SPEC.md", []) is None

    # 4. Real .agent-board with external, internal, dangling symlink artifacts + legitimate artifact
    proj_files = tmp_path / "proj-files"
    board = proj_files / ".agent-board"
    board.mkdir(parents=True)
    (board / "real-source.md").write_text("INTERNAL_TARGET_CONTENT", encoding="utf-8")
    (board / "UI_GRADE.md").write_text("# Real UI Grade\nPASS\n", encoding="utf-8")

    (board / "SPEC.md").symlink_to(outside / "SPEC.md")
    (board / "DEV_HANDOFF.md").symlink_to(board / "real-source.md")
    (board / "QA_REPORT.md").symlink_to(tmp_path / "nonexistent-qa.md")

    for fname in ("SPEC.md", "DEV_HANDOFF.md", "QA_REPORT.md"):
        refused = _read_board_artifact(proj_files, "proj-files", fname, [])
        assert refused is not None
        assert refused.error is not None
        assert "outside .agent-board" in refused.error
        assert refused.preview == ""
        assert "SECRET_BOARD_SPEC" not in refused.preview
        assert "INTERNAL_TARGET_CONTENT" not in refused.preview

    legit = _read_board_artifact(proj_files, "proj-files", "UI_GRADE.md", ["screenshots/a.png"])
    assert legit is not None
    assert legit.error is None
    assert "Real UI Grade" in legit.preview
    assert legit.related_files == ["screenshots/a.png"]


def test_api_endpoints_isolate_symlink_escapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: _sample_metrics())
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_containers",
        lambda _s: ContainersSnapshot(status="ok", available=True),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="test"),
    )

    secret_token = "SENTINEL_EXTERNAL_SECRET_TKT0131"
    outside = tmp_path / "outside-secrets"
    (outside / ".git").mkdir(parents=True)
    (outside / ".agent-board").mkdir(parents=True)
    (outside / ".agent-board" / "SPEC.md").write_text(secret_token, encoding="utf-8")
    (outside / "SPEC.md").write_text(secret_token, encoding="utf-8")
    (outside / "QA_REPORT.md").write_text(secret_token, encoding="utf-8")

    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # 1. Legitimate project with valid artifacts + nested symlink file and cycle
    legit = workspace / "legit-proj"
    (legit / ".agent-board" / "screenshots").mkdir(parents=True)
    (legit / ".agent-board" / "SPEC.md").write_text("# Legit Project Spec\nOK\n", encoding="utf-8")
    (legit / ".agent-board" / "UI_GRADE.md").write_text("# UI Grade\nPASS\n", encoding="utf-8")
    (legit / ".agent-board" / "screenshots" / "desktop.png").write_bytes(b"\x89PNG")
    (legit / ".agent-board" / "secret-link.md").symlink_to(outside / "SPEC.md")
    (legit / ".agent-board" / "loop-dir").symlink_to(
        legit / ".agent-board", target_is_directory=True
    )

    # 2. Project whose .agent-board is a symlink to outside directory
    sym_board = workspace / "symlink-board-proj"
    sym_board.mkdir()
    (sym_board / ".agent-board").symlink_to(outside, target_is_directory=True)

    # 3. Project with real .agent-board containing dangling and internal artifact symlinks
    sym_artifact = workspace / "symlink-artifact-proj"
    (sym_artifact / ".agent-board").mkdir(parents=True)
    (sym_artifact / ".agent-board" / "note.md").write_text("INTERNAL_NOTE_TOKEN", encoding="utf-8")
    (sym_artifact / ".agent-board" / "SPEC.md").symlink_to(
        sym_artifact / ".agent-board" / "note.md"
    )
    (sym_artifact / ".agent-board" / "QA_REPORT.md").symlink_to(tmp_path / "dangling-qa.md")

    # 4. Top-level symlinked workspace entries (external + dangling)
    (workspace / "escaped-root").symlink_to(outside, target_is_directory=True)
    (workspace / "dangling-root").symlink_to(tmp_path / "missing-workspace-target")

    settings = DashboardSettings(
        workspace_dir=workspace,
        archive_dir=tmp_path / "archive",
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
        allow_insecure_bind=True,
    )
    (tmp_path / "runs.jsonl").write_text("", encoding="utf-8")

    # Direct collect_agents sanity check as well
    direct_agents = collect_agents(
        settings,
        workloads=WorkloadsPayload(status="ok", user="agent"),
    )
    assert direct_agents.status == "degraded"

    client = TestClient(create_app(settings))

    # --- /api/workspaces ---
    ws_resp = client.get("/api/workspaces")
    assert ws_resp.status_code == 200
    assert secret_token not in ws_resp.text
    assert str(outside) not in ws_resp.text
    ws_data = ws_resp.json()
    projects_by_name = {p["name"]: p for p in ws_data["projects"]}
    assert set(projects_by_name.keys()) == {
        "legit-proj",
        "symlink-artifact-proj",
        "symlink-board-proj",
    }
    assert projects_by_name["legit-proj"]["agent_board_files"] == [
        "SPEC.md",
        "UI_GRADE.md",
        "screenshots/desktop.png",
    ]
    assert projects_by_name["symlink-board-proj"]["agent_board_files"] == []
    assert projects_by_name["symlink-artifact-proj"]["agent_board_files"] == ["note.md"]

    # --- /api/agents ---
    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    assert secret_token not in agents_resp.text
    assert "INTERNAL_NOTE_TOKEN" not in agents_resp.text
    agents_by_role = {a["role"]: a for a in agents_resp.json()["agents"]}

    boss_artifacts = {a["project"]: a for a in agents_by_role["boss"]["artifacts"]}
    assert set(boss_artifacts.keys()) == {"legit-proj", "symlink-artifact-proj"}
    assert "Legit Project Spec" in boss_artifacts["legit-proj"]["preview"]
    assert boss_artifacts["legit-proj"]["error"] is None
    assert "outside .agent-board" in boss_artifacts["symlink-artifact-proj"]["error"]
    assert boss_artifacts["symlink-artifact-proj"]["preview"] == ""

    qa_artifacts = {a["project"]: a for a in agents_by_role["qa"]["artifacts"]}
    assert set(qa_artifacts.keys()) == {"symlink-artifact-proj"}
    assert "outside .agent-board" in qa_artifacts["symlink-artifact-proj"]["error"]
    assert qa_artifacts["symlink-artifact-proj"]["preview"] == ""

    ui_artifacts = {a["project"]: a for a in agents_by_role["ui-grader"]["artifacts"]}
    assert set(ui_artifacts.keys()) == {"legit-proj"}
    assert ui_artifacts["legit-proj"]["related_files"] == ["screenshots/desktop.png"]

    # --- /api/dashboard ---
    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    assert secret_token not in dash_resp.text
    assert "INTERNAL_NOTE_TOKEN" not in dash_resp.text
    assert str(outside) not in dash_resp.text
    dash_data = dash_resp.json()
    assert {p["name"] for p in dash_data["workspaces"]["projects"]} == {
        "legit-proj",
        "symlink-artifact-proj",
        "symlink-board-proj",
    }
    dash_boss_projects = {
        a["project"]
        for role in dash_data["agents"]["agents"]
        if role["role"] == "boss"
        for a in role["artifacts"]
    }
    assert dash_boss_projects == {"legit-proj", "symlink-artifact-proj"}
