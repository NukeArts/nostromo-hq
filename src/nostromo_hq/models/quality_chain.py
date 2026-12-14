"""Pydantic models for the commit-aware Outer Quality Chain (Refactor -> Security -> CVE)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

QualityChainStageStatus = Literal["pending", "running", "done", "failed", "skipped"]
QualityChainStageName = Literal["refactor", "security", "cve"]
QualityChainStateStage = Literal[
    "idle",
    "refactor",
    "security",
    "cve",
    "clean",
    "failed",
    "stopped",
    "skipped_clean",
]
QualityChainTrigger = Literal["manual", "overnight", "post_ship"]
QualityChainSeverity = Literal["high", "medium", "low"]


class QualityChainStageInfo(BaseModel):
    """Per-stage execution telemetry inside a project's Quality Chain."""

    status: QualityChainStageStatus = "pending"
    started_at: str | None = None
    finished_at: str | None = None
    rounds: int = 0
    bounces: int = 0
    summary: str | None = None


class QualityChainStages(BaseModel):
    """Ordered stage timeline for Refactor -> Security -> CVE Watch."""

    refactor: QualityChainStageInfo = Field(default_factory=QualityChainStageInfo)
    security: QualityChainStageInfo = Field(default_factory=QualityChainStageInfo)
    cve: QualityChainStageInfo = Field(default_factory=QualityChainStageInfo)


class QualityChainItem(BaseModel):
    """Normalized Quality Chain state for a single workspace project."""

    project: str
    running: bool = False
    stage: QualityChainStateStage = "idle"
    force: bool = False
    trigger: QualityChainTrigger = "manual"
    head_commit: str | None = None
    last_clean_refactor_commit: str | None = None
    last_clean_security_commit: str | None = None
    last_clean_chain_commit: str | None = None
    is_head_clean: bool = False
    stages: QualityChainStages = Field(default_factory=QualityChainStages)
    started_at: str | None = None
    updated_at: str | None = None
    finished_at: str | None = None
    last_error: str | None = None
    resume_on_restart: bool = False
    cross_check: bool = False


class QualityChainsPayload(BaseModel):
    """Aggregated response for GET /api/quality-chains."""

    chains: list[QualityChainItem] = Field(default_factory=list)
    active_count: int = 0
    total_count: int = 0
    generated_at: str = ""


class QualityChainStartRequest(BaseModel):
    """Optional JSON body for POST /api/projects/{project}/quality-chain/start."""

    force: bool = False
    trigger: QualityChainTrigger = "manual"
    target_severity: QualityChainSeverity = "medium"
    max_rounds: int = Field(default=3, ge=1, le=5)
    cross_check: bool = Field(default=False, strict=True)


class QualityChainOvernightRequest(BaseModel):
    """Optional JSON body for POST /api/quality-chains/run-overnight."""

    max_concurrent: int = Field(default=1, ge=1, le=4)
    force: bool = False
    target_severity: Literal["medium", "low"] = "medium"


class QualityChainOvernightResponse(BaseModel):
    """Summary returned by POST /api/quality-chains/run-overnight."""

    started: list[str] = Field(default_factory=list)
    skipped_clean: list[str] = Field(default_factory=list)
    skipped_busy: list[str] = Field(default_factory=list)
    queued: list[str] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
