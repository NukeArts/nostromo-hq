"""FastAPI application and read-only routes for nostromo-hq."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import os
import re
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from nostromo_hq.auth_routes import register_auth_routes
from nostromo_hq.collectors import (
    DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS,
    CollectorError,
    CrewManager,
    DesignChatRunner,
    DesignConceptRunner,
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
from nostromo_hq.collectors.quota_history import QUOTA_SAMPLE_INTERVAL_SEC
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import (
    SecurityAuditLoopManager,
    merge_standalone_runs,
)
from nostromo_hq.collectors.uber_agent import UberAgentRunner
from nostromo_hq.collectors.usage_quotas import sample_usage_quota_history
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import HealthResponse, StandaloneAgentRun
from nostromo_hq.routes import (
    AppModuleFacade,
    RouteFacade,
    register_audit_loops_routes,
    register_autopilot_routes,
    register_crew_and_timeline_routes,
    register_dashboard_routes,
    register_dependencies_routes,
    register_design_studio_routes,
    register_info_guide_routes,
    register_metrics_routes,
    register_project_git_routes,
    register_quality_chain_routes,
    register_refactor_audit_routes,
    register_security_audit_routes,
    register_tickets_routes,
    register_uber_agent_routes,
    register_usage_quotas_routes,
    register_workspaces_routes,
)
from nostromo_hq.routes.http_utils import BoundedAPIRoute
from nostromo_hq.security import (
    MIN_AUTH_TOKEN_LEN,
    SESSION_COOKIE_NAME,
    AuthRateLimiter,
    get_client_ip,
    is_allowed_host,
    is_auth_exempt_request,
    is_authorized_request,
    is_loopback_host,
    is_placeholder_token,
    is_same_origin_mutation,
    is_valid_session,
    normalize_auth_token,
    rate_limited_response,
)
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
    "collect_agent_resources",
    "collect_agents",
    "collect_app_commit",
    "collect_audit_loops",
    "collect_autopilot_status",
    "collect_containers",
    "collect_metrics",
    "collect_telemetry",
    "collect_tickets_overview",
    "collect_workloads",
    "collect_workspaces",
    "create_app",
    "enforce_bind_security",
    "load_power_profile",
    "remove_ticket_overnight",
    "save_power_profile",
    "set_ticket_overnight",
    "unbump_ticket",
]

STATIC_DIR = Path(__file__).resolve().parent / "static"

_INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)
# Pinned swagger-ui-dist@5.36.0 vendored under static/vendor/swagger-ui/ (TKT-0373).
_SWAGGER_VENDOR_PREFIX = "/static/vendor/swagger-ui"
_SWAGGER_JS = f"{_SWAGGER_VENDOR_PREFIX}/swagger-ui-bundle.js"
_SWAGGER_CSS = f"{_SWAGGER_VENDOR_PREFIX}/swagger-ui.css"
_OVERVIEW_CREW_SLOTS_RE = re.compile(
    r"<!--\s*@overview-crew-slots\s*-->.*?<!--\s*/@overview-crew-slots\s*-->",
    re.DOTALL,
)
_OVERVIEW_MAX_SLOTS_ATTR_RE = re.compile(
    r'(<div id="overview-active-crews-grid" class="overview-active-crews-grid hidden" '
    r'data-max-slots=")\d+(")'
)


def _render_overview_crew_slot_skeletons(max_slots: int) -> str:
    """Render the initial crew grid content.

    Idle slots are summarised in one compact line (see ``overview-idle-slots-line``),
    so no per-slot placeholder cards are rendered; ``max_slots`` only feeds the
    ``data-max-slots`` attribute.
    """
    del max_slots
    return ""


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


def _inline_script_hashes(html: str) -> list[str]:
    sources = []
    for match in _INLINE_SCRIPT_RE.finditer(html):
        digest = base64.b64encode(hashlib.sha256(match.group(1).encode("utf-8")).digest())
        sources.append(f"'sha256-{digest.decode('ascii')}'")
    return sources


def _build_content_security_policy(static_dir: Path) -> str:
    """Build strict CSP allowing 'self' plus the SHA-256 hash of index.html's init script."""
    script_sources = ["'self'"]
    index_path = static_dir / "index.html"
    try:
        if index_path.is_file() and not index_path.is_symlink():
            html = index_path.read_text(encoding="utf-8")
            script_sources.extend(_inline_script_hashes(html))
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


