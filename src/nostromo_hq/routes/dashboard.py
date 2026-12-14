"""FastAPI routes for telemetry, workloads, containers, and the dashboard aggregator."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

from fastapi import FastAPI, Query

from nostromo_hq.collectors import CrewManager, MetricsHistoryStore
from nostromo_hq.collectors.telemetry import DEFAULT_LIMIT, MAX_LIMIT
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AutopilotStatus,
    ContainersSnapshot,
    CrewRunsPayload,
    DashboardPayload,
    MetricsPayload,
    TelemetryPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)
from nostromo_hq.routes.facade import RouteFacade


@dataclass(slots=True)
class _DashboardBatch:
    git_commit: str | None
    metrics: MetricsPayload
    workspaces: WorkspacesPayload
    telemetry: TelemetryPayload
    unfiltered_telemetry: TelemetryPayload
    workloads: WorkloadsPayload
    containers: ContainersSnapshot
    tickets: TicketsOverviewPayload
    autopilot: AutopilotStatus


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _attach_agent_resources(
    workloads: WorkloadsPayload,
    crew: CrewRunsPayload,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Populate per-agent CPU/memory resources onto workloads when available."""
    if workloads.processes_status != "ok" or workloads.agent_resources:
        return
    resources, host_total_mib = facade.collect_agent_resources(settings, crew.runs)
    workloads.agent_resources = resources
    workloads.host_memory_total_mib = host_total_mib


def _collect_dashboard_batch(
    settings: DashboardSettings,
    facade: RouteFacade,
    metrics_history: MetricsHistoryStore,
    *,
    project: str | None,
    role: str | None,
    status: str | None,
    crew: str | None,
    limit: int,
) -> _DashboardBatch:
    """Fetch independent dashboard sections concurrently via a bounded worker pool."""
    has_telemetry_filters = bool(project or role or status or crew)
    with ThreadPoolExecutor(max_workers=9) as executor:
        commit_future = executor.submit(facade.collect_app_commit, settings)
        metrics_future = executor.submit(facade.collect_metrics, settings)
        workspaces_future = executor.submit(facade.collect_workspaces, settings)
        telemetry_future = executor.submit(
            facade.collect_telemetry,
            settings,
            project=project,
            role=role,
            status=status,
            crew=crew,
            limit=limit,
        )
        unfiltered_future = (
            executor.submit(facade.collect_telemetry, settings, limit=MAX_LIMIT)
            if has_telemetry_filters
            else None
        )
        workloads_future = executor.submit(facade.collect_workloads, settings)
        containers_future = executor.submit(facade.collect_containers, settings)
        tickets_future = executor.submit(facade.collect_tickets_overview, settings)
        autopilot_future = executor.submit(facade.collect_autopilot_status, settings)

        git_commit = commit_future.result()
        metrics = metrics_future.result()
        if metrics.status == "ok":
            metrics_history.record(metrics)
        workspaces = workspaces_future.result()
        telemetry = telemetry_future.result()
        workloads = workloads_future.result()
        containers = containers_future.result()
        tickets = tickets_future.result()
        autopilot = autopilot_future.result()
        if unfiltered_future is not None:
            unfiltered_telemetry = unfiltered_future.result()
        elif telemetry.total_runs <= len(telemetry.runs):
            unfiltered_telemetry = telemetry
        else:
            unfiltered_telemetry = facade.collect_telemetry(settings, limit=MAX_LIMIT)

    return _DashboardBatch(
        git_commit=git_commit,
        metrics=metrics,
        workspaces=workspaces,
        telemetry=telemetry,
        unfiltered_telemetry=unfiltered_telemetry,
        workloads=workloads,
        containers=containers,
        tickets=tickets,
        autopilot=autopilot,
    )


def register_dashboard_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register telemetry, workloads, containers, and unified dashboard endpoints."""
    crew_manager: CrewManager = app.state.crew_manager
    metrics_history: MetricsHistoryStore = app.state.metrics_history

    def _list_crew_with_standalone() -> CrewRunsPayload:
        crew = crew_manager.list_runs()
        crew.standalone_runs = app.state.list_standalone_runs()
        return crew

    @app.get("/api/telemetry", response_model=TelemetryPayload)
    def get_telemetry(
        project: str | None = Query(default=None, description="Filter runs by project name"),
        role: str | None = Query(default=None, description="Filter runs by agent role"),
        status: str | None = Query(default=None, description="Filter runs by status"),
        crew: str | None = Query(default=None, description="Filter runs by crew slot"),
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> TelemetryPayload:
        return facade.collect_telemetry(
            settings,
            project=project,
            role=role,
            status=status,
            crew=crew,
            limit=limit,
        )

    @app.get("/api/workloads", response_model=WorkloadsPayload)
    def get_workloads() -> WorkloadsPayload:
        payload = facade.collect_workloads(settings)
        if payload.processes_status == "ok" and not payload.agent_resources:
            crew = _list_crew_with_standalone()
            _attach_agent_resources(payload, crew, settings, facade)
        return payload

    @app.get("/api/containers", response_model=ContainersSnapshot)
    def get_containers() -> ContainersSnapshot:
        return facade.collect_containers(settings)

    @app.get("/api/dashboard", response_model=DashboardPayload)
    def get_dashboard(
        project: str | None = Query(default=None, description="Filter telemetry by project"),
        role: str | None = Query(default=None, description="Filter telemetry by role"),
        status: str | None = Query(default=None, description="Filter telemetry by status"),
        crew: str | None = Query(default=None, description="Filter runs by crew slot"),
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> DashboardPayload:
        batch = _collect_dashboard_batch(
            settings,
            facade,
            metrics_history,
            project=project,
            role=role,
            status=status,
            crew=crew,
            limit=limit,
        )
        crew_snapshot = _list_crew_with_standalone()
        _attach_agent_resources(batch.workloads, crew_snapshot, settings, facade)
        agents = facade.collect_agents(
            settings,
            workspaces=batch.workspaces,
            telemetry=batch.unfiltered_telemetry,
            workloads=batch.workloads,
            crew=crew_snapshot,
            tickets=batch.tickets,
        )
        audit_loops = facade.collect_audit_loops(
            settings,
            security_loop_manager=app.state.security_audit_loop_manager,
            refactor_loop_manager=app.state.refactor_audit_loop_manager,
            crew_runs=crew_snapshot.runs,
        )
        return DashboardPayload(
            generated_at=_now_iso(),
            git_commit=batch.git_commit,
            metrics=batch.metrics,
            workspaces=batch.workspaces,
            telemetry=batch.telemetry,
            workloads=batch.workloads,
            agents=agents,
            tickets=batch.tickets,
            crew=crew_snapshot,
            autopilot=batch.autopilot,
            power_profile=facade.load_power_profile(settings),
            containers=batch.containers,
            audit_loops=audit_loops,
        )
