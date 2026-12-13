"""Deterministic tests for TKT-0030: Replace Vanity Telemetry KPIs with Actionable Boss KPIs."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.telemetry import collect_telemetry
from nostromo_hq.config import DashboardSettings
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


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.722 * b


def _contrast_ratio(hex1: str, hex2: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(hex1))
    l2 = _relative_luminance(_hex_to_rgb(hex2))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


# ---------------------------------------------------------------------------
# AC-1: Backend Additive Telemetry Breakdown & Backward Compatibility
# ---------------------------------------------------------------------------


def test_telemetry_additive_defaults_for_missing_and_empty_file(tmp_path: Path) -> None:
    missing = collect_telemetry(DashboardSettings(telemetry_file=tmp_path / "missing.jsonl"))
    empty = collect_telemetry(_make_settings(tmp_path, []))

    for payload in (missing, empty):
        assert payload.status == "ok"
        assert payload.total_runs == 0
        assert payload.filtered_runs == 0
        assert payload.ok_count == 0
        assert payload.pass_count == 0
        assert payload.fail_count == 0
        assert payload.other_count == 0
        assert payload.pass_rate_percent is None
        assert payload.success_rate_percent is None
        assert payload.runs_24h == 0
        assert payload.avg_cycles is None
        assert payload.qa_pass_count == 0
        assert payload.qa_fail_count == 0
        assert payload.qa_pass_rate_percent is None
        assert payload.ui_pass_count == 0
        assert payload.ui_fail_count == 0
        assert payload.ui_pass_rate_percent is None
        assert payload.gate_pass_count == 0
        assert payload.gate_fail_count == 0
        assert payload.gate_pass_rate_percent is None
        assert payload.fails_24h == 0
        assert payload.clean_streak == 0
        assert payload.last_fail_ts is None
        assert payload.last_fail_role is None


def test_telemetry_24h_window_boundaries_and_timezones(tmp_path: Path) -> None:
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    records = [
        # Included: 23h59m ago in UTC (Z)
        {
            "ts": "2026-12-09T12:01:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "fail",
            "notes": "23h59m ago Z",
        },
        # Included: 2h ago with +01:00 offset (10:00 UTC)
        {
            "ts": "2026-12-10T11:00:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "TKT-0030 fix",
        },
        # Included: +4m clock skew tolerance
        {
            "ts": "2026-12-10T12:04:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": "Minor skew",
        },
        # Excluded: 24h01m ago
        {
            "ts": "2026-12-09T11:59:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "fail",
            "notes": "24h01m ago excluded",
        },
        # Excluded: +10m far future
        {
            "ts": "2026-12-10T12:10:00Z",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "error",
            "notes": "Far future excluded",
        },
        # Excluded from 24h: empty & malformed timestamps
        {
            "ts": "",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "No timestamp",
        },
        {
            "ts": "not-a-timestamp",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "error",
            "notes": "Bad timestamp",
        },
    ]

    result = collect_telemetry(_make_settings(tmp_path, records), now=now)
    assert result.total_runs == 7
    assert result.runs_24h == 3
    assert result.fails_24h == 1


def test_telemetry_avg_cycles_and_gate_pass_rates(tmp_path: Path) -> None:
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    records = [
        # Dev runs: TKT-0030 x2 (case-insensitive), TKT-0031 x1, one without ticket key
        {
            "ts": "2026-12-10T09:00:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "TKT-0030 cycle 1",
        },
        {
            "ts": "2026-12-10T09:30:00Z",
            "project": "nostromo-hq",
            "role": "DEV",
            "status": "ok",
            "notes": "tkt-0030 cycle 2 (ref tkt-0030)",
        },
        {
            "ts": "2026-12-10T10:00:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "fail",
            "notes": "(TKT-0031) build fail",
        },
        {
            "ts": "2026-12-10T10:05:00Z",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "Ad-hoc cleanup without ticket",
        },
        # Non-dev run with TKT key must NOT affect avg_cycles;
        # non-gate pass/fail must NOT affect gate pass rates.
        {
            "ts": "2026-12-10T10:10:00Z",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "fail",
            "notes": "TKT-0032 boss failure",
        },
        {
            "ts": "2026-12-10T10:12:00Z",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "pass",
            "notes": "TKT-0032 boss pass",
        },
        # QA runs: 2 pass, 1 fail, 1 ok (excluded), 1 skipped (excluded)
        {
            "ts": "2026-12-10T10:15:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": "TKT-0030 QA pass 1",
        },
        {
            "ts": "2026-12-10T10:20:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "PASS",
            "notes": "TKT-0031 QA pass 2",
        },
        {
            "ts": "2026-12-10T10:25:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "error",
            "notes": "TKT-0031 QA error",
        },
        {
            "ts": "2026-12-10T10:26:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "ok",
            "notes": "QA heartbeat excluded",
        },
        {
            "ts": "2026-12-10T10:27:00Z",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "skipped",
            "notes": "QA skipped excluded",
        },
        # UI-Grader runs: 3 pass, 1 fail, 1 ok (excluded)
        {
            "ts": "2026-12-10T10:30:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "notes": "UI pass 1",
        },
        {
            "ts": "2026-12-10T10:35:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "notes": "UI pass 2",
        },
        {
            "ts": "2026-12-10T10:40:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "notes": "UI pass 3",
        },
        {
            "ts": "2026-12-10T10:45:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "fail",
            "notes": "UI fail 1",
        },
        {
            "ts": "2026-12-10T10:50:00Z",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "ok",
            "notes": "UI ok excluded",
        },
    ]

    result = collect_telemetry(_make_settings(tmp_path, records), now=now)
    # Dev cycles: TKT-0030 (2) + TKT-0031 (1) => 3 / 2 = 1.5
    assert result.avg_cycles == 1.5
    # QA: 2 pass, 1 fail => 66.7%
    assert result.qa_pass_count == 2
    assert result.qa_fail_count == 1
    assert result.qa_pass_rate_percent == 66.7
    # UI-Grader: 3 pass, 1 fail => 75.0%
    assert result.ui_pass_count == 3
    assert result.ui_fail_count == 1
    assert result.ui_pass_rate_percent == 75.0
    # Combined gates: 5 pass, 2 fail => 71.4%
    assert result.gate_pass_count == 5
    assert result.gate_fail_count == 2
    assert result.gate_pass_rate_percent == 71.4
    # Legacy counters stay intact (includes boss pass/fail and dev fail)
    assert result.pass_count == 6
    assert result.fail_count == 4
    assert result.pass_rate_percent == 60.0


def test_telemetry_clean_streak_and_last_fail_states(tmp_path: Path) -> None:
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    # 1. Zero failures ever
    all_clean = collect_telemetry(
        _make_settings(
            tmp_path,
            [
                {
                    "ts": "2026-12-10T10:00:00Z",
                    "project": "nostromo-hq",
                    "role": "dev",
                    "status": "ok",
                    "notes": "ok 1",
                },
                {
                    "ts": "2026-12-10T11:00:00Z",
                    "project": "nostromo-hq",
                    "role": "qa",
                    "status": "pass",
                    "notes": "pass 2",
                },
            ],
        ),
        now=now,
    )
    assert all_clean.clean_streak == 2
    assert all_clean.fails_24h == 0
    assert all_clean.last_fail_ts is None
    assert all_clean.last_fail_role is None

    # 2. Historical fail (>24h ago) with 3 subsequent clean runs
    historical_fail = collect_telemetry(
        _make_settings(
            tmp_path,
            [
                {
                    "ts": "2026-12-08T08:00:00Z",
                    "project": "nostromo-hq",
                    "role": "qa",
                    "status": "fail",
                    "notes": "Older fail",
                },
                {
                    "ts": "2026-12-08T10:00:00Z",
                    "project": "nostromo-hq",
                    "role": "ui-grader",
                    "status": "fail",
                    "notes": "Newest fail (>24h)",
                },
                {
                    "ts": "2026-12-10T09:00:00Z",
                    "project": "nostromo-hq",
                    "role": "dev",
                    "status": "ok",
                    "notes": "clean 1",
                },
                {
                    "ts": "2026-12-10T10:00:00Z",
                    "project": "nostromo-hq",
                    "role": "qa",
                    "status": "pass",
                    "notes": "clean 2",
                },
                {
                    "ts": "2026-12-10T11:00:00Z",
                    "project": "nostromo-hq",
                    "role": "ui-grader",
                    "status": "pass",
                    "notes": "clean 3",
                },
            ],
        ),
        now=now,
    )
    assert historical_fail.fails_24h == 0
    assert historical_fail.clean_streak == 3
    assert historical_fail.last_fail_ts == "2026-12-08T10:00:00Z"
    assert historical_fail.last_fail_role == "ui-grader"

    # 3. Head run is a failure => clean_streak == 0
    head_fail = collect_telemetry(
        _make_settings(
            tmp_path,
            [
                {
                    "ts": "2026-12-10T10:00:00Z",
                    "project": "nostromo-hq",
                    "role": "qa",
                    "status": "pass",
                    "notes": "prev pass",
                },
                {
                    "ts": "2026-12-10T11:55:00Z",
                    "project": "nostromo-hq",
                    "role": "qa",
                    "status": "error",
                    "notes": "head error",
                },
            ],
        ),
        now=now,
    )
    assert head_fail.fails_24h == 1
    assert head_fail.clean_streak == 0
    assert head_fail.last_fail_ts == "2026-12-10T11:55:00Z"
    assert head_fail.last_fail_role == "qa"


def test_telemetry_truncation_and_filter_invariance_via_api(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    records: list[dict[str, Any]] = []
    # 40 old runs (>24h ago) + 25 recent runs (within 24h) = 65 runs (> default limit 50)
    for i in range(40):
        ts = (now - timedelta(hours=30, minutes=40 - i)).isoformat().replace("+00:00", "Z")
        role = ["dev", "qa", "ui-grader", "boss"][i % 4]
        status = "pass" if role in {"qa", "ui-grader"} else "ok"
        if i == 10:
            status = "fail"
        records.append(
            {
                "ts": ts,
                "project": "nostromo-hq",
                "role": role,
                "status": status,
                "notes": f"TKT-{1000 + (i // 4)} old step {i}",
            }
        )
    for i in range(25):
        ts = (now - timedelta(minutes=25 - i)).isoformat().replace("+00:00", "Z")
        role = ["dev", "qa", "ui-grader"][i % 3]
        status = "pass" if role in {"qa", "ui-grader"} else "ok"
        if i == 20:
            role = "ui-grader"
            status = "fail"
        records.append(
            {
                "ts": ts,
                "project": "nostromo-hq",
                "role": role,
                "status": status,
                "notes": f"TKT-{2000 + (i // 3)} recent step {i}",
            }
        )

    settings = _make_settings(tmp_path, records)
    app = create_app(settings)
    client = TestClient(app)

    full = client.get("/api/telemetry?limit=500").json()
    filtered = client.get("/api/telemetry?limit=5&role=dev&status=ok").json()

    assert full["total_runs"] == 65
    assert filtered["total_runs"] == 65
    assert len(filtered["runs"]) == 5
    assert filtered["filtered_runs"] < 65

    # All additive KPI fields must be invariant to limit=5 and role/status filters
    for field in (
        "runs_24h",
        "avg_cycles",
        "qa_pass_count",
        "qa_fail_count",
        "qa_pass_rate_percent",
        "ui_pass_count",
        "ui_fail_count",
        "ui_pass_rate_percent",
        "gate_pass_count",
        "gate_fail_count",
        "gate_pass_rate_percent",
        "fails_24h",
        "clean_streak",
        "last_fail_ts",
        "last_fail_role",
    ):
        assert filtered[field] == full[field], (
            f"Mismatch on {field}: {filtered[field]} != {full[field]}"
        )

    assert full["runs_24h"] == 25
    assert full["fails_24h"] == 1
    assert full["clean_streak"] == 4
    assert full["last_fail_role"] == "ui-grader"


# ---------------------------------------------------------------------------
# AC-6 & DES-1..DES-8: HTML Structure, CSS Scoping, WCAG AA Contrast, Content-Hash
# ---------------------------------------------------------------------------


class _TelemetryKpiAuditParser(HTMLParser):
    """Audit #telemetry-kpis markup, labels, badges, native titles, and content-hashed assets."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []
        self._in_kpis = False
        self._kpi_depth = 0
        self.card_ids: list[str] = []
        self.kpi_badges: list[str] = []
        self._capture_label = False
        self._label_buf: list[str] = []
        self.kpi_labels: list[str] = []
        self.kpi_label_attrs: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map:
            self.title_attrs.append((tag, str(attr_map["title"])))

        if attr_map.get("id") == "telemetry-kpis":
            self._in_kpis = True
            self._kpi_depth = 1
            return

        if self._in_kpis:
            self._kpi_depth += 1
            classes = (attr_map.get("class") or "").split()
            if "kpi-card" in classes and attr_map.get("id"):
                self.card_ids.append(str(attr_map["id"]))
            if "badge" in classes:
                self.kpi_badges.append(attr_map.get("class") or "")
            if "kpi-label" in classes:
                self._capture_label = True
                self._label_buf = []
                self.kpi_label_attrs.append(attr_map)

    def handle_data(self, data: str) -> None:
        if self._capture_label:
            self._label_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture_label and tag == "span":
            self.kpi_labels.append("".join(self._label_buf).strip())
            self._capture_label = False
            self._label_buf = []
        if self._in_kpis:
            self._kpi_depth -= 1
            if self._kpi_depth <= 0:
                self._in_kpis = False


