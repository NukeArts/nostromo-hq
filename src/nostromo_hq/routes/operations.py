"""Tickets, crew, timeline, autopilot, Uber Agent, and agents routes for nostromo-hq."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from nostromo_hq.collectors import (
    AutopilotControlError,
    IdeMirrorError,
    OvernightPoolError,
    TicketsServiceError,
    TimelineQueryError,
    UberAgentError,
)
from nostromo_hq.collectors.ide_bridge import send_ide_bridge_message
from nostromo_hq.collectors.ide_mirror import (
    DEFAULT_IDE_LIMIT,
    MAX_IDE_LIMIT,
    MIN_IDE_LIMIT,
)
from nostromo_hq.collectors.telemetry import MAX_LIMIT
from nostromo_hq.collectors.timeline import (
    DEFAULT_TIMELINE_HOURS,
    MAX_TIMELINE_HOURS,
    MIN_TIMELINE_HOURS,
)
from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentsPayload,
    AutopilotStatus,
    AutopilotToggleRequest,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStartRequest,
    IdeBridgeSendRequest,
    IdeBridgeSendResponse,
    IdeHandoffRequest,
    IdeLiveSessionPayload,
    LocalServicesSnapshot,
    OvernightPoolState,
    OvernightPoolUpdate,
    TicketContextEntry,
    TicketDetailProxy,
    TicketDialogueMessageCreate,
    TicketEstimatesPayload,
    TicketsOverviewPayload,
    TicketStatusUpdate,
    TimelinePayload,
    UberAgentAttachment,
    UberAgentMessageRequest,
    UberAgentState,
    UberToIdeHandoffPayload,
    UberToIdeSyncAckRequest,
)


def register_operations_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: Any,
) -> None:
    """Register tickets, crew, timeline, autopilot, Uber Agent, agents, and services routes."""
    crew_manager = app.state.crew_manager
    uber_agent_manager = app.state.uber_agent_manager
    list_standalone_runs = app.state.list_standalone_runs

    @app.get("/api/tickets", response_model=TicketsOverviewPayload)
    def get_tickets_overview() -> TicketsOverviewPayload:
        return facade.collect_tickets_overview(settings)

    @app.get("/api/tickets/estimates", response_model=TicketEstimatesPayload)
    def get_ticket_estimates() -> TicketEstimatesPayload:
        overview = facade.collect_tickets_overview(settings)
        return facade.collect_ticket_estimates(settings, overview=overview)

    @app.get("/api/tickets/{ticket_id}", response_model=TicketDetailProxy)
    def get_ticket_detail(ticket_id: str) -> TicketDetailProxy:
        try:
            return facade.fetch_ticket_detail(settings, ticket_id)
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
            return facade.post_ticket_dialogue(settings, ticket_id, payload)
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
            return facade.update_ticket_status(settings, ticket_id, payload)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/bump",
        response_model=TicketDetailProxy,
    )
    def post_ticket_bump(ticket_id: str) -> TicketDetailProxy:
        try:
            return facade.bump_ticket(settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/unbump",
        response_model=TicketDetailProxy,
    )
    def post_ticket_unbump(ticket_id: str) -> TicketDetailProxy:
        try:
            return facade.unbump_ticket(settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/overnight",
        response_model=TicketDetailProxy,
    )
    def post_ticket_overnight(ticket_id: str) -> TicketDetailProxy:
        try:
            return facade.set_ticket_overnight(settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.delete(
        "/api/tickets/{ticket_id}/overnight",
        response_model=TicketDetailProxy,
    )
    @app.post(
        "/api/tickets/{ticket_id}/overnight/remove",
        response_model=TicketDetailProxy,
    )
    def remove_ticket_from_overnight(ticket_id: str) -> TicketDetailProxy:
        try:
            return facade.remove_ticket_overnight(settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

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
            return facade.collect_timeline(
                settings,
                hours=hours,
                start=start,
                end=end,
                standalone_runs=list_standalone_runs(),
            )
        except TimelineQueryError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/autopilot", response_model=AutopilotStatus)
    def get_autopilot() -> AutopilotStatus:
        return facade.collect_autopilot_status(settings)

    @app.post("/api/autopilot", response_model=AutopilotStatus)
    def update_autopilot(payload: AutopilotToggleRequest) -> AutopilotStatus:
        try:
            return facade.set_autopilot_enabled(settings, payload.enabled)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/autopilot/trigger",
        response_model=AutopilotStatus,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def trigger_autopilot() -> AutopilotStatus:
        try:
            return facade.trigger_autopilot_sweep(settings)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    def _count_queued_overnight() -> int:
        overview = facade.collect_tickets_overview(settings)
        if overview.status != "ok":
            return 0
        return sum(
            1
            for item in overview.tickets
            if item.overnight and str(item.status or "").lower() == "open"
        )

    @app.get("/api/autopilot/overnight", response_model=OvernightPoolState)
    def get_overnight_pool() -> OvernightPoolState:
        return facade.load_overnight_pool_state(
            settings,
            queued_count=_count_queued_overnight(),
        )

    @app.post("/api/autopilot/overnight", response_model=OvernightPoolState)
    def post_overnight_pool(payload: OvernightPoolUpdate) -> OvernightPoolState:
        try:
            return facade.update_overnight_pool_state(
                settings,
                payload,
                queued_count=_count_queued_overnight(),
            )
        except OvernightPoolError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

    @app.post("/api/autopilot/overnight/activity", response_model=OvernightPoolState)
    def post_overnight_activity() -> OvernightPoolState:
        return facade.record_overnight_user_activity(
            settings,
            queued_count=_count_queued_overnight(),
        )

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

    @app.get("/api/uber-agent/state", response_model=UberAgentState)
    def get_uber_agent_state() -> UberAgentState:
        return uber_agent_manager.get_state()

    @app.post(
        "/api/uber-agent/message",
        response_model=UberAgentState,
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def post_uber_agent_message(payload: UberAgentMessageRequest) -> UberAgentState:
        try:
            return await uber_agent_manager.start_turn(payload)
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/uber-agent/upload",
        response_model=UberAgentAttachment,
        status_code=status.HTTP_201_CREATED,
    )
    async def upload_uber_agent_image(request: Request) -> UberAgentAttachment:
        content_type = request.headers.get("content-type", "")
        is_multipart = content_type.lower().startswith("multipart/form-data")
        max_raw_bytes = MAX_UPLOAD_BYTES + (256 * 1024 if is_multipart else 0)

        content_length_raw = request.headers.get("content-length")
        if content_length_raw:
            try:
                if int(content_length_raw) > max_raw_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Uploaded image exceeds maximum size of "
                            f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MiB."
                        ),
                    )
            except ValueError:
                pass

        chunks = bytearray()
        async for chunk in request.stream():
            if not chunk:
                continue
            chunks.extend(chunk)
            if len(chunks) > max_raw_bytes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Uploaded image exceeds maximum size of "
                        f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MiB."
                    ),
                )

        filename_header = request.headers.get("x-upload-filename")
        try:
            img_bytes, original_name = facade.parse_upload_request_bytes(
                bytes(chunks),
                content_type=content_type,
                filename_header=filename_header,
            )
            return uber_agent_manager.save_upload(img_bytes, original_name=original_name)
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/uber-agent/uploads/{filename:path}")
    def get_uber_agent_upload(filename: str) -> FileResponse:
        try:
            file_path, media_type = uber_agent_manager.resolve_upload(filename)
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return FileResponse(
            path=file_path,
            media_type=media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/uber-agent/stop", response_model=UberAgentState)
    async def stop_uber_agent_turn() -> UberAgentState:
        return await uber_agent_manager.stop_turn()

    @app.post("/api/uber-agent/reset", response_model=UberAgentState)
    def reset_uber_agent_chat() -> UberAgentState:
        try:
            return uber_agent_manager.reset()
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/uber-agent/ide-live", response_model=IdeLiveSessionPayload)
    def get_uber_agent_ide_live(
        conversation_id: str | None = Query(default=None),
        limit: int = Query(default=DEFAULT_IDE_LIMIT, ge=MIN_IDE_LIMIT, le=MAX_IDE_LIMIT),
    ) -> IdeLiveSessionPayload:
        resolved_conv_id = None if conversation_id == "" else conversation_id
        try:
            return facade.collect_ide_live_session(
                settings,
                conversation_id=resolved_conv_id,
                limit=limit,
            )
        except IdeMirrorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/uber-agent/ide-live/send",
        response_model=IdeBridgeSendResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def post_uber_agent_ide_live_send(
        payload: IdeBridgeSendRequest,
    ) -> IdeBridgeSendResponse:
        try:
            return send_ide_bridge_message(
                settings,
                conversation_id=payload.conversation_id,
                message=payload.message,
            )
        except IdeMirrorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/uber-agent/handoff-from-ide", response_model=UberAgentState)
    def post_uber_agent_handoff_from_ide(
        payload: IdeHandoffRequest | None = None,
    ) -> UberAgentState:
        try:
            return uber_agent_manager.handoff_from_ide(
                conversation_id=payload.conversation_id if payload else None,
            )
        except (UberAgentError, IdeMirrorError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/uber-agent/handoff-to-ide", response_model=UberToIdeHandoffPayload)
    def get_uber_agent_handoff_to_ide(
        full: bool = Query(default=False, description="Include full recent tail instead of delta"),
    ) -> UberToIdeHandoffPayload:
        return uber_agent_manager.build_handoff_to_ide(full=full)

    @app.post("/api/uber-agent/handoff-to-ide/ack", response_model=UberAgentState)
    def post_uber_agent_handoff_to_ide_ack(
        payload: UberToIdeSyncAckRequest,
    ) -> UberAgentState:
        try:
            return uber_agent_manager.ack_ide_sync(
                last_message_id=payload.last_message_id,
                ide_conversation_id=payload.ide_conversation_id,
            )
        except (UberAgentError, IdeMirrorError) as exc:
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
        return facade.collect_local_services(settings)
