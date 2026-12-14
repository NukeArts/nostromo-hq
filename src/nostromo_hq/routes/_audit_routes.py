"""Shared FastAPI route registration and strict payload validation for audit pipelines."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from nostromo_hq.collectors._audit_base import AuditError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.routes.facade import RouteFacade
from nostromo_hq.routes.http_utils import read_bounded_json_object


@dataclass(frozen=True)
class AuditRouteSpec:
    """Configuration for a 7-endpoint audit + autonomous loop route group."""

    slug: str
    loop_start_suffix: str
    manager_state_attr: str
    loop_manager_state_attr: str
    error_cls: type[AuditError]
    audit_label: str
    loop_label: str
    loop_conflict_label: str
    supports_cross_check: bool = False


def _parse_optional_bool(body: dict[str, Any], field: str, default: bool) -> bool:
    if field not in body or body[field] is None:
        return default
    value = body[field]
    if not isinstance(value, bool):
        raise HTTPException(status_code=400, detail=f"{field} must be a boolean.")
    return value


async def parse_audit_start_payload(
    request: Request,
    *,
    invalid_object_detail: str,
) -> tuple[bool, bool]:
    """Read and strictly validate ``file_tickets`` and ``cross_check`` for audit start."""
    body = await read_bounded_json_object(
        request,
        invalid_object_detail=invalid_object_detail,
    )
    return (
        _parse_optional_bool(body, "file_tickets", False),
        _parse_optional_bool(body, "cross_check", False),
    )


async def parse_audit_fix_payload(
    request: Request,
    *,
    invalid_object_detail: str,
) -> tuple[list[str], bool, str | None, bool]:
    """Read and strictly validate finding_ids, all_high_plus, scope, and start_crew."""
    body = await read_bounded_json_object(
        request,
        invalid_object_detail=invalid_object_detail,
    )
    finding_ids: list[str] = []
    scope: str | None = None
    if not body:
        return finding_ids, False, scope, False

    raw_ids = body.get("finding_ids")
    if raw_ids is not None:
        if not isinstance(raw_ids, list):
            raise HTTPException(status_code=400, detail="finding_ids must be a list.")
        finding_ids = [str(item).strip() for item in raw_ids if str(item).strip()]

    all_high_plus = _parse_optional_bool(body, "all_high_plus", False)

    raw_scope = body.get("scope")
    if raw_scope is not None:
        if not isinstance(raw_scope, str):
            raise HTTPException(status_code=400, detail="scope must be a string.")
        if raw_scope.strip():
            scope = raw_scope.strip()

    start_crew = _parse_optional_bool(body, "start_crew", False)
    return finding_ids, all_high_plus, scope, start_crew


async def parse_audit_loop_start_payload(
    request: Request,
    *,
    invalid_object_detail: str,
) -> tuple[Any, Any, bool, bool]:
    """Validate target_severity, max_rounds, stop_on_no_progress, and cross_check."""
    body = await read_bounded_json_object(
        request,
        invalid_object_detail=invalid_object_detail,
    )
    target_severity: Any = "medium"
    max_rounds: Any = 3
    if body:
        if "target_severity" in body and body["target_severity"] is not None:
            target_severity = body["target_severity"]
        if "max_rounds" in body and body["max_rounds"] is not None:
            max_rounds = body["max_rounds"]
    stop_on_no_progress = _parse_optional_bool(body, "stop_on_no_progress", True)
    cross_check = _parse_optional_bool(body, "cross_check", False)
    return target_severity, max_rounds, stop_on_no_progress, cross_check


def register_audit_route_set(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
    spec: AuditRouteSpec,
) -> None:
    """Register the standard 7 standalone audit + autonomous loop endpoints for a domain."""
    crew_manager = app.state.crew_manager
    audit_manager = getattr(app.state, spec.manager_state_attr)
    loop_manager = getattr(app.state, spec.loop_manager_state_attr)
    err_cls = spec.error_cls
    base = f"/api/projects/{{project_name}}/{spec.slug}"

    @app.get(base, name=f"get_project_{spec.slug.replace('-', '_')}_status")
    def _get_status(project_name: str) -> dict[str, object]:
        try:
            return audit_manager.get_status(project_name)
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(base, name=f"post_project_{spec.slug.replace('-', '_')}")
    async def _post_start(project_name: str, request: Request) -> dict[str, object]:
        file_tickets, cross_check = await parse_audit_start_payload(
            request,
            invalid_object_detail=f"{spec.audit_label} payload must be a JSON object.",
        )
        if loop_manager.is_running(project_name):
            raise HTTPException(
                status_code=409,
                detail=f"A {spec.loop_conflict_label} is already running for '{project_name}'.",
            )
        try:
            if spec.supports_cross_check:
                return audit_manager.start_audit(
                    project_name, file_tickets=file_tickets, cross_check=cross_check
                )
            return audit_manager.start_audit(project_name, file_tickets=file_tickets)
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get(f"{base}/report", name=f"get_project_{spec.slug.replace('-', '_')}_report")
    def _get_report(project_name: str) -> dict[str, object]:
        existing_tickets: list[object] = []
        try:
            overview = facade.collect_tickets_overview(settings)
            if overview.status == "ok":
                existing_tickets = list(overview.tickets)
        except Exception:
            existing_tickets = []
        try:
            return audit_manager.get_report(project_name, existing_tickets=existing_tickets)
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(f"{base}/fix", name=f"post_project_{spec.slug.replace('-', '_')}_fix")
    async def _post_fix(project_name: str, request: Request) -> dict[str, object]:
        finding_ids, all_high_plus, scope, start_crew = await parse_audit_fix_payload(
            request,
            invalid_object_detail=f"{spec.audit_label} fix payload must be a JSON object.",
        )
        try:
            return audit_manager.create_fix_tickets(
                project_name,
                finding_ids=finding_ids,
                all_high_plus=all_high_plus,
                scope=scope,
                start_crew=start_crew,
                crew_manager=crew_manager,
            )
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get(f"{base}/loop", name=f"get_project_{spec.slug.replace('-', '_')}_loop")
    def _get_loop(project_name: str) -> dict[str, object]:
        try:
            return loop_manager.get_status(project_name)
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(
        f"{base}{spec.loop_start_suffix}",
        name=f"post_project_{spec.slug.replace('-', '_')}_loop_start",
    )
    async def _post_loop_start(project_name: str, request: Request) -> dict[str, object]:
        (
            target_severity,
            max_rounds,
            stop_on_no_progress,
            cross_check,
        ) = await parse_audit_loop_start_payload(
            request,
            invalid_object_detail=f"{spec.loop_label} payload must be a JSON object.",
        )
        extra: dict[str, bool] = (
            {"cross_check": True} if (spec.supports_cross_check and cross_check) else {}
        )
        try:
            return loop_manager.start_loop(
                project_name,
                target_severity=target_severity,
                max_rounds=max_rounds,
                stop_on_no_progress=stop_on_no_progress,
                **extra,
            )
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post(f"{base}/loop/stop", name=f"post_project_{spec.slug.replace('-', '_')}_loop_stop")
    def _post_loop_stop(project_name: str) -> dict[str, object]:
        try:
            return loop_manager.stop_loop(project_name)
        except err_cls as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