def test_static_html_css_wcag_and_v18_parity(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    index_resp = client.get("/")
    parser = _TelemetryKpiAuditParser()
    parser.feed(index_resp.text)

    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_resp = client.get(parser.stylesheets[0])
    js_resp = client.get(parser.scripts[0])
    css_plain = client.get("/static/styles.css")
    js_plain = client.get("/static/app.js")

    for resp in (index_resp, css_resp, css_plain, js_resp, js_plain):
        assert resp.status_code == 200
        assert "no-cache" in resp.headers.get("cache-control", "")

    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_plain.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_plain.content).hexdigest()[:8]}"
    )
    assert css_resp.content == css_plain.content
    assert js_resp.content == js_plain.content

    assert parser.title_attrs == []
    assert parser.card_ids == [
        "kpi-card-shipped",
        "kpi-card-velocity",
        "kpi-card-gates",
        "kpi-card-friction",
    ]
    assert parser.kpi_labels == [
        "Tickets Shipped",
        "24h Velocity",
        "Gate Pass Rate",
        "Pipeline Friction",
    ]
    assert parser.kpi_badges == []
    assert len(parser.kpi_label_attrs) == 4
    for attrs in parser.kpi_label_attrs:
        assert attrs.get("tabindex") == "0"
        assert attrs.get("data-tooltip")
        assert "title" not in attrs

    # Zero vanity KPI IDs remaining in index.html
    for old_id in ("kpi-total-runs", "kpi-ok-pass", "kpi-fail-runs", "kpi-pass-rate"):
        assert old_id not in index_resp.text

    # Zero innerHTML in app.js
    js_text = js_resp.text
    assert "innerHTML" not in js_text

    # CSS brace balance, scoping, responsive rules & WCAG AA contrast >= 4.5:1
    css_text = css_resp.text
    assert css_text.count("{") == css_text.count("}")
    assert "#telemetry-kpis {" in css_text
    assert "#telemetry-kpis .kpi-card.is-friction-clean .kpi-value" in css_text
    assert "#telemetry-kpis .kpi-card.is-friction-warn .kpi-value" in css_text
    assert "#telemetry-kpis .kpi-card.is-friction-danger .kpi-value" in css_text
    assert "@media (max-width: 340px)" in css_text

    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css_text))
    bg_card = tokens["--bg-card"]
    for token in (
        "--text-primary",
        "--text-secondary",
        "--text-muted",
        "--ok-text",
        "--warn-text",
        "--danger-text",
    ):
        ratio = _contrast_ratio(tokens[token], bg_card)
        assert ratio >= 4.5, (
            f"{token} ({tokens[token]}) on {bg_card} has contrast {ratio:.2f} < 4.5"
        )


