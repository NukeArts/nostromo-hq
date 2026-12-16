"""Quota history storage, sampling, and gap rendering for TKT-0326."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.quota_history import (
    QUOTA_COLUMNS,
    QUOTA_RETENTION_SECONDS,
    live_quota_readings,
)
from nostromo_hq.collectors.usage_quotas_codex import parse_codex_rate_limits
from nostromo_hq.models.usage_quotas import QuotaSnapshot
from tests._test_helpers import make_settings
from tests.test_metrics_llm_correlation import STATIC_DIR, _sample


def test_quota_schema_retention_throttle_and_force(tmp_path: Path) -> None:
    db_path = tmp_path / "metrics_history.db"
    store = MetricsHistoryStore(db_path)
    now = 3_000_000.0
    boundary = now - QUOTA_RETENTION_SECONDS
    assert store.record_quota_snapshot({"gemini_5h": 50}, now_ts=boundary - 1, force=True)
    assert store.record_quota_snapshot({"gemini_5h": 0}, now_ts=boundary, force=True)
    assert store.record(_sample(1, 25), now_ts=now, force=True)
    assert list(store.query_quota_buckets(0, now, 1)) == [boundary]
    assert store.record_quota_snapshot(
        {"gemini_5h": 103, "codex_5h": -4, "claude_weekly": float("nan")}, now_ts=now
    )
    reopened = MetricsHistoryStore(db_path)
    assert not reopened.record_quota_snapshot({"gemini_5h": 20}, now_ts=now + 239)
    assert reopened.record_quota_snapshot({"gemini_5h": 20}, now_ts=now + 240)
    assert store.record_quota_snapshot({"claude_weekly": 22.5}, now_ts=now + 241, force=True)
    assert not store.record_quota_snapshot({"gemini_5h": None}, now_ts=now + 600)

    with closing(sqlite3.connect(db_path)) as conn:
        assert tuple(col[1] for col in conn.execute("PRAGMA table_info(quota_samples)")) == (
            "ts",
            *QUOTA_COLUMNS,
        )
        assert conn.execute("SELECT MIN(ts) FROM quota_samples").fetchone() == (now,)
    buckets = store.query_quota_buckets(now, now + 241, 1)
    assert buckets[now]["gemini_5h"] == 100
    assert buckets[now]["codex_5h"] == 0
    assert buckets[now]["claude_weekly"] is None
    assert buckets[now + 241]["claude_weekly"] == 22.5


def test_quota_history_omits_unobserved_codex_resets() -> None:
    now = datetime(2026, 12, 16, tzinfo=UTC)
    codex = parse_codex_rate_limits(
        {
            "primary": {"used_percent": 100, "resets_at": now.timestamp() - 1},
            "secondary": {"used_percent": 25, "resets_at": now.timestamp() + 3600},
        },
        (now - timedelta(seconds=60)).isoformat(),
    )
    agy = QuotaSnapshot(status="ok", cached=True)
    assert live_quota_readings(agy, codex, now) == {"codex_weekly": 75}
    assert live_quota_readings(agy, codex, now + timedelta(minutes=5)) == {}


def test_quota_sampler_isolates_failures_and_slow_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = Event()
    health_during_quota = Event()
    release_quota = Event()
    retried = Event()
    attempts = 0

    def fake_quota_sampler(*_args: object) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            started.set()
            assert release_quota.wait(10)
            raise RuntimeError("quota provider failed")
        retried.set()

    def fake_metrics(*_args: object):
        if started.is_set() and not release_quota.is_set():
            health_during_quota.set()
        return _sample(1, 25)

    monkeypatch.setattr("nostromo_hq.app.sample_usage_quota_history", fake_quota_sampler)
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", fake_metrics)
    monkeypatch.setattr("nostromo_hq.app.QUOTA_SAMPLE_INTERVAL_SEC", 0.01)
    app = create_app(make_settings(tmp_path, metrics_sample_interval_sec=0.01))
    with TestClient(app):
        try:
            assert health_during_quota.wait(5)
        finally:
            release_quota.set()
        assert retried.wait(5)


def test_quota_overlay_splits_paths_and_updates_hover_dots(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to exercise SVG quota geometry")
    source = (STATIC_DIR / "js" / "metrics-report-llm-quota.js").read_text(encoding="utf-8")
    script = tmp_path / "quota.cjs"
    script.write_text(
        """
