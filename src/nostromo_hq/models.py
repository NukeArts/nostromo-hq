"""Pydantic response schemas for nostromo-hq API endpoints."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

CollectorStatus = Literal["ok", "degraded", "unavailable"]
UptimeSource = Literal["host-pulse", "/proc/uptime"]
AgentRole = Literal["boss", "ui-designer", "dev", "qa", "ui-grader"]
WorkloadCategory = Literal["pytest", "chromium", "podman"]
CrewSource = Literal["ui", "autopilot", "cli"]
TicketStatus = Literal["open", "in_progress", "in_review", "blocked", "done"]
UberAgentStatus = Literal["idle", "running", "error"]
UberAgentRole = Literal["user", "assistant"]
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


class HealthResponse(BaseModel):
    """Response model for GET /api/health."""

    status: Literal["ok"] = "ok"
    service: str = "nostromo-hq"
    timestamp: str
    git_commit: str | None = None


class CpuMetrics(BaseModel):
    """Host CPU load and task counts reported by host-pulse."""

    load_1m: float
    load_5m: float
    load_15m: float
    running_tasks: int
    total_tasks: int
    cpu_count: int


class MemoryMetrics(BaseModel):
    """Host memory usage reported by host-pulse."""

    total_bytes: int
    used_bytes: int
    available_bytes: int
    free_bytes: int
    used_percent: float


class DiskMetrics(BaseModel):
    """Root filesystem usage reported by host-pulse."""

    mount: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_percent: float


class CgroupMetrics(BaseModel):
    """Cgroup v2 limits and current usage reported by host-pulse."""

    available: bool
    path: str | None = None
    memory_current_bytes: int | None = None
    memory_max_bytes: int | None = None
    memory_high_bytes: int | None = None
    memory_used_percent: float | None = None
    cpu_max_quota_us: int | None = None
    cpu_max_period_us: int | None = None
    cpu_max_cores: float | None = None
    pids_current: int | None = None
    pids_max: int | None = None


class HostPulseUptime(BaseModel):
    """Optional nested host uptime payload from host-pulse --format json."""

    uptime_seconds: float | None = None
    seconds: float | None = None

    @field_validator("uptime_seconds", "seconds", mode="before")
    @classmethod
    def _no_bool(cls, value: Any) -> Any:
        return _reject_bool_uptime(value)

    @field_validator("uptime_seconds", "seconds", mode="after")
    @classmethod
    def _finite_non_negative(cls, value: float | None) -> float | None:
        return _validate_uptime_seconds(value)

    def resolved_seconds(self) -> float | None:
        """Return the first present uptime value in seconds."""
        if self.uptime_seconds is not None:
            return self.uptime_seconds
        return self.seconds


class HostPulseSnapshot(BaseModel):
    """Validated JSON payload emitted by host-pulse --format json."""

    cpu: CpuMetrics
    memory: MemoryMetrics
    disk: DiskMetrics
    cgroup: CgroupMetrics
    uptime_seconds: float | None = None
    uptime: HostPulseUptime | None = None

    @field_validator("uptime_seconds", mode="before")
    @classmethod
    def _no_bool_uptime(cls, value: Any) -> Any:
        return _reject_bool_uptime(value)

    @field_validator("uptime_seconds", mode="after")
    @classmethod
    def _finite_non_negative_uptime(cls, value: float | None) -> float | None:
        return _validate_uptime_seconds(value)

    def extract_uptime_seconds(self) -> float | None:
        """Extract host uptime seconds from flat or nested host-pulse fields."""
        if self.uptime_seconds is not None:
            return self.uptime_seconds
        if self.uptime is not None:
            return self.uptime.resolved_seconds()
        return None


class MetricsPayload(BaseModel):
    """Response model for GET /api/metrics."""

    status: CollectorStatus
    error: str | None = None
    source: str | None = None
    cpu: CpuMetrics | None = None
    memory: MemoryMetrics | None = None
    disk: DiskMetrics | None = None
    cgroup: CgroupMetrics | None = None
    uptime_seconds: float | None = None
    uptime_source: UptimeSource | None = None


class LastCommit(BaseModel):
    """Summary metadata for the most recent Git commit."""

    sha: str
    subject: str
    timestamp: str
    author: str


class DirtyFileEntry(BaseModel):
    """Single dirty file entry parsed from git status --porcelain."""

    status: str
    path: str


class WorkspaceProject(BaseModel):
    """Git and agent-board summary for a single workspace directory."""

    name: str
    path: str
    is_git_repo: bool
    branch: str | None = None
    dirty: bool = False
    dirty_files_count: int = 0
    dirty_files: list[DirtyFileEntry] = Field(default_factory=list)
    last_commit: LastCommit | None = None
    agent_board_files: list[str] = Field(default_factory=list)
    design_mode: DesignMode = "pragmatic"
    design_default_theme: DesignTheme = "dark"


class WorkspacesPayload(BaseModel):
    """Response model for GET /api/workspaces."""

    status: CollectorStatus
    error: str | None = None
    workspace_dir: str
    total_projects: int = 0
    dirty_projects: int = 0
    projects: list[WorkspaceProject] = Field(default_factory=list)


class ProjectServiceStatus(BaseModel):
    """Live systemd --user service status and URLs for a workspace project."""

    service_name: str
    active: bool = False
    port: int | None = None
    lan_url: str | None = None
    local_url: str | None = None


class ProjectLastCommit(BaseModel):
    """Compact latest commit summary for the Project Overview drawer."""

    short_sha: str
    subject: str
    committed_at: str
    author: str | None = None


class ProjectGitSummary(BaseModel):
    """Compact Git status summary for the Project Overview drawer."""

    is_git_repo: bool = True
    branch: str | None = None
    dirty: bool = False
    dirty_files_count: int = 0
    last_commit: ProjectLastCommit | None = None


class ProjectActiveCrew(BaseModel):
    """Active running crew info for a workspace project."""

    crew_id: str | None = None
    ticket_key: str
    stage: str | None = None
    title: str | None = None


class ProjectTicketsSummary(BaseModel):
    """Compact per-project ticket counts and active crew status."""

    total: int = 0
    open: int = 0
    in_progress: int = 0
    in_review: int = 0
    blocked: int = 0
    done: int = 0
    active_crew: ProjectActiveCrew | None = None
    active_crews: list[ProjectActiveCrew] = Field(default_factory=list)


ProjectDownloadKind = Literal["extension_zip", "release_file"]


class ProjectDownloadItem(BaseModel):
    """Allowlisted downloadable deliverable for a workspace project."""

    id: str
    label: str
    kind: ProjectDownloadKind
    filename: str
    size_bytes: int
    download_url: str


class ProjectOverview(BaseModel):
    """Response model for GET /api/projects/{project_name}."""

    name: str
    description: str = ""
    version: str | None = None
    readme_markdown: str | None = None
    changelog_markdown: str | None = None
    service: ProjectServiceStatus | None = None
    git: ProjectGitSummary
    tickets: ProjectTicketsSummary
    downloads: list[ProjectDownloadItem] = Field(default_factory=list)
    design_mode: DesignMode = "pragmatic"
    design_default_theme: DesignTheme = "dark"


class TelemetryRun(BaseModel):
    """Single parsed run record from runs.jsonl."""

    ts: str
    project: str
    role: str
    status: str
    notes: str = ""
    crew: str | None = None


class TelemetryPayload(BaseModel):
    """Response model for GET /api/telemetry."""

    status: CollectorStatus
    error: str | None = None
    telemetry_file: str
    total_runs: int = 0
    filtered_runs: int = 0
    ok_count: int = 0
    pass_count: int = 0
    fail_count: int = 0
    other_count: int = 0
    pass_rate_percent: float | None = None
    success_rate_percent: float | None = None
    malformed_lines_count: int = 0
    by_role: dict[str, int] = Field(default_factory=dict)
    by_project: dict[str, int] = Field(default_factory=dict)
    by_crew: dict[str, int] = Field(default_factory=dict)
    available_projects: list[str] = Field(default_factory=list)
    available_roles: list[str] = Field(default_factory=list)
    available_statuses: list[str] = Field(default_factory=list)
    available_crews: list[str] = Field(default_factory=list)
    runs_24h: int = 0
    avg_cycles: float | None = None
    qa_pass_count: int = 0
    qa_fail_count: int = 0
    qa_pass_rate_percent: float | None = None
    ui_pass_count: int = 0
    ui_fail_count: int = 0
    ui_pass_rate_percent: float | None = None
    gate_pass_count: int = 0
    gate_fail_count: int = 0
    gate_pass_rate_percent: float | None = None
    fails_24h: int = 0
    clean_streak: int = 0
    last_fail_ts: str | None = None
    last_fail_role: str | None = None
    runs: list[TelemetryRun] = Field(default_factory=list)


class ProcessWorkload(BaseModel):
    """Active pytest or chromium process entry."""

    pid: int
    category: Literal["pytest", "chromium"]
    command: str
    elapsed_seconds: int
    cpu_percent: float
    mem_percent: float


class ContainerWorkload(BaseModel):
    """Active rootless Podman container entry."""

    id: str
    names: list[str] = Field(default_factory=list)
    image: str
    status: str
    state: str
    created: str


class ContainerInfo(BaseModel):
    """Normalized rootless Podman container entry for GET /api/containers."""

    id: str
    name: str
    image: str
    state: str
    status_text: str = ""
    ports: list[str] = Field(default_factory=list)
    created_at: str = ""


class ContainersSnapshot(BaseModel):
    """Response model for GET /api/containers and dashboard.containers."""

    available: bool
    error: str | None = None
    running_count: int = 0
    total_count: int = 0
    containers: list[ContainerInfo] = Field(default_factory=list)


class WorkloadsPayload(BaseModel):
    """Response model for GET /api/workloads."""

    status: CollectorStatus
    error: str | None = None
    user: str
    pytest_count: int = 0
    chromium_count: int = 0
    podman_count: int = 0
    processes_status: CollectorStatus = "ok"
    processes_error: str | None = None
    podman_status: CollectorStatus = "ok"
    podman_error: str | None = None
    processes: list[ProcessWorkload] = Field(default_factory=list)
    containers: list[ContainerWorkload] = Field(default_factory=list)


class AgentArtifact(BaseModel):
    """Read-only preview metadata and excerpt of an .agent-board/ document."""

    project: str
    filename: str
    relative_path: str
    updated_at: str | None = None
    size_bytes: int = 0
    line_count: int = 0
    preview: str = ""
    truncated: bool = False
    related_files: list[str] = Field(default_factory=list)
    error: str | None = None


class ActiveRoleCrew(BaseModel):
    """A single running crew currently executing a specific agent role."""

    crew_id: str | None = None
    ticket_key: str
    ticket_id: int | None = None
    title: str | None = None
    project: str | None = None
    branch: str | None = None
    stage: str | None = None
    cycle: int | None = None
    max_cycles: int | None = None
    source: CrewSource | None = None
    started_at: str | None = None
    stage_started_at: str | None = None


class AgentProgress(BaseModel):
    """Structured progress snapshot for a single agent role."""

    role: AgentRole
    label: str
    description: str
    artifact_filename: str
    latest_status: str | None = None
    is_running: bool = False
    active_ticket_key: str | None = None
    active_cycle: int | None = None
    active_stage: str | None = None
    active_crews: list[ActiveRoleCrew] = Field(default_factory=list)
    total_runs: int = 0
    ok_count: int = 0
    pass_count: int = 0
    fail_count: int = 0
    other_count: int = 0
    success_rate_percent: float | None = None
    latest_run: TelemetryRun | None = None
    runs: list[TelemetryRun] = Field(default_factory=list)
    workload_categories: list[WorkloadCategory] = Field(default_factory=list)
    active_processes: list[ProcessWorkload] = Field(default_factory=list)
    active_containers: list[ContainerWorkload] = Field(default_factory=list)
    artifacts: list[AgentArtifact] = Field(default_factory=list)


class AgentsPayload(BaseModel):
    """Response model for GET /api/agents."""

    status: CollectorStatus
    error: str | None = None
    agents: list[AgentProgress] = Field(default_factory=list)


class TicketSummary(BaseModel):
    """Summary of a ticket fetched from nostromo-tickets."""

    id: int
    ticket_key: str
    project: str
    type: str
    title: str
    description: str = ""
    status: str
    branch: str | None = None
    commit_hash: str | None = None
    created_at: str
    updated_at: str


class TicketContextEntry(BaseModel):
    """Single chronological context or dialogue entry on a ticket."""

    id: int
    ticket_id: int
    role: str
    kind: str
    content: str
    artifact_path: str | None = None
    created_at: str


class TicketDetailProxy(TicketSummary):
    """Full ticket details including chronological context & Boss-Author dialogue."""

    context: list[TicketContextEntry] = Field(default_factory=list)


class TicketDialogueMessageCreate(BaseModel):
    """Request payload for posting a Boss <-> Author reasoning dialogue message."""

    role: Literal["boss", "user"] = "boss"
    content: str

    @field_validator("content")
    @classmethod
    def _validate_non_empty_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Dialogue message content must not be empty")
        return value


class TicketStatusUpdate(BaseModel):
    """Request payload for PATCH /api/tickets/{ticket_id}/status."""

    model_config = ConfigDict(extra="forbid")

    status: TicketStatus


class TicketsOverviewPayload(BaseModel):
    """Response model for GET /api/tickets and dashboard.tickets."""

    status: CollectorStatus
    error: str | None = None
    source: str
    total: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    projects: list[str] = Field(default_factory=list)
    tickets: list[TicketSummary] = Field(default_factory=list)


CrewRunStatus = Literal["running", "succeeded", "failed"]
CrewStageStatus = Literal["running", "completed", "passed", "failed", "skipped"]
CrewPipelineStep = Literal["boss", "design", "dev", "verify", "ship"]


class CrewStageStep(BaseModel):
    """Single parsed stage transition inside a nostromo-crew run log."""

    stage: str
    role: str
    step: CrewPipelineStep
    cycle: int | None = None
    status: CrewStageStatus
    verdict: Literal["pass", "fail"] | None = None
    exit_code: int | None = None
    started_at: str | None = None
    finished_at: str | None = None


class CrewStartRequest(BaseModel):
    """Request payload for POST /api/tickets/{ticket_id}/start-crew."""

    skip_ui: bool = False
    max_cycles: int = Field(default=3, ge=1, le=5)
    allow_done: bool = False


class CrewRunInfo(BaseModel):
    """Tracked background nostromo-crew run state and recent log tail."""

    ticket_id: int | None = None
    ticket_key: str
    project: str
    status: CrewRunStatus
    pid: int | None = None
    started_at: str
    finished_at: str | None = None
    exit_code: int | None = None
    skip_ui: bool = False
    log_file: str = ""
    log_tail: str = ""
    command: str = ""
    current_cycle: int | None = None
    max_cycles: int = 3
    active_roles: list[str] = Field(default_factory=list)
    current_stage: str | None = None
    stage_started_at: str | None = None
    stage_history: list[CrewStageStep] = Field(default_factory=list)
    friction_summary: str | None = None
    failure_reason: str | None = None
    crew_id: str | None = None
    source: CrewSource = "ui"
    worktree: str | None = None
    ui_port: int | None = None
    title: str | None = None
    branch: str | None = None
    updated_at: str | None = None


class CrewRunsPayload(BaseModel):
    """Response model for GET /api/crew and dashboard.crew."""

    status: CollectorStatus
    error: str | None = None
    active_projects: list[str] = Field(default_factory=list)
    max_concurrent_crews: int = 2
    runs: list[CrewRunInfo] = Field(default_factory=list)


class AutopilotStatus(BaseModel):
    """Live status and schedule snapshot for nostromo-autopilot."""

    enabled: bool
    paused: bool
    timer_active: bool
    sweep_running: bool
    next_run_at: str | None = None
    last_run_at: str | None = None
    pause_file: str


class AutopilotToggleRequest(BaseModel):
    """Request payload for POST /api/autopilot."""

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class UberAgentAttachment(BaseModel):
    """Persisted screenshot attachment metadata for an Uber Agent chat message."""

    filename: str
    url: str
    media_type: str
    size_bytes: int = Field(ge=1)
    original_name: str | None = None


class UberAgentStep(BaseModel):
    """Single concise tool or activity step recorded during an Uber Agent turn."""

    label: str
    tool: str | None = None
    status: str | None = None
    timestamp: str | None = None


class UberAgentViewContext(BaseModel):
    """Optional lightweight dashboard view context attached to a user turn."""

    model_config = ConfigDict(extra="ignore")

    tab: str | None = Field(default=None, max_length=64)
    ticket_key: str | None = Field(default=None, max_length=64)
    project: str | None = Field(default=None, max_length=128)


class UberAgentMessage(BaseModel):
    """Single persisted user or assistant turn in the Uber Agent chat history."""

    id: str
    role: UberAgentRole
    content: str = ""
    timestamp: str
    attachments: list[UberAgentAttachment] = Field(default_factory=list)
    duration_seconds: float | None = Field(default=None, ge=0.0)
    steps: list[UberAgentStep] = Field(default_factory=list)
    interrupted: bool = False


class UberAgentMessageRequest(BaseModel):
    """Request payload for POST /api/uber-agent/message."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(default="", max_length=50000)
    context: UberAgentViewContext | None = None
    attachments: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def _validate_non_empty_turn(self) -> UberAgentMessageRequest:
        if not self.message.strip() and not self.attachments:
            raise ValueError("Message text or at least one attachment is required")
        return self


