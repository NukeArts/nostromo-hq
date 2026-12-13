"""Adversarial QA GÖDEL Check regression tests for TKT-0022 (Crew Slot on Telemetry & Run History).

Probes unstated invariants, boundary paradoxes, and blind spots outside the Developer's own tests:
1. Non-string / malformed JSON / legacy-only / whitespace-filter telemetry parsing invariants.
2. Natural crew sorting edge cases (zero-padded, separators, multi-digit, custom, Unicode) +
   limit-truncation KPI preservation.
3. High-volume /api/dashboard filter & limit isolation (crew + limit=2, non-existent crew,
   whitespace-only crew) across all 5 canonical agent tabs.
4. Direct frontend adversarial payloads in real app.js (non-string crew in JSON, non-canonical role,
   missing project with valid crew, null latest_run fallback, multi-tag XSS neutralization).
5. Stateful polling paradoxes in real app.js: live refreshDashboard() with active crew filter,
   log-rotation stale crew option preservation + Reset pruning, keyboard 'r' shortcut guard on
   focused #filter-crew, and Agent-tab Run History identical-timestamp parallel-crew note expand
   isolation across live re-renders.
6. Dynamic CSS token extraction from styles.css for WCAG AA contrast (>= 4.5:1), unboxed ellipsis
   rules, desktop single-row & mobile 2x2 filter-bar layout CSS, and content-hash cache-bust parity.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import app as app_module
from nostromo_hq.app import create_app
from nostromo_hq.collectors.telemetry import _crew_sort_key, collect_telemetry
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src" / "nostromo_hq"
STATIC_DIR = SRC_ROOT / "static"


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (PATH or Playwright bundled driver)."""
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def _make_settings_from_lines(tmp_path: Path, lines: list[str] | None) -> DashboardSettings:
    telemetry_file = tmp_path / "runs.jsonl"
    if lines is not None:
        telemetry_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=workspace_dir,
        telemetry_file=telemetry_file,
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )


def _stub_external_collectors(monkeypatch: pytest.MonkeyPatch, settings: DashboardSettings) -> None:
    monkeypatch.setattr(
        app_module,
        "collect_metrics",
        lambda _s: MetricsPayload(status="ok", source="stub"),
    )
    monkeypatch.setattr(
        app_module,
        "collect_workspaces",
        lambda _s: WorkspacesPayload(status="ok", workspace_dir=str(settings.workspace_dir)),
    )
    monkeypatch.setattr(
        app_module,
        "collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        app_module,
        "collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="stub"),
    )
    monkeypatch.setattr(app_module, "collect_app_commit", lambda _s: "deadbee")


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def _blend_rgba(
    fg_rgb: tuple[int, int, int], alpha: float, bg_hex: str
) -> tuple[float, float, float]:
    bg_r, bg_g, bg_b = _hex_to_rgb(bg_hex)
    return (
        alpha * (fg_rgb[0] / 255.0) + (1.0 - alpha) * bg_r,
        alpha * (fg_rgb[1] / 255.0) + (1.0 - alpha) * bg_g,
        alpha * (fg_rgb[2] / 255.0) + (1.0 - alpha) * bg_b,
    )


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(rgb1: tuple[float, float, float], rgb2: tuple[float, float, float]) -> float:
    l1 = _relative_luminance(rgb1)
    l2 = _relative_luminance(rgb2)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Malformed JSON vs Non-String Crew, Legacy-Only & Whitespace Filter
# ---------------------------------------------------------------------------


