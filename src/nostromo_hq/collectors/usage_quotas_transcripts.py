"""Symlink-safe, stat-cached transcript scanner for Usage & Quotas (TKT-0219)."""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nostromo_hq.collectors.timeline_helpers import (
    _extract_crew_from_text,
    _extract_ticket_from_text,
    _normalize_ticket_key,
    _parse_iso_dt,
    _parse_non_negative_int,
)
from nostromo_hq.config import DEFAULT_IDE_BRAIN_DIR, DEFAULT_TRANSCRIPTS_DIR, DashboardSettings

logger = logging.getLogger(__name__)

MAX_TRANSCRIPT_FILES = 1500
MAX_TRANSCRIPT_BYTES = 32 * 1024 * 1024
MAX_TRANSCRIPT_CACHE_ENTRIES = 2048

_PROJECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bProject\s*:\s*`?([A-Za-z0-9][A-Za-z0-9._-]*)`?", re.IGNORECASE),
    re.compile(r"nostromo-worktrees/([A-Za-z0-9][A-Za-z0-9._-]*)/"),
    re.compile(r"/workspace/([A-Za-z0-9][A-Za-z0-9._-]*)(?:/|\b)"),
)

_USAGE_TRANSCRIPT_CACHE_LOCK = threading.Lock()
_USAGE_TRANSCRIPT_CACHE: dict[Path, tuple[int, int, ParsedUsageTranscript]] = {}


@dataclass(frozen=True)
class ModelTokenEvent:
    """Single LLM planner response token reading."""

    ts: float
    model: str
    input_tokens: int
    cache_read_tokens: int
    output_tokens: int
    effort: str | None = None


@dataclass(frozen=True)
class ParsedUsageTranscript:
    """Cached parsed attribution and token events from a single transcript.jsonl."""

    crew_id: str | None
    ticket_key: str | None
    project: str | None
    min_ts: float | None
    max_ts: float | None
    events: tuple[ModelTokenEvent, ...]


def clear_transcript_usage_cache() -> None:
    """Clear the in-memory parsed transcript cache."""
    with _USAGE_TRANSCRIPT_CACHE_LOCK:
        _USAGE_TRANSCRIPT_CACHE.clear()


def _extract_project_from_text(text: str) -> str | None:
    for pattern in _PROJECT_PATTERNS:
        match = pattern.search(text)
        if match:
            candidate = match.group(1).strip()
            if candidate and candidate.lower() not in {"current", "unknown", "none"}:
                return candidate
    return None


def _read_bounded_transcript_steps(path: Path) -> list[dict[str, object]] | None:
    """Read up to MAX_TRANSCRIPT_BYTES of JSON dict lines from ``path``."""
    steps: list[dict[str, object]] = []
    bytes_read = 0
    try:
        with path.open("rb") as handle:
            for raw_bytes in handle:
                bytes_read += len(raw_bytes)
                if bytes_read > MAX_TRANSCRIPT_BYTES:
                    break
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    step = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(step, dict):
                    steps.append(step)
    except OSError as exc:
        logger.debug("Unable to read transcript %s: %s", path, exc)
        return None
    return steps


def _parse_model_token_event(step: dict[str, object], step_type: str) -> ModelTokenEvent | None:
    """Extract a ``ModelTokenEvent`` from a single transcript step when applicable."""
    in_tok = _parse_non_negative_int(step.get("input_tokens"))
    cache_tok = _parse_non_negative_int(step.get("cache_read_tokens"))
    out_tok = _parse_non_negative_int(step.get("output_tokens"))
    raw_model = step.get("model")
    model_str = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else ""

    is_model_turn = step_type == "PLANNER_RESPONSE" or (
        bool(model_str) and (in_tok > 0 or cache_tok > 0 or out_tok > 0)
    )
    if not is_model_turn or (in_tok == 0 and cache_tok == 0 and out_tok == 0 and not model_str):
        return None

    dt = _parse_iso_dt(step.get("created_at")) or _parse_iso_dt(step.get("completed_at"))
    if dt is None:
        return None
    return ModelTokenEvent(
        ts=dt.timestamp(),
        model=model_str or "unknown",
        input_tokens=in_tok,
        cache_read_tokens=cache_tok,
        output_tokens=out_tok,
    )


def parse_usage_transcript(path: Path) -> ParsedUsageTranscript:
    """Parse attribution and per-model token events from one transcript.jsonl safely."""
    steps = _read_bounded_transcript_steps(path)
    if steps is None:
        return ParsedUsageTranscript(None, None, None, None, None, ())

    crew_id: str | None = None
    ticket_key: str | None = None
    project: str | None = None
    events: list[ModelTokenEvent] = []
    min_ts: float | None = None
    max_ts: float | None = None
    attribution_locked = False

    for step in steps:
        step_type = str(step.get("type") or "").strip().upper()
        if not attribution_locked and (step.get("step_index") == 0 or step_type == "USER_INPUT"):
            content = step.get("content")
            if isinstance(content, str) and content.strip():
                crew_id = crew_id or _extract_crew_from_text(content)
                ticket_key = ticket_key or _extract_ticket_from_text(content)
                project = project or _extract_project_from_text(content)
                if step_type == "USER_INPUT":
                    attribution_locked = True

        event = _parse_model_token_event(step, step_type)
        if event is None:
            continue
        min_ts = event.ts if min_ts is None or event.ts < min_ts else min_ts
        max_ts = event.ts if max_ts is None or event.ts > max_ts else max_ts
        events.append(event)

    return ParsedUsageTranscript(
        crew_id=crew_id,
        ticket_key=ticket_key,
        project=project,
        min_ts=min_ts,
        max_ts=max_ts,
        events=tuple(events),
    )


