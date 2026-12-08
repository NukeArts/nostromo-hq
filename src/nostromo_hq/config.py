"""Runtime configuration for nostromo-hq."""

from __future__ import annotations

import getpass
import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
DEFAULT_SUBPROCESS_TIMEOUT = 4.5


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

        return cls(
            host=resolved_host,
            port=resolved_port,
            host_pulse_bin=host_pulse_bin,
            workspace_dir=workspace_dir,
            telemetry_file=telemetry_file,
            workload_user=workload_user,
        )
