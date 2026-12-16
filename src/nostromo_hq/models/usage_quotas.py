"""Pydantic response schemas for the Usage & Quotas modal (TKT-0219)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from nostromo_hq.models._types import CollectorStatus

UsageWindow = Literal["1h", "6h", "24h", "7d"]
EffortLevel = Literal["minimal", "low", "medium", "high", "xhigh", "default"]
QuotaSeverity = Literal["ok", "warn", "danger"]
QuotaStatus = Literal["ok", "unavailable", "error"]
CrewPrimaryPool = Literal["gemini", "claude", "openai", "mixed", "idle"]
ModelPool = Literal["gemini", "claude", "openai", "other"]


class QuotaBucket(BaseModel):
    """Single live account quota limit parsed from `agy usage` or Codex rate limits."""

    provider_group: str
    window_label: str
    remaining_pct: int = Field(ge=0, le=100)
    used_pct: int = Field(ge=0, le=100)
    resets_at: str | None = None
    severity: QuotaSeverity


class QuotaSnapshot(BaseModel):
    """Live quota snapshot returned by `agy usage` with cache/fallback metadata."""

    status: QuotaStatus
    fetched_at: str | None = None
    cached: bool = False
    error: str | None = None
    buckets: list[QuotaBucket] = Field(default_factory=list)


class CrewUsageRow(BaseModel):
    """Aggregated token consumption for a single Crew slot or IDE / Other."""

    crew_id: str
    active: bool = False
    active_ticket_key: str | None = None
    primary_pool: CrewPrimaryPool = "idle"
    sessions: int = Field(default=0, ge=0)
    tickets_count: int = Field(default=0, ge=0)
    turns: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cache_hit_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    share_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    models_used: list[str] = Field(default_factory=list)
    pool_tokens: dict[str, int] = Field(default_factory=dict)


class ModelUsageRow(BaseModel):
    """Aggregated token consumption for a single LLM model identifier."""

    model: str
    pool: ModelPool
    turns: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    share_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class ModelEffortUsageEntry(BaseModel):
    """Aggregated token consumption grouped by (base_model, effort)."""

    base_model: str
    pool: ModelPool
    effort: EffortLevel = "default"
    turns: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cache_hit_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    share_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class TicketUsageRow(BaseModel):
    """Aggregated token consumption for a single tracked ticket."""

    ticket_key: str
    project: str | None = None
    crew_id: str | None = None
    turns: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    models_used: list[str] = Field(default_factory=list)


class PoolSummary(BaseModel):
    """Aggregated token share for a provider pool (Gemini, Claude, OpenAI Codex, Other)."""

    pool: str
    label: str
    turns: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    share_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class UsageQuotasPayload(BaseModel):
    """Response schema for GET /api/usage-quotas."""

    status: CollectorStatus
    window: UsageWindow
    generated_at: str
    quota: QuotaSnapshot
    totals: dict[str, int | float] = Field(default_factory=dict)
    pools: list[PoolSummary] = Field(default_factory=list)
    crews: list[CrewUsageRow] = Field(default_factory=list)
    models: list[ModelUsageRow] = Field(default_factory=list)
    model_effort: list[ModelEffortUsageEntry] = Field(default_factory=list)
    top_tickets: list[TicketUsageRow] = Field(default_factory=list)
