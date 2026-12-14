"""VM edge-case QA tests for Workloads fixed-height viewport and scroll preservation."""

from __future__ import annotations

from pathlib import Path

from tests._qa_workloads_viewport_harness import (
    _make_client,
    _run_cssom_aware_vm_probe,
)


def test_qa_vm_partial_eviction_live_first_and_exited_recency_order(tmp_path: Path) -> None:
    """GÖDEL Probe: 15 live + 10 exited -> keeps all 15 live + 5 most-recently-exited."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkProc = (pid, cmd) => ({
  pid,
  category: "pytest",
  command: cmd,
  elapsed_seconds: 5,
  cpu_percent: 4.0,
  mem_percent: 1.0,
});
const mkPayload = (procs) => ({
  status: "ok", error: null, user: "agent",
  pytest_count: procs.length, chromium_count: 0, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: procs, containers: [],
});

// Wave 1 (oldest): 5 processes run and exit at t+1s
hq.renderWorkloads(mkPayload([1, 2, 3, 4, 5].map((i) => mkProc(100 + i, `old_${i}`))));
fakeNowMs += 1000;
// Wave 2 (newer): 5 processes arrive while wave 1 exits
hq.renderWorkloads(mkPayload([1, 2, 3, 4, 5].map((i) => mkProc(200 + i, `mid_${i}`))));
fakeNowMs += 2000;
// Wave 3: 15 live processes arrive while wave 2 exits -> 15 live + 5 mid + 5 old = 25 total
const live15 = Array.from({ length: 15 }, (_, i) => mkProc(300 + i, `live_${i}`));
hq.renderWorkloads(mkPayload(live15));

const rows = workloadsListEl.querySelectorAll(".workload-item").map((row) => ({
  status: row.getAttribute("data-workload-status"),
  cmd: row.querySelector(".workload-command-text").textContent,
}));

// Verify expanded key pruning when an expanded row is evicted from the ring buffer
const midCmdBtn = workloadsListEl.querySelectorAll(".workload-command")[16];
midCmdBtn.click();
const expandedKeysBeforeEviction = Object.keys(hq.state.workloadsExpanded).length;
fakeNowMs += 1000;
const live20 = Array.from({ length: 20 }, (_, i) => mkProc(400 + i, `burst_${i}`));
hq.renderWorkloads(mkPayload(live20));
const expandedKeysAfterEviction = Object.keys(hq.state.workloadsExpanded).length;

console.log(JSON.stringify({
  total: rows.length,
  liveCmds: rows.filter((r) => r.status === "live").map((r) => r.cmd),
  exitedCmds: rows.filter((r) => r.status === "exited").map((r) => r.cmd),
  first15AllLive: rows.slice(0, 15).every((r) => r.status === "live"),
  last5AllExited: rows.slice(15).every((r) => r.status === "exited"),
  expandedKeysBeforeEviction,
  expandedKeysAfterEviction,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["total"] == 20
    assert res["first15AllLive"] is True
    assert res["last5AllExited"] is True
    assert len(res["liveCmds"]) == 15
    assert sorted(res["exitedCmds"]) == [f"mid_{i}" for i in range(1, 6)]
    assert res["expandedKeysBeforeEviction"] == 1
    assert res["expandedKeysAfterEviction"] == 0


def test_qa_vm_expiry_during_freeze_and_age_ticker_lifecycle(tmp_path: Path) -> None:
    """GÖDEL Probe: Exited items held past 60s while frozen prune on Resume; zero timer leaks."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkPayload = (procs) => ({
  status: "ok", error: null, user: "agent",
  pytest_count: procs.length, chromium_count: 0, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: procs, containers: [],
});

hq.renderWorkloads(mkPayload([{
  pid: 55, category: "pytest", command: "pytest fast.py",
  elapsed_seconds: 1, cpu_percent: 2.0, mem_percent: 0.5,
}]));
const intervalsWhenLiveOnly = activeIntervals.size;

// Process exits -> 1s ticker starts
fakeNowMs += 1000;
hq.renderWorkloads(mkPayload([]));
const intervalsWhenExitedVisible = activeIntervals.size;

