"""Tests for TKT-0024: CPU Load utilization bar and live mini SVG sparkline."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


def _find_node_binary() -> str:
    """Locate a local Node.js runtime (system PATH or Playwright's bundled driver)."""
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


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


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def _relative_luminance_rgb(rgb: tuple[float, float, float]) -> float:
    channels = []
    for raw in rgb:
        srgb = raw / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio_hex(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance_rgb(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance_rgb(_hex_to_rgb(bg_hex))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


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


def _extract_cpu_helpers(js: str) -> str:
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
            "setCustomTooltip",
            "renderMetrics",
        )
    )
    return f"{consts}\n\n{fns}"


def test_static_v12_parity_cache_hygiene_and_safe_dom_invariants(tmp_path: Path) -> None:
    """AC-4, AC-5: index.html uses content-hash assets, no-cache headers & zero innerHTML."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    parser = _AssetParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200
        assert r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert versioned == f"{plain}?v={hashlib.sha256(r_plain.content).hexdigest()[:8]}"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert r_ver.content == r_plain.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    assert css.count("{") == css.count("}") and css.count("{") > 0
    assert re.search(r"https?://", css) is None
    assert re.search(r"https?://", js) is None

    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "document.writeln",
        "DOMParser",
        "createContextualFragment",
        "new Function",
        "srcdoc",
    ):
        assert sink not in js, f"Forbidden sink {sink!r} found in app.js"


def test_cpu_sparkline_css_tokens_fixed_dimensions_and_wcag_aa_contrast(tmp_path: Path) -> None:
    """AC-5 & DES-4..DES-7: Fixed frame height, semantic stroke tokens, and WCAG AA contrast."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    root_block = _extract_css_rule_block(css, ":root")
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_block))

    bg_card = tokens["--bg-card"]
    bg_input = tokens["--bg-input"]
    text_primary = tokens["--text-primary"]
    text_secondary = tokens["--text-secondary"]
    text_muted = tokens["--text-muted"]
    accent = tokens["--accent"]

    # Text contrast inside CPU Load card (>= 4.5:1 WCAG AA against --bg-card)
    assert _contrast_ratio_hex(text_primary, bg_card) >= 4.5
    assert _contrast_ratio_hex(text_secondary, bg_card) >= 4.5
    assert _contrast_ratio_hex(text_muted, bg_card) >= 4.5

    # Sparkline stroke contrast against recessed --bg-input frame (>= 4.5:1 WCAG AA)
    frame_block = _extract_css_rule_block(css, ".cpu-sparkline-frame")
    warn_block = _extract_css_rule_block(css, ".cpu-sparkline-frame.level-warn")
    danger_block = _extract_css_rule_block(css, ".cpu-sparkline-frame.level-danger")
    svg_block = _extract_css_rule_block(css, ".cpu-sparkline-svg")
    caption_block = _extract_css_rule_block(css, ".cpu-sparkline-caption")
    focus_block = _extract_css_rule_block(css, ".cpu-sparkline-frame:focus-visible")
    cue_block = _extract_css_rule_block(css, ".metric-detail-row.cpu-load-cue-row span:last-child")

    assert "height: 32px;" in frame_block
    assert "padding: 1px 4px;" in frame_block
    assert "background-color: var(--bg-input);" in frame_block
    assert "overflow: hidden;" in frame_block
    assert "--sparkline-stroke: var(--accent);" in frame_block
    assert "--sparkline-stroke: #eab308;" in warn_block
    assert "--sparkline-stroke: #ef4444;" in danger_block
    assert "height: 28px;" in svg_block
    assert "width: 100%;" in svg_block
    assert "display: block;" in svg_block
    assert "white-space: nowrap;" in caption_block
    assert "outline: 2px solid var(--accent);" in focus_block
    assert "color: var(--text-muted);" in cue_block

    assert _contrast_ratio_hex(accent, bg_input) >= 4.5
    assert _contrast_ratio_hex("#eab308", bg_input) >= 4.5
    assert _contrast_ratio_hex("#ef4444", bg_input) >= 4.5


