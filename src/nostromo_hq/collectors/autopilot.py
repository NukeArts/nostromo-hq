"""Autopilot status collector and pause/resume/trigger controller."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import AutopilotStatus

logger = logging.getLogger(__name__)

AUTOPILOT_TIMER_UNIT = "nostromo-autopilot.timer"
AUTOPILOT_SERVICE_UNIT = "nostromo-autopilot.service"
PAUSE_FILENAME = "PAUSED"

_SYSTEMD_TS_RE = re.compile(
    r"^(?:[A-Za-z]{3}\s+)?(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:\s+(\S+))?$"
)
_NUMERIC_OFFSET_RE = re.compile(r"^[+-]\d{2}:?\d{2}$")


class AutopilotControlError(Exception):
    """Raised when an Autopilot control mutation is rejected or unavailable."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _pause_file_path(settings: DashboardSettings) -> Path:
    """Return the absolute path to the Autopilot PAUSED sentinel file."""
    expanded = settings.autopilot_state_dir.expanduser()
    try:
        resolved = expanded.resolve()
    except (OSError, RuntimeError) as exc:
        logger.warning("Failed to resolve Autopilot state dir %s: %s", expanded, exc)
        resolved = Path(os.path.abspath(expanded))
    return resolved / PAUSE_FILENAME


def _local_tz() -> Any:
    """Return the host's current local timezone info."""
    return datetime.now().astimezone().tzinfo


def _format_epoch_us(raw_us: object) -> str | None:
    """Convert Unix epoch microseconds from systemd JSON to local ISO-8601."""
    if isinstance(raw_us, bool) or not isinstance(raw_us, (int, float)):
        return None
    if not math.isfinite(raw_us) or raw_us <= 0:
        return None
    try:
        dt = datetime.fromtimestamp(raw_us / 1_000_000, tz=UTC).astimezone()
    except (OverflowError, OSError, ValueError):
        return None
    return dt.isoformat(timespec="seconds")


