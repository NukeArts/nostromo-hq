"""Symlink-safe, stat-cached OpenAI Codex CLI session telemetry & rate-limit scanner."""

from __future__ import annotations

import json
import logging
import math
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.model_effort_usage import extract_codex_payload_effort
from nostromo_hq.collectors.timeline_helpers import (
    _extract_crew_from_text,
    _extract_ticket_from_text,
    _parse_iso_dt,
    _parse_non_negative_int,
)
from nostromo_hq.collectors.usage_quotas_transcripts import (
    ModelTokenEvent,
    ParsedUsageTranscript,
    _extract_project_from_text,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.usage_quotas import QuotaBucket, QuotaSeverity

logger = logging.getLogger(__name__)

MAX_CODEX_SESSION_FILES = 1500
MAX_CODEX_SESSION_BYTES = 32 * 1024 * 1024
MAX_CODEX_CACHE_ENTRIES = 2048
MAX_CODEX_WALK_DEPTH = 4
MAX_RATE_LIMIT_FALLBACK_FILES = 32

_WINDOW_LABELS: dict[int, str] = {10080: "Weekly Limit Remaining", 300: "Five Hour Limit Remaining"}
_CODEX_CACHE_LOCK = threading.Lock()
_CODEX_CACHE: dict[Path, tuple[int, int, ParsedCodexSession]] = {}


@dataclass(frozen=True)
class CodexRateLimitSnapshot:
    """Most recent OpenAI Codex rate-limit reading extracted from a session file."""

    ts: float
    fetched_at: str
    buckets: tuple[QuotaBucket, ...]


@dataclass(frozen=True)
class ParsedCodexSession:
    """Cached attribution, token turns, and latest rate limits from one Codex JSONL."""

    transcript: ParsedUsageTranscript
    rate_limits: CodexRateLimitSnapshot | None


def clear_codex_usage_cache() -> None:
    """Clear the in-memory parsed Codex session cache."""
    with _CODEX_CACHE_LOCK:
        _CODEX_CACHE.clear()


def _iso_utc(epoch_sec: float) -> str | None:
    try:
        return datetime.fromtimestamp(epoch_sec, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _extract_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for item in value:
        raw = item if isinstance(item, str) else item.get("text") if isinstance(item, dict) else ""
        if isinstance(raw, str) and raw.strip():
            parts.append(raw.strip())
    return "\n".join(parts)


def _finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    num = float(val)
    return num if math.isfinite(num) else None


def _build_codex_bucket(group: str, entry: Any, default_label: str) -> QuotaBucket | None:
    if not isinstance(entry, dict):
        return None
    used_num = _finite_float(entry.get("used_percent"))
    if used_num is None:
        return None
    used_pct = max(0, min(100, int(round(used_num))))
    rem_pct = 100 - used_pct
    win_mins = entry.get("window_minutes")
    label = (
        _WINDOW_LABELS.get(win_mins, default_label)
        if isinstance(win_mins, int) and not isinstance(win_mins, bool)
        else default_label
    )
    reset_num = _finite_float(entry.get("resets_at"))
    resets_at = _iso_utc(reset_num) if reset_num and reset_num > 0 else None
    sev: QuotaSeverity = "danger" if rem_pct < 15 else ("warn" if rem_pct <= 40 else "ok")
    return QuotaBucket(
        provider_group=group,
        window_label=label,
        remaining_pct=rem_pct,
        used_pct=used_pct,
        resets_at=resets_at,
        severity=sev,
    )


def parse_codex_rate_limits(
    rate_limits: dict[str, Any], raw_ts: Any, *, fallback_ts: float = 0.0
) -> CodexRateLimitSnapshot | None:
    """Parse a Codex `event_msg` `token_count.rate_limits` object into QuotaBuckets."""
    plan = rate_limits.get("plan_type")
    plan_clean = plan.strip() if isinstance(plan, str) and plan.strip() else ""
    group = f"OpenAI Codex ({plan_clean.title()})" if plan_clean else "OpenAI Codex"
    b_sec = _build_codex_bucket(group, rate_limits.get("secondary"), "Weekly Limit Remaining")
    b_pri = _build_codex_bucket(group, rate_limits.get("primary"), "Five Hour Limit Remaining")
    buckets = tuple(b for b in (b_sec, b_pri) if b is not None)
    if not buckets:
        return None
    dt = _parse_iso_dt(raw_ts)
    if dt is not None:
        return CodexRateLimitSnapshot(dt.timestamp(), dt.strftime("%Y-%m-%dT%H:%M:%SZ"), buckets)
    fetched = _iso_utc(fallback_ts) if fallback_ts > 0 else None
    return CodexRateLimitSnapshot(fallback_ts, fetched, buckets) if fetched else None


@dataclass(slots=True)
class _CodexParseState:
    crew_id: str | None = None
    ticket_key: str | None = None
    project: str | None = None
    active_model: str | None = None
    active_effort: str | None = None
    user_msg_locked: bool = False
    events: list[ModelTokenEvent] = field(default_factory=list)
    min_ts: float | None = None
    max_ts: float | None = None
    latest_rl: CodexRateLimitSnapshot | None = None


def _apply_codex_attribution(
    state: _CodexParseState,
    text: str,
    *,
    lock_user_msg: bool = False,
) -> None:
    if not text:
        return
    state.crew_id = state.crew_id or _extract_crew_from_text(text)
    state.ticket_key = state.ticket_key or _extract_ticket_from_text(text)
    state.project = state.project or _extract_project_from_text(text)
    if lock_user_msg:
        state.user_msg_locked = True


def _extract_codex_rate_limits(
    payload: dict[str, Any],
    raw_ts: Any,
    *,
    fallback_mtime: float,
) -> CodexRateLimitSnapshot | None:
    """Extract a CodexRateLimitSnapshot from an event_msg payload if present."""
    raw_rl = payload.get("rate_limits")
    if not isinstance(raw_rl, dict):
        return None
    return parse_codex_rate_limits(raw_rl, raw_ts, fallback_ts=fallback_mtime)


def _apply_codex_event_msg(
    state: _CodexParseState,
    payload: dict[str, Any],
    raw_ts: Any,
    *,
    fallback_mtime: float,
) -> None:
    ev_type = str(payload.get("type") or "").strip().lower()
    if ev_type == "user_message" and not state.user_msg_locked:
        text = (
            _extract_text(payload.get("message"))
            or _extract_text(payload.get("text"))
            or _extract_text(payload.get("content"))
        )
        _apply_codex_attribution(state, text, lock_user_msg=True)
        return
    if ev_type != "token_count":
        return
    rl = _extract_codex_rate_limits(payload, raw_ts, fallback_mtime=fallback_mtime)
    if rl and (state.latest_rl is None or rl.ts >= state.latest_rl.ts):
        state.latest_rl = rl


def _apply_codex_token_usage(
    state: _CodexParseState,
    payload: dict[str, Any],
    raw_ts: Any,
) -> None:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return
    cached_in = _parse_non_negative_int(usage.get("cached_input_tokens"))
    uncached_in = max(0, _parse_non_negative_int(usage.get("input_tokens")) - cached_in)
    out_tok = _parse_non_negative_int(usage.get("output_tokens"))
    raw_m = payload.get("model")
    model = (
        raw_m.strip() if isinstance(raw_m, str) and raw_m.strip() else (state.active_model or "")
    )
    dt = _parse_iso_dt(raw_ts)
    if dt is None or (uncached_in == cached_in == out_tok == 0 and not model):
        return
    ts = dt.timestamp()
    state.min_ts = ts if state.min_ts is None or ts < state.min_ts else state.min_ts
    state.max_ts = ts if state.max_ts is None or ts > state.max_ts else state.max_ts
    effort = extract_codex_payload_effort(payload) or state.active_effort
    state.events.append(
        ModelTokenEvent(ts, model or "unknown", uncached_in, cached_in, out_tok, effort=effort)
    )


def _apply_codex_record(
    state: _CodexParseState,
    rec: dict[str, Any],
    *,
    fallback_mtime: float,
) -> None:
    payload = rec.get("payload")
    if not isinstance(payload, dict):
        return
    rec_type = str(rec.get("type") or "").strip().lower()
    if rec_type in {"turn_context", "session_meta"}:
        if state.project is None and not state.events and isinstance(payload.get("cwd"), str):
            state.project = _extract_project_from_text(payload["cwd"])
        if isinstance(payload.get("model"), str) and payload["model"].strip():
            state.active_model = payload["model"].strip()
        extracted_effort = extract_codex_payload_effort(payload)
        if extracted_effort is not None:
            state.active_effort = extracted_effort
        return
    if rec_type == "event_msg":
        _apply_codex_event_msg(state, payload, rec.get("timestamp"), fallback_mtime=fallback_mtime)
        return
    if rec_type == "response_item":
        if state.user_msg_locked or state.events:
            return
        if str(payload.get("role") or "").strip().lower() == "user":
            _apply_codex_attribution(state, _extract_text(payload.get("content")))
        return
    if rec_type == "token_usage_record":
        _apply_codex_token_usage(state, payload, rec.get("timestamp"))


def parse_codex_session(path: Path, *, fallback_mtime: float = 0.0) -> ParsedCodexSession:
    """Parse attribution, normalized token turns, and latest rate limits from one Codex JSONL."""
    state = _CodexParseState()
    bytes_read = 0
    try:
        with path.open("rb") as handle:
            for raw_bytes in handle:
                bytes_read += len(raw_bytes)
                if bytes_read > MAX_CODEX_SESSION_BYTES:
                    break
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict):
                    _apply_codex_record(state, rec, fallback_mtime=fallback_mtime)
    except OSError as exc:
        logger.debug("Unable to read Codex session %s: %s", path, exc)
        return ParsedCodexSession(ParsedUsageTranscript(None, None, None, None, None, ()), None)

    tr = ParsedUsageTranscript(
        state.crew_id,
        state.ticket_key,
        state.project,
        state.min_ts,
        state.max_ts,
        tuple(state.events),
    )
    return ParsedCodexSession(transcript=tr, rate_limits=state.latest_rl)


def get_cached_codex_session(path: Path) -> ParsedCodexSession | None:
    """Return stat-keyed cached Codex session telemetry and rate limits for ``path``."""
    try:
        st = path.stat()
    except OSError:
        return None
    cache_key = path.resolve()
    with _CODEX_CACHE_LOCK:
        cached = _CODEX_CACHE.get(cache_key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    parsed = parse_codex_session(path, fallback_mtime=st.st_mtime)
    with _CODEX_CACHE_LOCK:
        if len(_CODEX_CACHE) >= MAX_CODEX_CACHE_ENTRIES:
            _CODEX_CACHE.pop(next(iter(_CODEX_CACHE)), None)
        _CODEX_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, parsed)
    return parsed


def discover_safe_codex_session_files(sessions_dir: Path) -> list[tuple[float, Path]]:
    """Discover symlink-safe Codex session `.jsonl` files sorted newest-mtime first."""
    root_raw = sessions_dir.expanduser()
    if root_raw.is_symlink() or not root_raw.is_dir():
        return []
    try:
        root = root_raw.resolve(strict=True)
    except OSError:
        return []
    candidates: list[tuple[float, Path]] = []
    seen: set[Path] = set()
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            entries = list(cur.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if depth < MAX_CODEX_WALK_DEPTH:
                    stack.append((entry, depth + 1))
            elif entry.is_file() and entry.suffix.lower() == ".jsonl":
                try:
                    resolved = entry.resolve(strict=True)
                    if not resolved.is_relative_to(root) or resolved in seen:
                        continue
                    candidates.append((resolved.stat().st_mtime, resolved))
                    seen.add(resolved)
                except OSError:
                    continue
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[:MAX_CODEX_SESSION_FILES]


def collect_codex_usage_and_quotas(
    settings: DashboardSettings, window_start_ts: float
) -> tuple[list[ParsedUsageTranscript], CodexRateLimitSnapshot | None]:
    """Return in-window Codex transcripts and the most recent valid Codex rate-limit snapshot."""
    transcripts: list[ParsedUsageTranscript] = []
    best_rl: CodexRateLimitSnapshot | None = None
    fallback_scanned = 0
    for mtime, path in discover_safe_codex_session_files(settings.codex_sessions_dir):
        in_window = mtime >= window_start_ts - 60.0
        if not in_window:
            if best_rl is not None or fallback_scanned >= MAX_RATE_LIMIT_FALLBACK_FILES:
                break
            fallback_scanned += 1
        parsed = get_cached_codex_session(path)
        if parsed is None:
            continue
        if in_window and parsed.transcript.events:
            transcripts.append(parsed.transcript)
        if parsed.rate_limits and (best_rl is None or parsed.rate_limits.ts > best_rl.ts):
            best_rl = parsed.rate_limits
    return transcripts, best_rl
