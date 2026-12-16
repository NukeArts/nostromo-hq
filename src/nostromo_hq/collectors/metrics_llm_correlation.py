"""Correlate stat-cached Cloud LLM token/turn events onto MetricsHistoryStore buckets (TKT-0306)."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nostromo_hq.collectors.metrics_history import WINDOW_SECONDS, MetricsHistoryStore
from nostromo_hq.collectors.metrics_llm_events import iter_window_transcript_events
from nostromo_hq.collectors.usage_quotas import classify_model_pool
from nostromo_hq.collectors.usage_quotas_transcripts import ModelTokenEvent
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


@dataclass
class _TokenCounter:
    """Mutable turn and token accumulator shared by bucket, provider, and model counters."""

    turns: int = 0
    total_tokens: int = 0
    output_tokens: int = 0

    def add(self, total_tokens: int, output_tokens: int) -> None:
        """Accumulate one LLM turn's total and output token counts."""
        self.turns += 1
        self.total_tokens += total_tokens
        self.output_tokens += output_tokens

    def merge(self, other: _TokenCounter) -> None:
        """Merge another counter's accumulated totals into this counter."""
        self.turns += other.turns
        self.total_tokens += other.total_tokens
        self.output_tokens += other.output_tokens


@dataclass
class _ModelAccumulator:
    """Per-model provider label and cumulative window token counter."""

    provider: LlmProviderKey
    counter: _TokenCounter = field(default_factory=_TokenCounter)


@dataclass
class _BucketAccumulator:
    """Mutable per-bucket accumulator aligned to a MetricsHistoryStore point."""

    ts: float
    totals: _TokenCounter = field(default_factory=_TokenCounter)
    by_provider: dict[LlmProviderKey, _TokenCounter] = field(
        default_factory=lambda: {prov: _TokenCounter() for prov in PRIMARY_PROVIDERS}
    )
    by_model_raw: dict[str, _TokenCounter] = field(default_factory=dict)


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
    return [
        event
        for _ticket_key, event in iter_window_transcript_events(
            settings,
            start_ts=start_ts,
            end_ts=end_ts,
            brain_dirs=brain_dirs,
        )
    ]


def _build_model_summaries(
    model_totals: dict[str, _ModelAccumulator],
) -> tuple[list[LlmCorrelationModelSummary], set[str]]:
    """Rank models by activity, roll up models beyond TOP_MODELS_LIMIT into Other."""
    if not model_totals:
        return [], set()

    ranked = sorted(
        model_totals.items(),
        key=lambda item: (-item[1].counter.total_tokens, -item[1].counter.turns, item[0]),
    )
    top_entries = ranked[:TOP_MODELS_LIMIT]
    overflow_entries = ranked[TOP_MODELS_LIMIT:]
    top_model_names = {name for name, _ in top_entries}

    summary_rows: list[tuple[str, LlmProviderKey, int, int, int, bool]] = [
        (
            name,
            acc.provider,
            acc.counter.turns,
            acc.counter.total_tokens,
            acc.counter.output_tokens,
            False,
        )
        for name, acc in top_entries
    ]
    if overflow_entries:
        summary_rows.append(
            (
                OTHER_MODEL_LABEL,
                "other",
                sum(acc.counter.turns for _, acc in overflow_entries),
                sum(acc.counter.total_tokens for _, acc in overflow_entries),
                sum(acc.counter.output_tokens for _, acc in overflow_entries),
                True,
            )
        )

    total_tokens_all = sum(row[3] for row in summary_rows)
    share_basis = (
        [row[3] for row in summary_rows]
        if total_tokens_all > 0
        else [row[2] for row in summary_rows]
    )
    shares = _compute_normalized_shares(share_basis)

    summaries = [
        LlmCorrelationModelSummary(
            model=model_name,
            provider=provider,
            turns=turns,
            total_tokens=total_tokens,
            output_tokens=output_tokens,
            share_pct=share,
            is_other=is_other,
        )
        for (model_name, provider, turns, total_tokens, output_tokens, is_other), share in zip(
            summary_rows, shares, strict=True
        )
    ]
    return summaries, top_model_names


