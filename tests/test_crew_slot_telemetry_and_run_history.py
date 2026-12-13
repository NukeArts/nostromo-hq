"""Deterministic tests for TKT-0022: Show Crew Slot on Agent Telemetry and Run History."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.telemetry import _parse_crew, collect_telemetry
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TelemetryPayload, TelemetryRun
from tests._static_bundle import (
    materialized_app_js_path,
)


def _make_settings(
    tmp_path: Path, records: list[dict[str, Any]] | None = None
) -> DashboardSettings:
    """Create isolated DashboardSettings backed by a temp runs.jsonl."""
    telemetry_file = tmp_path / "runs.jsonl"
    if records is None:
        telemetry_file.write_text("", encoding="utf-8")
    else:
        telemetry_file.write_text(
            "\n".join(json.dumps(r) for r in records) + "\n",
            encoding="utf-8",
        )
    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=workspace_dir,
        telemetry_file=telemetry_file,
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )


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


class _FilterBarAuditParser(HTMLParser):
    """Audit index.html filter-bar controls, cache-busting assets, and title attributes."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []
        self._in_filter_bar = False
        self._filter_bar_depth = 0
        self.filter_bar_control_ids: list[str] = []
        self._current_select_id: str | None = None
        self._in_option = False
        self.select_default_options: dict[str, list[tuple[str, str]]] = {}
        self._current_option_val = ""
        self._current_option_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map:
            self.title_attrs.append((tag, str(attr_map["title"])))

        cls = attr_map.get("class") or ""
        if tag == "div" and "filter-bar" in cls.split():
            self._in_filter_bar = True
            self._filter_bar_depth = 1
        elif self._in_filter_bar:
            if tag == "div":
                self._filter_bar_depth += 1
            if tag in {"select", "button"} and attr_map.get("id"):
                self.filter_bar_control_ids.append(str(attr_map["id"]))
            if tag == "select" and attr_map.get("id"):
                self._current_select_id = str(attr_map["id"])
                self.select_default_options.setdefault(self._current_select_id, [])
            elif tag == "option" and self._current_select_id:
                self._in_option = True
                self._current_option_val = str(attr_map.get("value") or "")
                self._current_option_text = []

    def handle_data(self, data: str) -> None:
        if self._in_option:
            self._current_option_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "option" and self._in_option and self._current_select_id:
            self.select_default_options[self._current_select_id].append(
                (self._current_option_val, "".join(self._current_option_text).strip())
            )
            self._in_option = False
        elif tag == "select":
            self._current_select_id = None
        elif self._in_filter_bar and tag == "div":
            self._filter_bar_depth -= 1
            if self._filter_bar_depth <= 0:
                self._in_filter_bar = False


# ---------------------------------------------------------------------------
# AC-1: Backend Schema, Parsing, Natural Sorting & Filtering
# ---------------------------------------------------------------------------


def test_models_backward_compatibility_and_defaults() -> None:
    """AC-1.1 & AC-1.2: Additive crew fields default cleanly for legacy callers."""
    run = TelemetryRun(
        ts="2026-12-10T04:00:00+01:00",
        project="nostromo-hq",
        role="dev",
        status="ok",
    )
    assert run.crew is None

    payload = TelemetryPayload(status="ok", telemetry_file="/tmp/runs.jsonl")
    assert payload.by_crew == {}
    assert payload.available_crews == []


def test_parse_crew_sanitizes_strings_and_rejects_non_strings() -> None:
    """AC-1.3: _parse_crew trims valid strings and returns None for empty/non-string values."""
    assert _parse_crew("Crew 1") == "Crew 1"
    assert _parse_crew("  Crew 2 \t\n ") == "Crew 2"
    assert _parse_crew("") is None
    assert _parse_crew("   \t ") is None
    assert _parse_crew(None) is None
    assert _parse_crew(123) is None
    assert _parse_crew(3.14) is None
    assert _parse_crew(True) is None
    assert _parse_crew(False) is None
    assert _parse_crew(["Crew 1"]) is None
    assert _parse_crew({"slot": 1}) is None


