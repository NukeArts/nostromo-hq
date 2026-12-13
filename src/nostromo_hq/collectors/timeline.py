"""Collector: ManicTime-style crew & system idle timeline, Cloud/Local split, and Net RX/TX."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    SystemSpan,
    SystemSpanState,
    TimelineLane,
    TimelinePayload,
    TimelineSpan,
    TimelineSummary,
)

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


def _read_crew_timeline_jsonl(path: Path) -> list[_RawSpan]:
    """Read stage intervals from append-only crew-timeline.jsonl."""
    if not path.is_file():
        return []
    spans: list[_RawSpan] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                start_dt = _parse_iso_dt(record.get("started_at") or record.get("start"))
                end_dt = _parse_iso_dt(record.get("finished_at") or record.get("end"))
                if start_dt is None or end_dt is None:
                    continue
                start_ts = start_dt.timestamp()
                end_ts = end_dt.timestamp()
                if end_ts <= start_ts:
                    continue
                stage = str(record.get("stage") or "STAGE").strip() or "STAGE"
                role = _infer_role(stage, roles=record.get("roles") or record.get("role"))
                outcome = _normalize_outcome(record.get("outcome"))
                project_raw = record.get("project")
                project = (
                    project_raw.strip()
                    if isinstance(project_raw, str) and project_raw.strip()
                    else None
                )
                spans.append(
                    _RawSpan(
                        crew_id=_normalize_crew_id(record.get("crew_id") or record.get("crew")),
                        ticket_key=_normalize_ticket_key(
                            record.get("ticket_key") or record.get("ticket")
                        ),
                        project=project,
                        stage=stage,
                        role=role,
                        outcome=outcome,
                        start_ts=start_ts,
                        end_ts=end_ts,
                        is_live=False,
                        source_priority=1,
                    )
                )
    except OSError as exc:
        logger.debug("Unable to read crew timeline file %s: %s", path, exc)
    return spans


def _read_crew_state_dir(state_dir: Path, now_ts: float) -> list[_RawSpan]:
    """Read stage_timings, live open stages, and legacy runs from crew-state/*.json."""
    if not state_dir.is_dir():
        return []
    spans: list[_RawSpan] = []
    try:
        entries = sorted(state_dir.glob("*.json"))
    except OSError as exc:
        logger.debug("Unable to scan crew state dir %s: %s", state_dir, exc)
        return []

    for file_path in entries:
        try:
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw_text)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue

        crew_id = _normalize_crew_id(data.get("crew_id"))
        ticket_key = _normalize_ticket_key(data.get("ticket_key") or file_path.stem)
        project_raw = data.get("project")
        project = (
            project_raw.strip() if isinstance(project_raw, str) and project_raw.strip() else None
        )
        run_status = str(data.get("status") or "").strip().lower()
        is_running = run_status == "running"
        current_stage = str(data.get("current_stage") or "").strip()
        active_roles = data.get("active_roles")
        stage_timings = data.get("stage_timings")

        if isinstance(stage_timings, list) and stage_timings:
            has_open_live_stage = False
            total_timings = len(stage_timings)
            for idx, item in enumerate(stage_timings):
                if not isinstance(item, dict):
                    continue
                stage = str(item.get("stage") or current_stage or "STAGE").strip() or "STAGE"
                start_dt = _parse_iso_dt(item.get("started_at"))
                if start_dt is None:
                    continue
                start_ts = start_dt.timestamp()
                end_dt = _parse_iso_dt(item.get("finished_at"))
                is_live_span = False
                if end_dt is None:
                    if is_running:
                        end_ts = max(now_ts, start_ts + 1.0)
                        is_live_span = True
                        has_open_live_stage = True
                    else:
                        fallback_end = _parse_iso_dt(data.get("finished_at")) or _parse_iso_dt(
                            data.get("updated_at")
                        )
                        if fallback_end is None:
                            continue
                        end_ts = fallback_end.timestamp()
                else:
                    end_ts = end_dt.timestamp()

                if end_ts <= start_ts:
                    continue

                is_last = idx == total_timings - 1
                if is_live_span:
                    outcome = "running"
                elif is_last and run_status == "failed":
                    outcome = "failed"
                else:
                    outcome = _normalize_outcome(item.get("outcome"))

                role = _infer_role(
                    stage,
                    roles=item.get("roles") or (active_roles if is_live_span else None),
                )
                spans.append(
                    _RawSpan(
                        crew_id=crew_id,
                        ticket_key=ticket_key,
                        project=project,
                        stage=stage,
                        role=role,
                        outcome=outcome,
                        start_ts=start_ts,
                        end_ts=end_ts,
                        is_live=is_live_span,
                        source_priority=2,
                    )
                )

            if is_running and not has_open_live_stage and current_stage:
                live_start_dt = _parse_iso_dt(data.get("stage_started_at")) or _parse_iso_dt(
                    data.get("started_at")
                )
                if live_start_dt is not None:
                    start_ts = live_start_dt.timestamp()
                    end_ts = max(now_ts, start_ts + 1.0)
                    spans.append(
                        _RawSpan(
                            crew_id=crew_id,
                            ticket_key=ticket_key,
                            project=project,
                            stage=current_stage,
                            role=_infer_role(current_stage, roles=active_roles),
                            outcome="running",
                            start_ts=start_ts,
                            end_ts=end_ts,
                            is_live=True,
                            source_priority=2,
                        )
                    )
        else:
            # Legacy crew-state file with only started_at / finished_at
            start_dt = _parse_iso_dt(data.get("started_at"))
            if start_dt is None:
                continue
            start_ts = start_dt.timestamp()
            end_dt = _parse_iso_dt(data.get("finished_at"))
            is_live_span = False
            if end_dt is None:
                if is_running:
                    end_ts = max(now_ts, start_ts + 1.0)
                    is_live_span = True
                else:
                    updated_dt = _parse_iso_dt(data.get("updated_at"))
                    if updated_dt is None:
                        continue
                    end_ts = updated_dt.timestamp()
            else:
                end_ts = end_dt.timestamp()
            if end_ts <= start_ts:
                continue
            stage_label = current_stage or "RUN"
            role = _infer_role(stage_label, roles=active_roles)
            outcome = "running" if is_live_span else ("failed" if run_status == "failed" else "ok")
            spans.append(
                _RawSpan(
                    crew_id=crew_id,
                    ticket_key=ticket_key,
                    project=project,
                    stage=stage_label,
                    role=role,
                    outcome=outcome,
                    start_ts=start_ts,
                    end_ts=end_ts,
                    is_live=is_live_span,
                    source_priority=3,
                )
            )
    return spans


def _read_runs_jsonl_backfill(
    runs_path: Path,
    existing_spans: list[_RawSpan],
    window_start_ts: float,
    window_end_ts: float,
) -> list[_RawSpan]:
    """Backfill older activity from runs.jsonl when absent from crew-timeline/crew-state."""
    if not runs_path.is_file():
        return []

    parsed_rows: list[tuple[float, str, str | None, str | None, str, str]] = []
    try:
        with runs_path.open("r", encoding="utf-8", errors="replace") as handle:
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
                ts_dt = _parse_iso_dt(rec.get("ts"))
                if ts_dt is None:
                    continue
                ts = ts_dt.timestamp()
                if (
                    ts < window_start_ts - MAX_RUNS_FALLBACK_DURATION_SEC
                    or ts > window_end_ts + MAX_RUNS_FALLBACK_DURATION_SEC
                ):
                    continue
                role = _canonical_role(str(rec.get("role") or "dev"))
                raw_crew = rec.get("crew")
                if not raw_crew and role in {"security-auditor", "design-checkup"}:
                    crew_id = "Standalone"
                else:
                    crew_id = _normalize_crew_id(raw_crew)
                notes = str(rec.get("notes") or "")
                ticket_key = _normalize_ticket_key(rec.get("ticket")) or _extract_ticket_from_text(
                    notes
                )
                project_raw = rec.get("project")
                project = (
                    project_raw.strip()
                    if isinstance(project_raw, str) and project_raw.strip()
                    else None
                )
                outcome = _normalize_outcome(rec.get("status"))
                parsed_rows.append((ts, crew_id, ticket_key, project, role, outcome))
    except OSError as exc:
        logger.debug("Unable to read runs.jsonl backfill %s: %s", runs_path, exc)
        return []

    if not parsed_rows:
        return []

    parsed_rows.sort(key=lambda item: item[0])

    # Index existing coverage per crew to avoid duplicating crew-timeline or crew-state spans
    existing_by_crew: dict[str, list[tuple[float, float, str | None]]] = {}
    for sp in existing_spans:
        existing_by_crew.setdefault(sp.crew_id, []).append((sp.start_ts, sp.end_ts, sp.ticket_key))

    backfill: list[_RawSpan] = []
    last_end_by_crew: dict[str, float] = {}
    for ts, crew_id, ticket_key, project, role, outcome in parsed_rows:
        covered = False
        for ex_s, ex_e, ex_ticket in existing_by_crew.get(crew_id, ()):
            if ex_s - 60.0 <= ts <= ex_e + 60.0:
                covered = True
                break
            if ticket_key and ex_ticket == ticket_key and abs(ts - ex_e) <= 300.0:
                covered = True
                break
        if covered:
            last_end_by_crew[crew_id] = max(last_end_by_crew.get(crew_id, 0.0), ts)
            continue

        prev_end = last_end_by_crew.get(crew_id)
        if prev_end is not None and MIN_RUNS_FALLBACK_DURATION_SEC <= (ts - prev_end) <= (
            MAX_RUNS_FALLBACK_DURATION_SEC
        ):
            start_ts = prev_end
        else:
            start_ts = ts - DEFAULT_RUNS_FALLBACK_DURATION_SEC
            if prev_end is not None and start_ts < prev_end:
                start_ts = max(prev_end, ts - MIN_RUNS_FALLBACK_DURATION_SEC)

        # Ensure backfill doesn't collide into an existing span's interior
        for _ex_s, ex_e, _ in existing_by_crew.get(crew_id, ()):
            if ex_e <= ts and ex_e > start_ts:
                start_ts = ex_e
        if ts - start_ts < 1.0:
            start_ts = ts - MIN_RUNS_FALLBACK_DURATION_SEC

        stage_name = role.upper()
        backfill.append(
            _RawSpan(
                crew_id=crew_id,
                ticket_key=ticket_key,
                project=project,
                stage=stage_name,
                role=role,
                outcome=outcome,
                start_ts=start_ts,
                end_ts=ts,
                is_live=False,
                source_priority=4,
            )
        )
        last_end_by_crew[crew_id] = ts
    return backfill


def _deduplicate_spans(raw_spans: list[_RawSpan]) -> list[_RawSpan]:
    """Merge and deduplicate spans across crew-timeline.jsonl, crew-state, and reruns."""
    # Sort by source priority first (1 = authoritative crew-timeline), then start time
    ordered = sorted(
        raw_spans,
        key=lambda sp: (sp.source_priority, sp.start_ts, -sp.end_ts),
    )

    accepted: list[_RawSpan] = []
    for candidate in ordered:
        duplicate_idx: int | None = None
        for idx, existing in enumerate(accepted):
            if existing.crew_id != candidate.crew_id:
                continue

            same_ticket = (
                existing.ticket_key is not None
                and candidate.ticket_key is not None
                and existing.ticket_key == candidate.ticket_key
            ) or (existing.ticket_key is None and candidate.ticket_key is None)

            # Suppress coarse legacy crew-state run when finer stage spans exist for same ticket
            if (
                candidate.source_priority == 3
                and existing.source_priority in {1, 2}
                and same_ticket
                and existing.start_ts < candidate.end_ts
                and existing.end_ts > candidate.start_ts
            ):
                duplicate_idx = idx
                break

            same_stage = existing.stage.strip().upper() == candidate.stage.strip().upper()
            start_close = abs(existing.start_ts - candidate.start_ts) <= DEDUP_START_TOLERANCE_SEC

            if same_ticket and same_stage and start_close:
                duplicate_idx = idx
                break

        if duplicate_idx is not None:
            existing = accepted[duplicate_idx]
            # If same source priority, keep the richer / longer interval
            if candidate.source_priority == existing.source_priority and (
                candidate.end_ts > existing.end_ts or (not existing.project and candidate.project)
            ):
                accepted[duplicate_idx] = _RawSpan(
                    crew_id=existing.crew_id,
                    ticket_key=existing.ticket_key or candidate.ticket_key,
                    project=existing.project or candidate.project,
                    stage=existing.stage,
                    role=existing.role,
                    outcome=candidate.outcome
                    if candidate.end_ts > existing.end_ts
                    else existing.outcome,
                    start_ts=min(existing.start_ts, candidate.start_ts),
                    end_ts=max(existing.end_ts, candidate.end_ts),
                    is_live=existing.is_live and candidate.is_live,
                    source_priority=existing.source_priority,
                )
            continue

        accepted.append(candidate)

    accepted.sort(key=lambda sp: (_crew_sort_key(sp.crew_id), sp.start_ts, sp.end_ts))
    return accepted


def _parse_transcript_file(path: Path) -> _ParsedTranscript:
    """Parse a single transcript.jsonl file read-only into cloud/local intervals and tokens."""
    steps: list[dict[str, Any]] = []
    ticket_key: str | None = None
    crew_id: str | None = None

    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                steps.append(obj)
    except OSError as exc:
        logger.debug("Unable to read transcript %s: %s", path, exc)
        return _ParsedTranscript(
            ticket_key=None,
            crew_id=None,
            min_ts=None,
            max_ts=None,
            cloud_intervals=(),
            local_intervals=(),
            token_events=(),
        )

    if not steps:
        return _ParsedTranscript(
            ticket_key=None,
            crew_id=None,
            min_ts=None,
            max_ts=None,
            cloud_intervals=(),
            local_intervals=(),
            token_events=(),
        )

    # Extract ticket_key & crew_id from step_index == 0 and/or the first USER_INPUT
    for step in steps:
        step_type = str(step.get("type") or "").strip().upper()
        if step.get("step_index") == 0 or step_type == "USER_INPUT":
            content = step.get("content")
            if isinstance(content, str):
                if ticket_key is None:
                    ticket_key = _extract_ticket_from_text(content)
                if crew_id is None:
                    crew_id = _extract_crew_from_text(content)
            if (step_type == "USER_INPUT" and isinstance(content, str) and content.strip()) or (
                ticket_key is not None and crew_id is not None
            ):
                break

    parsed_step_ts: list[float | None] = []
    for step in steps:
        dt = _parse_iso_dt(step.get("created_at"))
        parsed_step_ts.append(dt.timestamp() if dt is not None else None)

    cloud_raw: list[tuple[float, float]] = []
    local_raw: list[tuple[float, float]] = []
    tokens: list[_TokenEvent] = []
    min_ts: float | None = None
    max_ts: float | None = None

    def _track_bounds(s: float, e: float) -> None:
        nonlocal min_ts, max_ts
        if min_ts is None or s < min_ts:
            min_ts = s
        if max_ts is None or e > max_ts:
            max_ts = e

    step_count = len(steps)
    for idx, step in enumerate(steps):
        step_type = str(step.get("type") or "").strip().upper()
        created_ts = parsed_step_ts[idx]

        # Find next timestamp and step type for bounding unclosed step duration
        next_ts: float | None = None
        next_type: str = ""
        for j in range(idx + 1, step_count):
            j_type = str(steps[j].get("type") or "").strip().upper()
            if parsed_step_ts[j] is not None:
                next_ts = parsed_step_ts[j]
                next_type = j_type
                break
            if j_type in {"USER_INPUT", "SYSTEM_MESSAGE"}:
                break

        if step_type == "PLANNER_RESPONSE":
            if created_ts is not None:
                in_tok = _parse_non_negative_int(step.get("input_tokens"))
                out_tok = _parse_non_negative_int(step.get("output_tokens"))
                cache_tok = _parse_non_negative_int(step.get("cache_read_tokens"))
                if in_tok or out_tok or cache_tok:
                    tokens.append(
                        _TokenEvent(
                            ts=created_ts,
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            cache_read_tokens=cache_tok,
                        )
                    )
                completed_dt = _parse_iso_dt(step.get("completed_at"))
                end_ts: float | None = None
                if completed_dt is not None:
                    end_ts = completed_dt.timestamp()
                elif next_ts is not None and next_type not in {"USER_INPUT", "SYSTEM_MESSAGE"}:
                    end_ts = next_ts

                if end_ts is not None and end_ts > created_ts:
                    cloud_raw.append((created_ts, end_ts))
                    _track_bounds(created_ts, end_ts)
                else:
                    _track_bounds(created_ts, created_ts)
        elif step_type not in {"USER_INPUT", "SYSTEM_MESSAGE", ""}:
            # Tool execution step (GENERIC, etc.) -> Local compute
            content = step.get("content")
            header_slice = content[:256] if isinstance(content, str) else ""
            tool_start_dt = None
            tool_end_dt = _parse_iso_dt(step.get("completed_at"))

            if header_slice:
                m_start = _CREATED_AT_RE.search(header_slice)
                if m_start:
                    tool_start_dt = _parse_iso_dt(m_start.group(1))
                if tool_end_dt is None:
                    m_end = _COMPLETED_AT_RE.search(header_slice)
                    if m_end:
                        tool_end_dt = _parse_iso_dt(m_end.group(1))

            start_ts = tool_start_dt.timestamp() if tool_start_dt is not None else created_ts
            end_ts = tool_end_dt.timestamp() if tool_end_dt is not None else None
            if end_ts is None and start_ts is not None:
                # Find next PLANNER_RESPONSE for parallel tool batch without Completed At
                for j in range(idx + 1, step_count):
                    j_type = str(steps[j].get("type") or "").strip().upper()
                    if j_type in {"USER_INPUT", "SYSTEM_MESSAGE"}:
                        break
                    j_ts = parsed_step_ts[j]
                    if j_ts is None:
                        continue
                    if j_type == "PLANNER_RESPONSE":
                        end_ts = j_ts
                        break

            if start_ts is not None and end_ts is not None and end_ts > start_ts:
                local_raw.append((start_ts, end_ts))
                _track_bounds(start_ts, end_ts)
            elif start_ts is not None:
                _track_bounds(start_ts, start_ts)

    merged_cloud = _merge_intervals(cloud_raw)
    merged_local = _subtract_intervals(_merge_intervals(local_raw), merged_cloud)

    return _ParsedTranscript(
        ticket_key=ticket_key,
        crew_id=crew_id,
        min_ts=min_ts,
        max_ts=max_ts,
        cloud_intervals=tuple(merged_cloud),
        local_intervals=tuple(merged_local),
        token_events=tuple(tokens),
    )


def _get_cached_transcript(path: Path) -> _ParsedTranscript | None:
    """Load and cache a transcript.jsonl keyed by resolved path, mtime_ns, and size."""
    try:
        stat_result = path.stat()
    except OSError:
        return None
    cache_key = path.resolve()
    mtime_ns = stat_result.st_mtime_ns
    size = stat_result.st_size

    with _TRANSCRIPT_CACHE_LOCK:
        cached = _TRANSCRIPT_CACHE.get(cache_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == size:
            return cached[2]

    parsed = _parse_transcript_file(path)

    with _TRANSCRIPT_CACHE_LOCK:
        if len(_TRANSCRIPT_CACHE) >= MAX_TRANSCRIPT_CACHE_ENTRIES:
            # Evict oldest inserted entry to keep memory bounded
            _TRANSCRIPT_CACHE.pop(next(iter(_TRANSCRIPT_CACHE)), None)
        _TRANSCRIPT_CACHE[cache_key] = (mtime_ns, size, parsed)
    return parsed


def _collect_transcripts_in_window(
    transcripts_dir: Path,
    window_start_ts: float,
    window_end_ts: float,
) -> list[_ParsedTranscript]:
    """Scan transcripts_dir for transcript.jsonl files overlapping [window_start, window_end]."""
    if not transcripts_dir.is_dir():
        return []

    results: list[_ParsedTranscript] = []
    try:
        brain_entries = list(transcripts_dir.iterdir())
    except OSError as exc:
        logger.debug("Unable to scan transcripts dir %s: %s", transcripts_dir, exc)
        return []

    for entry in brain_entries:
        if not entry.is_dir():
            continue
        transcript_path = entry / ".system_generated" / "logs" / "transcript.jsonl"
        try:
            st = transcript_path.stat()
        except OSError:
            continue
        # Fast-path skip genuinely ancient files modified before the requested window
        if st.st_mtime < window_start_ts - 60.0:
            continue
        parsed = _get_cached_transcript(transcript_path)
        if parsed is None or parsed.min_ts is None or parsed.max_ts is None:
            continue
        if parsed.max_ts < window_start_ts or parsed.min_ts > window_end_ts:
            continue
        results.append(parsed)
    return results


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


def _compute_system_spans(
    lane_intervals: dict[str, list[tuple[float, float]]],
    total_slots: int,
    window_start_ts: float,
    window_end_ts: float,
    out_tz: Any,
) -> list[SystemSpan]:
    """Compute contiguous sweep-line system spans over [window_start, window_end]."""
    deltas: dict[float, int] = {window_start_ts: 0, window_end_ts: 0}
    for intervals in lane_intervals.values():
        merged = _merge_intervals(intervals)
        for s, e in merged:
            cs = max(s, window_start_ts)
            ce = min(e, window_end_ts)
            if ce <= cs:
                continue
            deltas[cs] = deltas.get(cs, 0) + 1
            deltas[ce] = deltas.get(ce, 0) - 1

    points = sorted(deltas.keys())
    active = 0
    raw_segments: list[tuple[SystemSpanState, int, float, float]] = []
    full_threshold = max(2, total_slots)

    for idx in range(len(points) - 1):
        t0 = points[idx]
        t1 = points[idx + 1]
        active += deltas[t0]
        if t1 <= t0:
            continue
        clamped_active = max(0, active)
        state: SystemSpanState
        if clamped_active == 0:
            state = "idle"
        elif clamped_active >= full_threshold:
            state = "busy_full"
        else:
            state = "busy_partial"

        if raw_segments and raw_segments[-1][0] == state and raw_segments[-1][1] == clamped_active:
            prev_state, prev_cnt, prev_start, _ = raw_segments[-1]
            raw_segments[-1] = (prev_state, prev_cnt, prev_start, t1)
        else:
            raw_segments.append((state, clamped_active, t0, t1))

    return [
        SystemSpan(
            state=state,
            active_crews=cnt,
            start=_format_dt(s, out_tz),
            end=_format_dt(e, out_tz),
            duration_sec=round(e - s, 2),
        )
        for state, cnt, s, e in raw_segments
    ]


def collect_timeline(
    settings: DashboardSettings,
    *,
    hours: int = DEFAULT_TIMELINE_HOURS,
    start: str | None = None,
    end: str | None = None,
    now: datetime | None = None,
    crew_timeline_path: Path | None = None,
    crew_state_dir: Path | None = None,
    runs_jsonl_path: Path | None = None,
    transcripts_dir: Path | None = None,
    proc_net_dev_path: Path | None = None,
    net_counters_path: Path | None = None,
    standalone_runs: list[Any] | None = None,
) -> TimelinePayload:
    """Aggregate ManicTime-style timeline lanes, system busy/idle spans, Cloud/Local, and Net IO."""
    if (
        isinstance(hours, bool)
        or not isinstance(hours, int)
        or not (MIN_TIMELINE_HOURS <= hours <= MAX_TIMELINE_HOURS)
    ):
        raise TimelineQueryError(
            422,
            f"hours must be an integer between {MIN_TIMELINE_HOURS} and {MAX_TIMELINE_HOURS}.",
        )

    now_local = now or datetime.now().astimezone()
    if now_local.tzinfo is None:
        now_local = now_local.replace(tzinfo=UTC)
    out_tz = now_local.tzinfo
    now_utc = now_local.astimezone(UTC)
    now_ts = now_utc.timestamp()

    if start is not None or end is not None:
        parsed_end = _parse_iso_dt(end) if end is not None else now_utc
        if end is not None and parsed_end is None:
            raise TimelineQueryError(422, f"Invalid ISO-8601 end timestamp: {end!r}")
        assert parsed_end is not None

        if start is not None:
            parsed_start = _parse_iso_dt(start)
            if parsed_start is None:
                raise TimelineQueryError(422, f"Invalid ISO-8601 start timestamp: {start!r}")
        else:
            parsed_start = parsed_end - timedelta(hours=hours)

        if parsed_start >= parsed_end:
            raise TimelineQueryError(
                422,
                "Invalid timeline range: start timestamp must be strictly earlier than end.",
            )
        win_start_ts = parsed_start.timestamp()
        win_end_ts = parsed_end.timestamp()
    else:
        win_end_ts = now_ts
        win_start_ts = (now_utc - timedelta(hours=hours)).timestamp()

    resolved_timeline_path = crew_timeline_path or settings.crew_timeline_path
    resolved_state_dir = crew_state_dir or settings.crew_state_dir
    resolved_runs_path = runs_jsonl_path or settings.runs_jsonl_path or settings.telemetry_file
    resolved_transcripts_dir = transcripts_dir or settings.transcripts_dir
    resolved_proc_net_dev = proc_net_dev_path or settings.proc_net_dev_path
    resolved_net_counters = net_counters_path or settings.net_counters_path

    # 1. Ingest stage intervals from all sources (including live standalone runs)
    timeline_spans = _read_crew_timeline_jsonl(resolved_timeline_path)
    state_spans = _read_crew_state_dir(resolved_state_dir, now_ts)
    live_standalone_spans: list[_RawSpan] = []
    for s_run in standalone_runs or []:
        started_dt = _parse_iso_dt(getattr(s_run, "started_at", None))
        start_ts = (
            started_dt.timestamp() if started_dt is not None else max(now_ts - 60.0, win_start_ts)
        )
        end_ts = max(now_ts, start_ts + 1.0)
        agent_type = _canonical_role(str(getattr(s_run, "agent_type", "") or "security-auditor"))
        proj = str(getattr(s_run, "project", "") or "").strip() or None
        stage_lbl = "SECURITY-AUDIT" if agent_type == "security-auditor" else agent_type.upper()
        live_standalone_spans.append(
            _RawSpan(
                crew_id="Standalone",
                ticket_key=None,
                project=proj,
                stage=stage_lbl,
                role=agent_type,
                outcome="running",
                start_ts=start_ts,
                end_ts=end_ts,
                is_live=True,
                source_priority=1,
            )
        )
    primary_spans = _deduplicate_spans(timeline_spans + state_spans + live_standalone_spans)
    backfill_spans = _read_runs_jsonl_backfill(
        resolved_runs_path,
        primary_spans,
        win_start_ts,
        win_end_ts,
    )
    all_raw_spans = _deduplicate_spans(primary_spans + backfill_spans)

    # 2. Parse transcripts overlapping window (mtime_ns cached, read-only)
    transcripts = _collect_transcripts_in_window(
        resolved_transcripts_dir,
        win_start_ts,
        win_end_ts,
    )

    total_cloud_sec = 0.0
    total_local_sec = 0.0
    total_in_tokens = 0
    total_out_tokens = 0
    total_cache_tokens = 0
    for tr in transcripts:
        total_cloud_sec += _overlap_duration(tr.cloud_intervals, win_start_ts, win_end_ts)
        total_local_sec += _overlap_duration(tr.local_intervals, win_start_ts, win_end_ts)
        for ev in tr.token_events:
            if win_start_ts <= ev.ts <= win_end_ts:
                total_in_tokens += ev.input_tokens
                total_out_tokens += ev.output_tokens
                total_cache_tokens += ev.cache_read_tokens

    # 3. Clamp spans to [window_start, window_end] and correlate per-span Cloud/Local
    lane_map: dict[str, list[TimelineSpan]] = {slot: [] for slot in _DEFAULT_CREW_SLOTS}
    lane_intervals: dict[str, list[tuple[float, float]]] = {
        slot: [] for slot in _DEFAULT_CREW_SLOTS
    }

    for sp in all_raw_spans:
        if sp.end_ts <= win_start_ts or sp.start_ts >= win_end_ts:
            continue
        clamped_s = max(sp.start_ts, win_start_ts)
        clamped_e = min(sp.end_ts, win_end_ts)
        if clamped_e <= clamped_s:
            continue

        lane_map.setdefault(sp.crew_id, [])
        lane_intervals.setdefault(sp.crew_id, [])
        lane_intervals[sp.crew_id].append((clamped_s, clamped_e))

        span_cloud = 0.0
        span_local = 0.0
        for tr in transcripts:
            if tr.max_ts is None or tr.min_ts is None:
                continue
            if tr.max_ts < clamped_s or tr.min_ts > clamped_e:
                continue
            if sp.ticket_key and tr.ticket_key and sp.ticket_key != tr.ticket_key:
                continue
            if sp.ticket_key and tr.ticket_key is None:
                continue
            if tr.crew_id and tr.crew_id != sp.crew_id:
                continue
            span_cloud += _overlap_duration(tr.cloud_intervals, clamped_s, clamped_e)
            span_local += _overlap_duration(tr.local_intervals, clamped_s, clamped_e)

        has_compute = (span_cloud + span_local) > 0.0
        lane_map[sp.crew_id].append(
            TimelineSpan(
                crew_id=sp.crew_id,
                ticket_key=sp.ticket_key,
                project=sp.project,
                stage=sp.stage,
                role=sp.role,
                outcome=sp.outcome,
                start=_format_dt(clamped_s, out_tz),
                end=_format_dt(clamped_e, out_tz),
                duration_sec=round(clamped_e - clamped_s, 2),
                is_live=sp.is_live and win_end_ts >= now_ts - 1.0,
                cloud_seconds=round(span_cloud, 1) if has_compute else None,
                local_seconds=round(span_local, 1) if has_compute else None,
            )
        )

    ordered_crew_ids = sorted(lane_map.keys(), key=_crew_sort_key)
    lanes = [TimelineLane(crew_id=crew_id, spans=lane_map[crew_id]) for crew_id in ordered_crew_ids]

    # 4. Sweep-line system spans & utilization
    system_spans = _compute_system_spans(
        lane_intervals=lane_intervals,
        total_slots=len(ordered_crew_ids),
        window_start_ts=win_start_ts,
        window_end_ts=win_end_ts,
        out_tz=out_tz,
    )
    active_seconds = round(
        sum(span.duration_sec for span in system_spans if span.state != "idle"),
        2,
    )
    idle_seconds = round(
        sum(span.duration_sec for span in system_spans if span.state == "idle"),
        2,
    )
    total_window_sec = active_seconds + idle_seconds
    utilization_pct = (
        round((active_seconds / total_window_sec) * 100.0, 1) if total_window_sec > 0.0 else 0.0
    )
    idle_gaps_count = sum(1 for span in system_spans if span.state == "idle")

    compute_total = total_cloud_sec + total_local_sec
    if compute_total > 0.0:
        cloud_pct = round((total_cloud_sec / compute_total) * 100.0, 1)
        local_pct = round(100.0 - cloud_pct, 1)
    else:
        cloud_pct = 0.0
        local_pct = 0.0

    # 5. Network RX/TX transfer
    net_rx_bytes, net_tx_bytes = _update_and_compute_net_transfer(
        proc_net_dev_path=resolved_proc_net_dev,
        net_counters_path=resolved_net_counters,
        now_dt=now_local,
        window_start_ts=win_start_ts,
        window_end_ts=win_end_ts,
    )

    summary = TimelineSummary(
        active_seconds=active_seconds,
        idle_seconds=idle_seconds,
        utilization_pct=utilization_pct,
        idle_gaps_count=idle_gaps_count,
        cloud_seconds=round(total_cloud_sec, 1),
        local_seconds=round(total_local_sec, 1),
        cloud_pct=cloud_pct,
        local_pct=local_pct,
        total_input_tokens=total_in_tokens,
        total_output_tokens=total_out_tokens,
        total_cache_read_tokens=total_cache_tokens,
        net_rx_bytes=net_rx_bytes,
        net_tx_bytes=net_tx_bytes,
    )

    return TimelinePayload(
        status="ok",
        window_start=_format_dt(win_start_ts, out_tz),
        window_end=_format_dt(win_end_ts, out_tz),
        now=_format_dt(now_ts, out_tz),
        summary=summary,
        system_spans=system_spans,
        lanes=lanes,
    )
