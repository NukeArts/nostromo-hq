"""Collector: Local systemd --user web services running on the host."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from nostromo_hq.collectors._errors import CollectorError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import LocalServiceInfo, LocalServicesSnapshot

logger = logging.getLogger(__name__)

_PORT_FLAG_RE = re.compile(r"(?:--port(?:=|\s+)|-p\s+)(\d{2,5})\b")
_SKIP_UNITS = frozenset({"nostromo-autopilot.service"})
_SELF_UNIT = "nostromo-hq.service"
_PROTECTED_UNITS = frozenset({"nostromo-tickets.service"})
_CONTROL_TIMEOUT_SECONDS = 15
_VALID_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$")
ServiceAction = Literal["start", "stop", "restart"]
_ACTIONS: frozenset[str] = frozenset({"start", "stop", "restart"})


class ServiceControlError(CollectorError):
    """Raised when a service control request is rejected or fails."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(status_code, message)
        self.message = message


def _discover_user_service_units(systemd_user_dir: Path) -> list[str]:
    """List user-installed .service unit names in ~/.config/systemd/user."""
    if not systemd_user_dir.is_dir():
        return []
    units: list[str] = []
    try:
        for entry in sorted(systemd_user_dir.iterdir(), key=lambda p: p.name):
            if not entry.name.endswith(".service") or entry.name in _SKIP_UNITS:
                continue
            if entry.is_file() or entry.is_symlink():
                units.append(entry.name)
    except OSError as exc:
        logger.debug("Unable to list systemd user dir %s: %s", systemd_user_dir, exc)
    return units


def _parse_show_blocks(stdout: str) -> list[dict[str, str]]:
    """Parse multi-unit `systemctl show` output separated by blank lines."""
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            if current:
                blocks.append(current)
                current = {}
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            current[key.strip()] = val.strip()
    if current:
        blocks.append(current)
    return blocks


def _extract_port(exec_start: str) -> int | None:
    match = _PORT_FLAG_RE.search(exec_start or "")
    if not match:
        return None
    try:
        port = int(match.group(1))
    except ValueError:
        return None
    return port if 1 <= port <= 65535 else None


def _parse_memory_mib(raw_mem: str) -> float | None:
    cleaned = (raw_mem or "").strip()
    if not cleaned or not cleaned.isdigit():
        return None
    val = int(cleaned)
    # systemd reports [not set] or 2^64-1 when accounting is unavailable
    if val <= 0 or val >= (1 << 60):
        return None
    return round(val / (1024.0 * 1024.0), 1)