def test_collect_telemetry_parses_malformed_crew_values_and_natural_sorts(tmp_path: Path) -> None:
    """AC-1.3 & AC-1.4: Non-string crew fields never fail lines; available_crews sorts naturally."""
    records: list[dict[str, Any]] = [
        {
            "ts": "2026-12-10T04:01:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": "Crew 10",
            "notes": "slot ten",
        },
        {
            "ts": "2026-12-10T04:02:00+01:00",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "crew": "  Crew 2  ",
            "notes": "slot two padded",
        },
        {
            "ts": "2026-12-10T04:03:00+01:00",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "ok",
            "crew": "Crew 1",
            "notes": "slot one",
        },
        {
            "ts": "2026-12-10T04:04:00+01:00",
            "project": "nostromo-hq",
            "role": "ui-designer",
            "status": "ok",
            "crew": "Crew 3",
            "notes": "slot three",
        },
        {
            "ts": "2026-12-10T04:05:00+01:00",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "crew": "Alpha",
            "notes": "custom crew",
        },
        # Legacy and adversarial non-string crew values
        {
            "ts": "2026-12-10T04:06:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "legacy omitted",
        },
        {
            "ts": "2026-12-10T04:07:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": None,
            "notes": "null crew",
        },
        {
            "ts": "2026-12-10T04:08:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": "   ",
            "notes": "blank crew",
        },
        {
            "ts": "2026-12-10T04:09:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": 123,
            "notes": "int crew",
        },
        {
            "ts": "2026-12-10T04:10:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": True,
            "notes": "bool crew",
        },
        {
            "ts": "2026-12-10T04:11:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": ["Crew 1"],
            "notes": "list crew",
        },
        {
            "ts": "2026-12-10T04:12:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": {"slot": 1},
            "notes": "dict crew",
        },
    ]
    settings = _make_settings(tmp_path, records)
    result = collect_telemetry(settings)

    assert result.status == "ok"
    assert result.malformed_lines_count == 0
    assert result.total_runs == 12
    assert result.available_crews == ["Crew 1", "Crew 2", "Crew 3", "Crew 10", "Alpha"]
    assert result.by_crew == {
        "Crew 1": 1,
        "Crew 2": 1,
        "Crew 3": 1,
        "Crew 10": 1,
        "Alpha": 1,
    }

    by_notes = {r.notes: r.crew for r in result.runs}
    assert by_notes["slot two padded"] == "Crew 2"
    for key in (
        "legacy omitted",
        "null crew",
        "blank crew",
        "int crew",
        "bool crew",
        "list crew",
        "dict crew",
    ):
        assert by_notes[key] is None


def test_collect_telemetry_crew_filtering_case_insensitive_and_kpis_preserved(
    tmp_path: Path,
) -> None:
    """AC-1.5: Crew filter is case-insensitive, excludes crew=None, and preserves global KPIs."""
    records = [
        {
            "ts": "2026-12-10T04:01:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": "Crew 1",
            "notes": "c1 dev",
        },
        {
            "ts": "2026-12-10T04:02:00+01:00",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "crew": "Crew 2",
            "notes": "c2 qa",
        },
        {
            "ts": "2026-12-10T04:03:00+01:00",
            "project": "host-pulse",
            "role": "qa",
            "status": "fail",
            "crew": "Crew 2",
            "notes": "c2 host-pulse fail",
        },
        {
            "ts": "2026-12-10T04:04:00+01:00",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": "legacy qa no crew",
        },
    ]
    settings = _make_settings(tmp_path, records)

    filtered = collect_telemetry(settings, crew="  crew 2 ")
    assert filtered.total_runs == 4
    assert filtered.ok_count == 1
    assert filtered.pass_count == 2
    assert filtered.fail_count == 1
    assert filtered.available_crews == ["Crew 1", "Crew 2"]
    assert filtered.by_crew == {"Crew 1": 1, "Crew 2": 2}
    assert filtered.filtered_runs == 2
    assert [r.notes for r in filtered.runs] == ["c2 host-pulse fail", "c2 qa"]
    assert all(r.crew == "Crew 2" for r in filtered.runs)

    combined = collect_telemetry(settings, project="nostromo-hq", role="qa", crew="CREW 2")
    assert combined.total_runs == 4
    assert combined.filtered_runs == 1
    assert combined.runs[0].notes == "c2 qa"

    no_match = collect_telemetry(settings, role="dev", crew="Crew 2")
    assert no_match.total_runs == 4
    assert no_match.filtered_runs == 0
    assert no_match.runs == []


