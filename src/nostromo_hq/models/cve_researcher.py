"""Pydantic schemas for Supply-Chain CVE & Security Advisory Researcher (TKT-0143)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from nostromo_hq.models.dependencies import DependencyEcosystem

CveSeverity = Literal["critical", "high", "medium", "low", "unknown"]
CveScanStatus = Literal["idle", "running", "ok", "error"]
CveScanTrigger = Literal["manual", "scheduled", "chain"]
CveWatchdogCadence = Literal["6h", "daily_03", "weekly"]


class CveSourceCitation(BaseModel):
    """Validated HTTPS web source citation attached to every CVE/advisory finding."""

    label: str
    url: str
    kind: str = "advisory"
    domain: str = ""
    source_type: str = "OSV.dev"
    fetched_at: str = ""


class CveVisitedSource(BaseModel):
    """Bounded record of a web source fetched or checked during a CVE research run."""

    url: str
    label: str
    host: str
    status_code: int | None = None
    bytes_read: int = 0
    duration_ms: int = 0
    cache_hit: bool = False
    checked_at: str = ""


class CveFinding(BaseModel):
    """Single supply-chain CVE/advisory finding mapped to affected fleet packages & projects."""

    id: str
    aliases: list[str] = Field(default_factory=list)
    ecosystem: DependencyEcosystem
    package: str
    normalized_name: str
    installed_versions: list[str] = Field(default_factory=list)
    fixed_version: str | None = None
    severity: CveSeverity = "unknown"
    cvss_score: float | None = None
    summary: str = ""
    details: str = ""
    projects: list[str] = Field(default_factory=list)
    manifests: list[str] = Field(default_factory=list)
    sources: list[CveSourceCitation] = Field(default_factory=list)
    published_at: str | None = None
    modified_at: str | None = None
    is_new: bool = False
    ticket_id: str | None = None


class CveSeverityCounts(BaseModel):
    """Counts of CVE findings grouped by normalized severity."""

    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    unknown: int = 0
    total: int = 0


class CveWatchdogSchedule(BaseModel):
    """Systemd user timer status and cadence configuration for scheduled CVE scans."""

    unit_name: str = "nostromo-cve-watch.timer"
    installed: bool = False
    enabled: bool = False
    active: bool = False
    cadence: CveWatchdogCadence = "daily_03"
    cadence_label: str = "Daily 03:00"
    on_calendar: str = "*-*-* 03:00:00"
    next_run_at: str | None = None
    last_run_at: str | None = None
    overnight_enabled: bool = False


class CveResearcherStatusPayload(BaseModel):
    """Response payload for GET /api/dependencies/cve-status and persisted report."""

    status: CveScanStatus = "idle"
    running: bool = False
    trigger: CveScanTrigger = "manual"
    started_at: str | None = None
    finished_at: str | None = None
    last_scanned_at: str | None = None
    duration_seconds: float | None = None
    phase: str = "Idle"
    current_url: str | None = None
    current_activity: str | None = None
    visited_sources: list[CveVisitedSource] = Field(default_factory=list)
    ecosystems_scanned: list[str] = Field(default_factory=list)
    packages_scanned: int = 0
    projects_scanned: int = 0
    queries_sent: int = 0
    cache_hits: int = 0
    bytes_downloaded: int = 0
    max_run_download_bytes: int = 10 * 1024 * 1024
    max_response_bytes: int = 2 * 1024 * 1024
    cache_bytes: int = 0
    max_cache_bytes: int = 50 * 1024 * 1024
    report_bytes: int = 0
    max_report_bytes: int = 256 * 1024
    severity_counts: CveSeverityCounts = Field(default_factory=CveSeverityCounts)
    findings: list[CveFinding] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    schedule: CveWatchdogSchedule = Field(default_factory=CveWatchdogSchedule)
    report_path: str | None = None


class CveScanRequest(BaseModel):
    """Request payload for POST /api/dependencies/cve-scan."""

    model_config = ConfigDict(extra="forbid")

    trigger: CveScanTrigger = "manual"
    project: str | None = Field(default=None, max_length=128)
    force_refresh: bool = False


class CveTicketCreateRequest(BaseModel):
    """Request payload for POST /api/dependencies/cve-ticket."""

    model_config = ConfigDict(extra="forbid")

    finding_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list,
        max_length=200,
    )
    project: str | None = Field(default=None, max_length=128)
    overnight: bool = False


class CveTicketResultItem(BaseModel):
    """Single created, reused, or failed upgrade ticket record."""

    finding_id: str
    project: str
    package: str
    ticket_id: str = ""
    status: Literal["created", "reused", "error"]
    title: str
    detail: str = ""


class CveTicketCreateResponse(BaseModel):
    """Response payload for POST /api/dependencies/cve-ticket."""

    created_count: int = 0
    reused_count: int = 0
    error_count: int = 0
    items: list[CveTicketResultItem] = Field(default_factory=list)


class CveWatchdogUpdateRequest(BaseModel):
    """Request payload for POST /api/dependencies/cve-schedule."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    cadence: CveWatchdogCadence | None = None
    overnight_enabled: bool | None = None


class DriftRemediateRequest(BaseModel):
    """Request payload for POST /api/dependencies/remediate-drift."""

    model_config = ConfigDict(extra="forbid")

    package: str = Field(min_length=1, max_length=180)
    ecosystem: DependencyEcosystem
    target_version: str | None = Field(default=None, max_length=120)
    projects: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list,
        max_length=200,
    )
    overnight: bool = False


class DriftRemediateItem(BaseModel):
    """Single created, reused, or failed version-drift alignment ticket record."""

    project: str
    current_version: str
    target_version: str
    manifest: str = ""
    ticket_id: str = ""
    status: Literal["created", "reused", "error"]
    title: str
    detail: str = ""


class DriftRemediateResponse(BaseModel):
    """Response payload for POST /api/dependencies/remediate-drift."""

    package: str
    ecosystem: DependencyEcosystem
    target_version: str
    created_count: int = 0
    reused_count: int = 0
    error_count: int = 0
    items: list[DriftRemediateItem] = Field(default_factory=list)
