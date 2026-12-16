"""Unit tests for the Local Services (systemd --user) collector and API route."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.services import collect_local_services
from nostromo_hq.config import DashboardSettings

SAMPLE_SHOW_OUTPUT = """Id=yt-debloat.service
Description=yt-debloat — Local-First Anti-Bubble YouTube Discovery Engine
ActiveState=active
SubState=running
MainPID=413390
MemoryCurrent=59531264
ExecStart={ path=/usr/bin/uv ; argv[]=uv run yt-debloat --host 0.0.0.0 --port 8787 ; }

Id=nostromo-hq.service
Description=Nostromo HQ Local Operational Dashboard
ActiveState=active
SubState=running
MainPID=383780
MemoryCurrent=134217728
ExecStart={ path=/usr/bin/uv ; argv[]=uv run nostromo-hq --host 0.0.0.0 --port 8080 ; }

Id=stopped-app.service
Description=Stopped Demo Service
ActiveState=inactive
SubState=dead
MainPID=0
MemoryCurrent=[not set]
ExecStart={ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -m demo --port 9001 ; }
"""


def test_collect_local_services_parses_units_ports_and_memory(tmp_path: Path) -> None:
    settings = DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True)
    snap = collect_local_services(settings, show_stdout_override=SAMPLE_SHOW_OUTPUT)
    assert snap.available is True
    assert snap.running_count == 2
    assert snap.total_count == 3

    # Running services sorted alphabetically before inactive ones
    assert [s.name for s in snap.services] == ["nostromo-hq", "yt-debloat", "stopped-app"]
    yt = snap.services[1]
    assert yt.port == 8787
    assert yt.pid == 413390
    assert yt.memory_mib == 56.8
    assert yt.active_state == "active"

    stopped = snap.services[2]
    assert stopped.pid is None
    assert stopped.memory_mib is None
    assert stopped.port == 9001


def test_api_services_and_overview_panel_rendered(tmp_path: Path) -> None:
    app = create_app(DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True))
    client = TestClient(app)

    resp = client.get("/api/services")
    assert resp.status_code == 200
    data = resp.json()
    assert "services" in data
    assert "running_count" in data

    html = client.get("/").text
    assert 'id="panel-local-services"' in html
    assert "Local Services (systemd)" in html
    assert "is-resources-mode" in client.get("/static/styles.css").text


# ---- TKT-0251: safe start/stop/restart controls ----

import subprocess  # noqa: E402
from unittest.mock import patch  # noqa: E402

import pytest  # noqa: E402

from nostromo_hq.collectors.services import (  # noqa: E402
    ServiceControlError,
    control_local_service,
)

CONTROL_SHOW = (
    "Id=nostromo-hq.service\nActiveState=active\nSubState=running\nMainPID=1\nType=simple\n\n"
    "Id=nostromo-tickets.service\nActiveState=active\nSubState=running\nMainPID=2\nType=simple\n\n"
    "Id=nostromo-cve-watch.service\nActiveState=inactive\nSubState=dead\nMainPID=0\nType=oneshot\n"
)


def _units_dir(tmp_path: Path) -> Path:
    d = tmp_path / "units"
    d.mkdir(exist_ok=True)
    for n in ("nostromo-hq", "nostromo-tickets", "nostromo-cve-watch"):
        (d / f"{n}.service").write_text("[Service]\n")
    return d


def _fake_run(calls: list[list[str]], rc: int = 0, stderr: str = ""):
    def run(cmd, **kwargs):  # type: ignore[no-untyped-def]
        assert kwargs.get("timeout") is not None
        calls.append(list(cmd))
        if "show" in cmd:
            return subprocess.CompletedProcess(cmd, 0, CONTROL_SHOW, "")
        return subprocess.CompletedProcess(cmd, rc, "", stderr)

    return run


def _control(tmp_path: Path, name: str, action: str, **kw):  # type: ignore[no-untyped-def]
    settings = DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True)
    return control_local_service(
        settings, name, action, systemd_user_dir=_units_dir(tmp_path), **kw
    )


def test_flags_exposed(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    with (
        patch("subprocess.run", _fake_run(calls)),
        patch("shutil.which", return_value="/usr/bin/systemctl"),
    ):
        snap = collect_local_services(
            DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True),
            systemd_user_dir=_units_dir(tmp_path),
        )
    by = {s.name: s for s in snap.services}
    assert by["nostromo-hq"].can_stop is False
    assert by["nostromo-tickets"].protected is True
    assert by["nostromo-cve-watch"].service_type == "oneshot"


def test_hq_stop_rejected_and_restart_no_block(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    with (
        patch("subprocess.run", _fake_run(calls)),
        patch("shutil.which", return_value="/usr/bin/systemctl"),
    ):
        with pytest.raises(ServiceControlError, match="Cannot stop nostromo-hq from itself"):
            _control(tmp_path, "nostromo-hq", "stop")
        result = _control(tmp_path, "NOSTROMO-HQ ".lower(), "restart")
    assert result["ok"] is True
    assert ["/usr/bin/systemctl", "--user", "restart", "--no-block", "nostromo-hq.service"] in calls


def test_suffix_accepted_and_regular_action(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    with (
        patch("subprocess.run", _fake_run(calls)),
        patch("shutil.which", return_value="/usr/bin/systemctl"),
    ):
        res = _control(tmp_path, "nostromo-tickets.service", "stop")
    assert res["service"] == "nostromo-tickets"
    assert ["/usr/bin/systemctl", "--user", "stop", "nostromo-tickets.service"] in calls


@pytest.mark.parametrize(
    "name", ["--now", "../etc/passwd", "a/b", "", "-x", "unknown-svc", "Nostromo-HQ\n--x"]
)
def test_allowlist_rejects(tmp_path: Path, name: str) -> None:
    calls: list[list[str]] = []
    with (
        patch("subprocess.run", _fake_run(calls)),
        patch("shutil.which", return_value="/usr/bin/systemctl"),
        pytest.raises(ServiceControlError) as ei,
    ):
        _control(tmp_path, name, "start")
    assert ei.value.status_code in (400, 404)
    assert not [c for c in calls if "start" in c]


def test_bad_action_and_failure_sanitized(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    with (
        patch("subprocess.run", _fake_run(calls, rc=1, stderr="boom\nline2")),
        patch("shutil.which", return_value="/usr/bin/systemctl"),
    ):
        with pytest.raises(ServiceControlError, match="Unsupported"):
            _control(tmp_path, "nostromo-tickets", "disable")
        with pytest.raises(ServiceControlError, match="boom line2") as ei:
            _control(tmp_path, "nostromo-tickets", "start")
    assert ei.value.status_code == 500


def test_route_status_codes(tmp_path: Path) -> None:
    client = TestClient(
        create_app(DashboardSettings(workspace_dir=tmp_path, allow_insecure_bind=True))
    )
    assert client.post("/api/services/nostromo-hq/stop").status_code in (400, 404)
    assert client.post("/api/services/nope/bogus").status_code == 400


def test_frontend_controls_hygiene() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
    js = (root / "js" / "local-services.js").read_text()
    css = (root / "css" / "local-services.css").read_text()
    assert ".innerHTML" not in js
    assert "title=" not in js and ".title =" not in js
    for token in ("Confirm Stop", "Restarting…", "Starting…", "Stopping…", 'role", "alert"'):
        assert token in js
    assert "finally" in js and "can_stop === false" in js
    assert "flex: 0 0 auto" in css and "min-height: 34px" in css
    assert "#" not in "".join(
        line for line in css.splitlines() if "local-service-btn" in line and "color" in line
    )
