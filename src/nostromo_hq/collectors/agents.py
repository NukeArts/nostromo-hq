"""Collector 5: Per-agent progress, run history, workloads, and board previews."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors._file_io import read_bounded_bytes
from nostromo_hq.collectors.crew import CrewManager, _crew_slot_sort_key
from nostromo_hq.collectors.telemetry import MAX_LIMIT, collect_telemetry
from nostromo_hq.collectors.workloads import collect_workloads
from nostromo_hq.collectors.workspaces import collect_workspaces
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ActiveRoleCrew,
    AgentArtifact,
    AgentProgress,
    AgentRole,
    AgentsPayload,
    CollectorStatus,
    ContainerWorkload,
    CrewRunInfo,
    CrewRunsPayload,
    ProcessWorkload,
    TelemetryPayload,
    TelemetryRun,
    TicketsOverviewPayload,
    TicketSummary,
    WorkloadCategory,
    WorkloadsPayload,
    WorkspacesPayload,
)

logger = logging.getLogger(__name__)

MAX_AGENT_RUNS = 50
MAX_PREVIEW_LINES = 160
MAX_PREVIEW_CHARS = 8000
MAX_PREVIEW_READ_BYTES = 64 * 1024


@dataclass(frozen=True)
class _AgentDefinition:
    role: AgentRole
    label: str
    description: str
    artifact_filename: str
    workload_categories: tuple[WorkloadCategory, ...]
    include_screenshots: bool = False


_AGENT_DEFINITIONS: tuple[_AgentDefinition, ...] = (
    _AgentDefinition(
        role="boss",
        label="Boss",
        description="Tech Lead & Orchestrator — specs, reviews, and merges",
        artifact_filename="SPEC.md",
        workload_categories=(),
    ),
    _AgentDefinition(
        role="ui-designer",
        label="UI-Designer",
        description="UI/UX Architecture & Visual Hierarchy — authors DESIGN.md",
        artifact_filename="DESIGN.md",
        workload_categories=(),
    ),
    _AgentDefinition(
        role="dev",
        label="Dev",
        description="Implementation & Fixes — builds features and resolves defects",
        artifact_filename="DEV_HANDOFF.md",
        workload_categories=("pytest", "podman"),
    ),
    _AgentDefinition(
        role="qa",
        label="QA",
        description="Verification & Regression Testing — validates acceptance criteria",
        artifact_filename="QA_REPORT.md",
        workload_categories=("pytest",),
    ),
    _AgentDefinition(
        role="ui-grader",
        label="UI-Grader",
        description="Headless Browser & Accessibility Audit — visual and WCAG checks",
        artifact_filename="UI_GRADE.md",
        workload_categories=("chromium",),
        include_screenshots=True,
    ),
)


def _format_mtime_iso(mtime: float) -> str:
    """Convert a POSIX mtime to a local timezone-aware ISO-8601 timestamp."""
    return datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds")


def _truncate_preview(text: str) -> tuple[str, int, bool]:
    """Return bounded text preview, total line count, and truncation flag."""
    lines = text.splitlines()
    line_count = len(lines)
    truncated = False

    if line_count > MAX_PREVIEW_LINES:
        preview = "\n".join(lines[:MAX_PREVIEW_LINES])
        truncated = True
    else:
        preview = text

    if len(preview) > MAX_PREVIEW_CHARS:
        preview = preview[:MAX_PREVIEW_CHARS].rstrip()
        truncated = True

    return preview, line_count, truncated


def _read_board_artifact(
    project_dir: Path,
    project_name: str,
    filename: str,
    related_files: list[str],
) -> AgentArtifact | None:
    """Safely read an .agent-board/<filename> preview without escaping .agent-board."""
    board_dir = project_dir / ".agent-board"
    try:
        if board_dir.is_symlink() or not board_dir.is_dir():
            return None
        project_root = project_dir.resolve()
        board_root = board_dir.resolve()
    except (OSError, RuntimeError) as exc:
        logger.warning("Failed to resolve .agent-board in %s: %s", project_name, exc)
        return None

    if not board_root.is_relative_to(project_root) or board_root == project_root:
        return None

    candidate = board_root / filename
    relative_path = f".agent-board/{filename}"
    try:
        if candidate.is_symlink():
            message = f"Refused to read symlinked path outside .agent-board for {project_name}"
            logger.warning("%s", message)
            return AgentArtifact(
                project=project_name,
                filename=filename,
                relative_path=relative_path,
                related_files=related_files,
                error=message,
            )
        if not candidate.exists():
            return None
        resolved = candidate.resolve()
    except (OSError, RuntimeError) as exc:
        message = f"Failed to resolve {relative_path} in {project_name}: {exc}"
        logger.warning("%s", message)
        return AgentArtifact(
            project=project_name,
            filename=filename,
            relative_path=relative_path,
            related_files=related_files,
            error=message,
        )

    if not resolved.is_relative_to(board_root) or not resolved.is_file():
        message = f"Refused to read path outside .agent-board for {project_name}"
        logger.warning("%s", message)
        return AgentArtifact(
            project=project_name,
            filename=filename,
            relative_path=relative_path,
            related_files=related_files,
            error=message,
        )

    try:
        stat = resolved.stat()
        updated_at = _format_mtime_iso(stat.st_mtime)
        size_bytes = stat.st_size
        raw_bytes, byte_truncated = read_bounded_bytes(resolved, MAX_PREVIEW_READ_BYTES)
        decode_errors = "replace" if byte_truncated else "strict"
        raw_text = raw_bytes.decode("utf-8", errors=decode_errors)
    except (OSError, UnicodeDecodeError) as exc:
        message = f"Failed to read {relative_path} in {project_name}: {exc}"
        logger.warning("%s", message)
        return AgentArtifact(
            project=project_name,
            filename=filename,
            relative_path=relative_path,
            related_files=related_files,
            error=message,
        )

    preview, line_count, truncated = _truncate_preview(raw_text)
    if byte_truncated:
        truncated = True
    return AgentArtifact(
        project=project_name,
        filename=filename,
        relative_path=relative_path,
        updated_at=updated_at,
        size_bytes=size_bytes,
        line_count=line_count,
        preview=preview,
        truncated=truncated,
        related_files=related_files,
        error=None,
    )


def _summarize_role_runs(
    role_runs: list[TelemetryRun],
) -> tuple[int, int, int, int, float | None]:
    """Compute OK, Pass, Fail, Other counts and overall success rate for one agent."""
    ok_count = 0
    pass_count = 0
    fail_count = 0
    other_count = 0

    for run in role_runs:
        normalized = run.status.strip().lower()
        if normalized == "ok":
            ok_count += 1
        elif normalized == "pass":
            pass_count += 1
        elif normalized in {"fail", "error"}:
            fail_count += 1
        else:
            other_count += 1

    total = len(role_runs)
    success_rate = round(((ok_count + pass_count) / total) * 100.0, 1) if total > 0 else None
    return ok_count, pass_count, fail_count, other_count, success_rate


_PRE_CYCLE_ROLES: frozenset[AgentRole] = frozenset({"boss", "ui-designer"})

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_NON_WS_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_ROLE_STAGE_PREFIXES: dict[AgentRole, tuple[str, ...]] = {
    "boss": ("BOSS-", "RESEARCH"),
    "ui-designer": ("UI-DESIGNER",),
    "dev": ("DEV-",),
    "qa": ("QA-",),
    "ui-grader": ("UI-GRADER-",),
}


def _clean_optional_str(value: Any) -> str | None:
    """Return a stripped non-empty string or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _clean_title_str(value: Any) -> str | None:
    """Clean a ticket title: remove ASCII control chars and normalize whitespace."""
    if not isinstance(value, str):
        return None
    stripped = _NON_WS_CONTROL_CHARS_RE.sub("", value)
    cleaned = " ".join(
        stripped.replace("\r", " ").replace("\n", " ").replace("\t", " ").split()
    ).strip()
    return cleaned if cleaned else None