async def _swagger_ui_html(request: Request) -> HTMLResponse:
    """Keep the Swagger asset permissions on the generated documentation page alone."""
    response = get_swagger_ui_html(
        openapi_url=request.url_for("openapi").path,
        title=f"{request.app.title} - Swagger UI",
        swagger_js_url=_SWAGGER_JS,
        swagger_css_url=_SWAGGER_CSS,
        swagger_favicon_url="/favicon.ico",
    )
    hashes = _inline_script_hashes(response.body.decode("utf-8"))
    script_sources = ["'self'", *hashes]
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; "
        f"script-src {' '.join(script_sources)}; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "object-src 'none'; "
        "form-action 'self'"
    )
    return response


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


def _wire_managers(
    app: FastAPI,
    settings: DashboardSettings,
    *,
    uber_agent_runner: UberAgentRunner | None,
) -> None:
    """Instantiate domain managers and attach them to ``app.state``."""
    crew_manager = CrewManager(settings)
    uber_agent_manager = UberAgentManager(settings, runner=uber_agent_runner)
    metrics_history = MetricsHistoryStore(settings.metrics_history_db, min_record_gap_sec=15.0)
    security_audit_manager = SecurityAuditManager(settings)
    security_audit_loop_manager = SecurityAuditLoopManager(
        settings,
        security_audit_manager=security_audit_manager,
        crew_manager=crew_manager,
    )
    refactor_audit_manager = RefactorAuditManager(settings)
    refactor_audit_loop_manager = RefactorAuditLoopManager(
        settings,
        refactor_audit_manager=refactor_audit_manager,
        crew_manager=crew_manager,
    )
    cve_researcher_manager = CveResearcherManager(settings)
    quality_chain_manager = QualityChainManager(
        settings,
        refactor_loop_manager=refactor_audit_loop_manager,
        security_loop_manager=security_audit_loop_manager,
        cve_researcher_manager=cve_researcher_manager,
    )

    def _collect_standalone_runs() -> list[StandaloneAgentRun]:
        return merge_standalone_runs(
            security_audit_manager.list_active_runs(),
            refactor_audit_manager.list_active_runs(include_proc_scan=False),
            security_audit_loop_manager.list_active_runs(),
            refactor_audit_loop_manager.list_active_runs(),
            cve_researcher_manager.list_active_runs(),
            quality_chain_manager.list_active_runs(),
        )

    app.state.settings = settings
    app.state.crew_manager = crew_manager
    app.state.uber_agent_manager = uber_agent_manager
    app.state.metrics_history = metrics_history
    app.state.security_audit_manager = security_audit_manager
    app.state.security_audit_loop_manager = security_audit_loop_manager
    app.state.refactor_audit_manager = refactor_audit_manager
    app.state.refactor_audit_loop_manager = refactor_audit_loop_manager
    app.state.cve_researcher_manager = cve_researcher_manager
    app.state.quality_chain_manager = quality_chain_manager
    app.state.list_standalone_runs = _collect_standalone_runs


