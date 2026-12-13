"""QA GÖDEL Check adversarial regression tests for TKT-0048 (Rootless Podman Containers)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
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
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from tests._static_bundle import (
    materialized_index_html_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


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


def _run_app_js_harness(tmp_path: Path, test_body_js: str) -> dict[str, Any]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    client = TestClient(app)
    js_source = client.get("/static/app.js").text

    marker = "  void refreshDashboard();\n})();"
    assert marker in js_source
    instrumented = js_source.replace(
        marker,
        (
            "  globalThis.__hqQa = { renderContainers, showDarkTooltip, hideDarkTooltip, "
            "els, state };\n})();"
        ),
        1,
    )

    app_file = tmp_path / "app_qa_instrumented.cjs"
    script_file = tmp_path / "run_qa_containers.mjs"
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
  get isConnected() {{
    let cur = this;
    while (cur.parentNode) cur = cur.parentNode;
    return cur === bodyNode;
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
    byId.set(id, new FakeNode(tag, id));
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
const {{ renderContainers, showDarkTooltip, hideDarkTooltip }} = globalThis.__hqQa;

function walkAll(node, acc = []) {{
  acc.push(node);
  for (const child of node.children) walkAll(child, acc);
  return acc;
}}

{test_body_js}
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
        f"Node QA harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Unicode superscript digits & >4300-digit strings in port fields
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "port_entry"),
    [
        ("unicode_superscript_host_port", {"host_port": "²", "container_port": 80}),
        ("unicode_superscript_range", {"host_port": 8080, "container_port": 80, "range": "³"}),
        ("oversized_digit_string", {"host_port": "9" * 5000, "container_port": 80}),
    ],
)
def test_qa_containers_unicode_and_oversized_port_strings_never_http_500(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    label: str,
    port_entry: dict[str, Any],
) -> None:
    """GÖDEL-1: Non-ASCII .isdigit() chars ('²') & >4300-digit strings must never raise HTTP 500."""
    payload = [
        {
            "Id": "deadbeef12345678",
            "Names": [f"probe-{label}"],
            "Image": "alpine:latest",
            "State": "running",
            "Status": "Up 1 minute",
            "Ports": [port_entry],
        }
    ]
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=json.dumps(payload), returncode=0),
    )
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "0e3848f")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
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
    client = TestClient(app, raise_server_exceptions=False)

    containers_resp = client.get("/api/containers")
    assert containers_resp.status_code == 200, (
        f"GET /api/containers returned {containers_resp.status_code} on {label}"
    )
    body = containers_resp.json()
    assert body["available"] is True
    assert body["running_count"] == 1
    assert body["total_count"] == 1

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200, (
        f"GET /api/dashboard returned {dash_resp.status_code} on {label}"
    )
    assert dash_resp.json()["containers"] == body


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Collector boundary variants & /api/dashboard failure isolation
# ---------------------------------------------------------------------------


def test_qa_containers_collector_edge_variants_and_dashboard_isolation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """GÖDEL-2: Unpublished port 0, bare IPv6, NaN epoch, status-only state & isolation."""
    raw_json = """[
      {
        "Id": "111111111111aaaa",
        "Names": ["", "   ", null, true, "ipv6-svc"],
        "Image": "ghcr.io/example/svc:1",
        "State": null,
        "Status": "Up 12 seconds",
        "Ports": [
          {"host_ip": "0.0.0.0", "host_port": 0, "container_port": 80, "range": 1},
          {"host_ip": "::", "host_port": 8080, "container_port": 80, "range": 1},
          {"host_ip": "::", "host_port": 8080, "container_port": 80, "range": 1},
          {"host_ip": "fe80::1", "host_port": 8443, "container_port": 443, "protocol": "tcp"}
        ],
        "CreatedAt": "",
        "Created": 1765550000
      },
      {
        "Id": "222222222222bbbb",
        "Names": ["single-port-dict"],
        "Image": "alpine:3.20",
        "Status": "Exited (137) 5 minutes ago",
        "Ports": {"host_port": 9000, "container_port": 9000, "protocol": "udp"},
        "Created": NaN
      },
      {}
    ]"""
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=raw_json, returncode=0),
    )
    snap = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert snap.available is True
    assert snap.running_count == 1
    assert snap.total_count == 3

    first = snap.containers[0]
    assert first.name == "ipv6-svc"
    assert first.state == "running"
    assert first.ports == [
        "80/tcp",
        "[::]:8080->80/tcp",
        "[fe80::1]:8443->443/tcp",
    ]
    assert first.created_at.startswith("2025-12-12T")

    by_name = {c.name: c for c in snap.containers}
    assert by_name["single-port-dict"].state == "exited"
    assert by_name["single-port-dict"].ports == ["9000->9000/udp"]
    assert by_name["unnamed"].state == "unknown"
    assert by_name["unnamed"].id == ""

    # Isolation: podman timeout degrades containers without breaking /api/dashboard.
    def raise_timeout(*_a: Any, **_kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=["podman", "ps"], timeout=3.0)

    monkeypatch.setattr("nostromo_hq.collectors.containers.subprocess.run", raise_timeout)
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "0e3848f")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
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
    dash = client.get("/api/dashboard")
    assert dash.status_code == 200
    dash_json = dash.json()
    assert dash_json["metrics"]["status"] == "ok"
    assert dash_json["workloads"]["status"] == "ok"
    assert dash_json["containers"]["available"] is False
    assert dash_json["containers"]["running_count"] == 0
    assert dash_json["containers"]["total_count"] == 0
    assert "timed out" in dash_json["containers"]["error"].lower()


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: JS count/body reconciliation paradox when payload is skewed
# ---------------------------------------------------------------------------


def test_qa_js_containers_reconciles_counts_with_valid_container_rows(tmp_path: Path) -> None:
    """GÖDEL-3: Header badge counts must never contradict the rendered idle/populated body."""
    res = _run_app_js_harness(
        tmp_path,
        """
