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
    ContainersSnapshot,
    CpuMetrics,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    TicketsOverviewPayload,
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
        uptime_seconds=17619.23,
        uptime_source="host-pulse",
    )


def test_static_and_health_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _settings: "fb8f124")
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            allow_insecure_bind=True,
        )
    )
    client = TestClient(app)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "text/html" in index_resp.headers["content-type"]
    html = index_resp.text
    assert "Host &amp; Agent Metrics" in html
    assert "Workspace Projects" in html
    assert "Agent Telemetry" in html
    assert "Active Agent Workloads" in html
    assert 'id="tab-overview"' in html
    assert 'id="tab-boss"' in html
    assert 'id="tab-ui-designer"' in html
    assert 'id="tab-dev"' in html
    assert 'id="tab-qa"' in html
    assert 'id="tab-ui-grader"' in html
    assert 'id="panel-tab-boss"' in html
    assert 'id="panel-tab-ui-designer"' in html
    assert 'id="boss-tickets-panel"' in html
    assert 'id="boss-dialogue-form"' in html
    assert 'id="boss-start-crew-btn"' in html
    assert 'id="boss-crew-skip-ui"' not in html
    assert 'id="boss-crew-log-box"' in html
    assert '<footer class="dashboard-footer" role="contentinfo">' in html
    assert 'id="footer-git-commit"' in html
    assert 'id="footer-host-uptime"' in html
    assert "https://" not in html
    assert 'href="http' not in html
    assert 'src="http' not in html

    assert index_resp.headers.get("cache-control") == "no-cache"
    assert client.get("/static/styles.css").status_code == 200
    app_js_resp = client.get("/static/app.js")
    assert app_js_resp.status_code == 200
    assert app_js_resp.headers.get("cache-control") == "no-cache"
    assert client.get("/favicon.ico").status_code == 204

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    health_data = health_resp.json()
    assert health_data["status"] == "ok"
    assert health_data["service"] == "nostromo-hq"
    assert health_data["git_commit"] == "fb8f124"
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
        "nostromo_hq.app.collect_app_commit",
        lambda _settings: "fb8f124",
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_metrics",
        lambda _settings: _sample_metrics_payload(),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _settings: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_containers",
        lambda _settings: ContainersSnapshot(available=True),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _settings: TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=0,
            by_status={"open": 0, "in_progress": 0, "in_review": 0, "blocked": 0, "done": 0},
        ),
    )

    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    app = create_app(
        DashboardSettings(
            workspace_dir=workspace,
            telemetry_file=telemetry_file,
            workload_user="agent",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            crew_state_dir=tmp_path / "crew-state",
            allow_insecure_bind=True,
        )
    )
    client = TestClient(app)

    health = client.get("/api/health")
    metrics = client.get("/api/metrics")
    workspaces = client.get("/api/workspaces")
    telemetry = client.get("/api/telemetry?role=dev")
    workloads = client.get("/api/workloads")
    containers = client.get("/api/containers")
    agents = client.get("/api/agents")
    dashboard = client.get("/api/dashboard")

    assert health.status_code == 200
    assert metrics.status_code == 200
    assert workspaces.status_code == 200
    assert telemetry.status_code == 200
    assert workloads.status_code == 200
    assert containers.status_code == 200
    assert agents.status_code == 200
    assert dashboard.status_code == 200

    dash_json = dashboard.json()
    assert "generated_at" in dash_json
    assert dash_json["git_commit"] == "fb8f124"
    assert health.json()["git_commit"] == "fb8f124"
    assert dash_json["metrics"] == metrics.json()
    assert dash_json["metrics"]["uptime_seconds"] == pytest.approx(17619.23)
    assert dash_json["metrics"]["uptime_source"] == "host-pulse"
    assert dash_json["workspaces"] == workspaces.json()
    assert dash_json["telemetry"] == telemetry.json()
    assert dash_json["workloads"] == workloads.json()
    assert dash_json["containers"] == containers.json()
    assert dash_json["agents"] == agents.json()
    assert [item["role"] for item in dash_json["agents"]["agents"]] == [
        "boss",
        "ui-designer",
        "dev",
        "qa",
        "ui-grader",
    ]
    assert dash_json["workspaces"]["projects"][0]["agent_board_files"] == ["SPEC.md"]

    # Overview telemetry filters must NOT strip other roles from dashboard.agents
    filtered_dash = client.get("/api/dashboard?role=qa&status=fail")
    assert filtered_dash.status_code == 200
    filtered_json = filtered_dash.json()
    assert filtered_json["telemetry"]["runs"] == []
    dev_agent = next(a for a in filtered_json["agents"]["agents"] if a["role"] == "dev")
    assert dev_agent["total_runs"] == 1


