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
DEFAULT_CODEX_SESSIONS_DIR = Path.home() / ".codex" / "sessions"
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
    codex_sessions_dir: Path = Field(default_factory=lambda: DEFAULT_CODEX_SESSIONS_DIR)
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

        resolved_port = port
        if resolved_port is None:
            env_port = os.environ.get("NOSTROMO_HQ_PORT")
            if env_port:
                try:
                    resolved_port = int(env_port)
                except ValueError:
                    logger.warning(
                        "Invalid NOSTROMO_HQ_PORT value %r; falling back to %d",
                        env_port,
                        DEFAULT_PORT,
                    )
                    resolved_port = DEFAULT_PORT
            else:
                resolved_port = DEFAULT_PORT

        raw_host_pulse = os.environ.get("NOSTROMO_HQ_HOST_PULSE_BIN")
        host_pulse_bin = (
            raw_host_pulse.strip() if raw_host_pulse and raw_host_pulse.strip() else None
        )

        raw_workspace = os.environ.get("NOSTROMO_HQ_WORKSPACE_DIR")
        workspace_dir = (
            Path(raw_workspace).expanduser() if raw_workspace else Path.home() / "workspace"
        )

        raw_telemetry = os.environ.get("NOSTROMO_HQ_TELEMETRY_FILE")
        telemetry_file = (
            Path(raw_telemetry).expanduser()
            if raw_telemetry
            else Path.home() / ".agent-telemetry" / "runs.jsonl"
        )

        raw_user = os.environ.get("NOSTROMO_HQ_WORKLOAD_USER")
        workload_user = raw_user.strip() if raw_user and raw_user.strip() else getpass.getuser()

        raw_repo_dir = os.environ.get("NOSTROMO_HQ_REPO_DIR")
        repo_dir = (
            Path(raw_repo_dir.strip()).expanduser()
            if raw_repo_dir and raw_repo_dir.strip()
            else DEFAULT_REPO_DIR
        )

        raw_proc_uptime = os.environ.get("NOSTROMO_HQ_PROC_UPTIME_FILE")
        proc_uptime_path = (
            Path(raw_proc_uptime.strip()).expanduser()
            if raw_proc_uptime and raw_proc_uptime.strip()
            else DEFAULT_PROC_UPTIME_PATH
        )

        raw_tickets_url = os.environ.get("NOSTROMO_HQ_TICKETS_API_URL")
        tickets_api_url = (
            raw_tickets_url.strip().rstrip("/")
            if raw_tickets_url and raw_tickets_url.strip()
            else DEFAULT_TICKETS_API_URL
        )

        raw_crew_bin = os.environ.get("NOSTROMO_HQ_CREW_BIN")
        crew_bin = raw_crew_bin.strip() if raw_crew_bin and raw_crew_bin.strip() else None

        raw_crew_log_dir = os.environ.get("NOSTROMO_HQ_CREW_LOG_DIR")
        crew_log_dir = (
            Path(raw_crew_log_dir.strip()).expanduser()
            if raw_crew_log_dir and raw_crew_log_dir.strip()
            else DEFAULT_CREW_LOG_DIR
        )

        raw_crew_state_dir = os.environ.get("NOSTROMO_HQ_CREW_STATE_DIR")
        crew_state_dir = (
            Path(raw_crew_state_dir.strip()).expanduser()
            if raw_crew_state_dir and raw_crew_state_dir.strip()
            else DEFAULT_CREW_STATE_DIR
        )

        raw_crew_timeline = os.environ.get("NOSTROMO_HQ_CREW_TIMELINE_FILE")
        crew_timeline_path = (
            Path(raw_crew_timeline.strip()).expanduser()
            if raw_crew_timeline and raw_crew_timeline.strip()
            else DEFAULT_CREW_TIMELINE_PATH
        )

        raw_transcripts_dir = os.environ.get("NOSTROMO_HQ_TRANSCRIPTS_DIR")
        transcripts_dir = (
            Path(raw_transcripts_dir.strip()).expanduser()
            if raw_transcripts_dir and raw_transcripts_dir.strip()
            else DEFAULT_TRANSCRIPTS_DIR
        )

        raw_ide_brain_dir = os.environ.get("NOSTROMO_HQ_IDE_BRAIN_DIR")
        ide_brain_dir = (
            Path(raw_ide_brain_dir.strip()).expanduser()
            if raw_ide_brain_dir and raw_ide_brain_dir.strip()
            else DEFAULT_IDE_BRAIN_DIR
        )

        raw_codex_sessions_dir = os.environ.get("NOSTROMO_HQ_CODEX_SESSIONS_DIR")
        codex_sessions_dir = (
            Path(raw_codex_sessions_dir.strip()).expanduser()
            if raw_codex_sessions_dir and raw_codex_sessions_dir.strip()
            else DEFAULT_CODEX_SESSIONS_DIR
        )

        raw_proc_net_dev = os.environ.get("NOSTROMO_HQ_PROC_NET_DEV_FILE")
        proc_net_dev_path = (
            Path(raw_proc_net_dev.strip()).expanduser()
            if raw_proc_net_dev and raw_proc_net_dev.strip()
            else DEFAULT_PROC_NET_DEV_PATH
        )

        raw_net_counters = os.environ.get("NOSTROMO_HQ_NET_COUNTERS_FILE")
        net_counters_path = (
            Path(raw_net_counters.strip()).expanduser()
            if raw_net_counters and raw_net_counters.strip()
            else DEFAULT_NET_COUNTERS_PATH
        )

        raw_autopilot_state_dir = os.environ.get("NOSTROMO_HQ_AUTOPILOT_STATE_DIR")
        autopilot_state_dir = (
            Path(raw_autopilot_state_dir.strip()).expanduser()
            if raw_autopilot_state_dir and raw_autopilot_state_dir.strip()
            else DEFAULT_AUTOPILOT_STATE_DIR
        )

        raw_uber_chat_file = os.environ.get("NOSTROMO_HQ_UBER_AGENT_CHAT_FILE")
        uber_agent_chat_file = (
            Path(raw_uber_chat_file.strip()).expanduser()
            if raw_uber_chat_file and raw_uber_chat_file.strip()
            else DEFAULT_UBER_AGENT_CHAT_FILE
        )

        raw_uber_uploads_dir = os.environ.get("NOSTROMO_HQ_UBER_AGENT_UPLOADS_DIR")
        uber_agent_uploads_dir = (
            Path(raw_uber_uploads_dir.strip()).expanduser()
            if raw_uber_uploads_dir and raw_uber_uploads_dir.strip()
            else DEFAULT_UBER_AGENT_UPLOADS_DIR
        )

        raw_agy_bin = os.environ.get("NOSTROMO_HQ_AGY_BIN")
        agy_bin = raw_agy_bin.strip() if raw_agy_bin and raw_agy_bin.strip() else None

        raw_metrics_db = os.environ.get("NOSTROMO_HQ_METRICS_DB")
        metrics_history_db = (
            Path(raw_metrics_db.strip()).expanduser()
            if raw_metrics_db and raw_metrics_db.strip()
            else DEFAULT_METRICS_HISTORY_DB
        )
        raw_interval = os.environ.get("NOSTROMO_HQ_METRICS_SAMPLE_INTERVAL_SEC")
        metrics_sample_interval_sec = DEFAULT_METRICS_SAMPLE_INTERVAL_SEC
        if raw_interval and raw_interval.strip():
            try:
                parsed_interval = float(raw_interval.strip())
                if 0.0 <= parsed_interval <= 3600.0:
                    metrics_sample_interval_sec = parsed_interval
            except ValueError:
                pass

        raw_security_loops_dir = os.environ.get("NOSTROMO_HQ_SECURITY_LOOPS_DIR")
        security_loops_dir = (
            Path(raw_security_loops_dir.strip()).expanduser()
            if raw_security_loops_dir and raw_security_loops_dir.strip()
            else DEFAULT_SECURITY_LOOPS_DIR
        )

        raw_refactor_loops_dir = os.environ.get("NOSTROMO_HQ_REFACTOR_LOOPS_DIR")
        refactor_loops_dir = (
            Path(raw_refactor_loops_dir.strip()).expanduser()
            if raw_refactor_loops_dir and raw_refactor_loops_dir.strip()
            else DEFAULT_REFACTOR_LOOPS_DIR
        )

        raw_quality_chains_dir = os.environ.get("NOSTROMO_HQ_QUALITY_CHAINS_DIR")
        quality_chains_dir = (
            Path(raw_quality_chains_dir.strip()).expanduser()
            if raw_quality_chains_dir and raw_quality_chains_dir.strip()
            else DEFAULT_QUALITY_CHAINS_DIR
        )

        raw_cve_cache_dir = os.environ.get("NOSTROMO_HQ_CVE_CACHE_DIR")
        cve_cache_dir = (
            Path(raw_cve_cache_dir.strip()).expanduser()
            if raw_cve_cache_dir and raw_cve_cache_dir.strip()
            else DEFAULT_CVE_CACHE_DIR
        )

        raw_cve_report_file = os.environ.get("NOSTROMO_HQ_CVE_REPORT_FILE")
        cve_report_file = (
            Path(raw_cve_report_file.strip()).expanduser()
            if raw_cve_report_file and raw_cve_report_file.strip()
            else DEFAULT_CVE_REPORT_FILE
        )

        raw_cve_watch_config = os.environ.get("NOSTROMO_HQ_CVE_WATCH_CONFIG_FILE")
        cve_watch_config_file = (
            Path(raw_cve_watch_config.strip()).expanduser()
            if raw_cve_watch_config and raw_cve_watch_config.strip()
            else DEFAULT_CVE_WATCH_CONFIG_FILE
        )

        allowed_hosts = parse_allowed_hosts(os.environ.get("NOSTROMO_HQ_ALLOWED_HOSTS"))

        return cls(
            host=resolved_host,
            port=resolved_port,
            host_pulse_bin=host_pulse_bin,
            workspace_dir=workspace_dir,
            telemetry_file=telemetry_file,
            workload_user=workload_user,
            repo_dir=repo_dir,
            proc_uptime_path=proc_uptime_path,
            tickets_api_url=tickets_api_url,
            crew_bin=crew_bin,
            crew_log_dir=crew_log_dir,
            crew_state_dir=crew_state_dir,
            crew_timeline_path=crew_timeline_path,
            transcripts_dir=transcripts_dir,
            ide_brain_dir=ide_brain_dir,
            codex_sessions_dir=codex_sessions_dir,
            proc_net_dev_path=proc_net_dev_path,
            net_counters_path=net_counters_path,
            autopilot_state_dir=autopilot_state_dir,
            uber_agent_chat_file=uber_agent_chat_file,
            uber_agent_uploads_dir=uber_agent_uploads_dir,
            agy_bin=agy_bin,
            metrics_history_db=metrics_history_db,
            metrics_sample_interval_sec=metrics_sample_interval_sec,
            security_loops_dir=security_loops_dir,
            refactor_loops_dir=refactor_loops_dir,
            quality_chains_dir=quality_chains_dir,
            cve_cache_dir=cve_cache_dir,
            cve_report_file=cve_report_file,
            cve_watch_config_file=cve_watch_config_file,
            allowed_hosts=allowed_hosts,
        )
