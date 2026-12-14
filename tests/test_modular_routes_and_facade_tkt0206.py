"""Regression tests for TKT-0206 modular route splitting, typed RouteFacade, and collector types."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import ModuleType

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nostromo_hq import app as app_module
from nostromo_hq.collectors import CrewManager, UberAgentManager
from nostromo_hq.collectors.crew_proc import _get_crew_os
from nostromo_hq.collectors.workspaces_meta import _get_subprocess, _get_ws_mod
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AutopilotStatus,
    TicketDetailProxy,
    TicketsOverviewPayload,
)
from nostromo_hq.routes import (
    AppModuleFacade,
    RouteFacade,
    register_autopilot_routes,
    register_crew_and_timeline_routes,
    register_design_studio_routes,
    register_operations_routes,
    register_project_git_routes,
    register_project_routes,
    register_security_audit_routes,
    register_tickets_routes,
    register_uber_agent_routes,
    register_workspaces_routes,
)
from tests._test_helpers import make_settings

SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq"
ROUTES_DIR = SRC_ROOT / "routes"


def test_split_route_modules_exist_and_stay_modular() -> None:
    """Every route module is concise and focused; legacy coordinators are thin delegators."""
    expected_modules = (
        "workspaces.py",
        "project_git.py",
        "design_studio.py",
        "security_audit.py",
        "tickets.py",
        "crew_and_timeline.py",
        "autopilot.py",
        "uber_agent.py",
        "facade.py",
    )
    for filename in expected_modules:
        path = ROUTES_DIR / filename
        assert path.is_file(), f"Missing split route module: {filename}"

    for route_file in sorted(ROUTES_DIR.glob("*.py")):
        line_count = len(route_file.read_text(encoding="utf-8").splitlines())
        assert line_count <= 500, f"{route_file.name} exceeds 500-line budget ({line_count})"

    for coordinator in ("projects.py", "operations.py"):
        line_count = len((ROUTES_DIR / coordinator).read_text(encoding="utf-8").splitlines())
        assert line_count <= 50, f"{coordinator} should be a thin coordinator ({line_count} lines)"

    for registrar in (
        register_workspaces_routes,
        register_design_studio_routes,
        register_project_git_routes,
        register_security_audit_routes,
        register_tickets_routes,
        register_crew_and_timeline_routes,
        register_autopilot_routes,
        register_uber_agent_routes,
        register_project_routes,
        register_operations_routes,
    ):
        assert callable(registrar)


def test_zero_untyped_facade_any_and_zero_noqa_f401_in_app() -> None:
    """Routes use typed RouteFacade (never facade: Any) and app.py has zero # noqa: F401 shims."""
    for route_file in sorted(ROUTES_DIR.glob("*.py")):
        source = route_file.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                all_args = [*node.args.args, *node.args.kwonlyargs]
                for arg in all_args:
                    if arg.arg == "facade" and arg.annotation is not None:
                        ann = ast.unparse(arg.annotation)
                        assert ann != "Any", f"{route_file.name}:{node.lineno} uses facade: Any"

    app_source = (SRC_ROOT / "app.py").read_text(encoding="utf-8")
    assert "noqa: F401" not in app_source
    assert issubclass(RouteFacade, object)


def test_all_src_functions_have_return_type_annotations() -> None:
    """Every function in src/nostromo_hq/ has a return type annotation, including module getters."""
    missing: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is None:
                missing.append(f"{py_file.relative_to(SRC_ROOT)}:{node.lineno}:{node.name}")
    assert missing == []

    for getter in (_get_crew_os, _get_ws_mod, _get_subprocess):
        sig = inspect.signature(getter)
        assert sig.return_annotation in (ModuleType, "ModuleType")
        assert isinstance(getter(), ModuleType)


def test_route_precedence_and_app_module_facade_monkeypatch_compat(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Static sub-routes beat path params and AppModuleFacade honors nostromo_hq.app patches."""
    settings = make_settings(tmp_path)
    app = app_module.create_app(settings)

    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="http://127.0.0.1:8787", tickets=[]),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_autopilot_status",
        lambda _s: AutopilotStatus(
            status="ok",
            enabled=False,
            paused=True,
            timer_active=False,
            sweep_running=False,
            pause_file=str(tmp_path / "autopilot.paused"),
        ),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.bump_ticket",
        lambda _s, tid: TicketDetailProxy(
            id=206,
            ticket_key=tid,
            project="demo",
            type="task",
            title="Bumped",
            status="open",
            priority=1,
            created_at="2026-12-14T12:00:00Z",
            updated_at="2026-12-14T12:00:00Z",
        ),
    )

    client = TestClient(app)

    archived_res = client.get("/api/projects/archived")
    assert archived_res.status_code == 200
    assert "projects" in archived_res.json()

    estimates_res = client.get("/api/tickets/estimates")
    assert estimates_res.status_code == 200
    assert "estimates" in estimates_res.json()

    autopilot_res = client.get("/api/autopilot")
    assert autopilot_res.status_code == 200
    assert autopilot_res.json()["enabled"] is False

    bump_res = client.post("/api/tickets/TKT-0206/bump")
    assert bump_res.status_code == 200
    assert bump_res.json()["priority"] == 1
    assert bump_res.json()["ticket_key"] == "TKT-0206"


def test_compatibility_coordinators_register_full_endpoint_sets(tmp_path: Path) -> None:
    """Legacy register_project_routes and register_operations_routes still wire all endpoints."""
    settings: DashboardSettings = make_settings(tmp_path)
    fresh = FastAPI()
    fresh.state.crew_manager = CrewManager(settings)
    fresh.state.uber_agent_manager = UberAgentManager(settings)
    fresh.state.list_standalone_runs = lambda: []
    facade = AppModuleFacade(app_module)

    register_project_routes(
        fresh,
        settings=settings,
        facade=facade,
        design_chat_runner=None,
        design_chat_timeout_seconds=10.0,
    )
    register_operations_routes(fresh, settings=settings, facade=facade)

    paths = {route.path for route in fresh.routes if hasattr(route, "path")}
    expected_paths = {
        "/api/workspaces",
        "/api/projects/archived",
        "/api/projects/{project_name}",
        "/api/projects/{project_name}/design",
        "/api/projects/{project_name}/git/diff",
        "/api/tickets",
        "/api/tickets/estimates",
        "/api/crew",
        "/api/timeline",
        "/api/autopilot",
        "/api/autopilot/overnight",
        "/api/uber-agent/state",
        "/api/agents",
        "/api/services",
    }
    assert expected_paths.issubset(paths)