def test_cpu_utilization_clamping_thresholds_and_ring_buffer_logic(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-3: Clamping, CPU vs sibling thresholds, core label, and 24-point buffer."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    helpers = _extract_cpu_helpers(js)

    script = f"""
{helpers}

const utilCases = {{
  normal: computeCpuUtilizationPercent(0.68, 6),
  zeroLoad: computeCpuUtilizationPercent(0, 6),
  negLoad: computeCpuUtilizationPercent(-1.2, 6),
  zeroCores: computeCpuUtilizationPercent(1.5, 0),
  negCores: computeCpuUtilizationPercent(1.5, -4),
  nanLoad: computeCpuUtilizationPercent(NaN, 6),
  infLoad: computeCpuUtilizationPercent(Infinity, 6),
  nullLoad: computeCpuUtilizationPercent(null, 6),
  spikeClamped: computeCpuUtilizationPercent(24.0, 6),
  exact70: computeCpuUtilizationPercent(4.2, 6),
  exact90: computeCpuUtilizationPercent(5.4, 6),
}};

const cpuThresholds = {{
  p0: cpuProgressLevel(0),
  p6999: cpuProgressLevel(69.99),
  p70: cpuProgressLevel(70.0),
  p8999: cpuProgressLevel(89.99),
  p90: cpuProgressLevel(90.0),
  p9001: cpuProgressLevel(90.01),
  p100: cpuProgressLevel(100),
  pNaN: cpuProgressLevel(NaN),
}};

const siblingThresholds = {{
  p7499: progressLevel(74.99),
  p75: progressLevel(75.0),
  p8999: progressLevel(89.99),
  p90: progressLevel(90.0),
}};

const coreLabels = {{
  one: formatCoreCount(1),
  six: formatCoreCount(6),
  zero: formatCoreCount(0),
  neg: formatCoreCount(-3),
  nan: formatCoreCount(NaN),
}};

// Ring buffer: seed [load_15m, load_5m, load_1m], then poll 30 times, plus null/NaN resilience
let history = [];
history = recordCpuLoadHistory(history, {{ load_15m: 0.45, load_5m: 0.55, load_1m: 0.65 }});
const afterSeed = [...history];

// Unavailable & non-finite polls must not corrupt or wipe history
const afterNull = recordCpuLoadHistory(history, null);
const afterNaN = recordCpuLoadHistory(
  afterNull,
  {{ load_1m: NaN, load_5m: 0.5, load_15m: 0.4 }},
);
const afterInf = recordCpuLoadHistory(
  afterNaN,
  {{ load_1m: Infinity, load_5m: 0.5, load_15m: 0.4 }},
);

history = afterInf;
for (let i = 1; i <= 30; i += 1) {{
  const sample = Number((i * 0.1).toFixed(2));
  history = recordCpuLoadHistory(history, {{ load_1m: sample, load_5m: 0.5, load_15m: 0.4 }});
}}

const negSanitized = recordCpuLoadHistory([0.5, 0.6, 0.7], {{ load_1m: -2.5 }});

console.log(JSON.stringify({{
  svgNs: SVG_NS,
  maxPoints: MAX_CPU_SPARKLINE_POINTS,
  utilCases,
  cpuThresholds,
  siblingThresholds,
  coreLabels,
  afterSeed,
  afterNull,
  afterNaN,
  afterInf,
  after30Len: history.length,
  after30First: history[0],
  after30Last: history[history.length - 1],
  negSanitized,
}}));
"""
    res = _run_node_json(script)

    assert res["svgNs"] == "http://www.w3.org/2000/svg"
    assert res["maxPoints"] == 24

    assert abs(res["utilCases"]["normal"] - 11.3333333) < 1e-4
    assert res["utilCases"]["zeroLoad"] == 0
    assert res["utilCases"]["negLoad"] == 0
    assert res["utilCases"]["zeroCores"] == 0
    assert res["utilCases"]["negCores"] == 0
    assert res["utilCases"]["nanLoad"] == 0
    assert res["utilCases"]["infLoad"] == 0
    assert res["utilCases"]["nullLoad"] == 0
    assert res["utilCases"]["spikeClamped"] == 100
    assert abs(res["utilCases"]["exact70"] - 70.0) < 1e-9
    assert abs(res["utilCases"]["exact90"] - 90.0) < 1e-9

    assert res["cpuThresholds"] == {
        "p0": "",
        "p6999": "",
        "p70": "level-warn",
        "p8999": "level-warn",
        "p90": "level-warn",
        "p9001": "level-danger",
        "p100": "level-danger",
        "pNaN": "",
    }
    assert res["siblingThresholds"] == {
        "p7499": "",
        "p75": "level-warn",
        "p8999": "level-warn",
        "p90": "level-danger",
    }
    assert res["coreLabels"] == {
        "one": "1 core",
        "six": "6 cores",
        "zero": "0 cores",
        "neg": "0 cores",
        "nan": "0 cores",
    }

    assert res["afterSeed"] == [0.45, 0.55, 0.65]
    assert res["afterNull"] == [0.45, 0.55, 0.65]
    assert res["afterNaN"] == [0.45, 0.55, 0.65]
    assert res["afterInf"] == [0.45, 0.55, 0.65]
    assert res["after30Len"] == 24
    assert res["after30First"] == 0.7
    assert res["after30Last"] == 3.0
    assert res["negSanitized"] == [0.5, 0.6, 0.7, 0]


def test_sparkline_geometry_handles_degenerate_and_spike_series(tmp_path: Path) -> None:
    """AC-4: All-zero, flat, single-point, empty, and spike series produce valid SVG paths."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    helpers = _extract_cpu_helpers(js)

    script = f"""
{helpers}

const cases = {{
  allZero: buildCpuSparklineGeometry([0, 0, 0]),
  flatNonZero: buildCpuSparklineGeometry([1.25, 1.25, 1.25]),
  singlePoint: buildCpuSparklineGeometry([0.8]),
  singleZero: buildCpuSparklineGeometry([0]),
  emptyFallback: buildCpuSparklineGeometry([]),
  rising: buildCpuSparklineGeometry([0.2, 0.8, 2.4]),
  spike: buildCpuSparklineGeometry([0.5, 0.6, 24.0]),
  dirtyInputs: buildCpuSparklineGeometry([NaN, -3, Infinity, 1.5]),
}};

console.log(JSON.stringify(cases));
"""
    res = _run_node_json(script)

    for name, geom in res.items():
        assert "NaN" not in geom["linePath"], f"NaN in linePath for {name}"
        assert "Infinity" not in geom["linePath"], f"Infinity in linePath for {name}"
        assert "NaN" not in geom["areaPath"], f"NaN in areaPath for {name}"
        assert "Infinity" not in geom["areaPath"], f"Infinity in areaPath for {name}"
        assert geom["linePath"].startswith("M "), f"Malformed linePath for {name}"
        assert geom["areaPath"].endswith(" Z"), f"Unclosed areaPath for {name}"
        assert len(geom["points"]) >= 2, f"Expected >= 2 plotted points for {name}"
        assert geom["points"][0]["x"] == 0
        assert geom["points"][-1]["x"] == 120
        for pt in geom["points"]:
            assert 0 <= pt["x"] <= 120, f"x out of viewBox for {name}: {pt}"
            assert 4 <= pt["y"] <= 25, f"y out of safe plot band for {name}: {pt}"

    assert all(pt["y"] == 24.5 for pt in res["allZero"]["points"])
    assert res["allZero"]["peak"] == 0
    assert all(pt["y"] == 8.2 for pt in res["flatNonZero"]["points"])
    assert res["flatNonZero"]["peak"] == 1.25
    assert res["singlePoint"]["points"] == [{"x": 0, "y": 8.2}, {"x": 120, "y": 8.2}]
    assert res["spike"]["peak"] == 24.0
    assert res["spike"]["points"][-1]["y"] == 4.0
    assert res["dirtyInputs"]["peak"] == 1.5


def test_render_metrics_dom_structure_svg_ns_tooltips_and_sibling_non_regression(
    tmp_path: Path,
) -> None:
    """AC-1..AC-5: Full renderMetrics DOM parity, SVG NS, zero native title, and recovery."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    helpers = _extract_cpu_helpers(js)

    script = f"""
class MockClassList {{
  constructor(node) {{
    this.node = node;
  }}
  add(...tokens) {{
    const set = new Set((this.node.className || "").split(/\\s+/).filter(Boolean));
    for (const t of tokens) set.add(t);
    this.node.className = Array.from(set).join(" ");
  }}
  contains(token) {{
    return (this.node.className || "").split(/\\s+/).includes(token);
  }}
}}

class MockNode {{
  constructor(tag, namespaceURI = null) {{
    this.tagName = tag;
    this.namespaceURI = namespaceURI;
    this.className = "";
    this.textContent = "";
    this.attributes = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.classList = new MockClassList(this);
  }}
  setAttribute(k, v) {{
    this.attributes[k] = String(v);
    if (k === "class") this.className = String(v);
  }}
  getAttribute(k) {{
    return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null;
  }}
  removeAttribute(k) {{
    delete this.attributes[k];
  }}
  appendChild(child) {{
    this.children.push(child);
    return child;
  }}
}}

const document = {{
  createElement(tag) {{
    return new MockNode(tag, null);
  }},
  createElementNS(ns, tag) {{
    return new MockNode(tag, ns);
  }},
}};

function el(tag, className = "", text = null) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}}

function clearNode(node) {{
  node.children = [];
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

const els = {{
  metricsStatusBadge: el("span"),
  metricsSource: el("span"),
  metricsNotice: el("div"),
  metricsBody: el("div"),
}};

const state = {{ cpuLoadHistory: [] }};

{helpers}

function walk(node, acc = []) {{
  acc.push(node);
  for (const child of node.children) walk(child, acc);
  return acc;
}}

function makePayload(load1, load5, load15, cores, memPct = 76, diskPct = 90, cgPct = 74) {{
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
      used_percent: memPct,
      used_bytes: 1000,
      total_bytes: 2000,
      available_bytes: 1000,
      free_bytes: 500,
    }},
    disk: {{
      mount: "/",
      used_percent: diskPct,
      used_bytes: 900,
      total_bytes: 1000,
      free_bytes: 100,
    }},
    cgroup: {{
      available: true,
      path: "/sys/fs/cgroup/test",
      memory_current_bytes: 740,
      memory_max_bytes: 1000,
      memory_high_bytes: 900,
      memory_used_percent: cgPct,
      cpu_max_cores: 4.0,
      pids_current: 20,
      pids_max: 256,
    }},
  }};
}}

// 1. Initial render (blue < 70%, 1 core singular check)
renderMetrics(makePayload(0.5, 0.4, 0.3, 1, 76, 90, 74));
const firstGrid = els.metricsBody.children[0];
const cpuCard1 = firstGrid.children[0];
const memCard1 = firstGrid.children[1];
const diskCard1 = firstGrid.children[2];
const cgCard1 = firstGrid.children[3];

const cpuNodes1 = walk(cpuCard1);
const svgNode1 = cpuNodes1.find((n) => n.tagName === "svg");
const pathNodes1 = cpuNodes1.filter((n) => n.tagName === "path");
const circleNodes1 = cpuNodes1.filter((n) => n.tagName === "circle");
const titleAttrs1 = cpuNodes1.filter((n) => n.getAttribute("title") !== null || n.title);
const badges1 = cpuNodes1.filter((n) => n.classList.contains("badge"));
const progressTrack1 = cpuNodes1.find((n) => n.getAttribute("role") === "progressbar");
const progressFill1 = progressTrack1.children[0];
const frame1 = cpuNodes1.find((n) => n.classList.contains("cpu-sparkline-frame"));
const caption1 = cpuNodes1.find((n) => n.classList.contains("cpu-sparkline-caption"));
const cueRow1 = cpuNodes1.find((n) => n.classList.contains("cpu-load-cue-row"));

const memFill = walk(memCard1).find((n) => n.classList.contains("progress-fill"));
const diskFill = walk(diskCard1).find((n) => n.classList.contains("progress-fill"));
const cgFill = walk(cgCard1).find((n) => n.classList.contains("progress-fill"));

// 2. Transient unavailable poll must not wipe history
renderMetrics({{
  status: "unavailable",
  source: null,
  error: "offline",
  cpu: null,
  memory: null,
  disk: null,
  cgroup: null,
}});
const historyAfterUnavailable = [...state.cpuLoadHistory];

// 3. Recovery poll at amber threshold (75% of 6 cores = 4.5)
renderMetrics(makePayload(4.5, 3.0, 2.0, 6));
const cpuCard2 = els.metricsBody.children[0].children[0];
const cpuNodes2 = walk(cpuCard2);
const progressFill2 = cpuNodes2.find((n) => n.classList.contains("progress-fill"));
const frame2 = cpuNodes2.find((n) => n.classList.contains("cpu-sparkline-frame"));

// 4. Spike overload poll (> 90%, load_1m > cpu_count => 12.0 on 6 cores => clamped 100%, red)
renderMetrics(makePayload(12.0, 6.0, 3.0, 6));
const cpuCard3 = els.metricsBody.children[0].children[0];
const cpuNodes3 = walk(cpuCard3);
const progressFill3 = cpuNodes3.find((n) => n.classList.contains("progress-fill"));
const frame3 = cpuNodes3.find((n) => n.classList.contains("cpu-sparkline-frame"));
const cueRow3 = cpuNodes3.find((n) => n.classList.contains("cpu-load-cue-row"));
const caption3 = cpuNodes3.find((n) => n.classList.contains("cpu-sparkline-caption"));

console.log(JSON.stringify({{
  firstChildClasses: cpuCard1.children.map((c) => c.className),
  badgeTexts1: badges1.map((b) => b.textContent),
  progress1: {{
    role: progressTrack1.getAttribute("role"),
    min: progressTrack1.getAttribute("aria-valuemin"),
    max: progressTrack1.getAttribute("aria-valuemax"),
    now: progressTrack1.getAttribute("aria-valuenow"),
    ariaLabel: progressTrack1.getAttribute("aria-label"),
    fillClass: progressFill1.className,
    width: progressFill1.style.width,
  }},
  cueText1: cueRow1.children.map((c) => c.textContent),
  svg1: {{
    ns: svgNode1.namespaceURI,
    viewBox: svgNode1.getAttribute("viewBox"),
    preserveAspectRatio: svgNode1.getAttribute("preserveAspectRatio"),
    role: svgNode1.getAttribute("role"),
    ariaLabel: svgNode1.getAttribute("aria-label"),
    pathCount: pathNodes1.length,
    pathNamespaces: pathNodes1.map((p) => p.namespaceURI),
    lineVectorEffect: pathNodes1[1].getAttribute("vector-effect"),
    circleCount: circleNodes1.length,
  }},
  frame1: {{
    tabindex: frame1.getAttribute("tabindex"),
    tooltip: frame1.getAttribute("data-tooltip"),
    className: frame1.className,
  }},
  caption1: caption1.children.map((c) => c.textContent),
  titleAttrCount1: titleAttrs1.length,
  siblingFills: {{
    mem: memFill.className,
    disk: diskFill.className,
    cg: cgFill.className,
  }},
  historyAfterUnavailable,
  amberFill: progressFill2.className,
  amberFrame: frame2.className,
  dangerFill: progressFill3.className,
  dangerWidth: progressFill3.style.width,
  dangerFrame: frame3.className,
  dangerCueText: cueRow3.children[1].textContent,
  dangerPeakText: caption3.children[1].textContent,
  finalHistory: state.cpuLoadHistory,
}}));
"""
    res = _run_node_json(script)

    # Exact top-to-bottom anatomy inside CPU card
    assert res["firstChildClasses"] == [
        "metric-card-header",
        "metric-primary mono",
        "progress-track",
        "metric-detail-list",
        "cpu-sparkline-block",
    ]
    assert res["badgeTexts1"] == ["1 core"]

    assert res["progress1"]["role"] == "progressbar"
    assert res["progress1"]["min"] == "0"
    assert res["progress1"]["max"] == "100"
    assert res["progress1"]["now"] == "50"
    assert "50.0% of 1 core" in res["progress1"]["ariaLabel"]
    assert res["progress1"]["fillClass"] == "progress-fill"
    assert res["progress1"]["width"] == "50%"

    assert res["cueText1"] == ["Utilization (1m)", "50.0% of 1 core"]

    assert res["svg1"]["ns"] == "http://www.w3.org/2000/svg"
    assert res["svg1"]["viewBox"] == "0 0 120 28"
    assert res["svg1"]["preserveAspectRatio"] == "none"
    assert res["svg1"]["role"] == "img"
    assert "3 samples" in res["svg1"]["ariaLabel"]
    assert res["svg1"]["pathCount"] == 2
    assert res["svg1"]["pathNamespaces"] == [
        "http://www.w3.org/2000/svg",
        "http://www.w3.org/2000/svg",
    ]
    assert res["svg1"]["lineVectorEffect"] == "non-scaling-stroke"
    assert res["svg1"]["circleCount"] == 0

    assert res["frame1"]["tabindex"] == "0"
    assert "3/24 samples" in res["frame1"]["tooltip"]
    assert res["frame1"]["className"] == "cpu-sparkline-frame"
    assert res["caption1"] == ["Load trend", "Peak 0.50"]
    assert res["titleAttrCount1"] == 0

    # Sibling cards preserve existing >=75% warn / >=90% danger thresholds
    assert res["siblingFills"] == {
        "mem": "progress-fill level-warn",
        "disk": "progress-fill level-danger",
        "cg": "progress-fill",
    }

    # Transient unavailable preserves seeded history, recovery appends cleanly
    assert res["historyAfterUnavailable"] == [0.3, 0.4, 0.5]
    assert res["amberFill"] == "progress-fill level-warn"
    assert res["amberFrame"] == "cpu-sparkline-frame level-warn"
    assert res["dangerFill"] == "progress-fill level-danger"
    assert res["dangerWidth"] == "100%"
    assert res["dangerFrame"] == "cpu-sparkline-frame level-danger"
    assert res["dangerCueText"] == "100.0% of 6 cores"
    assert res["dangerPeakText"] == "Peak 12.00"
    assert res["finalHistory"] == [0.3, 0.4, 0.5, 4.5, 12.0]
