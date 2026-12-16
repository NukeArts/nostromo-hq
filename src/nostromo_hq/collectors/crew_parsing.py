"""Crew scalar normalizers, log stream readers, and log-parser re-exports."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors._file_io import read_tail_text
from nostromo_hq.collectors.crew_log_parser import (
    _CANONICAL_ROLE_ORDER,
    _CMD_MAX_CYCLES_RE,
    _CYCLE_MARKER_RE,
    _CYCLE_RESULTS_RE,
    _DEV_STAGE_RE,
    _ESCALATION_RE,
    _LOG_LINE_RE,
    _META_EFFORT_RE,
    _META_MODEL_RE,
    _QA_STAGE_RE,
    _ROLE_ORDER_INDEX,
    _RUNTIME_TAIL_READ_BYTES,
    _STAGE_FINISH_RE,
    _STAGE_RUNTIME_RE,
    _STAGE_START_RE,
    _UI_GRADER_STAGE_RE,
    MAX_FRICTION_SUMMARY_CHARS,
    ParsedCrewLog,
    _apply_crew_log_line,
    _build_friction_summary,
    _classify_stage,
    _close_orphaned_stages,
    _CrewLogParseState,
    _extract_command_max_cycles,
    _extract_runtime_from_message,
    _format_failed_actors,
    _is_recognized_crew_event,
    _LogTimestampTracker,
    _reconstruct_log_ts,
    _sanitize_friction_summary,
    extract_latest_runtime_from_log,
    parse_crew_log,
)
from nostromo_hq.models import CrewSource, StageTimingInfo

logger = logging.getLogger(__name__)

__all__ = [
    "CREW_SLOT_DEFAULT_PORTS",
    "CREW_SLOT_NAMES",
    "DEFAULT_PROC_ROOT",
    "MAX_CONCURRENT_CREWS",
    "MAX_FAILURE_REASON_CHARS",
    "MAX_FRICTION_SUMMARY_CHARS",
    "MAX_LOG_TAIL_CHARS",
    "MAX_LOG_TAIL_LINES",
    "MAX_PARSE_LINE_BYTES",
    "MAX_PARSE_LOG_BYTES",
    "MAX_STATE_FILE_BYTES",
    "MAX_TRACKED_RUNS",
    "ParsedCrewLog",
    "_CANONICAL_ROLE_ORDER",
    "_CMD_MAX_CYCLES_RE",
    "_CYCLE_MARKER_RE",
    "_CYCLE_RESULTS_RE",
    "_CrewLogParseState",
    "_DEV_STAGE_RE",
    "_ESCALATION_RE",
    "_LOG_LINE_RE",
    "_LogTimestampTracker",
    "_META_EFFORT_RE",
    "_META_MODEL_RE",
    "_PARSE_TAIL_FALLBACK_BYTES",
    "_QA_STAGE_RE",
    "_ROLE_ORDER_INDEX",
    "_RUNTIME_TAIL_READ_BYTES",
    "_STAGE_FINISH_RE",
    "_STAGE_RUNTIME_RE",
    "_STAGE_START_RE",
    "_UI_GRADER_STAGE_RE",
    "_apply_crew_log_line",
    "_build_friction_summary",
    "_classify_stage",
    "_close_orphaned_stages",
    "_crew_slot_sort_key",
    "_extract_command_max_cycles",
    "_extract_runtime_from_message",
    "_format_failed_actors",
    "_format_mtime_iso",
    "_is_recognized_crew_event",
    "_is_research_project",
    "_normalize_active_roles",
    "_normalize_source",
    "_now_iso",
    "_parse_active_role_runtimes",
    "_parse_int_strict",
    "_parse_non_negative_int",
    "_parse_optional_str",
    "_parse_port",
    "_parse_positive_int",
    "_parse_stage_timings",
    "_read_log_for_parsing",
    "_read_log_tail",
    "_reconstruct_log_ts",
    "_sanitize_failure_reason",
    "_sanitize_friction_summary",
    "extract_latest_runtime_from_log",
    "parse_crew_log",
]


MAX_TRACKED_RUNS = 25
MAX_CONCURRENT_CREWS = 2
CREW_SLOT_NAMES: tuple[str, ...] = (
    "Crew 1",
    "Crew 2",
    "Crew 3",
    "Crew 4",
    "Crew 5",
    "Crew 6",
)
CREW_SLOT_DEFAULT_PORTS: dict[str, int] = {
    "Crew 1": 18082,
    "Crew 2": 18084,
    "Crew 3": 18086,
    "Crew 4": 18088,
    "Crew 5": 18090,
    "Crew 6": 18092,
}
DEFAULT_PROC_ROOT = Path("/proc")
MAX_STATE_FILE_BYTES = 1 * 1024 * 1024
MAX_LOG_TAIL_LINES = 40
MAX_LOG_TAIL_CHARS = 4000
MAX_PARSE_LOG_BYTES = 32 * 1024 * 1024
MAX_PARSE_LINE_BYTES = 64 * 1024
_PARSE_TAIL_FALLBACK_BYTES = 2 * 1024 * 1024
MAX_FAILURE_REASON_CHARS = 1000
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CREW_SLOT_NUM_RE = re.compile(r"^crew\s+([1-9]\d*)$", re.IGNORECASE)


def _now_iso() -> str:
    """Return local timezone-aware ISO-8601 timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _format_mtime_iso(mtime: float) -> str:
    """Convert a POSIX mtime to a local timezone-aware ISO-8601 timestamp."""
    return datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds")


