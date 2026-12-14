"""Structured nostromo-crew log event parser and friction summary builder."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path

from nostromo_hq.models import CrewPipelineStep, CrewRunStatus, CrewStageStep

MAX_FRICTION_SUMMARY_CHARS = 140
_CANONICAL_ROLE_ORDER: tuple[str, ...] = ("boss", "ui-designer", "dev", "qa", "ui-grader")
_ROLE_ORDER_INDEX: dict[str, int] = {role: idx for idx, role in enumerate(_CANONICAL_ROLE_ORDER)}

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


def _classify_stage(stage: str) -> tuple[str, CrewPipelineStep, int | None] | None:
    """Map an exact nostromo-crew stage token to (role, pipeline_step, cycle)."""
    if stage in {"BOSS-PLAN", "RESEARCH"}:
        return ("boss", "boss", None)
    if stage == "UI-DESIGNER":
        return ("ui-designer", "design", None)
    if stage == "BOSS-SHIP":
        return ("boss", "ship", None)
    if dev_match := _DEV_STAGE_RE.match(stage):
        return ("dev", "dev", int(dev_match.group(1)))
    if qa_match := _QA_STAGE_RE.match(stage):
        return ("qa", "verify", int(qa_match.group(1)))
    if ui_match := _UI_GRADER_STAGE_RE.match(stage):
        return ("ui-grader", "verify", int(ui_match.group(1)))
    return None


def _extract_command_max_cycles(command: str) -> int | None:
    """Extract --max-cycles integer from a launch command string if present."""
    match = _CMD_MAX_CYCLES_RE.search(command)
    return int(match.group(1)) if match else None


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


@dataclass
class _LogTimestampTracker:
    """Reconstruct ISO-8601 timestamps from HH:MM:SS log lines across midnight wraps."""

    current_date: date | None = None
    tzinfo: tzinfo | None = None
    prev_dt: datetime | None = None
    has_parsed_timestamp: bool = False

    @classmethod
    def from_started_at(cls, started_at: str | None) -> _LogTimestampTracker:
        base_dt: datetime | None = None
        if started_at:
            try:
                base_dt = datetime.fromisoformat(started_at)
            except ValueError:
                base_dt = None
        if base_dt is None:
            return cls()
        return cls(current_date=base_dt.date(), tzinfo=base_dt.tzinfo, prev_dt=base_dt)

    def reconstruct(self, hour: int, minute: int, second: int) -> str | None:
        if self.current_date is None:
            return None
        parsed_time = time(hour=hour, minute=minute, second=second)
        candidate = datetime.combine(self.current_date, parsed_time, tzinfo=self.tzinfo)
        if self.prev_dt is not None:
            delta_sec = (candidate - self.prev_dt).total_seconds()
            if not self.has_parsed_timestamp and delta_sec > 43200:
                self.current_date = self.current_date - timedelta(days=1)
                candidate = datetime.combine(self.current_date, parsed_time, tzinfo=self.tzinfo)
            elif delta_sec < -1800:
                self.current_date = self.current_date + timedelta(days=1)
                candidate = datetime.combine(self.current_date, parsed_time, tzinfo=self.tzinfo)
        self.has_parsed_timestamp = True
        if self.prev_dt is None or candidate >= self.prev_dt:
            self.prev_dt = candidate
        return candidate.isoformat(timespec="seconds")


@dataclass
class _CrewLogParseState:
    """Mutable accumulator populated while streaming nostromo-crew log lines."""

    max_cycles: int
    ts_tracker: _LogTimestampTracker
    stage_history: list[CrewStageStep] = field(default_factory=list)
    open_stages: dict[str, CrewStageStep] = field(default_factory=dict)
    current_cycle: int | None = None
    cycle_results: dict[int, tuple[bool, bool]] = field(default_factory=dict)
    escalated: bool = False
    escalated_max_cycles: int | None = None
    abort_exit_stage: tuple[str, int] | None = None
    active_engine: str | None = None
    active_model: str | None = None
    active_effort: str | None = None


def _reconstruct_log_ts(
    tracker: _LogTimestampTracker,
    hour: int,
    minute: int,
    second: int,
) -> str | None:
    """Reconstruct an ISO-8601 timestamp using the tracker's rolling date state."""
    return tracker.reconstruct(hour, minute, second)


