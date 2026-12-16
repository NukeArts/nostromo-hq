"""QA GÖDEL Check adversarial regression tests for TKT-0024.

Probes unstated invariants, boundary paradoxes, and mocked-away lifecycle risks
outside the Developer's own tests:
1. Strict SVG DOM (read-only SVGAnimatedString className) + real clearNode/dark-tooltip
   teardown across live polling refreshes (prevents detached zombie tooltips).
2. Exhaustive IEEE 754 threshold parity across 1..128 cores, razor-thin boundaries,
   negative-zero/non-finite/non-function fallbacks, and unclamped true overload readings.
3. Ring-buffer immutability, exact FIFO eviction boundaries (len 23 -> 24 -> 25 -> 26),
   corrupt-array scrubbing, and partial-subsystem outage resilience.
4. Strict SVG path grammar, monotonic x-coordinates, viewBox containment, and sub-0.01
   idle micro-jitter floor damping across 12 degenerate/extreme series.
5. Full-file Node syntax check, CSS border-box 32px == 28px+2px+2px exact fit,
   mobile single-column collapse, sibling card non-regression (including unavailable cgroup),
   and automatic content-hash static cache busting.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_index_html_path,
)
from tests._test_helpers import find_node_binary as _find_node_binary

SVG_CMD_RE = re.compile(r"([MLZ])(?:\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?))?")


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _extract_js_function(js: str, fn_name: str) -> str:
    marker = f"function {fn_name}("
    start = js.index(marker)
    brace_start = js.index("{", start)
    depth = 0
    for idx in range(brace_start, len(js)):
        ch = js[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js[start : idx + 1]
    raise AssertionError(f"Unbalanced braces in JS function {fn_name}")


def _extract_js_const(js: str, const_name: str) -> str:
    pattern = re.compile(rf"^\s*const\s+{re.escape(const_name)}\s*=\s*[^;]+;", re.MULTILINE)
    match = pattern.search(js)
    assert match, f"JS constant not found: {const_name}"
    return match.group(0).strip()


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def _run_node_json(script: str) -> dict:
    node_bin = _find_node_binary()
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def _extract_cpu_and_tooltip_runtime(js: str) -> str:
    consts = "\n".join(
        _extract_js_const(js, name)
        for name in (
            "MAX_CPU_SPARKLINE_POINTS",
            "CPU_SPARKLINE_WIDTH",
            "CPU_SPARKLINE_HEIGHT",
            "CPU_SPARKLINE_TOP_PAD",
            "CPU_SPARKLINE_BOTTOM_Y",
            "SVG_NS",
        )
    )
    fns = "\n\n".join(
        _extract_js_function(js, name)
        for name in (
            "hasTooltipTimers",
            "clearTooltipTimers",
            "ensureDarkTooltipElement",
            "hideDarkTooltip",
            "positionDarkTooltip",
            "showDarkTooltip",
            "findTooltipTrigger",
            "setCustomTooltip",
            "clearNode",
            "replaceNodeChildren",
            "progressLevel",
            "cpuProgressLevel",
            "sanitizeCpuLoadSample",
            "computeCpuUtilizationPercent",
            "formatCoreCount",
            "recordCpuLoadHistory",
            "buildCpuSparklineGeometry",
            "createCpuSparkline",
            "createProgressBar",
            "createDetailRow",
            "buildPerCoreCpuStrip",
            "buildCpuMetricCard",
            "buildMemoryMetricCard",
            "buildDiskMetricCard",
            "buildPowerProfileBlock",
            "buildAgentBudgetCard",
            "buildThermalMetricCard",
            "buildHostMetaStrip",
            "renderMetrics",
        )
    )
    return f"{consts}\n\n{fns}"


def test_godel_probe1_strict_svg_dom_and_live_polling_tooltip_teardown(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Real SVGAnimatedString read-only className + clearNode tooltip cleanup."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    runtime = _extract_cpu_and_tooltip_runtime(js)

    script = f"""
class StrictClassList {{
  constructor(node) {{
    this.node = node;
  }}
  _tokens() {{
    const raw = this.node.attributes.class || "";
    return raw.split(/\\s+/).filter(Boolean);
  }}
  _write(tokens) {{
    this.node.attributes.class = Array.from(new Set(tokens)).join(" ");
  }}
  add(...tokens) {{
    this._write([...this._tokens(), ...tokens]);
  }}
  remove(...tokens) {{
    const drop = new Set(tokens);
    this._write(this._tokens().filter((t) => !drop.has(t)));
  }}
  contains(token) {{
    return this._tokens().includes(token);
  }}
}}

