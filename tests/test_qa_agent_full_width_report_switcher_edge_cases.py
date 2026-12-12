"""QA GÖDEL Check adversarial regression tests for TKT-0014.

Probes unstated invariants, boundary paradoxes, and unmocked integration paths
outside the Developer's own tests:
1. Unmocked end-to-end integration: real collect_agents() payload fed into
   unmocked app.js Markdown renderer, structured token highlighter, workload
   cards, and renderAgents (no mocked createArtifactPreviewElement/notes).
2. Six-way state orthogonality, Boss #boss-agent-details non-mutation lifecycle,
   and auto-refresh persistence torture across all 4 roles.
3. Boundary & malformed-payload paradoxes: non-finite total_runs, deduplicated
   single-run vs capped-50 runs, mixed process+container live workloads,
   ticket-only/stage-only/orphaned-workload headers, and prototype-chain role keys.
4. Whole-page global DOM ID uniqueness (static index.html + all 4 rendered roles),
   WAI-ARIA bi-directional wiring, keyboard wrap-around/idempotency, and real
   bubbling coexistence with handleGlobalKeydown ('r' refresh shortcut).
5. CSS cascade specificity & order audit (.is-active after :hover, .hidden
   !important, 12-column grid parity on .agent-view & .agent-view-subgrid, zero
   span-6 regressions anywhere in styles.css, WCAG AA across panel & card BGs).
"""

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
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    ContainerWorkload,
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    ProcessWorkload,
    WorkloadsPayload,
)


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


def _extract_js_function(js_source: str, func_name: str) -> str:
    """Extract a named JS function via balanced brace scanning."""
    match = re.search(
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
        js_source,
    )
    assert match is not None, f"Function {func_name!r} not found"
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

    raise AssertionError(f"Unbalanced braces in {func_name!r}")


def _build_unmocked_agent_runtime_source(js_source: str) -> str:
    """Slice real unmocked app.js helpers through renderAgents + handleGlobalKeydown."""
    start_marker = "  function el(tag, className, textContent) {"
    end_marker = "  function ticketStatusVariant(status) {"
    assert start_marker in js_source and end_marker in js_source
    core_slice = js_source[js_source.index(start_marker) : js_source.index(end_marker)]
    is_editable_fn = _extract_js_function(js_source, "isEditableElement")
    keydown_fn = _extract_js_function(js_source, "handleGlobalKeydown")
    return "\n\n".join([core_slice, is_editable_fn, keydown_fn])


_UNMOCKED_DOM_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");

let focusedNode = null;
let fetchCalls = 0;

