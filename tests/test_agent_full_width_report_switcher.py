"""Tests for TKT-0014: Full-width primary agent reports with inline Run History switcher."""

from __future__ import annotations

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


class _IndexAssetAndBossParser(HTMLParser):
    """Parse stylesheets, scripts, and #boss-agent-details attributes from index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.boss_details_attrs: dict[str, str | None] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        elif tag == "details" and attr_map.get("id") == "boss-agent-details":
            self.boss_details_attrs = attr_map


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


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (including Playwright's bundled driver)."""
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
    return None


def _extract_css_rule_block(css: str, selector: str) -> str:
    """Extract declaration block(s) for a standalone CSS selector."""
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def _extract_js_function(js_source: str, func_name: str) -> str:
    """Extract a named JS function body via balanced brace scanning."""
    match = re.search(
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
        js_source,
    )
    assert match is not None, f"Function {func_name!r} not found in app.js"
    start = match.start()
    idx = match.end() - 1
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    in_line_comment = False
    in_block_comment = False
    escaped = False

    while idx < len(js_source):
        ch = js_source[idx]
        nxt = js_source[idx + 1] if idx + 1 < len(js_source) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                idx += 1
        elif in_single:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "'":
                in_single = False
        elif in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_template:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "`":
                in_template = False
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                idx += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                idx += 1
            elif ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "`":
                in_template = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return js_source[start : idx + 1]
        idx += 1

    raise AssertionError(f"Unbalanced braces in JS function {func_name!r}")