def _parse_int_strict(value: Any) -> int | None:
    """Return an integer strictly rejecting booleans, floats, and invalid strings."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _parse_positive_int(value: Any) -> int | None:
    """Return a positive integer strictly rejecting booleans and non-positive values."""
    parsed = _parse_int_strict(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def _parse_port(value: Any) -> int | None:
    """Return a valid TCP port number (1..65535), rejecting booleans."""
    parsed = _parse_int_strict(value)
    if parsed is None or parsed < 1 or parsed > 65535:
        return None
    return parsed


def _parse_non_negative_int(value: Any) -> int | None:
    """Return a non-negative integer strictly rejecting booleans and invalid types."""
    parsed = _parse_int_strict(value)
    if parsed is None or parsed < 0:
        return None
    return parsed


def _parse_active_role_runtimes(raw_runtimes: Any) -> dict[str, dict[str, str | None]] | None:
    """Parse per-role active LLM runtime metadata (engine/model/effort) gracefully."""
    if not isinstance(raw_runtimes, dict):
        return None
    parsed: dict[str, dict[str, str | None]] = {}
    for raw_role, raw_info in raw_runtimes.items():
        role = _parse_optional_str(raw_role)
        if not role or not isinstance(raw_info, dict):
            continue
        raw_engine = _parse_optional_str(raw_info.get("engine"))
        engine = raw_engine.lower() if raw_engine else None
        model = _parse_optional_str(raw_info.get("model"))
        raw_effort = _parse_optional_str(raw_info.get("effort"))
        effort = raw_effort.lower() if raw_effort else None
        if engine is None and model is None and effort is None:
            continue
        parsed[role.lower()] = {
            "engine": engine,
            "model": model,
            "effort": effort,
        }
    return parsed or None


def _parse_stage_timings(raw_timings: Any) -> list[StageTimingInfo]:
    """Parse structured stage_timings list from crew-state JSON gracefully."""
    if not isinstance(raw_timings, list):
        return []
    parsed: list[StageTimingInfo] = []
    for item in raw_timings:
        if not isinstance(item, dict):
            continue
        stage = _parse_optional_str(item.get("stage"))
        if not stage:
            continue
        raw_engine = _parse_optional_str(item.get("engine"))
        raw_effort = _parse_optional_str(item.get("effort"))
        parsed.append(
            StageTimingInfo(
                stage=stage,
                started_at=_parse_optional_str(item.get("started_at")),
                finished_at=_parse_optional_str(item.get("finished_at")),
                duration_sec=_parse_non_negative_int(item.get("duration_sec")),
                engine=raw_engine.lower() if raw_engine else None,
                model=_parse_optional_str(item.get("model")),
                effort=raw_effort.lower() if raw_effort else None,
            )
        )
    return parsed


def _parse_optional_str(value: Any) -> str | None:
    """Return a stripped non-empty string or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _is_research_project(project: str | None) -> bool:
    """Return True when project targets the virtual read-only 'research' project."""
    return isinstance(project, str) and project.strip().lower() == "research"


def _normalize_source(value: Any) -> CrewSource:
    """Normalize crew launch source to ui | autopilot | cli (unknown -> cli)."""
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "ui":
            return "ui"
        if lowered == "autopilot":
            return "autopilot"
        if lowered == "cli":
            return "cli"
    return "cli"


def _normalize_active_roles(raw_roles: Any) -> list[str]:
    """Normalize active_roles to lowercase deduplicated canonical pipeline order."""
    if not isinstance(raw_roles, (list, tuple)):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw_roles:
        if not isinstance(item, str):
            continue
        role = item.strip().lower()
        if not role or role in seen:
            continue
        seen.add(role)
        cleaned.append(role)
    cleaned.sort(key=lambda r: (_ROLE_ORDER_INDEX.get(r, 99), r))
    return cleaned


