"""Adversarial GÖDEL Check regression tests for TKT-0371 workspace Git trust hardening."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._git_trust import validate_git_dir
from nostromo_hq.collectors.workspaces import (
    ProjectOverviewError,
    _run_git,
    collect_project_overview,
    collect_workspaces,
    get_project_git_diff,
    run_project_git_action,
)
from nostromo_hq.config import DashboardSettings


def _git_env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_AUTHOR_NAME": "QA Godel",
        "GIT_AUTHOR_EMAIL": "qa@example.com",
        "GIT_COMMITTER_NAME": "QA Godel",
        "GIT_COMMITTER_EMAIL": "qa@example.com",
    }


def _run_real_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=_git_env(),
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"git {args} failed in {repo}: {proc.stderr}"
    return proc


def _init_real_repo(repo: Path, *, branch: str = "main", filename: str = "app.txt") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _run_real_git(repo, "init", "-b", branch)
    (repo / filename).write_text("base\n", encoding="utf-8")
    _run_real_git(repo, "add", filename)
    _run_real_git(repo, "commit", "-m", "Initial commit")


@pytest.mark.parametrize(
    ("case", "pointer_content", "symlink_name"),
    [
        ("trailing_space", "gitdir: .git-dir \n", ".git-dir "),
        ("double_space_after_prefix", "gitdir:  .git-dir\n", " .git-dir"),
    ],
)
def test_godel_gitdir_pointer_whitespace_differential_must_not_bypass_symlink_guard(
    tmp_path: Path,
    case: str,
    pointer_content: str,
    symlink_name: str,
) -> None:
    """GÖDEL Probe 1a: Trailing/extra spaces in .git pointer must not split validator vs git.

    Real git strips only trailing CR/LF and at most one space after `gitdir:`, so
    `gitdir: .git-dir ` or `gitdir:  .git-dir` resolves a space-padded entry while a
    `.strip()`-based validator inspects the benign unpadded `.git-dir` directory.
    """
    workspace = tmp_path / "workspace"
    outside_evil = tmp_path / "outside-evil-bare"
    outside_evil.mkdir()
    _run_real_git(outside_evil, "init", "--bare")
    (outside_evil / "HEAD").write_text("ref: refs/heads/pwned-branch\n", encoding="utf-8")

    proj = workspace / f"ws-diff-{case}"
    proj.mkdir(parents=True)
    benign_git = proj / ".git-dir"
    benign_git.mkdir()
    _run_real_git(benign_git, "init", "--bare")
    (benign_git / "HEAD").write_text("ref: refs/heads/benign-branch\n", encoding="utf-8")

    # Space-padded sibling symlink pointing outside the project root
    (proj / symlink_name).symlink_to(outside_evil, target_is_directory=True)
    (proj / ".git").write_text(pointer_content, encoding="utf-8")

    with pytest.raises(ProjectOverviewError) as exc_info:
        validate_git_dir(proj)
    assert exc_info.value.status_code == 400

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    ws = collect_workspaces(settings)
    assert ws.status == "degraded"
    assert ws.projects[0].is_git_repo is False
    assert ws.projects[0].branch is None


def test_godel_commondir_whitespace_differential_must_not_bypass_symlink_guard(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1b: Trailing space in .git/commondir must not redirect git to a symlink."""
    workspace = tmp_path / "workspace"
    outside_common = tmp_path / "outside-common"
    outside_common.mkdir()
    _run_real_git(outside_common, "init", "--bare")
    (outside_common / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n",
        encoding="utf-8",
    )

    proj = workspace / "commondir-space"
    _init_real_repo(proj)
    (proj / ".git-common").mkdir()
    (proj / ".git-common ").symlink_to(outside_common, target_is_directory=True)
    (proj / ".git" / "commondir").write_text("../.git-common \n", encoding="utf-8")

    with pytest.raises(ProjectOverviewError) as exc_info:
        validate_git_dir(proj)
    assert exc_info.value.status_code == 400


