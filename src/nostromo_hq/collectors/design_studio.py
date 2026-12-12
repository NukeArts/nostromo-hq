"""Collector 11: Project Design Studio configuration, safe ref uploads, and UI Designer chat."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import re
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as default_email_policy
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

from nostromo_hq.collectors.tickets import TicketsServiceError, create_ticket
from nostromo_hq.collectors.uber_agent import (
    MAX_UPLOAD_BYTES,
    UberAgentError,
    _atomic_write_bytes,
    _drain_stream_bounded,
    _resolve_agy_binary,
    _sanitize_inline_text,
    _terminate_process_group,
    detect_image_format,
    parse_upload_request_bytes,
)
from nostromo_hq.collectors.workspaces import (
    ProjectOverviewError,
    _resolve_project_dir,
    _validate_project_name,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    DesignBrandProposal,
    DesignBrandSaveRequest,
    DesignBrandSaveResponse,
    DesignChatRequest,
    DesignChatResponse,
    DesignMode,
    DesignRefDeleteResponse,
    DesignRefImage,
    DesignTheme,
    ProjectDesignConfig,
    TicketSummary,
)

logger = logging.getLogger(__name__)

MAX_BRAND_FILE_BYTES = 128 * 1024  # 128 KiB cap for BRAND.md reads
MAX_REF_IMAGES = 24
DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS = 45.0
MAX_CHAT_STDOUT_BYTES = 1024 * 1024  # 1 MiB safety cap on agy stdout

_REF_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.(png|jpg|jpeg|webp)$", re.I)
_STEM_SANITIZE_RE = re.compile(r"[^a-z0-9_-]+")
_HEX_COLOR_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.DOTALL)
_KV_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?([a-zA-Z0-9_ -]{2,32})(?:\*\*)?\s*:\s*`?([^`\r\n]+?)`?\s*$"
)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.I)

_MEDIA_TYPE_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_EXT_TO_CANONICAL_MEDIA: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_ALLOWED_DECLARED_MIMES: dict[str, str | None] = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/webp": "image/webp",
    "application/octet-stream": None,
}

MOOD_PRESET_DEFAULTS: dict[str, dict[str, Any]] = {
    "crisp-light-editorial": {
        "label": "Crisp Light Editorial",
        "default_theme": "light",
        "palette_hexes": ["#FAFAF8", "#FFFFFF", "#171717", "#B84A27"],
        "typography": "Newsreader / Inter (sharp serif headlines, clean sans body)",
        "mood_summary": (
            "Airy off-white editorial surface with high-contrast ink and warm vermilion accent."
        ),
        "style_rules": [
            "Generous whitespace with crisp 1px hairlines and minimal drop shadows",
            "Reserve terracotta accent strictly for primary actions and active indicators",
            "Use editorial serif for display headings and 15px readable sans for body copy",
            "Keep WCAG AA >= 4.5:1 contrast across all text, badges, and controls",
        ],
    },
    "warm-club-brand-shop": {
        "label": "Warm Club / Brand Shop",
        "default_theme": "light",
        "palette_hexes": ["#F7F2EA", "#FFFDF9", "#1E1915", "#1F5E4B"],
        "typography": "Fraunces / Plus Jakarta Sans (warm expressive serif + geometric sans)",
        "mood_summary": (
            "Tactile cream parchment surfaces paired with deep espresso ink and forest green."
        ),
        "style_rules": [
            "Lead with warm cream canvas and soft paper cards with subtle warm borders",
            "Pair deep forest green primary CTAs with quiet cream secondary controls",
            "Keep card corners gently rounded (10px panel / 6px controls) and never crowded",
            "Ensure crisp >= 4.5:1 contrast for body copy and muted captions",
        ],
    },
    "bold-industrial": {
        "label": "Bold Industrial",
        "default_theme": "dark",
        "palette_hexes": ["#111315", "#1A1E22", "#F2F4F7", "#E86A17"],
        "typography": "Space Grotesk / JetBrains Mono (technical neo-grotesk + monospace)",
        "mood_summary": (
            "Utilitarian graphite chassis with high-visibility safety orange focal accents."
        ),
        "style_rules": [
            "Structure layouts with disciplined grid lines and tabular monospace numerals",
            "Keep radii tight and machined (6px panels, 4px controls) with uniform strokes",
            "Limit high-visibility orange strictly to one primary CTA and active focus state",
            "Maintain clear luminance separation between canvas, cards, and interactive borders",
        ],
    },
    "minimal-consumer-app": {
        "label": "Minimal Consumer App",
        "default_theme": "light",
        "palette_hexes": ["#F6F8FB", "#FFFFFF", "#111827", "#2563EB"],
        "typography": "Inter / Inter (clean humanist sans with clear weight hierarchy)",
        "mood_summary": (
            "Calm, focused consumer interface with bright neutral cards and confident blue accent."
        ),
        "style_rules": [
            "Surface only 3-5 highest-signal actions per screen using progressive disclosure",
            "Use soft neutral elevation and subtle borders instead of heavy visual chrome",
            "Keep interactive tap targets >= 36px with obvious hover and keyboard focus rings",
            "Use a single cobalt accent for primary actions and keep secondary buttons quiet",
        ],
    },
    "playful-retro": {
        "label": "Playful / Retro",
        "default_theme": "light",
        "palette_hexes": ["#FFF9EC", "#FFFFFF", "#1E1B2E", "#D9386B"],
        "typography": "Outfit / DM Sans (friendly geometric display + crisp body sans)",
        "mood_summary": (
            "Cheerful sunlit cream canvas with bold ink outlines and punchy berry accents."
        ),
        "style_rules": [
            "Use tactile crisp borders and subtle offset depth without cluttering readability",
            "Balance playful berry highlights with calm neutral reading surfaces",
            "Keep badge counts disciplined (<= 3 chips per card) with matching rounded corners",
            "Preserve WCAG AA >= 4.5:1 contrast on all buttons, pills, and form inputs",
        ],
    },
    "dark-studio": {
        "label": "Dark Studio",
        "default_theme": "dark",
        "palette_hexes": ["#0D0F14", "#161A22", "#F1F5F9", "#7C6AF6"],
        "typography": "Sora / Inter (refined modern sans with crisp low-glare dark hierarchy)",
        "mood_summary": (
            "Deep obsidian studio canvas with subtle slate elevation and electric iris accent."
        ),
        "style_rules": [
            "Layer obsidian canvas, charcoal panels, and fine borders to avoid muddy dark surfaces",
            "Use iris violet sparingly for primary CTA and active highlights",
            "Keep primary text crisp off-white (#F1F5F9) and secondary text >= 4.5:1 readable",
            "Keep all dialogs viewport-bounded with clean internal scroll and zero overflow",
        ],
    },
}

DesignChatRunner = Callable[[list[str], Path, float], Awaitable[str] | str]


class DesignStudioError(Exception):
    """Domain error mapped cleanly to HTTP responses in FastAPI routes."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _resolve_safe_project(workspace_dir: Path, project_name: str) -> tuple[str, Path]:
    """Validate project name and resolve project directory strictly within workspace_dir."""
    try:
        safe_name = _validate_project_name(project_name)
        project_dir = _resolve_project_dir(workspace_dir, safe_name)
    except ProjectOverviewError as exc:
        raise DesignStudioError(exc.status_code, exc.detail) from exc
    return safe_name, project_dir


