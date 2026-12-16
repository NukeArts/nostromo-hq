"""Unit tests for Health Metrics Historical Report JSON & CSV export."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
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


def _sample(load: float, mem: float, temp: float, psi_cpu: float) -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="host-pulse",
        cpu=CpuMetrics(
            load_1m=load,
            load_5m=load,
            load_15m=load,
            running_tasks=3,
            total_tasks=400,
            cpu_count=6,
        ),
        memory=MemoryMetrics(
            total_bytes=16 * 1024**3,
            used_bytes=int(16 * 1024**3 * (mem / 100.0)),
            available_bytes=10 * 1024**3,
            free_bytes=4 * 1024**3,
            used_percent=mem,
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
            cpu_temp_c=temp,
            nvme_temp_c=42.0,
            swap_used_mib=16.0,
            swap_total_mib=15360.0,
            psi_cpu=PsiMetric(avg10=psi_cpu, avg60=1.0),
            psi_memory=PsiMetric(avg10=0.0, avg60=0.0),
            psi_io=PsiMetric(avg10=0.5, avg60=0.2),
            nic=NicThroughput(interface="eno1", rx_kbps=80.0, tx_kbps=20.0),
        ),
    )


def test_metrics_historical_report_and_csv_export(tmp_path: Path) -> None:
    settings = DashboardSettings(
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    store = app.state.metrics_history
    now_ts = 1_765_000_000.0
    store.record(_sample(1.0, 30.0, 50.0, 0.5), now_ts=now_ts - 3600, force=True)
    store.record(_sample(4.5, 60.0, 78.0, 18.2), now_ts=now_ts - 1800, force=True)
    store.record(_sample(2.0, 40.0, 62.0, 2.0), now_ts=now_ts - 300, force=True)

    rep = store.generate_report("24h", now_ts=now_ts)
    assert rep.sample_count == 3
    assert rep.load_1m.max == pytest.approx(4.5)
    assert rep.load_1m.min == pytest.approx(1.0)
    assert rep.cpu_temp_c.max == pytest.approx(78.0)
    assert rep.hot_samples_count == 1
    assert rep.psi_cpu_max == pytest.approx(18.2)
    assert len(rep.buckets) >= 1

    client = TestClient(app)
    r_json = client.get("/api/metrics/report?window=24h")
    assert r_json.status_code == 200
    assert "load_1m" in r_json.json()

    r_csv = client.get("/api/metrics/report.csv?window=24h")
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers["content-type"]
    assert "nostromo-health-report-24h.csv" in r_csv.headers["content-disposition"]
    assert "timestamp,load_1m,host_mem_pct" in r_csv.text

    html = client.get("/").text
    assert 'id="metrics-report-btn"' in html
    assert 'id="metrics-report-modal"' in html