# ---------------------------------------------------------------------------
# AC-2..AC-5 & AC-7: Frontend Runtime Behavior via Node DOM Harness
# ---------------------------------------------------------------------------

_NODE_KPI_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const code = fs.readFileSync(appJsPath, "utf8");

function createClassList() {
  const set = new Set();
  return {
    add(...cls) { cls.forEach((c) => c && set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) { set.add(c); return true; }
      set.delete(c); return false;
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set); },
  };
}

function makeTextNode(text) {
  return { nodeType: 3, textContent: String(text ?? "") };
}

function makeNode(tag, id = "") {
  const attrs = Object.create(null);
  const listeners = Object.create(null);
  let ownText = "";
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    className: "",
    classList: createClassList(),
    children: [],
    childNodes: [],
    value: "",
    disabled: false,
    hidden: false,
    checked: false,
    style: {},
    dataset: {},
    parentNode: null,
    get textContent() {
      if (this.childNodes.length === 0) return ownText;
      return this.childNodes.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      ownText = String(v ?? "");
      this.children = [];
      this.childNodes = [];
    },
    get firstChild() {
      return this.childNodes[0] || null;
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const moved = child.childNodes.slice();
        child.childNodes = [];
        child.children = [];
        for (const item of moved) this.appendChild(item);
        return child;
      }
      child.parentNode = this;
      this.childNodes.push(child);
      if (child.nodeType === 1) this.children.push(child);
      return child;
    },
    removeChild(child) {
      this.childNodes = this.childNodes.filter((c) => c !== child);
      this.children = this.children.filter((c) => c !== child);
      if (child) child.parentNode = null;
      return child;
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    removeAttribute(k) { delete attrs[k]; },
    addEventListener(type, fn) {
      if (!listeners[type]) listeners[type] = [];
      listeners[type].push(fn);
    },
    dispatchEvent(evt) {
      const list = listeners[evt.type] || [];
      for (const fn of list) fn(evt);
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect() {
      return { top: 0, left: 0, width: 100, height: 20, right: 100, bottom: 20 };
    },
  };
  return node;
}

