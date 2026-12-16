"""Deterministic regression tests for TKT-0344 LLM chart builder refactoring."""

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


def _extract_js_function_lines(source: str, func_name: str) -> list[str]:
    """Return the lines of a top-level (2-space indented) JS function definition."""
    pattern = re.compile(rf"^  (?:async\s+)?function\s+{re.escape(func_name)}\s*\(", re.MULTILINE)
    match = pattern.search(source)
    assert match is not None, f"Function {func_name!r} not found"
    start_line = source[: match.start()].count("\n")
    lines = source.splitlines()
    for idx in range(start_line + 1, len(lines)):
        if lines[idx] == "  }":
            return lines[start_line : idx + 1]
    raise AssertionError(f"Could not find closing brace for {func_name!r}")


def test_llm_chart_helpers_module_registered_and_builders_concise() -> None:
    """metrics-report-llm-helpers.js is registered and chart builders stay concise."""
    assert "metrics-report-llm-helpers.js" in JS_BUNDLE_ORDER
    helpers_idx = JS_BUNDLE_ORDER.index("metrics-report-llm-helpers.js")
    llm_idx = JS_BUNDLE_ORDER.index("metrics-report-llm.js")
    assert helpers_idx == llm_idx - 1

    helpers_src = (JS_DIR / "metrics-report-llm-helpers.js").read_text(encoding="utf-8")
    llm_src = (JS_DIR / "metrics-report-llm.js").read_text(encoding="utf-8")

    assert len(helpers_src.splitlines()) <= 350
    assert len(llm_src.splitlines()) <= 600

    for src in (helpers_src, llm_src):
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval("):
            assert forbidden not in src

    expected_helpers = (
        "_buildLlmSegmentedSwitch",
        "_computeLlmChartGeometry",
        "_appendLlmStackedBars",
        "_appendLlmRightAxisAndGuard",
        "_buildLlmModelChips",
        "_wireLlmCrosshair",
    )
    for fn_name in expected_helpers:
        assert len(_extract_js_function_lines(helpers_src, fn_name)) >= 5

    activity_lines = _extract_js_function_lines(llm_src, "_buildLlmActivityChartCard")
    models_lines = _extract_js_function_lines(llm_src, "_buildLlmModelsTimelineCard")
    assert len(activity_lines) <= 95, f"_buildLlmActivityChartCard too long ({len(activity_lines)})"
    assert len(models_lines) <= 70, f"_buildLlmModelsTimelineCard too long ({len(models_lines)})"

    activity_body = "\n".join(activity_lines)
    models_body = "\n".join(models_lines)
    for helper in (
        "_computeLlmChartGeometry",
        "_appendLlmStackedBars",
        "_appendLlmRightAxisAndGuard",
        "_wireLlmCrosshair",
    ):
        assert f"{helper}(" in activity_body
    for helper in (
        "_computeLlmChartGeometry",
        "_appendLlmStackedBars",
        "_buildLlmModelChips",
        "_wireLlmCrosshair",
    ):
        assert f"{helper}(" in models_body


def test_llm_charts_render_switches_stacked_bars_guard_and_crosshair_in_node_vm(
    tmp_path: Path,
) -> None:
    """Refactored LLM chart builders preserve switches, stacked bars, guard line, and crosshair."""
    node_bin = find_node_binary()
    bundle_file = tmp_path / "app.js"
    bundle_file.write_text(read_bundled_js(STATIC_DIR), encoding="utf-8")
    subprocess.run([node_bin, "--check", str(bundle_file)], check=True, timeout=15)

    quota_src = (JS_DIR / "metrics-report-llm-quota.js").read_text(encoding="utf-8")
    helpers_src = (JS_DIR / "metrics-report-llm-helpers.js").read_text(encoding="utf-8")
    llm_src = (JS_DIR / "metrics-report-llm.js").read_text(encoding="utf-8")
    combined_src = "\n".join((quota_src, helpers_src, llm_src))

    harness = r"""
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
    focus: () => {},
  };
  return node;
}

function collectNodes(root, predicate, out = []) {
  if (predicate(root)) out.push(root);
  for (const child of root.children || []) collectNodes(child, predicate, out);
  return out;
}

const tooltips = [];
const state = {
  metricsLlmMetricMode: "tokens",
  metricsLlmOverlayMode: "cpu",
  latestMetrics: { cpu: { cpu_count: 8 } },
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
  { ts: 1000, bucket_start_ts: 1000, load_1m: 2.0, cpu_temp_c: 54.0 },
  { ts: 1060, bucket_start_ts: 1060, load_1m: 4.0, cpu_temp_c: 78.0 },
];
const llmPayload = {
  resolution_sec: 60,
  total_turns: 5,
  total_tokens: 15000,
  models: [
    {
      model: "gemini-2.5-pro", provider: "gemini",
      share_pct: 60.0, turns: 3, total_tokens: 9000, output_tokens: 2000,
    },
    {
      model: "claude-sonnet", provider: "claude",
      share_pct: 40.0, turns: 2, total_tokens: 6000, output_tokens: 1500,
    },
  ],
  buckets: [
    {
      ts: 1000,
      bucket_start_ts: 1000,
      turns: 2,
      total_tokens: 6000,
      by_provider: { gemini: { turns: 2, total_tokens: 6000 } },
      by_model: { "gemini-2.5-pro": { turns: 2, total_tokens: 6000 } },
    },
    {
      ts: 1060,
      bucket_start_ts: 1060,
      turns: 3,
      total_tokens: 9000,
      by_provider: {
        gemini: { turns: 1, total_tokens: 3000 },
        claude: { turns: 2, total_tokens: 6000 },
      },
      by_model: {
        "gemini-2.5-pro": { turns: 1, total_tokens: 3000 },
        "claude-sonnet": { turns: 2, total_tokens: 6000 },
      },
    },
  ],
};

const chartControllers = [];
const hoverEvents = [];
const { container } = sandbox.__exports.buildMetricsLlmChartsSection({
  historyPoints,
  historyResolutionSec: 60,
  windowKey: "24h",
  llmPayload,
  llmError: null,
  setHoverIndex: (idx) => hoverEvents.push(idx),
  chartControllers,
});

const isRefline = (n) => n.tagName === "line" && n.classList.contains("metrics-chart-refline");
const isLlmBar = (n) => n.tagName === "rect" && n.classList.contains("metrics-llm-bar");
const cpuGuardLines = collectNodes(container, isRefline);
const activityCard = container.children.find((c) => c.id === "metrics-llm-activity-card");
const modelsCard = container.children.find((c) => c.id === "metrics-llm-models-card");
const activityBars = collectNodes(activityCard, isLlmBar);
const modelBars = collectNodes(modelsCard, isLlmBar);
const modelChips = collectNodes(modelsCard, (n) => n.classList.contains("metrics-llm-model-chip"));
const initialTooltipCount = tooltips.length;

// Exercise crosshair controllers across both charts
chartControllers.forEach((ctrl) => ctrl.setCrosshair(1));
const visibleCrosshairsOnHover = collectNodes(
  container,
  (n) => n.classList.contains("metrics-chart-crosshair") && !n.classList.contains("hidden")
).length;
chartControllers.forEach((ctrl) => ctrl.setCrosshair(null));
const visibleCrosshairsAfterClear = collectNodes(
  container,
  (n) => n.classList.contains("metrics-chart-crosshair") && !n.classList.contains("hidden")
).length;

// Click Temp overlay switch and Turns metric switch
const tempBtn = collectNodes(container, (n) => n.getAttribute("data-llm-overlay") === "temp")[0];
tempBtn.click();
const turnsBtn = collectNodes(container, (n) => n.getAttribute("data-llm-metric") === "turns")[0];
turnsBtn.click();

const tempGuardLines = collectNodes(container, isRefline);
const tempGuardTexts = collectNodes(container, (n) => n.textContent === "75°C guard");
const activeTurnsBtn = collectNodes(
  container,
  (n) => n.getAttribute("data-llm-metric") === "turns"
)[0];

console.log(JSON.stringify({
  cpuGuardCount: cpuGuardLines.length,
  activityBarCount: activityBars.length,
  modelBarCount: modelBars.length,
  modelChipCount: modelChips.length,
  initialTooltipCount,
  controllerCount: chartControllers.length,
  visibleCrosshairsOnHover,
  visibleCrosshairsAfterClear,
  tempGuardCount: tempGuardLines.length,
  tempGuardLabelCount: tempGuardTexts.length,
  metricModeAfterClick: state.metricsLlmMetricMode,
  overlayModeAfterClick: state.metricsLlmOverlayMode,
  turnsPressed: activeTurnsBtn.getAttribute("aria-pressed"),
}));
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=combined_src,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = json.loads(proc.stdout)
    assert result == {
        "cpuGuardCount": 0,
        "activityBarCount": 3,
        "modelBarCount": 3,
        "modelChipCount": 2,
        "initialTooltipCount": 2,
        "controllerCount": 2,
        "visibleCrosshairsOnHover": 2,
        "visibleCrosshairsAfterClear": 0,
        "tempGuardCount": 1,
        "tempGuardLabelCount": 1,
        "metricModeAfterClick": "turns",
        "overlayModeAfterClick": "temp",
        "turnsPressed": "true",
    }
