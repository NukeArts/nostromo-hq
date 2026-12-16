# ruff: noqa: E501
"""QA GÖDEL Check adversarial regression tests for TKT-0340.

Probes unstated invariants, boundary paradoxes, and blind spots outside the
Developer's test suite:
1. Backend dead-PID reconciliation & malformed/partial payload boundaries.
2. Frontend LLM label sentinels, prototype-key safety, null active_role_runtimes
   fallback chain, and same-ticket workflow fingerprint invalidation on live model swap.
3. Full status/mode transition matrix (blocked, in_review, research running,
   running with null model, deselection to null) with zero stale DOM state.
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
from tests.conftest import make_settings
from tests.test_ticket_estimator_ui import FAKE_DOM_JS_PATH, _find_node_binary


def _write_fake_proc(
    proc_root: Path, pid: int, cmdline: str = "nostromo-crew --ticket TKT-0340"
) -> None:
    pdir = proc_root / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "cmdline").write_bytes(cmdline.replace(" ", "\x00").encode("utf-8") + b"\x00")
    (pdir / "stat").write_text(
        f"{pid} (nostromo-crew) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0\n",
        encoding="utf-8",
    )


def test_godel_backend_dead_pid_clears_active_role_runtimes_and_handles_malformed_inputs(
    tmp_path: Path,
) -> None:
    """Dead-PID reconciliation clears active_role_runtimes while preserving stage_timings."""
    # Malformed / non-string / partial payloads must never raise
    assert _parse_active_role_runtimes(
        {
            "": {"engine": "codex", "model": "gpt-6.2-sol"},
            "   ": {"engine": "agy", "model": "gemini-4-neon-medium"},
            "qa": {"engine": 123, "model": ["bad"], "effort": True},
            "ui-grader": {"engine": "Codex", "model": None, "effort": "HIGH"},
        }
    ) == {
        "ui-grader": {"engine": "codex", "model": None, "effort": "high"},
    }

    timings = _parse_stage_timings(
        [
            {"stage": "BOSS-PLAN", "duration_sec": 12, "engine": 42, "model": None, "effort": ""},
            {"stage": "DEV-C1", "duration_sec": 30, "engine": "  ", "model": "gpt-6-luna"},
            {"stage": "QA-C1", "duration_sec": 18, "engine": "CODEX", "effort": "LOW"},
        ]
    )
    assert len(timings) == 3
    assert timings[0].engine is None and timings[0].model is None and timings[0].effort is None
    assert (
        timings[1].engine is None and timings[1].model == "gpt-6-luna" and timings[1].effort is None
    )
    assert timings[2].engine == "codex" and timings[2].model is None and timings[2].effort == "low"

    # Dead PID state file claims status="running" with active_role_runtimes
    settings = make_settings(tmp_path, ensure_workspace=True, ensure_crew_state=True)
    proc_root = tmp_path / "proc"
    proc_root.mkdir(parents=True, exist_ok=True)
    dead_pid = 999991  # Not present in proc_root

    (settings.crew_state_dir / "TKT-0340.json").write_text(
        json.dumps(
            {
                "ticket_id": 340,
                "ticket_key": "TKT-0340",
                "project": "nostromo-hq",
                "status": "running",
                "pid": dead_pid,
                "crew_id": "Crew 5",
                "current_stage": "QA-C1+UI-GRADER-C1",
                "current_cycle": 1,
                "max_cycles": 3,
                "active_roles": ["qa", "ui-grader"],
                "started_at": "2026-12-16T01:00:00Z",
                "updated_at": "2026-12-16T01:02:00Z",
                "active_role_runtimes": {
                    "qa": {"engine": "codex", "model": "gpt-6.2-sol", "effort": "medium"},
                },
                "stage_timings": [
                    {
                        "stage": "DEV-C1",
                        "duration_sec": 45,
                        "engine": "codex",
                        "model": "gpt-6-luna",
                        "effort": "low",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    mgr = CrewManager(settings, proc_root=proc_root)
    runs = mgr.list_runs().runs
    assert len(runs) == 1
    reconciled = runs[0]
    assert reconciled.status != "running"
    assert reconciled.active_role_runtimes is None
    assert len(reconciled.stage_timings) == 1
    assert reconciled.stage_timings[0].model == "gpt-6-luna"

    # Live PID with engine-only active_role_runtimes (no model) must preserve active_role_runtimes
    live_pid = os.getpid()
    _write_fake_proc(proc_root, live_pid)
    (settings.crew_state_dir / "TKT-0341.json").write_text(
        json.dumps(
            {
                "ticket_id": 341,
                "ticket_key": "TKT-0341",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "crew_id": "Crew 2",
                "current_stage": "DEV-C1",
                "current_cycle": 1,
                "started_at": "2026-12-16T01:00:00Z",
                "updated_at": "2026-12-16T01:02:00Z",
                "active_role_runtimes": {
                    "dev": {"engine": "codex", "model": None, "effort": "high"},
                },
            }
        ),
        encoding="utf-8",
    )
    runs2 = {r.ticket_key: r for r in mgr.list_runs().runs}
    assert runs2["TKT-0341"].status == "running"
    assert runs2["TKT-0341"].active_model is None
    assert runs2["TKT-0341"].active_role_runtimes == {
        "dev": {"engine": "codex", "model": None, "effort": "high"}
    }


def test_godel_frontend_edge_cases_fingerprint_invalidation_and_transition_matrix(
    tmp_path: Path,
) -> None:
    """Node VM GÖDEL probes for sentinels, null fallbacks, fingerprint refresh, and status matrix."""
    app = create_app(
        settings=make_settings(tmp_path, ensure_workspace=True, ensure_crew_state=True)
    )
    with TestClient(app) as client:
        bundled_js = client.get("/static/app.js").text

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

  // Probe A: Sentinels, bare effort suffix, long unknown model, explicit effort override, proto keys
  __results.fmtNullStringWithEngine = formatCompactLlmInfo("null", "high", "codex");
  __results.fmtUndefinedString = formatCompactLlmInfo("undefined", null, null);
  __results.fmtBareSuffix = formatCompactLlmInfo("-medium", null, null);
  __results.fmtLongUnknown = formatCompactLlmInfo("my-super-long-custom-model-v2", "low", null);
  __results.fmtOverrideEffort = formatCompactLlmInfo("gemini-4-neon-medium", "high", "agy");
  __results.fmtProtoEffort = formatCompactLlmInfo("gpt-6-luna", "constructor", "codex");
  __results.protoNodeLookup = lookupActiveRoleRuntime(
    { active_role_runtimes: { qa: { engine: "codex", model: "gpt-6.2-sol", effort: "medium" } } },
    "__proto__"
  );

  // Probe B: Live parallel QA+UI with NULL active_role_runtimes -> falls back to active_model/effort,
  // and when both are null renders ZERO .wf-node-llm elements (no empty dot).
  const baseEst = {
    complexity: "medium",
    est_minutes_min: 15,
    est_minutes_max: 25,
    est_label: "~20m",
    human_benefit: "medium",
    recommend_overnight: false,
    recommendation_label: "Daytime",
    recommendation_reason: "Normal scope.",
    calibration_source: "heuristic",
    sample_count: 0,
  };
  const liveTicket = {
    id: 400,
    ticket_key: "TKT-0400",
    project: "nostromo-hq",
    type: "feature",
    title: "Live fallback & fingerprint probe",
    description: "Desc",
    status: "in_progress",
    priority: 0,
    overnight: false,
    branch: "feat/TKT-0400-probe",
    commit_hash: null,
    created_at: "2026-12-16T01:00:00Z",
    updated_at: "2026-12-16T01:05:00Z",
    estimate: baseEst,
    context: [
      { id: 1, ticket_id: 400, role: "boss", kind: "spec", content: "# SPEC", created_at: "2026-12-16T01:01:00Z" },
      { id: 2, ticket_id: 400, role: "dev", kind: "handoff", content: "Cycle 1 handoff", created_at: "2026-12-16T01:03:00Z" },
    ],
  };

  // B1: active_role_runtimes is null, top-level active_model/effort present
  state.latestCrew = {
    status: "ok",
    max_concurrent_crews: 6,
    runs: [{
      ticket_id: 400,
      ticket_key: "TKT-0400",
      project: "nostromo-hq",
      status: "running",
      crew_id: "Crew 3",
      source: "autopilot",
      current_stage: "QA-C1+UI-GRADER-C1",
      current_cycle: 1,
      max_cycles: 3,
      active_roles: ["qa", "ui-grader"],
      started_at: "2026-12-16T01:00:00Z",
      active_engine: "codex",
      active_model: "gpt-6.2-sol",
      active_effort: "medium",
      active_role_runtimes: null,
      stage_timings: [
        { stage: "BOSS-PLAN", duration_sec: 20, engine: "agy", model: null, effort: "low" },
        { stage: "DEV-C1", duration_sec: 40, engine: null, model: "gpt-6-luna", effort: null },
      ],
      stage_history: [],
    }],
  };
  state.selectedBossTicketId = liveTicket.id;
  state.selectedBossTicketDetail = liveTicket;
  renderBossTicketDetail(liveTicket);

  const graphEl = document.getElementById("boss-workflow-graph");
  __results.fallbackQaLlm = findByClass(findNodeById(graphEl, "qa-c1"), "wf-node-llm")[0]?.textContent || null;
  __results.fallbackUiLlm = findByClass(findNodeById(graphEl, "ui-c1"), "wf-node-llm")[0]?.textContent || null;
  __results.partialSpecLlm = findByClass(findNodeById(graphEl, "spec"), "wf-node-llm")[0]?.textContent || null;
  __results.partialDevLlm = findByClass(findNodeById(graphEl, "dev-c1"), "wf-node-llm")[0]?.textContent || null;

  // B2: Same-ticket live model swap MUST invalidate fingerprint and re-render DOM
  state.latestCrew.runs[0].active_role_runtimes = {
    qa: { engine: "claude", model: "claude-sonnet-5-5-high", effort: "high" },
    "ui-grader": { engine: "agy", model: "gemini-4-neon-medium", effort: "medium" },
  };
  renderBossTicketDetail(liveTicket);
  const qaAfterSwap = findByClass(findNodeById(graphEl, "qa-c1"), "wf-node-llm")[0];
  __results.swappedQaLlm = qaAfterSwap ? qaAfterSwap.textContent : null;
  __results.swappedQaProv = qaAfterSwap ? qaAfterSwap.getAttribute("data-provider") : null;

  // B3: Running with ALL runtime fields null -> zero .wf-node-llm on active nodes, header chip hidden,
  // and ticket list card falls back to live crew pill (not blank chip) with <= 3 badges.
  state.latestCrew.runs[0].active_engine = null;
  state.latestCrew.runs[0].active_model = null;
  state.latestCrew.runs[0].active_effort = null;
  state.latestCrew.runs[0].active_role_runtimes = null;
  renderBossTicketDetail(liveTicket);
  const crewLlmChip = document.getElementById("boss-crew-llm-chip");
  __results.nullRuntimeQaLlmCount = findByClass(findNodeById(graphEl, "qa-c1"), "wf-node-llm").length;
  __results.nullRuntimeHeaderChipHidden = crewLlmChip.classList.contains("hidden");

  state.latestTickets = {
    status: "ok",
    total: 1,
    by_status: { in_progress: 1 },
    projects: ["nostromo-hq"],
    tickets: [liveTicket],
  };
  renderBossTicketList(state.latestTickets);
  const card0 = els.bossTicketList.children[0];
  __results.nullRuntimeCardLlmChipCount = findByClass(card0, "boss-ticket-llm-chip").length;
  __results.nullRuntimeCardFallbackBadge = findByClass(card0, "is-live-running")[0]?.textContent || null;
  __results.nullRuntimeCardTotalBadges =
    findByClass(card0.children[0].children[0], "badge").length + card0.children[0].children[1].children.length;

  // Probe C: Transition matrix — deselection (null) -> blocked (advisor visible, failed friction visible)
  // -> in_review (advisor hidden) -> research running (workflow graph hidden, live strip active).
  resetBossTicketDetailEmpty();
  const crewBar = document.getElementById("boss-crew-bar");
  const advisorEl = document.getElementById("boss-effort-advisor");
  const frictionEl = document.getElementById("boss-crew-friction");
  __results.emptyBarLiveStrip = crewBar.classList.contains("is-live-strip");
  __results.emptyHeaderChipHidden = crewLlmChip.classList.contains("hidden");
  __results.emptyAdvisorHidden = advisorEl.classList.contains("hidden");

  const blockedTicket = {
    ...liveTicket,
    id: 401,
    ticket_key: "TKT-0401",
    status: "blocked",
    title: "Blocked ticket with failed run",
  };
  state.latestCrew.runs = [{
    ticket_id: 401,
    ticket_key: "TKT-0401",
    project: "nostromo-hq",
    status: "failed",
    crew_id: "Crew 4",
    current_stage: "QA-C3",
    current_cycle: 3,
    max_cycles: 3,
    failure_reason: "QA failed 3 cycles",
    friction_summary: "QA failed 3 cycles",
    started_at: "2026-12-16T00:00:00Z",
    finished_at: "2026-12-16T00:30:00Z",
    stage_timings: [],
    stage_history: [],
  }];
  state.selectedBossTicketId = blockedTicket.id;
  state.selectedBossTicketDetail = blockedTicket;
  renderBossTicketDetail(blockedTicket);
  __results.blockedAdvisorHidden = advisorEl.classList.contains("hidden");
  __results.blockedFrictionHidden = frictionEl.classList.contains("hidden");
  __results.blockedBarLiveStrip = crewBar.classList.contains("is-live-strip");

  const inReviewTicket = {
    ...liveTicket,
    id: 402,
    ticket_key: "TKT-0402",
    status: "in_review",
    title: "In review ticket",
  };
  state.latestCrew.runs = [];
  state.selectedBossTicketId = inReviewTicket.id;
  state.selectedBossTicketDetail = inReviewTicket;
  renderBossTicketDetail(inReviewTicket);
  __results.inReviewAdvisorHidden = advisorEl.classList.contains("hidden");

  const researchTicket = {
    ...liveTicket,
    id: 403,
    ticket_key: "TKT-0403",
    project: "research",
    status: "in_progress",
    title: "Research running ticket",
  };
  state.latestCrew.runs = [{
    ticket_id: 403,
    ticket_key: "TKT-0403",
    project: "research",
    status: "running",
    crew_id: "Crew 1",
    current_stage: "RESEARCH",
    current_cycle: 1,
    max_cycles: 1,
    started_at: "2026-12-16T01:00:00Z",
    active_engine: "agy",
    active_model: "gemini-4-neon-medium",
    active_effort: "medium",
    stage_timings: [],
    stage_history: [],
  }];
  state.selectedBossTicketId = researchTicket.id;
  state.selectedBossTicketDetail = researchTicket;
  renderBossTicketDetail(researchTicket);
  __results.researchGraphHidden = graphEl.classList.contains("hidden");
  __results.researchBarLiveStrip = crewBar.classList.contains("is-live-strip");
  __results.researchHeaderChip = crewLlmChip.textContent;
  __results.researchAdvisorHidden = advisorEl.classList.contains("hidden");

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

    # Probe A assertions
    assert data["fmtNullStringWithEngine"]["label"] == "codex · high"
    assert data["fmtNullStringWithEngine"]["provider"] == "codex"
    assert data["fmtUndefinedString"] is None
    assert data["fmtBareSuffix"] is None
    assert data["fmtLongUnknown"]["label"] == "my-super-long-c… · low"
    assert data["fmtLongUnknown"]["provider"] == "unknown"
    assert data["fmtOverrideEffort"]["label"] == "neon · high"
    assert data["fmtProtoEffort"]["label"] == "luna · constructor"
    assert data["protoNodeLookup"] is None

    # Probe B assertions
    assert data["fallbackQaLlm"] == "sol · med"
    assert data["fallbackUiLlm"] == "sol · med"
    assert data["partialSpecLlm"] == "agy · low"
    assert data["partialDevLlm"] == "luna"
    assert data["swappedQaLlm"] == "sonnet · high"
    assert data["swappedQaProv"] == "claude"
    assert data["nullRuntimeQaLlmCount"] == 0
    assert data["nullRuntimeHeaderChipHidden"] is True
    assert data["nullRuntimeCardLlmChipCount"] == 0
    assert data["nullRuntimeCardFallbackBadge"] is not None
    assert data["nullRuntimeCardTotalBadges"] <= 3

    # Probe C assertions
    assert data["emptyBarLiveStrip"] is False
    assert data["emptyHeaderChipHidden"] is True
    assert data["emptyAdvisorHidden"] is True
    assert data["blockedAdvisorHidden"] is False
    assert data["blockedFrictionHidden"] is False
    assert data["blockedBarLiveStrip"] is False
    assert data["inReviewAdvisorHidden"] is True
    assert data["researchGraphHidden"] is True
    assert data["researchBarLiveStrip"] is True
    assert data["researchHeaderChip"] == "neon · med"
    assert data["researchAdvisorHidden"] is True
