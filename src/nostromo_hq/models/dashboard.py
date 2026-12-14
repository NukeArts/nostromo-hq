"""Top-level DashboardPayload aggregate response model."""

from __future__ import annotations

from pydantic import BaseModel, Field

from nostromo_hq.models.agents import (
    AgentsPayload,
    AutopilotStatus,
    ContainersSnapshot,
    CrewRunsPayload,
    LocalServicesSnapshot,
    TelemetryPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from nostromo_hq.models.audit_loops import AuditLoopsPayload
from nostromo_hq.models.metrics import MetricsPayload, PowerProfileState
from nostromo_hq.models.projects import WorkspacesPayload


class DashboardPayload(BaseModel):
    """Unified dashboard snapshot returned by GET /api/dashboard."""

    generated_at: str
    git_commit: str | None = None
    metrics: MetricsPayload
    workspaces: WorkspacesPayload
    telemetry: TelemetryPayload
    workloads: WorkloadsPayload
    agents: AgentsPayload
    tickets: TicketsOverviewPayload
    crew: CrewRunsPayload
    autopilot: AutopilotStatus
    power_profile: PowerProfileState = Field(default_factory=PowerProfileState)
    containers: ContainersSnapshot = Field(
        default_factory=lambda: ContainersSnapshot(available=True)
    )
    services: LocalServicesSnapshot | None = None
    audit_loops: AuditLoopsPayload = Field(default_factory=AuditLoopsPayload)
