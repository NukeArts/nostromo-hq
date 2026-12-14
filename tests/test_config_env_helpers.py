"""Regression tests for DashboardSettings.from_env env-parsing helpers (TKT-0205)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nostromo_hq import config
from nostromo_hq.config import DashboardSettings


def test_blank_values_fall_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_CREW_BIN", "   ")
    monkeypatch.setenv("NOSTROMO_HQ_CREW_LOG_DIR", "  ")
    s = DashboardSettings.from_env()
    assert s.crew_bin is None
    assert s.crew_log_dir == config.DEFAULT_CREW_LOG_DIR


def test_path_expansion_and_strip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_CVE_CACHE_DIR", " ~/cve-x ")
    monkeypatch.setenv("NOSTROMO_HQ_TICKETS_API_URL", " http://h:1/// ")
    s = DashboardSettings.from_env()
    assert s.cve_cache_dir == Path("~/cve-x").expanduser()
    assert s.tickets_api_url == "http://h:1"


def test_port_and_interval_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_PORT", "abc")
    monkeypatch.setenv("NOSTROMO_HQ_METRICS_SAMPLE_INTERVAL_SEC", "99999")
    s = DashboardSettings.from_env()
    assert s.port == config.DEFAULT_PORT
    assert s.metrics_sample_interval_sec == config.DEFAULT_METRICS_SAMPLE_INTERVAL_SEC
    monkeypatch.setenv("NOSTROMO_HQ_PORT", "9001")
    monkeypatch.setenv("NOSTROMO_HQ_METRICS_SAMPLE_INTERVAL_SEC", "2.5")
    s = DashboardSettings.from_env()
    assert s.port == 9001
    assert s.metrics_sample_interval_sec == 2.5
    assert DashboardSettings.from_env(port=1234).port == 1234