def _extract_js_const_decl(js_source: str, const_name: str) -> str:
    """Extract a `const NAME = ...;` statement cleanly."""
    pattern = re.compile(rf"const\s+{re.escape(const_name)}\s*=\s*[\s\S]*?;")
    match = pattern.search(js_source)
    assert match is not None, f"Constant {const_name!r} not found in app.js"
    return match.group(0)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    channels = []
    for raw in rgb:
        srgb = raw / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def test_v11_cache_hygiene_security_invariants_and_js_contracts(tmp_path: Path) -> None:
    """AC-5, AC-6, AC-7: ?v=25 asset parity, no-cache headers, zero unsafe sinks & JS contracts."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    for stale in range(1, 11):
        assert re.search(rf"\?v={stale}(?!\d)", html) is None, f"Stale ?v={stale} in index.html"

    parser = _IndexAssetAndBossParser()
    parser.feed(html)
    assert parser.stylesheets == ["/static/styles.css?v=25"]
    assert parser.scripts == ["/static/app.js?v=25"]
    assert parser.boss_details_attrs is not None
    assert "open" not in parser.boss_details_attrs

    for versioned, plain in (
        ("/static/styles.css?v=25", "/static/styles.css"),
        ("/static/app.js?v=25", "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200
        assert r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert r_ver.content == r_plain.content

    css = client.get("/static/styles.css?v=25").text
    js = client.get("/static/app.js?v=25").text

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
    assert re.search(r"\beval\s*\(", js) is None

    assert "agentActiveView: Object.create(null)," in js
    refresh_fn = _extract_js_function(js, "refreshDashboard")
    assert "agentActiveView" not in refresh_fn
    assert "artifactPreviewMode" not in refresh_fn
    assert "bossAgentDetails" not in refresh_fn

    agent_fn = _extract_js_function(js, "renderAgentView")
    assert "fetch(" not in agent_fn
    assert re.search(r"\bbossAgentDetails\b", agent_fn) is None
    assert len(re.findall(r"\bcreateArtifactPreviewElement\b", js)) == 3


def test_css_full_width_report_layout_prose_measure_mobile_targets_and_wcag_aa(
    tmp_path: Path,
) -> None:
    """AC-2, AC-6: Full-width agent panels, 78ch prose, mobile >= 34px targets & WCAG AA."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css?v=25").text

    # Both primary report and run history panels + switcher bar span all 12 columns.
    for selector in (".agent-subview-bar", ".agent-artifact-panel", ".agent-activity-panel"):
        block = _extract_css_rule_block(css, selector)
        assert "grid-column: span 12;" in block, f"Expected span 12 on {selector}"
        assert "span 6" not in block, f"Forbidden 50/50 span 6 on {selector}"

    # Switcher styling and accessibility focus ring.
    switcher_block = _extract_css_rule_block(css, ".agent-view-switcher")
    assert "background-color: var(--bg-input);" in switcher_block
    assert "border: 1px solid var(--border-strong);" in switcher_block

    btn_block = _extract_css_rule_block(css, ".agent-view-switch-btn")
    assert "color: var(--text-secondary);" in btn_block
    assert "font-variant-numeric: tabular-nums;" in btn_block

    active_btn_block = _extract_css_rule_block(css, ".agent-view-switch-btn.is-active")
    assert "background-color: var(--accent-strong);" in active_btn_block
    assert "color: #ffffff;" in active_btn_block

    focus_btn_block = _extract_css_rule_block(css, ".agent-view-switch-btn:focus-visible")
    assert "outline: 2px solid var(--accent);" in focus_btn_block

    live_ctx_block = _extract_css_rule_block(css, ".agent-live-context")
    assert "color: var(--info-text);" in live_ctx_block

    # Comfortable desktop reading height and padding on report previews.
    preview_block = _extract_css_rule_block(css, ".artifact-preview")
    assert "padding: 16px 20px;" in preview_block
    assert "max-height: clamp(480px, 64vh, 680px);" in preview_block

    rendered_block = _extract_css_rule_block(css, ".artifact-preview-rendered,\n.md-preview")
    assert "max-height: clamp(480px, 64vh, 680px);" in rendered_block

    # Prose measure preserved at 78ch while tables and code blocks expand full width.
    for prose_sel in (".md-preview p", ".md-preview li", ".md-preview .md-blockquote"):
        assert "max-width: 78ch;" in _extract_css_rule_block(css, prose_sel)

    table_wrap_block = _extract_css_rule_block(css, ".md-preview .md-table-wrap")
    assert "width: 100%;" in table_wrap_block
    assert "max-width: 100%;" in table_wrap_block
    assert "overflow-x: auto;" in table_wrap_block

    table_block = _extract_css_rule_block(css, ".md-preview .md-table")
    assert "width: 100%;" in table_block

    code_block = _extract_css_rule_block(css, ".md-preview .md-code-block")
    assert "width: 100%;" in code_block
    assert "overflow-x: auto;" in code_block

    # Mobile rules at <= 640px ensure >= 34px touch targets and full-width switcher.
    mobile_css = css[css.index("@media (max-width: 640px)") :]
    assert ".agent-view-switcher" in mobile_css
    assert ".agent-view-switch-btn" in mobile_css
    mobile_btn_match = re.search(
        r"\.agent-view-switch-btn\s*\{[^}]*min-height:\s*(\d+)px;", mobile_css
    )
    assert mobile_btn_match is not None and int(mobile_btn_match.group(1)) >= 34
    assert "padding: 12px 14px;" in mobile_css
    assert "clamp(360px, 62vh, 520px)" in mobile_css

    # WCAG AA contrast checks (>= 4.5:1) for switcher, live header metadata, and report elements.
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    pairs = [
        ("active switcher btn", "#ffffff", palette["--accent-strong"]),
        ("inactive switcher btn", palette["--text-secondary"], palette["--bg-input"]),
        ("hover switcher btn", palette["--text-primary"], palette["--bg-hover"]),
        ("live header context", palette["--info-text"], palette["--bg-panel"]),
        ("live header badge", palette["--info-text"], palette["--info-bg"]),
        ("report prose", palette["--text-primary"], palette["--bg-input"]),
        ("report table header", palette["--text-primary"], palette["--bg-card"]),
        ("report striped row", palette["--text-primary"], "#121b28"),
        ("artifact meta bar", palette["--text-secondary"], palette["--bg-card"]),
    ]
    for label, fg_hex, bg_hex in pairs:
        ratio = _contrast_ratio(fg_hex, bg_hex)
        assert ratio >= 4.5, f"WCAG AA contrast failure for {label}: {ratio:.2f}:1 < 4.5:1"


