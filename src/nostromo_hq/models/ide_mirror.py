"""Pydantic schemas for Antigravity IDE Live Mirror & 1-Click Continue handoff."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from nostromo_hq.models.agents import UberAgentStep

IdeLiveStatus = Literal["running", "idle", "unavailable"]


class IdeLiveSessionSummary(BaseModel):
    """Lightweight metadata for a recent Antigravity IDE conversation."""

    conversation_id: str
    snippet: str = ""
    updated_at: str | None = None
    size_bytes: int = Field(default=0, ge=0)
    status: Literal["running", "idle"] = "idle"


class IdeLiveMessage(BaseModel):
    """Single parsed user or assistant turn mirrored from an IDE transcript."""

    id: str
    role: Literal["user", "assistant"]
    content: str = ""
    timestamp: str | None = None
    steps: list[UberAgentStep] = Field(default_factory=list)


class IdeLiveSessionPayload(BaseModel):
    """Response model for GET /api/uber-agent/ide-live."""

    available: bool = False
    status: IdeLiveStatus = "unavailable"
    conversation_id: str | None = None
    session_title: str = ""
    updated_at: str | None = None
    activity_ticker: str | None = None
    messages: list[IdeLiveMessage] = Field(default_factory=list)
    available_sessions: list[IdeLiveSessionSummary] = Field(default_factory=list)
    error: str | None = None


class IdeHandoffRequest(BaseModel):
    """Optional request payload for POST /api/uber-agent/handoff-from-ide."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: str | None = Field(default=None, max_length=128)
