"""Deterministic tests for TKT-0021: Include latest run at row 1 of Agent Run History table."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    extract_agent_view_bundle,
    materialized_app_js_path,
)


class _HtmlAuditParser(HTMLParser):
    """Collect stylesheet/script URLs and native title attributes from index.html."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map:
            self.title_attrs.append((tag, str(attr_map["title"])))


def _make_client(tmp_path: Path) -> TestClient:
    """Create an isolated TestClient with mocked external directories."""
    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_text("", encoding="utf-8")
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=telemetry_file,
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )
    return TestClient(create_app(settings))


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


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    m = pattern.search(css)
    assert m is not None, f"Missing CSS rule block for {selector}"
    return m.group(1)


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


def _extract_js_function(js: str, fn_name: str) -> str:
    """Extract a balanced top-level function body from app.js."""
    marker = f"function {fn_name}("
    start = js.index(marker)
    brace_start = js.index("{", start)
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    escaped = False
    for idx in range(brace_start, len(js)):
        ch = js[idx]
        if escaped:
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double or in_template):
            escaped = True
            continue
        if ch == "'" and not in_double and not in_template:
            in_single = not in_single
        elif ch == '"' and not in_single and not in_template:
            in_double = not in_double
        elif ch == "`" and not in_single and not in_double:
            in_template = not in_template
        elif not in_single and not in_double and not in_template:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return js[start : idx + 1]
    raise AssertionError(f"Unbalanced braces while extracting {fn_name}")


def _build_real_agent_bundle(js: str) -> str:
    """Extract real app.js helpers + renderAgentView + renderAgents for Node VM tests."""
    clamp_helpers = js[js.index("function shortHash(") : js.index("const TICKET_STATUS_LABELS")]
    note_helpers = js[
        js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")
    ]
    parts = [
        js[js.index("const AGENT_REPORT_LABELS") : js.index("function formatAgentLiveContext")],
        _extract_js_function(js, "formatAgentLiveContext"),
        _extract_js_function(js, "runStatusBadgeVariant"),
        _extract_js_function(js, "agentStatusBadgeMeta"),
        clamp_helpers,
        note_helpers,
        extract_agent_view_bundle(js, _extract_js_function),
        _extract_js_function(js, "renderAgents"),
    ]
    return "\n\n".join(parts)