def _build_agent_view_bundle(js: str) -> str:
    """Extract the real agent-view helpers and renderers from app.js."""
    parts = [
        _extract_js_const_decl(js, "AGENT_REPORT_LABELS"),
        _extract_js_function(js, "getAgentActiveView"),
        _extract_js_function(js, "getAgentReportLabel"),
        _extract_js_function(js, "formatAgentLiveContext"),
        _extract_js_function(js, "getArtifactPreviewMode"),
        _extract_js_function(js, "agentStatusBadgeMeta"),
        _extract_js_function(js, "isSameRun"),
        _extract_js_function(js, "setCustomTooltip"),
        _extract_js_function(js, "renderAgentView"),
        _extract_js_function(js, "renderAgents"),
    ]
    return "\n\n".join(parts)


_SHARED_DOM_HARNESS = r"""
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
    },
    getAttribute(k) {
      if (k === "id" && this.id) return this.id;
      return attrs.has(k) ? attrs.get(k) : null;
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

function createHarnessContext(roles) {
  const containers = Object.create(null);
  const tabStatusBadges = Object.create(null);
  for (const r of roles) {
    containers[r] = mkNode("section", "agent-view");
    tabStatusBadges[r] = mkNode("span", "badge tab-badge");
  }
  const bossMeta = mkNode("span", "panel-meta mono");

  const state = {
    selectedArtifactProject: Object.create(null),
    artifactPreviewMode: Object.create(null),
    agentActiveView: Object.create(null),
    artifactScreenshotsExpanded: Object.create(null),
    agentRunsExpanded: Object.create(null),
    workloadsExpanded: Object.create(null),
    latestAgents: null,
  };

  const ctx = {
    Object, Array, String, Number, Boolean, Map, Set, Math,
    state,
    els: {
      agentContainers: containers,
      tabStatusBadges,
      bossAgentDetailsMeta: bossMeta,
    },
    DEFAULT_AGENT_RUNS_LIMIT: 5,
    DEFAULT_AGENT_WORKLOADS_LIMIT: 3,
    NOTE_CLAMP_1_LINES: 1,
    NOTE_CLAMP_1_CHARS: 110,
    NOTE_CLAMP_2_LINES: 2,
    NOTE_CLAMP_2_CHARS: 140,
    fetch: () => { fetchCalls += 1; throw new Error("fetch must not be called"); },
    document: {
      createDocumentFragment: () => mkNode("#frag"),
      createTextNode: (t) => mkNode("#text", "", String(t)),
      createElement: (tag) => mkNode(tag),
    },
    el: (tag, cls, txt) => mkNode(tag, cls || "", txt === undefined ? "" : String(txt)),
    clearNode: (n) => { n.children = []; },
    formatTimestamp: (v) => String(v || "—"),
    formatBytes: (n) => `${n} B`,
    formatPercent: (n) => `${Number(n).toFixed(1)}%`,
    runStatusBadgeVariant: (s) => {
      const k = String(s || "").toLowerCase();
      if (k === "pass" || k === "ok") return "ok";
      if (k === "fail" || k === "error") return "danger";
      return "neutral";
    },
    buildRunSignature: (r) => `${r.ts}|${r.project}|${r.role}|${r.status}|${r.notes}`,
    nextDuplicateIndex: (map, sig) => {
      const next = map.get(sig) || 0;
      map.set(sig, next + 1);
      return next;
    },
    buildRunNoteKey: (prefix, run, idx) => `${prefix}:${run.ts}:${idx}`,
    createClampableNote: (opts) =>
      mkNode("div", opts.textClass || "note-text", opts.text || opts.fallback || ""),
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
  return { ctx, containers, state, bossMeta };
}
"""


def test_runtime_document_first_switcher_per_role_isolation_persistence_and_zero_fetch(
    tmp_path: Path,
) -> None:
    """AC-1, AC-2, AC-4, AC-5: Runtime DOM check of switcher, isolation, persistence & 0 fetch."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required for DOM harness tests"

    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text
    bundle = _build_agent_view_bundle(js)

    script = (
        _SHARED_DOM_HARNESS
        + r"""
const roles = ["boss", "dev", "qa", "ui-grader", "custom"];
const { ctx, containers, state } = createHarnessContext(roles);

function makeRuns(role, count) {
  return Array.from({ length: count }, (_, i) => ({
    ts: `2026-12-09T23:${String(59 - (i % 60)).padStart(2, "0")}:00Z`,
    project: "nostromo-hq",
    role,
    status: "pass",
    notes: `TKT-0014 run ${i + 1} completed`,
  }));
}