def get_cached_usage_transcript(path: Path) -> ParsedUsageTranscript | None:
    """Return stat-keyed cached transcript summary for ``path``."""
    try:
        st = path.stat()
    except OSError:
        return None
    cache_key = path.resolve()
    with _USAGE_TRANSCRIPT_CACHE_LOCK:
        cached = _USAGE_TRANSCRIPT_CACHE.get(cache_key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

    parsed = parse_usage_transcript(path)
    with _USAGE_TRANSCRIPT_CACHE_LOCK:
        if len(_USAGE_TRANSCRIPT_CACHE) >= MAX_TRANSCRIPT_CACHE_ENTRIES:
            _USAGE_TRANSCRIPT_CACHE.pop(next(iter(_USAGE_TRANSCRIPT_CACHE)), None)
        _USAGE_TRANSCRIPT_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, parsed)
    return parsed


def resolve_transcript_roots(
    settings: DashboardSettings,
    brain_dirs: Sequence[Path] | None = None,
) -> list[Path]:
    """Return deduplicated, non-symlink transcript root directories safely."""
    if brain_dirs is not None:
        raw_roots = list(brain_dirs)
    else:
        ide_dir = settings.ide_brain_dir.expanduser()
        cli_dir = settings.transcripts_dir.expanduser()
        ide_custom = ide_dir != DEFAULT_IDE_BRAIN_DIR.expanduser()
        cli_custom = cli_dir != DEFAULT_TRANSCRIPTS_DIR.expanduser()
        if ide_custom and not cli_custom:
            raw_roots = [ide_dir]
        elif cli_custom and not ide_custom:
            raw_roots = [cli_dir]
        else:
            raw_roots = [cli_dir, ide_dir]

    roots: list[Path] = []
    seen: set[Path] = set()
    for root in raw_roots:
        if root.is_symlink() or not root.is_dir():
            continue
        try:
            resolved = root.resolve(strict=True)
        except OSError:
            continue
        if resolved not in seen:
            seen.add(resolved)
            roots.append(resolved)
    return roots


def discover_safe_transcript_files(
    roots: Sequence[Path],
    window_start_ts: float,
) -> list[Path]:
    """Collect symlink-safe transcript.jsonl files modified after ``window_start_ts``."""
    candidates: list[tuple[float, Path]] = []
    seen_files: set[Path] = set()

    for root in roots:
        try:
            entries = list(root.iterdir())
        except OSError as exc:
            logger.debug("Unable to scan transcript root %s: %s", root, exc)
            continue

        for entry in entries:
            if entry.is_symlink() or not entry.is_dir():
                continue
            sys_gen = entry / ".system_generated"
            if sys_gen.is_symlink() or not sys_gen.is_dir():
                continue
            logs_dir = sys_gen / "logs"
            if logs_dir.is_symlink() or not logs_dir.is_dir():
                continue
            transcript_path = logs_dir / "transcript.jsonl"
            if transcript_path.is_symlink() or not transcript_path.is_file():
                continue
            try:
                resolved = transcript_path.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    continue
                st = resolved.stat()
            except OSError:
                continue
            if st.st_mtime < window_start_ts - 60.0:
                continue
            if resolved in seen_files:
                continue
            seen_files.add(resolved)
            candidates.append((st.st_mtime, resolved))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in candidates[:MAX_TRANSCRIPT_FILES]]


def load_ticket_project_map(settings: DashboardSettings) -> dict[str, str]:
    """Read lightweight ticket_key -> project lookup from crew-state/*.json."""
    mapping: dict[str, str] = {}
    state_dir = settings.crew_state_dir.expanduser()
    if state_dir.is_symlink() or not state_dir.is_dir():
        return mapping
    try:
        entries = list(state_dir.glob("*.json"))
    except OSError:
        return mapping

    for file_path in entries:
        if file_path.is_symlink():
            continue
        try:
            data = json.loads(file_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        tkt = _normalize_ticket_key(data.get("ticket_key") or file_path.stem)
        proj = data.get("project")
        if tkt and isinstance(proj, str) and proj.strip():
            mapping[tkt] = proj.strip()
    return mapping


def build_crew_pool_tokens(bucket: dict[str, object]) -> dict[str, int]:
    """Return non-zero per-pool token totals for a crew sorted descending."""
    raw = (
        ("gemini", int(bucket.get("gemini_tokens", 0) or 0)),  # type: ignore[call-overload]
        ("claude", int(bucket.get("claude_tokens", 0) or 0)),  # type: ignore[call-overload]
        ("openai", int(bucket.get("openai_tokens", 0) or 0)),  # type: ignore[call-overload]
        ("other", int(bucket.get("other_tokens", 0) or 0)),  # type: ignore[call-overload]
    )
    return {
        pool: tokens
        for pool, tokens in sorted(raw, key=lambda item: (-item[1], item[0]))
        if tokens > 0
    }