_AGENT_VM_HARNESS = r"""
const vm = require("vm");

let focusedNode = null;
let fetchCalls = 0;

function mkNode(tag, cls = "", text = "") {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  const node = {
    tagName: tag.toUpperCase(),
    id: "",
    type: "",
    title: "",
    open: false,
    hidden: false,
    tabIndex: 0,
    scope: "",
    colSpan: 1,
    textContent: text,
    children: [],
    parent: null,
    style: {},
    get childNodes() { return this.children; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      toggle(name, force) {
        if (force === undefined) {
          if (classes.has(name)) { classes.delete(name); return false; }
          classes.add(name); return true;
        }
        if (force) classes.add(name);
        else classes.delete(name);
        return Boolean(force);
      },
      add(name) { classes.add(name); },
      remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
    },
    setAttribute(k, v) {
      const sv = String(v);
      attrs.set(k, sv);
      if (k === "id") this.id = sv;
      if (k === "title") this.title = sv;
    },
    getAttribute(k) {
      if (k === "id" && this.id) return this.id;
      return attrs.has(k) ? attrs.get(k) : null;
    },
    hasAttribute(k) {
      return attrs.has(k);
    },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "title") this.title = "";
    },
    appendChild(child) {
      if (child && child.tagName === "#FRAG") {
        for (const c of child.children) {
          c.parent = this;
          this.children.push(c);
        }
      } else if (child) {
        child.parent = this;
        this.children.push(child);
      }
      return child;
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    dispatchEvent(evtName, evtObj) {
      for (const fn of listeners.get(evtName) || []) fn(evtObj);
    },
    click() {
      this.dispatchEvent("click", { target: this });
    },
    focus() {
      focusedNode = this;
    },
    replaceWith(next) {
      if (this.parent) {
        const idx = this.parent.children.indexOf(this);
        if (idx !== -1) {
          next.parent = this.parent;
          this.parent.children[idx] = next;
        }
      }
      return next;
    },
  };
  return node;
}

function walk(node, fn) {
  if (!node) return;
  fn(node);
  for (const child of node.children || []) walk(child, fn);
}

function findAll(root, predicate) {
  const out = [];
  walk(root, (n) => { if (predicate(n)) out.push(n); });
  return out;
}

function findOne(root, predicate) {
  return findAll(root, predicate)[0] || null;
}

function textOf(node) {
  if (!node) return "";
  if (node.children.length === 0) return node.textContent || "";
  return node.children.map(textOf).join("");
}

function createHarnessContext(roles) {
  const containers = Object.create(null);
  const tabStatusBadges = Object.create(null);
  for (const r of roles) {
    containers[r] = mkNode("section", "agent-view");
    tabStatusBadges[r] = mkNode("span", "badge badge-neutral tab-badge", "—");
  }
  const bossMeta = mkNode("span", "panel-meta mono", "SPEC.md");
  const state = {
    agentActiveView: Object.create(null),
    agentRunsExpanded: Object.create(null),
    workloadsExpanded: Object.create(null),
    selectedArtifactProject: Object.create(null),
    artifactPreviewMode: Object.create(null),
    artifactScreenshotsExpanded: Object.create(null),
    expandedNotes: new Set(),
    latestAgents: null,
  };

  const ctx = {
    Object, Array, String, Number, Boolean, Map, Set, Math, RegExp, Date, isFinite,
    clampDomSeq: 0,
    DEFAULT_AGENT_RUNS_LIMIT: 5,
    DEFAULT_AGENT_WORKLOADS_LIMIT: 3,
    MAX_EXPANDED_NOTES: 200,
    NOTE_CLAMP_1_LINES: 1,
    NOTE_CLAMP_1_CHARS: 110,
    NOTE_CLAMP_2_LINES: 2,
    NOTE_CLAMP_2_CHARS: 140,
    state,
    els: {
      agentContainers: containers,
      tabStatusBadges,
      bossAgentDetailsMeta: bossMeta,
    },
    fetch: () => { fetchCalls += 1; throw new Error("fetch must not be called"); },
    document: {
      createDocumentFragment: () => mkNode("#frag"),
      createTextNode: (t) => mkNode("#text", "", String(t)),
      createElement: (tag) => mkNode(tag),
    },
    el: (tag, cls, txt) => mkNode(tag, cls || "", txt === undefined ? "" : String(txt)),
    clearNode: (n) => { n.children = []; },
    setNoteExpanded(key, expanded) {
      if (expanded) state.expandedNotes.add(key);
      else state.expandedNotes.delete(key);
    },
    setCustomTooltip(node, text) {
      if (!node) return;
      if (text) node.setAttribute("data-tooltip", String(text));
      else node.removeAttribute("data-tooltip");
    },
    formatTimestamp: (v) => String(v || "—"),
    formatBytes: (n) => `${n} B`,
    formatPercent: (n) => `${Number(n).toFixed(1)}%`,
    getArtifactPreviewMode: (role) => state.artifactPreviewMode[role] || "rendered",
    createWorkloadProcessItem: (p) => mkNode("div", "workload-item", p.command || "proc"),
    createWorkloadContainerItem: (c) => mkNode("div", "workload-item", c.name || "cont"),
    createArtifactPreviewElement: (artifact, mode) => {
      const p = mkNode(mode === "raw" ? "pre" : "div", `artifact-preview artifact-preview-${mode}`);
      p.setAttribute("data-preview-mode", mode);
      p.textContent = artifact.preview || "";
      return p;
    },
  };
  vm.createContext(ctx);
  vm.runInContext(process.env.FN_BUNDLE, ctx);
  return { ctx, containers, tabStatusBadges, state };
}
"""