const byId = Object.create(null);
function reg(id, tag = "div") {
  const n = makeNode(tag, id);
  byId[id] = n;
  return n;
}

const ids = [
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core",
  "tab-status-overview", "tab-status-boss", "tab-status-ui-designer",
  "tab-status-dev", "tab-status-qa", "tab-status-ui-grader",
  "overview-active-crews", "overview-active-crews-badge", "overview-active-crews-notice",
  "overview-active-crews-grid",
  "boss-active-crews", "boss-tickets-panel", "boss-tickets-summary",
  "boss-tickets-status-badge", "boss-tickets-notice", "boss-tickets-status-bar",
  "boss-ticket-list", "boss-ticket-list-disclosure", "boss-mobile-detail-bar",
  "boss-mobile-back-btn", "boss-mobile-detail-ticket-key", "boss-dialogue-empty",
  "boss-dialogue-detail", "boss-ticket-key", "boss-ticket-project", "boss-ticket-type",
  "boss-ticket-status", "boss-ticket-title", "boss-ticket-branch-row",
  "boss-start-crew-btn", "boss-reopen-ticket-btn", "boss-crew-skip-ui",
  "boss-crew-meta", "boss-crew-status-badge", "boss-crew-stepper", "boss-crew-stepper-list",
  "boss-crew-friction", "boss-crew-friction-label", "boss-crew-friction-text",
  "boss-crew-friction-actions", "boss-crew-notice", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-ticket-description", "boss-ticket-description-actions",
  "boss-dialogue-mode-chat", "boss-dialogue-mode-all", "boss-dialogue-heading",
  "boss-dialogue-count", "boss-dialogue-disclosure-bar", "boss-dialogue-thread",
  "boss-dialogue-error", "boss-dialogue-form", "boss-dialogue-role",
  "boss-ask-reasoning-btn", "boss-dialogue-mode-write", "boss-dialogue-mode-preview",
  "boss-dialogue-input", "boss-dialogue-preview", "boss-dialogue-submit-btn",
  "boss-agent-details", "boss-agent-details-meta",
  "metrics-source", "metrics-status-badge", "metrics-notice", "metrics-body",
  "workspaces-summary", "workspaces-status-badge", "workspaces-notice", "workspaces-body",
  "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "kpi-card-shipped", "kpi-shipped-value", "kpi-shipped-sub",
  "kpi-card-velocity", "kpi-velocity-value", "kpi-velocity-sub",
  "kpi-card-gates", "kpi-gates-value", "kpi-gates-sub",
  "kpi-card-friction", "kpi-friction-value", "kpi-friction-sub",
  "filter-project", "filter-role", "filter-crew", "filter-status", "filter-reset-btn",
  "telemetry-table-body", "telemetry-disclosure-bar",
  "workloads-user", "workloads-status-badge", "workloads-notice",
  "count-pytest", "count-chromium", "count-podman", "workloads-list",
  "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];
ids.forEach((id) => reg(id));
byId["refresh-interval"].value = "0"; // disable auto-refresh interval timers

const workloadsPanel = makeNode("section");
const docListeners = Object.create(null);

const documentStub = {
  body: makeNode("body"),
  getElementById(id) { return byId[id] || null; },
  createElement(tag) { return makeNode(tag); },
  createTextNode(t) { return makeTextNode(t); },
  createDocumentFragment() {
    const frag = makeNode("#fragment");
    frag.nodeType = 11;
    return frag;
  },
  querySelector(sel) {
    if (sel === ".panel-workloads") return workloadsPanel;
    return null;
  },
  querySelectorAll() { return []; },
  addEventListener(type, fn) {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
};

const fetchCalls = [];
let nextDashboardPayload = null;
let nextTelemetryPayload = null;
let nextReopenResponse = null;
let nextTicketsOverviewResponse = null;

function makeBaseDashboard(overrides = {}) {
  return {
    generated_at: "2026-12-10T12:00:00Z",
    git_commit: "abc1234",
    metrics: {
      status: "ok", source: "host-pulse",
      cpu: null, memory: null, disk: null, cgroup: null, uptime_seconds: 120,
    },
    workspaces: {
      status: "ok", workspace_dir: "/tmp", total_projects: 0, dirty_projects: 0, projects: [],
    },
    workloads: {
      status: "ok", user: "agent",
      pytest_count: 0, chromium_count: 0, podman_count: 0, processes: [], containers: [],
    },
    agents: {
      status: "ok",
      agents: [
        {
          role: "dev",
          label: "Dev",
          description: "Implements features",
          artifact_filename: "DEV_HANDOFF.md",
          latest_status: "ok",
          is_running: false,
          active_crews: [],
          total_runs: 10,
          ok_count: 9,
          pass_count: 0,
          fail_count: 1,
          other_count: 0,
          success_rate_percent: 90.0,
          latest_run: null,
          runs: [],
          workload_categories: [],
          active_processes: [],
          active_containers: [],
          artifacts: [],
        },
      ],
    },
    crew: { status: "ok", active_projects: [], max_concurrent_crews: 2, runs: [] },
    tickets: {
      status: "ok",
      source: "http://127.0.0.1:8081",
      total: 36,
      by_status: { open: 6, in_progress: 2, in_review: 1, blocked: 3, done: 24 },
      projects: ["nostromo-hq"],
      tickets: [
        // Included: 23h59m ago (Z)
        {
          id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", type: "feat",
          title: "Done recent Z", status: "done",
          created_at: "2026-12-09T10:00:00Z", updated_at: "2026-12-09T12:01:00Z",
        },
        // Included: 2h ago (+01:00 -> 10:00Z)
        {
          id: 2, ticket_key: "TKT-0002", project: "nostromo-hq", type: "feat",
          title: "Done recent offset", status: "done",
          created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10T11:00:00+01:00",
        },
        // Excluded: 24h01m ago
        {
          id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", type: "feat",
          title: "Done old", status: "done",
          created_at: "2026-12-08T10:00:00Z", updated_at: "2026-12-09T11:59:00Z",
        },
        // Excluded: garbage / empty updated_at
        {
          id: 4, ticket_key: "TKT-0004", project: "nostromo-hq", type: "feat",
          title: "Done bad ts", status: "done",
          created_at: "2026-12-08T10:00:00Z", updated_at: "garbage 123",
        },
        {
          id: 5, ticket_key: "TKT-0005", project: "nostromo-hq", type: "feat",
          title: "Done empty ts", status: "done",
          created_at: "2026-12-08T10:00:00Z", updated_at: "",
        },
        // Excluded: not done
        {
          id: 6, ticket_key: "TKT-0006", project: "nostromo-hq", type: "feat",
          title: "Open recent", status: "open",
          created_at: "2026-12-10T11:00:00Z", updated_at: "2026-12-10T11:30:00Z",
        },
      ],
    },
    telemetry: {
      status: "ok",
      telemetry_file: "/tmp/runs.jsonl",
      total_runs: 238,
      filtered_runs: 238,
      ok_count: 140,
      pass_count: 75,
      fail_count: 23,
      other_count: 0,
      pass_rate_percent: 76.5,
      success_rate_percent: 90.3,
      runs_24h: 42,
      avg_cycles: 1.8,
      qa_pass_count: 33,
      qa_fail_count: 16,
      qa_pass_rate_percent: 67.3,
      ui_pass_count: 42,
      ui_fail_count: 7,
      ui_pass_rate_percent: 85.7,
      gate_pass_count: 75,
      gate_fail_count: 23,
      gate_pass_rate_percent: 76.5,
      fails_24h: 0,
      clean_streak: 12,
      last_fail_ts: "2026-12-08T12:00:00Z",
      last_fail_role: "ui-grader",
      available_projects: ["nostromo-hq"],
      available_roles: ["boss", "dev", "qa", "ui-grader"],
      available_crews: ["Crew 1", "Crew 2"],
      available_statuses: ["ok", "pass", "fail"],
      runs: [
        {
          ts: "2026-12-10T11:55:00Z", project: "nostromo-hq",
          role: "ui-grader", status: "pass", notes: "All clean",
        },
      ],
    },
    ...overrides,
  };
}

function readKpis() {
  return {
    summary: byId["telemetry-summary"].textContent,
    shippedValue: byId["kpi-shipped-value"].textContent,
    shippedSub: byId["kpi-shipped-sub"].textContent,
    velocityValue: byId["kpi-velocity-value"].textContent,
    velocitySub: byId["kpi-velocity-sub"].textContent,
    gatesValue: byId["kpi-gates-value"].textContent,
    gatesSub: byId["kpi-gates-sub"].textContent,
    frictionValue: byId["kpi-friction-value"].textContent,
    frictionSub: byId["kpi-friction-sub"].textContent,
    frictionClasses: byId["kpi-card-friction"].classList.toArray().sort(),
  };
}

const sandbox = {
  console,
  document: documentStub,
  window: {
    location: { hash: "" },
    scrollY: 0,
    innerWidth: 1440,
    innerHeight: 900,
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout() { return 1; },
    clearTimeout() {},
    addEventListener() {},
    scrollTo() {},
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return null; },
  },
  URLSearchParams,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  JSON,
  fetch: async (url, opts = {}) => {
    fetchCalls.push({ url, method: opts.method || "GET" });
    if (url.startsWith("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => nextDashboardPayload };
    }
    if (url.startsWith("/api/telemetry")) {
      return { ok: true, status: 200, json: async () => nextTelemetryPayload };
    }
    if (url.startsWith("/api/tickets/") && (opts.method || "GET") === "PATCH") {
      return { ok: true, status: 200, json: async () => nextReopenResponse };
    }
    if (url === "/api/tickets") {
      return { ok: true, status: 200, json: async () => nextTicketsOverviewResponse };
    }
    if (url.startsWith("/api/tickets/")) {
      return { ok: true, status: 200, json: async () => nextDashboardPayload.tickets.tickets[0] };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await Promise.resolve();
  }
}

(async () => {
  const results = {};

  // Scenario 1: Cold load (initial paint populates Cards 1 & 2 immediately!)
  nextDashboardPayload = makeBaseDashboard();
  vm.runInNewContext(code, sandbox);
  await flush();
  results.coldLoad = readKpis();
  results.coldLoadFetches = fetchCalls.map((c) => c.url);
  results.coldLoadError = byId["global-error-banner"].textContent;

  // Verify per-agent tab .kpi-strip remained intact
  const devPanelText = byId["panel-tab-dev"].textContent;
  results.agentDevPanelHasKpiMetrics =
    devPanelText.includes("Total Runs") && devPanelText.includes("Success Rate");

  // Scenario 2: Filter refresh via refreshTelemetryOnly (zero /api/tickets calls)
  fetchCalls.length = 0;
  nextTelemetryPayload = {
    ...nextDashboardPayload.telemetry,
    filtered_runs: 1,
    runs: [
      {
        ts: "2026-12-10T11:55:00Z", project: "nostromo-hq",
        role: "dev", status: "ok", notes: "filtered",
      },
    ],
  };
  byId["filter-role"].value = "dev";
  byId["filter-role"].dispatchEvent({ type: "change" });
  await flush();
  results.afterFilter = readKpis();
  results.filterFetches = fetchCalls.map((c) => c.url);

  // Scenario 3: Tickets go offline -> stale counts cleared; telemetry sub stays live
  nextDashboardPayload = makeBaseDashboard({
    tickets: {
      status: "unavailable", error: "Tickets down", source: "http://127.0.0.1:8081",
      total: 0, by_status: {}, projects: [], tickets: [],
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.ticketsOffline = readKpis();

  // Scenario 4: Tickets recover -> live counts cleanly restored
  nextDashboardPayload = makeBaseDashboard();
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.ticketsRecovered = readKpis();

  // Scenario 5: Friction Branch A — 0 failures all-time
  nextDashboardPayload = makeBaseDashboard({
    telemetry: {
      ...makeBaseDashboard().telemetry,
      fails_24h: 0,
      clean_streak: 15,
      last_fail_ts: null,
      last_fail_role: null,
      qa_pass_count: 0,
      qa_fail_count: 0,
      qa_pass_rate_percent: null,
      ui_pass_count: 0,
      ui_fail_count: 0,
      ui_pass_rate_percent: null,
      gate_pass_count: 0,
      gate_fail_count: 0,
      gate_pass_rate_percent: null,
      runs_24h: 0,
      avg_cycles: null,
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.zeroFailsAndZeroGates = readKpis();

  // Scenario 6: Friction Branch B — 1 recovered fail (amber)
  nextDashboardPayload = makeBaseDashboard({
    telemetry: {
      ...makeBaseDashboard().telemetry,
      fails_24h: 1,
      clean_streak: 3,
      last_fail_ts: "2026-12-10T11:38:00Z",
      last_fail_role: "qa",
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.frictionWarn1 = readKpis();

  // Scenario 7: Friction Branch B2 — 2 recovered fails (amber)
  nextDashboardPayload = makeBaseDashboard({
    telemetry: {
      ...makeBaseDashboard().telemetry,
      fails_24h: 2,
      clean_streak: 1,
      last_fail_ts: "2026-12-10T10:00:00Z",
      last_fail_role: "ui-grader",
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.frictionWarn2 = readKpis();

  // Scenario 8: Friction Branch C1 — head fail (clean_streak === 0 -> red, just now)
  nextDashboardPayload = makeBaseDashboard({
    telemetry: {
      ...makeBaseDashboard().telemetry,
      fails_24h: 1,
      clean_streak: 0,
      last_fail_ts: "2026-12-10T11:59:30Z",
      last_fail_role: "dev",
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.frictionDangerHead = readKpis();

  // Scenario 9: Friction Branch C2 — >=3 fails (red, unparseable ts -> —)
  nextDashboardPayload = makeBaseDashboard({
    telemetry: {
      ...makeBaseDashboard().telemetry,
      fails_24h: 3,
      clean_streak: 2,
      last_fail_ts: "invalid-ts",
      last_fail_role: "boss",
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.frictionDanger3 = readKpis();

  // Scenario 10: Legacy telemetry payload omitting additive fields computes safe fallback from runs
  nextDashboardPayload = makeBaseDashboard({
    telemetry: {
      status: "ok",
      telemetry_file: "/tmp/runs.jsonl",
      total_runs: 3,
      filtered_runs: 3,
      ok_count: 1,
      pass_count: 1,
      fail_count: 1,
      other_count: 0,
      pass_rate_percent: 50.0,
      success_rate_percent: 66.7,
      available_projects: ["nostromo-hq"],
      available_roles: ["dev", "qa", "ui-grader"],
      available_crews: [],
      available_statuses: ["ok", "pass", "fail"],
      runs: [
        {
          ts: "2026-12-10T11:50:00Z", project: "nostromo-hq",
          role: "qa", status: "pass", notes: "QA ok",
        },
        {
          ts: "2026-12-10T11:40:00Z", project: "nostromo-hq",
          role: "dev", status: "ok", notes: "TKT-0030 cycle",
        },
        {
          ts: "2026-12-10T11:00:00Z", project: "nostromo-hq",
          role: "ui-grader", status: "fail", notes: "UI fail",
        },
      ],
    },
  });
  byId["refresh-btn"].dispatchEvent({ type: "click" });
  await flush();
  results.legacyFallback = readKpis();
  results.finalError = byId["global-error-banner"].textContent;

  console.log(JSON.stringify(results));
})();
"""


def test_frontend_boss_kpis_runtime_behavior(tmp_path: Path) -> None:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "kpi_harness.js"
    harness.write_text(_NODE_KPI_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())

    # 1. Cold load populates all 4 cards immediately on first render
    cold = res["coldLoad"]
    assert cold["summary"] == "Showing 1 of 238 matching (238 total)"
    assert cold["shippedValue"] == "24 Done"
    assert cold["shippedSub"] == "6 open · 3 active · 3 blocked"
    assert cold["velocityValue"] == "2 shipped"
    assert cold["velocitySub"] == "42 agent steps · 1.8 avg cycles"
    assert cold["gatesValue"] == "76.5%"
    assert cold["gatesSub"] == "QA 67% (33/49) · UI 86% (42/49)"
    assert cold["frictionValue"] == "Clean · 12 streak"
    assert cold["frictionSub"] == "Last fail: 2d ago (UI Grader)"
    assert "ui-grader" not in cold["frictionSub"]
    assert cold["frictionClasses"] == ["is-friction-clean"]
    assert res["coldLoadError"] == ""
    assert res["finalError"] == ""
    assert res["agentDevPanelHasKpiMetrics"] is True

    # 2. Filter refresh fires only /api/telemetry, zero /api/tickets, and retains Cards 1-2
    assert res["filterFetches"] == ["/api/telemetry?role=dev"]
    after_filter = res["afterFilter"]
    assert after_filter["shippedValue"] == "24 Done"
    assert after_filter["shippedSub"] == "6 open · 3 active · 3 blocked"
    assert after_filter["velocityValue"] == "2 shipped"
    assert after_filter["summary"] == "Showing 1 of 1 matching (238 total)"

    # 3. Tickets offline drops stale counts immediately; telemetry sub-label stays live
    offline = res["ticketsOffline"]
    assert offline["shippedValue"] == "—"
    assert offline["shippedSub"] == "Tickets unavailable"
    assert offline["velocityValue"] == "—"
    assert offline["velocitySub"] == "42 agent steps · 1.8 avg cycles"

    # 4. Tickets recovery restores live counts cleanly
    recovered = res["ticketsRecovered"]
    assert recovered["shippedValue"] == "24 Done"
    assert recovered["shippedSub"] == "6 open · 3 active · 3 blocked"
    assert recovered["velocityValue"] == "2 shipped"

    # 5. Zero failures & zero graded runs & null avg_cycles
    zero = res["zeroFailsAndZeroGates"]
    assert zero["velocitySub"] == "0 agent steps · — avg cycles"
    assert zero["gatesValue"] == "—"
    assert zero["gatesSub"] == "QA — (0/0) · UI — (0/0)"
    assert zero["frictionValue"] == "Clean · 15 streak"
    assert zero["frictionSub"] == "No failures recorded"
    assert zero["frictionClasses"] == ["is-friction-clean"]

    # 6. 1 recovered fail (amber)
    warn1 = res["frictionWarn1"]
    assert warn1["frictionValue"] == "1 fail (24h)"
    assert warn1["frictionSub"] == "Last fail: 22m ago (QA)"
    assert warn1["frictionClasses"] == ["is-friction-warn"]

    # 7. 2 recovered fails (amber)
    warn2 = res["frictionWarn2"]
    assert warn2["frictionValue"] == "2 fails (24h)"
    assert warn2["frictionSub"] == "Last fail: 2h ago (UI Grader)"
    assert warn2["frictionClasses"] == ["is-friction-warn"]

    # 8. Head fail (red, clean_streak === 0, just now)
    danger_head = res["frictionDangerHead"]
    assert danger_head["frictionValue"] == "1 fail (24h)"
    assert danger_head["frictionSub"] == "Last fail: just now (Dev)"
    assert danger_head["frictionClasses"] == ["is-friction-danger"]

    # 9. >=3 fails even with clean_streak > 0 (red, unparseable ts -> —)
    danger3 = res["frictionDanger3"]
    assert danger3["frictionValue"] == "3 fails (24h)"
    assert danger3["frictionSub"] == "Last fail: — (Boss)"
    assert danger3["frictionClasses"] == ["is-friction-danger"]

    # 10. Legacy payload omitting additive fields degrades safely without undefined/NaN
    legacy = res["legacyFallback"]
    assert legacy["velocitySub"] == "3 agent steps · 1.0 avg cycles"
    assert legacy["gatesValue"] == "50.0%"
    assert legacy["gatesSub"] == "QA 100% (1/1) · UI 0% (0/1)"
    assert legacy["frictionValue"] == "1 fail (24h)"
    assert legacy["frictionSub"] == "Last fail: 1h ago (UI Grader)"
    assert legacy["frictionClasses"] == ["is-friction-warn"]