def _clean_branch_str(value: Any) -> str | None:
    """Clean a branch name: remove all ASCII control chars and outer whitespace."""
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    return cleaned if cleaned else None


def _clean_positive_int(value: Any) -> int | None:
    """Return a positive integer (>= 1), strictly rejecting booleans and non-ints."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _clean_optional_int(value: Any) -> int | None:
    """Return an integer, strictly rejecting booleans and non-ints."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _build_tickets_by_key(tickets: TicketsOverviewPayload | None) -> dict[str, TicketSummary]:
    """Index ticket summaries by upper-cased ticket_key for case-insensitive backfill."""
    if tickets is None or not tickets.tickets:
        return {}
    indexed: dict[str, TicketSummary] = {}
    for ticket in tickets.tickets:
        cleaned_key = _clean_optional_str(ticket.ticket_key)
        if cleaned_key:
            indexed[cleaned_key.upper()] = ticket
    return indexed


def _token_matches_role(token: str, role: AgentRole) -> bool:
    """Return True when a crew stage token belongs to the given agent role."""
    upper = token.upper()
    if role == "boss":
        return upper.startswith("BOSS-") or upper == "RESEARCH"
    if role == "ui-designer":
        return upper == "UI-DESIGNER"
    return upper.startswith(_ROLE_STAGE_PREFIXES[role])


