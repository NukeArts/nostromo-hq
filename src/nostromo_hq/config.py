"""Runtime configuration for nostromo-hq."""

from __future__ import annotations

import getpass
import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field

from nostromo_hq.security import parse_allowed_hosts

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
DEFAULT_SUBPROCESS_TIMEOUT = 4.5
DEFAULT_REPO_DIR = Path(__file__).resolve().parents[2]
DEFAULT_PROC_UPTIME_PATH = Path("/proc/uptime")
DEFAULT_TICKETS_API_URL = "http://127.0.0.1:8081"
DEFAULT_CREW_LOG_DIR = Path.home() / ".local" / "share" / "nostromo-hq" / "crew-runs"
DEFAULT_CREW_STATE_DIR = Path.home() / ".local" / "share" / "nostromo-hq" / "crew-state"
DEFAULT_CREW_TIMELINE_PATH = (
    Path.home() / ".local" / "share" / "nostromo-hq" / "crew-timeline.jsonl"
)
DEFAULT_TRANSCRIPTS_DIR = Path.home() / ".gemini" / "antigravity-cli" / "brain"
DEFAULT_IDE_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
DEFAULT_PROC_NET_DEV_PATH = Path("/proc/net/dev")
DEFAULT_NET_COUNTERS_PATH = Path.home() / ".local" / "share" / "nostromo-hq" / "net-counters.jsonl"
DEFAULT_AUTOPILOT_STATE_DIR = Path.home() / ".local" / "share" / "nostromo-autopilot"
DEFAULT_UBER_AGENT_CHAT_FILE = (
    Path.home() / ".local" / "share" / "nostromo-hq" / "uber-agent-chat.json"
)
DEFAULT_UBER_AGENT_UPLOADS_DIR = Path.home() / ".local" / "share" / "nostromo-hq" / "uber-uploads"
DEFAULT_SYSFS_ROOT = Path("/sys")
DEFAULT_PROCFS_ROOT = Path("/proc")
DEFAULT_ARCHIVE_DIR = Path.home() / ".local" / "share" / "nostromo-archive"
DEFAULT_DATA_ROOT = Path.home() / ".local" / "share"
DEFAULT_WORKTREE_ROOT = Path.home() / ".local" / "share" / "nostromo-worktrees"
DEFAULT_SYSTEMD_USER_DIR = Path.home() / ".config" / "systemd" / "user"
DEFAULT_PROTECTED_PROJECTS: tuple[str, ...] = ("nostromo-hq", "nostromo-tickets", "host-pulse")
DEFAULT_METRICS_HISTORY_DB = Path.home() / ".local" / "share" / "nostromo-hq" / "metrics_history.db"
DEFAULT_METRICS_SAMPLE_INTERVAL_SEC = 30.0
DEFAULT_POWER_PROFILE_FILE = Path.home() / ".local" / "share" / "nostromo-hq" / "power-profile.json"
DEFAULT_SECURITY_LOOPS_DIR = Path.home() / ".local" / "share" / "nostromo-hq" / "security-loops"
DEFAULT_REFACTOR_LOOPS_DIR = Path.home() / ".local" / "share" / "nostromo-hq" / "refactor-loops"
DEFAULT_QUALITY_CHAINS_DIR = Path.home() / ".local" / "share" / "nostromo-hq" / "quality-chains"
DEFAULT_CVE_CACHE_DIR = Path.home() / ".cache" / "nostromo-hq" / "cve-researcher"
DEFAULT_CVE_REPORT_FILE = Path.home() / ".local" / "share" / "nostromo-hq" / "cve-report.json"
DEFAULT_CVE_WATCH_CONFIG_FILE = (
    Path.home() / ".local" / "share" / "nostromo-hq" / "cve-watch-config.json"
)


