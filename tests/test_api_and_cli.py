"""API endpoint, read-only enforcement, and CLI/config tests for nostromo-hq."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from nostromo_hq import main
from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    CpuMetrics,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    WorkloadsPayload,
)


def _sample_metrics_payload() -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="/usr/bin/host-pulse",
        cpu=CpuMetrics(
            load_1m=0.1,
            load_5m=0.2,
            load_15m=0.3,
            running_tasks=1,
            total_tasks=150,
            cpu_count=6,
        ),
        memory=MemoryMetrics(
            total_bytes=16_000_000_000,
            used_bytes=2_000_000_000,
            available_bytes=14_000_000_000,
            free_bytes=10_000_000_000,
            used_percent=12.5,
        ),
        disk=DiskMetrics(
            mount="/",
            total_bytes=400_000_000_000,
            used_bytes=20_000_000_000,
            free_bytes=380_000_000_000,
            used_percent=5.0,
        ),
        cgroup=CgroupMetrics(available=True, memory_current_bytes=1_000_000_000),
    )


def test_static_and_health_routes(tmp_path: Path) -> None:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
        )
    )
    client = TestClient(app)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "text/html" in index_resp.headers["content-type"]
    html = index_resp.text
    assert "Host &amp; Cgroup Metrics" in html
    assert "Workspace Projects" in html
    assert "Agent Telemetry" in html
    assert "Active Agent Workloads" in html
    assert "https://" not in html
    assert 'href="http' not in html
    assert 'src="http' not in html

    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/favicon.ico").status_code == 204

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    health_data = health_resp.json()
    assert health_data["status"] == "ok"
    assert health_data["service"] == "nostromo-hq"
    assert "timestamp" in health_data


def test_unified_dashboard_and_individual_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "sample-proj").mkdir(parents=True)
    (workspace / "sample-proj" / ".agent-board").mkdir()
    (workspace / "sample-proj" / ".agent-board" / "SPEC.md").write_text("# spec", encoding="utf-8")

    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_text(
        json.dumps(
            {
                "ts": "2026-12-08T20:55:00+01:00",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
                "notes": "Implemented dashboard",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "nostromo_hq.app.collect_metrics",
        lambda _settings: _sample_metrics_payload(),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _settings: WorkloadsPayload(status="ok", user="agent"),
    )

    app = create_app(
        DashboardSettings(
            workspace_dir=workspace,
            telemetry_file=telemetry_file,
            workload_user="agent",
        )
    )
    client = TestClient(app)

    metrics = client.get("/api/metrics")
    workspaces = client.get("/api/workspaces")
    telemetry = client.get("/api/telemetry?role=dev")
    workloads = client.get("/api/workloads")
    dashboard = client.get("/api/dashboard")

    assert metrics.status_code == 200
    assert workspaces.status_code == 200
    assert telemetry.status_code == 200
    assert workloads.status_code == 200
    assert dashboard.status_code == 200

    dash_json = dashboard.json()
    assert "generated_at" in dash_json
    assert dash_json["metrics"] == metrics.json()
    assert dash_json["workspaces"] == workspaces.json()
    assert dash_json["telemetry"] == telemetry.json()
    assert dash_json["workloads"] == workloads.json()
    assert dash_json["workspaces"]["projects"][0]["agent_board_files"] == ["SPEC.md"]


def test_read_only_routes_only(tmp_path: Path) -> None:
    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    disallowed = {"POST", "PUT", "PATCH", "DELETE"}

    for route in app.routes:
        if isinstance(route, APIRoute):
            assert not (route.methods & disallowed), f"Mutating route found: {route.path}"


def test_settings_from_env_and_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "127.0.0.1")
    monkeypatch.setenv("NOSTROMO_HQ_PORT", "8123")
    monkeypatch.setenv("NOSTROMO_HQ_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("NOSTROMO_HQ_TELEMETRY_FILE", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv("NOSTROMO_HQ_WORKLOAD_USER", "agent")
    monkeypatch.setenv("NOSTROMO_HQ_HOST_PULSE_BIN", "/custom/host-pulse")

    settings = DashboardSettings.from_env()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8123
    assert settings.workspace_dir == tmp_path / "ws"
    assert settings.telemetry_file == tmp_path / "runs.jsonl"
    assert settings.workload_user == "agent"
    assert settings.host_pulse_bin == "/custom/host-pulse"

    # Invalid port falls back safely to 8080
    monkeypatch.setenv("NOSTROMO_HQ_PORT", "not-a-number")
    fallback_settings = DashboardSettings.from_env()
    assert fallback_settings.port == 8080

    # CLI flags override env vars and call uvicorn.run
    captured: dict[str, Any] = {}

    def fake_uvicorn_run(app: Any, *, host: str, port: int, log_level: str) -> None:
        captured["app"] = app
        captured["host"] = host
        captured["port"] = port
        captured["log_level"] = log_level

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)
    main(["--host", "127.0.0.1", "--port", "9091"])

    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 9091
    assert captured["log_level"] == "info"


def test_api_endpoints_degrade_with_http_200_on_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("nostromo_hq.collectors.metrics.shutil.which", lambda _: None)

    def fail_workloads_run(cmd: list[str], **_: Any) -> Any:
        raise FileNotFoundError(f"{cmd[0]} missing")

    monkeypatch.setattr("nostromo_hq.collectors.workloads.subprocess.run", fail_workloads_run)

    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "missing-workspace",
            telemetry_file=tmp_path / "missing-runs.jsonl",
            workload_user="agent",
        )
    )
    client = TestClient(app)

    metrics_resp = client.get("/api/metrics")
    workspaces_resp = client.get("/api/workspaces")
    telemetry_resp = client.get("/api/telemetry")
    workloads_resp = client.get("/api/workloads")
    dashboard_resp = client.get("/api/dashboard")

    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["status"] == "unavailable"
    assert workspaces_resp.status_code == 200
    assert workspaces_resp.json()["status"] == "unavailable"
    assert telemetry_resp.status_code == 200
    assert telemetry_resp.json()["status"] == "ok"
    assert workloads_resp.status_code == 200
    assert workloads_resp.json()["status"] == "unavailable"
    assert dashboard_resp.status_code == 200
    assert dashboard_resp.json()["metrics"]["status"] == "unavailable"
    assert dashboard_resp.json()["workspaces"]["status"] == "unavailable"
    assert dashboard_resp.json()["workloads"]["status"] == "unavailable"
