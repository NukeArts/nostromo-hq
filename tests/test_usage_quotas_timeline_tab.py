"""Deterministic tests for the Model Timeline & Benchmarks tab inside Usage & Quotas."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    read_assembled_index_html,
    read_bundled_css,
    read_bundled_js,
)
from tests.test_usage_quotas_ui import _find_node_binary

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def test_usage_quotas_timeline_assets_and_honest_labels() -> None:
    assert "usage-quotas-timeline.css" in CSS_BUNDLE_ORDER
    assert "usage-quotas-timeline.js" in JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("usage-quotas-modal.js") < JS_BUNDLE_ORDER.index(
        "usage-quotas-timeline.js"
    )

    css_src = (STATIC_DIR / "css" / "usage-quotas-timeline.css").read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_src) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_src) is None
    assert "height: 32px;" in css_src
    assert "min-height: 32px;" in css_src
    assert "max-height: 32px;" in css_src
    assert "font-variant-numeric: tabular-nums;" in css_src

    js_src = (STATIC_DIR / "js" / "usage-quotas-timeline.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval("):
        assert forbidden not in js_src

    html = read_assembled_index_html(STATIC_DIR)
    assert 'id="uq-tab-quotas"' in html
    assert 'id="uq-tab-timeline"' in html
    assert "Model Timeline &amp; Benchmarks" in html
    assert 'id="uq-panel-quotas"' in html
    assert 'id="uq-panel-timeline"' in html
    assert 'id="uq-open-health-report-btn"' in html
    assert ">Health &amp; LLM Report</button>" in html
    assert ">Health &amp; LLM Historical Report</h2>" in html
    assert ".uq-tab-bar" in read_bundled_css(STATIC_DIR)


def test_usage_quotas_timeline_tab_switching_in_node_vm(tmp_path: Path) -> None:
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    bundled_js = tmp_path / "app.js"
    bundled_js.write_text(read_bundled_js(STATIC_DIR), encoding="utf-8")
    subprocess.run([node, "--check", str(bundled_js)], check=True, timeout=15)

    timeline_js = (STATIC_DIR / "js" / "usage-quotas-timeline.js").read_text(encoding="utf-8")
    script = f"""
const assert = require("node:assert/strict");

function makeEl(id = "") {{
  const classes = new Set();
  const attrs = {{}};
  const listeners = {{}};
  return {{
    id,
    textContent: "",
    children: [],
    classList: {{
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => {{
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
      }},
      contains: (c) => classes.has(c),
    }},
    setAttribute: (k, v) => {{ attrs[k] = String(v); }},
    getAttribute: (k) => attrs[k] || null,
    addEventListener: (evt, fn) => {{ (listeners[evt] ||= []).push(fn); }},
    click: () => {{ for (const fn of listeners.click || []) fn(); }},
    appendChild: function(child) {{ this.children.push(child); return child; }},
  }};
}}

const elsMap = {{
  "uq-tab-quotas": makeEl("uq-tab-quotas"),
  "uq-tab-timeline": makeEl("uq-tab-timeline"),
  "uq-panel-quotas": makeEl("uq-panel-quotas"),
  "uq-panel-timeline": makeEl("uq-panel-timeline"),
  "uq-timeline-inspector": makeEl("uq-timeline-inspector"),
  "uq-timeline-charts-host": makeEl("uq-timeline-charts-host"),
  "uq-open-health-report-btn": makeEl("uq-open-health-report-btn"),
}};
elsMap["uq-panel-timeline"].classList.add("hidden");

const document = {{ getElementById: (id) => elsMap[id] || null }};
const state = {{ metricsBenchmarkRole: "all", metricsReportWindow: "24h" }};
const usageQuotasUi = {{ open: true, window: "24h" }};
const fetchedUrls = [];
let closedCount = 0;
let openedReport = false;
let llmBuildCount = 0;
let benchBuildCount = 0;
let lastSetHoverIndex = null;
const crosshairCalls = [];

