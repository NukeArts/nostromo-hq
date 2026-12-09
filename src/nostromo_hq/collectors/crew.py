"""Collector 7: Managed nostromo-crew dispatcher and live log tail monitor."""

from __future__ import annotations

import logging
import re
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.tickets import TicketsServiceError, fetch_ticket_detail
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewPipelineStep,
    CrewRunInfo,
    CrewRunsPayload,
    CrewRunStatus,
    CrewStageStep,
    CrewStartRequest,
)

logger = logging.getLogger(__name__)

MAX_TRACKED_RUNS = 25
MAX_LOG_TAIL_LINES = 40
MAX_LOG_TAIL_CHARS = 4000
MAX_PARSE_LOG_BYTES = 32 * 1024 * 1024
MAX_PARSE_LINE_BYTES = 64 * 1024
_PARSE_TAIL_FALLBACK_BYTES = 2 * 1024 * 1024
MAX_FRICTION_SUMMARY_CHARS = 140

_CANONICAL_ROLE_ORDER: tuple[str, ...] = ("boss", "ui-designer", "dev", "qa", "ui-grader")
_ROLE_ORDER_INDEX: dict[str, int] = {role: idx for idx, role in enumerate(_CANONICAL_ROLE_ORDER)}

_LOG_LINE_RE = re.compile(
    r"^(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})\s+"
    r"\[(?P<level>INFO|WARNING|ERROR)\]\s+(?P<msg>.*)$"
)
_STAGE_START_RE = re.compile(r"^==>\s+Starting\s+(?P<stage>[A-Z0-9-]+)(?:\s+in\s+.+)?$")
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


def resolve_crew_bin(settings: DashboardSettings) -> str | None:
    """Resolve the nostromo-crew executable path."""
    if settings.crew_bin:
        explicit = Path(settings.crew_bin).expanduser()
        if explicit.is_file():
            return str(explicit)
        return shutil.which(settings.crew_bin)

    found = shutil.which("nostromo-crew")
    if found:
        return found

    local_bin = Path.home() / ".local" / "bin" / "nostromo-crew"
    if local_bin.is_file():
        return str(local_bin)
    return None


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
        with log_path.open("rb") as handle:
            if size <= MAX_PARSE_LOG_BYTES:
                _scan_stream(handle, MAX_PARSE_LOG_BYTES)
            else:
                head_budget = MAX_PARSE_LOG_BYTES - _PARSE_TAIL_FALLBACK_BYTES
                _scan_stream(handle, head_budget)
                tail_start = max(head_budget, size - _PARSE_TAIL_FALLBACK_BYTES)
                handle.seek(tail_start)
                # Discard partial line at the seek boundary before scanning tail.
                while True:
                    discard = handle.readline(MAX_PARSE_LINE_BYTES)
                    if not discard or discard.endswith(b"\n"):
                        break
                _scan_stream(handle, _PARSE_TAIL_FALLBACK_BYTES)
    except OSError as exc:
        logger.warning("Failed to read crew log for parsing %s: %s", log_path, exc)
        return ""
    return "\n".join(matched_lines)


def _classify_stage(stage: str) -> tuple[str, CrewPipelineStep, int | None] | None:
    """Map an exact nostromo-crew stage token to (role, pipeline_step, cycle)."""
    if stage == "BOSS-PLAN":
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
    )


def _resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    """Resolve and validate that project_name lives strictly inside workspace_dir."""
    cleaned = project_name.strip()
    if not cleaned or cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned:
        raise TicketsServiceError(400, f"Invalid project name for crew launch: {project_name!r}")

    root = workspace_dir.expanduser().resolve()
    candidate = (root / cleaned).resolve()
    if candidate == root or not candidate.is_relative_to(root) or not candidate.is_dir():
        raise TicketsServiceError(
            400,
            f"Workspace directory for project {cleaned!r} was not found in {root}",
        )
    return candidate


