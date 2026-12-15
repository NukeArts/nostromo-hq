"""Read-only allowlisted collector for Nostromo Guide TL;DR cards and Info Sheets."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from nostromo_hq.collectors.agent_specs import (
    AGENT_SPECS_ALLOWLIST,
    MAX_SPEC_BYTES,
    AgentSpecDefinition,
    AgentSpecItem,
    AgentSpecsPayload,
    collect_agent_spec,
    collect_agent_specs,
    is_valid_spec_id,
)
from nostromo_hq.config import DashboardSettings

__all__ = [
    "AGENT_SPECS_ALLOWLIST",
    "MAX_SHEET_BYTES",
    "MAX_SPEC_BYTES",
    "MAX_TLDR_CHARS",
    "AgentSpecDefinition",
    "AgentSpecItem",
    "AgentSpecsPayload",
    "ArchitectureSheetItem",
    "InfoGuidePayload",
    "InfoSheetDetail",
    "InfoSheetMeta",
    "QuickTldrCard",
    "SheetCategory",
    "collect_agent_spec",
    "collect_agent_specs",
    "collect_info_guide",
    "collect_info_sheet_detail",
    "is_valid_sheet_id",
    "is_valid_spec_id",
]

logger = logging.getLogger(__name__)

SheetCategory = Literal["playbook", "roles", "projects"]

MAX_SHEET_BYTES = 256 * 1024  # 256 KiB upper bound per Markdown sheet
MAX_TLDR_CHARS = 220

_SHEET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,95}$")
_ARCH_SHEET_RE = re.compile(r"^nostromo-sheet[A-Za-z0-9._-]*\.(?:jpg|jpeg|png)$", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WHITESPACE_RE = re.compile(r"\s+")
_SLUG_UNSAFE_RE = re.compile(r"[^a-z0-9_-]+")

# Allowlisted Playbook & Design System files under ~/.gemini
_PLAYBOOK_ALLOWLIST: tuple[tuple[str, str, str, str], ...] = (
    ("playbook-gemini", "GEMINI.md", "Nostromo Playbook (GEMINI.md)", "~/.gemini/GEMINI.md"),
    (
        "playbook-design-system",
        "workflows/design-system.md",
        "Pragmatic Design System",
        "~/.gemini/workflows/design-system.md",
    ),
)

# Allowlisted Agent Role Workflow files under ~/.gemini/workflows/
_ROLE_WORKFLOW_ALLOWLIST: tuple[tuple[str, str, str], ...] = (
    ("role-boss", "boss.md", "Boss Workflow"),
    ("role-ui-designer", "ui-designer.md", "UI-Designer Workflow"),
    ("role-dev", "dev.md", "Developer Workflow"),
    ("role-qa", "qa.md", "QA Workflow"),
    ("role-ui-grader", "ui-grader.md", "UI-Grader Workflow"),
    ("role-refactor-auditor", "refactor-auditor.md", "Refactor Auditor Workflow"),
    ("role-security-auditor", "security-auditor.md", "Security Auditor Workflow"),
    ("role-researcher", "researcher.md", "Researcher Workflow"),
    ("role-ui-design-checkup", "ui-design-checkup.md", "UI Design Checkup Workflow"),
)

# Friendly titles and captions for known printable A4 architecture sheets
_KNOWN_ARCH_SHEETS: dict[str, tuple[str, str]] = {
    "nostromo-sheet1-software-factory-a4.jpg": (
        "Software Factory Architecture (A4)",
        "End-to-end multi-agent pipeline: Boss, UI-Designer, Dev, QA, UI-Grader, and gates.",
    ),
    "nostromo-sheet2-minipc-architecture-a4.jpg": (
        "Mini-PC Host Architecture (A4)",
        "Local host topology: nostromo-hq, ticket tracker, rootless Podman, and LAN access.",
    ),
}


class QuickTldrCard(BaseModel):
    """Curated plain-English operational card shown in the Quick TL;DR tab."""

    id: str
    title: str
    category: str
    summary: str
    bullets: list[str] = Field(default_factory=list)


class ArchitectureSheetItem(BaseModel):
    """Printable A4 architecture diagram discovered in nostromo-meta screenshots."""

    id: str
    filename: str
    title: str
    caption: str
    image_url: str
    download_url: str
    updated_at: str | None = None
    size_bytes: int = 0


class InfoSheetMeta(BaseModel):
    """Metadata summary for one allowlisted live Markdown info sheet."""

    id: str
    title: str
    category: SheetCategory
    tldr: str
    source_label: str
    updated_at: str | None = None
    size_bytes: int = 0


class InfoSheetDetail(InfoSheetMeta):
    """Full allowlisted Markdown sheet including bounded UTF-8 content."""

    content_md: str


class InfoGuidePayload(BaseModel):
    """Top-level payload returned by GET /api/info-guide."""

    generated_at: str
    tldr_cards: list[QuickTldrCard] = Field(default_factory=list)
    architecture_sheets: list[ArchitectureSheetItem] = Field(default_factory=list)
    sheets: list[InfoSheetMeta] = Field(default_factory=list)


_CURATED_TLDR_CARDS: tuple[QuickTldrCard, ...] = (
    QuickTldrCard(
        id="crews-vs-audits",
        title="Crews vs. Standalone Audits",
        category="Workflows",
        summary=(
            "Ticketed Crews ship features on isolated worktrees; "
            "Standalone Audits scan repos on demand."
        ),
        bullets=[
            "Crews run Boss → UI-Designer → Dev → QA → UI-Grader on one ticket branch at a time.",
            (
                "Standalone Security, Refactor, and Dependency audits inspect full repos "
                "without blocking tickets."
            ),
            "Every Crew handoff writes structured artifacts under .agent-board/ before advancing.",
        ],
    ),
    QuickTldrCard(
        id="autopilot-overnight",
        title="Autopilot & Overnight Pool",
        category="Automation",
        summary=(
            "Autopilot dispatches open tickets automatically while respecting "
            "active Fan/Power limits."
        ),
        bullets=[
            (
                "Toggle Autopilot in Overview or Boss to keep idle crew slots fed "
                "from the ready queue."
            ),
            (
                "Mark lower-priority tickets for the Overnight Pool to batch "
                "unattended runs off-hours."
            ),
            "Use Bump / Unbump on any ticket to adjust dispatch priority immediately.",
        ],
    ),
    QuickTldrCard(
        id="uber-chat-ide-sync",
        title="Uber Chat & IDE Sync",
        category="Collaboration",
        summary="Persistent cross-project assistant in the side drawer with one-command IDE sync.",
        bullets=[
            (
                "Open Uber Agent anywhere with Ctrl+Shift+K (or Alt+A) to ask questions "
                "or capture screenshots."
            ),
            "Switch or archive chat sessions without losing prior project context.",
            (
                "Run /sync-uber inside Antigravity IDE to pull recent phone or HQ turns "
                "with a delta watermark."
            ),
        ],
    ),
    QuickTldrCard(
        id="fan-power-modes",
        title="Fan / Power Modes",
        category="Hardware",
        summary="Top-bar power presets immediately tune active crew capacity and CPU caps.",
        bullets=[
            "Quiet (Low): 1 crew · 2.5 cores — whisper-quiet operation for calls or night use.",
            "Balanced (Mid): 3 crews · 4.0 cores · 85°C thermal guard — everyday default.",
            "Full (High): 4 crews · all 6 cores uncapped — maximum parallel throughput.",
        ],
    ),
    QuickTldrCard(
        id="quality-health-quotas",
        title="Quality Chains, Health & Quotas",
        category="Operations",
        summary="Continuous repo posture checks paired with live token and quota visibility.",
        bullets=[
            "Quality Chains sequence Security, Refactor, and Dependency CVE sweeps per repository.",
            (
                "Click Quotas to inspect live agy & Codex headroom plus 6h / 24h / 7d "
                "token burn per crew."
            ),
            (
                "Header health badge and Overview metrics track CPU, RAM, thermals, "
                "and local services."
            ),
        ],
    ),
    QuickTldrCard(
        id="cli-shortcuts",
        title="Essential CLI & Shortcuts",
        category="Reference",
        summary=(
            "Fast keyboard shortcuts in the UI and standard commands across all workspace repos."
        ),
        bullets=[
            "UI keys: R refreshes data, Ctrl+Shift+K opens Uber Agent, Esc closes any open modal.",
            "Tickets CLI: tkt list, tkt show <TKT-ID>, and tkt comment for audit-trail updates.",
            "Python checks: uv run ruff check, uv run ruff format --check, and uv run pytest.",
        ],
    ),
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _mtime_iso(mtime: float) -> str:
    return datetime.fromtimestamp(mtime, tz=UTC).isoformat()


def _slugify(raw: str) -> str:
    slug = _SLUG_UNSAFE_RE.sub("-", raw.strip().lower()).strip("-_")
    return slug[:64] or "item"


def _is_within_any_root(resolved: Path, allowed_roots: tuple[Path, ...]) -> bool:
    return any(resolved.is_relative_to(root) for root in allowed_roots)


def _read_bounded_utf8(path: Path, allowed_roots: tuple[Path, ...]) -> tuple[str, int, str] | None:
    """Safely resolve and read a bounded UTF-8 text file strictly inside allowed_roots."""
    if not allowed_roots:
        return None
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None

    if not _is_within_any_root(resolved, allowed_roots):
        logger.debug("Rejected info-guide path outside allowlisted roots: %s -> %s", path, resolved)
        return None

    if not resolved.is_file():
        return None

    try:
        st = resolved.stat()
    except OSError:
        return None

    if st.st_size > MAX_SHEET_BYTES:
        logger.debug("Skipped oversized info-guide file (%d bytes): %s", st.st_size, resolved)
        return None

    try:
        with resolved.open("rb") as fh:
            raw = fh.read(MAX_SHEET_BYTES + 1)
    except OSError:
        return None

    if len(raw) > MAX_SHEET_BYTES:
        return None
    if b"\x00" in raw:
        logger.debug("Skipped binary info-guide file: %s", resolved)
        return None

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        logger.debug("Skipped non-UTF-8 info-guide file: %s", resolved)
        return None

    return text, len(raw), _mtime_iso(st.st_mtime)


def _clean_markdown_line(line: str) -> str:
    cleaned = _MD_IMAGE_RE.sub("", line)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"^\s*[-*+]\s+", "", cleaned)
    cleaned = re.sub(r"^\s*\d+\.\s+", "", cleaned)
    cleaned = re.sub(r"^\s*>\s*", "", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _truncate_tldr(text: str) -> str:
    if len(text) <= MAX_TLDR_CHARS:
        return text
    cut = text[: MAX_TLDR_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…" if cut else text[: MAX_TLDR_CHARS - 1] + "…"


def extract_tldr(markdown_text: str, fallback_title: str) -> str:
    """Extract a concise 1-2 sentence plain-English summary from Markdown."""
    lines = markdown_text.splitlines()

    # 1) Prefer an explicit ## TL;DR (or # TL;DR) section when present.
    tldr_lines: list[str] = []
    in_tldr = False
    in_fence = False
    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^#{1,3}\s+tl;dr\b", stripped, re.IGNORECASE):
            in_tldr = True
            continue
        if in_tldr:
            if stripped.startswith("#"):
                break
            if not stripped:
                if tldr_lines:
                    break
                continue
            cleaned = _clean_markdown_line(stripped)
            if cleaned:
                tldr_lines.append(cleaned)
                if len(" ".join(tldr_lines)) >= 160 or len(tldr_lines) >= 2:
                    break
    if tldr_lines:
        return _truncate_tldr(" ".join(tldr_lines))

    # 2) Fallback: first meaningful non-heading, non-fence paragraph.
    para_lines: list[str] = []
    in_fence = False
    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not stripped:
            if para_lines:
                break
            continue
        if stripped.startswith("#") or stripped.startswith("---") or stripped.startswith("==="):
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            continue
        cleaned = _clean_markdown_line(stripped)
        if not cleaned or len(cleaned) < 8:
            continue
        para_lines.append(cleaned)
        if len(" ".join(para_lines)) >= 160 or len(para_lines) >= 2:
            break

    if para_lines:
        return _truncate_tldr(" ".join(para_lines))
    return f"Reference documentation for {fallback_title}."


def _extract_heading_title(markdown_text: str, fallback: str) -> str:
    for raw_line in markdown_text.splitlines()[:25]:
        stripped = raw_line.strip()
        if stripped.startswith("# "):
            cleaned = _clean_markdown_line(stripped[2:])
            if cleaned:
                return cleaned[:96]
    return fallback


def _resolve_existing_roots(*paths: Path) -> tuple[Path, ...]:
    roots: list[Path] = []
    for path in paths:
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        if resolved.is_dir() and resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def _discover_architecture_sheets(settings: DashboardSettings) -> list[ArchitectureSheetItem]:
    """Safely discover nostromo-sheet*.jpg/.png inside nostromo-meta/.agent-board/screenshots."""
    try:
        workspace_root = settings.workspace_dir.resolve(strict=True)
    except OSError:
        return []
    if not workspace_root.is_dir():
        return []

    project_raw = settings.workspace_dir / "nostromo-meta"
    board_raw = project_raw / ".agent-board"
    screenshots_raw = board_raw / "screenshots"

    if project_raw.is_symlink() or board_raw.is_symlink() or screenshots_raw.is_symlink():
        return []

    try:
        screenshots_dir = screenshots_raw.resolve(strict=True)
    except OSError:
        return []

    if not screenshots_dir.is_dir() or not screenshots_dir.is_relative_to(workspace_root):
        return []

    items: list[ArchitectureSheetItem] = []
    try:
        entries = sorted(screenshots_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    for entry in entries:
        if entry.is_symlink():
            continue
        if not _ARCH_SHEET_RE.match(entry.name):
            continue
        try:
            resolved = entry.resolve(strict=True)
            st = resolved.stat()
        except OSError:
            continue
        if not resolved.is_file() or not resolved.is_relative_to(screenshots_dir):
            continue

        known = _KNOWN_ARCH_SHEETS.get(entry.name.lower())
        if known:
            title, caption = known
        else:
            stem = entry.stem.replace("-", " ").replace("_", " ").strip().title()
            title = stem or entry.name
            caption = "Printable Nostromo architecture reference sheet."

        url = f"/api/projects/nostromo-meta/screenshots/{entry.name}"
        items.append(
            ArchitectureSheetItem(
                id=f"arch-{_slugify(entry.stem)}",
                filename=entry.name,
                title=title,
                caption=caption,
                image_url=url,
                download_url=url,
                updated_at=_mtime_iso(st.st_mtime),
                size_bytes=st.st_size,
            )
        )

    return items


def _discover_sheets(settings: DashboardSettings) -> list[InfoSheetDetail]:
    """Build the ordered allowlisted catalog of live Markdown info sheets."""
    gemini_dir = settings.gemini_dir
    workspace_dir = settings.workspace_dir
    # Playbook and role workflow files in ~/.gemini may legitimately be symlinks into
    # ~/workspace/nostromo-meta/gemini/... so both roots are allowlisted for those entries.
    gemini_allowed_roots = _resolve_existing_roots(gemini_dir, workspace_dir)
    workspace_allowed_roots = _resolve_existing_roots(workspace_dir)

    sheets: list[InfoSheetDetail] = []
    seen_ids: set[str] = set()

    # 1. Playbook & Design System
    for sheet_id, rel_path, default_title, source_label in _PLAYBOOK_ALLOWLIST:
        result = _read_bounded_utf8(gemini_dir / rel_path, gemini_allowed_roots)
        if result is None:
            continue
        content, size_bytes, updated_at = result
        title = default_title
        sheets.append(
            InfoSheetDetail(
                id=sheet_id,
                title=title,
                category="playbook",
                tldr=extract_tldr(content, title),
                source_label=source_label,
                updated_at=updated_at,
                size_bytes=size_bytes,
                content_md=content,
            )
        )
        seen_ids.add(sheet_id)

    # 2. Agent Role Workflows
    workflows_dir = gemini_dir / "workflows"
    for sheet_id, filename, default_title in _ROLE_WORKFLOW_ALLOWLIST:
        result = _read_bounded_utf8(workflows_dir / filename, gemini_allowed_roots)
        if result is None:
            continue
        content, size_bytes, updated_at = result
        sheets.append(
            InfoSheetDetail(
                id=sheet_id,
                title=default_title,
                category="roles",
                tldr=extract_tldr(content, default_title),
                source_label=f"~/.gemini/workflows/{filename}",
                updated_at=updated_at,
                size_bytes=size_bytes,
                content_md=content,
            )
        )
        seen_ids.add(sheet_id)

    # 3. Workspace Project READMEs
    if workspace_allowed_roots:
        ws_root = workspace_allowed_roots[0]
        try:
            project_dirs = sorted(ws_root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            project_dirs = []

        for project_dir in project_dirs:
            if project_dir.name.startswith("."):
                continue
            try:
                resolved_project = project_dir.resolve(strict=True)
            except OSError:
                continue
            if not resolved_project.is_dir() or not resolved_project.is_relative_to(ws_root):
                continue

            readme_path = resolved_project / "README.md"
            result = _read_bounded_utf8(readme_path, (resolved_project,))
            if result is None:
                continue

            content, size_bytes, updated_at = result
            base_id = f"project-{_slugify(project_dir.name)}"
            sheet_id = base_id
            suffix = 2
            while sheet_id in seen_ids:
                sheet_id = f"{base_id}-{suffix}"
                suffix += 1
            seen_ids.add(sheet_id)

            heading = _extract_heading_title(content, project_dir.name)
            title = (
                f"{project_dir.name} — {heading}"
                if heading.lower() != project_dir.name.lower()
                and not heading.lower().startswith(project_dir.name.lower())
                else heading
            )
            sheets.append(
                InfoSheetDetail(
                    id=sheet_id,
                    title=title[:110],
                    category="projects",
                    tldr=extract_tldr(content, project_dir.name),
                    source_label=f"~/workspace/{project_dir.name}/README.md",
                    updated_at=updated_at,
                    size_bytes=size_bytes,
                    content_md=content,
                )
            )

    return sheets


def is_valid_sheet_id(sheet_id: str) -> bool:
    """Return True if sheet_id matches the strict allowlisted slug format."""
    return bool(sheet_id and _SHEET_ID_RE.match(sheet_id))


def collect_info_guide(settings: DashboardSettings) -> InfoGuidePayload:
    """Collect curated TL;DR cards, architecture sheets, and live Markdown sheet metadata."""
    sheets = _discover_sheets(settings)
    meta_list = [
        InfoSheetMeta(
            id=sheet.id,
            title=sheet.title,
            category=sheet.category,
            tldr=sheet.tldr,
            source_label=sheet.source_label,
            updated_at=sheet.updated_at,
            size_bytes=sheet.size_bytes,
        )
        for sheet in sheets
    ]
    return InfoGuidePayload(
        generated_at=_now_iso(),
        tldr_cards=list(_CURATED_TLDR_CARDS),
        architecture_sheets=_discover_architecture_sheets(settings),
        sheets=meta_list,
    )


def collect_info_sheet_detail(
    settings: DashboardSettings,
    sheet_id: str,
) -> InfoSheetDetail | None:
    """Return one allowlisted Markdown info sheet by ID, or None if not found."""
    if not is_valid_sheet_id(sheet_id):
        return None
    for sheet in _discover_sheets(settings):
        if sheet.id == sheet_id:
            return sheet
    return None
