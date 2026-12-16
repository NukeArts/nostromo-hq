"""Collector 7: Managed nostromo-crew dispatcher and live log tail monitor."""

from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from nostromo_hq.collectors.crew_history import StageSynthesisContext, _synthesize_stage_history
from nostromo_hq.collectors.crew_parsing import (
    _PARSE_TAIL_FALLBACK_BYTES,
    CREW_SLOT_DEFAULT_PORTS,
    CREW_SLOT_NAMES,
    DEFAULT_PROC_ROOT,
    MAX_CONCURRENT_CREWS,
    MAX_FAILURE_REASON_CHARS,
    MAX_FRICTION_SUMMARY_CHARS,
    MAX_PARSE_LINE_BYTES,
    MAX_PARSE_LOG_BYTES,
    MAX_STATE_FILE_BYTES,
    MAX_TRACKED_RUNS,
    ParsedCrewLog,
    _classify_stage,
    _crew_slot_sort_key,
    _format_mtime_iso,
    _is_research_project,
    _normalize_active_roles,
    _normalize_source,
    _now_iso,
    _parse_active_role_runtimes,
    _parse_int_strict,
    _parse_non_negative_int,
    _parse_optional_str,
    _parse_port,
    _parse_positive_int,
    _parse_stage_timings,
    _sanitize_failure_reason,
    _sanitize_friction_summary,
    extract_latest_runtime_from_log,
    parse_crew_log,
)
from nostromo_hq.collectors.crew_parsing import (
    _read_log_for_parsing as _parse_read_log,
)
from nostromo_hq.collectors.crew_proc import (
    _infer_project_from_worktree,
    _is_crew_pid_alive,
    _scan_proc_for_crews,
)
from nostromo_hq.collectors.crew_state import (
    _merge_memory_and_state_run,
    _resolve_project_dir,
    _select_next_slot_and_port,
    _TrackedCrewRun,
)
from nostromo_hq.collectors.power_profile import load_power_profile
from nostromo_hq.collectors.tickets import TicketsServiceError, fetch_ticket_detail
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    CrewRunStatus,
    CrewStartRequest,
    TicketDetailProxy,
)

logger = logging.getLogger(__name__)

__all__ = [
    "CREW_SLOT_DEFAULT_PORTS",
    "CREW_SLOT_NAMES",
    "DEFAULT_PROC_ROOT",
    "MAX_CONCURRENT_CREWS",
    "MAX_FAILURE_REASON_CHARS",
    "MAX_FRICTION_SUMMARY_CHARS",
    "MAX_PARSE_LINE_BYTES",
    "MAX_PARSE_LOG_BYTES",
    "MAX_STATE_FILE_BYTES",
    "os",
    "MAX_TRACKED_RUNS",
    "CrewManager",
    "ParsedCrewLog",
    "_PARSE_TAIL_FALLBACK_BYTES",
    "_read_log_for_parsing",
    "_crew_slot_sort_key",
    "_now_iso",
    "parse_crew_log",
    "resolve_crew_bin",
]


def _read_log_for_parsing(log_path: Path) -> str:
    """Stream crew log using this module's limit constants (preserving test monkeypatching)."""
    return _parse_read_log(
        log_path,
        max_log_bytes=MAX_PARSE_LOG_BYTES,
        tail_fallback_bytes=_PARSE_TAIL_FALLBACK_BYTES,
        max_line_bytes=MAX_PARSE_LINE_BYTES,
    )


@dataclass(frozen=True, slots=True)
class _CrewLaunchSpec:
    cmd: list[str]
    spawn_cwd: str
    effective_project: str
    effective_skip_ui: bool
    effective_max_cycles: int
    effective_branch: str | None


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


def _load_state_json_file(
    path: Path,
    resolved_root: Path,
    *,
    reject_symlinks: bool = False,
    log_suffix: str = "",
) -> tuple[dict[str, Any], float] | None:
    """Validate and decode one crew-state JSON file inside resolved_root."""
    if path.name.startswith(".") or path.suffix != ".json":
        return None
    try:
        if reject_symlinks and path.is_symlink():
            logger.warning("Skipping symlinked crew state file%s: %s", log_suffix, path)
            return None
        resolved = path.resolve()
        if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
            logger.warning("Skipping invalid crew state entry%s %s", log_suffix, path)
            return None
        stat_info = resolved.stat()
        if stat_info.st_size == 0 or stat_info.st_size > MAX_STATE_FILE_BYTES:
            if not log_suffix:
                logger.warning(
                    "Skipping crew state file %s with unexpected size %d",
                    path,
                    stat_info.st_size,
                )
            return None
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("Skipping malformed crew state file%s %s: %s", log_suffix, path, exc)
        return None

    if not isinstance(payload, dict):
        if not log_suffix:
            logger.warning("Skipping non-object crew state payload in %s", path)
        return None
    return payload, stat_info.st_mtime


