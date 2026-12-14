"""FastAPI application and read-only routes for nostromo-hq."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import re
import sys
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from nostromo_hq.collectors import (
    DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    CrewManager,
    DesignChatRunner,
    MetricsHistoryStore,
    UberAgentManager,
    bump_ticket,
    collect_agent_resources,
    collect_agents,
    collect_app_commit,
    collect_audit_loops,
    collect_autopilot_status,
    collect_containers,
    collect_metrics,
    collect_telemetry,
    collect_tickets_overview,
    collect_workloads,
    collect_workspaces,
    load_power_profile,
    remove_ticket_overnight,
    save_power_profile,
    set_ticket_overnight,
    unbump_ticket,
)
from nostromo_hq.collectors.cve_researcher import CveResearcherManager
from nostromo_hq.collectors.quality_chain import QualityChainManager
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import (
    SecurityAuditLoopManager,
    merge_standalone_runs,
)
from nostromo_hq.collectors.telemetry import DEFAULT_LIMIT, MAX_LIMIT
from nostromo_hq.collectors.uber_agent import UberAgentRunner
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ContainersSnapshot,
    DashboardPayload,
    HealthResponse,
    MetricsHistoryPayload,
    MetricsHistoryReport,
    MetricsHistoryWindow,
    MetricsPayload,
    PowerProfileState,
    PowerProfileUpdate,
    StandaloneAgentRun,
    TelemetryPayload,
    WorkloadsPayload,
)
from nostromo_hq.routes import (
    AppModuleFacade,
    RouteFacade,
    register_audit_loops_routes,
    register_autopilot_routes,
    register_crew_and_timeline_routes,
    register_dependencies_routes,
    register_design_studio_routes,
    register_project_git_routes,
    register_quality_chain_routes,
    register_refactor_audit_routes,
    register_security_audit_routes,
    register_tickets_routes,
    register_uber_agent_routes,
    register_usage_quotas_routes,
    register_workspaces_routes,
)
from nostromo_hq.security import is_allowed_host, is_same_origin_mutation
from nostromo_hq.static_assets import (
    get_bundled_css,
    get_bundled_js,
    render_index_html,
)

logger = logging.getLogger(__name__)

# Explicit public exports (including collector shims patched by existing unit tests).
__all__ = [
    "DashboardSettings",
    "STATIC_DIR",
    "bump_ticket",
    "collect_app_commit",
    "collect_autopilot_status",
    "collect_containers",
    "collect_metrics",
    "collect_tickets_overview",
    "collect_workloads",
    "create_app",
    "remove_ticket_overnight",
    "set_ticket_overnight",
    "unbump_ticket",
]

STATIC_DIR = Path(__file__).resolve().parent / "static"

_ASSET_HASH_LENGTH = 8
_ASSET_HASH_LOCK = threading.Lock()
_ASSET_HASH_CACHE: dict[Path, tuple[int, int, str]] = {}
_STATIC_ASSET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("styles.css", re.compile(r"/static/styles\.css(?:\?v=[^\"'\s>]+)?")),
    ("app.js", re.compile(r"/static/app\.js(?:\?v=[^\"'\s>]+)?")),
)
_INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)
_OVERVIEW_CREW_SLOTS_RE = re.compile(
    r"<!--\s*@overview-crew-slots\s*-->.*?<!--\s*/@overview-crew-slots\s*-->",
    re.DOTALL,
)
_OVERVIEW_MAX_SLOTS_ATTR_RE = re.compile(
    r'(<div id="overview-active-crews-grid" class="overview-active-crews-grid" '
    r'data-max-slots=")\d+(")'
)


def _render_overview_crew_slot_skeletons(max_slots: int) -> str:
    """Render initial idle crew slot placeholders matching the active power profile."""
    clamped = max(1, min(int(max_slots), 8))
    cards = [
        (
            f'          <div class="overview-crew-slot-idle" data-crew-slot="Crew {idx}" '
            f'aria-label="Crew {idx}: Checking active crews">\n'
            '            <span class="overview-crew-slot-idle-dot" aria-hidden="true"></span>\n'
            '            <span class="overview-crew-slot-idle-text">'
            f"Crew {idx} · Checking…</span>\n"
            "          </div>"
        )
        for idx in range(1, clamped + 1)
    ]
    return "\n".join(cards)


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    for token in if_none_match.split(","):
        cleaned = token.strip()
        if cleaned == "*" or cleaned == etag or cleaned == f"W/{etag}":
            return True
    return False


def _bundled_static_response(
    request: Request,
    bundled: tuple[bytes, str] | None,
    *,
    media_type: str,
    not_found_detail: str,
) -> Response:
    if bundled is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    content, digest = bundled
    etag = f'"{digest}"'
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return Response(content=content, media_type=media_type, headers={"ETag": etag})


def _build_content_security_policy(static_dir: Path) -> str:
    """Build strict CSP allowing 'self' plus the SHA-256 hash of index.html's init script."""
    script_sources = ["'self'"]
    index_path = static_dir / "index.html"
    try:
        if index_path.is_file() and not index_path.is_symlink():
            html = index_path.read_text(encoding="utf-8")
            for match in _INLINE_SCRIPT_RE.finditer(html):
                digest = base64.b64encode(hashlib.sha256(match.group(1).encode("utf-8")).digest())
                script_sources.append(f"'sha256-{digest.decode('ascii')}'")
    except OSError:
        pass
    return (
        "default-src 'self'; "
        f"script-src {' '.join(script_sources)}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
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


def _render_index_html(static_dir: Path, *, max_crew_slots: int | None = None) -> str:
    """Load index.html (expanding partials) and inject content-hash ?v=<sha256[:8]>."""
    try:
        html = render_index_html(static_dir)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard index.html not found.",
        ) from exc
    if max_crew_slots is not None and max_crew_slots >= 1:
        clamped = max(1, min(int(max_crew_slots), 8))
        html = _OVERVIEW_MAX_SLOTS_ATTR_RE.sub(rf"\g<1>{clamped}\g<2>", html, count=1)
        slots_markup = _render_overview_crew_slot_skeletons(clamped)
        html = _OVERVIEW_CREW_SLOTS_RE.sub(slots_markup, html, count=1)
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
        security_audit_loop_manager.resume_interrupted_loops()
        refactor_audit_loop_manager.resume_interrupted_loops()
        quality_chain_manager.resume_interrupted_chains()
        try:
            yield
        finally:
            if sampler_task is not None:
                sampler_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sampler_task
            await uber_agent_manager.shutdown()
            quality_chain_manager.shutdown(preserve_for_resume=True)
            security_audit_loop_manager.shutdown(preserve_for_resume=True)
            refactor_audit_loop_manager.shutdown(preserve_for_resume=True)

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
    security_audit_loop_manager = SecurityAuditLoopManager(
        resolved_settings,
        security_audit_manager=security_audit_manager,
        crew_manager=crew_manager,
    )
    app.state.security_audit_loop_manager = security_audit_loop_manager
    refactor_audit_manager = RefactorAuditManager(resolved_settings)
    app.state.refactor_audit_manager = refactor_audit_manager
    refactor_audit_loop_manager = RefactorAuditLoopManager(
        resolved_settings,
        refactor_audit_manager=refactor_audit_manager,
        crew_manager=crew_manager,
    )
    app.state.refactor_audit_loop_manager = refactor_audit_loop_manager
    cve_researcher_manager = CveResearcherManager(resolved_settings)
    app.state.cve_researcher_manager = cve_researcher_manager
    quality_chain_manager = QualityChainManager(
        resolved_settings,
        refactor_loop_manager=refactor_audit_loop_manager,
        security_loop_manager=security_audit_loop_manager,
        cve_researcher_manager=cve_researcher_manager,
    )
    app.state.quality_chain_manager = quality_chain_manager

    def _collect_standalone_runs() -> list[StandaloneAgentRun]:
        return merge_standalone_runs(
            security_audit_manager.list_active_runs(),
            refactor_audit_manager.list_active_runs(include_proc_scan=False),
            security_audit_loop_manager.list_active_runs(),
            refactor_audit_loop_manager.list_active_runs(),
            cve_researcher_manager.list_active_runs(),
            quality_chain_manager.list_active_runs(),
        )

    app.state.list_standalone_runs = _collect_standalone_runs

    csp_header = _build_content_security_policy(STATIC_DIR)
    extra_allowed_hosts = frozenset(resolved_settings.allowed_hosts)

    def _apply_response_headers(response: Response, path: str) -> Response:
        if path == "/" or path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        if not path.startswith("/api/docs"):
            response.headers.setdefault("Content-Security-Policy", csp_header)
        return response

    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def _no_stale_static_cache(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        if not is_allowed_host(request.headers.get("host", ""), extra_allowed_hosts):
            return _apply_response_headers(
                Response(
                    status_code=status.HTTP_421_MISDIRECTED_REQUEST, content="Invalid Host header."
                ),
                path,
            )
        if not is_same_origin_mutation(request):
            return _apply_response_headers(
                Response(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content="Cross-origin state-changing request rejected.",
                ),
                path,
            )
        response = await call_next(request)
        return _apply_response_headers(response, path)

    @app.get("/static/app.js", include_in_schema=False)
    def serve_bundled_app_js(request: Request) -> Response:
        return _bundled_static_response(
            request,
            get_bundled_js(STATIC_DIR),
            media_type="application/javascript; charset=utf-8",
            not_found_detail="app.js not found.",
        )

    @app.get("/static/styles.css", include_in_schema=False)
    def serve_bundled_styles_css(request: Request) -> Response:
        return _bundled_static_response(
            request,
            get_bundled_css(STATIC_DIR),
            media_type="text/css; charset=utf-8",
            not_found_detail="styles.css not found.",
        )

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    else:
        logger.warning("Static asset directory not found: %s", STATIC_DIR)

    @app.get("/", include_in_schema=False)
    def serve_index() -> HTMLResponse:
        max_slots = load_power_profile(resolved_settings).max_crews
        return HTMLResponse(content=_render_index_html(STATIC_DIR, max_crew_slots=max_slots))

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

    facade: RouteFacade = AppModuleFacade(sys.modules[__name__])
    register_workspaces_routes(
        app,
        settings=resolved_settings,
        facade=facade,
    )
    register_design_studio_routes(
        app,
        settings=resolved_settings,
        design_chat_runner=design_chat_runner,
        design_chat_timeout_seconds=design_chat_timeout_seconds,
    )
    register_project_git_routes(
        app,
        settings=resolved_settings,
    )
    register_security_audit_routes(
        app,
        settings=resolved_settings,
        facade=facade,
    )
    register_refactor_audit_routes(
        app,
        settings=resolved_settings,
        facade=facade,
    )
    register_audit_loops_routes(
        app,
        settings=resolved_settings,
    )
    register_tickets_routes(
        app,
        settings=resolved_settings,
        facade=facade,
    )
    register_crew_and_timeline_routes(
        app,
        settings=resolved_settings,
        facade=facade,
    )
    register_autopilot_routes(
        app,
        settings=resolved_settings,
        facade=facade,
    )
    register_uber_agent_routes(app)
    register_dependencies_routes(
        app,
        settings=resolved_settings,
    )
    register_quality_chain_routes(app)
    register_usage_quotas_routes(
        app,
        settings=resolved_settings,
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
            crew.standalone_runs = _collect_standalone_runs()
            resources, host_total_mib = collect_agent_resources(resolved_settings, crew.runs)
            payload.agent_resources = resources
            payload.host_memory_total_mib = host_total_mib
        return payload

    @app.get("/api/containers", response_model=ContainersSnapshot)
    def get_containers() -> ContainersSnapshot:
        return collect_containers(resolved_settings)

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
        crew.standalone_runs = _collect_standalone_runs()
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
        audit_loops = collect_audit_loops(
            resolved_settings,
            security_loop_manager=security_audit_loop_manager,
            refactor_loop_manager=refactor_audit_loop_manager,
            crew_runs=crew.runs,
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
            audit_loops=audit_loops,
        )

    return app
