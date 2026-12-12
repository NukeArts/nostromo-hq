"""Collector 2: Workspace project overview scanner."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import DirtyFileEntry, LastCommit, WorkspaceProject, WorkspacesPayload

logger = logging.getLogger(__name__)

MAX_DIRTY_FILES = 50


def _run_git(
    repo_dir: Path,
    args: list[str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    """Run a read-only git subcommand inside repo_dir without a shell."""
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _list_agent_board_files(project_dir: Path) -> list[str]:
    """Return sorted relative POSIX paths for files inside .agent-board/."""
    board_dir = project_dir / ".agent-board"
    if not board_dir.is_dir():
        return []

    files: list[str] = []
    try:
        for item in board_dir.rglob("*"):
            if item.is_file():
                files.append(item.relative_to(board_dir).as_posix())
    except OSError as exc:
        logger.warning("Failed to scan .agent-board in %s: %s", project_dir, exc)
        return []

    files.sort()
    return files


def _parse_porcelain_line(line: str) -> DirtyFileEntry | None:
    """Parse a single `git status --porcelain` line into a DirtyFileEntry."""
    if not line.strip():
        return None
    if len(line) >= 4 and line[2] == " ":
        status = line[:2].strip() or "?"
        path = line[3:]
        if path.strip():
            return DirtyFileEntry(status=status, path=path)
        return None
    stripped = line.strip()
    parts = stripped.split(None, 1)
    if len(parts) == 2 and parts[1].strip():
        return DirtyFileEntry(status=parts[0], path=parts[1])
    return DirtyFileEntry(status="?", path=stripped)


def _inspect_git_repo(
    project_dir: Path,
    timeout: float,
) -> tuple[str | None, bool, int, list[DirtyFileEntry], LastCommit | None, str | None]:
    """Collect branch, dirty files, and last commit for a git repository."""
    branch: str | None = None
    dirty = False
    dirty_files_count = 0
    dirty_files: list[DirtyFileEntry] = []
    last_commit: LastCommit | None = None
    error: str | None = None

    try:
        sym_ref = _run_git(project_dir, ["symbolic-ref", "--short", "HEAD"], timeout)
        if sym_ref.returncode == 0 and sym_ref.stdout.strip():
            branch = sym_ref.stdout.strip()
        else:
            rev_parse = _run_git(project_dir, ["rev-parse", "--short", "HEAD"], timeout)
            if rev_parse.returncode == 0 and rev_parse.stdout.strip():
                branch = rev_parse.stdout.strip()

        status_proc = _run_git(project_dir, ["status", "--porcelain"], timeout)
        if status_proc.returncode == 0:
            porcelain_lines = [line for line in status_proc.stdout.splitlines() if line.strip()]
            dirty_files_count = len(porcelain_lines)
            dirty = dirty_files_count > 0
            for line in porcelain_lines:
                if len(dirty_files) >= MAX_DIRTY_FILES:
                    break
                entry = _parse_porcelain_line(line)
                if entry is not None:
                    dirty_files.append(entry)
        else:
            error = f"git status failed in {project_dir.name}: {status_proc.stderr.strip()}"

        log_proc = _run_git(
            project_dir,
            ["log", "-1", "--format=%H%x1f%s%x1f%cI%x1f%an"],
            timeout,
        )
        if log_proc.returncode == 0 and log_proc.stdout.strip():
            parts = log_proc.stdout.rstrip("\r\n").split("\x1f")
            if len(parts) == 4:
                last_commit = LastCommit(
                    sha=parts[0],
                    subject=parts[1],
                    timestamp=parts[2],
                    author=parts[3],
                )
    except subprocess.TimeoutExpired:
        error = f"git timed out inspecting {project_dir.name}"
        logger.warning("%s", error)
    except OSError as exc:
        error = f"Failed to run git for {project_dir.name}: {exc}"
        logger.warning("%s", error)

    return branch, dirty, dirty_files_count, dirty_files, last_commit, error


def collect_workspaces(settings: DashboardSettings) -> WorkspacesPayload:
    """Scan immediate child directories of workspace_dir."""
    workspace_dir = settings.workspace_dir
    if not workspace_dir.exists() or not workspace_dir.is_dir():
        message = f"Workspace directory does not exist: {workspace_dir}"
        logger.warning("%s", message)
        return WorkspacesPayload(
            status="unavailable",
            error=message,
            workspace_dir=str(workspace_dir),
        )

    try:
        children = sorted(
            (p for p in workspace_dir.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=lambda p: p.name,
        )
    except OSError as exc:
        message = f"Failed to list workspace directory {workspace_dir}: {exc}"
        logger.warning("%s", message)
        return WorkspacesPayload(
            status="unavailable",
            error=message,
            workspace_dir=str(workspace_dir),
        )

    projects: list[WorkspaceProject] = []
    warnings: list[str] = []

    for child in children:
        agent_board_files = _list_agent_board_files(child)
        is_git_repo = (child / ".git").exists()

        branch: str | None = None
        dirty = False
        dirty_files_count = 0
        dirty_files: list[DirtyFileEntry] = []
        last_commit: LastCommit | None = None

        if is_git_repo:
            branch, dirty, dirty_files_count, dirty_files, last_commit, repo_err = (
                _inspect_git_repo(child, settings.subprocess_timeout)
            )
            if repo_err:
                warnings.append(repo_err)

        projects.append(
            WorkspaceProject(
                name=child.name,
                path=str(child.resolve()),
                is_git_repo=is_git_repo,
                branch=branch,
                dirty=dirty,
                dirty_files_count=dirty_files_count,
                dirty_files=dirty_files,
                last_commit=last_commit,
                agent_board_files=agent_board_files,
            )
        )

    dirty_count = sum(1 for project in projects if project.dirty)
    if warnings:
        return WorkspacesPayload(
            status="degraded",
            error="; ".join(warnings),
            workspace_dir=str(workspace_dir),
            total_projects=len(projects),
            dirty_projects=dirty_count,
            projects=projects,
        )

    return WorkspacesPayload(
        status="ok",
        error=None,
        workspace_dir=str(workspace_dir),
        total_projects=len(projects),
        dirty_projects=dirty_count,
        projects=projects,
    )