class DashboardSettings(BaseModel):
    """Settings governing server binding and collector data sources."""

    host: str = DEFAULT_HOST
    port: int = Field(default=DEFAULT_PORT, ge=1, le=65535)
    host_pulse_bin: str | None = None
    workspace_dir: Path = Field(default_factory=lambda: Path.home() / "workspace")
    telemetry_file: Path = Field(
        default_factory=lambda: Path.home() / ".agent-telemetry" / "runs.jsonl"
    )
    workload_user: str = Field(default_factory=getpass.getuser)
    repo_dir: Path = Field(default_factory=lambda: DEFAULT_REPO_DIR)
    proc_uptime_path: Path = Field(default=DEFAULT_PROC_UPTIME_PATH)
    tickets_api_url: str = DEFAULT_TICKETS_API_URL
    crew_bin: str | None = None
    crew_log_dir: Path = Field(default_factory=lambda: DEFAULT_CREW_LOG_DIR)
    crew_state_dir: Path = Field(default_factory=lambda: DEFAULT_CREW_STATE_DIR)
    crew_timeline_path: Path = Field(default_factory=lambda: DEFAULT_CREW_TIMELINE_PATH)
    runs_jsonl_path: Path | None = None
    transcripts_dir: Path = Field(default_factory=lambda: DEFAULT_TRANSCRIPTS_DIR)
    ide_brain_dir: Path = Field(default_factory=lambda: DEFAULT_IDE_BRAIN_DIR)
    proc_net_dev_path: Path = Field(default_factory=lambda: DEFAULT_PROC_NET_DEV_PATH)
    net_counters_path: Path = Field(default_factory=lambda: DEFAULT_NET_COUNTERS_PATH)
    autopilot_state_dir: Path = Field(default_factory=lambda: DEFAULT_AUTOPILOT_STATE_DIR)
    uber_agent_chat_file: Path = Field(default_factory=lambda: DEFAULT_UBER_AGENT_CHAT_FILE)
    uber_agent_uploads_dir: Path = Field(default_factory=lambda: DEFAULT_UBER_AGENT_UPLOADS_DIR)
    agy_bin: str | None = None
    sysfs_root: Path = Field(default_factory=lambda: DEFAULT_SYSFS_ROOT)
    procfs_root: Path = Field(default_factory=lambda: DEFAULT_PROCFS_ROOT)
    archive_dir: Path = Field(default_factory=lambda: DEFAULT_ARCHIVE_DIR)
    data_root: Path = Field(default_factory=lambda: DEFAULT_DATA_ROOT)
    worktree_root: Path = Field(default_factory=lambda: DEFAULT_WORKTREE_ROOT)
    systemd_user_dir: Path = Field(default_factory=lambda: DEFAULT_SYSTEMD_USER_DIR)
    protected_projects: tuple[str, ...] = DEFAULT_PROTECTED_PROJECTS
    metrics_history_db: Path = Field(default_factory=lambda: DEFAULT_METRICS_HISTORY_DB)
    metrics_sample_interval_sec: float = Field(
        default=DEFAULT_METRICS_SAMPLE_INTERVAL_SEC, ge=0.0, le=3600.0
    )
    power_profile_file: Path = Field(default_factory=lambda: DEFAULT_POWER_PROFILE_FILE)
    security_loops_dir: Path = Field(default_factory=lambda: DEFAULT_SECURITY_LOOPS_DIR)
    refactor_loops_dir: Path = Field(default_factory=lambda: DEFAULT_REFACTOR_LOOPS_DIR)
    quality_chains_dir: Path = Field(default_factory=lambda: DEFAULT_QUALITY_CHAINS_DIR)
    cve_cache_dir: Path = Field(default_factory=lambda: DEFAULT_CVE_CACHE_DIR)
    cve_report_file: Path = Field(default_factory=lambda: DEFAULT_CVE_REPORT_FILE)
    cve_watch_config_file: Path = Field(default_factory=lambda: DEFAULT_CVE_WATCH_CONFIG_FILE)
    allowed_hosts: tuple[str, ...] = ()
    subprocess_timeout: float = Field(default=DEFAULT_SUBPROCESS_TIMEOUT, gt=0.0, le=5.0)

    @classmethod
    def from_env(
        cls,
        host: str | None = None,
        port: int | None = None,
    ) -> DashboardSettings:
        """Build settings from environment variables with optional CLI overrides."""
        resolved_host = host or os.environ.get("NOSTROMO_HQ_HOST") or DEFAULT_HOST
        resolved_port = port if port is not None else _env_port()
        home = Path.home()
        tickets_url = _env_str("NOSTROMO_HQ_TICKETS_API_URL")
        raw_workspace = os.environ.get("NOSTROMO_HQ_WORKSPACE_DIR")
        raw_telemetry = os.environ.get("NOSTROMO_HQ_TELEMETRY_FILE")

        return cls(
            host=resolved_host,
            port=resolved_port,
            host_pulse_bin=_env_str("NOSTROMO_HQ_HOST_PULSE_BIN"),
            workspace_dir=(
                Path(raw_workspace).expanduser() if raw_workspace else home / "workspace"
            ),
            telemetry_file=(
                Path(raw_telemetry).expanduser()
                if raw_telemetry
                else home / ".agent-telemetry" / "runs.jsonl"
            ),
            workload_user=_env_str("NOSTROMO_HQ_WORKLOAD_USER") or getpass.getuser(),
            repo_dir=_env_path("NOSTROMO_HQ_REPO_DIR", DEFAULT_REPO_DIR),
            proc_uptime_path=_env_path("NOSTROMO_HQ_PROC_UPTIME_FILE", DEFAULT_PROC_UPTIME_PATH),
            tickets_api_url=tickets_url.rstrip("/")
            if tickets_url is not None
            else DEFAULT_TICKETS_API_URL,
            crew_bin=_env_str("NOSTROMO_HQ_CREW_BIN"),
            crew_log_dir=_env_path("NOSTROMO_HQ_CREW_LOG_DIR", DEFAULT_CREW_LOG_DIR),
            crew_state_dir=_env_path("NOSTROMO_HQ_CREW_STATE_DIR", DEFAULT_CREW_STATE_DIR),
            crew_timeline_path=_env_path(
                "NOSTROMO_HQ_CREW_TIMELINE_FILE", DEFAULT_CREW_TIMELINE_PATH
            ),
            transcripts_dir=_env_path("NOSTROMO_HQ_TRANSCRIPTS_DIR", DEFAULT_TRANSCRIPTS_DIR),
            ide_brain_dir=_env_path("NOSTROMO_HQ_IDE_BRAIN_DIR", DEFAULT_IDE_BRAIN_DIR),
            proc_net_dev_path=_env_path("NOSTROMO_HQ_PROC_NET_DEV_FILE", DEFAULT_PROC_NET_DEV_PATH),
            net_counters_path=_env_path("NOSTROMO_HQ_NET_COUNTERS_FILE", DEFAULT_NET_COUNTERS_PATH),
            autopilot_state_dir=_env_path(
                "NOSTROMO_HQ_AUTOPILOT_STATE_DIR", DEFAULT_AUTOPILOT_STATE_DIR
            ),
            uber_agent_chat_file=_env_path(
                "NOSTROMO_HQ_UBER_AGENT_CHAT_FILE", DEFAULT_UBER_AGENT_CHAT_FILE
            ),
            uber_agent_uploads_dir=_env_path(
                "NOSTROMO_HQ_UBER_AGENT_UPLOADS_DIR", DEFAULT_UBER_AGENT_UPLOADS_DIR
            ),
            agy_bin=_env_str("NOSTROMO_HQ_AGY_BIN"),
            metrics_history_db=_env_path("NOSTROMO_HQ_METRICS_DB", DEFAULT_METRICS_HISTORY_DB),
            metrics_sample_interval_sec=_env_interval(),
            security_loops_dir=_env_path(
                "NOSTROMO_HQ_SECURITY_LOOPS_DIR", DEFAULT_SECURITY_LOOPS_DIR
            ),
            refactor_loops_dir=_env_path(
                "NOSTROMO_HQ_REFACTOR_LOOPS_DIR", DEFAULT_REFACTOR_LOOPS_DIR
            ),
            quality_chains_dir=_env_path(
                "NOSTROMO_HQ_QUALITY_CHAINS_DIR", DEFAULT_QUALITY_CHAINS_DIR
            ),
            cve_cache_dir=_env_path("NOSTROMO_HQ_CVE_CACHE_DIR", DEFAULT_CVE_CACHE_DIR),
            cve_report_file=_env_path("NOSTROMO_HQ_CVE_REPORT_FILE", DEFAULT_CVE_REPORT_FILE),
            cve_watch_config_file=_env_path(
                "NOSTROMO_HQ_CVE_WATCH_CONFIG_FILE", DEFAULT_CVE_WATCH_CONFIG_FILE
            ),
            allowed_hosts=parse_allowed_hosts(os.environ.get("NOSTROMO_HQ_ALLOWED_HOSTS")),
        )