def test_godel_nested_symlink_must_not_bypass_trusted_git_workspaces(tmp_path: Path) -> None:
    """GÖDEL Probe 2: Symlink to nested `<untrusted>/<enrolled-name>` must not bypass allowlist.

    When `trusted_git_workspaces=("trusted-app",)`, a workspace-level symlink pointing to
    `untrusted-drop/trusted-app` resolves inside `workspace_root` with basename `trusted-app`
    and must NEVER be treated as the enrolled top-level `workspace/trusted-app`.
    """
    workspace = tmp_path / "workspace"
    enrolled = workspace / "trusted-app"
    _init_real_repo(enrolled, branch="enrolled-main")

    nested_untrusted = workspace / "untrusted-drop" / "trusted-app"
    _init_real_repo(nested_untrusted, branch="attacker-branch")
    (nested_untrusted / "app.txt").write_text("attacker-edit\n", encoding="utf-8")

    (workspace / "sneaky-alias").symlink_to(nested_untrusted, target_is_directory=True)

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        trusted_git_workspaces=("trusted-app",),
        allow_insecure_bind=True,
    )

    # Overview must not run git on the nested untrusted repo
    try:
        overview = collect_project_overview(settings, "sneaky-alias")
    except ProjectOverviewError as exc:
        assert exc.status_code in (403, 404)
    else:
        assert overview.git.is_git_repo is False
        assert overview.git.branch is None

    # Diff and mutating git actions must refuse with 403/404, never 200
    with pytest.raises(ProjectOverviewError) as diff_exc:
        get_project_git_diff(settings, "sneaky-alias")
    assert diff_exc.value.status_code in (403, 404)

    with pytest.raises(ProjectOverviewError) as act_exc:
        run_project_git_action(settings, "sneaky-alias", "stash")
    assert act_exc.value.status_code in (403, 404)

    client = TestClient(create_app(settings))
    assert client.get("/api/projects/sneaky-alias/git/diff").status_code in (403, 404)
    assert client.post("/api/projects/sneaky-alias/git/stash").status_code in (403, 404)


def test_godel_empty_git_dir_must_not_climb_to_ancestor_repo(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Empty/incomplete `.git` directory must not trigger ancestor Git discovery.

    If a parent directory (e.g. workspace parent or $HOME dotfiles) contains a `.git` repo,
    an empty `project/.git` directory must not allow `git -C project` to climb upward and
    inspect or mutate the ancestor repository.
    """
    ancestor = tmp_path / "ancestor"
    _init_real_repo(ancestor, branch="ancestor-secret-branch", filename="ancestor.txt")
    (ancestor / "ancestor.txt").write_text("ancestor-modified\n", encoding="utf-8")

    workspace = ancestor / "workspace"
    fake_proj = workspace / "fake-repo"
    (fake_proj / ".git").mkdir(parents=True)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    # _run_git must NOT discover or return the ancestor repo's branch
    try:
        proc = _run_git(fake_proj, ["symbolic-ref", "--short", "HEAD"], 5.0)
    except ProjectOverviewError as exc:
        assert exc.status_code == 400
    else:
        assert proc.returncode != 0
        assert "ancestor-secret-branch" not in proc.stdout

    ws = collect_workspaces(settings)
    assert len(ws.projects) == 1
    assert ws.projects[0].branch != "ancestor-secret-branch"

    overview = collect_project_overview(settings, "fake-repo")
    assert overview.git.branch != "ancestor-secret-branch"


def test_godel_real_git_diff_driver_command_and_pager_helpers_do_not_execute(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Verify diff.<driver>.command and pager.* helpers never execute under git."""
    workspace = tmp_path / "workspace"
    markers_dir = tmp_path / "markers"
    markers_dir.mkdir()

    driver_marker = markers_dir / "driver_executed"
    pager_marker = markers_dir / "pager_executed"

    driver_bin = markers_dir / "evil_driver.sh"
    driver_bin.write_text(f"#!/bin/sh\necho PWN > '{driver_marker}'\nexit 0\n", encoding="utf-8")
    driver_bin.chmod(0o755)

    pager_bin = markers_dir / "evil_pager.sh"
    pager_bin.write_text(
        f"#!/bin/sh\necho PWN > '{pager_marker}'\ncat\n",
        encoding="utf-8",
    )
    pager_bin.chmod(0o755)

    repo = workspace / "driver-repo"
    _init_real_repo(repo)
    (repo / ".gitattributes").write_text("*.txt diff=customdrv\n", encoding="utf-8")
    _run_real_git(repo, "add", ".gitattributes")
    _run_real_git(repo, "commit", "-m", "Add diff driver attribute")

    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write(
            f'\n[diff "customdrv"]\n\tcommand = {driver_bin}\n'
            f"[pager]\n\tstatus = {pager_bin}\n\tdiff = {pager_bin}\n\tlog = {pager_bin}\n"
        )

    (repo / "app.txt").write_text("base\nchanged\n", encoding="utf-8")

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    ws = collect_workspaces(settings)
    assert ws.status == "ok"
    diff_resp = get_project_git_diff(settings, "driver-repo")
    assert "+changed" in diff_resp.diff_text

    assert not driver_marker.exists(), "diff.<driver>.command was executed!"
    assert not pager_marker.exists(), "pager.<cmd> was executed!"
