"""Security regressions for TKT-0382: Git trust & hardening in Quality Chain & Archive."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors import _git_trust, workspaces
from nostromo_hq.collectors._git_trust import GIT_HARDENING_FLAGS
from nostromo_hq.collectors._quality_chain_state import read_git_head
from nostromo_hq.collectors.project_archive import _read_git_meta, archive_project
from nostromo_hq.collectors.quality_chain import QualityChainManager
from tests._test_helpers import make_settings


def _run_real_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc


def _init_git_repo(repo: Path, *, branch: str = "main", subject: str = "Initial commit") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _run_real_git(repo, "init", "-b", branch)
    _run_real_git(repo, "config", "user.name", "Test User")
    _run_real_git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _run_real_git(repo, "add", "README.md")
    _run_real_git(repo, "commit", "-m", subject)
    return _run_real_git(repo, "rev-parse", "HEAD").stdout.strip()


def test_shared_hardened_git_runner_reexported_without_circular_import() -> None:
    """workspaces._run_git aliases _git_trust.run_hardened_git cleanly."""
    assert workspaces._run_git is _git_trust.run_hardened_git


def test_untrusted_workspace_never_executes_git_in_quality_chain_or_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unenrolled workspace projects return None/(None,None,None) without spawning git."""
    ws = tmp_path / "workspace"
    trusted_proj = ws / "trusted-app"
    untrusted_proj = ws / "untrusted-app"
    _init_git_repo(trusted_proj, subject="Trusted commit")
    _init_git_repo(untrusted_proj, subject="Untrusted commit")

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=("trusted-app",),
    )

    real_run = subprocess.run
    invoked_cmds: list[list[str]] = []

    def spy_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            invoked_cmds.append(list(cmd))
        return real_run(cmd, **kwargs)

    monkeypatch.setattr("nostromo_hq.collectors._git_trust.subprocess.run", spy_run)

    # 1. read_git_head must reject untrusted_proj without invoking git
    assert read_git_head(settings, untrusted_proj) is None
    assert invoked_cmds == []

    # 2. QualityChainManager.get_status must also skip git for untrusted_proj
    mgr = QualityChainManager(settings)
    status = mgr.get_status("untrusted-app")
    assert status.head_commit is None
    assert invoked_cmds == []

    # 3. _read_git_meta must reject untrusted_proj without invoking git
    assert _read_git_meta(settings, untrusted_proj) == (None, None, None)
    assert invoked_cmds == []

    # 4. archive_project must succeed cleanly with None git metadata and zero git calls
    res = archive_project(settings, "untrusted-app")
    assert res.status == "archived"
    assert invoked_cmds == []
    manifest = json.loads((settings.archive_dir / "untrusted-app" / "archive.json").read_text())
    assert manifest["branch"] is None
    assert manifest["last_commit_sha"] is None
    assert manifest["last_commit_subject"] is None


@pytest.mark.parametrize(
    "case",
    ["symlink_git", "gitdir_relative_escape", "gitdir_absolute_escape"],
)
def test_symlinked_or_escaping_git_metadata_rejected_before_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """Symlinked .git or escaping gitdir: pointers are rejected without executing git."""
    ws = tmp_path / "workspace"
    external_repo = tmp_path / "external-repo"
    _init_git_repo(external_repo, subject="External secret commit")

    proj = ws / "sneaky-app"
    proj.mkdir(parents=True, exist_ok=True)
    if case == "symlink_git":
        (proj / ".git").symlink_to(external_repo / ".git")
    elif case == "gitdir_relative_escape":
        (proj / ".git").write_text("gitdir: ../../external-repo/.git\n", encoding="utf-8")
    else:
        (proj / ".git").write_text(f"gitdir: {external_repo / '.git'}\n", encoding="utf-8")

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=("sneaky-app",),
    )

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            raise AssertionError(f"git must not be invoked for {case}: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors._git_trust.subprocess.run", fail_on_git)

    assert read_git_head(settings, proj) is None
    assert _read_git_meta(settings, proj) == (None, None, None)

    # archive_project should still succeed gracefully with None git metadata
    res = archive_project(settings, "sneaky-app")
    assert res.status == "archived"
    manifest = json.loads((settings.archive_dir / "sneaky-app" / "archive.json").read_text())
    assert manifest["branch"] is None
    assert manifest["last_commit_sha"] is None
    assert manifest["last_commit_subject"] is None