def _env_str(name: str) -> str | None:
    """Return the stripped env var, or None when unset/blank."""
    raw = os.environ.get(name)
    return raw.strip() if raw and raw.strip() else None


def _env_path(name: str, default: Path) -> Path:
    """Return the env var as an expanded Path, or ``default`` when unset/blank."""
    value = _env_str(name)
    return Path(value).expanduser() if value else default


def _env_port() -> int:
    """Parse ``NOSTROMO_HQ_PORT`` falling back to the default on invalid input."""
    env_port = os.environ.get("NOSTROMO_HQ_PORT")
    if not env_port:
        return DEFAULT_PORT
    try:
        return int(env_port)
    except ValueError:
        logger.warning(
            "Invalid NOSTROMO_HQ_PORT value %r; falling back to %d", env_port, DEFAULT_PORT
        )
        return DEFAULT_PORT


def _env_interval() -> float:
    """Parse the metrics sample interval (0..3600s), else the default."""
    value = _env_str("NOSTROMO_HQ_METRICS_SAMPLE_INTERVAL_SEC")
    if value:
        try:
            parsed = float(value)
        except ValueError:
            return DEFAULT_METRICS_SAMPLE_INTERVAL_SEC
        if 0.0 <= parsed <= 3600.0:
            return parsed
    return DEFAULT_METRICS_SAMPLE_INTERVAL_SEC
