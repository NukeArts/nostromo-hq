# ruff: noqa: E501
"""Unit & Node VM behavioral tests for TKT-0340:
Live LLM + Effort on Boss Workflow Graph Nodes & Boss View Declutter.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.collectors.crew_parsing import _parse_active_role_runtimes, _parse_stage_timings
from nostromo_hq.collectors.crew_state import _merge_memory_and_state_run
from nostromo_hq.models import CrewRunInfo, StageTimingInfo
from tests.conftest import make_settings
from tests.test_ticket_estimator_ui import FAKE_DOM_JS_PATH, _find_node_binary


def _write_fake_proc(
    proc_root: Path, pid: int, cmdline: str = "nostromo-crew --ticket TKT-0340"
) -> None:
    pdir = proc_root / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "cmdline").write_bytes(cmdline.replace(" ", "\x00").encode("utf-8") + b"\x00")
    (pdir / "stat").write_text(
        f"{pid} (nostromo-crew) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0\n", encoding="utf-8"
    )


def test_backend_parses_active_role_runtimes_and_stage_timing_llm_fields(tmp_path: Path) -> None:
    """Backend parses per-role active_role_runtimes and per-stage engine/model/effort safely."""
    parsed_rt = _parse_active_role_runtimes(
        {
            "QA": {"engine": "Codex", "model": "gpt-6.2-sol", "effort": "MEDIUM"},
            "ui-grader": {"engine": "AGY", "model": "gemini-4-neon-medium", "effort": None},
            "empty": {"engine": "", "model": None, "effort": "  "},
            "bad": "not-a-dict",
        }
    )
    assert parsed_rt == {
        "qa": {"engine": "codex", "model": "gpt-6.2-sol", "effort": "medium"},
        "ui-grader": {"engine": "agy", "model": "gemini-4-neon-medium", "effort": None},
    }
    assert _parse_active_role_runtimes(None) is None
    assert _parse_active_role_runtimes("invalid") is None
    assert (
        _parse_active_role_runtimes({"qa": {"engine": None, "model": None, "effort": None}}) is None
    )

    timings = _parse_stage_timings(
        [
            {
                "stage": "BOSS-PLAN",
                "started_at": "2026-12-16T01:00:00Z",
                "finished_at": "2026-12-16T01:00:40Z",
                "duration_sec": 40,
                "engine": "AGY",
                "model": "gemini-4-neon-medium",
                "effort": "Medium",
            },
            {
                "stage": "DEV-C1",
                "duration_sec": 95,
                "model": "claude-sonnet-5-5-medium",
            },
        ]
    )
    assert len(timings) == 2
    assert timings[0] == StageTimingInfo(
        stage="BOSS-PLAN",
        started_at="2026-12-16T01:00:00Z",
        finished_at="2026-12-16T01:00:40Z",
        duration_sec=40,
        engine="agy",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert timings[1].engine is None
    assert timings[1].model == "claude-sonnet-5-5-medium"
    assert timings[1].effort is None


def test_crew_manager_passes_through_parallel_active_role_runtimes_and_fallback(
    tmp_path: Path,
) -> None:
    """CrewManager passes active_role_runtimes on running state files and falls back safely."""
    settings = make_settings(tmp_path, ensure_workspace=True, ensure_crew_state=True)
    proc_root = tmp_path / "proc"
    pid = os.getpid()
    _write_fake_proc(proc_root, pid)

    state_file = settings.crew_state_dir / "TKT-0340.json"
    state_file.write_text(
        json.dumps(
            {
                "ticket_id": 340,
                "ticket_key": "TKT-0340",
                "project": "nostromo-hq",
                "status": "running",
                "pid": pid,
                "crew_id": "Crew 5",
                "source": "autopilot",
                "ui_port": 18090,
                "current_stage": "QA-C2+UI-GRADER-C2",
                "current_cycle": 2,
                "max_cycles": 3,
                "active_roles": ["qa", "ui-grader"],
                "started_at": "2026-12-16T01:00:00Z",
                "updated_at": "2026-12-16T01:05:00Z",
                "active_role_runtimes": {
                    "qa": {"engine": "codex", "model": "gpt-6.2-sol", "effort": "medium"},
                    "ui-grader": {
                        "engine": "agy",
                        "model": "gemini-4-neon-medium",
                        "effort": "medium",
                    },
                },
                "stage_timings": [
                    {
                        "stage": "BOSS-PLAN",
                        "duration_sec": 35,
                        "engine": "agy",
                        "model": "gemini-4-neon-medium",
                        "effort": "medium",
                    },
                    {
                        "stage": "DEV-C1",
                        "duration_sec": 120,
                        "engine": "codex",
                        "model": "gpt-6-luna",
                        "effort": "low",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    mgr = CrewManager(settings, proc_root=proc_root)
    payload = mgr.list_runs()
    assert len(payload.runs) == 1
    run = payload.runs[0]
    assert run.status == "running"
    assert run.active_role_runtimes == {
        "qa": {"engine": "codex", "model": "gpt-6.2-sol", "effort": "medium"},
        "ui-grader": {"engine": "agy", "model": "gemini-4-neon-medium", "effort": "medium"},
    }
    # Top-level active_model/effort/engine fall back cleanly from active_role_runtimes when omitted
    assert run.active_model == "gpt-6.2-sol"
    assert run.active_effort == "medium"
    assert run.active_engine == "codex"
    assert len(run.stage_timings) == 2
    assert run.stage_timings[1].model == "gpt-6-luna"
    assert run.stage_timings[1].effort == "low"

    # Merge preserves active_role_runtimes while running, clears on terminal
    mem = CrewRunInfo(
        ticket_id=340,
        ticket_key="TKT-0340",
        project="nostromo-hq",
        status="running",
        pid=pid,
        started_at="2026-12-16T01:00:00Z",
    )
    merged = _merge_memory_and_state_run(mem, run)
    assert merged.active_role_runtimes == run.active_role_runtimes
    assert len(merged.stage_timings) == 2

    mem_done = mem.model_copy(update={"status": "succeeded"})
    merged_done = _merge_memory_and_state_run(mem_done, run)
    assert merged_done.active_role_runtimes is None


def test_frontend_node_vm_workflow_llm_nodes_and_boss_declutter(tmp_path: Path) -> None:
    """Node VM probe verifying LLM labels, parallel QA+UI nodes, declutter, and GÖDEL transitions."""
    app = create_app(
        settings=make_settings(tmp_path, ensure_workspace=True, ensure_crew_state=True)
    )
    with TestClient(app) as client:
        bundled_js = client.get("/static/app.js").text
        bundled_css = client.get("/static/styles.css").text
        html = client.get("/").text

    assert "formatCompactLlmInfo" in bundled_js
    assert "--wf-prov-gemini" in bundled_css
    assert ".wf-node-llm" in bundled_css
    assert ".boss-crew-bar.is-live-strip" in bundled_css
    assert 'id="boss-crew-llm-chip"' in html

    probe_js = r"""
