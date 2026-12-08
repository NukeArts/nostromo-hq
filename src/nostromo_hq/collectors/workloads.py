"""Collector 4: Active agent workloads (pytest, chromium, rootless podman)."""

from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CollectorStatus,
    ContainerWorkload,
    ProcessWorkload,
    WorkloadsPayload,
)

logger = logging.getLogger(__name__)

_EXCLUDED_EXECUTABLES = frozenset({"ps", "grep", "egrep", "fgrep", "rg", "pgrep"})
_SELF_EXECUTABLES = frozenset({"nostromo-hq", "nostromo_hq"})
_CHROMIUM_EXECUTABLES = frozenset(
    {
        "chromium",
        "chromium-browser",
        "chrome",
        "google-chrome",
        "chrome-headless-shell",
        "headless_shell",
    }
)
_PYTEST_EXECUTABLES = frozenset({"pytest", "py.test"})


def _tokenize_command(command: str) -> list[str]:
    """Tokenize a process command line safely."""
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _is_nostromo_hq_process(tokens: list[str]) -> bool:
    """Return True when the command line runs nostromo-hq itself."""
    if not tokens:
        return False

    first_base = Path(tokens[0]).name.lower()
    if first_base in _SELF_EXECUTABLES:
        return True

    for idx, token in enumerate(tokens):
        if idx == 0:
            continue
        lowered = token.lower()
        base = Path(token).name.lower()
        prev = Path(tokens[idx - 1]).name.lower()

        if base in _SELF_EXECUTABLES and (
            prev == "-m"
            or prev.startswith("python")
            or prev in {"uv", "run", "env", "timeout"}
            or (first_base.startswith("python") and all(t.startswith("-") for t in tokens[1:idx]))
        ):
            return True

        if lowered.startswith(("nostromo_hq.", "nostromo_hq:")) and any(
            Path(earlier).name.lower() in {"uvicorn", "gunicorn"} for earlier in tokens[:idx]
        ):
            return True

    return False


def _classify_process(pid: int, command: str) -> Literal["pytest", "chromium"] | None:
    """Classify a process command line as pytest, chromium, or None."""
    if pid == os.getpid():
        return None

    stripped = command.strip()
    if not stripped:
        return None

    tokens = _tokenize_command(stripped)
    if not tokens:
        return None

    if _is_nostromo_hq_process(tokens):
        return None

    first_base = Path(tokens[0]).name.lower()
    if first_base in _EXCLUDED_EXECUTABLES:
        return None

    # Check for pytest execution (direct executable, python -m pytest, or uv run pytest).
    if first_base in _PYTEST_EXECUTABLES:
        return "pytest"
    for idx, token in enumerate(tokens):
        base = Path(token).name.lower()
        if base in _PYTEST_EXECUTABLES and idx > 0:
            prev = Path(tokens[idx - 1]).name.lower()
            if prev == "-m" or prev.startswith("python") or prev in {"uv", "run", "env", "timeout"}:
                return "pytest"

    # Check for Chromium / headless Chrome binaries.
    if first_base in _CHROMIUM_EXECUTABLES or "chromium" in first_base:
        return "chromium"
    if first_base in {"env", "xvfb-run", "timeout"} and len(tokens) > 1:
        for token in tokens[1:4]:
            if token.startswith("-"):
                continue
            base = Path(token).name.lower()
            if base in _CHROMIUM_EXECUTABLES or "chromium" in base:
                return "chromium"

    return None


