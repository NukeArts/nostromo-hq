"""Deterministic tests for TKT-0039 Autopilot status, pause/resume, and Sweep Now controls."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from nostromo_hq.app import create_app
from nostromo_hq.collectors import (
    AutopilotControlError,
    collect_autopilot_status,
    set_autopilot_enabled,
    trigger_autopilot_sweep,
)
from nostromo_hq.config import DEFAULT_AUTOPILOT_STATE_DIR, DashboardSettings
from nostromo_hq.models import (
    AutopilotStatus,
    AutopilotToggleRequest,
    ContainersSnapshot,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def _parse_css_tokens(css: str) -> dict[str, str]:
    root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    assert root_match is not None, ":root block not found in styles.css"
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_match.group(1)):
        tokens[name.strip()] = value.strip()
    return tokens


def _completed(stdout: str = "", stderr: str = "", returncode: int = 0) -> Any:
    return subprocess.CompletedProcess(
        args=["systemctl"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _mock_systemctl(
    monkeypatch: pytest.MonkeyPatch,
    *,
    timer_stdout: str = (
        "ActiveState=active\n"
        "SubState=waiting\n"
        "LastTriggerUSec=Sat 2026-12-12 13:12:40 CET\n"
        "NextElapseUSecRealtime=\n"
    ),
    timer_rc: int = 0,
    service_stdout: str = (
        "ActiveState=inactive\nSubState=dead\nExecMainStartTimestamp=Sat 2026-12-12 13:12:40 CET\n"
    ),
    service_rc: int = 0,
    list_timers_stdout: str | None = None,
    list_timers_rc: int = 0,
    start_rc: int = 0,
    start_stderr: str = "",
    on_start: Any = None,
) -> list[list[str]]:
    """Patch subprocess.run inside collectors.autopilot with deterministic systemctl responses."""
    if list_timers_stdout is None:
        list_timers_stdout = json.dumps(
            [
                {
                    "next": 1797078300_000000,
                    "left": 180_000000,
                    "last": 1797077560_942702,
                    "passed": 120_000000,
                    "unit": "nostromo-autopilot.timer",
                    "activates": "nostromo-autopilot.service",
                }
            ]
        )

    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        calls.append(list(cmd))
        if "list-timers" in cmd:
            return _completed(stdout=list_timers_stdout, returncode=list_timers_rc)
        if "show" in cmd and "nostromo-autopilot.timer" in cmd:
            return _completed(stdout=timer_stdout, returncode=timer_rc)
        if "show" in cmd and "nostromo-autopilot.service" in cmd:
            return _completed(stdout=service_stdout, returncode=service_rc)
        if "start" in cmd and "nostromo-autopilot.service" in cmd:
            if on_start is not None:
                on_start(cmd)
            return _completed(stderr=start_stderr, returncode=start_rc)
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", fake_run)
    return calls


# ---------------------------------------------------------------------------
# AC-1: Config & Schema
# ---------------------------------------------------------------------------


def test_ac1_config_default_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """AC-1: autopilot_state_dir defaults to ~/.local/share/nostromo-autopilot and honors env."""
    monkeypatch.delenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", raising=False)
    default_settings = DashboardSettings.from_env()
    assert default_settings.autopilot_state_dir == DEFAULT_AUTOPILOT_STATE_DIR
    assert default_settings.autopilot_state_dir == (
        Path.home() / ".local" / "share" / "nostromo-autopilot"
    )

    # Whitespace-only env falls back to default
    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", "   ")
    assert DashboardSettings.from_env().autopilot_state_dir == DEFAULT_AUTOPILOT_STATE_DIR

    # Trimmed + expanded custom path
    custom_dir = tmp_path / "custom-ap"
    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", f"  {custom_dir}  ")
    assert DashboardSettings.from_env().autopilot_state_dir == custom_dir

    # Tilde expansion
    monkeypatch.setenv("NOSTROMO_HQ_AUTOPILOT_STATE_DIR", "  ~/custom-autopilot-dir  ")
    assert DashboardSettings.from_env().autopilot_state_dir == Path.home() / "custom-autopilot-dir"


def test_ac1_models_strict_boolean_and_forbid_extra() -> None:
    """AC-1 & GÖDEL Probe 2: AutopilotToggleRequest enforces strict bool and forbids extra keys."""
    assert AutopilotToggleRequest.model_validate({"enabled": True}).enabled is True
    assert AutopilotToggleRequest.model_validate({"enabled": False}).enabled is False

    for bad in (
        {},
        {"enabled": "true"},
        {"enabled": "false"},
        {"enabled": 1},
        {"enabled": 0},
        {"enabled": None},
        {"enabled": []},
        {"enabled": True, "extra": "forbidden"},
    ):
        with pytest.raises(ValidationError):
            AutopilotToggleRequest.model_validate(bad)

    status = AutopilotStatus(
        enabled=True,
        paused=False,
        timer_active=True,
        sweep_running=False,
        next_run_at="2026-12-12T13:25:00+01:00",
        last_run_at="2026-12-12T13:12:40+01:00",
        pause_file="/tmp/PAUSED",
    )
    dumped = status.model_dump()
    assert set(dumped.keys()) == {
        "enabled",
        "paused",
        "timer_active",
        "sweep_running",
        "next_run_at",
        "last_run_at",
        "pause_file",
    }


# ---------------------------------------------------------------------------
# AC-2: Collector, Monotonic Timer Parsing, Oneshot Detection & Read APIs
# ---------------------------------------------------------------------------


def test_ac2_collector_monotonic_timer_and_oneshot_sweeping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2: Parses list-timers epoch microseconds and detects Type=oneshot activating/start."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    _mock_systemctl(
        monkeypatch,
        service_stdout=(
            "ActiveState=activating\n"
            "SubState=start\n"
            "ExecMainStartTimestamp=Sat 2026-12-12 13:12:40 CET\n"
        ),
    )

    status = collect_autopilot_status(settings)
    assert status.enabled is True
    assert status.paused is False
    assert status.timer_active is True
    assert status.sweep_running is True
    assert status.pause_file == str((settings.autopilot_state_dir / "PAUSED").resolve())
    assert status.next_run_at is not None
    assert status.last_run_at is not None
    # Both must be valid timezone-aware ISO-8601 timestamps
    parsed_next = datetime.fromisoformat(status.next_run_at)
    parsed_last = datetime.fromisoformat(status.last_run_at)
    assert parsed_next.tzinfo is not None
    assert parsed_last.tzinfo is not None


def test_ac2_collector_fallbacks_when_list_timers_malformed_or_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2 & GÖDEL Probe 4: Falls back cleanly to systemctl show timestamps on bad JSON."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )

    # Case 1: Invalid JSON from list-timers -> falls back to systemctl show timestamps
    _mock_systemctl(
        monkeypatch,
        timer_stdout=(
            "ActiveState=active\n"
            "SubState=waiting\n"
            "LastTriggerUSec=Sat 2026-12-12 13:12:40 UTC\n"
            "NextElapseUSecRealtime=Sat 2026-12-12 13:20:00 UTC\n"
        ),
        list_timers_stdout="{not-valid-json",
    )
    status = collect_autopilot_status(settings)
    assert status.timer_active is True
    assert status.sweep_running is False
    assert status.next_run_at is not None
    assert status.last_run_at is not None
    assert datetime.fromisoformat(status.next_run_at).tzinfo is not None
    assert datetime.fromisoformat(status.last_run_at).tzinfo is not None

    # Case 2: UINT64_MAX / null / bool values in list-timers JSON -> safely ignored, no crash
    _mock_systemctl(
        monkeypatch,
        timer_stdout=(
            "ActiveState=active\n"
            "SubState=waiting\n"
            "LastTriggerUSec=\n"
            "NextElapseUSecRealtime=infinity\n"
        ),
        service_stdout=(
            "ActiveState=inactive\n"
            "SubState=dead\n"
            "ExecMainStartTimestamp=Sat 2026-12-12 13:10:00 +0100\n"
        ),
        list_timers_stdout=json.dumps(
            [
                {
                    "next": 18446744073709551615,
                    "last": None,
                    "unit": "nostromo-autopilot.timer",
                }
            ]
        ),
    )
    status2 = collect_autopilot_status(settings)
    assert status2.next_run_at is None
    assert status2.last_run_at is not None


def test_ac2_read_api_and_dashboard_integration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-2: GET /api/autopilot and GET /api/dashboard return identical AutopilotStatus."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    _mock_systemctl(monkeypatch)
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_containers", lambda _s: ContainersSnapshot(available=True)
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="http://127.0.0.1:8081"),
    )

    client = TestClient(create_app(settings))
    ap_resp = client.get("/api/autopilot")
    assert ap_resp.status_code == 200
    ap_body = ap_resp.json()
    assert ap_body["enabled"] is True
    assert ap_body["paused"] is False
    assert ap_body["timer_active"] is True
    assert ap_body["sweep_running"] is False

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash_body = dash_resp.json()
    # Preserves all existing top-level keys + adds autopilot
    for key in (
        "generated_at",
        "metrics",
        "workspaces",
        "telemetry",
        "workloads",
        "agents",
        "tickets",
        "crew",
        "autopilot",
    ):
        assert key in dash_body
    assert dash_body["autopilot"] == ap_body


# ---------------------------------------------------------------------------
# AC-3: Pause / Resume API & Idempotency
# ---------------------------------------------------------------------------


def test_ac3_pause_resume_api_creates_removes_pause_file_idempotently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-3 & GÖDEL Probe 2: POST /api/autopilot toggles PAUSED idempotently; rejects bad JSON."""
    # Point autopilot_state_dir to a nested non-existent directory to verify mkdir(parents=True)
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    settings = settings.model_copy(update={"autopilot_state_dir": tmp_path / "nested" / "ap"})
    _mock_systemctl(monkeypatch)
    client = TestClient(create_app(settings))
    pause_file = settings.autopilot_state_dir / "PAUSED"
    assert not pause_file.exists()

    # Pause (creates parent dirs + PAUSED)
    r1 = client.post("/api/autopilot", json={"enabled": False})
    assert r1.status_code == 200
    assert r1.json()["enabled"] is False
    assert r1.json()["paused"] is True
    assert pause_file.is_file()

    # Idempotent second pause
    r2 = client.post("/api/autopilot", json={"enabled": False})
    assert r2.status_code == 200
    assert r2.json()["paused"] is True
    assert pause_file.is_file()

    # Resume (deletes PAUSED)
    r3 = client.post("/api/autopilot", json={"enabled": True})
    assert r3.status_code == 200
    assert r3.json()["enabled"] is True
    assert r3.json()["paused"] is False
    assert not pause_file.exists()

    # Idempotent second resume when PAUSED already absent
    r4 = client.post("/api/autopilot", json={"enabled": True})
    assert r4.status_code == 200
    assert r4.json()["enabled"] is True
    assert not pause_file.exists()

    # Strict validation -> HTTP 422
    for invalid in (
        {"enabled": "false"},
        {"enabled": "true"},
        {"enabled": 1},
        {"enabled": 0},
        {"enabled": True, "unknown": 1},
        {},
    ):
        bad_resp = client.post("/api/autopilot", json=invalid)
        assert bad_resp.status_code == 422, (
            f"Expected 422 for {invalid!r}, got {bad_resp.status_code}"
        )