function makeAgent(role, label, filename, totalRuns, runsCount, opts = {}) {
  const runs = makeRuns(role, runsCount);
  return {
    role,
    label,
    description: `${label} role`,
    artifact_filename: filename,
    total_runs: totalRuns,
    ok_count: 0,
    pass_count: totalRuns,
    fail_count: 0,
    success_rate_percent: totalRuns > 0 ? 100.0 : null,
    latest_status: totalRuns > 0 ? "pass" : null,
    latest_run: runs[0] || null,
    runs,
    is_running: Boolean(opts.is_running),
    active_ticket_key: opts.active_ticket_key || null,
    active_stage: opts.active_stage || null,
    active_cycle: opts.active_cycle ?? null,
    workload_categories: opts.workload_categories || ["pytest"],
    active_processes: opts.active_processes || [],
    active_containers: opts.active_containers || [],
    artifacts: opts.artifacts || [
      {
        project: "nostromo-hq",
        relative_path: `.agent-board/${filename}`,
        updated_at: "2026-12-09T23:55:00Z",
        line_count: 42,
        size_bytes: 1200,
        truncated: false,
        preview: `# ${filename}\n\n| Col A | Col B |\n| --- | --- |\n| 1 | 2 |`,
        error: null,
        related_files: opts.related_files || [],
      },
    ],
  };
}

const agentsPayload = {
  agents: [
    makeAgent("boss", "Boss", "SPEC.md", 33, 5),
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", 23, 8, {
      artifacts: [
        {
          project: "nostromo-hq",
          relative_path: ".agent-board/DEV_HANDOFF.md",
          updated_at: "2026-12-09T23:55:00Z",
          line_count: 20,
          size_bytes: 800,
          truncated: false,
          preview: "# HQ Dev Handoff",
          error: null,
          related_files: [],
        },
        {
          project: "nostromo-tickets",
          relative_path: ".agent-board/DEV_HANDOFF.md",
          updated_at: "2026-12-09T23:50:00Z",
          line_count: 15,
          size_bytes: 600,
          truncated: false,
          preview: "# Tickets Dev Handoff",
          error: null,
          related_files: [],
        },
      ],
    }),
    makeAgent("qa", "QA", "QA_REPORT.md", 55, 10, {
      is_running: true,
      active_ticket_key: "TKT-0014",
      active_stage: "QA-VERIFY",
      active_cycle: 1,
      active_processes: [
        { command: "pytest 1" },
        { command: "pytest 2" },
        { command: "pytest 3" },
        { command: "pytest 4" },
      ],
    }),
    makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", 0, 0, {
      related_files: ["screenshots/a.png", "screenshots/b.png"],
    }),
    makeAgent("custom", "Custom", "CUSTOM.md", 1, 1),
  ],
};

ctx.renderAgents(agentsPayload);

function inspectRole(role) {
  const root = containers[role];
  const childClasses = root.children.map((c) => c.className);
  const tablist = findOne(root, (n) => n.getAttribute("role") === "tablist");
  const tabs = findAll(root, (n) => n.getAttribute("role") === "tab");
  const reportBtn = tabs.find((b) => b.getAttribute("data-agent-view") === "report");
  const historyBtn = tabs.find((b) => b.getAttribute("data-agent-view") === "history");
  const reportPanel = findOne(root, (n) => n.classList.contains("agent-artifact-panel"));
  const historyPanel = findOne(root, (n) => n.classList.contains("agent-activity-panel"));
  return {
    childClasses,
    tablistAria: tablist ? tablist.getAttribute("aria-label") : null,
    tabCount: tabs.length,
    anyTabBtnClass: tabs.some((b) => b.classList.contains("tab-btn")),
    reportLabel: reportBtn.textContent,
    historyLabel: historyBtn.textContent,
    reportSelected: reportBtn.getAttribute("aria-selected"),
    historySelected: historyBtn.getAttribute("aria-selected"),
    reportTabIndex: reportBtn.tabIndex,
    historyTabIndex: historyBtn.tabIndex,
    reportControls: reportBtn.getAttribute("aria-controls"),
    historyControls: historyBtn.getAttribute("aria-controls"),
    reportPanelId: reportPanel.id,
    historyPanelId: historyPanel.id,
    reportPanelRole: reportPanel.getAttribute("role"),
    historyPanelRole: historyPanel.getAttribute("role"),
    reportLabelledBy: reportPanel.getAttribute("aria-labelledby"),
    historyLabelledBy: historyPanel.getAttribute("aria-labelledby"),
    reportTabId: reportBtn.id,
    historyTabId: historyBtn.id,
    reportHiddenProp: reportPanel.hidden,
    reportHiddenClass: reportPanel.classList.contains("hidden"),
    historyHiddenProp: historyPanel.hidden,
    historyHiddenClass: historyPanel.classList.contains("hidden"),
  };
}

