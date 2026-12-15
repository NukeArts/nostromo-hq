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
          {{ ts: "2026-12-15T18:00:00Z", cpu_temp_c: 55 }},
          {{ ts: "2026-12-15T18:05:00Z", cpu_temp_c: 62 }},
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