class StrictDomNode {{
  constructor(tag, namespaceURI = null) {{
    this.tagName = tag;
    this.namespaceURI = namespaceURI;
    this.nodeType = 1;
    this.id = "";
    this.textContent = "";
    this.attributes = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.isConnected = false;
    this.classList = new StrictClassList(this);
  }}
  get firstChild() {{
    return this.children.length > 0 ? this.children[0] : null;
  }}
  get className() {{
    if (this.namespaceURI === "http://www.w3.org/2000/svg") {{
      return {{ baseVal: this.attributes.class || "" }};
    }}
    return this.attributes.class || "";
  }}
  set className(val) {{
    if (this.namespaceURI === "http://www.w3.org/2000/svg") {{
      throw new TypeError("SVGElement.className is read-only (SVGAnimatedString)");
    }}
    this.attributes.class = String(val);
  }}
  setAttribute(k, v) {{
    this.attributes[k] = String(v);
  }}
  getAttribute(k) {{
    return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null;
  }}
  removeAttribute(k) {{
    delete this.attributes[k];
  }}
  _setConnected(flag) {{
    this.isConnected = flag;
    for (const c of this.children) c._setConnected(flag);
  }}
  appendChild(child) {{
    child.parentNode = this;
    child.parentElement = this;
    child._setConnected(this.isConnected);
    this.children.push(child);
    return child;
  }}
  removeChild(child) {{
    const idx = this.children.indexOf(child);
    if (idx >= 0) {{
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      child._setConnected(false);
    }}
    return child;
  }}
  getBoundingClientRect() {{
    return {{ top: 120, bottom: 152, left: 40, right: 340, width: 300, height: 32 }};
  }}
}}

const bodyNode = new StrictDomNode("body");
bodyNode.isConnected = true;

const tooltipEl = new StrictDomNode("div");
tooltipEl.id = "nostromo-tooltip";
tooltipEl.className = "nostromo-tooltip hidden";
tooltipEl.setAttribute("role", "tooltip");
bodyNode.appendChild(tooltipEl);

const document = {{
  body: bodyNode,
  createElement(tag) {{
    return new StrictDomNode(tag, null);
  }},
  createElementNS(ns, tag) {{
    return new StrictDomNode(tag, ns);
  }},
  getElementById(id) {{
    return id === "nostromo-tooltip" ? tooltipEl : null;
  }},
}};

const window = {{ innerWidth: 1440, innerHeight: 900 }};

function el(tag, className = "", text = null) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}}

function collectorStatusMeta(status) {{
  return {{ label: status || "OK", variant: "badge-ok" }};
}}
function setBadge(node, label, variant) {{
  node.textContent = label;
  node.className = variant;
}}
function setNotice() {{}}
function formatPercent(val) {{
  return val === null || val === undefined ? "N/A" : `${{Number(val).toFixed(1)}}%`;
}}
function formatBytes(val) {{
  return `${{val}} B`;
}}

let activeTooltipEl = null;
let activeTooltipTrigger = null;
let pendingTooltipTrigger = null;
let tooltipShowTimer = null;
let tooltipHideTimer = null;
let tooltipLastClosedAt = 0;

const els = {{
  metricsStatusBadge: el("span"),
  metricsSource: el("span"),
  metricsNotice: el("div"),
  metricsBody: el("div"),
}};
bodyNode.appendChild(els.metricsBody);

const state = {{ cpuLoadHistory: [] }};

{runtime}

function walk(node, acc = []) {{
  acc.push(node);
  for (const child of node.children) walk(child, acc);
  return acc;
}}

function payload(load1, load5, load15, cores, cgAvailable = true, cgPct = 30) {{
  return {{
    status: "ok",
    source: "host-pulse",
    error: null,
    cpu: {{
      load_1m: load1,
      load_5m: load5,
      load_15m: load15,
      running_tasks: 2,
      total_tasks: 350,
      cpu_count: cores,
    }},
    memory: {{
      used_percent: 45,
      used_bytes: 450,
      total_bytes: 1000,
      available_bytes: 550,
      free_bytes: 200,
    }},
    disk: {{
      mount: "/",
      used_percent: 55,
      used_bytes: 550,
      total_bytes: 1000,
      free_bytes: 450,
    }},
    cgroup: {{
      available: cgAvailable,
      path: cgAvailable ? "/sys/fs/cgroup/qa" : null,
      memory_current_bytes: cgAvailable ? 300 : null,
      memory_max_bytes: cgAvailable ? 1000 : null,
      memory_high_bytes: cgAvailable ? 900 : null,
      memory_used_percent: cgPct,
      cpu_max_cores: cgAvailable ? 4.0 : null,
      pids_current: cgAvailable ? 10 : null,
      pids_max: cgAvailable ? 128 : null,
    }},
  }};
}}

