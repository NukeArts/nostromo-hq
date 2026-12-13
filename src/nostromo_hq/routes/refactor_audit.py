"""Dedicated FastAPI routes for standalone Refactor Audit and Refactor Until Clean loops."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request

from nostromo_hq.collectors.refactor_audit import RefactorAuditError
from nostromo_hq.config import DashboardSettings


def register_refactor_audit_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: Any,
) -> None:
    """Register the 7 Refactor Audit and Refactor Until Clean loop endpoints."""
    crew_manager = app.state.crew_manager
    refactor_audit_manager = app.state.refactor_audit_manager
    refactor_audit_loop_manager = app.state.refactor_audit_loop_manager

    @app.get("/api/projects/{project_name}/refactor-audit")
    def get_project_refactor_audit_status(project_name: str) -> dict[str, object]:
        try:
            return refactor_audit_manager.get_status(project_name)
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/refactor-audit")
    async def post_project_refactor_audit(
        project_name: str,
        request: Request,
    ) -> dict[str, object]:
        file_tickets = False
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
                    detail="Refactor audit payload must be a JSON object.",
                )
            if "file_tickets" in body and body["file_tickets"] is not None:
                if not isinstance(body["file_tickets"], bool):
                    raise HTTPException(
                        status_code=400,
                        detail="file_tickets must be a boolean.",
                    )
                file_tickets = body["file_tickets"]
        if refactor_audit_loop_manager.is_running(project_name):
            raise HTTPException(
                status_code=409,
                detail=f"A refactor loop is already running for '{project_name}'.",
            )
        try:
            return refactor_audit_manager.start_audit(project_name, file_tickets=file_tickets)
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/refactor-audit/report")
    def get_project_refactor_audit_report(project_name: str) -> dict[str, object]:
        existing_tickets: list[object] = []
        try:
            overview = facade.collect_tickets_overview(settings)
            if overview.status == "ok":
                existing_tickets = list(overview.tickets)
        except Exception:
            existing_tickets = []
        try:
            return refactor_audit_manager.get_report(
                project_name,
                existing_tickets=existing_tickets,
            )
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/refactor-audit/fix")
    async def post_project_refactor_audit_fix(
        project_name: str,
        request: Request,
    ) -> dict[str, object]:
        finding_ids: list[str] = []
        all_high_plus = False
        scope: str | None = None
        start_crew = False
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
                    detail="Refactor audit fix payload must be a JSON object.",
                )
            raw_ids = body.get("finding_ids")
            if raw_ids is not None:
                if not isinstance(raw_ids, list):
                    raise HTTPException(status_code=400, detail="finding_ids must be a list.")
                finding_ids = [str(item).strip() for item in raw_ids if str(item).strip()]
            if "all_high_plus" in body and body["all_high_plus"] is not None:
                if not isinstance(body["all_high_plus"], bool):
                    raise HTTPException(status_code=400, detail="all_high_plus must be a boolean.")
                all_high_plus = body["all_high_plus"]
            raw_scope = body.get("scope")
            if raw_scope is not None:
                if not isinstance(raw_scope, str):
                    raise HTTPException(status_code=400, detail="scope must be a string.")
                if raw_scope.strip():
                    scope = raw_scope.strip()
            if "start_crew" in body and body["start_crew"] is not None:
                if not isinstance(body["start_crew"], bool):
                    raise HTTPException(status_code=400, detail="start_crew must be a boolean.")
                start_crew = body["start_crew"]
        try:
            return refactor_audit_manager.create_fix_tickets(
                project_name,
                finding_ids=finding_ids,
                all_high_plus=all_high_plus,
                scope=scope,
                start_crew=start_crew,
                crew_manager=crew_manager,
            )
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/projects/{project_name}/refactor-audit/loop")
    def get_project_refactor_audit_loop(project_name: str) -> dict[str, object]:
        try:
            return refactor_audit_loop_manager.get_status(project_name)
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/refactor-audit/loop/start")
    async def post_project_refactor_audit_loop_start(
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
                    detail="Refactor loop payload must be a JSON object.",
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
            return refactor_audit_loop_manager.start_loop(
                project_name,
                target_severity=target_severity,
                max_rounds=max_rounds,
                stop_on_no_progress=stop_on_no_progress,
            )
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/projects/{project_name}/refactor-audit/loop/stop")
    def post_project_refactor_audit_loop_stop(project_name: str) -> dict[str, object]:
        try:
            return refactor_audit_loop_manager.stop_loop(project_name)
        except RefactorAuditError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
