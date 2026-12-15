"""Per-model performance scorecard & comparison collector for Health History Report (TKT-0307)."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nostromo_hq.collectors.metrics_history import WINDOW_SECONDS, MetricsHistoryStore
from nostromo_hq.collectors.timeline_helpers import (
    _infer_role,
    _merge_intervals,
    _normalize_outcome,
    _normalize_ticket_key,
    _parse_iso_dt,
)
from nostromo_hq.collectors.usage_quotas import classify_model_pool
from nostromo_hq.collectors.usage_quotas_codex import (
    discover_safe_codex_session_files,
    get_cached_codex_session,
)
from nostromo_hq.collectors.usage_quotas_transcripts import (
    ModelTokenEvent,
    discover_safe_transcript_files,
    get_cached_usage_transcript,
    resolve_transcript_roots,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.metrics import (
    MetricsHistoryWindow,
    ModelBenchmarkEntry,
    ModelBenchmarkPayload,
    ModelBenchmarkProvider,
    ModelBenchmarkRole,
)

logger = logging.getLogger(__name__)

MIN_SAMPLES_FOR_RANKING = 3
_BOUNCE_STAGE_RE = re.compile(r"^DEV-C([2-9]|\d{2,})\b", re.IGNORECASE)
_UI_ROLES = frozenset({"ui-grader", "ui-designer", "ui"})
_MISSING_MODEL_TOKENS = frozenset({"", "unknown", "none", "null", "n/a"})


@dataclass
class _TimelineSpan:
    """Normalized stage span read from crew-timeline.jsonl."""

    index: int
    ticket_key: str | None
    stage: str
    role: str
    outcome: str
    start_ts: float
    end_ts: float
    duration_sec: float
    model: str | None
    provider: ModelBenchmarkProvider | None
    engine: str | None
    fallback_attributed: bool = False
    claimed_events: list[ModelTokenEvent] = field(default_factory=list)


@dataclass(frozen=True)
class _IndexedTokenEvent:
    """Single cached ModelTokenEvent paired with a unique id and ticket key."""

    event_id: int
    ticket_key: str | None
    event: ModelTokenEvent
    model: str
    provider: ModelBenchmarkProvider


def _normalize_model_name(raw: object) -> str | None:
    """Return a clean model name string or None when missing/sentinel."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if cleaned.lower() in _MISSING_MODEL_TOKENS:
        return None
    return cleaned


def _pick_canonical_model_name(names: Sequence[str]) -> str:
    """Choose a deterministic canonical display name from case-equivalent spellings."""
    counts = Counter(names)
    return min(counts, key=lambda name: (-counts[name], name != name.lower(), name))


def _resolve_provider(
    model: str | None,
    engine: str | None = None,
) -> ModelBenchmarkProvider | None:
    """Map model (and optional engine hint) to gemini | openai | claude, or None."""
    if model:
        pool = classify_model_pool(model)
        if pool in ("gemini", "openai", "claude"):
            return pool
    if engine:
        eng = engine.strip().lower()
        if "codex" in eng or "openai" in eng:
            return "openai"
        if "claude" in eng:
            return "claude"
        if "gemini" in eng:
            return "gemini"
    return None


def _matches_role_filter(span_role: str, role_filter: ModelBenchmarkRole) -> bool:
    """Return True if a canonical span role matches the requested benchmark role filter."""
    if role_filter == "all":
        return True
    if role_filter == "ui":
        return span_role in _UI_ROLES
    return span_role == role_filter


def _parse_timeline_record(
    record: dict[str, object], idx: int, window_start_ts: float, window_end_ts: float
) -> _TimelineSpan | None:
    start_dt = _parse_iso_dt(record.get("started_at") or record.get("start"))
    end_dt = _parse_iso_dt(record.get("finished_at") or record.get("end"))
    if start_dt is None or end_dt is None:
        return None
    start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
    if end_ts <= start_ts or end_ts < window_start_ts or start_ts > window_end_ts:
        return None

    raw_dur = record.get("duration_sec")
    valid_dur = (
        isinstance(raw_dur, (int, float))
        and not isinstance(raw_dur, bool)
        and math.isfinite(float(raw_dur))
        and float(raw_dur) > 0
    )
    stage = str(record.get("stage") or "STAGE").strip() or "STAGE"
    eng_raw = record.get("engine")
    engine = eng_raw.strip().lower() if isinstance(eng_raw, str) and eng_raw.strip() else None
    model = _normalize_model_name(record.get("model"))
    return _TimelineSpan(
        index=idx,
        ticket_key=_normalize_ticket_key(record.get("ticket_key") or record.get("ticket")),
        stage=stage,
        role=_infer_role(stage, roles=record.get("roles") or record.get("role")),
        outcome=_normalize_outcome(record.get("outcome")),
        start_ts=start_ts,
        end_ts=end_ts,
        duration_sec=float(raw_dur) if valid_dur else (end_ts - start_ts),
        model=model,
        provider=_resolve_provider(model, engine) if model else None,
        engine=engine,
    )


