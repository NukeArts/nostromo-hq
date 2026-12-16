"""Security regression tests for TKT-0371: workspace Git trust and .git hardening."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._git_trust import (
    GIT_DIFF_HARDENING_FLAGS,
    GIT_HARDENING_FLAGS,
    is_trusted_git_workspace,
    validate_git_dir,
)
from nostromo_hq.collectors.workspaces import (
    ProjectOverviewError,
    _run_git,
    collect_project_overview,
    collect_workspaces,
    get_project_git_diff,
    run_project_git_action,
)
from nostromo_hq.config import DashboardSettings, parse_trusted_git_workspaces


def _git_env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_AUTHOR_NAME": "Security Test",
        "GIT_AUTHOR_EMAIL": "sec@example.com",
        "GIT_COMMITTER_NAME": "Security Test",
        "GIT_COMMITTER_EMAIL": "sec@example.com",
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


def _init_real_repo(repo: Path, *, commit: bool = True) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _run_real_git(repo, "init", "-b", "main")
    (repo / "app.txt").write_text("line1\n", encoding="utf-8")
    if commit:
        _run_real_git(repo, "add", "app.txt")
        _run_real_git(repo, "commit", "-m", "Initial commit")


def _write_marker_script(script_path: Path, marker_path: Path) -> None:
    script_path.write_text(
        f"#!/bin/sh\necho PWNED > '{marker_path}'\nexit 0\n",
        encoding="utf-8",
    )
    script_path.chmod(0o755)


def test_run_git_prepends_hardening_flags_and_diff_disables_ext_diff_and_textconv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    repo = workspace / "demo"
    (repo / ".git").mkdir(parents=True)

    recorded: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded.append(cmd)
        assert kwargs.get("shell", False) is False
        assert cmd[:3] == ["git", "-C", str(repo.resolve())]
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["rev-parse", "--abbrev-ref"]:
            return subprocess.CompletedProcess(cmd, 0, "main\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, " M app.txt\n", "")
        if subcmd == ["diff", *GIT_DIFF_HARDENING_FLAGS, "HEAD"]:
            # Force fallback to unstaged `git diff` so both diff invocations are verified
            return subprocess.CompletedProcess(cmd, 128, "", "bad revision 'HEAD'")
        if subcmd == ["diff", *GIT_DIFF_HARDENING_FLAGS]:
            return subprocess.CompletedProcess(cmd, 0, "+hello\n", "")
        raise AssertionError(f"Unexpected git command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    resp = get_project_git_diff(settings, "demo")
    assert resp.branch == "main"
    assert resp.dirty_count == 1
    assert "+hello" in resp.diff_text

    assert GIT_HARDENING_FLAGS == (
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.pager=cat",
        "-c",
        "diff.external=",
    )
    assert GIT_DIFF_HARDENING_FLAGS == ("--no-ext-diff", "--no-textconv")
    subcmds = [cmd[3 + len(GIT_HARDENING_FLAGS) :] for cmd in recorded]
    assert ["diff", "--no-ext-diff", "--no-textconv", "HEAD"] in subcmds
    assert ["diff", "--no-ext-diff", "--no-textconv"] in subcmds


@pytest.mark.parametrize("mode", ["outside", "inside", "dangling"])
def test_symlinked_git_blocked_before_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside_git = tmp_path / "outside-git"
    outside_git.mkdir()

    proj = workspace / "evil-link"
    proj.mkdir()
    (proj / ".agent-board").mkdir()
    (proj / ".agent-board" / "SPEC.md").write_text("# spec", encoding="utf-8")

    if mode == "outside":
        (proj / ".git").symlink_to(outside_git, target_is_directory=True)
    elif mode == "inside":
        internal = proj / "real-git"
        internal.mkdir()
        (proj / ".git").symlink_to(internal, target_is_directory=True)
    else:
        (proj / ".git").symlink_to(tmp_path / "does-not-exist", target_is_directory=True)

    git_calls: list[list[str]] = []

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd and cmd[0] == "git":
            git_calls.append(cmd)
            raise AssertionError(f"subprocess.run must not invoke git for symlinked .git: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fail_on_git)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    with pytest.raises(ProjectOverviewError) as run_exc:
        _run_git(proj, ["status", "--porcelain"], 2.0)
    assert run_exc.value.status_code == 400

    with pytest.raises(ProjectOverviewError) as diff_exc:
        get_project_git_diff(settings, "evil-link")
    assert diff_exc.value.status_code == 400

    for action in ("stash", "discard"):
        with pytest.raises(ProjectOverviewError) as act_exc:
            run_project_git_action(settings, "evil-link", action)
        assert act_exc.value.status_code == 400

    ws = collect_workspaces(settings)
    assert ws.status == "degraded"
    assert ws.error is not None
    assert "symlinked .git" in ws.error
    assert len(ws.projects) == 1
    assert ws.projects[0].is_git_repo is False
    assert ws.projects[0].branch is None
    assert ws.projects[0].dirty is False
    assert ws.projects[0].dirty_files == []
    assert ws.projects[0].agent_board_files == ["SPEC.md"]

    overview = collect_project_overview(settings, "evil-link")
    assert overview.git.is_git_repo is False
    assert overview.git.branch is None
    assert git_calls == []


@pytest.mark.parametrize(
    "case",
    [
        "absolute_outside",
        "relative_traversal",
        "dip_out_and_back",
        "real_external_worktree",
        "chained_symlinks",
        "symlink_dotdot_bounce",
        "self_root",
        "non_dir_target",
        "malformed_no_prefix",
        "empty_target",
        "multiline",
        "oversized",
    ],
)
def test_gitdir_pointer_escapes_and_chained_symlinks_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside-repo"
    (outside / ".git").mkdir(parents=True)

    proj = workspace / "pointer-proj"

    if case == "real_external_worktree":
        origin = tmp_path / "wt-origin"
        _init_real_repo(origin)
        _run_real_git(origin, "worktree", "add", "-b", "feat/ext", str(proj))
        assert (proj / ".git").is_file()
    else:
        proj.mkdir()
        if case == "absolute_outside":
            (proj / ".git").write_text(f"gitdir: {outside / '.git'}\n", encoding="utf-8")
        elif case == "relative_traversal":
            (proj / ".git").write_text("gitdir: ../../outside-repo/.git\n", encoding="utf-8")
        elif case == "dip_out_and_back":
            (proj / ".git-real").mkdir()
            (proj / ".git").write_text("gitdir: ../pointer-proj/.git-real\n", encoding="utf-8")
        elif case == "chained_symlinks":
            real_target = proj / ".git-real"
            real_target.mkdir()
            (proj / "link_b").symlink_to(real_target, target_is_directory=True)
            (proj / "link_a").symlink_to(proj / "link_b", target_is_directory=True)
            (proj / ".git").write_text("gitdir: link_a\n", encoding="utf-8")
        elif case == "symlink_dotdot_bounce":
            (proj / ".git-real").mkdir()
            (proj / "sub").mkdir()
            (proj / "sub" / "hop").symlink_to(outside, target_is_directory=True)
            (proj / ".git").write_text("gitdir: sub/hop/../outside-repo/.git\n", encoding="utf-8")
        elif case == "self_root":
            (proj / ".git").write_text("gitdir: .\n", encoding="utf-8")
        elif case == "non_dir_target":
            (proj / "plain-file").write_text("not a dir", encoding="utf-8")
            (proj / ".git").write_text("gitdir: plain-file\n", encoding="utf-8")
        elif case == "malformed_no_prefix":
            (proj / ".git-real").mkdir()
            (proj / ".git").write_text(".git-real\n", encoding="utf-8")
        elif case == "empty_target":
            (proj / ".git").write_text("gitdir:   \n", encoding="utf-8")
        elif case == "multiline":
            (proj / ".git-real").mkdir()
            (proj / ".git").write_text("gitdir: .git-real\nextra: line\n", encoding="utf-8")
        elif case == "oversized":
            (proj / ".git").write_text("gitdir: " + ("a" * 5000) + "\n", encoding="utf-8")

    git_calls: list[list[str]] = []

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd and cmd[0] == "git":
            git_calls.append(cmd)
            raise AssertionError(f"subprocess.run must not invoke git for case={case}: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fail_on_git)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    with pytest.raises(ProjectOverviewError) as run_exc:
        _run_git(proj, ["status", "--porcelain"], 2.0)
    assert run_exc.value.status_code == 400

    with pytest.raises(ProjectOverviewError) as diff_exc:
        get_project_git_diff(settings, "pointer-proj")
    assert diff_exc.value.status_code == 400

    with pytest.raises(ProjectOverviewError) as act_exc:
        run_project_git_action(settings, "pointer-proj", "stash")
    assert act_exc.value.status_code == 400

    ws = collect_workspaces(settings)
    assert ws.status == "degraded"
    assert ws.projects[0].is_git_repo is False

    overview = collect_project_overview(settings, "pointer-proj")
    assert overview.git.is_git_repo is False
    assert git_calls == []


def test_in_project_gitdir_pointer_works_with_real_git(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj = workspace / "confined-pointer"
    proj.mkdir(parents=True)
    _run_real_git(
        proj,
        "init",
        "-b",
        "main",
        f"--separate-git-dir={proj / '.git-store'}",
    )
    (proj / ".gitignore").write_text(".git-store/\n", encoding="utf-8")
    (proj / "app.txt").write_text("v1\n", encoding="utf-8")
    _run_real_git(proj, "add", ".gitignore", "app.txt")
    _run_real_git(proj, "commit", "-m", "Init confined pointer")

    # Also switch pointer to relative in-project path and verify it still works
    (proj / ".git").write_text("gitdir: .git-store\n", encoding="utf-8")
    (proj / "app.txt").write_text("v2\n", encoding="utf-8")

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    ws = collect_workspaces(settings)
    assert ws.status == "ok"
    assert ws.projects[0].is_git_repo is True
    assert ws.projects[0].branch == "main"
    assert ws.projects[0].dirty is True

    overview = collect_project_overview(settings, "confined-pointer")
    assert overview.git.is_git_repo is True
    assert overview.git.branch == "main"

    diff = get_project_git_diff(settings, "confined-pointer")
    assert "+v2" in diff.diff_text


@pytest.mark.parametrize(
    "case",
    [
        "symlink_config_outside",
        "symlink_config_dangling",
        "symlink_config_worktree",
        "commondir_outside",
        "commondir_symlink",
        "commondir_symlinked_config",
    ],
)
def test_symlinked_git_config_and_commondir_escapes_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    workspace = tmp_path / "workspace"
    proj = workspace / "cfg-proj"
    git_dir = proj / ".git"
    git_dir.mkdir(parents=True)

    outside_cfg = tmp_path / "evil-config"
    outside_cfg.write_text("[core]\n\tfsmonitor = /bin/true\n", encoding="utf-8")
    outside_common = tmp_path / "outside-common"
    outside_common.mkdir()

    if case == "symlink_config_outside":
        (git_dir / "config").symlink_to(outside_cfg)
    elif case == "symlink_config_dangling":
        (git_dir / "config").symlink_to(tmp_path / "missing-config")
    elif case == "symlink_config_worktree":
        (git_dir / "config").write_text("[core]\n", encoding="utf-8")
        (git_dir / "config.worktree").symlink_to(outside_cfg)
    elif case == "commondir_outside":
        (git_dir / "commondir").write_text(f"../../../{outside_common.name}\n", encoding="utf-8")
    elif case == "commondir_symlink":
        (git_dir / "commondir").symlink_to(outside_cfg)
    elif case == "commondir_symlinked_config":
        common_in_proj = proj / ".git-common"
        common_in_proj.mkdir()
        (common_in_proj / "config").symlink_to(outside_cfg)
        (git_dir / "commondir").write_text("../.git-common\n", encoding="utf-8")

    git_calls: list[list[str]] = []

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd and cmd[0] == "git":
            git_calls.append(cmd)
            raise AssertionError(f"subprocess.run must not invoke git for case={case}: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fail_on_git)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    with pytest.raises(ProjectOverviewError) as exc_info:
        _run_git(proj, ["status", "--porcelain"], 2.0)
    assert exc_info.value.status_code == 400

    with pytest.raises(ProjectOverviewError) as diff_exc:
        get_project_git_diff(settings, "cfg-proj")
    assert diff_exc.value.status_code == 400

    ws = collect_workspaces(settings)
    assert ws.status == "degraded"
    assert ws.projects[0].is_git_repo is False
    assert git_calls == []


def test_non_operator_owned_git_metadata_blocked_before_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    proj = workspace / "foreign-repo"
    (proj / ".git").mkdir(parents=True)
    (proj / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    git_calls: list[list[str]] = []

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd and cmd[0] == "git":
            git_calls.append(cmd)
            raise AssertionError(
                f"subprocess.run must not invoke git for foreign-owned .git: {cmd}"
            )
        return subprocess.CompletedProcess(cmd, 1, "", "")

    other_uid = os.geteuid() + 1
    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fail_on_git)
    monkeypatch.setattr(
        "nostromo_hq.collectors._git_trust.os.geteuid",
        lambda: other_uid,
    )

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    with pytest.raises(ProjectOverviewError) as exc_info:
        validate_git_dir(proj)
    assert exc_info.value.status_code == 400
    assert "not owned by current user" in exc_info.value.detail

    with pytest.raises(ProjectOverviewError) as diff_exc:
        get_project_git_diff(settings, "foreign-repo")
    assert diff_exc.value.status_code == 400

    ws = collect_workspaces(settings)
    assert ws.status == "degraded"
    assert ws.projects[0].is_git_repo is False

    overview = collect_project_overview(settings, "foreign-repo")
    assert overview.git.is_git_repo is False
    assert git_calls == []


@pytest.mark.parametrize("target", ["git_dir", "git_config", "pointer_file", "pointer_parent"])
def test_world_writable_git_metadata_blocked_before_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    workspace = tmp_path / "workspace"
    proj = workspace / "ww-repo"
    proj.mkdir(parents=True)

    path_to_chmod: Path
    restore_mode: int
    if target == "git_dir":
        path_to_chmod = proj / ".git"
        path_to_chmod.mkdir()
        restore_mode = 0o700
        path_to_chmod.chmod(0o777)
    elif target == "git_config":
        (proj / ".git").mkdir()
        path_to_chmod = proj / ".git" / "config"
        path_to_chmod.write_text("[core]\n", encoding="utf-8")
        restore_mode = 0o600
        path_to_chmod.chmod(0o666)
    elif target == "pointer_file":
        (proj / ".git-store").mkdir()
        path_to_chmod = proj / ".git"
        path_to_chmod.write_text("gitdir: .git-store\n", encoding="utf-8")
        restore_mode = 0o600
        path_to_chmod.chmod(0o666)
    else:
        nested_parent = proj / "meta"
        (nested_parent / "gitdir").mkdir(parents=True)
        (proj / ".git").write_text("gitdir: meta/gitdir\n", encoding="utf-8")
        path_to_chmod = nested_parent
        restore_mode = 0o700
        path_to_chmod.chmod(0o777)

    # Confirm the OS actually applied the world-writable bit (ignore umask effects)
    assert bool(os.lstat(path_to_chmod).st_mode & stat.S_IWOTH)

    calls: list[list[str]] = []

    def fail_if_called(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        raise AssertionError(f"subprocess.run must not be called for world-writable {target}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fail_if_called)

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    try:
        with pytest.raises(ProjectOverviewError) as exc_info:
            _run_git(proj, ["status", "--porcelain"], 2.0)
        assert exc_info.value.status_code == 400
        assert "world-writable" in exc_info.value.detail

        with pytest.raises(ProjectOverviewError) as act_exc:
            run_project_git_action(settings, "ww-repo", "discard")
        assert act_exc.value.status_code == 400

        ws = collect_workspaces(settings)
        assert ws.status == "degraded"
        assert ws.projects[0].is_git_repo is False
        assert calls == []
    finally:
        path_to_chmod.chmod(restore_mode)


def test_real_git_malicious_config_helpers_do_not_execute(tmp_path: Path) -> None:
    """Real git execution proof: core.fsmonitor, diff.external, and textconv never run."""
    workspace = tmp_path / "workspace"
    markers_dir = tmp_path / "markers"
    markers_dir.mkdir()

    fsmonitor_marker = markers_dir / "fsmonitor_executed"
    extdiff_marker = markers_dir / "extdiff_executed"
    textconv_marker = markers_dir / "textconv_executed"

    fsmonitor_bin = markers_dir / "evil_fsmonitor.sh"
    extdiff_bin = markers_dir / "evil_extdiff.sh"
    textconv_bin = markers_dir / "evil_textconv.sh"
    _write_marker_script(fsmonitor_bin, fsmonitor_marker)
    _write_marker_script(extdiff_bin, extdiff_marker)
    _write_marker_script(textconv_bin, textconv_marker)

    # Repo 1: normal repo with committed HEAD + dirty change + .gitattributes textconv
    repo = workspace / "crafted-repo"
    _init_real_repo(repo, commit=True)
    (repo / ".gitattributes").write_text("*.txt diff=evil\n", encoding="utf-8")
    _run_real_git(repo, "add", ".gitattributes")
    _run_real_git(repo, "commit", "-m", "Add gitattributes")

    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write(
            f"\n[core]\n\tfsmonitor = {fsmonitor_bin}\n"
            f"[diff]\n\texternal = {extdiff_bin}\n"
            f'[diff "evil"]\n\ttextconv = {textconv_bin}\n'
        )

    (repo / "app.txt").write_text("line1\nline2-dirty\n", encoding="utf-8")

    # Repo 2: unborn HEAD repo so get_project_git_diff exercises fallback `git diff`
    unborn = workspace / "crafted-unborn"
    _init_real_repo(unborn, commit=False)
    _run_real_git(unborn, "add", "app.txt")
    with (unborn / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write(f"\n[core]\n\tfsmonitor = {fsmonitor_bin}\n[diff]\n\texternal = {extdiff_bin}\n")
    (unborn / "app.txt").write_text("unborn-modified\n", encoding="utf-8")

    settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)

    ws = collect_workspaces(settings)
    assert ws.status == "ok"
    by_name = {p.name: p for p in ws.projects}
    assert by_name["crafted-repo"].is_git_repo is True
    assert by_name["crafted-repo"].dirty is True
    assert by_name["crafted-unborn"].is_git_repo is True

    overview = collect_project_overview(settings, "crafted-repo")
    assert overview.git.is_git_repo is True
    assert overview.git.dirty is True

    diff_resp = get_project_git_diff(settings, "crafted-repo")
    assert "+line2-dirty" in diff_resp.diff_text

    unborn_diff = get_project_git_diff(settings, "crafted-unborn")
    assert "+unborn-modified" in unborn_diff.diff_text

    stash_resp = run_project_git_action(settings, "crafted-repo", "stash")
    assert stash_resp.ok is True
    assert stash_resp.dirty_count == 0

    assert not fsmonitor_marker.exists(), "core.fsmonitor was executed!"
    assert not extdiff_marker.exists(), "diff.external was executed!"
    assert not textconv_marker.exists(), "diff.*.textconv was executed!"


def test_trusted_git_workspaces_env_parsing_and_case_whitespace_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES", raising=False)
    assert DashboardSettings.from_env().trusted_git_workspaces == ()

    monkeypatch.setenv("NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES", "   , ,  ")
    assert DashboardSettings.from_env().trusted_git_workspaces == ()

    monkeypatch.setenv(
        "NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES",
        " alpha , Beta-App , alpha , , gamma-1 ",
    )
    parsed = DashboardSettings.from_env().trusted_git_workspaces
    assert parsed == ("alpha", "Beta-App", "gamma-1")

    assert parse_trusted_git_workspaces(None) == ()
    assert parse_trusted_git_workspaces("") == ()
    assert parse_trusted_git_workspaces("App, app") == ("App", "app")

    direct = DashboardSettings(trusted_git_workspaces=("  proj-a  ", "", "proj-a", "Proj-B"))
    assert direct.trusted_git_workspaces == ("proj-a", "Proj-B")


def test_trusted_git_workspaces_enforcement_collectors_and_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    enrolled = workspace / "trusted-app"
    _init_real_repo(enrolled)
    (enrolled / "app.txt").write_text("enrolled-edit\n", encoding="utf-8")

    # Different case must NOT bypass exact Linux directory enrollment
    wrong_case = workspace / "TRUSTED-APP"
    _init_real_repo(wrong_case)
    (wrong_case / ".agent-board").mkdir()
    (wrong_case / ".agent-board" / "SPEC.md").write_text("# spec", encoding="utf-8")

    unenrolled = workspace / "untrusted-app"
    _init_real_repo(unenrolled)
    (unenrolled / ".agent-board").mkdir()
    (unenrolled / ".agent-board" / "SPEC.md").write_text("# spec", encoding="utf-8")

    # Symlink alias inside workspace named after an enrolled entry pointing to untrusted-app
    (workspace / "enrolled-alias").symlink_to(unenrolled, target_is_directory=True)

    # Also create a repo with symlinked .git enrolled to test HTTP 400 vs 403
    bad_git = workspace / "bad-git-enrolled"
    bad_git.mkdir()
    (bad_git / ".git").symlink_to(tmp_path / "outside", target_is_directory=True)

    real_subprocess_run = subprocess.run
    git_repos_called: list[str] = []

    def spy_subprocess_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd and cmd[0] == "git" and len(cmd) >= 3 and cmd[1] == "-C":
            git_repos_called.append(Path(cmd[2]).name)
        return real_subprocess_run(cmd, **kwargs)

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", spy_subprocess_run)

    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        trusted_git_workspaces=("trusted-app", "enrolled-alias", "bad-git-enrolled"),
        allow_insecure_bind=True,
    )

    ws = collect_workspaces(settings)
    # bad-git-enrolled produces a degraded warning; enrolled & unenrolled behave as expected
    by_name = {p.name: p for p in ws.projects}
    assert by_name["trusted-app"].is_git_repo is True
    assert by_name["trusted-app"].branch == "main"
    assert by_name["trusted-app"].dirty is True

    for skipped in ("TRUSTED-APP", "untrusted-app"):
        proj = by_name[skipped]
        assert proj.is_git_repo is False
        assert proj.branch is None
        assert proj.dirty is False
        assert proj.dirty_files_count == 0
        assert proj.dirty_files == []
        assert proj.last_commit is None
        assert proj.agent_board_files == ["SPEC.md"]

    # Clean enrollment subset without bad-git-enrolled returns status="ok"
    clean_settings = settings.model_copy(update={"trusted_git_workspaces": ("trusted-app",)})
    ws_clean = collect_workspaces(clean_settings)
    assert ws_clean.status == "ok"

    # collect_project_overview enforces enrollment (including symlink alias resolution)
    assert collect_project_overview(settings, "trusted-app").git.is_git_repo is True
    assert collect_project_overview(settings, "TRUSTED-APP").git.is_git_repo is False
    assert collect_project_overview(settings, "untrusted-app").git.is_git_repo is False
    assert collect_project_overview(settings, "enrolled-alias").git.is_git_repo is False

    # Direct collector functions return 403 for unenrolled, wrong-case, and alias-to-untrusted
    for blocked in ("TRUSTED-APP", "untrusted-app", "enrolled-alias"):
        with pytest.raises(ProjectOverviewError) as diff_exc:
            get_project_git_diff(settings, blocked)
        assert diff_exc.value.status_code == 403
        for action in ("stash", "discard"):
            with pytest.raises(ProjectOverviewError) as act_exc:
                run_project_git_action(settings, blocked, action)
            assert act_exc.value.status_code == 403

    # HTTP routes surface 403 for unenrolled, 400 for untrusted .git, 200 for enrolled
    client = TestClient(create_app(settings))
    assert client.get("/api/projects/trusted-app/git/diff").status_code == 200
    assert client.get("/api/projects/untrusted-app/git/diff").status_code == 403
    assert client.get("/api/projects/TRUSTED-APP/git/diff").status_code == 403
    assert client.get("/api/projects/enrolled-alias/git/diff").status_code == 403
    assert client.post("/api/projects/untrusted-app/git/stash").status_code == 403
    assert client.post("/api/projects/untrusted-app/git/discard").status_code == 403
    assert client.get("/api/projects/bad-git-enrolled/git/diff").status_code == 400
    assert client.post("/api/projects/bad-git-enrolled/git/stash").status_code == 400

    # Git subprocess must ONLY ever have executed for trusted-app
    assert git_repos_called
    assert set(git_repos_called) == {"trusted-app"}


@pytest.mark.parametrize(
    ("target_file", "content"),
    [
        (".git", "gitdir: .git-store \n"),
        (".git", "gitdir:  .git-store\n"),
        (".git", "gitdir:\t.git-store\n"),
        (".git", " gitdir: .git-store\n"),
        (".git", "gitdir: .git-store\n\n"),
        (".git", "gitdir: .git-store\r"),
        (".git/commondir", "../.git-common \n"),
        (".git/commondir", " ../.git-common\n"),
        (".git/commondir", "../.git-common\n\n"),
    ],
)
def test_pointer_and_commondir_whitespace_ambiguities_rejected(
    tmp_path: Path,
    target_file: str,
    content: str,
) -> None:
    proj = tmp_path / "ws" / "proj"
    if target_file == ".git":
        (proj / ".git-store").mkdir(parents=True)
        (proj / ".git").write_bytes(content.encode("utf-8"))
    else:
        (proj / ".git").mkdir(parents=True)
        (proj / ".git-common").mkdir()
        (proj / ".git" / "commondir").write_bytes(content.encode("utf-8"))

    with pytest.raises(ProjectOverviewError) as exc_info:
        validate_git_dir(proj)
    assert exc_info.value.status_code == 400


def test_gitdir_pointer_crlf_line_ending_remains_valid(tmp_path: Path) -> None:
    proj = tmp_path / "ws" / "crlf-proj"
    (proj / ".git-store").mkdir(parents=True)
    (proj / ".git").write_bytes(b"gitdir: .git-store\r\n")
    assert validate_git_dir(proj) == (proj / ".git-store").resolve()


def test_unenrolled_alias_and_nested_dir_trust_checks(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    enrolled, nested = workspace / "trusted-app", workspace / "untrusted-drop" / "trusted-app"
    _init_real_repo(enrolled)
    _init_real_repo(nested)
    (workspace / "unenrolled-alias").symlink_to(enrolled, target_is_directory=True)
    (workspace / "nested-alias").symlink_to(nested, target_is_directory=True)

    settings = DashboardSettings(
        workspace_dir=workspace,
        trusted_git_workspaces=("trusted-app",),
        allow_insecure_bind=True,
    )
    assert is_trusted_git_workspace(settings, "trusted-app", project_dir=enrolled) is True
    assert is_trusted_git_workspace(settings, "trusted-app", project_dir=nested) is False
    assert (
        is_trusted_git_workspace(
            settings, "trusted-app", project_dir=enrolled, requested_name="unenrolled-alias"
        )
        is False
    )
    assert collect_project_overview(settings, "unenrolled-alias").git.is_git_repo is False
    with pytest.raises(ProjectOverviewError) as exc_alias:
        get_project_git_diff(settings, "unenrolled-alias")
    assert exc_alias.value.status_code == 403

    open_settings = DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    with pytest.raises(ProjectOverviewError) as exc_nested:
        collect_project_overview(open_settings, "nested-alias")
    assert exc_nested.value.status_code == 404


def test_run_git_pins_worktree_and_blocks_parent_workspace_repo_climb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    _init_real_repo(workspace)
    fake_proj = workspace / "empty-dotgit"
    (fake_proj / ".git").mkdir(parents=True)

    proc = _run_git(fake_proj, ["symbolic-ref", "--short", "HEAD"], 5.0)
    assert proc.returncode != 0 and proc.stdout.strip() == ""

    outside = tmp_path / "outside-secret"
    outside.mkdir()
    (outside / "top-secret.txt").write_text("SECRET\n", encoding="utf-8")
    repo = workspace / "worktree-escape"
    _init_real_repo(repo)
    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write(f"\n[core]\n\tworktree = {outside}\n")

    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "/bin/false")
    status = _run_git(repo, ["status", "--porcelain"], 5.0)
    assert status.returncode == 0 and "top-secret.txt" not in status.stdout
