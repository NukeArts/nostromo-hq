"""Collector 2: Workspace project overview scanner and safe download resolver."""

from __future__ import annotations

import logging
import os
import socket
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nostromo_hq.collectors._git_trust import (
    GIT_DIFF_HARDENING_FLAGS,
    GIT_HARDENING_FLAGS,
    ensure_trusted_git_workspace,
    has_git_entry,
    is_trusted_git_workspace,
    validate_git_dir,
)
from nostromo_hq.collectors.workspaces_meta import (
    _PROJECT_NAME_RE,
    _RELEASE_EXTENSION_MEDIA_TYPES,
    ALLOWED_RELEASE_DIRS,
    EXTENSION_ZIP_ARTIFACT_ID,
    MAX_EXTENSION_FILES,
    MAX_EXTENSION_TOTAL_BYTES,
    ProjectOverviewError,
    _collect_project_downloads,
    _collect_project_service,
    _extract_project_description,
    _extract_project_version,
    _is_allowed_release_filename,
    _match_allowed_release_extension,
    _read_optional_project_text,
    _summarize_project_tickets,
    build_extension_zip,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunsPayload,
    DirtyFileEntry,
    LastCommit,
    ProjectGitActionResponse,
    ProjectGitDiffResponse,
    ProjectGitSummary,
    ProjectLastCommit,
    ProjectOverview,
    TicketsOverviewPayload,
    WorkspaceProject,
    WorkspacesPayload,
)

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_DIRTY_FILES",
    "MAX_EXTENSION_FILES",
    "MAX_EXTENSION_TOTAL_BYTES",
    "socket",
    "ProjectOverviewError",
    "build_extension_zip",
    "collect_project_overview",
    "collect_workspaces",
    "get_project_git_diff",
    "resolve_project_download",
    "run_project_git_action",
]

MAX_DIRTY_FILES = 50


@dataclass(frozen=True)
class ResolvedProjectDownload:
    """Validated project download payload ready to stream to the HTTP client."""

    filename: str
    media_type: str
    content: bytes | None = None
    file_path: Path | None = None


_validate_git_dir = validate_git_dir