# ---------------------------------------------------------------------------
# AC-4: Sweep Now Trigger API & Paused-While-Sweeping Guard
# ---------------------------------------------------------------------------


def test_ac4_trigger_api_success_and_409_conflicts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4 & GÖDEL Probe 1: 202 when active+idle; 409 when paused, sweeping, or both."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    started_flag = {"sweeping": False}

    def fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        if "start" in cmd:
            assert cmd == [
                "systemctl",
                "--user",
                "start",
                "--no-block",
                "nostromo-autopilot.service",
            ]
            started_flag["sweeping"] = True
            return _completed(returncode=0)
        if "show" in cmd and "nostromo-autopilot.timer" in cmd:
            return _completed(stdout="ActiveState=active\nSubState=waiting\n")
        if "show" in cmd and "nostromo-autopilot.service" in cmd:
            if started_flag["sweeping"]:
                return _completed(stdout="ActiveState=activating\nSubState=start\n")
            return _completed(stdout="ActiveState=inactive\nSubState=dead\n")
        if "list-timers" in cmd:
            return _completed(stdout="[]")
        raise AssertionError(cmd)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", fake_run)
    client = TestClient(create_app(settings))

    # 1. Active & idle -> 202 Accepted and fresh status shows sweep_running=True
    r_ok = client.post("/api/autopilot/trigger")
    assert r_ok.status_code == 202
    assert r_ok.json()["sweep_running"] is True
    assert r_ok.json()["enabled"] is True

    # 2. Already sweeping -> 409 Conflict
    r_busy = client.post("/api/autopilot/trigger")
    assert r_busy.status_code == 409
    assert "already running" in r_busy.json()["detail"].lower()

    # 3. Paused-While-Sweeping -> PAUSED exists AND service still activating -> 409 Conflict
    r_pause = client.post("/api/autopilot", json={"enabled": False})
    assert r_pause.status_code == 200
    assert r_pause.json()["paused"] is True
    assert r_pause.json()["sweep_running"] is True
    r_paused_sweep = client.post("/api/autopilot/trigger")
    assert r_paused_sweep.status_code == 409

    # 4. Paused & idle -> 409 Conflict
    started_flag["sweeping"] = False
    r_paused_idle = client.post("/api/autopilot/trigger")
    assert r_paused_idle.status_code == 409
    assert "paused" in r_paused_idle.json()["detail"].lower()


