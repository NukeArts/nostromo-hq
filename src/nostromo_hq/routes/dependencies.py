"""Dedicated FastAPI routes for External Libraries SBOM & Supply-Chain CVE Researcher."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, HTTPException, Query, Response

from nostromo_hq.collectors.cve_researcher import CveResearcherError, CveResearcherManager
from nostromo_hq.collectors.cve_watchdog import remediate_version_drift
from nostromo_hq.collectors.dependencies import (
    DependenciesError,
    build_cyclonedx_sbom,
    build_dependencies_csv,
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


def register_dependencies_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: Any,
) -> None:
    """Register dependency inventory, SBOM export, and Supply-Chain CVE Researcher endpoints."""

    @app.get("/api/dependencies", response_model=DependenciesPayload)
    def get_dependencies(
        project: str | None = Query(
            default=None,
            description="Optional workspace project name to filter dependency inventory",
        ),
    ) -> DependenciesPayload:
        try:
            payload = facade.collect_dependencies(settings, project=project)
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

    @app.get("/api/dependencies/export")
    def export_dependencies_sbom(
        format: Literal["cyclonedx", "csv"] = Query(
            default="cyclonedx",
            description="SBOM export format: cyclonedx (JSON 1.5) or csv (RFC-4180)",
        ),
        project: str | None = Query(
            default=None,
            description="Optional workspace project name filter",
        ),
        ecosystem: str | None = Query(
            default=None,
            description="Optional ecosystem filter (pypi, npm, go, crates, maven, containers, cdn)",
        ),
        direct_only: bool = Query(default=False, description="Include only direct dependencies"),
        drift_only: bool = Query(
            default=False,
            description="Include only packages with version drift",
        ),
        q: str | None = Query(default=None, description="Optional search substring filter"),
    ) -> Response:
        try:
            cleaned_project = (
                project.strip() if isinstance(project, str) and project.strip() else None
            )
            if cleaned_project is not None:
                if not _PROJECT_NAME_RE.match(cleaned_project):
                    raise DependenciesError(400, "Invalid project name.")
                payload = facade.collect_dependencies(settings, project=None)
                if not any(p.project == cleaned_project for p in payload.projects):
                    raise DependenciesError(404, f"Project '{cleaned_project}' not found.")
            else:
                payload = facade.collect_dependencies(settings, project=None)
            filtered = filter_dependencies_payload(
                payload,
                project=cleaned_project,
                ecosystem=ecosystem,
                direct_only=direct_only,
                drift_only=drift_only,
                query=q,
            )
        except DependenciesError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        scope_slug = sanitize_download_filename(filtered.project_filter or "fleet")
        if format == "csv":
            csv_body = build_dependencies_csv(filtered)
            filename = sanitize_download_filename(f"nostromo-sbom-{scope_slug}.csv")
            return Response(
                content=csv_body,
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store",
                },
            )

        sbom_doc = build_cyclonedx_sbom(filtered)
        json_body = json.dumps(sbom_doc, indent=2) + "\n"
        filename = sanitize_download_filename(f"nostromo-sbom-{scope_slug}.cdx.json")
        return Response(
            content=json_body,
            media_type="application/vnd.cyclonedx+json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    def _handle_get_cve_status() -> CveResearcherStatusPayload:
        return _get_cve_manager(app, settings).get_status()

    @app.get("/api/dependencies/cve-status", response_model=CveResearcherStatusPayload)
    def get_cve_status() -> CveResearcherStatusPayload:
        return _handle_get_cve_status()

    @app.get("/api/dependencies/cve-report", response_model=CveResearcherStatusPayload)
    def get_cve_report() -> CveResearcherStatusPayload:
        return _handle_get_cve_status()

    def _handle_start_cve_scan(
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

    @app.post("/api/dependencies/cve-scan", response_model=CveResearcherStatusPayload)
    def start_cve_scan(
        payload: Annotated[CveScanRequest | None, Body()] = None,
    ) -> CveResearcherStatusPayload:
        return _handle_start_cve_scan(payload)

    @app.post("/api/dependencies/cve-check", response_model=CveResearcherStatusPayload)
    def start_cve_check(
        payload: Annotated[CveScanRequest | None, Body()] = None,
    ) -> CveResearcherStatusPayload:
        return _handle_start_cve_scan(payload)

    def _handle_create_cve_tickets(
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

    @app.post("/api/dependencies/cve-ticket", response_model=CveTicketCreateResponse)
    def create_cve_ticket(
        payload: Annotated[CveTicketCreateRequest | None, Body()] = None,
    ) -> CveTicketCreateResponse:
        return _handle_create_cve_tickets(payload)

    @app.post("/api/dependencies/create-tickets", response_model=CveTicketCreateResponse)
    def create_cve_tickets_alias(
        payload: Annotated[CveTicketCreateRequest | None, Body()] = None,
    ) -> CveTicketCreateResponse:
        return _handle_create_cve_tickets(payload)

    @app.post("/api/dependencies/cve-schedule", response_model=CveWatchdogSchedule)
    def update_cve_schedule(
        payload: CveWatchdogUpdateRequest,
    ) -> CveWatchdogSchedule:
        cve_mgr = _get_cve_manager(app, settings)
        return cve_mgr.update_schedule(payload)

    @app.post("/api/dependencies/remediate-drift", response_model=DriftRemediateResponse)
    def post_remediate_drift(
        payload: DriftRemediateRequest,
    ) -> DriftRemediateResponse:
        try:
            return remediate_version_drift(settings, payload)
        except DependenciesError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
