"""Regression tests for TKT-0129 (Host DNS-rebinding guard) and TKT-0130 (CSRF + Content-Type)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import is_allowed_host, parse_allowed_hosts
from tests._test_helpers import make_settings


def _make_settings(
    tmp_path: Path,
    *,
    allowed_hosts: tuple[str, ...] = (),
) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    demo = ws / "demo-app"
    demo.mkdir(exist_ok=True)
    return make_settings(
        tmp_path,
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-runs",
        crew_state_dir=tmp_path / "crew-state",
        crew_timeline_path=tmp_path / "crew-timeline.jsonl",
        autopilot_state_dir=tmp_path / "autopilot",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        archive_dir=tmp_path / "archive",
        metrics_history_db=tmp_path / "metrics.db",
        power_profile_file=tmp_path / "power-profile.json",
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
        allowed_hosts=allowed_hosts,
    )


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8080",
        "LOCALHOST:8080",
        "testserver",
        "127.0.0.1",
        "127.0.0.1:8080",
        "[::1]:8080",
        "10.0.0.5:8080",
        "172.16.1.2:8080",
        "192.168.10.25:8080",
        "169.254.10.20:8080",
        "nostromo.local",
        "nostromo.local:8080",
        "[::ffff:127.0.0.1]:8080",
    ],
)
def test_is_allowed_host_accepts_local_lan_and_mdns(host: str) -> None:
    assert is_allowed_host(host) is True


@pytest.mark.parametrize(
    "host",
    [
        "",
        "   ",
        "attacker.example",
        "attacker.example:8080",
        "8.8.8.8:8080",
        "0.0.0.0:8080",
        "[::]:8080",
        "localhost@attacker.example",
        "localhost/evil",
        "localhost:notaport",
        ".local",
        "evil.local.attacker.example",
        "localhost\r\nX-Inject: 1",
    ],
)
def test_is_allowed_host_rejects_untrusted_and_malformed(host: str) -> None:
    assert is_allowed_host(host) is False


def test_parse_allowed_hosts_and_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    assert parse_allowed_hosts(" hq.home.arpa , HQ.HOME.ARPA., dashboard.internal ") == (
        "hq.home.arpa",
        "dashboard.internal",
    )
    monkeypatch.setenv("NOSTROMO_HQ_ALLOWED_HOSTS", "hq.home.arpa, lab.lan.")
    settings = DashboardSettings.from_env()
    assert settings.allowed_hosts == ("hq.home.arpa", "lab.lan")
    assert is_allowed_host("hq.home.arpa:8080", settings.allowed_hosts) is True
    assert is_allowed_host("other.home.arpa:8080", settings.allowed_hosts) is False


def test_host_header_middleware_blocks_dns_rebinding_with_421(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path, allowed_hosts=("hq.home.arpa",)))
    client = TestClient(app)

    blocked_get = client.get("/api/health", headers={"Host": "attacker.example:8080"})
    assert blocked_get.status_code == 421
    assert "Invalid Host header" in blocked_get.text
    assert blocked_get.headers.get("X-Content-Type-Options") == "nosniff"
    assert blocked_get.headers.get("X-Frame-Options") == "DENY"

    blocked_post = client.post(
        "/api/uber-agent/message",
        json={"message": "whoami"},
        headers={"Host": "rebind.evil.test:8080"},
    )
    assert blocked_post.status_code == 421

    assert client.get("/api/health", headers={"Host": "10.0.0.42:8080"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "nostromo.local:8080"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "hq.home.arpa:8080"}).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/projects/demo-app/git/discard"),
        ("POST", "/api/projects/demo-app/archive"),
        ("POST", "/api/projects/demo-app/security-audit"),
        ("POST", "/api/projects/demo-app/refactor-audit"),
        ("POST", "/api/projects/demo-app/design/refs"),
        ("POST", "/api/uber-agent/stop"),
        ("POST", "/api/uber-agent/upload"),
        ("POST", "/api/autopilot/trigger"),
        ("POST", "/api/tickets/TKT-0129/start-crew"),
        ("DELETE", "/api/projects/demo-app/archive"),
    ],
)
def test_csrf_middleware_blocks_cross_site_mutations(
    tmp_path: Path,
    method: str,
    path: str,
) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    res_fetch_site = client.request(
        method,
        path,
        headers={
            "Host": "localhost:8080",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert res_fetch_site.status_code == 403
    assert "Cross-origin state-changing request rejected" in res_fetch_site.text

    res_same_site = client.request(
        method,
        path,
        headers={
            "Host": "localhost:8080",
            "Sec-Fetch-Site": "same-site",
        },
    )
    assert res_same_site.status_code == 403

    res_origin = client.request(
        method,
        path,
        headers={
            "Host": "localhost:8080",
            "Origin": "https://evil.example",
        },
    )
    assert res_origin.status_code == 403

    res_port_mismatch = client.request(
        method,
        path,
        headers={
            "Host": "localhost:8080",
            "Origin": "http://localhost:9999",
        },
    )
    assert res_port_mismatch.status_code == 403

    res_null_origin = client.request(
        method,
        path,
        headers={
            "Host": "localhost:8080",
            "Origin": "null",
        },
    )
    assert res_null_origin.status_code == 403

    res_referer = client.request(
        method,
        path,
        headers={
            "Host": "localhost:8080",
            "Referer": "https://evil.example/form",
        },
    )
    assert res_referer.status_code == 403


def test_csrf_middleware_allows_safe_methods_same_origin_and_cli(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    # Safe GET requests are never blocked by CSRF guard
    assert (
        client.get(
            "/api/health",
            headers={
                "Host": "localhost:8080",
                "Sec-Fetch-Site": "cross-site",
                "Origin": "https://other.example",
            },
        ).status_code
        == 200
    )

    # Same-origin POST succeeds
    res_same_origin = client.post(
        "/api/power-profile",
        json={"profile": "balanced"},
        headers={
            "Host": "localhost:8080",
            "Sec-Fetch-Site": "same-origin",
            "Origin": "http://localhost:8080",
            "Referer": "http://localhost:8080/#overview",
        },
    )
    assert res_same_origin.status_code == 200

    # Local CLI POST (no browser Fetch Metadata / Origin / Referer headers) succeeds
    res_cli = client.post(
        "/api/power-profile",
        json={"profile": "balanced"},
        headers={"Host": "127.0.0.1:8080"},
    )
    assert res_cli.status_code == 200


@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/projects/demo-app/security-audit",
        "/api/projects/demo-app/security-audit/fix",
        "/api/projects/demo-app/security-audit/loop",
        "/api/projects/demo-app/refactor-audit",
        "/api/projects/demo-app/refactor-audit/fix",
        "/api/projects/demo-app/refactor-audit/loop/start",
    ],
)
def test_audit_routes_reject_non_json_content_type_with_415(
    tmp_path: Path,
    endpoint: str,
) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    res_text_plain = client.post(
        endpoint,
        content=b'{"file_tickets": true, "start_crew": true}',
        headers={"Content-Type": "text/plain"},
    )
    assert res_text_plain.status_code == 415
    assert "application/json" in res_text_plain.json()["detail"]

    res_form = client.post(
        endpoint,
        content=b'{"file_tickets": true}',
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert res_form.status_code == 415