def _resolve_design_dir(project_dir: Path, *, create: bool = False) -> Path | None:
    """Resolve <project>/.design strictly without following symlinks."""
    project_root = project_dir.resolve()
    design_dir = project_root / ".design"
    if design_dir.is_symlink():
        raise DesignStudioError(400, "Symlinked .design directory is not allowed.")
    if not design_dir.exists():
        if not create:
            return None
        try:
            design_dir.mkdir(parents=False, exist_ok=True)
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to create .design directory: {exc}") from exc
    if not design_dir.is_dir():
        raise DesignStudioError(400, "Invalid .design path: expected a directory.")
    try:
        resolved = design_dir.resolve()
    except (OSError, RuntimeError) as exc:
        raise DesignStudioError(400, "Invalid .design directory.") from exc
    if resolved.parent != project_root or not resolved.is_relative_to(project_root):
        raise DesignStudioError(400, "Invalid .design directory scope.")
    return resolved


def _resolve_refs_dir(project_dir: Path, *, create: bool = False) -> Path | None:
    """Resolve <project>/.design/refs strictly without following symlinks."""
    design_dir = _resolve_design_dir(project_dir, create=create)
    if design_dir is None:
        return None
    refs_dir = design_dir / "refs"
    if refs_dir.is_symlink():
        raise DesignStudioError(400, "Symlinked .design/refs directory is not allowed.")
    if not refs_dir.exists():
        if not create:
            return None
        try:
            refs_dir.mkdir(parents=False, exist_ok=True)
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to create .design/refs directory: {exc}") from exc
    if not refs_dir.is_dir():
        raise DesignStudioError(400, "Invalid .design/refs path: expected a directory.")
    try:
        resolved = refs_dir.resolve()
    except (OSError, RuntimeError) as exc:
        raise DesignStudioError(400, "Invalid .design/refs directory.") from exc
    if resolved.parent != design_dir or not resolved.is_relative_to(project_dir.resolve()):
        raise DesignStudioError(400, "Invalid .design/refs directory scope.")
    return resolved


def _parse_brand_metadata(markdown_text: str) -> tuple[DesignMode, DesignTheme, bool]:
    """Parse mode, default_theme, and user_theme_switch from BRAND.md content."""
    meta: dict[str, str] = {}
    frontmatter_match = _FRONTMATTER_RE.match(markdown_text)
    if frontmatter_match:
        for line in frontmatter_match.group(1).splitlines():
            kv = _KV_LINE_RE.match(line)
            if kv:
                key = kv.group(1).strip().lower().replace(" ", "_").replace("-", "_")
                meta[key] = kv.group(2).strip().strip("\"'").lower()

    # Also inspect the first 35 lines for clean bullet metadata (e.g. `- **Mode:** pragmatic`).
    for line in markdown_text.splitlines()[:35]:
        kv = _KV_LINE_RE.match(line)
        if kv:
            key = kv.group(1).strip().lower().replace(" ", "_").replace("-", "_")
            if key not in meta and key in {"mode", "default_theme", "user_theme_switch", "theme"}:
                meta[key] = kv.group(2).strip().strip("\"'").lower()

    raw_mode = meta.get("mode", "")
    raw_theme = meta.get("default_theme") or meta.get("theme") or ""
    raw_switch = meta.get("user_theme_switch", "")

    if raw_mode == "pragmatic":
        default_theme: DesignTheme = "light" if raw_theme.startswith("light") else "dark"
        return ("pragmatic", default_theme, True)

    default_theme = "light" if raw_theme.startswith("light") else "dark"
    user_theme_switch = raw_switch not in {"false", "0", "no", "off"}
    return ("custom", default_theme, user_theme_switch)


def build_pragmatic_light_brand_markdown() -> str:
    """Return canonical minimal BRAND.md selecting Pragmatic mode with Light default."""
    return (
        "---\n"
        "mode: pragmatic\n"
        "default_theme: light\n"
        "user_theme_switch: true\n"
        "---\n\n"
        "# Project Design Mode: Pragmatic (Light Default)\n\n"
        "This project uses the **Nostromo Pragmatic Design System** with **Light** as its "
        "initial default theme.\n\n"
        "- **Mode:** `pragmatic`\n"
        "- **Default Theme:** `light`\n"
        "- **User Theme Switch:** `true` (persisted Dark/Light toggle with zero-flash load)\n"
    )


