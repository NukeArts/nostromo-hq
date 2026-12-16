"""Shared window-bounded transcript and Codex token-event scanner for LLM analytics collectors."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

from nostromo_hq.collectors.usage_quotas_codex import (
    discover_safe_codex_session_files,
    get_cached_codex_session,
)
from nostromo_hq.collectors.usage_quotas_transcripts import (
    ModelTokenEvent,
    ParsedUsageTranscript,
    discover_safe_transcript_files,
    get_cached_usage_transcript,
    resolve_transcript_roots,
)
from nostromo_hq.config import DashboardSettings

CODEX_MTIME_TOLERANCE_SEC = 60.0


def _iter_parsed_events_in_window(
    transcript: ParsedUsageTranscript,
    *,
    start_ts: float,
    end_ts: float,
) -> Iterator[tuple[str | None, ModelTokenEvent]]:
    """Yield ``(ticket_key, event)`` pairs from ``transcript`` within ``[start_ts, end_ts]``."""
    if not transcript.events:
        return
    if transcript.max_ts is not None and transcript.max_ts < start_ts:
        return
    if transcript.min_ts is not None and transcript.min_ts > end_ts:
        return
    for event in transcript.events:
        if start_ts <= event.ts <= end_ts:
            yield transcript.ticket_key, event


def iter_window_transcript_events(
    settings: DashboardSettings,
    *,
    start_ts: float,
    end_ts: float,
    brain_dirs: Sequence[Path] | None = None,
) -> Iterator[tuple[str | None, ModelTokenEvent]]:
    """Yield ``(ticket_key, event)`` pairs in ``[start_ts, end_ts]`` from transcripts & Codex."""
    roots = resolve_transcript_roots(settings, brain_dirs=brain_dirs)
    for file_path in discover_safe_transcript_files(roots, start_ts):
        parsed = get_cached_usage_transcript(file_path)
        if parsed is None:
            continue
        yield from _iter_parsed_events_in_window(parsed, start_ts=start_ts, end_ts=end_ts)

    for mtime, file_path in discover_safe_codex_session_files(settings.codex_sessions_dir):
        if mtime < start_ts - CODEX_MTIME_TOLERANCE_SEC:
            break
        parsed_codex = get_cached_codex_session(file_path)
        if parsed_codex is None:
            continue
        yield from _iter_parsed_events_in_window(
            parsed_codex.transcript, start_ts=start_ts, end_ts=end_ts
        )