def _resolve_active_crew_stage_for_role(
    run: CrewRunInfo,
    role: AgentRole,
) -> tuple[str | None, int | None]:
    """Resolve (active_stage, active_cycle) for a role in a running CrewRunInfo."""
    for step in reversed(run.stage_history):
        if step.role == role and step.status == "running":
            cycle = None if role in _PRE_CYCLE_ROLES else _clean_positive_int(step.cycle)
            return step.stage, cycle

    # Fallback when synthetic CrewRunInfo provides current_stage without stage_history.
    if run.current_stage:
        tokens = [token.strip() for token in run.current_stage.split("+") if token.strip()]
        for token in tokens:
            if _token_matches_role(token, role):
                cycle = None if role in _PRE_CYCLE_ROLES else _clean_positive_int(run.current_cycle)
                return token, cycle
        if len(tokens) == 1:
            belongs_to_other_role = any(
                other_role != role and _token_matches_role(tokens[0], other_role)
                for other_role in _ROLE_STAGE_PREFIXES
            )
            if not belongs_to_other_role:
                cycle = None if role in _PRE_CYCLE_ROLES else _clean_positive_int(run.current_cycle)
                return tokens[0], cycle

    return None, (None if role in _PRE_CYCLE_ROLES else _clean_positive_int(run.current_cycle))


def _resolve_active_crew_stage_started_at(
    run: CrewRunInfo,
    role: AgentRole,
) -> str | None:
    """Resolve stage_started_at from running stage_history step or run.stage_started_at."""
    for step in reversed(run.stage_history):
        if step.role == role and step.status == "running":
            step_started = _clean_optional_str(step.started_at)
            if step_started is not None:
                return step_started
            break
    return _clean_optional_str(run.stage_started_at)


def _active_role_crew_rank(item: ActiveRoleCrew) -> tuple[int, int, int, int, int, int, int, int]:
    """Rank duplicate ActiveRoleCrew entries by metadata richness."""
    return (
        1 if (item.crew_id and item.crew_id.strip()) else 0,
        1 if (item.stage and item.stage.strip()) else 0,
        1 if item.cycle is not None else 0,
        1 if (item.title and item.title.strip()) else 0,
        1 if (item.branch and item.branch.strip()) else 0,
        1 if (item.started_at and item.started_at.strip()) else 0,
        1 if (item.stage_started_at and item.stage_started_at.strip()) else 0,
        1 if (item.project and item.project.strip()) else 0,
    )