def _normalize_custom_brand_markdown(markdown: str, default_theme: DesignTheme) -> str:
    """Ensure Custom BRAND.md frontmatter explicitly persists mode=custom and default_theme."""
    text = markdown.strip()
    match = _FRONTMATTER_RE.match(text)
    if match:
        raw_lines = match.group(1).splitlines()
        body = text[match.end() :].lstrip("\r\n")
        updated_lines: list[str] = []
        has_mode = False
        has_default_theme = False
        for line in raw_lines:
            kv = _KV_LINE_RE.match(line)
            if kv:
                key = kv.group(1).strip().lower().replace(" ", "_").replace("-", "_")
                if key == "mode":
                    if not has_mode:
                        updated_lines.append("mode: custom")
                        has_mode = True
                    continue
                if key in {"default_theme", "theme"}:
                    if not has_default_theme:
                        updated_lines.append(f"default_theme: {default_theme}")
                        has_default_theme = True
                    continue
            updated_lines.append(line)
        if not has_mode:
            updated_lines.insert(0, "mode: custom")
        if not has_default_theme:
            insert_idx = 1 if updated_lines and updated_lines[0] == "mode: custom" else 0
            updated_lines.insert(insert_idx, f"default_theme: {default_theme}")
        frontmatter = "---\n" + "\n".join(updated_lines) + "\n---"
        return f"{frontmatter}\n\n{body}\n" if body else f"{frontmatter}\n"

    return (
        "---\n"
        "mode: custom\n"
        f"default_theme: {default_theme}\n"
        "user_theme_switch: true\n"
        "---\n\n"
        f"{text}\n"
    )


def summarize_project_design(project_dir: Path) -> tuple[DesignMode, DesignTheme]:
    """Passive, non-raising design mode summary for WorkspaceProject and ProjectOverview."""
    try:
        project_root = project_dir.resolve()
        design_dir = project_root / ".design"
        if design_dir.is_symlink() or not design_dir.is_dir():
            return ("pragmatic", "dark")
        if not design_dir.resolve().is_relative_to(project_root):
            return ("pragmatic", "dark")
        brand_file = design_dir / "BRAND.md"
        if brand_file.is_symlink() or not brand_file.is_file():
            return ("pragmatic", "dark")
        resolved_brand = brand_file.resolve()
        if not resolved_brand.is_relative_to(design_dir.resolve()):
            return ("pragmatic", "dark")
        raw = resolved_brand.read_bytes()[:MAX_BRAND_FILE_BYTES]
        text = raw.decode("utf-8", errors="replace")
        mode, default_theme, _switch = _parse_brand_metadata(text)
        return (mode, default_theme)
    except OSError as exc:
        logger.debug("Skipping design summary for %s: %s", project_dir, exc)
        return ("pragmatic", "dark")


def _validate_ref_filename(filename: str) -> str:
    """Validate a strict safe image basename for .design/refs/."""
    if not isinstance(filename, str) or not filename:
        raise DesignStudioError(400, "Invalid reference image filename.")
    if (
        filename.startswith(".")
        or ".." in filename
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in filename)
        or not _REF_FILENAME_RE.fullmatch(filename)
    ):
        raise DesignStudioError(400, "Invalid reference image filename.")
    return filename


def _build_ref_url(project_name: str, filename: str) -> str:
    return f"/api/projects/{quote(project_name, safe='')}/design/refs/{quote(filename, safe='')}"