def _infer_active_roles_from_stage(current_stage: str) -> list[str]:
    inferred: list[str] = []
    for tok in current_stage.strip().upper().split("+"):
        classified = _classify_stage(tok.strip())
        if classified is not None:
            inferred.append(classified[0])
    return _normalize_active_roles(inferred)


def _resolve_state_liveness_and_friction(
    payload: dict[str, Any],
    *,
    status: CrewRunStatus,
    pid: int | None,
    proc_root: Path,
    current_stage: str | None,
    active_roles: list[str],
    exit_code: int | None,
    started_at: str,
    updated_at: str | None,
    finished_at: str | None,
) -> tuple[CrewRunStatus, list[str], str | None, str | None, str | None]:
    """Reconcile PID liveness, active roles, friction summary, and failure reason."""
    if status == "running":
        if not _is_crew_pid_alive(pid, proc_root=proc_root):
            pid_desc = f"PID {pid}" if pid is not None else "invalid PID"
            friction = _sanitize_friction_summary(
                f"Aborted: crew process exited unexpectedly ({pid_desc} not running)"
            )
            failure = _sanitize_failure_reason(payload.get("failure_reason"))
            return "failed", [], (finished_at or updated_at or started_at), friction, failure
        if not active_roles and current_stage:
            active_roles = _infer_active_roles_from_stage(current_stage)
        return status, active_roles, finished_at, None, None

    if status != "failed":
        return status, [], finished_at, None, None

    failure_reason = _sanitize_failure_reason(payload.get("failure_reason"))
    provided_friction = _parse_optional_str(payload.get("friction_summary"))
    if provided_friction:
        friction_summary = _sanitize_friction_summary(provided_friction)
    elif current_stage and exit_code is not None:
        friction_summary = _sanitize_friction_summary(
            f"Aborted: {current_stage} exited with code {exit_code}"
        )
    elif exit_code is not None:
        friction_summary = _sanitize_friction_summary(f"Crew exited with code {exit_code}")
    else:
        friction_summary = "Crew run failed"
    return status, [], finished_at, friction_summary, failure_reason


