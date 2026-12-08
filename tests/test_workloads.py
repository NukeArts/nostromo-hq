"""Unit tests for Collector 4: Active agent workloads (pytest, chromium, podman)."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

import pytest

from nostromo_hq.collectors.workloads import collect_workloads
from nostromo_hq.config import DashboardSettings


def test_collect_workloads_active_processes_and_podman(monkeypatch: pytest.MonkeyPatch) -> None:
    my_pid = os.getpid()
    ps_stdout = "\n".join(
        [
            f"  {my_pid}   10  0.1  0.2 /usr/bin/python3 -m pytest self-pid-excluded",
            "  1001  125  4.2  1.5 /home/agent/workspace/demo/.venv/bin/pytest tests/ -q",
            "  1002   45  2.0  0.9 /usr/bin/python3 -m pytest tests/test_api.py",
            "  1003  320  8.5  6.1 /usr/bin/chromium --headless --no-sandbox http://127.0.0.1:8080",
            "  1004  200  1.2  2.4 /home/agent/.cache/ms-playwright/chromium/chrome-headless-shell",
            "  1005    1  0.0  0.1 ps -u agent -o pid=,etimes=,pcpu=,pmem=,args=",
            "  1006  500  0.4  0.8 /home/agent/workspace/nostromo-hq/.venv/bin/nostromo-hq",
            "  1007  500  0.1  0.2 grep chromium /tmp/log.txt",
            "  1008  900  0.0  0.1 -bash",
        ]
    )
    podman_payload = [
        {
            "Id": "a1b2c3d4e5f67890",
            "Names": ["nostromo-redis"],
            "Image": "docker.io/library/redis:7-alpine",
            "Status": "Up 2 hours",
            "State": "running",
            "CreatedAt": "2026-12-08 18:45:00 +0100 CET",
        }
    ]

    invoked_binaries: list[str] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs.get("shell", False) is False
        invoked_binaries.append(cmd[0])
        if cmd[0] == "ps":
            assert cmd == ["ps", "-u", "agent", "-o", "pid=,etimes=,pcpu=,pmem=,args="]
            return subprocess.CompletedProcess(cmd, 0, ps_stdout, "")
        if cmd[0] == "podman":
            assert cmd == ["podman", "ps", "--format", "json"]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(podman_payload), "")
        raise AssertionError(f"Unexpected binary invoked: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent"))

    assert "docker" not in invoked_binaries
    assert invoked_binaries == ["ps", "podman"]
    assert result.status == "ok"
    assert result.error is None
    assert result.pytest_count == 2
    assert result.chromium_count == 2
    assert result.podman_count == 1
    assert [p.pid for p in result.processes if p.category == "pytest"] == [1001, 1002]
    assert [p.pid for p in result.processes if p.category == "chromium"] == [1003, 1004]
    assert len(result.containers) == 1
    assert result.containers[0].names == ["nostromo-redis"]
    assert result.containers[0].state == "running"


def test_collect_workloads_empty_outputs(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            # procps exits 1 with empty stderr when no matching processes exist
            return subprocess.CompletedProcess(cmd, 1, "", "")
        if cmd[0] == "podman":
            return subprocess.CompletedProcess(cmd, 0, "[]\n", "")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert result.status == "ok"
    assert result.pytest_count == 0
    assert result.chromium_count == 0
    assert result.podman_count == 0
    assert result.processes == []
    assert result.containers == []


def test_collect_workloads_missing_podman_degrades_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[0] == "podman":
            raise FileNotFoundError("podman not found")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert result.status == "degraded"
    assert result.processes_status == "ok"
    assert result.podman_status == "unavailable"
    assert result.podman_error is not None
    assert "podman" in result.podman_error


def test_collect_workloads_both_failing_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 1, "", "error: user name does not exist")
        if cmd[0] == "podman":
            return subprocess.CompletedProcess(cmd, 125, "", "cannot connect to podman")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="ghost"))
    assert result.status == "unavailable"
    assert result.processes_status == "unavailable"
    assert result.podman_status == "unavailable"
    assert result.error is not None
    assert "ps exited" in result.error
    assert "podman ps exited" in result.error


def test_collect_workloads_podman_invalid_json(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[0] == "podman":
            return subprocess.CompletedProcess(cmd, 0, "not-json", "")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert result.status == "degraded"
    assert result.podman_status == "degraded"
    assert result.podman_error is not None
    assert "Invalid JSON" in result.podman_error


def test_collect_workloads_podman_null_and_unix_created_and_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Podman returning literal JSON null is a clean empty state
    monkeypatch.setattr(
        "nostromo_hq.collectors.workloads.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            cmd,
            0,
            "null\n" if cmd[0] == "podman" else "",
            "",
        ),
    )
    null_result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert null_result.status == "ok"
    assert null_result.podman_count == 0

    # Podman numeric Created timestamp and string Names
    podman_unix = [
        {
            "ID": "deadbeef1234",
            "Names": "single-name",
            "Image": "docker.io/library/nginx:alpine",
            "Status": "Up 5m",
            "State": "running",
            "Created": 1765224000,
        }
    ]
    monkeypatch.setattr(
        "nostromo_hq.collectors.workloads.subprocess.run",
        lambda cmd, **_: subprocess.CompletedProcess(
            cmd,
            0,
            json.dumps(podman_unix) if cmd[0] == "podman" else "",
            "",
        ),
    )
    unix_result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert unix_result.status == "ok"
    assert unix_result.podman_count == 1
    assert unix_result.containers[0].names == ["single-name"]
    assert unix_result.containers[0].created.startswith("2025-") or unix_result.containers[
        0
    ].created.endswith("+00:00")

    # Both ps and podman timing out degrades cleanly to unavailable without raising
    def raise_timeout(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=4.5)

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", raise_timeout)
    timeout_result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert timeout_result.status == "unavailable"
    assert timeout_result.processes_status == "unavailable"
    assert timeout_result.podman_status == "unavailable"


def test_collect_workloads_detects_pytest_and_chromium_in_nostromo_hq_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Active pytest/chromium workloads referencing nostromo-hq paths must not be excluded."""
    ps_stdout = "\n".join(
        [
            "  2001   15  3.0  1.1 /home/agent/workspace/nostromo-hq/.venv/bin/python3 "
            "/home/agent/workspace/nostromo-hq/.venv/bin/pytest -v",
            "  2002   40  5.0  4.2 /usr/bin/chromium --headless "
            "--screenshot=/home/agent/workspace/nostromo-hq/.agent-board/screenshots/desktop.png "
            "http://127.0.0.1:8080",
            "  2003  500  0.4  0.8 /home/agent/workspace/nostromo-hq/.venv/bin/python3 "
            "/home/agent/workspace/nostromo-hq/.venv/bin/nostromo-hq",
        ]
    )

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, ps_stdout, "")
        if cmd[0] == "podman":
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        raise AssertionError(f"Unexpected binary: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert result.status == "ok"
    assert result.pytest_count == 1
    assert result.chromium_count == 1
    assert [p.pid for p in result.processes if p.category == "pytest"] == [2001]
    assert [p.pid for p in result.processes if p.category == "chromium"] == [2002]


def test_collect_workloads_excludes_nostromo_hq_invocations_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exclude nostromo-hq server invocations without dropping pytest targeting nostromo-hq."""
    ps_stdout = "\n".join(
        [
            "  3001   10  0.5  0.8 /usr/bin/python3 -m nostromo_hq --port 8080",
            "  3002   20  0.5  0.8 /usr/bin/python3 -u "
            "/home/agent/workspace/nostromo-hq/.venv/bin/nostromo-hq",
            "  3003   30  0.5  0.8 uvicorn --host 127.0.0.1 --factory nostromo_hq.app:create_app",
            "  3004   40  0.5  0.8 uv run nostromo-hq --port 8080",
            "  3005   12  3.1  1.4 uv run pytest /home/agent/workspace/nostromo-hq/tests",
            "  3006   18  2.4  1.2 /usr/bin/python3 -m pytest nostromo_hq",
        ]
    )

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, ps_stdout, "")
        if cmd[0] == "podman":
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        raise AssertionError(f"Unexpected binary: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fake_run)

    result = collect_workloads(DashboardSettings(workload_user="agent"))
    assert result.status == "ok"
    assert result.pytest_count == 2
    assert result.chromium_count == 0
    assert [p.pid for p in result.processes] == [3005, 3006]