def test_godel_probe1_non_string_crew_malformed_lines_legacy_only_and_whitespace_filter(
    tmp_path: Path,
) -> None:
    """Non-string/blank crew fields never count as malformed; real malformed JSON still degrades."""
    lines = [
        json.dumps(
            {
                "ts": "2026-12-10T04:00:00+01:00",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
                "crew": "  Crew 1\t",
                "notes": "valid crew 1",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-10T04:01:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "crew": 0,
                "notes": "zero int",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-10T04:02:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "crew": False,
                "notes": "false bool",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-10T04:03:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "crew": -3.5,
                "notes": "float",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-10T04:04:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "crew": [],
                "notes": "empty list",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-10T04:05:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "crew": {},
                "notes": "empty dict",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-10T04:06:00+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "crew": " \t\r\n ",
                "notes": "whitespace only",
            }
        ),
        "{broken json line",
        "[1, 2, 3]",
    ]
    settings = _make_settings_from_lines(tmp_path, lines)
    result = collect_telemetry(settings)

    # Only the 2 genuinely malformed JSON lines count as malformed
    assert result.status == "degraded"
    assert result.malformed_lines_count == 2
    assert result.total_runs == 7
    assert result.available_crews == ["Crew 1"]
    assert result.by_crew == {"Crew 1": 1}

    # Whitespace-only crew filter must act as unfiltered (including crew=None legacy rows)
    ws_filtered = collect_telemetry(settings, crew="   \t ")
    assert ws_filtered.filtered_runs == 7
    assert len(ws_filtered.runs) == 7

    # Legacy-only telemetry file (zero crew fields anywhere)
    legacy_dir = tmp_path / "legacy_only"
    legacy_dir.mkdir()
    legacy_settings = _make_settings_from_lines(
        legacy_dir,
        [
            json.dumps(
                {
                    "ts": "2026-12-10T04:00:00+01:00",
                    "project": "nostromo-hq",
                    "role": "dev",
                    "status": "ok",
                    "notes": "old run",
                }
            )
        ],
    )
    legacy_res = collect_telemetry(legacy_settings, crew="Crew 1")
    assert legacy_res.status == "ok"
    assert legacy_res.total_runs == 1
    assert legacy_res.filtered_runs == 0
    assert legacy_res.runs == []
    assert legacy_res.available_crews == []
    assert legacy_res.by_crew == {}

    # Missing telemetry file
    missing_dir = tmp_path / "missing"
    missing_dir.mkdir()
    missing_settings = _make_settings_from_lines(missing_dir, None)
    missing_res = collect_telemetry(missing_settings, crew="Crew 1")
    assert missing_res.status == "ok"
    assert missing_res.available_crews == []
    assert missing_res.by_crew == {}


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Natural Crew Sort Edge Cases & Limit-Truncation KPI Invariance
# ---------------------------------------------------------------------------


def test_godel_probe2_natural_sort_variants_and_limit_truncation_invariance(
    tmp_path: Path,
) -> None:
    """Numeric slots sort numerically before custom/Unicode labels; limit never truncates KPIs."""
    raw_labels = [
        "Crew 100",
        "Crew 10",
        "Crew 2",
        "Crew 1",
        "Crew 0",
        "Crew 01",
        "crew-2",
        "Crew_3",
        "beta",
        "Alpha",
        "Crew Alpha",
        "Crew 1a",
        "Équipe 1",
    ]
    sorted_labels = sorted(raw_labels, key=_crew_sort_key)
    assert sorted_labels == [
        "Crew 0",
        "Crew 01",
        "Crew 1",
        "Crew 2",
        "crew-2",
        "Crew_3",
        "Crew 10",
        "Crew 100",
        "Alpha",
        "beta",
        "Crew 1a",
        "Crew Alpha",
        "Équipe 1",
    ]

    # Limit truncation invariance: 30 runs total (12 Crew 1, 10 Crew 2, 8 legacy), limit=2
    lines: list[str] = []
    for idx in range(30):
        if idx < 12:
            crew_val: str | None = "Crew 1"
        elif idx < 22:
            crew_val = "Crew 2"
        else:
            crew_val = None
        rec: dict[str, Any] = {
            "ts": f"2026-12-10T04:{idx:02d}:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok" if idx % 2 == 0 else "pass",
            "notes": f"run #{idx}",
        }
        if crew_val is not None:
            rec["crew"] = crew_val
        lines.append(json.dumps(rec))

    settings = _make_settings_from_lines(tmp_path, lines)
    limited = collect_telemetry(settings, crew="crew 2", limit=2)
    assert limited.total_runs == 30
    assert limited.filtered_runs == 10
    assert len(limited.runs) == 2
    assert all(r.crew == "Crew 2" for r in limited.runs)
    assert limited.by_crew == {"Crew 1": 12, "Crew 2": 10}
    assert limited.available_crews == ["Crew 1", "Crew 2"]
    assert limited.ok_count == 15
    assert limited.pass_count == 15


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: /api/dashboard High-Volume Crew Filter & Limit Isolation
# ---------------------------------------------------------------------------


