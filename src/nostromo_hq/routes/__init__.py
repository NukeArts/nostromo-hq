"""Focused FastAPI route registration modules for nostromo-hq."""

from __future__ import annotations

from nostromo_hq.routes.audit_loops import register_audit_loops_routes
from nostromo_hq.routes.autopilot import register_autopilot_routes
from nostromo_hq.routes.crew_and_timeline import register_crew_and_timeline_routes
from nostromo_hq.routes.dashboard import register_dashboard_routes
from nostromo_hq.routes.dependencies import register_dependencies_routes
from nostromo_hq.routes.design_studio import register_design_studio_routes
from nostromo_hq.routes.facade import AppModuleFacade, RouteFacade
from nostromo_hq.routes.info_guide import register_info_guide_routes
from nostromo_hq.routes.metrics import register_metrics_routes
from nostromo_hq.routes.operations import register_operations_routes
from nostromo_hq.routes.project_git import register_project_git_routes
from nostromo_hq.routes.projects import register_project_routes
from nostromo_hq.routes.quality_chain import register_quality_chain_routes
from nostromo_hq.routes.refactor_audit import register_refactor_audit_routes
from nostromo_hq.routes.security_audit import register_security_audit_routes
from nostromo_hq.routes.tickets import register_tickets_routes
from nostromo_hq.routes.uber_agent import register_uber_agent_routes
from nostromo_hq.routes.usage_quotas import register_usage_quotas_routes
from nostromo_hq.routes.workspaces import register_workspaces_routes

__all__ = [
    "AppModuleFacade",
    "RouteFacade",
    "register_audit_loops_routes",
    "register_autopilot_routes",
    "register_crew_and_timeline_routes",
    "register_dashboard_routes",
    "register_dependencies_routes",
    "register_design_studio_routes",
    "register_info_guide_routes",
    "register_metrics_routes",
    "register_operations_routes",
    "register_project_git_routes",
    "register_project_routes",
    "register_quality_chain_routes",
    "register_refactor_audit_routes",
    "register_security_audit_routes",
    "register_tickets_routes",
    "register_uber_agent_routes",
    "register_usage_quotas_routes",
    "register_workspaces_routes",
]