class UberAgentState(BaseModel):
    """Full persisted & live state returned by Uber Agent endpoints."""

    conversation_id: str | None = None
    status: UberAgentStatus = "idle"
    activity_ticker: str | None = None
    started_at: str | None = None
    partial_reply: str = ""
    active_steps: list[UberAgentStep] = Field(default_factory=list)
    messages: list[UberAgentMessage] = Field(default_factory=list)
    error: str | None = None
    updated_at: str | None = None


class DesignRefImage(BaseModel):
    """Metadata for a reference screenshot stored under <project>/.design/refs/."""

    filename: str
    url: str
    media_type: str
    size_bytes: int = Field(ge=0)
    updated_at: str | None = None


class ProjectDesignConfig(BaseModel):
    """Response model for GET /api/projects/{project_name}/design."""

    project: str
    mode: DesignMode = "pragmatic"
    default_theme: DesignTheme = "dark"
    user_theme_switch: bool = True
    has_brand_file: bool = False
    brand_path: str = ".design/BRAND.md"
    brand_markdown: str = ""
    refs: list[DesignRefImage] = Field(default_factory=list)


class DesignRefDeleteResponse(BaseModel):
    """Response model for DELETE /api/projects/{project_name}/design/refs/{filename}."""

    deleted: str
    refs: list[DesignRefImage] = Field(default_factory=list)