def _apply_stage_start(
    state: _CrewLogParseState,
    msg: str,
    stage_token: str,
    hour: int,
    minute: int,
    second: int,
) -> None:
    rt_engine, rt_model, rt_effort = _extract_runtime_from_message(msg)
    state.active_engine = rt_engine or state.active_engine
    state.active_model = rt_model or state.active_model
    state.active_effort = rt_effort or state.active_effort

    classified = _classify_stage(stage_token)
    if classified is None:
        return
    ts_iso = _reconstruct_log_ts(state.ts_tracker, hour, minute, second)
    role, step_name, cycle_num = classified
    if cycle_num is not None:
        state.current_cycle = max(state.current_cycle or 0, cycle_num)
    step_entry = CrewStageStep(
        stage=stage_token,
        role=role,
        step=step_name,
        cycle=cycle_num,
        status="running",
        started_at=ts_iso,
    )
    state.stage_history.append(step_entry)
    state.open_stages[stage_token] = step_entry


def _apply_stage_finish(
    state: _CrewLogParseState,
    stage_token: str,
    rc: int,
    hour: int,
    minute: int,
    second: int,
) -> None:
    classified = _classify_stage(stage_token)
    if classified is None:
        return
    ts_iso = _reconstruct_log_ts(state.ts_tracker, hour, minute, second)
    role, step_name, cycle_num = classified
    if cycle_num is not None:
        state.current_cycle = max(state.current_cycle or 0, cycle_num)
    step_entry = state.open_stages.pop(stage_token, None)
    if step_entry is None:
        step_entry = CrewStageStep(
            stage=stage_token,
            role=role,
            step=step_name,
            cycle=cycle_num,
            status="running",
        )
        state.stage_history.append(step_entry)
    step_entry.exit_code = rc
    step_entry.finished_at = ts_iso
    if rc != 0:
        step_entry.status = "failed"
        if step_name != "verify":
            state.abort_exit_stage = (stage_token, rc)
    elif step_name == "verify":
        # Wait for `Cycle X results -> ...` before marking passed/failed.
        step_entry.status = "completed"
    else:
        step_entry.status = "passed"


def _mark_verify_verdict(state: _CrewLogParseState, stage_name: str, passed: bool) -> None:
    for entry in reversed(state.stage_history):
        if entry.stage == stage_name:
            entry.verdict = "pass" if passed else "fail"
            entry.status = "passed" if passed else "failed"
            state.open_stages.pop(stage_name, None)
            return


def _apply_crew_log_line(state: _CrewLogParseState, raw_line: str) -> None:
    """Parse one raw crew log line and update accumulated stage/cycle state."""
    line_match = _LOG_LINE_RE.match(raw_line)
    if not line_match:
        return
    hour = int(line_match.group("hour"))
    minute = int(line_match.group("minute"))
    second = int(line_match.group("second"))
    if hour > 23 or minute > 59 or second > 59:
        return

    level = line_match.group("level")
    msg = line_match.group("msg").strip()

    if level == "ERROR":
        if esc_match := _ESCALATION_RE.match(msg):
            _reconstruct_log_ts(state.ts_tracker, hour, minute, second)
            state.escalated = True
            state.escalated_max_cycles = int(esc_match.group("max_cycles"))
            state.max_cycles = state.escalated_max_cycles
        return

    if level != "INFO":
        return

    if cycle_match := _CYCLE_MARKER_RE.match(msg):
        _reconstruct_log_ts(state.ts_tracker, hour, minute, second)
        state.current_cycle = int(cycle_match.group("cycle"))
        state.max_cycles = int(cycle_match.group("max_cycles"))
        return

    if start_match := _STAGE_START_RE.match(msg):
        _apply_stage_start(state, msg, start_match.group("stage"), hour, minute, second)
        return

    if finish_match := _STAGE_FINISH_RE.match(msg):
        _apply_stage_finish(
            state,
            finish_match.group("stage"),
            int(finish_match.group("rc")),
            hour,
            minute,
            second,
        )
        return

    if results_match := _CYCLE_RESULTS_RE.match(msg):
        _reconstruct_log_ts(state.ts_tracker, hour, minute, second)
        res_cycle = int(results_match.group("cycle"))
        qa_ok = results_match.group("qa") == "True"
        ui_ok = results_match.group("ui") == "True"
        state.current_cycle = max(state.current_cycle or 0, res_cycle)
        state.cycle_results[res_cycle] = (qa_ok, ui_ok)
        _mark_verify_verdict(state, f"QA-C{res_cycle}", qa_ok)
        _mark_verify_verdict(state, f"UI-GRADER-C{res_cycle}", ui_ok)