def _run_git(
    repo_dir: Path,
    args: list[str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    """Run a git subcommand inside repo_dir with external helper overrides disabled."""
    git_dir = validate_git_dir(repo_dir)
    repo_root = repo_dir.resolve()
    env = os.environ.copy()
    for var in ("GIT_COMMON_DIR", "GIT_EXTERNAL_DIFF", "GIT_INDEX_FILE"):
        env.pop(var, None)
    env["GIT_CEILING_DIRECTORIES"] = str(repo_root.parent)
    env["GIT_DIR"] = str(git_dir)
    env["GIT_WORK_TREE"] = str(repo_root)
    return subprocess.run(
        ["git", "-C", str(repo_dir), *GIT_HARDENING_FLAGS, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=env,
    )


def _list_agent_board_files(project_dir: Path) -> list[str]:
    """Return sorted relative POSIX paths for real files inside .agent-board/."""
    board_dir = project_dir / ".agent-board"
    try:
        if board_dir.is_symlink() or not board_dir.is_dir():
            return []
        project_root = project_dir.resolve()
        board_root = board_dir.resolve()
    except (OSError, RuntimeError) as exc:
        logger.warning("Failed to resolve .agent-board in %s: %s", project_dir, exc)
        return []

    if not board_root.is_relative_to(project_root) or board_root == project_root:
        return []

    files: list[str] = []
    try:
        for dirpath, dirnames, filenames in os.walk(board_root, topdown=True, followlinks=False):
            current = Path(dirpath)
            safe_dirs: list[str] = []
            for dirname in sorted(dirnames):
                subdir = current / dirname
                try:
                    if subdir.is_symlink():
                        continue
                    resolved_sub = subdir.resolve()
                    if not resolved_sub.is_relative_to(board_root):
                        continue
                except (OSError, RuntimeError):
                    continue
                safe_dirs.append(dirname)
            dirnames[:] = safe_dirs

            for fname in sorted(filenames):
                fpath = current / fname
                try:
                    if fpath.is_symlink() or not fpath.is_file():
                        continue
                    resolved = fpath.resolve()
                    if resolved.is_relative_to(board_root) and resolved.is_file():
                        files.append(resolved.relative_to(board_root).as_posix())
                except (OSError, RuntimeError):
                    continue
    except (OSError, RuntimeError) as exc:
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
    except ProjectOverviewError as exc:
        error = exc.detail
        logger.warning("Refused git inspection for %s: %s", project_dir.name, exc.detail)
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
        workspace_root = workspace_dir.resolve()
    except (OSError, RuntimeError) as exc:
        message = f"Failed to resolve workspace directory {workspace_dir}: {exc}"
        logger.warning("%s", message)
        return WorkspacesPayload(
            status="unavailable",
            error=message,
            workspace_dir=str(workspace_dir),
        )

    try:
        raw_entries = list(workspace_dir.iterdir())
    except OSError as exc:
        message = f"Failed to list workspace directory {workspace_dir}: {exc}"
        logger.warning("%s", message)
        return WorkspacesPayload(
            status="unavailable",
            error=message,
            workspace_dir=str(workspace_dir),
        )

    children: list[tuple[Path, Path]] = []
    for entry in raw_entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
            resolved_child = entry.resolve()
        except (OSError, RuntimeError):
            continue
        if (
            not resolved_child.is_relative_to(workspace_root)
            or resolved_child == workspace_root
            or resolved_child.parent != workspace_root
        ):
            continue
        children.append((entry, resolved_child))

    children.sort(key=lambda pair: pair[0].name)

    projects: list[WorkspaceProject] = []
    warnings: list[str] = []

    for child, resolved_child in children:
        agent_board_files = _list_agent_board_files(resolved_child)
        is_git_repo = False

        branch: str | None = None
        dirty = False
        dirty_files_count = 0
        dirty_files: list[DirtyFileEntry] = []
        last_commit: LastCommit | None = None

        if has_git_entry(resolved_child) and is_trusted_git_workspace(
            settings,
            resolved_child.name,
            project_dir=resolved_child,
            requested_name=child.name,
        ):
            try:
                validate_git_dir(resolved_child)
            except ProjectOverviewError as exc:
                logger.warning("Skipping untrusted git repository %s: %s", child.name, exc.detail)
                warnings.append(exc.detail)
            else:
                is_git_repo = True
                branch, dirty, dirty_files_count, dirty_files, last_commit, repo_err = (
                    _inspect_git_repo(resolved_child, settings.subprocess_timeout)
                )
                if repo_err:
                    warnings.append(repo_err)

        from nostromo_hq.collectors.design_studio import summarize_project_design

        design_mode, design_default_theme = summarize_project_design(resolved_child)

        projects.append(
            WorkspaceProject(
                name=child.name,
                path=str(resolved_child),
                is_git_repo=is_git_repo,
                branch=branch,
                dirty=dirty,
                dirty_files_count=dirty_files_count,
                dirty_files=dirty_files,
                last_commit=last_commit,
                agent_board_files=agent_board_files,
                design_mode=design_mode,
                design_default_theme=design_default_theme,
            )
        )

    dirty_count = sum(1 for project in projects if project.dirty)
    archive_dir = settings.archive_dir.expanduser()
    archived_count = 0
    if archive_dir.is_dir():
        try:
            archived_count = sum(
                1
                for entry in archive_dir.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            )
        except OSError:
            archived_count = 0

    if warnings:
        return WorkspacesPayload(
            status="degraded",
            error="; ".join(warnings),
            workspace_dir=str(workspace_dir),
            total_projects=len(projects),
            dirty_projects=dirty_count,
            archived_count=archived_count,
            projects=projects,
        )

    return WorkspacesPayload(
        status="ok",
        error=None,
        workspace_dir=str(workspace_dir),
        total_projects=len(projects),
        dirty_projects=dirty_count,
        archived_count=archived_count,
        projects=projects,
    )


def _validate_project_name(project_name: str) -> str:
    """Validate project_name as a safe single workspace directory segment."""
    if not isinstance(project_name, str) or not project_name:
        raise ProjectOverviewError(400, "Invalid project name.")
    if (
        project_name.startswith(".")
        or ".." in project_name
        or "/" in project_name
        or "\\" in project_name
        or "\x00" in project_name
        or not _PROJECT_NAME_RE.match(project_name)
    ):
        raise ProjectOverviewError(400, "Invalid project name.")
    return project_name


def _resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    """Resolve and validate a project directory strictly inside workspace_dir."""
    safe_name = _validate_project_name(project_name)
    if not workspace_dir.exists() or not workspace_dir.is_dir():
        raise ProjectOverviewError(404, f"Project '{safe_name}' not found.")

    try:
        workspace_root = workspace_dir.resolve()
    except (OSError, RuntimeError) as exc:
        logger.warning("Failed to resolve workspace directory %s: %s", workspace_dir, exc)
        raise ProjectOverviewError(404, f"Project '{safe_name}' not found.") from exc

    candidate = workspace_root / safe_name
    if candidate.is_symlink():
        try:
            resolved_link = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ProjectOverviewError(404, f"Project '{safe_name}' not found.") from exc
        if (
            not resolved_link.is_relative_to(workspace_root)
            or resolved_link == workspace_root
            or resolved_link.parent != workspace_root
        ):
            raise ProjectOverviewError(404, f"Project '{safe_name}' not found.")
        candidate = resolved_link

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ProjectOverviewError(404, f"Project '{safe_name}' not found.") from exc

    if (
        not resolved.is_relative_to(workspace_root)
        or resolved == workspace_root
        or resolved.parent != workspace_root
        or not resolved.exists()
        or not resolved.is_dir()
    ):
        raise ProjectOverviewError(404, f"Project '{safe_name}' not found.")

    return resolved


def collect_project_overview(
    settings: DashboardSettings,
    project_name: str,
    *,
    tickets: TicketsOverviewPayload | None = None,
    crew: CrewRunsPayload | None = None,
    tickets_loader: Callable[[], TicketsOverviewPayload] | None = None,
    crew_loader: Callable[[], CrewRunsPayload] | None = None,
) -> ProjectOverview:
    """Collect validated ProjectOverview details for a single workspace project."""
    safe_name = _validate_project_name(project_name)
    project_dir = _resolve_project_dir(settings.workspace_dir, safe_name)

    resolved_tickets = (
        tickets
        if tickets is not None
        else (tickets_loader() if tickets_loader is not None else None)
    )
    resolved_crew = (
        crew if crew is not None else (crew_loader() if crew_loader is not None else None)
    )

    description = _extract_project_description(project_dir)
    version = _extract_project_version(project_dir)
    readme_markdown = _read_optional_project_text(project_dir, "README.md")
    changelog_markdown = _read_optional_project_text(project_dir, "CHANGELOG.md")
    service = _collect_project_service(safe_name, settings.subprocess_timeout)

    is_git_repo = False
    branch: str | None = None
    dirty = False
    dirty_files_count = 0
    project_last_commit: ProjectLastCommit | None = None
    if has_git_entry(project_dir) and is_trusted_git_workspace(
        settings,
        project_dir.name,
        project_dir=project_dir,
        requested_name=safe_name,
    ):
        try:
            validate_git_dir(project_dir)
        except ProjectOverviewError as exc:
            logger.warning("Skipping untrusted git repository %s: %s", safe_name, exc.detail)
        else:
            is_git_repo = True
            branch, dirty, dirty_files_count, _dirty_files, last_commit, _err = _inspect_git_repo(
                project_dir,
                settings.subprocess_timeout,
            )
            if last_commit is not None:
                project_last_commit = ProjectLastCommit(
                    short_sha=last_commit.sha[:7],
                    subject=last_commit.subject,
                    committed_at=last_commit.timestamp,
                    author=last_commit.author,
                )

    git_summary = ProjectGitSummary(
        is_git_repo=is_git_repo,
        branch=branch,
        dirty=dirty,
        dirty_files_count=dirty_files_count,
        last_commit=project_last_commit,
    )
    tickets_summary = _summarize_project_tickets(
        safe_name,
        resolved_tickets,
        resolved_crew,
    )
    downloads = _collect_project_downloads(project_dir, safe_name)
    from nostromo_hq.collectors.design_studio import summarize_project_design

    design_mode, design_default_theme = summarize_project_design(project_dir)

    return ProjectOverview(
        name=safe_name,
        description=description,
        protected=safe_name.lower() in {p.lower() for p in settings.protected_projects},
        version=version,
        readme_markdown=readme_markdown,
        changelog_markdown=changelog_markdown,
        service=service,
        git=git_summary,
        tickets=tickets_summary,
        downloads=downloads,
        design_mode=design_mode,
        design_default_theme=design_default_theme,
    )


def resolve_project_download(
    settings: DashboardSettings,
    project_name: str,
    artifact_id: str,
) -> ResolvedProjectDownload:
    """Validate and resolve a safe downloadable deliverable for project_name."""
    safe_name = _validate_project_name(project_name)
    project_dir = _resolve_project_dir(settings.workspace_dir, safe_name)

    if (
        not isinstance(artifact_id, str)
        or not artifact_id
        or artifact_id.startswith(".")
        or ".." in artifact_id
        or "/" in artifact_id
        or "\\" in artifact_id
        or "\x00" in artifact_id
    ):
        raise ProjectOverviewError(400, "Invalid download artifact identifier.")

    if artifact_id == EXTENSION_ZIP_ARTIFACT_ID:
        zip_bytes = build_extension_zip(project_dir)
        return ResolvedProjectDownload(
            filename=f"{safe_name}-extension.zip",
            media_type="application/zip",
            content=zip_bytes,
            file_path=None,
        )

    folder_name, sep, filename = artifact_id.partition("--")
    if sep != "--" or folder_name not in ALLOWED_RELEASE_DIRS:
        raise ProjectOverviewError(400, "Invalid download artifact identifier.")

    if not _is_allowed_release_filename(filename):
        raise ProjectOverviewError(400, "Requested download file type is not allowlisted.")

    folder_path = project_dir / folder_name
    if folder_path.is_symlink() or not folder_path.is_dir():
        raise ProjectOverviewError(404, "Requested download artifact not found.")

    try:
        folder_root = folder_path.resolve()
    except (OSError, RuntimeError) as exc:
        raise ProjectOverviewError(404, "Requested download artifact not found.") from exc

    if not folder_root.is_relative_to(project_dir):
        raise ProjectOverviewError(404, "Requested download artifact not found.")

    file_path = folder_root / filename
    if file_path.is_symlink() or not file_path.exists() or not file_path.is_file():
        raise ProjectOverviewError(404, "Requested download artifact not found.")

    try:
        resolved_file = file_path.resolve()
    except (OSError, RuntimeError) as exc:
        raise ProjectOverviewError(404, "Requested download artifact not found.") from exc

    if not resolved_file.is_relative_to(folder_root) or not resolved_file.is_relative_to(
        project_dir
    ):
        raise ProjectOverviewError(404, "Requested download artifact not found.")

    ext = _match_allowed_release_extension(filename)
    media_type = _RELEASE_EXTENSION_MEDIA_TYPES.get(ext or "", "application/octet-stream")
    return ResolvedProjectDownload(
        filename=filename,
        media_type=media_type,
        content=None,
        file_path=resolved_file,
    )


_MAX_GIT_DIFF_CHARS = 40_000


def get_project_git_diff(
    settings: DashboardSettings,
    project_name: str,
) -> ProjectGitDiffResponse:
    """Return bounded git status + unified diff for a workspace project."""
    safe_name = _validate_project_name(project_name)
    project_dir = _resolve_project_dir(settings.workspace_dir, safe_name)
    ensure_trusted_git_workspace(
        settings,
        project_dir.name,
        project_dir=project_dir,
        requested_name=safe_name,
    )
    validate_git_dir(project_dir)

    timeout = settings.subprocess_timeout
    branch_res = _run_git(project_dir, ["rev-parse", "--abbrev-ref", "HEAD"], timeout)
    branch = branch_res.stdout.strip() if branch_res and branch_res.returncode == 0 else None

    status_res = _run_git(project_dir, ["status", "--porcelain"], timeout)
    status_lines = (
        [ln for ln in status_res.stdout.splitlines() if ln.strip()]
        if status_res and status_res.returncode == 0
        else []
    )
    dirty_count = len(status_lines)

    parts: list[str] = []
    if status_lines:
        parts.append("## git status --short\n" + "\n".join(status_lines))

    diff_res = _run_git(project_dir, ["diff", *GIT_DIFF_HARDENING_FLAGS, "HEAD"], timeout)
    if diff_res and diff_res.returncode == 0 and diff_res.stdout.strip():
        parts.append(diff_res.stdout.rstrip())
    else:
        unstaged = _run_git(project_dir, ["diff", *GIT_DIFF_HARDENING_FLAGS], timeout)
        if unstaged and unstaged.returncode == 0 and unstaged.stdout.strip():
            parts.append(unstaged.stdout.rstrip())

    combined = "\n\n".join(parts) if parts else "Working tree is clean."
    truncated = len(combined) > _MAX_GIT_DIFF_CHARS
    if truncated:
        combined = combined[:_MAX_GIT_DIFF_CHARS].rstrip() + "\n\n… (diff truncated at 40 KB)"

    return ProjectGitDiffResponse(
        project=project_dir.name,
        branch=branch,
        dirty_count=dirty_count,
        diff_text=combined,
        truncated=truncated,
    )


def run_project_git_action(
    settings: DashboardSettings,
    project_name: str,
    action: Literal["stash", "discard"],
    *,
    active_projects: set[str] | None = None,
) -> ProjectGitActionResponse:
    """Safely stash (lossless) or discard dirty uncommitted files in a workspace repo."""
    safe_name = _validate_project_name(project_name)
    project_dir = _resolve_project_dir(settings.workspace_dir, safe_name)
    ensure_trusted_git_workspace(
        settings,
        project_dir.name,
        project_dir=project_dir,
        requested_name=safe_name,
    )
    validate_git_dir(project_dir)

    if active_projects and project_dir.name in active_projects:
        raise ProjectOverviewError(
            409,
            f"Cannot {action} '{project_dir.name}' while an agent crew is actively running on it.",
        )

    if action == "stash":
        res = _run_git(
            project_dir,
            ["stash", "push", "--include-untracked", "-m", "nostromo-hq UI stash"],
            timeout=15.0,
        )
        if res is None or res.returncode != 0:
            err_msg = (res.stderr.strip() if res and res.stderr else "") or "git stash failed."
            raise ProjectOverviewError(500, err_msg)
        msg = res.stdout.strip() or "Stashed uncommitted changes (reversible via git stash pop)."
    elif action == "discard":
        co = _run_git(project_dir, ["checkout", "--", "."], timeout=15.0)
        if co is None or co.returncode != 0:
            err_msg = (co.stderr.strip() if co and co.stderr else "") or "git checkout failed."
            raise ProjectOverviewError(500, err_msg)
        cl = _run_git(project_dir, ["clean", "-fd"], timeout=15.0)
        if cl is None or cl.returncode != 0:
            err_msg = (cl.stderr.strip() if cl and cl.stderr else "") or "git clean failed."
            raise ProjectOverviewError(500, err_msg)
        msg = "Discarded uncommitted changes and cleaned untracked files."
    else:
        raise ProjectOverviewError(400, f"Unsupported git action: {action}")

    status_res = _run_git(project_dir, ["status", "--porcelain"], settings.subprocess_timeout)
    remaining = (
        len([ln for ln in status_res.stdout.splitlines() if ln.strip()])
        if status_res and status_res.returncode == 0
        else 0
    )
    return ProjectGitActionResponse(
        project=project_dir.name,
        action=action,
        ok=True,
        message=msg,
        dirty_count=remaining,
    )