def _build_state_run_info(
    payload: dict[str, Any],
    *,
    path: Path,
    mtime: float,
    proc_root: Path,
) -> CrewRunInfo | None:
    """Convert a validated crew-state JSON dict into a CrewRunInfo record."""
    ticket_key = _parse_optional_str(payload.get("ticket_key"))
    if not ticket_key:
        logger.warning("Skipping crew state file %s missing ticket_key", path)
        return None

    raw_status = _parse_optional_str(payload.get("status"))
    if raw_status not in {"running", "succeeded", "failed"}:
        logger.warning(
            "Skipping crew state file %s with unsupported status %r",
            path,
            raw_status,
        )
        return None
    initial_status: CrewRunStatus = raw_status  # type: ignore[assignment]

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

    updated_at = _parse_optional_str(payload.get("updated_at"))
    started_at = (
        _parse_optional_str(payload.get("started_at")) or updated_at or _format_mtime_iso(mtime)
    )
    exit_code = _parse_int_strict(payload.get("exit_code"))
    current_stage = _parse_optional_str(payload.get("current_stage"))
    current_cycle = _parse_positive_int(payload.get("current_cycle"))
    max_cycles = _parse_positive_int(payload.get("max_cycles")) or (1 if is_research else 3)
    raw_skip_ui = payload.get("skip_ui")
    skip_ui = raw_skip_ui if isinstance(raw_skip_ui, bool) else False
    log_file_str = _parse_optional_str(payload.get("log_file")) or ""

    status, active_roles, finished_at, friction_summary, failure_reason = (
        _resolve_state_liveness_and_friction(
            payload,
            status=initial_status,
            pid=pid,
            proc_root=proc_root,
            current_stage=current_stage,
            active_roles=_normalize_active_roles(payload.get("active_roles")),
            exit_code=exit_code,
            started_at=started_at,
            updated_at=updated_at,
            finished_at=_parse_optional_str(payload.get("finished_at")),
        )
    )

    stage_history = _synthesize_stage_history(
        current_stage,
        current_cycle,
        active_roles,
        StageSynthesisContext(
            status=status,
            started_at=started_at,
            updated_at=updated_at,
            finished_at=finished_at,
            exit_code=exit_code,
            skip_ui=skip_ui,
            is_research=is_research,
        ),
    )

    raw_engine = _parse_optional_str(payload.get("active_engine"))
    active_engine = raw_engine.lower() if raw_engine else None
    active_model = _parse_optional_str(payload.get("active_model"))
    raw_effort = _parse_optional_str(payload.get("active_effort"))
    active_effort = raw_effort.lower() if raw_effort else None
    active_role_runtimes = (
        _parse_active_role_runtimes(payload.get("active_role_runtimes"))
        if status == "running"
        else None
    )
    if status == "running" and active_model is None and active_role_runtimes:
        for role_rt in active_role_runtimes.values():
            if role_rt.get("model"):
                active_engine = active_engine or role_rt.get("engine")
                active_model = active_model or role_rt.get("model")
                active_effort = active_effort or role_rt.get("effort")
                break
    if status == "running" and active_model is None and log_file_str:
        fb_engine, fb_model, fb_effort = extract_latest_runtime_from_log(Path(log_file_str))
        active_engine = active_engine or fb_engine
        active_model = active_model or fb_model
        active_effort = active_effort or fb_effort

    raw_fast_track = _parse_optional_str(payload.get("fast_track"))
    stage_started_at = _parse_optional_str(payload.get("stage_started_at"))
    return CrewRunInfo(
        ticket_id=_parse_positive_int(payload.get("ticket_id")),
        ticket_key=ticket_key,
        project=project,
        status=status,
        pid=pid,
        started_at=started_at,
        finished_at=finished_at,
        exit_code=exit_code,
        skip_ui=skip_ui,
        log_file=log_file_str,
        log_tail="",
        command=_parse_optional_str(payload.get("command")) or "",
        current_cycle=current_cycle,
        max_cycles=max_cycles,
        active_roles=active_roles,
        current_stage=current_stage,
        stage_started_at=stage_started_at or (updated_at or started_at if current_stage else None),
        stage_timings=_parse_stage_timings(payload.get("stage_timings")),
        total_duration_sec=_parse_non_negative_int(payload.get("total_duration_sec")),
        stage_history=stage_history,
        friction_summary=friction_summary,
        failure_reason=failure_reason,
        crew_id=_parse_optional_str(payload.get("crew_id")),
        source=_normalize_source(payload.get("source")),
        worktree=worktree,
        ui_port=_parse_port(payload.get("ui_port")),
        title=_parse_optional_str(payload.get("title")),
        branch=_parse_optional_str(payload.get("branch")),
        updated_at=updated_at,
        active_engine=active_engine,
        active_model=active_model,
        active_effort=active_effort,
        active_role_runtimes=active_role_runtimes,
        fast_track=raw_fast_track.lower() if raw_fast_track else None,
    )


def _open_unique_crew_log(log_dir: Path, ticket_key: str) -> tuple[Path, IO[str]]:
    """Create and exclusively open a unique crew log file for ticket_key."""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TicketsServiceError(
            500,
            f"Failed to prepare crew log directory {log_dir}: {exc}",
        ) from exc

    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    for attempt in range(1, 1000):
        suffix = "" if attempt == 1 else f"-{attempt}"
        candidate = log_dir / f"{ticket_key}-{stamp}{suffix}.log"
        try:
            return candidate, candidate.open("x", encoding="utf-8")
        except FileExistsError:
            continue
        except OSError as exc:
            raise TicketsServiceError(
                500,
                f"Failed to open crew log file {candidate}: {exc}",
            ) from exc

    raise TicketsServiceError(
        500,
        f"Failed to allocate unique crew log file for {ticket_key} in {log_dir}",
    )