const assert = require("node:assert/strict");
const SVG_NS = "http://www.w3.org/2000/svg";
const LLM_PROVIDER_SERIES = [
  { key: "gemini", label: "Gemini", cls: "is-gemini" },
  { key: "openai", label: "OpenAI Codex", cls: "is-openai" },
];
const document = { createElementNS: (_, tag) => ({
  tag, attrs: {}, hidden: true,
  setAttribute(name, val) { this.attrs[name] = val; },
  classList: { toggle(name, hidden) { this.owner.hidden = hidden; } },
}) };
const svg = { nodes: [], appendChild(el) { el.classList.owner = el; this.nodes.push(el); } };
"""
        + source
        + """
const quota = _llmQuotaMode("quota-5h");
const buckets = [85, 22, 100, null, 73, 71, 0].map(gemini_5h => ({gemini_5h}));
const overlay = buildLlmQuotaOverlay(svg, buckets, quota, i => i, v => 100 - v, i => i === 6);
assert.equal(overlay.hasData, true);
const [path] = svg.nodes.filter(n => n.tag === "path");
assert.equal(path.attrs.d, "M0.0,15.0 L1.0,78.0 L2.0,0.0 M4.0,27.0 L5.0,29.0");
const [point] = svg.nodes.filter(n => n.tag === "circle");
assert.equal(point.attrs.cx, "6.0");
assert.equal(point.attrs.r, "2.5");
const hover = overlay.addHoverDots();
const dot = svg.nodes.find(n => n.attrs.r === "3.5");
hover(6);
assert.equal(dot.hidden, false);
assert.equal(dot.attrs.cy, "100.0");
hover(3);
assert.equal(dot.hidden, true);
assert.deepEqual(formatLlmQuotaChips(buckets[3], "quota-5h"), []);
assert.deepEqual(formatLlmQuotaChips(buckets[6], "quota-5h"), ["Gemini 5h: 0%"]);
assert.deepEqual(formatLlmQuotaChips({openai_weekly: 12.5}, "quota-weekly"), ["Codex Wk: 12.5%"]);

// Sparse 5-minute quota samples on a 1-minute chart grid must render a continuous sawtooth path
// (zero floating polka dots), while still breaking cleanly across genuine >15m outages.
const sparseSvg = { nodes: [], appendChild(el) { el.classList.owner = el; this.nodes.push(el); } };
const sparseTimestamps = Array.from({ length: 12 }, (_, i) => 1700000000 + i * 60);
const sparseBuckets = sparseTimestamps.map((_, i) => ({
  gemini_weekly: i === 0 ? 45 : i === 5 ? 43 : i === 10 ? 41 : null,
}));
const sparseOverlay = buildLlmQuotaOverlay(
  sparseSvg,
  sparseBuckets,
  _llmQuotaMode("quota-weekly"),
  i => i,
  v => 100 - v,
  () => false,
  sparseTimestamps
);
assert.equal(sparseOverlay.hasData, true);
assert.equal(sparseSvg.nodes.filter(n => n.tag === "circle" && n.attrs.r === "2.5").length, 0);
const [sparsePath] = sparseSvg.nodes.filter(n => n.tag === "path");
assert.equal(sparsePath.attrs.d, "M0.0,55.0 L5.0,57.0 L10.0,59.0");
const sparseHover = sparseOverlay.addHoverDots();
const sparseHoverDot = sparseSvg.nodes.find(n => n.attrs.r === "3.5");
sparseHover(2);
assert.equal(sparseHoverDot.hidden, false);
""",
        encoding="utf-8",
    )
    subprocess.run([node, str(script)], check=True, capture_output=True, timeout=10)


def test_inspector_stat_pills_are_color_coded_to_curves() -> None:
    """Hover inspector stat pills carry curve-matched tone classes using pure CSS tokens."""
    charts_css = (STATIC_DIR / "css" / "metrics-report-charts.css").read_text(encoding="utf-8")
    for cls in (
        ".metrics-inspector-chip.has-tone",
        ".metrics-inspector-chip.is-tone-gemini",
        ".metrics-inspector-chip.is-tone-openai",
        ".metrics-inspector-chip.is-tone-claude",
        ".metrics-inspector-chip.is-tone-cpu",
        ".metrics-inspector-chip.is-tone-temp",
        ".metrics-inspector-chip.is-tone-blue",
        ".metrics-inspector-chip.is-tone-green",
        ".metrics-inspector-chip.is-tone-purple",
        ".metrics-inspector-chip.is-tone-amber",
    ):
        assert cls in charts_css
    sparkline_js = (STATIC_DIR / "js" / "cpu-sparkline.js").read_text(encoding="utf-8")
    assert "is-tone-gemini" in sparkline_js
    assert "is-tone-openai" in sparkline_js
    assert "is-tone-claude" in sparkline_js
    assert "is-tone-cpu" in sparkline_js
    assert "is-tone-temp" in sparkline_js