def test_godel_probe3_dashboard_high_volume_crew_limit_and_nonexistent_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/dashboard?crew=...&limit=2 never filters or truncates dashboard.agents."""
    roles = ["boss", "ui-designer", "dev", "qa", "ui-grader"]
    lines: list[str] = []
    # 60 runs: 12 per role (5 Crew 1, 4 Crew 2, 3 legacy crew=None)
    for idx in range(60):
        role = roles[idx % len(roles)]
        slot_mod = idx // len(roles)
        if slot_mod < 5:
            crew_val: str | None = "Crew 1"
        elif slot_mod < 9:
            crew_val = "Crew 2"
        else:
            crew_val = None
        rec: dict[str, Any] = {
            "ts": f"2026-12-10T03:{idx:02d}:00+01:00",
            "project": "nostromo-hq",
            "role": role,
            "status": "pass" if role in {"qa", "ui-grader"} else "ok",
            "notes": f"{role} run {idx}",
        }
        if crew_val is not None:
            rec["crew"] = crew_val
        lines.append(json.dumps(rec))

    settings = _make_settings_from_lines(tmp_path, lines)
    _stub_external_collectors(monkeypatch, settings)
    client = TestClient(create_app(settings))

    # 1. Filtered by Crew 2 + small limit=2
    resp = client.get("/api/dashboard", params={"crew": "Crew 2", "limit": 2})
    assert resp.status_code == 200
    body = resp.json()
    assert body["telemetry"]["total_runs"] == 60
    assert body["telemetry"]["filtered_runs"] == 20
    assert len(body["telemetry"]["runs"]) == 2
    assert all(r["crew"] == "Crew 2" for r in body["telemetry"]["runs"])
    assert body["telemetry"]["by_crew"] == {"Crew 1": 25, "Crew 2": 20}

    # Agents MUST remain completely unfiltered and untruncated (12 runs per role)
    agents_by_role = {a["role"]: a for a in body["agents"]["agents"]}
    assert set(agents_by_role.keys()) == set(roles)
    for role in roles:
        agent = agents_by_role[role]
        assert agent["total_runs"] == 12
        assert len(agent["runs"]) == 12
        crews_in_history = [r["crew"] for r in agent["runs"]]
        assert crews_in_history.count("Crew 1") == 5
        assert crews_in_history.count("Crew 2") == 4
        assert crews_in_history.count(None) == 3
        # Newest runs (slot_mod 9..11) are legacy crew=None
        assert agent["latest_run"]["crew"] is None

    # 2. Non-existent crew filter -> telemetry empty, agents still fully populated
    resp_none = client.get("/api/dashboard", params={"crew": "Crew 99"})
    assert resp_none.status_code == 200
    body_none = resp_none.json()
    assert body_none["telemetry"]["filtered_runs"] == 0
    assert body_none["telemetry"]["runs"] == []
    assert body_none["telemetry"]["available_crews"] == ["Crew 1", "Crew 2"]
    assert sum(a["total_runs"] for a in body_none["agents"]["agents"]) == 60

    # 3. Whitespace-only crew param -> includes legacy crew=None runs in telemetry too
    resp_ws = client.get("/api/dashboard", params={"crew": "   ", "limit": 60})
    assert resp_ws.status_code == 200
    body_ws = resp_ws.json()
    assert body_ws["telemetry"]["filtered_runs"] == 60
    assert any(r["crew"] is None for r in body_ws["telemetry"]["runs"])


# ---------------------------------------------------------------------------
# GÖDEL Probes 4 & 5: Real app.js Adversarial Payloads, Polling & Agent Note Isolation
# ---------------------------------------------------------------------------

_NODE_GODEL_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const appJs = fs.readFileSync(appJsPath, "utf-8");

function mkNode(tag, cls = "", text = "") {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    type: "",
    value: "",
    open: false,
    hidden: false,
    disabled: false,
    tabIndex: 0,
    scope: "",
    colSpan: 1,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    _text: String(text || ""),
    get childNodes() { return this.children; },
    get firstChild() { return this.children[0] || null; },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this.children = [];
      this._text = v === null || v === undefined ? "" : String(v);
    },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      add(name) { classes.add(name); },
      remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
      toggle(name, force) {
        if (force === undefined) {
          if (classes.has(name)) { classes.delete(name); return false; }
          classes.add(name); return true;
        }
        if (force) classes.add(name);
        else classes.delete(name);
        return Boolean(force);
      },
    },
    closest(selector) {
      const tags = selector.split(",").map((s) => s.trim().toUpperCase());
      let cur = this;
      while (cur) {
        if (tags.includes(cur.tagName)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    appendChild(child) {
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      return child;
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(type, ev = {}) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
    click() { this.dispatchEvent("click", { preventDefault() {} }); },
    focus() {},
    getBoundingClientRect() {
      return { top: 0, left: 0, bottom: 20, right: 80, width: 80, height: 20 };
    },
  };
  return node;
}

function mkText(text) {
  return {
    nodeType: 3,
    tagName: "#TEXT",
    textContent: String(text || ""),
    children: [],
    parentNode: null,
  };
}

function walk(root, pred, out = []) {
  if (!root) return out;
  if (pred(root)) out.push(root);
  for (const child of root.children || []) walk(child, pred, out);
  return out;
}

const byId = new Map();
const requiredIds = [
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core",
  "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
  "tab-status-qa", "tab-status-ui-grader",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "kpi-total-runs", "kpi-ok-pass", "kpi-ok-pass-detail", "kpi-fail-runs",
  "kpi-pass-rate", "kpi-success-rate",
  "filter-project", "filter-role", "filter-crew", "filter-status", "filter-reset-btn",
  "telemetry-table-body", "telemetry-disclosure-bar",
  "workloads-user", "workloads-status-badge", "workloads-notice",
  "count-pytest", "count-chromium", "count-podman", "workloads-list",
  "footer-git-commit", "footer-host-uptime",
];
for (const id of requiredIds) {
  const tag = id.startsWith("filter-") && id !== "filter-reset-btn" ? "select" : "div";
  const n = mkNode(tag);
  n.id = id;
  byId.set(id, n);
}

const docListeners = new Map();
const longNote = "Z".repeat(190) + " identical parallel crew QA report summary";
const multiXss = "<script>alert(1)</script><img src=x onerror=alert(2)>";

// 1 = initial adversarial, 2 = rotated log (Crew 2 gone), 3 = new QA run prepended
let scenarioPhase = 1;

function getScenarioTelemetry(queryStr) {
  const params = new URLSearchParams(queryStr || "");
  const crewParam = params.get("crew") || "";

  if (scenarioPhase === 2) {
    // Log rotated: only Crew 1 exists now; Crew 2 returns 0 matches
    const rotatedRuns = [
      {
        ts: "2026-12-10T04:20:00+01:00",
        project: "nostromo-hq",
        role: "dev",
        status: "ok",
        crew: "Crew 1",
        notes: "post-rotation run",
      },
    ];
    const filtered = crewParam
      ? rotatedRuns.filter(
          (r) => typeof r.crew === "string" && r.crew.toLowerCase() === crewParam.toLowerCase()
        )
      : rotatedRuns;
    return {
      status: "ok",
      error: null,
      telemetry_file: "/tmp/runs.jsonl",
      total_runs: rotatedRuns.length,
      filtered_runs: filtered.length,
      ok_count: 1,
      pass_count: 0,
      fail_count: 0,
      other_count: 0,
      pass_rate_percent: null,
      success_rate_percent: 100.0,
      malformed_lines_count: 0,
      by_role: { dev: 1 },
      by_project: { "nostromo-hq": 1 },
      by_crew: { "Crew 1": 1 },
      available_projects: ["nostromo-hq"],
      available_roles: ["dev"],
      available_statuses: ["ok"],
      available_crews: ["Crew 1"],
      runs: filtered,
    };
  }

  // Phase 1 & 3: non-string crew payloads + custom role + padded string + XSS
  const mkRun = (ts, role, status, crew, notes) => ({
    ts,
    project: "nostromo-hq",
    role,
    status,
    crew,
    notes,
  });
  const adversarialRuns = [
    mkRun("2026-12-10T04:10:00+01:00", "custom-bot", "ok", "  Crew 3  ", "custom padded"),
    mkRun("2026-12-10T04:09:00+01:00", "dev", "ok", 0, "crew zero"),
    mkRun("2026-12-10T04:08:00+01:00", "dev", "ok", false, "crew false"),
    mkRun("2026-12-10T04:07:00+01:00", "dev", "ok", true, "crew true"),
    mkRun("2026-12-10T04:06:00+01:00", "dev", "ok", 123, "crew int"),
    mkRun("2026-12-10T04:05:00+01:00", "dev", "ok", { slot: 1 }, "crew obj"),
    mkRun("2026-12-10T04:04:00+01:00", "dev", "ok", ["Crew 1"], "crew arr"),
    mkRun("2026-12-10T04:03:00+01:00", "dev", "ok", "   ", "crew whitespace"),
    mkRun("2026-12-10T04:02:00+01:00", "qa", "pass", multiXss, "crew multi-xss"),
    mkRun("2026-12-10T04:01:00+01:00", "qa", "pass", "Crew 2", "crew 2 match"),
  ];
  const filtered = crewParam
    ? adversarialRuns.filter(
        (r) =>
          typeof r.crew === "string" &&
          r.crew.trim().toLowerCase() === crewParam.toLowerCase()
      )
    : adversarialRuns;
  return {
    status: "ok",
    error: null,
    telemetry_file: "/tmp/runs.jsonl",
    total_runs: adversarialRuns.length,
    filtered_runs: filtered.length,
    ok_count: 8,
    pass_count: 2,
    fail_count: 0,
    other_count: 0,
    pass_rate_percent: 100.0,
    success_rate_percent: 100.0,
    malformed_lines_count: 0,
    by_role: { "custom-bot": 1, dev: 7, qa: 2 },
    by_project: { "nostromo-hq": 10 },
    by_crew: { "Crew 2": 1, "Crew 3": 1 },
    available_projects: ["nostromo-hq"],
    available_roles: ["custom-bot", "dev", "qa"],
    available_statuses: ["ok", "pass"],
    available_crews: ["Crew 1", "Crew 2", "Crew 3"],
    runs: filtered,
  };
}

function getScenarioAgents() {
  const qaRuns = [
    {
      ts: "2026-12-10T04:15:00+01:00",
      project: "nostromo-hq",
      role: "qa",
      status: "pass",
      crew: "Crew 1",
      notes: longNote,
    },
    {
      ts: "2026-12-10T04:15:00+01:00",
      project: "nostromo-hq",
      role: "qa",
      status: "pass",
      crew: "Crew 2",
      notes: longNote,
    },
    {
      ts: "2026-12-10T04:10:00+01:00",
      project: "",
      role: "qa",
      status: "pass",
      crew: "Crew 2",
      notes: "missing project with crew",
    },
    {
      ts: "2026-12-10T04:09:00+01:00",
      project: "nostromo-hq",
      role: "qa",
      status: "pass",
      crew: { bad: true },
      notes: "non-string crew in agent history",
    },
  ];
  if (scenarioPhase === 3) {
    qaRuns.unshift({
      ts: "2026-12-10T04:18:00+01:00",
      project: "nostromo-hq",
      role: "qa",
      status: "pass",
      crew: "Crew 3",
      notes: longNote,
    });
  }

  const devRuns = [
    {
      ts: "2026-12-10T04:12:00+01:00",
      project: "nostromo-hq",
      role: "dev",
      status: "ok",
      crew: "Crew 2",
      notes: "fallback latest_run test",
    },
  ];
  const bossRuns = [
    {
      ts: "2026-12-10T04:11:00+01:00",
      project: "nostromo-hq",
      role: "boss",
      status: "ok",
      crew: { bad: 1 },
      notes: "non-string latest crew",
    },
  ];
  const designerRuns = [
    {
      ts: "2026-12-10T04:11:00+01:00",
      project: "nostromo-hq",
      role: "ui-designer",
      status: "ok",
      crew: multiXss,
      notes: "xss latest crew",
    },
  ];
  const graderRuns = [
    {
      ts: "2026-12-10T04:11:00+01:00",
      project: "nostromo-hq",
      role: "ui-grader",
      status: "pass",
      crew: null,
      notes: "legacy grader",
    },
  ];

  const mkAgent = (role, runs, latestRunOverride) => ({
    role,
    label: role,
    description: `${role} desc`,
    artifact_filename: "SPEC.md",
    latest_status: runs[0].status,
    is_running: false,
    total_runs: runs.length,
    ok_count: runs.length,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: latestRunOverride === undefined ? runs[0] : latestRunOverride,
    runs,
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  });

  return {
    status: "ok",
    agents: [
      mkAgent("boss", bossRuns),
      mkAgent("ui-designer", designerRuns),
      mkAgent("dev", devRuns, null), // Probe null latest_run fallback to runs[0]
      mkAgent("qa", qaRuns),
      mkAgent("ui-grader", graderRuns),
    ],
  };
}

const fetchLog = [];
const sandbox = {
  console,
  URLSearchParams,
  setTimeout,
  clearTimeout,
  window: {
    location: { hash: "" },
    innerWidth: 1440,
    innerHeight: 900,
    setInterval: () => 1,
    clearInterval: () => {},
    addEventListener: () => {},
    history: { replaceState: () => {} },
  },
  document: {
    body: mkNode("body"),
    activeElement: null,
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: () => [],
    querySelector: () => null,
    createElement: (tag) => mkNode(tag),
    createTextNode: (t) => mkText(t),
    createDocumentFragment: () => mkNode("fragment"),
    addEventListener: (type, fn) => {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
  },
  fetch: async (url) => {
    fetchLog.push(url);
    const qIdx = url.indexOf("?");
    const qs = qIdx >= 0 ? url.slice(qIdx + 1) : "";
    const tel = getScenarioTelemetry(qs);
    if (url.startsWith("/api/telemetry")) {
      return { ok: true, status: 200, json: async () => tel };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: "2026-12-10T04:18:00+01:00",
        git_commit: "deadbee",
        metrics: { status: "ok", source: "stub" },
        workspaces: {
          status: "ok",
          workspace_dir: "/tmp",
          total_projects: 0,
          dirty_projects: 0,
          projects: [],
        },
        telemetry: tel,
        workloads: {
          status: "ok",
          user: "agent",
          pytest_count: 0,
          chromium_count: 0,
          podman_count: 0,
          processes: [],
          containers: [],
        },
        agents: getScenarioAgents(),
        tickets: {
          status: "ok",
          source: "stub",
          total: 0,
          by_status: {},
          projects: [],
          tickets: [],
        },
        crew: {
          status: "ok",
          active_projects: [],
          max_concurrent_crews: 2,
          runs: [],
        },
      }),
    };
  },
};

vm.runInNewContext(appJs, sandbox);

const flush = async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
};

(async () => {
  await flush();

  // Inspect Phase 1 adversarial Overview rows
  const tbody = byId.get("telemetry-table-body");
  const overviewAudit = tbody.children.map((tr) => {
    const roleCell = tr.children[2];
    const roleTag = roleCell.children[0] ? roleCell.children[0].tagName : "";
    const crewTags = walk(roleCell, (n) => n.classList && n.classList.contains("run-crew-tag"));
    const dangerousTags = walk(tr, (n) => n.tagName === "IMG" || n.tagName === "SCRIPT");
    return {
      roleTag,
      crewTexts: crewTags.map((n) => n.textContent),
      dangerousCount: dangerousTags.length,
    };
  });

  // Inspect Agent tabs Phase 1
  const getAgentMeta = (role) => {
    const root = byId.get(role === "boss" ? "boss-agent-core" : `panel-tab-${role}`);
    const hdr = walk(root, (n) => n.classList && n.classList.contains("agent-latest-header"))[0];
    const meta = walk(hdr, (n) => n.classList && n.classList.contains("panel-meta"))[0];
    const dangerous = walk(hdr, (n) => n.tagName === "IMG" || n.tagName === "SCRIPT").length;
    return { text: meta ? meta.textContent : "", dangerous };
  };
  const bossMeta = getAgentMeta("boss");
  const designerMeta = getAgentMeta("ui-designer");
  const devFallbackMeta = getAgentMeta("dev");

  const getQaRows = () => {
    const root = byId.get("panel-tab-qa");
    const table = walk(root, (n) => n.tagName === "TABLE")[0];
    const qaTbody = walk(table, (n) => n.tagName === "TBODY")[0];
    return qaTbody.children;
  };
  const getCrewTagTexts = (cell) =>
    walk(cell, (n) => n.classList && n.classList.contains("run-crew-tag")).map(
      (n) => n.textContent
    );

  const qaRowsInitial = getQaRows();
  const qaRow2ProjectText = qaRowsInitial[2].children[1].children[0].textContent;
  const qaRow2CrewTags = getCrewTagTexts(qaRowsInitial[2].children[1]);
  const qaRow3CrewTags = getCrewTagTexts(qaRowsInitial[3].children[1]);

  // Probe 5a: Expand QA row 0 (Crew 1) ONLY; row 1 (Crew 2, same ts+notes) stays collapsed
  const getToggle = (tr) =>
    walk(tr, (n) => n.classList && n.classList.contains("btn-text-toggle"))[0];
  getToggle(qaRowsInitial[0]).click();
  const qaRow0ExpandedBeforePoll = getToggle(getQaRows()[0]).getAttribute("aria-expanded");
  const qaRow1ExpandedBeforePoll = getToggle(getQaRows()[1]).getAttribute("aria-expanded");

  // Probe 5b: Select Crew 2, then click Refresh with Phase 3 (Crew 3 prepended to QA)
  const filterCrew = byId.get("filter-crew");
  const refreshBtn = byId.get("refresh-btn");
  const resetBtn = byId.get("filter-reset-btn");

  filterCrew.value = "Crew 2";
  filterCrew.dispatchEvent("change");
  await flush();

  scenarioPhase = 3;
  refreshBtn.click();
  await flush();

  const qaRowsAfterPrepend = getQaRows();
  // Row 0 is new Crew 3, Row 1 is Crew 1 (expanded), Row 2 is Crew 2 (collapsed)
  const qaAfterPrependStates = [0, 1, 2].map((i) => ({
    crew: getCrewTagTexts(qaRowsAfterPrepend[i].children[1]),
    expanded: getToggle(qaRowsAfterPrepend[i]).getAttribute("aria-expanded"),
  }));
  const dashboardCallUsedCrewFilter = fetchLog.some(
    (u) => u.startsWith("/api/dashboard?") && u.includes("crew=Crew+2")
  );

  // Probe 5c: Pressing 'r' while #filter-crew is focused must NOT fire refreshDashboard
  const fetchesBeforeKey = fetchLog.length;
  sandbox.document.activeElement = filterCrew;
  for (const fn of docListeners.get("keydown") || []) {
    fn({
      key: "r",
      target: filterCrew,
      defaultPrevented: false,
      isComposing: false,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      preventDefault() {},
    });
  }
  await flush();
  const fetchesAfterKeyOnFilterCrew = fetchLog.length;

  // Probe 5d: Log rotation drops Crew 2 from available_crews while Crew 2 is still selected
  scenarioPhase = 2;
  refreshBtn.click();
  await flush();
  const rotatedCrewValue = filterCrew.value;
  const rotatedCrewOptions = filterCrew.children.map((o) => o.value);
  const rotatedEmptyText = tbody.children[0].children[0].textContent;
  const rotatedEmptyColSpan = tbody.children[0].children[0].colSpan;

  // Click Reset -> clears filterCrew, prunes stale Crew 2 option, restores rotated Crew 1 run
  resetBtn.click();
  await flush();
  const afterResetCrewValue = filterCrew.value;
  const afterResetCrewOptions = filterCrew.children.map((o) => o.value);
  const afterResetRowCount = tbody.children.length;

  process.stdout.write(JSON.stringify({
    overviewAudit,
    bossMeta,
    designerMeta,
    devFallbackMeta,
    qaRow2ProjectText,
    qaRow2CrewTags,
    qaRow3CrewTags,
    qaRow0ExpandedBeforePoll,
    qaRow1ExpandedBeforePoll,
    qaAfterPrependStates,
    dashboardCallUsedCrewFilter,
    fetchesBeforeKey,
    fetchesAfterKeyOnFilterCrew,
    rotatedCrewValue,
    rotatedCrewOptions,
    rotatedEmptyText,
    rotatedEmptyColSpan,
    afterResetCrewValue,
    afterResetCrewOptions,
    afterResetRowCount,
  }));
})();
"""


