"""Focused FastAPI route registration modules for nostromo-hq."""

from __future__ import annotations

from nostromo_hq.routes.audit_loops import register_audit_loops_routes
from nostromo_hq.routes.dependencies import register_dependencies_routes
from nostromo_hq.routes.operations import register_operations_routes
from nostromo_hq.routes.projects import register_project_routes
from nostromo_hq.routes.quality_chain import register_quality_chain_routes
from nostromo_hq.routes.refactor_audit import register_refactor_audit_routes
from nostromo_hq.routes.security_audit import register_security_audit_routes
from nostromo_hq.routes.usage_quotas import register_usage_quotas_routes

__all__ = [
    "register_audit_loops_routes",
    "register_dependencies_routes",
    "register_operations_routes",
    "register_project_routes",
    "register_quality_chain_routes",
    "register_refactor_audit_routes",
    "register_security_audit_routes",
    "register_usage_quotas_routes",
]
