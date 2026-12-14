"""Dedicated FastAPI routes for standalone Security Audit and Security Harden loops."""

from __future__ import annotations

from fastapi import FastAPI

from nostromo_hq.collectors.security_audit import SecurityAuditError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.routes._audit_routes import AuditRouteSpec, register_audit_route_set
from nostromo_hq.routes.facade import RouteFacade

_SECURITY_AUDIT_ROUTE_SPEC = AuditRouteSpec(
    slug="security-audit",
    loop_start_suffix="/loop",
    manager_state_attr="security_audit_manager",
    loop_manager_state_attr="security_audit_loop_manager",
    error_cls=SecurityAuditError,
    audit_label="Security audit",
    loop_label="Security harden loop",
    loop_conflict_label="security harden loop",
    supports_cross_check=True,
)


def register_security_audit_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register the 7 Security Audit and Security Harden Loop endpoints."""
    register_audit_route_set(
        app,
        settings=settings,
        facade=facade,
        spec=_SECURITY_AUDIT_ROUTE_SPEC,
    )