def test_read_only_routes_only(tmp_path: Path) -> None:
    app = create_app(DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True))
    disallowed = {"POST", "PUT", "PATCH", "DELETE"}
    allowed_post_paths = {
        "/api/auth/session",
        "/api/services/{service_name}/{action}",
        "/api/tickets/{ticket_id}/dialogue",
        "/api/tickets/{ticket_id}/start-crew",
        "/api/tickets/{ticket_id}/bump",
        "/api/tickets/{ticket_id}/unbump",
        "/api/tickets/{ticket_id}/overnight",
        "/api/tickets/{ticket_id}/overnight/remove",
        "/api/projects/{project_name}/archive",
        "/api/projects/{project_name}/restore",
        "/api/autopilot",
        "/api/autopilot/trigger",
        "/api/autopilot/overnight",
        "/api/autopilot/overnight/activity",
        "/api/power-profile",
        "/api/uber-agent/message",
        "/api/uber-agent/upload",
        "/api/uber-agent/stop",
        "/api/uber-agent/reset",
        "/api/uber-agent/handoff-to-ide/ack",
        "/api/uber-agent/ide-sync/notify",
        "/api/uber-agent/ide-sync/toggle",
        "/api/projects/{project_name}/design/refs",
        "/api/projects/{project_name}/design/chat",
        "/api/projects/{project_name}/design/generate-concept",
        "/api/design/fleet-rerun",
        "/api/projects/{project_name}/git/stash",
        "/api/projects/{project_name}/git/discard",
        "/api/projects/{project_name}/security-audit",
        "/api/projects/{project_name}/security-audit/fix",
        "/api/projects/{project_name}/security-audit/loop",
        "/api/projects/{project_name}/security-audit/loop/stop",
        "/api/projects/{project_name}/refactor-audit",
        "/api/projects/{project_name}/refactor-audit/fix",
        "/api/projects/{project_name}/refactor-audit/loop/start",
        "/api/projects/{project_name}/refactor-audit/loop/stop",
        "/api/dependencies/cve-scan",
        "/api/dependencies/cve-check",
        "/api/dependencies/cve-ticket",
        "/api/dependencies/create-tickets",
        "/api/dependencies/cve-schedule",
        "/api/dependencies/remediate-drift",
        "/api/projects/{project}/quality-chain/start",
        "/api/projects/{project}/quality-chain/stop",
        "/api/quality-chains/run-overnight",
        "/api/uber-agent/sessions/{session_id}/switch",
        "/api/uber-agent/ide-sync/select",
    }
    allowed_patch_paths = {
        "/api/tickets/{ticket_id}/status",
    }
    allowed_put_paths = {
        "/api/projects/{project_name}/design/brand",
    }
    allowed_delete_paths = {
        "/api/auth/session",
        "/api/tickets/{ticket_id}/overnight",
        "/api/projects/{project_name}/archive",
        "/api/projects/{project_name}/design/refs/{filename:path}",
        "/api/uber-agent/sessions/{session_id}",
    }

    for route in app.routes:
        if isinstance(route, APIRoute):
            mutating = route.methods & disallowed
            if route.path in allowed_post_paths and route.path in allowed_delete_paths:
                assert mutating <= {"POST", "DELETE"}, (
                    f"Unexpected methods on {route.path}: {mutating}"
                )
            elif route.path in allowed_post_paths:
                assert mutating <= {"POST"}, f"Unexpected methods on {route.path}: {mutating}"
            elif route.path in allowed_patch_paths:
                assert mutating <= {"PATCH"}, f"Unexpected methods on {route.path}: {mutating}"
            elif route.path in allowed_put_paths:
                assert mutating <= {"PUT"}, f"Unexpected methods on {route.path}: {mutating}"
            elif route.path in allowed_delete_paths:
                assert mutating <= {"DELETE"}, f"Unexpected methods on {route.path}: {mutating}"
            else:
                assert not mutating, f"Mutating route found: {route.path}"


