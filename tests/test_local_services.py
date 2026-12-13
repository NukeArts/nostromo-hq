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
    settings = DashboardSettings(workspace_dir=tmp_path)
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
    app = create_app(DashboardSettings(workspace_dir=tmp_path))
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
