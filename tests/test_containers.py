"""Deterministic tests for TKT-0048 rootless Podman containers collector, API, and Overview UI."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import collect_containers
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AutopilotStatus,
    ContainerInfo,
    ContainersSnapshot,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


def _completed(
    stdout: str = "",
    stderr: str = "",
    returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["podman", "ps", "--all", "--format", "json"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.is_dir():
        for candidate in cache_root.glob("**/playwright/driver/node"):
            if candidate.is_file():
                return str(candidate)
    return None


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6, f"Expected 6-digit hex color, got {hex_color!r}"
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_css_tokens(css: str) -> dict[str, str]:
    tokens: dict[str, str] = {}
    root_match = re.search(r":root\s*\{([^}]+)\}", css, re.DOTALL)
    assert root_match is not None
    for match in re.finditer(r"(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);", root_match.group(1)):
        tokens[match.group(1)] = match.group(2).strip()
    return tokens


class _OverviewHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.overview_sections: list[tuple[str | None, str]] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self._in_overview = False
        self._overview_depth = 0
        self._in_containers_panel = False
        self._containers_depth = 0
        self.containers_native_titles: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        elem_id = attr_map.get("id")
        if elem_id:
            self.elements_by_id[elem_id] = (tag, attr_map)

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))

        if tag == "div" and elem_id == "panel-tab-overview":
            self._in_overview = True
            self._overview_depth = 1
        elif self._in_overview:
            self._overview_depth += 1

        if self._in_overview and tag == "section":
            self.overview_sections.append((elem_id, str(attr_map.get("class") or "")))

        if tag == "section" and elem_id == "panel-containers":
            self._in_containers_panel = True
            self._containers_depth = 1
        elif self._in_containers_panel:
            self._containers_depth += 1

        if self._in_containers_panel and "title" in attr_map:
            self.containers_native_titles.append((tag, str(attr_map.get("title") or "")))

    def handle_endtag(self, tag: str) -> None:
        if self._in_overview:
            self._overview_depth -= 1
            if self._overview_depth <= 0:
                self._in_overview = False
        if self._in_containers_panel:
            self._containers_depth -= 1
            if self._containers_depth <= 0:
                self._in_containers_panel = False


# ---------------------------------------------------------------------------
# AC-1: Read-only Podman collector unit tests
# ---------------------------------------------------------------------------


def test_collect_containers_running_and_exited_with_port_variants(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Collector normalizes running/exited containers, sorts running first, caps timeout <= 3.0s."""
    captured_calls: list[tuple[list[str], dict[str, Any]]] = []
    payload = [
        {
            "Id": "bbbbbbbbbbbb999999",
            "Names": ["db-backup"],
            "Image": "docker.io/library/postgres:16-alpine",
            "State": "exited",
            "Status": "Exited (0) 2 hours ago",
            "Ports": None,
            "CreatedAt": "2026-12-10 11:00:00 +0100 CET",
        },
        {
            "Id": "aaaaaaaaaaaa111111",
            "Names": ["nostromo-web"],
            "Image": "localhost/nostromo-web:latest",
            "State": "Running",
            "Status": "Up 3 hours",
            "Ports": [
                {
                    "host_ip": "127.0.0.1",
                    "host_port": 8080,
                    "container_port": 80,
                    "range": 1,
                    "protocol": "tcp",
                },
                {
                    "host_ip": "::1",
                    "host_port": 8443,
                    "container_port": 443,
                    "range": 1,
                    "protocol": "tcp",
                },
                {
                    "host_ip": "0.0.0.0",
                    "host_port": 9000,
                    "container_port": 9000,
                    "range": 3,
                    "protocol": "udp",
                },
            ],
            "Created": 1765550000,
        },
        {
            "Id": "cccccccccccc222222",
            "Names": "redis-cache",
            "Image": "docker.io/library/redis:7",
            "State": "running",
            "Status": "Up 15 minutes",
            "Ports": "127.0.0.1:6379->6379/tcp, 127.0.0.1:6380->6380/tcp",
            "Created": 1765553000,
        },
        {
            "Id": "dddddddddddd333333",
            "Image": "ghcr.io/example/worker:v2",
            "State": "Paused",
            "Status": "Paused",
            "Ports": [{"container_port": 5000, "protocol": "tcp"}],
        },
    ]

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured_calls.append((list(cmd), dict(kwargs)))
        return _completed(stdout=json.dumps(payload), returncode=0)

    monkeypatch.setattr("nostromo_hq.collectors.containers.subprocess.run", fake_run)
    settings = DashboardSettings(workspace_dir=tmp_path, subprocess_timeout=4.5)
    snapshot = collect_containers(settings)

    assert len(captured_calls) == 1
    cmd, kwargs = captured_calls[0]
    assert cmd == ["podman", "ps", "--all", "--format", "json"]
    assert "docker" not in cmd[0].lower()
    assert kwargs["shell"] is False
    assert kwargs["timeout"] == pytest.approx(3.0)

    assert snapshot.available is True
    assert snapshot.error is None
    assert snapshot.running_count == 2
    assert snapshot.total_count == 4
    # Running containers sorted before non-running, alphabetically within group.
    assert [c.name for c in snapshot.containers] == [
        "nostromo-web",
        "redis-cache",
        "db-backup",
        "dddddddddddd",
    ]
    assert [c.state for c in snapshot.containers] == ["running", "running", "exited", "paused"]

    web = snapshot.containers[0]
    assert web.ports == [
        "127.0.0.1:8080->80/tcp",
        "[::1]:8443->443/tcp",
        "0.0.0.0:9000-9002->9000-9002/udp",
    ]
    assert web.created_at.startswith("2025-12-12T")

    redis = snapshot.containers[1]
    assert redis.ports == ["127.0.0.1:6379->6379/tcp", "127.0.0.1:6380->6380/tcp"]

    backup = snapshot.containers[2]
    assert backup.ports == []
    assert backup.created_at == "2026-12-10 11:00:00 +0100 CET"

    paused = snapshot.containers[3]
    assert paused.name == "dddddddddddd"
    assert paused.ports == ["5000/tcp"]