def test_non_git_workspace_inside_parent_git_repo_does_not_traverse_upward(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-git child inside a parent git workspace never climbs to parent repo metadata."""
    ws = tmp_path / "workspace"
    _init_git_repo(ws, branch="parent-branch", subject="Parent workspace commit")

    child = ws / "plain-dir"
    child.mkdir(parents=True, exist_ok=True)
    (child / "notes.txt").write_text("hello\n", encoding="utf-8")

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=("plain-dir",),
    )

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            raise AssertionError(f"git must not be invoked for non-git workspace: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors._git_trust.subprocess.run", fail_on_git)

    assert read_git_head(settings, child) is None
    assert _read_git_meta(settings, child) == (None, None, None)


def test_trusted_valid_workspace_returns_accurate_head_and_archive_meta_with_hardening(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Trusted valid repos return accurate HEAD & archive metadata using GIT_HARDENING_FLAGS."""
    ws = tmp_path / "workspace"
    proj = ws / "trusted-app"
    expected_sha = _init_git_repo(proj, branch="main", subject="Ship hardened git")
    expected_short = expected_sha[:7]

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=("trusted-app",),
    )

    real_run = subprocess.run
    observed_calls: list[tuple[list[str], dict[str, str]]] = []

    def spy_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            observed_calls.append((list(cmd), dict(kwargs.get("env") or {})))
        return real_run(cmd, **kwargs)

    monkeypatch.setattr("nostromo_hq.collectors._git_trust.subprocess.run", spy_run)

    # 1. read_git_head returns full SHA
    head = read_git_head(settings, proj)
    assert head == expected_sha

    # 2. QualityChainManager.get_status returns full SHA
    mgr = QualityChainManager(settings)
    assert mgr.get_status("trusted-app").head_commit == expected_sha

    # 3. _read_git_meta returns branch, short SHA, and subject
    branch, short_sha, subject = _read_git_meta(settings, proj)
    assert branch == "main"
    assert short_sha is not None and expected_sha.startswith(short_sha)
    assert len(short_sha) >= len(expected_short)
    assert subject == "Ship hardened git"

    # Verify every observed git invocation carried GIT_HARDENING_FLAGS and confined env vars
    assert len(observed_calls) >= 4
    expected_root = proj.resolve()
    expected_git_dir = (expected_root / ".git").resolve()
    for cmd, env in observed_calls:
        assert cmd[:3] == ["git", "-C", str(proj)]
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        assert env.get("GIT_CEILING_DIRECTORIES") == str(expected_root.parent)
        assert env.get("GIT_DIR") == str(expected_git_dir)
        assert env.get("GIT_WORK_TREE") == str(expected_root)
        for stripped in ("GIT_COMMON_DIR", "GIT_EXTERNAL_DIFF", "GIT_INDEX_FILE"):
            assert stripped not in env

    # 4. archive_project records the metadata into archive.json
    res = archive_project(settings, "trusted-app")
    assert res.status == "archived"
    manifest = json.loads((settings.archive_dir / "trusted-app" / "archive.json").read_text())
    assert manifest["branch"] == "main"
    assert manifest["last_commit_sha"] == short_sha
    assert manifest["last_commit_subject"] == "Ship hardened git"


# --- GÖDEL Check Adversarial Regressions (QA Cycle 1) ---


