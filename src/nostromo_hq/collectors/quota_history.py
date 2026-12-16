"""Live quota samples stored alongside host metrics."""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING

from nostromo_hq.models.usage_quotas import QuotaSnapshot

if TYPE_CHECKING:
    from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
    from nostromo_hq.collectors.usage_quotas_codex import CodexRateLimitSnapshot

QUOTA_SAMPLE_INTERVAL_SEC = 300
QUOTA_RETENTION_SECONDS = 30 * 24 * 3600
QUOTA_COLUMNS = (
    "gemini_5h",
    "gemini_weekly",
    "claude_5h",
    "claude_weekly",
    "codex_5h",
    "codex_weekly",
)
QUOTA_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS quota_samples (
    ts REAL PRIMARY KEY,
    gemini_5h REAL,
    gemini_weekly REAL,
    claude_5h REAL,
    claude_weekly REAL,
    codex_5h REAL,
    codex_weekly REAL
);
"""

_WINDOW_KEYS = {
    "five hour limit remaining": "5h",
    "weekly limit remaining": "weekly",
}


def live_quota_readings(
    agy: QuotaSnapshot,
    codex: CodexRateLimitSnapshot | None,
    now: datetime,
) -> dict[str, float | None]:
    """Extract observed provider readings before applying display-only cache/reset behavior."""
    readings: dict[str, float | None] = {}
    if agy.status == "ok" and not agy.cached:
        for bucket in agy.buckets:
            group = bucket.provider_group.casefold()
            window = _WINDOW_KEYS.get(bucket.window_label.casefold())
            if window and group.startswith(("gemini", "claude")):
                provider = "gemini" if group.startswith("gemini") else "claude"
                readings[f"{provider}_{window}"] = bucket.remaining_pct

    # Codex reports limits in session events. Old events and inferred resets
    # are useful to the current-quota card but are not new observations.
    if codex and 0 <= now.timestamp() - codex.ts <= QUOTA_SAMPLE_INTERVAL_SEC:
        for bucket in codex.buckets:
            window = _WINDOW_KEYS.get(bucket.window_label.casefold())
            if window and (
                bucket.resets_at is None or now < datetime.fromisoformat(bucket.resets_at)
            ):
                readings[f"codex_{window}"] = bucket.remaining_pct
    return readings


def record_live_quota_snapshot(
    history: MetricsHistoryStore,
    agy: QuotaSnapshot,
    codex: CodexRateLimitSnapshot | None,
    now: datetime,
) -> None:
    readings = live_quota_readings(agy, codex, now)
    codex_ts = codex.ts if codex and any(key.startswith("codex_") for key in readings) else None
    history.record_quota_snapshot(readings, now_ts=now.timestamp(), codex_ts=codex_ts)


def _normalize_pct(value: float | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(0.0, min(100.0, float(value))) if math.isfinite(value) else None


def prune_quota_samples(conn: sqlite3.Connection, now_ts: float) -> None:
    conn.execute("DELETE FROM quota_samples WHERE ts < ?", (now_ts - QUOTA_RETENTION_SECONDS,))


def insert_quota_snapshot(
    conn: sqlite3.Connection,
    readings: dict[str, float | None],
    ts: float,
    min_gap_sec: float,
    codex_ts: float | None = None,
) -> bool:
    if not math.isfinite(ts):
        return False
    if codex_ts is not None:
        if not math.isfinite(codex_ts) or codex_ts > ts:
            return False
        return _insert_live_snapshot(conn, readings, ts, min_gap_sec, codex_ts)
    values = tuple(_normalize_pct(readings.get(key)) for key in QUOTA_COLUMNS)
    if all(val is None for val in values):
        return False

    # Check and insert in one statement so refreshes and samplers share the throttle.
    cursor = conn.execute(
        """
        INSERT OR REPLACE INTO quota_samples
            (ts, gemini_5h, gemini_weekly, claude_5h, claude_weekly, codex_5h, codex_weekly)
        SELECT ?, ?, ?, ?, ?, ?, ?
        WHERE ? = 0 OR NOT EXISTS (SELECT 1 FROM quota_samples WHERE ts > ?)
        """,
        (ts, *values, min_gap_sec, ts - min_gap_sec),
    )
    if cursor.rowcount:
        prune_quota_samples(conn, ts)
    return bool(cursor.rowcount)


def _insert_live_snapshot(
    conn: sqlite3.Connection,
    readings: dict[str, float | None],
    collected_ts: float,
    min_gap_sec: float,
    codex_ts: float,
) -> bool:
    """Write a poll's readings at their respective observation times."""
    agy = {key: _normalize_pct(readings.get(key)) for key in QUOTA_COLUMNS[:-2]}
    codex = {key: _normalize_pct(readings.get(key)) for key in QUOTA_COLUMNS[-2:]}
    has_agy = any(value is not None for value in agy.values())
    sample_ts = collected_ts if has_agy else codex_ts

    # Hold the SQLite writer lock across admission and both source writes.
    conn.execute("BEGIN IMMEDIATE")
    if (
        min_gap_sec
        and conn.execute(
            "SELECT 1 FROM quota_samples WHERE ts > ? LIMIT 1", (sample_ts - min_gap_sec,)
        ).fetchone()
    ):
        return False

    observations: dict[float, dict[str, float | None]] = {}
    if has_agy:
        observations[collected_ts] = agy
    if any(value is not None for value in codex.values()):
        observations.setdefault(codex_ts, {}).update(codex)

    written = False
    for ts, values in observations.items():
        existing = conn.execute(
            "SELECT gemini_5h, gemini_weekly, claude_5h, claude_weekly, codex_5h, codex_weekly "
            "FROM quota_samples WHERE ts = ?",
            (ts,),
        ).fetchone()
        if existing:
            previous = dict(zip(QUOTA_COLUMNS, existing, strict=True))
            # A recorded Codex event is immutable even if it is rediscovered.
            if any(previous[key] is not None for key in codex):
                values = {key: val for key, val in values.items() if key not in codex}
            values = previous | {key: val for key, val in values.items() if val is not None}
            if values == previous:
                continue
        written |= insert_quota_snapshot(conn, values, ts, 0)
    return written


def query_quota_buckets(
    conn: sqlite3.Connection, start_ts: float, end_ts: float, bucket_sec: int
) -> dict[int, dict[str, float | None]]:
    """Return the latest observed value per quota and bucket on the host grid."""
    rows = conn.execute(
        """
        SELECT CAST(ts / ? AS INTEGER) * ?, gemini_5h, gemini_weekly,
               claude_5h, claude_weekly, codex_5h, codex_weekly
        FROM quota_samples WHERE ts BETWEEN ? AND ? ORDER BY ts
        """,
        (bucket_sec, bucket_sec, start_ts, end_ts),
    )
    buckets: dict[int, dict[str, float | None]] = {}
    for bucket, *values in rows:
        readings = buckets.setdefault(bucket, dict.fromkeys(QUOTA_COLUMNS))
        readings.update(
            (key, value)
            for key, value in zip(QUOTA_COLUMNS, values, strict=True)
            if value is not None
        )
    return buckets