def _build_crew_launch_spec(
    *,
    crew_bin: str,
    ticket: TicketDetailProxy,
    payload: CrewStartRequest,
    is_research: bool,
    project_dir: Path | None,
    log_dir: Path,
    crew_id: str,
    ui_port: int | None,
) -> _CrewLaunchSpec:
    """Build subprocess argv and metadata for either research or standard crew runs."""
    if is_research:
        return _CrewLaunchSpec(
            cmd=[
                crew_bin,
                "--research",
                "--ticket",
                ticket.ticket_key,
                "--crew-id",
                crew_id,
                "--source",
                "ui",
            ],
            spawn_cwd=str(log_dir),
            effective_project="research",
            effective_skip_ui=False,
            effective_max_cycles=1,
            effective_branch=None,
        )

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
    return _CrewLaunchSpec(
        cmd=cmd,
        spawn_cwd=str(project_dir),
        effective_project=ticket.project,
        effective_skip_ui=payload.skip_ui,
        effective_max_cycles=payload.max_cycles,
        effective_branch=ticket.branch,
    )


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
            loaded = _load_state_json_file(path, resolved_root)
            if loaded is None:
                continue
            payload, mtime = loaded
            info = _build_state_run_info(payload, path=path, mtime=mtime, proc_root=proc_root)
            if info is not None:
                discovered.append(info)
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
                if idx in matched_state_indices or st.ticket_key.upper() != mem_key:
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

    def _effective_max_crews(self) -> int:
        """Return active crew slot ceiling from power profile (honoring test monkeypatches)."""
        if MAX_CONCURRENT_CREWS != 2:
            return max(1, int(MAX_CONCURRENT_CREWS))
        return max(1, min(len(CREW_SLOT_NAMES), load_power_profile(self._settings).max_crews))

    def list_runs(self) -> CrewRunsPayload:
        """Return merged crew runs (active slots first, then terminal newest-first)."""
        with self._lock:
            infos = self._collect_merged_runs_locked()

        active_projects = sorted({info.project for info in infos if info.status == "running"})
        return CrewRunsPayload(
            status="ok",
            error=None,
            active_projects=active_projects,
            max_concurrent_crews=self._effective_max_crews(),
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
            loaded = _load_state_json_file(
                path,
                resolved_root,
                reject_symlinks=True,
                log_suffix=" during rerun cleanup",
            )
            if loaded is None:
                continue
            payload, _mtime = loaded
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

    def _assert_slot_available_locked(self, target_key: str) -> list[CrewRunInfo]:
        """Ensure target_key is not already running and at least one crew slot is free."""
        merged_runs = self._collect_merged_runs_locked()
        live_runs = [run for run in merged_runs if run.status == "running"]
        for existing in live_runs:
            if existing.ticket_key.upper() == target_key:
                slot_label = existing.crew_id or "active slot"
                raise TicketsServiceError(
                    409,
                    f"Crew is already running for {existing.ticket_key} "
                    f"({slot_label}, PID {existing.pid or '?'}).",
                )
        max_crews = self._effective_max_crews()
        if len(live_runs) >= max_crews:
            busy_summary = ", ".join(
                f"{run.crew_id or 'Crew'} ({run.ticket_key})" for run in live_runs
            )
            raise TicketsServiceError(
                409,
                f"All {max_crews} crew slots are busy: {busy_summary}.",
            )
        return live_runs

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
        project_dir = (
            None
            if is_research
            else _resolve_project_dir(self._settings.workspace_dir, ticket.project)
        )
        crew_bin = resolve_crew_bin(self._settings)
        if not crew_bin:
            raise TicketsServiceError(
                503,
                "nostromo-crew executable not found on PATH or in ~/.local/bin/nostromo-crew",
            )

        with self._lock:
            target_key = ticket.ticket_key.upper()
            live_runs = self._assert_slot_available_locked(target_key)
            crew_id, allocated_port = _select_next_slot_and_port(live_runs)
            ui_port: int | None = None if is_research else allocated_port

            log_dir = self._settings.crew_log_dir.expanduser()
            log_path, log_handle = _open_unique_crew_log(log_dir, ticket.ticket_key)
            spec = _build_crew_launch_spec(
                crew_bin=crew_bin,
                ticket=ticket,
                payload=payload,
                is_research=is_research,
                project_dir=project_dir,
                log_dir=log_dir,
                crew_id=crew_id,
                ui_port=ui_port,
            )
            self._cleanup_stale_state_files_locked(target_key)

            try:
                proc = subprocess.Popen(
                    spec.cmd,
                    cwd=spec.spawn_cwd,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                raise TicketsServiceError(500, f"Failed to launch nostromo-crew: {exc}") from exc
            finally:
                log_handle.close()

            tracked = _TrackedCrewRun(
                ticket_id=ticket.id,
                ticket_key=ticket.ticket_key,
                project=spec.effective_project,
                started_at=_now_iso(),
                skip_ui=spec.effective_skip_ui,
                log_path=log_path,
                command=shlex.join(spec.cmd),
                process=proc,
                max_cycles=spec.effective_max_cycles,
                crew_id=crew_id,
                source="ui",
                worktree=None,
                ui_port=ui_port,
                title=ticket.title,
                branch=spec.effective_branch,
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
                spec.spawn_cwd,
                getattr(proc, "pid", None),
                log_path,
            )
            return tracked.to_info()
