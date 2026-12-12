"""Collector 7: Managed nostromo-crew dispatcher and live log tail monitor."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal

from nostromo_hq.collectors.tickets import TicketsServiceError, fetch_ticket_detail
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewPipelineStep,
    CrewRunInfo,
    CrewRunsPayload,
    CrewRunStatus,
    CrewSource,
    CrewStageStep,
    CrewStartRequest,
    StageTimingInfo,
)

logger = logging.getLogger(__name__)

MAX_TRACKED_RUNS = 25
MAX_CONCURRENT_CREWS = 2
CREW_SLOT_NAMES: tuple[str, ...] = ("Crew 1", "Crew 2")
CREW_SLOT_DEFAULT_PORTS: dict[str, int] = {"Crew 1": 18082, "Crew 2": 18084}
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


def _parse_proc_stat_state(stat_text: str) -> str | None:
    """Extract the single-character process state from /proc/<pid>/stat."""
    rparen = stat_text.rfind(")")
    if rparen == -1:
        return None
    rest = stat_text[rparen + 1 :].strip().split()
    if not rest:
        return None
    return rest[0]


def _argv_is_nostromo_crew(argv: list[str]) -> bool:
    """Return True if argv invokes the nostromo-crew executable/script (not inline code)."""
    for token in argv:
        if token in {"-c", "-e"}:
            break
        if not token:
            continue
        if Path(token).name == "nostromo-crew":
            return True
    return False


def _read_proc_cmdline(proc_pid_dir: Path) -> list[str] | None:
    """Read and split /proc/<pid>/cmdline into argv tokens, or None if unreadable."""
    cmdline_path = proc_pid_dir / "cmdline"
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return None
    if not raw:
        return []
    return [chunk.decode("utf-8", errors="replace") for chunk in raw.split(b"\x00") if chunk]


def _is_crew_pid_alive(pid: int | None, *, proc_root: Path) -> bool:
    """Verify PID is alive, not a zombie, and not recycled by an unrelated process."""
    if pid is None or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False

    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except (ProcessLookupError, ValueError, OSError):
        return False

    proc_pid_dir = proc_root / str(pid)
    if proc_pid_dir.is_dir():
        stat_path = proc_pid_dir / "stat"
        try:
            stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            stat_text = ""
        if stat_text:
            proc_state = _parse_proc_stat_state(stat_text)
            if proc_state in {"Z", "X"}:
                return False

        argv = _read_proc_cmdline(proc_pid_dir)
        if argv and not _argv_is_nostromo_crew(argv):
            return False

    return True


def _synthesize_stage_history(
    *,
    current_stage: str | None,
    current_cycle: int | None,
    active_roles: list[str],
    status: CrewRunStatus,
    started_at: str | None,
    updated_at: str | None,
    finished_at: str | None,
    exit_code: int | None,
    skip_ui: bool = False,
    is_research: bool = False,
) -> list[CrewStageStep]:
    """Synthesize CrewStageStep history from persistent crew-state JSON fields."""
    stage_raw = (current_stage or "").strip().upper()
    if not stage_raw and status != "succeeded":
        return []

    terminal_ts = finished_at or updated_at if status != "running" else None
    stage_ts = updated_at or started_at
    step_status: Literal["running", "passed", "failed"] = (
        "running" if status == "running" else ("passed" if status == "succeeded" else "failed")
    )

    if stage_raw == "DONE" or (not stage_raw and status == "succeeded"):
        if is_research:
            return [
                CrewStageStep(
                    stage="RESEARCH",
                    role="boss",
                    step="boss",
                    status="passed" if status != "failed" else "failed",
                    started_at=started_at,
                    finished_at=terminal_ts,
                    exit_code=exit_code,
                )
            ]
        cycle = current_cycle or 1
        steps: list[CrewStageStep] = [
            CrewStageStep(
                stage="BOSS-PLAN",
                role="boss",
                step="boss",
                status="passed",
                started_at=started_at,
            )
        ]
        if not skip_ui:
            steps.append(
                CrewStageStep(
                    stage="UI-DESIGNER",
                    role="ui-designer",
                    step="design",
                    status="passed",
                )
            )
        steps.append(
            CrewStageStep(
                stage=f"DEV-C{cycle}",
                role="dev",
                step="dev",
                cycle=cycle,
                status="passed",
            )
        )
        steps.append(
            CrewStageStep(
                stage=f"QA-C{cycle}",
                role="qa",
                step="verify",
                cycle=cycle,
                status="passed",
                verdict="pass",
            )
        )
        if not skip_ui:
            steps.append(
                CrewStageStep(
                    stage=f"UI-GRADER-C{cycle}",
                    role="ui-grader",
                    step="verify",
                    cycle=cycle,
                    status="passed",
                    verdict="pass",
                )
            )
        steps.append(
            CrewStageStep(
                stage="BOSS-SHIP",
                role="boss",
                step="ship",
                status="passed",
                finished_at=terminal_ts,
                exit_code=exit_code,
            )
        )
        return steps

    tokens = [tok.strip() for tok in stage_raw.split("+") if tok.strip()]
    classified_tokens: list[tuple[str, str, CrewPipelineStep, int | None]] = []
    for tok in tokens:
        info = _classify_stage(tok)
        if info is not None:
            classified_tokens.append((tok, info[0], info[1], info[2]))

    if not classified_tokens:
        return []

    primary_step = classified_tokens[0][2]
    resolved_cycle = next(
        (cyc for _, _, _, cyc in classified_tokens if cyc is not None),
        current_cycle or 1,
    )

    history: list[CrewStageStep] = []

    if primary_step == "boss":
        boss_stage = classified_tokens[0][0]
        history.append(
            CrewStageStep(
                stage=boss_stage,
                role="boss",
                step="boss",
                status=step_status,
                started_at=started_at,
                finished_at=terminal_ts,
                exit_code=exit_code if status != "running" else None,
            )
        )
        return history

    history.append(
        CrewStageStep(
            stage="BOSS-PLAN",
            role="boss",
            step="boss",
            status="passed",
            started_at=started_at,
        )
    )

    if primary_step == "design":
        history.append(
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                status=step_status,
                started_at=stage_ts,
                finished_at=terminal_ts,
                exit_code=exit_code if status != "running" else None,
            )
        )
        return history

    if not skip_ui:
        history.append(
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                status="passed",
            )
        )

    if primary_step == "dev":
        dev_tok = classified_tokens[0][0]
        history.append(
            CrewStageStep(
                stage=dev_tok,
                role="dev",
                step="dev",
                cycle=resolved_cycle,
                status=step_status,
                started_at=stage_ts,
                finished_at=terminal_ts,
                exit_code=exit_code if status != "running" else None,
            )
        )
        return history

    history.append(
        CrewStageStep(
            stage=f"DEV-C{resolved_cycle}",
            role="dev",
            step="dev",
            cycle=resolved_cycle,
            status="passed",
        )
    )

    if primary_step == "verify":
        verdict: Literal["pass", "fail"] | None = (
            "pass" if status == "succeeded" else ("fail" if status == "failed" else None)
        )
        added_verify_roles: set[str] = set()
        for tok, role, _step, cyc in classified_tokens:
            if _step != "verify":
                continue
            added_verify_roles.add(role)
            history.append(
                CrewStageStep(
                    stage=tok,
                    role=role,
                    step="verify",
                    cycle=cyc or resolved_cycle,
                    status=step_status,
                    verdict=verdict,
                    started_at=stage_ts,
                    finished_at=terminal_ts,
                    exit_code=exit_code if status != "running" else None,
                )
            )
        for role_name, prefix in (("qa", "QA-C"), ("ui-grader", "UI-GRADER-C")):
            if role_name in active_roles and role_name not in added_verify_roles:
                history.append(
                    CrewStageStep(
                        stage=f"{prefix}{resolved_cycle}",
                        role=role_name,
                        step="verify",
                        cycle=resolved_cycle,
                        status=step_status,
                        verdict=verdict,
                        started_at=stage_ts,
                        finished_at=terminal_ts,
                        exit_code=exit_code if status != "running" else None,
                    )
                )
        return history

    # primary_step == "ship"
    history.append(
        CrewStageStep(
            stage=f"QA-C{resolved_cycle}",
            role="qa",
            step="verify",
            cycle=resolved_cycle,
            status="passed",
            verdict="pass",
        )
    )
    if not skip_ui:
        history.append(
            CrewStageStep(
                stage=f"UI-GRADER-C{resolved_cycle}",
                role="ui-grader",
                step="verify",
                cycle=resolved_cycle,
                status="passed",
                verdict="pass",
            )
        )
    history.append(
        CrewStageStep(
            stage="BOSS-SHIP",
            role="boss",
            step="ship",
            status=step_status,
            started_at=stage_ts,
            finished_at=terminal_ts,
            exit_code=exit_code if status != "running" else None,
        )
    )
    return history


def _infer_project_from_worktree(worktree: str | None) -> str | None:
    """Infer project basename from a .../nostromo-worktrees/<project>/<ticket> path."""
    if not worktree:
        return None
    parts = Path(worktree).parts
    if len(parts) >= 2 and parts[-2] not in {"", "/", "."}:
        return parts[-2]
    return None


def _scan_proc_for_crews(proc_root: Path) -> list[CrewRunInfo]:
    """Read-only /proc/<pid>/cmdline scan for live nostromo-crew processes missing state files."""
    if not proc_root.is_dir():
        return []

    by_ticket: dict[str, tuple[bool, int, CrewRunInfo]] = {}

    try:
        entries = list(proc_root.iterdir())
    except OSError as exc:
        logger.warning("Failed to list %s for crew fallback scan: %s", proc_root, exc)
        return []

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid <= 0:
            continue

        try:
            stat_path = entry / "stat"
            if stat_path.is_file():
                stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
                if _parse_proc_stat_state(stat_text) in {"Z", "X"}:
                    continue

            argv = _read_proc_cmdline(entry)
            if not argv or not _argv_is_nostromo_crew(argv):
                continue

            crew_idx = -1
            for idx, token in enumerate(argv):
                if token in {"-c", "-e"}:
                    break
                if Path(token).name == "nostromo-crew":
                    crew_idx = idx
                    break
            if crew_idx == -1:
                continue

            args = argv[crew_idx + 1 :]
            project_name: str | None = None
            ticket_key: str | None = None
            crew_id: str | None = None
            source: CrewSource = "cli"
            ui_port: int | None = None
            max_cycles = 3
            skip_ui = False
            is_research = False

            i = 0
            while i < len(args):
                tok = args[i]
                if tok == "--research":
                    is_research = True
                    i += 1
                    continue
                if tok == "--ticket" and i + 1 < len(args):
                    ticket_key = _parse_optional_str(args[i + 1])
                    i += 2
                    continue
                if tok.startswith("--ticket="):
                    ticket_key = _parse_optional_str(tok.split("=", 1)[1])
                    i += 1
                    continue
                if tok == "--crew-id" and i + 1 < len(args):
                    crew_id = _parse_optional_str(args[i + 1])
                    i += 2
                    continue
                if tok.startswith("--crew-id="):
                    crew_id = _parse_optional_str(tok.split("=", 1)[1])
                    i += 1
                    continue
                if tok == "--source" and i + 1 < len(args):
                    source = _normalize_source(args[i + 1])
                    i += 2
                    continue
                if tok.startswith("--source="):
                    source = _normalize_source(tok.split("=", 1)[1])
                    i += 1
                    continue
                if tok == "--ui-port" and i + 1 < len(args):
                    try:
                        ui_port = _parse_port(int(args[i + 1]))
                    except ValueError:
                        ui_port = None
                    i += 2
                    continue
                if tok.startswith("--ui-port="):
                    try:
                        ui_port = _parse_port(int(tok.split("=", 1)[1]))
                    except ValueError:
                        ui_port = None
                    i += 1
                    continue
                if tok == "--max-cycles" and i + 1 < len(args):
                    try:
                        parsed_mc = _parse_positive_int(int(args[i + 1]))
                        if parsed_mc is not None:
                            max_cycles = parsed_mc
                    except ValueError:
                        pass
                    i += 2
                    continue
                if tok.startswith("--max-cycles="):
                    try:
                        parsed_mc = _parse_positive_int(int(tok.split("=", 1)[1]))
                        if parsed_mc is not None:
                            max_cycles = parsed_mc
                    except ValueError:
                        pass
                    i += 1
                    continue
                if tok == "--skip-ui":
                    skip_ui = True
                    i += 1
                    continue
                if not tok.startswith("-") and project_name is None:
                    candidate_name = Path(tok).name.strip()
                    if candidate_name and candidate_name not in {".", ".."}:
                        project_name = candidate_name
                i += 1

            if not ticket_key or ticket_key.startswith("-"):
                continue

            try:
                started_at = _format_mtime_iso(entry.stat().st_mtime)
            except OSError:
                started_at = _now_iso()

            if is_research:
                project_name = "research"
                max_cycles = 1
                ui_port = None
                skip_ui = False

            current_stage = "RESEARCH" if is_research else None
            active_roles = ["boss"] if is_research else []
            stage_started_at = started_at if is_research else None
            stage_history = (
                [
                    CrewStageStep(
                        stage="RESEARCH",
                        role="boss",
                        step="boss",
                        status="running",
                        started_at=started_at,
                    )
                ]
                if is_research
                else []
            )

            is_wrapper = Path(argv[0]).name == "uv"
            info = CrewRunInfo(
                ticket_id=None,
                ticket_key=ticket_key,
                project=project_name or "unknown",
                status="running",
                pid=pid,
                started_at=started_at,
                skip_ui=skip_ui,
                command=shlex.join(argv),
                max_cycles=max_cycles,
                active_roles=active_roles,
                current_stage=current_stage,
                stage_started_at=stage_started_at,
                stage_history=stage_history,
                crew_id=crew_id,
                source=source,
                ui_port=ui_port,
            )

            norm_key = ticket_key.upper()
            existing = by_ticket.get(norm_key)
            # Prefer actual python/crew process over uv wrapper; otherwise higher PID.
            if (
                existing is None
                or (existing[0] and not is_wrapper)
                or (existing[0] == is_wrapper and pid > existing[1])
            ):
                by_ticket[norm_key] = (is_wrapper, pid, info)
        except OSError:
            continue

    return [item[2] for item in by_ticket.values()]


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
    crew_id: str | None = None
    source: CrewSource = "ui"
    worktree: str | None = None
    ui_port: int | None = None
    title: str | None = None
    branch: str | None = None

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
        active_roles = parsed.active_roles
        current_stage = parsed.current_stage
        stage_started_at = parsed.stage_started_at
        stage_history = parsed.stage_history
        if (
            _is_research_project(self.project)
            and self.status == "running"
            and current_stage is None
        ):
            current_stage = "RESEARCH"
            active_roles = ["boss"]
            stage_started_at = self.started_at
            if not stage_history:
                stage_history = [
                    CrewStageStep(
                        stage="RESEARCH",
                        role="boss",
                        step="boss",
                        status="running",
                        started_at=self.started_at,
                    )
                ]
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
            active_roles=active_roles,
            current_stage=current_stage,
            stage_started_at=stage_started_at,
            stage_history=stage_history,
            friction_summary=parsed.friction_summary,
            crew_id=self.crew_id,
            source=self.source,
            worktree=self.worktree,
            ui_port=self.ui_port,
            title=self.title,
            branch=self.branch,
        )


def _merge_memory_and_state_run(mem: CrewRunInfo, state: CrewRunInfo) -> CrewRunInfo:
    """Merge an in-memory UI CrewRunInfo with a matching persistent crew-state record."""
    both_running = mem.status == "running" and state.status == "running"
    both_failed = mem.status == "failed" and state.status == "failed"
    same_status = state.status == mem.status
    state_is_merge_conflict = (state.current_stage or "").strip().upper() == "MERGE-CONFLICT"
    merged_stage_history = mem.stage_history if mem.stage_history else state.stage_history
    if both_running:
        merged_current_stage = state.current_stage or mem.current_stage
    elif both_failed and state_is_merge_conflict:
        merged_current_stage = state.current_stage
    else:
        merged_current_stage = mem.current_stage or state.current_stage
    merged_cycle = state.current_cycle if state.current_cycle is not None else mem.current_cycle
    merged_roles = (
        state.active_roles
        if (both_running and state.active_roles)
        else (mem.active_roles if mem.status == "running" else [])
    )
    merged_finished_at = mem.finished_at or (state.finished_at if same_status else None)
    merged_exit_code = (
        mem.exit_code if mem.exit_code is not None else (state.exit_code if same_status else None)
    )
    merged_friction = mem.friction_summary or (state.friction_summary if same_status else None)
    merged_failure_reason = (
        (mem.failure_reason or (state.failure_reason if state.status == "failed" else None))
        if mem.status == "failed"
        else None
    )
    return CrewRunInfo(
        ticket_id=mem.ticket_id if mem.ticket_id is not None else state.ticket_id,
        ticket_key=mem.ticket_key,
        project=mem.project or state.project,
        status=mem.status,
        pid=mem.pid if mem.pid is not None else state.pid,
        started_at=mem.started_at or state.started_at,
        finished_at=merged_finished_at,
        exit_code=merged_exit_code,
        skip_ui=mem.skip_ui,
        log_file=mem.log_file or state.log_file,
        log_tail=mem.log_tail or state.log_tail,
        command=mem.command or state.command,
        current_cycle=merged_cycle,
        max_cycles=state.max_cycles or mem.max_cycles,
        active_roles=merged_roles,
        current_stage=merged_current_stage,
        stage_started_at=state.stage_started_at or mem.stage_started_at,
        stage_timings=state.stage_timings if state.stage_timings else mem.stage_timings,
        total_duration_sec=(
            state.total_duration_sec
            if state.total_duration_sec is not None
            else mem.total_duration_sec
        ),
        stage_history=merged_stage_history,
        friction_summary=merged_friction,
        failure_reason=merged_failure_reason,
        crew_id=state.crew_id or mem.crew_id,
        source=mem.source,
        worktree=state.worktree or mem.worktree,
        ui_port=state.ui_port if state.ui_port is not None else mem.ui_port,
        title=state.title or mem.title,
        branch=state.branch or mem.branch,
        updated_at=state.updated_at or mem.updated_at,
    )


def _select_next_slot_and_port(live_runs: list[CrewRunInfo]) -> tuple[str, int]:
    """Allocate the lowest free Crew slot and an unused even UI preview port."""
    used_slots = {
        " ".join(run.crew_id.strip().lower().split())
        for run in live_runs
        if run.crew_id and run.crew_id.strip()
    }
    crew_id = next(
        (slot for slot in CREW_SLOT_NAMES if slot.lower() not in used_slots),
        f"Crew {len(live_runs) + 1}",
    )

    used_ports = {run.ui_port for run in live_runs if run.ui_port is not None}
    preferred_port = CREW_SLOT_DEFAULT_PORTS.get(crew_id, 18082)
    if preferred_port not in used_ports:
        return crew_id, preferred_port

    candidate = 18082
    while candidate in used_ports:
        candidate += 2
    return crew_id, candidate


class CrewManager:
    """Thread-safe launcher and status monitor for local nostromo-crew runs."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        proc_root: Path | None = None,
    ) -> None:
        self._settings = settings
        self._proc_root = proc_root
        self._lock = threading.Lock()
        self._runs: list[_TrackedCrewRun] = []

    def _effective_proc_root(self) -> Path:
        return self._proc_root if self._proc_root is not None else DEFAULT_PROC_ROOT

    def _read_state_files(self) -> list[CrewRunInfo]:
        """Discover and validate persistent crew-state *.json records."""
        state_dir = self._settings.crew_state_dir.expanduser()
        if not state_dir.is_dir():
            return []

        try:
            resolved_root = state_dir.resolve()
            candidates = sorted(state_dir.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            logger.warning("Failed to list crew state directory %s: %s", state_dir, exc)
            return []

        proc_root = self._effective_proc_root()
        discovered: list[CrewRunInfo] = []

        for path in candidates:
            if path.name.startswith(".") or path.suffix != ".json":
                continue
            try:
                resolved = path.resolve()
                if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
                    logger.warning("Skipping invalid crew state entry %s", path)
                    continue
                stat_info = resolved.stat()
                if stat_info.st_size == 0 or stat_info.st_size > MAX_STATE_FILE_BYTES:
                    logger.warning(
                        "Skipping crew state file %s with unexpected size %d",
                        path,
                        stat_info.st_size,
                    )
                    continue
                raw_text = resolved.read_text(encoding="utf-8")
                payload = json.loads(raw_text)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                logger.warning("Skipping malformed crew state file %s: %s", path, exc)
                continue

            if not isinstance(payload, dict):
                logger.warning("Skipping non-object crew state payload in %s", path)
                continue

            ticket_key = _parse_optional_str(payload.get("ticket_key"))
            if not ticket_key:
                logger.warning("Skipping crew state file %s missing ticket_key", path)
                continue

            raw_status = _parse_optional_str(payload.get("status"))
            if raw_status not in {"running", "succeeded", "failed"}:
                logger.warning(
                    "Skipping crew state file %s with unsupported status %r",
                    path,
                    raw_status,
                )
                continue
            status: CrewRunStatus = raw_status  # type: ignore[assignment]

            pid = _parse_positive_int(payload.get("pid"))
            worktree = _parse_optional_str(payload.get("worktree"))
            project = (
                _parse_optional_str(payload.get("project"))
                or _infer_project_from_worktree(worktree)
                or "unknown"
            )
            is_research = _is_research_project(project)
            if is_research:
                project = "research"
            source = _normalize_source(payload.get("source"))
            crew_id = _parse_optional_str(payload.get("crew_id"))
            ui_port = _parse_port(payload.get("ui_port"))
            title = _parse_optional_str(payload.get("title"))
            branch = _parse_optional_str(payload.get("branch"))
            updated_at = _parse_optional_str(payload.get("updated_at"))
            started_at = (
                _parse_optional_str(payload.get("started_at"))
                or updated_at
                or _format_mtime_iso(stat_info.st_mtime)
            )
            finished_at = _parse_optional_str(payload.get("finished_at"))
            exit_code = _parse_int_strict(payload.get("exit_code"))
            current_stage = _parse_optional_str(payload.get("current_stage"))
            current_cycle = _parse_positive_int(payload.get("current_cycle"))
            max_cycles = _parse_positive_int(payload.get("max_cycles")) or (1 if is_research else 3)
            active_roles = _normalize_active_roles(payload.get("active_roles"))
            raw_skip_ui = payload.get("skip_ui")
            skip_ui = raw_skip_ui if isinstance(raw_skip_ui, bool) else False
            ticket_id = _parse_positive_int(payload.get("ticket_id"))
            stage_started_at = _parse_optional_str(payload.get("stage_started_at"))
            stage_timings = _parse_stage_timings(payload.get("stage_timings"))
            total_duration_sec = _parse_non_negative_int(payload.get("total_duration_sec"))

            friction_summary: str | None = None
            failure_reason: str | None = None
            if status == "running":
                if not _is_crew_pid_alive(pid, proc_root=proc_root):
                    status = "failed"
                    active_roles = []
                    finished_at = finished_at or updated_at or started_at
                    pid_desc = f"PID {pid}" if pid is not None else "invalid PID"
                    friction_summary = _sanitize_friction_summary(
                        f"Aborted: crew process exited unexpectedly ({pid_desc} not running)"
                    )
                    failure_reason = _sanitize_failure_reason(payload.get("failure_reason"))
                elif not active_roles and current_stage:
                    inferred_roles = []
                    for tok in current_stage.strip().upper().split("+"):
                        classified = _classify_stage(tok.strip())
                        if classified is not None:
                            inferred_roles.append(classified[0])
                    active_roles = _normalize_active_roles(inferred_roles)
            else:
                active_roles = []
                if status == "failed":
                    failure_reason = _sanitize_failure_reason(payload.get("failure_reason"))
                    provided_friction = _parse_optional_str(payload.get("friction_summary"))
                    if provided_friction:
                        friction_summary = _sanitize_friction_summary(provided_friction)
                    elif current_stage and exit_code is not None:
                        friction_summary = _sanitize_friction_summary(
                            f"Aborted: {current_stage} exited with code {exit_code}"
                        )
                    elif exit_code is not None:
                        friction_summary = _sanitize_friction_summary(
                            f"Crew exited with code {exit_code}"
                        )
                    else:
                        friction_summary = "Crew run failed"

            if status != "failed":
                failure_reason = None

            stage_history = _synthesize_stage_history(
                current_stage=current_stage,
                current_cycle=current_cycle,
                active_roles=active_roles,
                status=status,
                started_at=started_at,
                updated_at=updated_at,
                finished_at=finished_at,
                exit_code=exit_code,
                skip_ui=skip_ui,
                is_research=is_research,
            )

            discovered.append(
                CrewRunInfo(
                    ticket_id=ticket_id,
                    ticket_key=ticket_key,
                    project=project,
                    status=status,
                    pid=pid,
                    started_at=started_at,
                    finished_at=finished_at,
                    exit_code=exit_code,
                    skip_ui=skip_ui,
                    log_file=_parse_optional_str(payload.get("log_file")) or "",
                    log_tail="",
                    command=_parse_optional_str(payload.get("command")) or "",
                    current_cycle=current_cycle,
                    max_cycles=max_cycles,
                    active_roles=active_roles,
                    current_stage=current_stage,
                    stage_started_at=(
                        stage_started_at or (updated_at or started_at if current_stage else None)
                    ),
                    stage_timings=stage_timings,
                    total_duration_sec=total_duration_sec,
                    stage_history=stage_history,
                    friction_summary=friction_summary,
                    failure_reason=failure_reason,
                    crew_id=crew_id,
                    source=source,
                    worktree=worktree,
                    ui_port=ui_port,
                    title=title,
                    branch=branch,
                    updated_at=updated_at,
                )
            )

        return discovered

    def _collect_merged_runs_locked(self) -> list[CrewRunInfo]:
        """Merge in-memory UI runs, persistent crew-state files, and /proc fallback."""
        mem_infos = [run.to_info() for run in self._runs]
        state_infos = self._read_state_files()

        matched_state_indices: set[int] = set()
        merged: list[CrewRunInfo] = []

        for mem in mem_infos:
            mem_key = mem.ticket_key.upper()
            match_idx: int | None = None
            for idx, st in enumerate(state_infos):
                if idx in matched_state_indices:
                    continue
                if st.ticket_key.upper() != mem_key:
                    continue
                same_pid = mem.pid is not None and st.pid is not None and mem.pid == st.pid
                both_running = mem.status == "running" and st.status == "running"
                same_terminal_ui = (
                    mem.status != "running" and st.status != "running" and st.source == mem.source
                )
                if same_pid or both_running or same_terminal_ui:
                    match_idx = idx
                    break
            if match_idx is not None:
                matched_state_indices.add(match_idx)
                merged.append(_merge_memory_and_state_run(mem, state_infos[match_idx]))
            else:
                merged.append(mem)

        for idx, st in enumerate(state_infos):
            if idx not in matched_state_indices:
                merged.append(st)

        running_keys = {r.ticket_key.upper() for r in merged if r.status == "running"}
        running_pids = {r.pid for r in merged if r.status == "running" and r.pid is not None}

        for proc_info in _scan_proc_for_crews(self._effective_proc_root()):
            norm_key = proc_info.ticket_key.upper()
            if norm_key in running_keys or (
                proc_info.pid is not None and proc_info.pid in running_pids
            ):
                continue
            merged.append(proc_info)
            running_keys.add(norm_key)
            if proc_info.pid is not None:
                running_pids.add(proc_info.pid)

        running_runs = [r for r in merged if r.status == "running"]
        running_ticket_keys = {r.ticket_key.upper() for r in running_runs}
        terminal_runs = [
            r
            for r in merged
            if r.status != "running" and r.ticket_key.upper() not in running_ticket_keys
        ]

        # Running first: Crew 1, Crew 2, then newest started_at first
        running_runs.sort(key=lambda r: r.started_at or "", reverse=True)
        running_runs.sort(key=lambda r: _crew_slot_sort_key(r.crew_id))

        # Terminal runs: newest first
        terminal_runs.sort(
            key=lambda r: r.finished_at or r.updated_at or r.started_at or "",
            reverse=True,
        )

        combined = running_runs + terminal_runs
        if len(combined) > MAX_TRACKED_RUNS:
            # Always retain all active runs even if terminal history is large.
            keep_terminal = max(0, MAX_TRACKED_RUNS - len(running_runs))
            combined = running_runs + terminal_runs[:keep_terminal]
        return combined

    def list_runs(self) -> CrewRunsPayload:
        """Return merged crew runs (active slots first, then terminal newest-first)."""
        with self._lock:
            infos = self._collect_merged_runs_locked()

        active_projects = sorted({info.project for info in infos if info.status == "running"})
        return CrewRunsPayload(
            status="ok",
            error=None,
            active_projects=active_projects,
            max_concurrent_crews=MAX_CONCURRENT_CREWS,
            runs=infos,
        )

    def _cleanup_stale_state_files_locked(self, target_key: str) -> None:
        """Safely remove stale terminal or dead-PID crew-state JSON files for target_key."""
        state_dir = self._settings.crew_state_dir.expanduser()
        if not state_dir.is_dir():
            return

        try:
            resolved_root = state_dir.resolve()
            candidates = sorted(state_dir.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            logger.warning(
                "Failed to list crew state directory %s for cleanup: %s",
                state_dir,
                exc,
            )
            return

        proc_root = self._effective_proc_root()
        norm_target = target_key.strip().upper()

        for path in candidates:
            if path.name.startswith(".") or path.suffix != ".json":
                continue
            try:
                if path.is_symlink():
                    logger.warning(
                        "Skipping symlinked crew state file during rerun cleanup: %s",
                        path,
                    )
                    continue
                resolved = path.resolve()
                if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
                    logger.warning(
                        "Skipping invalid crew state entry during rerun cleanup: %s",
                        path,
                    )
                    continue
                stat_info = resolved.stat()
                if stat_info.st_size == 0 or stat_info.st_size > MAX_STATE_FILE_BYTES:
                    continue
                payload = json.loads(resolved.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                logger.warning(
                    "Skipping malformed crew state file %s during rerun cleanup: %s",
                    path,
                    exc,
                )
                continue

            if not isinstance(payload, dict):
                continue

            file_ticket_key = _parse_optional_str(payload.get("ticket_key"))
            if not file_ticket_key or file_ticket_key.upper() != norm_target:
                continue

            raw_status = _parse_optional_str(payload.get("status"))
            if raw_status not in {"running", "succeeded", "failed"}:
                continue

            pid = _parse_positive_int(payload.get("pid"))
            if raw_status == "running" and _is_crew_pid_alive(pid, proc_root=proc_root):
                continue

            try:
                path.unlink()
                logger.info(
                    "Removed stale crew state file %s for %s (status=%s, pid=%s)",
                    path,
                    norm_target,
                    raw_status,
                    pid,
                )
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning("Failed to remove stale crew state file %s: %s", path, exc)

    def start_for_ticket(
        self,
        ticket_id: str,
        payload: CrewStartRequest,
    ) -> CrewRunInfo:
        """Validate ticket/workspace/slots and launch nostromo-crew in an isolated worktree."""
        ticket = fetch_ticket_detail(self._settings, ticket_id)
        if ticket.status == "done" and not payload.allow_done:
            raise TicketsServiceError(
                409,
                f"Ticket {ticket.ticket_key} is already done; reopen it before starting the crew.",
            )
        if not ticket.ticket_key or ticket.ticket_key.startswith("-"):
            raise TicketsServiceError(400, f"Invalid ticket key: {ticket.ticket_key!r}")

        is_research = _is_research_project(ticket.project)
        project_dir: Path | None = None
        if not is_research:
            project_dir = _resolve_project_dir(self._settings.workspace_dir, ticket.project)
        crew_bin = resolve_crew_bin(self._settings)
        if not crew_bin:
            raise TicketsServiceError(
                503,
                "nostromo-crew executable not found on PATH or in ~/.local/bin/nostromo-crew",
            )

        with self._lock:
            merged_runs = self._collect_merged_runs_locked()
            live_runs = [run for run in merged_runs if run.status == "running"]

            target_key = ticket.ticket_key.upper()
            for existing in live_runs:
                if existing.ticket_key.upper() == target_key:
                    slot_label = existing.crew_id or "active slot"
                    raise TicketsServiceError(
                        409,
                        f"Crew is already running for {existing.ticket_key} "
                        f"({slot_label}, PID {existing.pid or '?'}).",
                    )

            if len(live_runs) >= MAX_CONCURRENT_CREWS:
                busy_summary = ", ".join(
                    f"{run.crew_id or 'Crew'} ({run.ticket_key})" for run in live_runs
                )
                raise TicketsServiceError(
                    409,
                    f"All {MAX_CONCURRENT_CREWS} crew slots are busy: {busy_summary}.",
                )

            crew_id, allocated_port = _select_next_slot_and_port(live_runs)
            ui_port: int | None = None if is_research else allocated_port

            log_dir = self._settings.crew_log_dir.expanduser()
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to prepare crew log directory {log_dir}: {exc}",
                ) from exc

            stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
            log_path: Path | None = None
            log_handle = None
            for attempt in range(1, 1000):
                suffix = "" if attempt == 1 else f"-{attempt}"
                candidate = log_dir / f"{ticket.ticket_key}-{stamp}{suffix}.log"
                try:
                    log_handle = candidate.open("x", encoding="utf-8")
                    log_path = candidate
                    break
                except FileExistsError:
                    continue
                except OSError as exc:
                    raise TicketsServiceError(
                        500,
                        f"Failed to open crew log file {candidate}: {exc}",
                    ) from exc

            if log_path is None or log_handle is None:
                raise TicketsServiceError(
                    500,
                    f"Failed to allocate unique crew log file for {ticket.ticket_key} in {log_dir}",
                )

            if is_research:
                cmd = [
                    crew_bin,
                    "--research",
                    "--ticket",
                    ticket.ticket_key,
                    "--crew-id",
                    crew_id,
                    "--source",
                    "ui",
                ]
                spawn_cwd = str(log_dir)
                effective_project = "research"
                effective_skip_ui = False
                effective_max_cycles = 1
                effective_branch: str | None = None
            else:
                assert project_dir is not None
                cmd = [
                    crew_bin,
                    str(project_dir),
                    "--ticket",
                    ticket.ticket_key,
                    "--max-cycles",
                    str(payload.max_cycles),
                    "--worktree",
                    "--ui-port",
                    str(ui_port),
                    "--crew-id",
                    crew_id,
                    "--source",
                    "ui",
                ]
                if payload.skip_ui:
                    cmd.append("--skip-ui")
                spawn_cwd = str(project_dir)
                effective_project = ticket.project
                effective_skip_ui = payload.skip_ui
                effective_max_cycles = payload.max_cycles
                effective_branch = ticket.branch

            self._cleanup_stale_state_files_locked(target_key)

            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=spawn_cwd,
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
                project=effective_project,
                started_at=_now_iso(),
                skip_ui=effective_skip_ui,
                log_path=log_path,
                command=shlex.join(cmd),
                process=proc,
                max_cycles=effective_max_cycles,
                crew_id=crew_id,
                source="ui",
                worktree=None,
                ui_port=ui_port,
                title=ticket.title,
                branch=effective_branch,
            )
            self._runs = [
                run
                for run in self._runs
                if not (run.ticket_key.upper() == target_key and run.status != "running")
            ]
            self._runs.insert(0, tracked)
            if len(self._runs) > MAX_TRACKED_RUNS:
                del self._runs[MAX_TRACKED_RUNS:]

            port_desc = f"port={ui_port}" if ui_port is not None else "read-only"
            logger.info(
                "Launched nostromo-crew (%s, %s) for %s in %s (PID %s, log=%s)",
                crew_id,
                port_desc,
                ticket.ticket_key,
                spawn_cwd,
                getattr(proc, "pid", None),
                log_path,
            )
            return tracked.to_info()
