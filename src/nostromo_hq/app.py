"""FastAPI application and read-only routes for nostromo-hq."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import mimetypes
import re
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from nostromo_hq.collectors import (
    DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    AutopilotControlError,
    CrewManager,
    DesignChatRunner,
    DesignStudioError,
    MetricsHistoryStore,
    ProjectArchiveError,
    ProjectOverviewError,
    TicketsServiceError,
    TimelineQueryError,
    UberAgentError,
    UberAgentManager,
    archive_project,
    bump_ticket,
    collect_agent_resources,
    collect_agents,
    collect_app_commit,
    collect_autopilot_status,
    collect_containers,
    collect_metrics,
    collect_project_overview,
    collect_telemetry,
    collect_tickets_overview,
    collect_timeline,
    collect_workloads,
    collect_workspaces,
    delete_project_design_ref,
    fetch_ticket_detail,
    get_project_design,
    get_project_git_diff,
    list_archived_projects,
    load_power_profile,
    parse_upload_request_bytes,
    permanently_delete_archived_project,
    post_ticket_dialogue,
    resolve_project_design_ref,
    resolve_project_download,
    restore_project,
    run_design_chat,
    run_project_git_action,
    save_power_profile,
    save_project_brand,
    save_project_design_ref,
    set_autopilot_enabled,
    trigger_autopilot_sweep,
    unbump_ticket,
    update_ticket_status,
)
from nostromo_hq.collectors.security_audit import SecurityAuditError, SecurityAuditManager
from nostromo_hq.collectors.services import collect_local_services
from nostromo_hq.collectors.telemetry import DEFAULT_LIMIT, MAX_LIMIT
from nostromo_hq.collectors.timeline import (
    DEFAULT_TIMELINE_HOURS,
    MAX_TIMELINE_HOURS,
    MIN_TIMELINE_HOURS,
)
from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES, UberAgentRunner
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentsPayload,
    ArchivedProjectsResponse,
    AutopilotStatus,
    AutopilotToggleRequest,
    ContainersSnapshot,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStartRequest,
    DashboardPayload,
    DesignBrandSaveRequest,
    DesignBrandSaveResponse,
    DesignChatRequest,
    DesignChatResponse,
    DesignRefDeleteResponse,
    DesignRefImage,
    HealthResponse,
    LocalServicesSnapshot,
    MetricsHistoryPayload,
    MetricsHistoryReport,
    MetricsHistoryWindow,
    MetricsPayload,
    PowerProfileState,
    PowerProfileUpdate,
    ProjectArchiveActionResponse,
    ProjectDesignConfig,
    ProjectGitActionResponse,
    ProjectGitDiffResponse,
    ProjectOverview,
    ProjectPermanentDeleteRequest,
    ProjectRestoreRequest,
    TelemetryPayload,
    TicketContextEntry,
    TicketDetailProxy,
    TicketDialogueMessageCreate,
    TicketsOverviewPayload,
    TicketStatusUpdate,
    TimelinePayload,
    UberAgentAttachment,
    UberAgentMessageRequest,
    UberAgentState,
    WorkloadsPayload,
    WorkspacesPayload,
)

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

_ASSET_HASH_LENGTH = 8
_ASSET_HASH_LOCK = threading.Lock()
_ASSET_HASH_CACHE: dict[Path, tuple[int, int, str]] = {}
_STATIC_ASSET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("styles.css", re.compile(r"/static/styles\.css(?:\?v=[^\"'\s>]+)?")),
    ("app.js", re.compile(r"/static/app\.js(?:\?v=[^\"'\s>]+)?")),
)


def _hash_file_bytes(path: Path) -> str:
    """Compute a deterministic 8-char lowercase SHA-256 digest for a static asset."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:_ASSET_HASH_LENGTH]


def _get_static_asset_hash(asset_path: Path) -> str | None:
    """Return cached 8-char SHA-256 hash for asset_path, keyed by (path, mtime_ns, size)."""
    cache_key = asset_path.resolve()
    with _ASSET_HASH_LOCK:
        try:
            stat_result = asset_path.stat()
        except OSError:
            _ASSET_HASH_CACHE.pop(cache_key, None)
            return None

        mtime_ns = stat_result.st_mtime_ns
        size = stat_result.st_size
        cached = _ASSET_HASH_CACHE.get(cache_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == size:
            return cached[2]

        try:
            digest = _hash_file_bytes(asset_path)
        except OSError:
            _ASSET_HASH_CACHE.pop(cache_key, None)
            return None

        _ASSET_HASH_CACHE[cache_key] = (mtime_ns, size, digest)
        return digest


def _render_index_html(static_dir: Path) -> str:
    """Load index.html and inject content-hash ?v=<sha256[:8]> query strings for CSS/JS."""
    index_path = static_dir / "index.html"
    try:
        html = index_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard index.html not found.",
        ) from exc

    for asset_name, pattern in _STATIC_ASSET_PATTERNS:
        asset_hash = _get_static_asset_hash(static_dir / asset_name)
        replacement = (
            f"/static/{asset_name}?v={asset_hash}" if asset_hash else f"/static/{asset_name}"
        )
        html = pattern.sub(replacement, html)
    return html


