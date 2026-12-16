"""In-memory tracked crew run state, merging, and slot allocation helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.crew_parsing import (
    CREW_SLOT_DEFAULT_PORTS,
    CREW_SLOT_NAMES,
    _is_research_project,
    _now_iso,
    _read_log_for_parsing,
    _read_log_tail,
    parse_crew_log,
)
from nostromo_hq.collectors.tickets import TicketsServiceError
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunStatus,
    CrewSource,
    CrewStageStep,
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
            active_engine=parsed.active_engine,
            active_model=parsed.active_model,
            active_effort=parsed.active_effort,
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
        active_engine=state.active_engine or mem.active_engine,
        active_model=state.active_model or mem.active_model,
        active_effort=state.active_effort or mem.active_effort,
        active_role_runtimes=(
            (state.active_role_runtimes or mem.active_role_runtimes)
            if mem.status == "running"
            else None
        ),
        fast_track=state.fast_track or mem.fast_track,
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