function mkNode(tag, cls = "", text = "") {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  const node = {
    nodeType: tag === "#text" ? 3 : 1,
    tagName: tag.toUpperCase(),
    id: "",
    type: "",
    title: "",
    href: "",
    target: "",
    rel: "",
    open: false,
    hidden: false,
    disabled: false,
    checked: false,
    tabIndex: 0,
    scope: "",
    colSpan: 1,
    isContentEditable: false,
    dataset: {},
    style: {},
    children: [],
    parent: null,
    _text: text,
    get parentElement() { return this.parent; },
    get firstChild() { return this.children[0] || null; },
    get childNodes() { return this.children; },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v);
      this.children = [];
    },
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
    closest() { return null; },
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
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) {
        this.children.splice(idx, 1);
        child.parent = null;
      }
      return child;
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    dispatchEvent(evtName, evtObj = {}) {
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

function createRealAppContext(roles) {
  const containers = Object.create(null);
  const tabStatusBadges = Object.create(null);
  for (const r of roles) {
    containers[r] = mkNode("section", "agent-view");
    tabStatusBadges[r] = mkNode("span", "badge tab-badge");
  }
  const bossDetails = mkNode("details", "disclosure-panel");
  bossDetails.id = "boss-agent-details";
  bossDetails.open = false;
  const bossMeta = mkNode("span", "panel-meta mono");
  bossMeta.id = "boss-agent-details-meta";

  let refreshClicks = 0;
  const refreshBtn = mkNode("button", "refresh-icon-btn");
  refreshBtn.id = "refresh-btn";
  refreshBtn.addEventListener("click", () => { refreshClicks += 1; });

  const state = {
    isRefreshing: false,
    selectedArtifactProject: Object.create(null),
    artifactPreviewMode: Object.create(null),
    agentActiveView: Object.create(null),
    expandedNotes: new Set(),
    agentRunsExpanded: Object.create(null),
    workloadsExpanded: Object.create(null),
    artifactScreenshotsExpanded: Object.create(null),
    bossAgentCoreExpanded: false,
    latestAgents: null,
  };

  const doc = {
    get activeElement() { return focusedNode; },
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", String(t)),
    createElement: (tag) => mkNode(tag),
  };

  const ctx = {
    Object, Array, String, Number, Boolean, Map, Set, Math, Date, RegExp, URL, Intl, Error,
    isFinite, parseInt, parseFloat,
    clampDomSeq: 0,
    DEFAULT_OVERVIEW_TELEMETRY_LIMIT: 8,
    DEFAULT_AGENT_RUNS_LIMIT: 5,
    DEFAULT_OVERVIEW_WORKLOADS_LIMIT: 4,
    DEFAULT_AGENT_WORKLOADS_LIMIT: 3,
    MAX_EXPANDED_NOTES: 200,
    NOTE_CLAMP_1_CHARS: 110,
    NOTE_CLAMP_1_LINES: 1,
    NOTE_CLAMP_2_CHARS: 140,
    NOTE_CLAMP_2_LINES: 2,
    DESC_CLAMP_3_CHARS: 220,
    DESC_CLAMP_3_LINES: 3,
    MSG_CLAMP_4_CHARS: 280,
    MSG_CLAMP_4_LINES: 4,
    state,
    els: {
      agentContainers: containers,
      tabStatusBadges,
      bossAgentDetails: bossDetails,
      bossAgentDetailsMeta: bossMeta,
      refreshBtn,
    },
    document: doc,
    window: { location: { href: "http://127.0.0.1:8080/" } },
    fetch: () => { fetchCalls += 1; throw new Error("fetch must not be called"); },
  };
  vm.createContext(ctx);
  const appSrc = process.env.REAL_APP_SRC_PATH
    ? fs.readFileSync(process.env.REAL_APP_SRC_PATH, "utf8")
    : process.env.REAL_APP_SRC;
  vm.runInContext(appSrc, ctx);
  return {
    ctx,
    containers,
    state,
    bossDetails,
    bossMeta,
    refreshBtn,
    getRefreshClicks: () => refreshClicks,
  };
}
"""


def test_godel_probe1_unmocked_real_collect_agents_markdown_and_tokens(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Real collect_agents() -> unmocked app.js Markdown, tables, tokens & swaps."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime is required"

    # Build a realistic workspace with all 4 .agent-board docs + UI-Grader screenshots.
    proj_a = tmp_path / "nostromo-hq"
    board_a = proj_a / ".agent-board"
    shots_a = board_a / "screenshots"
    shots_a.mkdir(parents=True)
    (shots_a / "desktop-qa.png").write_bytes(b"\x89PNG\r\n")
    (shots_a / "mobile-qa.png").write_bytes(b"\x89PNG\r\n")

    (board_a / "SPEC.md").write_text(
        "# Spec TKT-0014\n\nNarrative paragraph.\n\n> Quoted requirement.\n",
        encoding="utf-8",
    )
    (board_a / "DEV_HANDOFF.md").write_text(
        "# Dev Handoff\n\n- Built switcher\n\n```js\nconst x = 1;\n```\n",
        encoding="utf-8",
    )
    (board_a / "QA_REPORT.md").write_text(
        "# QA Report\n\nVerdict: PASS\n\n"
        "| AC | Status | Evidence |\n"
        "| --- | --- | --- |\n"
        "| AC-1 | PASS | Full-width switcher verified |\n"
        "| AC-2 | PASS | Table spans 100% |\n\n"
        "> Blockquote note.\n\n"
        "```bash\nuv run pytest\n```\n",
        encoding="utf-8",
    )
    (board_a / "UI_GRADE.md").write_text(
        "# UI Grade\n\nGrade: PASS\n\n| Check | Ratio |\n| --- | --- |\n| DES-7 | 6.09:1 |\n",
        encoding="utf-8",
    )

    # Second project so multi-project switcher renders for QA.
    proj_b = tmp_path / "nostromo-tickets"
    board_b = proj_b / ".agent-board"
    board_b.mkdir(parents=True)
    (board_b / "QA_REPORT.md").write_text("# Tickets QA Report\n\nAll green.\n", encoding="utf-8")

    # Realistic runs.jsonl with TKT-0013 tokens (ticket IDs, 7-char SHAs, test counts).
    telemetry_file = tmp_path / "runs.jsonl"
    runs_lines = []
    for idx in range(7):
        runs_lines.append(
            json.dumps(
                {
                    "ts": f"2026-12-09T23:{10 + idx:02d}:00+01:00",
                    "project": "nostromo-hq",
                    "role": "qa",
                    "status": "pass",
                    "notes": f"PASS (TKT-0014 cce59e8; 185/185 passed; probe {idx})",
                }
            )
        )
    runs_lines.append(
        json.dumps(
            {
                "ts": "2026-12-09T23:05:00+01:00",
                "project": "nostromo-hq",
                "role": "boss",
                "status": "ok",
                "notes": "Planned TKT-0014 on 30bcb49",
            }
        )
    )
    runs_lines.append(
        json.dumps(
            {
                "ts": "2026-12-09T23:06:00+01:00",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
                "notes": "Shipped TKT-0014 cce59e8; 185 passed",
            }
        )
    )
    telemetry_file.write_text("\n".join(runs_lines) + "\n", encoding="utf-8")

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=telemetry_file,
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
    )
    workloads = WorkloadsPayload(
        status="ok",
        user="agent",
        pytest_count=1,
        podman_count=1,
        processes=[
            ProcessWorkload(
                pid=4242,
                category="pytest",
                command="uv run pytest",
                elapsed_seconds=5,
                cpu_percent=12.5,
                mem_percent=1.2,
            )
        ],
        containers=[
            ContainerWorkload(
                id="abc123def456",
                names=["podman-dev-db"],
                image="postgres:16",
                status="Up 2m",
                state="running",
                created="2026-12-09T23:50:00Z",
            )
        ],
    )
    crew = CrewRunsPayload(
        status="ok",
        runs=[
            CrewRunInfo(
                run_id="crew-tkt14",
                ticket_id=14,
                ticket_key="TKT-0014",
                project="nostromo-hq",
                status="running",
                started_at="2026-12-09T23:54:00+01:00",
                log_file="/tmp/crew-tkt14.log",
                command="nostromo-crew run 14",
                current_stage="QA-VERIFY",
                current_cycle=1,
                max_cycles=3,
                active_roles=["qa"],
                stage_history=[
                    CrewStageStep(
                        step="verify",
                        stage="QA-VERIFY",
                        role="qa",
                        cycle=1,
                        status="running",
                    )
                ],
            )
        ],
    )

    real_payload = collect_agents(settings, workloads=workloads, crew=crew).model_dump(mode="json")

    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text
    real_src = _build_unmocked_agent_runtime_source(js)

    script = (
        _UNMOCKED_DOM_PREAMBLE
        + r"""
const payload = JSON.parse(process.env.AGENTS_PAYLOAD);
const roles = ["boss", "dev", "qa", "ui-grader"];
const { ctx, containers } = createRealAppContext(roles);
ctx.renderAgents(payload);

const qaRoot = containers.qa;
const hqProjectBtn = findOne(
  qaRoot,
  (n) => n.classList.contains("artifact-project-btn") && n.textContent === "nostromo-hq"
);
if (hqProjectBtn) hqProjectBtn.click();

const getPreviewMode = (root) =>
  findOne(root, (n) => n.classList.contains("artifact-preview"))
    .getAttribute("data-preview-mode");

const qaMdTableWrap = findOne(qaRoot, (n) => n.classList.contains("md-table-wrap"));
const qaMdTable = findOne(qaRoot, (n) => n.classList.contains("md-table"));
const qaMdCode = findOne(qaRoot, (n) => n.classList.contains("md-code-block"));
const qaMdQuote = findOne(qaRoot, (n) => n.classList.contains("md-blockquote"));
const qaLiveCtx = findOne(qaRoot, (n) => n.classList.contains("agent-live-context"));
const qaTicketTokens = findAll(qaRoot, (n) => n.classList.contains("note-token-ticket"));
const qaShaTokens = findAll(qaRoot, (n) => n.classList.contains("note-token-sha"));
const qaMetricTokens = findAll(qaRoot, (n) => n.classList.contains("note-token-tests"));

// Exercise real closure round-trip: Rendered -> Raw -> Run History -> QA Report -> Rendered
const qaRawBtn = findOne(qaRoot, (n) => n.getAttribute("data-preview-mode") === "raw");
const qaRenderedBtn = findOne(
  qaRoot,
  (n) => n.getAttribute("data-preview-mode") === "rendered"
);
const qaHistBtn = findOne(qaRoot, (n) => n.getAttribute("data-agent-view") === "history");
const qaRepBtn = findOne(qaRoot, (n) => n.getAttribute("data-agent-view") === "report");

qaRawBtn.click();
const modeAfterRaw = getPreviewMode(qaRoot);
qaHistBtn.click();
const hiddenAfterHist = {
  reportHidden: findOne(qaRoot, (n) => n.classList.contains("agent-artifact-panel")).hidden,
  histHidden: findOne(qaRoot, (n) => n.classList.contains("agent-activity-panel")).hidden,
};
qaRepBtn.click();
const modeStillRawAfterReturn = getPreviewMode(qaRoot);
qaRenderedBtn.click();
const modeBackToRendered = getPreviewMode(qaRoot);
const tableRestoredAfterRendered =
  findOne(qaRoot, (n) => n.classList.contains("md-table")) !== null;

const devLiveCtx = findOne(
  containers.dev,
  (n) => n.classList.contains("agent-live-context")
);
const uiShotsDetails = findOne(
  containers["ui-grader"],
  (n) => n.classList.contains("artifact-screenshots-disclosure")
);

console.log(JSON.stringify({
  fetchCalls,
  hasTableWrap: qaMdTableWrap !== null,
  hasTable: qaMdTable !== null,
  hasCodeBlock: qaMdCode !== null,
  hasBlockquote: qaMdQuote !== null,
  qaLiveCtxText: qaLiveCtx ? qaLiveCtx.textContent : null,
  devLiveCtxText: devLiveCtx ? devLiveCtx.textContent : null,
  ticketTokenCount: qaTicketTokens.length,
  shaTokenCount: qaShaTokens.length,
  metricTokenCount: qaMetricTokens.length,
  modeAfterRaw,
  hiddenAfterHist,
  modeStillRawAfterReturn,
  modeBackToRendered,
  tableRestoredAfterRendered,
  uiShotsClosedByDefault: uiShotsDetails ? uiShotsDetails.open === false : null,
}));
"""
    )

    src_file = tmp_path / "real_app_src_probe1.js"
    src_file.write_text(real_src, encoding="utf-8")
    env = {
        **os.environ,
        "REAL_APP_SRC_PATH": str(src_file),
        "AGENTS_PAYLOAD": json.dumps(real_payload),
    }
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["fetchCalls"] == 0
    assert out["hasTableWrap"] is True
    assert out["hasTable"] is True
    assert out["hasCodeBlock"] is True
    assert out["hasBlockquote"] is True
    assert out["qaLiveCtxText"] == "TKT-0014 · QA-VERIFY · 1 active workload"
    # Dev matches both pytest process AND podman container in real collect_agents()!
    assert out["devLiveCtxText"] == "2 active workloads"
    assert out["ticketTokenCount"] >= 2
    assert out["shaTokenCount"] >= 2
    assert out["metricTokenCount"] >= 2
    assert out["modeAfterRaw"] == "raw"
    assert out["hiddenAfterHist"] == {"reportHidden": True, "histHidden": False}
    assert out["modeStillRawAfterReturn"] == "raw"
    assert out["modeBackToRendered"] == "rendered"
    assert out["tableRestoredAfterRendered"] is True
    assert out["uiShotsClosedByDefault"] is True


def test_godel_probe2_six_way_state_orthogonality_and_boss_disclosure_lifecycle(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: 6 concurrent state maps + Boss #boss-agent-details non-mutation lifecycle."""
    node_bin = _find_node_binary()
    assert node_bin is not None

    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text
    real_src = _build_unmocked_agent_runtime_source(js)

    script = (
        _UNMOCKED_DOM_PREAMBLE
        + r"""
const roles = ["boss", "dev", "qa", "ui-grader"];
const { ctx, containers, state, bossDetails } = createRealAppContext(roles);

function makeRuns(role, n) {
  return Array.from({ length: n }, (_, i) => ({
    ts: `2026-12-09T22:${String(59 - i).padStart(2, "0")}:00Z`,
    project: "nostromo-hq",
    role,
    status: "pass",
    notes: `TKT-0014 run ${i + 1}`,
  }));
}

function makeProc(pid) {
  return {
    pid,
    category: "chromium",
    command: `chrome ${pid}`,
    elapsed_seconds: 10,
    cpu_percent: 1.5,
    mem_percent: 2.0,
  };
}

function makeAgent(role, label, filename, runsCount, opts = {}) {
  const runs = makeRuns(role, runsCount);
  return {
    role,
    label,
    description: `${label} desc`,
    artifact_filename: filename,
    total_runs: runsCount,
    ok_count: 0,
    pass_count: runsCount,
    fail_count: 0,
    success_rate_percent: runsCount > 0 ? 100.0 : null,
    latest_status: runsCount > 0 ? "pass" : null,
    latest_run: runs[0] || null,
    runs,
    is_running: Boolean(opts.is_running),
    active_ticket_key: opts.active_ticket_key || null,
    active_stage: opts.active_stage || null,
    active_cycle: opts.active_cycle ?? null,
    workload_categories: opts.workload_categories || ["chromium"],
    active_processes: opts.active_processes || [],
    active_containers: opts.active_containers || [],
    artifacts: opts.artifacts || [{
      project: "nostromo-hq",
      relative_path: `.agent-board/${filename}`,
      updated_at: "2026-12-09T23:55:00Z",
      line_count: 10,
      size_bytes: 200,
      truncated: false,
      preview: `# ${filename}\n\nBody text.`,
      error: null,
      related_files: opts.related_files || [],
    }],
  };
}

const payload = {
  agents: [
    makeAgent("boss", "Boss", "SPEC.md", 12),
    makeAgent("dev", "Dev", "DEV_HANDOFF.md", 8),
    makeAgent("qa", "QA", "QA_REPORT.md", 9),
    makeAgent("ui-grader", "UI-Grader", "UI_GRADE.md", 9, {
      is_running: true,
      active_processes: [makeProc(1), makeProc(2), makeProc(3), makeProc(4)],
      related_files: ["screenshots/1.png", "screenshots/2.png"],
    }),
  ],
};

ctx.renderAgents(payload);
const bossOpenAfterInitial = bossDetails.open;

// User opens Boss disclosure, switches Boss to Run History, then closes Boss disclosure.
bossDetails.open = true;
findOne(containers.boss, (n) => n.getAttribute("data-agent-view") === "history").click();
bossDetails.open = false;

// UI-Grader: engage ALL 6 state maps simultaneously!
const uiRoot = containers["ui-grader"];
const uiShots = findOne(
  uiRoot,
  (n) => n.classList.contains("artifact-screenshots-disclosure")
);
uiShots.open = true;
uiShots.dispatchEvent("toggle", {});
findOne(uiRoot, (n) => n.getAttribute("data-preview-mode") === "raw").click();
findOne(uiRoot, (n) => n.getAttribute("data-agent-view") === "history").click();
findOne(
  uiRoot,
  (n) =>
    n.tagName === "BUTTON" &&
    /^Show all \d+ runs$/.test(n.textContent)
).click();
const uiWlFreezeBtn = findOne(
  containers["ui-grader"],
  (n) => n.tagName === "BUTTON" && n.classList.contains("workload-freeze-btn")
);
if (uiWlFreezeBtn) uiWlFreezeBtn.click();

// Fire 3 simulated 15s polling refreshes.
ctx.renderAgents(payload);
ctx.renderAgents(payload);
ctx.renderAgents(payload);

const bossOpenAfterPolling = bossDetails.open;
const bossViewAfterPolling = state.agentActiveView.boss;

// Collapse "Show fewer" inside UI-Grader Run History -> must stay on Run History!
for (let i = 0; i < 2; i += 1) {
  const fewerBtn = findOne(
    containers["ui-grader"],
    (n) => n.tagName === "BUTTON" && n.textContent === "Show fewer"
  );
  if (fewerBtn) fewerBtn.click();
}

const uiStillHistoryAfterFewer = state.agentActiveView["ui-grader"] === "history";
const uiHistVisibleAfterFewer = !findOne(
  containers["ui-grader"],
  (n) => n.classList.contains("agent-activity-panel")
).hidden;

// Switch UI-Grader back to UI Grade -> Screenshots open & Raw mode must STILL be preserved!
findOne(
  containers["ui-grader"],
  (n) => n.getAttribute("data-agent-view") === "report"
).click();
const uiShotsStillOpen = findOne(
  containers["ui-grader"],
  (n) => n.classList.contains("artifact-screenshots-disclosure")
).open;
const uiModeStillRaw = findOne(
  containers["ui-grader"],
  (n) => n.classList.contains("artifact-preview")
).getAttribute("data-preview-mode");

// Idempotent click on already-active Dev Report tab preserves strict mutual exclusivity.
const devRepBtn = findOne(
  containers.dev,
  (n) => n.getAttribute("data-agent-view") === "report"
);
devRepBtn.click();
devRepBtn.click();
const devRepPanel = findOne(
  containers.dev,
  (n) => n.classList.contains("agent-artifact-panel")
);
const devHistPanel = findOne(
  containers.dev,
  (n) => n.classList.contains("agent-activity-panel")
);

console.log(JSON.stringify({
  fetchCalls,
  bossOpenAfterInitial,
  bossOpenAfterPolling,
  bossViewAfterPolling,
  uiStillHistoryAfterFewer,
  uiHistVisibleAfterFewer,
  uiShotsStillOpen,
  uiModeStillRaw,
  devMutualExclusivity: {
    repHidden: devRepPanel.hidden,
    repClass: devRepPanel.classList.contains("hidden"),
    histHidden: devHistPanel.hidden,
    histClass: devHistPanel.classList.contains("hidden"),
  },
}));
"""
    )

    src_file = tmp_path / "real_app_src_probe2.js"
    src_file.write_text(real_src, encoding="utf-8")
    env = {**os.environ, "REAL_APP_SRC_PATH": str(src_file)}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["fetchCalls"] == 0
    assert out["bossOpenAfterInitial"] is False
    assert out["bossOpenAfterPolling"] is False
    assert out["bossViewAfterPolling"] == "history"
    assert out["uiStillHistoryAfterFewer"] is True
    assert out["uiHistVisibleAfterFewer"] is True
    assert out["uiShotsStillOpen"] is True
    assert out["uiModeStillRaw"] == "raw"
    assert out["devMutualExclusivity"] == {
        "repHidden": False,
        "repClass": False,
        "histHidden": True,
        "histClass": True,
    }


def test_godel_probe3_boundary_paradoxes_mixed_workloads_and_prototype_roles(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Non-finite total_runs, dedup/cap counts, mixed workloads & prototype keys."""
    node_bin = _find_node_binary()
    assert node_bin is not None

    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=25").text
    real_src = _build_unmocked_agent_runtime_source(js)

    script = (
        _UNMOCKED_DOM_PREAMBLE
        + r"""
const extraRoles = [
  "qa",
  "dev",
  "boss",
  "toString",
  "constructor",
  "hasOwnProperty",
  "__proto__",
];
const { ctx, containers, state } = createRealAppContext(extraRoles);

function baseAgent(role, overrides = {}) {
  return Object.assign({
    role,
    label: role,
    description: "",
    artifact_filename: "DOC.md",
    total_runs: 0,
    ok_count: 0,
    pass_count: 0,
    fail_count: 0,
    success_rate_percent: null,
    latest_status: null,
    latest_run: null,
    runs: [],
    is_running: false,
    active_ticket_key: null,
    active_stage: null,
    active_cycle: null,
    workload_categories: ["pytest", "podman"],
    active_processes: [],
    active_containers: [],
    artifacts: [],
  }, overrides);
}

// 1. Non-finite total_runs fall back to allRuns.length cleanly
const dummyRuns = [
  { ts: "2026-12-09T23:01:00Z", project: "p", role: "qa", status: "pass", notes: "a" },
  { ts: "2026-12-09T23:02:00Z", project: "p", role: "qa", status: "pass", notes: "b" },
  { ts: "2026-12-09T23:03:00Z", project: "p", role: "qa", status: "pass", notes: "c" },
];
const nonFiniteResults = {};
for (const [key, badVal] of [
  ["null", null],
  ["undefined", undefined],
  ["NaN", Number.NaN],
  ["Infinity", Number.POSITIVE_INFINITY],
  ["string", "42"],
]) {
  ctx.renderAgentView(baseAgent("qa", { total_runs: badVal, runs: dummyRuns }));
  const btn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history");
  nonFiniteResults[key] = btn.textContent;
}

// 2. Single run (total_runs=1 -> real row 1 marked Latest) & capped runs (55 total, 50 in array)
const singleRun = {
  ts: "2026-12-09T23:01:00Z",
  project: "p",
  role: "qa",
  status: "pass",
  notes: "only",
};
ctx.renderAgentView(
  baseAgent("qa", { total_runs: 1, latest_run: singleRun, runs: [singleRun] })
);
const singleHistLabel = findOne(
  containers.qa,
  (n) => n.getAttribute("data-agent-view") === "history"
).textContent;
const singleTableEmpty = findOne(
  containers.qa,
  (n) => n.classList.contains("table-empty")
);
const singleLatestRow = findOne(
  containers.qa,
  (n) => n.tagName === "TR" && n.classList.contains("run-row-latest")
);
const singleLatestTag = singleLatestRow
  ? findOne(singleLatestRow, (n) => n.classList.contains("run-latest-tag"))
  : null;

const fiftyRuns = Array.from({ length: 50 }, (_, i) => ({
  ts: `2026-12-09T20:${String(i).padStart(2, "0")}:00Z`,
  project: "p",
  role: "qa",
  status: "pass",
  notes: `run ${i}`,
}));
ctx.renderAgentView(
  baseAgent("qa", { total_runs: 55, latest_run: fiftyRuns[0], runs: fiftyRuns })
);
const cappedHistLabel = findOne(
  containers.qa,
  (n) => n.getAttribute("data-agent-view") === "history"
).textContent;
const cappedActivityPanel = findOne(
  containers.qa,
  (n) => n.classList.contains("agent-activity-panel")
);
const cappedActivityMeta = cappedActivityPanel.children[0].children[0].children[1].textContent;

// 3. Mixed process + container, container-only, ticket-only, stage-only, orphaned-while-idle
function inspectLive(overrides) {
  ctx.renderAgentView(baseAgent("dev", overrides));
  const summary = containers.dev.children[0];
  const cluster = summary.children[0].children[1];
  const liveCtx = findOne(cluster, (n) => n.classList.contains("agent-live-context"));
  const badges = findAll(cluster, (n) => n.classList.contains("badge"));
  const kpiSubs = findAll(summary, (n) => n.classList.contains("kpi-sub")).map(
    (n) => n.textContent
  );
  return {
    badgeCount: badges.length,
    badgeText: badges[0] ? badges[0].textContent : null,
    liveCtx: liveCtx ? liveCtx.textContent : null,
    successRateSub: kpiSubs[3],
  };
}

const procItem = {
  pid: 1,
  category: "pytest",
  command: "pytest",
  elapsed_seconds: 12,
  cpu_percent: 1.0,
  mem_percent: 1.5,
};
const contItem = {
  id: "abc123456789",
  names: ["db"],
  image: "postgres:16",
  status: "Up 1m",
  state: "running",
  created: "2026-12-09T23:50:00Z",
};

const liveEdgeMatrix = {
  mixedProcAndCont: inspectLive({
    is_running: true,
    active_ticket_key: "TKT-0014",
    active_stage: "DEV-IMPLEMENT",
    active_processes: [procItem],
    active_containers: [contItem],
  }),
  containerOnly: inspectLive({
    is_running: true,
    active_containers: [contItem],
  }),
  ticketOnly: inspectLive({
    is_running: true,
    active_ticket_key: "TKT-0014",
  }),
  stageOnly: inspectLive({
    is_running: true,
    active_stage: "BOSS-PLAN",
  }),
  idleWithOrphanedWorkload: inspectLive({
    is_running: false,
    latest_status: "ok",
    active_processes: [procItem],
  }),
};

// 4. Prototype-chain role keys & corrupted state.agentActiveView values
const protoChecks = [];
for (const key of ["toString", "constructor", "hasOwnProperty", "__proto__"]) {
  state.agentActiveView[key] = "bogus-view";
  ctx.renderAgentView(baseAgent(key, { artifact_filename: "" }));
  const repBtn = findOne(containers[key], (n) => n.getAttribute("data-agent-view") === "report");
  protoChecks.push({
    key,
    activeView: ctx.getAgentActiveView(key),
    reportLabel: repBtn.textContent,
    reportSelected: repBtn.getAttribute("aria-selected"),
  });
}

console.log(JSON.stringify({
  fetchCalls,
  nonFiniteResults,
  singleHistLabel,
  singleHasEmptyPlaceholder: Boolean(singleTableEmpty),
  singleLatestAttr: singleLatestRow ? singleLatestRow.getAttribute("data-latest-run") : null,
  singleLatestTagText: singleLatestTag ? singleLatestTag.textContent : null,
  cappedHistLabel,
  cappedActivityMeta,
  liveEdgeMatrix,
  protoChecks,
}));
"""
    )

    src_file = tmp_path / "real_app_src_probe3.js"
    src_file.write_text(real_src, encoding="utf-8")
    env = {**os.environ, "REAL_APP_SRC_PATH": str(src_file)}
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["fetchCalls"] == 0
    assert out["nonFiniteResults"] == {
        "null": "Run History (3)",
        "undefined": "Run History (3)",
        "NaN": "Run History (3)",
        "Infinity": "Run History (3)",
        "string": "Run History (3)",
    }
    assert out["singleHistLabel"] == "Run History (1)"
    assert out["singleHasEmptyPlaceholder"] is False
    assert out["singleLatestAttr"] == "true"
    assert out["singleLatestTagText"] == "Latest"
    assert out["cappedHistLabel"] == "Run History (55)"
    assert out["cappedActivityMeta"] == "50 of 55 runs"

    m = out["liveEdgeMatrix"]
    assert m["mixedProcAndCont"]["liveCtx"] == "TKT-0014 · DEV-IMPLEMENT · 2 active workloads"
    assert m["mixedProcAndCont"]["successRateSub"] == "DEV-IMPLEMENT · 2 active workloads"
    assert m["mixedProcAndCont"]["badgeCount"] == 1
    assert m["containerOnly"]["liveCtx"] == "1 active workload"
    assert m["containerOnly"]["successRateSub"] == "1 active workload"
    assert m["ticketOnly"]["liveCtx"] == "TKT-0014"
    assert m["ticketOnly"]["successRateSub"] == "Active"
    assert m["stageOnly"]["liveCtx"] == "BOSS-PLAN"
    assert m["stageOnly"]["successRateSub"] == "Active · BOSS-PLAN"
    assert m["idleWithOrphanedWorkload"]["badgeText"] == "OK"
    assert m["idleWithOrphanedWorkload"]["liveCtx"] is None
    assert m["idleWithOrphanedWorkload"]["successRateSub"] == "1 active workload"

    proto_by_key = {entry["key"]: entry for entry in out["protoChecks"]}
    for key in ("toString", "constructor", "hasOwnProperty", "__proto__"):
        assert proto_by_key[key] == {
            "key": key,
            "activeView": "report",
            "reportLabel": "Report",
            "reportSelected": "true",
        }


def test_godel_probe4_global_id_uniqueness_keyboard_wrap_and_r_shortcut_coexistence(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Whole-page DOM ID uniqueness, keyboard wrap-around & 'r' coexistence."""
    node_bin = _find_node_binary()
    assert node_bin is not None

    client = _make_client(tmp_path)
    html = client.get("/").text
    js = client.get("/static/app.js?v=25").text
    real_src = _build_unmocked_agent_runtime_source(js)

    class _IdCollector(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.ids: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            for k, v in attrs:
                if k == "id" and v:
                    self.ids.append(v)

    id_parser = _IdCollector()
    id_parser.feed(html)
    static_ids = id_parser.ids
    assert len(static_ids) == len(set(static_ids)), "Duplicate static IDs in index.html"

    script = (
        _UNMOCKED_DOM_PREAMBLE
        + r"""
const staticIds = JSON.parse(process.env.STATIC_IDS);
const roles = ["boss", "dev", "qa", "ui-grader"];
const { ctx, containers, state, getRefreshClicks } = createRealAppContext(roles);

const agentsPayload = {
  agents: [
    ["boss", "Boss", "SPEC.md"],
    ["dev", "Dev", "DEV_HANDOFF.md"],
    ["qa", "QA", "QA_REPORT.md"],
    ["ui-grader", "UI-Grader", "UI_GRADE.md"],
  ].map(([role, label, artifact_filename]) => ({
    role,
    label,
    description: "",
    artifact_filename,
    total_runs: 2,
    ok_count: 1,
    pass_count: 1,
    fail_count: 0,
    success_rate_percent: 100.0,
    latest_status: "pass",
    latest_run: {
      ts: "2026-12-09T23:00:00Z",
      project: "p",
      role,
      status: "pass",
      notes: "ok",
    },
    runs: [
      { ts: "2026-12-09T23:00:00Z", project: "p", role, status: "pass", notes: "ok" },
      { ts: "2026-12-09T22:55:00Z", project: "p", role, status: "ok", notes: "earlier" },
    ],
    is_running: false,
    active_ticket_key: null,
    active_stage: null,
    active_cycle: null,
    workload_categories: [],
    active_processes: [],
    active_containers: [],
    artifacts: [{
      project: "nostromo-hq",
      relative_path: `.agent-board/${artifact_filename}`,
      updated_at: "2026-12-09T23:55:00Z",
      line_count: 3,
      size_bytes: 50,
      truncated: false,
      preview: `# ${artifact_filename}`,
      error: null,
      related_files: [],
    }],
  })),
};

ctx.renderAgents(agentsPayload);

// 1. Collect all dynamic IDs + check global uniqueness and bi-directional WAI-ARIA wiring.
const allIds = [...staticIds];
const dynamicIdMap = new Map();
const ariaErrors = [];
let anyDataTabCollision = false;

for (const role of roles) {
  walk(containers[role], (n) => {
    if (n.id) {
      allIds.push(n.id);
      dynamicIdMap.set(n.id, n);
    }
    if (n.classList && n.classList.contains("agent-view-switch-btn")) {
      if (n.classList.contains("tab-btn") || n.getAttribute("data-tab") !== null) {
        anyDataTabCollision = true;
      }
    }
  });
}

for (const role of roles) {
  const tabs = findAll(containers[role], (n) => n.getAttribute("role") === "tab");
  for (const tab of tabs) {
    const ctrlId = tab.getAttribute("aria-controls");
    const panel = dynamicIdMap.get(ctrlId);
    const badPanel =
      !panel ||
      panel.getAttribute("role") !== "tabpanel" ||
      panel.getAttribute("aria-labelledby") !== tab.id;
    if (badPanel) {
      ariaErrors.push(`Broken ARIA link on ${tab.id} -> ${ctrlId}`);
    }
  }
}

const uniqueIdCount = new Set(allIds).size;
const duplicateIds = allIds.filter((id, i) => allIds.indexOf(id) !== i);

// 2. Full keyboard wrap-around, idempotency, and real bubbling into handleGlobalKeydown('r').
const repBtn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "report");
const histBtn = findOne(containers.qa, (n) => n.getAttribute("data-agent-view") === "history");

function dispatchKeyWithGlobalBubble(btn, key) {
  btn.focus();
  const evt = {
    key,
    target: btn,
    defaultPrevented: false,
    isComposing: false,
    keyCode: 0,
    repeat: false,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    preventDefault() { this.defaultPrevented = true; },
  };
  btn.dispatchEvent("keydown", evt);
  ctx.handleGlobalKeydown(evt);
  return {
    prevented: evt.defaultPrevented,
    view: state.agentActiveView.qa || "report",
    focusedId: focusedNode ? focusedNode.id : null,
    refreshClicks: getRefreshClicks(),
  };
}

const seq = {
  homeIdempotent: dispatchKeyWithGlobalBubble(repBtn, "Home"),
  arrowLeftWrapsToHistory: dispatchKeyWithGlobalBubble(repBtn, "ArrowLeft"),
  endIdempotent: dispatchKeyWithGlobalBubble(histBtn, "End"),
  arrowRightWrapsToReport: dispatchKeyWithGlobalBubble(histBtn, "ArrowRight"),
  nonNavEscapeIgnored: dispatchKeyWithGlobalBubble(repBtn, "Escape"),
  pressRBubblesToRefresh: dispatchKeyWithGlobalBubble(repBtn, "r"),
};

console.log(JSON.stringify({
  fetchCalls,
  allIdCount: allIds.length,
  uniqueIdCount,
  duplicateIds,
  ariaErrors,
  anyDataTabCollision,
  seq,
}));
"""
    )

    src_file = tmp_path / "real_app_src_probe4.js"
    src_file.write_text(real_src, encoding="utf-8")
    env = {
        **os.environ,
        "REAL_APP_SRC_PATH": str(src_file),
        "STATIC_IDS": json.dumps(static_ids),
    }
    proc = subprocess.run([node_bin, "-e", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["fetchCalls"] == 0
    assert out["duplicateIds"] == []
    assert out["allIdCount"] == out["uniqueIdCount"]
    assert out["ariaErrors"] == []
    assert out["anyDataTabCollision"] is False

    seq = out["seq"]
    assert seq["homeIdempotent"] == {
        "prevented": True,
        "view": "report",
        "focusedId": "agent-qa-tab-report",
        "refreshClicks": 0,
    }
    assert seq["arrowLeftWrapsToHistory"] == {
        "prevented": True,
        "view": "history",
        "focusedId": "agent-qa-tab-history",
        "refreshClicks": 0,
    }
    assert seq["endIdempotent"] == {
        "prevented": True,
        "view": "history",
        "focusedId": "agent-qa-tab-history",
        "refreshClicks": 0,
    }
    assert seq["arrowRightWrapsToReport"] == {
        "prevented": True,
        "view": "report",
        "focusedId": "agent-qa-tab-report",
        "refreshClicks": 0,
    }
    assert seq["nonNavEscapeIgnored"]["prevented"] is False
    assert seq["nonNavEscapeIgnored"]["view"] == "report"
    assert seq["nonNavEscapeIgnored"]["refreshClicks"] == 0
    assert seq["pressRBubblesToRefresh"]["prevented"] is True
    assert seq["pressRBubblesToRefresh"]["view"] == "report"
    assert seq["pressRBubblesToRefresh"]["refreshClicks"] == 1


def test_godel_probe5_css_cascade_order_hidden_override_and_grid_parity(tmp_path: Path) -> None:
    """GÖDEL Probe 5: CSS specificity order, .hidden !important, 12-col grid parity & AA math."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css?v=25").text

    # 1. Equal-specificity cascade check: .agent-view-switch-btn.is-active MUST come AFTER :hover
    # so hovering an active segment never clobbers --accent-strong with --bg-hover.
    hover_pos = css.index(".agent-view-switch-btn:hover")
    active_pos = css.index(".agent-view-switch-btn.is-active")
    assert active_pos > hover_pos, (
        "CSS cascade bug: .agent-view-switch-btn:hover appears after .is-active"
    )

    # 2. .hidden must enforce display: none !important so hidden tabpanels contribute 0px height.
    hidden_match = re.search(r"(?:^|\n)\.hidden\s*\{([^}]*)\}", css)
    assert hidden_match is not None
    assert "display: none !important;" in hidden_match.group(1)

    # 3. Zero span 6 anywhere on .agent-artifact-panel or .agent-activity-panel across entire CSS.
    for match in re.finditer(
        r"(\.agent-(?:artifact|activity)-panel[^{]*)\{([^}]*)\}",
        css,
        re.MULTILINE,
    ):
        assert "span 6" not in match.group(2), (
            f"Stale span 6 rule found on {match.group(1).strip()}"
        )

    # 4. Both .agent-view and Boss's .agent-view-subgrid must share 12-column grid parity.
    for grid_sel in (".agent-view", ".agent-view-subgrid"):
        m = re.search(rf"(?:^|\n)\s*{re.escape(grid_sel)}\s*\{{([^}}]*)\}}", css)
        assert m is not None, f"Missing {grid_sel} grid rule"
        assert "grid-template-columns: repeat(12, minmax(0, 1fr));" in m.group(1)

    # 5. Live header context (--info-text) must meet WCAG AA >= 4.5:1 on both --bg-panel & --bg-card
    # (Boss #boss-agent-core nests inside .disclosure-panel on --bg-panel).
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    for bg_token in ("--bg-panel", "--bg-card", "--bg-canvas"):
        ratio = _contrast_ratio(palette["--info-text"], palette[bg_token])
        assert ratio >= 4.5, f".agent-live-context contrast on {bg_token}: {ratio:.2f}:1 < 4.5:1"
