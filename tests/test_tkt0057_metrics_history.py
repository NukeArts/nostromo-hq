"""Unit tests for TKT-0057: 7-day SQLite health metrics history and window switcher."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.metrics_history import RETENTION_SECONDS, MetricsHistoryStore
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    CpuMetrics,
    DiskMetrics,
    HardwareHealthSnapshot,
    MemoryMetrics,
    MetricsPayload,
    NicThroughput,
    PsiMetric,
)


def _sample_payload(
    *,
    load_1m: float = 1.2,
    mem_pct: float = 35.0,
    cpu_temp: float = 52.0,
) -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="host-pulse",
        cpu=CpuMetrics(
            load_1m=load_1m,
            load_5m=1.0,
            load_15m=0.8,
            running_tasks=2,
            total_tasks=400,
            cpu_count=6,
        ),
        memory=MemoryMetrics(
            total_bytes=16 * 1024**3,
            used_bytes=int(16 * 1024**3 * (mem_pct / 100.0)),
            available_bytes=10 * 1024**3,
            free_bytes=4 * 1024**3,
            used_percent=mem_pct,
        ),
        disk=DiskMetrics(
            mount="/",
            total_bytes=500 * 1024**3,
            used_bytes=10 * 1024**3,
            free_bytes=490 * 1024**3,
            used_percent=2.0,
        ),
        cgroup=CgroupMetrics(
            available=True,
            memory_current_bytes=3 * 1024**3,
            memory_max_bytes=12 * 1024**3,
            memory_used_percent=25.0,
            memory_working_percent=20.0,
        ),
        hardware=HardwareHealthSnapshot(
            cpu_temp_c=cpu_temp,
            nvme_temp_c=39.0,
            swap_used_mib=12.0,
            swap_total_mib=15360.0,
            psi_cpu=PsiMetric(avg10=0.4, avg60=0.2),
            psi_memory=PsiMetric(avg10=0.0, avg60=0.0),
            psi_io=PsiMetric(avg10=1.1, avg60=0.5),
            nic=NicThroughput(interface="eno1", rx_kbps=120.5, tx_kbps=44.2),
        ),
    )


def test_metrics_history_persistence_retention_and_peak_preserving_downsampling(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "metrics_history.db"
    store = MetricsHistoryStore(db_path)
    base_ts = 1_765_000_000.0

    # Insert an 8-day-old sample that must be pruned on newer insert
    assert store.record(_sample_payload(load_1m=9.99), now_ts=base_ts - RETENTION_SECONDS - 600)

    # Insert 200 samples over 24 hours, including one sharp overnight spike
    for idx in range(200):
        ts = base_ts - (24 * 3600) + (idx * 432)
        is_spike = idx == 120
        assert store.record(
            _sample_payload(
                load_1m=5.75 if is_spike else 1.10,
                mem_pct=68.0 if is_spike else 32.0,
                cpu_temp=81.5 if is_spike else 48.0,
            ),
            now_ts=ts,
            force=True,
        )

    res_24h = store.query("24h", now_ts=base_ts)
    assert res_24h.window == "24h"
    assert res_24h.sample_count == 200  # 8-day-old sample was pruned!
    assert len(res_24h.points) <= 96
    assert res_24h.peak_load_1m == pytest.approx(5.75)
    assert res_24h.peak_cpu_temp_c == pytest.approx(81.5)
    assert res_24h.peak_host_mem_pct == pytest.approx(68.0)
    # Peak preservation inside downsampled bucket
    assert any(p.load_1m_max == pytest.approx(5.75) for p in res_24h.points)
    assert any(p.cpu_temp_max_c == pytest.approx(81.5) for p in res_24h.points)

    res_7d = store.query("7d", now_ts=base_ts)
    assert res_7d.sample_count == 200
    assert len(res_7d.points) <= 96


def test_metrics_history_http_endpoint_and_window_validation(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    settings = DashboardSettings(
        metrics_history_db=db_path,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    app.state.metrics_history.record(_sample_payload(load_1m=2.34, cpu_temp=61.0), force=True)

    client = TestClient(app)
    r_ok = client.get("/api/metrics/history?window=1h")
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["window"] == "1h"
    assert body["sample_count"] == 1
    assert body["peak_load_1m"] == pytest.approx(2.34)
    assert body["peak_cpu_temp_c"] == pytest.approx(61.0)

    r_bad = client.get("/api/metrics/history?window=99y")
    assert r_bad.status_code == 422

    html = client.get("/").text
    for win in ("15m", "1h", "6h", "24h", "7d"):
        assert f'data-metrics-window="{win}"' in html