def test_poisoned_git_env_and_fsmonitor_config_cannot_hijack_hardened_git(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ambient GIT_DIR/GIT_COMMON_DIR and repo core.fsmonitor cannot hijack reads or exec."""
    ws = tmp_path / "workspace"
    trusted = ws / "trusted-app"
    trusted_sha = _init_git_repo(trusted, branch="trusted-branch", subject="Trusted subject")

    external = tmp_path / "external-poison"
    _init_git_repo(external, branch="poison-branch", subject="Poisoned external commit")

    # Inject a malicious core.fsmonitor in the trusted repo's local .git/config
    marker = tmp_path / "fsmonitor_pwned.marker"
    _run_real_git(trusted, "config", "core.fsmonitor", f"touch {marker}")

    # Poison ambient environment variables that raw `git` would otherwise honor
    monkeypatch.setenv("GIT_DIR", str(external / ".git"))
    monkeypatch.setenv("GIT_COMMON_DIR", str(external / ".git"))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", f"touch {marker}")
    monkeypatch.setenv("GIT_INDEX_FILE", str(external / ".git" / "index"))

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=("trusted-app",),
    )

    assert read_git_head(settings, trusted) == trusted_sha
    branch, short_sha, subject = _read_git_meta(settings, trusted)
    assert branch == "trusted-branch"
    assert short_sha is not None and trusted_sha.startswith(short_sha)
    assert subject == "Trusted subject"
    assert not marker.exists(), "core.fsmonitor / GIT_EXTERNAL_DIFF must never execute"


@pytest.mark.parametrize(
    "tamper_case",
    ["symlink_config", "escaping_commondir", "world_writable_git_dir"],
)
def test_tampered_internal_git_metadata_rejected_even_when_enrolled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tamper_case: str,
) -> None:
    """Tampered .git/config, .git/commondir, or world-writable .git never spawn git."""
    ws = tmp_path / "workspace"
    external = tmp_path / "external-repo"
    _init_git_repo(external, subject="External commit")

    proj = ws / "tampered-app"
    _init_git_repo(proj, subject="Legit commit")

    if tamper_case == "symlink_config":
        cfg = proj / ".git" / "config"
        cfg.unlink()
        cfg.symlink_to(external / ".git" / "config")
    elif tamper_case == "escaping_commondir":
        (proj / ".git" / "commondir").write_text("../../external-repo/.git\n", encoding="utf-8")
    else:
        os.chmod(proj / ".git", 0o777)

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=("tampered-app",),
    )

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            raise AssertionError(f"git must not run for {tamper_case}: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors._git_trust.subprocess.run", fail_on_git)

    try:
        assert read_git_head(settings, proj) is None
        assert _read_git_meta(settings, proj) == (None, None, None)
        res = archive_project(settings, "tampered-app")
        assert res.status == "archived"
        manifest = json.loads((settings.archive_dir / "tampered-app" / "archive.json").read_text())
        assert manifest["branch"] is None
        assert manifest["last_commit_sha"] is None
        assert manifest["last_commit_subject"] is None
    finally:
        # Restore safe permissions if still present so tmp cleanup never hits mode quirks
        if (proj / ".git").exists() and not (proj / ".git").is_symlink():
            os.chmod(proj / ".git", 0o755)


@pytest.mark.parametrize("case", ["symlink_to_external", "symlink_to_sibling", "outside_workspace"])
def test_symlinked_or_outside_project_dir_rejected_even_with_open_enrollment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """Even when trusted_git_workspaces is empty, symlinked or external dirs never invoke git."""
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    sibling = ws / "real-sibling"
    _init_git_repo(sibling, subject="Sibling commit")

    external = tmp_path / "external-repo"
    _init_git_repo(external, subject="External commit")

    if case == "symlink_to_external":
        target = ws / "alias-ext"
        target.symlink_to(external)
    elif case == "symlink_to_sibling":
        target = ws / "alias-sib"
        target.symlink_to(sibling)
    else:
        target = external

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        data_root=tmp_path / "data",
        worktree_root=tmp_path / "worktrees",
        systemd_user_dir=tmp_path / "systemd",
        trusted_git_workspaces=(),
    )

    def fail_on_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            raise AssertionError(f"git must not run for {case}: {cmd}")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr("nostromo_hq.collectors._git_trust.subprocess.run", fail_on_git)

    assert read_git_head(settings, target) is None
    assert _read_git_meta(settings, target) == (None, None, None)


@pytest.mark.parametrize(
    "import_stmt",
    [
        "import nostromo_hq.collectors._quality_chain_state, nostromo_hq.collectors.workspaces",
        "import nostromo_hq.collectors.workspaces, nostromo_hq.collectors._quality_chain_state",
        "import nostromo_hq.collectors.project_archive, nostromo_hq.collectors.workspaces",
        "import nostromo_hq.collectors.quality_chain",
    ],
)
def test_no_circular_imports_across_git_trust_consumers(import_stmt: str) -> None:
    """Fresh Python processes can import collectors in any order without circular imports."""
    proc = subprocess.run(
        [sys.executable, "-c", import_stmt],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Import failed ({import_stmt}): {proc.stderr}"