@dataclass
class _TrackedCrewRun:
    ticket_id: int
    ticket_key: str
    project: str
    started_at: str
    skip_ui: bool
    log_path: Path
    command: str
    process: Any
    max_cycles: int = 3
    status: CrewRunStatus = "running"
    finished_at: str | None = None
    exit_code: int | None = None

    def refresh(self) -> None:
        """Poll process completion and update status/exit_code in place."""
        if self.status != "running":
            return
        code = self.process.poll()
        if code is not None:
            self.exit_code = int(code)
            self.finished_at = _now_iso()
            self.status = "succeeded" if self.exit_code == 0 else "failed"

    def to_info(self) -> CrewRunInfo:
        """Serialize tracked run with fresh status, parsed stages, and log tail."""
        self.refresh()
        parsed = parse_crew_log(
            _read_log_for_parsing(self.log_path),
            started_at=self.started_at,
            run_status=self.status,
            run_exit_code=self.exit_code,
            skip_ui=self.skip_ui,
            max_cycles=self.max_cycles,
            command=self.command,
        )
        return CrewRunInfo(
            ticket_id=self.ticket_id,
            ticket_key=self.ticket_key,
            project=self.project,
            status=self.status,
            pid=getattr(self.process, "pid", None),
            started_at=self.started_at,
            finished_at=self.finished_at,
            exit_code=self.exit_code,
            skip_ui=self.skip_ui,
            log_file=str(self.log_path),
            log_tail=_read_log_tail(self.log_path),
            command=self.command,
            current_cycle=parsed.current_cycle,
            max_cycles=parsed.max_cycles,
            active_roles=parsed.active_roles,
            current_stage=parsed.current_stage,
            stage_started_at=parsed.stage_started_at,
            stage_history=parsed.stage_history,
            friction_summary=parsed.friction_summary,
        )


class CrewManager:
    """Thread-safe launcher and status monitor for local nostromo-crew runs."""

    def __init__(self, settings: DashboardSettings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._runs: list[_TrackedCrewRun] = []

    def list_runs(self) -> CrewRunsPayload:
        """Return current crew runs newest-first plus active project names."""
        with self._lock:
            infos = [run.to_info() for run in self._runs]

        active_projects = sorted({info.project for info in infos if info.status == "running"})
        return CrewRunsPayload(
            status="ok",
            error=None,
            active_projects=active_projects,
            runs=infos,
        )

    def start_for_ticket(
        self,
        ticket_id: str,
        payload: CrewStartRequest,
    ) -> CrewRunInfo:
        """Validate ticket/workspace and launch nostromo-crew in the background."""
        ticket = fetch_ticket_detail(self._settings, ticket_id)
        if ticket.status == "done":
            raise TicketsServiceError(
                409,
                f"Ticket {ticket.ticket_key} is already done; reopen it before starting the crew.",
            )
        if not ticket.ticket_key or ticket.ticket_key.startswith("-"):
            raise TicketsServiceError(400, f"Invalid ticket key: {ticket.ticket_key!r}")

        project_dir = _resolve_project_dir(self._settings.workspace_dir, ticket.project)
        crew_bin = resolve_crew_bin(self._settings)
        if not crew_bin:
            raise TicketsServiceError(
                503,
                "nostromo-crew executable not found on PATH or in ~/.local/bin/nostromo-crew",
            )

        with self._lock:
            for existing in self._runs:
                existing.refresh()
                if existing.status == "running" and existing.project == ticket.project:
                    raise TicketsServiceError(
                        409,
                        f"Crew is already running for project '{ticket.project}' "
                        f"on {existing.ticket_key} (PID {getattr(existing.process, 'pid', '?')}).",
                    )

            log_dir = self._settings.crew_log_dir.expanduser()
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to prepare crew log directory {log_dir}: {exc}",
                ) from exc

            stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
            log_path = log_dir / f"{ticket.ticket_key}-{stamp}.log"

            cmd = [
                crew_bin,
                str(project_dir),
                "--ticket",
                ticket.ticket_key,
                "--max-cycles",
                str(payload.max_cycles),
            ]
            if payload.skip_ui:
                cmd.append("--skip-ui")

            try:
                log_handle = log_path.open("w", encoding="utf-8")
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to open crew log file {log_path}: {exc}",
                ) from exc

            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(project_dir),
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to launch nostromo-crew: {exc}",
                ) from exc
            finally:
                log_handle.close()

            tracked = _TrackedCrewRun(
                ticket_id=ticket.id,
                ticket_key=ticket.ticket_key,
                project=ticket.project,
                started_at=_now_iso(),
                skip_ui=payload.skip_ui,
                log_path=log_path,
                command=shlex.join(cmd),
                process=proc,
                max_cycles=payload.max_cycles,
            )
            self._runs.insert(0, tracked)
            if len(self._runs) > MAX_TRACKED_RUNS:
                del self._runs[MAX_TRACKED_RUNS:]

            logger.info(
                "Launched nostromo-crew for %s in %s (PID %s, log=%s)",
                ticket.ticket_key,
                project_dir,
                getattr(proc, "pid", None),
                log_path,
            )
            return tracked.to_info()