def _find_active_crews_for_role(
    crew: CrewRunsPayload | None,
    role: AgentRole,
    *,
    tickets_by_key: dict[str, TicketSummary] | None = None,
) -> list[ActiveRoleCrew]:
    """Collect all running crews active in `role`, deduplicated by ticket_key and slot-sorted."""
    if crew is None:
        return []

    by_ticket: dict[str, ActiveRoleCrew] = {}
    for run in crew.runs:
        if run.status != "running" or role not in run.active_roles:
            continue
        active_stage, active_cycle = _resolve_active_crew_stage_for_role(run, role)
        cleaned_key = run.ticket_key.strip() or run.ticket_key
        norm_key = cleaned_key.upper()
        cleaned_crew_id = _clean_optional_str(run.crew_id)
        cleaned_project = _clean_optional_str(run.project)
        cleaned_title = _clean_title_str(run.title)
        cleaned_branch = _clean_branch_str(run.branch)
        cleaned_started_at = _clean_optional_str(run.started_at)
        cleaned_stage_started_at = _resolve_active_crew_stage_started_at(run, role)
        cleaned_ticket_id = _clean_optional_int(run.ticket_id)
        cleaned_max_cycles = _clean_positive_int(run.max_cycles)
        candidate = ActiveRoleCrew(
            crew_id=cleaned_crew_id,
            ticket_key=cleaned_key,
            ticket_id=cleaned_ticket_id,
            title=cleaned_title,
            project=cleaned_project,
            branch=cleaned_branch,
            stage=active_stage,
            cycle=active_cycle,
            max_cycles=cleaned_max_cycles,
            source=run.source,
            started_at=cleaned_started_at,
            stage_started_at=cleaned_stage_started_at,
        )
        existing = by_ticket.get(norm_key)
        if existing is None:
            by_ticket[norm_key] = candidate
            continue

        if _active_role_crew_rank(candidate) > _active_role_crew_rank(existing):
            winner, loser = candidate, existing
        else:
            winner, loser = existing, candidate

        by_ticket[norm_key] = ActiveRoleCrew(
            crew_id=winner.crew_id or loser.crew_id,
            ticket_key=winner.ticket_key,
            ticket_id=winner.ticket_id if winner.ticket_id is not None else loser.ticket_id,
            title=winner.title or loser.title,
            project=winner.project or loser.project,
            branch=winner.branch or loser.branch,
            stage=winner.stage or loser.stage,
            cycle=winner.cycle if winner.cycle is not None else loser.cycle,
            max_cycles=(winner.max_cycles if winner.max_cycles is not None else loser.max_cycles),
            source=winner.source or loser.source,
            started_at=winner.started_at or loser.started_at,
            stage_started_at=winner.stage_started_at or loser.stage_started_at,
        )

    if tickets_by_key:
        for norm_key, item in list(by_ticket.items()):
            ticket = tickets_by_key.get(norm_key)
            if ticket is None:
                continue
            by_ticket[norm_key] = item.model_copy(
                update={
                    "ticket_id": (
                        item.ticket_id
                        if item.ticket_id is not None
                        else _clean_optional_int(ticket.id)
                    ),
                    "title": item.title or _clean_title_str(ticket.title),
                    "project": item.project or _clean_optional_str(ticket.project),
                    "branch": item.branch or _clean_branch_str(ticket.branch),
                }
            )

    active_crews = list(by_ticket.values())
    active_crews.sort(key=lambda item: (_crew_slot_sort_key(item.crew_id), item.ticket_key.upper()))
    return active_crews


def _find_active_crew_for_role(
    crew: CrewRunsPayload | None,
    role: AgentRole,
) -> tuple[str | None, int | None, str | None]:
    """Find primary running crew run where role is active: (ticket_key, cycle, stage)."""
    active_crews = _find_active_crews_for_role(crew, role)
    if not active_crews:
        return None, None, None
    primary = active_crews[0]
    return primary.ticket_key, primary.cycle, primary.stage