const initial = {
  boss: inspectRole("boss"),
  dev: inspectRole("dev"),
  qa: inspectRole("qa"),
  uiGrader: inspectRole("ui-grader"),
  custom: inspectRole("custom"),
};

// Switch ONLY QA to Run History (N)
const qaHistoryBtn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history");
qaHistoryBtn.click();
const qaAfterClick = inspectRole("qa");

// Simulate 2 auto-refresh cycles via renderAgents -> QA stays on history, others stay on report
ctx.renderAgents(agentsPayload);
ctx.renderAgents(agentsPayload);
const afterAutoRefresh = {
  boss: inspectRole("boss"),
  dev: inspectRole("dev"),
  qa: inspectRole("qa"),
  uiGrader: inspectRole("ui-grader"),
};

// Inside QA Run History, click "Show all N runs" and verify all workloads render inside fixed bay
const qaRunsBtn = findOne(
  containers.qa,
  (n) => n.tagName === "BUTTON" && n.textContent === "Show all 10 runs"
);
qaRunsBtn.click();
const qaAfterExpandRuns = inspectRole("qa");

const qaWlList = findOne(containers.qa, (n) => n.classList.contains("agent-workloads-list"));
const qaLegacyWlBtn = findOne(
  containers.qa,
  (n) => n.tagName === "BUTTON" && n.textContent.includes("active workloads")
);
if (!qaWlList || qaLegacyWlBtn) {
  throw new Error(
    "Expected fixed-height .agent-workloads-list without external workload disclosure bar"
  );
}
const qaAfterExpandWorkloads = inspectRole("qa");

// In Dev report, toggle Raw and switch project -> stays on report & keeps Raw after refresh
const devRawBtn = findOne(containers.dev, (n) => n.getAttribute("data-preview-mode") === "raw");
devRawBtn.click();
const devProjectBtn = findOne(
  containers.dev,
  (n) => n.classList.contains("artifact-project-btn") && n.textContent === "nostromo-tickets"
);
devProjectBtn.click();
ctx.renderAgents(agentsPayload);
const devAfterInteractions = inspectRole("dev");
const devPreviewNode = findOne(
  containers.dev,
  (n) => n.classList.contains("artifact-preview")
);
const devPreviewModeAfterRefresh = devPreviewNode.getAttribute("data-preview-mode");
const devActiveProjectAfterRefresh = state.selectedArtifactProject.dev;

// Switch QA back to QA Report
const qaReportBtn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "report");
qaReportBtn.click();
const qaBackToReport = inspectRole("qa");

