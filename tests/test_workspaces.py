"""Unit tests for Collector 2: Workspace Project Overview."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors._git_trust import GIT_HARDENING_FLAGS
from nostromo_hq.collectors.workspaces import MAX_DIRTY_FILES, collect_workspaces
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import DirtyFileEntry


def test_collect_workspaces_comprehensive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # Ignored entries: hidden dir and regular file
    (workspace / ".hidden-project").mkdir()
    (workspace / "notes.txt").write_text("ignore me", encoding="utf-8")

    # 1. Clean Git repo with .agent-board files
    clean_dir = workspace / "alpha-clean"
    (clean_dir / ".git").mkdir(parents=True)
    (clean_dir / ".agent-board" / "screenshots").mkdir(parents=True)
    (clean_dir / ".agent-board" / "SPEC.md").write_text("# spec", encoding="utf-8")
    (clean_dir / ".agent-board" / "screenshots" / "desktop.png").write_bytes(b"png")

    # 2. Dirty Git repo with modified + untracked files
    dirty_dir = workspace / "beta-dirty"
    (dirty_dir / ".git").mkdir(parents=True)

    # 3. Git repo with zero commits (unborn HEAD)
    unborn_dir = workspace / "gamma-unborn"
    (unborn_dir / ".git").mkdir(parents=True)

    # 4. Detached HEAD Git repo
    detached_dir = workspace / "delta-detached"
    (detached_dir / ".git").mkdir(parents=True)

    # 5. Non-Git directory
    non_git_dir = workspace / "zeta-plain"
    non_git_dir.mkdir()

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "git"
        assert cmd[1] == "-C"
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        assert kwargs.get("shell", False) is False

        repo_name = Path(cmd[2]).name
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]

        if repo_name == "alpha-clean":
            if subcmd[:2] == ["symbolic-ref", "--short"]:
                return subprocess.CompletedProcess(cmd, 0, "main\n", "")
            if subcmd[:2] == ["status", "--porcelain"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if subcmd[0] == "log":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "abcdef1234567890\x1fInitial release\x1f2026-12-08T19:00:00+01:00\x1fAgent\n",
                    "",
                )

        if repo_name == "beta-dirty":
            if subcmd[:2] == ["symbolic-ref", "--short"]:
                return subprocess.CompletedProcess(cmd, 0, "feat/ui\n", "")
            if subcmd[:2] == ["status", "--porcelain"]:
                return subprocess.CompletedProcess(cmd, 0, " M src/app.py\n?? README.tmp\n", "")
            if subcmd[0] == "log":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "1111222233334444\x1fWIP dashboard\x1f2026-12-08T20:00:00+01:00\x1fDev\n",
                    "",
                )

        if repo_name == "gamma-unborn":
            if subcmd[:2] == ["symbolic-ref", "--short"]:
                return subprocess.CompletedProcess(cmd, 0, "main\n", "")
            if subcmd[:2] == ["status", "--porcelain"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if subcmd[0] == "log":
                return subprocess.CompletedProcess(
                    cmd, 128, "", "fatal: your current branch 'main' does not have any commits yet"
                )

        if repo_name == "delta-detached":
            if subcmd[:2] == ["symbolic-ref", "--short"]:
                return subprocess.CompletedProcess(cmd, 128, "", "fatal: ref HEAD is not symbolic")
            if subcmd[:2] == ["rev-parse", "--short"]:
                return subprocess.CompletedProcess(cmd, 0, "99aabb1\n", "")
            if subcmd[:2] == ["status", "--porcelain"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if subcmd[0] == "log":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "99aabb1000000000\x1fPinned commit\x1f2026-12-08T18:00:00+01:00\x1fOps\n",
                    "",
                )

        raise AssertionError(f"Unexpected git invocation: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    settings = DashboardSettings(workspace_dir=workspace)
    result = collect_workspaces(settings)

    assert result.status == "ok"
    assert result.error is None
    assert result.total_projects == 5
    assert result.dirty_projects == 1
    assert [p.name for p in result.projects] == [
        "alpha-clean",
        "beta-dirty",
        "delta-detached",
        "gamma-unborn",
        "zeta-plain",
    ]

    by_name = {p.name: p for p in result.projects}

    alpha = by_name["alpha-clean"]
    assert alpha.is_git_repo is True
    assert alpha.branch == "main"
    assert alpha.dirty is False
    assert alpha.dirty_files_count == 0
    assert alpha.dirty_files == []
    assert alpha.last_commit is not None
    assert alpha.last_commit.sha == "abcdef1234567890"
    assert alpha.last_commit.subject == "Initial release"
    assert alpha.agent_board_files == ["SPEC.md", "screenshots/desktop.png"]

    beta = by_name["beta-dirty"]
    assert beta.is_git_repo is True
    assert beta.branch == "feat/ui"
    assert beta.dirty is True
    assert beta.dirty_files_count == 2
    assert beta.dirty_files == [
        DirtyFileEntry(status="M", path="src/app.py"),
        DirtyFileEntry(status="??", path="README.tmp"),
    ]
    assert beta.agent_board_files == []

    delta = by_name["delta-detached"]
    assert delta.branch == "99aabb1"
    assert delta.dirty is False
    assert delta.dirty_files == []

    gamma = by_name["gamma-unborn"]
    assert gamma.is_git_repo is True
    assert gamma.branch == "main"
    assert gamma.dirty_files == []
    assert gamma.last_commit is None

    zeta = by_name["zeta-plain"]
    assert zeta.is_git_repo is False
    assert zeta.branch is None
    assert zeta.dirty is False
    assert zeta.dirty_files == []
    assert zeta.last_commit is None


def test_collect_workspaces_missing_directory(tmp_path: Path) -> None:
    settings = DashboardSettings(workspace_dir=tmp_path / "does-not-exist")
    result = collect_workspaces(settings)

    assert result.status == "unavailable"
    assert result.error is not None
    assert result.total_projects == 0
    assert result.projects == []


def test_collect_workspaces_git_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "slow-repo" / ".git").mkdir(parents=True)

    def raise_timeout(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=4.5)

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", raise_timeout)

    result = collect_workspaces(DashboardSettings(workspace_dir=workspace))
    assert result.status == "degraded"
    assert result.error is not None
    assert "timed out" in result.error
    assert len(result.projects) == 1
    assert result.projects[0].name == "slow-repo"
    assert result.projects[0].dirty_files == []


def test_collect_workspaces_missing_git_binary_and_non_git_board(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "git-repo" / ".git").mkdir(parents=True)
    plain = workspace / "plain-board"
    (plain / ".agent-board").mkdir(parents=True)
    (plain / ".agent-board" / "SPEC.md").write_text("# spec", encoding="utf-8")

    def raise_missing_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("git not found")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", raise_missing_git)

    result = collect_workspaces(DashboardSettings(workspace_dir=workspace))
    assert result.status == "degraded"
    assert result.error is not None
    assert "Failed to run git" in result.error
    assert result.total_projects == 2

    by_name = {project.name: project for project in result.projects}
    assert by_name["plain-board"].is_git_repo is False
    assert by_name["plain-board"].agent_board_files == ["SPEC.md"]
    assert by_name["plain-board"].dirty_files == []
    assert by_name["git-repo"].dirty_files == []


def test_collect_workspaces_porcelain_parsing_and_exotic_statuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "exotic-repo" / ".git").mkdir(parents=True)

    porcelain_output = "\n".join(
        [
            " M src/app.py",
            "M  src/models.py",
            "MM both.py",
            "A  new_file.py",
            "AM staged_and_edited.py",
            " D gone.py",
            "D  staged_gone.py",
            "R  old name.py -> new name.py",
            "C  orig.py -> copy of orig.py",
            "UU conflict.py",
            "?? .agent-board/SPEC.md",
            "?? .agent-board/",
            " M dir/file with spaces.py",
            "M short_no_pad.py",
            "x",
        ]
    )

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(cmd, 0, "main\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, porcelain_output + "\n", "")
        if subcmd[0] == "log":
            return subprocess.CompletedProcess(
                cmd,
                0,
                "abc1234567890\x1fCommit msg\x1f2026-12-12T15:00:00+01:00\x1fDev\n",
                "",
            )
        raise AssertionError(f"Unexpected git invocation: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    result = collect_workspaces(DashboardSettings(workspace_dir=workspace))
    assert result.status == "ok"
    assert len(result.projects) == 1
    proj = result.projects[0]
    assert proj.dirty is True
    assert proj.dirty_files_count == 15
    assert proj.dirty_files == [
        DirtyFileEntry(status="M", path="src/app.py"),
        DirtyFileEntry(status="M", path="src/models.py"),
        DirtyFileEntry(status="MM", path="both.py"),
        DirtyFileEntry(status="A", path="new_file.py"),
        DirtyFileEntry(status="AM", path="staged_and_edited.py"),
        DirtyFileEntry(status="D", path="gone.py"),
        DirtyFileEntry(status="D", path="staged_gone.py"),
        DirtyFileEntry(status="R", path="old name.py -> new name.py"),
        DirtyFileEntry(status="C", path="orig.py -> copy of orig.py"),
        DirtyFileEntry(status="UU", path="conflict.py"),
        DirtyFileEntry(status="??", path=".agent-board/SPEC.md"),
        DirtyFileEntry(status="??", path=".agent-board/"),
        DirtyFileEntry(status="M", path="dir/file with spaces.py"),
        DirtyFileEntry(status="M", path="short_no_pad.py"),
        DirtyFileEntry(status="?", path="x"),
    ]


def test_collect_workspaces_caps_dirty_files_at_50_preserving_total_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "many-dirty" / ".git").mkdir(parents=True)

    total_dirty = 63
    porcelain_lines = [f" M src/file_{idx:03d}.py" for idx in range(total_dirty)]

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(cmd, 0, "feat/bulk\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, "\n".join(porcelain_lines) + "\n", "")
        if subcmd[0] == "log":
            return subprocess.CompletedProcess(
                cmd,
                0,
                "def4567890123\x1fBulk changes\x1f2026-12-12T15:05:00+01:00\x1fDev\n",
                "",
            )
        raise AssertionError(f"Unexpected git invocation: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    result = collect_workspaces(DashboardSettings(workspace_dir=workspace))
    assert result.status == "ok"
    assert result.dirty_projects == 1
    proj = result.projects[0]
    assert proj.dirty is True
    assert proj.dirty_files_count == 63
    assert MAX_DIRTY_FILES == 50
    assert len(proj.dirty_files) == 50
    assert proj.dirty_files[0] == DirtyFileEntry(status="M", path="src/file_000.py")
    assert proj.dirty_files[-1] == DirtyFileEntry(status="M", path="src/file_049.py")


def test_collect_workspaces_git_status_failure_defaults_dirty_files_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "broken-status" / ".git").mkdir(parents=True)

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(cmd, 0, "main\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: corrupt index")
        if subcmd[0] == "log":
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: bad head")
        raise AssertionError(f"Unexpected git invocation: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    result = collect_workspaces(DashboardSettings(workspace_dir=workspace))
    assert result.status == "degraded"
    assert result.error is not None
    assert "git status failed" in result.error
    proj = result.projects[0]
    assert proj.dirty is False
    assert proj.dirty_files_count == 0
    assert proj.dirty_files == []
