"""Adversarial QA GÖDEL Check regression tests for TKT-0021 (Latest Run at Row 1 of Run History).

Probes unstated invariants, backend-to-frontend integration, duplicate-run isolation,
state-transition paradoxes, exact 1-line clamping boundaries, token/badge WCAG AA contrast,
and malformed/XSS payload resilience outside the Developer's own test suite.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import WorkloadsPayload
from tests._static_bundle import extract_agent_view_bundle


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


def _make_client_with_telemetry(
    tmp_path: Path,
    telemetry_lines: list[str],
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> TestClient:
    """Create an isolated TestClient backed by a real runs.jsonl telemetry file."""
    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_text("\n".join(telemetry_lines) + "\n", encoding="utf-8")
    if monkeypatch is not None:
        monkeypatch.setattr(
            "nostromo_hq.app.collect_workloads",
            lambda _settings: WorkloadsPayload(status="ok", user="test-user"),
        )
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=telemetry_file,
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
        crew_log_dir=tmp_path / "crew-runs",
        crew_state_dir=tmp_path / "crew-state",
    )
    return TestClient(create_app(settings))


def test_godel_probe1_real_api_agents_end_to_end_chronological_and_status_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 1: Real runs.jsonl -> GET /api/agents -> real app.js renderAgents()."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    # Build a realistic runs.jsonl containing:
    # - 55 QA runs (including out-of-order lines, mixed-case roles, malformed JSON,
    #   and same-timestamp tie-breaking where Cycle 1 FAIL precedes Cycle 2 PASS)
    # - 1 Dev run (single-run boundary — must render 1 real <tr>, never .table-empty)
    # - 5 UI-Grader runs (exact DEFAULT_AGENT_RUNS_LIMIT — no disclosure bar)
    # - 0 Boss runs (empty boundary — Idle badge, empty state row, 0 .run-row-latest)
    lines: list[str] = [
        "not valid json at all",
        '["json-array-not-object"]',
    ]

    # 53 older QA runs
    for idx in range(53):
        hour = 1 + (idx // 60)
        minute = idx % 60
        lines.append(
            json.dumps(
                {
                    "ts": f"2026-12-09T{hour:02d}:{minute:02d}:00Z",
                    "project": "nostromo-hq",
                    "role": "QA" if idx % 2 == 0 else "qa",
                    "status": "pass" if idx % 3 == 0 else "fail",
                    "notes": f"Historical QA run #{idx + 1}",
                }
            )
        )

    # Same-timestamp tie-breaker: Cycle 1 FAIL written before Cycle 2 PASS at identical ts
    # -> collect_telemetry sorts by (ts, line_no) descending, so Cycle 2 PASS MUST be runs[0]
    lines.append(
        json.dumps(
            {
                "ts": "2026-12-10T03:30:00Z",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "fail",
                "notes": "TKT-0021 Cycle 1 FAIL: row 1 showed stale prior run",
            }
        )
    )
    lines.append(
        json.dumps(
            {
                "ts": "2026-12-10T03:30:00Z",
                "project": "nostromo-hq",
                "role": "QA",
                "status": "pass",
                "notes": "TKT-0021 Cycle 2 PASS: 247/247 tests passed at 048ebbe",
            }
        )
    )

    # 1 Dev run
    lines.append(
        json.dumps(
            {
                "ts": "2026-12-10T03:25:00Z",
                "project": "nostromo-hq",
                "role": "Dev",
                "status": "ok",
                "notes": "TKT-0021 single dev implementation run",
            }
        )
    )

    # 5 UI-Grader runs (exact DEFAULT_AGENT_RUNS_LIMIT)
    for idx in range(5):
        lines.append(
            json.dumps(
                {
                    "ts": f"2026-12-10T02:0{idx}:00Z",
                    "project": "nostromo-hq",
                    "role": "UI-Grader",
                    "status": "pass" if idx == 4 else "fail",
                    "notes": f"TKT-0021 UI-Grader run #{idx + 1}",
                }
            )
        )

    client = _make_client_with_telemetry(tmp_path, lines, monkeypatch=monkeypatch)
    resp = client.get("/api/agents")
    assert resp.status_code == 200
    api_payload = resp.json()

    # Verify backend schema invariants remain untouched
    by_role = {a["role"]: a for a in api_payload["agents"]}
    assert by_role["qa"]["total_runs"] == 55
    assert len(by_role["qa"]["runs"]) == 50
    assert by_role["qa"]["latest_status"] == "pass"
    assert by_role["qa"]["latest_run"] == by_role["qa"]["runs"][0]
    assert by_role["qa"]["runs"][0]["status"] == "pass"
    assert by_role["qa"]["runs"][1]["status"] == "fail"
    assert by_role["dev"]["total_runs"] == 1
    assert by_role["ui-grader"]["total_runs"] == 5
    assert by_role["boss"]["total_runs"] == 0

    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const payload = JSON.parse(process.env.API_PAYLOAD);
const roles = payload.agents.map((a) => a.role);
const { ctx, containers, tabStatusBadges } = createHarnessContext(roles);

ctx.renderAgents(payload);

function snapshot(role) {
  const root = containers[role];
  const tab = tabStatusBadges[role];
  const headerBadge = findOne(
    findOne(root, (n) => n.classList.contains("agent-summary-status")),
    (n) => n.classList.contains("badge")
  );
  const switcherBtn = findOne(root, (n) => n.getAttribute("data-agent-view") === "history");
  const actPanel = findOne(root, (n) => n.classList.contains("agent-activity-panel"));
  const panelMeta = actPanel.children[0].children[0].children[1].textContent;
  const subHeaders = findAll(actPanel, (n) => n.classList.contains("agent-subsection-header"));
  const tbody = findOne(actPanel, (n) => n.tagName === "TBODY");
  const rows = tbody.children;
  const emptyCell = findOne(tbody, (n) => n.classList.contains("table-empty"));
  const discBar = findOne(actPanel, (n) => n.classList.contains("table-disclosure-bar"));
  const latestRows = findAll(tbody, (n) => n.classList.contains("run-row-latest"));
  const row1Status = rows[0] && rows[0].children[2]
    ? findOne(rows[0].children[2], (n) => n.classList.contains("badge"))
    : null;
  const row2Status = rows[1] && rows[1].children[2]
    ? findOne(rows[1].children[2], (n) => n.classList.contains("badge"))
    : null;
  return {
    tabLabel: tab.textContent,
    tabClass: tab.className,
    headerLabel: headerBadge.textContent,
    headerClass: headerBadge.className,
    switcherLabel: switcherBtn.textContent,
    panelMeta,
    historyHeading: subHeaders[1].children[0].textContent,
    historyMeta: subHeaders[1].children[1].textContent,
    rowCount: rows.length,
    emptyText: emptyCell ? emptyCell.textContent : null,
    latestRowCount: latestRows.length,
    row1DataLatest: rows[0] ? rows[0].getAttribute("data-latest-run") : null,
    row1StatusText: row1Status ? row1Status.textContent : null,
    row1StatusClass: row1Status ? row1Status.className : null,
    row1Notes: rows[0] && rows[0].children[3] ? textOf(rows[0].children[3]) : null,
    row2DataLatest: rows[1] ? rows[1].getAttribute("data-latest-run") : null,
    row2StatusText: row2Status ? row2Status.textContent : null,
    row2StatusClass: row2Status ? row2Status.className : null,
    discBtnText: discBar ? discBar.children[1].textContent : null,
    containsEarlier: /earlier/i.test(textOf(root)),
  };
}

const initial = {
  boss: snapshot("boss"),
  dev: snapshot("dev"),
  qa: snapshot("qa"),
  uiGrader: snapshot("ui-grader"),
  bossMeta: ctx.els.bossAgentDetailsMeta.textContent,
};

// Expand QA Run History to all 50 loaded runs
findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history").click();
findOne(containers.qa, (n) => n.classList.contains("btn-disclosure")).click();
const qaExpanded = snapshot("qa");

console.log(JSON.stringify({ initial, qaExpanded, fetchCalls }));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle, "API_PAYLOAD": json.dumps(api_payload)}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    # QA: 55 total / 50 loaded, Cycle 2 PASS at row 1, Cycle 1 FAIL at row 2
    qa = out["initial"]["qa"]
    assert qa["tabLabel"] == "PASS"
    assert "badge-ok" in qa["tabClass"].split()
    assert qa["headerLabel"] == "PASS"
    assert "badge-ok" in qa["headerClass"].split()
    assert qa["switcherLabel"] == "Run History (55)"
    assert qa["panelMeta"] == "50 of 55 runs"
    assert qa["historyHeading"] == "Run History"
    assert qa["historyMeta"] == "Showing 5 of 50 runs · role=qa"
    assert qa["rowCount"] == 5
    assert qa["latestRowCount"] == 1
    assert qa["row1DataLatest"] == "true"
    assert qa["row1StatusText"] == "PASS"
    assert "badge-ok" in qa["row1StatusClass"].split()
    assert "Cycle 2 PASS" in qa["row1Notes"]
    assert qa["row2DataLatest"] is None
    assert qa["row2StatusText"] == "FAIL"
    assert "badge-danger" in qa["row2StatusClass"].split()
    assert qa["discBtnText"] == "Show all 50 runs"
    assert qa["containsEarlier"] is False

    qa_exp = out["qaExpanded"]
    assert qa_exp["rowCount"] == 50
    assert qa_exp["historyMeta"] == "Showing 50 of 50 runs · role=qa"
    assert qa_exp["discBtnText"] == "Show fewer"
    assert qa_exp["latestRowCount"] == 1
    assert qa_exp["row1StatusText"] == "PASS"

    # Dev: exactly 1 run -> 1 real row marked Latest, never placeholder
    dev = out["initial"]["dev"]
    assert dev["tabLabel"] == "OK"
    assert dev["headerLabel"] == "OK"
    assert dev["row1StatusText"] == "OK"
    assert dev["rowCount"] == 1
    assert dev["emptyText"] is None
    assert dev["latestRowCount"] == 1
    assert dev["row1DataLatest"] == "true"
    assert dev["historyMeta"] == "Showing 1 of 1 runs · role=dev"
    assert dev["discBtnText"] is None

    # UI-Grader: exactly 5 runs -> no disclosure bar, row 1 PASS, row 2 FAIL
    uig = out["initial"]["uiGrader"]
    assert uig["tabLabel"] == "PASS"
    assert uig["headerLabel"] == "PASS"
    assert uig["row1StatusText"] == "PASS"
    assert uig["row2StatusText"] == "FAIL"
    assert uig["rowCount"] == 5
    assert uig["latestRowCount"] == 1
    assert uig["historyMeta"] == "Showing 5 of 5 runs · role=ui-grader"
    assert uig["discBtnText"] is None

    # Boss: 0 runs -> Idle, empty row, 0 Latest rows, boss details meta updated
    boss = out["initial"]["boss"]
    assert boss["tabLabel"] == "Idle"
    assert boss["headerLabel"] == "Idle"
    assert boss["emptyText"] == "No Boss runs recorded yet."
    assert boss["latestRowCount"] == 0
    assert boss["historyMeta"] == "Showing 0 of 0 runs · role=boss"
    assert boss["discBtnText"] is None
    assert out["initial"]["bossMeta"] == "0 runs · N/A · SPEC.md"


def test_godel_probe2_duplicate_identical_runs_at_row1_and_row2_isolation(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Byte-identical runs[0] & runs[1] only mark row 1 Latest & isolate expand."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client_with_telemetry(tmp_path, [])
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const { ctx, containers } = createHarnessContext(["qa"]);

const duplicateNote =
  "TKT-0021 Cycle 2 PASS: duplicate telemetry line emitted in the exact same second " +
  "with long prose exceeding both the 110-char Latest Activity and 140-char row limits.";

const identicalRunA = {
  ts: "2026-12-10T03:30:00Z",
  project: "nostromo-hq",
  role: "qa",
  status: "pass",
  notes: duplicateNote,
};
const identicalRunB = { ...identicalRunA };

const agent = {
  role: "qa",
  label: "QA",
  description: "QA role",
  artifact_filename: "QA_REPORT.md",
  total_runs: 2,
  ok_count: 0,
  pass_count: 2,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: "pass",
  latest_run: identicalRunA,
  runs: [identicalRunA, identicalRunB],
  is_running: false,
  active_ticket_key: null,
  active_stage: null,
  active_cycle: null,
  workload_categories: ["pytest"],
  active_processes: [],
  active_containers: [],
  artifacts: [],
};

ctx.renderAgentView(agent);

function readTriplet() {
  const root = containers.qa;
  const latestBox = findOne(root, (n) => n.classList.contains("agent-latest-box"));
  const latestBtn = findOne(latestBox, (n) => n.classList.contains("btn-text-toggle"));
  const tbody = findOne(root, (n) => n.tagName === "TBODY");
  const r1 = tbody.children[0];
  const r2 = tbody.children[1];
  const r1Btn = findOne(r1, (n) => n.classList.contains("btn-text-toggle"));
  const r2Btn = findOne(r2, (n) => n.classList.contains("btn-text-toggle"));
  return {
    r1IsLatest:
      r1.classList.contains("run-row-latest") &&
      r1.getAttribute("data-latest-run") === "true",
    r1TagCount: findAll(r1, (n) => n.classList.contains("run-latest-tag")).length,
    r2IsLatest:
      r2.classList.contains("run-row-latest") ||
      r2.getAttribute("data-latest-run") === "true",
    r2TagCount: findAll(r2, (n) => n.classList.contains("run-latest-tag")).length,
    latestId: latestBtn.getAttribute("aria-controls"),
    r1Id: r1Btn.getAttribute("aria-controls"),
    r2Id: r2Btn.getAttribute("aria-controls"),
    latestExp: latestBtn.getAttribute("aria-expanded"),
    r1Exp: r1Btn.getAttribute("aria-expanded"),
    r2Exp: r2Btn.getAttribute("aria-expanded"),
  };
}

const before = readTriplet();

// Expand ONLY row 1 -> Latest Activity AND row 2 MUST stay collapsed
const row1Toggle = findOne(
  findOne(containers.qa, (n) => n.tagName === "TBODY").children[0],
  (n) => n.classList.contains("btn-text-toggle")
);
row1Toggle.click();
const afterExpandRow1 = readTriplet();

// Re-render on simulated poll -> row 1 stays expanded, row 2 & Latest Activity stay collapsed
ctx.renderAgentView(agent);
const afterPoll = readTriplet();

console.log(JSON.stringify({ before, afterExpandRow1, afterPoll, fetchCalls }));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    b = out["before"]
    assert b["r1IsLatest"] is True
    assert b["r1TagCount"] == 1
    assert b["r2IsLatest"] is False
    assert b["r2TagCount"] == 0
    assert len({b["latestId"], b["r1Id"], b["r2Id"]}) == 3
    assert (b["latestExp"], b["r1Exp"], b["r2Exp"]) == ("false", "false", "false")

    a1 = out["afterExpandRow1"]
    assert (a1["latestExp"], a1["r1Exp"], a1["r2Exp"]) == ("false", "true", "false")

    ap = out["afterPoll"]
    assert (ap["latestExp"], ap["r1Exp"], ap["r2Exp"]) == ("false", "true", "false")


def test_godel_probe3_lifecycle_state_transitions_live_to_idle_rotation_and_expand_persistence(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Live->Idle tooltip cleanup, log-rotation shrink, & expand persistence."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client_with_telemetry(tmp_path, [])
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const { ctx, containers, tabStatusBadges } = createHarnessContext(["qa"]);

const longNote =
  "TKT-0021 Cycle 2 PASS: verified all acceptance criteria and preserved expanded Latest Activity" +
  " across Run History switch and background refresh polls without flicker.";

function makeAgent({ runs, isRunning = false, cycle = null, stage = null, ticket = null }) {
  return {
    role: "qa",
    label: "QA",
    description: "QA role",
    artifact_filename: "QA_REPORT.md",
    total_runs: runs.length,
    ok_count: 0,
    pass_count: runs.filter((r) => r.status === "pass").length,
    fail_count: runs.filter((r) => r.status === "fail").length,
    success_rate_percent: runs.length ? 50.0 : null,
    latest_status: runs[0] ? runs[0].status : null,
    latest_run: runs[0] || null,
    runs,
    is_running: isRunning,
    active_ticket_key: ticket,
    active_stage: stage,
    active_cycle: cycle,
    workload_categories: ["pytest"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  };
}

function inspect() {
  const root = containers.qa;
  const tab = tabStatusBadges.qa;
  const headerBadge = findOne(
    findOne(root, (n) => n.classList.contains("agent-summary-status")),
    (n) => n.classList.contains("badge")
  );
  const latestBox = findOne(root, (n) => n.classList.contains("agent-latest-box"));
  const latestP = findOne(latestBox, (n) => n.classList.contains("agent-latest-notes"));
  const latestStruct = findOne(latestBox, (n) => n.classList.contains("note-structured"));
  const latestBtn = findOne(latestBox, (n) => n.classList.contains("btn-text-toggle"));
  const tbody = findOne(root, (n) => n.tagName === "TBODY");
  const rows = tbody.children;
  const discBar = findOne(root, (n) => n.classList.contains("table-disclosure-bar"));
  const r1Badge = rows[0] && rows[0].children[2]
    ? findOne(rows[0].children[2], (n) => n.classList.contains("badge"))
    : null;
  const r2Badge = rows[1] && rows[1].children[2]
    ? findOne(rows[1].children[2], (n) => n.classList.contains("badge"))
    : null;
  return {
    tabLabel: tab.textContent,
    tabClass: tab.className,
    tabTooltip: tab.getAttribute("data-tooltip"),
    headerLabel: headerBadge.textContent,
    headerClass: headerBadge.className,
    latestBoxHidden: latestBox.hidden && latestBox.classList.contains("hidden"),
    latestPClass: latestP ? latestP.className : null,
    latestStructHidden: latestStruct ? latestStruct.classList.contains("hidden") : null,
    latestBtnExpanded: latestBtn ? latestBtn.getAttribute("aria-expanded") : null,
    rowCount: rows.length,
    latestRowCount: findAll(tbody, (n) => n.classList.contains("run-row-latest")).length,
    hasEmptyCell: Boolean(findOne(tbody, (n) => n.classList.contains("table-empty"))),
    r1BadgeText: r1Badge ? r1Badge.textContent : null,
    r2BadgeText: r2Badge ? r2Badge.textContent : null,
    hasDisclosure: Boolean(discBar),
  };
}

// Step 1: Running C2 while last completed run is FAIL
const c1Fail = {
  ts: "2026-12-10T02:00:00Z",
  project: "nostromo-hq",
  role: "qa",
  status: "fail",
  notes: "Cycle 1 FAIL",
};
ctx.renderAgentView(
  makeAgent({
    runs: [c1Fail],
    isRunning: true,
    cycle: 2,
    stage: "QA-VERIFY",
    ticket: "TKT-0021",
  })
);
const step1Running = inspect();

// Step 2: Cycle 2 completes with PASS -> tooltip & live class cleared, row 1=PASS, row 2=FAIL
const c2Pass = {
  ts: "2026-12-10T03:00:00Z",
  project: "nostromo-hq",
  role: "qa",
  status: "pass",
  notes: longNote,
};
const step2Agent = makeAgent({ runs: [c2Pass, c1Fail], isRunning: false });
ctx.renderAgentView(step2Agent);
const step2Idle = inspect();

// Step 3: Expand Latest Activity on Report, switch to Run History, poll, then switch back
const qaLatestBtn = findOne(
  findOne(containers.qa, (n) => n.classList.contains("agent-latest-box")),
  (n) => n.classList.contains("btn-text-toggle")
);
qaLatestBtn.click();
findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history").click();
const step3OnHistory = inspect();
ctx.renderAgentView(step2Agent);
const step3AfterPoll = inspect();
findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "report").click();
const step3BackReport = inspect();

// Step 4: On Run History with 6 runs expanded, simulate log rotation 6 -> 1 -> 0 -> 2
const sixRuns = Array.from({ length: 6 }, (_, i) => ({
  ts: `2026-12-10T03:0${5 - i}:00Z`,
  project: "nostromo-hq",
  role: "qa",
  status: i === 0 ? "pass" : "fail",
  notes: `Run #${6 - i}`,
}));
ctx.renderAgentView(makeAgent({ runs: sixRuns }));
findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history").click();
findOne(containers.qa, (n) => n.classList.contains("btn-disclosure")).click();
const step4SixExpanded = inspect();

ctx.renderAgentView(makeAgent({ runs: [sixRuns[0]] }));
const step4ShrinkTo1 = inspect();

ctx.renderAgentView(makeAgent({ runs: [] }));
const step4ShrinkTo0 = inspect();

ctx.renderAgentView(makeAgent({ runs: [sixRuns[0], sixRuns[1]] }));
const step4GrowTo2 = inspect();

console.log(JSON.stringify({
  step1Running,
  step2Idle,
  step3OnHistory,
  step3AfterPoll,
  step3BackReport,
  step4SixExpanded,
  step4ShrinkTo1,
  step4ShrinkTo0,
  step4GrowTo2,
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    # Step 1: Running C2 with tooltip, row 1 FAIL
    s1 = out["step1Running"]
    assert s1["tabLabel"] == "Running · C2"
    assert "is-live-running" in s1["tabClass"].split()
    assert s1["tabTooltip"] == "TKT-0021 · QA-VERIFY"
    assert s1["r1BadgeText"] == "FAIL"

    # Step 2: Idle PASS, tooltip removed, is-live-running removed, row 1 PASS, row 2 FAIL
    s2 = out["step2Idle"]
    assert s2["tabLabel"] == "PASS"
    assert "badge-ok" in s2["tabClass"].split()
    assert "is-live-running" not in s2["tabClass"].split()
    assert s2["tabTooltip"] is None
    assert s2["headerLabel"] == "PASS"
    assert s2["r1BadgeText"] == "PASS"
    assert s2["r2BadgeText"] == "FAIL"

    # Step 3: Expand Latest Activity -> Run History hides it -> Poll -> Back to Report stays open
    assert out["step3OnHistory"]["latestBoxHidden"] is True
    assert out["step3AfterPoll"]["latestBoxHidden"] is True
    s3r = out["step3BackReport"]
    assert s3r["latestBoxHidden"] is False
    assert s3r["latestBtnExpanded"] == "true"
    assert s3r["latestStructHidden"] is False
    assert "is-clamped-1" not in s3r["latestPClass"].split()

    # Step 4: Log rotation shrink 6 -> 1 -> 0 -> 2 while staying on Run History
    assert out["step4SixExpanded"]["rowCount"] == 6
    assert out["step4SixExpanded"]["hasDisclosure"] is True
    assert out["step4SixExpanded"]["latestBoxHidden"] is True

    s4_1 = out["step4ShrinkTo1"]
    assert s4_1["rowCount"] == 1
    assert s4_1["hasEmptyCell"] is False
    assert s4_1["latestRowCount"] == 1
    assert s4_1["hasDisclosure"] is False
    assert s4_1["latestBoxHidden"] is True

    s4_0 = out["step4ShrinkTo0"]
    assert s4_0["tabLabel"] == "Idle"
    assert s4_0["hasEmptyCell"] is True
    assert s4_0["latestRowCount"] == 0
    assert s4_0["hasDisclosure"] is False
    assert s4_0["latestBoxHidden"] is True

    s4_2 = out["step4GrowTo2"]
    assert s4_2["tabLabel"] == "PASS"
    assert s4_2["rowCount"] == 2
    assert s4_2["latestRowCount"] == 1
    assert s4_2["r1BadgeText"] == "PASS"
    assert s4_2["r2BadgeText"] == "FAIL"
    assert s4_2["latestBoxHidden"] is True


def test_godel_probe4_exact_clamp_boundaries_tokens_fallback_and_full_wcag_contrast(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: 110/111 char & 2-line boundaries, inline tokens, fallback & WCAG AA."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client_with_telemetry(tmp_path, [])
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    # 1. Exact WCAG AA contrast audit for ALL note-token chips + badges over row-1 tint & hover
    root_block = _extract_css_rule_block(css, ":root")
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_block))

    row1_bg_rgb = _blend_rgba((92, 184, 255), 0.07, tokens["--bg-input"])
    row1_bg_hex = "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in row1_bg_rgb))
    hover_hex = tokens["--bg-hover"]

    # Inline note tokens composited over BOTH row-1 tint and hover background
    token_specs = [
        ("--info-text", (56, 189, 248), 0.10),
        ("--neutral-text", (148, 163, 184), 0.12),
        ("--ok-text", (34, 197, 94), 0.10),
        ("--warn-text", (234, 179, 8), 0.12),
    ]
    for fg_token, chip_rgb, chip_alpha in token_specs:
        fg = _hex_to_rgb(tokens[fg_token])
        for base_hex in (row1_bg_hex, hover_hex):
            chip_bg = _blend_rgba(chip_rgb, chip_alpha, base_hex)
            ratio = _contrast_ratio(fg, chip_bg)
            assert ratio >= 4.5, f"{fg_token} chip over {base_hex} failed WCAG AA: {ratio:.2f}"

    # All status badge variants
    for variant in ("ok", "warn", "danger", "neutral", "info"):
        ratio = _contrast_ratio(
            _hex_to_rgb(tokens[f"--{variant}-text"]),
            _hex_to_rgb(tokens[f"--{variant}-bg"]),
        )
        assert ratio >= 4.5, f".badge-{variant} failed WCAG AA: {ratio:.2f}"

    # Mobile touch target sizes (>= 34px) & CSS cascade ordering invariants
    assert ".btn-disclosure" in css
    assert ".btn-text-toggle" in css
    assert "min-height: 34px" in css
    assert "min-height: 36px" in css
    hidden_block = _extract_css_rule_block(css, ".hidden")
    assert "display: none !important" in hidden_block
    assert css.index(".data-table tbody tr.run-row-latest {") < css.index(
        ".data-table tbody tr.run-row-latest:hover {"
    )
    assert css.index(".agent-latest-notes.note-text {") < css.index(
        ".agent-latest-notes.note-text.is-fallback {"
    )

    # 2. Exact clamp boundaries (110 vs 111 chars, 125-char asymmetric window, 2-line short note,
    #    inline token rendering inside .is-clamped-1, and empty-note fallback class)
    script = (
        _AGENT_VM_HARNESS
        + r"""
