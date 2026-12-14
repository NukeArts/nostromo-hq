"""Design Studio configuration, reference image, brand, and chat routes."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse

from nostromo_hq.collectors import (
    DesignChatRunner,
    DesignStudioError,
    delete_project_design_ref,
    get_project_design,
    resolve_project_design_ref,
    run_design_chat,
    save_project_brand,
    save_project_design_ref,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    DesignBrandSaveRequest,
    DesignBrandSaveResponse,
    DesignChatRequest,
    DesignChatResponse,
    DesignRefDeleteResponse,
    DesignRefImage,
    ProjectDesignConfig,
)
from nostromo_hq.routes.http_utils import read_bounded_upload_bytes


def register_design_studio_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    design_chat_runner: DesignChatRunner | None,
    design_chat_timeout_seconds: float,
) -> None:
    """Register project Design Studio endpoints."""

    @app.get("/api/projects/{project_name}/design", response_model=ProjectDesignConfig)
    def get_project_design_config(project_name: str) -> ProjectDesignConfig:
        try:
            return get_project_design(settings, project_name)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/design/refs/{filename:path}")
    def get_project_design_ref(project_name: str, filename: str) -> FileResponse:
        try:
            file_path, media_type = resolve_project_design_ref(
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
        raw_bytes, content_type, filename_header = await read_bounded_upload_bytes(request)
        try:
            return save_project_design_ref(
                settings,
                project_name,
                raw_bytes,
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
            return delete_project_design_ref(settings, project_name, filename)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/design/chat", response_model=DesignChatResponse)
    async def post_project_design_chat(
        project_name: str,
        payload: DesignChatRequest,
    ) -> DesignChatResponse:
        try:
            return await run_design_chat(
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
            return save_project_brand(settings, project_name, payload)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