// Case A: Non-dict array items stripped -> 0 valid containers, yet stale raw counts claim 1/2.
renderContainers({
  available: true,
  error: null,
  running_count: 1,
  total_count: 2,
  containers: [null, "corrupted-entry"],
});
const caseA = {
  badgeText: containersBadge.textContent,
  badgeClass: containersBadge.className,
  isCompact: panelContainers.classList.contains("is-compact"),
  bodyText: containersBody.textContent.trim(),
};

// Case B: Valid running container exists, yet stale raw counts claim 0/0.
renderContainers({
  available: true,
  error: null,
  running_count: 0,
  total_count: 0,
  containers: [
    {
      id: "aaa111222333",
      name: "live-worker",
      image: "alpine:3.20",
      state: "running",
      status_text: "Up 1 minute",
      ports: [],
      created_at: "",
    },
  ],
});
const caseB = {
  badgeText: containersBadge.textContent,
  badgeClass: containersBadge.className,
  isCompact: panelContainers.classList.contains("is-compact"),
  rowCount: containersBody.querySelectorAll(".container-row").length,
};

console.log(JSON.stringify({ caseA, caseB }));
""",
    )

    # Case A: 0 rendered containers -> badge must be Idle (neutral), not "1 running / 2 total" (ok).
    assert res["caseA"]["isCompact"] is True
    assert res["caseA"]["bodyText"] == "No rootless Podman containers running"
    assert res["caseA"]["badgeText"] == "Idle"
    assert "badge-neutral" in res["caseA"]["badgeClass"]

    # Case B: 1 running container rendered -> badge must be "1 running / 1 total" (ok), not "Idle".
    assert res["caseB"]["isCompact"] is False
    assert res["caseB"]["rowCount"] == 1
    assert res["caseB"]["badgeText"] == "1 running / 1 total"
    assert "badge-ok" in res["caseB"]["badgeClass"]


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Tooltip cleanup on live poll rebuild, full state round-trip,
#                all state pills & adversarial XSS payloads
# ---------------------------------------------------------------------------


def test_qa_js_containers_tooltip_cleanup_state_roundtrip_and_xss_invariants(
    tmp_path: Path,
) -> None:
    """GÖDEL-4: Live rebuild dismisses open tooltip, state pills normalize, XSS stays inert."""
    res = _run_app_js_harness(
        tmp_path,
        """
