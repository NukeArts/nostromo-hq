"""Static HTML/CSS and Node VM tests for TKT-0020 fixed-height workloads viewport."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._workloads_viewport_helpers import (
    _extract_css_rule_block,
    _make_client,
    _run_workloads_vm_probe,
    _WorkloadsHtmlParser,
)


def test_static_html_css_wcag_aa_and_cache_busting(tmp_path: Path) -> None:
    """AC-1, AC-3, AC-5: Fixed heights, invariant chrome, WCAG AA contrast & SHA-256 cache."""
    client = _make_client(tmp_path)

    root = client.get("/")
    assert root.status_code == 200
    assert root.headers.get("cache-control") == "no-cache"

    parser = _WorkloadsHtmlParser()
    parser.feed(root.text)

    # Zero native HTML title attributes anywhere in index.html.
    assert parser.title_attrs == []

    # Automatic SHA-256 content-hash cache busting preserved.
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    css_resp = client.get("/static/styles.css")
    js_resp = client.get("/static/app.js")
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_resp.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_resp.content).hexdigest()[:8]}"
    )

    # Unversioned asset links on disk.
    index_on_disk = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/index.html"
    assert "?v=" not in index_on_disk.read_text(encoding="utf-8")

    # Always-mounted Overview header controls.
    freeze_tag, freeze_attrs = parser.elements_by_id["workloads-freeze-btn"]
    assert freeze_tag == "button"
    assert freeze_attrs.get("type") == "button"
    assert freeze_attrs.get("aria-pressed") == "false"
    assert "title" not in freeze_attrs
    assert len(str(freeze_attrs.get("data-tooltip") or "")) <= 160

    clear_tag, clear_attrs = parser.elements_by_id["workloads-clear-btn"]
    assert clear_tag == "button"
    assert clear_attrs.get("type") == "button"
    assert "disabled" in clear_attrs
    assert clear_attrs.get("aria-disabled") == "true"
    assert "title" not in clear_attrs
    assert len(str(clear_attrs.get("data-tooltip") or "")) <= 160

    css = css_resp.text
    assert css.count("{") == css.count("}")

    # Removed idle padding/header shrinkage so panel height stays 100% invariant.
    assert ".panel-workloads.is-idle" not in css

    # Fixed viewport heights and single-column scrolling.
    wl_list = _extract_css_rule_block(css, ".workloads-list")
    # TKT-0265: Overview list is content-driven, no inner scroll trap.
    assert "height: 150px;" not in wl_list
    assert "overflow-y: auto;" not in wl_list

    agent_wl_list = _extract_css_rule_block(css, ".agent-workloads-list")
    assert "height: 120px;" in agent_wl_list

    freeze_btn_css = _extract_css_rule_block(css, ".workload-freeze-btn")
    assert "min-width: 82px;" in freeze_btn_css

    frozen_list_css = _extract_css_rule_block(css, ".workloads-list.is-frozen")
    assert "border-color: var(--warn-border);" in frozen_list_css

    disabled_clear_css = _extract_css_rule_block(
        css, ".workload-clear-btn:disabled,\n.workload-ctrl-btn:disabled"
    )
    assert "opacity: 1;" in disabled_clear_css

    # Mobile rules enforce >= 34px touch height on controls.
    mobile_css = css[css.index("@media (max-width: 640px)") :]
    assert ".workload-ctrl-btn" in mobile_css
    assert "min-height: 34px;" in mobile_css

    # WCAG AA contrast checks (>= 4.5:1) across every workload state.
    palette = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    contrast_pairs = [
        ("live cmd on card", palette["--text-primary"], palette["--bg-card"]),
        ("live cmd on input", palette["--text-primary"], palette["--bg-input"]),
        ("live pill", palette["--ok-text"], palette["--ok-bg"]),
        ("live category pill", palette["--info-text"], palette["--info-bg"]),
        ("live stats on card", palette["--text-secondary"], palette["--bg-card"]),
        ("exited cmd on exited card", palette["--text-secondary"], palette["--workload-exited-bg"]),
        ("exited cmd on input", palette["--text-secondary"], palette["--bg-input"]),
        ("exited pill", palette["--neutral-text"], palette["--neutral-bg"]),
        ("exited stats on exited card", palette["--text-muted"], palette["--workload-exited-bg"]),
        ("frozen toggle", palette["--warn-text"], palette["--warn-bg"]),
        ("disabled clear recent", palette["--text-muted"], palette["--bg-input"]),
        ("idle strip", palette["--text-muted"], palette["--bg-input"]),
        ("expand cue on input", palette["--accent"], palette["--bg-input"]),
    ]
    for label, fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA failure for {label}: {ratio:.2f}:1 < 4.5:1"

    # JS hygiene: zero innerHTML, zero native .title assignments, prototype-safe maps.
    js = js_resp.text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert re.search(r"\.title\s*=", js) is None
    for map_name in (
        "workloadsExpanded",
        "workloadBuffers",
        "workloadFrozen",
        "workloadFrozenSnapshot",
        "workloadScrollTop",
        "workloadLatestAgentPayloads",
    ):
        assert f"{map_name}: Object.create(null)" in js


def test_vm_ring_buffer_burst_ttl_pid_reuse_freeze_clear_expand_and_proto_safety(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, AC-4, AC-5 + GÖDEL Probes: Ring buffer, TTL, reuse, Freeze, proto keys."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;

function mkProc(pid, category, command, elapsed = 10) {
  return {
    pid,
    category,
    command,
    elapsed_seconds: elapsed,
    cpu_percent: 12.5,
    mem_percent: 2.3,
  };
}

function mkCtr(id, name, image = "localhost/test:latest") {
  return {
    id,
    names: [name],
    image,
    status: "Up 2m",
    state: "running",
    created: "2026-12-12T18:00:00Z",
  };
}

function mkPayload(procs, ctrs = []) {
  return {
    status: "ok",
    error: null,
    user: "agent",
    pytest_count: procs.filter((p) => p.category === "pytest").length,
    chromium_count: procs.filter((p) => p.category === "chromium").length,
    podman_count: ctrs.length,
    processes_status: "ok",
    podman_status: "ok",
    processes: procs,
    containers: ctrs,
  };
}

function listSummary(listEl) {
  const rows = listEl.querySelectorAll(".workload-item");
  return rows.map((row) => {
    const badges = row.querySelectorAll(".badge");
    const stateBadge = row.querySelector(".workload-state-badge");
    const cmdBtn = row.querySelector(".workload-command");
    const cmdText = row.querySelector(".workload-command-text");
    return {
      status: row.getAttribute("data-workload-status"),
      key: row.getAttribute("data-workload-key"),
      badgeCount: badges.length,
      stateText: stateBadge ? stateBadge.textContent : "",
      cmdText: cmdText ? cmdText.textContent : "",
      cmdTooltip: cmdBtn ? cmdBtn.getAttribute("data-tooltip") : null,
      ariaExpanded: cmdBtn ? cmdBtn.getAttribute("aria-expanded") : null,
    };
  });
}

// 1. Start idle (0)
hq.renderWorkloads(mkPayload([]));
const idleHasStrip = workloadsListEl.querySelectorAll(".workload-idle-strip").length === 1;
const clearDisabledWhenIdle = workloadsClearBtn.disabled;

// 2. Transition 0 -> 1 -> 8 -> 25 -> 0 burst (cap 20, live-first eviction)
const longUnbroken = "uv run pytest --token=" + "X".repeat(420);
hq.renderWorkloads(mkPayload([mkProc(101, "pytest", longUnbroken)]));
const after1 = listSummary(workloadsListEl);

// Expand the 420+ char command in place and verify tooltip stays <= 160 chars
const firstCmdBtn = workloadsListEl.querySelector(".workload-command");
firstCmdBtn.click();
const expandedAfterClick = {
  ariaExpanded: firstCmdBtn.getAttribute("aria-expanded"),
  hasClass: firstCmdBtn.classList.contains("is-expanded"),
  tooltip: firstCmdBtn.getAttribute("data-tooltip"),
};

// Transition 1 -> 8 (PID 101 exits, 8 new live arrive -> 8 live first, 1 exited after)
fakeNowMs += 5000;
const batch8 = Array.from({ length: 8 }, (_, i) =>
  mkProc(200 + i, "pytest", `pytest test_${i}.py`)
);
hq.renderWorkloads(mkPayload(batch8));
const after8 = listSummary(workloadsListEl);

// Scroll preservation check across auto-refresh
workloadsListEl.scrollTop = 74;
fakeNowMs += 2000;
hq.renderWorkloads(mkPayload(batch8));
const scrollPreserved = workloadsListEl.scrollTop;

// Transition 8 -> 25 live burst (must cap to 20 live, evicting exited items first)
fakeNowMs += 2000;
const batch25 = Array.from({ length: 25 }, (_, i) =>
  mkProc(300 + i, "chromium", `chromium --job=${i}`)
);
hq.renderWorkloads(mkPayload(batch25));
const after25 = listSummary(workloadsListEl);

// Transition 25 -> 0 (20 capped entries all become Exited)
fakeNowMs += 1000;
const exitTimestamp = fakeNowMs;
hq.renderWorkloads(mkPayload([]));
const after25To0 = listSummary(workloadsListEl);
const clearEnabledWhenExited = !workloadsClearBtn.disabled;

// 3. Exact 60s TTL boundary: 59,999ms retained -> 60,000ms expired
fakeNowMs = exitTimestamp + 59999;
hq.tickWorkloadExitedAges();
const countAt59999 = workloadsListEl.querySelectorAll(".workload-item").length;
const badgeAt59999 = workloadsListEl.querySelector(".workload-state-badge").textContent;

fakeNowMs = exitTimestamp + 60000;
hq.tickWorkloadExitedAges();
const countAt60000 = workloadsListEl.querySelectorAll(".workload-item").length;
const idleAfterExpiry = workloadsListEl.querySelectorAll(".workload-idle-strip").length === 1;
const clearDisabledAfterExpiry = workloadsClearBtn.disabled;

// 4. PID & container identity reuse + prototype-key safety + XSS text-node safety
const xssCmd = '<img src=x onerror="window.__xss=1"> && pytest safe.py';
const xssCtrName = '<script>window.__xss=2</script>';
hq.renderWorkloads(
  mkPayload(
    [mkProc(500, "pytest", "pytest alpha.py"), mkProc(501, "pytest", xssCmd)],
    [mkCtr("__proto__", "toString"), mkCtr("constructor", xssCtrName)]
  )
);
const xssCmdRendered = listSummary(workloadsListEl).some((r) => r.cmdText === xssCmd);
const xssRawElements = workloadsListEl.querySelectorAll("img, script").length;
const protoPolluted =
  Object.prototype.toString !== Object.prototype.toString || "overview" in Object.prototype;
fakeNowMs += 3000;
// PID 500 exits, then is reused for chromium with DIFFERENT command -> both coexist cleanly
hq.renderWorkloads(mkPayload([mkProc(500, "chromium", "chromium --reused-pid")]));
const afterPidReuse = listSummary(workloadsListEl);

// Same PID 500 + same command revives cleanly without duplicating
fakeNowMs += 2000;
hq.renderWorkloads(
  mkPayload([
    mkProc(500, "pytest", "pytest alpha.py"),
    mkProc(500, "chromium", "chromium --reused-pid"),
  ])
);
const afterPidRevive = listSummary(workloadsListEl);

// 5. Clear recent purges exited entries while keeping live entries
hq.renderWorkloads(mkPayload([mkProc(601, "pytest", "pytest live_only.py")]));
const exitedBeforeClear = listSummary(workloadsListEl).filter((r) => r.status === "exited").length;
workloadsClearBtn.click();
const afterClear = listSummary(workloadsListEl);

// 6. Freeze across multiple polls + Resume catch-up (and Agent tab isolation!)
workloadsFreezeBtn.click();
const frozenBtnState = {
  text: workloadsFreezeBtn.textContent,
  ariaPressed: workloadsFreezeBtn.getAttribute("aria-pressed"),
  listFrozenClass: workloadsListEl.classList.contains("is-frozen"),
};
fakeNowMs += 5000;
hq.renderWorkloads(mkPayload([mkProc(701, "pytest", "pytest during_freeze_1.py")]));
fakeNowMs += 5000;
hq.renderWorkloads(mkPayload([mkProc(702, "chromium", "chromium --during-freeze-2")]));
const whileFrozen = listSummary(workloadsListEl);

// Expand a command while frozen works in-place
const frozenCmdBtn = workloadsListEl.querySelector(".workload-command");
frozenCmdBtn.click();
const expandedWhileFrozen = frozenCmdBtn.getAttribute("aria-expanded");

// Resume reconciles immediately with latest polled snapshot (702 live + 701/601 exited)
workloadsFreezeBtn.click();
const afterResume = listSummary(workloadsListEl);
const resumedBtnState = {
  text: workloadsFreezeBtn.textContent,
  ariaPressed: workloadsFreezeBtn.getAttribute("aria-pressed"),
  listFrozenClass: workloadsListEl.classList.contains("is-frozen"),
};

// 7. Agent tab independent Freeze/Resume + Clear recent + scrollTop preservation
const mkAgent = (role, procs) => ({
  role,
  label: role.toUpperCase(),
  description: `${role} role`,
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1,
  ok_count: 1,
  pass_count: 0,
  fail_count: 0,
  success_rate_percent: 100.0,
  latest_status: "ok",
  latest_run: {
    ts: "2026-12-12T18:00:00Z",
    project: "nostromo-hq",
    role,
    status: "ok",
    notes: "ok",
  },
  runs: [{
    ts: "2026-12-12T18:00:00Z",
    project: "nostromo-hq",
    role,
    status: "ok",
    notes: "ok",
  }],
  is_running: procs.length > 0,
  workload_categories: ["pytest", "chromium"],
  active_processes: procs,
  active_containers: [],
  artifacts: [],
});

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent("dev", [mkProc(901, "pytest", "pytest dev_1.py")]));
const devContainer = hq.els.agentContainers.dev;
const devList1 = devContainer.querySelector(".agent-workloads-list");
devList1.scrollTop = 44;
hq.renderAgentView(mkAgent("dev", [mkProc(901, "pytest", "pytest dev_1.py")]));
const devScrollPreserved = devContainer.querySelector(".agent-workloads-list").scrollTop;

const devFreezeBtn = devContainer.querySelector(".workload-freeze-btn");
devFreezeBtn.click();
const devFrozenOverviewUnfrozen =
  hq.state.workloadFrozen.dev === true && Boolean(hq.state.workloadFrozen.overview) === false;
fakeNowMs += 4000;
hq.renderAgentView(mkAgent("dev", [mkProc(902, "pytest", "pytest dev_2.py")]));
const devWhileFrozen = listSummary(devContainer.querySelector(".agent-workloads-list"));
devContainer.querySelector(".workload-freeze-btn").click();
const devAfterResume = listSummary(devContainer.querySelector(".agent-workloads-list"));

// Global audit: zero [title] attrs and all [data-tooltip] <= 160 chars
const allEls = bodyEl.querySelectorAll("*");
const allNodes = [];
(function walk(n) {
  if (!n || n.nodeType !== 1) return;
  allNodes.push(n);
  for (const c of n.children || []) walk(c);
})(bodyEl);
const nativeTitleCount = allNodes.filter((n) => n.hasAttribute("title") || Boolean(n.title)).length;
const maxTooltipLen = allNodes.reduce(
  (max, n) => Math.max(max, String(n.getAttribute("data-tooltip") || "").length),
  0
);

console.log(JSON.stringify({
  innerHtmlAssignments,
  idleHasStrip,
  clearDisabledWhenIdle,
  after1,
  expandedAfterClick,
  after8Count: after8.length,
  after8LiveCount: after8.filter((r) => r.status === "live").length,
  after8ExitedCount: after8.filter((r) => r.status === "exited").length,
  after8FirstStatus: after8[0].status,
  after8LastStatus: after8[after8.length - 1].status,
  scrollPreserved,
  after25Count: after25.length,
  after25LiveCount: after25.filter((r) => r.status === "live").length,
  after25To0Count: after25To0.length,
  after25To0ExitedCount: after25To0.filter((r) => r.status === "exited").length,
  clearEnabledWhenExited,
  countAt59999,
  badgeAt59999,
  countAt60000,
  idleAfterExpiry,
  clearDisabledAfterExpiry,
  protoPolluted,
  xssCmdRendered,
  xssRawElements,
  afterPidReuseCount: afterPidReuse.length,
  afterPidReuseLiveCmds: afterPidReuse.filter((r) => r.status === "live").map((r) => r.cmdText),
  afterPidReuseExitedCmds: afterPidReuse.filter((r) => r.status === "exited").map((r) => r.cmdText),
  afterPidReviveLiveCount: afterPidRevive.filter((r) => r.status === "live").length,
  exitedBeforeClear,
  afterClearCount: afterClear.length,
  afterClearLiveOnly: afterClear.every((r) => r.status === "live"),
  frozenBtnState,
  whileFrozenCmds: whileFrozen.map((r) => r.cmdText),
  expandedWhileFrozen,
  afterResumeLiveCmds: afterResume.filter((r) => r.status === "live").map((r) => r.cmdText),
  afterResumeExitedCount: afterResume.filter((r) => r.status === "exited").length,
  resumedBtnState,
  devScrollPreserved,
  devFrozenOverviewUnfrozen,
  devWhileFrozenCmds: devWhileFrozen.map((r) => r.cmdText),
  devAfterResumeLiveCmds: devAfterResume.filter((r) => r.status === "live").map((r) => r.cmdText),
  nativeTitleCount,
  maxTooltipLen,
}));
"""
    res = _run_workloads_vm_probe(js, body_js)
    assert res["innerHtmlAssignments"] == 0
    assert res["nativeTitleCount"] == 0
    assert res["maxTooltipLen"] <= 160
    assert res["idleHasStrip"] is True
    assert res["clearDisabledWhenIdle"] is True

    # 1-item row structure & badge restraint (<= 2 badges per row) + micro-hint tooltip
    assert len(res["after1"]) == 1
    assert res["after1"][0]["badgeCount"] == 2
    assert res["after1"][0]["status"] == "live"
    assert res["after1"][0]["stateText"] == "Live"
    assert res["after1"][0]["cmdTooltip"] == "Click to expand full command"
    assert res["expandedAfterClick"] == {
        "ariaExpanded": "true",
        "hasClass": True,
        "tooltip": "Click to collapse command",
    }

    # 1 -> 8: inline list is capped to the top 4 (TKT-0265); buffer still holds all
    assert res["after8Count"] == 4  # TKT-0265: top-4 inline
    assert res["after8LiveCount"] == 4
    assert res["after8ExitedCount"] == 0
    assert res["after8FirstStatus"] == "live"
    assert res["after8LastStatus"] == "live"
    assert res["scrollPreserved"] == 74

    # 8 -> 25 -> 0 burst: capped at 20, live-first eviction
    assert res["after25Count"] == 4
    assert res["after25LiveCount"] == 4
    assert res["after25To0Count"] == 4
    assert res["after25To0ExitedCount"] == 4
    assert res["clearEnabledWhenExited"] is True

    # Exact 60s TTL boundary
    assert res["countAt59999"] == 4
    assert res["badgeAt59999"] == "Exited · 59s ago"
    assert res["countAt60000"] == 0
    assert res["idleAfterExpiry"] is True
    assert res["clearDisabledAfterExpiry"] is True

    # PID reuse, XSS text-node rendering & prototype-key safety
    assert res["protoPolluted"] is False
    assert res["xssCmdRendered"] is True
    assert res["xssRawElements"] == 0
    assert res["afterPidReuseLiveCmds"] == ["chromium --reused-pid"]
    assert "pytest alpha.py" in res["afterPidReuseExitedCmds"]
    assert res["afterPidReviveLiveCount"] == 2

    # Clear recent
    assert res["exitedBeforeClear"] >= 1
    assert res["afterClearCount"] == 1
    assert res["afterClearLiveOnly"] is True

    # Freeze across multiple polls + Resume catch-up
    assert res["frozenBtnState"] == {
        "text": "Resume",
        "ariaPressed": "true",
        "listFrozenClass": True,
    }
    assert res["whileFrozenCmds"] == ["pytest live_only.py"]
    assert res["expandedWhileFrozen"] == "true"
    assert res["afterResumeLiveCmds"] == ["chromium --during-freeze-2"]
    assert res["afterResumeExitedCount"] >= 2
    assert res["resumedBtnState"] == {
        "text": "Freeze",
        "ariaPressed": "false",
        "listFrozenClass": False,
    }

    # Agent tab isolation + scroll preservation
    assert res["devScrollPreserved"] == 44
    assert res["devFrozenOverviewUnfrozen"] is True
    assert res["devWhileFrozenCmds"] == ["pytest dev_1.py"]
    assert res["devAfterResumeLiveCmds"] == ["pytest dev_2.py"]


