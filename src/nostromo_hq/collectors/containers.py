"""Read-only collector for rootless Podman containers (podman ps --all --format json)."""

from __future__ import annotations

import json
import logging
import subprocess
from datetime import UTC, datetime
from typing import Any

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import ContainerInfo, ContainersSnapshot

logger = logging.getLogger(__name__)

MAX_CONTAINERS_TIMEOUT = 3.0
_MAX_ERROR_DETAIL_CHARS = 140


def _truncate_error(text: str, limit: int = _MAX_ERROR_DETAIL_CHARS) -> str:
    """Collapse whitespace and keep error messages concise for inline UI strips."""
    collapsed = " ".join(text.split()).strip()
    if len(collapsed) <= limit:
        return collapsed
    return f"{collapsed[: limit - 1].rstrip()}…"


def _parse_positive_int(value: Any) -> int | None:
    """Parse a positive integer while rejecting booleans and non-ASCII/oversized strings."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 0 < value < 10**18 else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or len(stripped) > 18 or not stripped.isascii() or not stripped.isdigit():
            return None
        try:
            parsed = int(stripped)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def _format_host_ip(raw_ip: str) -> str:
    """Wrap bare IPv6 addresses in brackets while leaving IPv4/empty untouched."""
    cleaned = raw_ip.strip()
    if not cleaned:
        return ""
    if ":" in cleaned and not (cleaned.startswith("[") and cleaned.endswith("]")):
        return f"[{cleaned}]"
    return cleaned


def _format_port_entry(entry: dict[str, Any]) -> str | None:
    """Format a single Podman JSON port mapping dict into host->container/proto notation."""
    host_ip = _format_host_ip(str(entry.get("host_ip") or entry.get("HostIP") or ""))
    host_port = _parse_positive_int(
        entry.get("host_port") if "host_port" in entry else entry.get("HostPort")
    )
    container_port = _parse_positive_int(
        entry.get("container_port") if "container_port" in entry else entry.get("ContainerPort")
    )
    port_range = (
        _parse_positive_int(entry.get("range") if "range" in entry else entry.get("Range")) or 1
    )
    raw_proto = entry.get("protocol") if "protocol" in entry else entry.get("Protocol")
    protocol = str(raw_proto or "tcp").strip() or "tcp"

    if host_port is not None and container_port is not None:
        if port_range > 1:
            host_str = f"{host_port}-{host_port + port_range - 1}"
            container_str = f"{container_port}-{container_port + port_range - 1}"
        else:
            host_str = str(host_port)
            container_str = str(container_port)
        host_part = f"{host_ip}:{host_str}" if host_ip else host_str
        return f"{host_part}->{container_str}/{protocol}"

    if container_port is not None:
        container_str = (
            f"{container_port}-{container_port + port_range - 1}"
            if port_range > 1
            else str(container_port)
        )
        return f"{container_str}/{protocol}"

    if host_port is not None:
        host_str = f"{host_port}-{host_port + port_range - 1}" if port_range > 1 else str(host_port)
        host_part = f"{host_ip}:{host_str}" if host_ip else host_str
        return f"{host_part}/{protocol}"

    return None


def _parse_ports(raw_ports: Any) -> list[str]:
    """Normalize Podman Ports field (list of dicts, string, list of strings, or null)."""
    if not raw_ports:
        return []

    formatted: list[str] = []
    if isinstance(raw_ports, str):
        for chunk in raw_ports.split(","):
            cleaned = chunk.strip()
            if cleaned and cleaned not in formatted:
                formatted.append(cleaned)
        return formatted

    if isinstance(raw_ports, list):
        for item in raw_ports:
            if isinstance(item, dict):
                entry = _format_port_entry(item)
                if entry and entry not in formatted:
                    formatted.append(entry)
            elif isinstance(item, str):
                for chunk in item.split(","):
                    cleaned = chunk.strip()
                    if cleaned and cleaned not in formatted:
                        formatted.append(cleaned)
        return formatted

    if isinstance(raw_ports, dict):
        entry = _format_port_entry(raw_ports)
        if entry:
            formatted.append(entry)

    return formatted


def _parse_name(item: dict[str, Any], raw_id: str) -> str:
    """Extract primary container name from Podman Names/Name variants or fallback to short ID."""
    for key in ("Names", "names", "Name", "name"):
        raw_names = item.get(key)
        if raw_names is None or isinstance(raw_names, bool):
            continue
        if isinstance(raw_names, list):
            for candidate in raw_names:
                if isinstance(candidate, bool) or candidate is None:
                    continue
                text = str(candidate).strip()
                if text:
                    return text
        elif isinstance(raw_names, str) and raw_names.strip():
            return raw_names.strip()

    if raw_id:
        return raw_id[:12]
    return "unnamed"


def _format_created_at(item: dict[str, Any]) -> str:
    """Normalize Podman CreatedAt / Created (string or Unix epoch) into an ISO/display string."""
    for key in ("CreatedAt", "created_at", "Created", "created"):
        value = item.get(key)
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            try:
                return datetime.fromtimestamp(value, tz=UTC).isoformat()
            except (OverflowError, OSError, ValueError):
                return str(value)
        text = str(value).strip()
        if text:
            return text
    return ""


def _parse_state(item: dict[str, Any], status_text: str) -> str:
    """Normalize container state string to lowercase canonical value."""
    raw_state = item.get("State") if item.get("State") is not None else item.get("state")
    if raw_state is not None and not isinstance(raw_state, bool):
        cleaned = str(raw_state).strip().lower()
        if cleaned:
            return cleaned
    lowered_status = status_text.lower()
    if lowered_status.startswith("up"):
        return "running"
    for prefix in ("exited", "paused", "restarting", "created", "dead"):
        if lowered_status.startswith(prefix):
            return prefix
    return "unknown"


def _unavailable_snapshot(error: str) -> ContainersSnapshot:
    """Return a clean degraded ContainersSnapshot when Podman cannot be queried."""
    return ContainersSnapshot(
        available=False,
        error=_truncate_error(error),
        running_count=0,
        total_count=0,
        containers=[],
    )


def collect_containers(settings: DashboardSettings) -> ContainersSnapshot:
    """Inspect all rootless Podman containers via read-only `podman ps --all --format json`."""
    timeout = min(settings.subprocess_timeout, MAX_CONTAINERS_TIMEOUT)

    try:
        completed = subprocess.run(
            ["podman", "ps", "--all", "--format", "json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except FileNotFoundError:
        message = "podman binary not found"
        logger.warning("%s", message)
        return _unavailable_snapshot(message)
    except subprocess.TimeoutExpired:
        message = f"podman ps timed out after {timeout:.1f}s"
        logger.warning("%s", message)
        return _unavailable_snapshot(message)
    except OSError as exc:
        message = f"Failed to execute podman: {exc}"
        logger.warning("%s", message)
        return _unavailable_snapshot(message)

    if completed.returncode != 0:
        stderr = _truncate_error(completed.stderr or "", limit=100)
        message = (
            f"podman ps failed (exit {completed.returncode}): {stderr}"
            if stderr
            else f"podman ps exited with code {completed.returncode}"
        )
        logger.warning("%s", message)
        return _unavailable_snapshot(message)

    stdout = (completed.stdout or "").strip()
    if not stdout or stdout == "null":
        return ContainersSnapshot(
            available=True,
            error=None,
            running_count=0,
            total_count=0,
            containers=[],
        )

    try:
        raw_items = json.loads(stdout)
    except json.JSONDecodeError as exc:
        message = f"Invalid JSON output from podman ps: {exc.msg}"
        logger.warning("%s", message)
        return _unavailable_snapshot(message)
    except ValueError as exc:
        message = f"Invalid JSON output from podman ps: {exc}"
        logger.warning("%s", message)
        return _unavailable_snapshot(message)

    if raw_items is None:
        return ContainersSnapshot(
            available=True,
            error=None,
            running_count=0,
            total_count=0,
            containers=[],
        )

    if not isinstance(raw_items, list):
        message = "Unexpected JSON structure from podman ps (expected list)"
        logger.warning("%s", message)
        return _unavailable_snapshot(message)

    containers: list[ContainerInfo] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("Id") or item.get("ID") or item.get("id") or "").strip()
        status_text = str(item.get("Status") or item.get("status") or "").strip()
        state = _parse_state(item, status_text)
        image = str(item.get("Image") or item.get("image") or "").strip()
        ports = _parse_ports(item.get("Ports") if "Ports" in item else item.get("ports"))
        containers.append(
            ContainerInfo(
                id=raw_id,
                name=_parse_name(item, raw_id),
                image=image,
                state=state,
                status_text=status_text,
                ports=ports,
                created_at=_format_created_at(item),
            )
        )

    containers.sort(key=lambda c: (0 if c.state == "running" else 1, c.name.lower(), c.id))
    running_count = sum(1 for c in containers if c.state == "running")

    return ContainersSnapshot(
        available=True,
        error=None,
        running_count=running_count,
        total_count=len(containers),
        containers=containers,
    )
