"""FastAPI application and read-only routes for nostromo-hq."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from nostromo_hq.collectors import (
    AutopilotControlError,
    CrewManager,
    ProjectOverviewError,
    TicketsServiceError,
    collect_agents,
    collect_app_commit,
    collect_autopilot_status,
    collect_containers,
    collect_metrics,
    collect_project_overview,
    collect_telemetry,
    collect_tickets_overview,
    collect_workloads,
    collect_workspaces,
    fetch_ticket_detail,
    post_ticket_dialogue,
    resolve_project_download,
    set_autopilot_enabled,
    trigger_autopilot_sweep,
    update_ticket_status,
)
from nostromo_hq.collectors.telemetry import DEFAULT_LIMIT, MAX_LIMIT
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentsPayload,
    AutopilotStatus,
    AutopilotToggleRequest,
    ContainersSnapshot,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStartRequest,
    DashboardPayload,
    HealthResponse,
    MetricsPayload,
    ProjectOverview,
    TelemetryPayload,
    TicketContextEntry,
    TicketDetailProxy,
    TicketDialogueMessageCreate,
    TicketsOverviewPayload,
    TicketStatusUpdate,
    WorkloadsPayload,
    WorkspacesPayload,
)

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _now_iso() -> str:
    """Return current local timezone-aware ISO-8601 timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def create_app(settings: DashboardSettings | None = None) -> FastAPI:
    """Create and configure the read-only nostromo-hq FastAPI application."""
    resolved_settings = settings or DashboardSettings.from_env()

    app = FastAPI(
        title="nostromo-hq",
        description="Read-only local operational dashboard for the nostromo host",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = resolved_settings
    crew_manager = CrewManager(resolved_settings)
    app.state.crew_manager = crew_manager

    @app.middleware("http")
    async def _no_stale_static_cache(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    else:
        logger.warning("Static asset directory not found: %s", STATIC_DIR)

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    @app.get("/favicon.ico", include_in_schema=False)
    def serve_favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/health", response_model=HealthResponse)
    def get_health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="nostromo-hq",
            timestamp=_now_iso(),
            git_commit=collect_app_commit(resolved_settings),
        )

    @app.get("/api/metrics", response_model=MetricsPayload)
    def get_metrics() -> MetricsPayload:
        return collect_metrics(resolved_settings)

    @app.get("/api/workspaces", response_model=WorkspacesPayload)
    def get_workspaces() -> WorkspacesPayload:
        return collect_workspaces(resolved_settings)

    @app.get("/api/projects/{project_name}", response_model=ProjectOverview)
    def get_project_overview(project_name: str) -> ProjectOverview:
        try:
            return collect_project_overview(
                resolved_settings,
                project_name,
                tickets_loader=lambda: collect_tickets_overview(resolved_settings),
                crew_loader=crew_manager.list_runs,
            )
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/download/{artifact_id:path}")
    def download_project_artifact(project_name: str, artifact_id: str) -> Response:
        try:
            resolved = resolve_project_download(resolved_settings, project_name, artifact_id)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        headers = {
            "Content-Disposition": f'attachment; filename="{resolved.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        if resolved.content is not None:
            return Response(
                content=resolved.content,
                media_type=resolved.media_type,
                headers=headers,
            )
        if resolved.file_path is not None:
            return FileResponse(
                path=resolved.file_path,
                media_type=resolved.media_type,
                headers=headers,
            )
        raise HTTPException(status_code=404, detail="Requested download artifact not found.")

    @app.get("/api/telemetry", response_model=TelemetryPayload)
    def get_telemetry(
        project: str | None = Query(default=None, description="Filter runs by project name"),
        role: str | None = Query(default=None, description="Filter runs by agent role"),
        status: str | None = Query(default=None, description="Filter runs by status"),
        crew: str | None = Query(default=None, description="Filter runs by crew slot"),
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> TelemetryPayload:
        return collect_telemetry(
            resolved_settings,
            project=project,
            role=role,
            status=status,
            crew=crew,
            limit=limit,
        )

    @app.get("/api/workloads", response_model=WorkloadsPayload)
    def get_workloads() -> WorkloadsPayload:
        return collect_workloads(resolved_settings)

    @app.get("/api/containers", response_model=ContainersSnapshot)
    def get_containers() -> ContainersSnapshot:
        return collect_containers(resolved_settings)

    @app.get("/api/tickets", response_model=TicketsOverviewPayload)
    def get_tickets_overview() -> TicketsOverviewPayload:
        return collect_tickets_overview(resolved_settings)

    @app.get("/api/tickets/{ticket_id}", response_model=TicketDetailProxy)
    def get_ticket_detail(ticket_id: str) -> TicketDetailProxy:
        try:
            return fetch_ticket_detail(resolved_settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/dialogue",
        response_model=TicketContextEntry,
        status_code=status.HTTP_201_CREATED,
    )
    def create_ticket_dialogue(
        ticket_id: str,
        payload: TicketDialogueMessageCreate,
    ) -> TicketContextEntry:
        try:
            return post_ticket_dialogue(resolved_settings, ticket_id, payload)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.patch(
        "/api/tickets/{ticket_id}/status",
        response_model=TicketDetailProxy,
    )
    def patch_ticket_status(
        ticket_id: str,
        payload: TicketStatusUpdate,
    ) -> TicketDetailProxy:
        try:
            return update_ticket_status(resolved_settings, ticket_id, payload)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/crew", response_model=CrewRunsPayload)
    def get_crew_runs() -> CrewRunsPayload:
        return crew_manager.list_runs()

    @app.get("/api/autopilot", response_model=AutopilotStatus)
    def get_autopilot() -> AutopilotStatus:
        return collect_autopilot_status(resolved_settings)

    @app.post("/api/autopilot", response_model=AutopilotStatus)
    def update_autopilot(payload: AutopilotToggleRequest) -> AutopilotStatus:
        try:
            return set_autopilot_enabled(resolved_settings, payload.enabled)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/autopilot/trigger",
        response_model=AutopilotStatus,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def trigger_autopilot() -> AutopilotStatus:
        try:
            return trigger_autopilot_sweep(resolved_settings)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/start-crew",
        response_model=CrewRunInfo,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def start_ticket_crew(
        ticket_id: str,
        payload: CrewStartRequest | None = None,
    ) -> CrewRunInfo:
        try:
            return crew_manager.start_for_ticket(ticket_id, payload or CrewStartRequest())
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/agents", response_model=AgentsPayload)
    def get_agents() -> AgentsPayload:
        with ThreadPoolExecutor(max_workers=4) as executor:
            workspaces_future = executor.submit(collect_workspaces, resolved_settings)
            telemetry_future = executor.submit(
                collect_telemetry,
                resolved_settings,
                limit=MAX_LIMIT,
            )
            workloads_future = executor.submit(collect_workloads, resolved_settings)
            tickets_future = executor.submit(collect_tickets_overview, resolved_settings)

            workspaces = workspaces_future.result()
            telemetry = telemetry_future.result()
            workloads = workloads_future.result()
            tickets = tickets_future.result()

        crew = crew_manager.list_runs()
        return collect_agents(
            resolved_settings,
            workspaces=workspaces,
            telemetry=telemetry,
            workloads=workloads,
            crew=crew,
            tickets=tickets,
        )

    @app.get("/api/dashboard", response_model=DashboardPayload)
    def get_dashboard(
        project: str | None = Query(default=None, description="Filter telemetry by project"),
        role: str | None = Query(default=None, description="Filter telemetry by role"),
        status: str | None = Query(default=None, description="Filter telemetry by status"),
        crew: str | None = Query(default=None, description="Filter runs by crew slot"),
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> DashboardPayload:
        has_telemetry_filters = bool(project or role or status or crew)
        with ThreadPoolExecutor(max_workers=9) as executor:
            commit_future = executor.submit(collect_app_commit, resolved_settings)
            metrics_future = executor.submit(collect_metrics, resolved_settings)
            workspaces_future = executor.submit(collect_workspaces, resolved_settings)
            telemetry_future = executor.submit(
                collect_telemetry,
                resolved_settings,
                project=project,
                role=role,
                status=status,
                crew=crew,
                limit=limit,
            )
            unfiltered_telemetry_future = (
                executor.submit(collect_telemetry, resolved_settings, limit=MAX_LIMIT)
                if has_telemetry_filters
                else None
            )
            workloads_future = executor.submit(collect_workloads, resolved_settings)
            containers_future = executor.submit(collect_containers, resolved_settings)
            tickets_future = executor.submit(collect_tickets_overview, resolved_settings)
            autopilot_future = executor.submit(collect_autopilot_status, resolved_settings)

            git_commit = commit_future.result()
            metrics = metrics_future.result()
            workspaces = workspaces_future.result()
            telemetry = telemetry_future.result()
            workloads = workloads_future.result()
            containers = containers_future.result()
            tickets = tickets_future.result()
            autopilot = autopilot_future.result()
            unfiltered_telemetry = (
                unfiltered_telemetry_future.result()
                if unfiltered_telemetry_future is not None
                else (
                    telemetry
                    if telemetry.total_runs <= len(telemetry.runs)
                    else collect_telemetry(resolved_settings, limit=MAX_LIMIT)
                )
            )

        crew = crew_manager.list_runs()
        agents = collect_agents(
            resolved_settings,
            workspaces=workspaces,
            telemetry=unfiltered_telemetry,
            workloads=workloads,
            crew=crew,
            tickets=tickets,
        )

        return DashboardPayload(
            generated_at=_now_iso(),
            git_commit=git_commit,
            metrics=metrics,
            workspaces=workspaces,
            telemetry=telemetry,
            workloads=workloads,
            agents=agents,
            tickets=tickets,
            crew=crew,
            autopilot=autopilot,
            containers=containers,
        )

    return app