def test_api_endpoints_serialize_crew_and_isolate_dashboard_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-1.6 & AC-1.7: /api/telemetry, /api/agents, /api/dashboard expose crew & isolate agents."""
    records = [
        {
            "ts": "2026-12-10T04:01:00+01:00",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "ok",
            "crew": "Crew 1",
            "notes": "boss crew 1",
        },
        {
            "ts": "2026-12-10T04:02:00+01:00",
            "project": "nostromo-hq",
            "role": "ui-designer",
            "status": "ok",
            "crew": "Crew 2",
            "notes": "designer crew 2",
        },
        {
            "ts": "2026-12-10T04:03:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "crew": "Crew 1",
            "notes": "dev crew 1",
        },
        {
            "ts": "2026-12-10T04:04:00+01:00",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "crew": "Crew 2",
            "notes": "qa crew 2",
        },
        {
            "ts": "2026-12-10T04:05:00+01:00",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "notes": "legacy grader no crew",
        },
    ]
    settings = _make_settings(tmp_path, records)

    # Stub external host/network collectors for deterministic API test
    from nostromo_hq import app as app_module
    from nostromo_hq.models import (
        MetricsPayload,
        TicketsOverviewPayload,
        WorkloadsPayload,
        WorkspacesPayload,
    )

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
    monkeypatch.setattr(app_module, "collect_app_commit", lambda _s: "abc1234")

    client = TestClient(create_app(settings))

    # 1. GET /api/telemetry?crew=Crew+2
    tel_resp = client.get("/api/telemetry", params={"crew": "Crew 2"})
    assert tel_resp.status_code == 200
    tel = tel_resp.json()
    assert tel["available_crews"] == ["Crew 1", "Crew 2"]
    assert tel["by_crew"] == {"Crew 1": 2, "Crew 2": 2}
    assert tel["filtered_runs"] == 2
    assert [r["role"] for r in tel["runs"]] == ["qa", "ui-designer"]
    assert all(r["crew"] == "Crew 2" for r in tel["runs"])

    # 2. GET /api/agents
    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    agents_by_role = {a["role"]: a for a in agents_resp.json()["agents"]}
    assert agents_by_role["boss"]["latest_run"]["crew"] == "Crew 1"
    assert agents_by_role["ui-designer"]["latest_run"]["crew"] == "Crew 2"
    assert agents_by_role["dev"]["latest_run"]["crew"] == "Crew 1"
    assert agents_by_role["qa"]["latest_run"]["crew"] == "Crew 2"
    assert agents_by_role["ui-grader"]["latest_run"]["crew"] is None

    # 3. GET /api/dashboard?crew=Crew+2 isolates dashboard.agents from telemetry crew filter
    dash_resp = client.get("/api/dashboard", params={"crew": "Crew 2"})
    assert dash_resp.status_code == 200
    dash = dash_resp.json()
    assert dash["telemetry"]["filtered_runs"] == 2
    assert all(r["crew"] == "Crew 2" for r in dash["telemetry"]["runs"])

    dash_agents = {a["role"]: a for a in dash["agents"]["agents"]}
    assert dash_agents["boss"]["total_runs"] == 1
    assert dash_agents["boss"]["latest_run"]["crew"] == "Crew 1"
    assert dash_agents["dev"]["total_runs"] == 1
    assert dash_agents["dev"]["runs"][0]["crew"] == "Crew 1"
    assert dash_agents["qa"]["latest_run"]["crew"] == "Crew 2"
    assert dash_agents["ui-grader"]["total_runs"] == 1
    assert dash_agents["ui-grader"]["latest_run"]["crew"] is None


# ---------------------------------------------------------------------------
# AC-4: Static HTML, CSS, Content-Hash Cache-Busting, Security & WCAG AA Contrast
# ---------------------------------------------------------------------------


def test_static_html_css_v16_parity_contrast_and_hygiene(tmp_path: Path) -> None:
    """AC-4 & DES-1..DES-8: Verify hash parity, filter-bar order, CSS tokens, and WCAG AA."""
    settings = _make_settings(tmp_path)
    client = TestClient(create_app(settings))

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text

    parser = _FilterBarAuditParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.title_attrs == []
    assert parser.filter_bar_control_ids == [
        "filter-project",
        "filter-role",
        "filter-crew",
        "filter-status",
        "filter-reset-btn",
    ]
    assert parser.select_default_options["filter-crew"] == [("", "All crews")]

    css_resp = client.get(parser.stylesheets[0])
    js_resp = client.get(parser.scripts[0])
    css_raw = client.get("/static/styles.css")
    js_raw = client.get("/static/app.js")
    assert css_resp.status_code == 200
    assert js_resp.status_code == 200
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert css_raw.headers.get("cache-control") == "no-cache"
    assert js_raw.headers.get("cache-control") == "no-cache"
    assert css_resp.content == css_raw.content
    assert js_resp.content == js_raw.content
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_raw.content).hexdigest()[:8]}"
    )
    assert parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_raw.content).hexdigest()[:8]}"

    css = css_resp.text
    js = js_resp.text

    # Balanced CSS braces and zero unsafe DOM sinks or native title attrs
    assert css.count("{") == css.count("}")
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "insertAdjacentHTML" not in js
    assert re.search(r'\.setAttribute\(\s*["\']title["\']', js) is None

    # Verify .run-crew-tag & mobile 2x2 .filter-bar rules exist
    assert ".data-table td.cell-role" in css
    crew_rule = re.search(r"\.run-crew-tag\s*\{([^}]*)\}", css)
    assert crew_rule is not None
    crew_body = crew_rule.group(1)
    assert "color: var(--text-muted);" in crew_body
    assert "background" not in crew_body
    assert "border" not in crew_body

    # WCAG AA contrast verification (>= 4.5:1) using exact design tokens from styles.css
    text_muted = _hex_to_rgb("#93a7bf")
    text_secondary = _hex_to_rgb("#aec0d6")
    bg_input = _hex_to_rgb("#0e151f")
    bg_hover = _hex_to_rgb("#1d293b")
    bg_card = _hex_to_rgb("#182231")
    bg_latest = _blend_rgba((92, 184, 255), 0.07, "#0e151f")

    assert _contrast_ratio(text_muted, bg_input) >= 4.5
    assert _contrast_ratio(text_muted, bg_latest) >= 4.5
    assert _contrast_ratio(text_muted, bg_hover) >= 4.5
    assert _contrast_ratio(text_secondary, bg_card) >= 4.5


# ---------------------------------------------------------------------------
# AC-2, AC-3, AC-5: Real app.js DOM Rendering, Filtering, XSS & Legacy Resilience
# ---------------------------------------------------------------------------

_NODE_CREW_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const mode = process.argv[3]; // "full" or "legacy-no-crew-filter"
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
  "filter-project", "filter-role", "filter-status", "filter-reset-btn",
  "telemetry-table-body", "telemetry-disclosure-bar",
  "workloads-user", "workloads-status-badge", "workloads-notice",
  "count-pytest", "count-chromium", "count-podman", "workloads-list",
  "footer-git-commit", "footer-host-uptime",
];
if (mode === "full") {
  requiredIds.push("filter-crew");
}
for (const id of requiredIds) {
  const tag = id.startsWith("filter-") && id !== "filter-reset-btn" ? "select" : "div";
  const n = mkNode(tag);
  n.id = id;
  byId.set(id, n);
}

const longNote = "A".repeat(180) + " detailed parallel crew telemetry note";
const xssCrew = "<img src=x onerror=alert(1)>";

const baseTelemetryRuns = [
  {
    ts: "2026-12-10T04:05:00+01:00",
    project: "nostromo-hq",
    role: "dev",
    status: "ok",
    crew: "Crew 1",
    notes: longNote,
  },
  {
    ts: "2026-12-10T04:05:00+01:00",
    project: "nostromo-hq",
    role: "dev",
    status: "ok",
    crew: "Crew 2",
    notes: longNote,
  },
  {
    ts: "2026-12-10T04:04:00+01:00",
    project: "nostromo-hq",
    role: "qa",
    status: "pass",
    crew: null,
    notes: "Legacy run without crew",
  },
  {
    ts: "2026-12-10T04:03:00+01:00",
    project: "nostromo-hq",
    role: "boss",
    status: "ok",
    crew: xssCrew,
    notes: "XSS crew payload test",
  },
];

const roles = ["boss", "ui-designer", "dev", "qa", "ui-grader"];
const agentEntries = roles.map((role, idx) => {
  const crew = idx % 2 === 0 ? "Crew 1" : "Crew 2";
  const latestRun =
    role === "ui-grader"
      ? {
          ts: "2026-12-10T04:06:00+01:00",
          project: "nostromo-hq",
          role,
          status: "pass",
          crew: null,
          notes: "Legacy grader latest without crew",
        }
      : {
          ts: "2026-12-10T04:06:00+01:00",
          project: "nostromo-hq",
          role,
          status: "ok",
          crew,
          notes: `${role} latest run`,
        };
  const secondRun =
    role === "boss"
      ? {
          ts: "2026-12-10T04:01:00+01:00",
          project: "nostromo-hq",
          role,
          status: "ok",
          crew: xssCrew,
          notes: "Boss xss run",
        }
      : {
          ts: "2026-12-10T04:01:00+01:00",
          project: "nostromo-hq",
          role,
          status: "ok",
          crew: null,
          notes: `${role} legacy run`,
        };
  return {
    role,
    label: role,
    description: `${role} desc`,
    artifact_filename: "SPEC.md",
    latest_status: latestRun.status,
    is_running: false,
    total_runs: 2,
    ok_count: 2,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: 100.0,
    latest_run: latestRun,
    runs: [latestRun, secondRun],
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
});

const fetchLog = [];
function buildTelemetryPayload(queryStr) {
  const params = new URLSearchParams(queryStr || "");
  const crewParam = params.get("crew") || "";
  const roleParam = params.get("role") || "";
  let runs = baseTelemetryRuns.slice();
  if (crewParam) {
    runs = runs.filter(
      (r) => typeof r.crew === "string" && r.crew.toLowerCase() === crewParam.toLowerCase()
    );
  }
  if (roleParam) {
    runs = runs.filter((r) => r.role.toLowerCase() === roleParam.toLowerCase());
  }
  return {
    status: "ok",
    error: null,
    telemetry_file: "/tmp/runs.jsonl",
    total_runs: baseTelemetryRuns.length,
    filtered_runs: runs.length,
    ok_count: 3,
    pass_count: 1,
    fail_count: 0,
    other_count: 0,
    pass_rate_percent: 100.0,
    success_rate_percent: 100.0,
    malformed_lines_count: 0,
    by_role: { boss: 1, dev: 2, qa: 1 },
    by_project: { "nostromo-hq": 4 },
    by_crew: { "Crew 1": 1, "Crew 2": 1 },
    available_projects: ["nostromo-hq"],
    available_roles: ["boss", "dev", "qa"],
    available_statuses: ["ok", "pass"],
    available_crews: ["Crew 1", "Crew 2", "Crew 10"],
    runs,
  };
}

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
    addEventListener: () => {},
  },
  fetch: async (url) => {
    fetchLog.push(url);
    const qIdx = url.indexOf("?");
    const qs = qIdx >= 0 ? url.slice(qIdx + 1) : "";
    const tel = buildTelemetryPayload(qs);
    if (url.startsWith("/api/telemetry")) {
      return { ok: true, status: 200, json: async () => tel };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        generated_at: "2026-12-10T04:06:00+01:00",
        git_commit: "abc1234",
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
        agents: { status: "ok", agents: agentEntries },
        tickets: {
          status: "ok",
          source: "stub",
          total: 0,
          by_status: {},
          projects: [],
          tickets: [],
        },
        crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
      }),
    };
  },
};

vm.runInNewContext(appJs, sandbox);

(async () => {
  // Wait for initial refreshDashboard microtasks
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const tbody = byId.get("telemetry-table-body");
  const rows = tbody.children;
  const overviewRows = rows.map((tr) => {
    const roleCell = tr.children[2];
    const crewTags = walk(roleCell, (n) => n.classList && n.classList.contains("run-crew-tag"));
    const badges = walk(tr, (n) => n.classList && n.classList.contains("badge"));
    const imgs = walk(tr, (n) => n.tagName === "IMG");
    const toggleBtn =
      walk(tr, (n) => n.classList && n.classList.contains("btn-text-toggle"))[0] || null;
    return {
      colCount: tr.children.length,
      roleCellClass: roleCell ? roleCell.className : "",
      badgeCount: badges.length,
      imgCount: imgs.length,
      crewTexts: crewTags.map((n) => n.textContent),
      crewDataAttrs: crewTags.map((n) => n.getAttribute("data-crew-label")),
      hasToggle: Boolean(toggleBtn),
      expanded: toggleBtn ? toggleBtn.getAttribute("aria-expanded") : null,
    };
  });

  // Test parallel-crew identical-timestamp note expand isolation: expand row 0 (Crew 1) only
  const getToggle = (tr) =>
    walk(tr, (n) => n.classList && n.classList.contains("btn-text-toggle"))[0];
  getToggle(rows[0]).click();
  const row0ExpandedAfter = getToggle(rows[0]).getAttribute("aria-expanded");
  const row1ExpandedAfter = getToggle(rows[1]).getAttribute("aria-expanded");

  // Agent tabs checks across all 5 roles
  const agentResults = {};
  for (const role of roles) {
    const containerId = role === "boss" ? "boss-agent-core" : `panel-tab-${role}`;
    const root = byId.get(containerId);
    const latestHeader = walk(
      root,
      (n) => n.classList && n.classList.contains("agent-latest-header")
    )[0];
    const latestMeta = walk(
      latestHeader,
      (n) => n.classList && n.classList.contains("panel-meta")
    )[0];
    const table = walk(root, (n) => n.tagName === "TABLE")[0];
    const agentTbody = walk(table, (n) => n.tagName === "TBODY")[0];
    const agentRows = agentTbody.children.map((tr) => {
      const tsCell = tr.children[0];
      const projCell = tr.children[1];
      const statusCell = tr.children[2];
      const latestTags = walk(tsCell, (n) => n.classList && n.classList.contains("run-latest-tag"));
      const crewTags = walk(projCell, (n) => n.classList && n.classList.contains("run-crew-tag"));
      const statusBadges = walk(statusCell, (n) => n.classList && n.classList.contains("badge"));
      const imgs = walk(tr, (n) => n.tagName === "IMG");
      return {
        colCount: tr.children.length,
        latestTags: latestTags.map((n) => n.textContent),
        crewTags: crewTags.map((n) => n.textContent),
        crewAttrs: crewTags.map((n) => n.getAttribute("data-crew-label")),
        statusBadgeCount: statusBadges.length,
        imgCount: imgs.length,
      };
    });
    agentResults[role] = {
      latestMetaText: latestMeta ? latestMeta.textContent : "",
      rows: agentRows,
    };
  }

  let filterCrewOptions = null;
  let emptyStateAfterZeroMatch = null;
  let resetCrewValue = null;
  let rowsAfterReset = null;

  if (mode === "full") {
    const filterCrew = byId.get("filter-crew");
    const filterRole = byId.get("filter-role");
    const resetBtn = byId.get("filter-reset-btn");
    filterCrewOptions = filterCrew.children.map((o) => ({ value: o.value, text: o.textContent }));

    // Filter by Crew 2 + role=boss -> 0 matches
    filterCrew.value = "Crew 2";
    filterRole.value = "boss";
    filterCrew.dispatchEvent("change");
    await new Promise((r) => setImmediate(r));
    await new Promise((r) => setImmediate(r));

    const emptyCell = tbody.children[0] && tbody.children[0].children[0];
    emptyStateAfterZeroMatch = {
      text: emptyCell ? emptyCell.textContent : "",
      colSpan: emptyCell ? emptyCell.colSpan : 0,
    };

    // Click Reset -> restores all runs & clears filter-crew
    resetBtn.click();
    await new Promise((r) => setImmediate(r));
    await new Promise((r) => setImmediate(r));
    resetCrewValue = filterCrew.value;
    rowsAfterReset = tbody.children.length;
  } else {
    // Legacy DOM without #filter-crew: clicking reset and changing role must never throw
    const filterRole = byId.get("filter-role");
    const resetBtn = byId.get("filter-reset-btn");
    filterRole.value = "dev";
    filterRole.dispatchEvent("change");
    await new Promise((r) => setImmediate(r));
    resetBtn.click();
    await new Promise((r) => setImmediate(r));
    rowsAfterReset = tbody.children.length;
  }

  process.stdout.write(JSON.stringify({
    fetchLog,
    overviewRows,
    row0ExpandedAfter,
    row1ExpandedAfter,
    agentResults,
    filterCrewOptions,
    emptyStateAfterZeroMatch,
    resetCrewValue,
    rowsAfterReset,
  }));
})();
"""