// Render 1: must construct SVG without touching read-only SVGElement.className
renderMetrics(payload(0.68, 0.55, 0.45, 6, false, null));
const cpuCard1 = els.metricsBody.children[0].children[0];
const cgCard1 = els.metricsBody.children[0].children[3];
const frame1 = walk(cpuCard1).find((n) => n.classList.contains("cpu-sparkline-frame"));
const svg1 = walk(cpuCard1).find((n) => n.tagName === "svg");
const line1 = walk(cpuCard1).find((n) => n.classList.contains("cpu-sparkline-line"));

// Simulate hovering child <path> inside SVG -> findTooltipTrigger climbs to frame1
const resolvedTrigger = findTooltipTrigger(line1);
showDarkTooltip(resolvedTrigger);
const tooltipWhileHovering = {{
  hidden: tooltipEl.classList.contains("hidden"),
  text: tooltipEl.textContent,
  triggerMatchesFrame: resolvedTrigger === frame1,
}};

// Render 2 (live poll refresh): real clearNode(els.metricsBody) must dismiss tooltip cleanly
renderMetrics(payload(4.8, 2.0, 1.0, 6, true, null));
const tooltipAfterRefresh = {{
  hidden: tooltipEl.classList.contains("hidden"),
  text: tooltipEl.textContent,
  activeCleared: activeTooltipTrigger === null,
  oldFrameDisconnected: frame1.isConnected === false,
}};

const cgNodes2 = walk(els.metricsBody.children[0].children[3]);
const cgProgressCountWhenNullPct = cgNodes2.filter(
  (n) => n.getAttribute("role") === "progressbar"
).length;

console.log(JSON.stringify({{
  svgClassAttr: svg1.getAttribute("class"),
  cgUnavailableText: walk(cgCard1).map((n) => n.textContent).join(" "),
  tooltipWhileHovering,
  tooltipAfterRefresh,
  cgProgressCountWhenNullPct,
}}));
"""
    res = _run_node_json(script)

    assert res["svgClassAttr"] == "cpu-sparkline-svg"
    assert "not available" in res["cgUnavailableText"]
    assert res["tooltipWhileHovering"]["triggerMatchesFrame"] is True
    assert res["tooltipWhileHovering"]["hidden"] is False
    assert "3/24 samples" in res["tooltipWhileHovering"]["text"]
    assert res["tooltipWhileHovering"]["text"].startswith("CPU 1m load trend")
    assert res["tooltipAfterRefresh"] == {
        "hidden": True,
        "text": "",
        "activeCleared": True,
        "oldFrameDisconnected": True,
    }
    assert res["cgProgressCountWhenNullPct"] == 0


def test_godel_probe2_ieee754_threshold_parity_and_extreme_coercion_boundaries(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: 1..128 core IEEE 754 exact thresholds, -0, huge spikes, bad resolvers."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    runtime = _extract_cpu_and_tooltip_runtime(js)

    script = f"""
class MinNode {{
  constructor(tag) {{
    this.tagName = tag;
    this.className = "";
    this.attributes = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
  }}
  setAttribute(k, v) {{ this.attributes[k] = String(v); }}
  getAttribute(k) {{ return this.attributes[k] ?? null; }}
  appendChild(c) {{ this.children.push(c); return c; }}
}}
const document = {{ createElement: (t) => new MinNode(t) }};
function el(tag, className = "") {{
  const n = document.createElement(tag);
  if (className) n.className = className;
  return n;
}}
let activeTooltipEl = null;
let activeTooltipTrigger = null;
let pendingTooltipTrigger = null;
let tooltipShowTimer = null;
let tooltipHideTimer = null;
let tooltipLastClosedAt = 0;

{runtime}

const misclassified = [];
for (let cores = 1; cores <= 128; cores += 1) {{
  for (const targetPct of [70, 90]) {{
    const exactLoad = (targetPct * cores) / 100;
    const pct = computeCpuUtilizationPercent(exactLoad, cores);
    const level = cpuProgressLevel(pct);
    if (level !== "level-warn") {{
      misclassified.push({{ cores, targetPct, exactLoad, pct, level }});
    }}
  }}
}}