def _list_refs_in_dir(project_name: str, refs_dir: Path | None) -> list[DesignRefImage]:
    """Safely enumerate allowlisted non-symlink image files inside .design/refs/."""
    if refs_dir is None or not refs_dir.is_dir():
        return []
    refs_root = refs_dir.resolve()
    items: list[DesignRefImage] = []
    try:
        entries = sorted(refs_root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        logger.warning("Failed to list .design/refs in %s: %s", refs_dir, exc)
        return []

    for entry in entries:
        if len(items) >= MAX_REF_IMAGES:
            break
        if entry.is_symlink() or not entry.is_file():
            continue
        if not _REF_FILENAME_RE.fullmatch(entry.name):
            continue
        try:
            resolved = entry.resolve()
            if resolved.parent != refs_root:
                continue
            stat_result = resolved.stat()
            updated_at = (
                datetime.fromtimestamp(stat_result.st_mtime)
                .astimezone()
                .isoformat(timespec="seconds")
            )
            media_type = _MEDIA_TYPE_BY_EXT.get(resolved.suffix.lower())
            if not media_type:
                continue
        except (OSError, RuntimeError):
            continue
        items.append(
            DesignRefImage(
                filename=entry.name,
                url=_build_ref_url(project_name, entry.name),
                media_type=media_type,
                size_bytes=stat_result.st_size,
                updated_at=updated_at,
            )
        )
    return items


def get_project_design(settings: DashboardSettings, project_name: str) -> ProjectDesignConfig:
    """Read current design mode, BRAND.md content, and saved ref images for project_name."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    design_dir = _resolve_design_dir(project_dir, create=False)
    refs_dir = _resolve_refs_dir(project_dir, create=False) if design_dir is not None else None
    refs = _list_refs_in_dir(safe_name, refs_dir)

    if design_dir is None:
        return ProjectDesignConfig(
            project=safe_name,
            mode="pragmatic",
            default_theme="dark",
            user_theme_switch=True,
            has_brand_file=False,
            brand_markdown="",
            refs=refs,
        )

    brand_path = design_dir / "BRAND.md"
    if brand_path.is_symlink():
        raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
    if not brand_path.exists():
        return ProjectDesignConfig(
            project=safe_name,
            mode="pragmatic",
            default_theme="dark",
            user_theme_switch=True,
            has_brand_file=False,
            brand_markdown="",
            refs=refs,
        )
    if not brand_path.is_file():
        raise DesignStudioError(400, "Invalid .design/BRAND.md path.")

    try:
        resolved_brand = brand_path.resolve()
        if resolved_brand.parent != design_dir or not resolved_brand.is_relative_to(
            project_dir.resolve()
        ):
            raise DesignStudioError(400, "Invalid .design/BRAND.md scope.")
        raw = resolved_brand.read_bytes()[:MAX_BRAND_FILE_BYTES]
        markdown = raw.decode("utf-8", errors="replace")
    except DesignStudioError:
        raise
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to read .design/BRAND.md: {exc}") from exc

    mode, default_theme, user_theme_switch = _parse_brand_metadata(markdown)
    return ProjectDesignConfig(
        project=safe_name,
        mode=mode,
        default_theme=default_theme,
        user_theme_switch=user_theme_switch,
        has_brand_file=True,
        brand_markdown=markdown,
        refs=refs,
    )


def _validate_raw_upload_filename(filename: str | None) -> None:
    """Reject path-traversal or control characters in raw/URL-encoded upload filenames."""
    if not filename:
        return
    for candidate in (filename, unquote(filename)):
        if (
            "/" in candidate
            or "\\" in candidate
            or "\x00" in candidate
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate)
        ):
            raise DesignStudioError(400, "Invalid uploaded filename.")
        base = candidate.strip()
        if base in {".", ".."} or ".." in base:
            raise DesignStudioError(400, "Invalid uploaded filename.")


def _extract_upload_payload_and_mime(
    body: bytes,
    content_type: str | None,
    filename_header: str | None = None,
) -> tuple[bytes, str | None, str | None]:
    """Extract (data, original_name, declared_mime) from multipart or raw binary upload."""
    ct = (content_type or "").strip()
    if ct.lower().startswith("multipart/form-data"):
        header_block = f"Content-Type: {ct}\r\nMIME-Version: 1.0\r\n\r\n".encode(
            "latin-1", errors="ignore"
        )
        try:
            msg = BytesParser(policy=default_email_policy).parsebytes(header_block + body)
        except Exception as exc:
            raise DesignStudioError(400, "Malformed multipart upload payload.") from exc
        if not msg.is_multipart():
            raise DesignStudioError(400, "Malformed multipart upload payload.")

        fallback: tuple[bytes, str | None, str | None] | None = None
        for part in msg.iter_parts():
            disposition = part.get_content_disposition()
            part_name = part.get_param("name", header="content-disposition")
            part_filename = part.get_filename()
            part_mime = (part.get_content_type() or "").strip().lower() or None
            # Email parser defaults to text/plain when a part has no explicit Content-Type header.
            if part.get("Content-Type") is None:
                part_mime = None
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            if part_filename or part_name in {"file", "image", "screenshot", "ref"}:
                return (payload, part_filename, part_mime)
            if disposition == "form-data" and fallback is None:
                fallback = (payload, None, part_mime)
        if fallback is not None:
            return fallback
        raise DesignStudioError(400, "Missing uploaded reference image.")

    _validate_raw_upload_filename(filename_header)
    try:
        data, original_name = parse_upload_request_bytes(
            body,
            content_type=content_type,
            filename_header=filename_header,
        )
    except UberAgentError as exc:
        raise DesignStudioError(exc.status_code, exc.detail) from exc
    raw_mime = ct.split(";", 1)[0].strip().lower() if ct else None
    return (data, original_name, raw_mime)


def _validate_declared_mime_and_extension(
    declared_mime: str | None,
    original_name: str | None,
    detected_media_type: str,
) -> None:
    """Reject fake/polyglot MIME headers and misleading file extensions."""
    if declared_mime:
        if declared_mime not in _ALLOWED_DECLARED_MIMES:
            raise DesignStudioError(
                400,
                f"Unsupported MIME type '{declared_mime}'. Only PNG, JPEG, and WebP are allowed.",
            )
        expected_mime = _ALLOWED_DECLARED_MIMES[declared_mime]
        if expected_mime is not None and expected_mime != detected_media_type:
            raise DesignStudioError(
                400,
                "Uploaded file content does not match its declared MIME type.",
            )

    if original_name:
        _validate_raw_upload_filename(original_name)
        base = original_name.strip()
        suffix = Path(base).suffix.lower()
        if suffix:
            if suffix not in _EXT_TO_CANONICAL_MEDIA:
                raise DesignStudioError(
                    400,
                    f"Unsupported file extension '{suffix}'. Only PNG, JPEG, and WebP are allowed.",
                )
            if _EXT_TO_CANONICAL_MEDIA[suffix] != detected_media_type:
                raise DesignStudioError(
                    400,
                    "Uploaded file extension does not match its image content.",
                )


def _build_safe_ref_filename(original_name: str | None, verified_ext: str) -> str:
    """Build a collision-resistant sanitized filename using the magic-byte-verified extension."""
    stem = "ref"
    if original_name:
        raw_stem = Path(original_name).stem.lower()
        cleaned = _STEM_SANITIZE_RE.sub("-", raw_stem).strip("-_")
        if cleaned:
            stem = cleaned[:40].rstrip("-_") or "ref"
    return f"{stem}-{uuid.uuid4().hex[:8]}{verified_ext}"


def save_project_design_ref(
    settings: DashboardSettings,
    project_name: str,
    body: bytes,
    *,
    content_type: str | None,
    filename_header: str | None = None,
) -> DesignRefImage:
    """Validate and atomically store a PNG/JPEG/WebP ref image under <project>/.design/refs/."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    data, original_name, declared_mime = _extract_upload_payload_and_mime(
        body,
        content_type=content_type,
        filename_header=filename_header,
    )

    if not data:
        raise DesignStudioError(400, "Uploaded image is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DesignStudioError(
            400,
            f"Uploaded image exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB.",
        )

    detected = detect_image_format(data)
    if detected is None:
        raise DesignStudioError(
            400,
            "Unsupported image format. Only PNG, JPEG, and WebP images are allowed.",
        )
    verified_ext, detected_media_type = detected
    _validate_declared_mime_and_extension(declared_mime, original_name, detected_media_type)

    refs_dir = _resolve_refs_dir(project_dir, create=True)
    if refs_dir is None:
        raise DesignStudioError(500, "Unable to initialize .design/refs directory.")

    existing = _list_refs_in_dir(safe_name, refs_dir)
    if len(existing) >= MAX_REF_IMAGES:
        raise DesignStudioError(
            400,
            f"Maximum of {MAX_REF_IMAGES} reference images reached. Remove one before uploading.",
        )

    filename = _build_safe_ref_filename(original_name, verified_ext)
    target = refs_dir / filename
    if target.is_symlink():
        raise DesignStudioError(400, "Symlinked destination file is not allowed.")

    try:
        _atomic_write_bytes(target, data)
        stat_result = target.stat()
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to save reference image: {exc}") from exc

    updated_at = (
        datetime.fromtimestamp(stat_result.st_mtime).astimezone().isoformat(timespec="seconds")
    )
    return DesignRefImage(
        filename=filename,
        url=_build_ref_url(safe_name, filename),
        media_type=detected_media_type,
        size_bytes=stat_result.st_size,
        updated_at=updated_at,
    )


