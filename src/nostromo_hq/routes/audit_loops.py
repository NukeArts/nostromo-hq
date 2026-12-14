"""Dedicated FastAPI route for the cross-project Autonomous Audit Loops Meta-View."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from nostromo_hq.collectors.audit_loops import collect_audit_loops
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.audit_loops import AuditLoopsPayload


def register_audit_loops_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: Any,  # noqa: ARG001
) -> None:
    """Register the aggregated GET /api/audit-loops endpoint."""
    crew_manager = app.state.crew_manager
    security_audit_loop_manager = app.state.security_audit_loop_manager
    refactor_audit_loop_manager = app.state.refactor_audit_loop_manager

    @app.get("/api/audit-loops", response_model=AuditLoopsPayload)
    def get_audit_loops() -> AuditLoopsPayload:
        crew_snapshot = crew_manager.list_runs()
        return collect_audit_loops(
            settings,
            security_loop_manager=security_audit_loop_manager,
            refactor_loop_manager=refactor_audit_loop_manager,
            crew_runs=crew_snapshot.runs,
        )
