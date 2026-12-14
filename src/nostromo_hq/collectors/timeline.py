"""Collector: ManicTime-style crew & system idle timeline, Cloud/Local split, and Net RX/TX."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.timeline_helpers import (
    _DEFAULT_CREW_SLOTS,
    DEFAULT_TIMELINE_HOURS,
    MAX_TIMELINE_HOURS,
    MIN_TIMELINE_HOURS,
    TimelineQueryError,
    _canonical_role,
    _crew_sort_key,
    _format_dt,
    _merge_intervals,
    _overlap_duration,
    _parse_iso_dt,
    _RawSpan,
    _update_and_compute_net_transfer,
    clear_timeline_caches,
)
from nostromo_hq.collectors.timeline_sources import (
    _collect_transcripts_in_window,
    _deduplicate_spans,
    _read_crew_state_dir,
    _read_crew_timeline_jsonl,
    _read_runs_jsonl_backfill,
)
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

__all__ = [
    "DEFAULT_TIMELINE_HOURS",
    "MAX_TIMELINE_HOURS",
    "MIN_TIMELINE_HOURS",
    "TimelineQueryError",
    "TimelineSources",
    "clear_timeline_caches",
    "collect_timeline",
]


@dataclass(frozen=True, slots=True)
class TimelineSources:
    """Resolved or overridden filesystem inputs for ``collect_timeline``."""

    crew_timeline_path: Path | None = None
    crew_state_dir: Path | None = None
    runs_jsonl_path: Path | None = None
    transcripts_dir: Path | None = None
    proc_net_dev_path: Path | None = None
    net_counters_path: Path | None = None


@dataclass(frozen=True, slots=True)
class _ResolvedTimelineSources:
    crew_timeline_path: Path
    crew_state_dir: Path
    runs_jsonl_path: Path
    transcripts_dir: Path
    proc_net_dev_path: Path
    net_counters_path: Path


@dataclass(frozen=True, slots=True)
class _TimelineWindow:
    now_local: datetime
    out_tz: tzinfo
    now_ts: float
    win_start_ts: float
    win_end_ts: float


@dataclass(frozen=True, slots=True)
class _TranscriptTotals:
    cloud_sec: float
    local_sec: float
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int


def _resolve_timeline_sources(
    settings: DashboardSettings,
    *,
    sources: TimelineSources | None,
    crew_timeline_path: Path | None,
    crew_state_dir: Path | None,
    runs_jsonl_path: Path | None,
    transcripts_dir: Path | None,
    proc_net_dev_path: Path | None,
    net_counters_path: Path | None,
) -> _ResolvedTimelineSources:
    base = sources or TimelineSources()
    return _ResolvedTimelineSources(
        crew_timeline_path=(
            crew_timeline_path or base.crew_timeline_path or settings.crew_timeline_path
        ),
        crew_state_dir=crew_state_dir or base.crew_state_dir or settings.crew_state_dir,
        runs_jsonl_path=(
            runs_jsonl_path
            or base.runs_jsonl_path
            or settings.runs_jsonl_path
            or settings.telemetry_file
        ),
        transcripts_dir=transcripts_dir or base.transcripts_dir or settings.transcripts_dir,
        proc_net_dev_path=proc_net_dev_path or base.proc_net_dev_path or settings.proc_net_dev_path,
        net_counters_path=net_counters_path or base.net_counters_path or settings.net_counters_path,
    )


def _resolve_timeline_window(
    *,
    hours: int,
    start: str | None,
    end: str | None,
    now: datetime | None,
) -> _TimelineWindow:
    """Validate hours/start/end inputs and resolve the UTC-aligned query window."""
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

    if start is None and end is None:
        return _TimelineWindow(
            now_local=now_local,
            out_tz=out_tz,
            now_ts=now_ts,
            win_start_ts=(now_utc - timedelta(hours=hours)).timestamp(),
            win_end_ts=now_ts,
        )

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
    return _TimelineWindow(
        now_local=now_local,
        out_tz=out_tz,
        now_ts=now_ts,
        win_start_ts=parsed_start.timestamp(),
        win_end_ts=parsed_end.timestamp(),
    )


def _build_live_standalone_spans(
    standalone_runs: list[Any] | None,
    *,
    now_ts: float,
    win_start_ts: float,
) -> list[_RawSpan]:
    """Convert active standalone audit/chain runs into timeline raw spans."""
    spans: list[_RawSpan] = []
    for s_run in standalone_runs or []:
        started_dt = _parse_iso_dt(getattr(s_run, "started_at", None))
        start_ts = (
            started_dt.timestamp() if started_dt is not None else max(now_ts - 60.0, win_start_ts)
        )
        end_ts = max(now_ts, start_ts + 1.0)
        agent_type = _canonical_role(str(getattr(s_run, "agent_type", "") or "security-auditor"))
        proj = str(getattr(s_run, "project", "") or "").strip() or None
        if agent_type == "security-auditor":
            stage_lbl = "SECURITY-AUDIT"
        elif agent_type == "refactor-auditor":
            stage_lbl = "REFACTOR-AUDIT"
        else:
            stage_lbl = agent_type.upper()
        spans.append(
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
    return spans


def _summarize_transcript_totals(
    transcripts: list[Any],
    *,
    win_start_ts: float,
    win_end_ts: float,
) -> _TranscriptTotals:
    """Aggregate window-clamped Cloud/Local seconds and token counts across transcripts."""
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
    return _TranscriptTotals(
        cloud_sec=total_cloud_sec,
        local_sec=total_local_sec,
        input_tokens=total_in_tokens,
        output_tokens=total_out_tokens,
        cache_read_tokens=total_cache_tokens,
    )


def _correlate_span_compute(
    span: _RawSpan,
    transcripts: list[Any],
    *,
    clamped_s: float,
    clamped_e: float,
) -> tuple[float, float]:
    span_cloud = 0.0
    span_local = 0.0
    for tr in transcripts:
        if tr.max_ts is None or tr.min_ts is None:
            continue
        if tr.max_ts < clamped_s or tr.min_ts > clamped_e:
            continue
        if span.ticket_key and tr.ticket_key and span.ticket_key != tr.ticket_key:
            continue
        if span.ticket_key and tr.ticket_key is None:
            continue
        if tr.crew_id and tr.crew_id != span.crew_id:
            continue
        span_cloud += _overlap_duration(tr.cloud_intervals, clamped_s, clamped_e)
        span_local += _overlap_duration(tr.local_intervals, clamped_s, clamped_e)
    return span_cloud, span_local


def _correlate_spans_with_transcripts(
    all_raw_spans: list[_RawSpan],
    transcripts: list[Any],
    *,
    window: _TimelineWindow,
) -> tuple[dict[str, list[TimelineSpan]], dict[str, list[tuple[float, float]]]]:
    """Clamp raw spans to the window and attach per-span Cloud/Local compute attribution."""
    lane_map: dict[str, list[TimelineSpan]] = {slot: [] for slot in _DEFAULT_CREW_SLOTS}
    lane_intervals: dict[str, list[tuple[float, float]]] = {
        slot: [] for slot in _DEFAULT_CREW_SLOTS
    }
    is_live_window = window.win_end_ts >= window.now_ts - 1.0

    for sp in all_raw_spans:
        if sp.end_ts <= window.win_start_ts or sp.start_ts >= window.win_end_ts:
            continue
        clamped_s = max(sp.start_ts, window.win_start_ts)
        clamped_e = min(sp.end_ts, window.win_end_ts)
        if clamped_e <= clamped_s:
            continue

        lane_map.setdefault(sp.crew_id, [])
        lane_intervals.setdefault(sp.crew_id, [])
        lane_intervals[sp.crew_id].append((clamped_s, clamped_e))

        span_cloud, span_local = _correlate_span_compute(
            sp,
            transcripts,
            clamped_s=clamped_s,
            clamped_e=clamped_e,
        )
        has_compute = (span_cloud + span_local) > 0.0
        lane_map[sp.crew_id].append(
            TimelineSpan(
                crew_id=sp.crew_id,
                ticket_key=sp.ticket_key,
                project=sp.project,
                stage=sp.stage,
                role=sp.role,
                outcome=sp.outcome,
                start=_format_dt(clamped_s, window.out_tz),
                end=_format_dt(clamped_e, window.out_tz),
                duration_sec=round(clamped_e - clamped_s, 2),
                is_live=sp.is_live and is_live_window,
                cloud_seconds=round(span_cloud, 1) if has_compute else None,
                local_seconds=round(span_local, 1) if has_compute else None,
            )
        )
    return lane_map, lane_intervals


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
        if clamped_active == 0:
            state: SystemSpanState = "idle"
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


def _build_timeline_summary(
    system_spans: list[SystemSpan],
    totals: _TranscriptTotals,
    *,
    net_rx_bytes: int | None,
    net_tx_bytes: int | None,
) -> TimelineSummary:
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

    compute_total = totals.cloud_sec + totals.local_sec
    if compute_total > 0.0:
        cloud_pct = round((totals.cloud_sec / compute_total) * 100.0, 1)
        local_pct = round(100.0 - cloud_pct, 1)
    else:
        cloud_pct = 0.0
        local_pct = 0.0

    return TimelineSummary(
        active_seconds=active_seconds,
        idle_seconds=idle_seconds,
        utilization_pct=utilization_pct,
        idle_gaps_count=idle_gaps_count,
        cloud_seconds=round(totals.cloud_sec, 1),
        local_seconds=round(totals.local_sec, 1),
        cloud_pct=cloud_pct,
        local_pct=local_pct,
        total_input_tokens=totals.input_tokens,
        total_output_tokens=totals.output_tokens,
        total_cache_read_tokens=totals.cache_read_tokens,
        net_rx_bytes=net_rx_bytes,
        net_tx_bytes=net_tx_bytes,
    )


def collect_timeline(
    settings: DashboardSettings,
    *,
    hours: int = DEFAULT_TIMELINE_HOURS,
    start: str | None = None,
    end: str | None = None,
    now: datetime | None = None,
    sources: TimelineSources | None = None,
    crew_timeline_path: Path | None = None,
    crew_state_dir: Path | None = None,
    runs_jsonl_path: Path | None = None,
    transcripts_dir: Path | None = None,
    proc_net_dev_path: Path | None = None,
    net_counters_path: Path | None = None,
    standalone_runs: list[Any] | None = None,
) -> TimelinePayload:
    """Aggregate ManicTime-style timeline lanes, system busy/idle spans, Cloud/Local, and Net IO."""
    window = _resolve_timeline_window(hours=hours, start=start, end=end, now=now)
    resolved = _resolve_timeline_sources(
        settings,
        sources=sources,
        crew_timeline_path=crew_timeline_path,
        crew_state_dir=crew_state_dir,
        runs_jsonl_path=runs_jsonl_path,
        transcripts_dir=transcripts_dir,
        proc_net_dev_path=proc_net_dev_path,
        net_counters_path=net_counters_path,
    )

    timeline_spans = _read_crew_timeline_jsonl(resolved.crew_timeline_path)
    state_spans = _read_crew_state_dir(resolved.crew_state_dir, window.now_ts)
    live_standalone = _build_live_standalone_spans(
        standalone_runs,
        now_ts=window.now_ts,
        win_start_ts=window.win_start_ts,
    )
    primary_spans = _deduplicate_spans(timeline_spans + state_spans + live_standalone)
    backfill_spans = _read_runs_jsonl_backfill(
        resolved.runs_jsonl_path,
        primary_spans,
        window.win_start_ts,
        window.win_end_ts,
    )
    all_raw_spans = _deduplicate_spans(primary_spans + backfill_spans)

    transcripts = _collect_transcripts_in_window(
        resolved.transcripts_dir,
        window.win_start_ts,
        window.win_end_ts,
    )
    totals = _summarize_transcript_totals(
        transcripts,
        win_start_ts=window.win_start_ts,
        win_end_ts=window.win_end_ts,
    )
    lane_map, lane_intervals = _correlate_spans_with_transcripts(
        all_raw_spans,
        transcripts,
        window=window,
    )
    ordered_crew_ids = sorted(lane_map.keys(), key=_crew_sort_key)
    lanes = [TimelineLane(crew_id=crew_id, spans=lane_map[crew_id]) for crew_id in ordered_crew_ids]

    system_spans = _compute_system_spans(
        lane_intervals=lane_intervals,
        total_slots=len(ordered_crew_ids),
        window_start_ts=window.win_start_ts,
        window_end_ts=window.win_end_ts,
        out_tz=window.out_tz,
    )
    net_rx_bytes, net_tx_bytes = _update_and_compute_net_transfer(
        proc_net_dev_path=resolved.proc_net_dev_path,
        net_counters_path=resolved.net_counters_path,
        now_dt=window.now_local,
        window_start_ts=window.win_start_ts,
        window_end_ts=window.win_end_ts,
    )
    summary = _build_timeline_summary(
        system_spans,
        totals,
        net_rx_bytes=net_rx_bytes,
        net_tx_bytes=net_tx_bytes,
    )

    return TimelinePayload(
        status="ok",
        window_start=_format_dt(window.win_start_ts, window.out_tz),
        window_end=_format_dt(window.win_end_ts, window.out_tz),
        now=_format_dt(window.now_ts, window.out_tz),
        summary=summary,
        system_spans=system_spans,
        lanes=lanes,
    )
