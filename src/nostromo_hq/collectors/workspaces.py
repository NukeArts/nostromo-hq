"""Collector 2: Workspace project overview scanner and safe download resolver."""

from __future__ import annotations

import io
import ipaddress
import logging
import os
import re
import socket
import subprocess
import tomllib
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunsPayload,
    DirtyFileEntry,
    LastCommit,
    ProjectActiveCrew,
    ProjectDownloadItem,
    ProjectGitActionResponse,
    ProjectGitDiffResponse,
    ProjectGitSummary,
    ProjectLastCommit,
    ProjectOverview,
    ProjectServiceStatus,
    ProjectTicketsSummary,
    TicketsOverviewPayload,
    WorkspaceProject,
    WorkspacesPayload,
)

logger = logging.getLogger(__name__)

MAX_DIRTY_FILES = 50
MAX_DESCRIPTION_CHARS = 220
MAX_PROJECT_DOWNLOADS = 20
MAX_README_READ_BYTES = 65_536
MAX_EXTENSION_FILES = 2000
MAX_EXTENSION_TOTAL_BYTES = 50 * 1024 * 1024

EXTENSION_ZIP_ARTIFACT_ID = "extension-zip"
ALLOWED_RELEASE_DIRS = ("dist", "releases")
ALLOWED_RELEASE_EXTENSIONS = (
    ".tar.gz",
    ".zip",
    ".exe",
    ".xpi",
    ".whl",
    ".msi",
    ".appimage",
)

_RELEASE_EXTENSION_LABELS: dict[str, str] = {
    ".tar.gz": "Tarball Archive (.tar.gz)",
    ".zip": "ZIP Archive (.zip)",
    ".exe": "Windows Executable (.exe)",
    ".xpi": "Firefox Extension (.xpi)",
    ".whl": "Python Wheel (.whl)",
    ".msi": "Windows Installer (.msi)",
    ".appimage": "Linux AppImage (.AppImage)",
}

_RELEASE_EXTENSION_MEDIA_TYPES: dict[str, str] = {
    ".tar.gz": "application/gzip",
    ".zip": "application/zip",
    ".xpi": "application/x-xpinstall",
    ".whl": "application/zip",
    ".exe": "application/octet-stream",
    ".msi": "application/octet-stream",
    ".appimage": "application/octet-stream",
}

_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_RELEASE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\- ]{0,199}$")
_EXEC_PORT_PATTERNS = (
    re.compile(r"--port(?:=|\s+)(\d{1,5})\b"),
    re.compile(r"(?:^|\s)-p\s+(\d{1,5})\b"),
    re.compile(r"\b(?:0\.0\.0\.0|127\.0\.0\.1|localhost):(\d{1,5})\b"),
)
_ENV_PORT_RE = re.compile(r"(?:^|\s)[A-Z0-9_]*PORT=(\d{1,5})(?:\s|$)")
_MD_BADGE_RE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_)(.+?)\1")
_MD_SETEXT_UNDERLINE_RE = re.compile(r"^[=-]{3,}\s*$")
_MD_HR_RE = re.compile(r"^[-*_]{3,}\s*$")
_MD_LINK_DEF_RE = re.compile(r"^\[[^\]]+\]:\s+\S+")


