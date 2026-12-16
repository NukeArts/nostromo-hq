"""Deterministic tests for the 3-model security cross-check flag (TKT-0270)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._loop_resume import (
    _default_state,
    _sanitize_loaded_state,
    build_resumed_loop_state,
)
from nostromo_hq.collectors._quality_chain_state import sanitize_chain_state
from nostromo_hq.collectors.quality_chain import QualityChainManager
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.refactor_audit_loop import RefactorAuditLoopManager
from nostromo_hq.collectors.security_audit import SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import make_settings

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "nostromo_hq" / "static"


def _app_with_runner(tmp_path: Path) -> tuple[TestClient, list[list[str]]]:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    app = create_app(settings=DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True))
    cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], _cwd: Path) -> tuple[int, str]:
        cmds.append(list(cmd))
        return 0, ""

    app.state.security_audit_manager._command_runner = fake_runner
    return TestClient(app), cmds


def _wait_idle(client: TestClient) -> dict[str, Any]:
    deadline = time.monotonic() + 3.0
    data: dict[str, Any] = {}
    while time.monotonic() < deadline:
        data = client.get("/api/projects/demo-app/security-audit").json()
        if not data["running"]:
            break
        time.sleep(0.01)
    return data


def test_default_start_has_no_cross_check_flag(tmp_path: Path) -> None:
    client, cmds = _app_with_runner(tmp_path)
    resp = client.post("/api/projects/demo-app/security-audit", json={})
    assert resp.status_code == 200
    assert resp.json()["cross_check"] is False
    data = _wait_idle(client)
    assert data["cross_check"] is False
    assert cmds and "--cross-check" not in cmds[0]


def test_cross_check_true_appends_flag_and_reports_in_status(tmp_path: Path) -> None:
    client, cmds = _app_with_runner(tmp_path)
    resp = client.post(
        "/api/projects/demo-app/security-audit",
        json={"cross_check": True, "file_tickets": True},
    )
    assert resp.status_code == 200
    assert resp.json()["cross_check"] is True
    data = _wait_idle(client)
    assert data["cross_check"] is True
    assert "--cross-check" in cmds[0] and "--file-tickets" in cmds[0]


def test_cross_check_rejects_non_boolean_and_null_is_false(tmp_path: Path) -> None:
    client, cmds = _app_with_runner(tmp_path)
    bad = client.post("/api/projects/demo-app/security-audit", json={"cross_check": "true"})
    assert bad.status_code == 400
    ok = client.post("/api/projects/demo-app/security-audit", json={"cross_check": None})
    assert ok.status_code == 200
    assert ok.json()["cross_check"] is False
    _wait_idle(client)
    assert "--cross-check" not in cmds[0]


def test_refactor_audit_route_ignores_cross_check(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    app = create_app(settings=DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True))
    cmds: list[list[str]] = []
    app.state.refactor_audit_manager._command_runner = lambda c, _d: (
        cmds.append(list(c)),
        (0, ""),
    )[1]
    client = TestClient(app)
    resp = client.post("/api/projects/demo-app/refactor-audit", json={"cross_check": True})
    assert resp.status_code == 200
    deadline = time.monotonic() + 3.0
    while not cmds and time.monotonic() < deadline:
        time.sleep(0.01)
    assert cmds and "--cross-check" not in cmds[0]


def _loop_manager(tmp_path: Path, cmds: list[list[str]]) -> SecurityAuditLoopManager:
    settings = make_settings(tmp_path, projects=("demo-app",))

    def runner(cmd: list[str], _cwd: Path) -> tuple[int, str]:
        cmds.append(list(cmd))
        return 0, ""

    audit_mgr = SecurityAuditManager(settings, command_runner=runner)
    return SecurityAuditLoopManager(settings, security_audit_manager=audit_mgr)


def test_loop_cross_check_only_on_round_one(tmp_path: Path) -> None:
    cmds: list[list[str]] = []
    mgr = _loop_manager(tmp_path, cmds)
    project_dir = mgr._resolve_project("demo-app")
    mgr._states["demo-app"] = _default_state("demo-app", cross_check=True)
    mgr._execute_audit("demo-app", project_dir, 1)
    mgr._execute_audit("demo-app", project_dir, 2)
    assert "--cross-check" in cmds[0]
    assert "--cross-check" not in cmds[1]
    assert cmds[1][-2:] == ["--round", "2"]


def test_loop_without_cross_check_never_adds_flag(tmp_path: Path) -> None:
    cmds: list[list[str]] = []
    mgr = _loop_manager(tmp_path, cmds)
    project_dir = mgr._resolve_project("demo-app")
    mgr._states["demo-app"] = _default_state("demo-app")
    mgr._execute_audit("demo-app", project_dir, 1)
    assert "--cross-check" not in cmds[0]


def test_loop_start_persists_cross_check_in_status(tmp_path: Path) -> None:
    cmds: list[list[str]] = []
    mgr = _loop_manager(tmp_path, cmds)
    gate = threading.Event()
    mgr._audit_runner = lambda _p, _d, _r: (gate.wait(timeout=2.0), (0, ""))[1]
    snap = mgr.start_loop("demo-app", cross_check=True)
    try:
        assert snap["cross_check"] is True
        assert mgr.get_status("demo-app")["cross_check"] is True
    finally:
        mgr.stop_loop("demo-app")
        gate.set()
        mgr.shutdown()


def test_legacy_and_malformed_state_load_as_false() -> None:
    legacy = {"phase": "clean", "round": 1}
    state, _ = _sanitize_loaded_state("demo-app", legacy)
    assert state["cross_check"] is False
    state, _ = _sanitize_loaded_state("demo-app", {"cross_check": "yes"})
    assert state["cross_check"] is False
    chain, _ = sanitize_chain_state("demo-app", {"stage": "clean"})
    assert chain["cross_check"] is False
    chain, _ = sanitize_chain_state("demo-app", {"cross_check": "true"})
    assert chain["cross_check"] is False
    chain, _ = sanitize_chain_state("demo-app", {"cross_check": True})
    assert chain["cross_check"] is True


class _RecordingLoop:
    def __init__(self) -> None:
        self.kwargs: list[dict[str, Any]] = []
        self._phase: dict[str, str] = {}

    def get_status(self, project: str) -> dict[str, Any]:
        phase = self._phase.get(project, "idle")
        return {"project": project, "running": False, "phase": phase, "round": 1, "history": []}

    def start_loop(self, project: str, **kwargs: Any) -> dict[str, Any]:
        self.kwargs.append(dict(kwargs))
        self._phase[project] = "clean"
        return self.get_status(project)

    def stop_loop(self, project: str) -> dict[str, Any]:
        return self.get_status(project)


class _OkCve:
    def get_status(self) -> Any:
        return None

    def run_scan_sync(self, **_kw: Any) -> Any:
        return None


def _run_chain(
    tmp_path: Path, *, cross_check: bool | None
) -> tuple[_RecordingLoop, _RecordingLoop]:
    settings = make_settings(tmp_path, projects=("alpha-app",))
    ref, sec = _RecordingLoop(), _RecordingLoop()
    mgr = QualityChainManager(
        settings,
        refactor_loop_manager=ref,
        security_loop_manager=sec,
        cve_researcher_manager=_OkCve(),
        head_resolver=lambda _p: "a" * 40,
        poll_interval_sec=0.01,
    )
    kwargs: dict[str, Any] = {"force": True}
    if cross_check is not None:
        kwargs["cross_check"] = cross_check
    item = mgr.start_chain("alpha-app", **kwargs)
    assert item.cross_check is bool(cross_check)
    deadline = time.monotonic() + 3.0
    while not sec.kwargs and time.monotonic() < deadline:
        time.sleep(0.01)
    mgr.shutdown()
    return ref, sec


def test_quality_chain_forwards_cross_check_only_to_security_stage(tmp_path: Path) -> None:
    ref, sec = _run_chain(tmp_path, cross_check=True)
    assert sec.kwargs and sec.kwargs[0].get("cross_check") is True
    assert ref.kwargs and "cross_check" not in ref.kwargs[0]


def test_quality_chain_default_has_no_cross_check_kwarg(tmp_path: Path) -> None:
    _ref, sec = _run_chain(tmp_path / "d", cross_check=None)
    assert sec.kwargs and "cross_check" not in sec.kwargs[0]


def test_quality_chain_request_rejects_non_boolean_cross_check(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    app = create_app(settings=DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True))
    client = TestClient(app)
    resp = client.post("/api/projects/demo-app/quality-chain/start", json={"cross_check": "yes"})
    assert resp.status_code == 422
    resp = client.post("/api/projects/demo-app/quality-chain/start", json={"cross_check": None})
    assert resp.status_code == 422


def test_frontend_toggle_wiring_and_css() -> None:
    html = (STATIC / "partials" / "modals-projects.html").read_text(encoding="utf-8")
    start = html.index('id="project-modal-sec-cross-check-toggle"')
    block = html[start : html.index("</button>", start)]
    assert 'aria-pressed="false"' in block
    assert "Run Gemini + Claude + OpenAI Codex in parallel + Adjudicator synthesis" in block
    assert ">3-Model" in block
    assert "title=" not in block
    # Rendered directly after "Report only" in the security row, before the Open Report button.
    assert (
        html.index("project-modal-sec-tickets-toggle")
        < start
        < html.index("project-modal-sec-view-btn")
    )

    js = (STATIC / "js" / "security-cross-check.js").read_text(encoding="utf-8")
    assert "cross_check: Boolean(pressed)" in js
    assert 'setAttribute("aria-pressed"' in js
    assert "pressed = !pressed" in js
    modal_js = (STATIC / "js" / "security-audit-modal.js").read_text(encoding="utf-8")
    assert "secCrossCheck.startBody()" in modal_js
    shared = (STATIC / "js" / "audit-modal-shared.js").read_text(encoding="utf-8")
    assert "config.extraStartBody()" in shared

    css = (STATIC / "css" / "audit-loop-shared.css").read_text(encoding="utf-8")
    assert ".project-modal-sec-cross-check.is-active::before" in css
    block_css = css[css.index(".project-modal-sec-cross-check {") :].split("}", 1)[0]
    assert "white-space: nowrap" in block_css
    assert ":hover" not in "".join(
        line for line in css.splitlines() if "project-modal-sec-cross-check" in line
    )
    assert "flex-wrap: wrap" in css


def test_cross_check_script_registered_before_security_modal() -> None:
    from nostromo_hq import static_assets

    names = [n for n in static_assets.JS_BUNDLE_ORDER if n.endswith(".js")]
    assert names.index("security-cross-check.js") < names.index("security-audit-modal.js")
    assert json.dumps(names)


def test_truthy_non_bool_values_rejected_across_all_three_endpoints(tmp_path: Path) -> None:
    client, _cmds = _app_with_runner(tmp_path)
    for bad_val in ("false", "true", 1, 0):
        r1 = client.post("/api/projects/demo-app/security-audit", json={"cross_check": bad_val})
        assert r1.status_code == 400
        r2 = client.post(
            "/api/projects/demo-app/security-audit/loop", json={"cross_check": bad_val}
        )
        assert r2.status_code == 400
        r3 = client.post(
            "/api/projects/demo-app/quality-chain/start", json={"cross_check": bad_val}
        )
        assert r3.status_code == 422


def test_resumed_loop_state_preserves_cross_check_and_round_one_only(tmp_path: Path) -> None:
    resumed_true = build_resumed_loop_state(
        "demo-app", {"round": 1, "phase": "auditing", "cross_check": True}
    )
    assert resumed_true["cross_check"] is True
    resumed_legacy = build_resumed_loop_state("demo-app", {"round": 2, "phase": "auditing"})
    assert resumed_legacy["cross_check"] is False
    resumed_bad = build_resumed_loop_state(
        "demo-app", {"round": 1, "phase": "auditing", "cross_check": "true"}
    )
    assert resumed_bad["cross_check"] is False

    cmds: list[list[str]] = []
    mgr = _loop_manager(tmp_path, cmds)
    project_dir = mgr._resolve_project("demo-app")
    mgr._states["demo-app"] = build_resumed_loop_state(
        "demo-app", {"round": 2, "phase": "auditing", "cross_check": True}
    )
    mgr._execute_audit("demo-app", project_dir, 2)
    assert cmds and "--cross-check" not in cmds[0]
    assert cmds[0][-2:] == ["--round", "2"]


def test_refactor_loop_never_forwards_cross_check_even_if_state_set(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, projects=("demo-app",))
    cmds: list[list[str]] = []

    def runner(cmd: list[str], _cwd: Path) -> tuple[int, str]:
        cmds.append(list(cmd))
        return 0, ""

    audit_mgr = RefactorAuditManager(settings, command_runner=runner)
    loop_mgr = RefactorAuditLoopManager(settings, refactor_audit_manager=audit_mgr)
    project_dir = loop_mgr._resolve_project("demo-app")
    loop_mgr._states["demo-app"] = _default_state("demo-app", cross_check=True)
    loop_mgr._execute_audit("demo-app", project_dir, 1)
    assert cmds and "--cross-check" not in cmds[0]


def test_quality_chain_resume_preserves_cross_check_for_security_stage(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, projects=("alpha-app",))
    settings.quality_chains_dir.mkdir(parents=True, exist_ok=True)
    chain_file = settings.quality_chains_dir / "alpha-app.json"
    chain_file.write_text(
        json.dumps(
            {
                "project": "alpha-app",
                "running": True,
                "stage": "refactor",
                "resume_on_restart": True,
                "stop_requested": False,
                "cross_check": True,
                "target_severity": "medium",
                "max_rounds": 2,
                "trigger": "manual",
            }
        ),
        encoding="utf-8",
    )
    ref, sec = _RecordingLoop(), _RecordingLoop()
    mgr = QualityChainManager(
        settings,
        refactor_loop_manager=ref,
        security_loop_manager=sec,
        cve_researcher_manager=_OkCve(),
        head_resolver=lambda _p: "b" * 40,
        poll_interval_sec=0.01,
    )
    resumed = mgr.resume_interrupted_chains()
    assert resumed == ["alpha-app"]
    deadline = time.monotonic() + 3.0
    while not sec.kwargs and time.monotonic() < deadline:
        time.sleep(0.01)
    mgr.shutdown()
    assert ref.kwargs and "cross_check" not in ref.kwargs[0]
    assert sec.kwargs and sec.kwargs[0].get("cross_check") is True


def test_concurrent_single_audit_start_returns_409(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    app = create_app(settings=DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True))
    gate = threading.Event()
    started = threading.Event()

    def slow_runner(_cmd: list[str], _cwd: Path) -> tuple[int, str]:
        started.set()
        gate.wait(timeout=3.0)
        return 0, ""

    app.state.security_audit_manager._command_runner = slow_runner
    client = TestClient(app)
    try:
        r1 = client.post("/api/projects/demo-app/security-audit", json={"cross_check": True})
        assert r1.status_code == 200
        assert started.wait(timeout=2.0)
        r2 = client.post("/api/projects/demo-app/security-audit", json={"cross_check": True})
        assert r2.status_code == 409
    finally:
        gate.set()
        _wait_idle(client)
