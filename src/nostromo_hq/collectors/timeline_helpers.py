"""Timeline dataclasses, time/role/interval helpers, and network counter snapshots."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_TIMELINE_HOURS = 24
MIN_TIMELINE_HOURS = 1
MAX_TIMELINE_HOURS = 168
NET_COUNTER_MIN_INTERVAL_SEC = 30.0
NET_COUNTER_RETENTION_DAYS = 8
MAX_TRANSCRIPT_CACHE_ENTRIES = 4096
DEFAULT_RUNS_FALLBACK_DURATION_SEC = 300.0
MIN_RUNS_FALLBACK_DURATION_SEC = 60.0
MAX_RUNS_FALLBACK_DURATION_SEC = 900.0
DEDUP_START_TOLERANCE_SEC = 5.0

_DEFAULT_CREW_SLOTS: tuple[str, ...] = ("Crew 1", "Crew 2")
_CREW_SLOT_RE = re.compile(r"\bcrew\s+([1-9]\d*)\b", re.IGNORECASE)
_TICKET_KEY_RE = re.compile(r"\b(TKT-\d+)\b", re.IGNORECASE)
_CREATED_AT_RE = re.compile(r"Created At:\s*([^\r\n]+)")
_COMPLETED_AT_RE = re.compile(r"Completed At:\s*([^\r\n]+)")

_TRANSCRIPT_CACHE_LOCK = threading.Lock()
_TRANSCRIPT_CACHE: dict[Path, tuple[int, int, _ParsedTranscript]] = {}
_NET_COUNTERS_LOCK = threading.Lock()


class TimelineQueryError(Exception):
    """Raised when timeline query parameters are invalid or inverted."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class _RawSpan:
    """Normalized internal span prior to clamping and model serialization."""

    crew_id: str
    ticket_key: str | None
    project: str | None
    stage: str
    role: str
    outcome: str
    start_ts: float
    end_ts: float
    is_live: bool
    source_priority: int  # 1=crew-timeline, 2=crew-state stage, 3=legacy crew-state, 4=runs.jsonl


@dataclass(frozen=True)
class _TokenEvent:
    """Single planner token accounting event."""

    ts: float
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int


@dataclass(frozen=True)
class _ParsedTranscript:
    """Cached parsed summary of a single transcript.jsonl file."""

    ticket_key: str | None
    crew_id: str | None
    min_ts: float | None
    max_ts: float | None
    cloud_intervals: tuple[tuple[float, float], ...]
    local_intervals: tuple[tuple[float, float], ...]
    token_events: tuple[_TokenEvent, ...]


@dataclass(frozen=True)
class _NetSnapshot:
    """Single non-loopback network byte counter reading."""

    ts: float
    rx_bytes: int
    tx_bytes: int


def clear_timeline_caches() -> None:
    """Clear in-memory transcript parse caches (useful for deterministic tests)."""
    with _TRANSCRIPT_CACHE_LOCK:
        _TRANSCRIPT_CACHE.clear()


def _parse_iso_dt(value: Any) -> datetime | None:
    """Parse an ISO-8601 string into a UTC-normalized timezone-aware datetime."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _format_dt(ts: float, tz: Any) -> str:
    """Format a UTC epoch timestamp in the target timezone as ISO-8601 seconds."""
    return datetime.fromtimestamp(ts, tz=UTC).astimezone(tz).isoformat(timespec="seconds")


def _parse_non_negative_int(value: Any) -> int:
    """Parse a non-negative integer strictly rejecting booleans."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value >= 0:
        return value
    return 0


def _normalize_crew_id(value: Any) -> str:
    """Normalize crew slot labels like 'crew 1' -> 'Crew 1' (default 'Crew 1')."""
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned:
            match = _CREW_SLOT_RE.search(cleaned)
            if match:
                return f"Crew {int(match.group(1))}"
            return cleaned
    return "Crew 1"


def _crew_sort_key(crew_id: str) -> tuple[int, int, str]:
    """Order Crew 1, Crew 2, Crew 3... naturally before any custom labels."""
    match = _CREW_SLOT_RE.fullmatch(crew_id.strip())
    if match:
        return (0, int(match.group(1)), crew_id)
    return (1, 0, crew_id.lower())


