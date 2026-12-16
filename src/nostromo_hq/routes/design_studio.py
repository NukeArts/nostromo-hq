"""Design Studio configuration, reference image, brand, and chat routes."""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.responses import FileResponse

from nostromo_hq.collectors import (
    DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS,
    DesignChatRunner,
    DesignConceptRunner,
    collect_design_fleet_candidates,
    delete_project_design_ref,
    generate_design_concept,
    get_project_design,
    resolve_project_design_ref,
    run_design_chat,
    run_design_fleet_rerun,
    save_project_brand,
    save_project_design_ref,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    DesignBrandSaveRequest,
    DesignBrandSaveResponse,
    DesignChatRequest,
    DesignChatResponse,
    DesignConceptRequest,
    DesignConceptResponse,
    DesignFleetCandidatesResponse,
    DesignFleetRerunRequest,
    DesignFleetRerunResponse,
    DesignRefDeleteResponse,
    DesignRefImage,
    ProjectDesignConfig,
)
from nostromo_hq.routes.http_utils import MAX_LARGE_JSON_BODY_BYTES, read_bounded_upload_bytes


def register_design_studio_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    design_chat_runner: DesignChatRunner | None,
    design_chat_timeout_seconds: float,
    design_concept_runner: DesignConceptRunner | None = None,
    design_concept_timeout_seconds: float = DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS,
) -> None:
    """Register project Design Studio endpoints."""

    @app.get("/api/projects/{project_name}/design", response_model=ProjectDesignConfig)
    def get_project_design_config(project_name: str) -> ProjectDesignConfig:
        return get_project_design(settings, project_name)

    @app.get("/api/projects/{project_name}/design/refs/{filename:path}")
    def get_project_design_ref(project_name: str, filename: str) -> FileResponse:
        file_path, media_type = resolve_project_design_ref(
            settings,
            project_name,
            filename,
        )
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
        max_body_size=None,
    )
    async def upload_project_design_ref(project_name: str, request: Request) -> DesignRefImage:
        raw_bytes, content_type, filename_header = await read_bounded_upload_bytes(request)
        return save_project_design_ref(
            settings,
            project_name,
            raw_bytes,
            content_type=content_type,
            filename_header=filename_header,
        )

    @app.delete(
        "/api/projects/{project_name}/design/refs/{filename:path}",
        response_model=DesignRefDeleteResponse,
    )
    def remove_project_design_ref(project_name: str, filename: str) -> DesignRefDeleteResponse:
        return delete_project_design_ref(settings, project_name, filename)

    @app.post(
        "/api/projects/{project_name}/design/chat",
        response_model=DesignChatResponse,
        max_body_size=MAX_LARGE_JSON_BODY_BYTES,
    )
    async def post_project_design_chat(
        project_name: str,
        payload: DesignChatRequest,
    ) -> DesignChatResponse:
        return await run_design_chat(
            settings,
            project_name,
            payload,
            runner=design_chat_runner,
            timeout_seconds=design_chat_timeout_seconds,
        )

    @app.post(
        "/api/projects/{project_name}/design/generate-concept",
        response_model=DesignConceptResponse,
        max_body_size=MAX_LARGE_JSON_BODY_BYTES,
    )
    async def post_project_design_generate_concept(
        project_name: str,
        payload: DesignConceptRequest,
    ) -> DesignConceptResponse:
        return await generate_design_concept(
            settings,
            project_name,
            payload,
            runner=design_concept_runner,
            timeout_seconds=design_concept_timeout_seconds,
        )

    @app.put(
        "/api/projects/{project_name}/design/brand",
        response_model=DesignBrandSaveResponse,
        max_body_size=MAX_LARGE_JSON_BODY_BYTES,
    )
    def put_project_design_brand(
        project_name: str,
        payload: DesignBrandSaveRequest,
    ) -> DesignBrandSaveResponse:
        return save_project_brand(settings, project_name, payload)

    @app.get("/api/design/fleet-candidates", response_model=DesignFleetCandidatesResponse)
    def get_design_fleet_candidates() -> DesignFleetCandidatesResponse:
        return collect_design_fleet_candidates(settings)

    @app.post("/api/design/fleet-rerun", response_model=DesignFleetRerunResponse)
    def post_design_fleet_rerun(payload: DesignFleetRerunRequest) -> DesignFleetRerunResponse:
        return run_design_fleet_rerun(settings, payload)
