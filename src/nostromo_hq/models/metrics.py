"""Host metrics, hardware health, metrics history, and power profile models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nostromo_hq.models._types import (
    CollectorStatus,
    UptimeSource,
    _reject_bool_uptime,
    _validate_uptime_seconds,
)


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
    bucket_start_ts: int | None = None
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


PowerProfileName = Literal["quiet", "balanced", "full"]


class PowerProfileState(BaseModel):
    """Persisted mini-PC fan/CPU throttling profile shared with autopilot and crew."""

    profile: PowerProfileName = "balanced"
    max_crews: int = 3
    cpu_quota: str | None = "400%"
    nice: int = 5
    thermal_guard_c: float = 85.0
    description: str = "Balanced (3 crews · 4 cores · thermal guard 85°C)"


class PowerProfileUpdate(BaseModel):
    """Request payload for POST /api/power-profile."""

    model_config = ConfigDict(extra="forbid")

    profile: PowerProfileName
    thermal_guard_c: float | None = Field(default=None, ge=50.0, le=95.0)


LlmProviderKey = Literal["gemini", "claude", "openai", "other"]


class LlmProviderBucketStats(BaseModel):
    """Per-provider LLM turn and token totals inside a single time bucket."""

    turns: int = 0
    total_tokens: int = 0
    output_tokens: int = 0


class LlmModelBucketStats(BaseModel):
    """Per-model LLM turn and token totals inside a single time bucket."""

    turns: int = 0
    total_tokens: int = 0
    output_tokens: int = 0


class LlmCorrelationBucket(BaseModel):
    """Time-aligned bucket of Cloud LLM activity matching MetricsHistoryStore.query(window)."""

    ts: float
    bucket_start_ts: int | None = None
    turns: int = 0
    total_tokens: int = 0
    output_tokens: int = 0
    by_provider: dict[str, LlmProviderBucketStats] = Field(default_factory=dict)
    by_model: dict[str, LlmModelBucketStats] = Field(default_factory=dict)
    gemini_5h: float | None = None
    claude_5h: float | None = None
    openai_5h: float | None = None
    gemini_weekly: float | None = None
    claude_weekly: float | None = None
    openai_weekly: float | None = None


class LlmCorrelationModelSummary(BaseModel):
    """Window-level summary entry for an active model (or rolled-up Other)."""

    model: str
    provider: LlmProviderKey
    turns: int = 0
    total_tokens: int = 0
    output_tokens: int = 0
    share_pct: float = 0.0
    is_other: bool = False


class LlmCorrelationPayload(BaseModel):
    """Response model for GET /api/metrics/llm-correlation."""

    window: MetricsHistoryWindow
    resolution_sec: int
    start_ts: float
    end_ts: float
    total_turns: int = 0
    total_tokens: int = 0
    total_output_tokens: int = 0
    buckets: list[LlmCorrelationBucket] = Field(default_factory=list)
    models: list[LlmCorrelationModelSummary] = Field(default_factory=list)


ModelBenchmarkRole = Literal["all", "dev", "qa", "ui"]
ModelBenchmarkProvider = Literal["gemini", "openai", "claude"]


class ModelBenchmarkEntry(BaseModel):
    """Per-model performance scorecard row derived from crew timeline, tokens, and host metrics."""

    model: str
    provider: ModelBenchmarkProvider
    stage_runs: int = 0
    stage_success_pct: float = 0.0
    first_pass_pct: float | None = None
    distinct_tickets: int = 0
    first_pass_tickets: int = 0
    median_duration_sec: float = 0.0
    turns: int = 0
    total_tokens: int = 0
    cache_hit_pct: float = 0.0
    avg_tokens_per_turn: float = 0.0
    avg_cpu_pct: float | None = None
    peak_temp_c: float | None = None
    low_sample: bool = True
    top_performer: bool = False
    composite_score: float | None = None


class ModelBenchmarkPayload(BaseModel):
    """Response model for GET /api/metrics/model-benchmark (TKT-0307)."""

    window: MetricsHistoryWindow
    role: ModelBenchmarkRole = "all"
    start_ts: float
    end_ts: float
    total_stage_runs: int = 0
    attributed_stage_runs: int = 0
    fallback_attributed_runs: int = 0
    models: list[ModelBenchmarkEntry] = Field(default_factory=list)