def _read_window_spans(
    timeline_path: Path, *, window_start_ts: float, window_end_ts: float
) -> list[_TimelineSpan]:
    """Read crew-timeline.jsonl spans overlapping [window_start_ts, window_end_ts]."""
    if not timeline_path.is_file():
        return []
    spans: list[_TimelineSpan] = []
    try:
        with timeline_path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    parsed = _parse_timeline_record(
                        record, len(spans), window_start_ts, window_end_ts
                    )
                    if parsed is not None:
                        spans.append(parsed)
    except OSError as exc:
        logger.debug("Unable to read crew timeline %s: %s", timeline_path, exc)
    return spans


def _collect_indexed_token_events(
    settings: DashboardSettings,
    *,
    start_ts: float,
    end_ts: float,
    brain_dirs: Sequence[Path] | None = None,
) -> dict[str, list[_IndexedTokenEvent]]:
    """Collect cached transcript & Codex ModelTokenEvents grouped by normalized ticket_key."""
    by_ticket: dict[str, list[_IndexedTokenEvent]] = {}
    next_id = 0

    def _ingest(ticket_raw: str | None, events: tuple[ModelTokenEvent, ...]) -> None:
        nonlocal next_id
        tkt = _normalize_ticket_key(ticket_raw)
        if not tkt:
            return
        for ev in events:
            if ev.ts < start_ts or ev.ts > end_ts:
                continue
            model = _normalize_model_name(ev.model)
            provider = _resolve_provider(model) if model else None
            if not model or provider is None:
                continue
            by_ticket.setdefault(tkt, []).append(
                _IndexedTokenEvent(next_id, tkt, ev, model, provider)
            )
            next_id += 1

    roots = resolve_transcript_roots(settings, brain_dirs=brain_dirs)
    for file_path in discover_safe_transcript_files(roots, start_ts):
        parsed = get_cached_usage_transcript(file_path)
        if parsed is None or not parsed.events:
            continue
        if (parsed.max_ts is not None and parsed.max_ts < start_ts) or (
            parsed.min_ts is not None and parsed.min_ts > end_ts
        ):
            continue
        _ingest(parsed.ticket_key, parsed.events)

    for mtime, file_path in discover_safe_codex_session_files(settings.codex_sessions_dir):
        if mtime < start_ts - 60.0:
            break
        parsed_codex = get_cached_codex_session(file_path)
        if parsed_codex is None or not parsed_codex.transcript.events:
            continue
        tr = parsed_codex.transcript
        if (tr.max_ts is not None and tr.max_ts < start_ts) or (
            tr.min_ts is not None and tr.min_ts > end_ts
        ):
            continue
        _ingest(tr.ticket_key, tr.events)

    for bucket in by_ticket.values():
        bucket.sort(key=lambda item: (item.event.ts, item.event_id))
    return by_ticket


