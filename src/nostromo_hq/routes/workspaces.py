"""Workspace inventory, project archive lifecycle, overview, downloads, and screenshots routes."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse

from nostromo_hq.collectors import (
    ProjectArchiveError,
    ProjectOverviewError,
    archive_project,
    collect_project_overview,
    list_archived_projects,
    permanently_delete_archived_project,
    resolve_project_download,
    restore_project,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ArchivedProjectsResponse,
    ProjectArchiveActionResponse,
    ProjectOverview,
    ProjectPermanentDeleteRequest,
    ProjectRestoreRequest,
    WorkspacesPayload,
)
from nostromo_hq.routes.facade import RouteFacade
from nostromo_hq.routes.http_utils import sanitize_download_filename

_ALLOWED_SCREENSHOT_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


def _resolve_screenshot_path(workspace_dir: Path, project_name: str, filename: str) -> Path:
    """Validate and resolve a project screenshot file strictly inside .agent-board/screenshots."""
    clean_project = project_name.strip()
    if (
        not clean_project
        or "/" in clean_project
        or "\\" in clean_project
        or clean_project in {".", ".."}
        or clean_project.startswith(".")
    ):
        raise HTTPException(status_code=400, detail="Invalid project name.")

    clean_rel = filename.strip().lstrip("/")
    if clean_rel.startswith("screenshots/"):
        clean_rel = clean_rel[len("screenshots/") :]
    if not clean_rel or "\\" in clean_rel or ".." in Path(clean_rel).parts:
        raise HTTPException(status_code=400, detail="Invalid screenshot path.")

    workspace_root = workspace_dir.resolve()
    project_dir_raw = workspace_root / clean_project
    board_dir_raw = project_dir_raw / ".agent-board"
    screenshots_dir_raw = board_dir_raw / "screenshots"
    if (
        project_dir_raw.is_symlink()
        or board_dir_raw.is_symlink()
        or screenshots_dir_raw.is_symlink()
    ):
        raise HTTPException(status_code=400, detail="Symlinked screenshot path is not allowed.")

    screenshots_dir = screenshots_dir_raw.resolve()
    try:
        screenshots_dir.relative_to(workspace_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid project scope.") from exc

    if not screenshots_dir.is_dir():
        raise HTTPException(status_code=404, detail="Screenshots directory not found.")

    candidate_raw = screenshots_dir / clean_rel
    if candidate_raw.is_symlink():
        raise HTTPException(status_code=400, detail="Symlinked screenshot path is not allowed.")
    candidate = candidate_raw.resolve()
    try:
        candidate.relative_to(screenshots_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid screenshot path.") from exc

    if (
        not candidate.is_file()
        or candidate.name.startswith(".")
        or candidate.suffix.lower() not in _ALLOWED_SCREENSHOT_EXTS
    ):
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    return candidate


def register_workspaces_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register workspace, archive lifecycle, project detail, download, and screenshot routes."""
    crew_manager = app.state.crew_manager

    @app.get("/api/workspaces", response_model=WorkspacesPayload)
    def get_workspaces() -> WorkspacesPayload:
        return facade.collect_workspaces(settings)

    @app.get("/api/projects/archived", response_model=ArchivedProjectsResponse)
    def get_archived_projects() -> ArchivedProjectsResponse:
        return list_archived_projects(settings)

    @app.post(
        "/api/projects/{project_name}/archive",
        response_model=ProjectArchiveActionResponse,
    )
    def post_archive_project(project_name: str) -> ProjectArchiveActionResponse:
        try:
            return archive_project(
                settings,
                project_name,
                crew_loader=crew_manager.list_runs,
            )
        except ProjectArchiveError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/projects/{project_name}/restore",
        response_model=ProjectArchiveActionResponse,
    )
    def post_restore_project(
        project_name: str,
        payload: ProjectRestoreRequest | None = None,
    ) -> ProjectArchiveActionResponse:
        try:
            req = payload or ProjectRestoreRequest()
            return restore_project(
                settings,
                project_name,
                restart_service=req.restart_service,
            )
        except ProjectArchiveError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.delete(
        "/api/projects/{project_name}/archive",
        response_model=ProjectArchiveActionResponse,
    )
    def delete_archived_project(
        project_name: str,
        payload: ProjectPermanentDeleteRequest,
    ) -> ProjectArchiveActionResponse:
        try:
            return permanently_delete_archived_project(
                settings,
                project_name,
                confirm_name=payload.confirm_name,
            )
        except ProjectArchiveError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}", response_model=ProjectOverview)
    def get_project_overview(project_name: str) -> ProjectOverview:
        try:
            return collect_project_overview(
                settings,
                project_name,
                tickets_loader=lambda: facade.collect_tickets_overview(settings),
                crew_loader=crew_manager.list_runs,
            )
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/download/{artifact_id:path}")
    def download_project_artifact(project_name: str, artifact_id: str) -> Response:
        try:
            resolved = resolve_project_download(settings, project_name, artifact_id)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        safe_filename = sanitize_download_filename(resolved.filename)
        headers = {
            "Content-Disposition": f'attachment; filename="{safe_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        if resolved.content is not None:
            return Response(
                content=resolved.content,
                media_type=resolved.media_type,
                headers=headers,
            )
        if resolved.file_path is not None:
            return FileResponse(
                path=resolved.file_path,
                media_type=resolved.media_type,
                headers=headers,
            )
        raise HTTPException(status_code=404, detail="Requested download artifact not found.")

    @app.get("/api/projects/{project_name}/screenshots/{filename:path}")
    def get_project_screenshot(project_name: str, filename: str) -> FileResponse:
        candidate = _resolve_screenshot_path(settings.workspace_dir, project_name, filename)
        media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        return FileResponse(
            path=candidate,
            media_type=media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-cache",
            },
        )
