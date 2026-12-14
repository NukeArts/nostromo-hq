"""Regression tests for TKT-0268 (M01-4793f848): pinned mDNS, explicit .ts.net, gated testserver."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import security
from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    _DEFAULT_ALLOWED_HOSTNAMES,
    _LOCAL_HOSTNAME,
    _build_default_allowed_hostnames,
    is_allowed_host,
)
from tests._test_helpers import make_settings

_PINNED_LOCAL_MDNS = (
    _LOCAL_HOSTNAME if _LOCAL_HOSTNAME.endswith(".local") else f"{_LOCAL_HOSTNAME}.local"
)


def test_default_allowed_hostnames_excludes_testserver_and_pins_local_mdns() -> None:
    assert "testserver" not in _build_default_allowed_hostnames("pinned-host")
    if _LOCAL_HOSTNAME != "testserver":
        assert "testserver" not in _DEFAULT_ALLOWED_HOSTNAMES
    assert "localhost" in _DEFAULT_ALLOWED_HOSTNAMES
    if _LOCAL_HOSTNAME:
        assert _LOCAL_HOSTNAME in _DEFAULT_ALLOWED_HOSTNAMES
        assert _PINNED_LOCAL_MDNS in _DEFAULT_ALLOWED_HOSTNAMES
        assert f"{_PINNED_LOCAL_MDNS}.local" not in _DEFAULT_ALLOWED_HOSTNAMES


@pytest.mark.parametrize(
    ("local_hostname", "expected"),
    [
        ("", frozenset({"localhost"})),
        ("   ", frozenset({"localhost"})),
        (".", frozenset({"localhost"})),
        (".local", frozenset({"localhost"})),
        ("bad..host", frozenset({"localhost"})),
        ("nostromo", frozenset({"localhost", "nostromo", "nostromo.local"})),
        ("  NOSTROMO. ", frozenset({"localhost", "nostromo", "nostromo.local"})),
        ("mybox.local", frozenset({"localhost", "mybox.local"})),
        ("MYBOX.LOCAL.", frozenset({"localhost", "mybox.local"})),
    ],
)
def test_build_default_allowed_hostnames_handles_empty_and_local_suffix(
    local_hostname: str,
    expected: frozenset[str],
) -> None:
    assert _build_default_allowed_hostnames(local_hostname) == expected


def test_empty_and_already_local_hostname_never_allow_bare_or_double_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("")
    )
    assert is_allowed_host("localhost") is True
    assert is_allowed_host(".local") is False
    assert is_allowed_host(".local:8080") is False
    assert is_allowed_host("attacker.local") is False

    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("mybox.local")
    )
    assert is_allowed_host("mybox.local") is True
    assert is_allowed_host("MYBOX.LOCAL.:8080") is True
    assert is_allowed_host("mybox.local.local") is False
    assert is_allowed_host("mybox.local.local:8080") is False
    assert is_allowed_host("sub.mybox.local") is False


def test_wildcard_local_and_ts_net_hosts_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("nostromo")
    )
    rejected_hosts = [
        "attacker.local",
        "attacker.local:8080",
        "other.local",
        "sub.nostromo.local",
        "evil.nostromo.local:8080",
        "nostromo.local..",
        ".local",
        "attacker.tail0000.ts.net",
        "attacker.tail0000.ts.net:8080",
        "nostromo.tail0000.ts.net:8080",
        ".ts.net",
    ]
    for host in rejected_hosts:
        assert is_allowed_host(host) is False, f"expected {host!r} to be rejected"


def test_pinned_local_mdns_and_tailscale_ips_are_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("nostromo")
    )
    accepted_hosts = [
        "localhost",
        "localhost.",
        "LOCALHOST:8080",
        "nostromo",
        "nostromo:8080",
        "nostromo.local",
        "nostromo.local:8080",
        "NOSTROMO.LOCAL:8080",
        "nostromo.local.",
        "nostromo.local.:8080",
        "100.64.0.1:8080",
        "100.100.50.10:8080",
        "100.127.255.254:8080",
        "[::ffff:100.100.50.10]:8080",
        "127.0.0.1:8080",
        "[::1]:8080",
        "192.168.1.50:8080",
    ]
    for host in accepted_hosts:
        assert is_allowed_host(host) is True, f"expected {host!r} to be accepted"


def test_testserver_blocked_outside_pytest_and_allowed_inside_pytest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("pinned-host")
    )
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    client = TestClient(app)

    # Under active pytest execution, PYTEST_CURRENT_TEST is set and TestClient works.
    assert is_allowed_host("testserver") is True
    assert is_allowed_host("testserver:8080") is True
    assert client.get("/api/health").status_code == 200

    # Production (PYTEST_CURRENT_TEST unset) rejects Host: testserver.
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert is_allowed_host("testserver") is False
    assert is_allowed_host("testserver:8080") is False
    assert is_allowed_host("TESTSERVER.:8080") is False

    res_unset_get = client.get("/api/health")
    assert res_unset_get.status_code == 421
    assert "Invalid Host header" in res_unset_get.text

    res_unset_post = client.post(
        "/api/uber-agent/message",
        json={"message": "whoami"},
        headers={
            "Host": "testserver",
            "Origin": "http://testserver",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    assert res_unset_post.status_code == 421

    # Empty or whitespace-only PYTEST_CURRENT_TEST also rejects testserver.
    for empty_val in ("", "   "):
        monkeypatch.setenv("PYTEST_CURRENT_TEST", empty_val)
        assert is_allowed_host("testserver") is False
        assert is_allowed_host("testserver:8080") is False
        assert client.get("/api/health").status_code == 421


def test_middleware_blocks_dns_rebinding_attack_on_uber_agent_with_421(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("nostromo")
    )
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    client = TestClient(app)

    for spoofed_host in (
        "attacker.local:8080",
        "sub.nostromo.local:8080",
        "attacker.tail0000.ts.net:8080",
    ):
        res = client.post(
            "/api/uber-agent/message",
            json={"message": "id"},
            headers={
                "Host": spoofed_host,
                "Origin": f"http://{spoofed_host}",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        assert res.status_code == 421
        assert "Invalid Host header" in res.text
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "DENY"


def test_explicit_allowed_hosts_env_permits_configured_ts_net_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        security, "_DEFAULT_ALLOWED_HOSTNAMES", _build_default_allowed_hostnames("pinned-host")
    )
    monkeypatch.setenv(
        "NOSTROMO_HQ_ALLOWED_HOSTS",
        "  MyBox.Tail0000.TS.NET. , custom-peer.local  ",
    )
    env_settings = DashboardSettings.from_env()
    assert env_settings.allowed_hosts == ("mybox.tail0000.ts.net", "custom-peer.local")

    app = create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            allowed_hosts=env_settings.allowed_hosts,
        )
    )
    client = TestClient(app)

    assert (
        client.get("/api/health", headers={"Host": "mybox.tail0000.ts.net:8080"}).status_code == 200
    )
    assert (
        client.get("/api/health", headers={"Host": "MYBOX.TAIL0000.TS.NET.:8080"}).status_code
        == 200
    )
    assert client.get("/api/health", headers={"Host": "custom-peer.local:8080"}).status_code == 200
    assert (
        client.get("/api/health", headers={"Host": "other.tail0000.ts.net:8080"}).status_code == 421
    )
    assert client.get("/api/health", headers={"Host": "attacker.local:8080"}).status_code == 421
