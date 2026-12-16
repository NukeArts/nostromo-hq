"""Telemetry, workloads, agents, tickets, crews, timeline, Uber Agent, and dashboard models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)

from nostromo_hq.models._types import (
    AgentRole,
    CollectorStatus,
    CrewSource,
    SystemSpanState,
    TicketStatus,
    UberAgentRole,
    UberAgentStatus,
    WorkloadCategory,
)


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
    can_stop: bool = True
    protected: bool = False
    service_type: str = ""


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


class TicketEstimate(BaseModel):
    """Telemetry-calibrated effort, human-testing benefit, and Overnight recommendation."""

    model_config = ConfigDict(extra="ignore")

    complexity: Literal["low", "medium", "high"]
    est_minutes_min: int = Field(ge=1)
    est_minutes_max: int = Field(ge=1)
    est_label: str
    human_benefit: Literal["high", "medium", "low"]
    recommend_overnight: bool
    recommendation_label: str
    recommendation_reason: str
    calibration_source: Literal["telemetry", "default"]
    sample_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_minutes_bounds(self) -> TicketEstimate:
        if self.est_minutes_max < self.est_minutes_min:
            self.est_minutes_max = self.est_minutes_min
        return self


class TicketEstimatesPayload(BaseModel):
    """Response model for GET /api/tickets/estimates."""

    status: CollectorStatus
    error: str | None = None
    calibration_source: Literal["telemetry", "default"] = "default"
    sample_count: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)
    estimates: dict[str, TicketEstimate] = Field(default_factory=dict)


class TicketSummary(BaseModel):
    """Summary of a ticket fetched from nostromo-tickets."""

    model_config = ConfigDict(extra="ignore")

    id: int
    ticket_key: str
    project: str
    type: str
    title: str
    description: str = ""
    status: str
    priority: int = 0
    overnight: bool = False
    branch: str | None = None
    commit_hash: str | None = None
    created_at: str
    updated_at: str
    estimate: TicketEstimate | None = None

    @field_validator("estimate", mode="before")
    @classmethod
    def _sanitize_upstream_estimate(cls, value: Any) -> Any:
        if value is None or isinstance(value, TicketEstimate):
            return value
        if isinstance(value, dict):
            try:
                return TicketEstimate.model_validate(value)
            except ValidationError:
                return None
        return None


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
    content: str = Field(min_length=1, max_length=20000)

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
    engine: str | None = None
    model: str | None = None
    effort: str | None = None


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
    active_engine: str | None = None
    active_model: str | None = None
    active_effort: str | None = None
    active_role_runtimes: dict[str, dict[str, str | None]] | None = None
    fast_track: str | None = None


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


class OvernightPoolState(BaseModel):
    """Persisted and evaluated state for the Autopilot Overnight Pool."""

    enabled: bool = True
    start_time: str = "01:00"
    end_time: str = "10:00"
    force_active: bool = False
    defer_on_activity: bool = True
    queue_low_to_overnight_pool: bool = False
    activity_defer_minutes: int = Field(default=15, ge=1, le=120)
    in_window: bool = False
    active_now: bool = False
    deferred_by_activity: bool = False
    last_activity_at: str | None = None
    deferred_until: str | None = None
    queued_count: int = Field(default=0, ge=0)
    status_label: str = "Armed (01:00–10:00)"
    config_path: str = ""


class OvernightPoolUpdate(BaseModel):
    """Request payload for POST /api/autopilot/overnight."""

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool | None = None
    start_time: str | None = None
    end_time: str | None = None
    force_active: StrictBool | None = None
    defer_on_activity: StrictBool | None = None
    queue_low_to_overnight_pool: StrictBool | None = None
    activity_defer_minutes: int | None = Field(default=None, ge=1, le=120)
    action: Literal["start", "stop"] | None = None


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
    is_handoff: bool = False
    origin: Literal["web", "terminal", "ide"] = "web"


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

    active_session_id: str | None = None
    title: str | None = None
    conversation_id: str | None = None
    status: UberAgentStatus = "idle"
    activity_ticker: str | None = None
    started_at: str | None = None
    partial_reply: str = ""
    active_steps: list[UberAgentStep] = Field(default_factory=list)
    messages: list[UberAgentMessage] = Field(default_factory=list)
    handoff_context: str | None = None
    last_ide_handoff_conv_id: str | None = None
    last_ide_handoff_msg_id: str | None = None
    last_synced_to_ide_msg_id: str | None = None
    last_synced_to_ide_at: str | None = None
    last_synced_to_ide_conv_id: str | None = None
    last_cli_transcript_msg_id: str | None = None
    ide_auto_sync: bool = True
    ide_pinned_conversation_id: str | None = None
    ide_linked_conversation_id: str | None = None
    ide_linked_title: str | None = None
    ide_live_status: Literal["idle", "running", "unavailable"] = "unavailable"
    ide_activity_ticker: str | None = None
    last_ide_synced_msg_id: str | None = None
    last_ide_context_sent_msg_id: str | None = None
    terminal_active: bool = False
    terminal_pid: int | None = None
    error: str | None = None
    updated_at: str | None = None


class UberSessionSummary(BaseModel):
    """Summary row for a saved Uber Chat session."""

    session_id: str
    conversation_id: str | None = None
    title: str
    preview: str = ""
    message_count: int = Field(default=0, ge=0)
    updated_at: str | None = None
    is_active: bool = False
    status: UberAgentStatus = "idle"


class UberIdeSessionItem(BaseModel):
    """Summary row for a recent Antigravity IDE conversation in the Chats switcher."""

    conversation_id: str
    title: str
    updated_at: str | None = None
    live_status: Literal["idle", "running", "unavailable"] = "idle"
    is_linked: bool = False


class UberSessionsPayload(BaseModel):
    """Response model for GET /api/uber-agent/sessions."""

    active_session_id: str | None = None
    ide_pinned_conversation_id: str | None = None
    ide_auto_sync: bool = True
    sessions: list[UberSessionSummary] = Field(default_factory=list)
    ide_sessions: list[UberIdeSessionItem] = Field(default_factory=list)


class UberSessionSwitchRequest(BaseModel):
    """Request payload for POST /api/uber-agent/sessions/{session_id}/switch."""

    model_config = ConfigDict(extra="forbid")

    stop_running: StrictBool = False


class UberIdeSyncSelectRequest(BaseModel):
    """Request payload for POST /api/uber-agent/ide-sync/select."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _validate_conversation_id(self) -> UberIdeSyncSelectRequest:
        if self.conversation_id is not None and not self.conversation_id.strip():
            raise ValueError("conversation_id must be a non-empty string or null")
        return self


class UberIdeSyncNotifyRequest(BaseModel):
    """Request payload for POST /api/uber-agent/ide-sync/notify from IDE lifecycle hooks."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: str = Field(min_length=1, max_length=128)
    event: Literal["session_start", "pre_invocation", "stop"] = "stop"


class UberIdeAutoSyncToggleRequest(BaseModel):
    """Request payload for POST /api/uber-agent/ide-sync/toggle."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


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
