"""Autopilot control and overnight pool scheduling routes."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, status

from nostromo_hq.collectors import (
    AutopilotControlError,
    OvernightPoolError,
    load_overnight_pool_state,
    record_overnight_user_activity,
    set_autopilot_enabled,
    trigger_autopilot_sweep,
    update_overnight_pool_state,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AutopilotStatus,
    AutopilotToggleRequest,
    OvernightPoolState,
    OvernightPoolUpdate,
)
from nostromo_hq.routes.facade import RouteFacade


def _count_queued_overnight(settings: DashboardSettings, facade: RouteFacade) -> int:
    """Count open tickets currently marked for the overnight pool."""
    overview = facade.collect_tickets_overview(settings)
    if overview.status != "ok":
        return 0
    return sum(
        1
        for item in overview.tickets
        if item.overnight and str(item.status or "").lower() == "open"
    )


def register_autopilot_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register autopilot toggle/trigger and overnight pool state routes."""

    @app.get("/api/autopilot", response_model=AutopilotStatus)
    def get_autopilot() -> AutopilotStatus:
        return facade.collect_autopilot_status(settings)

    @app.post("/api/autopilot", response_model=AutopilotStatus)
    def update_autopilot(payload: AutopilotToggleRequest) -> AutopilotStatus:
        try:
            return set_autopilot_enabled(settings, payload.enabled)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/autopilot/trigger",
        response_model=AutopilotStatus,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def trigger_autopilot() -> AutopilotStatus:
        try:
            return trigger_autopilot_sweep(settings)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/autopilot/overnight", response_model=OvernightPoolState)
    def get_overnight_pool() -> OvernightPoolState:
        return load_overnight_pool_state(
            settings,
            queued_count=_count_queued_overnight(settings, facade),
        )

    @app.post("/api/autopilot/overnight", response_model=OvernightPoolState)
    def post_overnight_pool(payload: OvernightPoolUpdate) -> OvernightPoolState:
        try:
            return update_overnight_pool_state(
                settings,
                payload,
                queued_count=_count_queued_overnight(settings, facade),
            )
        except OvernightPoolError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

    @app.post("/api/autopilot/overnight/activity", response_model=OvernightPoolState)
    def post_overnight_activity() -> OvernightPoolState:
        return record_overnight_user_activity(
            settings,
            queued_count=_count_queued_overnight(settings, facade),
        )