def test_v14_cache_hygiene_css_tokens_wcag_aa_contrast_and_zero_native_titles(
    tmp_path: Path,
) -> None:
    """AC-5 & DES-6/DES-8: content-hash cache parity, CSS tokens, WCAG AA >= 4.5:1 & JS syntax."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    parser = _HtmlAuditParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.title_attrs == [], f"Native title attributes found: {parser.title_attrs}"

    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200 and r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert versioned == f"{plain}?v={hashlib.sha256(r_plain.content).hexdigest()[:8]}"
        assert r_ver.content == r_plain.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    assert css.count("{") == css.count("}") and css.count("{") > 0
    assert re.search(r"https?://", css) is None
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "insertAdjacentHTML" not in js

    # Verify required CSS rules for row-1 subtle marker, 1-line clamp & fallback specificity
    latest_row_css = _extract_css_rule_block(css, ".data-table tbody tr.run-row-latest")
    assert "rgba(92, 184, 255, 0.07)" in latest_row_css

    latest_row_hover_css = _extract_css_rule_block(css, ".data-table tbody tr.run-row-latest:hover")
    assert "var(--bg-hover)" in latest_row_hover_css

    latest_first_td_css = _extract_css_rule_block(
        css, ".data-table tbody tr.run-row-latest td:first-child"
    )
    assert "inset 3px 0 0 var(--accent)" in latest_first_td_css
    assert "padding-left" not in latest_first_td_css

    latest_tag_css = _extract_css_rule_block(css, ".run-latest-tag")
    assert "display: block" in latest_tag_css
    assert "color: var(--info-text)" in latest_tag_css
    assert "background" not in latest_tag_css

    clamp1_css = _extract_css_rule_block(css, ".is-clamped-1")
    assert "-webkit-line-clamp: 1" in clamp1_css
    assert "line-clamp: 1" in clamp1_css

    assert ".note-text.is-fallback,\n.agent-latest-notes.note-text.is-fallback" in css

    # Verify WCAG AA contrast (>= 4.5:1) using exact :root tokens from styles.css
    root_block = _extract_css_rule_block(css, ":root")
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_block))

    row1_bg = _blend_rgba((92, 184, 255), 0.07, tokens["--bg-input"])
    hover_bg = _hex_to_rgb(tokens["--bg-hover"])

    assert _contrast_ratio(_hex_to_rgb(tokens["--text-primary"]), row1_bg) >= 4.5
    assert _contrast_ratio(_hex_to_rgb(tokens["--info-text"]), row1_bg) >= 4.5
    assert _contrast_ratio(_hex_to_rgb(tokens["--info-text"]), hover_bg) >= 4.5
    assert _contrast_ratio(_hex_to_rgb(tokens["--text-secondary"]), row1_bg) >= 4.5
    assert _contrast_ratio(_hex_to_rgb(tokens["--text-muted"]), row1_bg) >= 4.5
    assert _contrast_ratio(_hex_to_rgb(tokens["--text-muted"]), hover_bg) >= 4.5

    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"
    syntax = subprocess.run(
        [node_bin, "--check", str(materialized_app_js_path())],
        capture_output=True,
        text=True,
    )
    assert syntax.returncode == 0, f"JS syntax error: {syntax.stderr}"


def test_cycle2_pass_after_cycle1_fail_status_parity_across_all_agent_tabs(
    tmp_path: Path,
) -> None:
    """AC-1..AC-4: Cycle 2 PASS/OK after Cycle 1 FAIL matches across tab, header & row 1."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const roles = [
  { role: "boss", label: "Boss", filename: "SPEC.md", newestStatus: "ok" },
  { role: "dev", label: "Dev", filename: "DEV_HANDOFF.md", newestStatus: "ok" },
  { role: "qa", label: "QA", filename: "QA_REPORT.md", newestStatus: "pass" },
  { role: "ui-grader", label: "UI-Grader", filename: "UI_GRADE.md", newestStatus: "pass" },
  { role: "ui-designer", label: "UI-Designer", filename: "DESIGN.md", newestStatus: "pass" },
];
const { ctx, containers, tabStatusBadges } = createHarnessContext(roles.map((r) => r.role));

const payload = {
  agents: roles.map((r) => {
    const runs = [
      {
        ts: "2026-12-10T03:20:00Z",
        project: "nostromo-hq",
        role: r.role,
        status: r.newestStatus,
        notes: `TKT-0021 Cycle 2 ${r.newestStatus.toUpperCase()} verified cleanly`,
      },
      {
        ts: "2026-12-10T02:10:00Z",
        project: "nostromo-hq",
        role: r.role,
        status: "fail",
        notes: "TKT-0021 Cycle 1 FAIL reproduced split status bug",
      },
      {
        ts: "2026-12-10T01:00:00Z",
        project: "nostromo-hq",
        role: r.role,
        status: "ok",
        notes: "TKT-0018 previous ticket completed",
      },
    ];
    return {
      role: r.role,
      label: r.label,
      description: `${r.label} role`,
      artifact_filename: r.filename,
      total_runs: 3,
      ok_count: r.newestStatus === "ok" ? 2 : 1,
      pass_count: r.newestStatus === "pass" ? 1 : 0,
      fail_count: 1,
      success_rate_percent: 66.7,
      latest_status: r.newestStatus,
      latest_run: runs[0],
      runs,
      is_running: false,
      active_ticket_key: null,
      active_stage: null,
      active_cycle: null,
      workload_categories: ["pytest"],
      active_processes: [],
      active_containers: [],
      artifacts: [],
    };
  }),
};

ctx.renderAgents(payload);