const allStatesPayload = {
  available: true,
  error: null,
  running_count: 1,
  total_count: 9,
  containers: [
    {
      id: "01",
      name: "<svg onload=alert(1)>",
      image: "img:1",
      state: "RUNNING",
      status_text: "Up 2m",
      ports: ["\\" onmouseover=\\"alert(1)"],
      created_at: "",
    },
    { id: "02", name: "c-paused", image: "img:2", state: "paused", status_text: "Paused" },
    { id: "03", name: "c-restarting", image: "img:3", state: "restarting", status_text: "Boot" },
    { id: "04", name: "c-dead", image: "img:4", state: "dead", status_text: "Dead" },
    { id: "05", name: "c-exited", image: "img:5", state: "exited", status_text: "Exited (0)" },
    { id: "06", name: "c-stopped", image: "img:6", state: "stopped", status_text: "Stopped" },
    { id: "07", name: "c-created", image: "img:7", state: "created", status_text: "Created" },
    { id: "08", name: "c-configured", image: "img:8", state: "configured", status_text: "Init" },
    { id: "09", name: "c-custom", image: "img:9", state: "health_starting", status_text: "Wait" },
  ],
};

renderContainers(allStatesPayload);
const rows = containersBody.querySelectorAll(".container-row");
const pillSummary = rows.map((r) => {
  const name = r.querySelector(".container-name").textContent;
  const badges = r.querySelectorAll(".badge");
  return {
    name,
    badgeCount: badges.length,
    label: badges[0].textContent,
    cls: badges[0].className,
  };
});

// Open tooltip on first row's image cell, then trigger a live poll rebuild
const firstImg = rows[0].querySelector(".container-image");
showDarkTooltip(firstImg);
const tipBeforePoll = {
  hidden: tooltipNode.classList.contains("hidden"),
  compact: tooltipNode.classList.contains("is-compact-hint"),
};

// Live refresh updates status -> clearNode() must dismiss orphaned tooltip & compact class
const updatedPayload = JSON.parse(JSON.stringify(allStatesPayload));
updatedPayload.containers[0].status_text = "Up 3m";
renderContainers(updatedPayload);
const tipAfterPoll = {
  hidden: tooltipNode.classList.contains("hidden"),
  compact: tooltipNode.classList.contains("is-compact-hint"),
  text: tooltipNode.textContent,
};

// Full state round-trip: Populated -> Idle -> Unavailable (with XSS error) -> Null -> Idle
renderContainers({
  available: true,
  error: null,
  running_count: 0,
  total_count: 0,
  containers: [],
});
const afterIdle = {
  compact: panelContainers.classList.contains("is-compact"),
  badge: containersBadge.textContent,
};

renderContainers({
  available: false,
  error: "<img src=x onerror=alert(9)> " + "E".repeat(250),
  running_count: 0,
  total_count: 0,
  containers: [],
});
const unavailStrip = containersBody.querySelector(".containers-strip-warn");
const afterUnavail = {
  compact: panelContainers.classList.contains("is-compact"),
  badge: containersBadge.textContent,
  tipLen: (unavailStrip.getAttribute("data-tooltip") || "").length,
  anyInjectedTag: walkAll(containersBody).some((n) => ["IMG", "SVG", "SCRIPT"].includes(n.tagName)),
  anyNativeTitle: walkAll(containersBody).some((n) => n.getAttribute("title") !== null),
};

renderContainers(null);
const afterNull = {
  compact: panelContainers.classList.contains("is-compact"),
  badge: containersBadge.textContent,
};

