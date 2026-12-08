"""Unit tests for read-only application metadata collector (Git short commit hash)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors.metadata import collect_app_commit
from nostromo_hq.config import DashboardSettings


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def test_collect_app_commit_real_temp_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test Agent")
    _git(repo, "config", "user.email", "agent@example.com")
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "Initial commit")

    expected = _git(repo, "rev-parse", "--short", "HEAD")
    settings = DashboardSettings(repo_dir=repo)
    commit = collect_app_commit(settings)

    assert commit == expected
    assert len(commit) >= 7


def test_collect_app_commit_command_and_no_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd == ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"]
        assert kwargs.get("shell", False) is False
        assert kwargs.get("timeout") == 3.0
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="fb8f124\n", stderr="")

    monkeypatch.setattr("nostromo_hq.collectors.metadata.subprocess.run", fake_run)
    settings = DashboardSettings(repo_dir=repo, subprocess_timeout=3.0)

    assert collect_app_commit(settings) == "fb8f124"


def test_collect_app_commit_missing_repo_dir(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = DashboardSettings(repo_dir=tmp_path / "does-not-exist")
    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(settings) is None
    assert "does not exist" in caplog.text


def test_collect_app_commit_non_git_directory(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    settings = DashboardSettings(repo_dir=plain_dir)
    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(settings) is None
    assert "exited with code" in caplog.text


def test_collect_app_commit_unborn_repo(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    repo = tmp_path / "empty-repo"
    repo.mkdir()
    _git(repo, "init")

    settings = DashboardSettings(repo_dir=repo)
    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(settings) is None
    assert "exited with code" in caplog.text


def test_collect_app_commit_missing_git_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def raise_missing(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(f"{cmd[0]} not found")

    monkeypatch.setattr("nostromo_hq.collectors.metadata.subprocess.run", raise_missing)
    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(DashboardSettings(repo_dir=repo)) is None
    assert "Failed to execute git rev-parse" in caplog.text


def test_collect_app_commit_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def raise_timeout(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=2.0)

    monkeypatch.setattr("nostromo_hq.collectors.metadata.subprocess.run", raise_timeout)
    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(DashboardSettings(repo_dir=repo, subprocess_timeout=2.0)) is None
    assert "timed out" in caplog.text


def test_collect_app_commit_empty_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    monkeypatch.setattr(
        "nostromo_hq.collectors.metadata.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="  \n", stderr=""
        ),
    )
    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(DashboardSettings(repo_dir=repo)) is None
    assert "empty commit hash" in caplog.text


def test_collect_app_commit_repo_dir_is_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    not_a_dir = tmp_path / "regular-file"
    not_a_dir.write_text("hello", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        assert collect_app_commit(DashboardSettings(repo_dir=not_a_dir)) is None
    assert "not a directory" in caplog.text