const barInf = createProgressBar(Infinity, "inf", cpuProgressLevel);
const barNegInf = createProgressBar(-Infinity, "neginf", cpuProgressLevel);
const barBadResolver = createProgressBar(80, "bad-resolver", null);
const barOverload = createProgressBar(
  computeCpuUtilizationPercent(1000, 1),
  "overload",
  cpuProgressLevel,
);

console.log(JSON.stringify({{
  misclassified,
  razorEdges: {{
    below70: cpuProgressLevel(69.9999),
    at70: cpuProgressLevel(70.0),
    at90: cpuProgressLevel(90.0),
    above90: cpuProgressLevel(90.0001),
    negZero: cpuProgressLevel(-0),
    negInf: cpuProgressLevel(-Infinity),
    posInf: cpuProgressLevel(Infinity),
  }},
  utilEdges: {{
    negZeroLoad: Object.is(computeCpuUtilizationPercent(-0, 6), 0),
    negInfLoad: computeCpuUtilizationPercent(-Infinity, 6),
    infCores: computeCpuUtilizationPercent(2.0, Infinity),
    minValue: computeCpuUtilizationPercent(Number.MIN_VALUE, 6),
    emptyStrings: computeCpuUtilizationPercent("", ""),
    undefInputs: computeCpuUtilizationPercent(undefined, undefined),
    hugeSpike: computeCpuUtilizationPercent(1000.0, 1),
  }},
  barChecks: {{
    infWidth: barInf.children[0].style.width,
    infNow: barInf.getAttribute("aria-valuenow"),
    negInfWidth: barNegInf.children[0].style.width,
    badResolverClass: barBadResolver.children[0].className,
    overloadClass: barOverload.children[0].className,
    overloadWidth: barOverload.children[0].style.width,
  }},
}}));
"""
    res = _run_node_json(script)

    assert res["misclassified"] == []
    assert res["razorEdges"] == {
        "below70": "",
        "at70": "level-warn",
        "at90": "level-warn",
        "above90": "level-danger",
        "negZero": "",
        "negInf": "",
        "posInf": "",
    }
    assert res["utilEdges"]["negZeroLoad"] is True
    assert res["utilEdges"]["negInfLoad"] == 0
    assert res["utilEdges"]["infCores"] == 0
    assert 0 <= res["utilEdges"]["minValue"] < 1e-10
    assert res["utilEdges"]["emptyStrings"] == 0
    assert res["utilEdges"]["undefInputs"] == 0
    assert res["utilEdges"]["hugeSpike"] == 100
    assert res["barChecks"] == {
        "infWidth": "0%",
        "infNow": "0",
        "negInfWidth": "0%",
        "badResolverClass": "progress-fill level-warn",
        "overloadClass": "progress-fill level-danger",
        "overloadWidth": "100%",
    }


def test_godel_probe3_ring_buffer_immutability_exact_fifo_and_partial_outages(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Pure transitions, corrupt history scrub, exact 23->24->25->26 FIFO."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    runtime = _extract_cpu_and_tooltip_runtime(js)

    script = f"""
let activeTooltipEl = null;
let activeTooltipTrigger = null;
let pendingTooltipTrigger = null;
let tooltipShowTimer = null;
let tooltipHideTimer = null;
let tooltipLastClosedAt = 0;
{runtime}

// 1. Immutability: original array must never be mutated
const original = [0.1, 0.2, 0.3];
const originalSnapshot = [...original];
const updated = recordCpuLoadHistory(original, {{ load_1m: 0.4, load_5m: 0.2, load_15m: 0.1 }});

// 2. Corrupt input history scrubbing & oversized pre-existing history capping
const corruptIn = [NaN, -5, Infinity, -Infinity, "bad", null, undefined, 0.25, 0.5];
const scrubbed = recordCpuLoadHistory(corruptIn, null);
const oversized = Array.from({{ length: 40 }}, (_, i) => i + 1);
const cappedNoCpu = recordCpuLoadHistory(oversized, null);

// 3. Exact FIFO eviction boundary starting from empty seed [101, 102, 103]
let h = recordCpuLoadHistory([], {{ load_15m: 101, load_5m: 102, load_1m: 103 }});
// Push 21 polls -> length reaches exactly 24 (101 still at index 0)
for (let i = 1; i <= 21; i += 1) {{
  h = recordCpuLoadHistory(h, {{ load_1m: 200 + i, load_5m: 1, load_15m: 1 }});
}}
const atExact24 = {{ len: h.length, first: h[0], last: h[h.length - 1] }};

