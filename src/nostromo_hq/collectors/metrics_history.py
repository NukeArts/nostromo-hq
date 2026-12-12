"""Persistent 7-day SQLite health metrics history store & peak-preserving downsampler (TKT-0057)."""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
import time
from pathlib import Path

from nostromo_hq.models import (
    MetricsHistoryPayload,
    MetricsHistoryPoint,
    MetricsHistoryWindow,
    MetricsPayload,
)

logger = logging.getLogger(__name__)

RETENTION_SECONDS = 7 * 24 * 3600
MAX_DOWNSAMPLED_POINTS = 96

WINDOW_SECONDS: dict[MetricsHistoryWindow, int] = {
    "15m": 15 * 60,
    "1h": 60 * 60,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 24 * 3600,
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS metrics_samples (
    ts REAL PRIMARY KEY,
    load_1m REAL,
    host_mem_pct REAL,
    cgroup_mem_pct REAL,
    cpu_temp_c REAL,
    nvme_temp_c REAL,
    swap_used_mib REAL,
    psi_cpu REAL,
    psi_mem REAL,
    psi_io REAL,
    net_rx_kbps REAL,
    net_tx_kbps REAL
);
CREATE INDEX IF NOT EXISTS idx_metrics_samples_ts ON metrics_samples (ts);
"""


def _round_opt(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


class MetricsHistoryStore:
    """Thread-safe WAL SQLite store for 7-day host & hardware health history."""

    def __init__(self, db_path: Path, *, min_record_gap_sec: float = 0.0) -> None:
        self._db_path = db_path.expanduser()
        self._min_record_gap_sec = max(0.0, min_record_gap_sec)
        self._lock = threading.Lock()
        self._last_recorded_ts: float = 0.0
        self._initialized = False

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect_unlocked(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        if not self._initialized:
            conn.executescript(_SCHEMA_SQL)
            self._initialized = True
        return conn

    def record(
        self,
        metrics: MetricsPayload,
        *,
        now_ts: float | None = None,
        force: bool = False,
    ) -> bool:
        """Insert one compact sample row from MetricsPayload and prune entries older than 7 days."""
        if metrics.status != "ok" or metrics.cpu is None or metrics.memory is None:
            return False

        ts = float(now_ts) if now_ts is not None else time.time()
        with self._lock:
            if (
                not force
                and self._min_record_gap_sec > 0.0
                and (ts - self._last_recorded_ts) < self._min_record_gap_sec
            ):
                return False

            hw = metrics.hardware
            cg = metrics.cgroup
            cg_pct = None
            if cg is not None and cg.available:
                cg_pct = (
                    cg.memory_working_percent
                    if cg.memory_working_percent is not None
                    else cg.memory_used_percent
                )

            row = (
                ts,
                metrics.cpu.load_1m,
                metrics.memory.used_percent,
                cg_pct,
                hw.cpu_temp_c if hw else None,
                hw.nvme_temp_c if hw else None,
                hw.swap_used_mib if hw else None,
                hw.psi_cpu.avg10 if (hw and hw.psi_cpu) else None,
                hw.psi_memory.avg10 if (hw and hw.psi_memory) else None,
                hw.psi_io.avg10 if (hw and hw.psi_io) else None,
                hw.nic.rx_kbps if (hw and hw.nic) else None,
                hw.nic.tx_kbps if (hw and hw.nic) else None,
            )
            cutoff = ts - RETENTION_SECONDS
            try:
                with self._connect_unlocked() as conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO metrics_samples (
                            ts, load_1m, host_mem_pct, cgroup_mem_pct,
                            cpu_temp_c, nvme_temp_c, swap_used_mib,
                            psi_cpu, psi_mem, psi_io, net_rx_kbps, net_tx_kbps
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        row,
                    )
                    conn.execute("DELETE FROM metrics_samples WHERE ts < ?", (cutoff,))
                self._last_recorded_ts = ts
                return True
            except sqlite3.Error as exc:
                logger.warning("Failed to persist metrics history sample: %s", exc)
                return False

    def query(
        self,
        window: MetricsHistoryWindow = "1h",
        *,
        now_ts: float | None = None,
    ) -> MetricsHistoryPayload:
        """Query peak-preserving downsampled metrics points (<= 96 buckets) for window."""
        duration = WINDOW_SECONDS[window]
        bucket_sec = max(30, math.ceil(duration / MAX_DOWNSAMPLED_POINTS))
        ref_ts = float(now_ts) if now_ts is not None else time.time()
        start_ts = ref_ts - duration

        with self._lock:
            try:
                with self._connect_unlocked() as conn:
                    count_row = conn.execute(
                        "SELECT COUNT(*), MAX(load_1m), MAX(cpu_temp_c), MAX(host_mem_pct) "
                        "FROM metrics_samples WHERE ts >= ?",
                        (start_ts,),
                    ).fetchone()
                    sample_count = int(count_row[0]) if count_row and count_row[0] else 0
                    peak_load = _round_opt(count_row[1], 2) if count_row else None
                    peak_temp = _round_opt(count_row[2], 1) if count_row else None
                    peak_mem = _round_opt(count_row[3], 1) if count_row else None

                    rows = conn.execute(
                        """
                        SELECT
                            AVG(ts) AS bucket_ts,
                            AVG(load_1m) AS avg_load,
                            MAX(load_1m) AS max_load,
                            AVG(host_mem_pct) AS avg_mem,
                            AVG(cgroup_mem_pct) AS avg_cg,
                            AVG(cpu_temp_c) AS avg_temp,
                            MAX(cpu_temp_c) AS max_temp,
                            AVG(nvme_temp_c) AS avg_nvme,
                            AVG(swap_used_mib) AS avg_swap,
                            MAX(psi_cpu) AS max_psi_cpu,
                            MAX(psi_mem) AS max_psi_mem,
                            MAX(psi_io) AS max_psi_io,
                            AVG(net_rx_kbps) AS avg_rx,
                            AVG(net_tx_kbps) AS avg_tx
                        FROM metrics_samples
                        WHERE ts >= ?
                        GROUP BY CAST(ts / ? AS INTEGER)
                        ORDER BY bucket_ts ASC
                        """,
                        (start_ts, bucket_sec),
                    ).fetchall()
            except sqlite3.Error as exc:
                logger.warning("Failed to query metrics history: %s", exc)
                return MetricsHistoryPayload(
                    window=window,
                    resolution_sec=bucket_sec,
                    sample_count=0,
                    points=[],
                )

        points: list[MetricsHistoryPoint] = []
        for r in rows:
            points.append(
                MetricsHistoryPoint(
                    ts=round(float(r[0]), 1),
                    load_1m=_round_opt(r[1], 2),
                    load_1m_max=_round_opt(r[2], 2),
                    host_mem_pct=_round_opt(r[3], 1),
                    cgroup_mem_pct=_round_opt(r[4], 1),
                    cpu_temp_c=_round_opt(r[5], 1),
                    cpu_temp_max_c=_round_opt(r[6], 1),
                    nvme_temp_c=_round_opt(r[7], 1),
                    swap_used_mib=_round_opt(r[8], 1),
                    psi_cpu=_round_opt(r[9], 2),
                    psi_mem=_round_opt(r[10], 2),
                    psi_io=_round_opt(r[11], 2),
                    net_rx_kbps=_round_opt(r[12], 1),
                    net_tx_kbps=_round_opt(r[13], 1),
                )
            )

        return MetricsHistoryPayload(
            window=window,
            resolution_sec=bucket_sec,
            sample_count=sample_count,
            peak_load_1m=peak_load,
            peak_cpu_temp_c=peak_temp,
            peak_host_mem_pct=peak_mem,
            points=points,
        )