def _close_orphaned_stages(
    state: _CrewLogParseState,
    run_status: CrewRunStatus,
) -> tuple[list[str], str | None, str | None, str | None]:
    """Reconcile still-open stages and return (active_roles, current_stage, started_at, crashed)."""
    if run_status != "running":
        crashed_stages: list[str] = []
        for entry in state.stage_history:
            if entry.status != "running":
                continue
            if run_status == "failed":
                entry.status = "failed"
                if entry.stage not in crashed_stages:
                    crashed_stages.append(entry.stage)
            else:
                entry.status = "passed"
        state.open_stages.clear()
        last = state.stage_history[-1] if state.stage_history else None
        crashed = " + ".join(crashed_stages) if crashed_stages else None
        return [], (last.stage if last else None), (last.started_at if last else None), crashed

    open_entry_ids = {id(entry) for entry in state.open_stages.values()}
    open_entries = [entry for entry in state.stage_history if id(entry) in open_entry_ids]
    if not open_entries:
        last = state.stage_history[-1] if state.stage_history else None
        return [], (last.stage if last else None), (last.started_at if last else None), None

    sorted_active = sorted(open_entries, key=lambda item: _ROLE_ORDER_INDEX.get(item.role, 99))
    active_roles: list[str] = []
    unique_tokens: list[str] = []
    for item in sorted_active:
        if item.role not in active_roles:
            active_roles.append(item.role)
        if item.stage not in unique_tokens:
            unique_tokens.append(item.stage)
    return active_roles, " + ".join(unique_tokens), open_entries[-1].started_at, None


def _build_failed_cycle_friction(
    state: _CrewLogParseState,
    *,
    last_failed: tuple[int, bool, bool],
    passed_cycles: list[int],
    run_status: CrewRunStatus,
    run_exit_code: int | None,
    skip_ui: bool,
    active_roles: list[str],
) -> str:
    last_c, qa_ok, ui_ok = last_failed
    actors = _format_failed_actors(qa_ok, ui_ok, skip_ui=skip_ui)
    mc = state.max_cycles
    if run_status != "failed" and passed_cycles and passed_cycles[-1] > last_c:
        resolved_c = passed_cycles[-1]
        return (
            f"Fix loop {resolved_c}/{mc}: {actors} failed Cycle {last_c} "
            f"→ resolved in Cycle {resolved_c}"
        )
    if run_status == "running":
        display_c = (
            state.current_cycle
            if (state.current_cycle is not None and state.current_cycle > last_c)
            else min(last_c + 1, mc)
        )
        if "dev" in active_roles:
            return f"Fix loop {display_c}/{mc}: {actors} failed Cycle {last_c} → Dev fixing"
        if "qa" in active_roles or "ui-grader" in active_roles:
            return f"Fix loop {display_c}/{mc}: {actors} failed Cycle {last_c} → re-verifying"
        return f"Fix loop {display_c}/{mc}: {actors} failed Cycle {last_c}"
    if run_status == "succeeded":
        resolved_c = (
            state.current_cycle
            if (state.current_cycle is not None and state.current_cycle > last_c)
            else last_c + 1
        )
        return (
            f"Fix loop {resolved_c}/{mc}: {actors} failed Cycle {last_c} "
            f"→ resolved in Cycle {resolved_c}"
        )
    if last_c >= mc and not (passed_cycles and passed_cycles[-1] > last_c):
        return f"Escalated ({last_c}/{mc}): {actors} failed Cycle {last_c}"
    if run_exit_code is not None:
        return f"Aborted: crew exited with code {run_exit_code}"
    return "Crew run failed"


