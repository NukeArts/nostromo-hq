"""Model × Effort attribution, Codex effort extraction, and timeline fallback (TKT-0339)."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.timeline_helpers import (
    _normalize_crew_id,
    _normalize_ticket_key,
    _parse_iso_dt,
)
from nostromo_hq.collectors.usage_quotas_transcripts import ParsedUsageTranscript
from nostromo_hq.models.usage_quotas import EffortLevel, ModelEffortUsageEntry, ModelPool

logger = logging.getLogger(__name__)

_TIMELINE_PAD_SEC = 60.0
_MAX_TIMELINE_BYTES = 16 * 1024 * 1024
_EFFORT_SUFFIX_RE = re.compile(
    r"^(?P<base>.+?)-(?P<effort>xhigh|minimal|medium|high|low|med)$", re.IGNORECASE
)
_EFFORT_ALIASES: dict[str, EffortLevel] = {
    "minimal": "minimal",
    "min": "minimal",
    "low": "low",
    "medium": "medium",
    "med": "medium",
    "high": "high",
    "xhigh": "xhigh",
    "extra_high": "xhigh",
    "extra-high": "xhigh",
    "very_high": "xhigh",
}


def normalize_effort(raw: Any) -> EffortLevel | None:
    """Normalize an effort string into a canonical EffortLevel or None when unset."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    return _EFFORT_ALIASES.get(cleaned) if cleaned else None


def parse_model_and_effort(
    raw_model: str, explicit_effort: str | None = None
) -> tuple[str, EffortLevel]:
    """Split a model identifier into ``(base_model, effort)``."""
    cleaned = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else "unknown"
    if match := _EFFORT_SUFFIX_RE.match(cleaned):
        base = match.group("base").strip() or cleaned
        return base, (normalize_effort(match.group("effort")) or "default")
    return cleaned, (normalize_effort(explicit_effort) or "default")


def extract_codex_payload_effort(payload: dict[str, Any]) -> EffortLevel | None:
    """Extract normalized effort from a Codex ``turn_context`` or ``session_meta`` payload."""
    reasoning = payload.get("reasoning")
    collab = payload.get("collaboration_mode")
    settings = collab.get("settings") if isinstance(collab, dict) else None
    for raw in (
        payload.get("effort"),
        payload.get("reasoning_effort"),
        reasoning.get("effort") if isinstance(reasoning, dict) else None,
        settings.get("reasoning_effort") if isinstance(settings, dict) else None,
        settings.get("effort") if isinstance(settings, dict) else None,
    ):
        if (val := normalize_effort(raw)) is not None:
            return val
    return None


@dataclass(frozen=True, slots=True)
class TimelineEffortSpan:
    """Normalized stage span from ``crew-timeline.jsonl`` carrying effort metadata."""

    start_ts: float
    end_ts: float
    ticket_key: str | None
    crew_id: str | None
    base_model: str | None
    effort: EffortLevel


def _parse_timeline_effort_record(
    rec: dict[str, Any], window_start_ts: float, window_end_ts: float
) -> TimelineEffortSpan | None:
    start_dt = _parse_iso_dt(rec.get("started_at") or rec.get("start"))
    end_dt = _parse_iso_dt(rec.get("finished_at") or rec.get("end"))
    if start_dt is None or end_dt is None:
        return None
    s_ts, e_ts = start_dt.timestamp(), end_dt.timestamp()
    if e_ts < window_start_ts - _TIMELINE_PAD_SEC or s_ts > window_end_ts + _TIMELINE_PAD_SEC:
        return None
    raw_model = rec.get("model")
    model_str = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
    explicit = normalize_effort(rec.get("effort") or rec.get("reasoning_effort"))
    base_model, effort = (None, explicit)
    if model_str:
        parsed_base, parsed_eff = parse_model_and_effort(model_str, explicit)
        base_model = parsed_base.lower()
        if effort is None and parsed_eff != "default":
            effort = parsed_eff
    if effort is None:
        return None
    raw_crew = rec.get("crew_id") or rec.get("crew")
    crew_id = (
        _normalize_crew_id(raw_crew) if isinstance(raw_crew, str) and raw_crew.strip() else None
    )
    tkt = _normalize_ticket_key(rec.get("ticket_key") or rec.get("ticket"))
    return TimelineEffortSpan(s_ts, e_ts, tkt, crew_id, base_model, effort)