const __results = {};
(async () => {
  const findByClass = (root, cls) => {
    const out = [];
    const walk = (n) => {
      if (!n) return;
      if (n.classList && n.classList.contains(cls)) out.push(n);
      for (const c of (n.children || [])) walk(c);
    };
    walk(root);
    return out;
  };
  const findNodeById = (root, nodeId) => {
    let found = null;
    const walk = (n) => {
      if (!n || found) return;
      if (typeof n.getAttribute === "function" && n.getAttribute("data-node-id") === nodeId) {
        found = n;
        return;
      }
      for (const c of (n.children || [])) walk(c);
    };
    walk(root);
    return found;
  };

  // 1. Compact LLM label formatting & provider detection
  __results.fmtNeon = formatCompactLlmInfo("gemini-4-neon-medium", null, "agy");
  __results.fmtSol = formatCompactLlmInfo("gpt-6.2-sol", "medium", "codex");
  __results.fmtLuna = formatCompactLlmInfo("gpt-6-luna", "low", "codex");
  __results.fmtSonnet = formatCompactLlmInfo("claude-sonnet-5-5-medium", null, "claude");
  __results.fmtUnknown = formatCompactLlmInfo("my-custom-llm", null, null);
  __results.fmtNull = formatCompactLlmInfo(null, null, null);

  // 2. Tickets & live parallel QA + UI run on Cycle 2 (after C1 QA+UI fail bounce)
  const sampleEst = {
    complexity: "high",
    est_minutes_min: 25,
    est_minutes_max: 40,
    est_label: "~32m",
    human_benefit: "high",
    recommend_overnight: false,
    recommendation_label: "Daytime",
    recommendation_reason: "UI work benefits from immediate visual check.",
    calibration_source: "telemetry",
    sample_count: 8,
  };
  const runningTicket = {
    id: 340,
    ticket_key: "TKT-0340",
    project: "nostromo-hq",
    type: "feature",
    title: "Show live LLM + effort on workflow nodes",
    description: "Details",
    status: "in_progress",
    priority: 1,
    overnight: true,
    branch: "feat/TKT-0340-show-live-llm-effort-on-boss-workflow-gr",
    commit_hash: null,
    created_at: "2026-12-16T01:00:00Z",
    updated_at: "2026-12-16T01:10:00Z",
    estimate: sampleEst,
    context: [
      { id: 1, ticket_id: 340, role: "boss", kind: "spec", content: "# SPEC", created_at: "2026-12-16T01:01:00Z" },
      { id: 2, ticket_id: 340, role: "dev", kind: "handoff", content: "Cycle 1 handoff", created_at: "2026-12-16T01:03:00Z" },
      { id: 3, ticket_id: 340, role: "qa", kind: "qa_report", content: "Cycle 1 Verdict: FAIL\n- DEF-1: missing tag", created_at: "2026-12-16T01:05:00Z" },
      { id: 4, ticket_id: 340, role: "ui-grader", kind: "ui_grade", content: "Cycle 1 Verdict: FAIL\n- UI-1: contrast", created_at: "2026-12-16T01:05:10Z" },
      { id: 5, ticket_id: 340, role: "dev", kind: "handoff", content: "Cycle 2 fix handoff", created_at: "2026-12-16T01:08:00Z" },
    ],
  };
  const openTicket = {
    id: 341,
    ticket_key: "TKT-0341",
    project: "nostromo-hq",
    type: "task",
    title: "Open ticket with advisor",
    description: "Open",
    status: "open",
    priority: 0,
    overnight: false,
    branch: "feat/TKT-0341-raw-branch-should-not-appear-on-card",
    commit_hash: null,
    created_at: "2026-12-16T01:00:00Z",
    updated_at: "2026-12-16T01:00:00Z",
    estimate: sampleEst,
    context: [],
  };
  const doneTicket = {
    id: 342,
    ticket_key: "TKT-0342",
    project: "nostromo-hq",
    type: "bug",
    title: "Completed ticket",
    description: "Done",
    status: "done",
    priority: 0,
    overnight: false,
    branch: "feat/TKT-0342-done",
    commit_hash: "abc1234",
    created_at: "2026-12-16T00:00:00Z",
    updated_at: "2026-12-16T00:30:00Z",
    estimate: sampleEst,
    context: [],
  };

  state.latestCrew = {
    status: "ok",
    max_concurrent_crews: 6,
    runs: [
      {
        ticket_id: 340,
        ticket_key: "TKT-0340",
        project: "nostromo-hq",
        status: "running",
        crew_id: "Crew 5",
        source: "autopilot",
        ui_port: 18090,
        current_stage: "QA-C2+UI-GRADER-C2",
        current_cycle: 2,
        max_cycles: 3,
        active_roles: ["qa", "ui-grader"],
        started_at: "2026-12-16T01:00:00Z",
        stage_started_at: "2026-12-16T01:09:00Z",
        active_engine: "codex",
        active_model: "gpt-6.2-sol",
        active_effort: "medium",
        active_role_runtimes: {
          qa: { engine: "codex", model: "gpt-6.2-sol", effort: "medium" },
          "ui-grader": { engine: "agy", model: "gemini-4-neon-medium", effort: "medium" },
        },
        stage_timings: [
          { stage: "BOSS-PLAN", duration_sec: 30, engine: "agy", model: "gemini-4-neon-medium", effort: "medium" },
          { stage: "DEV-C1", duration_sec: 90, engine: "codex", model: "gpt-6-luna", effort: "low" },
          { stage: "DEV-C2", duration_sec: 55, model: "claude-sonnet-5-5-medium" },
        ],
        stage_history: [],
      },
    ],
  };

  state.latestTickets = {
    status: "ok",
    total: 3,
    by_status: { open: 1, in_progress: 1, done: 1 },
    projects: ["nostromo-hq"],
    tickets: [runningTicket, openTicket, doneTicket],
  };

  // Render ticket list and inspect cards
  renderBossTicketList(state.latestTickets);
  const cards = els.bossTicketList.children;
  __results.cardBranchCount = cards.reduce(
    (sum, c) => sum + findByClass(c, "boss-ticket-card-branch").length,
    0
  );
  const runningLlmChip = findByClass(cards[0], "boss-ticket-llm-chip")[0];
  __results.runningCardLlmText = runningLlmChip ? runningLlmChip.textContent : null;
  __results.runningCardLlmProvider = runningLlmChip ? runningLlmChip.getAttribute("data-provider") : null;
  // Count metadata badges per card (left key badge + all children inside rightBadges)
  const countCardBadges = (card) => {
    const top = card.children[0];
    const leftBadges = findByClass(top.children[0], "badge").length;
    const rightCount = top.children[1].children.length;
    return leftBadges + rightCount;
  };
  __results.cardBadgeCounts = cards.map(countCardBadges);

  // Select running in_progress ticket -> verify Workflow nodes, live strip, hidden advisor, hidden Fix Cycle banner
  state.selectedBossTicketId = runningTicket.id;
  state.selectedBossTicketDetail = runningTicket;
  renderBossTicketDetail(runningTicket);

  const graphEl = document.getElementById("boss-workflow-graph");
  const qaC2 = findNodeById(graphEl, "qa-c2");
  const uiC2 = findNodeById(graphEl, "ui-c2");
  const specNode = findNodeById(graphEl, "spec");
  const devC1 = findNodeById(graphEl, "dev-c1");
  const devC2 = findNodeById(graphEl, "dev-c2");
  const wfMeta = findByClass(graphEl, "workflow-graph-meta")[0];
  const bounceSvg = findByClass(graphEl, "workflow-bounce-svg")[0];

  __results.wfHeaderMeta = wfMeta ? wfMeta.textContent : null;
  __results.hasBounceSvg = Boolean(bounceSvg);
  __results.qaC2Llm = qaC2 ? findByClass(qaC2, "wf-node-llm")[0]?.textContent : null;
  __results.qaC2Prov = qaC2 ? findByClass(qaC2, "wf-node-llm")[0]?.getAttribute("data-provider") : null;
  __results.qaC2Tip = qaC2 ? qaC2.getAttribute("data-tooltip") : null;
  __results.uiC2Llm = uiC2 ? findByClass(uiC2, "wf-node-llm")[0]?.textContent : null;
  __results.uiC2Prov = uiC2 ? findByClass(uiC2, "wf-node-llm")[0]?.getAttribute("data-provider") : null;
  __results.uiC2Tip = uiC2 ? uiC2.getAttribute("data-tooltip") : null;
  __results.specLlm = specNode ? findByClass(specNode, "wf-node-llm")[0]?.textContent : null;
  __results.devC1Llm = devC1 ? findByClass(devC1, "wf-node-llm")[0]?.textContent : null;
  __results.devC2Llm = devC2 ? findByClass(devC2, "wf-node-llm")[0]?.textContent : null;
  __results.devC2Prov = devC2 ? findByClass(devC2, "wf-node-llm")[0]?.getAttribute("data-provider") : null;

  const crewBar = document.getElementById("boss-crew-bar");
  const crewLlmChip = document.getElementById("boss-crew-llm-chip");
  const advisorEl = document.getElementById("boss-effort-advisor");
  const frictionEl = document.getElementById("boss-crew-friction");

  __results.runningBarLiveStrip = crewBar.classList.contains("is-live-strip");
  __results.runningStartBtnHidden = els.bossStartCrewBtn.classList.contains("hidden");
  __results.runningHeaderLlmChip = crewLlmChip.textContent;
  __results.runningHeaderLlmHidden = crewLlmChip.classList.contains("hidden");
  __results.runningAdvisorHidden = advisorEl.classList.contains("hidden");
  __results.runningFixCycleHidden = frictionEl.classList.contains("hidden");

  // Transition to open ticket -> advisor visible, Start Crew visible, live strip cleared
  state.selectedBossTicketId = openTicket.id;
  state.selectedBossTicketDetail = openTicket;
  renderBossTicketDetail(openTicket);

  __results.openBarLiveStrip = crewBar.classList.contains("is-live-strip");
  __results.openStartBtnHidden = els.bossStartCrewBtn.classList.contains("hidden");
  __results.openHeaderLlmHidden = crewLlmChip.classList.contains("hidden");
  __results.openAdvisorHidden = advisorEl.classList.contains("hidden");

  // Transition to done ticket -> advisor hidden, live strip cleared
  state.selectedBossTicketId = doneTicket.id;
  state.selectedBossTicketDetail = doneTicket;
  renderBossTicketDetail(doneTicket);

  __results.doneAdvisorHidden = advisorEl.classList.contains("hidden");
  __results.doneBarLiveStrip = crewBar.classList.contains("is-live-strip");

  console.log(JSON.stringify(__results));
  if (typeof clearInterval === "function" && state && state.crewElapsedTimerId !== null) {
    clearInterval(state.crewElapsedTimerId);
    state.crewElapsedTimerId = null;
  }
})();
"""

    sentinel = "\n})();"
    idx = bundled_js.rfind(sentinel)
    assert idx != -1
    instrumented_js = bundled_js[:idx] + "\n" + probe_js + "\n" + bundled_js[idx:]

    harness = """
