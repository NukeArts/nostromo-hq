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
    memory_anon_bytes: int | None = None
    memory_cache_bytes: int | None = None
    memory_working_bytes: int | None = None
    memory_working_percent: float | None = None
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


class CoreCpuUsage(BaseModel):
    """Per-core CPU utilization breakdown from /proc/stat delta."""

    core: int
    total_pct: float
    user_pct: float
    system_pct: float
    iowait_pct: float


class PsiMetric(BaseModel):
    """Linux Pressure Stall Information (some avg10 / avg60)."""

    avg10: float
    avg60: float


class NicThroughput(BaseModel):
    """Primary non-loopback network interface throughput snapshot."""

    interface: str
    rx_kbps: float | None = None
    tx_kbps: float | None = None
    rx_bytes: int = 0
    tx_bytes: int = 0


class HardwareHealthSnapshot(BaseModel):
    """Additive non-root hardware thermals, Linux PSI, swap, NIC, and per-core CPU metrics."""

    cpu_temp_c: float | None = None
    nvme_temp_c: float | None = None
    chipset_temp_c: float | None = None
    psi_cpu: PsiMetric | None = None
    psi_memory: PsiMetric | None = None
    psi_io: PsiMetric | None = None
    swap_total_mib: float | None = None
    swap_used_mib: float | None = None
    nic: NicThroughput | None = None
    per_core_cpu: list[CoreCpuUsage] = Field(default_factory=list)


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
    hardware: HardwareHealthSnapshot | None = None


MetricsHistoryWindow = Literal["15m", "1h", "6h", "24h", "7d"]


class MetricsHistoryPoint(BaseModel):
    """Downsampled historical health metrics point preserving peaks."""

    ts: float
    load_1m: float | None = None
    load_1m_max: float | None = None
    host_mem_pct: float | None = None
    cgroup_mem_pct: float | None = None
    cpu_temp_c: float | None = None
    cpu_temp_max_c: float | None = None
    nvme_temp_c: float | None = None
    swap_used_mib: float | None = None
    psi_cpu: float | None = None
    psi_mem: float | None = None
    psi_io: float | None = None
    net_rx_kbps: float | None = None
    net_tx_kbps: float | None = None


class MetricsHistoryPayload(BaseModel):
    """Response model for GET /api/metrics/history."""

    window: MetricsHistoryWindow
    resolution_sec: int
    sample_count: int = 0
    peak_load_1m: float | None = None
    peak_cpu_temp_c: float | None = None
    peak_host_mem_pct: float | None = None
    points: list[MetricsHistoryPoint] = Field(default_factory=list)


class MetricsStatSummary(BaseModel):
    """Average, min, and max statistics for a single metric over a report window."""

    avg: float | None = None
    min: float | None = None
    max: float | None = None


class MetricsReportBucket(BaseModel):
    """Aggregated time-bucket row inside a historical health report."""

    period_start: str
    period_label: str
    sample_count: int = 0
    load_1m_avg: float | None = None
    load_1m_max: float | None = None
    host_mem_avg: float | None = None
    host_mem_max: float | None = None
    cpu_temp_avg: float | None = None
    cpu_temp_max: float | None = None
    nvme_temp_max: float | None = None
    psi_cpu_max: float | None = None
    net_rx_avg: float | None = None
    net_tx_avg: float | None = None


