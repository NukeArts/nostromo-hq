"""Trust enrollment and .git metadata boundary validation for workspace Git operations."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from nostromo_hq.collectors.workspaces_meta import ProjectOverviewError
from nostromo_hq.config import DashboardSettings

GIT_HARDENING_FLAGS: tuple[str, ...] = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.pager=cat",
    "-c",
    "diff.external=",
)

GIT_DIFF_HARDENING_FLAGS: tuple[str, ...] = (
    "--no-ext-diff",
    "--no-textconv",
)

_MAX_GITDIR_FILE_BYTES = 4096


def has_git_entry(project_dir: Path) -> bool:
    """Return True if project_dir contains any .git entry (including dangling symlinks)."""
    try:
        os.lstat(project_dir / ".git")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def is_trusted_git_workspace(
    settings: DashboardSettings,
    project_name: str,
    *,
    project_dir: Path | None = None,
    requested_name: str | None = None,
) -> bool:
    """Return True if project_name (and optional resolved project_dir) may execute Git."""
    if project_dir is not None:
        try:
            workspace_root = settings.workspace_dir.resolve(strict=True)
            resolved_project = project_dir.resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        if resolved_project.parent != workspace_root or resolved_project.name != project_name:
            return False

    enrolled = settings.trusted_git_workspaces
    if not enrolled:
        return True
    enrolled_set = set(enrolled)
    if project_name not in enrolled_set:
        return False
    return requested_name is None or requested_name in enrolled_set


def ensure_trusted_git_workspace(
    settings: DashboardSettings,
    project_name: str,
    *,
    project_dir: Path | None = None,
    requested_name: str | None = None,
) -> None:
    """Raise 403 ProjectOverviewError when trust enrollment excludes project_name."""
    if not is_trusted_git_workspace(
        settings,
        project_name,
        project_dir=project_dir,
        requested_name=requested_name,
    ):
        display_name = requested_name or project_name
        raise ProjectOverviewError(
            403,
            f"Project '{display_name}' is not enrolled in trusted_git_workspaces.",
        )


def _validate_stat_ownership_and_mode(
    st: os.stat_result,
    project_name: str,
    label: str,
) -> None:
    """Ensure a Git metadata path is owned by the current effective UID and not world-writable."""
    if st.st_uid != os.geteuid():
        raise ProjectOverviewError(
            400,
            f"Refusing {label} in '{project_name}' not owned by current user.",
        )
    if bool(st.st_mode & 0o002):
        raise ProjectOverviewError(
            400,
            f"Refusing world-writable {label} in '{project_name}'.",
        )


def _read_bounded_pointer_line(path: Path, project_name: str, label: str) -> str:
    """Read a single bounded UTF-8 line from a non-symlink regular pointer file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot safely read {label} in '{project_name}'.",
        ) from exc

    try:
        fstat = os.fstat(fd)
        if not stat.S_ISREG(fstat.st_mode):
            raise ProjectOverviewError(
                400,
                f"Refusing non-regular {label} in '{project_name}'.",
            )
        _validate_stat_ownership_and_mode(fstat, project_name, label)
        if fstat.st_size > _MAX_GITDIR_FILE_BYTES:
            raise ProjectOverviewError(
                400,
                f"Refusing oversized {label} in '{project_name}'.",
            )
        raw = os.read(fd, _MAX_GITDIR_FILE_BYTES + 1)
    except OSError as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot read {label} in '{project_name}'.",
        ) from exc
    finally:
        os.close(fd)

    if len(raw) > _MAX_GITDIR_FILE_BYTES or b"\x00" in raw:
        raise ProjectOverviewError(400, f"Invalid {label} in '{project_name}'.")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProjectOverviewError(400, f"Invalid UTF-8 in {label} for '{project_name}'.") from exc

    if text.endswith("\r\n"):
        line = text[:-2]
    elif text.endswith("\n"):
        line = text[:-1]
    else:
        line = text

    if not line or "\n" in line or "\r" in line or line != line.strip():
        raise ProjectOverviewError(400, f"Invalid {label} in '{project_name}'.")
    return line


def _read_gitdir_pointer(pointer_path: Path, project_name: str) -> str:
    """Parse the target path from a `.git` pointer file (`gitdir: <path>`)."""
    line = _read_bounded_pointer_line(pointer_path, project_name, ".git pointer file")
    if line.startswith("gitdir: "):
        raw_target = line[len("gitdir: ") :]
    elif line.startswith("gitdir:"):
        raw_target = line[len("gitdir:") :]
    else:
        raise ProjectOverviewError(400, f"Invalid .git pointer file in '{project_name}'.")
    if not raw_target or "\x00" in raw_target or raw_target != raw_target.strip():
        raise ProjectOverviewError(400, f"Invalid .git pointer file in '{project_name}'.")
    return raw_target


