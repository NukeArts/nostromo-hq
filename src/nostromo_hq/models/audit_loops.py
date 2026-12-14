"""Pydantic response schemas for the cross-project Autonomous Audit Loops Meta-View."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AuditLoopType = Literal["security", "refactor"]
AuditLoopPhase = Literal[
    "idle",
    "auditing",
    "fixing",
    "waiting_crews",
    "clean",
    "stopped",
    "stalled",
    "max_rounds_reached",
    "failed",
]


class AuditLoopHistoryEntry(BaseModel):
    """Per-round audit finding counts and dispatched fix ticket keys."""

    round: int = Field(ge=1)
    counts: dict[str, int] = Field(default_factory=dict)
    matching_count: int = Field(default=0, ge=0)
    ticket_keys: list[str] = Field(default_factory=list)


class AuditLoopCrewSlot(BaseModel):
    """Active Crew slot currently executing a remediation ticket for an audit loop."""

    crew_id: str
    ticket_key: str
    stage: str | None = None
    started_at: str | None = None


class AuditLoopItem(BaseModel):
    """Aggregated state for one Security Harden or Refactor Until Clean loop."""

    project: str
    loop_type: AuditLoopType
    running: bool = False
    phase: AuditLoopPhase = "idle"
    round: int = Field(default=0, ge=0)
    max_rounds: int = Field(default=3, ge=1)
    target_severity: str = "medium"
    history: list[AuditLoopHistoryEntry] = Field(default_factory=list)
    active_ticket_keys: list[str] = Field(default_factory=list)
    bounce_count: int = Field(default=0, ge=0)
    started_at: str | None = None
    updated_at: str | None = None
    finished_at: str | None = None
    friction_summary: str | None = None
    last_error: str | None = None
    active_crew_slots: list[AuditLoopCrewSlot] = Field(default_factory=list)


class AuditLoopsPayload(BaseModel):
    """Aggregated cross-project snapshot returned by GET /api/audit-loops."""

    loops: list[AuditLoopItem] = Field(default_factory=list)
    active_count: int = Field(default=0, ge=0)
    total_count: int = Field(default=0, ge=0)
    generated_at: str = ""
