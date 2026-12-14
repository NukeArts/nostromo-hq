"""Dedicated FastAPI routes for External Libraries & Supply-Chain Inventory (SBOM)."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Response

from nostromo_hq.collectors.dependencies import (
    DependenciesError,
    build_cyclonedx_sbom,
    build_dependencies_csv,
    filter_dependencies_payload,
)
from nostromo_hq.collectors.workspaces_meta import _PROJECT_NAME_RE
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.dependencies import DependenciesPayload
from nostromo_hq.routes.http_utils import sanitize_download_filename


def register_dependencies_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: Any,
) -> None:
    """Register read-only dependency inventory and SBOM export endpoints."""

    @app.get("/api/dependencies", response_model=DependenciesPayload)
    def get_dependencies(
        project: str | None = Query(
            default=None,
            description="Optional workspace project name to filter dependency inventory",
        ),
    ) -> DependenciesPayload:
        try:
            return facade.collect_dependencies(settings, project=project)
        except DependenciesError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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