def resolve_project_design_ref(
    settings: DashboardSettings,
    project_name: str,
    filename: str,
) -> tuple[Path, str]:
    """Resolve an allowlisted ref image in .design/refs/, rejecting symlinks and traversal."""
    _safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    safe_filename = _validate_ref_filename(filename)

    refs_dir = _resolve_refs_dir(project_dir, create=False)
    if refs_dir is None:
        raise DesignStudioError(404, "Reference image not found.")

    candidate = refs_dir / safe_filename
    if candidate.is_symlink():
        raise DesignStudioError(400, "Symlinked reference image is not allowed.")
    if not candidate.exists():
        raise DesignStudioError(404, "Reference image not found.")
    if not candidate.is_file():
        raise DesignStudioError(400, "Invalid reference image target.")

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise DesignStudioError(404, "Reference image not found.") from exc

    if resolved.parent != refs_dir or not resolved.is_relative_to(project_dir.resolve()):
        raise DesignStudioError(400, "Reference image path escapes project scope.")

    media_type = _MEDIA_TYPE_BY_EXT.get(resolved.suffix.lower())
    if not media_type:
        raise DesignStudioError(400, "Unsupported reference image format.")
    return (resolved, media_type)


def delete_project_design_ref(
    settings: DashboardSettings,
    project_name: str,
    filename: str,
) -> DesignRefDeleteResponse:
    """Safely delete an allowlisted ref image from <project>/.design/refs/."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    resolved, _media_type = resolve_project_design_ref(settings, safe_name, filename)
    try:
        resolved.unlink()
    except FileNotFoundError as exc:
        raise DesignStudioError(404, "Reference image not found.") from exc
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to delete reference image: {exc}") from exc

    refs_dir = _resolve_refs_dir(project_dir, create=False)
    return DesignRefDeleteResponse(
        deleted=resolved.name,
        refs=_list_refs_in_dir(safe_name, refs_dir),
    )


def save_project_brand(
    settings: DashboardSettings,
    project_name: str,
    payload: DesignBrandSaveRequest,
) -> DesignBrandSaveResponse:
    """Atomically save or reset <project>/.design/BRAND.md and optionally queue a restyle ticket."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)

    if payload.mode == "pragmatic" and payload.default_theme == "dark":
        design_dir = _resolve_design_dir(project_dir, create=False)
        if design_dir is not None:
            brand_path = design_dir / "BRAND.md"
            if brand_path.is_symlink():
                raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
            if brand_path.exists():
                if not brand_path.is_file():
                    raise DesignStudioError(400, "Invalid .design/BRAND.md path.")
                try:
                    brand_path.unlink()
                except OSError as exc:
                    raise DesignStudioError(
                        500, f"Failed to remove .design/BRAND.md: {exc}"
                    ) from exc
    elif payload.mode == "pragmatic" and payload.default_theme == "light":
        design_dir = _resolve_design_dir(project_dir, create=True)
        if design_dir is None:
            raise DesignStudioError(500, "Unable to initialize .design directory.")
        brand_path = design_dir / "BRAND.md"
        if brand_path.is_symlink():
            raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
        if brand_path.exists() and not brand_path.is_file():
            raise DesignStudioError(400, "Invalid .design/BRAND.md path.")
        content = build_pragmatic_light_brand_markdown()
        try:
            _atomic_write_bytes(brand_path, content.encode("utf-8"))
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to save .design/BRAND.md: {exc}") from exc
    else:
        markdown = payload.brand_markdown.strip()
        if not markdown:
            raise DesignStudioError(
                400,
                "Brand brief Markdown must not be empty for Custom Design Studio mode.",
            )
        design_dir = _resolve_design_dir(project_dir, create=True)
        if design_dir is None:
            raise DesignStudioError(500, "Unable to initialize .design directory.")
        brand_path = design_dir / "BRAND.md"
        if brand_path.is_symlink():
            raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
        if brand_path.exists() and not brand_path.is_file():
            raise DesignStudioError(400, "Invalid .design/BRAND.md path.")
        normalized_markdown = _normalize_custom_brand_markdown(markdown, payload.default_theme)
        try:
            _atomic_write_bytes(brand_path, normalized_markdown.encode("utf-8"))
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to save .design/BRAND.md: {exc}") from exc

    updated_design = get_project_design(settings, safe_name)

    created_ticket: TicketSummary | None = None
    ticket_error: str | None = None
    if payload.create_restyle_ticket:
        mode_label = (
            "Custom Design Studio"
            if updated_design.mode == "custom"
            else f"Pragmatic · {updated_design.default_theme.title()}"
        )
        refs_note = (
            f" Reference screenshots in `.design/refs/`: "
            f"{', '.join(r.filename for r in updated_design.refs)}."
            if updated_design.refs
            else ""
        )
        brand_state = (
            "present" if updated_design.has_brand_file else "removed / pragmatic dark default"
        )
        description = (
            f"Restyle `{safe_name}` to follow its configured design direction.\n\n"
            f"- **Design Mode:** `{mode_label}`\n"
            f"- **Default Theme:** `{updated_design.default_theme}`\n"
            f"- **Brand File:** `{updated_design.brand_path}` ({brand_state})\n"
            f"{refs_note}\n"
        ).strip()
        try:
            created_ticket = create_ticket(
                settings,
                project=safe_name,
                title=f"Restyle {safe_name} using .design/BRAND.md",
                description=description,
                ticket_type="task",
            )
        except TicketsServiceError as exc:
            logger.warning(
                "Saved BRAND.md for %s, but failed to queue restyle ticket: %s",
                safe_name,
                exc.detail,
            )
            ticket_error = exc.detail

    return DesignBrandSaveResponse(
        design=updated_design,
        created_ticket=created_ticket,
        ticket_error=ticket_error,
    )


