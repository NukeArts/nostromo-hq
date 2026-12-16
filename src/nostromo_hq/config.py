"""Runtime configuration for nostromo-hq."""

from __future__ import annotations

import getpass
import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field, field_validator, model_validator

from nostromo_hq.security import normalize_auth_token, parse_allowed_hosts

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
DEFAULT_GEMINI_DIR = Path.home() / ".gemini"
DEFAULT_CODEX_SESSIONS_DIR = Path.home() / ".codex" / "sessions"
DEFAULT_PROC_NET_DEV_PATH = Path("/proc/net/dev")
DEFAULT_NET_COUNTERS_PATH = Path.home() / ".local" / "share" / "nostromo-hq" / "net-counters.jsonl"
DEFAULT_AUTOPILOT_STATE_DIR = Path.home() / ".local" / "share" / "nostromo-autopilot"
DEFAULT_UBER_AGENT_CHAT_FILE = (
    Path.home() / ".local" / "share" / "nostromo-hq" / "uber-agent-chat.json"
)
DEFAULT_UBER_AGENT_SESSIONS_DIR = (
    Path.home() / ".local" / "share" / "nostromo-hq" / "uber-agent-sessions"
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


def _env_str(
    name: str,
    default: str,
    *,
    rstrip_chars: str | None = None,
) -> str:
    """Read a non-empty stripped environment variable or return default."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    if not cleaned:
        return default
    return cleaned.rstrip(rstrip_chars) if rstrip_chars is not None else cleaned


def _env_optional_str(name: str) -> str | None:
    """Read an optional non-empty stripped environment variable."""
    raw = os.environ.get(name)
    if raw is None:
        return None
    cleaned = raw.strip()
    return cleaned or None


def _env_bool(name: str, default: bool = False) -> bool:
    """Read a boolean environment flag ('1', 'true', 'yes', 'on' -> True)."""
    raw = _env_optional_str(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _env_path(name: str, default: Path) -> Path:
    """Read an expanded Path from an environment variable or return default."""
    raw = _env_optional_str(name)
    return Path(raw).expanduser() if raw is not None else default


def _env_int(name: str, default: int, *, override: int | None = None) -> int:
    """Read an integer environment variable with optional explicit override."""
    if override is not None:
        return override
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Invalid %s value %r; falling back to %d", name, raw, default)
        return default


def _env_float(
    name: str,
    default: float,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Read a bounded float environment variable or return default on parse/range error."""
    raw = _env_optional_str(name)
    if raw is None:
        return default
    try:
        parsed = float(raw)
    except ValueError:
        return default
    if min_value is not None and parsed < min_value:
        return default
    if max_value is not None and parsed > max_value:
        return default
    return parsed


def parse_trusted_git_workspaces(raw: str | None) -> tuple[str, ...]:
    """Parse comma-separated NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES into stripped project names."""
    if not raw:
        return ()
    names: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        names.append(cleaned)
    return tuple(names)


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
    gemini_dir: Path = Field(default_factory=lambda: DEFAULT_GEMINI_DIR)
    codex_sessions_dir: Path = Field(default_factory=lambda: DEFAULT_CODEX_SESSIONS_DIR)
    proc_net_dev_path: Path = Field(default_factory=lambda: DEFAULT_PROC_NET_DEV_PATH)
    net_counters_path: Path = Field(default_factory=lambda: DEFAULT_NET_COUNTERS_PATH)
    autopilot_state_dir: Path = Field(default_factory=lambda: DEFAULT_AUTOPILOT_STATE_DIR)
    uber_agent_chat_file: Path = Field(default_factory=lambda: DEFAULT_UBER_AGENT_CHAT_FILE)
    uber_agent_sessions_dir: Path | None = None
    uber_agent_uploads_dir: Path = Field(default_factory=lambda: DEFAULT_UBER_AGENT_UPLOADS_DIR)
    agy_bin: str | None = None
    sysfs_root: Path = Field(default_factory=lambda: DEFAULT_SYSFS_ROOT)
    procfs_root: Path = Field(default_factory=lambda: DEFAULT_PROCFS_ROOT)
    archive_dir: Path = Field(default_factory=lambda: DEFAULT_ARCHIVE_DIR)
    data_root: Path = Field(default_factory=lambda: DEFAULT_DATA_ROOT)
    worktree_root: Path = Field(default_factory=lambda: DEFAULT_WORKTREE_ROOT)
    systemd_user_dir: Path = Field(default_factory=lambda: DEFAULT_SYSTEMD_USER_DIR)
    protected_projects: tuple[str, ...] = DEFAULT_PROTECTED_PROJECTS
    trusted_git_workspaces: tuple[str, ...] = ()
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
    auth_token: str | None = Field(default=None, repr=False)
    allow_insecure_bind: bool = False
    ssl_certfile: Path | None = None
    ssl_keyfile: Path | None = None
    proxy_headers: bool = False
    forwarded_allow_ips: str | None = None
    uber_agent_skip_permissions: bool = False
    subprocess_timeout: float = Field(default=DEFAULT_SUBPROCESS_TIMEOUT, gt=0.0, le=5.0)

    @property
    def tls_enabled(self) -> bool:
        """Return True when both TLS certificate and private key paths are configured."""
        return self.ssl_certfile is not None and self.ssl_keyfile is not None

    @field_validator("auth_token", mode="before")
    @classmethod
    def _normalize_auth_token_field(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            return normalize_auth_token(value)
        return str(value).strip() or None

    @field_validator("ssl_certfile", "ssl_keyfile", mode="before")
    @classmethod
    def _normalize_optional_path_field(cls, value: object) -> Path | None:
        if value is None:
            return None
        if isinstance(value, Path):
            cleaned = str(value).strip()
            return Path(cleaned).expanduser() if cleaned else None
        if isinstance(value, str):
            cleaned = value.strip()
            return Path(cleaned).expanduser() if cleaned else None
        return Path(str(value).strip()).expanduser()

    @field_validator("trusted_git_workspaces", mode="before")
    @classmethod
    def _normalize_trusted_git_workspaces_field(cls, value: object) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, str):
            return parse_trusted_git_workspaces(value)
        if isinstance(value, (list, tuple, set, frozenset)):
            names: list[str] = []
            seen: set[str] = set()
            for item in value:
                cleaned = str(item).strip()
                if not cleaned or cleaned in seen:
                    continue
                seen.add(cleaned)
                names.append(cleaned)
            return tuple(names)
        return parse_trusted_git_workspaces(str(value))

    @field_validator("forwarded_allow_ips", mode="before")
    @classmethod
    def _normalize_forwarded_allow_ips_field(cls, value: object) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @model_validator(mode="after")
    def _validate_tls_pair(self) -> DashboardSettings:
        if bool(self.ssl_certfile) != bool(self.ssl_keyfile):
            msg = "Both ssl_certfile and ssl_keyfile must be provided together to enable TLS."
            raise ValueError(msg)
        return self

    @classmethod
    def from_env(
        cls,
        host: str | None = None,
        port: int | None = None,
        *,
        ssl_certfile: str | Path | None = None,
        ssl_keyfile: str | Path | None = None,
        proxy_headers: bool | None = None,
        forwarded_allow_ips: str | None = None,
    ) -> DashboardSettings:
        """Build settings from environment variables with optional CLI overrides."""
        home = Path.home()
        resolved_ssl_certfile: str | Path | None = (
            ssl_certfile
            if ssl_certfile is not None
            else _env_optional_str("NOSTROMO_HQ_SSL_CERTFILE")
        )
        resolved_ssl_keyfile: str | Path | None = (
            ssl_keyfile if ssl_keyfile is not None else _env_optional_str("NOSTROMO_HQ_SSL_KEYFILE")
        )
        resolved_proxy_headers = (
            proxy_headers
            if proxy_headers is not None
            else _env_bool("NOSTROMO_HQ_PROXY_HEADERS", default=False)
        )
        resolved_forwarded_allow_ips = (
            forwarded_allow_ips
            if forwarded_allow_ips is not None
            else _env_optional_str("NOSTROMO_HQ_FORWARDED_ALLOW_IPS")
        )
        return cls(
            host=host or os.environ.get("NOSTROMO_HQ_HOST") or DEFAULT_HOST,
            port=_env_int("NOSTROMO_HQ_PORT", DEFAULT_PORT, override=port),
            host_pulse_bin=_env_optional_str("NOSTROMO_HQ_HOST_PULSE_BIN"),
            workspace_dir=_env_path("NOSTROMO_HQ_WORKSPACE_DIR", home / "workspace"),
            telemetry_file=_env_path(
                "NOSTROMO_HQ_TELEMETRY_FILE",
                home / ".agent-telemetry" / "runs.jsonl",
            ),
            workload_user=_env_str("NOSTROMO_HQ_WORKLOAD_USER", getpass.getuser()),
            repo_dir=_env_path("NOSTROMO_HQ_REPO_DIR", DEFAULT_REPO_DIR),
            proc_uptime_path=_env_path("NOSTROMO_HQ_PROC_UPTIME_FILE", DEFAULT_PROC_UPTIME_PATH),
            tickets_api_url=_env_str(
                "NOSTROMO_HQ_TICKETS_API_URL",
                DEFAULT_TICKETS_API_URL,
                rstrip_chars="/",
            ),
            crew_bin=_env_optional_str("NOSTROMO_HQ_CREW_BIN"),
            crew_log_dir=_env_path("NOSTROMO_HQ_CREW_LOG_DIR", DEFAULT_CREW_LOG_DIR),
            crew_state_dir=_env_path("NOSTROMO_HQ_CREW_STATE_DIR", DEFAULT_CREW_STATE_DIR),
            crew_timeline_path=_env_path(
                "NOSTROMO_HQ_CREW_TIMELINE_FILE", DEFAULT_CREW_TIMELINE_PATH
            ),
            transcripts_dir=_env_path("NOSTROMO_HQ_TRANSCRIPTS_DIR", DEFAULT_TRANSCRIPTS_DIR),
            ide_brain_dir=_env_path("NOSTROMO_HQ_IDE_BRAIN_DIR", DEFAULT_IDE_BRAIN_DIR),
            gemini_dir=_env_path("NOSTROMO_HQ_GEMINI_DIR", DEFAULT_GEMINI_DIR),
            codex_sessions_dir=_env_path(
                "NOSTROMO_HQ_CODEX_SESSIONS_DIR", DEFAULT_CODEX_SESSIONS_DIR
            ),
            proc_net_dev_path=_env_path("NOSTROMO_HQ_PROC_NET_DEV_FILE", DEFAULT_PROC_NET_DEV_PATH),
            net_counters_path=_env_path("NOSTROMO_HQ_NET_COUNTERS_FILE", DEFAULT_NET_COUNTERS_PATH),
            autopilot_state_dir=_env_path(
                "NOSTROMO_HQ_AUTOPILOT_STATE_DIR", DEFAULT_AUTOPILOT_STATE_DIR
            ),
            uber_agent_chat_file=_env_path(
                "NOSTROMO_HQ_UBER_AGENT_CHAT_FILE", DEFAULT_UBER_AGENT_CHAT_FILE
            ),
            uber_agent_sessions_dir=(
                Path(raw_sessions_dir).expanduser()
                if (raw_sessions_dir := _env_optional_str("NOSTROMO_HQ_UBER_AGENT_SESSIONS_DIR"))
                is not None
                else None
            ),
            uber_agent_uploads_dir=_env_path(
                "NOSTROMO_HQ_UBER_AGENT_UPLOADS_DIR", DEFAULT_UBER_AGENT_UPLOADS_DIR
            ),
            agy_bin=_env_optional_str("NOSTROMO_HQ_AGY_BIN"),
            metrics_history_db=_env_path("NOSTROMO_HQ_METRICS_DB", DEFAULT_METRICS_HISTORY_DB),
            metrics_sample_interval_sec=_env_float(
                "NOSTROMO_HQ_METRICS_SAMPLE_INTERVAL_SEC",
                DEFAULT_METRICS_SAMPLE_INTERVAL_SEC,
                min_value=0.0,
                max_value=3600.0,
            ),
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
            trusted_git_workspaces=parse_trusted_git_workspaces(
                os.environ.get("NOSTROMO_HQ_TRUSTED_GIT_WORKSPACES")
            ),
            auth_token=_env_optional_str("NOSTROMO_HQ_AUTH_TOKEN"),
            allow_insecure_bind=_env_bool("NOSTROMO_HQ_ALLOW_INSECURE_BIND", default=False),
            ssl_certfile=resolved_ssl_certfile,
            ssl_keyfile=resolved_ssl_keyfile,
            proxy_headers=resolved_proxy_headers,
            forwarded_allow_ips=resolved_forwarded_allow_ips,
            uber_agent_skip_permissions=_env_bool(
                "NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS",
                default=False,
            ),
        )
