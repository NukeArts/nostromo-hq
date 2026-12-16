"""Shared Literal aliases and validators for nostromo-hq Pydantic models."""

from __future__ import annotations

import math
from typing import Any, Literal

CollectorStatus = Literal["ok", "degraded", "unavailable"]
UptimeSource = Literal["host-pulse", "/proc/uptime"]
AgentRole = Literal["boss", "ui-designer", "dev", "qa", "ui-grader"]
WorkloadCategory = Literal["pytest", "chromium", "podman"]
CrewSource = Literal["ui", "autopilot", "cli"]
TicketStatus = Literal["open", "in_progress", "in_review", "blocked", "done"]
UberAgentStatus = Literal["idle", "running", "error"]
UberAgentRole = Literal["user", "assistant"]
SystemSpanState = Literal["busy_full", "busy_partial", "idle"]
DesignMode = Literal["pragmatic", "custom"]
DesignTheme = Literal["dark", "light"]
DesignArchetype = Literal[
    "swiss-hardware",
    "editorial-print",
    "neo-brutalist-poster",
    "japanese-minimal",
    "obsidian-instrument",
    "soft-sculptural",
    "cassette-futurism",
    "warm-atelier",
    "technical-blueprint",
    "custom",
    "",
]
DesignBoldness = Literal["restrained", "distinctive", "experimental"]
DesignComposition = Literal[
    "boxless-editorial",
    "floating-object",
    "asymmetric-split",
    "swiss-grid",
    "",
]
DesignShapeLanguage = Literal[
    "razor-sharp",
    "sculptural-organic",
    "machined-hardware",
    "borderless-flow",
    "",
]
DesignDepthAndShadow = Literal[
    "hard-offset",
    "warm-diffused",
    "recessed-tactile",
    "flat-hairline",
    "specular-glass",
    "",
]
DesignSurfaceMaterial = Literal[
    "matte-paper",
    "warm-ceramic",
    "brushed-chassis",
    "ink-print",
    "deep-obsidian",
    "hairline-flat",
    "matte-hardware",
    "layered-paper",
    "brutalist-ink",
    "",
]
DesignTypographyVoice = Literal[
    "editorial-serif-sans",
    "swiss-grotesk-mono",
    "sculptural-display",
    "poetic-serif",
    "technical-mono",
    "expressive-display",
    "",
]
DesignFleetRerunStatus = Literal["queued", "updated", "skipped", "error"]


def _reject_bool_uptime(value: Any) -> Any:
    """Reject boolean values before float coercion for uptime fields."""
    if isinstance(value, bool):
        raise ValueError("Uptime must be a numeric value, not a boolean")
    return value


def _validate_uptime_seconds(value: float | None) -> float | None:
    """Validate that an optional uptime value is finite and non-negative."""
    if value is None:
        return None
    if not math.isfinite(value) or value < 0.0:
        raise ValueError("Uptime seconds must be finite and >= 0")
    return value