def _resolve_confined_dir_no_symlinks(
    project_root: Path,
    base_dir: Path,
    raw_target: str,
    project_name: str,
    label: str,
) -> Path:
    """Resolve raw_target strictly within project_root without traversing any symlinks."""
    target_path = Path(raw_target)
    if target_path.is_absolute():
        if not target_path.is_relative_to(project_root):
            raise ProjectOverviewError(
                400,
                f"Refusing {label} resolving outside '{project_name}'.",
            )
        rel = target_path.relative_to(project_root)
        cur = project_root
        parts = rel.parts
    else:
        cur = base_dir
        parts = target_path.parts

    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            cur = cur.parent
            if cur != project_root and not cur.is_relative_to(project_root):
                raise ProjectOverviewError(
                    400,
                    f"Refusing {label} resolving outside '{project_name}'.",
                )
            continue

        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError as exc:
            raise ProjectOverviewError(
                400,
                f"Cannot inspect {label} target in '{project_name}'.",
            ) from exc
        if stat.S_ISLNK(st.st_mode):
            raise ProjectOverviewError(
                400,
                f"Refusing symlinked path component in {label} for '{project_name}'.",
            )
        _validate_stat_ownership_and_mode(st, project_name, label)

    if cur == project_root or not cur.is_relative_to(project_root):
        raise ProjectOverviewError(
            400,
            f"Refusing {label} resolving outside '{project_name}'.",
        )

    try:
        final_stat = os.lstat(cur)
        resolved = cur.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot resolve {label} target in '{project_name}'.",
        ) from exc

    if stat.S_ISLNK(final_stat.st_mode) or not stat.S_ISDIR(final_stat.st_mode):
        raise ProjectOverviewError(
            400,
            f"Refusing non-directory {label} target in '{project_name}'.",
        )
    _validate_stat_ownership_and_mode(final_stat, project_name, label)

    if resolved != cur or not resolved.is_relative_to(project_root) or resolved == project_root:
        raise ProjectOverviewError(
            400,
            f"Refusing {label} resolving outside '{project_name}'.",
        )
    return resolved


def _validate_optional_git_file(git_dir: Path, filename: str, project_name: str) -> None:
    """Validate an optional Git metadata file (e.g. config) when present."""
    file_path = git_dir / filename
    try:
        st = os.lstat(file_path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot inspect .git/{filename} in '{project_name}'.",
        ) from exc

    if stat.S_ISLNK(st.st_mode):
        raise ProjectOverviewError(
            400,
            f"Refusing symlinked .git/{filename} in '{project_name}'.",
        )
    if not stat.S_ISREG(st.st_mode):
        raise ProjectOverviewError(
            400,
            f"Refusing non-regular .git/{filename} in '{project_name}'.",
        )
    _validate_stat_ownership_and_mode(st, project_name, f".git/{filename}")


def validate_git_dir(project_dir: Path) -> Path:
    """Validate that project_dir has a safe, operator-owned, confined .git directory."""
    try:
        project_root = project_dir.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot resolve project directory '{project_dir.name}'.",
        ) from exc

    if not project_root.is_dir():
        raise ProjectOverviewError(
            400,
            f"Project '{project_dir.name}' is not a directory.",
        )

    git_entry = project_root / ".git"
    try:
        entry_stat = os.lstat(git_entry)
    except FileNotFoundError as exc:
        raise ProjectOverviewError(
            400,
            f"Project '{project_dir.name}' is not a Git repository.",
        ) from exc
    except OSError as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot inspect .git metadata in '{project_dir.name}'.",
        ) from exc

    if stat.S_ISLNK(entry_stat.st_mode):
        raise ProjectOverviewError(
            400,
            f"Refusing symlinked .git in '{project_dir.name}'.",
        )

    _validate_stat_ownership_and_mode(entry_stat, project_dir.name, ".git")

    if stat.S_ISDIR(entry_stat.st_mode):
        git_dir = git_entry
    elif stat.S_ISREG(entry_stat.st_mode):
        raw_target = _read_gitdir_pointer(git_entry, project_dir.name)
        git_dir = _resolve_confined_dir_no_symlinks(
            project_root,
            project_root,
            raw_target,
            project_dir.name,
            ".git pointer",
        )
    else:
        raise ProjectOverviewError(
            400,
            f"Refusing unsupported .git entry in '{project_dir.name}'.",
        )

    _validate_optional_git_file(git_dir, "config", project_dir.name)
    _validate_optional_git_file(git_dir, "config.worktree", project_dir.name)

    commondir_path = git_dir / "commondir"
    try:
        commondir_stat = os.lstat(commondir_path)
    except FileNotFoundError:
        commondir_stat = None
    except OSError as exc:
        raise ProjectOverviewError(
            400,
            f"Cannot inspect .git/commondir in '{project_dir.name}'.",
        ) from exc

    if commondir_stat is not None:
        if stat.S_ISLNK(commondir_stat.st_mode) or not stat.S_ISREG(commondir_stat.st_mode):
            raise ProjectOverviewError(
                400,
                f"Refusing invalid .git/commondir in '{project_dir.name}'.",
            )
        _validate_stat_ownership_and_mode(commondir_stat, project_dir.name, ".git/commondir")
        raw_common = _read_bounded_pointer_line(commondir_path, project_dir.name, ".git/commondir")
        common_dir = _resolve_confined_dir_no_symlinks(
            project_root,
            git_dir,
            raw_common,
            project_dir.name,
            ".git/commondir",
        )
        _validate_optional_git_file(common_dir, "config", project_dir.name)
        _validate_optional_git_file(common_dir, "config.worktree", project_dir.name)

    return git_dir


def run_hardened_git(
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