function clearNode(node) {{ node.children = []; }}
function el(tag, cls, text) {{
  const n = makeEl("");
  n.tagName = tag;
  n.className = cls || "";
  if (text !== undefined) n.textContent = text;
  return n;
}}
function formatLlmInspectorChips(b) {{ return ["Tokens " + (b.tokens || 0)]; }}
function buildMetricsLlmChartsSection(opts) {{
  llmBuildCount += 1;
  assert.equal(opts.sectionId, "uq-metrics-llm-section");
  lastSetHoverIndex = opts.setHoverIndex;
  opts.chartControllers.push({{
    setCrosshair(idx) {{ crosshairCalls.push(idx); }},
  }});
  return {{
    container: el("div", "metrics-llm-section"),
    alignedBuckets: [{{ tokens: 120 }}, {{ tokens: 340 }}],
  }};
}}
function buildMetricsModelBenchmarkSection(opts) {{
  benchBuildCount += 1;
  assert.equal(opts.sectionId, "uq-metrics-benchmark-section");
  return el("section", "metrics-bench-section");
}}
function closeUsageQuotasModal() {{ closedCount += 1; }}
function openMetricsReportModal() {{ openedReport = true; }}
async function fetch(url) {{
  fetchedUrls.push(url);
  if (url.includes("/api/metrics/history")) {{
    return {{
      ok: true,
      json: async () => ({{
        resolution_sec: 300,
        points: [
          {{ ts: 1797281785.1, cpu_temp_c: 55.2, load_1m: 1.4 }},
          {{ ts: 1797282085.1, cpu_temp_c: 62.5, load_1m: 2.1 }},
        ],
      }}),
    }};
  }}
  if (url.includes("/api/metrics/llm-correlation")) {{
    return {{
      ok: true,
      json: async () => ({{ total_turns: 42, total_tokens: 9000, models: [] }}),
    }};
  }}
  return {{ ok: true, json: async () => ({{ entries: [] }}) }};
}}

{timeline_js}

(async () => {{
  bindUsageQuotasTimelineEvents();
  elsMap["uq-tab-timeline"].click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(elsMap["uq-tab-timeline"].getAttribute("aria-pressed"), "true");
  assert.equal(elsMap["uq-panel-quotas"].classList.contains("hidden"), true);
  assert.equal(elsMap["uq-panel-timeline"].classList.contains("hidden"), false);
  assert.equal(fetchedUrls.length, 3);
  assert.equal(llmBuildCount, 1);
  assert.equal(benchBuildCount, 1);

  // Switching away and back within the 60s TTL must hit cache (zero new network fetches)
  elsMap["uq-tab-quotas"].click();
  elsMap["uq-tab-timeline"].click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(fetchedUrls.length, 3);
  assert.equal(llmBuildCount, 2);

  // Hovering dispatches setCrosshair(idx) to registered chart controllers and updates inspector
  assert.equal(typeof lastSetHoverIndex, "function");
  lastSetHoverIndex(1);
  assert.deepEqual(crosshairCalls, [1]);
  assert.equal(elsMap["uq-timeline-inspector"].classList.contains("is-active"), true);
  assert.match(elsMap["uq-timeline-inspector"].textContent, /Tokens 340/);
  lastSetHoverIndex(null);
  assert.deepEqual(crosshairCalls, [1, null]);
  assert.equal(elsMap["uq-timeline-inspector"].classList.contains("is-active"), false);
  lastSetHoverIndex(99);
  assert.deepEqual(crosshairCalls, [1, null, null]);

  // Numeric Unix epoch seconds format cleanly for the hover inspector
  assert.match(_formatUqInspectorTimestamp(1797281785.1), /^\\d{{2}}-\\d{{2}} \\d{{2}}:\\d{{2}}$/);

  elsMap["uq-open-health-report-btn"].click();
  assert.equal(closedCount, 1);
  assert.equal(openedReport, true);
  console.log("NODE_UQ_TIMELINE_OK");
}})().catch((err) => {{ console.error(err); process.exit(1); }});
"""
    proc = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, check=False, timeout=15
    )
    assert proc.returncode == 0, f"Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "NODE_UQ_TIMELINE_OK" in proc.stdout


def test_llm_chart_builder_helpers_and_crosshair_sync_in_node_vm() -> None:
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    llm_js = (STATIC_DIR / "js" / "metrics-report-llm.js").read_text(encoding="utf-8")
    script = f"""
