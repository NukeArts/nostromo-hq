"""Adversarial GÖDEL regression probes for TKT-0344 LLM chart helper decomposition."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import JS_BUNDLE_ORDER, read_bundled_js
from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"


def _combined_llm_sources() -> str:
    return "\n".join(
        (JS_DIR / name).read_text(encoding="utf-8")
        for name in (
            "metrics-report-llm-quota.js",
            "metrics-report-llm-helpers.js",
            "metrics-report-llm.js",
        )
    )


_NODE_DOM_PREAMBLE = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const src = fs.readFileSync(0, "utf8");

function makeNode(tag, className = "", text = "") {
  const classes = new Set(String(className || "").split(/\s+/).filter(Boolean));
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: String(tag).toLowerCase(),
    id: "",
    type: "",
    tabIndex: -1,
    textContent: text,
    children: [],
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => {
      attrs.set(k, String(v));
      if (k === "class") {
        classes.clear();
        String(v).split(/\s+/).filter(Boolean).forEach((x) => classes.add(x));
      }
    },
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
    appendChild: (child) => {
      node.children.push(child);
      return child;
    },
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    click: () => {
      for (const fn of listeners.get("click") || []) fn();
    },
    querySelector: (selector) => {
      const m = /^\[([a-zA-Z0-9_-]+)="([^"]+)"\]$/.exec(selector);
      if (!m) return null;
      const [, attr, val] = m;
      const stack = [...node.children];
      while (stack.length > 0) {
        const cur = stack.shift();
        if (cur.getAttribute(attr) === val) return cur;
        if (cur.children && cur.children.length) stack.push(...cur.children);
      }
      return null;
    },
    focus: () => { node._focused = (node._focused || 0) + 1; },
  };
  return node;
}

function collectNodes(root, predicate, out = []) {
  if (predicate(root)) out.push(root);
  for (const child of root.children || []) collectNodes(child, predicate, out);
  return out;
}
"""


