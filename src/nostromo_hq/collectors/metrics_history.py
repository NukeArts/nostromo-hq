"""Persistent 7-day SQLite health metrics history store & peak-preserving downsampler (TKT-0057)."""

from __future__ import annotations

import csv
import io
import logging
import math
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors import quota_history
from nostromo_hq.models import (
    MetricsHistoryPayload,
    MetricsHistoryPoint,
    MetricsHistoryReport,
    MetricsHistoryWindow,
    MetricsPayload,
    MetricsReportBucket,
    MetricsStatSummary,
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

    def __init__(
        self,
        db_path: Path,
        *,
        min_record_gap_sec: float = 0.0,
        min_quota_record_gap_sec: float = 240.0,
    ) -> None:
        self._db_path = db_path.expanduser()
        self._min_record_gap_sec = max(0.0, min_record_gap_sec)
        self._min_quota_record_gap_sec = max(0.0, min_quota_record_gap_sec)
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
            conn.executescript(_SCHEMA_SQL + quota_history.QUOTA_SCHEMA_SQL)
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
                    quota_history.prune_quota_samples(conn, ts)
                self._last_recorded_ts = ts
                return True
            except sqlite3.Error as exc:
                logger.warning("Failed to persist metrics history sample: %s", exc)
                return False

    def record_quota_snapshot(
        self,
        readings: dict[str, float | None],
        *,
        now_ts: float | None = None,
        force: bool = False,
        codex_ts: float | None = None,
    ) -> bool:
        """Store observed remaining percentages under the shared quota throttle."""
        if not readings:
            return False
        ts = time.time() if now_ts is None else float(now_ts)
        gap = 0.0 if force else self._min_quota_record_gap_sec
        try:
            with self._lock, closing(self._connect_unlocked()) as conn, conn:
                return quota_history.insert_quota_snapshot(conn, readings, ts, gap, codex_ts)
        except (OSError, sqlite3.Error) as exc:
            logger.warning("Failed to persist quota history sample: %s", exc)
            return False

    def query_quota_buckets(
        self,
        start_ts: float,
        end_ts: float,
        bucket_sec: int,
    ) -> dict[int, dict[str, float | None]]:
        try:
            with self._lock, closing(self._connect_unlocked()) as conn:
                return quota_history.query_quota_buckets(conn, start_ts, end_ts, bucket_sec)
        except (OSError, sqlite3.Error) as exc:
            logger.warning("Failed to query quota history: %s", exc)
            return {}

    @staticmethod
    def _compute_query_bucket_sec(
        count_row: tuple[Any, ...] | None, default_bucket_sec: int
    ) -> int:
        if (
            not count_row
            or int(count_row[0] or 0) <= 1
            or count_row[4] is None
            or count_row[5] is None
        ):
            return default_bucket_sec
        actual_span = max(0.0, float(count_row[5]) - float(count_row[4]))
        if actual_span <= 0:
            return default_bucket_sec
        span_buckets = max(1, MAX_DOWNSAMPLED_POINTS - 2)
        return min(default_bucket_sec, max(30, math.ceil(actual_span / span_buckets)))

    @staticmethod
    def _downsample_history_rows(rows: list[tuple[Any, ...]]) -> list[MetricsHistoryPoint]:
        return [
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
                bucket_start_ts=int(r[14]),
            )
            for r in rows
        ]

    @staticmethod
    def _fmt_ts_iso(val: float | None) -> str | None:
        if val is None:
            return None
        return datetime.fromtimestamp(float(val)).astimezone().isoformat(timespec="seconds")

    @staticmethod
    def _fmt_bucket_label(val: float, window: MetricsHistoryWindow) -> str:
        dt = datetime.fromtimestamp(float(val)).astimezone()
        if window in {"15m", "1h", "6h"}:
            return dt.strftime("%H:%M")
        if window == "24h":
            return dt.strftime("%d.%m %H:00")
        return dt.strftime("%d.%m %H:%M")

    @classmethod
    def _build_report_summary_stats(
        cls,
        agg: tuple[Any, ...],
        bucket_rows: list[tuple[Any, ...]],
        *,
        window: MetricsHistoryWindow,
        generated_iso: str,
    ) -> MetricsHistoryReport:
        buckets = [
            MetricsReportBucket(
                period_start=cls._fmt_ts_iso(r[0]) or "",
                period_label=cls._fmt_bucket_label(float(r[0]), window),
                sample_count=int(r[1] or 0),
                load_1m_avg=_round_opt(r[2], 2),
                load_1m_max=_round_opt(r[3], 2),
                host_mem_avg=_round_opt(r[4], 1),
                host_mem_max=_round_opt(r[5], 1),
                cpu_temp_avg=_round_opt(r[6], 1),
                cpu_temp_max=_round_opt(r[7], 1),
                nvme_temp_max=_round_opt(r[8], 1),
                psi_cpu_max=_round_opt(r[9], 1),
                net_rx_avg=_round_opt(r[10], 1),
                net_tx_avg=_round_opt(r[11], 1),
            )
            for r in bucket_rows
        ]
        return MetricsHistoryReport(
            window=window,
            generated_at=generated_iso,
            sample_count=int(agg[0]),
            first_sample_at=cls._fmt_ts_iso(agg[1]),
            last_sample_at=cls._fmt_ts_iso(agg[2]),
            load_1m=MetricsStatSummary(
                avg=_round_opt(agg[3], 2),
                min=_round_opt(agg[4], 2),
                max=_round_opt(agg[5], 2),
            ),
            host_mem_pct=MetricsStatSummary(
                avg=_round_opt(agg[6], 1),
                min=_round_opt(agg[7], 1),
                max=_round_opt(agg[8], 1),
            ),
            cgroup_mem_pct=MetricsStatSummary(
                avg=_round_opt(agg[9], 1),
                min=_round_opt(agg[10], 1),
                max=_round_opt(agg[11], 1),
            ),
            cpu_temp_c=MetricsStatSummary(
                avg=_round_opt(agg[12], 1),
                min=_round_opt(agg[13], 1),
                max=_round_opt(agg[14], 1),
            ),
            nvme_temp_c=MetricsStatSummary(
                avg=_round_opt(agg[15], 1),
                min=_round_opt(agg[16], 1),
                max=_round_opt(agg[17], 1),
            ),
            swap_used_mib=MetricsStatSummary(
                avg=_round_opt(agg[18], 1),
                min=_round_opt(agg[19], 1),
                max=_round_opt(agg[20], 1),
            ),
            psi_cpu_max=_round_opt(agg[21], 1),
            psi_mem_max=_round_opt(agg[22], 1),
            psi_io_max=_round_opt(agg[23], 1),
            hot_samples_count=int(agg[24] or 0),
            buckets=buckets,
        )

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
                        "SELECT COUNT(*), MAX(load_1m), MAX(cpu_temp_c), MAX(host_mem_pct), "
                        "MIN(ts), MAX(ts) FROM metrics_samples WHERE ts >= ?",
                        (start_ts,),
                    ).fetchone()
                    sample_count = int(count_row[0]) if count_row and count_row[0] else 0
                    peak_load = _round_opt(count_row[1], 2) if count_row else None
                    peak_temp = _round_opt(count_row[2], 1) if count_row else None
                    peak_mem = _round_opt(count_row[3], 1) if count_row else None
                    bucket_sec = self._compute_query_bucket_sec(count_row, bucket_sec)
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
                            AVG(net_tx_kbps) AS avg_tx,
                            CAST(ts / ? AS INTEGER) * ? AS bucket_start_ts
                        FROM metrics_samples
                        WHERE ts >= ?
                        GROUP BY bucket_start_ts
                        ORDER BY bucket_ts ASC
                        """,
                        (bucket_sec, bucket_sec, start_ts),
                    ).fetchall()
            except sqlite3.Error as exc:
                logger.warning("Failed to query metrics history: %s", exc)
                return MetricsHistoryPayload(
                    window=window,
                    resolution_sec=bucket_sec,
                    sample_count=0,
                    points=[],
                )

        return MetricsHistoryPayload(
            window=window,
            resolution_sec=bucket_sec,
            sample_count=sample_count,
            peak_load_1m=peak_load,
            peak_cpu_temp_c=peak_temp,
            peak_host_mem_pct=peak_mem,
            points=self._downsample_history_rows(rows),
        )

    def generate_report(
        self,
        window: MetricsHistoryWindow = "24h",
        *,
        now_ts: float | None = None,
    ) -> MetricsHistoryReport:
        """Build a structured historical health report (summary stats + period rollup)."""
        duration = WINDOW_SECONDS[window]
        ref_ts = float(now_ts) if now_ts is not None else time.time()
        start_ts = ref_ts - duration
        generated_iso = datetime.fromtimestamp(ref_ts).astimezone().isoformat(timespec="seconds")

        report_bucket_sec_map: dict[MetricsHistoryWindow, int] = {
            "15m": 60,
            "1h": 300,
            "6h": 1800,
            "24h": 3600,
            "7d": 6 * 3600,
        }
        bucket_sec = report_bucket_sec_map[window]

        with self._lock:
            try:
                with self._connect_unlocked() as conn:
                    agg = conn.execute(
                        """
                        SELECT
                            COUNT(*),
                            MIN(ts), MAX(ts),
                            AVG(load_1m), MIN(load_1m), MAX(load_1m),
                            AVG(host_mem_pct), MIN(host_mem_pct), MAX(host_mem_pct),
                            AVG(cgroup_mem_pct), MIN(cgroup_mem_pct), MAX(cgroup_mem_pct),
                            AVG(cpu_temp_c), MIN(cpu_temp_c), MAX(cpu_temp_c),
                            AVG(nvme_temp_c), MIN(nvme_temp_c), MAX(nvme_temp_c),
                            AVG(swap_used_mib), MIN(swap_used_mib), MAX(swap_used_mib),
                            MAX(psi_cpu), MAX(psi_mem), MAX(psi_io),
                            SUM(CASE WHEN cpu_temp_c >= 75.0 THEN 1 ELSE 0 END)
                        FROM metrics_samples
                        WHERE ts >= ?
                        """,
                        (start_ts,),
                    ).fetchone()

                    bucket_rows = conn.execute(
                        """
                        SELECT
                            CAST(ts / ? AS INTEGER) * ? AS bucket_start,
                            COUNT(*) AS cnt,
                            AVG(load_1m), MAX(load_1m),
                            AVG(host_mem_pct), MAX(host_mem_pct),
                            AVG(cpu_temp_c), MAX(cpu_temp_c),
                            MAX(nvme_temp_c),
                            MAX(psi_cpu),
                            AVG(net_rx_kbps), AVG(net_tx_kbps)
                        FROM metrics_samples
                        WHERE ts >= ?
                        GROUP BY CAST(ts / ? AS INTEGER)
                        ORDER BY bucket_start DESC
                        LIMIT 48
                        """,
                        (bucket_sec, bucket_sec, start_ts, bucket_sec),
                    ).fetchall()
            except sqlite3.Error as exc:
                logger.warning("Failed to build metrics history report: %s", exc)
                return MetricsHistoryReport(window=window, generated_at=generated_iso)

        if not agg or not agg[0]:
            return MetricsHistoryReport(window=window, generated_at=generated_iso)
        return self._build_report_summary_stats(
            agg, bucket_rows, window=window, generated_iso=generated_iso
        )

    def export_csv(
        self,
        window: MetricsHistoryWindow = "24h",
        *,
        now_ts: float | None = None,
    ) -> str:
        """Export raw samples for the selected window as RFC-4180 CSV."""
        duration = WINDOW_SECONDS[window]
        ref_ts = float(now_ts) if now_ts is not None else time.time()
        start_ts = ref_ts - duration

        with self._lock:
            try:
                with self._connect_unlocked() as conn:
                    rows = conn.execute(
                        """
                        SELECT
                            ts, load_1m, host_mem_pct, cgroup_mem_pct,
                            cpu_temp_c, nvme_temp_c, swap_used_mib,
                            psi_cpu, psi_mem, psi_io, net_rx_kbps, net_tx_kbps
                        FROM metrics_samples
                        WHERE ts >= ?
                        ORDER BY ts ASC
                        """,
                        (start_ts,),
                    ).fetchall()
            except sqlite3.Error:
                rows = []

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "timestamp",
                "load_1m",
                "host_mem_pct",
                "cgroup_mem_pct",
                "cpu_temp_c",
                "nvme_temp_c",
                "swap_used_mib",
                "cpu_wait_pct",
                "mem_wait_pct",
                "disk_wait_pct",
                "net_rx_kbps",
                "net_tx_kbps",
            ]
        )
        for r in rows:
            iso = datetime.fromtimestamp(float(r[0])).astimezone().isoformat(timespec="seconds")
            writer.writerow([iso, *r[1:]])
        return buf.getvalue()

    def query_raw_cpu_temp(
        self,
        start_ts: float,
        end_ts: float,
    ) -> list[tuple[float, float | None, float | None]]:
        """Return raw (ts, load_1m, cpu_temp_c) samples within [start_ts, end_ts] ordered by ts."""
        if end_ts < start_ts:
            return []
        with self._lock:
            try:
                with self._connect_unlocked() as conn:
                    rows = conn.execute(
                        """
                        SELECT ts, load_1m, cpu_temp_c
                        FROM metrics_samples
                        WHERE ts >= ? AND ts <= ?
                        ORDER BY ts ASC
                        """,
                        (float(start_ts), float(end_ts)),
                    ).fetchall()
            except sqlite3.Error as exc:
                logger.warning("Failed to query raw cpu/temp samples: %s", exc)
                return []
        return [
            (
                float(r[0]),
                float(r[1]) if r[1] is not None else None,
                float(r[2]) if r[2] is not None else None,
            )
            for r in rows
        ]
