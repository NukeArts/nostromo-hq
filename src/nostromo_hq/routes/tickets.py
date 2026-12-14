"""Ticket queue, detail, dialogue, status, bump, overnight, and crew-start routes."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, status

from nostromo_hq.collectors import (
    TicketsServiceError,
    collect_ticket_estimates,
    fetch_ticket_detail,
    post_ticket_dialogue,
    update_ticket_status,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewStartRequest,
    TicketContextEntry,
    TicketDetailProxy,
    TicketDialogueMessageCreate,
    TicketEstimatesPayload,
    TicketsOverviewPayload,
    TicketStatusUpdate,
)
from nostromo_hq.routes.facade import RouteFacade


def register_tickets_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register ticket overview, estimates, detail, mutation, and crew launch routes."""
    crew_manager = app.state.crew_manager

    @app.get("/api/tickets", response_model=TicketsOverviewPayload)
    def get_tickets_overview() -> TicketsOverviewPayload:
        return facade.collect_tickets_overview(settings)

    @app.get("/api/tickets/estimates", response_model=TicketEstimatesPayload)
    def get_ticket_estimates() -> TicketEstimatesPayload:
        overview = facade.collect_tickets_overview(settings)
        return collect_ticket_estimates(settings, overview=overview)

    @app.get("/api/tickets/{ticket_id}", response_model=TicketDetailProxy)
    def get_ticket_detail(ticket_id: str) -> TicketDetailProxy:
        try:
            return fetch_ticket_detail(settings, ticket_id)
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
            return post_ticket_dialogue(settings, ticket_id, payload)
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
            return update_ticket_status(settings, ticket_id, payload)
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