def _accumulate_bucket_events(
    history: MetricsHistoryPayload,
    events: Sequence[ModelTokenEvent],
) -> tuple[dict[int | None, _BucketAccumulator], dict[str, _ModelAccumulator], _TokenCounter]:
    """Bin in-window token events onto the exact SQLite bucket grid of ``history``."""
    bucket_raw: dict[int | None, _BucketAccumulator] = {
        point.bucket_start_ts: _BucketAccumulator(ts=point.ts) for point in history.points
    }
    model_totals: dict[str, _ModelAccumulator] = {}
    grand_total = _TokenCounter()

    for ev in events:
        # Match SQLite's integer division of epoch timestamps. A gap in host
        # readings has no bucket to which the event can be correlated.
        bucket_start_ts = int(ev.ts / history.resolution_sec) * history.resolution_sec
        bucket = bucket_raw.get(bucket_start_ts)
        if bucket is None:
            continue
        ev_total = ev.input_tokens + ev.cache_read_tokens + ev.output_tokens
        provider: LlmProviderKey = classify_model_pool(ev.model)
        model_name = ev.model.strip() if ev.model and ev.model.strip() else "unknown"

        bucket.totals.add(ev_total, ev.output_tokens)
        bucket.by_provider.setdefault(provider, _TokenCounter()).add(ev_total, ev.output_tokens)
        bucket.by_model_raw.setdefault(model_name, _TokenCounter()).add(ev_total, ev.output_tokens)
        model_totals.setdefault(model_name, _ModelAccumulator(provider=provider)).counter.add(
            ev_total, ev.output_tokens
        )
        grand_total.add(ev_total, ev.output_tokens)

    return bucket_raw, model_totals, grand_total


def _finalize_correlation_buckets(
    bucket_raw: dict[int | None, _BucketAccumulator],
    top_model_names: set[str],
    quota_buckets: Mapping[int, Mapping[str, float | None]],
) -> list[LlmCorrelationBucket]:
    """Roll overflow models into Other and attach aligned quota history snapshots per bucket."""
    buckets: list[LlmCorrelationBucket] = []
    for bucket_start_ts, acc in bucket_raw.items():
        rolled_counters: dict[str, _TokenCounter] = {}
        for m_name, m_counter in acc.by_model_raw.items():
            target_key = m_name if m_name in top_model_names else OTHER_MODEL_LABEL
            rolled_counters.setdefault(target_key, _TokenCounter()).merge(m_counter)

        rolled_models = {
            m_name: LlmModelBucketStats(
                turns=c.turns,
                total_tokens=c.total_tokens,
                output_tokens=c.output_tokens,
            )
            for m_name, c in rolled_counters.items()
        }
        by_provider = {
            prov_key: LlmProviderBucketStats(
                turns=c.turns,
                total_tokens=c.total_tokens,
                output_tokens=c.output_tokens,
            )
            for prov_key, c in acc.by_provider.items()
        }
        quota_fields = (
            {
                key.replace("codex_", "openai_"): value
                for key, value in quota_buckets.get(bucket_start_ts, {}).items()
            }
            if bucket_start_ts is not None
            else {}
        )
        buckets.append(
            LlmCorrelationBucket(
                ts=acc.ts,
                bucket_start_ts=bucket_start_ts,
                turns=acc.totals.turns,
                total_tokens=acc.totals.total_tokens,
                output_tokens=acc.totals.output_tokens,
                by_provider=by_provider,
                by_model=rolled_models,
                **quota_fields,
            )
        )
    return buckets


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
    window_start_ts = ref_ts - float(WINDOW_SECONDS[window])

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
    bucket_raw, model_totals, grand_total = _accumulate_bucket_events(history, events)
    models_summary, top_model_names = _build_model_summaries(model_totals)
    quota_buckets = metrics_history.query_quota_buckets(
        window_start_ts, ref_ts, history.resolution_sec
    )
    buckets = _finalize_correlation_buckets(bucket_raw, top_model_names, quota_buckets)

    return LlmCorrelationPayload(
        window=window,
        resolution_sec=history.resolution_sec,
        start_ts=history.points[0].ts,
        end_ts=history.points[-1].ts,
        total_turns=grand_total.turns,
        total_tokens=grand_total.total_tokens,
        total_output_tokens=grand_total.output_tokens,
        buckets=buckets,
        models=models_summary,
    )