def _build_agent_snapshot_entry(
    defn: _AgentDefinition,
    role_runs: list[TelemetryRun],
    *,
    workloads: WorkloadsPayload,
    crew: CrewRunsPayload,
    workspaces: WorkspacesPayload,
    tickets_by_key: dict[str, Any],
) -> tuple[AgentProgress, list[str]]:
    """Build a single canonical role's ``AgentProgress`` snapshot and artifact warnings."""
    ok_count, pass_count, fail_count, other_count, success_rate = _summarize_role_runs(role_runs)
    latest_run = role_runs[0] if role_runs else None

    active_processes: list[ProcessWorkload] = [
        proc for proc in workloads.processes if proc.category in defn.workload_categories
    ]
    active_containers: list[ContainerWorkload] = (
        list(workloads.containers) if "podman" in defn.workload_categories else []
    )
    active_crews = _find_active_crews_for_role(crew, defn.role, tickets_by_key=tickets_by_key)
    primary_crew = active_crews[0] if active_crews else None

    artifacts: list[AgentArtifact] = []
    warnings: list[str] = []
    for project in workspaces.projects:
        related_files = (
            [p for p in project.agent_board_files if p.startswith("screenshots/")]
            if defn.include_screenshots
            else []
        )
        artifact = _read_board_artifact(
            Path(project.path), project.name, defn.artifact_filename, related_files
        )
        if artifact is not None:
            if artifact.error:
                warnings.append(artifact.error)
            artifacts.append(artifact)
    artifacts.sort(key=lambda item: (item.updated_at or "", item.project), reverse=True)

    snapshot = AgentProgress(
        role=defn.role,
        label=defn.label,
        description=defn.description,
        artifact_filename=defn.artifact_filename,
        latest_status=latest_run.status if latest_run is not None else None,
        is_running=bool(active_crews or active_processes or active_containers),
        active_ticket_key=primary_crew.ticket_key if primary_crew is not None else None,
        active_cycle=primary_crew.cycle if primary_crew is not None else None,
        active_stage=primary_crew.stage if primary_crew is not None else None,
        active_crews=active_crews,
        total_runs=len(role_runs),
        ok_count=ok_count,
        pass_count=pass_count,
        fail_count=fail_count,
        other_count=other_count,
        success_rate_percent=success_rate,
        latest_run=latest_run,
        runs=role_runs[:MAX_AGENT_RUNS],
        workload_categories=list(defn.workload_categories),
        active_processes=active_processes,
        active_containers=active_containers,
        artifacts=artifacts,
    )
    return snapshot, warnings


def collect_agents(
    settings: DashboardSettings,
    *,
    workspaces: WorkspacesPayload | None = None,
    telemetry: TelemetryPayload | None = None,
    workloads: WorkloadsPayload | None = None,
    crew: CrewRunsPayload | None = None,
    tickets: TicketsOverviewPayload | None = None,
) -> AgentsPayload:
    """Build structured per-agent progress snapshots for all canonical pipeline roles."""
    resolved_workspaces = workspaces if workspaces is not None else collect_workspaces(settings)
    resolved_telemetry = (
        telemetry if telemetry is not None else collect_telemetry(settings, limit=MAX_LIMIT)
    )
    resolved_workloads = workloads if workloads is not None else collect_workloads(settings)
    resolved_crew = crew if crew is not None else CrewManager(settings).list_runs()
    tickets_by_key = _build_tickets_by_key(tickets)

    runs_by_role: dict[str, list[TelemetryRun]] = {defn.role: [] for defn in _AGENT_DEFINITIONS}
    for run in resolved_telemetry.runs:
        normalized_role = run.role.strip().lower()
        if normalized_role in runs_by_role:
            runs_by_role[normalized_role].append(run)

    artifact_warnings: list[str] = []
    agents: list[AgentProgress] = []
    for defn in _AGENT_DEFINITIONS:
        snapshot, role_warnings = _build_agent_snapshot_entry(
            defn,
            runs_by_role[defn.role],
            workloads=resolved_workloads,
            crew=resolved_crew,
            workspaces=resolved_workspaces,
            tickets_by_key=tickets_by_key,
        )
        agents.append(snapshot)
        artifact_warnings.extend(role_warnings)

    source_statuses = [
        resolved_workspaces.status,
        resolved_telemetry.status,
        resolved_workloads.status,
    ]
    warnings = [
        err
        for err in (
            resolved_workspaces.error,
            resolved_telemetry.error,
            resolved_workloads.error,
            *artifact_warnings,
        )
        if err
    ]

    if all(status == "unavailable" for status in source_statuses):
        overall_status: CollectorStatus = "unavailable"
    elif any(status != "ok" for status in source_statuses) or artifact_warnings:
        overall_status = "degraded"
    else:
        overall_status = "ok"

    return AgentsPayload(
        status=overall_status,
        error="; ".join(warnings) if warnings else None,
        agents=agents,
    )
