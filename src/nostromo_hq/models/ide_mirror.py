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
    bridge_armed: bool = False
    bridge_armed_at: str | None = None
    messages: list[IdeLiveMessage] = Field(default_factory=list)
    available_sessions: list[IdeLiveSessionSummary] = Field(default_factory=list)
    error: str | None = None


class IdeHandoffRequest(BaseModel):
    """Optional request payload for POST /api/uber-agent/handoff-from-ide."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: str | None = Field(default=None, max_length=128)


class UberToIdeHandoffPayload(BaseModel):
    """Response model for GET /api/uber-agent/handoff-to-ide."""

    available: bool = False
    conversation_id: str | None = None
    updated_at: str | None = None
    total_messages: int = Field(default=0, ge=0)
    new_messages_count: int = Field(default=0, ge=0)
    since_message_id: str | None = None
    last_message_id: str | None = None
    is_delta: bool = False
    touched_tickets: list[str] = Field(default_factory=list)
    attachment_paths: list[str] = Field(default_factory=list)
    handoff_markdown: str = ""
    summary: str = ""


class UberToIdeSyncAckRequest(BaseModel):
    """Request payload for POST /api/uber-agent/handoff-to-ide/ack."""

    model_config = ConfigDict(extra="forbid")

    last_message_id: str = Field(min_length=1, max_length=128)
    ide_conversation_id: str | None = Field(default=None, max_length=128)


class IdeBridgeSendRequest(BaseModel):
    """Request payload for POST /api/uber-agent/ide-live/send."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=8000)


class IdeBridgeSendResponse(BaseModel):
    """Response payload for POST /api/uber-agent/ide-live/send."""

    ok: bool = True
    id: str
    conversation_id: str
    timestamp: str
    woke_listener: bool = False
    queued: bool = True