def test_godel_quota_overlay_idempotent_switches_and_controller_hygiene() -> None:
    """Probe quota overlays, gap splits, empty fallback, idempotency, and controller hygiene."""
    node_bin = find_node_binary()
    harness = (
        _NODE_DOM_PREAMBLE
        + r"""
const tooltips = [];
const state = {
  metricsLlmMetricMode: "tokens",
  metricsLlmOverlayMode: "cpu",
  latestMetrics: { cpu: { cpu_count: 4 } },
};
const sandbox = {
  SVG_NS: "http://www.w3.org/2000/svg",
  state,
  el: (tag, cls, text) => makeNode(tag, cls, text === undefined ? "" : String(text)),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  document: { createElementNS: (_ns, tag) => makeNode(tag) },
  computeCpuUtilizationPercent: (load1m, cores) => Math.min(100, (load1m / cores) * 100),
  formatChartAxisTime: (ts) => `t:${ts}`,
  setCustomTooltip: (_el, tip, aria) => { tooltips.push({ tip, aria }); },
};

vm.runInNewContext(src + "\nthis.__exports = { buildMetricsLlmChartsSection };", sandbox);

const historyPoints = [
  { ts: 1000, bucket_start_ts: 1000, load_1m: 1.0, cpu_temp_c: 55.0 },
  { ts: 1060, bucket_start_ts: 1060, load_1m: 2.0, cpu_temp_c: 76.0 },
  // Deliberate 180s gap (> 60s resolution) to verify hasGapBefore segmentation
  { ts: 1240, bucket_start_ts: 1240, load_1m: 1.5, cpu_temp_c: 62.0 },
];
const llmPayload = {
  resolution_sec: 60,
  total_turns: 4,
  total_tokens: 12000,
  models: [
    {
      model: "gemini-2.5-pro", provider: "gemini",
      share_pct: 100, turns: 4, total_tokens: 12000, output_tokens: 1000,
    },
  ],
  buckets: [
    {
      ts: 1000, bucket_start_ts: 1000, turns: 2, total_tokens: 6000,
      by_provider: { gemini: { turns: 2, total_tokens: 6000 } },
      by_model: { "gemini-2.5-pro": { turns: 2, total_tokens: 6000 } },
      gemini_5h: 40, gemini_weekly: null,
    },
    {
      ts: 1060, bucket_start_ts: 1060, turns: 1, total_tokens: 3000,
      by_provider: { gemini: { turns: 1, total_tokens: 3000 } },
      by_model: { "gemini-2.5-pro": { turns: 1, total_tokens: 3000 } },
      gemini_5h: 55, gemini_weekly: null,
    },
    {
      ts: 1240, bucket_start_ts: 1240, turns: 1, total_tokens: 3000,
      by_provider: { gemini: { turns: 1, total_tokens: 3000 } },
      by_model: { "gemini-2.5-pro": { turns: 1, total_tokens: 3000 } },
      gemini_5h: 70, gemini_weekly: null,
    },
  ],
};

const externalController = { setCrosshair: () => {} };
const chartControllers = [externalController];
const hoverCalls = [];
const { container } = sandbox.__exports.buildMetricsLlmChartsSection({
  historyPoints,
  historyResolutionSec: 60,
  windowKey: "24h",
  llmPayload,
  llmError: null,
  setHoverIndex: (idx) => hoverCalls.push(idx),
  chartControllers,
});

const byAttr = (root, attr, val) =>
  collectNodes(root, (n) => n.getAttribute(attr) === val)[0];
const byCls = (root, cls) =>
  collectNodes(root, (n) => n.classList.contains(cls));

// Idempotency: clicking already-active buttons must not trigger hover clear
byAttr(container, "data-llm-overlay", "cpu").click();
byAttr(container, "data-llm-metric", "tokens").click();
const hoverCallsAfterNoopClicks = hoverCalls.length;

// Switch to quota-5h
byAttr(container, "data-llm-overlay", "quota-5h").click();
const q5Card = container.children.find((c) => c.id === "metrics-llm-activity-card");
const q5HasQuotaClass = q5Card.classList.contains("is-quota-overlay");
const q5HostCurves = collectNodes(
  q5Card,
  (n) => n.classList.contains("metrics-llm-overlay-line") && !n.classList.contains("is-quota")
).length;
const q5QuotaPaths = collectNodes(
  q5Card,
  (n) => n.classList.contains("metrics-llm-overlay-line") && n.classList.contains("is-quota")
).length;
const q5GapPoints = byCls(q5Card, "metrics-llm-quota-point").length;
const q5EmptyNotes = byCls(q5Card, "metrics-llm-empty-note").length;
const q5LegendLineKeys = byCls(q5Card, "metrics-llm-line-key").length;

// Hover index 1 in quota-5h mode reveals quota hover dot and crosshairs
chartControllers.forEach((ctrl) => ctrl.setCrosshair(1));
const q5VisibleDots = collectNodes(
  q5Card,
  (n) => n.classList.contains("metrics-llm-hover-dot") && !n.classList.contains("hidden")
).length;
chartControllers.forEach((ctrl) => ctrl.setCrosshair(null));
const q5DotsAfterClear = collectNodes(
  q5Card,
  (n) => n.classList.contains("metrics-llm-hover-dot") && !n.classList.contains("hidden")
).length;

// Switch to quota-weekly (no weekly snapshots -> empty-note fallback)
byAttr(container, "data-llm-overlay", "quota-weekly").click();
const qWkCard = container.children.find((c) => c.id === "metrics-llm-activity-card");
const qWkEmptyText = byCls(qWkCard, "metrics-llm-empty-note").map((n) => n.textContent);

// Cycle modes to verify controller array stays leak-free and keeps externalController
byAttr(container, "data-llm-overlay", "temp").click();
byAttr(container, "data-llm-metric", "turns").click();
byAttr(container, "data-llm-overlay", "cpu").click();

console.log(JSON.stringify({
  hoverCallsAfterNoopClicks,
  q5HasQuotaClass,
  q5HostCurves,
  q5QuotaPaths,
  q5GapPoints,
  q5EmptyNotes,
  q5LegendLineKeys,
  q5VisibleDots,
  q5DotsAfterClear,
  qWkEmptyText,
  controllerCountFinal: chartControllers.length,
  externalControllerPreserved: chartControllers[0] === externalController,
}));
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=_combined_llm_sources(),
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = json.loads(proc.stdout)
    assert result == {
        "hoverCallsAfterNoopClicks": 0,
        "q5HasQuotaClass": True,
        "q5HostCurves": 0,
        "q5QuotaPaths": 1,
        "q5GapPoints": 1,
        "q5EmptyNotes": 0,
        "q5LegendLineKeys": 3,
        "q5VisibleDots": 1,
        "q5DotsAfterClear": 0,
        "qWkEmptyText": ["No weekly quota snapshots recorded in this window yet"],
        "controllerCountFinal": 3,
        "externalControllerPreserved": True,
    }


def test_godel_degenerate_geometry_extreme_temps_and_palette_cap() -> None:
    """Probe empty/1-point geometry, NaN/negative bars, extreme temps, and >5 model palette cap."""
    node_bin = find_node_binary()
    harness = (
        _NODE_DOM_PREAMBLE
        + r"""
const state = {
  metricsLlmMetricMode: "tokens",
  metricsLlmOverlayMode: "temp",
  latestMetrics: { cpu: { cpu_count: 0 } },
};
const sandbox = {
  SVG_NS: "http://www.w3.org/2000/svg",
  state,
  el: (tag, cls, text) => makeNode(tag, cls, text === undefined ? "" : String(text)),
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  document: { createElementNS: (_ns, tag) => makeNode(tag) },
  computeCpuUtilizationPercent: (load1m, cores) => Math.min(100, (load1m / cores) * 100),
  formatChartAxisTime: (ts) => `t:${ts}`,
  setCustomTooltip: () => {},
};

vm.runInNewContext(
  src + "\nthis.__exports = { buildMetricsLlmChartsSection, _buildLlmModelColorMap };",
  sandbox
);

// Case 1: Empty historyPoints & empty payload -> zero crashes, safe crosshair
const emptyCtrls = [];
const { container: emptyContainer } = sandbox.__exports.buildMetricsLlmChartsSection({
  historyPoints: [],
  historyResolutionSec: 60,
  windowKey: "1h",
  llmPayload: { resolution_sec: 60, total_turns: 0, total_tokens: 0, models: [], buckets: [] },
  llmError: null,
  setHoverIndex: () => {},
  chartControllers: emptyCtrls,
});
emptyCtrls.forEach((ctrl) => ctrl.setCrosshair(0));
const emptyVisibleCrosshairs = collectNodes(
  emptyContainer,
  (n) => n.classList.contains("metrics-chart-crosshair") && !n.classList.contains("hidden")
).length;

// Case 2: 7 models (with Other in middle) + extreme temp (112.4C) + NaN/Inf/negative values
const mkModel = (model, provider, share, turns, tok, out, extra = {}) => ({
  model, provider, share_pct: share, turns, total_tokens: tok, output_tokens: out, ...extra,
});
const modelsSummary = [
  mkModel("m1", "gemini", 20, 2, 200, 50),
  mkModel("Other", "other", 5, 1, 50, 10, { is_other: true }),
  mkModel("m2", "claude", 15, 1, 150, 30),
  mkModel("m3", "openai", 15, 1, 150, 30),
  mkModel("m4", "gemini", 15, 1, 150, 30),
  mkModel("m5", "claude", 15, 1, 150, 30),
  mkModel("m6", "openai", 15, 1, 150, 30),
];
const colorMap = sandbox.__exports._buildLlmModelColorMap(modelsSummary);
const mappedColors = modelsSummary.map((m) => [m.model, colorMap.get(m.model)]);

const extremeCtrls = [];
const { container: extremeContainer } = sandbox.__exports.buildMetricsLlmChartsSection({
  historyPoints: [{ ts: 2000, bucket_start_ts: 2000, load_1m: null, cpu_temp_c: 112.4 }],
  historyResolutionSec: 60,
  windowKey: "1h",
  llmPayload: {
    resolution_sec: 60,
    total_turns: 8,
    total_tokens: 1000,
    models: modelsSummary,
    buckets: [
      {
        ts: 2000,
        bucket_start_ts: 2000,
        turns: 8,
        total_tokens: 1000,
        by_provider: {
          gemini: { turns: -5, total_tokens: Number.NaN },
          claude: { turns: 4, total_tokens: Number.POSITIVE_INFINITY },
          openai: { turns: 4, total_tokens: 1000 },
        },
        by_model: {
          m1: { turns: 2, total_tokens: 200 },
          Other: { turns: 1, total_tokens: 50 },
          m2: { turns: 1, total_tokens: 150 },
          m3: { turns: 1, total_tokens: 150 },
          m4: { turns: 1, total_tokens: 150 },
          m5: { turns: 1, total_tokens: 150 },
          m6: { turns: 1, total_tokens: 150 },
        },
      },
    ],
  },
  llmError: null,
  setHoverIndex: () => {},
  chartControllers: extremeCtrls,
});

const allBars = collectNodes(
  extremeContainer,
  (n) => n.tagName === "rect" && n.classList.contains("metrics-llm-bar")
);
const allBarCoordsFinite = allBars.every((r) => {
  const x = Number(r.getAttribute("x"));
  const y = Number(r.getAttribute("y"));
  const w = Number(r.getAttribute("width"));
  const h = Number(r.getAttribute("height"));
  return (
    Number.isFinite(x) &&
    Number.isFinite(y) &&
    Number.isFinite(w) &&
    Number.isFinite(h) &&
    h >= 0.5 &&
    y >= 10
  );
});
const guardLine = collectNodes(
  extremeContainer,
  (n) => n.tagName === "line" && n.classList.contains("metrics-chart-refline")
)[0];
const guardY = guardLine ? Number(guardLine.getAttribute("y1")) : null;

console.log(JSON.stringify({
  emptyVisibleCrosshairs,
  mappedColors,
  barCount: allBars.length,
  allBarCoordsFinite,
  guardLinePresent: Boolean(guardLine),
  guardYInBounds: guardY !== null && guardY >= 12 && guardY <= 143,
}));
"""
    )

    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=_combined_llm_sources(),
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = json.loads(proc.stdout)
    assert result == {
        "emptyVisibleCrosshairs": 0,
        "mappedColors": [
            ["m1", "is-model-1"],
            ["Other", "is-model-other"],
            ["m2", "is-model-2"],
            ["m3", "is-model-3"],
            ["m4", "is-model-4"],
            ["m5", "is-model-5"],
            ["m6", "is-model-5"],
        ],
        "barCount": 8,
        "allBarCoordsFinite": True,
        "guardLinePresent": True,
        "guardYInBounds": True,
    }


def test_godel_no_duplicate_symbols_and_no_tdz_on_production_bundle_order() -> None:
    """Probe cross-module symbol uniqueness and absence of TDZ errors in JS bundle order."""
    fn_re = re.compile(r"^  (?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(", re.MULTILINE)
    helpers_src = (JS_DIR / "metrics-report-llm-helpers.js").read_text(encoding="utf-8")
    helper_funcs = set(fn_re.findall(helpers_src))
    assert len(helper_funcs) >= 10

    for module_name in JS_BUNDLE_ORDER:
        if module_name == "metrics-report-llm-helpers.js":
            continue
        other_src = (JS_DIR / module_name).read_text(encoding="utf-8")
        other_funcs = set(fn_re.findall(other_src))
        collisions = helper_funcs & other_funcs
        assert not collisions, f"Duplicate function in {module_name}: {sorted(collisions)}"

    # Evaluating helpers + llm in production bundle order must not hit const TDZ errors
    node_bin = find_node_binary()
    bundle_js = read_bundled_js(STATIC_DIR)
    assert "_buildLlmSegmentedSwitch" in bundle_js
    assert "_appendLlmStackedBars" in bundle_js

    eval_script = (
        'const fs = require("node:fs"), vm = require("node:vm");'
        'vm.runInNewContext(fs.readFileSync(0, "utf8"), {});'
    )
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        input=_combined_llm_sources(),
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    assert proc.returncode == 0