def _build_lifespan(
    settings: DashboardSettings,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build FastAPI lifespan managing the metrics sampler and background loops."""

    async def _metrics_sampler_loop(app: FastAPI) -> None:
        interval = settings.metrics_sample_interval_sec
        if interval <= 0:
            return
        while True:
            await asyncio.sleep(interval)
            try:
                snap = await asyncio.to_thread(collect_metrics, settings)
                if snap.status == "ok":
                    await asyncio.to_thread(app.state.metrics_history.record, snap)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Background metrics history sampler error: %s", exc)

    async def _quota_sampler_loop(app: FastAPI) -> None:
        while True:
            await asyncio.sleep(QUOTA_SAMPLE_INTERVAL_SEC)
            try:
                await asyncio.to_thread(
                    sample_usage_quota_history, settings, app.state.metrics_history
                )
            except Exception:
                logger.warning("Background quota history sampler failed", exc_info=True)

    @asynccontextmanager
    async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
        sampler_tasks = []
        if settings.metrics_sample_interval_sec > 0:
            sampler_tasks = [
                asyncio.create_task(_metrics_sampler_loop(app)),
                asyncio.create_task(_quota_sampler_loop(app)),
            ]
        app.state.security_audit_loop_manager.resume_interrupted_loops()
        app.state.refactor_audit_loop_manager.resume_interrupted_loops()
        app.state.quality_chain_manager.resume_interrupted_chains()
        try:
            yield
        finally:
            for task in sampler_tasks:
                task.cancel()
            for task in sampler_tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await app.state.uber_agent_manager.shutdown()
            app.state.quality_chain_manager.shutdown(preserve_for_resume=True)
            app.state.security_audit_loop_manager.shutdown(preserve_for_resume=True)
            app.state.refactor_audit_loop_manager.shutdown(preserve_for_resume=True)

    return _lifespan


def enforce_bind_security(settings: DashboardSettings) -> None:
    """Reject placeholder tokens and enforce token/TLS rules at startup."""
    if is_placeholder_token(settings.auth_token):
        logger.error(
            "Refusing to start nostromo-hq with a placeholder NOSTROMO_HQ_AUTH_TOKEN. "
            "Generate a unique secret token (e.g. "
            'python3 -c "import secrets; print(secrets.token_urlsafe(32))").'
        )
        raise SystemExit(2)

    token = normalize_auth_token(settings.auth_token)
    loopback = is_loopback_host(settings.host)
    local_dev = loopback and settings.allow_insecure_bind and not settings.proxy_headers

    if (token is None or len(token) < MIN_AUTH_TOKEN_LEN) and not local_dev:
        logger.error(
            "NOSTROMO_HQ_AUTH_TOKEN must contain at least %d characters.",
            MIN_AUTH_TOKEN_LEN,
        )
        raise SystemExit(2)
    if token is None or len(token) < MIN_AUTH_TOKEN_LEN:
        logger.warning(
            "SECURITY WARNING: Starting nostromo-hq on loopback host %r without a valid "
            "%d-character NOSTROMO_HQ_AUTH_TOKEN because NOSTROMO_HQ_ALLOW_INSECURE_BIND is "
            "enabled (local-dev mode only; never expose behind a reverse proxy).",
            settings.host,
            MIN_AUTH_TOKEN_LEN,
        )
    if not loopback and not settings.tls_enabled:
        if settings.allow_insecure_bind:
            logger.warning(
                "SECURITY WARNING: Binding nostromo-hq to non-loopback host %r over plaintext "
                "HTTP without TLS because NOSTROMO_HQ_ALLOW_INSECURE_BIND is enabled. "
                "Configure --ssl-certfile and --ssl-keyfile or bind to a loopback address "
                "behind an HTTPS reverse proxy (e.g. tailscale serve, Caddy, or Nginx).",
                settings.host,
            )
        else:
            logger.error(
                "Refusing to start nostromo-hq on non-loopback host %r over plaintext HTTP "
                "without TLS configured. Non-loopback listeners require --ssl-certfile and "
                "--ssl-keyfile, or a loopback address (127.0.0.1, ::1, localhost) behind an "
                "HTTPS reverse proxy (e.g. tailscale serve, Caddy, or Nginx). Set "
                "NOSTROMO_HQ_ALLOW_INSECURE_BIND=1 for an explicit dev-only override.",
                settings.host,
            )
            raise SystemExit(2)


def _configure_middleware(app: FastAPI, settings: DashboardSettings) -> None:
    """Attach GZip compression, Host/same-origin/auth guards, and security response headers."""
    csp_header = _build_content_security_policy(STATIC_DIR)
    extra_allowed_hosts = frozenset(settings.allowed_hosts)
    expected_auth_token = normalize_auth_token(settings.auth_token)
    app.state.auth_rate_limiter = AuthRateLimiter()
    app.state.session_login_rate_limiter = AuthRateLimiter()

    def _apply_response_headers(response: Response, path: str) -> Response:
        if path in {"/", "/agent-specs"} or path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        response.headers.setdefault("Content-Security-Policy", csp_header)
        return response

    def _unauthenticated_response(request: Request, path: str) -> Response:
        if (
            request.method == "GET"
            and not path.startswith("/api/")
            and not path.startswith("/static/")
            and "text/html" in (request.headers.get("accept") or "").lower()
        ):
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        return Response(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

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
                    status_code=status.HTTP_421_MISDIRECTED_REQUEST,
                    content="Invalid Host header.",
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
        if expected_auth_token is not None and not is_auth_exempt_request(request):
            has_auth_header = "authorization" in request.headers
            cookie = request.cookies.get(SESSION_COOKIE_NAME)
            if not has_auth_header and cookie and is_valid_session(cookie, expected_auth_token):
                response = await call_next(request)
                return _apply_response_headers(response, path)

            client_ip = get_client_ip(request)
            if not has_auth_header and not cookie:
                logger.warning(
                    "Authentication failed from %s to %s (status=%d)",
                    client_ip,
                    path,
                    status.HTTP_401_UNAUTHORIZED,
                )
                return _apply_response_headers(_unauthenticated_response(request, path), path)

            limiter: AuthRateLimiter = app.state.auth_rate_limiter
            authorized, retry_after = limiter.check_attempt(
                client_ip,
                lambda: is_authorized_request(request, expected_auth_token),
            )
            if retry_after is not None:
                logger.warning(
                    "Rate-limited authentication request from %s to %s "
                    "(status=%d, retry_after=%ds)",
                    client_ip,
                    path,
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    retry_after,
                )
                return _apply_response_headers(rate_limited_response(retry_after), path)
            if not authorized:
                logger.warning(
                    "Authentication failed from %s to %s (status=%d)",
                    client_ip,
                    path,
                    status.HTTP_401_UNAUTHORIZED,
                )
                return _apply_response_headers(_unauthenticated_response(request, path), path)
        response = await call_next(request)
        return _apply_response_headers(response, path)


def _register_static_and_health_routes(
    app: FastAPI,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register bundled static assets, index page, favicon, and /api/health."""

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
        max_slots = facade.load_power_profile(settings).max_crews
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
            git_commit=facade.collect_app_commit(settings),
        )