// Interleave malformed polls at capacity 24: must not evict valid samples!
h = recordCpuLoadHistory(h, null);
h = recordCpuLoadHistory(h, undefined);
h = recordCpuLoadHistory(h, {{ load_1m: null }});
h = recordCpuLoadHistory(h, {{ load_1m: "" }});
h = recordCpuLoadHistory(h, {{ load_1m: NaN }});
h = recordCpuLoadHistory(h, {{ load_1m: Infinity }});
const afterBadAt24 = {{ len: h.length, first: h[0], last: h[h.length - 1] }};

// 22nd poll -> evicts 101, first becomes 102
h = recordCpuLoadHistory(h, {{ load_1m: 301 }});
const afterEvict1 = {{ len: h.length, first: h[0], last: h[h.length - 1] }};

// 23rd poll -> evicts 102, first becomes 103
h = recordCpuLoadHistory(h, {{ load_1m: 302 }});
const afterEvict2 = {{ len: h.length, first: h[0], last: h[h.length - 1] }};

// 24th poll -> evicts 103, first becomes 201
h = recordCpuLoadHistory(h, {{ load_1m: 303 }});
const afterEvict3 = {{ len: h.length, first: h[0], last: h[h.length - 1] }};

console.log(JSON.stringify({{
  originalUnchanged: JSON.stringify(original) === JSON.stringify(originalSnapshot),
  updated,
  scrubbed,
  cappedNoCpuLen: cappedNoCpu.length,
  cappedNoCpuFirst: cappedNoCpu[0],
  cappedNoCpuLast: cappedNoCpu[cappedNoCpu.length - 1],
  atExact24,
  afterBadAt24,
  afterEvict1,
  afterEvict2,
  afterEvict3,
}}));
"""
    res = _run_node_json(script)

    assert res["originalUnchanged"] is True
    assert res["updated"] == [0.1, 0.2, 0.3, 0.4]
    assert res["scrubbed"] == [0.25, 0.5]
    assert res["cappedNoCpuLen"] == 24
    assert res["cappedNoCpuFirst"] == 17
    assert res["cappedNoCpuLast"] == 40
    assert res["atExact24"] == {"len": 24, "first": 101, "last": 221}
    assert res["afterBadAt24"] == {"len": 24, "first": 101, "last": 221}
    assert res["afterEvict1"] == {"len": 24, "first": 102, "last": 301}
    assert res["afterEvict2"] == {"len": 24, "first": 103, "last": 302}
    assert res["afterEvict3"] == {"len": 24, "first": 201, "last": 303}


def test_godel_probe4_strict_svg_path_grammar_and_micro_jitter_damping(tmp_path: Path) -> None:
    """GÖDEL Probe 4: Strict SVG path grammar, monotonic X, viewBox bounds, micro-jitter floor."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    runtime = _extract_cpu_and_tooltip_runtime(js)

    script = f"""
let activeTooltipEl = null;
let activeTooltipTrigger = null;
let pendingTooltipTrigger = null;
let tooltipShowTimer = null;
let tooltipHideTimer = null;
let tooltipLastClosedAt = 0;
{runtime}

const sawtooth24 = Array.from({{ length: 24 }}, (_, i) => (i % 2 === 0 ? 0.2 : 3.8));
const zeros24 = Array.from({{ length: 24 }}, () => 0);

const cases = {{
  zeros3: buildCpuSparklineGeometry([0, 0, 0]),
  zeros24: buildCpuSparklineGeometry(zeros24),
  flatSmall: buildCpuSparklineGeometry([0.01, 0.01, 0.01]),
  flatHigh: buildCpuSparklineGeometry([100, 100, 100]),
  microJitter: buildCpuSparklineGeometry([0.001, 0.003, 0.002]),
  singleZero: buildCpuSparklineGeometry([0]),
  singleVal: buildCpuSparklineGeometry([2.5]),
  nullInput: buildCpuSparklineGeometry(null),
  undefInput: buildCpuSparklineGeometry(undefined),
  fallingCliff: buildCpuSparklineGeometry([24.0, 0.0, 0.0]),
  sawtooth24: buildCpuSparklineGeometry(sawtooth24),
  extremeSpike: buildCpuSparklineGeometry([0.1, 0.2, 500.0]),
}};

console.log(JSON.stringify(cases));
"""
    res = _run_node_json(script)

    for name, geom in res.items():
        line_path: str = geom["linePath"]
        area_path: str = geom["areaPath"]

        # Strict grammar check: linePath must be 1 M followed by >=1 L commands, nothing else
        line_tokens = SVG_CMD_RE.findall(line_path)
        reconstructed_line = " ".join(
            f"{cmd} {x} {y}" if cmd != "Z" else "Z" for cmd, x, y in line_tokens
        )
        assert reconstructed_line == line_path, f"Malformed SVG linePath for {name}: {line_path}"
        assert line_tokens[0][0] == "M"
        assert all(cmd == "L" for cmd, _, _ in line_tokens[1:])

        xs = [float(x) for _, x, _ in line_tokens]
        ys = [float(y) for _, _, y in line_tokens]
        assert all(math.isfinite(x) and 0.0 <= x <= 120.0 for x in xs), f"x bounds failed: {name}"
        assert all(math.isfinite(y) and 4.0 <= y <= 25.0 for y in ys), f"y bounds failed: {name}"
        assert xs[0] == 0.0 and xs[-1] == 120.0
        assert all(xs[i] < xs[i + 1] for i in range(len(xs) - 1)), f"x not monotonic: {name}"

        # Strict grammar check: areaPath starts with linePath and closes at y=28.00 -> x=0.00 -> Z
        assert area_path == f"{line_path} L 120.00 28.00 L 0.00 28.00 Z", (
            f"Unexpected areaPath closure for {name}: {area_path}"
        )

    # Sub-0.01 micro-jitter is damped by the 0.01 yMax floor (peak 0.003 => ratio 0.3 => y=18.7)
    assert res["microJitter"]["yMax"] == 0.01
    assert all(pt["y"] >= 18.0 for pt in res["microJitter"]["points"])
    # Falling cliff starts at y=4.0 and drops cleanly to bottom y=25.0
    assert res["fallingCliff"]["points"][0]["y"] == 4.0
    assert res["fallingCliff"]["points"][-1]["y"] == 25.0
    # Extreme spike keeps true unclamped peak=500.0 while staying inside safe y>=4.0
    assert res["extremeSpike"]["peak"] == 500.0
    assert res["extremeSpike"]["points"][-1]["y"] == 4.0