def test_vm_agent_frozen_dom_run_history_update_and_hidden_subview_scroll(
    tmp_path: Path,
) -> None:
    """DEF-1 & DEF-2 regressions: frozen Agent DOM + Run History updates + hidden subview scroll."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body_js = r"""
const hq = sandbox.__hq;
const mkRun = (ts, notes) => ({
  ts,
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes,
});
const mkProc = (pid, cmd) => ({
  pid,
  category: "pytest",
  command: cmd,
  elapsed_seconds: 5,
  cpu_percent: 4.0,
  mem_percent: 1.0,
});
const mkAgent = (procs, runs) => ({
  role: "dev",
  label: "Dev",
  description: "Developer",
  artifact_filename: "DEV_HANDOFF.md",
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

const run1 = mkRun("2026-12-12T18:00:00Z", "cycle 1 run");
const run2 = mkRun("2026-12-12T18:05:00Z", "cycle 2 run");

hq.state.agentActiveView.dev = "history";
hq.setActiveTab("dev", { updateHash: false });
hq.renderAgentView(mkAgent([mkProc(101, "pytest wave1.py")], [run1]));

// Transition wave1 to exited while adding wave2 so we have both live + exited
fakeNowMs += 2000;
hq.renderAgentView(mkAgent([mkProc(102, "pytest wave2.py")], [run1]));

const devContainer = hq.els.agentContainers.dev;
const wlListBefore = devContainer.querySelector(".agent-workloads-list");
wlListBefore.scrollTop = 58;
devContainer.querySelector(".workload-freeze-btn").click();
const cmdBefore = wlListBefore.querySelector(".workload-command");

// Poll arrives with new workload AND new Run History row while Frozen
fakeNowMs += 15000;
hq.renderAgentView(mkAgent([mkProc(103, "pytest wave3.py")], [run2, run1]));

const wlListAfterPoll = devContainer.querySelector(".agent-workloads-list");
const cmdAfterPoll = wlListAfterPoll.querySelector(".workload-command");
const historyRowsAfterPoll = devContainer.querySelector("tbody").querySelectorAll("tr").length;

// Switch away to Overview, run another poll, and return to Dev while still Frozen
hq.setActiveTab("overview", { updateHash: false });
fakeNowMs += 15000;
hq.renderAgentView(mkAgent([mkProc(104, "pytest wave4.py")], [run2, run1]));
hq.setActiveTab("dev", { updateHash: false });

const wlListAfterTabSwitch = devContainer.querySelector(".agent-workloads-list");
const cmdAfterTabSwitch = wlListAfterTabSwitch.querySelector(".workload-command");
const scrollAfterFrozenReturn = wlListAfterTabSwitch.scrollTop;

// Clear recent while Frozen must update DOM to drop exited wave1 while staying frozen
devContainer.querySelector(".workload-clear-btn").click();
const itemsAfterClearWhileFrozen = wlListAfterTabSwitch
  .querySelectorAll(".workload-item")
  .map((el) => ({
    status: el.getAttribute("data-workload-status"),
    cmd: el.querySelector(".workload-command-text").textContent,
  }));
const stillFrozenAfterClear = hq.state.workloadFrozen.dev === true;

// Resume must immediately flush latest background buffer (wave4 live)
devContainer.querySelector(".workload-freeze-btn").click();
const liveCmdsAfterResume = wlListAfterTabSwitch
  .querySelectorAll(".workload-item")
  .filter((el) => el.classList.contains("is-live"))
  .map((el) => el.querySelector(".workload-command-text").textContent);

// Hidden subview scroll: Run History (scrollTop=64) -> Report -> poll -> Run History
wlListAfterTabSwitch.scrollTop = 64;
const viewBtns = devContainer.querySelectorAll(".agent-view-switch-btn");
const reportBtn = viewBtns.find((b) => b.getAttribute("data-agent-view") === "report");
const historyBtn = viewBtns.find((b) => b.getAttribute("data-agent-view") === "history");
reportBtn.click();
fakeNowMs += 15000;
hq.renderAgentView(mkAgent([mkProc(104, "pytest wave4.py")], [run2, run1]));
const savedScrollWhileOnReport = hq.state.workloadScrollTop.dev;
historyBtn.click();
const restoredScrollOnHistory = devContainer.querySelector(".agent-workloads-list").scrollTop;

console.log(JSON.stringify({
  sameListAfterPoll: wlListAfterPoll === wlListBefore,
  sameCmdAfterPoll: cmdAfterPoll === cmdBefore,
  historyRowsAfterPoll,
  sameListAfterTabSwitch: wlListAfterTabSwitch === wlListBefore,
  sameCmdAfterTabSwitch: cmdAfterTabSwitch === cmdBefore,
  scrollAfterFrozenReturn,
  itemsAfterClearWhileFrozen,
  stillFrozenAfterClear,
  liveCmdsAfterResume,
  savedScrollWhileOnReport,
  restoredScrollOnHistory,
}));
"""
    res = _run_workloads_vm_probe(js, body_js)
    assert res["sameListAfterPoll"] is True
    assert res["sameCmdAfterPoll"] is True
    assert res["historyRowsAfterPoll"] == 2
    assert res["sameListAfterTabSwitch"] is True
    assert res["sameCmdAfterTabSwitch"] is True
    assert res["scrollAfterFrozenReturn"] == 58
    assert res["stillFrozenAfterClear"] is True
    assert res["itemsAfterClearWhileFrozen"] == [{"status": "live", "cmd": "pytest wave2.py"}]
    assert res["liveCmdsAfterResume"] == ["pytest wave4.py"]
    assert res["savedScrollWhileOnReport"] == 64
    assert res["restoredScrollOnHistory"] == 64