class MetricsHistoryReport(BaseModel):
    """Structured historical health report returned by GET /api/metrics/report."""

    window: MetricsHistoryWindow
    generated_at: str
    sample_count: int = 0
    first_sample_at: str | None = None
    last_sample_at: str | None = None
    load_1m: MetricsStatSummary = Field(default_factory=MetricsStatSummary)
    host_mem_pct: MetricsStatSummary = Field(default_factory=MetricsStatSummary)
    cgroup_mem_pct: MetricsStatSummary = Field(default_factory=MetricsStatSummary)
    cpu_temp_c: MetricsStatSummary = Field(default_factory=MetricsStatSummary)
    nvme_temp_c: MetricsStatSummary = Field(default_factory=MetricsStatSummary)
    swap_used_mib: MetricsStatSummary = Field(default_factory=MetricsStatSummary)
    psi_cpu_max: float | None = None
    psi_mem_max: float | None = None
    psi_io_max: float | None = None
    hot_samples_count: int = 0
    buckets: list[MetricsReportBucket] = Field(default_factory=list)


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
    archived_count: int = 0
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
    protected: bool = False
    version: str | None = None
    readme_markdown: str | None = None
    changelog_markdown: str | None = None
    service: ProjectServiceStatus | None = None
    git: ProjectGitSummary
    tickets: ProjectTicketsSummary
    downloads: list[ProjectDownloadItem] = Field(default_factory=list)
    design_mode: DesignMode = "pragmatic"
    design_default_theme: DesignTheme = "dark"


class ArchivedProjectItem(BaseModel):
    """Metadata for a workspace project stored in the local archive."""

    name: str
    archived_at: str
    branch: str | None = None
    last_commit_sha: str | None = None
    last_commit_subject: str | None = None
    size_bytes: int = 0
    had_service: bool = False
    had_data_dir: bool = False
    description: str = ""


class ArchivedProjectsResponse(BaseModel):
    """Response model for GET /api/projects/archived."""

    projects: list[ArchivedProjectItem] = Field(default_factory=list)
    total: int = 0


class ProjectArchiveActionResponse(BaseModel):
    """Response model for project archive/restore/delete operations."""

    name: str
    status: Literal["archived", "restored", "deleted"]
    archived_at: str | None = None
    message: str


class ProjectGitDiffResponse(BaseModel):
    """Response model for GET /api/projects/{project_name}/git/diff."""

    project: str
    branch: str | None = None
    dirty_count: int = 0
    diff_text: str = ""
    truncated: bool = False


class ProjectGitActionResponse(BaseModel):
    """Response model for POST /api/projects/{project_name}/git/stash|discard."""

    project: str
    action: Literal["stash", "discard"]
    ok: bool = True
    message: str
    dirty_count: int = 0


class ProjectRestoreRequest(BaseModel):
    """Optional request body for POST /api/projects/{project_name}/restore."""

    restart_service: bool = True


class ProjectPermanentDeleteRequest(BaseModel):
    """Confirmation payload for DELETE /api/projects/{project_name}/archive."""

    confirm_name: str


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
    display_label: str = ""
    process_count: int = 1


class AgentResourceUsage(BaseModel):
    """Aggregated process-tree CPU/RAM and live reasoning ticker for a crew or service group."""

    group_key: str
    label: str
    role: str | None = None
    crew_id: str | None = None
    ticket_key: str | None = None
    project: str | None = None
    stage: str | None = None
    pid: int | None = None
    cpu_percent: float = 0.0
    rss_mib: float = 0.0
    mem_percent: float = 0.0
    process_count: int = 0
    child_tags: list[str] = Field(default_factory=list)
    reasoning_ticker: str | None = None
    current_action: str | None = None
    reasoning_updated_at: str | None = None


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


class LocalServiceInfo(BaseModel):
    """Live systemd --user application service running on the host."""

    unit: str
    name: str
    description: str = ""
    active_state: str = "unknown"
    sub_state: str = ""
    pid: int | None = None
    port: int | None = None
    memory_mib: float | None = None


class LocalServicesSnapshot(BaseModel):
    """Response model for GET /api/services and dashboard.services."""

    available: bool = True
    error: str | None = None
    running_count: int = 0
    total_count: int = 0
    services: list[LocalServiceInfo] = Field(default_factory=list)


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
    agent_resources: list[AgentResourceUsage] = Field(default_factory=list)
    host_memory_total_mib: float | None = None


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
    priority: int = 0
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


