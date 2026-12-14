"""Deterministic unit & API tests for TKT-0144 Quality Chain (Refactor -> Security -> CVE)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.quality_chain import (
    MAX_CHAIN_STATE_BYTES,
    QualityChainError,
    QualityChainManager,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.cve_researcher import (
    CveFinding,
    CveResearcherStatusPayload,
    CveSeverityCounts,
)
from tests._test_helpers import make_settings


def _make_settings(tmp_path: Path, projects: tuple[str, ...] = ("alpha-app",)) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    for proj in projects:
        (ws / proj).mkdir(parents=True, exist_ok=True)
    return make_settings(
        tmp_path,
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        crew_timeline_path=tmp_path / "crew-timeline.jsonl",
        autopilot_state_dir=tmp_path / "autopilot",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        metrics_history_db=tmp_path / "metrics.db",
        power_profile_file=tmp_path / "power-profile.json",
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
        quality_chains_dir=tmp_path / "quality-chains",
        cve_cache_dir=tmp_path / "cve-cache",
        cve_report_file=tmp_path / "cve-report.json",
        cve_watch_config_file=tmp_path / "cve-watch.json",
    )


class _FakeLoopManager:
    """Deterministic stub for RefactorAuditLoopManager / SecurityAuditLoopManager."""

    def __init__(
        self,
        *,
        final_phase: str = "clean",
        rounds: int = 1,
        bounces: int = 0,
        delay_sec: float = 0.0,
        gate: threading.Event | None = None,
        on_start: Any = None,
        error_msg: str | None = None,
    ) -> None:
        self.final_phase = final_phase
        self.rounds = rounds
        self.bounces = bounces
        self.delay_sec = delay_sec
        self.gate = gate
        self.on_start = on_start
        self.error_msg = error_msg
        self.started_projects: list[str] = []
        self.stopped_projects: list[str] = []
        self._lock = threading.Lock()
        self._states: dict[str, dict[str, Any]] = {}

    def get_status(self, project: str) -> dict[str, Any]:
        with self._lock:
            return dict(
                self._states.get(
                    project,
                    {
                        "project": project,
                        "running": False,
                        "phase": "idle",
                        "round": 0,
                        "history": [],
                    },
                )
            )

    def start_loop(self, project: str, **_kwargs: Any) -> dict[str, Any]:
        self.started_projects.append(project)
        if self.on_start:
            self.on_start(project)
        with self._lock:
            self._states[project] = {
                "project": project,
                "running": True,
                "phase": "auditing",
                "round": 1,
                "history": [],
            }

        def _finish() -> None:
            if self.gate is not None:
                self.gate.wait(timeout=5.0)
            if self.delay_sec > 0:
                time.sleep(self.delay_sec)
            history = [
                {
                    "round": idx + 1,
                    "matching_count": 1 if idx < self.bounces else 0,
                    "ticket_keys": [f"TKT-{idx + 1}"] if idx < self.bounces else [],
                }
                for idx in range(max(1, self.rounds))
            ]
            with self._lock:
                if self._states.get(project, {}).get("phase") == "stopped":
                    return
                self._states[project] = {
                    "project": project,
                    "running": False,
                    "phase": self.final_phase,
                    "round": self.rounds,
                    "history": history,
                    "last_error": self.error_msg if self.final_phase == "failed" else None,
                    "friction_summary": self.error_msg,
                }

        threading.Thread(target=_finish, daemon=True).start()
        return self.get_status(project)

    def stop_loop(self, project: str) -> dict[str, Any]:
        self.stopped_projects.append(project)
        with self._lock:
            self._states[project] = {
                "project": project,
                "running": False,
                "phase": "stopped",
                "round": 1,
                "history": [],
            }
        if self.gate is not None:
            self.gate.set()
        return self.get_status(project)


class _FakeCveManager:
    """Deterministic stub for CveResearcherManager."""

    def __init__(
        self,
        *,
        status: str = "ok",
        findings: list[CveFinding] | None = None,
        error: str | None = None,
        on_scan: Any = None,
    ) -> None:
        self.status = status
        self.findings = list(findings or [])
        self.error = error
        self.on_scan = on_scan
        self.calls: list[dict[str, Any]] = []

    def get_status(self) -> CveResearcherStatusPayload:
        return CveResearcherStatusPayload(status="idle", running=False)

    def run_scan_sync(
        self,
        *,
        trigger: str = "manual",
        project: str | None = None,
        force_refresh: bool = False,
    ) -> CveResearcherStatusPayload:
        self.calls.append({"trigger": trigger, "project": project, "force_refresh": force_refresh})
        if self.on_scan:
            self.on_scan(project)
        return CveResearcherStatusPayload(
            status=self.status,  # type: ignore[arg-type]
            running=False,
            findings=list(self.findings),
            severity_counts=CveSeverityCounts(total=len(self.findings)),
            error=self.error,
        )


def _wait_chain_terminal(
    mgr: QualityChainManager, project: str, timeout: float = 5.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = mgr.get_status(project)
        if not st.running:
            return st.model_dump()
        time.sleep(0.01)
    return mgr.get_status(project).model_dump()


def test_full_chain_order_and_commit_aware_head_skip_and_force_retrigger(tmp_path: Path) -> None:
    """Runs Refactor -> Security -> CVE -> Clean, skips unchanged HEAD in <1s, allows force."""
    settings = _make_settings(tmp_path, ("alpha-app",))
    order: list[str] = []
    head_sha = "1234567890abcdef1234567890abcdef12345678"

    ref_mgr = _FakeLoopManager(
        final_phase="clean", rounds=2, bounces=1, on_start=lambda _p: order.append("refactor")
    )
    sec_mgr = _FakeLoopManager(
        final_phase="clean", rounds=1, bounces=0, on_start=lambda _p: order.append("security")
    )
    cve_mgr = _FakeCveManager(status="ok", findings=[], on_scan=lambda _p: order.append("cve"))

    mgr = QualityChainManager(
        settings,
        refactor_loop_manager=ref_mgr,
        security_loop_manager=sec_mgr,
        cve_researcher_manager=cve_mgr,
        head_resolver=lambda _pdir: head_sha,
        poll_interval_sec=0.01,
    )

    started = mgr.start_chain("alpha-app", trigger="post_ship")
    assert started.running is True
    assert started.stage == "refactor"
    assert started.trigger == "post_ship"

    done = _wait_chain_terminal(mgr, "alpha-app")
    assert order == ["refactor", "security", "cve"]
    assert done["stage"] == "clean"
    assert done["running"] is False
    assert done["is_head_clean"] is True
    assert done["last_clean_refactor_commit"] == head_sha
    assert done["last_clean_security_commit"] == head_sha
    assert done["last_clean_chain_commit"] == head_sha
    assert done["stages"]["refactor"]["status"] == "done"
    assert done["stages"]["refactor"]["rounds"] == 2
    assert done["stages"]["refactor"]["bounces"] == 1
    assert done["stages"]["security"]["status"] == "done"
    assert done["stages"]["cve"]["status"] == "done"

    persisted = json.loads((settings.quality_chains_dir / "alpha-app.json").read_text("utf-8"))
    assert persisted["last_clean_chain_commit"] == head_sha

    # Zero wasted runs: same HEAD with force=False returns skipped_clean in < 1s
    t0 = time.monotonic()
    skipped = mgr.start_chain("alpha-app", force=False, trigger="overnight")
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    assert skipped.running is False
    assert skipped.stage == "skipped_clean"
    assert skipped.is_head_clean is True
    assert skipped.stages.refactor.status == "skipped"
    assert order == ["refactor", "security", "cve"]

    # Force retrigger runs full chain even though HEAD matches last_clean_chain_commit
    forced = mgr.start_chain("alpha-app", force=True, trigger="manual")
    assert forced.running is True
    assert forced.force is True
    done2 = _wait_chain_terminal(mgr, "alpha-app")
    assert done2["stage"] == "clean"
    assert order == ["refactor", "security", "cve", "refactor", "security", "cve"]


def test_failure_propagation_stops_chain_cleanly_at_each_stage(tmp_path: Path) -> None:
    """Refactor/Security/CVE failures halt downstream stages and never mark HEAD clean."""
    settings = _make_settings(tmp_path, ("proj-a", "proj-b", "proj-c"))
    head_sha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

    # 1. Refactor stalled -> Security & CVE never called
    ref_fail = _FakeLoopManager(final_phase="stalled", error_msg="No progress on R2")
    sec_ok = _FakeLoopManager(final_phase="clean")
    cve_ok = _FakeCveManager(status="ok")
    mgr1 = QualityChainManager(
        settings,
        refactor_loop_manager=ref_fail,
        security_loop_manager=sec_ok,
        cve_researcher_manager=cve_ok,
        head_resolver=lambda _d: head_sha,
        poll_interval_sec=0.01,
    )
    mgr1.start_chain("proj-a")
    res1 = _wait_chain_terminal(mgr1, "proj-a")
    assert res1["stage"] == "failed"
    assert res1["stages"]["refactor"]["status"] == "failed"
    assert res1["stages"]["security"]["status"] == "pending"
    assert res1["last_clean_chain_commit"] is None
    assert sec_ok.started_projects == []
    assert cve_ok.calls == []

    # 2. Security failed -> CVE never called
    ref_ok = _FakeLoopManager(final_phase="clean")
    sec_fail = _FakeLoopManager(final_phase="failed", error_msg="Audit CLI crashed")
    cve_ok2 = _FakeCveManager(status="ok")
    mgr2 = QualityChainManager(
        settings,
        refactor_loop_manager=ref_ok,
        security_loop_manager=sec_fail,
        cve_researcher_manager=cve_ok2,
        head_resolver=lambda _d: head_sha,
        poll_interval_sec=0.01,
    )
    mgr2.start_chain("proj-b")
    res2 = _wait_chain_terminal(mgr2, "proj-b")
    assert res2["stage"] == "failed"
    assert res2["stages"]["refactor"]["status"] == "done"
    assert res2["stages"]["security"]["status"] == "failed"
    assert res2["last_clean_refactor_commit"] == head_sha
    assert res2["last_clean_chain_commit"] is None
    assert cve_ok2.calls == []

    # 3. CVE unaddressed critical finding -> chain fails and last_clean_chain_commit stays None
    crit_finding = CveFinding(
        id="GHSA-1111-2222-3333",
        ecosystem="pypi",
        package="requests",
        normalized_name="requests",
        installed_versions=["2.31.0"],
        severity="critical",
        summary="Critical TLS bug",
        projects=["proj-c"],
        ticket_id=None,
    )
    mgr3 = QualityChainManager(
        settings,
        refactor_loop_manager=_FakeLoopManager(final_phase="clean"),
        security_loop_manager=_FakeLoopManager(final_phase="clean"),
        cve_researcher_manager=_FakeCveManager(status="ok", findings=[crit_finding]),
        head_resolver=lambda _d: head_sha,
        poll_interval_sec=0.01,
    )
    mgr3.start_chain("proj-c")
    res3 = _wait_chain_terminal(mgr3, "proj-c")
    assert res3["stage"] == "failed"
    assert res3["stages"]["refactor"]["status"] == "done"
    assert res3["stages"]["security"]["status"] == "done"
    assert res3["stages"]["cve"]["status"] == "failed"
    assert "critical/high" in (res3["last_error"] or "")
    assert res3["last_clean_chain_commit"] is None


def test_preserve_for_resume_and_resume_interrupted_chains(tmp_path: Path) -> None:
    """Graceful shutdown preserves active stage and restart resumes without re-running refactor."""
    settings = _make_settings(tmp_path, ("beta-svc",))
    head_sha = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    sec_gate = threading.Event()
    sec_started = threading.Event()

    ref1 = _FakeLoopManager(final_phase="clean")
    sec1 = _FakeLoopManager(
        final_phase="clean",
        gate=sec_gate,
        on_start=lambda _p: sec_started.set(),
    )
    cve1 = _FakeCveManager(status="ok")
    mgr1 = QualityChainManager(
        settings,
        refactor_loop_manager=ref1,
        security_loop_manager=sec1,
        cve_researcher_manager=cve1,
        head_resolver=lambda _d: head_sha,
        poll_interval_sec=0.01,
    )
    mgr1.start_chain("beta-svc")
    assert sec_started.wait(timeout=3.0)

    # Graceful server shutdown preserves chain at 'security' stage
    mgr1.shutdown(preserve_for_resume=True)
    sec_gate.set()

    persisted = json.loads((settings.quality_chains_dir / "beta-svc.json").read_text("utf-8"))
    assert persisted["running"] is True
    assert persisted["resume_on_restart"] is True
    assert persisted["stage"] == "security"

    # Restart with fresh manager: resumes at security -> cve -> clean without re-running refactor!
    ref2 = _FakeLoopManager(final_phase="clean")
    sec2 = _FakeLoopManager(final_phase="clean")
    cve2 = _FakeCveManager(status="ok")
    mgr2 = QualityChainManager(
        settings,
        refactor_loop_manager=ref2,
        security_loop_manager=sec2,
        cve_researcher_manager=cve2,
        head_resolver=lambda _d: head_sha,
        poll_interval_sec=0.01,
    )
    resumed = mgr2.resume_interrupted_chains()
    assert resumed == ["beta-svc"]

    final = _wait_chain_terminal(mgr2, "beta-svc")
    assert final["stage"] == "clean"
    assert final["last_clean_chain_commit"] == head_sha
    assert ref2.started_projects == []
    assert sec2.started_projects == ["beta-svc"]
    assert len(cve2.calls) == 1


def test_stop_chain_and_overnight_concurrency_cap(tmp_path: Path) -> None:
    """Stop halts active inner loop; overnight skips clean repos and caps concurrency."""
    settings = _make_settings(tmp_path, ("app-1", "app-2", "app-3"))
    heads = {
        "app-1": "1111111111111111111111111111111111111111",
        "app-2": "2222222222222222222222222222222222222222",
        "app-3": "3333333333333333333333333333333333333333",
    }
    # Pre-mark app-1 as clean at its current HEAD
    settings.quality_chains_dir.mkdir(parents=True, exist_ok=True)
    (settings.quality_chains_dir / "app-1.json").write_text(
        json.dumps(
            {
                "project": "app-1",
                "running": False,
                "stage": "clean",
                "head_commit": heads["app-1"],
                "last_clean_chain_commit": heads["app-1"],
            }
        ),
        encoding="utf-8",
    )

    gate = threading.Event()
    ref_started = threading.Event()
    ref_mgr = _FakeLoopManager(
        final_phase="clean", gate=gate, on_start=lambda _p: ref_started.set()
    )
    mgr = QualityChainManager(
        settings,
        refactor_loop_manager=ref_mgr,
        security_loop_manager=_FakeLoopManager(final_phase="clean"),
        cve_researcher_manager=_FakeCveManager(status="ok"),
        head_resolver=lambda pdir: heads.get(pdir.name),
        poll_interval_sec=0.01,
    )

    overnight = mgr.trigger_overnight_chains(max_concurrent=1)
    assert overnight.skipped_clean == ["app-1"]
    assert overnight.started == ["app-2"]
    assert overnight.queued == ["app-3"]
    assert ref_started.wait(timeout=3.0)

    stopped = mgr.stop_chain("app-2")
    assert stopped.running is False
    assert stopped.stage == "stopped"
    assert "app-2" in ref_mgr.stopped_projects
    gate.set()


def test_symlink_oversized_and_corrupt_state_files_handled_safely(tmp_path: Path) -> None:
    """Refuses symlinked dirs/files, ignores >256 KiB and corrupt JSON safely."""
    settings = _make_settings(tmp_path, ("safe-app", "sym-app", "big-app", "bad-app"))
    chains_dir = settings.quality_chains_dir
    chains_dir.mkdir(parents=True, exist_ok=True)

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"project": "sym-app", "stage": "clean"}), encoding="utf-8")
    (chains_dir / "sym-app.json").symlink_to(outside)

    (chains_dir / "big-app.json").write_text(
        json.dumps({"project": "big-app", "last_error": "x" * (MAX_CHAIN_STATE_BYTES + 512)}),
        encoding="utf-8",
    )
    (chains_dir / "bad-app.json").write_text("{corrupt json", encoding="utf-8")

    mgr = QualityChainManager(
        settings,
        refactor_loop_manager=_FakeLoopManager(),
        security_loop_manager=_FakeLoopManager(),
        cve_researcher_manager=_FakeCveManager(),
        head_resolver=lambda _d: "cccccccccccccccccccccccccccccccccccccccc",
    )
    payload = mgr.list_chains()
    assert payload.total_count == 4
    by_proj = {c.project: c for c in payload.chains}
    assert by_proj["sym-app"].stage == "idle"
    assert by_proj["big-app"].stage == "idle"
    assert by_proj["bad-app"].stage == "idle"

    with pytest.raises(QualityChainError) as exc_info:
        mgr.start_chain("sym-app")
    assert exc_info.value.status_code == 400

    with pytest.raises(QualityChainError) as bad_name_exc:
        mgr.start_chain("../escape")
    assert bad_name_exc.value.status_code == 400


def test_quality_chain_api_routes_and_csrf_host_protection(tmp_path: Path) -> None:
    """Tests GET/POST quality-chain routes plus CSRF & Host header middleware."""
    settings = _make_settings(tmp_path, ("demo-app",))
    app = create_app(settings)
    qcm = app.state.quality_chain_manager
    qcm._head_resolver = lambda _d: "dddddddddddddddddddddddddddddddddddddddd"
    qcm._refactor_mgr = _FakeLoopManager(final_phase="clean")
    qcm._security_mgr = _FakeLoopManager(final_phase="clean")
    qcm._cve_mgr = _FakeCveManager(status="ok")
    qcm._poll_interval_sec = 0.01

    client = TestClient(app)

    # GET /api/quality-chains
    r_list = client.get("/api/quality-chains")
    assert r_list.status_code == 200
    body = r_list.json()
    assert body["total_count"] == 1
    assert body["active_count"] == 0
    assert body["chains"][0]["project"] == "demo-app"

    # Cross-origin POST rejected (CSRF middleware)
    r_csrf = client.post(
        "/api/projects/demo-app/quality-chain/start",
        headers={"Origin": "https://evil.example"},
        json={"force": True},
    )
    assert r_csrf.status_code == 403

    # Invalid Host header rejected
    r_host = client.get("/api/quality-chains", headers={"Host": "evil.example"})
    assert r_host.status_code == 421

    # Valid start -> completes clean
    r_start = client.post(
        "/api/projects/demo-app/quality-chain/start",
        json={"force": False, "trigger": "manual"},
    )
    assert r_start.status_code == 200
    assert r_start.json()["running"] is True

    _wait_chain_terminal(qcm, "demo-app")
    r_after = client.get("/api/quality-chains").json()
    assert r_after["chains"][0]["stage"] == "clean"
    assert r_after["chains"][0]["is_head_clean"] is True

    # Overnight endpoint skips now-clean demo-app
    r_ov = client.post("/api/quality-chains/run-overnight", json={"max_concurrent": 1})
    assert r_ov.status_code == 200
    assert r_ov.json()["skipped_clean"] == ["demo-app"]
    assert r_ov.json()["started"] == []

    # Stop endpoint returns 200 idempotently when idle/clean
    r_stop = client.post("/api/projects/demo-app/quality-chain/stop")
    assert r_stop.status_code == 200
    assert r_stop.json()["running"] is False