const fs = require("fs");
const vm = require("vm");
const { createEl } = require(process.argv[1]);
const src = fs.readFileSync(0, "utf8");
const byId = new Map();
function makeNode(tag, id = "") {
  const n = createEl(tag, id, { clientWidth: 100, clientHeight: 20 });
  if (!n.getBoundingClientRect) {
    n.getBoundingClientRect = () => ({ left: 0, top: 0, width: 80, height: 48, right: 80, bottom: 48 });
  }
  return n;
}
for (const [id, tag] of [
  ["boss-ticket-list", "div"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list-disclosure", "div"],
  ["boss-dialogue-detail", "div"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-error", "div"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-duration", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-crew-bar", "div"],
  ["boss-start-crew-btn", "button"],
  ["boss-reopen-ticket-btn", "button"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-llm-chip", "span"],
  ["boss-crew-meta", "span"],
  ["boss-crew-stepper", "div"],
  ["boss-crew-stepper-list", "ol"],
  ["boss-workflow-graph", "div"],
  ["boss-crew-friction", "div"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-friction-cta", "div"],
  ["boss-effort-advisor", "div"],
  ["boss-dialogue-thread", "ul"],
  ["boss-dialogue-count", "span"],
  ["boss-dialogue-heading", "h4"],
  ["boss-dialogue-viewport", "div"],
  ["boss-dialogue-disclosure-bar", "div"],
]) {
  byId.set(id, makeNode(tag, id));
}
const documentMock = {
  body: makeNode("body"),
  documentElement: { clientWidth: 1440, clientHeight: 900, scrollWidth: 1440, dataset: {} },
  getElementById: (id) => {
    if (!byId.has(id)) byId.set(id, makeNode("div", id));
    return byId.get(id);
  },
  createElement: (tag) => makeNode(tag),
  createElementNS: (_ns, tag) => makeNode(tag),
  createTextNode: (text) => ({ nodeType: 3, textContent: String(text ?? "") }),
  createDocumentFragment: () => {
    const f = makeNode("#fragment");
    f.nodeType = 11;
    return f;
  },
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {},
};
const windowMock = {
  document: documentMock,
  location: { hash: "#boss", pathname: "/", search: "" },
  history: { replaceState: () => {}, pushState: () => {}, state: {} },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  matchMedia: () => ({ matches: false, addEventListener: () => {} }),
  addEventListener: () => {},
  removeEventListener: () => {},
  innerWidth: 1440,
  innerHeight: 900,
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
};
const ctx = vm.createContext({
  window: windowMock,
  document: documentMock,
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  console,
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
  HTMLElement: Object,
  Event: function() {},
  URL,
  URLSearchParams,
});
vm.runInContext(src, ctx);
"""

    proc = subprocess.run(
        [_find_node_binary(), "-e", harness, str(FAKE_DOM_JS_PATH)],
        input=instrumented_js,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    data = json.loads([line for line in proc.stdout.splitlines() if line.strip()][-1])

    # 1. Label formatting
    assert data["fmtNeon"]["label"] == "neon · med"
    assert data["fmtNeon"]["provider"] == "gemini"
    assert data["fmtSol"]["label"] == "sol · med"
    assert data["fmtSol"]["provider"] == "codex"
    assert data["fmtLuna"]["label"] == "luna · low"
    assert data["fmtLuna"]["provider"] == "codex"
    assert data["fmtSonnet"]["label"] == "sonnet · med"
    assert data["fmtSonnet"]["provider"] == "claude"
    assert data["fmtUnknown"]["label"] == "my-custom-llm"
    assert data["fmtUnknown"]["provider"] == "unknown"
    assert data["fmtNull"] is None

    # 2. Ticket list cards: zero branch rows, live LLM chip, <= 3 badges per card
    assert data["cardBranchCount"] == 0
    assert data["runningCardLlmText"] == "sol · med"
    assert data["runningCardLlmProvider"] == "codex"
    assert all(c <= 3 for c in data["cardBadgeCounts"]), data["cardBadgeCounts"]

    # 3. Workflow nodes: parallel QA + UI independent models, completed muted models, bounce SVG, Cycle 2/3 header
    assert data["wfHeaderMeta"] == "Cycle 2/3 · 1 bounce"
    assert data["hasBounceSvg"] is True
    assert data["qaC2Llm"] == "sol · med"
    assert data["qaC2Prov"] == "codex"
    assert "LLM: codex · gpt-6.2-sol · medium" in (data["qaC2Tip"] or "")
    assert data["uiC2Llm"] == "neon · med"
    assert data["uiC2Prov"] == "gemini"
    assert "LLM: agy · gemini-4-neon-medium" in (data["uiC2Tip"] or "")
    assert data["specLlm"] == "neon · med"
    assert data["devC1Llm"] == "luna · low"
    assert data["devC2Llm"] == "sonnet · med"
    assert data["devC2Prov"] == "claude"

    # 4. Boss detail declutter & clean state transitions (open <-> in_progress <-> done)
    assert data["runningBarLiveStrip"] is True
    assert data["runningStartBtnHidden"] is True
    assert data["runningHeaderLlmChip"] == "sol · med"
    assert data["runningHeaderLlmHidden"] is False
    assert data["runningAdvisorHidden"] is True
    assert data["runningFixCycleHidden"] is True

    assert data["openBarLiveStrip"] is False
    assert data["openStartBtnHidden"] is False
    assert data["openHeaderLlmHidden"] is True
    assert data["openAdvisorHidden"] is False

    assert data["doneAdvisorHidden"] is True
    assert data["doneBarLiveStrip"] is False