const results = {};
for (const r of roles) {
  const root = containers[r.role];
  const tabBadge = tabStatusBadges[r.role];
  const summaryStatus = findOne(root, (n) => n.classList.contains("agent-summary-status"));
  const headerBadge = findOne(summaryStatus, (n) => n.classList.contains("badge"));
  const activityPanel = findOne(root, (n) => n.classList.contains("agent-activity-panel"));
  const headings = findAll(activityPanel, (n) => n.tagName === "H4").map((n) => n.textContent);
  const subMetas = findAll(
    activityPanel,
    (n) => n.classList.contains("agent-subsection-header")
  ).map((hdr) => hdr.children[1].textContent);
  const tbody = findOne(activityPanel, (n) => n.tagName === "TBODY");
  const rows = tbody.children;

  const rowSummaries = rows.map((tr) => {
    const tsTd = tr.children[0];
    const statusTd = tr.children[2];
    const badgesInStatus = findAll(statusTd, (n) => n.classList.contains("badge"));
    const latestTags = findAll(tr, (n) => n.classList.contains("run-latest-tag"));
    return {
      className: tr.className,
      dataLatestRun: tr.getAttribute("data-latest-run"),
      tsText: textOf(tsTd),
      latestTagTexts: latestTags.map((t) => t.textContent),
      latestTagParentIsTs: latestTags.every((t) => t.parent === tsTd),
      statusBadgeCount: badgesInStatus.length,
      statusText: badgesInStatus[0] ? badgesInStatus[0].textContent : null,
      statusClass: badgesInStatus[0] ? badgesInStatus[0].className : null,
      notesText: textOf(tr.children[3]),
    };
  });

  const fullText = textOf(root);
  results[r.role] = {
    tabLabel: tabBadge.textContent,
    tabClass: tabBadge.className,
    headerLabel: headerBadge.textContent,
    headerClass: headerBadge.className,
    headings,
    historySubMeta: subMetas[1],
    rowCount: rows.length,
    rows: rowSummaries,
    containsEarlier: /earlier/i.test(fullText),
  };
}

console.log(JSON.stringify({ results, fetchCalls }));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    for role, expected_label in (
        ("boss", "OK"),
        ("dev", "OK"),
        ("qa", "PASS"),
        ("ui-grader", "PASS"),
        ("ui-designer", "PASS"),
    ):
        res = out["results"][role]
        assert res["tabLabel"] == expected_label
        assert "badge-ok" in res["tabClass"].split()
        assert res["headerLabel"] == expected_label
        assert "badge-ok" in res["headerClass"].split()
        assert res["headings"] == ["Live Workloads", "Run History"]
        assert res["historySubMeta"] == f"Showing 3 of 3 runs · role={role}"
        assert res["containsEarlier"] is False
        assert res["rowCount"] == 3

        row1, row2, row3 = res["rows"]
        # Row 1 agrees 1:1 with top tab and summary header
        assert row1["statusText"] == expected_label
        assert "badge-ok" in row1["statusClass"].split()
        assert row1["statusBadgeCount"] == 1
        assert "run-row-latest" in row1["className"].split()
        assert row1["dataLatestRun"] == "true"
        assert row1["latestTagTexts"] == ["Latest"]
        assert row1["latestTagParentIsTs"] is True
        assert "Cycle 2" in row1["notesText"]

        # Row 2 is Cycle 1 FAIL with zero Latest markers
        assert row2["statusText"] == "FAIL"
        assert "badge-danger" in row2["statusClass"].split()
        assert row2["statusBadgeCount"] == 1
        assert "run-row-latest" not in row2["className"].split()
        assert row2["dataLatestRun"] is None
        assert row2["latestTagTexts"] == []

        # Row 3 has zero Latest markers
        assert "run-row-latest" not in row3["className"].split()
        assert row3["dataLatestRun"] is None
        assert row3["latestTagTexts"] == []