# ---------------------------------------------------------------------------
# AC-5: Graceful Degradation Without systemctl
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure_mode",
    ["missing", "timeout", "nonzero"],
)
def test_ac5_graceful_degradation_without_systemctl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_mode: str,
) -> None:
    """AC-5 & GÖDEL Probe 4: Never 500 on missing/timeout/non-zero systemctl; trigger -> 503."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )

    def failing_run(cmd: list[str], **_kwargs: Any) -> Any:
        if failure_mode == "missing":
            raise FileNotFoundError("systemctl")
        if failure_mode == "timeout":
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=4.5)
        return _completed(stderr="Failed to connect to bus: No medium found", returncode=1)

    monkeypatch.setattr("nostromo_hq.collectors.autopilot.subprocess.run", failing_run)
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: None)
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_containers", lambda _s: ContainersSnapshot(available=True)
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="http://127.0.0.1:8081"),
    )

    client = TestClient(create_app(settings))

    # GET /api/autopilot -> 200 with accurate file state & degraded unit defaults
    r_get = client.get("/api/autopilot")
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["enabled"] is True
    assert body["paused"] is False
    assert body["timer_active"] is False
    assert body["sweep_running"] is False
    assert body["next_run_at"] is None
    assert body["last_run_at"] is None

    # GET /api/dashboard -> 200 with same autopilot block
    r_dash = client.get("/api/dashboard")
    assert r_dash.status_code == 200
    assert r_dash.json()["autopilot"] == body

    # POST /api/autopilot -> 200 still toggles PAUSED cleanly without systemctl
    r_pause = client.post("/api/autopilot", json={"enabled": False})
    assert r_pause.status_code == 200
    assert r_pause.json()["paused"] is True
    assert r_pause.json()["enabled"] is False

    r_resume = client.post("/api/autopilot", json={"enabled": True})
    assert r_resume.status_code == 200
    assert r_resume.json()["paused"] is False

    # POST /api/autopilot/trigger -> 503 Service Unavailable (never 500)
    r_trig = client.post("/api/autopilot/trigger")
    assert r_trig.status_code == 503
    assert r_trig.json()["detail"]

    # Direct controller call raises AutopilotControlError(503)
    with pytest.raises(AutopilotControlError) as exc_info:
        trigger_autopilot_sweep(settings)
    assert exc_info.value.status_code == 503

    # Direct set_autopilot_enabled succeeds cleanly
    res = set_autopilot_enabled(settings, False)
    assert res.paused is True


# ---------------------------------------------------------------------------
# AC-6, AC-7 & DES-1..DES-8: Static HTML, CSS, WCAG AA, Security & Content-Hash Parity
# ---------------------------------------------------------------------------


class _AutopilotHtmlAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.all_ids: list[str] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.title_attrs: list[tuple[str, str | None]] = []
        self.primary_buttons: list[str] = []
        self.header_badges: dict[str, list[str]] = {"overview": [], "boss": []}
        self._stack: list[tuple[str, dict[str, str | None]]] = []

    def _in_class(self, class_name: str) -> bool:
        return any(class_name in (attrs.get("class") or "").split() for _, attrs in self._stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        self._stack.append((tag, attr_map))

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))

        elem_id = attr_map.get("id")
        if elem_id:
            self.all_ids.append(elem_id)
            self.elements_by_id[elem_id] = (tag, attr_map)

        if "title" in attr_map:
            self.title_attrs.append((tag, elem_id))

        classes = (attr_map.get("class") or "").split()
        if tag == "button" and "btn-primary" in classes:
            self.primary_buttons.append(elem_id or "<unnamed>")

        if "badge" in classes:
            if self._in_class("overview-active-crews-header"):
                self.header_badges["overview"].append(elem_id or "<unnamed>")
            if self._in_class("boss-active-crews-header"):
                self.header_badges["boss"].append(elem_id or "<unnamed>")

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag:
                del self._stack[idx:]
                break


def test_ac7_static_html_css_wcag_aa_accent_budget_and_v22_parity(
    tmp_path: Path,
) -> None:
    """AC-7 & DES-1..DES-8: hash parity, WCAG AA >= 4.5:1, 1-CTA budget, zero title/innerHTML."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    client = TestClient(create_app(settings))

    root_resp = client.get("/")
    parser = _AutopilotHtmlAuditParser()
    parser.feed(root_resp.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_resp = client.get(parser.stylesheets[0])
    css_raw = client.get("/static/styles.css")
    js_resp = client.get(parser.scripts[0])
    js_raw = client.get("/static/app.js")

    for resp in (root_resp, css_resp, css_raw, js_resp, js_raw):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_raw.content).hexdigest()[:8]}"
    )
    assert parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_raw.content).hexdigest()[:8]}"

    assert css_resp.content == css_raw.content
    assert js_resp.content == js_raw.content

    css = css_resp.text
    js = js_resp.text

    assert len(parser.all_ids) == len(set(parser.all_ids)), "Duplicate HTML IDs found"
    assert parser.title_attrs == [], f"Native title attributes forbidden: {parser.title_attrs}"

    # Strict 1-CTA accent budget: Sweep Now must NEVER be .btn-primary
    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]

    # Badge restraint: <= 1 badge per Active Crews header
    assert len(parser.header_badges["overview"]) == 1
    assert len(parser.header_badges["boss"]) == 1

    # Both Overview and #boss have synchronized Autopilot control clusters
    for scope in ("overview", "boss"):
        ctrl_tag, ctrl_attrs = parser.elements_by_id[f"{scope}-autopilot-controls"]
        assert ctrl_tag == "div"
        assert ctrl_attrs.get("data-autopilot-scope") == scope

        sw_tag, sw_attrs = parser.elements_by_id[f"{scope}-autopilot-switch"]
        assert sw_tag == "input"
        assert sw_attrs.get("type") == "checkbox"
        assert sw_attrs.get("role") == "switch"

        meta_tag, meta_attrs = parser.elements_by_id[f"{scope}-autopilot-meta"]
        assert meta_tag == "span"
        assert "badge" not in (meta_attrs.get("class") or "").split()
        assert meta_attrs.get("tabindex") == "0"
        assert meta_attrs.get("data-tooltip")

        btn_tag, btn_attrs = parser.elements_by_id[f"{scope}-autopilot-sweep-btn"]
        assert btn_tag == "button"
        btn_classes = (btn_attrs.get("class") or "").split()
        assert "btn-ghost" in btn_classes
        assert "btn-primary" not in btn_classes

    # Persistent #boss-active-crews markup exists in static HTML
    for boss_id in (
        "boss-active-crews-dot",
        "boss-active-crews-summary",
        "boss-active-crews-badge",
        "boss-active-crews-notice",
        "boss-active-crews-grid",
    ):
        assert boss_id in parser.elements_by_id

    # CSS brace balance & reduced motion & responsive breakpoints
    assert css.count("{") == css.count("}"), "Unbalanced CSS braces in styles.css"
    assert ".autopilot-controls" in css
    assert ".btn-ghost" in css
    assert ".autopilot-dot.is-sweeping" in css
    assert "@media (max-width: 960px)" in css
    assert "@media (max-width: 767px)" in css

    # WCAG AA contrast checks (>= 4.5:1) directly from :root tokens
    tokens = _parse_css_tokens(css)
    assert _contrast_ratio(tokens["--text-primary"], tokens["--bg-input"]) >= 4.5
    assert _contrast_ratio(tokens["--text-secondary"], tokens["--bg-input"]) >= 4.5
    assert _contrast_ratio(tokens["--text-secondary"], tokens["--bg-panel"]) >= 4.5
    assert _contrast_ratio(tokens["--text-primary"], tokens["--bg-panel"]) >= 4.5
    assert _contrast_ratio(tokens["--text-muted"], tokens["--bg-panel"]) >= 4.5
    assert _contrast_ratio(tokens["--danger-text"], tokens["--danger-bg"]) >= 4.5

    # Security hygiene: zero unsafe DOM sinks in app.js
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in js, f"Unsafe DOM sink {sink!r} found in app.js"

    # Node syntax check on app.js
    node_bin = _find_node_binary()
    if node_bin is not None:
        js_file = tmp_path / "app.js"
        js_file.write_text(js, encoding="utf-8")
        check_proc = subprocess.run(
            [node_bin, "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert check_proc.returncode == 0, f"node --check failed: {check_proc.stderr}"


# ---------------------------------------------------------------------------
# AC-6 & GÖDEL Probes 1, 3, 5: Interactive Node/DOM Synchronization & Edge Cases
# ---------------------------------------------------------------------------


def test_ac6_node_dom_autopilot_sync_state_matrix_guards_and_focus_retention(
    tmp_path: Path,
) -> None:
    """AC-6 & DES-5..DES-7: Verify state matrix, sync, click guard, errors & focus retention."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    client = TestClient(create_app(settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const js = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(el) {
    this.el = el;
    this.set = new Set();
  }
  _sync(cls) {
    this.set = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  }
  _write() {
    this.el._className = Array.from(this.set).join(" ");
  }
  add(...names) { names.forEach((n) => n && this.set.add(n)); this._write(); }
  remove(...names) { names.forEach((n) => this.set.delete(n)); this._write(); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) this.set.delete(name); else this.set.add(name);
    } else if (force) {
      this.set.add(name);
    } else {
      this.set.delete(name);
    }
    this._write();
    return this.set.has(name);
  }
  contains(name) { return this.set.has(name); }
}

class MockElement {
  constructor(tag, id = "") {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.id = id;
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.attrs = {};
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this._textContent = "";
    this._className = "";
    this.classList = new MockClassList(this);
    this.disabled = false;
    this.checked = false;
    this.value = "";
    this.hidden = false;
    this.tabIndex = 0;
    this.isConnected = true;
  }
  get className() { return this._className; }
  set className(val) { this._className = String(val || ""); this.classList._sync(this._className); }
  get firstChild() { return this.children[0] || null; }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children.forEach((c) => { c.parentNode = null; c.parentElement = null; });
    this.children = [];
  }
  appendChild(child) {
    if (child.parentNode && child.parentNode !== this) {
      const idx = child.parentNode.children.indexOf(child);
      if (idx !== -1) child.parentNode.children.splice(idx, 1);
    }
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx !== -1) {
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(evt, fn) { (this.listeners[evt] = this.listeners[evt] || []).push(fn); }
  dispatchEvent(evt, payload = {}) {
    const fns = this.listeners[evt] || [];
    for (const fn of fns) fn({ target: this, preventDefault() {}, ...payload });
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent("click");
  }
  focus() { documentMock.activeElement = this; }
  getBoundingClientRect() {
    return { top: 100, left: 100, bottom: 134, right: 200, width: 100, height: 34 };
  }
}

const byId = new Map();
function makeEl(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  if (id) byId.set(id, node);
  return node;
}

// Build persistent static DOM matching index.html for Overview & #boss Active Crews
const rootBody = makeEl("body", "body");
const tooltipEl = makeEl("nostromo-tooltip", "div", "nostromo-tooltip hidden");
rootBody.appendChild(tooltipEl);

function buildAutopilotClusterDom(scope) {
  const controls = makeEl(`${scope}-autopilot-controls`, "div", "autopilot-controls");
  controls.setAttribute("data-autopilot-scope", scope);
  const toggleWrap = makeEl(
    `${scope}-autopilot-toggle-wrap`,
    "label",
    "toggle-control autopilot-toggle is-paused"
  );
  const dot = makeEl(`${scope}-autopilot-dot`, "span", "autopilot-dot is-paused");
  const label = makeEl(`${scope}-autopilot-label`, "span", "autopilot-label");
  const sw = makeEl(`${scope}-autopilot-switch`, "input", "autopilot-switch");
  sw.setAttribute("role", "switch");
  sw.disabled = true;
  toggleWrap.appendChild(dot);
  toggleWrap.appendChild(label);
  toggleWrap.appendChild(sw);

  const meta = makeEl(`${scope}-autopilot-meta`, "span", "autopilot-meta mono");
  const sweepWrap = makeEl(
    `${scope}-autopilot-sweep-wrap`,
    "span",
    "autopilot-sweep-wrap is-disabled"
  );
  const sweepBtn = makeEl(
    `${scope}-autopilot-sweep-btn`,
    "button",
    "btn-ghost autopilot-sweep-btn"
  );
  sweepBtn.disabled = true;
  sweepWrap.appendChild(sweepBtn);

  controls.appendChild(toggleWrap);
  controls.appendChild(meta);
  controls.appendChild(sweepWrap);
  return controls;
}

const ovSection = makeEl("overview-active-crews", "section", "panel overview-active-crews");
const ovHeader = makeEl("", "div", "overview-active-crews-header");
ovHeader.appendChild(makeEl("overview-active-crews-title", "h2", "panel-title"));
ovHeader.appendChild(makeEl("overview-active-crews-badge", "span", "badge badge-neutral"));
ovHeader.appendChild(buildAutopilotClusterDom("overview"));
ovSection.appendChild(ovHeader);
ovSection.appendChild(
  makeEl(
    "overview-active-crews-notice",
    "div",
    "alert-banner overview-active-crews-alert hidden"
  )
);
ovSection.appendChild(makeEl("overview-active-crews-grid", "div", "overview-active-crews-grid"));
rootBody.appendChild(ovSection);

const bossSection = makeEl("boss-active-crews", "section", "panel boss-active-crews is-idle");
const bossHeader = makeEl("", "div", "boss-active-crews-header");
const bossHeaderLeft = makeEl("", "div", "boss-active-crews-header-left");
bossHeaderLeft.appendChild(makeEl("boss-active-crews-dot", "span", "boss-active-crews-dot"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-title", "h2", "boss-active-crews-title"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-summary", "span", "panel-meta mono"));
bossHeaderLeft.appendChild(makeEl("boss-active-crews-badge", "span", "badge badge-neutral"));
bossHeader.appendChild(bossHeaderLeft);
bossHeader.appendChild(buildAutopilotClusterDom("boss"));
bossSection.appendChild(bossHeader);
bossSection.appendChild(
  makeEl("boss-active-crews-notice", "div", "alert-banner boss-active-crews-alert hidden")
);
bossSection.appendChild(makeEl("boss-active-crews-grid", "div", "boss-active-crews-grid hidden"));
rootBody.appendChild(bossSection);

const docListeners = {};
const documentMock = {
  body: rootBody,
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) makeEl(id, "div");
    return byId.get(id);
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") {
      return makeEl("workloads-panel", "section", "panel panel-workloads");
    }
    return null;
  },
  querySelectorAll() { return []; },
  createElement(tag) { return new MockElement(tag); },
  createDocumentFragment() {
    return { children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  addEventListener(evt, fn) { (docListeners[evt] = docListeners[evt] || []).push(fn); },
};

let currentAutopilot = {
  enabled: true,
  paused: false,
  timer_active: true,
  sweep_running: false,
  next_run_at: "2026-12-12T13:25:00+01:00",
  last_run_at: "2026-12-12T13:12:40+01:00",
  pause_file: "/tmp/ap/PAUSED",
};
let currentCrewRuns = [];
let pendingPostResolve = null;
let nextPostHandler = null;
const fetchLog = [];

function buildDashboard() {
  return {
    generated_at: "2026-12-12T13:20:00+01:00",
    git_commit: "abc1234",
    metrics: { status: "ok" },
    workspaces: {
      status: "ok", workspace_dir: "/tmp/ws", total_projects: 0, dirty_projects: 0, projects: [],
    },
    telemetry: {
      status: "ok", telemetry_file: "/tmp/runs.jsonl", total_runs: 0, filtered_runs: 0,
      available_projects: [], available_roles: [], available_statuses: [],
      available_crews: [], runs: [],
    },
    workloads: {
      status: "ok", user: "agent", pytest_count: 0, chromium_count: 0, podman_count: 0,
      processes: [], containers: [],
    },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok", source: "http://127.0.0.1:8081", total: 0,
      by_status: {}, projects: [], tickets: [],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: currentCrewRuns },
    autopilot: currentAutopilot,
  };
}

async function fetchMock(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  fetchLog.push({ method, url, body: opts.body || null });
  if (url.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboard(); } };
  }
  if (nextPostHandler) {
    const handler = nextPostHandler;
    nextPostHandler = null;
    return await handler(url, opts);
  }
  throw new Error(`Unexpected fetch: ${method} ${url}`);
}

const windowMock = {
  location: { hash: "#overview" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn, _ms) { return setTimeout(fn, 10); },
  clearTimeout(id) { clearTimeout(id); },
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};

const flush = () => new Promise((r) => setTimeout(r, 25));

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ovSwitch = byId.get("overview-autopilot-switch");
  const bossSwitch = byId.get("boss-autopilot-switch");
  const ovLabel = byId.get("overview-autopilot-label");
  const bossLabel = byId.get("boss-autopilot-label");
  const ovMeta = byId.get("overview-autopilot-meta");
  const bossMeta = byId.get("boss-autopilot-meta");
  const ovDot = byId.get("overview-autopilot-dot");
  const bossDot = byId.get("boss-autopilot-dot");
  const ovSweep = byId.get("overview-autopilot-sweep-btn");
  const bossSweep = byId.get("boss-autopilot-sweep-btn");
  const ovSweepWrap = byId.get("overview-autopilot-sweep-wrap");
  const bossSweepWrap = byId.get("boss-autopilot-sweep-wrap");
  const ovNotice = byId.get("overview-active-crews-notice");
  const bossNotice = byId.get("boss-active-crews-notice");
  const refreshBtn = byId.get("refresh-btn");

  // 1. Initial Active (Scheduled) state synced across BOTH Overview & #boss
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(bossSwitch.checked, true);
  assert.strictEqual(ovSwitch.getAttribute("aria-checked"), "true");
  assert.strictEqual(bossSwitch.getAttribute("aria-checked"), "true");
  assert.strictEqual(ovLabel.textContent, "Autopilot · Active");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Active");
  assert.strictEqual(ovDot.classList.contains("is-active"), true);
  assert.strictEqual(bossDot.classList.contains("is-active"), true);
  assert.match(ovMeta.textContent, /^Next \d{2}:\d{2}$/);
  assert.strictEqual(ovMeta.textContent, bossMeta.textContent);
  assert.strictEqual(ovSweep.disabled, false);
  assert.strictEqual(bossSweep.disabled, false);
  assert.strictEqual(ovSweep.getAttribute("aria-disabled"), "false");
  assert.ok(ovMeta.getAttribute("data-tooltip").includes("Next sweep:"));
  assert.ok(ovMeta.getAttribute("data-tooltip").includes("Last sweep:"));

  // 2. GÖDEL Probe 5: Focus & DOM identity preserved across live polls (idle -> 1 crew -> idle)
  bossSwitch.focus();
  assert.strictEqual(documentMock.activeElement, bossSwitch);
  currentCrewRuns = [
    {
      ticket_id: 39, ticket_key: "TKT-0039", project: "nostromo-hq", crew_id: "Crew 1",
      source: "autopilot", status: "running", current_stage: "DEV-C1", current_cycle: 1,
      max_cycles: 3, active_roles: ["dev"], started_at: "2026-12-12T13:18:00+01:00",
    },
  ];
  refreshBtn.click();
  await flush();
  assert.strictEqual(byId.get("boss-autopilot-switch"), bossSwitch);
  assert.strictEqual(byId.get("boss-autopilot-sweep-btn"), bossSweep);
  assert.strictEqual(documentMock.activeElement, bossSwitch);
  assert.strictEqual(bossSection.classList.contains("is-idle"), false);
  assert.strictEqual(byId.get("boss-active-crews-grid").classList.contains("hidden"), false);

  currentCrewRuns = [];
  refreshBtn.click();
  await flush();
  assert.strictEqual(byId.get("boss-autopilot-switch"), bossSwitch);
  assert.strictEqual(documentMock.activeElement, bossSwitch);
  assert.strictEqual(bossSection.classList.contains("is-idle"), true);
  assert.strictEqual(byId.get("boss-active-crews-grid").classList.contains("hidden"), true);

  // 3. GÖDEL Probe 3: Rapid double-click / concurrent mutation guard & cross-view sync
  const postCallsBefore = fetchLog.filter((c) => c.method === "POST").length;
  let resolvePause;
  nextPostHandler = (_url, opts) => {
    assert.strictEqual(opts.body, JSON.stringify({ enabled: false }));
    return new Promise((resolve) => {
      resolvePause = () => {
        currentAutopilot = { ...currentAutopilot, enabled: false, paused: true };
        resolve({ ok: true, status: 200, async json() { return currentAutopilot; } });
      };
    });
  };

  ovSwitch.checked = false;
  ovSwitch.dispatchEvent("change");
  // Immediately while in-flight: both switches & both Sweep Now buttons are disabled!
  assert.strictEqual(ovSwitch.disabled, true);
  assert.strictEqual(bossSwitch.disabled, true);
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);
  assert.strictEqual(ovMeta.textContent, "Updating…");
  assert.strictEqual(bossMeta.textContent, "Updating…");

  // Attempt rapid duplicate toggle on #boss while first request is still in flight
  bossSwitch.checked = true;
  bossSwitch.dispatchEvent("change");
  assert.strictEqual(fetchLog.filter((c) => c.method === "POST").length, postCallsBefore + 1);

  // Background poll during in-flight mutation must NOT clobber pending state
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovSwitch.disabled, true);
  assert.strictEqual(ovMeta.textContent, "Updating…");

  resolvePause();
  await flush();

  // Synchronized Paused state on BOTH Overview and #boss
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(ovMeta.textContent, "Sweeps paused");
  assert.strictEqual(bossMeta.textContent, "Sweeps paused");
  assert.strictEqual(ovDot.classList.contains("is-paused"), true);
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);
  assert.strictEqual(ovSweep.getAttribute("aria-disabled"), "true");
  assert.ok(ovSweepWrap.getAttribute("data-tooltip").includes("Resume Autopilot"));
  assert.ok(bossSweepWrap.getAttribute("data-tooltip").includes("Resume Autopilot"));

  // 4. GÖDEL Probe 1: Paused-While-Sweeping state (paused=true, sweep_running=true)
  currentAutopilot = { ...currentAutopilot, enabled: false, paused: true, sweep_running: true };
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Paused");
  assert.strictEqual(ovMeta.textContent, "Finishing sweep…");
  assert.strictEqual(bossMeta.textContent, "Finishing sweep…");
  assert.strictEqual(ovDot.classList.contains("is-paused"), true);
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);

  // 5. Failed resume API (503) reverts switch & renders .alert-danger in both notices
  nextPostHandler = async () => ({
    ok: false,
    status: 503,
    async json() { return { detail: "Disk read-only while updating pause file" }; },
  });
  bossSwitch.checked = true;
  bossSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, false);
  assert.strictEqual(bossSwitch.checked, false);
  assert.strictEqual(ovSwitch.getAttribute("aria-checked"), "false");
  assert.strictEqual(ovNotice.classList.contains("hidden"), false);
  assert.strictEqual(ovNotice.classList.contains("alert-danger"), true);
  assert.ok(ovNotice.textContent.includes("Disk read-only"));
  assert.strictEqual(bossNotice.classList.contains("hidden"), false);
  assert.strictEqual(bossNotice.classList.contains("alert-danger"), true);

  // 6. Successful resume clears error notice and transitions to Active (Timer off cue)
  nextPostHandler = async () => {
    currentAutopilot = {
      ...currentAutopilot,
      enabled: true,
      paused: false,
      timer_active: false,
      sweep_running: false,
      next_run_at: null,
    };
    return { ok: true, status: 200, async json() { return currentAutopilot; } };
  };
  bossSwitch.checked = true;
  bossSwitch.dispatchEvent("change");
  await flush();
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(bossSwitch.checked, true);
  assert.strictEqual(ovMeta.textContent, "Timer off");
  assert.strictEqual(bossMeta.textContent, "Timer off");
  assert.strictEqual(ovNotice.classList.contains("hidden"), true);
  assert.strictEqual(bossNotice.classList.contains("hidden"), true);

  // 7. Sweep Now click -> Triggering… -> Sweeping… (202 Accepted) & disables repeat clicks
  let resolveTrigger;
  nextPostHandler = (url) => {
    assert.strictEqual(url, "/api/autopilot/trigger");
    return new Promise((resolve) => {
      resolveTrigger = () => {
        currentAutopilot = { ...currentAutopilot, sweep_running: true, timer_active: true };
        resolve({ ok: true, status: 202, async json() { return currentAutopilot; } });
      };
    });
  };
  ovSweep.click();
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(bossSweep.disabled, true);
  assert.strictEqual(ovSweep.textContent, "Triggering…");
  assert.strictEqual(bossSweep.textContent, "Triggering…");
  assert.strictEqual(ovMeta.textContent, "Triggering…");

  resolveTrigger();
  await flush();
  assert.strictEqual(ovLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(bossLabel.textContent, "Autopilot · Sweeping");
  assert.strictEqual(ovDot.classList.contains("is-sweeping"), true);
  assert.strictEqual(bossDot.classList.contains("is-sweeping"), true);
  assert.strictEqual(ovMeta.textContent, "In progress");
  assert.strictEqual(ovSweep.disabled, true);
  assert.strictEqual(ovSweep.textContent, "Sweep Now");

  // 8. Sweep Now 503 error shows clear notice without breaking active state
  currentAutopilot = {
    ...currentAutopilot,
    sweep_running: false,
    timer_active: true,
    next_run_at: null,
  };
  refreshBtn.click();
  await flush();
  assert.strictEqual(ovMeta.textContent, "Timer active");
  assert.strictEqual(ovSweep.disabled, false);

  nextPostHandler = async () => ({
    ok: false,
    status: 503,
    async json() { return { detail: "systemctl is unavailable on this host." }; },
  });
  bossSweep.click();
  await flush();
  assert.strictEqual(ovNotice.classList.contains("alert-danger"), true);
  assert.ok(ovNotice.textContent.includes("systemctl is unavailable"));
  assert.strictEqual(bossNotice.classList.contains("alert-danger"), true);
  assert.strictEqual(ovSwitch.checked, true);
  assert.strictEqual(ovSweep.disabled, false);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    harness_path = tmp_path / "test_autopilot_dom.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node DOM harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_autopilot_pause_path_resolve_and_exists_oserror_degrade_safely(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OSError during pause_dir.resolve() or PAUSED.exists() degrades cleanly with zero HTTP 500."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        crew_log_dir=tmp_path / "crew-logs",
        autopilot_state_dir=tmp_path / "autopilot-state",
    )
    original_resolve = Path.resolve
    original_exists = Path.exists

    def _failing_resolve(self: Path, *args: Any, **kwargs: Any) -> Path:
        if self == settings.autopilot_state_dir:
            raise OSError("Simulated ELOOP during resolve")
        return original_resolve(self, *args, **kwargs)

    def _failing_exists(self: Path, *args: Any, **kwargs: Any) -> bool:
        if self.name == "PAUSED" and self.parent == settings.autopilot_state_dir:
            raise PermissionError("Simulated EACCES on PAUSED")
        return original_exists(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", _failing_resolve)
    monkeypatch.setattr(Path, "exists", _failing_exists)
    monkeypatch.setattr(
        "nostromo_hq.collectors.autopilot.subprocess.run",
        lambda _cmd, **_kw: _completed(stdout="ActiveState=active\nSubState=waiting\n"),
    )

    status = collect_autopilot_status(settings)
    assert status.paused is False
    assert status.enabled is True
    assert status.timer_active is True
    assert status.pause_file == str(settings.autopilot_state_dir / "PAUSED")