def _build_friction_summary(
    state: _CrewLogParseState,
    *,
    run_status: CrewRunStatus,
    run_exit_code: int | None,
    skip_ui: bool,
    active_roles: list[str],
    crashed_stage: str | None,
) -> str | None:
    """Compute a concise sanitized single-line friction summary from parsed log state."""
    failed_cycles = [
        (c, qa_ok, ui_ok)
        for c, (qa_ok, ui_ok) in sorted(state.cycle_results.items())
        if not (qa_ok and ui_ok)
    ]
    passed_cycles = [
        c for c, (qa_ok, ui_ok) in sorted(state.cycle_results.items()) if qa_ok and ui_ok
    ]

    raw_friction: str | None = None
    if state.escalated:
        mc = state.escalated_max_cycles or state.max_cycles
        if failed_cycles:
            last_c, qa_ok, ui_ok = failed_cycles[-1]
            actors = _format_failed_actors(qa_ok, ui_ok, skip_ui=skip_ui)
            raw_friction = f"Escalated ({last_c}/{mc}): {actors} failed Cycle {last_c}"
        else:
            raw_friction = f"Escalated ({mc}/{mc}): max fix cycles reached without full PASS"
    elif state.abort_exit_stage is not None:
        stage_tok, rc = state.abort_exit_stage
        raw_friction = f"Aborted: {stage_tok} exited with code {rc}"
    elif run_status == "failed" and crashed_stage:
        if run_exit_code is not None:
            raw_friction = f"Aborted: {crashed_stage} exited with code {run_exit_code}"
        else:
            raw_friction = f"Aborted: {crashed_stage} terminated unexpectedly"
    elif failed_cycles:
        raw_friction = _build_failed_cycle_friction(
            state,
            last_failed=failed_cycles[-1],
            passed_cycles=passed_cycles,
            run_status=run_status,
            run_exit_code=run_exit_code,
            skip_ui=skip_ui,
            active_roles=active_roles,
        )
    elif run_status == "failed":
        raw_friction = (
            f"Crew exited with code {run_exit_code}"
            if run_exit_code is not None
            else "Crew run failed"
        )
    return _sanitize_friction_summary(raw_friction)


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
    state = _CrewLogParseState(
        max_cycles=resolved_max_cycles,
        ts_tracker=_LogTimestampTracker.from_started_at(started_at),
    )
    for raw_line in log_text.splitlines():
        _apply_crew_log_line(state, raw_line)

    active_roles, current_stage, stage_started_at, crashed_stage = _close_orphaned_stages(
        state, run_status
    )
    friction_summary = _build_friction_summary(
        state,
        run_status=run_status,
        run_exit_code=run_exit_code,
        skip_ui=skip_ui,
        active_roles=active_roles,
        crashed_stage=crashed_stage,
    )
    return ParsedCrewLog(
        current_cycle=state.current_cycle,
        max_cycles=state.max_cycles,
        active_roles=active_roles,
        current_stage=current_stage,
        stage_started_at=stage_started_at,
        stage_history=state.stage_history,
        friction_summary=friction_summary,
        active_engine=state.active_engine,
        active_model=state.active_model,
        active_effort=state.active_effort,
    )