def _attribute_spans_and_tokens(
    spans: list[_TimelineSpan],
    events_by_ticket: dict[str, list[_IndexedTokenEvent]],
) -> None:
    """Attach token events and fallback model attribution without double-counting events."""
    ordered = sorted(
        spans,
        key=lambda s: (s.start_ts, s.end_ts, s.stage, s.ticket_key or "", s.index),
    )
    claimed_ids: set[int] = set()

    def _unclaimed_for(span: _TimelineSpan) -> list[_IndexedTokenEvent]:
        if not span.ticket_key:
            return []
        return [
            item
            for item in events_by_ticket.get(span.ticket_key, ())
            if item.event_id not in claimed_ids and span.start_ts <= item.event.ts <= span.end_ts
        ]

    # Pass 1: spans that already carry an explicit model claim matching token events first.
    for span in ordered:
        if not span.model or span.provider is None:
            continue
        candidates = _unclaimed_for(span)
        if not candidates:
            continue
        model_lower = span.model.lower()
        exact = [c for c in candidates if c.model.lower() == model_lower]
        for item in exact or [c for c in candidates if c.provider == span.provider]:
            claimed_ids.add(item.event_id)
            span.claimed_events.append(item.event)

    # Pass 2: historical spans missing model fall back via (ticket_key, started_at..finished_at).
    for span in ordered:
        if span.model and span.provider is not None:
            continue
        candidates = _unclaimed_for(span)
        if not candidates:
            continue
        tallies: dict[tuple[str, ModelBenchmarkProvider], list[int]] = {}
        variants: dict[tuple[str, ModelBenchmarkProvider], list[str]] = {}
        for item in candidates:
            ev = item.event
            key = (item.model.lower(), item.provider)
            bucket = tallies.setdefault(key, [0, 0])
            bucket[0] += ev.input_tokens + ev.cache_read_tokens + ev.output_tokens
            bucket[1] += 1
            variants.setdefault(key, []).append(item.model)
        winner_key = min(tallies, key=lambda k: (-tallies[k][0], -tallies[k][1], k[0], k[1]))
        span.model = _pick_canonical_model_name(variants[winner_key])
        span.provider = winner_key[1]
        span.fallback_attributed = True
        winner_lower = winner_key[0]
        for item in candidates:
            if item.model.lower() == winner_lower and item.provider == span.provider:
                claimed_ids.add(item.event_id)
                span.claimed_events.append(item.event)


def _correlate_host_footprint(
    intervals: list[tuple[float, float]],
    raw_samples: list[tuple[float, float | None, float | None]],
    *,
    cpu_count: int,
) -> tuple[float | None, float | None]:
    """Compute (avg_cpu_pct, peak_temp_c) across merged active intervals without double-counting."""
    if not intervals or not raw_samples:
        return None, None
    merged = _merge_intervals(intervals)
    if not merged:
        return None, None

    cpu_pcts: list[float] = []
    temps: list[float] = []
    iv_idx = 0
    num_iv = len(merged)

    for ts, load_1m, cpu_temp_c in raw_samples:
        while iv_idx < num_iv and merged[iv_idx][1] < ts:
            iv_idx += 1
        if iv_idx >= num_iv:
            break
        if merged[iv_idx][0] <= ts <= merged[iv_idx][1]:
            if load_1m is not None and math.isfinite(load_1m):
                pct = min(100.0, max(0.0, (load_1m / cpu_count) * 100.0))
                cpu_pcts.append(pct)
            if cpu_temp_c is not None and math.isfinite(cpu_temp_c):
                temps.append(cpu_temp_c)

    avg_cpu = round(sum(cpu_pcts) / len(cpu_pcts), 1) if cpu_pcts else None
    peak_temp = round(max(temps), 1) if temps else None
    return avg_cpu, peak_temp


def _score_and_rank_entries(entries: list[ModelBenchmarkEntry]) -> list[ModelBenchmarkEntry]:
    """Compute composite scores, crown at most one top_performer (n >= 3), and sort entries."""
    if not entries:
        return []

    min_dur = min(e.median_duration_sec for e in entries)
    max_dur = max(e.median_duration_sec for e in entries)
    dur_span = max_dur - min_dur

    for entry in entries:
        speed_score = (
            100.0 if dur_span <= 0.0 else 100.0 * (max_dur - entry.median_duration_sec) / dur_span
        )
        fp_basis = (
            entry.first_pass_pct if entry.first_pass_pct is not None else entry.stage_success_pct
        )
        entry.composite_score = round(
            0.45 * fp_basis + 0.35 * entry.stage_success_pct + 0.20 * speed_score,
            2,
        )
        entry.top_performer = False

    eligible = [e for e in entries if not e.low_sample]
    if eligible:
        eligible.sort(
            key=lambda e: (
                -(e.composite_score if e.composite_score is not None else 0.0),
                -(e.first_pass_pct if e.first_pass_pct is not None else e.stage_success_pct),
                -e.stage_success_pct,
                e.median_duration_sec,
                -e.stage_runs,
                e.model.lower(),
                e.model,
            )
        )
        eligible[0].top_performer = True

    entries.sort(
        key=lambda e: (
            not e.top_performer,
            e.low_sample,
            -(e.composite_score if e.composite_score is not None else 0.0),
            -e.stage_runs,
            e.model.lower(),
            e.model,
        )
    )
    return entries


