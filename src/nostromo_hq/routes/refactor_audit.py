"""Dedicated FastAPI routes for standalone Refactor Audit and Refactor Until Clean loops."""

from __future__ import annotations

from fastapi import FastAPI

from nostromo_hq.collectors.refactor_audit import RefactorAuditError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.routes._audit_routes import AuditRouteSpec, register_audit_route_set
from nostromo_hq.routes.facade import RouteFacade

_REFACTOR_AUDIT_ROUTE_SPEC = AuditRouteSpec(
    slug="refactor-audit",
    loop_start_suffix="/loop/start",
    manager_state_attr="refactor_audit_manager",
    loop_manager_state_attr="refactor_audit_loop_manager",
    error_cls=RefactorAuditError,
    audit_label="Refactor audit",
    loop_label="Refactor loop",
    loop_conflict_label="refactor loop",
)


def register_refactor_audit_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register the 7 Refactor Audit and Refactor Until Clean loop endpoints."""
    register_audit_route_set(
        app,
        settings=settings,
        facade=facade,
        spec=_REFACTOR_AUDIT_ROUTE_SPEC,
    )
