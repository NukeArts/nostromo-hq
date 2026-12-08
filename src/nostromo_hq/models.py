"""Pydantic response schemas for nostromo-hq API endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

CollectorStatus = Literal["ok", "degraded", "unavailable"]


class HealthResponse(BaseModel):
    """Response model for GET /api/health."""

    status: Literal["ok"] = "ok"
    service: str = "nostromo-hq"
    timestamp: str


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


class HostPulseSnapshot(BaseModel):
    """Validated JSON payload emitted by host-pulse --format json."""

    cpu: CpuMetrics
    memory: MemoryMetrics
    disk: DiskMetrics
    cgroup: CgroupMetrics


class MetricsPayload(BaseModel):
    """Response model for GET /api/metrics."""

    status: CollectorStatus
    error: str | None = None
    source: str | None = None
    cpu: CpuMetrics | None = None
    memory: MemoryMetrics | None = None
    disk: DiskMetrics | None = None
    cgroup: CgroupMetrics | None = None


class LastCommit(BaseModel):
    """Summary metadata for the most recent Git commit."""

    sha: str
    subject: str
    timestamp: str
    author: str


class WorkspaceProject(BaseModel):
    """Git and agent-board summary for a single workspace directory."""

    name: str
    path: str
    is_git_repo: bool
    branch: str | None = None
    dirty: bool = False
    dirty_files_count: int = 0
    last_commit: LastCommit | None = None
    agent_board_files: list[str] = Field(default_factory=list)


class WorkspacesPayload(BaseModel):
    """Response model for GET /api/workspaces."""

    status: CollectorStatus
    error: str | None = None
    workspace_dir: str
    total_projects: int = 0
    dirty_projects: int = 0
    projects: list[WorkspaceProject] = Field(default_factory=list)


class TelemetryRun(BaseModel):
    """Single parsed run record from runs.jsonl."""

    ts: str
    project: str
    role: str
    status: str
    notes: str = ""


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
    available_projects: list[str] = Field(default_factory=list)
    available_roles: list[str] = Field(default_factory=list)
    available_statuses: list[str] = Field(default_factory=list)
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


class DashboardPayload(BaseModel):
    """Unified dashboard snapshot returned by GET /api/dashboard."""

    generated_at: str
    metrics: MetricsPayload
    workspaces: WorkspacesPayload
    telemetry: TelemetryPayload
    workloads: WorkloadsPayload
