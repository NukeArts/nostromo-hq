"""Deterministic unit tests for shared LLM window event scanning & counter helpers (TKT-0335)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.metrics_llm_correlation import (
    _TokenCounter,
    collect_metrics_llm_correlation,
)
from nostromo_hq.collectors.metrics_llm_events import (
    CODEX_MTIME_TOLERANCE_SEC,
    iter_window_transcript_events,
)
from nostromo_hq.collectors.metrics_model_benchmark import collect_metrics_model_benchmark
from nostromo_hq.collectors.usage_quotas_codex import clear_codex_usage_cache
from nostromo_hq.collectors.usage_quotas_transcripts import clear_transcript_usage_cache
from tests._test_helpers import make_settings
from tests.test_metrics_llm_correlation import _sample


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_transcript(
    brain_root: Path,
    conv_id: str,
    ticket_key: str | None,
    events: list[tuple[float, str, int, int, int]],
    *,
    mtime: float,
) -> Path:
    logs_dir = brain_root / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    lines: list[str] = []
    if ticket_key is not None:
        lines.append(
            json.dumps(
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "content": f"Tracked Ticket: {ticket_key} | Crew: Crew 2",
                    "created_at": _iso_utc(events[0][0] - 1.0 if events else mtime),
                }
            )
        )
    for ts, model, inp, cache, out in events:
        lines.append(
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": _iso_utc(ts),
                    "model": model,
                    "input_tokens": inp,
                    "cache_read_tokens": cache,
                    "output_tokens": out,
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _write_codex_session(
    codex_dir: Path,
    filename: str,
    ticket_key: str | None,
    model: str,
    events: list[tuple[float, int, int, int]],
    *,
    mtime: float,
) -> Path:
    codex_dir.mkdir(parents=True, exist_ok=True)
    path = codex_dir / filename
    lines: list[str] = []
    if ticket_key is not None:
        lines.append(
            json.dumps(
                {
                    "type": "event_msg",
                    "timestamp": _iso_utc(events[0][0] - 1.0 if events else mtime),
                    "payload": {
                        "type": "user_message",
                        "message": f"Tracked Ticket: {ticket_key}",
                    },
                }
            )
        )
    for ts, inp, cache, out in events:
        lines.append(
            json.dumps(
                {
                    "type": "token_usage_record",
                    "timestamp": _iso_utc(ts),
                    "payload": {
                        "model": model,
                        "usage": {
                            "input_tokens": inp + cache,
                            "cached_input_tokens": cache,
                            "output_tokens": out,
                        },
                    },
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(autouse=True)
def _reset_caches() -> None:
    clear_transcript_usage_cache()
    clear_codex_usage_cache()


def test_iter_window_transcript_events_enforces_exact_window_boundaries(tmp_path: Path) -> None:
    start_ts = 1_765_100_000.0
    end_ts = start_ts + 600.0
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex"
    brain_dir.mkdir()
    codex_dir.mkdir()

    # Mix events before start_ts, on start_ts, inside, on end_ts, and after end_ts
    _write_transcript(
        brain_dir,
        "conv-edges",
        "TKT-0401",
        [
            (start_ts - 1.0, "gemini-2.5-pro", 10, 0, 5),
            (start_ts, "gemini-2.5-pro", 100, 20, 30),
            (start_ts + 300.0, "claude-sonnet-4-6", 200, 40, 50),
            (end_ts, "gemini-2.5-pro", 300, 60, 70),
            (end_ts + 1.0, "gemini-2.5-pro", 999, 0, 1),
        ],
        mtime=end_ts + 5.0,
    )
    # Entirely post-window file (min_ts > end_ts) must yield nothing
    _write_transcript(
        brain_dir,
        "conv-future",
        "TKT-0402",
        [(end_ts + 120.0, "gemini-2.5-pro", 500, 0, 50)],
        mtime=end_ts + 125.0,
    )
    # Entirely pre-window file (max_ts < start_ts) with recent mtime must yield nothing
    _write_transcript(
        brain_dir,
        "conv-stale-ts",
        "TKT-0403",
        [(start_ts - 120.0, "gemini-2.5-pro", 500, 0, 50)],
        mtime=end_ts,
    )

    settings = make_settings(
        tmp_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=brain_dir,
        codex_sessions_dir=codex_dir,
    )
    collected = list(iter_window_transcript_events(settings, start_ts=start_ts, end_ts=end_ts))

    assert len(collected) == 3
    assert [tkt for tkt, _ in collected] == ["TKT-0401", "TKT-0401", "TKT-0401"]
    assert [ev.ts for _, ev in collected] == [start_ts, start_ts + 300.0, end_ts]
    assert [ev.input_tokens for _, ev in collected] == [100, 200, 300]


def test_iter_window_transcript_events_codex_mtime_tolerance_and_early_break(
    tmp_path: Path,
) -> None:
    start_ts = 1_765_200_000.0
    end_ts = start_ts + 300.0
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex"
    brain_dir.mkdir()
    codex_dir.mkdir()

    # Inside the 60s tolerance (start_ts - 59s): must still be scanned and yielded
    _write_codex_session(
        codex_dir,
        "within-tolerance.jsonl",
        "TKT-0501",
        "gpt-5.3-codex",
        [(start_ts + 10.0, 400, 100, 50)],
        mtime=start_ts - (CODEX_MTIME_TOLERANCE_SEC - 1.0),
    )
    # Just beyond the 60s tolerance (start_ts - 61s): must trigger early break
    _write_codex_session(
        codex_dir,
        "past-tolerance.jsonl",
        "TKT-0502",
        "gpt-5.3-codex",
        [(start_ts + 20.0, 999, 0, 99)],
        mtime=start_ts - (CODEX_MTIME_TOLERANCE_SEC + 1.0),
    )

    settings = make_settings(
        tmp_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=brain_dir,
        codex_sessions_dir=codex_dir,
    )
    collected = list(iter_window_transcript_events(settings, start_ts=start_ts, end_ts=end_ts))

    assert len(collected) == 1
    ticket_key, event = collected[0]
    assert ticket_key == "TKT-0501"
    assert event.model == "gpt-5.3-codex"
    assert event.input_tokens == 400
    assert event.cache_read_tokens == 100
    assert event.output_tokens == 50


def test_iter_window_transcript_events_respects_brain_dirs_override(tmp_path: Path) -> None:
    start_ts = 1_765_300_000.0
    end_ts = start_ts + 300.0
    default_brain = tmp_path / "default_brain"
    override_brain = tmp_path / "override_brain"
    codex_dir = tmp_path / "codex"
    default_brain.mkdir()
    override_brain.mkdir()
    codex_dir.mkdir()

    _write_transcript(
        default_brain,
        "conv-default",
        "TKT-0601",
        [(start_ts + 50.0, "gemini-2.5-pro", 111, 0, 11)],
        mtime=end_ts,
    )
    _write_transcript(
        override_brain,
        "conv-override",
        "TKT-0602",
        [(start_ts + 60.0, "claude-sonnet-4-6", 222, 0, 22)],
        mtime=end_ts,
    )

    settings = make_settings(
        tmp_path,
        transcripts_dir=default_brain,
        ide_brain_dir=default_brain,
        codex_sessions_dir=codex_dir,
    )
    collected = list(
        iter_window_transcript_events(
            settings,
            start_ts=start_ts,
            end_ts=end_ts,
            brain_dirs=[override_brain],
        )
    )

    assert len(collected) == 1
    assert collected[0][0] == "TKT-0602"
    assert collected[0][1].model == "claude-sonnet-4-6"
    assert collected[0][1].input_tokens == 222


def test_token_counter_arithmetic() -> None:
    counter = _TokenCounter()
    assert (counter.turns, counter.total_tokens, counter.output_tokens) == (0, 0, 0)

    counter.add(1500, 300)
    counter.add(2500, 700)
    assert counter.turns == 2
    assert counter.total_tokens == 4000
    assert counter.output_tokens == 1000

    other = _TokenCounter()
    other.add(900, 150)
    counter.merge(other)
    assert counter.turns == 3
    assert counter.total_tokens == 4900
    assert counter.output_tokens == 1150


def test_correlation_and_benchmark_collectors_share_identical_token_totals(tmp_path: Path) -> None:
    now_ts = 1_765_400_000.0
    t0 = now_ts - 600.0
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex"
    timeline_path = tmp_path / "crew-timeline.jsonl"
    brain_dir.mkdir()
    codex_dir.mkdir()

    _write_transcript(
        brain_dir,
        "conv-parity",
        "TKT-0701",
        [
            (t0 + 10.0, "gemini-2.5-pro", 1000, 500, 300),
            (t0 + 20.0, "gemini-2.5-pro", 600, 400, 200),
        ],
        mtime=now_ts - 5.0,
    )
    _write_codex_session(
        codex_dir,
        "codex-parity.jsonl",
        "TKT-0702",
        "gpt-5.3-codex",
        [(t0 + 310.0, 2000, 1000, 500)],
        mtime=now_ts - 5.0,
    )
    timeline_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "ticket_key": "TKT-0701",
                        "stage": "DEV-C1",
                        "roles": ["dev"],
                        "started_at": _iso_utc(t0),
                        "finished_at": _iso_utc(t0 + 60.0),
                        "outcome": "ok",
                        "model": "gemini-2.5-pro",
                    }
                ),
                json.dumps(
                    {
                        "ticket_key": "TKT-0702",
                        "stage": "DEV-C1",
                        "roles": ["dev"],
                        "started_at": _iso_utc(t0 + 300.0),
                        "finished_at": _iso_utc(t0 + 360.0),
                        "outcome": "ok",
                        "model": "gpt-5.3-codex",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=brain_dir,
        codex_sessions_dir=codex_dir,
    )
    store = MetricsHistoryStore(settings.metrics_history_db)
    store.record(_sample(1.5, 40.0, 55.0), now_ts=t0 + 15.0, force=True)
    store.record(_sample(2.5, 50.0, 62.0), now_ts=t0 + 315.0, force=True)

    corr = collect_metrics_llm_correlation(settings, store, window="1h", now_ts=now_ts)
    bench = collect_metrics_model_benchmark(settings, store, window="1h", now_ts=now_ts)

    bench_total_turns = sum(m.turns for m in bench.models)
    bench_total_tokens = sum(m.total_tokens for m in bench.models)

    assert corr.total_turns == bench_total_turns == 3
    assert corr.total_tokens == bench_total_tokens == (1800 + 1200 + 3500)
    assert {m.model: m.total_tokens for m in corr.models} == {
        m.model: m.total_tokens for m in bench.models
    }
