"""Safe Active -> Archived -> Permanently Deleted workspace project lifecycle (TKT-0065)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from nostromo_hq.collectors._errors import CollectorError
from nostromo_hq.collectors._git_trust import (
    has_git_entry,
    is_trusted_git_workspace,
    run_hardened_git,
    validate_git_dir,
)
from nostromo_hq.collectors.workspaces_meta import ProjectOverviewError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ArchivedProjectItem,
    ArchivedProjectsResponse,
    CrewRunsPayload,
    ProjectArchiveActionResponse,
)

logger = logging.getLogger(__name__)

_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CORE_DATA_DIRS = frozenset(
    {
        "nostromo-hq",
        "nostromo-tickets",
        "nostromo-archive",
        "nostromo-worktrees",
        "nostromo-autopilot",
        "host-pulse",
    }
)


class ProjectArchiveError(CollectorError, RuntimeError):
    """Structured error raised by workspace archive lifecycle operations."""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def validate_project_name(project_name: str) -> str:
    """Validate project name strictly against traversal and invalid characters."""
    cleaned = project_name.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or not _PROJECT_NAME_RE.match(cleaned)
    ):
        raise ProjectArchiveError(400, f"Invalid project name: {project_name!r}")
    return cleaned


def _reject_symlink_root(root: Path, label: str) -> Path:
    """Expand a root path and reject it if the root itself is a symlink."""
    expanded = root.expanduser()
    if expanded.is_symlink():
        raise ProjectArchiveError(400, f"Refusing symlinked {label} directory.")
    return expanded


def _ensure_contained(root: Path, child_name: str) -> Path:
    expanded_root = _reject_symlink_root(root, "root")
    resolved_root = expanded_root.resolve()
    raw_candidate = resolved_root / child_name
    if raw_candidate.is_symlink():
        raise ProjectArchiveError(400, f"Refusing symlinked path for {child_name!r}")
    candidate = raw_candidate.resolve()
    if candidate == resolved_root or not candidate.is_relative_to(resolved_root):
        raise ProjectArchiveError(400, f"Path escapes allowed directory for {child_name!r}")
    return candidate


def _compute_dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root_str, _dirs, files in os.walk(path):
        for fname in files:
            fpath = Path(root_str) / fname
            try:
                if not fpath.is_symlink():
                    total += fpath.stat().st_size
            except OSError:
                continue
    return total


def _read_git_meta(
    settings: DashboardSettings,
    repo_path: Path,
) -> tuple[str | None, str | None, str | None]:
    """Read (branch, short_sha, subject) best-effort for a trusted repo without raising."""
    if not has_git_entry(repo_path):
        return None, None, None
    if not is_trusted_git_workspace(settings, repo_path.name, project_dir=repo_path):
        return None, None, None
    branch: str | None = None
    sha: str | None = None
    subject: str | None = None
    try:
        validate_git_dir(repo_path)
        b = run_hardened_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"], 2.0)
        if b.returncode == 0 and b.stdout.strip():
            branch = b.stdout.strip()
        log = run_hardened_git(repo_path, ["log", "-1", "--format=%h%x1f%s"], 2.0)
        if log.returncode == 0 and "\x1f" in log.stdout:
            sha_part, subj_part = log.stdout.strip().split("\x1f", 1)
            sha = sha_part.strip() or None
            subject = subj_part.strip() or None
    except (ProjectOverviewError, subprocess.SubprocessError, OSError):
        return None, None, None
    return branch, sha, subject


def _run_systemctl(
    args: list[str],
    timeout: float,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> None:
    cmd = ["systemctl", "--user", *args]
    try:
        if runner is not None:
            runner(cmd)
        else:
            subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("systemctl %s failed (non-fatal): %s", " ".join(args), exc)


def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    try:
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()


def _ensure_not_protected(settings: DashboardSettings, project_name: str, action: str) -> None:
    """Raise 403 if project_name matches a protected core Nostromo project."""
    if is_protected_project(settings, project_name):
        raise ProjectArchiveError(
            403,
            f"Project '{project_name}' is protected core Nostromo infrastructure "
            f"and cannot be {action}.",
        )


def is_protected_project(settings: DashboardSettings, project_name: str) -> bool:
    """Return True when project_name is a core protected Nostromo project."""
    return project_name.strip().lower() in {p.lower() for p in settings.protected_projects}


def list_archived_projects(settings: DashboardSettings) -> ArchivedProjectsResponse:
    """List all archived workspace projects under settings.archive_dir."""
    archive_root = settings.archive_dir.expanduser()
    if archive_root.is_symlink() or not archive_root.is_dir():
        return ArchivedProjectsResponse(projects=[], total=0)

    resolved_root = archive_root.resolve()
    items: list[ArchivedProjectItem] = []
    try:
        children = sorted(archive_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return ArchivedProjectsResponse(projects=[], total=0)

    for entry in children:
        if entry.is_symlink() or not entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            resolved = entry.resolve()
            if not resolved.is_relative_to(resolved_root):
                continue
        except OSError:
            continue

        manifest_path = resolved / "archive.json"
        if not manifest_path.is_symlink() and manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                items.append(ArchivedProjectItem.model_validate(raw))
                continue
            except Exception as exc:
                logger.warning("Skipping corrupt archive manifest %s: %s", manifest_path, exc)

        # Fallback if manifest missing but directory exists
        items.append(
            ArchivedProjectItem(
                name=entry.name,
                archived_at=_now_iso(),
                size_bytes=_compute_dir_size(resolved),
                had_service=(resolved / "service" / f"{entry.name}.service").is_file(),
                had_data_dir=(resolved / "data").is_dir(),
            )
        )

    items.sort(key=lambda item: item.archived_at, reverse=True)
    return ArchivedProjectsResponse(projects=items, total=len(items))


def archive_project(
    settings: DashboardSettings,
    project_name: str,
    *,
    crew_loader: Callable[[], CrewRunsPayload] | None = None,
    systemctl_runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> ProjectArchiveActionResponse:
    """Move an active workspace project into archive_dir safely (Active -> Archived)."""
    name = validate_project_name(project_name)
    if is_protected_project(settings, name):
        raise ProjectArchiveError(
            403,
            f"Project '{name}' is protected core Nostromo infrastructure and cannot be archived.",
        )

    if crew_loader is not None:
        crew_payload = crew_loader()
        for run in crew_payload.runs:
            if run.status == "running" and run.project.strip().lower() == name.lower():
                raise ProjectArchiveError(
                    409,
                    f"Cannot archive '{name}' while {run.crew_id or 'a crew'} is actively running "
                    f"({run.ticket_key}).",
                )

    repo_src = _ensure_contained(settings.workspace_dir, name)
    _ensure_not_protected(settings, repo_src.name, "archived")
    if not repo_src.is_dir():
        raise ProjectArchiveError(404, f"Active workspace project '{name}' not found.")

    archive_root = _reject_symlink_root(settings.archive_dir, "archive")
    archive_root.mkdir(parents=True, exist_ok=True)
    archive_dest = _ensure_contained(archive_root, name)
    _ensure_not_protected(settings, archive_dest.name, "archived")
    if archive_dest.exists():
        raise ProjectArchiveError(
            409,
            f"An archived copy of '{name}' already exists. Restore or delete it first.",
        )

    branch, sha, subject = _read_git_meta(settings, repo_src)
    archive_dest.mkdir(parents=True, exist_ok=False)

    # 1. Stop, disable, and back up user systemd unit if present
    had_service = False
    unit_name = f"{name}.service"
    systemd_dir = _reject_symlink_root(settings.systemd_user_dir, "systemd user")
    if systemd_dir.is_dir():
        unit_path = _ensure_contained(systemd_dir, unit_name)
        if unit_path.is_file():
            _run_systemctl(
                ["disable", "--now", unit_name], settings.subprocess_timeout, systemctl_runner
            )
            svc_backup_dir = archive_dest / "service"
            svc_backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(unit_path, svc_backup_dir / unit_name)
            unit_path.unlink(missing_ok=True)
            _run_systemctl(["daemon-reload"], settings.subprocess_timeout, systemctl_runner)
            had_service = True

    # 2. Remove stale git worktrees under worktree_root/<name> if present
    worktree_root = _reject_symlink_root(settings.worktree_root, "worktree")
    if worktree_root.is_dir():
        wt_path = _ensure_contained(worktree_root, name)
        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)

    # 3. Move workspace repo -> archive/<name>/repo
    shutil.move(str(repo_src), str(archive_dest / "repo"))

    # 4. Move optional local data directory if distinct from core dirs
    had_data_dir = False
    data_root = _reject_symlink_root(settings.data_root, "data")
    if name.lower() not in _CORE_DATA_DIRS and data_root.is_dir():
        data_src = _ensure_contained(data_root, name)
        if data_src.is_dir() and data_src != archive_dest and data_src != repo_src:
            shutil.move(str(data_src), str(archive_dest / "data"))
            had_data_dir = True

    archived_at = _now_iso()
    size_bytes = _compute_dir_size(archive_dest)
    manifest = ArchivedProjectItem(
        name=name,
        archived_at=archived_at,
        branch=branch,
        last_commit_sha=sha,
        last_commit_subject=subject,
        size_bytes=size_bytes,
        had_service=had_service,
        had_data_dir=had_data_dir,
        description="",
    )
    _atomic_write_json(archive_dest / "archive.json", manifest.model_dump())

    return ProjectArchiveActionResponse(
        name=name,
        status="archived",
        archived_at=archived_at,
        message=(
            f"Archived workspace project '{name}'. Tickets in nostromo-tickets remain untouched."
        ),
    )


def restore_project(
    settings: DashboardSettings,
    project_name: str,
    *,
    restart_service: bool = True,
    systemctl_runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> ProjectArchiveActionResponse:
    """Restore an archived workspace project back to workspace_dir (Archived -> Active)."""
    name = validate_project_name(project_name)
    _ensure_not_protected(settings, name, "restored over")
    archive_root = _reject_symlink_root(settings.archive_dir, "archive")
    archive_src = _ensure_contained(archive_root, name)
    _ensure_not_protected(settings, archive_src.name, "restored over")
    if not archive_src.is_dir():
        raise ProjectArchiveError(404, f"Archived project '{name}' not found.")

    workspace_root = _reject_symlink_root(settings.workspace_dir, "workspace")
    repo_dest = _ensure_contained(workspace_root, name)
    _ensure_not_protected(settings, repo_dest.name, "restored over")
    if repo_dest.exists():
        raise ProjectArchiveError(
            409,
            f"Active workspace directory '{name}' already exists; cannot overwrite during restore.",
        )

    repo_src = archive_src / "repo"
    if repo_src.is_symlink():
        raise ProjectArchiveError(400, f"Refusing symlinked repo directory in archive '{name}'.")
    if not repo_src.is_dir():
        raise ProjectArchiveError(500, f"Archived project '{name}' is missing its repo directory.")

    data_src = archive_src / "data"
    if data_src.is_symlink():
        raise ProjectArchiveError(400, f"Refusing symlinked data directory in archive '{name}'.")
    data_dest: Path | None = None
    if data_src.is_dir():
        data_root = _reject_symlink_root(settings.data_root, "data")
        data_dest = _ensure_contained(data_root, name)

    unit_name = f"{name}.service"
    svc_dir = archive_src / "service"
    if svc_dir.is_symlink():
        raise ProjectArchiveError(400, f"Refusing symlinked service directory in archive '{name}'.")
    svc_src = svc_dir / unit_name
    if svc_src.is_symlink():
        raise ProjectArchiveError(400, f"Refusing symlinked service unit in archive '{name}'.")
    unit_dest: Path | None = None
    if svc_src.is_file():
        systemd_dir = _reject_symlink_root(settings.systemd_user_dir, "systemd user")
        unit_dest = _ensure_contained(systemd_dir, unit_name)

    workspace_root.mkdir(parents=True, exist_ok=True)
    shutil.move(str(repo_src), str(repo_dest))

    if data_dest is not None:
        data_dest.parent.mkdir(parents=True, exist_ok=True)
        if not data_dest.exists():
            shutil.move(str(data_src), str(data_dest))

    if unit_dest is not None:
        unit_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(svc_src, unit_dest)
        _run_systemctl(["daemon-reload"], settings.subprocess_timeout, systemctl_runner)
        if restart_service:
            _run_systemctl(
                ["enable", "--now", unit_name], settings.subprocess_timeout, systemctl_runner
            )

    shutil.rmtree(archive_src, ignore_errors=True)
    return ProjectArchiveActionResponse(
        name=name,
        status="restored",
        archived_at=None,
        message=f"Restored workspace project '{name}' back to active workspaces.",
    )


def permanently_delete_archived_project(
    settings: DashboardSettings,
    project_name: str,
    confirm_name: str,
) -> ProjectArchiveActionResponse:
    """Permanently delete an archived workspace project (Archived -> Permanently Deleted)."""
    name = validate_project_name(project_name)
    if is_protected_project(settings, name):
        raise ProjectArchiveError(
            403,
            f"Project '{name}' is protected core Nostromo infrastructure and cannot be deleted.",
        )
    if confirm_name.strip() != name:
        raise ProjectArchiveError(
            400,
            f"Confirmation name must match '{name}' exactly.",
        )

    archive_root = _reject_symlink_root(settings.archive_dir, "archive")
    archive_target = _ensure_contained(archive_root, name)
    _ensure_not_protected(settings, archive_target.name, "deleted")
    if not archive_target.is_dir():
        raise ProjectArchiveError(
            404,
            f"Archived project '{name}' not found. Active projects must be archived first.",
        )

    shutil.rmtree(archive_target)

    worktree_root = _reject_symlink_root(settings.worktree_root, "worktree")
    if worktree_root.is_dir():
        wt_path = _ensure_contained(worktree_root, name)
        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)

    return ProjectArchiveActionResponse(
        name=name,
        status="deleted",
        archived_at=None,
        message=f"Permanently deleted archived workspace project '{name}'.",
    )