// Freeze at t+10s -> ticker stops and badge stays pinned at 10s
fakeNowMs += 10000;
hq.tickWorkloadExitedAges();
workloadsFreezeBtn.click();
const intervalsWhileFrozen = activeIntervals.size;
const frozenBadgeAt10s = workloadsListEl.querySelector(".workload-state-badge").textContent;

// Advance 120s (well past 60s TTL) and tick -> frozen DOM stays pinned at 10s
fakeNowMs += 120000;
hq.tickWorkloadExitedAges();
const frozenBadgeAt130s = workloadsListEl.querySelector(".workload-state-badge").textContent;
const frozenRowCountAt130s = workloadsListEl.querySelectorAll(".workload-item").length;

// Resume -> expired entry is pruned immediately, idle strip rendered, Clear disabled, 0 intervals
workloadsFreezeBtn.click();
const rowCountAfterResume = workloadsListEl.querySelectorAll(".workload-item").length;
const idleAfterResume = workloadsListEl.querySelectorAll(".workload-idle-strip").length === 1;
const clearDisabledAfterResume = workloadsClearBtn.disabled;
const intervalsAfterResume = activeIntervals.size;

// Tab switch away from visible exited Overview scope must stop the 1s ticker
hq.renderWorkloads(mkPayload([{
  pid: 56, category: "pytest", command: "pytest tab_switch.py",
  elapsed_seconds: 1, cpu_percent: 1.0, mem_percent: 0.5,
}]));
fakeNowMs += 1000;
hq.renderWorkloads(mkPayload([]));
const intervalsBeforeTabSwitch = activeIntervals.size;
hq.setActiveTab("dev", { updateHash: false });
const intervalsAfterTabSwitch = activeIntervals.size;
hq.setActiveTab("overview", { updateHash: false });
const intervalsAfterReturn = activeIntervals.size;

console.log(JSON.stringify({
  intervalsWhenLiveOnly,
  intervalsWhenExitedVisible,
  intervalsWhileFrozen,
  frozenBadgeAt10s,
  frozenBadgeAt130s,
  frozenRowCountAt130s,
  rowCountAfterResume,
  idleAfterResume,
  clearDisabledAfterResume,
  intervalsAfterResume,
  intervalsBeforeTabSwitch,
  intervalsAfterTabSwitch,
  intervalsAfterReturn,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["intervalsWhenLiveOnly"] == 0
    assert res["intervalsWhenExitedVisible"] == 1
    assert res["intervalsWhileFrozen"] == 0
    assert res["frozenBadgeAt10s"] == "Exited · 10s ago"
    assert res["frozenBadgeAt130s"] == "Exited · 10s ago"
    assert res["frozenRowCountAt130s"] == 1
    assert res["rowCountAfterResume"] == 0
    assert res["idleAfterResume"] is True
    assert res["clearDisabledAfterResume"] is True
    assert res["intervalsAfterResume"] == 0
    assert res["intervalsBeforeTabSwitch"] == 1
    assert res["intervalsAfterTabSwitch"] == 0
    assert res["intervalsAfterReturn"] == 1


def test_qa_vm_clock_skew_malformed_fields_and_huge_container_tooltip_clamp(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe: Backward clock skew, empty commands, huge container names & <= 2 badges."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const hugeName = "ctr_" + "N".repeat(450);
const hugeImage = "registry.example.com/" + "I".repeat(420) + ":latest";

hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 1, chromium_count: 0, podman_count: 1,
  processes_status: "ok", podman_status: "ok",
  processes: [{
    pid: 77, category: "pytest", command: "",
    elapsed_seconds: 0, cpu_percent: 0, mem_percent: 0,
  }],
  containers: [{
    id: "", names: [hugeName], image: hugeImage,
    status: "", state: "", created: "",
  }],
});

// Exit both, then jump clock BACKWARD by 30s to probe negative elapsed guard
fakeNowMs += 5000;
hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 0, chromium_count: 0, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: [], containers: [],
});
fakeNowMs -= 30000;
hq.tickWorkloadExitedAges();