def _run_node_harness(tmp_path: Path, mode: str) -> dict[str, Any]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available for DOM harness test")
    harness_path = tmp_path / f"crew_harness_{mode}.js"
    harness_path.write_text(_NODE_CREW_HARNESS, encoding="utf-8")
    app_js = materialized_app_js_path()
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js), mode],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, f"Node harness failed ({mode}):\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout)


def test_frontend_crew_labels_filter_xss_isolation_and_all_five_agent_tabs(tmp_path: Path) -> None:
    """AC-2, AC-3, AC-5: Full real app.js DOM verification for Overview & all 5 Agent tabs."""
    result = _run_node_harness(tmp_path, "full")

    # 1. Overview Agent Telemetry table rows
    ov = result["overviewRows"]
    assert len(ov) == 4
    assert ov[0]["colCount"] == 5
    assert ov[0]["roleCellClass"] == "cell-role"
    assert ov[0]["badgeCount"] == 2
    assert ov[0]["crewTexts"] == ["Crew 1"]
    assert ov[0]["crewDataAttrs"] == ["true"]

    assert ov[1]["crewTexts"] == ["Crew 2"]
    assert ov[1]["badgeCount"] == 2

    # Legacy row with crew=None renders zero crew tag nodes
    assert ov[2]["crewTexts"] == []
    assert ov[2]["crewDataAttrs"] == []

    # XSS crew string renders strictly as inert text, zero <img>
    assert ov[3]["crewTexts"] == ["<img src=x onerror=alert(1)>"]
    assert ov[3]["imgCount"] == 0

    # Parallel-crew identical-timestamp note keys expand independently
    assert result["row0ExpandedAfter"] == "true"
    assert result["row1ExpandedAfter"] == "false"

    # 2. #filter-crew options, zero-match empty state, and Reset
    assert result["filterCrewOptions"] == [
        {"value": "", "text": "All crews"},
        {"value": "Crew 1", "text": "Crew 1"},
        {"value": "Crew 2", "text": "Crew 2"},
        {"value": "Crew 10", "text": "Crew 10"},
    ]
    assert any("/api/telemetry?" in url and "crew=Crew+2" in url for url in result["fetchLog"])
    assert result["emptyStateAfterZeroMatch"] == {
        "text": "No telemetry runs match the selected filters.",
        "colSpan": 5,
    }
    assert result["resetCrewValue"] == ""
    assert result["rowsAfterReset"] == 4

    # 3. All 5 Agent tabs (Boss, UI-Designer, Dev, QA, UI-Grader)
    agents = result["agentResults"]
    assert set(agents.keys()) == {"boss", "ui-designer", "dev", "qa", "ui-grader"}

    # Latest Activity header includes crew cleanly when present, omits cleanly when absent
    assert " · nostromo-hq · Crew 1 · OK" in agents["boss"]["latestMetaText"]
    assert " · nostromo-hq · Crew 2 · OK" in agents["ui-designer"]["latestMetaText"]
    assert " · nostromo-hq · Crew 1 · OK" in agents["dev"]["latestMetaText"]
    assert " · nostromo-hq · Crew 2 · OK" in agents["qa"]["latestMetaText"]
    assert " · nostromo-hq · PASS" in agents["ui-grader"]["latestMetaText"]
    assert "· ·" not in agents["ui-grader"]["latestMetaText"]
    assert "null" not in agents["ui-grader"]["latestMetaText"].lower()

    for role, expected_first_crew in (
        ("boss", ["Crew 1"]),
        ("ui-designer", ["Crew 2"]),
        ("dev", ["Crew 1"]),
        ("qa", ["Crew 2"]),
        ("ui-grader", []),
    ):
        rows = agents[role]["rows"]
        assert len(rows) == 2
        assert rows[0]["colCount"] == 4
        assert rows[0]["latestTags"] == ["Latest"]
        assert rows[0]["crewTags"] == expected_first_crew
        assert rows[0]["statusBadgeCount"] == 1
        assert rows[0]["imgCount"] == 0
        assert rows[1]["latestTags"] == []
        assert rows[1]["imgCount"] == 0

    # Boss row 2 tests XSS payload in Agent Run History
    assert agents["boss"]["rows"][1]["crewTags"] == ["<img src=x onerror=alert(1)>"]
    assert agents["boss"]["rows"][1]["imgCount"] == 0
    # Dev row 2 is legacy without crew -> zero crew tags
    assert agents["dev"]["rows"][1]["crewTags"] == []


def test_frontend_legacy_dom_without_filter_crew_never_throws(tmp_path: Path) -> None:
    """AC-2.2 & GÖDEL Probe 7: Minimal mock DOMs omitting #filter-crew work cleanly."""
    result = _run_node_harness(tmp_path, "legacy-no-crew-filter")
    assert result["filterCrewOptions"] is None
    assert result["rowsAfterReset"] == 4
    assert result["overviewRows"][0]["crewTexts"] == ["Crew 1"]