def test_collect_containers_respects_lower_subprocess_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seen_timeouts: list[float] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_timeouts.append(kwargs["timeout"])
        return _completed(stdout="[]", returncode=0)

    monkeypatch.setattr("nostromo_hq.collectors.containers.subprocess.run", fake_run)
    settings = DashboardSettings(workspace_dir=tmp_path, subprocess_timeout=1.5)
    snapshot = collect_containers(settings)

    assert snapshot.available is True
    assert seen_timeouts == [pytest.approx(1.5)]


@pytest.mark.parametrize("stdout", ["[]", "null", "   \n", ""])
def test_collect_containers_empty_variants(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stdout: str,
) -> None:
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=stdout, returncode=0),
    )
    snapshot = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert snapshot.available is True
    assert snapshot.error is None
    assert snapshot.running_count == 0
    assert snapshot.total_count == 0
    assert snapshot.containers == []


def test_collect_containers_edge_malformed_items_never_crash(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """GÖDEL Probe (b): non-dict array items, bool fields, IPv6/range edge cases."""
    payload: list[Any] = [
        None,
        "unexpected-string",
        42,
        ["nested-list"],
        {
            "Id": "edge0001deadbeef",
            "Names": [],
            "Image": "alpine:latest",
            "State": "Running",
            "Status": "Up 2 minutes",
            "Ports": [
                None,
                123,
                {"host_ip": "[::]", "host_port": 7000, "container_port": 7000, "range": 2},
                {"host_ip": "127.0.0.1", "host_port": True, "container_port": 8080},
            ],
            "Created": True,
        },
        {
            "Id": "edge0002feedface",
            "Names": ["  stopped-job  "],
            "Image": "busybox",
            "State": "EXITED",
            "Status": "Exited (1) 5m ago",
            "Ports": None,
            "Created": 1e20,
        },
    ]
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=json.dumps(payload), returncode=0),
    )
    snapshot = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert snapshot.available is True
    assert snapshot.running_count == 1
    assert snapshot.total_count == 2
    assert snapshot.containers[0].name == "edge0001dead"
    assert snapshot.containers[0].ports == ["[::]:7000-7001->7000-7001/tcp", "8080/tcp"]
    assert snapshot.containers[0].created_at == ""
    assert snapshot.containers[1].name == "stopped-job"
    assert snapshot.containers[1].state == "exited"


