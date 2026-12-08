"""Unit tests for Collector 1: Host & Cgroup Metrics (host-pulse)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors.metrics import collect_metrics, resolve_host_pulse_binary
from nostromo_hq.config import DashboardSettings

SAMPLE_HOST_PULSE: dict[str, Any] = {
    "cpu": {
        "load_1m": 0.42,
        "load_5m": 0.35,
        "load_15m": 0.28,
        "running_tasks": 2,
        "total_tasks": 210,
        "cpu_count": 6,
    },
    "memory": {
        "total_bytes": 16_000_000_000,
        "used_bytes": 4_000_000_000,
        "available_bytes": 12_000_000_000,
        "free_bytes": 8_000_000_000,
        "used_percent": 25.0,
    },
    "disk": {
        "mount": "/",
        "total_bytes": 500_000_000_000,
        "used_bytes": 50_000_000_000,
        "free_bytes": 450_000_000_000,
        "used_percent": 10.0,
    },
    "cgroup": {
        "available": True,
        "path": "/user.slice/user-1001.slice",
        "memory_current_bytes": 2_000_000_000,
        "memory_max_bytes": 12_000_000_000,
        "memory_high_bytes": 10_000_000_000,
        "memory_used_percent": 16.7,
        "cpu_max_quota_us": 400000,
        "cpu_max_period_us": 100000,
        "cpu_max_cores": 4.0,
        "pids_current": 95,
        "pids_max": 4096,
    },
}


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_resolve_binary_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    override_bin = _make_executable(tmp_path / "override-pulse")
    fallback_bin = _make_executable(
        tmp_path / "workspace" / "host-pulse" / ".venv" / "bin" / "host-pulse"
    )

    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: "/usr/bin/hp")

    # 1. Explicit override wins
    settings_override = DashboardSettings(
        host_pulse_bin=str(override_bin),
        workspace_dir=tmp_path / "workspace",
    )
    assert resolve_host_pulse_binary(settings_override) == str(override_bin)

    # 2. PATH wins when override not set
    settings_path = DashboardSettings(workspace_dir=tmp_path / "workspace")
    assert resolve_host_pulse_binary(settings_path) == "/usr/bin/hp"

    # 3. Workspace fallback wins when not in PATH
    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: None)
    assert resolve_host_pulse_binary(settings_path) == str(fallback_bin)


def test_collect_metrics_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd == [str(pulse_bin), "--format", "json"]
        assert kwargs.get("shell", False) is False
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(SAMPLE_HOST_PULSE),
            stderr="",
        )

    monkeypatch.setattr("nostromo_hq.collectors.metrics.subprocess.run", fake_run)
    payload = collect_metrics(settings)

    assert payload.status == "ok"
    assert payload.error is None
    assert payload.source == str(pulse_bin)
    assert payload.cpu is not None
    assert payload.cpu.cpu_count == 6
    assert payload.memory is not None
    assert payload.memory.used_percent == 25.0
    assert payload.disk is not None
    assert payload.disk.mount == "/"
    assert payload.cgroup is not None
    assert payload.cgroup.available is True
    assert payload.cgroup.cpu_max_cores == 4.0


def test_collect_metrics_cgroup_null_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    payload_no_cgroup = {
        **SAMPLE_HOST_PULSE,
        "cgroup": {"available": False},
    }

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(payload_no_cgroup), stderr=""
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "ok"
    assert result.cgroup is not None
    assert result.cgroup.available is False
    assert result.cgroup.memory_max_bytes is None
    assert result.cgroup.cpu_max_cores is None


def test_collect_metrics_missing_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: None)
    settings = DashboardSettings(workspace_dir=tmp_path)

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "not found" in result.error


def test_collect_metrics_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    def raise_timeout(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=4.5)

    monkeypatch.setattr("nostromo_hq.collectors.metrics.subprocess.run", raise_timeout)

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "timed out" in result.error


def test_collect_metrics_nonzero_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=2, stdout="", stderr="permission denied"
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "code 2" in result.error
    assert "permission denied" in result.error


def test_collect_metrics_invalid_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="{not valid json", stderr=""
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "degraded"
    assert result.error is not None
    assert "Invalid JSON" in result.error


def test_collect_metrics_schema_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps({"cpu": {}}), stderr=""
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "degraded"
    assert result.error is not None
    assert "Invalid JSON" in result.error


def test_collect_metrics_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    settings = DashboardSettings(host_pulse_bin=str(pulse_bin), workspace_dir=tmp_path)

    def raise_os_error(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise PermissionError("permission denied")

    monkeypatch.setattr("nostromo_hq.collectors.metrics.subprocess.run", raise_os_error)

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "Failed to execute" in result.error


def test_explicit_missing_override_does_not_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_executable(tmp_path / "workspace" / "host-pulse" / ".venv" / "bin" / "host-pulse")
    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: None)

    settings = DashboardSettings(
        host_pulse_bin=str(tmp_path / "missing-host-pulse"),
        workspace_dir=tmp_path / "workspace",
    )
    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "Configured host-pulse binary not found" in result.error
