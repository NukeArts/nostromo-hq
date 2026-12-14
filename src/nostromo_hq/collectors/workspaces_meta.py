"""Project metadata, service detection, release downloads, and ticket summary helpers."""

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
from pathlib import Path
from types import ModuleType
from urllib.parse import quote

from nostromo_hq.models import (
    CrewRunsPayload,
    ProjectActiveCrew,
    ProjectDownloadItem,
    ProjectServiceStatus,
    ProjectTicketsSummary,
    TicketsOverviewPayload,
)

logger = logging.getLogger(__name__)


class ProjectOverviewError(Exception):
    """Raised when a project overview or download request is invalid or missing."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _get_ws_mod() -> ModuleType:
    import nostromo_hq.collectors.workspaces as _ws

    return _ws


def _get_subprocess() -> ModuleType:
    return _get_ws_mod().subprocess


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
        proc = _get_subprocess().run(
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
        with _get_ws_mod().socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            sock_ip = sock.getsockname()[0]
        return _pick_lan_ipv4(sock_ip)
    except OSError:
        return None


def _collect_project_service(project_name: str, timeout: float) -> ProjectServiceStatus | None:
    """Inspect systemctl --user status for <project_name>.service."""
    service_name = f"{project_name}.service"
    try:
        proc = _get_subprocess().run(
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

            if len(collected) >= _get_ws_mod().MAX_EXTENSION_FILES:
                break
            if total_bytes + size > _get_ws_mod().MAX_EXTENSION_TOTAL_BYTES:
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
        with resolved.open("rb") as handle:
            raw = handle.read(max_bytes)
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
