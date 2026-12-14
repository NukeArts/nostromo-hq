"""Compatibility coordinator delegating project routes to focused domain modules."""

from __future__ import annotations

from fastapi import FastAPI

from nostromo_hq.collectors import DesignChatRunner
from nostromo_hq.config import DashboardSettings
from nostromo_hq.routes.design_studio import register_design_studio_routes
from nostromo_hq.routes.facade import RouteFacade
from nostromo_hq.routes.project_git import register_project_git_routes
from nostromo_hq.routes.workspaces import register_workspaces_routes


def register_project_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
    design_chat_runner: DesignChatRunner | None,
    design_chat_timeout_seconds: float,
) -> None:
    """Register workspace, Design Studio, and project Git routes via focused registrars."""
    register_workspaces_routes(app, settings=settings, facade=facade)
    register_design_studio_routes(
        app,
        settings=settings,
        design_chat_runner=design_chat_runner,
        design_chat_timeout_seconds=design_chat_timeout_seconds,
    )
    register_project_git_routes(app, settings=settings)
