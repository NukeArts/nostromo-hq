"""Unit tests for Collector 1: Host & Cgroup Metrics (host-pulse)."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq.collectors.metrics import (
    collect_metrics,
    read_proc_uptime,
    resolve_host_pulse_binary,
)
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


def _write_proc_uptime(path: Path, content: str = "17619.23 102000.50\n") -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_collect_metrics_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime", "17619.23 102000.50\n")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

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
    assert payload.uptime_seconds == pytest.approx(17619.23)
    assert payload.uptime_source == "/proc/uptime"


def test_collect_metrics_cgroup_null_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime", "4200.5 9000.0\n")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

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
    assert result.uptime_seconds == pytest.approx(4200.5)
    assert result.uptime_source == "/proc/uptime"


def test_collect_metrics_missing_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: None)
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")
    settings = DashboardSettings(workspace_dir=tmp_path, proc_uptime_path=proc_uptime)

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "not found" in result.error
    assert result.uptime_seconds is None
    assert result.uptime_source is None


def test_collect_metrics_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

    def raise_timeout(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=4.5)

    monkeypatch.setattr("nostromo_hq.collectors.metrics.subprocess.run", raise_timeout)

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "timed out" in result.error
    assert result.uptime_seconds is None
    assert result.uptime_source is None


def test_collect_metrics_nonzero_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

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
    assert result.uptime_seconds is None
    assert result.uptime_source is None


def test_collect_metrics_invalid_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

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
    assert result.uptime_seconds is None
    assert result.uptime_source is None


def test_collect_metrics_schema_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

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
    assert result.uptime_seconds is None
    assert result.uptime_source is None


def test_collect_metrics_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

    def raise_os_error(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise PermissionError("permission denied")

    monkeypatch.setattr("nostromo_hq.collectors.metrics.subprocess.run", raise_os_error)

    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "Failed to execute" in result.error
    assert result.uptime_seconds is None
    assert result.uptime_source is None


def test_explicit_missing_override_does_not_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_executable(tmp_path / "workspace" / "host-pulse" / ".venv" / "bin" / "host-pulse")
    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: None)
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime")

    settings = DashboardSettings(
        host_pulse_bin=str(tmp_path / "missing-host-pulse"),
        workspace_dir=tmp_path / "workspace",
        proc_uptime_path=proc_uptime,
    )
    result = collect_metrics(settings)
    assert result.status == "unavailable"
    assert result.error is not None
    assert "Configured host-pulse binary not found" in result.error
    assert result.uptime_seconds is None
    assert result.uptime_source is None


@pytest.mark.parametrize(
    ("extra_fields", "expected_uptime"),
    [
        ({"uptime_seconds": 12345.6}, 12345.6),
        ({"uptime_seconds": 0}, 0.0),
        ({"uptime": {"uptime_seconds": 4321.5}}, 4321.5),
        ({"uptime": {"seconds": 6543.25}}, 6543.25),
        ({"uptime": {"uptime_seconds": 100.0, "seconds": 200.0}}, 100.0),
        ({"uptime_seconds": 50.0, "uptime": {"seconds": 200.0}}, 50.0),
    ],
)
def test_collect_metrics_host_pulse_uptime_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra_fields: dict[str, Any],
    expected_uptime: float,
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime", "99999.0 1000.0\n")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )
    payload = {**SAMPLE_HOST_PULSE, **extra_fields}

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "ok"
    assert result.uptime_seconds == pytest.approx(expected_uptime)
    assert result.uptime_source == "host-pulse"


def test_collect_metrics_empty_nested_uptime_falls_back_to_proc_uptime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime", "86401.5 500.0\n")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )
    payload = {**SAMPLE_HOST_PULSE, "uptime": {}}

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "ok"
    assert result.uptime_seconds == pytest.approx(86401.5)
    assert result.uptime_source == "/proc/uptime"


@pytest.mark.parametrize(
    "raw_extra",
    [
        '{"uptime_seconds": -1}',
        '{"uptime_seconds": NaN}',
        '{"uptime_seconds": Infinity}',
        '{"uptime_seconds": true}',
        '{"uptime": {"uptime_seconds": -5.2}}',
        '{"uptime": {"seconds": NaN}}',
        '{"uptime": {"seconds": Infinity}}',
        '{"uptime": {"seconds": false}}',
    ],
)
def test_collect_metrics_rejects_invalid_host_pulse_uptime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_extra: str
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime", "1234.0 100.0\n")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )
    base_json = json.dumps(SAMPLE_HOST_PULSE)
    combined_json = base_json[:-1] + ", " + raw_extra[1:]

    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=combined_json, stderr=""
        ),
    )

    result = collect_metrics(settings)
    assert result.status == "degraded"
    assert result.error is not None
    assert result.uptime_seconds is None
    assert result.uptime_source is None


@pytest.mark.parametrize(
    ("file_content", "create_file"),
    [
        (None, False),
        ("", True),
        ("   \n", True),
        ("not-a-number 100.0\n", True),
        ("-42.5 100.0\n", True),
        ("nan 100.0\n", True),
        ("inf 100.0\n", True),
        ("-inf 100.0\n", True),
    ],
)
def test_collect_metrics_proc_uptime_fallback_degradation_preserves_ok_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    file_content: str | None,
    create_file: bool,
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = tmp_path / "proc_uptime"
    if create_file and file_content is not None:
        proc_uptime.write_text(file_content, encoding="utf-8")

    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )
    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(SAMPLE_HOST_PULSE), stderr=""
        ),
    )

    with caplog.at_level(logging.WARNING):
        result = collect_metrics(settings)

    assert result.status == "ok"
    assert result.cpu is not None
    assert result.memory is not None
    assert result.disk is not None
    assert result.cgroup is not None
    assert result.uptime_seconds is None
    assert result.uptime_source is None
    assert len(caplog.records) >= 1


def test_read_proc_uptime_non_utf8_bytes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    bad_file = tmp_path / "proc_uptime"
    bad_file.write_bytes(b"\xff\xfe\x00\x80")

    with caplog.at_level(logging.WARNING):
        assert read_proc_uptime(bad_file) is None
    assert "Failed to read host uptime" in caplog.text


def test_read_proc_uptime_directory_path_logs_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert read_proc_uptime(tmp_path) is None
    assert "Failed to read host uptime" in caplog.text


def test_collect_metrics_zero_proc_uptime_and_null_host_pulse_uptime_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulse_bin = _make_executable(tmp_path / "host-pulse")
    proc_uptime = _write_proc_uptime(tmp_path / "proc_uptime", "0.0 0.0\n")
    settings = DashboardSettings(
        host_pulse_bin=str(pulse_bin),
        workspace_dir=tmp_path,
        proc_uptime_path=proc_uptime,
    )

    # Explicit null uptime fields fall back cleanly to /proc/uptime (including 0.0)
    payload_null = {**SAMPLE_HOST_PULSE, "uptime_seconds": None, "uptime": None}
    monkeypatch.setattr(
        "nostromo_hq.collectors.metrics.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(payload_null), stderr=""
        ),
    )
    res_zero = collect_metrics(settings)
    assert res_zero.status == "ok"
    assert res_zero.uptime_seconds == 0.0
    assert res_zero.uptime_source == "/proc/uptime"

    # Null top-level falls through to nested seconds; zero nested uptime_seconds wins over seconds
    for extra, expected in [
        ({"uptime_seconds": None, "uptime": {"seconds": 3661.0}}, 3661.0),
        ({"uptime": {"uptime_seconds": 0.0, "seconds": 999.0}}, 0.0),
    ]:
        payload = {**SAMPLE_HOST_PULSE, **extra}
        monkeypatch.setattr(
            "nostromo_hq.collectors.metrics.subprocess.run",
            lambda cmd, payload=payload, **_: subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=json.dumps(payload), stderr=""
            ),
        )
        res = collect_metrics(settings)
        assert res.status == "ok"
        assert res.uptime_seconds == pytest.approx(expected)
        assert res.uptime_source == "host-pulse"
