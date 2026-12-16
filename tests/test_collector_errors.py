"""Regression tests for shared CollectorError hierarchy and FastAPI error translation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import (
    AutopilotControlError,
    CollectorError,
    CveResearcherError,
    DependenciesError,
    DesignStudioError,
    IdeMirrorError,
    ProjectArchiveError,
    ProjectOverviewError,
    TicketsServiceError,
    TimelineQueryError,
    UberAgentError,
)
from nostromo_hq.collectors._audit_base import AuditError
from nostromo_hq.collectors._quality_chain_state import QualityChainError
from nostromo_hq.collectors.refactor_audit import RefactorAuditError
from nostromo_hq.collectors.security_audit import SecurityAuditError
from nostromo_hq.collectors.services import ServiceControlError
from nostromo_hq.config import DashboardSettings

_STANDARD_ERROR_CLASSES: tuple[type[CollectorError], ...] = (
    AuditError,
    RefactorAuditError,
    SecurityAuditError,
    AutopilotControlError,
    TimelineQueryError,
    IdeMirrorError,
    TicketsServiceError,
    ProjectArchiveError,
    ProjectOverviewError,
    DependenciesError,
    QualityChainError,
    DesignStudioError,
    CveResearcherError,
    UberAgentError,
)


@pytest.mark.parametrize("error_cls", _STANDARD_ERROR_CLASSES)
def test_collector_errors_inherit_from_collector_error(error_cls: type[CollectorError]) -> None:
    """Every standard collector error inherits CollectorError and preserves attributes."""
    exc = error_cls(409, "conflict detail")
    assert isinstance(exc, CollectorError)
    assert exc.status_code == 409
    assert exc.detail == "conflict detail"
    assert str(exc) == "conflict detail"


def test_runtime_error_subclasses_preserve_compatibility() -> None:
    """TicketsServiceError and ProjectArchiveError remain RuntimeError subclasses."""
    assert isinstance(TicketsServiceError(502, "upstream"), RuntimeError)
    assert isinstance(ProjectArchiveError(400, "invalid"), RuntimeError)


def test_service_control_error_preserves_signature_and_attributes() -> None:
    """ServiceControlError keeps (message, status_code=400) and exposes .detail + .message."""
    default_exc = ServiceControlError("unit rejected")
    assert isinstance(default_exc, CollectorError)
    assert default_exc.status_code == 400
    assert default_exc.message == "unit rejected"
    assert default_exc.detail == "unit rejected"

    custom_exc = ServiceControlError("unit missing", status_code=404)
    assert custom_exc.status_code == 404
    assert custom_exc.detail == "unit missing"
    assert custom_exc.message == "unit missing"


def test_fastapi_collector_error_handler_translates_status_and_detail(tmp_path: Path) -> None:
    """FastAPI exception handler translates CollectorError subclasses to HTTP JSON responses."""
    settings = DashboardSettings(
        workspace_dir=tmp_path / "workspace",
        metrics_history_db=tmp_path / "metrics.db",
        crew_state_dir=tmp_path / "crew",
        autopilot_state_dir=tmp_path / "autopilot",
        allow_insecure_bind=True,
    )
    app = create_app(settings)

    @app.get("/api/_test/collector-error")
    def _raise_collector_error() -> dict[str, str]:
        raise QualityChainError(422, "Invalid chain target")

    @app.get("/api/_test/service-error")
    def _raise_service_error() -> dict[str, str]:
        raise ServiceControlError("Service not found", status_code=404)

    with TestClient(app) as client:
        resp_chain = client.get("/api/_test/collector-error")
        assert resp_chain.status_code == 422
        assert resp_chain.json() == {"detail": "Invalid chain target"}

        resp_service = client.get("/api/_test/service-error")
        assert resp_service.status_code == 404
        assert resp_service.json() == {"detail": "Service not found"}