def test_godel_probes4_and_5_frontend_adversarial_payloads_polling_and_agent_note_isolation(
    tmp_path: Path,
) -> None:
    """Real app.js DOM check for adversarial payloads, polling state, R-key guard & note keys."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available for DOM harness test")

    harness_path = tmp_path / "godel_crew_harness.js"
    harness_path.write_text(_NODE_GODEL_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(materialized_app_js_path())],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, f"Node harness failed:\n{proc.stderr}\n{proc.stdout}"
    res = json.loads(proc.stdout)

    # Probe 4a: Overview rows (default limit = 8 visible rows)
    ov = res["overviewAudit"]
    assert len(ov) == 8
    # Row 0: non-canonical role renders <span> badge + trimmed "Crew 3"
    assert ov[0]["roleTag"] == "SPAN"
    assert ov[0]["crewTexts"] == ["Crew 3"]
    # Rows 1..7: 0, false, true, 123, {slot:1}, ["Crew 1"], "   " -> ALL render zero crew tags
    for idx in range(1, 8):
        assert ov[idx]["crewTexts"] == [], (
            f"Unexpected crew tag on adversarial row {idx}: {ov[idx]}"
        )
        assert ov[idx]["dangerousCount"] == 0

    # Probe 4b: Agent Latest Activity headers
    # Boss had non-string crew {bad: 1} -> omitted cleanly (no [object Object], no double '· ·')
    assert "[object" not in res["bossMeta"]["text"]
    assert "· ·" not in res["bossMeta"]["text"]
    assert res["bossMeta"]["dangerous"] == 0

    # UI-Designer had multi-tag XSS crew -> rendered strictly as inert text, 0 <script>/<img>
    assert "<script>alert(1)</script><img src=x onerror=alert(2)>" in res["designerMeta"]["text"]
    assert res["designerMeta"]["dangerous"] == 0

    # Dev had latest_run=null -> fell back to runs[0] and surfaced "Crew 2" cleanly
    assert " · nostromo-hq · Crew 2 · OK" in res["devFallbackMeta"]["text"]

    # Probe 4c: Agent Run History missing project + valid crew, and non-string crew
    assert res["qaRow2ProjectText"] == "—"
    assert res["qaRow2CrewTags"] == ["Crew 2"]
    assert res["qaRow3CrewTags"] == []

    # Probe 5a & 5b: Agent Run History identical-timestamp parallel-crew note expand isolation
    assert res["qaRow0ExpandedBeforePoll"] == "true"
    assert res["qaRow1ExpandedBeforePoll"] == "false"
    assert res["dashboardCallUsedCrewFilter"] is True
    # After Crew 3 is prepended at row 0, expanded state stays strictly pinned to Crew 1 (now row 1)
    assert res["qaAfterPrependStates"] == [
        {"crew": ["Crew 3"], "expanded": "false"},
        {"crew": ["Crew 1"], "expanded": "true"},
        {"crew": ["Crew 2"], "expanded": "false"},
    ]

    # Probe 5c: Pressing 'r' while #filter-crew is focused must NOT fire refreshDashboard
    assert res["fetchesAfterKeyOnFilterCrew"] == res["fetchesBeforeKey"]

    # Probe 5d: Log rotation preserves stale selected Crew 2 option + filtered empty state;
    # Reset clears filter, prunes stale option, and restores unfiltered runs
    assert res["rotatedCrewValue"] == "Crew 2"
    assert res["rotatedCrewOptions"] == ["", "Crew 1", "Crew 2"]
    assert res["rotatedEmptyText"] == "No telemetry runs match the selected filters."
    assert res["rotatedEmptyColSpan"] == 5

    assert res["afterResetCrewValue"] == ""
    assert res["afterResetCrewOptions"] == ["", "Crew 1"]
    assert res["afterResetRowCount"] == 1


# ---------------------------------------------------------------------------
# GÖDEL Probe 6: Dynamic CSS Token WCAG AA Audit, Responsive Layout & Content-Hash Parity
# ---------------------------------------------------------------------------


def test_godel_probe6_dynamic_css_token_contrast_layout_and_asset_parity(tmp_path: Path) -> None:
    """Parse live :root tokens from styles.css directly and verify contrast, layout & parity."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    html = (materialized_index_html_path()).read_text(encoding="utf-8")

    # Dynamically extract :root CSS variables
    root_match = re.search(r":root\s*\{([^}]*)\}", css)
    assert root_match is not None
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_match.group(1)))
    for required_token in (
        "--text-muted",
        "--text-secondary",
        "--text-primary",
        "--bg-input",
        "--bg-hover",
        "--bg-card",
        "--bg-panel",
    ):
        assert required_token in tokens, f"Missing CSS token {required_token}"

    # Extract .run-row-latest rgba background directly from styles.css
    latest_bg_match = re.search(
        r"\.data-table\s+tbody\s+tr\.run-row-latest\s*\{[^}]*background-color:\s*rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([0-9.]+)\s*\)",
        css,
    )
    assert latest_bg_match is not None
    lr, lg, lb = (
        int(latest_bg_match.group(1)),
        int(latest_bg_match.group(2)),
        int(latest_bg_match.group(3)),
    )
    la = float(latest_bg_match.group(4))

    fg_muted = _hex_to_rgb(tokens["--text-muted"])
    fg_secondary = _hex_to_rgb(tokens["--text-secondary"])
    fg_primary = _hex_to_rgb(tokens["--text-primary"])
    bg_input = _hex_to_rgb(tokens["--bg-input"])
    bg_hover = _hex_to_rgb(tokens["--bg-hover"])
    bg_card = _hex_to_rgb(tokens["--bg-card"])
    bg_panel = _hex_to_rgb(tokens["--bg-panel"])
    bg_latest = _blend_rgba((lr, lg, lb), la, tokens["--bg-input"])

    # WCAG AA >= 4.5:1 across every surface
    assert _contrast_ratio(fg_muted, bg_input) >= 4.5
    assert _contrast_ratio(fg_muted, bg_latest) >= 4.5
    assert _contrast_ratio(fg_muted, bg_hover) >= 4.5
    assert _contrast_ratio(fg_secondary, bg_card) >= 4.5
    assert _contrast_ratio(fg_secondary, bg_panel) >= 4.5
    assert _contrast_ratio(fg_primary, bg_input) >= 4.5

    # Verify .run-crew-tag ellipsis, unboxed styling & desktop/mobile .filter-bar rules
    crew_rule_match = re.search(r"(?:^|\n)\.run-crew-tag\s*\{([^}]*)\}", css)
    assert crew_rule_match is not None
    crew_body = crew_rule_match.group(1)
    for decl in (
        "display: block;",
        "max-width: 20ch;",
        "white-space: nowrap;",
        "overflow: hidden;",
        "text-overflow: ellipsis;",
        "color: var(--text-muted);",
    ):
        assert decl in crew_body, f"Missing declaration `{decl}` in .run-crew-tag"
    assert "background" not in crew_body
    assert "border" not in crew_body

    # Desktop single-row reset button rule
    assert (
        re.search(
            r"\.filter-bar\s+\.btn-secondary\s*\{[^}]*flex:\s*0\s+0\s+auto;[^}]*white-space:\s*nowrap;",
            css,
            re.DOTALL,
        )
        is not None
    )

    # Mobile <= 640px 2x2 grid rule for .filter-bar
    mobile_block_match = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{(.+)$", css, re.DOTALL)
    assert mobile_block_match is not None
    mobile_css = mobile_block_match.group(1)
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in mobile_css
    assert "min-height: 36px;" in mobile_css
    assert "grid-column: 1 / -1;" in mobile_css

    # Static asset hygiene & content-hash parity
    assert css.count("{") == css.count("}")
    assert 'href="/static/styles.css"' in html
    assert 'src="/static/app.js"' in html
    assert "?v=" not in html
    assert 'for="filter-crew"' in html
    assert 'id="filter-crew"' in html
    assert re.search(r"\btitle\s*=", html) is None
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "insertAdjacentHTML" not in js

    client = TestClient(create_app(_make_settings_from_lines(tmp_path, [])))
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    css_hash = hashlib.sha256((materialized_styles_css_path()).read_bytes()).hexdigest()[:8]
    js_hash = hashlib.sha256((materialized_app_js_path()).read_bytes()).hexdigest()[:8]
    assert f'href="/static/styles.css?v={css_hash}"' in root_resp.text
    assert f'src="/static/app.js?v={js_hash}"' in root_resp.text
    for endpoint in (
        f"/static/styles.css?v={css_hash}",
        "/static/styles.css",
        f"/static/app.js?v={js_hash}",
        "/static/app.js",
    ):
        r = client.get(endpoint)
        assert r.status_code == 200
        assert r.headers.get("cache-control") == "no-cache"
