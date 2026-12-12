"""Collector 1: Host & Cgroup metrics via host-pulse."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from pydantic import ValidationError

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    CoreCpuUsage,
    HardwareHealthSnapshot,
    HostPulseSnapshot,
    MetricsPayload,
    NicThroughput,
    PsiMetric,
    UptimeSource,
)

logger = logging.getLogger(__name__)

_PSI_SOME_RE = re.compile(r"^some\s+avg10=([0-9.]+)\s+avg60=([0-9.]+)")
_CPU_CORE_RE = re.compile(r"^cpu(\d+)\s+(.+)$")
_SKIP_NIC_PREFIXES = ("lo", "veth", "docker", "podman", "br-", "cni-", "virbr", "tun", "tap")

_SENSOR_LOCK = threading.Lock()
_NIC_PREV_BY_KEY: dict[str, tuple[float, int, int]] = {}
_CPU_PREV_BY_KEY: dict[str, dict[int, tuple[int, ...]]] = {}


def _read_temperatures(sysfs_root: Path) -> tuple[float | None, float | None, float | None]:
    """Read CPU package, NVMe composite, and chipset temps from sysfs hwmon (Celsius)."""
    hwmon_dir = sysfs_root / "class" / "hwmon"
    if not hwmon_dir.is_dir():
        return None, None, None

    cpu_temp: float | None = None
    nvme_temp: float | None = None
    chipset_temp: float | None = None
    acpitz_fallback: float | None = None

    try:
        entries = sorted(hwmon_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return None, None, None

    for entry in entries:
        try:
            name = (entry / "name").read_text(encoding="utf-8", errors="replace").strip().lower()
        except OSError:
            continue

        def _first_valid_temp(hw_path: Path, prefer_label: str | None = None) -> float | None:
            fallback_val: float | None = None
            for idx in range(1, 9):
                inp = hw_path / f"temp{idx}_input"
                if not inp.is_file():
                    continue
                try:
                    raw_mc = int(inp.read_text(encoding="utf-8", errors="replace").strip())
                except (OSError, ValueError):
                    continue
                celsius = round(raw_mc / 1000.0, 1)
                if celsius < -20.0 or celsius > 150.0:
                    continue
                if fallback_val is None:
                    fallback_val = celsius
                if prefer_label:
                    lbl_path = hw_path / f"temp{idx}_label"
                    try:
                        lbl = lbl_path.read_text(encoding="utf-8", errors="replace").strip().lower()
                    except OSError:
                        lbl = ""
                    if prefer_label in lbl:
                        return celsius
                else:
                    return celsius
            return fallback_val

        if name in {"coretemp", "k10temp", "zenpower", "cpu_thermal"} and cpu_temp is None:
            cpu_temp = _first_valid_temp(entry, prefer_label="package")
        elif name == "nvme" and nvme_temp is None:
            nvme_temp = _first_valid_temp(entry, prefer_label="composite")
        elif name.startswith("pch_") and chipset_temp is None:
            chipset_temp = _first_valid_temp(entry)
        elif name == "acpitz" and acpitz_fallback is None:
            acpitz_fallback = _first_valid_temp(entry)

    if chipset_temp is None:
        chipset_temp = acpitz_fallback
    return cpu_temp, nvme_temp, chipset_temp


def _read_psi_file(path: Path) -> PsiMetric | None:
    """Parse Linux PSI `some avg10=... avg60=...` from /proc/pressure/*."""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = _PSI_SOME_RE.match(line.strip())
            if match:
                return PsiMetric(
                    avg10=round(float(match.group(1)), 2),
                    avg60=round(float(match.group(2)), 2),
                )
    except (OSError, ValueError):
        return None
    return None


def _read_swap_mib(procfs_root: Path) -> tuple[float | None, float | None]:
    """Read SwapTotal and SwapUsed in MiB from /proc/meminfo."""
    meminfo = procfs_root / "meminfo"
    total_kb: int | None = None
    free_kb: int | None = None
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("SwapTotal:"):
                parts = line.split()
                if len(parts) >= 2:
                    total_kb = int(parts[1])
            elif line.startswith("SwapFree:"):
                parts = line.split()
                if len(parts) >= 2:
                    free_kb = int(parts[1])
    except (OSError, ValueError):
        return None, None
    if total_kb is None or free_kb is None:
        return None, None
    used_kb = max(0, total_kb - free_kb)
    return round(total_kb / 1024.0, 1), round(used_kb / 1024.0, 1)


def _read_nic_throughput(
    procfs_root: Path,
    *,
    now_mono: float | None = None,
) -> NicThroughput | None:
    """Read primary non-loopback NIC delta RX/TX throughput (KB/s) from /proc/net/dev."""
    net_dev = procfs_root / "net" / "dev"
    if not net_dev.is_file():
        return None
    candidates: list[tuple[str, int, int]] = []
    try:
        lines = net_dev.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    for line in lines[2:]:
        if ":" not in line:
            continue
        iface_part, stats_part = line.split(":", 1)
        iface = iface_part.strip()
        if not iface or iface.startswith(_SKIP_NIC_PREFIXES):
            continue
        cols = stats_part.split()
        if len(cols) < 10:
            continue
        try:
            rx_bytes = int(cols[0])
            tx_bytes = int(cols[8])
        except ValueError:
            continue
        candidates.append((iface, rx_bytes, tx_bytes))

    if not candidates:
        return None

    # Prefer active wired/wireless interface with highest total traffic
    candidates.sort(key=lambda item: (item[1] + item[2], item[0]), reverse=True)
    iface, rx_bytes, tx_bytes = candidates[0]
    ts = now_mono if now_mono is not None else time.monotonic()
    cache_key = f"{procfs_root}:{iface}"

    rx_kbps: float | None = None
    tx_kbps: float | None = None
    with _SENSOR_LOCK:
        prev = _NIC_PREV_BY_KEY.get(cache_key)
        _NIC_PREV_BY_KEY[cache_key] = (ts, rx_bytes, tx_bytes)
    if prev is not None:
        prev_ts, prev_rx, prev_tx = prev
        dt = ts - prev_ts
        if dt > 0.05 and rx_bytes >= prev_rx and tx_bytes >= prev_tx:
            rx_kbps = round(((rx_bytes - prev_rx) / dt) / 1024.0, 1)
            tx_kbps = round(((tx_bytes - prev_tx) / dt) / 1024.0, 1)

    return NicThroughput(
        interface=iface,
        rx_kbps=rx_kbps,
        tx_kbps=tx_kbps,
        rx_bytes=rx_bytes,
        tx_bytes=tx_bytes,
    )


def _read_per_core_cpu(procfs_root: Path) -> list[CoreCpuUsage]:
    """Read per-core CPU delta percentages (user, system, iowait, total) from /proc/stat."""
    stat_path = procfs_root / "stat"
    if not stat_path.is_file():
        return []
    current: dict[int, tuple[int, ...]] = {}
    try:
        for line in stat_path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = _CPU_CORE_RE.match(line.strip())
            if not match:
                continue
            core_idx = int(match.group(1))
            vals = [int(tok) for tok in match.group(2).split()[:8]]
            if len(vals) >= 5:
                while len(vals) < 8:
                    vals.append(0)
                current[core_idx] = tuple(vals)
    except (OSError, ValueError):
        return []

    if not current:
        return []

    cache_key = str(procfs_root)
    with _SENSOR_LOCK:
        prev_map = _CPU_PREV_BY_KEY.get(cache_key)
        _CPU_PREV_BY_KEY[cache_key] = current

    result: list[CoreCpuUsage] = []
    for core_idx in sorted(current.keys()):
        cur = current[core_idx]
        if not prev_map or core_idx not in prev_map:
            result.append(
                CoreCpuUsage(
                    core=core_idx,
                    total_pct=0.0,
                    user_pct=0.0,
                    system_pct=0.0,
                    iowait_pct=0.0,
                )
            )
            continue
        prev = prev_map[core_idx]
        deltas = [max(0, c - p) for c, p in zip(cur, prev, strict=True)]
        total_delta = sum(deltas)
        if total_delta <= 0:
            result.append(
                CoreCpuUsage(
                    core=core_idx,
                    total_pct=0.0,
                    user_pct=0.0,
                    system_pct=0.0,
                    iowait_pct=0.0,
                )
            )
            continue
        user_ticks = deltas[0] + deltas[1]
        sys_ticks = deltas[2] + deltas[5] + deltas[6]
        iowait_ticks = deltas[4]
        user_pct = round((user_ticks / total_delta) * 100.0, 1)
        system_pct = round((sys_ticks / total_delta) * 100.0, 1)
        iowait_pct = round((iowait_ticks / total_delta) * 100.0, 1)
        total_pct = round(min(100.0, user_pct + system_pct + iowait_pct), 1)
        result.append(
            CoreCpuUsage(
                core=core_idx,
                total_pct=total_pct,
                user_pct=user_pct,
                system_pct=system_pct,
                iowait_pct=iowait_pct,
            )
        )
    return result


def _enrich_cgroup_memory_stat(cgroup: CgroupMetrics, sysfs_root: Path) -> None:
    """Split cgroup memory into real working/app RAM (anon) vs reclaimable cache (file+slab)."""
    if not cgroup.available or not cgroup.path:
        return
    rel = cgroup.path.lstrip("/")
    stat_path = (
        (sysfs_root / "fs" / "cgroup" / rel / "memory.stat")
        if rel
        else (sysfs_root / "fs" / "cgroup" / "memory.stat")
    )
    if not stat_path.is_file():
        return

    parsed: dict[str, int] = {}
    try:
        for line in stat_path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in {"anon", "file", "slab_reclaimable"}:
                parsed[parts[0]] = int(parts[1])
    except (OSError, ValueError):
        return

    if not parsed:
        return

    anon_bytes = parsed.get("anon", 0)
    file_bytes = parsed.get("file", 0)
    slab_recl_bytes = parsed.get("slab_reclaimable", 0)
    cache_bytes = file_bytes + slab_recl_bytes

    if cgroup.memory_current_bytes is not None:
        working_bytes = max(0, cgroup.memory_current_bytes - cache_bytes)
    else:
        working_bytes = anon_bytes

    cgroup.memory_anon_bytes = anon_bytes
    cgroup.memory_cache_bytes = cache_bytes
    cgroup.memory_working_bytes = working_bytes
    if cgroup.memory_max_bytes and cgroup.memory_max_bytes > 0:
        cgroup.memory_working_percent = round((working_bytes / cgroup.memory_max_bytes) * 100.0, 1)


def collect_hardware_health(
    settings: DashboardSettings,
    *,
    now_mono: float | None = None,
) -> HardwareHealthSnapshot | None:
    """Collect non-root temperatures, Linux PSI pressure, swap, NIC throughput, and per-core CPU."""
    sysfs_root = settings.sysfs_root
    procfs_root = settings.procfs_root

    cpu_temp, nvme_temp, chipset_temp = _read_temperatures(sysfs_root)
    psi_cpu = _read_psi_file(procfs_root / "pressure" / "cpu")
    psi_memory = _read_psi_file(procfs_root / "pressure" / "memory")
    psi_io = _read_psi_file(procfs_root / "pressure" / "io")
    swap_total_mib, swap_used_mib = _read_swap_mib(procfs_root)
    nic = _read_nic_throughput(procfs_root, now_mono=now_mono)
    per_core_cpu = _read_per_core_cpu(procfs_root)

    if (
        all(
            val is None
            for val in (
                cpu_temp,
                nvme_temp,
                chipset_temp,
                psi_cpu,
                psi_memory,
                psi_io,
                swap_total_mib,
                nic,
            )
        )
        and not per_core_cpu
    ):
        return None

    return HardwareHealthSnapshot(
        cpu_temp_c=cpu_temp,
        nvme_temp_c=nvme_temp,
        chipset_temp_c=chipset_temp,
        psi_cpu=psi_cpu,
        psi_memory=psi_memory,
        psi_io=psi_io,
        swap_total_mib=swap_total_mib,
        swap_used_mib=swap_used_mib,
        nic=nic,
        per_core_cpu=per_core_cpu,
    )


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

    _enrich_cgroup_memory_stat(snapshot.cgroup, settings.sysfs_root)
    hardware = collect_hardware_health(settings)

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
        hardware=hardware,
    )