def collect_metrics_model_benchmark(
    settings: DashboardSettings,
    metrics_history: MetricsHistoryStore,
    *,
    window: MetricsHistoryWindow = "24h",
    role: ModelBenchmarkRole = "all",
    now_ts: float | None = None,
    brain_dirs: Sequence[Path] | None = None,
    cpu_count: int | None = None,
) -> ModelBenchmarkPayload:
    """Compute per-model performance scorecard from timeline, token caches, and host metrics."""
    ref_ts = float(now_ts) if now_ts is not None else time.time()
    window_start_ts = ref_ts - float(WINDOW_SECONDS[window])
    empty = ModelBenchmarkPayload(
        window=window, role=role, start_ts=round(window_start_ts, 1), end_ts=round(ref_ts, 1)
    )

    all_spans = _read_window_spans(
        settings.crew_timeline_path, window_start_ts=window_start_ts, window_end_ts=ref_ts
    )
    if not all_spans:
        return empty

    # Identify bounced tickets across all stages in the window (independent of role filter).
    bounced_tickets: set[str] = {
        s.ticket_key for s in all_spans if s.ticket_key and _BOUNCE_STAGE_RE.match(s.stage)
    }
    role_spans = [s for s in all_spans if _matches_role_filter(s.role, role)]
    if not role_spans:
        return empty

    # Attribute tokens across ALL spans in the window so role filters never alter attribution.
    events_by_ticket = _collect_indexed_token_events(
        settings,
        start_ts=min(s.start_ts for s in all_spans),
        end_ts=max(s.end_ts for s in all_spans),
        brain_dirs=brain_dirs,
    )
    _attribute_spans_and_tokens(all_spans, events_by_ticket)

    raw_samples = metrics_history.query_raw_cpu_temp(
        min(s.start_ts for s in role_spans), max(s.end_ts for s in role_spans)
    )
    cores = max(1, int(cpu_count)) if cpu_count is not None else max(1, os.cpu_count() or 6)

    grouped: dict[tuple[str, ModelBenchmarkProvider], list[_TimelineSpan]] = {}
    attributed_count = fallback_count = 0
    for span in role_spans:
        if not span.model or span.provider is None:
            continue
        attributed_count += 1
        fallback_count += int(span.fallback_attributed)
        grouped.setdefault((span.model.lower(), span.provider), []).append(span)

    entries: list[ModelBenchmarkEntry] = []
    for (_model_key, provider), model_spans in grouped.items():
        model_name = _pick_canonical_model_name([s.model for s in model_spans if s.model])
        n = len(model_spans)
        ok_runs = sum(1 for s in model_spans if s.outcome == "ok")
        worked = {s.ticket_key for s in model_spans if s.ticket_key}
        fp_tickets = sum(1 for t in worked if t not in bounced_tickets)
        events = [ev for s in model_spans for ev in s.claimed_events]
        turns = len(events)
        in_tok = sum(ev.input_tokens for ev in events)
        cache_tok = sum(ev.cache_read_tokens for ev in events)
        total_tok = in_tok + cache_tok + sum(ev.output_tokens for ev in events)
        cache_denom = in_tok + cache_tok
        avg_cpu, peak_temp = _correlate_host_footprint(
            [(s.start_ts, s.end_ts) for s in model_spans], raw_samples, cpu_count=cores
        )
        entries.append(
            ModelBenchmarkEntry(
                model=model_name,
                provider=provider,
                stage_runs=n,
                stage_success_pct=round((ok_runs / n) * 100.0, 1),
                first_pass_pct=round((fp_tickets / len(worked)) * 100.0, 1) if worked else None,
                distinct_tickets=len(worked),
                first_pass_tickets=fp_tickets,
                median_duration_sec=round(
                    float(statistics.median(s.duration_sec for s in model_spans)), 1
                ),
                turns=turns,
                total_tokens=total_tok,
                cache_hit_pct=round((cache_tok / cache_denom) * 100.0, 1)
                if cache_denom > 0
                else 0.0,
                avg_tokens_per_turn=round(total_tok / turns, 1) if turns > 0 else 0.0,
                avg_cpu_pct=avg_cpu,
                peak_temp_c=peak_temp,
                low_sample=n < MIN_SAMPLES_FOR_RANKING,
                top_performer=False,
            )
        )

    return ModelBenchmarkPayload(
        window=window,
        role=role,
        start_ts=round(window_start_ts, 1),
        end_ts=round(ref_ts, 1),
        total_stage_runs=len(role_spans),
        attributed_stage_runs=attributed_count,
        fallback_attributed_runs=fallback_count,
        models=_score_and_rank_entries(entries),
    )