console.log(
  JSON.stringify({
    pillSummary,
    tipBeforePoll,
    tipAfterPoll,
    afterIdle,
    afterUnavail,
    afterNull,
  }),
);
""",
    )

    by_name = {item["name"]: item for item in res["pillSummary"]}
    assert all(item["badgeCount"] == 1 for item in res["pillSummary"])
    assert by_name["<svg onload=alert(1)>"]["label"] == "Running"
    assert "badge-ok" in by_name["<svg onload=alert(1)>"]["cls"]
    assert by_name["c-paused"]["label"] == "Paused"
    assert "badge-warn" in by_name["c-paused"]["cls"]
    assert by_name["c-restarting"]["label"] == "Restarting"
    assert "badge-warn" in by_name["c-restarting"]["cls"]
    assert by_name["c-dead"]["label"] == "Dead"
    assert "badge-danger" in by_name["c-dead"]["cls"]
    assert by_name["c-exited"]["label"] == "Exited"
    assert by_name["c-stopped"]["label"] == "Exited"
    assert by_name["c-created"]["label"] == "Created"
    assert by_name["c-configured"]["label"] == "Created"
    assert by_name["c-custom"]["label"] == "Health Starting"
    assert "_" not in by_name["c-custom"]["label"]

    assert res["tipBeforePoll"] == {"hidden": False, "compact": True}
    assert res["tipAfterPoll"] == {"hidden": True, "compact": False, "text": ""}

    assert res["afterIdle"] == {"compact": True, "badge": "Idle"}
    assert res["afterUnavail"]["compact"] is True
    assert res["afterUnavail"]["badge"] == "Unavailable"
    assert res["afterUnavail"]["tipLen"] <= 160
    assert res["afterUnavail"]["anyInjectedTag"] is False
    assert res["afterUnavail"]["anyNativeTitle"] is False
    assert res["afterNull"] == {"compact": True, "badge": "Unavailable"}


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Read-only route surface, zero docker invocation & cache hygiene
# ---------------------------------------------------------------------------


def test_qa_containers_read_only_routes_and_v26_repo_consistency(tmp_path: Path) -> None:
    """GÖDEL-5: No mutating container routes, no docker calls, clean unversioned index."""
    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    container_routes = [
        r for r in app.routes if isinstance(r, APIRoute) and "container" in r.path.lower()
    ]
    assert len(container_routes) == 1
    assert container_routes[0].path == "/api/containers"
    assert container_routes[0].methods <= {"GET", "HEAD"}

    client = TestClient(app)
    for sub_action in ("start", "stop", "restart", "exec", "logs", "rm"):
        assert client.post(f"/api/containers/abc/{sub_action}").status_code == 404

    collector_src = (REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "containers.py").read_text(
        encoding="utf-8"
    )
    assert '"docker"' not in collector_src and "'docker'" not in collector_src
    assert "shell=False" in collector_src

    # Source index.html on disk keeps unversioned asset paths (zero hardcoded ?v= tokens).
    index_on_disk = materialized_index_html_path()
    assert "?v=" not in index_on_disk.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# GÖDEL Probe 6 (Cycle 2): Numeric bounds, non-ASCII digits, bracketed IPv6,
#                          oversized JSON integer literal & stderr truncation
# ---------------------------------------------------------------------------


def test_qa_containers_cycle2_numeric_bounds_ipv6_and_oversized_json_int(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """GÖDEL-6: Cycle 2 guards handle 4500-digit JSON ints, non-ASCII digits, & bracketed IPv6."""
    oversized_json = '[{"Id":"deadbeef","Names":["big"],"Created":' + ("9" * 5000) + "}]"
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=oversized_json, returncode=0),
    )
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "337cc4e")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: MetricsPayload(status="ok"))
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads", lambda _s: WorkloadsPayload(status="ok", user="agent")
    )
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
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.get("/api/containers")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is False
    assert body["running_count"] == 0
    assert body["total_count"] == 0
    assert body["containers"] == []
    assert body["error"]
    assert len(body["error"]) <= 140

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    assert dash_resp.json()["containers"] == body

    # Boundary port formats: fullwidth & Arabic-Indic digits, 19-digit overflow, 10**18 int,
    # booleans, floats, already-bracketed IPv6, and Infinity Created epoch.
    boundary_raw = """[
      {
        "Id": "9999aaaabbbbcccc",
        "Names": ["boundary-ports"],
        "Image": "alpine:3.20",
        "State": "running",
        "Status": "Up 5 minutes",
        "Created": Infinity,
        "Ports": [
          {"host_ip": "[::1]", "host_port": " 8080 ", "container_port": 80, "protocol": "tcp"},
          {"host_port": "\\uff18\\uff10", "container_port": 81},
          {"host_port": "\\u0668\\u0660", "container_port": 82},
          {"host_port": "1000000000000000000", "container_port": 83},
          {"host_port": 1000000000000000000, "container_port": 84},
          {"host_port": true, "container_port": 85},
          {"host_port": -80, "container_port": 86},
          {"host_port": 80.5, "container_port": 87}
        ]
      }
    ]"""
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout=boundary_raw, returncode=0),
    )
    snap = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert snap.available is True
    assert snap.running_count == 1
    assert snap.total_count == 1
    c = snap.containers[0]
    assert c.created_at == "inf"
    assert c.ports[0] == "[::1]:8080->80/tcp"
    assert "[[::1]]" not in c.ports[0]
    # All rejected host_port variants degrade cleanly to container_port-only entries.
    assert c.ports[1:] == [f"{p}/tcp" for p in range(81, 88)]

    # Multiline oversized stderr truncates cleanly to <= 140 chars with collapsed whitespace.
    noisy_stderr = "Error:\n\t" + ("failed-socket-connect " * 30)
    monkeypatch.setattr(
        "nostromo_hq.collectors.containers.subprocess.run",
        lambda *_a, **_kw: _completed(stdout="", stderr=noisy_stderr, returncode=125),
    )
    err_snap = collect_containers(DashboardSettings(workspace_dir=tmp_path))
    assert err_snap.available is False
    assert err_snap.error is not None
    assert "\n" not in err_snap.error
    assert len(err_snap.error) <= 140


# ---------------------------------------------------------------------------
# GÖDEL Probe 7 (Cycle 2): Unavailable gating, array items masquerading as
#                          objects, and rapid live-poll scroll/order stability
# ---------------------------------------------------------------------------


def test_qa_js_containers_unavailable_gating_array_items_and_rapid_poll_stability(
    tmp_path: Path,
) -> None:
    """GÖDEL-7: Unavailable strips ghost rows, arrays rejected, rapid polls preserve scroll."""
    res = _run_app_js_harness(
        tmp_path,
        """