def _validate_example_urls(urls: list[str]) -> list[str]:
    """Validate user-supplied inspiration URLs strictly as http(s) metadata (never fetched)."""
    validated: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if len(cleaned) > 512 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
            raise DesignStudioError(400, f"Invalid example URL: {cleaned[:80]}")
        try:
            parsed = urlparse(cleaned)
            hostname = parsed.hostname
            _ = parsed.port
        except ValueError as exc:
            raise DesignStudioError(400, f"Invalid example URL: {cleaned[:80]}") from exc
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not hostname:
            raise DesignStudioError(
                400,
                f"Example URLs must use http:// or https:// with a valid host: {cleaned[:80]}",
            )
        if parsed.username or parsed.password:
            raise DesignStudioError(400, "Example URLs must not include embedded credentials.")
        if cleaned not in seen:
            seen.add(cleaned)
            validated.append(cleaned)
    return validated


def _normalize_hex_colors(raw_colors: Any, fallback: list[str]) -> list[str]:
    """Normalize a list of hex color codes into crisp uppercase #RRGGBB values."""
    normalized: list[str] = []
    candidates: list[str] = []
    if isinstance(raw_colors, list):
        candidates = [str(item) for item in raw_colors if isinstance(item, str)]
    elif isinstance(raw_colors, str):
        candidates = _HEX_COLOR_RE.findall(raw_colors)

    for token in candidates:
        match = _HEX_COLOR_RE.search(token.strip())
        if not match:
            continue
        hex_code = match.group(0).upper()
        if len(hex_code) == 4:
            hex_code = "#" + "".join(ch * 2 for ch in hex_code[1:])
        if hex_code not in normalized:
            normalized.append(hex_code)
        if len(normalized) >= 6:
            break
    return normalized if len(normalized) >= 2 else list(fallback)


def _preset_for_mood(mood: str, default_theme: DesignTheme) -> dict[str, Any]:
    """Resolve mood preset defaults by slug or label substring."""
    key = mood.strip().lower().replace(" ", "-").replace("/", "-").replace("--", "-")
    if key in MOOD_PRESET_DEFAULTS:
        return MOOD_PRESET_DEFAULTS[key]
    for slug, preset in MOOD_PRESET_DEFAULTS.items():
        if slug in key or preset["label"].lower() in mood.strip().lower():
            return preset
    if default_theme == "light":
        return MOOD_PRESET_DEFAULTS["minimal-consumer-app"]
    return MOOD_PRESET_DEFAULTS["dark-studio"]


def _synthesize_brand_markdown(
    *,
    project_name: str,
    mood_label: str,
    default_theme: DesignTheme,
    palette_hexes: list[str],
    typography: str,
    mood_summary: str,
    style_rules: list[str],
    example_urls: list[str],
    ref_filenames: list[str],
) -> str:
    """Build a crisp, ready-to-save .design/BRAND.md document from structured proposal fields."""
    swatches_line = ", ".join(f"`{hx}`" for hx in palette_hexes)
    rules_md = "\n".join(f"- {rule}" for rule in style_rules)
    lines = [
        "---",
        "mode: custom",
        f"default_theme: {default_theme}",
        "user_theme_switch: true",
        f"mood: {mood_label}",
        "---",
        "",
        f"# Brand Brief — {project_name}",
        "",
        f"> {mood_summary}",
        "",
        "## Palette",
        f"- **Core Swatches:** {swatches_line}",
        f"- **Default Lighting:** `{default_theme}`",
        "",
        "## Typography",
        f"- {typography}",
        "",
        "## Style Rules",
        rules_md or "- Maintain WCAG AA >= 4.5:1 contrast across all surfaces and controls.",
    ]
    if example_urls:
        lines.extend(["", "## Inspiration URLs (Metadata Only)"])
        lines.extend(f"- {url}" for url in example_urls)
    if ref_filenames:
        lines.extend(["", "## Reference Screenshots (`.design/refs/`)"])
        lines.extend(f"- `.design/refs/{name}`" for name in ref_filenames)
    return "\n".join(lines).strip() + "\n"


