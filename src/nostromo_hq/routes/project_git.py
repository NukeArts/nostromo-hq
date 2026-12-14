"""Project Git diff and working-tree action routes."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from nostromo_hq.collectors import (
    CrewManager,
    ProjectOverviewError,
    get_project_git_diff,
    run_project_git_action,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import ProjectGitActionResponse, ProjectGitDiffResponse


def _active_crew_projects(crew_manager: CrewManager) -> set[str]:
    """Return the set of project names that currently have a running crew."""
    return {
        run.project
        for run in crew_manager.list_runs().runs
        if run.status == "running" and run.project
    }


def register_project_git_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
) -> None:
    """Register project Git diff, stash, and discard endpoints."""
    crew_manager: CrewManager = app.state.crew_manager

    @app.get(
        "/api/projects/{project_name}/git/diff",
        response_model=ProjectGitDiffResponse,
    )
    def api_project_git_diff(project_name: str) -> ProjectGitDiffResponse:
        try:
            return get_project_git_diff(settings, project_name)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/projects/{project_name}/git/stash",
        response_model=ProjectGitActionResponse,
    )
    def api_project_git_stash(project_name: str) -> ProjectGitActionResponse:
        active = _active_crew_projects(crew_manager)
        try:
            return run_project_git_action(settings, project_name, "stash", active_projects=active)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/projects/{project_name}/git/discard",
        response_model=ProjectGitActionResponse,
    )
    def api_project_git_discard(project_name: str) -> ProjectGitActionResponse:
        active = _active_crew_projects(crew_manager)
        try:
            return run_project_git_action(settings, project_name, "discard", active_projects=active)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
