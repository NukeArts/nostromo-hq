"""Correlate stat-cached Cloud LLM token/turn events onto MetricsHistoryStore buckets (TKT-0306)."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.metrics_history import WINDOW_SECONDS, MetricsHistoryStore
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
    LlmCorrelationBucket,
    LlmCorrelationModelSummary,
    LlmCorrelationPayload,
    LlmModelBucketStats,
    LlmProviderBucketStats,
    LlmProviderKey,
    MetricsHistoryPayload,
    MetricsHistoryWindow,
)

logger = logging.getLogger(__name__)

TOP_MODELS_LIMIT = 5
OTHER_MODEL_LABEL = "Other"
PRIMARY_PROVIDERS: tuple[LlmProviderKey, ...] = ("gemini", "claude", "openai")


def _compute_normalized_shares(values: list[int]) -> list[float]:
    """Compute 1-decimal percentage shares summing to 100.0 via largest-remainder rounding."""
    total = sum(v for v in values if v > 0)
    if total <= 0 or not values:
        return [0.0 for _ in values]

    exact_tenths = [(max(0, v) / total) * 1000.0 for v in values]
    floors = [int(x) for x in exact_tenths]
    remainder = 1000 - sum(floors)
    if remainder > 0:
        ranked = sorted(
            range(len(values)),
            key=lambda i: (exact_tenths[i] - floors[i], values[i], -i),
            reverse=True,
        )
        for idx in ranked[:remainder]:
            floors[idx] += 1
    return [round(t / 10.0, 1) for t in floors]


def _collect_in_window_events(
    settings: DashboardSettings,
    *,
    start_ts: float,
    end_ts: float,
    brain_dirs: Sequence[Path] | None = None,
) -> list[ModelTokenEvent]:
    """Collect in-window LLM token events reusing stat-cached transcript & Codex scanners."""
    events: list[ModelTokenEvent] = []

    roots = resolve_transcript_roots(settings, brain_dirs=brain_dirs)
    for file_path in discover_safe_transcript_files(roots, start_ts):
        parsed = get_cached_usage_transcript(file_path)
        if parsed is None or not parsed.events:
            continue
        if parsed.max_ts is not None and parsed.max_ts < start_ts:
            continue
        if parsed.min_ts is not None and parsed.min_ts > end_ts:
            continue
        for ev in parsed.events:
            if start_ts <= ev.ts <= end_ts:
                events.append(ev)

    for mtime, file_path in discover_safe_codex_session_files(settings.codex_sessions_dir):
        if mtime < start_ts - 60.0:
            break
        parsed_codex = get_cached_codex_session(file_path)
        if parsed_codex is None or not parsed_codex.transcript.events:
            continue
        tr = parsed_codex.transcript
        if tr.max_ts is not None and tr.max_ts < start_ts:
            continue
        if tr.min_ts is not None and tr.min_ts > end_ts:
            continue
        for ev in tr.events:
            if start_ts <= ev.ts <= end_ts:
                events.append(ev)

    return events


def _build_model_summaries(
    model_totals: dict[str, dict[str, Any]],
) -> tuple[list[LlmCorrelationModelSummary], set[str]]:
    """Rank models by activity, roll up models beyond TOP_MODELS_LIMIT into Other."""
    if not model_totals:
        return [], set()

    ranked = sorted(
        model_totals.items(),
        key=lambda item: (-item[1]["total_tokens"], -item[1]["turns"], item[0]),
    )
    top_entries = ranked[:TOP_MODELS_LIMIT]
    overflow_entries = ranked[TOP_MODELS_LIMIT:]
    top_model_names = {name for name, _ in top_entries}

    summary_rows: list[dict[str, Any]] = [
        {
            "model": name,
            "provider": stats["provider"],
            "turns": stats["turns"],
            "total_tokens": stats["total_tokens"],
            "output_tokens": stats["output_tokens"],
            "is_other": False,
        }
        for name, stats in top_entries
    ]
    if overflow_entries:
        summary_rows.append(
            {
                "model": OTHER_MODEL_LABEL,
                "provider": "other",
                "turns": sum(s["turns"] for _, s in overflow_entries),
                "total_tokens": sum(s["total_tokens"] for _, s in overflow_entries),
                "output_tokens": sum(s["output_tokens"] for _, s in overflow_entries),
                "is_other": True,
            }
        )

    total_tokens_all = sum(r["total_tokens"] for r in summary_rows)
    share_basis = (
        [r["total_tokens"] for r in summary_rows]
        if total_tokens_all > 0
        else [r["turns"] for r in summary_rows]
    )
    shares = _compute_normalized_shares(share_basis)

    summaries = [
        LlmCorrelationModelSummary(
            model=row["model"],
            provider=row["provider"],
            turns=row["turns"],
            total_tokens=row["total_tokens"],
            output_tokens=row["output_tokens"],
            share_pct=share,
            is_other=row["is_other"],
        )
        for row, share in zip(summary_rows, shares, strict=True)
    ]
    return summaries, top_model_names


def collect_metrics_llm_correlation(
    settings: DashboardSettings,
    metrics_history: MetricsHistoryStore,
    *,
    window: MetricsHistoryWindow = "24h",
    now_ts: float | None = None,
    brain_dirs: Sequence[Path] | None = None,
    history: MetricsHistoryPayload | None = None,
) -> LlmCorrelationPayload:
    """Align Cloud LLM token/turn events onto the exact bucket grid of MetricsHistoryStore."""
    ref_ts = float(now_ts) if now_ts is not None else time.time()
    duration = float(WINDOW_SECONDS[window])
    window_start_ts = ref_ts - duration

    if history is None:
        history = metrics_history.query(window, now_ts=ref_ts)
    if not history.points:
        return LlmCorrelationPayload(
            window=window,
            resolution_sec=history.resolution_sec,
            start_ts=round(window_start_ts, 1),
            end_ts=round(ref_ts, 1),
            buckets=[],
            models=[],
        )

    events = _collect_in_window_events(
        settings,
        start_ts=window_start_ts,
        end_ts=ref_ts,
        brain_dirs=brain_dirs,
    )

    bucket_raw: dict[int | None, dict[str, Any]] = {
        point.bucket_start_ts: {
            "ts": point.ts,
            "turns": 0,
            "total_tokens": 0,
            "output_tokens": 0,
            "by_provider": {
                prov: {"turns": 0, "total_tokens": 0, "output_tokens": 0}
                for prov in PRIMARY_PROVIDERS
            },
            "by_model_raw": {},
        }
        for point in history.points
    }
    model_totals: dict[str, dict[str, Any]] = {}
    total_turns = 0
    total_tokens = 0
    total_output_tokens = 0

    for ev in events:
        # Match SQLite's integer division of epoch timestamps. A gap in host
        # readings has no bucket to which the event can be correlated.
        bucket_start_ts = int(ev.ts / history.resolution_sec) * history.resolution_sec
        b = bucket_raw.get(bucket_start_ts)
        if b is None:
            continue
        ev_total = ev.input_tokens + ev.cache_read_tokens + ev.output_tokens
        provider: LlmProviderKey = classify_model_pool(ev.model)
        model_name = ev.model.strip() if ev.model and ev.model.strip() else "unknown"

        b["turns"] += 1
        b["total_tokens"] += ev_total
        b["output_tokens"] += ev.output_tokens

        p_stats = b["by_provider"].setdefault(
            provider,
            {"turns": 0, "total_tokens": 0, "output_tokens": 0},
        )
        p_stats["turns"] += 1
        p_stats["total_tokens"] += ev_total
        p_stats["output_tokens"] += ev.output_tokens

        m_bucket = b["by_model_raw"].setdefault(
            model_name,
            {"turns": 0, "total_tokens": 0, "output_tokens": 0},
        )
        m_bucket["turns"] += 1
        m_bucket["total_tokens"] += ev_total
        m_bucket["output_tokens"] += ev.output_tokens

        m_tot = model_totals.setdefault(
            model_name,
            {"provider": provider, "turns": 0, "total_tokens": 0, "output_tokens": 0},
        )
        m_tot["turns"] += 1
        m_tot["total_tokens"] += ev_total
        m_tot["output_tokens"] += ev.output_tokens

        total_turns += 1
        total_tokens += ev_total
        total_output_tokens += ev.output_tokens

    models_summary, top_model_names = _build_model_summaries(model_totals)

    quota_buckets = metrics_history.query_quota_buckets(
        window_start_ts, ref_ts, history.resolution_sec
    )
    buckets: list[LlmCorrelationBucket] = []
    for bucket_start_ts, b in bucket_raw.items():
        rolled_models: dict[str, LlmModelBucketStats] = {}
        for m_name, m_stats in b["by_model_raw"].items():
            target_key = m_name if m_name in top_model_names else OTHER_MODEL_LABEL
            existing = rolled_models.get(target_key)
            if existing is None:
                rolled_models[target_key] = LlmModelBucketStats(
                    turns=m_stats["turns"],
                    total_tokens=m_stats["total_tokens"],
                    output_tokens=m_stats["output_tokens"],
                )
            else:
                rolled_models[target_key] = LlmModelBucketStats(
                    turns=existing.turns + m_stats["turns"],
                    total_tokens=existing.total_tokens + m_stats["total_tokens"],
                    output_tokens=existing.output_tokens + m_stats["output_tokens"],
                )

        by_provider = {
            prov_key: LlmProviderBucketStats(
                turns=p_val["turns"],
                total_tokens=p_val["total_tokens"],
                output_tokens=p_val["output_tokens"],
            )
            for prov_key, p_val in b["by_provider"].items()
        }
        buckets.append(
            LlmCorrelationBucket(
                ts=b["ts"],
                bucket_start_ts=bucket_start_ts,
                turns=b["turns"],
                total_tokens=b["total_tokens"],
                output_tokens=b["output_tokens"],
                by_provider=by_provider,
                by_model=rolled_models,
                **{
                    key.replace("codex_", "openai_"): value
                    for key, value in quota_buckets.get(bucket_start_ts, {}).items()
                },
            )
        )

    return LlmCorrelationPayload(
        window=window,
        resolution_sec=history.resolution_sec,
        start_ts=history.points[0].ts,
        end_ts=history.points[-1].ts,
        total_turns=total_turns,
        total_tokens=total_tokens,
        total_output_tokens=total_output_tokens,
        buckets=buckets,
        models=models_summary,
    )