const assert = require("node:assert/strict");
const SVG_NS = "http://www.w3.org/2000/svg";

function makeNode(tag, cls = "", text = undefined) {{
  const attrs = {{}};
  const listeners = {{}};
  const classes = new Set(String(cls || "").split(/\\s+/).filter(Boolean));
  const node = {{
    tagName: tag,
    id: "",
    textContent: text !== undefined ? String(text) : "",
    children: [],
    classList: {{
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
    }},
    setAttribute(k, v) {{
      attrs[k] = String(v);
      if (k === "class") {{
        classes.clear();
        for (const c of String(v).split(/\\s+/).filter(Boolean)) classes.add(c);
      }}
    }},
    getAttribute(k) {{ return k in attrs ? attrs[k] : null; }},
    addEventListener(evt, fn) {{ (listeners[evt] ||= []).push(fn); }},
    click() {{ for (const fn of listeners.click || []) fn(); }},
    appendChild(child) {{ this.children.push(child); return child; }},
    findAll(pred, acc = []) {{
      if (pred(this)) acc.push(this);
      for (const ch of this.children) ch.findAll(pred, acc);
      return acc;
    }},
  }};
  return node;
}}

const document = {{
  createElementNS: (_ns, tag) => makeNode(tag),
}};
const state = {{
  metricsLlmMetricMode: "tokens",
  metricsLlmOverlayMode: "cpu",
  latestMetrics: {{ cpu: {{ cpu_count: 6 }} }},
}};
function el(tag, cls, text) {{ return makeNode(tag, cls, text); }}
function clearNode(node) {{ node.children = []; }}
function computeCpuUtilizationPercent(load, cores) {{ return Math.min(100, (load / cores) * 100); }}
function formatChartAxisTime(ts) {{ return "t:" + ts; }}
const tooltips = [];
function setCustomTooltip(node, tip, aria) {{ tooltips.push({{ node, tip, aria }}); }}

{llm_js}

const historyPoints = [
  {{ ts: 1000, load_1m: 1.5, cpu_temp_c: 50 }},
  {{ ts: 1030, load_1m: null, cpu_temp_c: null }},
  {{ ts: 1060, load_1m: 3.0, cpu_temp_c: 80 }},
];
const llmPayload = {{
  resolution_sec: 30,
  total_turns: 4,
  total_tokens: 1200,
  models: [
    {{
      model: "gemini-pro", provider: "gemini", turns: 3,
      total_tokens: 900, output_tokens: 200, share_pct: 75.0,
    }},
    {{
      model: "Other", provider: "other", turns: 1,
      total_tokens: 300, output_tokens: 50, share_pct: 25.0, is_other: true,
    }},
  ],
  buckets: [
    {{
      ts: 1000,
      turns: 4,
      total_tokens: 1200,
      by_provider: {{
        gemini: {{ turns: 3, total_tokens: 900 }},
        other: {{ turns: 1, total_tokens: 300 }},
      }},
      by_model: {{
        "gemini-pro": {{ turns: 3, total_tokens: 900 }},
        Other: {{ turns: 1, total_tokens: 300 }},
      }},
    }},
    {{ ts: 1030, turns: 0, total_tokens: 0, by_provider: {{}}, by_model: {{}} }},
    {{ ts: 1060, turns: 0, total_tokens: 0, by_provider: {{}}, by_model: {{}} }},
  ],
}};

const chartControllers = [];
const built = buildMetricsLlmChartsSection({{
  historyPoints,
  historyResolutionSec: 30,
  windowKey: "15m",
  llmPayload,
  llmError: false,
  setHoverIndex: () => {{}},
  chartControllers,
  sectionId: "test-llm-sec",
}});

assert.equal(chartControllers.length, 2);
const barsBefore = built.container.findAll(
  (n) => n.tagName === "rect" && n.classList.contains("metrics-llm-bar")
);
assert.equal(barsBefore.length, 4); // 2 provider bars + 2 model bars
assert.equal(tooltips.length, 2);