def test_boundary_run_counts_0_1_5_6_and_55_capped(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-3: Verify 0, 1, 5, 6 (expand/collapse) & 55 (50 capped) boundaries."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const { ctx, containers, tabStatusBadges, state } = createHarnessContext(["qa"]);

function makeRuns(n) {
  return Array.from({ length: n }, (_, i) => ({
    ts: `2026-12-10T03:${String(59 - i).padStart(2, "0")}:00Z`,
    project: "nostromo-hq",
    role: "qa",
    status: i === 0 ? "pass" : "fail",
    notes: `TKT-0021 run #${n - i}`,
  }));
}

function makeAgent(totalRuns, loadedCount) {
  const runs = makeRuns(loadedCount);
  return {
    role: "qa",
    label: "QA",
    description: "QA role",
    artifact_filename: "QA_REPORT.md",
    total_runs: totalRuns,
    ok_count: 0,
    pass_count: loadedCount > 0 ? 1 : 0,
    fail_count: Math.max(0, totalRuns - 1),
    success_rate_percent: loadedCount > 0 ? 50.0 : null,
    latest_status: runs[0] ? runs[0].status : null,
    latest_run: runs[0] || null,
    runs,
    is_running: false,
    active_ticket_key: null,
    active_stage: null,
    active_cycle: null,
    workload_categories: ["pytest"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
}

function inspectQa() {
  const root = containers.qa;
  const switcherBtn = findOne(root, (n) => n.getAttribute("data-agent-view") === "history");
  const latestBox = findOne(root, (n) => n.classList.contains("agent-latest-box"));
  const actPanel = findOne(root, (n) => n.classList.contains("agent-activity-panel"));
  const panelMeta = actPanel.children[0].children[0].children[1].textContent;
  const subHeaders = findAll(actPanel, (n) => n.classList.contains("agent-subsection-header"));
  const historyHeading = subHeaders[1].children[0].textContent;
  const historyMeta = subHeaders[1].children[1].textContent;
  const tbody = findOne(actPanel, (n) => n.tagName === "TBODY");
  const rows = tbody.children;
  const emptyCell = findOne(tbody, (n) => n.classList.contains("table-empty"));
  const latestRows = findAll(tbody, (n) => n.classList.contains("run-row-latest"));
  const disclosureBar = findOne(actPanel, (n) => n.classList.contains("table-disclosure-bar"));
  const discMeta = disclosureBar ? disclosureBar.children[0].textContent : null;
  const discBtn = disclosureBar ? disclosureBar.children[1] : null;
  return {
    tabLabel: tabStatusBadges.qa.textContent,
    switcherLabel: switcherBtn.textContent,
    latestBoxHidden: latestBox.hidden && latestBox.classList.contains("hidden"),
    activeView: state.agentActiveView.qa || "report",
    panelMeta,
    historyHeading,
    historyMeta,
    rowCount: rows.length,
    emptyText: emptyCell ? emptyCell.textContent : null,
    latestRowCount: latestRows.length,
    firstRowIsLatest: rows[0] ? rows[0].getAttribute("data-latest-run") === "true" : false,
    discMeta,
    discBtnText: discBtn ? discBtn.textContent : null,
    discBtnExpanded: discBtn ? discBtn.getAttribute("aria-expanded") : null,
  };
}

// 0 runs
ctx.renderAgentView(makeAgent(0, 0));
const zeroRuns = inspectQa();

// 1 run
ctx.renderAgentView(makeAgent(1, 1));
const oneRun = inspectQa();

// 5 runs (exact limit)
ctx.renderAgentView(makeAgent(5, 5));
const fiveRuns = inspectQa();

// 6 runs: switch to Run History, then expand -> collapse
const sixAgent = makeAgent(6, 6);
ctx.renderAgentView(sixAgent);
findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history").click();
const sixCollapsed = inspectQa();
findOne(containers.qa, (n) => n.classList.contains("btn-disclosure")).click();
const sixExpanded = inspectQa();
findOne(containers.qa, (n) => n.classList.contains("btn-disclosure")).click();
const sixRecollapsed = inspectQa();

// 55 total runs capped at 50 loaded
state.agentRunsExpanded.qa = false;
const cappedAgent = makeAgent(55, 50);
ctx.renderAgentView(cappedAgent);
const cappedCollapsed = inspectQa();
findOne(containers.qa, (n) => n.classList.contains("btn-disclosure")).click();
const cappedExpanded = inspectQa();

console.log(JSON.stringify({
  zeroRuns,
  oneRun,
  fiveRuns,
  sixCollapsed,
  sixExpanded,
  sixRecollapsed,
  cappedCollapsed,
  cappedExpanded,
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    # 0 runs
    z = out["zeroRuns"]
    assert z["tabLabel"] == "Idle"
    assert z["historyHeading"] == "Run History"
    assert z["historyMeta"] == "Showing 0 of 0 runs · role=qa"
    assert z["emptyText"] == "No QA runs recorded yet."
    assert z["latestRowCount"] == 0
    assert z["discBtnText"] is None

    # 1 run
    o = out["oneRun"]
    assert o["tabLabel"] == "PASS"
    assert o["historyHeading"] == "Run History"
    assert o["historyMeta"] == "Showing 1 of 1 runs · role=qa"
    assert o["rowCount"] == 1
    assert o["emptyText"] is None
    assert o["latestRowCount"] == 1
    assert o["firstRowIsLatest"] is True
    assert o["discBtnText"] is None

    # 5 runs
    f = out["fiveRuns"]
    assert f["historyMeta"] == "Showing 5 of 5 runs · role=qa"
    assert f["rowCount"] == 5
    assert f["latestRowCount"] == 1
    assert f["discBtnText"] is None

    # 6 runs collapsed -> expanded -> recollapsed (stays on Run History & keeps latestBox hidden)
    sc = out["sixCollapsed"]
    assert sc["rowCount"] == 5
    assert sc["historyMeta"] == "Showing 5 of 6 runs · role=qa"
    assert sc["discMeta"] == "Showing 5 of 6 runs"
    assert sc["discBtnText"] == "Show all 6 runs"
    assert sc["discBtnExpanded"] == "false"
    assert sc["latestBoxHidden"] is True

    se = out["sixExpanded"]
    assert se["rowCount"] == 6
    assert se["historyMeta"] == "Showing 6 of 6 runs · role=qa"
    assert se["discMeta"] == "Showing 6 of 6 runs"
    assert se["discBtnText"] == "Show fewer"
    assert se["discBtnExpanded"] == "true"
    assert se["firstRowIsLatest"] is True
    assert se["latestRowCount"] == 1
    assert se["activeView"] == "history"
    assert se["latestBoxHidden"] is True

    sr = out["sixRecollapsed"]
    assert sr["rowCount"] == 5
    assert sr["historyMeta"] == "Showing 5 of 6 runs · role=qa"
    assert sr["discBtnText"] == "Show all 6 runs"
    assert sr["discBtnExpanded"] == "false"

    # 55 total / 50 loaded
    cc = out["cappedCollapsed"]
    assert cc["switcherLabel"] == "Run History (55)"
    assert cc["panelMeta"] == "50 of 55 runs"
    assert cc["historyMeta"] == "Showing 5 of 50 runs · role=qa"
    assert cc["discBtnText"] == "Show all 50 runs"

    ce = out["cappedExpanded"]
    assert ce["rowCount"] == 50
    assert ce["historyMeta"] == "Showing 50 of 50 runs · role=qa"
    assert ce["discBtnText"] == "Show fewer"
    assert ce["firstRowIsLatest"] is True


def test_latest_activity_clamping_sync_keyboard_polling_and_expand_isolation(
    tmp_path: Path,
) -> None:
    """AC-4: 1-line clamping, synchronous hide on Run History, keyboard, polling & key isolation."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const roles = ["boss", "dev", "qa", "ui-grader"];
const { ctx, containers, state } = createHarnessContext(roles);

const longNote =
  "TKT-0021 Cycle 2 PASS: verified complete chronological run history table with latest run " +
  "at row 1, 1-line Latest Activity clamp on Report view, and synchronous hiding on Run History.";

const payload = {
  agents: roles.map((role) => {
    const runs = [
      {
        ts: "2026-12-10T03:20:00Z",
        project: "nostromo-hq",
        role,
        status: "pass",
        notes: longNote,
      },
      {
        ts: "2026-12-10T02:10:00Z",
        project: "nostromo-hq",
        role,
        status: "fail",
        notes: "TKT-0021 Cycle 1 FAIL prior run",
      },
    ];
    return {
      role,
      label: role.toUpperCase(),
      description: `${role} role`,
      artifact_filename: "REPORT.md",
      total_runs: 2,
      ok_count: 0,
      pass_count: 1,
      fail_count: 1,
      success_rate_percent: 50.0,
      latest_status: "pass",
      latest_run: runs[0],
      runs,
      is_running: false,
      active_ticket_key: null,
      active_stage: null,
      active_cycle: null,
      workload_categories: ["pytest"],
      active_processes: [],
      active_containers: [],
      artifacts: [],
    };
  }),
};

ctx.renderAgents(payload);

function getBoxState(role) {
  const root = containers[role];
  const latestBox = findOne(root, (n) => n.classList.contains("agent-latest-box"));
  const latestP = findOne(latestBox, (n) => n.classList.contains("agent-latest-notes"));
  const latestBtn = findOne(latestBox, (n) => n.classList.contains("btn-text-toggle"));
  const tbody = findOne(root, (n) => n.tagName === "TBODY");
  const row1 = tbody.children[0];
  const row1P = findOne(row1, (n) => n.classList.contains("note-text"));
  const row1Btn = findOne(row1, (n) => n.classList.contains("btn-text-toggle"));
  return {
    latestBoxHiddenProp: latestBox.hidden,
    latestBoxHiddenClass: latestBox.classList.contains("hidden"),
    latestPClass: latestP ? latestP.className : null,
    latestBtnText: latestBtn ? latestBtn.textContent : null,
    latestBtnExpanded: latestBtn ? latestBtn.getAttribute("aria-expanded") : null,
    latestBtnControls: latestBtn ? latestBtn.getAttribute("aria-controls") : null,
    row1PClass: row1P ? row1P.className : null,
    row1BtnExpanded: row1Btn ? row1Btn.getAttribute("aria-expanded") : null,
    row1BtnControls: row1Btn ? row1Btn.getAttribute("aria-controls") : null,
  };
}

const initialQa = getBoxState("qa");

// Expand Latest Activity note on QA -> row 1 note in Run History MUST stay collapsed & distinct ID
const qaLatestToggle = findOne(
  findOne(containers.qa, (n) => n.classList.contains("agent-latest-box")),
  (n) => n.classList.contains("btn-text-toggle")
);
qaLatestToggle.click();
const qaAfterExpandLatest = getBoxState("qa");

// Switch QA to Run History via keyboard ArrowRight on Report tab
const qaReportTab = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "report");
qaReportTab.dispatchEvent("keydown", { key: "ArrowRight", preventDefault() {} });
const qaAfterKeyHistory = getBoxState("qa");
const devDuringQaHistory = getBoxState("dev");
const bossDuringQaHistory = getBoxState("boss");

// Fire 2 simulated auto-refresh polls -> QA latestBox stays hidden, others stay visible
ctx.renderAgents(payload);
ctx.renderAgents(payload);
const qaAfterPolls = getBoxState("qa");
const devAfterPolls = getBoxState("dev");

// Switch QA back to Report via Home key on History tab
const qaHistTab = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history");
qaHistTab.dispatchEvent("keydown", { key: "Home", preventDefault() {} });
const qaBackToReport = getBoxState("qa");

// And switch back to Run History via End key on the current rendered Report tab
const qaReportTabAfterPoll = findOne(
  containers.qa,
  (n) => n.getAttribute("data-agent-view") === "report"
);
qaReportTabAfterPoll.dispatchEvent("keydown", { key: "End", preventDefault() {} });
const qaAfterEndKey = getBoxState("qa");

console.log(JSON.stringify({
  initialQa,
  qaAfterExpandLatest,
  qaAfterKeyHistory,
  devDuringQaHistory,
  bossDuringQaHistory,
  qaAfterPolls,
  devAfterPolls,
  qaBackToReport,
  qaAfterEndKey,
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    init = out["initialQa"]
    assert init["latestBoxHiddenProp"] is False
    assert init["latestBoxHiddenClass"] is False
    assert "is-clamped-1" in init["latestPClass"].split()
    assert init["latestBtnText"] == "Show more"
    assert "is-clamped-2" in init["row1PClass"].split()
    assert init["latestBtnControls"] != init["row1BtnControls"]

    exp = out["qaAfterExpandLatest"]
    assert exp["latestBtnExpanded"] == "true"
    assert exp["latestBtnText"] == "Show less"
    assert exp["row1BtnExpanded"] == "false"
    assert "is-clamped-2" in exp["row1PClass"].split()

    kh = out["qaAfterKeyHistory"]
    assert kh["latestBoxHiddenProp"] is True
    assert kh["latestBoxHiddenClass"] is True
    assert out["devDuringQaHistory"]["latestBoxHiddenProp"] is False
    assert out["bossDuringQaHistory"]["latestBoxHiddenProp"] is False

    ap = out["qaAfterPolls"]
    assert ap["latestBoxHiddenProp"] is True
    assert ap["latestBoxHiddenClass"] is True
    assert ap["row1BtnExpanded"] == "false"
    assert out["devAfterPolls"]["latestBoxHiddenProp"] is False

    br = out["qaBackToReport"]
    assert br["latestBoxHiddenProp"] is False
    assert br["latestBoxHiddenClass"] is False

    ek = out["qaAfterEndKey"]
    assert ek["latestBoxHiddenProp"] is True
    assert ek["latestBoxHiddenClass"] is True


def test_active_running_partial_synthetic_and_xss_payload_resilience(tmp_path: Path) -> None:
    """AC-4, AC-5: Running agent parity, partial/synthetic payloads & XSS escape safety."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const { ctx, containers, tabStatusBadges } = createHarnessContext(["qa", "dev", "boss"]);

// 1. Active/running agent with latest_status='fail' and runs[0].status='fail'
const runningAgent = {
  role: "qa",
  label: "QA",
  description: "QA role",
  artifact_filename: "QA_REPORT.md",
  total_runs: 2,
  ok_count: 0,
  pass_count: 1,
  fail_count: 1,
  success_rate_percent: 50.0,
  latest_status: "fail",
  latest_run: {
    ts: "2026-12-10T03:00:00Z",
    project: "nostromo-hq",
    role: "qa",
    status: "fail",
    notes: "Cycle 1 failed before retry",
  },
  runs: [
    {
      ts: "2026-12-10T03:00:00Z",
      project: "nostromo-hq",
      role: "qa",
      status: "fail",
      notes: "Cycle 1 failed before retry",
    },
    {
      ts: "2026-12-10T02:00:00Z",
      project: "nostromo-hq",
      role: "qa",
      status: "pass",
      notes: "Earlier pass",
    },
  ],
  is_running: true,
  active_ticket_key: "TKT-0021",
  active_stage: "QA-VERIFY",
  active_cycle: 2,
  workload_categories: ["pytest"],
  active_processes: [],
  active_containers: [],
  artifacts: [],
};

// 2. Partial synthetic A: runs populated, latest_status=null, latest_run=null + XSS strings
const xssNote = '<img src=x onerror=alert(1)> <script>alert("xss")</script> verified';
const syntheticRunsOnly = {
  role: "dev",
  label: "Dev",
  description: "Dev role",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1,
  ok_count: 1,
  pass_count: 0,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: null,
  latest_run: null,
  runs: [
    {
      ts: "2026-12-10T03:10:00Z",
      project: "<img src=x onerror=alert(2)>",
      role: "dev",
      status: "ok",
      notes: xssNote,
    },
  ],
  is_running: false,
  active_ticket_key: null,
  active_stage: null,
  active_cycle: null,
  workload_categories: ["pytest"],
  active_processes: [],
  active_containers: [],
  artifacts: [],
};

// 3. Partial synthetic B: runs=[], latest_run non-null, latest_status=null
const syntheticLatestOnly = {
  role: "boss",
  label: "Boss",
  description: "Boss role",
  artifact_filename: "SPEC.md",
  total_runs: 1,
  ok_count: 0,
  pass_count: 1,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: null,
  latest_run: {
    ts: "2026-12-10T03:15:00Z",
    project: "nostromo-hq",
    role: "boss",
    status: "pass",
    notes: "Only latest_run populated in partial payload",
  },
  runs: [],
  is_running: false,
  active_ticket_key: null,
  active_stage: null,
  active_cycle: null,
  workload_categories: [],
  active_processes: [],
  active_containers: [],
  artifacts: [],
};

ctx.renderAgents({ agents: [runningAgent, syntheticRunsOnly, syntheticLatestOnly] });

function inspect(role) {
  const root = containers[role];
  const tab = tabStatusBadges[role];
  const summaryStatus = findOne(root, (n) => n.classList.contains("agent-summary-status"));
  const headerBadge = findOne(summaryStatus, (n) => n.classList.contains("badge"));
  const tbody = findOne(root, (n) => n.tagName === "TBODY");
  const row1 = tbody.children[0];
  const row1Status = findOne(row1.children[2], (n) => n.classList.contains("badge"));
  const injectedTags = findAll(root, (n) => n.tagName === "IMG" || n.tagName === "SCRIPT");
  const nativeTitles = findAll(root, (n) => n.hasAttribute("title") || Boolean(n.title));
  const subHeaders = findAll(root, (n) => n.classList.contains("agent-subsection-header"));
  return {
    tabLabel: tab.textContent,
    tabClass: tab.className,
    tabTooltip: tab.getAttribute("data-tooltip"),
    tabHasNativeTitle: tab.hasAttribute("title") || Boolean(tab.title),
    headerLabel: headerBadge.textContent,
    headerClass: headerBadge.className,
    headerTooltip: headerBadge.getAttribute("data-tooltip"),
    historyMeta: subHeaders[1].children[1].textContent,
    rowCount: tbody.children.length,
    row1IsLatest: row1.getAttribute("data-latest-run") === "true",
    row1StatusLabel: row1Status ? row1Status.textContent : null,
    row1StatusClass: row1Status ? row1Status.className : null,
    row1ProjectText: textOf(row1.children[1]),
    row1NotesText: textOf(row1.children[3]),
    injectedCount: injectedTags.length,
    nativeTitleCount: nativeTitles.length,
  };
}

console.log(JSON.stringify({
  running: inspect("qa"),
  runsOnly: inspect("dev"),
  latestOnly: inspect("boss"),
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    run_res = out["running"]
    assert run_res["tabLabel"] == "Running · C2"
    assert "badge-info" in run_res["tabClass"].split()
    assert "is-live-running" in run_res["tabClass"].split()
    assert run_res["tabTooltip"] == "TKT-0021 · QA-VERIFY"
    assert run_res["tabHasNativeTitle"] is False
    assert run_res["headerLabel"] == "Running · C2"
    assert "is-live-running" in run_res["headerClass"].split()
    assert run_res["row1IsLatest"] is True
    assert run_res["row1StatusLabel"] == "FAIL"
    assert "badge-danger" in run_res["row1StatusClass"].split()
    assert run_res["nativeTitleCount"] == 0

    ro = out["runsOnly"]
    assert ro["tabLabel"] == "OK"
    assert ro["headerLabel"] == "OK"
    assert ro["rowCount"] == 1
    assert ro["row1IsLatest"] is True
    assert ro["row1StatusLabel"] == "OK"
    assert ro["injectedCount"] == 0
    assert "<img src=x onerror=alert(2)>" in ro["row1ProjectText"]
    assert "<img src=x onerror=alert(1)>" in ro["row1NotesText"]
    assert ro["nativeTitleCount"] == 0

    lo = out["latestOnly"]
    assert lo["tabLabel"] == "PASS"
    assert lo["headerLabel"] == "PASS"
    assert lo["historyMeta"] == "Showing 1 of 1 runs · role=boss"
    assert lo["rowCount"] == 1
    assert lo["row1IsLatest"] is True
    assert lo["row1StatusLabel"] == "PASS"
    assert "badge-ok" in lo["row1StatusClass"].split()
    assert lo["nativeTitleCount"] == 0