const rows = workloadsListEl.querySelectorAll(".workload-item").map((row) => {
  const identTip = row.querySelector(".workload-item-ident").getAttribute("data-tooltip") || "";
  const cmdTip = row.querySelector(".workload-command").getAttribute("data-tooltip") || "";
  return {
    badgeCount: row.querySelectorAll(".badge").length,
    stateText: row.querySelector(".workload-state-badge").textContent,
    identTipLen: String(identTip).length,
    cmdTipLen: String(cmdTip).length,
  };
});

console.log(JSON.stringify({ rows, innerHtmlAssignments }));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert len(res["rows"]) == 2
    for row in res["rows"]:
        assert row["badgeCount"] <= 2
        assert row["stateText"] == "Exited · 0s ago"
        assert row["identTipLen"] <= 160
        assert row["cmdTipLen"] <= 160


def test_qa_vm_frozen_agent_workload_dom_preserved_across_poll(tmp_path: Path) -> None:
    """GÖDEL DEF-1 Regression: Freezing an Agent tab must pause DOM updates on polls."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const baseRun = {
  ts: "2026-12-12T18:00:00Z",
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes: "ok",
};
const mkAgent = (procs) => ({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1, ok_count: 1, pass_count: 0, fail_count: 0,
  success_rate_percent: 100.0, latest_status: "ok",
  latest_run: baseRun,
  runs: [baseRun],
  is_running: procs.length > 0,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});
const p1 = [{
  pid: 901, category: "pytest", command: "pytest frozen_target.py",
  elapsed_seconds: 5, cpu_percent: 5, mem_percent: 1,
}];
const p2 = [{
  pid: 902, category: "pytest", command: "pytest next_poll.py",
  elapsed_seconds: 2, cpu_percent: 3, mem_percent: 1,
}];

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent(p1));

const devContainer = hq.els.agentContainers.dev;
devContainer.querySelector(".workload-freeze-btn").click();
const listBefore = devContainer.querySelector(".agent-workloads-list");
const cmdBefore = listBefore.querySelector(".workload-command");
cmdBefore.focus();

// Simulate a 15s background poll arriving while Dev workloads are Frozen
fakeNowMs += 15000;
hq.renderAgentView(mkAgent(p2));

const listAfter = devContainer.querySelector(".agent-workloads-list");
const cmdAfter = listAfter.querySelector(".workload-command");

console.log(JSON.stringify({
  sameListNode: listAfter === listBefore,
  sameCmdNode: cmdAfter === cmdBefore,
  cmdStillConnected: cmdBefore.isConnected,
  focusPreserved: documentMock.activeElement === cmdBefore,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["sameListNode"] is True, (
        "DEF-1: renderAgentView destroyed and recreated .agent-workloads-list while Frozen"
    )
    assert res["sameCmdNode"] is True, (
        "DEF-1: frozen Agent workload command node was detached on poll"
    )
    assert res["cmdStillConnected"] is True
    assert res["focusPreserved"] is True


def test_qa_vm_agent_scroll_preserved_across_hidden_tab_refresh(tmp_path: Path) -> None:
    """GÖDEL DEF-2 Regression: Agent .agent-workloads-list scrollTop survives hidden-tab polls."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const baseRun = {
  ts: "2026-12-12T18:00:00Z",
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes: "ok",
};
const procs = Array.from({ length: 6 }, (_, i) => ({
  pid: 1200 + i, category: "pytest", command: `pytest suite_${i}.py`,
  elapsed_seconds: 10 + i, cpu_percent: 6, mem_percent: 1,
}));
const mkAgent = () => ({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1, ok_count: 1, pass_count: 0, fail_count: 0,
  success_rate_percent: 100.0, latest_status: "ok",
  latest_run: baseRun,
  runs: [baseRun],
  is_running: true,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent());

const devContainer = hq.els.agentContainers.dev;
const list1 = devContainer.querySelector(".agent-workloads-list");
list1.scrollTop = 72;
list1.dispatchEvent({ type: "scroll", target: list1 });
const savedBeforeSwitch = hq.state.workloadScrollTop.dev;

// Switch to Overview (hides #panel-tab-dev so CSSOM scrollTop reads 0), then poll refreshes Dev
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderAgentView(mkAgent());
const savedAfterHiddenPoll = hq.state.workloadScrollTop.dev;

// Switch back to Dev -> scrollTop must be restored to 72
hq.setActiveTab("dev", { updateHash: false });
const restoredScrollTop = devContainer.querySelector(".agent-workloads-list").scrollTop;

console.log(JSON.stringify({
  savedBeforeSwitch,
  savedAfterHiddenPoll,
  restoredScrollTop,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["savedBeforeSwitch"] == 72
    assert res["savedAfterHiddenPoll"] == 72, (
        "DEF-2: renderAgentView overwrote state.workloadScrollTop.dev with 0 while tab was hidden"
    )
    assert res["restoredScrollTop"] == 72


def test_qa_vm_cycle2_frozen_runs_disclosure_scroll_back_to_zero_and_multi_scope_isolation(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe: Frozen DOM survives Run History disclosure toggle, scroll 64->0,
    and multi-scope (Overview + Dev frozen, QA live) isolation across hidden-tab polls."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkRuns = (count, role) =>
  Array.from({ length: count }, (_, i) => ({
    ts: `2026-12-12T18:${String(i).padStart(2, "0")}:00Z`,
    project: "nostromo-hq",
    role,
    status: "ok",
    notes: `run-${i}`,
  }));

const mkProcs = (prefix, basePid, count) =>
  Array.from({ length: count }, (_, i) => ({
    pid: basePid + i,
    category: i % 2 === 0 ? "pytest" : "chromium",
    command: `uv run pytest tests/${prefix}_${i}.py --token=${"A".repeat(80)}`,
    elapsed_seconds: 10 + i,
    cpu_percent: 8.5,
    mem_percent: 1.5,
  }));

const mkAgent = (role, label, procs, runs) => ({
  role,
  label,
  description: label,
  artifact_filename: role === "dev" ? "DEV_HANDOFF.md" : "QA_REPORT.md",
  total_runs: runs.length,
  ok_count: runs.length,
  pass_count: 0,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: "ok",
  latest_run: runs[0],
  runs,
  is_running: procs.length > 0,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});

const ovProcs1 = mkProcs("ov_a", 3000, 6);
const ovProcs2 = mkProcs("ov_b", 3100, 3);
const devProcs1 = mkProcs("dev_a", 4000, 6);
const devProcs2 = mkProcs("dev_b", 4100, 2);
const qaProcs1 = mkProcs("qa_a", 5000, 3);
const qaProcs2 = mkProcs("qa_b", 5100, 4);

// 1. Render Overview, scroll to 80px, and Freeze Overview
hq.setActiveTab("overview", { updateHash: false });
hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 3, chromium_count: 3, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: ovProcs1, containers: [],
});
workloadsListEl.scrollTop = 80;
workloadsListEl.dispatchEvent({ type: "scroll", target: workloadsListEl });
hq.toggleWorkloadFreeze("overview");
const ovFirstCmdBefore = workloadsListEl.querySelector(".workload-command");

// 2. Render Dev (12 runs so disclosure bar appears) & QA, open Dev -> Run History
hq.state.agentActiveView.dev = "history";
hq.state.agentActiveView.qa = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent("dev", "Dev", devProcs1, mkRuns(12, "dev")));
hq.renderAgentView(mkAgent("qa", "QA", qaProcs1, mkRuns(2, "qa")));

const devContainer = hq.els.agentContainers.dev;
const qaContainer = hq.els.agentContainers.qa;
const devListBefore = devContainer.querySelector(".agent-workloads-list");
devListBefore.scrollTop = 64;
devListBefore.dispatchEvent({ type: "scroll", target: devListBefore });

// Expand first command, then Freeze Dev
const devCmdBeforeFreeze = devListBefore.querySelector(".workload-command");
devCmdBeforeFreeze.click();
devContainer.querySelector(".workload-freeze-btn").click();
const devCmdFrozen = devListBefore.querySelector(".workload-command");
const devExpandedWhenFrozen = devCmdFrozen.getAttribute("aria-expanded");

// 3. Click "Show all 12 runs" while Dev is Frozen -> calls renderAgentView directly!
const disclosureBtn = devContainer.querySelector(".btn-disclosure");
disclosureBtn.click();
const devTable = devContainer.querySelector(".data-table");
const devRunsAfterDisclosure =
  devTable && devTable.children[1] ? devTable.children[1].children.length : 0;
const sameDevListAfterDisclosure =
  devContainer.querySelector(".agent-workloads-list") === devListBefore;
const sameDevCmdAfterDisclosure =
  devContainer.querySelector(".agent-workloads-list").querySelector(".workload-command") ===
  devCmdFrozen;

// 4. Switch Dev -> Report -> Overview -> poll all 3 scopes -> Dev -> Run History
const devSwitchBtns = devContainer.querySelectorAll(".agent-view-switch-btn");
const devReportBtn = devSwitchBtns[0];
const devHistoryBtn = devSwitchBtns[1];
devReportBtn.click();
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderWorkloads({
  status: "ok", error: null, user: "agent",
  pytest_count: 2, chromium_count: 1, podman_count: 0,
  processes_status: "ok", podman_status: "ok",
  processes: ovProcs2, containers: [],
});
hq.renderAgentView(mkAgent("dev", "Dev", devProcs2, mkRuns(13, "dev")));
hq.renderAgentView(mkAgent("qa", "QA", qaProcs2, mkRuns(3, "qa")));

// QA (unfrozen) must immediately reflect qaProcs2 (4 live + 3 exited = 7)
const qaRowsAfterPoll = qaContainer
  .querySelector(".agent-workloads-list")
  .querySelectorAll(".workload-item").length;
const ovSameCmdAfterPoll = workloadsListEl.querySelector(".workload-command") === ovFirstCmdBefore;
const ovScrollAfterReturn = workloadsListEl.scrollTop;

// Resume Overview -> must NOT unfreeze Dev!
hq.toggleWorkloadFreeze("overview");
const devStillFrozenAfterOvResume = Boolean(hq.state.workloadFrozen.dev);

// Return to Dev -> Run History -> frozen DOM & scrollTop 64 must be intact
hq.setActiveTab("dev", { updateHash: false });
devHistoryBtn.click();
const sameDevCmdAfterRoundTrip =
  devContainer.querySelector(".agent-workloads-list").querySelector(".workload-command") ===
  devCmdFrozen;
const devScrollAfterRoundTrip = devContainer.querySelector(".agent-workloads-list").scrollTop;

// 5. Resume Dev, then scroll BACK TO TOP (64 -> 0), switch tab, poll, return -> must stay 0!
devContainer.querySelector(".workload-freeze-btn").click();
const devListLive = devContainer.querySelector(".agent-workloads-list");
devListLive.scrollTop = 0;
devListLive.dispatchEvent({ type: "scroll", target: devListLive });
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderAgentView(mkAgent("dev", "Dev", devProcs2, mkRuns(13, "dev")));
hq.setActiveTab("dev", { updateHash: false });
const devScrollAfterResetToZero = devContainer.querySelector(".agent-workloads-list").scrollTop;

console.log(JSON.stringify({
  devExpandedWhenFrozen,
  devRunsAfterDisclosure,
  sameDevListAfterDisclosure,
  sameDevCmdAfterDisclosure,
  qaRowsAfterPoll,
  ovSameCmdAfterPoll,
  ovScrollAfterReturn,
  devStillFrozenAfterOvResume,
  sameDevCmdAfterRoundTrip,
  devScrollAfterRoundTrip,
  devScrollAfterResetToZero,
  innerHtmlAssignments,
}));
"""
    res = _run_cssom_aware_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert res["devExpandedWhenFrozen"] == "true"
    assert res["devRunsAfterDisclosure"] == 12
    assert res["sameDevListAfterDisclosure"] is True
    assert res["sameDevCmdAfterDisclosure"] is True
    assert res["qaRowsAfterPoll"] == 7
    assert res["ovSameCmdAfterPoll"] is True
    assert res["ovScrollAfterReturn"] == 80
    assert res["devStillFrozenAfterOvResume"] is True
    assert res["sameDevCmdAfterRoundTrip"] is True
    assert res["devScrollAfterRoundTrip"] == 64
    assert res["devScrollAfterResetToZero"] == 0