def create_app(
    settings: DashboardSettings | None = None,
    *,
    uber_agent_runner: UberAgentRunner | None = None,
    design_chat_runner: DesignChatRunner | None = None,
    design_chat_timeout_seconds: float = DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    design_concept_runner: DesignConceptRunner | None = None,
    design_concept_timeout_seconds: float = DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS,
) -> FastAPI:
    """Create and configure the nostromo-hq FastAPI application."""
    resolved_settings = settings or DashboardSettings.from_env()
    enforce_bind_security(resolved_settings)
    enable_docs = os.getenv("NOSTROMO_HQ_ENABLE_DOCS", "").strip().lower() in {"1", "true", "yes"}
    app = FastAPI(
        title="nostromo-hq",
        description="Local operational dashboard and Uber Agent interface for the nostromo host",
        version="0.1.0",
        docs_url=None,
        openapi_url="/openapi.json" if enable_docs else None,
        redoc_url=None,
        lifespan=_build_lifespan(resolved_settings),
    )
    app.router.route_class = BoundedAPIRoute
    if enable_docs:
        app.add_route("/api/docs", _swagger_ui_html, include_in_schema=False)

    @app.exception_handler(CollectorError)
    async def _handle_collector_error(_request: Request, exc: CollectorError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    _wire_managers(app, resolved_settings, uber_agent_runner=uber_agent_runner)
    _configure_middleware(app, resolved_settings)

    facade: RouteFacade = AppModuleFacade(sys.modules[__name__])
    _register_static_and_health_routes(app, resolved_settings, facade)
    register_auth_routes(app, settings=resolved_settings)
    register_metrics_routes(app, settings=resolved_settings, facade=facade)
    register_workspaces_routes(app, settings=resolved_settings, facade=facade)
    register_design_studio_routes(
        app,
        settings=resolved_settings,
        design_chat_runner=design_chat_runner,
        design_chat_timeout_seconds=design_chat_timeout_seconds,
        design_concept_runner=design_concept_runner,
        design_concept_timeout_seconds=design_concept_timeout_seconds,
    )
    register_project_git_routes(app, settings=resolved_settings)
    register_security_audit_routes(app, settings=resolved_settings, facade=facade)
    register_refactor_audit_routes(app, settings=resolved_settings, facade=facade)
    register_audit_loops_routes(app, settings=resolved_settings)
    register_tickets_routes(app, settings=resolved_settings, facade=facade)
    register_crew_and_timeline_routes(app, settings=resolved_settings, facade=facade)
    register_autopilot_routes(app, settings=resolved_settings, facade=facade)
    register_uber_agent_routes(app)
    register_dependencies_routes(app, settings=resolved_settings)
    register_quality_chain_routes(app)
    register_usage_quotas_routes(app, settings=resolved_settings)
    register_info_guide_routes(app, settings=resolved_settings, static_dir=STATIC_DIR)
    register_dashboard_routes(app, settings=resolved_settings, facade=facade)
    return app