def _parse_systemd_timestamp(raw: str | None) -> str | None:
    """Parse a systemctl show timestamp value into a local timezone-aware ISO-8601 string."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() in {"n/a", "infinity", "0", "none", "null"}:
        return None

    # Unix epoch seconds format (@1797077560 or @1797077560.123456)
    if cleaned.startswith("@"):
        try:
            seconds = float(cleaned[1:])
        except ValueError:
            return None
        if not math.isfinite(seconds) or seconds <= 0:
            return None
        try:
            return (
                datetime.fromtimestamp(seconds, tz=UTC).astimezone().isoformat(timespec="seconds")
            )
        except (OverflowError, OSError, ValueError):
            return None

    # ISO-8601 format (with optional Z suffix)
    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None:
            parsed_iso = parsed_iso.replace(tzinfo=_local_tz())
        else:
            parsed_iso = parsed_iso.astimezone()
        return parsed_iso.isoformat(timespec="seconds")
    except ValueError:
        pass

    # Human-readable systemd format: "Sat 2026-12-12 13:12:40 CET" / "UTC" / "+0100"
    match = _SYSTEMD_TS_RE.match(cleaned)
    if not match:
        return None
    date_part, tz_token = match.group(1), match.group(2)
    try:
        naive = datetime.strptime(date_part, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None

    if tz_token:
        upper_tz = tz_token.upper()
        if upper_tz in {"UTC", "GMT"}:
            aware = naive.replace(tzinfo=UTC).astimezone()
            return aware.isoformat(timespec="seconds")
        if _NUMERIC_OFFSET_RE.match(tz_token):
            compact_offset = tz_token.replace(":", "")
            try:
                aware = datetime.strptime(
                    f"{date_part} {compact_offset}", "%Y-%m-%d %H:%M:%S %z"
                ).astimezone()
                return aware.isoformat(timespec="seconds")
            except ValueError:
                pass

    return naive.replace(tzinfo=_local_tz()).isoformat(timespec="seconds")


def _parse_show_output(stdout: str) -> dict[str, str]:
    """Parse key=value lines emitted by `systemctl --user show`."""
    props: dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            props[key] = value.strip()
    return props


def _run_systemctl(args: list[str], timeout: float) -> subprocess.CompletedProcess[str] | None:
    """Invoke `systemctl --user ...`, returning None and logging on execution failure."""
    cmd = ["systemctl", "--user", *args]
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        logger.warning("systemctl binary not found while querying Autopilot status")
        return None
    except subprocess.TimeoutExpired:
        logger.warning("Timed out running %s after %.1fs", " ".join(cmd), timeout)
        return None
    except OSError as exc:
        logger.warning("OS error running %s: %s", " ".join(cmd), exc)
        return None


def _extract_list_timers_timestamps(stdout: str) -> tuple[str | None, str | None]:
    """Extract (next_run_at, last_run_at) from `systemctl --user list-timers --output=json`."""
    text = stdout.strip()
    if not text:
        return None, None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.warning("Malformed JSON from systemctl list-timers: %s", exc)
        return None, None

    if not isinstance(parsed, list):
        logger.warning("Unexpected non-list JSON from systemctl list-timers")
        return None, None

    entry: dict[str, Any] | None = None
    for item in parsed:
        if isinstance(item, dict) and item.get("unit") == AUTOPILOT_TIMER_UNIT:
            entry = item
            break
    if (
        entry is None
        and len(parsed) == 1
        and isinstance(parsed[0], dict)
        and "unit" not in parsed[0]
    ):
        entry = parsed[0]

    if entry is None:
        return None, None

    return _format_epoch_us(entry.get("next")), _format_epoch_us(entry.get("last"))


def collect_autopilot_status(settings: DashboardSettings) -> AutopilotStatus:
    """Collect live Autopilot pause state, systemd timer status, and sweep schedule."""
    pause_path = _pause_file_path(settings)
    try:
        paused = pause_path.exists()
    except OSError as exc:
        logger.warning("Failed to inspect Autopilot pause file %s: %s", pause_path, exc)
        paused = False
    enabled = not paused
    pause_file_str = str(pause_path)

    fallback = AutopilotStatus(
        enabled=enabled,
        paused=paused,
        timer_active=False,
        sweep_running=False,
        next_run_at=None,
        last_run_at=None,
        pause_file=pause_file_str,
    )

    timer_proc = _run_systemctl(
        [
            "show",
            AUTOPILOT_TIMER_UNIT,
            "-p",
            "ActiveState",
            "-p",
            "SubState",
            "-p",
            "LastTriggerUSec",
            "-p",
            "NextElapseUSecRealtime",
            "--no-pager",
        ],
        timeout=settings.subprocess_timeout,
    )
    if timer_proc is None:
        return fallback
    if timer_proc.returncode != 0:
        logger.warning(
            "systemctl --user show %s exited with %d: %s",
            AUTOPILOT_TIMER_UNIT,
            timer_proc.returncode,
            (timer_proc.stderr or "").strip(),
        )
        return fallback

    timer_props = _parse_show_output(timer_proc.stdout)
    timer_active = timer_props.get("ActiveState", "").strip().lower() == "active"

    service_props: dict[str, str] = {}
    service_proc = _run_systemctl(
        [
            "show",
            AUTOPILOT_SERVICE_UNIT,
            "-p",
            "ActiveState",
            "-p",
            "SubState",
            "-p",
            "ExecMainStartTimestamp",
            "--no-pager",
        ],
        timeout=settings.subprocess_timeout,
    )
    if service_proc is None:
        return fallback
    if service_proc.returncode != 0:
        logger.warning(
            "systemctl --user show %s exited with %d: %s",
            AUTOPILOT_SERVICE_UNIT,
            service_proc.returncode,
            (service_proc.stderr or "").strip(),
        )
    else:
        service_props = _parse_show_output(service_proc.stdout)

    svc_active = service_props.get("ActiveState", "").strip().lower()
    svc_sub = service_props.get("SubState", "").strip().lower()
    sweep_running = svc_active in {"active", "activating"} or svc_sub in {"start", "running"}

    next_run_at: str | None = None
    last_run_at: str | None = None
    timers_proc = _run_systemctl(
        [
            "list-timers",
            AUTOPILOT_TIMER_UNIT,
            "--all",
            "--output=json",
            "--no-pager",
        ],
        timeout=settings.subprocess_timeout,
    )
    if timers_proc is not None and timers_proc.returncode == 0:
        next_run_at, last_run_at = _extract_list_timers_timestamps(timers_proc.stdout)
    elif timers_proc is not None and timers_proc.returncode != 0:
        logger.warning(
            "systemctl --user list-timers %s exited with %d: %s",
            AUTOPILOT_TIMER_UNIT,
            timers_proc.returncode,
            (timers_proc.stderr or "").strip(),
        )

    if next_run_at is None:
        next_run_at = _parse_systemd_timestamp(timer_props.get("NextElapseUSecRealtime"))
    if last_run_at is None:
        last_run_at = _parse_systemd_timestamp(
            timer_props.get("LastTriggerUSec")
        ) or _parse_systemd_timestamp(service_props.get("ExecMainStartTimestamp"))

    return AutopilotStatus(
        enabled=enabled,
        paused=paused,
        timer_active=timer_active,
        sweep_running=sweep_running,
        next_run_at=next_run_at,
        last_run_at=last_run_at,
        pause_file=pause_file_str,
    )


def set_autopilot_enabled(settings: DashboardSettings, enabled: bool) -> AutopilotStatus:
    """Pause (create PAUSED) or resume (delete PAUSED) future Autopilot sweeps."""
    pause_path = _pause_file_path(settings)
    try:
        if enabled:
            pause_path.unlink(missing_ok=True)
            logger.info("Autopilot resumed (removed %s)", pause_path)
        else:
            pause_path.parent.mkdir(parents=True, exist_ok=True)
            pause_path.touch(exist_ok=True)
            logger.info("Autopilot paused (created %s)", pause_path)
    except OSError as exc:
        logger.warning("Failed to update Autopilot pause file %s: %s", pause_path, exc)
        raise AutopilotControlError(
            status_code=503,
            detail=f"Failed to update Autopilot pause state: {exc}",
        ) from exc

    return collect_autopilot_status(settings)


def trigger_autopilot_sweep(settings: DashboardSettings) -> AutopilotStatus:
    """Trigger an immediate non-blocking Autopilot sweep via systemd user service."""
    current = collect_autopilot_status(settings)
    if current.paused or not current.enabled:
        raise AutopilotControlError(
            status_code=409,
            detail="Autopilot is paused. Resume Autopilot before triggering a sweep.",
        )
    if current.sweep_running:
        raise AutopilotControlError(
            status_code=409,
            detail="An Autopilot sweep is already running.",
        )

    cmd = ["systemctl", "--user", "start", "--no-block", AUTOPILOT_SERVICE_UNIT]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=settings.subprocess_timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        logger.warning("systemctl binary not found while triggering Autopilot sweep")
        raise AutopilotControlError(
            status_code=503,
            detail="systemctl is unavailable on this host.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        logger.warning("Timed out triggering %s after %.1fs", AUTOPILOT_SERVICE_UNIT, exc.timeout)
        raise AutopilotControlError(
            status_code=503,
            detail="Timed out invoking systemctl --user to start Autopilot sweep.",
        ) from exc
    except OSError as exc:
        logger.warning("OS error triggering %s: %s", AUTOPILOT_SERVICE_UNIT, exc)
        raise AutopilotControlError(
            status_code=503,
            detail=f"Failed to invoke systemctl: {exc}",
        ) from exc

    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()
        logger.warning(
            "systemctl --user start %s failed with exit code %d: %s",
            AUTOPILOT_SERVICE_UNIT,
            proc.returncode,
            err_msg,
        )
        detail = (
            f"systemctl failed to start {AUTOPILOT_SERVICE_UNIT}: {err_msg}"
            if err_msg
            else f"systemctl failed to start {AUTOPILOT_SERVICE_UNIT} (exit {proc.returncode})."
        )
        raise AutopilotControlError(status_code=503, detail=detail)

    logger.info("Triggered immediate Autopilot sweep via %s", AUTOPILOT_SERVICE_UNIT)
    return collect_autopilot_status(settings)
