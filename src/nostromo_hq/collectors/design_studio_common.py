"""Shared constants, brand markdown helpers, and path resolution for Design Studio."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from nostromo_hq.collectors._file_io import read_bounded_text
from nostromo_hq.collectors.workspaces import (
    ProjectOverviewError,
    _resolve_project_dir,
    _validate_project_name,
)
from nostromo_hq.models import (
    DesignMode,
    DesignRefImage,
    DesignTheme,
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
        text, _ = read_bounded_text(resolved_brand, MAX_BRAND_FILE_BYTES)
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
