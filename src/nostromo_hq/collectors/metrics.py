"""Collector 1: Host & Cgroup metrics via host-pulse."""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
from pathlib import Path

from pydantic import ValidationError

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import HostPulseSnapshot, MetricsPayload, UptimeSource

logger = logging.getLogger(__name__)


def resolve_host_pulse_binary(settings: DashboardSettings) -> str | None:
    """Resolve host-pulse binary path in priority order."""
    if settings.host_pulse_bin:
        configured = Path(settings.host_pulse_bin).expanduser()
        if configured.is_file() and os.access(configured, os.X_OK):
            return str(configured)
        found_override = shutil.which(settings.host_pulse_bin)
        if found_override:
            return found_override
        return None

    in_path = shutil.which("host-pulse")
    if in_path:
        return in_path

    fallback = settings.workspace_dir / "host-pulse" / ".venv" / "bin" / "host-pulse"
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)

    return None


def read_proc_uptime(path: Path) -> float | None:
    """Read host uptime seconds from a /proc/uptime-compatible file."""
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Failed to read host uptime from %s: %s", path, exc)
        return None

    tokens = raw.split()
    if not tokens:
        logger.warning("Host uptime file is empty: %s", path)
        return None

    try:
        uptime_seconds = float(tokens[0])
    except ValueError:
        logger.warning("Malformed host uptime token %r in %s", tokens[0], path)
        return None

    if not math.isfinite(uptime_seconds) or uptime_seconds < 0.0:
        logger.warning("Invalid host uptime value %r in %s", uptime_seconds, path)
        return None

    return uptime_seconds


def collect_metrics(settings: DashboardSettings) -> MetricsPayload:
    """Invoke host-pulse --format json and validate output."""
    binary = resolve_host_pulse_binary(settings)
    if not binary:
        message = (
            f"Configured host-pulse binary not found or not executable: {settings.host_pulse_bin}"
            if settings.host_pulse_bin
            else "host-pulse executable not found in PATH or workspace fallback"
        )
        logger.warning("Host metrics unavailable: %s", message)
        return MetricsPayload(status="unavailable", error=message)

    try:
        completed = subprocess.run(
            [binary, "--format", "json"],
            capture_output=True,
            text=True,
            timeout=settings.subprocess_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"host-pulse timed out after {settings.subprocess_timeout:.1f}s"
        logger.warning("%s (binary=%s)", message, binary)
        return MetricsPayload(status="unavailable", error=message, source=binary)
    except OSError as exc:
        message = f"Failed to execute host-pulse: {exc}"
        logger.warning("%s (binary=%s)", message, binary)
        return MetricsPayload(status="unavailable", error=message, source=binary)

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        detail = f": {stderr}" if stderr else ""
        message = f"host-pulse exited with code {completed.returncode}{detail}"
        logger.warning("%s (binary=%s)", message, binary)
        return MetricsPayload(status="unavailable", error=message, source=binary)

    try:
        raw_payload = json.loads(completed.stdout)
        snapshot = HostPulseSnapshot.model_validate(raw_payload)
    except (json.JSONDecodeError, ValidationError) as exc:
        message = f"Invalid JSON output from host-pulse: {exc}"
        logger.warning("%s (binary=%s)", message, binary)
        return MetricsPayload(status="degraded", error=message, source=binary)

    uptime_seconds: float | None = snapshot.extract_uptime_seconds()
    uptime_source: UptimeSource | None = None
    if uptime_seconds is not None:
        uptime_source = "host-pulse"
    else:
        fallback_uptime = read_proc_uptime(settings.proc_uptime_path)
        if fallback_uptime is not None:
            uptime_seconds = fallback_uptime
            uptime_source = "/proc/uptime"

    return MetricsPayload(
        status="ok",
        error=None,
        source=binary,
        cpu=snapshot.cpu,
        memory=snapshot.memory,
        disk=snapshot.disk,
        cgroup=snapshot.cgroup,
        uptime_seconds=uptime_seconds,
        uptime_source=uptime_source,
    )