class ProjectOverviewError(Exception):
    """Raised when a project overview or download request is invalid or missing."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class ResolvedProjectDownload:
    """Validated project download payload ready to stream to the HTTP client."""

    filename: str
    media_type: str
    content: bytes | None = None
    file_path: Path | None = None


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

        from nostromo_hq.collectors.design_studio import summarize_project_design

        design_mode, design_default_theme = summarize_project_design(child)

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
            resolved_link = candidate.resolve()
        except (OSError, RuntimeError) as exc:
            raise ProjectOverviewError(404, f"Project '{safe_name}' not found.") from exc
        if not resolved_link.is_relative_to(workspace_root) or resolved_link == workspace_root:
            raise ProjectOverviewError(404, f"Project '{safe_name}' not found.")
        candidate = resolved_link

    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError) as exc:
        raise ProjectOverviewError(404, f"Project '{safe_name}' not found.") from exc

    if (
        not resolved.is_relative_to(workspace_root)
        or resolved == workspace_root
        or not resolved.exists()
        or not resolved.is_dir()
    ):
        raise ProjectOverviewError(404, f"Project '{safe_name}' not found.")

    return resolved


def _cap_description(text: str, max_chars: int = MAX_DESCRIPTION_CHARS) -> str:
    """Normalize whitespace and cap project description to <= max_chars cleanly."""
    normalized = " ".join(text.split()).strip()
    if len(normalized) <= max_chars:
        return normalized
    budget = max(1, max_chars - 1)
    cut = normalized[:budget].rstrip()
    if " " in cut and len(cut) > 40:
        word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
        if word_cut:
            cut = word_cut
    return f"{cut}…"


def _clean_markdown_inline(text: str) -> str:
    """Strip common Markdown inline formatting into clean plain text."""
    cleaned = _MD_BADGE_RE.sub("", text)
    cleaned = _MD_IMAGE_RE.sub("", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MD_CODE_RE.sub(r"\1", cleaned)
    for _ in range(3):
        next_cleaned = _MD_EMPHASIS_RE.sub(r"\2", cleaned)
        if next_cleaned == cleaned:
            break
        cleaned = next_cleaned
    return " ".join(cleaned.split()).strip()


def _parse_pyproject_description(project_dir: Path) -> str | None:
    """Read [project].description from pyproject.toml if present and valid."""
    pyproject_path = project_dir / "pyproject.toml"
    if pyproject_path.is_symlink() or not pyproject_path.is_file():
        return None
    try:
        resolved = pyproject_path.resolve()
        if not resolved.is_relative_to(project_dir):
            return None
        raw_text = resolved.read_text(encoding="utf-8")
        parsed = tomllib.loads(raw_text)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        logger.debug("Skipping malformed or unreadable pyproject.toml in %s: %s", project_dir, exc)
        return None

    project_table = parsed.get("project")
    if isinstance(project_table, dict):
        desc = project_table.get("description")
        if isinstance(desc, str) and desc.strip():
            return _cap_description(desc)
    return None


def _parse_readme_description(project_dir: Path) -> str | None:
    """Extract the first concise non-heading sentence from README.md."""
    readme_path: Path | None = None
    for candidate_name in ("README.md", "readme.md", "Readme.md"):
        candidate = project_dir / candidate_name
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            resolved = candidate.resolve()
            if resolved.is_relative_to(project_dir):
                readme_path = resolved
                break
        except (OSError, RuntimeError):
            continue

    if readme_path is None:
        return None

    try:
        with readme_path.open("rb") as handle:
            raw_bytes = handle.read(MAX_README_READ_BYTES)
        content = raw_bytes.decode("utf-8", errors="replace")
    except OSError as exc:
        logger.debug("Failed reading README in %s: %s", project_dir, exc)
        return None

    lines = content.splitlines()
    in_code_fence = False
    in_html_comment = False
    paragraph_lines: list[str] = []

    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()

        if in_html_comment:
            if "-->" in stripped:
                in_html_comment = False
            continue

        if stripped.startswith("<!--"):
            if "-->" not in stripped:
                in_html_comment = True
            continue

        if stripped.startswith("```") or stripped.startswith("~~~"):
            if paragraph_lines:
                break
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue

        if not stripped:
            if paragraph_lines:
                break
            continue

        # Skip ATX headings, Setext headings, horizontal rules, HTML lines, link defs.
        if stripped.startswith("#") or _MD_HR_RE.match(stripped) or _MD_LINK_DEF_RE.match(stripped):
            if paragraph_lines:
                break
            continue

        if idx + 1 < len(lines) and _MD_SETEXT_UNDERLINE_RE.match(lines[idx + 1].strip()):
            if paragraph_lines:
                break
            continue

        if _MD_SETEXT_UNDERLINE_RE.match(stripped):
            continue

        if stripped.startswith("<") and (stripped.endswith(">") or stripped.startswith("</")):
            if paragraph_lines:
                break
            continue

        # Strip optional leading blockquote marker for concise tagline quotes.
        candidate_line = stripped.lstrip(">").strip() if stripped.startswith(">") else stripped
        if not candidate_line:
            if paragraph_lines:
                break
            continue

        # Skip pure bullet/table blocks when searching for the intro prose sentence.
        if not paragraph_lines and (
            candidate_line.startswith(("- ", "* ", "+ ", "|"))
            or re.match(r"^\d+\.\s+", candidate_line)
        ):
            continue

        cleaned_line = _clean_markdown_inline(candidate_line)
        if not cleaned_line:
            # Pure badge/image line
            continue

        paragraph_lines.append(cleaned_line)

    if not paragraph_lines:
        return None

    paragraph = " ".join(paragraph_lines)
    first_sentence = re.split(r"(?<=[.!?])\s+", paragraph, maxsplit=1)[0].strip()
    if not first_sentence:
        first_sentence = paragraph
    return _cap_description(first_sentence)


def _extract_project_description(project_dir: Path) -> str:
    """Resolve concise project description from pyproject.toml or README.md."""
    from_pyproject = _parse_pyproject_description(project_dir)
    if from_pyproject:
        return from_pyproject
    from_readme = _parse_readme_description(project_dir)
    if from_readme:
        return from_readme
    return ""


def _parse_valid_port(raw_port: str) -> int | None:
    """Parse a string into a valid TCP port (1..65535) or None."""
    try:
        value = int(raw_port)
    except ValueError:
        return None
    if 1 <= value <= 65535:
        return value
    return None


def _extract_service_port(exec_start: str, environment: str) -> int | None:
    """Extract listening port from systemd ExecStart or Environment properties."""
    if exec_start:
        for pattern in _EXEC_PORT_PATTERNS:
            match = pattern.search(exec_start)
            if match:
                port = _parse_valid_port(match.group(1))
                if port is not None:
                    return port
    if environment:
        env_match = _ENV_PORT_RE.search(environment)
        if env_match:
            port = _parse_valid_port(env_match.group(1))
            if port is not None:
                return port
    return None


def _pick_lan_ipv4(raw_addresses: str) -> str | None:
    """Pick the best non-loopback LAN IPv4 address from whitespace-separated tokens."""
    fallback_ipv4: str | None = None
    for token in raw_addresses.split():
        try:
            addr = ipaddress.IPv4Address(token.strip())
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            continue
        if addr.is_private:
            return str(addr)
        if fallback_ipv4 is None:
            fallback_ipv4 = str(addr)
    return fallback_ipv4


def _detect_lan_ipv4(timeout: float) -> str | None:
    """Detect the host's primary LAN IPv4 address using hostname -I with socket fallback."""
    try:
        proc = subprocess.run(
            ["hostname", "-I"],
            capture_output=True,
            text=True,
            timeout=min(timeout, 2.0),
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            chosen = _pick_lan_ipv4(proc.stdout)
            if chosen:
                return chosen
    except (OSError, subprocess.TimeoutExpired):
        pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            sock_ip = sock.getsockname()[0]
        return _pick_lan_ipv4(sock_ip)
    except OSError:
        return None


def _collect_project_service(project_name: str, timeout: float) -> ProjectServiceStatus | None:
    """Inspect systemctl --user status for <project_name>.service."""
    service_name = f"{project_name}.service"
    try:
        proc = subprocess.run(
            [
                "systemctl",
                "--user",
                "show",
                service_name,
                "--property=LoadState,ActiveState,SubState,ExecStart,Environment",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.debug("Unable to query systemd user service %s: %s", service_name, exc)
        return None

    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    props: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            props[key.strip()] = value.strip()

    if props.get("LoadState") != "loaded":
        return None

    active = props.get("ActiveState") == "active"
    port = _extract_service_port(props.get("ExecStart", ""), props.get("Environment", ""))

    lan_url: str | None = None
    local_url: str | None = None
    if active and port is not None:
        local_url = f"http://127.0.0.1:{port}/"
        lan_ip = _detect_lan_ipv4(timeout)
        if lan_ip:
            lan_url = f"http://{lan_ip}:{port}/"

    return ProjectServiceStatus(
        service_name=service_name,
        active=active,
        port=port,
        lan_url=lan_url,
        local_url=local_url,
    )


def _match_allowed_release_extension(filename: str) -> str | None:
    """Return the matching normalized allowlisted extension, or None."""
    lower = filename.lower()
    for ext in ALLOWED_RELEASE_EXTENSIONS:
        if lower.endswith(ext):
            return ext
    return None


def _is_allowed_release_filename(filename: str) -> bool:
    """Verify a release filename is safe, non-hidden, and matches an allowlisted extension."""
    if not filename or filename.startswith("."):
        return False
    if ".." in filename or "/" in filename or "\\" in filename or "\x00" in filename:
        return False
    if not _SAFE_RELEASE_FILENAME_RE.match(filename):
        return False
    return _match_allowed_release_extension(filename) is not None


def _collect_extension_files(project_dir: Path) -> list[tuple[Path, str, int]] | None:
    """Collect safe regular non-dotfile non-symlink files inside <project>/extension/."""
    ext_dir = project_dir / "extension"
    if ext_dir.is_symlink() or not ext_dir.is_dir():
        return None

    try:
        ext_root = ext_dir.resolve()
        if not ext_root.is_relative_to(project_dir):
            return None
    except (OSError, RuntimeError):
        return None

    manifest_path = ext_root / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return None
    try:
        if not manifest_path.resolve().is_relative_to(ext_root):
            return None
    except (OSError, RuntimeError):
        return None

    collected: list[tuple[Path, str, int]] = []
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(ext_root, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        # Prune dotfiles/dotdirs and any symlinked directories before descending.
        safe_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if dirname.startswith("."):
                continue
            sub_path = current_dir / dirname
            if sub_path.is_symlink():
                continue
            try:
                if sub_path.resolve().is_relative_to(ext_root):
                    safe_dirs.append(dirname)
            except (OSError, RuntimeError):
                continue
        dirnames[:] = safe_dirs

        for filename in sorted(filenames):
            if filename.startswith("."):
                continue
            file_path = current_dir / filename
            if file_path.is_symlink() or not file_path.is_file():
                continue
            try:
                resolved_file = file_path.resolve()
                if not resolved_file.is_relative_to(ext_root):
                    continue
                rel_path = resolved_file.relative_to(ext_root)
                if any(part.startswith(".") for part in rel_path.parts):
                    continue
                size = resolved_file.stat().st_size
            except (OSError, RuntimeError, ValueError):
                continue

            if len(collected) >= MAX_EXTENSION_FILES:
                break
            if total_bytes + size > MAX_EXTENSION_TOTAL_BYTES:
                continue
            total_bytes += size
            collected.append((resolved_file, rel_path.as_posix(), size))

    collected.sort(key=lambda item: item[1])
    return collected


def build_extension_zip(project_dir: Path) -> bytes:
    """Build a deterministic in-memory zip archive of <project>/extension/."""
    files = _collect_extension_files(project_dir)
    if not files:
        raise ProjectOverviewError(404, "Browser extension bundle not found.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path, arcname, _size in files:
            archive.write(file_path, arcname=arcname)
    return buffer.getvalue()


def _collect_project_downloads(project_dir: Path, project_name: str) -> list[ProjectDownloadItem]:
    """Discover allowlisted extension bundle and release deliverables for a project."""
    downloads: list[ProjectDownloadItem] = []
    encoded_project = quote(project_name, safe="")

    ext_files = _collect_extension_files(project_dir)
    if ext_files:
        ext_size = sum(size for _, _, size in ext_files)
        downloads.append(
            ProjectDownloadItem(
                id=EXTENSION_ZIP_ARTIFACT_ID,
                label="Chrome/Browser Extension (.zip)",
                kind="extension_zip",
                filename=f"{project_name}-extension.zip",
                size_bytes=ext_size,
                download_url=(
                    f"/api/projects/{encoded_project}/download/{EXTENSION_ZIP_ARTIFACT_ID}"
                ),
            )
        )

    for folder_name in ALLOWED_RELEASE_DIRS:
        if len(downloads) >= MAX_PROJECT_DOWNLOADS:
            break
        folder_path = project_dir / folder_name
        if folder_path.is_symlink() or not folder_path.is_dir():
            continue
        try:
            folder_root = folder_path.resolve()
            if not folder_root.is_relative_to(project_dir):
                continue
            entries = sorted(folder_root.iterdir(), key=lambda p: p.name.lower())
        except (OSError, RuntimeError):
            continue

        for entry in entries:
            if len(downloads) >= MAX_PROJECT_DOWNLOADS:
                break
            if entry.is_symlink() or not entry.is_file():
                continue
            if not _is_allowed_release_filename(entry.name):
                continue
            try:
                resolved_entry = entry.resolve()
                if not resolved_entry.is_relative_to(folder_root):
                    continue
                size_bytes = resolved_entry.stat().st_size
            except (OSError, RuntimeError):
                continue

            ext = _match_allowed_release_extension(entry.name)
            label = _RELEASE_EXTENSION_LABELS.get(ext or "", "Release Package")
            artifact_id = f"{folder_name}--{entry.name}"
            downloads.append(
                ProjectDownloadItem(
                    id=artifact_id,
                    label=label,
                    kind="release_file",
                    filename=entry.name,
                    size_bytes=size_bytes,
                    download_url=(
                        f"/api/projects/{encoded_project}/download/{quote(artifact_id, safe='')}"
                    ),
                )
            )

    return downloads


def _summarize_project_tickets(
    project_name: str,
    tickets: TicketsOverviewPayload | None,
    crew: CrewRunsPayload | None,
) -> ProjectTicketsSummary:
    """Compute compact ticket counts and active running crew info for project_name."""
    counts = {
        "open": 0,
        "in_progress": 0,
        "in_review": 0,
        "blocked": 0,
        "done": 0,
    }
    total = 0

    if tickets and tickets.tickets:
        for ticket in tickets.tickets:
            if ticket.project != project_name:
                continue
            total += 1
            if ticket.status in counts:
                counts[ticket.status] += 1

    active_crews: list[ProjectActiveCrew] = []
    if crew and crew.runs:
        for run in crew.runs:
            if run.status == "running" and run.project == project_name:
                active_crews.append(
                    ProjectActiveCrew(
                        crew_id=run.crew_id,
                        ticket_key=run.ticket_key,
                        stage=run.current_stage,
                        title=run.title,
                    )
                )

    return ProjectTicketsSummary(
        total=total,
        open=counts["open"],
        in_progress=counts["in_progress"],
        in_review=counts["in_review"],
        blocked=counts["blocked"],
        done=counts["done"],
        active_crew=active_crews[0] if active_crews else None,
        active_crews=active_crews,
    )


_MAX_PROJECT_DOC_BYTES = 65536


def _read_optional_project_text(
    project_dir: Path,
    filename: str,
    *,
    max_bytes: int = _MAX_PROJECT_DOC_BYTES,
) -> str | None:
    """Safely read a top-level UTF-8 text file (VERSION, README.md, CHANGELOG.md)."""
    candidate = project_dir / filename
    if candidate.is_symlink() or not candidate.is_file():
        return None
    try:
        resolved = candidate.resolve()
        if not resolved.is_relative_to(project_dir.resolve()):
            return None
        raw = resolved.read_bytes()[:max_bytes]
        text = raw.decode("utf-8", errors="replace").strip()
        return text or None
    except OSError:
        return None


def _extract_project_version(project_dir: Path) -> str | None:
    """Read SemVer string from VERSION file (first line) if present."""
    raw = _read_optional_project_text(project_dir, "VERSION", max_bytes=128)
    if not raw:
        return None
    first_line = raw.splitlines()[0].strip()
    if not first_line or len(first_line) > 32:
        return None
    return first_line if first_line.lower().startswith("v") else f"v{first_line}"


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

    is_git_repo = (project_dir / ".git").exists()
    branch: str | None = None
    dirty = False
    dirty_files_count = 0
    project_last_commit: ProjectLastCommit | None = None
    if is_git_repo:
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
    project_dir = _resolve_project_dir(settings.workspace_dir, project_name)
    if not (project_dir / ".git").exists():
        raise ProjectOverviewError(400, f"Project '{project_name}' is not a Git repository.")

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

    diff_res = _run_git(project_dir, ["diff", "HEAD"], timeout)
    if diff_res and diff_res.returncode == 0 and diff_res.stdout.strip():
        parts.append(diff_res.stdout.rstrip())
    else:
        unstaged = _run_git(project_dir, ["diff"], timeout)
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
    project_dir = _resolve_project_dir(settings.workspace_dir, project_name)
    if not (project_dir / ".git").exists():
        raise ProjectOverviewError(400, f"Project '{project_name}' is not a Git repository.")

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