def load_timeline_effort_spans(
    timeline_path: Path | None, *, window_start_ts: float, window_end_ts: float
) -> list[TimelineEffortSpan]:
    """Read overlapping ``crew-timeline.jsonl`` spans that carry effort metadata."""
    expanded = timeline_path.expanduser() if timeline_path is not None else None
    if expanded is None or expanded.is_symlink() or not expanded.is_file():
        return []
    spans: list[TimelineEffortSpan] = []
    bytes_read = 0
    try:
        with expanded.open("rb") as handle:
            for raw_bytes in handle:
                bytes_read += len(raw_bytes)
                if bytes_read > _MAX_TIMELINE_BYTES:
                    break
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict):
                    span = _parse_timeline_effort_record(rec, window_start_ts, window_end_ts)
                    if span is not None:
                        spans.append(span)
    except OSError as exc:
        logger.debug("Unable to read crew-timeline %s for effort fallback: %s", expanded, exc)
    return spans


def resolve_timeline_fallback_effort(
    event_ts: float,
    *,
    ticket_key: str | None,
    crew_id: str | None,
    base_model: str,
    spans: Sequence[TimelineEffortSpan],
) -> EffortLevel | None:
    """Resolve fallback effort for an event from overlapping ``crew-timeline.jsonl`` spans."""
    norm_model = base_model.strip().lower()
    best_score, best_effort = 0, None
    for span in spans:
        if not (span.start_ts - _TIMELINE_PAD_SEC <= event_ts <= span.end_ts + _TIMELINE_PAD_SEC):
            continue
        score = (
            (4 if ticket_key and span.ticket_key == ticket_key else 0)
            + (2 if crew_id and span.crew_id == crew_id else 0)
            + (1 if span.base_model and span.base_model == norm_model else 0)
        )
        if score > best_score:
            best_score, best_effort = score, span.effort
    return best_effort


def build_model_effort_entries(
    parsed_transcripts: Sequence[ParsedUsageTranscript],
    *,
    window_start_ts: float,
    window_end_ts: float,
    grand_total_tokens: int,
    classify_pool: Callable[[str], ModelPool],
    timeline_path: Path | None = None,
) -> list[ModelEffortUsageEntry]:
    """Group in-window token events by ``(base_model, effort)`` sorted by total tokens desc."""
    buckets: dict[tuple[str, EffortLevel], list[int]] = {}
    pools: dict[tuple[str, EffortLevel], ModelPool] = {}
    spans: list[TimelineEffortSpan] | None = None

    for parsed in parsed_transcripts:
        if not parsed.events or (parsed.max_ts is not None and parsed.max_ts < window_start_ts):
            continue
        if parsed.min_ts is not None and parsed.min_ts > window_end_ts:
            continue
        for ev in parsed.events:
            if not (window_start_ts <= ev.ts <= window_end_ts):
                continue
            base_model, effort = parse_model_and_effort(ev.model, ev.effort)
            if effort == "default" and timeline_path is not None:
                if spans is None:
                    spans = load_timeline_effort_spans(
                        timeline_path, window_start_ts=window_start_ts, window_end_ts=window_end_ts
                    )
                fallback = resolve_timeline_fallback_effort(
                    ev.ts,
                    ticket_key=parsed.ticket_key,
                    crew_id=parsed.crew_id,
                    base_model=base_model,
                    spans=spans,
                )
                if fallback is not None:
                    effort = fallback
            key = (base_model, effort)
            c = buckets.get(key)
            if c is None:
                buckets[key] = [1, ev.input_tokens, ev.cache_read_tokens, ev.output_tokens]
                pools[key] = classify_pool(base_model)
            else:
                c[0] += 1
                c[1] += ev.input_tokens
                c[2] += ev.cache_read_tokens
                c[3] += ev.output_tokens

    entries = [
        ModelEffortUsageEntry(
            base_model=base_model,
            pool=pools[(base_model, effort)],
            effort=effort,
            turns=c[0],
            input_tokens=c[1],
            cache_read_tokens=c[2],
            output_tokens=c[3],
            total_tokens=(tot := c[1] + c[2] + c[3]),
            cache_hit_pct=round((c[2] / (c[1] + c[2])) * 100.0, 1) if (c[1] + c[2]) > 0 else 0.0,
            share_pct=round((tot / grand_total_tokens) * 100.0, 1)
            if grand_total_tokens > 0 and tot > 0
            else 0.0,
        )
        for (base_model, effort), c in buckets.items()
    ]
    entries.sort(key=lambda row: (-row.total_tokens, -row.turns, row.base_model, row.effort))
    return entries
