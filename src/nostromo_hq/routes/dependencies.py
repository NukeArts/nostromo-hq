"""Dedicated FastAPI routes for External Libraries SBOM & Supply-Chain CVE Researcher."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import Body, FastAPI, HTTPException, Query, Response

from nostromo_hq.collectors.cve_researcher import CveResearcherError, CveResearcherManager
from nostromo_hq.collectors.cve_watchdog import remediate_version_drift
from nostromo_hq.collectors.dependencies import (
    DependenciesError,
    build_cyclonedx_sbom,
    build_dependencies_csv,
    collect_dependencies,
    filter_dependencies_payload,
)
from nostromo_hq.collectors.workspaces_meta import _PROJECT_NAME_RE
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.cve_researcher import (
    CveResearcherStatusPayload,
    CveScanRequest,
    CveTicketCreateRequest,
    CveTicketCreateResponse,
    CveWatchdogSchedule,
    CveWatchdogUpdateRequest,
    DriftRemediateRequest,
    DriftRemediateResponse,
)
from nostromo_hq.models.dependencies import DependenciesPayload
from nostromo_hq.routes.http_utils import sanitize_download_filename


def _get_cve_manager(app: FastAPI, settings: DashboardSettings) -> CveResearcherManager:
    mgr = getattr(app.state, "cve_researcher_manager", None)
    if isinstance(mgr, CveResearcherManager):
        return mgr
    mgr = CveResearcherManager(settings)
    app.state.cve_researcher_manager = mgr
    return mgr


def _validate_optional_project(project: str | None) -> str | None:
    if project is None:
        return None
    cleaned = project.strip()
    if not cleaned:
        return None
    if not _PROJECT_NAME_RE.match(cleaned):
        raise HTTPException(status_code=400, detail="Invalid project name.")
    return cleaned


def _handle_get_dependencies(
    app: FastAPI,
    settings: DashboardSettings,
    project: str | None,
) -> DependenciesPayload:
    try:
        payload = collect_dependencies(settings, project=project)
    except DependenciesError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.status == "ok":
        cve_mgr = _get_cve_manager(app, settings)
        if payload.project_filter:
            cve_status = cve_mgr.get_status()
            payload.summary.advisory_count = sum(
                1 for f in cve_status.findings if payload.project_filter in f.projects
            )
        else:
            payload.summary.advisory_count = cve_mgr.get_advisory_count()
    return payload


def _handle_export_dependencies_sbom(
    settings: DashboardSettings,
    *,
    export_format: Literal["cyclonedx", "csv"],
    project: str | None,
    ecosystem: str | None,
    direct_only: bool,
    drift_only: bool,
    query: str | None,
) -> Response:
    try:
        cleaned_project = project.strip() if isinstance(project, str) and project.strip() else None
        if cleaned_project is not None and not _PROJECT_NAME_RE.match(cleaned_project):
            raise DependenciesError(400, "Invalid project name.")
        payload = collect_dependencies(settings, project=None)
        if cleaned_project is not None and not any(
            p.project == cleaned_project for p in payload.projects
        ):
            raise DependenciesError(404, f"Project '{cleaned_project}' not found.")
        filtered = filter_dependencies_payload(
            payload,
            project=cleaned_project,
            ecosystem=ecosystem,
            direct_only=direct_only,
            drift_only=drift_only,
            query=query,
        )
    except DependenciesError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    scope_slug = sanitize_download_filename(filtered.project_filter or "fleet")
    if export_format == "csv":
        body = build_dependencies_csv(filtered)
        filename = sanitize_download_filename(f"nostromo-sbom-{scope_slug}.csv")
        media_type = "text/csv; charset=utf-8"
    else:
        body = json.dumps(build_cyclonedx_sbom(filtered), indent=2) + "\n"
        filename = sanitize_download_filename(f"nostromo-sbom-{scope_slug}.cdx.json")
        media_type = "application/vnd.cyclonedx+json; charset=utf-8"

    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


def _handle_start_cve_scan(
    app: FastAPI,
    settings: DashboardSettings,
    payload: CveScanRequest | None,
) -> CveResearcherStatusPayload:
    req = payload or CveScanRequest()
    cleaned_project = _validate_optional_project(req.project)
    cve_mgr = _get_cve_manager(app, settings)
    try:
        return cve_mgr.start_scan(
            trigger=req.trigger,
            project=cleaned_project,
            force_refresh=req.force_refresh,
        )
    except CveResearcherError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _handle_create_cve_tickets(
    app: FastAPI,
    settings: DashboardSettings,
    payload: CveTicketCreateRequest | None,
) -> CveTicketCreateResponse:
    req = payload or CveTicketCreateRequest()
    cleaned_project = _validate_optional_project(req.project)
    cve_mgr = _get_cve_manager(app, settings)
    return cve_mgr.create_tickets(
        finding_ids=req.finding_ids,
        project=cleaned_project,
        overnight=req.overnight,
    )


def _handle_remediate_drift(
    settings: DashboardSettings,
    payload: DriftRemediateRequest,
) -> DriftRemediateResponse:
    try:
        return remediate_version_drift(settings, payload)
    except DependenciesError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def register_dependencies_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
) -> None:
    """Register dependency inventory, SBOM export, and Supply-Chain CVE Researcher endpoints."""

    @app.get("/api/dependencies", response_model=DependenciesPayload)
    def get_dependencies(
        project: str | None = Query(default=None, description="Optional workspace project filter"),
    ) -> DependenciesPayload:
        return _handle_get_dependencies(app, settings, project)

    @app.get("/api/dependencies/export")
    def export_dependencies_sbom(
        format: Literal["cyclonedx", "csv"] = Query(default="cyclonedx"),
        project: str | None = Query(default=None),
        ecosystem: str | None = Query(default=None),
        direct_only: bool = Query(default=False),
        drift_only: bool = Query(default=False),
        q: str | None = Query(default=None),
    ) -> Response:
        return _handle_export_dependencies_sbom(
            settings,
            export_format=format,
            project=project,
            ecosystem=ecosystem,
            direct_only=direct_only,
            drift_only=drift_only,
            query=q,
        )

    @app.get("/api/dependencies/cve-status", response_model=CveResearcherStatusPayload)
    @app.get("/api/dependencies/cve-report", response_model=CveResearcherStatusPayload)
    def get_cve_status() -> CveResearcherStatusPayload:
        return _get_cve_manager(app, settings).get_status()

    @app.post("/api/dependencies/cve-scan", response_model=CveResearcherStatusPayload)
    @app.post("/api/dependencies/cve-check", response_model=CveResearcherStatusPayload)
    def start_cve_scan(
        payload: Annotated[CveScanRequest | None, Body()] = None,
    ) -> CveResearcherStatusPayload:
        return _handle_start_cve_scan(app, settings, payload)

    @app.post("/api/dependencies/cve-ticket", response_model=CveTicketCreateResponse)
    @app.post("/api/dependencies/create-tickets", response_model=CveTicketCreateResponse)
    def create_cve_ticket(
        payload: Annotated[CveTicketCreateRequest | None, Body()] = None,
    ) -> CveTicketCreateResponse:
        return _handle_create_cve_tickets(app, settings, payload)

    @app.post("/api/dependencies/cve-schedule", response_model=CveWatchdogSchedule)
    def update_cve_schedule(payload: CveWatchdogUpdateRequest) -> CveWatchdogSchedule:
        return _get_cve_manager(app, settings).update_schedule(payload)

    @app.post("/api/dependencies/remediate-drift", response_model=DriftRemediateResponse)
    def post_remediate_drift(payload: DriftRemediateRequest) -> DriftRemediateResponse:
        return _handle_remediate_drift(settings, payload)
