"""Unit tests for Mini-PC Power Profile API & plain-English Wait labels."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.power_profile import load_power_profile, save_power_profile
from nostromo_hq.config import DashboardSettings


def test_power_profile_defaults_and_persistence(tmp_path: Path) -> None:
    settings = DashboardSettings(
        power_profile_file=tmp_path / "power-profile.json", allow_insecure_bind=True
    )

    default = load_power_profile(settings)
    assert default.profile == "balanced"
    assert default.max_crews == 3
    assert default.cpu_quota == "400%"
    assert default.nice == 5

    quiet = save_power_profile(settings, "quiet", thermal_guard_c=72.0)
    assert quiet.profile == "quiet"
    assert quiet.max_crews == 1
    assert quiet.cpu_quota == "200%"
    assert quiet.nice == 10
    assert quiet.thermal_guard_c == 72.0

    reloaded = load_power_profile(settings)
    assert reloaded.profile == "quiet"
    assert reloaded.thermal_guard_c == 72.0

    full = save_power_profile(settings, "full")
    assert full.profile == "full"
    assert full.max_crews == 6
    assert full.cpu_quota is None
    assert full.nice == 0

    # CrewManager dynamically reflects power profile slot ceiling (1 / 3 / 6)
    from nostromo_hq.collectors.crew import CrewManager

    mgr = CrewManager(settings)
    assert mgr.list_runs().max_concurrent_crews == 6
    save_power_profile(settings, "balanced")
    assert mgr.list_runs().max_concurrent_crews == 3
    save_power_profile(settings, "quiet")
    assert mgr.list_runs().max_concurrent_crews == 1


def test_power_profile_http_routes_and_plain_english_wait_labels(tmp_path: Path) -> None:
    settings = DashboardSettings(
        power_profile_file=tmp_path / "power-profile.json",
        metrics_history_db=tmp_path / "history.db",
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    client = TestClient(create_app(settings))

    r_get = client.get("/api/power-profile")
    assert r_get.status_code == 200
    assert r_get.json()["profile"] == "balanced"

    r_post = client.post("/api/power-profile", json={"profile": "quiet", "thermal_guard_c": 70.0})
    assert r_post.status_code == 200
    assert r_post.json()["profile"] == "quiet"
    assert r_post.json()["max_crews"] == 1
    assert r_post.json()["cpu_quota"] == "200%"

    r_bad = client.post("/api/power-profile", json={"profile": "ludicrous"})
    assert r_bad.status_code == 422

    js = client.get("/static/app.js").text
    assert 'addPsi("CPU Queue", "CPU cores", hw.psi_cpu);' in js
    assert 'addPsi("RAM Queue", "memory", hw.psi_memory);' in js
    assert 'addPsi("Disk Queue", "NVMe disk I/O", hw.psi_io);' in js
    assert "Bottlenecks, Swap & Net" in js
    assert "Fan / Power Mode" in js