class StageTimingInfo(BaseModel):
    """Structured per-stage timing record written by nostromo-crew."""

    stage: str
    started_at: str | None = None
    finished_at: str | None = None
    duration_sec: int | None = None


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
    stage_timings: list[StageTimingInfo] = Field(default_factory=list)
    total_duration_sec: int | None = None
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


class StandaloneAgentRun(BaseModel):
    """Live standalone agent process running outside the 2-slot crew workflow."""

    run_id: str
    agent_type: str
    agent_label: str
    project: str
    status: Literal["running"] = "running"
    pid: int | None = None
    started_at: str | None = None
    source: Literal["ui", "cli"] = "ui"
    summary: str = ""


class CrewRunsPayload(BaseModel):
    """Response model for GET /api/crew and dashboard.crew."""

    status: CollectorStatus
    error: str | None = None
    active_projects: list[str] = Field(default_factory=list)
    max_concurrent_crews: int = 2
    runs: list[CrewRunInfo] = Field(default_factory=list)
    standalone_runs: list[StandaloneAgentRun] = Field(default_factory=list)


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


PowerProfileName = Literal["quiet", "balanced", "full"]


class PowerProfileState(BaseModel):
    """Persisted mini-PC fan/CPU throttling profile shared with autopilot and crew."""

    profile: PowerProfileName = "balanced"
    max_crews: int = 2
    cpu_quota: str | None = "400%"
    nice: int = 5
    thermal_guard_c: float = 75.0
    description: str = "Balanced (2 crews · 4 cores · thermal guard 75°C)"


class PowerProfileUpdate(BaseModel):
    """Request payload for POST /api/power-profile."""

    model_config = ConfigDict(extra="forbid")

    profile: PowerProfileName
    thermal_guard_c: float | None = Field(default=None, ge=50.0, le=95.0)


class TimelineSpan(BaseModel):
    """Single crew stage execution interval inside a timeline lane."""

    crew_id: str
    ticket_key: str | None = None
    project: str | None = None
    stage: str
    role: str
    outcome: str = "ok"
    start: str
    end: str
    duration_sec: float = Field(ge=0.0)
    is_live: bool = False
    cloud_seconds: float | None = Field(default=None, ge=0.0)
    local_seconds: float | None = Field(default=None, ge=0.0)


class SystemSpan(BaseModel):
    """Contiguous sweep-line system busy/idle interval across all crews."""

    state: SystemSpanState
    active_crews: int = Field(ge=0)
    start: str
    end: str
    duration_sec: float = Field(ge=0.0)


class TimelineLane(BaseModel):
    """Ordered activity lane for a single crew slot."""

    crew_id: str
    spans: list[TimelineSpan] = Field(default_factory=list)


class TimelineSummary(BaseModel):
    """Aggregated utilization, Cloud/Local compute split, and network transfer."""

    active_seconds: float = Field(default=0.0, ge=0.0)
    idle_seconds: float = Field(default=0.0, ge=0.0)
    utilization_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    idle_gaps_count: int = Field(default=0, ge=0)
    cloud_seconds: float = Field(default=0.0, ge=0.0)
    local_seconds: float = Field(default=0.0, ge=0.0)
    cloud_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    local_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    total_input_tokens: int = Field(default=0, ge=0)
    total_output_tokens: int = Field(default=0, ge=0)
    total_cache_read_tokens: int = Field(default=0, ge=0)
    net_rx_bytes: int = Field(default=0, ge=0)
    net_tx_bytes: int = Field(default=0, ge=0)


class TimelinePayload(BaseModel):
    """Response model for GET /api/timeline."""

    status: CollectorStatus = "ok"
    error: str | None = None
    window_start: str
    window_end: str
    now: str
    summary: TimelineSummary
    system_spans: list[SystemSpan] = Field(default_factory=list)
    lanes: list[TimelineLane] = Field(default_factory=list)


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
    power_profile: PowerProfileState = Field(default_factory=PowerProfileState)
    containers: ContainersSnapshot = Field(
        default_factory=lambda: ContainersSnapshot(available=True)
    )
    services: LocalServicesSnapshot | None = None
