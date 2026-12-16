"""Adversarial GÖDEL regression tests for TKT-0270 (3-model security cross-check)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.quality_chain import QualityChainManager
from nostromo_hq.collectors.security_audit import SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import find_node_binary, make_settings

ROOT = Path(__file__).resolve().parents[1]
STATIC_JS = ROOT / "src" / "nostromo_hq" / "static" / "js"

_HIGH_FINDING_MD = (
    "# Security Audit\n\n"
    "#### [HIGH] Hardcoded fallback token\n"
    "- **Location:** `src/auth.py:12`\n"
    "- **Root Cause:** Fallback token left in handler.\n"
)
_CLEAN_REPORT_MD = "# Security Audit\n\nNo findings.\n"


def _wait_for_single_audit_idle(client: TestClient, project: str = "demo-app") -> dict[str, Any]:
    deadline = time.monotonic() + 3.0
    data: dict[str, Any] = {}
    while time.monotonic() < deadline:
        data = client.get(f"/api/projects/{project}/security-audit").json()
        if not data.get("running"):
            break
        time.sleep(0.01)
    return data


def test_godel_exotic_non_bool_rejected_and_no_cross_run_flag_leak(tmp_path: Path) -> None:
    """Reject exotic non-bool payloads across all endpoints and verify flag resets on next run."""
    workspace = tmp_path / "workspace"
    (workspace / "demo-app").mkdir(parents=True)
    app = create_app(settings=DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True))
    cmds: list[list[str]] = []
    app.state.security_audit_manager._command_runner = lambda c, _d: (
        cmds.append(list(c)),
        (0, ""),
    )[1]
    client = TestClient(app)

    for bad_val in ("false", "true", "0", "1", 1, 0, 1.0, [], {}):
        assert (
            client.post(
                "/api/projects/demo-app/security-audit", json={"cross_check": bad_val}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/projects/demo-app/security-audit/loop", json={"cross_check": bad_val}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/projects/demo-app/quality-chain/start", json={"cross_check": bad_val}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/projects/demo-app/refactor-audit", json={"cross_check": bad_val}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/projects/demo-app/refactor-audit/loop/start", json={"cross_check": bad_val}
            ).status_code
            == 400
        )

    # Run 1 with cross_check=True, then Run 2 with omitted cross_check: flag must not leak.
    r1 = client.post("/api/projects/demo-app/security-audit", json={"cross_check": True})
    assert r1.status_code == 200 and r1.json()["cross_check"] is True
    _wait_for_single_audit_idle(client)

    r2 = client.post("/api/projects/demo-app/security-audit", json={})
    assert r2.status_code == 200 and r2.json()["cross_check"] is False
    st2 = _wait_for_single_audit_idle(client)
    assert st2["cross_check"] is False
    assert len(cmds) == 2
    assert "--cross-check" in cmds[0]
    assert "--cross-check" not in cmds[1]


def test_godel_multi_round_loop_round1_only_and_retry_isolation(tmp_path: Path) -> None:
    """Verify end-to-end Round 1->2 omits --cross-check on Round 2 and R1 failure resets cleanly."""
    settings = make_settings(tmp_path, projects=("demo-app",))
    project_dir = settings.workspace_dir / "demo-app"
    board = project_dir / ".agent-board"
    board.mkdir(parents=True)

    cmds: list[list[str]] = []
    call_idx = 0

    def runner(cmd: list[str], _cwd: Path) -> tuple[int, str]:
        nonlocal call_idx
        call_idx += 1
        cmds.append(list(cmd))
        # Round 1 writes a High finding; Round 2 writes clean report.
        report = _HIGH_FINDING_MD if call_idx == 1 else _CLEAN_REPORT_MD
        (board / "SECURITY_AUDIT.md").write_text(report, encoding="utf-8")
        return 0, ""

    audit_mgr = SecurityAuditManager(settings, command_runner=runner)
    loop_mgr = SecurityAuditLoopManager(
        settings,
        security_audit_manager=audit_mgr,
        fix_dispatcher=lambda _p, _s, _ids: ["TKT-9001"],
        ticket_poller=lambda _p, _keys: {"TKT-9001": "done"},
        poll_interval_sec=0.01,
    )
    try:
        loop_mgr.start_loop("demo-app", target_severity="high", max_rounds=2, cross_check=True)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not loop_mgr.get_status("demo-app")["running"]:
                break
            time.sleep(0.01)
        st = loop_mgr.get_status("demo-app")
        assert st["phase"] == "clean"
        assert st["cross_check"] is True
        assert len(cmds) == 2
        assert "--cross-check" in cmds[0] and "--round" not in cmds[0]
        assert "--cross-check" not in cmds[1] and cmds[1][-2:] == ["--round", "2"]

        # Now simulate Round 1 failure with cross_check=True, followed by retry without cross_check.
        fail_cmds: list[list[str]] = []
        should_fail = True

        def fail_then_ok(cmd: list[str], _cwd: Path) -> tuple[int, str]:
            fail_cmds.append(list(cmd))
            if should_fail:
                return 1, "transient crash"
            (board / "SECURITY_AUDIT.md").write_text(_CLEAN_REPORT_MD, encoding="utf-8")
            return 0, ""

        audit_mgr._command_runner = fail_then_ok
        loop_mgr.start_loop("demo-app", target_severity="high", max_rounds=2, cross_check=True)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not loop_mgr.get_status("demo-app")["running"]:
                break
            time.sleep(0.01)
        assert loop_mgr.get_status("demo-app")["phase"] == "failed"
        assert "--cross-check" in fail_cmds[0]

        should_fail = False
        loop_mgr.start_loop("demo-app", target_severity="high", max_rounds=2)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not loop_mgr.get_status("demo-app")["running"]:
                break
            time.sleep(0.01)
        st_retry = loop_mgr.get_status("demo-app")
        assert st_retry["phase"] == "clean"
        assert st_retry["cross_check"] is False
        assert "--cross-check" not in fail_cmds[1]
    finally:
        loop_mgr.shutdown()


def test_godel_chain_and_loop_resume_from_round1_waiting_crews_omits_flag_in_round2(
    tmp_path: Path,
) -> None:
    """Server restart mid-security-stage Round 1 waiting_crews must resume Round 2 without flag."""
    settings = make_settings(tmp_path, projects=("alpha-app",))
    project_dir = settings.workspace_dir / "alpha-app"
    board = project_dir / ".agent-board"
    board.mkdir(parents=True)
    (board / "SECURITY_AUDIT.md").write_text(_CLEAN_REPORT_MD, encoding="utf-8")

    # Persist an interrupted security loop at Round 1 waiting_crews (cross_check=True).
    sec_loops_dir = settings.security_loops_dir
    sec_loops_dir.mkdir(parents=True, exist_ok=True)
    (sec_loops_dir / "alpha-app.json").write_text(
        json.dumps(
            {
                "project": "alpha-app",
                "running": True,
                "resume_on_restart": True,
                "stop_requested": False,
                "phase": "waiting_crews",
                "round": 1,
                "max_rounds": 3,
                "target_severity": "high",
                "cross_check": True,
                "active_ticket_keys": ["TKT-9100"],
                "history": [
                    {
                        "round": 1,
                        "counts": {"high": 1, "total": 1},
                        "matching_count": 1,
                        "finding_ids": ["H01-deadbeef"],
                        "ticket_keys": ["TKT-9100"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Persist an interrupted quality chain at stage="security" with cross_check=True.
    settings.quality_chains_dir.mkdir(parents=True, exist_ok=True)
    (settings.quality_chains_dir / "alpha-app.json").write_text(
        json.dumps(
            {
                "project": "alpha-app",
                "running": True,
                "stage": "security",
                "resume_on_restart": True,
                "stop_requested": False,
                "cross_check": True,
                "target_severity": "high",
                "max_rounds": 3,
                "trigger": "manual",
            }
        ),
        encoding="utf-8",
    )

    cmds: list[list[str]] = []
    release_round2 = threading.Event()
    round2_entered = threading.Event()

    def runner(cmd: list[str], _cwd: Path) -> tuple[int, str]:
        cmds.append(list(cmd))
        round2_entered.set()
        release_round2.wait(timeout=2.0)
        return 0, ""

    cve_kwargs: list[dict[str, Any]] = []

    class _OkCveReport:
        status = "ok"
        findings: list[Any] = []
        error = None

    class _OkCve:
        def get_status(self) -> Any:
            return None

        def run_scan_sync(self, **kw: Any) -> Any:
            cve_kwargs.append(dict(kw))
            return _OkCveReport()

    audit_mgr = SecurityAuditManager(settings, command_runner=runner)
    sec_loop = SecurityAuditLoopManager(
        settings,
        security_audit_manager=audit_mgr,
        ticket_poller=lambda _p, _keys: {"TKT-9100": "done"},
        poll_interval_sec=0.01,
    )
    chain_mgr = QualityChainManager(
        settings,
        refactor_loop_manager=None,
        security_loop_manager=sec_loop,
        cve_researcher_manager=_OkCve(),
        head_resolver=lambda _p: "c" * 40,
        poll_interval_sec=0.01,
    )
    try:
        assert sec_loop.resume_interrupted_loops() == ["alpha-app"]
        assert round2_entered.wait(timeout=2.0)
        assert chain_mgr.resume_interrupted_chains() == ["alpha-app"]
        # Let chain worker attach to the running security loop before releasing Round 2.
        time.sleep(0.05)
        release_round2.set()

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not chain_mgr.get_status("alpha-app").running:
                break
            time.sleep(0.01)

        chain_item = chain_mgr.get_status("alpha-app")
        assert chain_item.stage == "clean"
        assert chain_item.cross_check is True
        assert sec_loop.get_status("alpha-app")["cross_check"] is True
        assert len(cmds) == 1
        assert "--cross-check" not in cmds[0]
        assert cmds[0][-2:] == ["--round", "2"]
        assert cve_kwargs and "cross_check" not in cve_kwargs[0]
    finally:
        release_round2.set()
        chain_mgr.shutdown()
        sec_loop.shutdown()


def test_godel_legacy_disk_state_files_without_cross_check_load_false(tmp_path: Path) -> None:
    """Legacy loop and chain JSON files lacking cross_check load cleanly as False."""
    settings = make_settings(tmp_path, projects=("legacy-app",))
    settings.security_loops_dir.mkdir(parents=True, exist_ok=True)
    (settings.security_loops_dir / "legacy-app.json").write_text(
        json.dumps({"project": "legacy-app", "running": False, "phase": "clean", "round": 1}),
        encoding="utf-8",
    )
    settings.quality_chains_dir.mkdir(parents=True, exist_ok=True)
    (settings.quality_chains_dir / "legacy-app.json").write_text(
        json.dumps({"project": "legacy-app", "running": False, "stage": "clean"}),
        encoding="utf-8",
    )
    sec_loop = SecurityAuditLoopManager(settings)
    chain_mgr = QualityChainManager(settings, head_resolver=lambda _p: "d" * 40)
    assert sec_loop.get_status("legacy-app")["cross_check"] is False
    assert chain_mgr.get_status("legacy-app").cross_check is False


def test_godel_frontend_toggle_independence_reset_and_double_click() -> None:
    """Run security-cross-check.js in Node VM to probe toggle independence, reset, and lockouts."""
    node = find_node_binary()
    if not node:
        pytest.skip("Node binary unavailable")

    js_path = STATIC_JS / "security-cross-check.js"
    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeBtn() {
  const classes = new Set();
  const attrs = {};
  const listeners = {};
  return {
    disabled: false,
    classList: {
      toggle(cls, force) {
        if (force) classes.add(cls); else classes.delete(cls);
      },
      contains(cls) { return classes.has(cls); },
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    click() { for (const fn of (listeners.click || [])) fn(); },
  };
}

const crossBtn = makeBtn();
const ticketsBtn = makeBtn();
const sandbox = {
  state: { projectModalProject: "proj-a", projectModalOpen: true },
  els: {
    projectModalSecCrossCheckToggle: crossBtn,
    projectModalSecTicketsToggle: ticketsBtn,
  },
};
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(process.argv[1], "utf8") + "\nglobalThis.__cc = secCrossCheck;",
  sandbox,
);
const cc = sandbox.__cc;

cc.bind();
// 1. Default state is false.
if (cc.isPressed() !== false) throw new Error("expected default false");
if (cc.startBody().cross_check !== false) throw new Error("expected startBody false");

// 2. Independent from Report-only toggle.
crossBtn.click();
if (cc.isPressed() !== true || crossBtn.getAttribute("aria-pressed") !== "true") {
  throw new Error("expected pressed true after click");
}
if (!crossBtn.classList.contains("is-active")) throw new Error("expected is-active");
// Toggling ticketsBtn externally does not mutate secCrossCheck.
ticketsBtn.setAttribute("aria-pressed", "true");
if (cc.startBody().cross_check !== true) throw new Error("cross_check should stay true");

// 3. Running status disables both buttons and ignores clicks on 3-Model.
cc.syncStatus({ running: true });
if (!crossBtn.disabled || !ticketsBtn.disabled) {
  throw new Error("expected both disabled while running");
}
crossBtn.click();
if (cc.isPressed() !== true) throw new Error("click while disabled must be ignored");

// 4. Switching project resets pressed=false and re-enables 3-Model button.
sandbox.state.projectModalProject = "proj-b";
cc.reset();
if (cc.isPressed() !== false) throw new Error("reset on project switch must clear pressed");
if (crossBtn.disabled !== false) throw new Error("reset must re-enable crossBtn");
if (crossBtn.getAttribute("aria-pressed") !== "false") throw new Error("aria-pressed must reset");

// 5. Implicit project switch without explicit reset() still resets via ensureProject().
crossBtn.click();
if (cc.isPressed() !== true) throw new Error("expected true on proj-b");
sandbox.state.projectModalProject = "proj-c";
if (cc.startBody().cross_check !== false) throw new Error("ensureProject must reset on proj-c");

// 6. Reversible toggle on same project.
crossBtn.click();
if (cc.isPressed() !== true) throw new Error("expected true");
crossBtn.click();
if (cc.isPressed() !== false || crossBtn.classList.contains("is-active")) {
  throw new Error("expected false after second click");
}
console.log("OK");
"""
    proc = subprocess.run(
        [str(node), "-e", harness, str(js_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed: {proc.stderr}\n{proc.stdout}"
    assert "OK" in proc.stdout