def _collect_processes(
    user: str,
    timeout: float,
) -> tuple[list[ProcessWorkload], CollectorStatus, str | None]:
    """Inspect active pytest and chromium processes owned by user via ps."""
    try:
        completed = subprocess.run(
            ["ps", "-u", user, "-o", "pid=,etimes=,pcpu=,pmem=,args="],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"ps timed out after {timeout:.1f}s"
        logger.warning("%s", message)
        return [], "unavailable", message
    except OSError as exc:
        message = f"Failed to execute ps: {exc}"
        logger.warning("%s", message)
        return [], "unavailable", message

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        if completed.returncode == 1 and not stderr:
            # procps exits with status 1 and empty stderr when user has zero processes.
            return [], "ok", None
        message = f"ps exited with code {completed.returncode}: {stderr or 'unknown error'}"
        logger.warning("%s", message)
        return [], "unavailable", message

    workloads: list[ProcessWorkload] = []
    for raw_line in completed.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        pid_str, etimes_str, pcpu_str, pmem_str, command = parts
        try:
            pid = int(pid_str)
            elapsed_seconds = max(0, int(etimes_str))
            cpu_percent = float(pcpu_str)
            mem_percent = float(pmem_str)
        except ValueError:
            continue

        category = _classify_process(pid, command)
        if category is None:
            continue

        workloads.append(
            ProcessWorkload(
                pid=pid,
                category=category,
                command=command,
                elapsed_seconds=elapsed_seconds,
                cpu_percent=cpu_percent,
                mem_percent=mem_percent,
            )
        )

    workloads.sort(key=lambda item: (item.category, item.pid))
    return workloads, "ok", None


def _format_podman_created(item: dict[str, Any]) -> str:
    """Normalize Podman CreatedAt / Created fields to a display string."""
    created_at = item.get("CreatedAt") or item.get("created_at")
    if created_at:
        return str(created_at)

    created = item.get("Created") or item.get("created")
    if isinstance(created, (int, float)):
        return datetime.fromtimestamp(created, tz=UTC).isoformat()
    if created:
        return str(created)
    return ""


def _parse_podman_names(raw_names: Any) -> list[str]:
    """Normalize Podman Names field to a list of strings."""
    if isinstance(raw_names, list):
        return [str(name) for name in raw_names if name]
    if isinstance(raw_names, str) and raw_names.strip():
        return [raw_names.strip()]
    return []


def _collect_podman_containers(
    timeout: float,
) -> tuple[list[ContainerWorkload], CollectorStatus, str | None]:
    """Inspect active rootless Podman containers using podman ps --format json."""
    try:
        completed = subprocess.run(
            ["podman", "ps", "--format", "json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"podman ps timed out after {timeout:.1f}s"
        logger.warning("%s", message)
        return [], "unavailable", message
    except OSError as exc:
        message = f"Failed to execute podman: {exc}"
        logger.warning("%s", message)
        return [], "unavailable", message

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        message = f"podman ps exited with code {completed.returncode}: {stderr or 'unknown error'}"
        logger.warning("%s", message)
        return [], "unavailable", message

    stdout = completed.stdout.strip()
    if not stdout or stdout == "null":
        return [], "ok", None

    try:
        raw_items = json.loads(stdout)
    except json.JSONDecodeError as exc:
        message = f"Invalid JSON output from podman ps: {exc}"
        logger.warning("%s", message)
        return [], "degraded", message

    if raw_items is None:
        return [], "ok", None
    if not isinstance(raw_items, list):
        message = "Unexpected JSON structure from podman ps (expected list)"
        logger.warning("%s", message)
        return [], "degraded", message

    containers: list[ContainerWorkload] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("Id") or item.get("ID") or item.get("id") or "")
        containers.append(
            ContainerWorkload(
                id=raw_id,
                names=_parse_podman_names(item.get("Names") or item.get("names")),
                image=str(item.get("Image") or item.get("image") or ""),
                status=str(item.get("Status") or item.get("status") or ""),
                state=str(item.get("State") or item.get("state") or ""),
                created=_format_podman_created(item),
            )
        )

    return containers, "ok", None


def collect_workloads(settings: DashboardSettings) -> WorkloadsPayload:
    """Collect active pytest/chromium processes and rootless podman containers."""
    processes, proc_status, proc_error = _collect_processes(
        settings.workload_user,
        settings.subprocess_timeout,
    )
    containers, podman_status, podman_error = _collect_podman_containers(
        settings.subprocess_timeout,
    )

    pytest_count = sum(1 for proc in processes if proc.category == "pytest")
    chromium_count = sum(1 for proc in processes if proc.category == "chromium")
    podman_count = len(containers)

    errors = [err for err in (proc_error, podman_error) if err]
    if proc_status == "ok" and podman_status == "ok":
        overall_status: CollectorStatus = "ok"
    elif proc_status != "ok" and podman_status != "ok":
        overall_status = "unavailable"
    else:
        overall_status = "degraded"

    return WorkloadsPayload(
        status=overall_status,
        error="; ".join(errors) if errors else None,
        user=settings.workload_user,
        pytest_count=pytest_count,
        chromium_count=chromium_count,
        podman_count=podman_count,
        processes_status=proc_status,
        processes_error=proc_error,
        podman_status=podman_status,
        podman_error=podman_error,
        processes=processes,
        containers=containers,
    )
