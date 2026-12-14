"""FastAPI routes for the commit-aware Outer Quality Chain (TKT-0144)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Body, FastAPI, HTTPException

from nostromo_hq.collectors.quality_chain import QualityChainError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.quality_chain import (
    QualityChainItem,
    QualityChainOvernightRequest,
    QualityChainOvernightResponse,
    QualityChainsPayload,
    QualityChainStartRequest,
)


def register_quality_chain_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,  # noqa: ARG001
    facade: Any,  # noqa: ARG001
) -> None:
    """Register GET /api/quality-chains and project chain start/stop/overnight routes."""
    quality_chain_manager = app.state.quality_chain_manager

    @app.get("/api/quality-chains", response_model=QualityChainsPayload)
    def get_quality_chains() -> QualityChainsPayload:
        return quality_chain_manager.list_chains()

    @app.post(
        "/api/projects/{project}/quality-chain/start",
        response_model=QualityChainItem,
    )
    def start_project_quality_chain(
        project: str,
        payload: Annotated[QualityChainStartRequest | None, Body()] = None,
    ) -> QualityChainItem:
        req = payload or QualityChainStartRequest()
        try:
            return quality_chain_manager.start_chain(
                project,
                force=req.force,
                trigger=req.trigger,
                target_severity=req.target_severity,
                max_rounds=req.max_rounds,
            )
        except QualityChainError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/projects/{project}/quality-chain/stop",
        response_model=QualityChainItem,
    )
    def stop_project_quality_chain(project: str) -> QualityChainItem:
        try:
            return quality_chain_manager.stop_chain(project)
        except QualityChainError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        "/api/quality-chains/run-overnight",
        response_model=QualityChainOvernightResponse,
    )
    def run_overnight_quality_chains(
        payload: Annotated[QualityChainOvernightRequest | None, Body()] = None,
    ) -> QualityChainOvernightResponse:
        req = payload or QualityChainOvernightRequest()
        return quality_chain_manager.trigger_overnight_chains(
            max_concurrent=req.max_concurrent,
            force=req.force,
        )
