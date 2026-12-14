"""Compatibility coordinator delegating operations routes to focused domain modules."""

from __future__ import annotations

from fastapi import FastAPI

from nostromo_hq.config import DashboardSettings
from nostromo_hq.routes.autopilot import register_autopilot_routes
from nostromo_hq.routes.crew_and_timeline import register_crew_and_timeline_routes
from nostromo_hq.routes.facade import RouteFacade
from nostromo_hq.routes.tickets import register_tickets_routes
from nostromo_hq.routes.uber_agent import register_uber_agent_routes


def register_operations_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register tickets, crew/timeline, autopilot, and Uber Agent routes via focused registrars."""
    register_tickets_routes(app, settings=settings, facade=facade)
    register_crew_and_timeline_routes(app, settings=settings, facade=facade)
    register_autopilot_routes(app, settings=settings, facade=facade)
    register_uber_agent_routes(app)
