"""Cycle 1 checks for machine-dependent fixtures and configuration boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import security
from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import make_settings


@pytest.mark.parametrize("machine", ["factory", "FACTORY.LOCAL."])
def test_factory_can_be_the_local_machine(
    machine: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A name used as a remote fixture elsewhere can be this machine's own name."""
    defaults = security._build_default_allowed_hostnames(machine)
    monkeypatch.setattr(security, "_DEFAULT_ALLOWED_HOSTNAMES", defaults)
    with TestClient(create_app(make_settings(tmp_path))) as client:
        for host in ("factory.local:8080", "FACTORY.LOCAL.:65535"):
            assert client.get("/api/health", headers={"Host": host}).status_code == 200


def test_host_settings_survive_env_reload(monkeypatch: pytest.MonkeyPatch) -> None:
    key = "NOSTROMO_HQ_ALLOWED_HOSTS"
    monkeypatch.setenv(key, " , Box.Tail0000.TS.NET. , , desk.example, box.tail0000.ts.net ,")
    first = DashboardSettings.from_env()
    monkeypatch.setenv(key, ", ,")
    assert DashboardSettings.from_env().allowed_hosts == ()
    monkeypatch.delenv(key)
    assert DashboardSettings.from_env().allowed_hosts == ()
    assert first.allowed_hosts == ("box.tail0000.ts.net", "desk.example")
    assert security.parse_allowed_hosts(",".join(first.allowed_hosts)) == first.allowed_hosts
    assert security.is_allowed_host("BOX.tail0000.ts.net.:443", first.allowed_hosts)


@pytest.mark.parametrize("address", ["100.64.0.0", "100.127.255.255"])
def test_cgnat_includes_both_endpoints_in_native_and_mapped_forms(address: str) -> None:
    assert security.is_allowed_host(f"{address}:8080")
    assert security.is_allowed_host(f"[::ffff:{address}]:8080")