const { ctx, containers } = createHarnessContext(["qa"]);

function renderWithNote(notes) {
  const run = {
    ts: "2026-12-10T03:30:00Z",
    project: "nostromo-hq",
    role: "qa",
    status: "pass",
    notes,
  };
  ctx.renderAgentView({
    role: "qa",
    label: "QA",
    description: "QA role",
    artifact_filename: "QA_REPORT.md",
    total_runs: 1,
    ok_count: 0,
    pass_count: 1,
    fail_count: 0,
    success_rate_percent: 100.0,
    latest_status: "pass",
    latest_run: run,
    runs: [run],
    is_running: false,
    active_ticket_key: null,
    active_stage: null,
    active_cycle: null,
    workload_categories: ["pytest"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  });
  const root = containers.qa;
  const latestBox = findOne(root, (n) => n.classList.contains("agent-latest-box"));
  const latestP = findOne(latestBox, (n) => n.classList.contains("agent-latest-notes"));
  const latestBtn = findOne(latestBox, (n) => n.classList.contains("btn-text-toggle"));
  const latestTokens = findAll(latestP, (n) => n.classList.contains("note-token")).map((n) => ({
    cls: n.className,
    txt: n.textContent,
  }));
  const row1 = findOne(root, (n) => n.tagName === "TBODY").children[0];
  const row1P = findOne(row1, (n) => n.classList.contains("note-text"));
  const row1Btn = findOne(row1, (n) => n.classList.contains("btn-text-toggle"));
  return {
    latestPClass: latestP ? latestP.className : null,
    latestHasToggle: Boolean(latestBtn),
    latestTokens,
    row1PClass: row1P ? row1P.className : null,
    row1HasToggle: Boolean(row1Btn),
  };
}

const exact110 = "A".repeat(110);
const exact111 = "A".repeat(111);
const window125WithTokens =
  "TKT-0021 Cycle 2 PASS at 048ebbe with 247/247 tests passed — " + "x".repeat(64);
const shortTwoLines = "Line one\nLine two";
const emptyWhitespace = "   \n  ";

console.log(JSON.stringify({
  exact110: renderWithNote(exact110),
  exact111: renderWithNote(exact111),
  window125WithTokens: renderWithNote(window125WithTokens),
  shortTwoLines: renderWithNote(shortTwoLines),
  emptyWhitespace: renderWithNote(emptyWhitespace),
  window125Len: window125WithTokens.length,
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0
    assert 111 <= out["window125Len"] <= 140

    # 110 chars: NOT clamped in Latest Activity or row 1
    assert "is-clamped-1" not in out["exact110"]["latestPClass"].split()
    assert out["exact110"]["latestHasToggle"] is False
    assert out["exact110"]["row1HasToggle"] is False

    # 111 chars: clamped in Latest Activity (.is-clamped-1), NOT clamped in row 1 (<= 140)
    assert "is-clamped-1" in out["exact111"]["latestPClass"].split()
    assert out["exact111"]["latestHasToggle"] is True
    assert out["exact111"]["row1HasToggle"] is False

    # 125 chars with tokens: clamped in Latest Activity with inline tokens; row 1 unclamped
    w125 = out["window125WithTokens"]
    assert "is-clamped-1" in w125["latestPClass"].split()
    assert w125["latestHasToggle"] is True
    assert w125["row1HasToggle"] is False
    token_texts = [t["txt"] for t in w125["latestTokens"]]
    assert "TKT-0021" in token_texts
    assert "048ebbe" in token_texts
    assert "247/247 tests passed" in token_texts

    # Short 2-line note: clamped in Latest Activity (maxLines=1), unclamped in row 1 (maxLines=2)
    assert "is-clamped-1" in out["shortTwoLines"]["latestPClass"].split()
    assert out["shortTwoLines"]["latestHasToggle"] is True
    assert out["shortTwoLines"]["row1HasToggle"] is False

    # Whitespace-only note: falls back cleanly with .agent-latest-notes.note-text.is-fallback
    ew = out["emptyWhitespace"]
    assert set(ew["latestPClass"].split()) >= {"agent-latest-notes", "note-text", "is-fallback"}
    assert "is-fallback" in ew["row1PClass"].split()
    assert ew["latestHasToggle"] is False


def test_godel_probe5_adversarial_sparse_unicode_xss_status_and_keyboard_wraparound(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Sparse runs, null total_runs, XSS in status, Unicode/RTL & ArrowLeft wrap."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    client = _make_client_with_telemetry(tmp_path, [])
    js = client.get("/static/app.js").text
    bundle = _build_real_agent_bundle(js)

    script = (
        _AGENT_VM_HARNESS
        + r"""
const { ctx, containers, tabStatusBadges } = createHarnessContext(["dev", "qa"]);

// 1. agentStatusBadgeMeta defensive checks on null / undefined / empty object
const metaNull = ctx.agentStatusBadgeMeta(null);
const metaEmpty = ctx.agentStatusBadgeMeta({});

// 2. Sparse runs with null/undefined + total_runs=null + XSS status & Unicode/RTL notes
const validRun = {
  ts: "2026-12-10T03:35:00Z",
  project: "nostromo-🚀-اختبار",
  role: "dev",
  status: "<svg onload=alert(1)>",
  notes: "مرحبا العالم 日本語テスト 🚀 <iframe src=javascript:alert(1)>",
};
ctx.renderAgentView({
  role: "dev",
  label: "Dev",
  description: "Dev role",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: null,
  ok_count: 0,
  pass_count: 0,
  fail_count: 0,
  success_rate_percent: null,
  latest_status: null,
  latest_run: null,
  runs: [null, undefined, validRun],
  is_running: false,
  active_ticket_key: null,
  active_stage: null,
  active_cycle: null,
  workload_categories: ["pytest"],
  active_processes: [],
  active_containers: [],
  artifacts: [],
});

const devRoot = containers.dev;
const devSwitcher = findOne(devRoot, (n) => n.getAttribute("data-agent-view") === "history");
const devTbody = findOne(devRoot, (n) => n.tagName === "TBODY");
const devRow1 = devTbody.children[0];
const devInjected = findAll(devRoot, (n) => ["SVG", "IFRAME", "SCRIPT", "IMG"].includes(n.tagName));
const devTitles = findAll(devRoot, (n) => n.hasAttribute("title") || Boolean(n.title));

// 3. Keyboard ArrowLeft wrap-around on QA: Report -> History -> Report
const qaSingleRun = {
  ts: "2026-12-10T03:30:00Z",
  project: "nostromo-hq",
  role: "qa",
  status: "pass",
  notes: "ok",
};
ctx.renderAgentView({
  role: "qa",
  label: "QA",
  description: "QA role",
  artifact_filename: "QA_REPORT.md",
  total_runs: 1,
  ok_count: 0,
  pass_count: 1,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: "pass",
  latest_run: qaSingleRun,
  runs: [qaSingleRun],
  is_running: false,
  active_ticket_key: null,
  active_stage: null,
  active_cycle: null,
  workload_categories: ["pytest"],
  active_processes: [],
  active_containers: [],
  artifacts: [],
});

const qaRoot = containers.qa;
const qaReportBtn = findOne(qaRoot, (n) => n.getAttribute("data-agent-view") === "report");
const qaHistBtn = findOne(qaRoot, (n) => n.getAttribute("data-agent-view") === "history");
const qaLatestBox = findOne(qaRoot, (n) => n.classList.contains("agent-latest-box"));

qaReportBtn.dispatchEvent("keydown", { key: "ArrowLeft", preventDefault() {} });
const afterLeft1 = {
  latestHidden: qaLatestBox.hidden && qaLatestBox.classList.contains("hidden"),
  focusedId: focusedNode ? focusedNode.id : null,
  histTabId: qaHistBtn.id,
  reportTabIndex: qaReportBtn.tabIndex,
  histTabIndex: qaHistBtn.tabIndex,
  histSelected: qaHistBtn.getAttribute("aria-selected"),
};

qaHistBtn.dispatchEvent("keydown", { key: "ArrowLeft", preventDefault() {} });
const afterLeft2 = {
  latestHidden: qaLatestBox.hidden || qaLatestBox.classList.contains("hidden"),
  focusedId: focusedNode ? focusedNode.id : null,
  reportTabId: qaReportBtn.id,
  reportTabIndex: qaReportBtn.tabIndex,
  histTabIndex: qaHistBtn.tabIndex,
  reportSelected: qaReportBtn.getAttribute("aria-selected"),
};

console.log(JSON.stringify({
  metaNull,
  metaEmpty,
  dev: {
    tabLabel: tabStatusBadges.dev.textContent,
    switcherLabel: devSwitcher.textContent,
    rowCount: devTbody.children.length,
    row1IsLatest: devRow1.getAttribute("data-latest-run") === "true",
    row1Status: findOne(devRow1.children[2], (n) => n.classList.contains("badge")).textContent,
    row1Project: textOf(devRow1.children[1]),
    row1Notes: textOf(devRow1.children[3]),
    injectedCount: devInjected.length,
    titleCount: devTitles.length,
  },
  afterLeft1,
  afterLeft2,
  fetchCalls,
}));
"""
    )

    env = {**os.environ, "FN_BUNDLE": bundle}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["fetchCalls"] == 0

    assert out["metaNull"]["label"] == "Idle"
    assert out["metaEmpty"]["label"] == "Idle"

    dev = out["dev"]
    assert dev["switcherLabel"] == "Run History (1)"
    assert dev["rowCount"] == 1
    assert dev["row1IsLatest"] is True
    assert dev["tabLabel"] == "<SVG ONLOAD=ALERT(1)>"
    assert dev["row1Status"] == "<SVG ONLOAD=ALERT(1)>"
    assert dev["row1Project"] == "nostromo-🚀-اختبار"
    assert "日本語テスト" in dev["row1Notes"]
    assert "<iframe src=javascript:alert(1)>" in dev["row1Notes"]
    assert dev["injectedCount"] == 0
    assert dev["titleCount"] == 0

    l1 = out["afterLeft1"]
    assert l1["latestHidden"] is True
    assert l1["focusedId"] == l1["histTabId"]
    assert l1["reportTabIndex"] == -1
    assert l1["histTabIndex"] == 0
    assert l1["histSelected"] == "true"

    l2 = out["afterLeft2"]
    assert l2["latestHidden"] is False
    assert l2["focusedId"] == l2["reportTabId"]
    assert l2["reportTabIndex"] == 0
    assert l2["histTabIndex"] == -1
    assert l2["reportSelected"] == "true"