class DesignChatMessage(BaseModel):
    """Single message turn in the Design Studio UI Designer consultation chat."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=12000)


class DesignBrandProposal(BaseModel):
    """Structured live Brand Brief preview returned by the UI Designer consultation."""

    palette_hexes: list[str] = Field(default_factory=list)
    typography: str = ""
    mood_summary: str = ""
    style_rules: list[str] = Field(default_factory=list)
    default_theme: DesignTheme = "dark"
    brand_markdown: str = ""


class DesignChatRequest(BaseModel):
    """Request payload for POST /api/projects/{project_name}/design/chat."""

    model_config = ConfigDict(extra="forbid")

    mood: str = Field(default="", max_length=120)
    vibe_note: str = Field(default="", max_length=600)
    example_urls: list[str] = Field(default_factory=list, max_length=12)
    ref_filenames: list[str] = Field(default_factory=list, max_length=16)
    messages: list[DesignChatMessage] = Field(default_factory=list, max_length=30)
    draft_brand: str = Field(default="", max_length=40000)
    default_theme: DesignTheme = "dark"


class DesignChatResponse(BaseModel):
    """Response model for POST /api/projects/{project_name}/design/chat."""

    reply: str
    proposal: DesignBrandProposal
    used_fallback: bool = False


class DesignBrandSaveRequest(BaseModel):
    """Request payload for PUT /api/projects/{project_name}/design/brand."""

    model_config = ConfigDict(extra="forbid")

    mode: DesignMode
    default_theme: DesignTheme = "dark"
    brand_markdown: str = Field(default="", max_length=65536)
    create_restyle_ticket: bool = False


class DesignBrandSaveResponse(BaseModel):
    """Response model for PUT /api/projects/{project_name}/design/brand."""

    design: ProjectDesignConfig
    created_ticket: TicketSummary | None = None
    ticket_error: str | None = None


class DashboardPayload(BaseModel):
    """Unified dashboard snapshot returned by GET /api/dashboard."""

    generated_at: str
    git_commit: str | None = None
    metrics: MetricsPayload
    workspaces: WorkspacesPayload
    telemetry: TelemetryPayload
    workloads: WorkloadsPayload
    agents: AgentsPayload
    tickets: TicketsOverviewPayload
    crew: CrewRunsPayload
    autopilot: AutopilotStatus
    containers: ContainersSnapshot = Field(
        default_factory=lambda: ContainersSnapshot(available=True)
    )
