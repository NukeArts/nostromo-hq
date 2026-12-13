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
