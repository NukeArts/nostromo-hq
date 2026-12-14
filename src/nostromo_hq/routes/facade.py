"""Typed RouteFacade protocol and app-module adapter for FastAPI route registrars."""

from __future__ import annotations

from types import ModuleType
from typing import Protocol

from nostromo_hq.collectors.telemetry import DEFAULT_LIMIT
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentsPayload,
    AutopilotStatus,
    CrewRunsPayload,
    TelemetryPayload,
    TicketDetailProxy,
    TicketsOverviewPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)


class RouteFacade(Protocol):
    """Typed collector facade injected into route registrars for testability."""

    def collect_workspaces(self, settings: DashboardSettings) -> WorkspacesPayload: ...

    def collect_tickets_overview(
        self,
        settings: DashboardSettings,
    ) -> TicketsOverviewPayload: ...

    def collect_telemetry(
        self,
        settings: DashboardSettings,
        *,
        project: str | None = None,
        role: str | None = None,
        status: str | None = None,
        crew: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> TelemetryPayload: ...

    def collect_workloads(self, settings: DashboardSettings) -> WorkloadsPayload: ...

    def collect_agents(
        self,
        settings: DashboardSettings,
        *,
        workspaces: WorkspacesPayload,
        telemetry: TelemetryPayload,
        workloads: WorkloadsPayload,
        crew: CrewRunsPayload,
        tickets: TicketsOverviewPayload,
    ) -> AgentsPayload: ...

    def collect_autopilot_status(self, settings: DashboardSettings) -> AutopilotStatus: ...

    def bump_ticket(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy: ...

    def unbump_ticket(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy: ...

    def set_ticket_overnight(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy: ...

    def remove_ticket_overnight(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy: ...


class AppModuleFacade:
    """Typed RouteFacade delegating to nostromo_hq.app module attributes.

    Preserves monkeypatch compatibility for tests that patch collector symbols on
    ``nostromo_hq.app`` while giving route modules a strictly typed interface.
    """

    def __init__(self, app_module: ModuleType) -> None:
        self._app = app_module

    def collect_workspaces(self, settings: DashboardSettings) -> WorkspacesPayload:
        return self._app.collect_workspaces(settings)

    def collect_tickets_overview(
        self,
        settings: DashboardSettings,
    ) -> TicketsOverviewPayload:
        return self._app.collect_tickets_overview(settings)

    def collect_telemetry(
        self,
        settings: DashboardSettings,
        *,
        project: str | None = None,
        role: str | None = None,
        status: str | None = None,
        crew: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> TelemetryPayload:
        return self._app.collect_telemetry(
            settings,
            project=project,
            role=role,
            status=status,
            crew=crew,
            limit=limit,
        )

    def collect_workloads(self, settings: DashboardSettings) -> WorkloadsPayload:
        return self._app.collect_workloads(settings)

    def collect_agents(
        self,
        settings: DashboardSettings,
        *,
        workspaces: WorkspacesPayload,
        telemetry: TelemetryPayload,
        workloads: WorkloadsPayload,
        crew: CrewRunsPayload,
        tickets: TicketsOverviewPayload,
    ) -> AgentsPayload:
        return self._app.collect_agents(
            settings,
            workspaces=workspaces,
            telemetry=telemetry,
            workloads=workloads,
            crew=crew,
            tickets=tickets,
        )

    def collect_autopilot_status(self, settings: DashboardSettings) -> AutopilotStatus:
        return self._app.collect_autopilot_status(settings)

    def bump_ticket(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy:
        return self._app.bump_ticket(settings, ticket_id)

    def unbump_ticket(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy:
        return self._app.unbump_ticket(settings, ticket_id)

    def set_ticket_overnight(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy:
        return self._app.set_ticket_overnight(settings, ticket_id)

    def remove_ticket_overnight(
        self,
        settings: DashboardSettings,
        ticket_id: str,
    ) -> TicketDetailProxy:
        return self._app.remove_ticket_overnight(settings, ticket_id)