def test_godel_probe5_full_js_syntax_css_box_model_and_zero_stale_versions(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Full app.js syntax, 32px==28px+border+padding fit, mobile & hash parity."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # 1. Full app.js syntax check via Node (covers entire IIFE, not just extracted helpers)
    node_bin = _find_node_binary()
    js_path = tmp_path / "app.js"
    js_path.write_text(js, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, "--check", str(js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Full app.js syntax error:\n{proc.stderr}"

    # 2. Exact border-box math: 32px frame - 2px vertical border - 2px vertical padding = 28px SVG
    assert "box-sizing: border-box;" in css
    frame_block = _extract_css_rule_block(css, ".cpu-sparkline-frame")
    svg_block = _extract_css_rule_block(css, ".cpu-sparkline-svg")
    frame_h = int(re.search(r"height:\s*(\d+)px;", frame_block).group(1))
    svg_h = int(re.search(r"height:\s*(\d+)px;", svg_block).group(1))
    pad_match = re.search(r"padding:\s*(\d+)px\s+(\d+)px;", frame_block)
    border_match = re.search(r"border:\s*(\d+)px\s+solid", frame_block)
    assert pad_match and border_match
    pad_v = int(pad_match.group(1))
    border_v = int(border_match.group(1))
    assert frame_h - (2 * pad_v) - (2 * border_v) == svg_h == 28

    # 3. Mobile collapse (<= 640px) keeps single-column .metrics-grid and .metric-card min-width: 0
    card_block = _extract_css_rule_block(css, ".metric-card")
    assert "min-width: 0;" in card_block
    mobile_match = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{(.*)\}\s*$", css, re.DOTALL)
    assert mobile_match is not None
    assert ".metrics-grid" in mobile_match.group(1)
    assert "grid-template-columns: minmax(0, 1fr);" in mobile_match.group(1)

    # 4. Served HTML injects 8-char SHA-256 content hashes and source index.html stays clean
    css_hash = hashlib.sha256(css.encode("utf-8")).hexdigest()[:8]
    js_hash = hashlib.sha256(js.encode("utf-8")).hexdigest()[:8]
    assert f"/static/styles.css?v={css_hash}" in html
    assert f"/static/app.js?v={js_hash}" in html
    index_on_disk = materialized_index_html_path()
    assert "?v=" not in index_on_disk.read_text(encoding="utf-8")
