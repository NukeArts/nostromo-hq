"""Crew runs, activity timeline, agents overview, and local services routes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException, Query

from nostromo_hq.collectors import TimelineQueryError, collect_timeline
from nostromo_hq.collectors.services import (
    ServiceControlError,
    collect_local_services,
    control_local_service,
)
from nostromo_hq.collectors.telemetry import MAX_LIMIT
from nostromo_hq.collectors.timeline import (
    DEFAULT_TIMELINE_HOURS,
    MAX_TIMELINE_HOURS,
    MIN_TIMELINE_HOURS,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentsPayload,
    CrewRunsPayload,
    LocalServicesSnapshot,
    TimelinePayload,
)
from nostromo_hq.routes.facade import RouteFacade


def register_crew_and_timeline_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register crew, timeline, agents, and local services routes."""
    crew_manager = app.state.crew_manager
    list_standalone_runs = app.state.list_standalone_runs

    @app.get("/api/crew", response_model=CrewRunsPayload)
    def get_crew_runs() -> CrewRunsPayload:
        payload = crew_manager.list_runs()
        payload.standalone_runs = list_standalone_runs()
        return payload

    @app.get("/api/timeline", response_model=TimelinePayload)
    def get_timeline(
        hours: int = Query(
            default=DEFAULT_TIMELINE_HOURS,
            ge=MIN_TIMELINE_HOURS,
            le=MAX_TIMELINE_HOURS,
            description="Sliding lookback window in hours (1-168)",
        ),
        start: str | None = Query(
            default=None,
            description="Optional ISO-8601 window start timestamp",
        ),
        end: str | None = Query(
            default=None,
            description="Optional ISO-8601 window end timestamp",
        ),
    ) -> TimelinePayload:
        try:
            return collect_timeline(
                settings,
                hours=hours,
                start=start,
                end=end,
                standalone_runs=list_standalone_runs(),
            )
        except TimelineQueryError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/agents", response_model=AgentsPayload)
    def get_agents() -> AgentsPayload:
        with ThreadPoolExecutor(max_workers=4) as executor:
            workspaces_future = executor.submit(facade.collect_workspaces, settings)
            telemetry_future = executor.submit(
                facade.collect_telemetry,
                settings,
                limit=MAX_LIMIT,
            )
            workloads_future = executor.submit(facade.collect_workloads, settings)
            tickets_future = executor.submit(facade.collect_tickets_overview, settings)

            workspaces = workspaces_future.result()
            telemetry = telemetry_future.result()
            workloads = workloads_future.result()
            tickets = tickets_future.result()

        crew = crew_manager.list_runs()
        crew.standalone_runs = list_standalone_runs()
        return facade.collect_agents(
            settings,
            workspaces=workspaces,
            telemetry=telemetry,
            workloads=workloads,
            crew=crew,
            tickets=tickets,
        )

    @app.get("/api/services", response_model=LocalServicesSnapshot)
    def get_local_services() -> LocalServicesSnapshot:
        return collect_local_services(settings)

    @app.post("/api/services/{service_name}/{action}")
    def control_service(service_name: str, action: str) -> dict[str, object]:
        try:
            return control_local_service(settings, service_name, action)
        except ServiceControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