console.log(JSON.stringify({
  initial,
  qaAfterClick,
  afterAutoRefresh,
  qaAfterExpandRuns,
  qaAfterExpandWorkloads,
  devAfterInteractions,
  devPreviewModeAfterRefresh,
  devActiveProjectAfterRefresh,
  qaBackToReport,
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run(
        [node_bin, "-e", script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)

    assert out["fetchCalls"] == 0

    expected_labels = {
        "boss": ("Spec", "Run History (33)"),
        "dev": ("Dev Handoff", "Run History (23)"),
        "qa": ("QA Report", "Run History (55)"),
        "uiGrader": ("UI Grade", "Run History (0)"),
        "custom": ("CUSTOM.md", "Run History (1)"),
    }
    for key, (exp_report, exp_history) in expected_labels.items():
        info = out["initial"][key]
        assert info["reportLabel"] == exp_report
        assert info["historyLabel"] == exp_history
        assert info["tabCount"] == 2
        assert info["anyTabBtnClass"] is False
        # DOM order: summary -> subview bar -> primary artifact panel -> activity panel
        assert "agent-summary-panel" in info["childClasses"][0]
        assert "agent-subview-bar" in info["childClasses"][1]
        assert "agent-artifact-panel" in info["childClasses"][2]
        assert "agent-activity-panel" in info["childClasses"][3]
        # WAI-ARIA wiring
        assert info["reportControls"] == info["reportPanelId"]
        assert info["historyControls"] == info["historyPanelId"]
        assert info["reportLabelledBy"] == info["reportTabId"]
        assert info["historyLabelledBy"] == info["historyTabId"]
        assert info["reportPanelRole"] == "tabpanel"
        assert info["historyPanelRole"] == "tabpanel"
        # Document-first default state
        assert info["reportSelected"] == "true"
        assert info["historySelected"] == "false"
        assert info["reportTabIndex"] == 0
        assert info["historyTabIndex"] == -1
        assert info["reportHiddenProp"] is False
        assert info["reportHiddenClass"] is False
        assert info["historyHiddenProp"] is True
        assert info["historyHiddenClass"] is True

    # QA switched to Run History cleanly
    qa_hist = out["qaAfterClick"]
    assert qa_hist["reportSelected"] == "false"
    assert qa_hist["historySelected"] == "true"
    assert qa_hist["reportTabIndex"] == -1
    assert qa_hist["historyTabIndex"] == 0
    assert qa_hist["reportHiddenProp"] is True
    assert qa_hist["reportHiddenClass"] is True
    assert qa_hist["historyHiddenProp"] is False
    assert qa_hist["historyHiddenClass"] is False

    # Auto-refresh preserves QA on Run History while isolating other roles on Report
    assert out["afterAutoRefresh"]["qa"]["historySelected"] == "true"
    assert out["afterAutoRefresh"]["qa"]["historyHiddenProp"] is False
    assert out["afterAutoRefresh"]["qa"]["reportHiddenProp"] is True
    for untouched in ("boss", "dev", "uiGrader"):
        assert out["afterAutoRefresh"][untouched]["reportSelected"] == "true"
        assert out["afterAutoRefresh"][untouched]["reportHiddenProp"] is False
        assert out["afterAutoRefresh"][untouched]["historyHiddenProp"] is True

    # In-panel Run History disclosures keep Run History active
    assert out["qaAfterExpandRuns"]["historySelected"] == "true"
    assert out["qaAfterExpandRuns"]["historyHiddenProp"] is False
    assert out["qaAfterExpandWorkloads"]["historySelected"] == "true"
    assert out["qaAfterExpandWorkloads"]["historyHiddenProp"] is False

    # In-panel Report controls (Raw + project switch) keep Report active & persist across refresh
    assert out["devAfterInteractions"]["reportSelected"] == "true"
    assert out["devAfterInteractions"]["reportHiddenProp"] is False
    assert out["devPreviewModeAfterRefresh"] == "raw"
    assert out["devActiveProjectAfterRefresh"] == "nostromo-tickets"

    # Switching QA back to QA Report restores report view
    assert out["qaBackToReport"]["reportSelected"] == "true"
    assert out["qaBackToReport"]["reportHiddenProp"] is False
    assert out["qaBackToReport"]["historyHiddenProp"] is True


def test_runtime_keyboard_navigation_live_status_covisibility_error_and_xss_safety(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-5, AC-6: Keyboard nav, live header co-visibility, error & XSS safety."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required for DOM harness tests"

    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text
    bundle = _build_agent_view_bundle(js)

    script = (
        _SHARED_DOM_HARNESS
        + r"""
const { ctx, containers, state } = createHarnessContext(["qa", "dev", "ui-grader", "__proto__"]);

function makeBaseAgent(role, overrides = {}) {
  return Object.assign({
    role,
    label: role === "qa" ? "QA" : role,
    description: "Test",
    artifact_filename: "QA_REPORT.md",
    total_runs: 5,
    ok_count: 1,
    pass_count: 4,
    fail_count: 0,
    success_rate_percent: 100.0,
    latest_status: "pass",
    latest_run: null,
    runs: [],
    is_running: false,
    active_ticket_key: null,
    active_stage: null,
    active_cycle: null,
    workload_categories: ["pytest"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  }, overrides);
}

// 1. Live status co-visibility matrix
function inspectSummaryHeader(agent) {
  ctx.renderAgentView(agent);
  const root = containers[agent.role];
  const summaryPanel = root.children[0];
  const header = summaryPanel.children[0];
  const statusCluster = header.children[1];
  const badges = findAll(statusCluster, (n) => n.classList.contains("badge"));
  const liveCtx = findOne(statusCluster, (n) => n.classList.contains("agent-live-context"));
  const kpiSubs = findAll(summaryPanel, (n) => n.classList.contains("kpi-sub")).map(
    (n) => n.textContent
  );
  return {
    badgeCount: badges.length,
    badgeText: badges[0] ? badges[0].textContent : null,
    badgeIsLive: badges[0] ? badges[0].classList.contains("is-live-running") : false,
    liveCtxText: liveCtx ? liveCtx.textContent : null,
    successRateSub: kpiSubs[3] || null,
  };
}

const matrix = {
  crewAndWorkloads: inspectSummaryHeader(makeBaseAgent("qa", {
    is_running: true,
    active_ticket_key: "TKT-0014",
    active_stage: "QA-VERIFY",
    active_cycle: 1,
    active_processes: [{ command: "pytest 1" }, { command: "pytest 2" }],
  })),
  crewOnly: inspectSummaryHeader(makeBaseAgent("dev", {
    is_running: true,
    active_ticket_key: "TKT-0014",
    active_stage: "DEV-IMPLEMENT",
    active_cycle: 2,
  })),
  workloadsOnly: inspectSummaryHeader(makeBaseAgent("ui-grader", {
    is_running: true,
    active_processes: [{ command: "chromium" }],
  })),
  runningEmpty: inspectSummaryHeader(makeBaseAgent("qa", {
    is_running: true,
  })),
  idleWithStatus: inspectSummaryHeader(makeBaseAgent("qa", {
    is_running: false,
    latest_status: "fail",
  })),
  idleNoStatus: inspectSummaryHeader(makeBaseAgent("qa", {
    is_running: false,
    latest_status: null,
  })),
};

// 2. Keyboard navigation (ArrowRight, ArrowLeft, Home, End) & non-interference with 'r'
ctx.renderAgentView(makeBaseAgent("qa"));
const reportBtn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "report");
const historyBtn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history");

function sendKey(targetBtn, key) {
  let prevented = false;
  targetBtn.dispatchEvent("keydown", {
    key,
    preventDefault() { prevented = true; },
  });
  return {
    prevented,
    activeView: state.agentActiveView.qa || "report",
    focusedId: focusedNode ? focusedNode.id : null,
    reportSelected: reportBtn.getAttribute("aria-selected"),
    historySelected: historyBtn.getAttribute("aria-selected"),
  };
}

const kb = {
  ignoreR: sendKey(reportBtn, "r"),
  arrowRight: sendKey(reportBtn, "ArrowRight"),
  arrowLeft: sendKey(historyBtn, "ArrowLeft"),
  endKey: sendKey(reportBtn, "End"),
  homeKey: sendKey(historyBtn, "Home"),
};

// 3. Missing artifacts, artifact error (suppresses Rendered/Raw), XSS & prototype-key safety
ctx.renderAgentView(makeBaseAgent("dev", {
  artifacts: [],
}));
const emptyDocNode = findOne(
  containers.dev,
  (n) => n.classList.contains("empty-state-title")
);
const emptyDocText = emptyDocNode.textContent;

ctx.renderAgentView(makeBaseAgent("dev", {
  artifacts: [{
    project: "nostromo-hq",
    relative_path: ".agent-board/DEV_HANDOFF.md",
    updated_at: "2026-12-09T23:55:00Z",
    line_count: 0,
    size_bytes: 0,
    truncated: false,
    preview: "",
    error: "Permission denied",
    related_files: [],
  }],
}));
const errorModeToggle = findOne(
  containers.dev,
  (n) => n.classList.contains("artifact-mode-toggle")
);
const errorAlert = findOne(containers.dev, (n) => n.classList.contains("alert-danger"));

const xssPayload = "<script>alert(1)</script><img src=x onerror=alert(1)>";
ctx.renderAgentView(makeBaseAgent("__proto__", {
  label: "Proto",
  artifact_filename: xssPayload,
  is_running: true,
  active_ticket_key: xssPayload,
  active_stage: xssPayload,
}));
const protoTags = [];
walk(containers["__proto__"], (n) => protoTags.push(n.tagName));
const protoReportBtn = findOne(
  containers["__proto__"],
  (n) => n.getAttribute("data-agent-view") === "report"
);
const protoLiveCtx = findOne(
  containers["__proto__"],
  (n) => n.classList.contains("agent-live-context")
);

console.log(JSON.stringify({
  matrix,
  kb,
  emptyDocText,
  errorModeTogglePresent: errorModeToggle !== null,
  errorAlertText: errorAlert ? errorAlert.textContent : null,
  protoReportLabel: protoReportBtn.textContent,
  protoLiveCtxText: protoLiveCtx.textContent,
  protoHasScriptTag: protoTags.includes("SCRIPT"),
  protoHasImgTag: protoTags.includes("IMG"),
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run(
        [node_bin, "-e", script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)

    assert out["fetchCalls"] == 0

    # Live status co-visibility & badge discipline (<= 1 badge in summary header)
    m = out["matrix"]
    assert m["crewAndWorkloads"]["badgeCount"] == 1
    assert m["crewAndWorkloads"]["badgeIsLive"] is True
    assert m["crewAndWorkloads"]["badgeText"] == "Running · C1"
    assert m["crewAndWorkloads"]["liveCtxText"] == "TKT-0014 · QA-VERIFY · 2 active workloads"
    assert m["crewAndWorkloads"]["successRateSub"] == "QA-VERIFY · 2 active workloads"

    assert m["crewOnly"]["badgeCount"] == 1
    assert m["crewOnly"]["liveCtxText"] == "TKT-0014 · DEV-IMPLEMENT"
    assert m["crewOnly"]["successRateSub"] == "Active · DEV-IMPLEMENT"

    assert m["workloadsOnly"]["badgeCount"] == 1
    assert m["workloadsOnly"]["liveCtxText"] == "1 active workload"
    assert m["workloadsOnly"]["successRateSub"] == "1 active workload"

    assert m["runningEmpty"]["badgeCount"] == 1
    assert m["runningEmpty"]["liveCtxText"] is None
    assert m["runningEmpty"]["successRateSub"] == "Active"

    assert m["idleWithStatus"]["badgeCount"] == 1
    assert m["idleWithStatus"]["badgeText"] == "FAIL"
    assert m["idleWithStatus"]["liveCtxText"] is None
    assert m["idleWithStatus"]["successRateSub"] == "No active workloads"

    assert m["idleNoStatus"]["badgeCount"] == 1
    assert m["idleNoStatus"]["badgeText"] == "Idle"
    assert m["idleNoStatus"]["liveCtxText"] is None

    # Keyboard navigation & non-interference with global 'r' refresh shortcut
    kb = out["kb"]
    assert kb["ignoreR"]["prevented"] is False
    assert kb["ignoreR"]["activeView"] == "report"
    assert kb["arrowRight"]["prevented"] is True
    assert kb["arrowRight"]["activeView"] == "history"
    assert kb["arrowRight"]["focusedId"] == "agent-qa-tab-history"
    assert kb["arrowLeft"]["prevented"] is True
    assert kb["arrowLeft"]["activeView"] == "report"
    assert kb["arrowLeft"]["focusedId"] == "agent-qa-tab-report"
    assert kb["endKey"]["prevented"] is True
    assert kb["endKey"]["activeView"] == "history"
    assert kb["endKey"]["focusedId"] == "agent-qa-tab-history"
    assert kb["homeKey"]["prevented"] is True
    assert kb["homeKey"]["activeView"] == "report"
    assert kb["homeKey"]["focusedId"] == "agent-qa-tab-report"

    # Empty/error artifact states and XSS/prototype safety
    assert "No workspace project currently has .agent-board/" in out["emptyDocText"]
    assert out["errorModeTogglePresent"] is False
    assert out["errorAlertText"] == "Permission denied"
    assert out["protoReportLabel"] == "<script>alert(1)</script><img src=x onerror=alert(1)>"
    assert "<script>alert(1)</script>" in out["protoLiveCtxText"]
    assert out["protoHasScriptTag"] is False
    assert out["protoHasImgTag"] is False