// 1. Contradictory unavailable payload with ghost containers & whitespace error
renderContainers({
  available: false,
  error: "   ",
  running_count: 3,
  total_count: 5,
  containers: [{ id: "g1", name: "ghost", image: "alpine", state: "running" }],
});
const unavailGhost = {
  badge: containersBadge.textContent,
  badgeClass: containersBadge.className,
  isCompact: panelContainers.classList.contains("is-compact"),
  rowCount: containersBody.querySelectorAll(".container-row").length,
  stripText: containersBody.textContent.trim(),
  stateCounts: {
    running: globalThis.__hqQa.state.latestContainers.running_count,
    total: globalThis.__hqQa.state.latestContainers.total_count,
  },
};

// 2. Top-level array payload degrades safely to Unavailable
renderContainers([]);
const topLevelArray = {
  badge: containersBadge.textContent,
  isCompact: panelContainers.classList.contains("is-compact"),
};

// 3. Array masquerading as object + primitives filtered out; blank name falls back to short ID
renderContainers({
  available: true,
  error: null,
  running_count: 99,
  total_count: 99,
  containers: [
    ["nested-array-not-object"],
    42,
    true,
    {
      id: "aabbccddeeff0011",
      name: "   ",
      image: "ghcr.io/example/app:1",
      state: "Running",
      status_text: "Up 2m",
      ports: [null, "", " 80->80/tcp ", 443],
      created_at: "",
    },
  ],
});
const arrayFiltered = {
  badge: containersBadge.textContent,
  badgeClass: containersBadge.className,
  rowCount: containersBody.querySelectorAll(".container-row").length,
  firstName: containersBody.querySelector(".container-name").textContent,
  firstPorts: containersBody.querySelector(".container-ports-text").textContent,
};

// 4. Rapid 5-poll sequence testing wire-order invariance, scrollTop preservation, and idle reset
const makeList = (count, runningUpTo, statusSuffix) =>
  Array.from({ length: count }, (_, idx) => ({
    id: `id-${String(idx).padStart(4, "0")}`,
    name: `svc-${String(idx).padStart(2, "0")}`,
    image: "alpine:3.20",
    state: idx < runningUpTo ? "running" : "exited",
    status_text: idx < runningUpTo ? `Up ${statusSuffix}` : "Exited (0)",
    ports: [],
    created_at: "",
  }));

const poll1List = makeList(8, 4, "1m");
renderContainers({ available: true, containers: poll1List });
const vp1 = containersBody.querySelector(".containers-viewport");
vp1.scrollTop = 112;
winScrollY = 540;

// Poll 2: identical containers in reversed wire order -> deterministic sort skips DOM rebuild
renderContainers({ available: true, containers: [...poll1List].reverse() });
const sameViewportOnReordered = containersBody.querySelector(".containers-viewport") === vp1;

// Poll 3: container set expands (8 -> 10) and status ticks -> preserves scrollTop & window.scrollY
renderContainers({ available: true, containers: makeList(10, 4, "2m") });
const vp3 = containersBody.querySelector(".containers-viewport");
const poll3 = {
  rebuilt: vp3 !== vp1,
  scrollTop: vp3.scrollTop,
  winScrollY,
  badge: containersBadge.textContent,
  isCompact: panelContainers.classList.contains("is-compact"),
};

