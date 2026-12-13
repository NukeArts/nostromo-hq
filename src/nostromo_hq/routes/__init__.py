"""Focused FastAPI route registration modules for nostromo-hq."""

from __future__ import annotations

from nostromo_hq.routes.operations import register_operations_routes
from nostromo_hq.routes.projects import register_project_routes

__all__ = ["register_operations_routes", "register_project_routes"]