def collect_local_services(
    settings: DashboardSettings,
    *,
    systemd_user_dir: Path | None = None,
    show_stdout_override: str | None = None,
) -> LocalServicesSnapshot:
    """Collect live status, port, PID, and RAM for user-managed systemd services."""
    unit_dir = systemd_user_dir or (Path.home() / ".config" / "systemd" / "user")
    if show_stdout_override is not None:
        raw_out = show_stdout_override
    else:
        units = _discover_user_service_units(unit_dir)
        if not units:
            return LocalServicesSnapshot(
                available=True,
                running_count=0,
                total_count=0,
                services=[],
            )
        systemctl_bin = shutil.which("systemctl")
        if not systemctl_bin:
            return LocalServicesSnapshot(
                available=False,
                error="systemctl binary not found on host",
                running_count=0,
                total_count=0,
                services=[],
            )
        cmd = [
            systemctl_bin,
            "--user",
            "show",
            *units,
            "-p",
            "Id",
            "-p",
            "ActiveState",
            "-p",
            "SubState",
            "-p",
            "MainPID",
            "-p",
            "MemoryCurrent",
            "-p",
            "Description",
            "-p",
            "ExecStart",
            "-p",
            "Type",
            "--no-pager",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=min(settings.subprocess_timeout, 3.0),
                check=False,
            )
            if proc.returncode != 0 and not proc.stdout.strip():
                return LocalServicesSnapshot(
                    available=False,
                    error=(proc.stderr or "systemctl --user show failed").strip()[:160],
                    running_count=0,
                    total_count=0,
                    services=[],
                )
            raw_out = proc.stdout
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("systemctl --user show failed: %s", exc)
            return LocalServicesSnapshot(
                available=False,
                error=str(exc)[:160],
                running_count=0,
                total_count=0,
                services=[],
            )

    services: list[LocalServiceInfo] = []
    for block in _parse_show_blocks(raw_out):
        unit_id = block.get("Id", "").strip()
        if not unit_id:
            continue
        name = unit_id.removesuffix(".service")
        active_state = block.get("ActiveState", "unknown").strip().lower()
        sub_state = block.get("SubState", "").strip().lower()
        raw_pid = block.get("MainPID", "0").strip()
        pid = int(raw_pid) if raw_pid.isdigit() and int(raw_pid) > 0 else None
        port = _extract_port(block.get("ExecStart", ""))
        memory_mib = _parse_memory_mib(block.get("MemoryCurrent", ""))
        description = block.get("Description", "").strip()
        services.append(
            LocalServiceInfo(
                unit=unit_id,
                name=name,
                description=description,
                active_state=active_state,
                sub_state=sub_state,
                pid=pid,
                port=port,
                memory_mib=memory_mib,
                can_stop=unit_id != _SELF_UNIT,
                protected=unit_id in _PROTECTED_UNITS,
                service_type=block.get("Type", "").strip().lower(),
            )
        )

    services.sort(key=lambda s: (s.active_state != "active", s.name.lower()))
    running_count = sum(1 for s in services if s.active_state == "active")
    return LocalServicesSnapshot(
        available=True,
        error=None,
        running_count=running_count,
        total_count=len(services),
        services=services,
    )


def _normalize_service_name(raw: str) -> str:
    """Return the canonical ``<name>.service`` form or raise on invalid input."""
    name = (raw or "").strip()
    if not name or not _VALID_NAME_RE.match(name) or ".." in name:
        raise ServiceControlError("Invalid service name", 400)
    if not name.endswith(".service"):
        name = f"{name}.service"
    return name


def control_local_service(
    settings: DashboardSettings,
    service_name: str,
    action: str,
    *,
    systemd_user_dir: Path | None = None,
) -> dict[str, object]:
    """Start, stop, or restart an allowlisted systemd --user unit."""
    action_norm = (action or "").strip()
    if action_norm not in _ACTIONS:
        raise ServiceControlError("Unsupported action", 400)
    unit = _normalize_service_name(service_name)
    snapshot = collect_local_services(settings, systemd_user_dir=systemd_user_dir)
    if not any(svc.unit == unit for svc in snapshot.services):
        raise ServiceControlError("Unknown service", 404)
    if unit == _SELF_UNIT and action_norm == "stop":
        raise ServiceControlError("Cannot stop nostromo-hq from itself", 400)
    systemctl_bin = shutil.which("systemctl")
    if not systemctl_bin:
        raise ServiceControlError("systemctl binary not found on host", 500)
    cmd = [systemctl_bin, "--user", action_norm]
    if unit == _SELF_UNIT and action_norm == "restart":
        cmd.append("--no-block")
    cmd.append(unit)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_CONTROL_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("systemctl --user %s %s failed: %s", action_norm, unit, exc)
        raise ServiceControlError(f"Could not {action_norm} {unit}", 500) from exc
    if proc.returncode != 0:
        detail = " ".join((proc.stderr or "").split())[:160]
        logger.warning("systemctl --user %s %s rc=%s", action_norm, unit, proc.returncode)
        msg = f"Failed to {action_norm} {unit}"
        raise ServiceControlError(f"{msg}: {detail}" if detail else msg, 500)
    refreshed = collect_local_services(settings, systemd_user_dir=systemd_user_dir)
    return {
        "ok": True,
        "service": unit.removesuffix(".service"),
        "action": action_norm,
        "services": refreshed,
    }
