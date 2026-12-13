"""Project, workspace, design studio, security audit, and git routes for nostromo-hq."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse

from nostromo_hq.collectors import (
    DesignChatRunner,
    DesignStudioError,
    ProjectArchiveError,
    ProjectOverviewError,
)
from nostromo_hq.collectors.security_audit import SecurityAuditError
from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ArchivedProjectsResponse,
    DesignBrandSaveRequest,
    DesignBrandSaveResponse,
    DesignChatRequest,
    DesignChatResponse,
    DesignRefDeleteResponse,
    DesignRefImage,
    ProjectArchiveActionResponse,
    ProjectDesignConfig,
    ProjectGitActionResponse,
    ProjectGitDiffResponse,
    ProjectOverview,
    ProjectPermanentDeleteRequest,
    ProjectRestoreRequest,
    WorkspacesPayload,
)

_ALLOWED_SCREENSHOT_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


def register_project_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: Any,
    design_chat_runner: DesignChatRunner | None,
    design_chat_timeout_seconds: float,
) -> None:
    """Register workspace, project detail, archive, design studio, audit, and git routes."""
    crew_manager = app.state.crew_manager
    security_audit_manager = app.state.security_audit_manager
    security_audit_loop_manager = app.state.security_audit_loop_manager

    @app.get("/api/workspaces", response_model=WorkspacesPayload)
    def get_workspaces() -> WorkspacesPayload:
        return facade.collect_workspaces(settings)

    @app.get("/api/projects/archived", response_model=ArchivedProjectsResponse)
    def get_archived_projects() -> ArchivedProjectsResponse:
        return facade.list_archived_projects(settings)

    @app.post(
        "/api/projects/{project_name}/archive",
        response_model=ProjectArchiveActionResponse,
    )
    def post_archive_project(project_name: str) -> ProjectArchiveActionResponse:
        try:
            return facade.archive_project(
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
            return facade.restore_project(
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
            return facade.permanently_delete_archived_project(
                settings,
                project_name,
                confirm_name=payload.confirm_name,
            )
        except ProjectArchiveError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}", response_model=ProjectOverview)
    def get_project_overview(project_name: str) -> ProjectOverview:
        try:
            return facade.collect_project_overview(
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
            resolved = facade.resolve_project_download(settings, project_name, artifact_id)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        headers = {
            "Content-Disposition": f'attachment; filename="{resolved.filename}"',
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

    @app.get("/api/projects/{project_name}/design", response_model=ProjectDesignConfig)
    def get_project_design_config(project_name: str) -> ProjectDesignConfig:
        try:
            return facade.get_project_design(settings, project_name)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/security-audit")
    def get_project_security_audit_status(project_name: str) -> dict[str, object]:
        try:
            return security_audit_manager.get_status(project_name)
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/security-audit")
    async def post_project_security_audit(
        project_name: str,
        request: Request,
    ) -> dict[str, object]:
        file_tickets = False
        try:
            raw = await request.body()
            if raw and raw.strip():
                body = await request.json()
                if isinstance(body, dict):
                    file_tickets = bool(body.get("file_tickets", False))
        except Exception:
            file_tickets = False
        if security_audit_loop_manager.is_running(project_name):
            raise HTTPException(
                status_code=409,
                detail=f"A security harden loop is already running for '{project_name}'.",
            )
        try:
            return security_audit_manager.start_audit(project_name, file_tickets=file_tickets)
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/security-audit/report")
    def get_project_security_audit_report(project_name: str) -> dict[str, object]:
        existing_tickets: list[object] = []
        try:
            overview = facade.collect_tickets_overview(settings)
            if overview.status == "ok":
                existing_tickets = list(overview.tickets)
        except Exception:
            existing_tickets = []
        try:
            return security_audit_manager.get_report(
                project_name,
                existing_tickets=existing_tickets,
            )
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/security-audit/fix")
    async def post_project_security_audit_fix(
        project_name: str,
        request: Request,
    ) -> dict[str, object]:
        finding_ids: list[str] = []
        all_high_plus = False
        scope: str | None = None
        start_crew = False
        try:
            raw = await request.body()
            if raw and raw.strip():
                body = await request.json()
                if isinstance(body, dict):
                    raw_ids = body.get("finding_ids")
                    if isinstance(raw_ids, list):
                        finding_ids = [str(item).strip() for item in raw_ids if str(item).strip()]
                    all_high_plus = bool(body.get("all_high_plus", False))
                    raw_scope = body.get("scope")
                    if isinstance(raw_scope, str) and raw_scope.strip():
                        scope = raw_scope.strip()
                    start_crew = bool(body.get("start_crew", False))
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid JSON payload: {exc}",
            ) from exc
        try:
            return security_audit_manager.create_fix_tickets(
                project_name,
                finding_ids=finding_ids,
                all_high_plus=all_high_plus,
                scope=scope,
                start_crew=start_crew,
                crew_manager=crew_manager,
            )
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/security-audit/loop")
    def get_project_security_audit_loop(project_name: str) -> dict[str, object]:
        try:
            return security_audit_loop_manager.get_status(project_name)
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/security-audit/loop")
    async def post_project_security_audit_loop(
        project_name: str,
        request: Request,
    ) -> dict[str, object]:
        target_severity: Any = "medium"
        max_rounds: Any = 3
        stop_on_no_progress = True
        raw = await request.body()
        if raw and raw.strip():
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid JSON payload: {exc}",
                ) from exc
            if not isinstance(body, dict):
                raise HTTPException(
                    status_code=400,
                    detail="Security harden loop payload must be a JSON object.",
                )
            if "target_severity" in body and body["target_severity"] is not None:
                target_severity = body["target_severity"]
            if "max_rounds" in body and body["max_rounds"] is not None:
                max_rounds = body["max_rounds"]
            if "stop_on_no_progress" in body and body["stop_on_no_progress"] is not None:
                if not isinstance(body["stop_on_no_progress"], bool):
                    raise HTTPException(
                        status_code=400,
                        detail="stop_on_no_progress must be a boolean.",
                    )
                stop_on_no_progress = body["stop_on_no_progress"]
        try:
            return security_audit_loop_manager.start_loop(
                project_name,
                target_severity=target_severity,
                max_rounds=max_rounds,
                stop_on_no_progress=stop_on_no_progress,
            )
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/security-audit/loop/stop")
    def post_project_security_audit_loop_stop(project_name: str) -> dict[str, object]:
        try:
            return security_audit_loop_manager.stop_loop(project_name)
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/design/refs/{filename:path}")
    def get_project_design_ref(project_name: str, filename: str) -> FileResponse:
        try:
            file_path, media_type = facade.resolve_project_design_ref(
                settings,
                project_name,
                filename,
            )
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return FileResponse(
            path=file_path,
            media_type=media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.post(
        "/api/projects/{project_name}/design/refs",
        response_model=DesignRefImage,
        status_code=status.HTTP_201_CREATED,
    )
    async def upload_project_design_ref(project_name: str, request: Request) -> DesignRefImage:
        content_type = request.headers.get("content-type", "")
        is_multipart = content_type.lower().startswith("multipart/form-data")
        max_raw_bytes = MAX_UPLOAD_BYTES + (256 * 1024 if is_multipart else 0)

        content_length_raw = request.headers.get("content-length")
        if content_length_raw:
            try:
                if int(content_length_raw) > max_raw_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Uploaded image exceeds maximum size of "
                            f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MiB."
                        ),
                    )
            except ValueError:
                pass

        chunks = bytearray()
        async for chunk in request.stream():
            if not chunk:
                continue
            chunks.extend(chunk)
            if len(chunks) > max_raw_bytes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Uploaded image exceeds maximum size of "
                        f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MiB."
                    ),
                )

        filename_header = request.headers.get("x-upload-filename")
        try:
            return facade.save_project_design_ref(
                settings,
                project_name,
                bytes(chunks),
                content_type=content_type,
                filename_header=filename_header,
            )
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.delete(
        "/api/projects/{project_name}/design/refs/{filename:path}",
        response_model=DesignRefDeleteResponse,
    )
    def remove_project_design_ref(project_name: str, filename: str) -> DesignRefDeleteResponse:
        try:
            return facade.delete_project_design_ref(settings, project_name, filename)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/design/chat", response_model=DesignChatResponse)
    async def post_project_design_chat(
        project_name: str,
        payload: DesignChatRequest,
    ) -> DesignChatResponse:
        try:
            return await facade.run_design_chat(
                settings,
                project_name,
                payload,
                runner=design_chat_runner,
                timeout_seconds=design_chat_timeout_seconds,
            )
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.put("/api/projects/{project_name}/design/brand", response_model=DesignBrandSaveResponse)
    def put_project_design_brand(
        project_name: str,
        payload: DesignBrandSaveRequest,
    ) -> DesignBrandSaveResponse:
        try:
            return facade.save_project_brand(settings, project_name, payload)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/screenshots/{filename:path}")
    def get_project_screenshot(project_name: str, filename: str) -> FileResponse:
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

        workspace_root = settings.workspace_dir.resolve()
        screenshots_dir = (
            workspace_root / clean_project / ".agent-board" / "screenshots"
        ).resolve()
        try:
            screenshots_dir.relative_to(workspace_root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid project scope.") from exc

        if not screenshots_dir.is_dir():
            raise HTTPException(status_code=404, detail="Screenshots directory not found.")

        candidate = (screenshots_dir / clean_rel).resolve()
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

        media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        return FileResponse(
            path=candidate,
            media_type=media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-cache",
            },
        )

    @app.get(
        "/api/projects/{project_name}/git/diff",
        response_model=ProjectGitDiffResponse,
    )
    def api_project_git_diff(project_name: str) -> ProjectGitDiffResponse:
        try:
            return facade.get_project_git_diff(settings, project_name)
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/projects/{project_name}/git/stash",
        response_model=ProjectGitActionResponse,
    )
    def api_project_git_stash(project_name: str) -> ProjectGitActionResponse:
        active = {
            run.project
            for run in crew_manager.list_runs().runs
            if run.status == "running" and run.project
        }
        try:
            return facade.run_project_git_action(
                settings, project_name, "stash", active_projects=active
            )
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/projects/{project_name}/git/discard",
        response_model=ProjectGitActionResponse,
    )
    def api_project_git_discard(project_name: str) -> ProjectGitActionResponse:
        active = {
            run.project
            for run in crew_manager.list_runs().runs
            if run.status == "running" and run.project
        }
        try:
            return facade.run_project_git_action(
                settings, project_name, "discard", active_projects=active
            )
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
