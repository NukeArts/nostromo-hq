"""Uber Agent chat, image upload, and IDE handoff routes."""

from __future__ import annotations

from fastapi import FastAPI, Query, Request, status
from fastapi.responses import FileResponse

from nostromo_hq.collectors import parse_upload_request_bytes
from nostromo_hq.models import (
    UberAgentAttachment,
    UberAgentMessageRequest,
    UberAgentState,
    UberIdeAutoSyncToggleRequest,
    UberIdeSyncNotifyRequest,
    UberIdeSyncSelectRequest,
    UberSessionsPayload,
    UberSessionSwitchRequest,
    UberToIdeHandoffPayload,
    UberToIdeSyncAckRequest,
)
from nostromo_hq.routes.http_utils import MAX_LARGE_JSON_BODY_BYTES, read_bounded_upload_bytes


def register_uber_agent_routes(app: FastAPI) -> None:
    """Register Uber Agent state, messaging, upload, reset, and IDE handoff routes."""
    uber_agent_manager = app.state.uber_agent_manager

    @app.get("/api/uber-agent/state", response_model=UberAgentState)
    def get_uber_agent_state() -> UberAgentState:
        return uber_agent_manager.get_state()

    @app.post(
        "/api/uber-agent/message",
        response_model=UberAgentState,
        status_code=status.HTTP_202_ACCEPTED,
        max_body_size=MAX_LARGE_JSON_BODY_BYTES,
    )
    async def post_uber_agent_message(payload: UberAgentMessageRequest) -> UberAgentState:
        return await uber_agent_manager.start_turn(payload)

    @app.post(
        "/api/uber-agent/upload",
        response_model=UberAgentAttachment,
        status_code=status.HTTP_201_CREATED,
        max_body_size=None,
    )
    async def upload_uber_agent_image(request: Request) -> UberAgentAttachment:
        raw_bytes, content_type, filename_header = await read_bounded_upload_bytes(request)
        img_bytes, original_name = parse_upload_request_bytes(
            raw_bytes,
            content_type=content_type,
            filename_header=filename_header,
        )
        return uber_agent_manager.save_upload(img_bytes, original_name=original_name)

    @app.get("/api/uber-agent/uploads/{filename:path}")
    def get_uber_agent_upload(filename: str) -> FileResponse:
        file_path, media_type = uber_agent_manager.resolve_upload(filename)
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
    async def reset_uber_agent_chat(
        force: bool = Query(
            default=False,
            description="Stop any active turn before resetting the chat",
        ),
    ) -> UberAgentState:
        if force:
            return await uber_agent_manager.force_reset()
        return uber_agent_manager.reset()

    @app.get("/api/uber-agent/handoff-to-ide", response_model=UberToIdeHandoffPayload)
    def get_uber_agent_handoff_to_ide(
        full: bool = Query(default=False, description="Include full recent tail instead of delta"),
    ) -> UberToIdeHandoffPayload:
        return uber_agent_manager.build_handoff_to_ide(full=full)

    @app.post("/api/uber-agent/handoff-to-ide/ack", response_model=UberAgentState)
    def post_uber_agent_handoff_to_ide_ack(
        payload: UberToIdeSyncAckRequest,
    ) -> UberAgentState:
        return uber_agent_manager.ack_ide_sync(
            last_message_id=payload.last_message_id,
            ide_conversation_id=payload.ide_conversation_id,
        )

    @app.post("/api/uber-agent/ide-sync/notify", response_model=UberAgentState)
    def post_uber_agent_ide_sync_notify(
        payload: UberIdeSyncNotifyRequest,
    ) -> UberAgentState:
        return uber_agent_manager.notify_ide_sync(
            conversation_id=payload.conversation_id,
            event=payload.event,
        )

    @app.post("/api/uber-agent/ide-sync/toggle", response_model=UberAgentState)
    def post_uber_agent_ide_sync_toggle(
        payload: UberIdeAutoSyncToggleRequest,
    ) -> UberAgentState:
        return uber_agent_manager.set_ide_auto_sync(payload.enabled)

    @app.get("/api/uber-agent/sessions", response_model=UberSessionsPayload)
    def get_uber_agent_sessions() -> UberSessionsPayload:
        return uber_agent_manager.list_sessions()

    @app.post(
        "/api/uber-agent/sessions/{session_id}/switch",
        response_model=UberAgentState,
    )
    async def post_uber_agent_session_switch(
        session_id: str,
        payload: UberSessionSwitchRequest | None = None,
    ) -> UberAgentState:
        stop_running = payload.stop_running if payload is not None else False
        return await uber_agent_manager.switch_session(
            session_id,
            stop_running=stop_running,
        )

    @app.delete(
        "/api/uber-agent/sessions/{session_id}",
        response_model=UberAgentState,
    )
    def delete_uber_agent_session(session_id: str) -> UberAgentState:
        return uber_agent_manager.delete_session(session_id)

    @app.post("/api/uber-agent/ide-sync/select", response_model=UberAgentState)
    def post_uber_agent_ide_sync_select(
        payload: UberIdeSyncSelectRequest,
    ) -> UberAgentState:
        return uber_agent_manager.select_ide_session(payload.conversation_id)
