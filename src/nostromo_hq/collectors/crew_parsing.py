"""Crew log parser, scalar normalizers, and stage history synthesizer."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from nostromo_hq.models import (
    CrewPipelineStep,
    CrewRunStatus,
    CrewSource,
    CrewStageStep,
    StageTimingInfo,
)

logger = logging.getLogger(__name__)


def _effective_limit(name: str, default: int) -> int:
    import sys

    mod = sys.modules.get("nostromo_hq.collectors.crew")
    return getattr(mod, name, default) if mod is not None else default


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
MAX_FRICTION_SUMMARY_CHARS = 140
MAX_FAILURE_REASON_CHARS = 1000
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_CANONICAL_ROLE_ORDER: tuple[str, ...] = ("boss", "ui-designer", "dev", "qa", "ui-grader")
_ROLE_ORDER_INDEX: dict[str, int] = {role: idx for idx, role in enumerate(_CANONICAL_ROLE_ORDER)}
_CREW_SLOT_NUM_RE = re.compile(r"^crew\s+([1-9]\d*)$", re.IGNORECASE)

_LOG_LINE_RE = re.compile(
    r"^(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})\s+"
    r"\[(?P<level>INFO|WARNING|ERROR)\]\s+(?P<msg>.*)$"
)
_STAGE_START_RE = re.compile(r"^==>\s+Starting\s+(?P<stage>[A-Z0-9-]+)(?:\s+in\s+.+)?$")
_STAGE_RUNTIME_RE = re.compile(
    r"\bvia\s+(?P<engine>AGY|CODEX)\s*\((?P<meta>[^)]*)\)",
    re.IGNORECASE,
)
_META_MODEL_RE = re.compile(r"\bModel=([^,)\s]+)", re.IGNORECASE)
_META_EFFORT_RE = re.compile(r"\bEffort=([^,)\s]+)", re.IGNORECASE)
_RUNTIME_TAIL_READ_BYTES = 64 * 1024
_STAGE_FINISH_RE = re.compile(r"^<==\s+Finished\s+(?P<stage>[A-Z0-9-]+)\s+\(exit=(?P<rc>-?\d+)\)$")
_CYCLE_MARKER_RE = re.compile(r"^---\s+Cycle\s+(?P<cycle>[1-9]\d*)/(?P<max_cycles>[1-9]\d*)\s+---$")
_CYCLE_RESULTS_RE = re.compile(
    r"^Cycle\s+(?P<cycle>[1-9]\d*)\s+results\s+->\s+"
    r"QA:\s+(?P<qa>True|False)\s+\|\s+UI Grader:\s+(?P<ui>True|False)$"
)
_ESCALATION_RE = re.compile(
    r"^Max fix cycles\s+\((?P<max_cycles>[1-9]\d*)\)\s+reached without full PASS(?:\..*)?$"
)
_CMD_MAX_CYCLES_RE = re.compile(r"(?:^|\s)--max-cycles(?:=|\s+)([1-9]\d*)(?:\s|$)")

_DEV_STAGE_RE = re.compile(r"^DEV-C([1-9]\d*)$")
_QA_STAGE_RE = re.compile(r"^QA-C([1-9]\d*)$")
_UI_GRADER_STAGE_RE = re.compile(r"^UI-GRADER-C([1-9]\d*)$")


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
        parsed.append(
            StageTimingInfo(
                stage=stage,
                started_at=_parse_optional_str(item.get("started_at")),
                finished_at=_parse_optional_str(item.get("finished_at")),
                duration_sec=_parse_non_negative_int(item.get("duration_sec")),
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
    if match:
        return int(match.group(1))
    return 999


def _read_log_tail(log_path: Path) -> str:
    """Read the last lines of a crew run log file safely."""
    if not log_path.is_file():
        return ""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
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


def _is_recognized_crew_event(line: str) -> bool:
    """Return True if line is a valid anchored nostromo-crew lifecycle marker."""
    line_match = _LOG_LINE_RE.match(line)
    if not line_match:
        return False
    level = line_match.group("level")
    msg = line_match.group("msg").strip()
    if level == "INFO":
        if _CYCLE_MARKER_RE.match(msg) or _CYCLE_RESULTS_RE.match(msg):
            return True
        start_match = _STAGE_START_RE.match(msg)
        if start_match and _classify_stage(start_match.group("stage")) is not None:
            return True
        finish_match = _STAGE_FINISH_RE.match(msg)
        return bool(finish_match and _classify_stage(finish_match.group("stage")) is not None)
    if level == "ERROR":
        return bool(_ESCALATION_RE.match(msg))
    return False


def _read_log_for_parsing(log_path: Path) -> str:
    """Stream crew log line-by-line up to MAX_PARSE_LOG_BYTES, retaining recognized events."""
    if not log_path.is_file():
        return ""

    matched_lines: list[str] = []

    def _scan_stream(handle: Any, byte_budget: int) -> None:
        bytes_read = 0
        skipping_oversized = False
        while bytes_read < byte_budget:
            remaining = byte_budget - bytes_read
            chunk_limit = min(MAX_PARSE_LINE_BYTES, remaining)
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
                if chunk_limit == MAX_PARSE_LINE_BYTES:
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

    try:
        size = log_path.stat().st_size
        max_log_bytes = _effective_limit("MAX_PARSE_LOG_BYTES", MAX_PARSE_LOG_BYTES)
        tail_fallback = _effective_limit("_PARSE_TAIL_FALLBACK_BYTES", _PARSE_TAIL_FALLBACK_BYTES)
        max_line_bytes = _effective_limit("MAX_PARSE_LINE_BYTES", MAX_PARSE_LINE_BYTES)
        with log_path.open("rb") as handle:
            if size <= max_log_bytes:
                _scan_stream(handle, max_log_bytes)
            else:
                head_budget = max_log_bytes - tail_fallback
                _scan_stream(handle, head_budget)
                tail_start = max(head_budget, size - tail_fallback)
                handle.seek(tail_start)
                # Discard partial line at the seek boundary before scanning tail.
                while True:
                    discard = handle.readline(max_line_bytes)
                    if not discard or discard.endswith(b"\n"):
                        break
                _scan_stream(handle, tail_fallback)
    except OSError as exc:
        logger.warning("Failed to read crew log for parsing %s: %s", log_path, exc)
        return ""
    return "\n".join(matched_lines)


def _classify_stage(stage: str) -> tuple[str, CrewPipelineStep, int | None] | None:
    """Map an exact nostromo-crew stage token to (role, pipeline_step, cycle)."""
    if stage in {"BOSS-PLAN", "RESEARCH"}:
        return ("boss", "boss", None)
    if stage == "UI-DESIGNER":
        return ("ui-designer", "design", None)
    if stage == "BOSS-SHIP":
        return ("boss", "ship", None)

    dev_match = _DEV_STAGE_RE.match(stage)
    if dev_match:
        return ("dev", "dev", int(dev_match.group(1)))

    qa_match = _QA_STAGE_RE.match(stage)
    if qa_match:
        return ("qa", "verify", int(qa_match.group(1)))

    ui_match = _UI_GRADER_STAGE_RE.match(stage)
    if ui_match:
        return ("ui-grader", "verify", int(ui_match.group(1)))

    return None


def _extract_command_max_cycles(command: str) -> int | None:
    """Extract --max-cycles integer from a launch command string if present."""
    match = _CMD_MAX_CYCLES_RE.search(command)
    if match:
        return int(match.group(1))
    return None


def _sanitize_friction_summary(summary: str | None) -> str | None:
    """Guarantee a concise single-line friction summary <= 140 chars."""
    if not summary:
        return None
    cleaned = " ".join(summary.replace("\r", " ").replace("\n", " ").split()).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_FRICTION_SUMMARY_CHARS:
        return cleaned[: MAX_FRICTION_SUMMARY_CHARS - 1].rstrip() + "…"
    return cleaned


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


def _format_failed_actors(qa_ok: bool, ui_ok: bool, *, skip_ui: bool) -> str:
    """Format which verifier(s) failed a cycle."""
    qa_failed = not qa_ok
    ui_failed = (not ui_ok) and (not skip_ui)
    if qa_failed and ui_failed:
        return "QA & UI Grader"
    if qa_failed:
        return "QA"
    if not ui_ok:
        return "UI Grader"
    return "Verification"


def _extract_runtime_from_message(msg: str) -> tuple[str | None, str | None, str | None]:
    """Extract (engine, model, effort) from a `==> Starting ... via AGY|CODEX (...)` line."""
    rt_match = _STAGE_RUNTIME_RE.search(msg)
    if not rt_match:
        return (None, None, None)
    engine = rt_match.group("engine").strip().lower()
    meta = rt_match.group("meta")
    m_match = _META_MODEL_RE.search(meta)
    e_match = _META_EFFORT_RE.search(meta)
    model = m_match.group(1).strip() if m_match else None
    effort = e_match.group(1).strip().lower() if e_match else None
    return (engine, model, effort)


def extract_latest_runtime_from_log(log_path: Path) -> tuple[str | None, str | None, str | None]:
    """Read tail of a crew log safely to backfill (engine, model, effort) for running crews."""
    try:
        if log_path.is_symlink() or not log_path.is_file():
            return (None, None, None)
        size = log_path.stat().st_size
        with log_path.open("rb") as handle:
            if size > _RUNTIME_TAIL_READ_BYTES:
                handle.seek(size - _RUNTIME_TAIL_READ_BYTES)
            raw = handle.read(_RUNTIME_TAIL_READ_BYTES)
    except OSError:
        return (None, None, None)

    text = raw.decode("utf-8", errors="replace")
    for raw_line in reversed(text.splitlines()):
        if "==> Starting " not in raw_line or " via " not in raw_line:
            continue
        engine, model, effort = _extract_runtime_from_message(raw_line)
        if engine or model or effort:
            return (engine, model, effort)
    return (None, None, None)


@dataclass
class ParsedCrewLog:
    """Structured stage progress and friction summary parsed from a crew log."""

    current_cycle: int | None = None
    max_cycles: int = 3
    active_roles: list[str] = field(default_factory=list)
    current_stage: str | None = None
    stage_started_at: str | None = None
    stage_history: list[CrewStageStep] = field(default_factory=list)
    friction_summary: str | None = None
    active_engine: str | None = None
    active_model: str | None = None
    active_effort: str | None = None


def parse_crew_log(
    log_text: str,
    *,
    started_at: str | None = None,
    run_status: CrewRunStatus = "running",
    run_exit_code: int | None = None,
    skip_ui: bool = False,
    max_cycles: int | None = None,
    command: str = "",
) -> ParsedCrewLog:
    """Parse full nostromo-crew structured logs into stage history, active roles & friction."""
    resolved_max_cycles = (
        max_cycles
        if max_cycles is not None and max_cycles >= 1
        else (_extract_command_max_cycles(command) or 3)
    )

    base_dt: datetime | None = None
    if started_at:
        try:
            base_dt = datetime.fromisoformat(started_at)
        except ValueError:
            base_dt = None

    current_date = base_dt.date() if base_dt is not None else None
    tzinfo = base_dt.tzinfo if base_dt is not None else None
    prev_dt: datetime | None = base_dt
    has_parsed_timestamp = False

    def _reconstruct_ts(hour: int, minute: int, second: int) -> str | None:
        nonlocal current_date, prev_dt, has_parsed_timestamp
        if current_date is None:
            return None
        parsed_time = time(hour=hour, minute=minute, second=second)
        candidate = datetime.combine(current_date, parsed_time, tzinfo=tzinfo)
        if prev_dt is not None:
            delta_sec = (candidate - prev_dt).total_seconds()
            if not has_parsed_timestamp and delta_sec > 43200:
                # Launch timestamp crossed midnight just after the first log line flushed.
                current_date = current_date - timedelta(days=1)
                candidate = datetime.combine(current_date, parsed_time, tzinfo=tzinfo)
            elif delta_sec < -1800:
                # Clock wrapped past midnight relative to previous timestamp.
                current_date = current_date + timedelta(days=1)
                candidate = datetime.combine(current_date, parsed_time, tzinfo=tzinfo)
        has_parsed_timestamp = True
        if prev_dt is None or candidate >= prev_dt:
            prev_dt = candidate
        return candidate.isoformat(timespec="seconds")

    stage_history: list[CrewStageStep] = []
    open_stages: dict[str, CrewStageStep] = {}
    current_cycle: int | None = None
    cycle_results: dict[int, tuple[bool, bool]] = {}
    escalated = False
    escalated_max_cycles: int | None = None
    abort_exit_stage: tuple[str, int] | None = None
    active_engine: str | None = None
    active_model: str | None = None
    active_effort: str | None = None

    for raw_line in log_text.splitlines():
        line_match = _LOG_LINE_RE.match(raw_line)
        if not line_match:
            continue

        hour = int(line_match.group("hour"))
        minute = int(line_match.group("minute"))
        second = int(line_match.group("second"))
        if hour > 23 or minute > 59 or second > 59:
            continue

        level = line_match.group("level")
        msg = line_match.group("msg").strip()

        if level == "INFO":
            cycle_match = _CYCLE_MARKER_RE.match(msg)
            if cycle_match:
                _reconstruct_ts(hour, minute, second)
                current_cycle = int(cycle_match.group("cycle"))
                resolved_max_cycles = int(cycle_match.group("max_cycles"))
                continue

            start_match = _STAGE_START_RE.match(msg)
            if start_match:
                rt_engine, rt_model, rt_effort = _extract_runtime_from_message(msg)
                if rt_engine:
                    active_engine = rt_engine
                if rt_model:
                    active_model = rt_model
                if rt_effort:
                    active_effort = rt_effort
                stage_token = start_match.group("stage")
                classified = _classify_stage(stage_token)
                if classified is None:
                    continue
                ts_iso = _reconstruct_ts(hour, minute, second)
                role, step_name, cycle_num = classified
                if cycle_num is not None:
                    current_cycle = max(current_cycle or 0, cycle_num)
                step_entry = CrewStageStep(
                    stage=stage_token,
                    role=role,
                    step=step_name,
                    cycle=cycle_num,
                    status="running",
                    started_at=ts_iso,
                )
                stage_history.append(step_entry)
                open_stages[stage_token] = step_entry
                continue

            finish_match = _STAGE_FINISH_RE.match(msg)
            if finish_match:
                stage_token = finish_match.group("stage")
                rc = int(finish_match.group("rc"))
                classified = _classify_stage(stage_token)
                if classified is None:
                    continue
                ts_iso = _reconstruct_ts(hour, minute, second)
                role, step_name, cycle_num = classified
                if cycle_num is not None:
                    current_cycle = max(current_cycle or 0, cycle_num)
                step_entry = open_stages.pop(stage_token, None)
                if step_entry is None:
                    step_entry = CrewStageStep(
                        stage=stage_token,
                        role=role,
                        step=step_name,
                        cycle=cycle_num,
                        status="running",
                    )
                    stage_history.append(step_entry)
                step_entry.exit_code = rc
                step_entry.finished_at = ts_iso
                if rc != 0:
                    step_entry.status = "failed"
                    if step_name != "verify":
                        abort_exit_stage = (stage_token, rc)
                elif step_name == "verify":
                    # Wait for `Cycle X results -> ...` before marking passed/failed.
                    step_entry.status = "completed"
                else:
                    step_entry.status = "passed"
                continue

            results_match = _CYCLE_RESULTS_RE.match(msg)
            if results_match:
                _reconstruct_ts(hour, minute, second)
                res_cycle = int(results_match.group("cycle"))
                qa_ok = results_match.group("qa") == "True"
                ui_ok = results_match.group("ui") == "True"
                current_cycle = max(current_cycle or 0, res_cycle)
                cycle_results[res_cycle] = (qa_ok, ui_ok)

                qa_stage_name = f"QA-C{res_cycle}"
                for entry in reversed(stage_history):
                    if entry.stage == qa_stage_name:
                        entry.verdict = "pass" if qa_ok else "fail"
                        entry.status = "passed" if qa_ok else "failed"
                        open_stages.pop(qa_stage_name, None)
                        break

                ui_stage_name = f"UI-GRADER-C{res_cycle}"
                for entry in reversed(stage_history):
                    if entry.stage == ui_stage_name:
                        entry.verdict = "pass" if ui_ok else "fail"
                        entry.status = "passed" if ui_ok else "failed"
                        open_stages.pop(ui_stage_name, None)
                        break
                continue

        elif level == "ERROR":
            esc_match = _ESCALATION_RE.match(msg)
            if esc_match:
                _reconstruct_ts(hour, minute, second)
                escalated = True
                escalated_max_cycles = int(esc_match.group("max_cycles"))
                resolved_max_cycles = escalated_max_cycles
                continue

    crashed_stages: list[str] = []
    active_roles: list[str] = []
    current_stage: str | None = None
    stage_started_at: str | None = None

    if run_status != "running":
        for entry in stage_history:
            if entry.status == "running":
                if run_status == "failed":
                    entry.status = "failed"
                    if entry.stage not in crashed_stages:
                        crashed_stages.append(entry.stage)
                else:
                    entry.status = "passed"
        open_stages.clear()
        if stage_history:
            current_stage = stage_history[-1].stage
            stage_started_at = stage_history[-1].started_at
    else:
        open_entry_ids = {id(entry) for entry in open_stages.values()}
        open_entries_in_history = [entry for entry in stage_history if id(entry) in open_entry_ids]
        if open_entries_in_history:
            stage_started_at = open_entries_in_history[-1].started_at
            sorted_active = sorted(
                open_entries_in_history,
                key=lambda item: _ROLE_ORDER_INDEX.get(item.role, 99),
            )
            seen_roles: set[str] = set()
            unique_stage_tokens: list[str] = []
            for item in sorted_active:
                if item.role not in seen_roles:
                    seen_roles.add(item.role)
                    active_roles.append(item.role)
                if item.stage not in unique_stage_tokens:
                    unique_stage_tokens.append(item.stage)
            current_stage = " + ".join(unique_stage_tokens)
        elif stage_history:
            current_stage = stage_history[-1].stage
            stage_started_at = stage_history[-1].started_at

    crashed_stage = " + ".join(crashed_stages) if crashed_stages else None

    # Compute concise single-line friction_summary
    failed_cycles = [
        (c, qa_ok, ui_ok)
        for c, (qa_ok, ui_ok) in sorted(cycle_results.items())
        if not (qa_ok and ui_ok)
    ]
    passed_cycles = [c for c, (qa_ok, ui_ok) in sorted(cycle_results.items()) if qa_ok and ui_ok]

    raw_friction: str | None = None
    if escalated:
        mc = escalated_max_cycles or resolved_max_cycles
        if failed_cycles:
            last_c, qa_ok, ui_ok = failed_cycles[-1]
            actors = _format_failed_actors(qa_ok, ui_ok, skip_ui=skip_ui)
            raw_friction = f"Escalated ({last_c}/{mc}): {actors} failed Cycle {last_c}"
        else:
            raw_friction = f"Escalated ({mc}/{mc}): max fix cycles reached without full PASS"
    elif abort_exit_stage is not None:
        stage_tok, rc = abort_exit_stage
        raw_friction = f"Aborted: {stage_tok} exited with code {rc}"
    elif run_status == "failed" and crashed_stage:
        if run_exit_code is not None:
            raw_friction = f"Aborted: {crashed_stage} exited with code {run_exit_code}"
        else:
            raw_friction = f"Aborted: {crashed_stage} terminated unexpectedly"
    elif failed_cycles:
        last_c, qa_ok, ui_ok = failed_cycles[-1]
        actors = _format_failed_actors(qa_ok, ui_ok, skip_ui=skip_ui)
        mc = resolved_max_cycles
        if run_status != "failed" and passed_cycles and passed_cycles[-1] > last_c:
            resolved_c = passed_cycles[-1]
            raw_friction = (
                f"Fix loop {resolved_c}/{mc}: {actors} failed Cycle {last_c} "
                f"→ resolved in Cycle {resolved_c}"
            )
        elif run_status == "running":
            display_c = (
                current_cycle
                if (current_cycle is not None and current_cycle > last_c)
                else min(last_c + 1, mc)
            )
            if "dev" in active_roles:
                raw_friction = (
                    f"Fix loop {display_c}/{mc}: {actors} failed Cycle {last_c} → Dev fixing"
                )
            elif "qa" in active_roles or "ui-grader" in active_roles:
                raw_friction = (
                    f"Fix loop {display_c}/{mc}: {actors} failed Cycle {last_c} → re-verifying"
                )
            else:
                raw_friction = f"Fix loop {display_c}/{mc}: {actors} failed Cycle {last_c}"
        elif run_status == "succeeded":
            resolved_c = (
                current_cycle
                if (current_cycle is not None and current_cycle > last_c)
                else last_c + 1
            )
            raw_friction = (
                f"Fix loop {resolved_c}/{mc}: {actors} failed Cycle {last_c} "
                f"→ resolved in Cycle {resolved_c}"
            )
        elif last_c >= mc and not (passed_cycles and passed_cycles[-1] > last_c):
            raw_friction = f"Escalated ({last_c}/{mc}): {actors} failed Cycle {last_c}"
        elif run_exit_code is not None:
            raw_friction = f"Aborted: crew exited with code {run_exit_code}"
        else:
            raw_friction = "Crew run failed"
    elif run_status == "failed":
        if run_exit_code is not None:
            raw_friction = f"Crew exited with code {run_exit_code}"
        else:
            raw_friction = "Crew run failed"

    return ParsedCrewLog(
        current_cycle=current_cycle,
        max_cycles=resolved_max_cycles,
        active_roles=active_roles,
        current_stage=current_stage,
        stage_started_at=stage_started_at,
        stage_history=stage_history,
        friction_summary=_sanitize_friction_summary(raw_friction),
        active_engine=active_engine,
        active_model=active_model,
        active_effort=active_effort,
    )
