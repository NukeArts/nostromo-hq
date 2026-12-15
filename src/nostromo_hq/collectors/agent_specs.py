"""Allowlisted read-only collector for live nostromo agent Markdown specifications."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from nostromo_hq.config import DashboardSettings

logger = logging.getLogger(__name__)

MAX_SPEC_BYTES = 512 * 1024
_VALID_SPEC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


@dataclass(frozen=True, slots=True)
class AgentSpecDefinition:
    """Static metadata and allowlisted relative path for a single agent specification."""

    id: str
    label: str
    role_color: str
    tldr: str
    relative_path: str
    source_path: str


# Strict allowlist of the 12 live agent specifications in logical factory order.
AGENT_SPECS_ALLOWLIST: tuple[AgentSpecDefinition, ...] = (
    AgentSpecDefinition(
        id="global-rules",
        label="Global Rules",
        role_color="global",
        tldr=(
            "Core Python, Git, security, UI modularity, and ticket standards shared by all agents."
        ),
        relative_path="GEMINI.md",
        source_path="~/.gemini/GEMINI.md",
    ),
    AgentSpecDefinition(
        id="boss",
        label="Boss",
        role_color="boss",
        tldr=(
            "Plans work, writes specs, orchestrates crew handoffs, "
            "and squash-merges verified branches."
        ),
        relative_path="workflows/boss.md",
        source_path="~/.gemini/workflows/boss.md",
    ),
    AgentSpecDefinition(
        id="ui-designer",
        label="UI Designer",
        role_color="design",
        tldr=(
            "Defines layout, viewport budgets, design tokens, and visual "
            "acceptance checks before coding."
        ),
        relative_path="workflows/ui-designer.md",
        source_path="~/.gemini/workflows/ui-designer.md",
    ),
    AgentSpecDefinition(
        id="dev",
        label="Dev",
        role_color="dev",
        tldr=(
            "Implements specs on feature branches with deterministic tests, "
            "ruff hygiene, and clean handoffs."
        ),
        relative_path="workflows/dev.md",
        source_path="~/.gemini/workflows/dev.md",
    ),
    AgentSpecDefinition(
        id="qa",
        label="QA",
        role_color="qa",
        tldr=(
            "Verifies acceptance criteria, edge-case boundaries, security "
            "invariants, and regression tests."
        ),
        relative_path="workflows/qa.md",
        source_path="~/.gemini/workflows/qa.md",
    ),
    AgentSpecDefinition(
        id="ui-grader",
        label="UI Grader",
        role_color="grader",
        tldr=(
            "Audits live desktop and mobile viewports in Dark and Light themes "
            "against design checks."
        ),
        relative_path="workflows/ui-grader.md",
        source_path="~/.gemini/workflows/ui-grader.md",
    ),
    AgentSpecDefinition(
        id="security-auditor",
        label="Security Auditor",
        role_color="security",
        tldr=(
            "Reviews auth boundaries, injection surfaces, secret hygiene, and host-exposure risks."
        ),
        relative_path="workflows/security-auditor.md",
        source_path="~/.gemini/workflows/security-auditor.md",
    ),
    AgentSpecDefinition(
        id="refactor-auditor",
        label="Refactor Auditor",
        role_color="refactor",
        tldr=(
            "Identifies monoliths, duplicated code, and safe modularization "
            "opportunities without regressions."
        ),
        relative_path="workflows/refactor-auditor.md",
        source_path="~/.gemini/workflows/refactor-auditor.md",
    ),
    AgentSpecDefinition(
        id="researcher",
        label="Researcher",
        role_color="research",
        tldr=(
            "Investigates technical questions, upstream APIs, and codebase "
            "architecture to inform specs."
        ),
        relative_path="workflows/researcher.md",
        source_path="~/.gemini/workflows/researcher.md",
    ),
    AgentSpecDefinition(
        id="design-system",
        label="Design System",
        role_color="design-system",
        tldr=(
            "Shared Pragmatic dual-theme tokens, typography, spacing, "
            "and interactive UI guardrails."
        ),
        relative_path="workflows/design-system.md",
        source_path="~/.gemini/workflows/design-system.md",
    ),
    AgentSpecDefinition(
        id="design-checkup",
        label="Design Checkup",
        role_color="design-checkup",
        tldr=(
            "Runs holistic visual and ergonomic checkups across existing "
            "screens to catch polish drift."
        ),
        relative_path="workflows/ui-design-checkup.md",
        source_path="~/.gemini/workflows/ui-design-checkup.md",
    ),
    AgentSpecDefinition(
        id="lab-test",
        label="Lab Test",
        role_color="lab-test",
        tldr=(
            "Executes exploratory end-to-end lab scenarios and live host "
            "checks outside standard unit suites."
        ),
        relative_path="workflows/lab-test.md",
        source_path="~/.gemini/workflows/lab-test.md",
    ),
)

AGENT_SPECS_BY_ID: dict[str, AgentSpecDefinition] = {
    spec.id: spec for spec in AGENT_SPECS_ALLOWLIST
}


class AgentSpecItem(BaseModel):
    """Serialized agent specification entry with metadata and live Markdown content."""

    id: str
    label: str
    role_color: str
    tldr: str
    source_path: str
    available: bool = True
    content: str = ""
    error: str | None = None


class AgentSpecsPayload(BaseModel):
    """Response payload listing all allowlisted agent specifications in factory order."""

    specs: list[AgentSpecItem] = Field(default_factory=list)
    count: int = 0


def is_valid_spec_id(spec_id: str) -> bool:
    """Return True when ``spec_id`` matches the safe kebab-case identifier pattern."""
    return bool(_VALID_SPEC_ID_RE.fullmatch(spec_id))


def _read_allowlisted_spec_file(
    gemini_dir: Path,
    spec: AgentSpecDefinition,
) -> tuple[bool, str, str | None]:
    """Read an allowlisted ``.md`` spec file, resolving symlinks safely to regular ``.md`` files."""
    candidate = gemini_dir / spec.relative_path
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        logger.debug("Allowlisted spec %s not found at %s", spec.id, candidate)
        return False, "", f"Specification file is unavailable ({spec.source_path})."

    if not resolved.is_file():
        logger.warning("Allowlisted spec %s does not resolve to a regular file", spec.id)
        return False, "", f"Specification path is not a readable file ({spec.source_path})."

    if resolved.suffix.lower() != ".md":
        logger.warning("Allowlisted spec %s resolves to non-Markdown target", spec.id)
        return False, "", f"Specification target must be a Markdown file ({spec.source_path})."

    try:
        raw = resolved.read_bytes()
    except OSError:
        logger.warning("Failed to read allowlisted spec %s", spec.id)
        return False, "", f"Unable to read specification file ({spec.source_path})."

    if len(raw) > MAX_SPEC_BYTES:
        logger.warning("Allowlisted spec %s exceeds %d byte limit", spec.id, MAX_SPEC_BYTES)
        return False, "", f"Specification file exceeds size limit ({spec.source_path})."

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        logger.warning("Allowlisted spec %s is not valid UTF-8", spec.id)
        return False, "", f"Specification file is not valid UTF-8 ({spec.source_path})."

    return True, text, None


def collect_agent_spec(settings: DashboardSettings, spec_id: str) -> AgentSpecItem | None:
    """Collect a single allowlisted agent spec by ID, returning None if not allowlisted."""
    spec = AGENT_SPECS_BY_ID.get(spec_id)
    if spec is None:
        return None
    available, content, error = _read_allowlisted_spec_file(settings.gemini_dir, spec)
    return AgentSpecItem(
        id=spec.id,
        label=spec.label,
        role_color=spec.role_color,
        tldr=spec.tldr,
        source_path=spec.source_path,
        available=available,
        content=content,
        error=error,
    )


def collect_agent_specs(settings: DashboardSettings) -> AgentSpecsPayload:
    """Collect all 12 allowlisted agent specifications in logical factory order."""
    items: list[AgentSpecItem] = []
    for spec in AGENT_SPECS_ALLOWLIST:
        available, content, error = _read_allowlisted_spec_file(settings.gemini_dir, spec)
        items.append(
            AgentSpecItem(
                id=spec.id,
                label=spec.label,
                role_color=spec.role_color,
                tldr=spec.tldr,
                source_path=spec.source_path,
                available=available,
                content=content,
                error=error,
            )
        )
    return AgentSpecsPayload(specs=items, count=len(items))