// Poll 4: all 10 containers stopped -> badge switches to neutral, scrollTop stays 112
renderContainers({ available: true, containers: makeList(10, 0, "3m") });
const vp4 = containersBody.querySelector(".containers-viewport");
const poll4 = {
  scrollTop: vp4.scrollTop,
  badge: containersBadge.textContent,
  badgeClass: containersBadge.className,
  isCompact: panelContainers.classList.contains("is-compact"),
};

// Poll 5: Idle -> back to populated -> scrollTop resets cleanly to 0 on fresh viewport
renderContainers({ available: true, containers: [] });
renderContainers({ available: true, containers: makeList(1, 1, "10s") });
const vp5 = containersBody.querySelector(".containers-viewport");
const poll5 = {
  scrollTop: vp5.scrollTop,
  badge: containersBadge.textContent,
  badgeClass: containersBadge.className,
};

console.log(
  JSON.stringify({
    unavailGhost,
    topLevelArray,
    arrayFiltered,
    sameViewportOnReordered,
    poll3,
    poll4,
    poll5,
  }),
);
""",
    )

    assert res["unavailGhost"]["badge"] == "Unavailable"
    assert "badge-warn" in res["unavailGhost"]["badgeClass"]
    assert res["unavailGhost"]["isCompact"] is True
    assert res["unavailGhost"]["rowCount"] == 0
    assert res["unavailGhost"]["stripText"] == "Rootless Podman is unavailable"
    assert res["unavailGhost"]["stateCounts"] == {"running": 0, "total": 0}

    assert res["topLevelArray"] == {"badge": "Unavailable", "isCompact": True}

    assert res["arrayFiltered"]["badge"] == "1 running / 1 total"
    assert "badge-ok" in res["arrayFiltered"]["badgeClass"]
    assert res["arrayFiltered"]["rowCount"] == 1
    assert res["arrayFiltered"]["firstName"] == "aabbccddeeff"
    assert res["arrayFiltered"]["firstPorts"] == "80->80/tcp, 443"

    assert res["sameViewportOnReordered"] is True
    assert res["poll3"] == {
        "rebuilt": True,
        "scrollTop": 112,
        "winScrollY": 540,
        "badge": "4 running / 10 total",
        "isCompact": False,
    }
    assert res["poll4"]["scrollTop"] == 112
    assert res["poll4"]["badge"] == "0 running / 10 total"
    assert "badge-neutral" in res["poll4"]["badgeClass"]
    assert res["poll4"]["isCompact"] is False
    assert res["poll5"]["scrollTop"] == 0
    assert res["poll5"]["badge"] == "1 running / 1 total"
    assert "badge-ok" in res["poll5"]["badgeClass"]


# ---------------------------------------------------------------------------
# GÖDEL Probe 8 (Cycle 2): Mobile CSS middot removal, static Cache-Control,
#                          DOM placement & zero unsafe HTML sinks
# ---------------------------------------------------------------------------


def test_qa_containers_mobile_css_polish_and_static_cache_control(tmp_path: Path) -> None:
    """GÖDEL-8: Mobile CSS removes dangling middots, static assets use content-hash + no-cache."""
    app = create_app(DashboardSettings(workspace_dir=tmp_path))
    client = TestClient(app)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None and js_match is not None

    for versioned_url, bare_url, expected_hash in (
        (css_match.group(0), "/static/styles.css", css_match.group(1)),
        (js_match.group(0), "/static/app.js", js_match.group(1)),
    ):
        v_resp = client.get(versioned_url)
        b_resp = client.get(bare_url)
        assert v_resp.status_code == 200, f"Unexpected status for {versioned_url}"
        assert b_resp.status_code == 200, f"Unexpected status for {bare_url}"
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == b_resp.content
        assert expected_hash == hashlib.sha256(b_resp.content).hexdigest()[:8]

    workloads_pos = html.index("panel-workloads")
    containers_pos = html.index('id="panel-containers"')
    telemetry_pos = html.index("panel-telemetry")
    assert workloads_pos < containers_pos < telemetry_pos

    css = client.get("/static/styles.css").text
    assert ".container-meta-group .container-ports::before" not in css
    assert ".container-meta-group .container-status::before" not in css
    assert "height: 204px;" in css
    assert "gap: 3px 12px;" in css

    js = client.get("/static/app.js").text
    start_idx = js.index("function truncateContainerTooltip(")
    end_idx = js.index("function agentStatusBadgeMeta(")
    containers_js = js[start_idx:end_idx]
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", 'setAttribute("title"'):
        assert sink not in containers_js, f"Disallowed sink {sink!r} in containers JS"