def test_collect_containers_unicode_oversized_ports_and_oversized_json_int(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Reject non-ASCII digits, oversized port strings, and oversized JSON integers safely."""
    payload = [
        {
            "Id": "unicode0001",
            "Names": ["port-edge"],
            "Image": "alpine:3.20",
            "State": "running",
            "Status": "Up 1m",
            "Ports": [
                {"host_port": "²", "container_port": 80},
                {"host_port": 8080, "container_port": 80, "range": "³"},
                {"host_port": "9" * 5000, "container_port": 443},
                {"host_port": 10**19, "container_port": 8443},
            ],
        }
    ]
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=json.dumps(payload), returncode=0),
    )
    snap = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert snap.available is True
    assert snap.running_count == 1
    assert snap.total_count == 1
    assert snap.containers[0].ports == ["80/tcp", "8080->80/tcp", "443/tcp", "8443/tcp"]

    # Unquoted >4300-digit JSON integer triggers ValueError in json.loads -> clean degraded state
    oversized_json = '[{"Id":"big","Created":' + ("9" * 5000) + "}]"
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=oversized_json, returncode=0),
    )
    degraded = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert degraded.available is False
    assert degraded.running_count == 0
    assert degraded.total_count == 0
    assert degraded.error and "invalid json" in degraded.error.lower()


def test_collect_containers_missing_binary_and_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = DashboardSettings(workspace_dir=tmp_path)

    # 1. FileNotFoundError
    def raise_not_found(*_a: Any, **_kw: Any) -> Any:
        raise FileNotFoundError("podman")

    monkeypatch.setattr("nostromo_hq.collectors.containers.subprocess.run", raise_not_found)
    snap = collect_containers(settings)
    assert snap.available is False
    assert snap.running_count == 0
    assert snap.total_count == 0
    assert snap.containers == []
    assert snap.error and "podman" in snap.error.lower()

    # 2. TimeoutExpired
    def raise_timeout(*_a: Any, **_kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=["podman", "ps"], timeout=3.0)

    monkeypatch.setattr("nostromo_hq.collectors.containers.subprocess.run", raise_timeout)
    snap = collect_containers(settings)
    assert snap.available is False
    assert snap.error and "timed out" in snap.error.lower()

    # 3. OSError
    def raise_oserror(*_a: Any, **_kw: Any) -> Any:
        raise PermissionError("permission denied")

    monkeypatch.setattr("nostromo_hq.collectors.containers.subprocess.run", raise_oserror)
    snap = collect_containers(settings)
    assert snap.available is False
    assert snap.error and "podman" in snap.error.lower()

    # 4. Non-zero exit code
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stderr="cannot connect to Podman socket\n", returncode=125),
    )
    snap = collect_containers(settings)
    assert snap.available is False
    assert snap.error and "125" in snap.error and "socket" in snap.error

    # 5. Malformed JSON
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout="{not valid json", returncode=0),
    )
    snap = collect_containers(settings)
    assert snap.available is False
    assert snap.error and "invalid json" in snap.error.lower()

    # 6. Non-list JSON object
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout='{"unexpected": true}', returncode=0),
    )
    snap = collect_containers(settings)
    assert snap.available is False
    assert snap.error and "expected list" in snap.error.lower()


# ---------------------------------------------------------------------------
# AC-1 & AC-5(d): API integration & read-only route enforcement
# ---------------------------------------------------------------------------


def test_api_containers_and_dashboard_additive_field(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sample_snapshot = ContainersSnapshot(
        available=True,
        error=None,
        running_count=1,
        total_count=2,
        containers=[
            ContainerInfo(
                id="111122223333",
                name="api-gw",
                image="nginx:alpine",
                state="running",
                status_text="Up 2 hours",
                ports=["127.0.0.1:8080->80/tcp"],
                created_at="2026-12-12T10:00:00+00:00",
            ),
            ContainerInfo(
                id="444455556666",
                name="db-seed",
                image="postgres:16",
                state="exited",
                status_text="Exited (0) 1 hour ago",
                ports=[],
                created_at="2026-12-12T09:00:00+00:00",
            ),
        ],
    )

    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "ebaf5cf")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
    monkeypatch.setattr("nostromo_hq.app.collect_containers", lambda _s: sample_snapshot)
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="http://127.0.0.1:8081"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_autopilot_status",
        lambda s: AutopilotStatus(
            enabled=True,
            paused=False,
            timer_active=True,
            sweep_running=False,
            pause_file=str(s.autopilot_state_dir / "PAUSED"),
        ),
    )

    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
        )
    )
    client = TestClient(app)

    containers_resp = client.get("/api/containers")
    assert containers_resp.status_code == 200
    assert containers_resp.json() == sample_snapshot.model_dump()

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash_json = dash_resp.json()
    assert dash_json["containers"] == containers_resp.json()
    assert dash_json["workloads"]["status"] == "ok"


def test_api_containers_is_strictly_read_only(tmp_path: Path) -> None:
    """GÖDEL Probe (d): /api/containers exposes no mutating HTTP methods."""
    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    container_routes = [
        route for route in app.routes if isinstance(route, APIRoute) and "container" in route.path
    ]
    assert len(container_routes) == 1
    route = container_routes[0]
    assert route.path == "/api/containers"
    assert route.methods <= {"GET", "HEAD"}

    client = TestClient(app)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        resp = client.request(method, "/api/containers")
        assert resp.status_code == 405


# ---------------------------------------------------------------------------
# AC-2, AC-3, DES-1..DES-8: HTML placement, CSS tokens, WCAG AA, content-hash parity
# ---------------------------------------------------------------------------


def test_overview_html_css_contrast_and_v26_asset_parity(tmp_path: Path) -> None:
    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    client = TestClient(app)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"

    parser = _OverviewHtmlParser()
    parser.feed(index_resp.text)

    # Asset cache-bust parity (content-hash ?v=<sha256[:8]>)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    css_v26 = client.get(parser.stylesheets[0])
    js_v26 = client.get(parser.scripts[0])
    css_raw = client.get("/static/styles.css")
    js_raw = client.get("/static/app.js")
    assert css_v26.status_code == 200
    assert js_v26.status_code == 200
    assert css_v26.headers.get("cache-control") == "no-cache"
    assert js_v26.headers.get("cache-control") == "no-cache"
    assert css_raw.headers.get("cache-control") == "no-cache"
    assert js_raw.headers.get("cache-control") == "no-cache"
    assert css_v26.content == css_raw.content
    assert js_v26.content == js_raw.content
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_raw.content).hexdigest()[:8]}"
    )
    assert parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_raw.content).hexdigest()[:8]}"

    # DES-1: #panel-containers placed between .panel-workloads and .panel-telemetry
    workloads_idx = next(
        i for i, (_id, cls) in enumerate(parser.overview_sections) if "panel-workloads" in cls
    )
    containers_idx = next(
        i
        for i, (sec_id, cls) in enumerate(parser.overview_sections)
        if sec_id == "panel-containers" and "panel-containers" in cls
    )
    telemetry_idx = next(
        i for i, (_id, cls) in enumerate(parser.overview_sections) if "panel-telemetry" in cls
    )
    assert workloads_idx < containers_idx < telemetry_idx

    # Zero native title attributes inside #panel-containers
    assert parser.containers_native_titles == []
    assert "containers-status-badge" in parser.elements_by_id
    assert "containers-body" in parser.elements_by_id

    # CSS layout, fixed heights, compact tooltip width, brace balance, and WCAG AA contrast
    css = css_v26.text
    assert css.count("{") == css.count("}")
    assert ".panel-containers {" in css and "grid-column: span 12;" in css
    assert "height: 176px;" in css
    assert "height: 204px;" in css
    assert "height: 28px;" in css
    assert "max-width: min(320px, calc(100vw - 24px));" in css

    tokens = _parse_css_tokens(css)
    contrast_pairs = [
        (tokens["--text-primary"], tokens["--bg-input"]),
        (tokens["--text-secondary"], tokens["--bg-input"]),
        (tokens["--text-muted"], tokens["--bg-input"]),
        (tokens["--text-muted"], tokens["--bg-card"]),
        (tokens["--ok-text"], tokens["--ok-bg"]),
        (tokens["--warn-text"], tokens["--warn-bg"]),
        (tokens["--danger-text"], tokens["--danger-bg"]),
        (tokens["--neutral-text"], tokens["--neutral-bg"]),
    ]
    for fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"Contrast {fg} on {bg} is {ratio:.2f}:1 (< 4.5:1)"

    # Security: zero unsafe DOM sinks in app.js
    js = js_v26.text
    for sink in (".innerHTML", ".outerHTML", "insertAdjacentHTML"):
        assert sink not in js


# ---------------------------------------------------------------------------
# AC-2, AC-3, AC-5 (a, c): Real app.js DOM rendering, XSS & scroll stability
# ---------------------------------------------------------------------------


def test_js_containers_rendering_states_xss_and_scroll_preservation(tmp_path: Path) -> None:
    """Execute real app.js container rendering logic in Node.js across all states & GÖDEL probes."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    client = TestClient(app)
    js_source = client.get("/static/app.js").text

    # Expose internal helpers at the end of the IIFE for deterministic runtime verification.
    marker = "  void refreshDashboard();\n})();"
    assert marker in js_source
    instrumented = js_source.replace(
        marker,
        (
            "  globalThis.__hqTest = { renderContainers, showDarkTooltip, hideDarkTooltip, "
            "els, state };\n})();"
        ),
        1,
    )

    script_file = tmp_path / "run_containers_test.mjs"
    app_file = tmp_path / "app_instrumented.cjs"
    app_file.write_text(instrumented, encoding="utf-8")

    harness = f"""
import {{ createRequire }} from "node:module";
const require = createRequire(import.meta.url);

class ClassList {{
  constructor(node) {{ this.node = node; this.set = new Set(); }}
  _sync() {{ this.node._className = Array.from(this.set).join(" "); }}
  setFromString(val) {{
    this.set = new Set(String(val || "").split(/\\s+/).filter(Boolean));
    this._sync();
  }}
  add(...cls) {{ cls.forEach((c) => c && this.set.add(c)); this._sync(); }}
  remove(...cls) {{ cls.forEach((c) => this.set.delete(c)); this._sync(); }}
  contains(c) {{ return this.set.has(c); }}
  toggle(c, force) {{
    const next = force === undefined ? !this.set.has(c) : Boolean(force);
    if (next) this.set.add(c); else this.set.delete(c);
    this._sync();
    return next;
  }}
}}

class FakeNode {{
  constructor(tagName, id = "") {{
    this.nodeType = 1;
    this.tagName = String(tagName || "div").toUpperCase();
    this.id = id;
    this.attrs = new Map();
    if (id) this.attrs.set("id", id);
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.style = {{}};
    this.scrollTop = 0;
    this.value = "";
    this.disabled = false;
    this.checked = false;
    this._textContent = "";
    this._className = "";
    this.classList = new ClassList(this);
  }}
  get className() {{ return this._className; }}
  set className(val) {{ this.classList.setFromString(val); }}
  get textContent() {{
    if (this.children.length === 0) return this._textContent;
    return this.children.map((c) => c.textContent).join("");
  }}
  set textContent(val) {{
    this.children = [];
    this._textContent = String(val ?? "");
  }}
  get firstChild() {{ return this.children[0] || null; }}
  appendChild(child) {{
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }}
  removeChild(child) {{
    const idx = this.children.indexOf(child);
    if (idx >= 0) {{
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
    }}
    return child;
  }}
  setAttribute(k, v) {{
    this.attrs.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
  }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  addEventListener() {{}}
  getBoundingClientRect() {{
    return {{ top: 100, bottom: 120, left: 100, width: 140, height: 20 }};
  }}
  closest(sel) {{
    let cur = this;
    while (cur) {{
      if (sel.startsWith("#") && cur.id === sel.slice(1)) return cur;
      if (sel.startsWith(".") && cur.classList.contains(sel.slice(1))) return cur;
      cur = cur.parentElement;
    }}
    return null;
  }}
  querySelector(sel) {{
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const stack = [...this.children];
    while (stack.length) {{
      const cur = stack.shift();
      if (cls && cur.classList.contains(cls)) return cur;
      stack.push(...cur.children);
    }}
    return null;
  }}
  querySelectorAll(sel) {{
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const out = [];
    const walk = (n) => {{
      for (const c of n.children) {{
        if (cls && c.classList.contains(cls)) out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
}}

const byId = new Map();
function getOrCreate(id, tag = "div") {{
  if (!byId.has(id)) {{
    const node = new FakeNode(tag, id);
    byId.set(id, node);
  }}
  return byId.get(id);
}}

const bodyNode = new FakeNode("body");
const tooltipNode = getOrCreate("nostromo-tooltip", "div");
tooltipNode.className = "nostromo-tooltip hidden";
bodyNode.appendChild(tooltipNode);

const panelContainers = getOrCreate("panel-containers", "section");
panelContainers.className = "panel panel-containers is-compact";
const containersBadge = getOrCreate("containers-status-badge", "span");
const containersBody = getOrCreate("containers-body", "div");
panelContainers.appendChild(containersBadge);
panelContainers.appendChild(containersBody);
bodyNode.appendChild(panelContainers);

let winScrollY = 0;
globalThis.window = {{
  innerWidth: 1440,
  innerHeight: 900,
  get scrollY() {{ return winScrollY; }},
  scrollTo(_x, y) {{ winScrollY = y; }},
  location: {{ hash: "" }},
  history: {{ replaceState() {{}} }},
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
  setInterval() {{ return 1; }},
  clearInterval() {{}},
  addEventListener() {{}},
}};

globalThis.document = {{
  body: bodyNode,
  createElement(tag) {{ return new FakeNode(tag); }},
  getElementById(id) {{ return getOrCreate(id); }},
  querySelector(sel) {{
    if (sel === ".panel-workloads") return getOrCreate("workloads-panel", "section");
    return null;
  }},
  querySelectorAll() {{ return []; }},
  addEventListener() {{}},
}};
globalThis.localStorage = globalThis.window.localStorage;
globalThis.fetch = async () => ({{ ok: true, status: 200, json: async () => ({{}}) }});

require({json.dumps(str(app_file))});
const {{ renderContainers, showDarkTooltip, hideDarkTooltip }} = globalThis.__hqTest;

function walkAll(node, acc = []) {{
  acc.push(node);
  for (const child of node.children) walkAll(child, acc);
  return acc;
}}

// 1. Idle state (0 containers)
renderContainers({{
  available: true,
  error: null,
  running_count: 0,
  total_count: 0,
  containers: [],
}});
const idleResult = {{
  badgeText: containersBadge.textContent,
  badgeClass: containersBadge.className,
  isCompact: panelContainers.classList.contains("is-compact"),
  bodyText: containersBody.textContent.trim(),
}};

// 2. Unavailable state
renderContainers({{
  available: false,
  error: "podman binary not found",
  running_count: 0,
  total_count: 0,
  containers: [],
}});
const unavailResult = {{
  badgeText: containersBadge.textContent,
  badgeClass: containersBadge.className,
  isCompact: panelContainers.classList.contains("is-compact"),
  bodyText: containersBody.textContent.trim(),
  hasWarnStrip: Boolean(containersBody.querySelector(".containers-strip-warn")),
}};

// 3. Populated state with XSS payloads, >2 ports, mixed states, long strings
const xssName = "<img src=x onerror=alert(1)>";
const longImage =
  "registry.internal.example.org/platform/very-long-service-name-for-tooltip-truncation/" +
  "api-gateway:2026.12.12-sha256-abcdef0123456789abcdef0123456789abcdef0123456789";
renderContainers({{
  available: true,
  error: null,
  running_count: 1,
  total_count: 3,
  containers: [
    {{
      id: "bbb222",
      name: "worker-exited",
      image: "alpine:3.20",
      state: "exited",
      status_text: "Exited (0) 2h ago",
      ports: [],
      created_at: "2026-12-12T08:00:00Z",
    }},
    {{
      id: "aaa111",
      name: xssName,
      image: longImage,
      state: "running",
      status_text: "<script>alert(1)</script> Up 4 hours",
      ports: [
        "127.0.0.1:8080->80/tcp",
        "127.0.0.1:8443->443/tcp",
        "127.0.0.1:9090->9090/tcp",
        "<b>bad</b>:9091->9091/tcp",
      ],
      created_at: "2026-12-12T09:00:00Z",
    }},
    {{
      id: "ccc333",
      name: "dead-job",
      image: "busybox:latest",
      state: "dead",
      status_text: "Dead",
      ports: [],
      created_at: "",
    }},
  ],
}});

const allNodes = walkAll(containersBody);
const rows = containersBody.querySelectorAll(".container-row");
const firstRow = rows[0];
const firstRowName = firstRow.querySelector(".container-name");
const firstRowImage = firstRow.querySelector(".container-image");
const firstRowPorts = firstRow.querySelector(".container-ports");
const firstRowPortsMore = firstRow.querySelector(".container-ports-more");
const firstRowBadges = firstRow.querySelectorAll(".badge");
const thirdRowBadges = rows[2].querySelectorAll(".badge");

// Verify tooltip compact class & length <= 160
showDarkTooltip(firstRowImage);
const tooltipActiveCompact = tooltipNode.classList.contains("is-compact-hint");
const tooltipActiveText = tooltipNode.textContent;
hideDarkTooltip();
const tooltipClearedCompact = !tooltipNode.classList.contains("is-compact-hint");

// 4. Scroll preservation across live polls
const viewport1 = containersBody.querySelector(".containers-viewport");
viewport1.scrollTop = 74;
winScrollY = 420;

// Identical poll -> skips DOM rebuild (exact same viewport node)
renderContainers({{
  available: true,
  error: null,
  running_count: 1,
  total_count: 3,
  containers: [
    {{
      id: "bbb222",
      name: "worker-exited",
      image: "alpine:3.20",
      state: "exited",
      status_text: "Exited (0) 2h ago",
      ports: [],
      created_at: "2026-12-12T08:00:00Z",
    }},
    {{
      id: "aaa111",
      name: xssName,
      image: longImage,
      state: "running",
      status_text: "<script>alert(1)</script> Up 4 hours",
      ports: [
        "127.0.0.1:8080->80/tcp",
        "127.0.0.1:8443->443/tcp",
        "127.0.0.1:9090->9090/tcp",
        "<b>bad</b>:9091->9091/tcp",
      ],
      created_at: "2026-12-12T09:00:00Z",
    }},
    {{
      id: "ccc333",
      name: "dead-job",
      image: "busybox:latest",
      state: "dead",
      status_text: "Dead",
      ports: [],
      created_at: "",
    }},
  ],
}});
const sameViewportOnUnchanged = containersBody.querySelector(".containers-viewport") === viewport1;

// Changed poll (0 running, 2 total) -> preserves scrollTop & switches header badge to neutral
renderContainers({{
  available: true,
  error: null,
  running_count: 0,
  total_count: 2,
  containers: [
    {{
      id: "bbb222",
      name: "worker-exited",
      image: "alpine:3.20",
      state: "exited",
      status_text: "Exited (0) 3h ago",
      ports: [],
      created_at: "2026-12-12T08:00:00Z",
    }},
    {{
      id: "ddd444",
      name: "paused-job",
      image: "alpine:3.20",
      state: "paused",
      status_text: "Paused",
      ports: [],
      created_at: "",
    }},
  ],
}});
const viewport2 = containersBody.querySelector(".containers-viewport");

console.log(JSON.stringify({{
  idleResult,
  unavailResult,
  populated: {{
    rowCount: rows.length,
    firstRowNameText: firstRowName.textContent,
    firstRowBadgeCount: firstRowBadges.length,
    firstRowBadgeText: firstRowBadges[0].textContent,
    firstRowBadgeClass: firstRowBadges[0].className,
    thirdRowBadgeText: thirdRowBadges[0].textContent,
    thirdRowBadgeClass: thirdRowBadges[0].className,
    portsMoreText: firstRowPortsMore ? firstRowPortsMore.textContent : null,
    portsTooltip: firstRowPorts.getAttribute("data-tooltip"),
    imageTooltipLen: (firstRowImage.getAttribute("data-tooltip") || "").length,
    anyNativeTitle: allNodes.some((n) => n.getAttribute("title") !== null),
    anyInjectedImgOrScript: allNodes.some((n) => n.tagName === "IMG" || n.tagName === "SCRIPT"),
    maxTooltipLen: Math.max(
      0,
      ...allNodes.map((n) => (n.getAttribute("data-tooltip") || "").length),
    ),
    tooltipActiveCompact,
    tooltipActiveTextLen: tooltipActiveText.length,
    tooltipClearedCompact,
  }},
  polling: {{
    sameViewportOnUnchanged,
    preservedScrollTop: viewport2.scrollTop,
    preservedWindowScrollY: winScrollY,
    zeroRunningBadgeText: containersBadge.textContent,
    zeroRunningBadgeClass: containersBadge.className,
    stillNotCompact: !panelContainers.classList.contains("is-compact"),
  }},
}}));
"""
    script_file.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(script_file)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    res = json.loads(proc.stdout)

    # Idle assertions
    assert res["idleResult"]["badgeText"] == "Idle"
    assert "badge-neutral" in res["idleResult"]["badgeClass"]
    assert res["idleResult"]["isCompact"] is True
    assert res["idleResult"]["bodyText"] == "No rootless Podman containers running"

    # Unavailable assertions
    assert res["unavailResult"]["badgeText"] == "Unavailable"
    assert "badge-warn" in res["unavailResult"]["badgeClass"]
    assert res["unavailResult"]["isCompact"] is True
    assert res["unavailResult"]["hasWarnStrip"] is True
    assert "podman binary not found" in res["unavailResult"]["bodyText"]

    # Populated + XSS + tooltip assertions
    pop = res["populated"]
    assert pop["rowCount"] == 3
    assert pop["firstRowNameText"] == "<img src=x onerror=alert(1)>"
    assert pop["firstRowBadgeCount"] == 1
    assert pop["firstRowBadgeText"] == "Running"
    assert "badge-ok" in pop["firstRowBadgeClass"]
    assert pop["thirdRowBadgeText"] == "Exited"
    assert pop["portsMoreText"] == "+2"
    assert "127.0.0.1:9090->9090/tcp" in pop["portsTooltip"]
    assert pop["imageTooltipLen"] <= 160
    assert pop["maxTooltipLen"] <= 160
    assert pop["anyNativeTitle"] is False
    assert pop["anyInjectedImgOrScript"] is False
    assert pop["tooltipActiveCompact"] is True
    assert pop["tooltipActiveTextLen"] <= 160
    assert pop["tooltipClearedCompact"] is True

    # Polling stability & scroll preservation assertions
    poll = res["polling"]
    assert poll["sameViewportOnUnchanged"] is True
    assert poll["preservedScrollTop"] == 74
    assert poll["preservedWindowScrollY"] == 420
    assert poll["zeroRunningBadgeText"] == "0 running / 2 total"
    assert "badge-neutral" in poll["zeroRunningBadgeClass"]
    assert poll["stillNotCompact"] is True