def _build_design_chat_prompt(
    *,
    project_name: str,
    payload: DesignChatRequest,
    validated_urls: list[str],
    ref_paths: list[Path],
) -> str:
    """Build a compact read-only UI Designer consultation prompt for agy."""
    preset = _preset_for_mood(payload.mood, payload.default_theme)
    mood_label = _sanitize_inline_text(payload.mood or preset["label"], max_len=80)
    vibe_note = _sanitize_inline_text(payload.vibe_note, max_len=400)

    lines = [
        "You are a concise, opinionated UI/Brand Designer consulting inside nostromo-hq.",
        "IMPORTANT: Read-only consultation only. Do NOT modify any files or fetch external URLs.",
        f"Project: {project_name}",
        f"Selected Mood: {mood_label}",
        f"Preferred Default Theme: {payload.default_theme}",
    ]
    if vibe_note:
        lines.append(f"User Vibe Note: {vibe_note}")
    if validated_urls:
        lines.append("Inspiration URLs (metadata reference only — do NOT browse/fetch):")
        lines.extend(f"- {u}" for u in validated_urls)
    if ref_paths:
        lines.append("Attached Reference Screenshots (you may inspect locally with read_file):")
        lines.extend(f"- {path}" for path in ref_paths)
    if payload.draft_brand.strip():
        lines.extend(["", "Current Draft BRAND.md:", payload.draft_brand.strip()[:6000]])

    if payload.messages:
        lines.append("")
        lines.append("Conversation History:")
        for msg in payload.messages[-10:]:
            role_label = "User" if msg.role == "user" else "UI Designer"
            content = _sanitize_inline_text(msg.content, max_len=1000)
            if content:
                lines.append(f"- {role_label}: {content}")

    lines.extend(
        [
            "",
            "Respond ONLY with a single JSON object (no surrounding commentary) matching:",
            "{",
            '  "reply": "2-4 crisp sentences addressing the user request and explaining choices",',
            '  "proposal": {',
            '    "palette_hexes": ["#Canvas", "#Surface", "#Ink", "#Accent"],',
            '    "typography": "Display / Body font pairing",',
            '    "mood_summary": "1-2 sentence aesthetic character summary",',
            '    "style_rules": ["Concise rule 1", "Concise rule 2", "Concise rule 3"],',
            '    "default_theme": "dark or light",',
            '    "brand_markdown": "Complete ready-to-save .design/BRAND.md with YAML '
            'frontmatter (mode: custom, default_theme: dark|light)"',
            "  }",
            "}",
        ]
    )
    return "\n".join(lines)


def _extract_json_dict(raw_output: str, *, _depth: int = 0) -> dict[str, Any] | None:
    """Extract a valid design proposal JSON object from raw agy stdout, unwrapping envelopes."""
    if _depth > 4:
        return None
    text = raw_output.strip()
    if not text:
        return None

    def _try_parse(candidate: str) -> dict[str, Any] | None:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _unwrap_or_validate(obj: dict[str, Any], depth: int) -> dict[str, Any] | None:
        if depth > 4:
            return None
        has_proposal = isinstance(obj.get("proposal"), dict)
        has_reply = isinstance(obj.get("reply"), str) and bool(obj["reply"].strip())
        if has_proposal or has_reply:
            return obj
        # Unwrap agy --output-format json wrapper if present.
        for key in ("result", "response", "text", "content", "output"):
            inner = obj.get(key)
            if isinstance(inner, dict):
                nested = _unwrap_or_validate(inner, depth + 1)
                if nested is not None:
                    return nested
            elif isinstance(inner, str) and inner.strip():
                nested = _extract_json_dict(inner, _depth=depth + 1)
                if nested is not None:
                    return nested
        return None

    top = _try_parse(text)
    if top is not None:
        return _unwrap_or_validate(top, _depth)

    for fence_match in _JSON_FENCE_RE.finditer(text):
        parsed_fence = _try_parse(fence_match.group(1))
        if parsed_fence is not None:
            valid = _unwrap_or_validate(parsed_fence, _depth + 1)
            if valid is not None:
                return valid

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed_slice = _try_parse(text[start : end + 1])
        if parsed_slice is not None:
            return _unwrap_or_validate(parsed_slice, _depth + 1)
    return None


def _parse_design_chat_output(
    raw_output: str,
    *,
    project_name: str,
    payload: DesignChatRequest,
    validated_urls: list[str],
    ref_filenames: list[str],
) -> DesignChatResponse:
    """Parse structured JSON from agy output, recovering cleanly from malformed/non-JSON output."""
    preset = _preset_for_mood(payload.mood, payload.default_theme)
    mood_label = _sanitize_inline_text(payload.mood or preset["label"], max_len=80)
    parsed = _extract_json_dict(raw_output)

    if parsed is not None:
        raw_reply = parsed.get("reply")
        reply = (
            raw_reply.strip()
            if isinstance(raw_reply, str) and raw_reply.strip()
            else "Updated your Brand Brief proposal based on your direction."
        )
        prop = parsed.get("proposal") if isinstance(parsed.get("proposal"), dict) else {}

        raw_theme = str(prop.get("default_theme") or payload.default_theme).strip().lower()
        theme: DesignTheme = "light" if raw_theme == "light" else "dark"
        palette = _normalize_hex_colors(prop.get("palette_hexes"), preset["palette_hexes"])
        typography = (
            _sanitize_inline_text(prop.get("typography"), max_len=180) or preset["typography"]
        )
        mood_summary = (
            _sanitize_inline_text(prop.get("mood_summary"), max_len=360) or preset["mood_summary"]
        )

        raw_rules = prop.get("style_rules")
        style_rules: list[str] = []
        if isinstance(raw_rules, list):
            for rule in raw_rules[:8]:
                cleaned = _sanitize_inline_text(rule, max_len=200)
                if cleaned:
                    style_rules.append(cleaned)
        if not style_rules:
            style_rules = list(preset["style_rules"])

        raw_md = prop.get("brand_markdown")
        brand_markdown = (
            raw_md.strip() + "\n"
            if isinstance(raw_md, str) and raw_md.strip()
            else _synthesize_brand_markdown(
                project_name=project_name,
                mood_label=mood_label,
                default_theme=theme,
                palette_hexes=palette,
                typography=typography,
                mood_summary=mood_summary,
                style_rules=style_rules,
                example_urls=validated_urls,
                ref_filenames=ref_filenames,
            )
        )
        return DesignChatResponse(
            reply=reply,
            proposal=DesignBrandProposal(
                palette_hexes=palette,
                typography=typography,
                mood_summary=mood_summary,
                style_rules=style_rules,
                default_theme=theme,
                brand_markdown=brand_markdown,
            ),
            used_fallback=False,
        )

    # Graceful fallback recovery when agy returns plain text or malformed JSON.
    unwrapped_text = raw_output.strip()
    try:
        envelope = json.loads(unwrapped_text)
        if isinstance(envelope, dict):
            for key in ("result", "response", "text", "content"):
                if isinstance(envelope.get(key), str) and envelope[key].strip():
                    unwrapped_text = envelope[key].strip()
                    break
    except json.JSONDecodeError:
        pass

    clean_reply = _sanitize_inline_text(unwrapped_text, max_len=480)
    if not clean_reply:
        clean_reply = (
            "The UI Designer returned an unstructured reply; kept your current brief structured "
            "using the selected mood preset."
        )

    palette = _normalize_hex_colors(unwrapped_text, preset["palette_hexes"])
    theme = payload.default_theme
    typography = preset["typography"]
    mood_summary = (
        _sanitize_inline_text(payload.vibe_note, max_len=240)
        if payload.vibe_note.strip()
        else preset["mood_summary"]
    )
    style_rules = list(preset["style_rules"])
    brand_markdown = (
        payload.draft_brand.strip() + "\n"
        if payload.draft_brand.strip()
        else _synthesize_brand_markdown(
            project_name=project_name,
            mood_label=mood_label,
            default_theme=theme,
            palette_hexes=palette,
            typography=typography,
            mood_summary=mood_summary,
            style_rules=style_rules,
            example_urls=validated_urls,
            ref_filenames=ref_filenames,
        )
    )
    return DesignChatResponse(
        reply=clean_reply,
        proposal=DesignBrandProposal(
            palette_hexes=palette,
            typography=typography,
            mood_summary=mood_summary,
            style_rules=style_rules,
            default_theme=theme,
            brand_markdown=brand_markdown,
        ),
        used_fallback=True,
    )