def test_settings_from_env_and_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "127.0.0.1")
    monkeypatch.setenv("NOSTROMO_HQ_PORT", "8123")
    monkeypatch.setenv("NOSTROMO_HQ_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("NOSTROMO_HQ_TELEMETRY_FILE", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv("NOSTROMO_HQ_WORKLOAD_USER", "agent")
    monkeypatch.setenv("NOSTROMO_HQ_HOST_PULSE_BIN", "/custom/host-pulse")
    monkeypatch.setenv("NOSTROMO_HQ_REPO_DIR", str(tmp_path / "repo"))
    monkeypatch.setenv("NOSTROMO_HQ_PROC_UPTIME_FILE", str(tmp_path / "uptime"))
    monkeypatch.setenv("NOSTROMO_HQ_REFACTOR_LOOPS_DIR", str(tmp_path / "refactor-loops"))

    settings = DashboardSettings.from_env()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8123
    assert settings.workspace_dir == tmp_path / "ws"
    assert settings.telemetry_file == tmp_path / "runs.jsonl"
    assert settings.workload_user == "agent"
    assert settings.host_pulse_bin == "/custom/host-pulse"
    assert settings.repo_dir == tmp_path / "repo"
    assert settings.proc_uptime_path == tmp_path / "uptime"
    assert settings.refactor_loops_dir == tmp_path / "refactor-loops"

    # Invalid port and whitespace-only path env vars fall back safely to defaults
    monkeypatch.setenv("NOSTROMO_HQ_PORT", "not-a-number")
    monkeypatch.setenv("NOSTROMO_HQ_REPO_DIR", "   ")
    monkeypatch.setenv("NOSTROMO_HQ_PROC_UPTIME_FILE", "   ")
    fallback_settings = DashboardSettings.from_env()
    assert fallback_settings.port == 8080
    assert fallback_settings.repo_dir == DashboardSettings().repo_dir
    assert fallback_settings.proc_uptime_path == Path("/proc/uptime")

    # CLI flags override env vars and call uvicorn.run
    captured: dict[str, Any] = {}

    def fake_uvicorn_run(
        app: Any,
        *,
        host: str,
        port: int,
        log_level: str,
        **kwargs: Any,
    ) -> None:
        captured["app"] = app
        captured["host"] = host
        captured["port"] = port
        captured["log_level"] = log_level
        captured.update(kwargs)

    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", "test-api-cli-token-0123456789")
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

    def fail_tickets_request(_url: str, **_: Any) -> Any:
        from nostromo_hq.collectors.tickets import TicketsServiceError

        raise TicketsServiceError(503, "Tickets service offline")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fail_tickets_request)

    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "missing-workspace",
            telemetry_file=tmp_path / "missing-runs.jsonl",
            workload_user="agent",
            repo_dir=tmp_path / "missing-repo",
            proc_uptime_path=tmp_path / "missing-uptime",
            crew_state_dir=tmp_path / "crew-state",
            allow_insecure_bind=True,
        )
    )
    client = TestClient(app)

    health_resp = client.get("/api/health")
    metrics_resp = client.get("/api/metrics")
    workspaces_resp = client.get("/api/workspaces")
    telemetry_resp = client.get("/api/telemetry")
    workloads_resp = client.get("/api/workloads")
    agents_resp = client.get("/api/agents")
    dashboard_resp = client.get("/api/dashboard")

    assert health_resp.status_code == 200
    assert health_resp.json()["git_commit"] is None
    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["status"] == "unavailable"
    assert metrics_resp.json()["uptime_seconds"] is None
    assert metrics_resp.json()["uptime_source"] is None
    assert workspaces_resp.status_code == 200
    assert workspaces_resp.json()["status"] == "unavailable"
    assert telemetry_resp.status_code == 200
    assert telemetry_resp.json()["status"] == "ok"
    assert workloads_resp.status_code == 200
    assert workloads_resp.json()["status"] == "unavailable"
    assert agents_resp.status_code == 200
    assert agents_resp.json()["status"] == "degraded"
    assert dashboard_resp.status_code == 200
    assert dashboard_resp.json()["git_commit"] is None
    assert dashboard_resp.json()["metrics"]["status"] == "unavailable"
    assert dashboard_resp.json()["metrics"]["uptime_seconds"] is None
    assert dashboard_resp.json()["metrics"]["uptime_source"] is None
    assert dashboard_resp.json()["workspaces"]["status"] == "unavailable"
    assert dashboard_resp.json()["workloads"]["status"] == "unavailable"
    assert dashboard_resp.json()["agents"]["status"] == "degraded"