// Crosshair sync shows both crosshairs and hides hover dot on null overlay sample
for (const c of chartControllers) c.setCrosshair(0);
const crosshairs = built.container.findAll((n) => n.classList.contains("metrics-chart-crosshair"));
const hoverDots = built.container.findAll((n) => n.classList.contains("metrics-llm-hover-dot"));
assert.equal(crosshairs.length, 2);
assert.equal(hoverDots.length, 1);
assert.equal(crosshairs.every((c) => !c.classList.contains("hidden")), true);
assert.equal(hoverDots[0].classList.contains("hidden"), false);

for (const c of chartControllers) c.setCrosshair(1);
assert.equal(hoverDots[0].classList.contains("hidden"), true);

for (const c of chartControllers) c.setCrosshair(null);
assert.equal(crosshairs.every((c) => c.classList.contains("hidden")), true);

// Toggle overlay to temp renders 75°C guard line & label
const tempBtn = built.container.findAll((n) => n.getAttribute("data-llm-overlay") === "temp")[0];
assert.ok(tempBtn);
tempBtn.click();
assert.equal(state.metricsLlmOverlayMode, "temp");
assert.equal(chartControllers.length, 2);
const guardLabels = built.container.findAll((n) => n.textContent === "75°C guard");
assert.equal(guardLabels.length, 1);

console.log("NODE_LLM_HELPERS_OK");
"""
    proc = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, check=False, timeout=15
    )
    assert proc.returncode == 0, f"Node LLM helper test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "NODE_LLM_HELPERS_OK" in proc.stdout


def test_backend_metrics_analytics_routes_cache_and_refresh_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from nostromo_hq.app import create_app
    from nostromo_hq.config import DashboardSettings
    from nostromo_hq.models import LlmCorrelationPayload, ModelBenchmarkPayload
    from nostromo_hq.routes import metrics as metrics_route_mod

    corr_calls = 0
    bench_calls = 0

    def fake_corr(_settings, _history, *, window: str = "24h") -> LlmCorrelationPayload:
        nonlocal corr_calls
        corr_calls += 1
        return LlmCorrelationPayload(
            window=window,
            resolution_sec=300,
            start_ts=1700000000.0,
            end_ts=1700003600.0,
            total_turns=corr_calls,
            total_tokens=100 * corr_calls,
            total_output_tokens=20 * corr_calls,
            buckets=[],
            models=[],
        )

    def fake_bench(
        _settings, _history, *, window: str = "24h", role: str = "all"
    ) -> ModelBenchmarkPayload:
        nonlocal bench_calls
        bench_calls += 1
        return ModelBenchmarkPayload(
            window=window,
            role=role,
            start_ts=1700000000.0,
            end_ts=1700003600.0,
            total_stage_runs=bench_calls,
            models=[],
        )

    monkeypatch.setattr(metrics_route_mod, "collect_metrics_llm_correlation", fake_corr)
    monkeypatch.setattr(metrics_route_mod, "collect_metrics_model_benchmark", fake_bench)

    settings = DashboardSettings(
        workspace_root=tmp_path,
        metrics_history_db_path=tmp_path / "metrics.db",
    )
    client = TestClient(create_app(settings))

    # First call computes; second hits 45s TTL cache; refresh=true bypasses cache
    assert client.get("/api/metrics/llm-correlation?window=24h").json()["total_turns"] == 1
    assert client.get("/api/metrics/llm-correlation?window=24h").json()["total_turns"] == 1
    assert (
        client.get("/api/metrics/llm-correlation?window=24h&refresh=true").json()["total_turns"]
        == 2
    )
    assert corr_calls == 2

    assert (
        client.get("/api/metrics/model-benchmark?window=24h&role=all").json()["total_stage_runs"]
        == 1
    )
    assert (
        client.get("/api/metrics/model-benchmark?window=24h&role=all").json()["total_stage_runs"]
        == 1
    )
    assert (
        client.get("/api/metrics/model-benchmark?window=24h&role=all&refresh=true").json()[
            "total_stage_runs"
        ]
        == 2
    )
    assert bench_calls == 2