def _now_iso() -> str:
    """Return current local timezone-aware ISO-8601 timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def create_app(
    settings: DashboardSettings | None = None,
    *,
    uber_agent_runner: UberAgentRunner | None = None,
    design_chat_runner: DesignChatRunner | None = None,
    design_chat_timeout_seconds: float = DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
) -> FastAPI:
    """Create and configure the nostromo-hq FastAPI application."""
    resolved_settings = settings or DashboardSettings.from_env()
    crew_manager = CrewManager(resolved_settings)
    uber_agent_manager = UberAgentManager(resolved_settings, runner=uber_agent_runner)
    metrics_history = MetricsHistoryStore(
        resolved_settings.metrics_history_db,
        min_record_gap_sec=15.0,
    )

    async def _metrics_sampler_loop() -> None:
        interval = resolved_settings.metrics_sample_interval_sec
        if interval <= 0:
            return
        while True:
            await asyncio.sleep(interval)
            try:
                snap = await asyncio.to_thread(collect_metrics, resolved_settings)
                if snap.status == "ok":
                    metrics_history.record(snap)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Background metrics history sampler error: %s", exc)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        sampler_task: asyncio.Task[None] | None = None
        if resolved_settings.metrics_sample_interval_sec > 0:
            sampler_task = asyncio.create_task(_metrics_sampler_loop())
        try:
            yield
        finally:
            if sampler_task is not None:
                sampler_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sampler_task
            await uber_agent_manager.shutdown()

    app = FastAPI(
        title="nostromo-hq",
        description="Local operational dashboard and Uber Agent interface for the nostromo host",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=_lifespan,
    )
    app.state.settings = resolved_settings
    app.state.crew_manager = crew_manager
    app.state.uber_agent_manager = uber_agent_manager
    app.state.metrics_history = metrics_history
    security_audit_manager = SecurityAuditManager(resolved_settings)
    app.state.security_audit_manager = security_audit_manager

    @app.middleware("http")
    async def _no_stale_static_cache(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    else:
        logger.warning("Static asset directory not found: %s", STATIC_DIR)

    @app.get("/", include_in_schema=False)
    def serve_index() -> HTMLResponse:
        return HTMLResponse(content=_render_index_html(STATIC_DIR))

    @app.get("/favicon.ico", include_in_schema=False)
    def serve_favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/health", response_model=HealthResponse)
    def get_health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="nostromo-hq",
            timestamp=_now_iso(),
            git_commit=collect_app_commit(resolved_settings),
        )

    @app.get("/api/metrics", response_model=MetricsPayload)
    def get_metrics() -> MetricsPayload:
        payload = collect_metrics(resolved_settings)
        if payload.status == "ok":
            metrics_history.record(payload)
        return payload

    @app.get("/api/metrics/history", response_model=MetricsHistoryPayload)
    def get_metrics_history(
        window: MetricsHistoryWindow = "1h",
    ) -> MetricsHistoryPayload:
        return metrics_history.query(window)

    @app.get("/api/metrics/report", response_model=MetricsHistoryReport)
    def get_metrics_report(
        window: MetricsHistoryWindow = "24h",
    ) -> MetricsHistoryReport:
        return metrics_history.generate_report(window)

    @app.get("/api/metrics/report.csv")
    def download_metrics_report_csv(
        window: MetricsHistoryWindow = "24h",
    ) -> Response:
        csv_text = metrics_history.export_csv(window)
        filename = f"nostromo-health-report-{window}.csv"
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/power-profile", response_model=PowerProfileState)
    def get_power_profile() -> PowerProfileState:
        return load_power_profile(resolved_settings)

    @app.post("/api/power-profile", response_model=PowerProfileState)
    def set_power_profile(payload: PowerProfileUpdate) -> PowerProfileState:
        return save_power_profile(
            resolved_settings,
            payload.profile,
            thermal_guard_c=payload.thermal_guard_c,
        )

    @app.get("/api/workspaces", response_model=WorkspacesPayload)
    def get_workspaces() -> WorkspacesPayload:
        return collect_workspaces(resolved_settings)

    @app.get("/api/projects/archived", response_model=ArchivedProjectsResponse)
    def get_archived_projects() -> ArchivedProjectsResponse:
        return list_archived_projects(resolved_settings)

    @app.post(
        "/api/projects/{project_name}/archive",
        response_model=ProjectArchiveActionResponse,
    )
    def post_archive_project(project_name: str) -> ProjectArchiveActionResponse:
        try:
            return archive_project(
                resolved_settings,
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
                resolved_settings,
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
                resolved_settings,
                project_name,
                confirm_name=payload.confirm_name,
            )
        except ProjectArchiveError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}", response_model=ProjectOverview)
    def get_project_overview(project_name: str) -> ProjectOverview:
        try:
            return collect_project_overview(
                resolved_settings,
                project_name,
                tickets_loader=lambda: collect_tickets_overview(resolved_settings),
                crew_loader=crew_manager.list_runs,
            )
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/download/{artifact_id:path}")
    def download_project_artifact(project_name: str, artifact_id: str) -> Response:
        try:
            resolved = resolve_project_download(resolved_settings, project_name, artifact_id)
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
            return get_project_design(resolved_settings, project_name)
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
        try:
            return security_audit_manager.start_audit(project_name, file_tickets=file_tickets)
        except SecurityAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/security-audit/report")
    def get_project_security_audit_report(project_name: str) -> dict[str, object]:
        existing_tickets: list[object] = []
        try:
            overview = collect_tickets_overview(resolved_settings)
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

    @app.get("/api/projects/{project_name}/design/refs/{filename:path}")
    def get_project_design_ref(project_name: str, filename: str) -> FileResponse:
        try:
            file_path, media_type = resolve_project_design_ref(
                resolved_settings,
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
            return save_project_design_ref(
                resolved_settings,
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
            return delete_project_design_ref(resolved_settings, project_name, filename)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/design/chat", response_model=DesignChatResponse)
    async def post_project_design_chat(
        project_name: str,
        payload: DesignChatRequest,
    ) -> DesignChatResponse:
        try:
            return await run_design_chat(
                resolved_settings,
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
            return save_project_brand(resolved_settings, project_name, payload)
        except DesignStudioError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    allowed_screenshot_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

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

        workspace_root = resolved_settings.workspace_dir.resolve()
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
            or candidate.suffix.lower() not in allowed_screenshot_exts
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

    @app.get("/api/telemetry", response_model=TelemetryPayload)
    def get_telemetry(
        project: str | None = Query(default=None, description="Filter runs by project name"),
        role: str | None = Query(default=None, description="Filter runs by agent role"),
        status: str | None = Query(default=None, description="Filter runs by status"),
        crew: str | None = Query(default=None, description="Filter runs by crew slot"),
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> TelemetryPayload:
        return collect_telemetry(
            resolved_settings,
            project=project,
            role=role,
            status=status,
            crew=crew,
            limit=limit,
        )

    @app.get("/api/workloads", response_model=WorkloadsPayload)
    def get_workloads() -> WorkloadsPayload:
        payload = collect_workloads(resolved_settings)
        if payload.processes_status == "ok" and not payload.agent_resources:
            crew = crew_manager.list_runs()
            crew.standalone_runs = security_audit_manager.list_active_runs()
            resources, host_total_mib = collect_agent_resources(resolved_settings, crew.runs)
            payload.agent_resources = resources
            payload.host_memory_total_mib = host_total_mib
        return payload

    @app.get("/api/containers", response_model=ContainersSnapshot)
    def get_containers() -> ContainersSnapshot:
        return collect_containers(resolved_settings)

    @app.get("/api/tickets", response_model=TicketsOverviewPayload)
    def get_tickets_overview() -> TicketsOverviewPayload:
        return collect_tickets_overview(resolved_settings)

    @app.get("/api/tickets/{ticket_id}", response_model=TicketDetailProxy)
    def get_ticket_detail(ticket_id: str) -> TicketDetailProxy:
        try:
            return fetch_ticket_detail(resolved_settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/dialogue",
        response_model=TicketContextEntry,
        status_code=status.HTTP_201_CREATED,
    )
    def create_ticket_dialogue(
        ticket_id: str,
        payload: TicketDialogueMessageCreate,
    ) -> TicketContextEntry:
        try:
            return post_ticket_dialogue(resolved_settings, ticket_id, payload)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.patch(
        "/api/tickets/{ticket_id}/status",
        response_model=TicketDetailProxy,
    )
    def patch_ticket_status(
        ticket_id: str,
        payload: TicketStatusUpdate,
    ) -> TicketDetailProxy:
        try:
            return update_ticket_status(resolved_settings, ticket_id, payload)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/bump",
        response_model=TicketDetailProxy,
    )
    def post_ticket_bump(ticket_id: str) -> TicketDetailProxy:
        try:
            return bump_ticket(resolved_settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/unbump",
        response_model=TicketDetailProxy,
    )
    def post_ticket_unbump(ticket_id: str) -> TicketDetailProxy:
        try:
            return unbump_ticket(resolved_settings, ticket_id)
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/crew", response_model=CrewRunsPayload)
    def get_crew_runs() -> CrewRunsPayload:
        payload = crew_manager.list_runs()
        payload.standalone_runs = security_audit_manager.list_active_runs()
        return payload

    @app.get("/api/timeline", response_model=TimelinePayload)
    def get_timeline(
        hours: int = Query(
            default=DEFAULT_TIMELINE_HOURS,
            ge=MIN_TIMELINE_HOURS,
            le=MAX_TIMELINE_HOURS,
            description="Sliding lookback window in hours (1-168)",
        ),
        start: str | None = Query(
            default=None,
            description="Optional ISO-8601 window start timestamp",
        ),
        end: str | None = Query(
            default=None,
            description="Optional ISO-8601 window end timestamp",
        ),
    ) -> TimelinePayload:
        try:
            return collect_timeline(
                resolved_settings,
                hours=hours,
                start=start,
                end=end,
                standalone_runs=security_audit_manager.list_active_runs(),
            )
        except TimelineQueryError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/autopilot", response_model=AutopilotStatus)
    def get_autopilot() -> AutopilotStatus:
        return collect_autopilot_status(resolved_settings)

    @app.post("/api/autopilot", response_model=AutopilotStatus)
    def update_autopilot(payload: AutopilotToggleRequest) -> AutopilotStatus:
        try:
            return set_autopilot_enabled(resolved_settings, payload.enabled)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/autopilot/trigger",
        response_model=AutopilotStatus,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def trigger_autopilot() -> AutopilotStatus:
        try:
            return trigger_autopilot_sweep(resolved_settings)
        except AutopilotControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/tickets/{ticket_id}/start-crew",
        response_model=CrewRunInfo,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def start_ticket_crew(
        ticket_id: str,
        payload: CrewStartRequest | None = None,
    ) -> CrewRunInfo:
        try:
            return crew_manager.start_for_ticket(ticket_id, payload or CrewStartRequest())
        except TicketsServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/uber-agent/state", response_model=UberAgentState)
    def get_uber_agent_state() -> UberAgentState:
        return uber_agent_manager.get_state()

    @app.post(
        "/api/uber-agent/message",
        response_model=UberAgentState,
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def post_uber_agent_message(payload: UberAgentMessageRequest) -> UberAgentState:
        try:
            return await uber_agent_manager.start_turn(payload)
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/uber-agent/upload",
        response_model=UberAgentAttachment,
        status_code=status.HTTP_201_CREATED,
    )
    async def upload_uber_agent_image(request: Request) -> UberAgentAttachment:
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
            img_bytes, original_name = parse_upload_request_bytes(
                bytes(chunks),
                content_type=content_type,
                filename_header=filename_header,
            )
            return uber_agent_manager.save_upload(img_bytes, original_name=original_name)
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/uber-agent/uploads/{filename:path}")
    def get_uber_agent_upload(filename: str) -> FileResponse:
        try:
            file_path, media_type = uber_agent_manager.resolve_upload(filename)
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return FileResponse(
            path=file_path,
            media_type=media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/uber-agent/stop", response_model=UberAgentState)
    async def stop_uber_agent_turn() -> UberAgentState:
        return await uber_agent_manager.stop_turn()

    @app.post("/api/uber-agent/reset", response_model=UberAgentState)
    def reset_uber_agent_chat() -> UberAgentState:
        try:
            return uber_agent_manager.reset()
        except UberAgentError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/agents", response_model=AgentsPayload)
    def get_agents() -> AgentsPayload:
        with ThreadPoolExecutor(max_workers=4) as executor:
            workspaces_future = executor.submit(collect_workspaces, resolved_settings)
            telemetry_future = executor.submit(
                collect_telemetry,
                resolved_settings,
                limit=MAX_LIMIT,
            )
            workloads_future = executor.submit(collect_workloads, resolved_settings)
            tickets_future = executor.submit(collect_tickets_overview, resolved_settings)

            workspaces = workspaces_future.result()
            telemetry = telemetry_future.result()
            workloads = workloads_future.result()
            tickets = tickets_future.result()

        crew = crew_manager.list_runs()
        crew.standalone_runs = security_audit_manager.list_active_runs()
        return collect_agents(
            resolved_settings,
            workspaces=workspaces,
            telemetry=telemetry,
            workloads=workloads,
            crew=crew,
            tickets=tickets,
        )

    @app.get(
        "/api/projects/{project_name}/git/diff",
        response_model=ProjectGitDiffResponse,
    )
    def api_project_git_diff(project_name: str) -> ProjectGitDiffResponse:
        try:
            return get_project_git_diff(resolved_settings, project_name)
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
            return run_project_git_action(
                resolved_settings, project_name, "stash", active_projects=active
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
            return run_project_git_action(
                resolved_settings, project_name, "discard", active_projects=active
            )
        except ProjectOverviewError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/services", response_model=LocalServicesSnapshot)
    def get_local_services() -> LocalServicesSnapshot:
        return collect_local_services(resolved_settings)

    @app.get("/api/dashboard", response_model=DashboardPayload)
    def get_dashboard(
        project: str | None = Query(default=None, description="Filter telemetry by project"),
        role: str | None = Query(default=None, description="Filter telemetry by role"),
        status: str | None = Query(default=None, description="Filter telemetry by status"),
        crew: str | None = Query(default=None, description="Filter runs by crew slot"),
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> DashboardPayload:
        has_telemetry_filters = bool(project or role or status or crew)
        with ThreadPoolExecutor(max_workers=9) as executor:
            commit_future = executor.submit(collect_app_commit, resolved_settings)
            metrics_future = executor.submit(collect_metrics, resolved_settings)
            workspaces_future = executor.submit(collect_workspaces, resolved_settings)
            telemetry_future = executor.submit(
                collect_telemetry,
                resolved_settings,
                project=project,
                role=role,
                status=status,
                crew=crew,
                limit=limit,
            )
            unfiltered_telemetry_future = (
                executor.submit(collect_telemetry, resolved_settings, limit=MAX_LIMIT)
                if has_telemetry_filters
                else None
            )
            workloads_future = executor.submit(collect_workloads, resolved_settings)
            containers_future = executor.submit(collect_containers, resolved_settings)
            tickets_future = executor.submit(collect_tickets_overview, resolved_settings)
            autopilot_future = executor.submit(collect_autopilot_status, resolved_settings)

            git_commit = commit_future.result()
            metrics = metrics_future.result()
            if metrics.status == "ok":
                metrics_history.record(metrics)
            workspaces = workspaces_future.result()
            telemetry = telemetry_future.result()
            workloads = workloads_future.result()
            containers = containers_future.result()
            tickets = tickets_future.result()
            autopilot = autopilot_future.result()
            unfiltered_telemetry = (
                unfiltered_telemetry_future.result()
                if unfiltered_telemetry_future is not None
                else (
                    telemetry
                    if telemetry.total_runs <= len(telemetry.runs)
                    else collect_telemetry(resolved_settings, limit=MAX_LIMIT)
                )
            )

        crew = crew_manager.list_runs()
        crew.standalone_runs = security_audit_manager.list_active_runs()
        if workloads.processes_status == "ok" and not workloads.agent_resources:
            resources, host_total_mib = collect_agent_resources(resolved_settings, crew.runs)
            workloads.agent_resources = resources
            workloads.host_memory_total_mib = host_total_mib
        agents = collect_agents(
            resolved_settings,
            workspaces=workspaces,
            telemetry=unfiltered_telemetry,
            workloads=workloads,
            crew=crew,
            tickets=tickets,
        )

        return DashboardPayload(
            generated_at=_now_iso(),
            git_commit=git_commit,
            metrics=metrics,
            workspaces=workspaces,
            telemetry=telemetry,
            workloads=workloads,
            agents=agents,
            tickets=tickets,
            crew=crew,
            autopilot=autopilot,
            power_profile=load_power_profile(resolved_settings),
            containers=containers,
        )

    return app