async def _default_design_chat_subprocess_runner(
    argv: list[str],
    cwd: Path,
    timeout_seconds: float,
) -> str:
    """Execute read-only agy consultation asynchronously with bounded output and timeout."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )

    async def _collect() -> tuple[bytes, bytes, int]:
        stdout_task = (
            asyncio.create_task(_drain_stream_bounded(proc.stdout, max_bytes=MAX_CHAT_STDOUT_BYTES))
            if proc.stdout is not None
            else None
        )
        stderr_task = (
            asyncio.create_task(_drain_stream_bounded(proc.stderr, max_bytes=16384))
            if proc.stderr is not None
            else None
        )
        try:
            stdout_bytes = await stdout_task if stdout_task is not None else b""
            stderr_bytes = await stderr_task if stderr_task is not None else b""
            returncode = await proc.wait()
            return (stdout_bytes, stderr_bytes, returncode)
        finally:
            for task in (stdout_task, stderr_task):
                if task is not None and not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task

    try:
        stdout_bytes, stderr_bytes, returncode = await asyncio.wait_for(
            _collect(),
            timeout=timeout_seconds,
        )
    except TimeoutError as exc:
        await _terminate_process_group(proc)
        raise TimeoutError("UI Designer consultation timed out.") from exc
    except asyncio.CancelledError:
        await _terminate_process_group(proc)
        raise
    finally:
        if proc.returncode is None:
            await _terminate_process_group(proc)

    if returncode != 0:
        err_text = _sanitize_inline_text(
            stderr_bytes.decode("utf-8", errors="replace"),
            max_len=240,
        )
        raise RuntimeError(
            f"UI Designer consultation failed (exit {returncode})"
            + (f": {err_text}" if err_text else ".")
        )

    return stdout_bytes.decode("utf-8", errors="replace")


async def run_design_chat(
    settings: DashboardSettings,
    project_name: str,
    payload: DesignChatRequest,
    *,
    runner: DesignChatRunner | None = None,
    timeout_seconds: float = DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
) -> DesignChatResponse:
    """Validate wizard state and run a fast read-only UI Designer consultation via agy."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    validated_urls = _validate_example_urls(payload.example_urls)

    ref_paths: list[Path] = []
    validated_ref_names: list[str] = []
    seen_refs: set[str] = set()
    for raw_ref in payload.ref_filenames:
        if raw_ref in seen_refs:
            continue
        seen_refs.add(raw_ref)
        try:
            resolved_ref, _media = resolve_project_design_ref(settings, safe_name, raw_ref)
        except DesignStudioError as exc:
            # Missing or invalid ref filename in chat request is a 400 client validation error.
            raise DesignStudioError(
                400,
                f"Invalid or missing reference image '{raw_ref}'.",
            ) from exc
        ref_paths.append(resolved_ref)
        validated_ref_names.append(resolved_ref.name)

    prompt = _build_design_chat_prompt(
        project_name=safe_name,
        payload=payload,
        validated_urls=validated_urls,
        ref_paths=ref_paths,
    )

    if runner is not None:
        agy_bin = settings.agy_bin or "agy"
    else:
        try:
            agy_bin = _resolve_agy_binary(settings)
        except UberAgentError as exc:
            raise DesignStudioError(exc.status_code, exc.detail) from exc

    timeout_int = max(5, int(round(timeout_seconds)))
    argv = [
        agy_bin,
        "-p",
        prompt,
        "--mode",
        "plan",
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--print-timeout",
        f"{timeout_int}s",
    ]

    try:
        if runner is not None:
            result = runner(argv, project_dir, timeout_seconds)
            raw_output = (
                await asyncio.wait_for(result, timeout=timeout_seconds)
                if inspect.isawaitable(result)
                else str(result)
            )
        else:
            raw_output = await _default_design_chat_subprocess_runner(
                argv,
                project_dir,
                timeout_seconds,
            )
    except (TimeoutError, subprocess.TimeoutExpired) as exc:
        raise DesignStudioError(
            504,
            "UI Designer consultation timed out. Retry or continue editing your draft brief.",
        ) from exc
    except DesignStudioError:
        raise
    except Exception as exc:
        logger.warning("Design Studio chat error for %s: %s", safe_name, exc)
        raise DesignStudioError(
            502,
            _sanitize_inline_text(str(exc), max_len=260) or "UI Designer consultation failed.",
        ) from exc

    return _parse_design_chat_output(
        raw_output,
        project_name=safe_name,
        payload=payload,
        validated_urls=validated_urls,
        ref_filenames=validated_ref_names,
    )