def _normalize_ticket_key(value: Any) -> str | None:
    """Extract and uppercase a TKT-XXXX ticket key if present."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _TICKET_KEY_RE.search(cleaned)
    if match:
        return match.group(1).upper()
    return cleaned


def _extract_ticket_from_text(text: str) -> str | None:
    """Find the first TKT-XXXX token inside arbitrary text."""
    match = _TICKET_KEY_RE.search(text)
    return match.group(1).upper() if match else None


def _extract_crew_from_text(text: str) -> str | None:
    """Find the first 'Crew N' token inside arbitrary text."""
    match = _CREW_SLOT_RE.search(text)
    return f"Crew {int(match.group(1))}" if match else None


def _infer_role(stage: str | None, roles: Any = None, fallback_role: str | None = None) -> str:
    """Resolve canonical role name (boss, ui-designer, dev, qa, ui-grader)."""
    if isinstance(roles, list):
        for item in roles:
            if isinstance(item, str) and item.strip():
                return _canonical_role(item)
    elif isinstance(roles, str) and roles.strip():
        return _canonical_role(roles)

    if fallback_role and fallback_role.strip():
        return _canonical_role(fallback_role)

    stage_upper = (stage or "").strip().upper()
    if stage_upper.startswith("BOSS") or "SHIP" in stage_upper or "PLAN" in stage_upper:
        return "boss"
    if "UI-DESIGNER" in stage_upper or "DESIGN" in stage_upper:
        return "ui-designer"
    if stage_upper.startswith("DEV"):
        return "dev"
    if "QA" in stage_upper:
        return "qa"
    if "UI-GRADER" in stage_upper or "GRADER" in stage_upper:
        return "ui-grader"
    if "REFACTOR" in stage_upper:
        return "refactor-auditor"
    if "SECURITY" in stage_upper:
        return "security-auditor"
    return "dev"


def _canonical_role(raw: str) -> str:
    """Normalize role string variants into canonical tokens."""
    lowered = raw.strip().lower().replace("_", "-")
    if lowered in {"boss", "plan", "ship"}:
        return "boss"
    if lowered in {"ui-designer", "designer", "design"}:
        return "ui-designer"
    if lowered in {"dev", "developer"}:
        return "dev"
    if lowered == "qa":
        return "qa"
    if lowered in {"ui-grader", "grader"}:
        return "ui-grader"
    if lowered in {"security-auditor", "security-audit", "auditor"}:
        return "security-auditor"
    if lowered in {"refactor-auditor", "refactor-audit"}:
        return "refactor-auditor"
    if lowered in {"design-checkup"}:
        return "design-checkup"
    return lowered or "dev"


def _normalize_outcome(raw: Any, *, is_live: bool = False) -> str:
    """Normalize outcome tokens into ok | failed | running."""
    if is_live:
        return "running"
    if not isinstance(raw, str):
        return "ok"
    lowered = raw.strip().lower()
    if lowered in {"fail", "failed", "error", "escalated", "aborted", "crashed"}:
        return "failed"
    if lowered in {"running", "in_progress", "live"}:
        return "running"
    return "ok"


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Return sorted, merged, non-overlapping positive-duration intervals."""
    valid = [(s, e) for s, e in intervals if e > s]
    if not valid:
        return []
    valid.sort(key=lambda item: (item[0], item[1]))
    merged: list[tuple[float, float]] = [valid[0]]
    for start, end in valid[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _subtract_intervals(
    base: list[tuple[float, float]],
    sub: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Subtract sorted non-overlapping `sub` intervals from `base` intervals."""
    if not base or not sub:
        return base
    result: list[tuple[float, float]] = []
    sub_idx = 0
    sub_len = len(sub)
    for b_start, b_end in base:
        cur = b_start
        while sub_idx < sub_len and sub[sub_idx][1] <= cur:
            sub_idx += 1
        j = sub_idx
        while j < sub_len and sub[j][0] < b_end:
            s_start, s_end = sub[j]
            if s_start > cur:
                result.append((cur, min(s_start, b_end)))
            cur = max(cur, s_end)
            if cur >= b_end:
                break
            j += 1
        if cur < b_end:
            result.append((cur, b_end))
    return result


def _overlap_duration(
    intervals: tuple[tuple[float, float], ...] | list[tuple[float, float]],
    win_start: float,
    win_end: float,
) -> float:
    """Compute total duration of intervals clamped to [win_start, win_end]."""
    total = 0.0
    for s, e in intervals:
        if e <= win_start or s >= win_end:
            continue
        clamped_s = max(s, win_start)
        clamped_e = min(e, win_end)
        if clamped_e > clamped_s:
            total += clamped_e - clamped_s
    return total


def _read_proc_net_dev(proc_net_dev_path: Path) -> tuple[int, int] | None:
    """Sum non-loopback RX and TX bytes from /proc/net/dev (excluding lo)."""
    if not proc_net_dev_path.is_file():
        return None
    total_rx = 0
    total_tx = 0
    found_any = False
    try:
        text = proc_net_dev_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("Unable to read %s: %s", proc_net_dev_path, exc)
        return None

    for raw_line in text.splitlines():
        if ":" not in raw_line:
            continue
        iface_part, stats_part = raw_line.split(":", 1)
        iface = iface_part.strip()
        if not iface or iface.lower() == "lo":
            continue
        cols = stats_part.split()
        if len(cols) < 10:
            continue
        try:
            rx_val = int(cols[0])
            tx_val = int(cols[8])
        except ValueError:
            continue
        if rx_val < 0 or tx_val < 0:
            continue
        total_rx += rx_val
        total_tx += tx_val
        found_any = True

    return (total_rx, total_tx) if found_any else None


def _load_net_snapshots(net_counters_path: Path) -> list[_NetSnapshot]:
    """Load valid network counter snapshots from JSONL, skipping malformed lines."""
    if not net_counters_path.is_file():
        return []
    snapshots: list[_NetSnapshot] = []
    try:
        with net_counters_path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                dt = _parse_iso_dt(rec.get("ts"))
                if dt is None:
                    continue
                rx_raw = rec.get("rx_bytes")
                tx_raw = rec.get("tx_bytes")
                if isinstance(rx_raw, bool) or isinstance(tx_raw, bool):
                    continue
                if not isinstance(rx_raw, int) or not isinstance(tx_raw, int):
                    continue
                if rx_raw < 0 or tx_raw < 0:
                    continue
                snapshots.append(_NetSnapshot(ts=dt.timestamp(), rx_bytes=rx_raw, tx_bytes=tx_raw))
    except OSError as exc:
        logger.debug("Unable to read net counters %s: %s", net_counters_path, exc)
    snapshots.sort(key=lambda s: s.ts)
    return snapshots


def _write_net_snapshots_atomic(path: Path, snapshots: list[_NetSnapshot], tz: Any) -> None:
    """Atomically rewrite pruned network counter snapshots to JSONL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".net-counters-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for snap in snapshots:
                payload = {
                    "ts": _format_dt(snap.ts, tz),
                    "rx_bytes": snap.rx_bytes,
                    "tx_bytes": snap.tx_bytes,
                }
                handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
        os.replace(tmp_name, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _update_and_compute_net_transfer(
    proc_net_dev_path: Path,
    net_counters_path: Path,
    now_dt: datetime,
    window_start_ts: float,
    window_end_ts: float,
) -> tuple[int, int]:
    """Persist rate-limited /proc/net/dev snapshots and compute reboot-safe RX/TX deltas."""
    now_ts = now_dt.timestamp()
    out_tz = now_dt.tzinfo or UTC
    cutoff_ts = now_ts - (NET_COUNTER_RETENTION_DAYS * 86400.0)
    current_reading = _read_proc_net_dev(proc_net_dev_path)

    with _NET_COUNTERS_LOCK:
        snapshots = _load_net_snapshots(net_counters_path)
        pruned = [s for s in snapshots if s.ts >= cutoff_ts]
        needs_prune = len(pruned) != len(snapshots)

        should_append = False
        if current_reading is not None and (
            not pruned or (now_ts - pruned[-1].ts) >= NET_COUNTER_MIN_INTERVAL_SEC
        ):
            should_append = True

        if should_append and current_reading is not None:
            new_snap = _NetSnapshot(
                ts=now_ts,
                rx_bytes=current_reading[0],
                tx_bytes=current_reading[1],
            )
            pruned.append(new_snap)
            try:
                if needs_prune:
                    _write_net_snapshots_atomic(net_counters_path, pruned, out_tz)
                else:
                    net_counters_path.parent.mkdir(parents=True, exist_ok=True)
                    with net_counters_path.open("a", encoding="utf-8") as handle:
                        payload = {
                            "ts": _format_dt(new_snap.ts, out_tz),
                            "rx_bytes": new_snap.rx_bytes,
                            "tx_bytes": new_snap.tx_bytes,
                        }
                        handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
            except OSError as exc:
                logger.warning("Unable to persist net counter snapshot: %s", exc)
        elif needs_prune:
            try:
                _write_net_snapshots_atomic(net_counters_path, pruned, out_tz)
            except OSError as exc:
                logger.warning("Unable to prune net counter snapshots: %s", exc)

        # Include live in-memory reading inside the window even between 30s disk persists
        effective = list(pruned)
        if current_reading is not None and (not effective or effective[-1].ts < now_ts):
            effective.append(
                _NetSnapshot(
                    ts=now_ts,
                    rx_bytes=current_reading[0],
                    tx_bytes=current_reading[1],
                )
            )

    in_window = [s for s in effective if window_start_ts <= s.ts <= window_end_ts]
    if len(in_window) < 2:
        return (0, 0)

    total_rx = 0
    total_tx = 0
    for prev, curr in zip(in_window, in_window[1:], strict=False):
        if curr.rx_bytes >= prev.rx_bytes:
            total_rx += curr.rx_bytes - prev.rx_bytes
        else:
            # Counter reset / host reboot mid-window
            total_rx += curr.rx_bytes

        if curr.tx_bytes >= prev.tx_bytes:
            total_tx += curr.tx_bytes - prev.tx_bytes
        else:
            total_tx += curr.tx_bytes

    return (max(0, total_rx), max(0, total_tx))