def _crew_slot_sort_key(crew_id: str | None) -> int:
    """Return integer sort key for Crew slot labels (Crew 1 -> 1, Crew 2 -> 2, unknown -> 999)."""
    if not crew_id:
        return 999
    match = _CREW_SLOT_NUM_RE.match(crew_id.strip())
    return int(match.group(1)) if match else 999


def _read_log_tail(log_path: Path) -> str:
    """Read the last lines of a crew run log file safely via a bounded EOF seek."""
    if not log_path.is_file():
        return ""
    try:
        text = read_tail_text(log_path, MAX_LOG_TAIL_CHARS * 4 + 4096)
    except OSError as exc:
        logger.warning("Failed to read crew log %s: %s", log_path, exc)
        return ""

    lines = text.splitlines()
    if len(lines) > MAX_LOG_TAIL_LINES:
        lines = lines[-MAX_LOG_TAIL_LINES:]
    tail = "\n".join(lines)
    if len(tail) > MAX_LOG_TAIL_CHARS:
        tail = tail[-MAX_LOG_TAIL_CHARS:]
    return tail


def _scan_log_stream(
    handle: Any,
    byte_budget: int,
    matched_lines: list[str],
    *,
    max_line_bytes: int,
) -> None:
    """Read up to byte_budget bytes from handle and collect recognized crew events."""
    bytes_read = 0
    skipping_oversized = False
    while bytes_read < byte_budget:
        remaining = byte_budget - bytes_read
        chunk_limit = min(max_line_bytes, remaining)
        raw_line = handle.readline(chunk_limit)
        if not raw_line:
            break
        bytes_read += len(raw_line)
        ended_line = raw_line.endswith(b"\n")
        if skipping_oversized:
            if ended_line:
                skipping_oversized = False
            continue
        if not ended_line and len(raw_line) == chunk_limit:
            if chunk_limit == max_line_bytes:
                skipping_oversized = True
                continue
            break
        if (
            len(raw_line) >= 16
            and raw_line[2:3] == b":"
            and raw_line[5:6] == b":"
            and 48 <= raw_line[0] <= 57
        ):
            decoded = raw_line.rstrip(b"\r\n").decode("utf-8", errors="replace")
            if _is_recognized_crew_event(decoded):
                matched_lines.append(decoded)


def _read_log_for_parsing(
    log_path: Path,
    *,
    max_log_bytes: int | None = None,
    tail_fallback_bytes: int | None = None,
    max_line_bytes: int | None = None,
) -> str:
    """Stream crew log line-by-line up to MAX_PARSE_LOG_BYTES, retaining recognized events."""
    if not log_path.is_file():
        return ""

    matched_lines: list[str] = []
    try:
        size = log_path.stat().st_size
        effective_max_log = MAX_PARSE_LOG_BYTES if max_log_bytes is None else max_log_bytes
        effective_tail_fallback = (
            _PARSE_TAIL_FALLBACK_BYTES if tail_fallback_bytes is None else tail_fallback_bytes
        )
        effective_max_line = MAX_PARSE_LINE_BYTES if max_line_bytes is None else max_line_bytes
        with log_path.open("rb") as handle:
            if size <= effective_max_log:
                _scan_log_stream(
                    handle,
                    effective_max_log,
                    matched_lines,
                    max_line_bytes=effective_max_line,
                )
            else:
                head_budget = effective_max_log - effective_tail_fallback
                _scan_log_stream(
                    handle,
                    head_budget,
                    matched_lines,
                    max_line_bytes=effective_max_line,
                )
                tail_start = max(head_budget, size - effective_tail_fallback)
                handle.seek(tail_start)
                while True:
                    discard = handle.readline(effective_max_line)
                    if not discard or discard.endswith(b"\n"):
                        break
                _scan_log_stream(
                    handle,
                    effective_tail_fallback,
                    matched_lines,
                    max_line_bytes=effective_max_line,
                )
    except OSError as exc:
        logger.warning("Failed to read crew log for parsing %s: %s", log_path, exc)
        return ""
    return "\n".join(matched_lines)


def _sanitize_failure_reason(value: Any) -> str | None:
    """Normalize failure_reason into clean single-line prose capped at MAX_FAILURE_REASON_CHARS."""
    if not isinstance(value, str):
        return None
    stripped = _CONTROL_CHARS_RE.sub("", value)
    cleaned = " ".join(
        stripped.replace("\r", " ").replace("\n", " ").replace("\t", " ").split()
    ).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_FAILURE_REASON_CHARS:
        return cleaned[: MAX_FAILURE_REASON_CHARS - 1].rstrip() + "…"
    return cleaned
