"""Adversarial QA / GÖDEL Check regression tests for TKT-0029.

Probes unstated invariants, boundary paradoxes, and out-of-band failure modes
outside the Developer's own test suite:
1. Initial deep-link `#boss/TKT-XXXX` race in `renderBossTicketList` vs
   `renderBossTicketsOverview`: single fetch, post-render scroll, missing 404
   deep-link notice preservation, direct-fetched ticket preservation, and
   empty-list deep-link handling.
2. Stale not-found notice hygiene: `#boss-tickets-notice` MUST clear when the
   user navigates to a valid ticket after a 404 jump.
3. Cross-surface tokenizer boundary parity: `Latest Activity` and expanded
   structured notes MUST NOT slice branch/path/hyphen-embedded tickets
   (`feat/TKT-0029-clickable-chips`, `worktree/TKT-0091`, `foo-TKT-0092-bar`),
   must not split multi-token inline code spans (`` `TKT-0018 SPEC.md` ``), and
   must not leak raw backticks around standalone jump chips.
4. Nested Markdown exclusions in Boss Dialogue: backticked tokens inside `<a>`,
   standalone tokens inside `<pre><code>`, `file://` links, and `.bak` paths
   never become `<button>`, while formatted/punctuated tokens work cleanly.
5. Hash route XSS / prototype-pollution resilience and mobile `< 768px`
   drill-down -> `← Back to tickets` -> re-click same-ticket recovery.
6. Artifact jump edge cases: pre-load click before `latestAgents`, role with
   zero artifacts, and re-opening manually closed `#boss-agent-details`.
7. Cycle 2 cross-path stale async fetch races (slow direct 200/404 vs fast
   cached selection and slow cached 200 vs fast direct 404).
8. Cycle 2 pre-load deep-link cancellation on tab switch before `/api/dashboard`
   resolves, pre-load `hashchange` queuing, and top-level tab hash cleanup.
9. Cycle 2 backtick/unicode/boundary tokenizer paradoxes (double backticks,
   padded backticks, dangling lone backtick, unicode adjacency, lowercase/path
   traps across Latest Activity, Telemetry Row, and Expanded Notes).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from tests._static_bundle import (
    materialized_app_js_path,
)


def _load_dev_helpers() -> Any:
    helper_path = Path(__file__).with_name("test_clickable_ticket_and_artifact_jump_links.py")
    spec = importlib.util.spec_from_file_location("_tkt0029_dev_helpers", helper_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_DEV_HELPERS = _load_dev_helpers()
_run_node_harness = _DEV_HELPERS._run_node_harness
_APP_JS_PATH = materialized_app_js_path()


def test_qa_initial_deeplink_single_fetch_scroll_and_missing_or_direct_ticket(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1 (AC-1.4, AC-2.2): Initial #boss/TKT-XXXX single fetch, scroll & 404/direct."""
    script = r"""
(async () => {
  const mkTickets = () => {
    const arr = [];
    for (let i = 1; i <= 10; i += 1) {
      const num = i === 10 ? 15 : i;
      const key = `TKT-${String(num).padStart(4, "0")}`;
      arr.push({
        id: num,
        ticket_key: key,
        project: "nostromo-hq",
        type: "feature",
        status: i === 10 ? "done" : "open",
        title: `Ticket ${key} title`,
      });
    }
    return arr;
  };

  function makeFetch(tickets, fetchLog) {
    return async (url) => {
      const u = String(url);
      fetchLog.push(u);
      if (u.startsWith("/api/dashboard")) {
        return {
          ok: true,
          status: 200,
          async json() {
            return {
              generated_at: "2026-12-12T15:05:00+01:00",
              git_commit: "eeea5bf",
              metrics: { status: "ok" },
              workspaces: { status: "ok", projects: [] },
              telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [] },
              workloads: { status: "ok", processes: [], containers: [] },
              agents: { status: "ok", agents: [] },
              tickets: {
                status: "ok",
                total: tickets.length,
                by_status: {
                  open: tickets.filter((t) => t.status === "open").length,
                  done: tickets.filter((t) => t.status === "done").length,
                },
                tickets,
              },
              crew: { status: "ok", runs: [] },
            };
          },
        };
      }
      const m = /^\/api\/tickets\/([^/?#]+)$/.exec(u);
      if (m) {
        const key = decodeURIComponent(m[1]);
        if (key === "TKT-0099") {
          return {
            ok: true,
            status: 200,
            async json() {
              return {
                id: 99,
                ticket_key: "TKT-0099",
                project: "nostromo-hq",
                type: "bug",
                status: "open",
                title: "Direct TKT-0099",
                description: "Direct payload",
                context: [],
              };
            },
          };
        }
        const found = tickets.find((t) => String(t.id) === key || t.ticket_key === key);
        if (found) {
          return {
            ok: true,
            status: 200,
            async json() {
              return { ...found, description: `Desc ${found.ticket_key}`, context: [] };
            },
          };
        }
        return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
      }
      return { ok: false, status: 404, async json() { return {}; } };
    };
  }

  const flush = async () => {
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r));
  };

  // 1a. Existing ticket on desktop: single /api/tickets/15 fetch + post-render scrollIntoView
  const logDesktop = [];
  const hDesktop = createDomHarness({
    initialHash: "#boss/TKT-0015",
    fetchImpl: makeFetch(mkTickets(), logDesktop),
    viewportWidth: 1440,
  });
  await flush();
  assert.strictEqual(
    logDesktop.filter((u) => u === "/api/tickets/15").length,
    1,
    `Expected exactly 1 fetch for /api/tickets/15, got ${JSON.stringify(logDesktop)}`
  );
  assert.ok(
    hDesktop.scrollIntoViewCalls.some(
      (c) => c.id === "boss-dialogue-detail" && c.detailHidden === false
    ),
    `Expected desktop deep-link scrollIntoView, got ${JSON.stringify(hDesktop.scrollIntoViewCalls)}`
  );

  // 1b. Existing ticket on mobile: single fetch + post-reveal scrollIntoView on detail bar
  const logMobile = [];
  const hMobile = createDomHarness({
    initialHash: "#boss/TKT-0015",
    fetchImpl: makeFetch(mkTickets(), logMobile),
    viewportWidth: 390,
  });
  await flush();
  assert.strictEqual(
    logMobile.filter((u) => u === "/api/tickets/15").length,
    1,
    `Expected exactly 1 mobile fetch for /api/tickets/15, got ${JSON.stringify(logMobile)}`
  );
  assert.ok(
    hMobile.scrollIntoViewCalls.some(
      (c) => c.id === "boss-mobile-detail-bar" && c.detailHidden === false
    ),
    `Expected mobile post-reveal scrollIntoView, got ${JSON.stringify(hMobile.scrollIntoViewCalls)}`
  );

  // 1c. Missing 404 ticket on initial load: surface calm notice, never swallow via fallback select
  const logMissing = [];
  const hMissing = createDomHarness({
    initialHash: "#boss/TKT-9999",
    fetchImpl: makeFetch(mkTickets(), logMissing),
    viewportWidth: 1440,
  });
  await flush();
  assert.strictEqual(
    hMissing.byId["boss-tickets-notice"].classList.contains("hidden"),
    false,
    `Missing deep-link TKT-9999 notice was swallowed (fetches=${JSON.stringify(logMissing)})`
  );
  assert.ok(
    hMissing.byId["boss-tickets-notice"].textContent.includes("TKT-9999"),
    `Expected TKT-9999 not-found notice, got: ${hMissing.byId["boss-tickets-notice"].textContent}`
  );
  assert.ok(
    hMissing.byId["boss-ticket-list"].children.length > 0,
    "Ticket list must still be rendered when deep-link ticket is 404"
  );

  // 1d. Direct-fetched ticket not in cached list on initial load: must not revert to TKT-0001
  const logDirect = [];
  const hDirect = createDomHarness({
    initialHash: "#boss/TKT-0099",
    fetchImpl: makeFetch(mkTickets(), logDirect),
    viewportWidth: 1440,
  });
  await flush();
  const actualDirectKey = hDirect.byId["boss-ticket-key"].textContent;
  assert.strictEqual(
    actualDirectKey,
    "TKT-0099",
    `Direct deep-link TKT-0099 overwritten by ${actualDirectKey} (${JSON.stringify(logDirect)})`
  );

  // 1e. Missing 404 deep-link with empty overview ticket list: show notice & empty state
  const logEmpty = [];
  const hEmpty = createDomHarness({
    initialHash: "#boss/TKT-9999",
    fetchImpl: makeFetch([], logEmpty),
    viewportWidth: 1440,
  });
  await flush();
  assert.strictEqual(
    hEmpty.byId["boss-tickets-notice"].classList.contains("hidden"),
    false,
    "Empty-list deep-link TKT-9999 notice must not be cancelled"
  );
  assert.ok(hEmpty.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));
  assert.ok(hEmpty.byId["boss-ticket-list"].children.length > 0);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_missing_ticket_notice_clears_after_selecting_valid_ticket(tmp_path: Path) -> None:
    """GÖDEL Probe 2 (AC-1.4): Stale 'not found' notice must clear upon selecting a valid ticket."""
    script = r"""
(async () => {
  const tickets = [
    {
      id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      type: "feature",
      status: "open",
      title: "One",
    },
    {
      id: 2,
      ticket_key: "TKT-0002",
      project: "nostromo-hq",
      type: "feature",
      status: "open",
      title: "Two",
    },
  ];
  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            generated_at: "2026-12-12T15:05:00+01:00",
            git_commit: "eeea5bf",
            metrics: { status: "ok" },
            workspaces: { status: "ok", projects: [] },
            telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [] },
            workloads: { status: "ok", processes: [], containers: [] },
            agents: { status: "ok", agents: [] },
            tickets: { status: "ok", total: 2, by_status: { open: 2 }, tickets },
            crew: { status: "ok", runs: [] },
          };
        },
      };
    }
    const m = /^\/api\/tickets\/([^/?#]+)$/.exec(u);
    if (m) {
      const key = decodeURIComponent(m[1]);
      const found = tickets.find((t) => String(t.id) === key || t.ticket_key === key);
      if (found) {
        return {
          ok: true,
          status: 200,
          async json() { return { ...found, description: "Desc", context: [] }; },
        };
      }
    }
    return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
  };

  const flush = async () => {
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r));
  };

  const h = createDomHarness({ initialHash: "#overview", fetchImpl });
  await flush();

  await h.hq.navigateToTicketKey("TKT-9999");
  await flush();
  assert.strictEqual(h.byId["boss-tickets-notice"].classList.contains("hidden"), false);
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));

  // Navigate to a valid ticket: stale TKT-9999 not-found notice must clear immediately
  await h.hq.navigateToTicketKey("TKT-0002");
  await flush();
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  const stuckNotice = h.byId["boss-tickets-notice"].textContent;
  assert.strictEqual(
    h.byId["boss-tickets-notice"].classList.contains("hidden"),
    true,
    `Stale TKT-9999 notice stayed visible after selecting TKT-0002: ${stuckNotice}`
  );
  assert.strictEqual(stuckNotice, "");

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_latest_activity_and_expanded_note_ticket_boundary_and_backtick_parity(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3 (AC-1.1, AC-3.1, AC-3.2): No branch/path slicing or raw backtick leaks."""
    script = r"""
(async () => {
  const h = createDomHarness();
  const isJump = (n) => n.tagName === "BUTTON" && n.classList.contains("note-token-link");

  // 3a. Latest Activity (renderRunNoteTokens path)
  const latestNote =
    "Merged feat/TKT-0029-clickable-chips; verified `TKT-0018`, " +
    "`TKT-0018 SPEC.md`, and `QA_REPORT.md`.";
  h.hq.renderAgents({
    status: "ok",
    agents: [
      {
        role: "qa",
        label: "QA",
        artifact_filename: "QA_REPORT.md",
        total_runs: 1,
        ok_count: 0,
        pass_count: 1,
        fail_count: 0,
        success_rate_percent: 100,
        is_running: false,
        latest_status: "pass",
        artifacts: [],
        active_processes: [],
        active_containers: [],
        latest_run: {
          ts: "2026-12-12T15:00:00+01:00",
          project: "nostromo-hq",
          role: "qa",
          status: "pass",
          notes: latestNote,
        },
        runs: [],
      },
    ],
  });

  const qaPanel = h.byId["panel-tab-qa"];
  const latestBox = h.findAll(qaPanel, (n) => n.classList.contains("agent-latest-box"))[0];
  const latestBtns = h.findAll(latestBox, isJump).map((b) => b.textContent);
  assert.deepStrictEqual(
    latestBtns,
    ["TKT-0018", "QA_REPORT.md"],
    `Latest Activity mis-tokenized branch or multi-token code span: ${JSON.stringify(latestBtns)}`
  );
  const latestNotesEl = h.findAll(latestBox, (n) => n.classList.contains("agent-latest-notes"))[0];
  assert.ok(
    !latestNotesEl.textContent.includes("`TKT-0018`") &&
      !latestNotesEl.textContent.includes("`QA_REPORT.md`"),
    `Standalone backticks leaked around Latest Activity jump buttons: ${latestNotesEl.textContent}`
  );

  // 3b. Expanded single-line telemetry note (appendTechnicalTokenChips path)
  const expandedNote =
    "TKT-0029 C1: checked worktree/TKT-0091, foo-TKT-0092-bar, feat/TKT-0093-branch, " +
    "(.agent-board/SPEC.md), docs/SPEC.md, SPEC.md.bak, " +
    ".agent-board/SPEC.md.bak, MY_SPEC.md, and QA_REPORT.md.";
  const wrap = h.hq.createClampableNote({
    text: expandedNote,
    key: "qa-boundary-note",
    activityRow: true,
    project: "nostromo-hq",
  });
  const toggleBtn = h.findAll(wrap, (n) => n.classList.contains("btn-text-toggle"))[0];
  assert.ok(toggleBtn, "Long note should have Show more button");
  toggleBtn.click();
  const structEl = h.findAll(wrap, (n) => n.classList.contains("note-structured"))[0];
  const expandedBtns = h.findAll(structEl, isJump).map((b) => b.textContent);
  assert.deepStrictEqual(
    expandedBtns,
    ["TKT-0029", ".agent-board/SPEC.md", "QA_REPORT.md"],
    `Expanded note falsely converted path/hyphen-embedded tickets: ${JSON.stringify(expandedBtns)}`
  );

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_dialogue_nested_markdown_anchors_pre_and_file_links_exclusions(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4 (AC-1, AC-3, GÖDEL d): Zero nested buttons inside <a>/<pre>/file links."""
    script = r"""
(async () => {
  const h = createDomHarness();
  const isJump = (n) => n.tagName === "BUTTON" && n.classList.contains("note-token-link");

  h.hq.state.bossDialogueMode = "all";
  h.hq.renderBossTicketDetail({
    id: 29,
    ticket_key: "TKT-0029",
    project: "nostromo-hq",
    type: "feature",
    status: "in_progress",
    title: "Nested markdown exclusions",
    description: "Desc",
    context: [
      {
        id: 1,
        role: "boss",
        kind: "comment",
        created_at: "2026-12-12T15:00:00+01:00",
        content: [
          "Check **`TKT-0002`** and *`QA_REPORT.md`* and (.agent-board/SPEC.md), " +
            "plus SPEC.md: and UI_GRADE.md;",
          "Ignore [`TKT-0099`](https://example.com), " +
            "[`.agent-board/SPEC.md`](https://example.com), " +
            ".agent-board/SPEC.md.bak, and [SPEC.md](file:///repo/.agent-board/SPEC.md).",
          "",
          "```",
          "TKT-0066",
          "```",
          "```",
          "SPEC.md",
          "```",
        ].join("\n"),
      },
    ],
  });

  const thread = h.byId["boss-dialogue-thread"];
  const btns = h.findAll(thread, isJump).map((b) => [
    b.textContent,
    b.getAttribute("data-ticket-key"),
    b.getAttribute("data-artifact"),
    b.getAttribute("data-project"),
  ]);
  assert.deepStrictEqual(btns, [
    ["TKT-0002", "TKT-0002", null, null],
    ["QA_REPORT.md", null, "QA_REPORT.md", "nostromo-hq"],
    [".agent-board/SPEC.md", null, "SPEC.md", "nostromo-hq"],
    ["SPEC.md", null, "SPEC.md", "nostromo-hq"],
    ["UI_GRADE.md", null, "UI_GRADE.md", "nostromo-hq"],
  ]);

  const anchorBtns = h
    .findAll(thread, (n) => n.tagName === "A")
    .flatMap((a) => h.findAll(a, (n) => n.tagName === "BUTTON"));
  const preBtns = h
    .findAll(thread, (n) => n.tagName === "PRE")
    .flatMap((p) => h.findAll(p, (n) => n.tagName === "BUTTON"));
  assert.strictEqual(anchorBtns.length, 0, "Zero <button> inside <a>");
  assert.strictEqual(preBtns.length, 0, "Zero <button> inside <pre>");

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_hash_route_xss_prototype_pollution_and_mobile_reclick_after_back(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5 (AC-2, GÖDEL c, f, g): Malformed/prototype hashes & mobile re-click flow."""
    script = r"""
(async () => {
  const tickets = [
    {
      id: 15,
      ticket_key: "TKT-0015",
      project: "nostromo-hq",
      type: "feature",
      status: "done",
      title: "Fifteen",
    },
  ];
  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            generated_at: "2026-12-12T15:05:00+01:00",
            git_commit: "eeea5bf",
            metrics: { status: "ok" },
            workspaces: { status: "ok", projects: [] },
            telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [] },
            workloads: { status: "ok", processes: [], containers: [] },
            agents: { status: "ok", agents: [] },
            tickets: { status: "ok", total: 1, by_status: { done: 1 }, tickets },
            crew: { status: "ok", runs: [] },
          };
        },
      };
    }
    if (u === "/api/tickets/15") {
      return {
        ok: true,
        status: 200,
        async json() {
          return { ...tickets[0], description: "Detail 15", context: [] };
        },
      };
    }
    return { ok: false, status: 404, async json() { return {}; } };
  };

  const flush = async () => {
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r));
  };

  const h = createDomHarness({ initialHash: "#overview", fetchImpl, viewportWidth: 390 });
  await flush();

  // Malformed, XSS, and prototype-pollution hashes all safely fall back to #overview
  for (const bad of [
    "#boss/TKT-0015/extra",
    "#boss/TKT-",
    "#boss/TKT-abc",
    "#boss/__proto__",
    "#__proto__",
    "#constructor",
    "#toString",
    "#boss/TKT-<img onerror=alert(1)>",
  ]) {
    const parsed = h.hq.parseHashRoute(bad);
    assert.strictEqual(
      parsed.tab,
      "overview",
      `Bad hash did not fall back safely to overview: ${bad}`
    );
    assert.strictEqual(
      parsed.ticketKey,
      null,
      `Bad hash unexpectedly parsed ticketKey: ${bad}`
    );
  }

  // Mobile drill-down -> Back to tickets -> re-clicking SAME TKT-0015 re-opens detail & scrolls
  await h.hq.navigateToTicketKey("TKT-0015");
  await flush();
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "detail");
  assert.strictEqual(h.byId["boss-dialogue-detail"].classList.contains("hidden"), false);

  h.byId["boss-mobile-back-btn"].click();
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "list");

  const scrollsBefore = h.scrollIntoViewCalls.length;
  await h.hq.navigateToTicketKey("TKT-0015");
  await flush();
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "detail");
  assert.strictEqual(h.byId["boss-dialogue-detail"].classList.contains("hidden"), false);
  const newScrolls = h.scrollIntoViewCalls.slice(scrollsBefore);
  assert.ok(
    newScrolls.some((c) => c.id === "boss-mobile-detail-bar" && c.detailHidden === false),
    `Expected mobile detail scroll on re-click after Back, got ${JSON.stringify(newScrolls)}`
  );

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_artifact_jump_pre_load_zero_artifacts_and_reopen_boss_details(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6 (AC-3, GÖDEL e): Pre-load jump, zero-artifact role & closed Boss details."""
    script = r"""
(async () => {
  const h = createDomHarness();

  // 6a. Artifact jump before latestAgents arrives: sets tab, hash, report view & project safely
  h.hq.navigateToBoardArtifact("QA_REPORT.md", { project: "nostromo-hq" });
  assert.strictEqual(h.hq.state.activeTab, "qa");
  assert.strictEqual(h.getCurrentHash(), "#qa");
  assert.strictEqual(h.hq.state.agentActiveView.qa, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.qa, "nostromo-hq");

  // 6b. Role with zero artifacts: switches from history to report cleanly without crashing
  h.hq.renderAgents({
    status: "ok",
    agents: [
      {
        role: "qa",
        label: "QA",
        artifact_filename: "QA_REPORT.md",
        total_runs: 0,
        ok_count: 0,
        pass_count: 0,
        fail_count: 0,
        success_rate_percent: null,
        is_running: false,
        latest_status: null,
        artifacts: [],
        active_processes: [],
        active_containers: [],
        runs: [],
      },
      {
        role: "boss",
        label: "Boss",
        artifact_filename: "SPEC.md",
        total_runs: 1,
        ok_count: 1,
        pass_count: 0,
        fail_count: 0,
        success_rate_percent: 100,
        is_running: false,
        latest_status: "ok",
        artifacts: [
          {
            project: "nostromo-hq",
            relative_path: ".agent-board/SPEC.md",
            content: "# SPEC",
            line_count: 1,
            size_bytes: 6,
            truncated: false,
            updated_at: "2026-12-12T15:00:00+01:00",
          },
        ],
        active_processes: [],
        active_containers: [],
        runs: [],
      },
    ],
  });

  h.hq.state.agentActiveView.qa = "history";
  h.hq.navigateToBoardArtifact("QA_REPORT.md", { project: "missing-project" });
  assert.strictEqual(h.hq.state.activeTab, "qa");
  assert.strictEqual(h.hq.state.agentActiveView.qa, "report");

  // 6c. Manually close #boss-agent-details then jump to SPEC.md -> re-opens details & Report view
  h.hq.state.bossAgentCoreExpanded = false;
  h.byId["boss-agent-details"].open = false;
  h.hq.state.agentActiveView.boss = "history";
  h.hq.navigateToBoardArtifact(".agent-board/SPEC.md", { project: "nostromo-hq" });
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.getCurrentHash(), "#boss");
  assert.strictEqual(h.hq.state.bossAgentCoreExpanded, true);
  assert.strictEqual(h.byId["boss-agent-details"].open, true);
  assert.strictEqual(h.hq.state.agentActiveView.boss, "report");

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_cycle2_cross_path_async_fetch_races(tmp_path: Path) -> None:
    """GÖDEL Probe 7 (Cycle 2, AC-5.2 b): Cross-path async races (direct 200/404 vs cached)."""
    script = r"""
(async () => {
  const tickets = [
    {
      id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      type: "feature",
      status: "open",
      title: "Ticket One",
    },
    {
      id: 2,
      ticket_key: "TKT-0002",
      project: "nostromo-hq",
      type: "feature",
      status: "open",
      title: "Ticket Two",
    },
  ];

  const deferred = {};
  const makeDeferred = (name) =>
    new Promise((resolve) => {
      deferred[name] = resolve;
    });

  let delayTarget = null;
  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            generated_at: "2026-12-12T15:30:00+01:00",
            git_commit: "19c9a57",
            metrics: { status: "ok" },
            workspaces: { status: "ok", projects: [] },
            telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [] },
            workloads: { status: "ok", processes: [], containers: [] },
            agents: { status: "ok", agents: [] },
            tickets: { status: "ok", total: 2, by_status: { open: 2 }, tickets },
            crew: { status: "ok", runs: [] },
          };
        },
      };
    }
    const m = /^\/api\/tickets\/([^/?#]+)$/.exec(u);
    if (m) {
      const key = decodeURIComponent(m[1]);
      if (delayTarget === key) {
        delayTarget = null;
        await makeDeferred(key);
      }
      if (key === "TKT-0099") {
        return {
          ok: true,
          status: 200,
          async json() {
            return {
              id: 99,
              ticket_key: "TKT-0099",
              project: "nostromo-hq",
              type: "bug",
              status: "open",
              title: "Direct TKT-0099",
              description: "Direct payload",
              context: [],
            };
          },
        };
      }
      const found = tickets.find((t) => String(t.id) === key || t.ticket_key === key);
      if (found) {
        return {
          ok: true,
          status: 200,
          async json() {
            return { ...found, description: `Desc ${found.ticket_key}`, context: [] };
          },
        };
      }
      return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
    }
    return { ok: false, status: 404, async json() { return {}; } };
  };

  const flush = async () => {
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r));
  };

  const h = createDomHarness({ initialHash: "#overview", fetchImpl });
  await flush();

  // 7a. Slow direct 200 (TKT-0099) followed by fast cached (TKT-0001)
  delayTarget = "TKT-0099";
  const pDirectSlow = h.hq.navigateToTicketKey("TKT-0099");
  await new Promise((r) => setImmediate(r));
  await h.hq.navigateToTicketKey("TKT-0001");
  await flush();
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0001");
  assert.ok(deferred["TKT-0099"], "TKT-0099 direct fetch should be pending");
  deferred["TKT-0099"]();
  await pDirectSlow;
  await flush();
  assert.strictEqual(
    h.byId["boss-ticket-key"].textContent,
    "TKT-0001",
    "Stale direct-fetched TKT-0099 must not overwrite TKT-0001"
  );
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0001");

  // 7b. Slow direct 404 (TKT-9999) followed by fast cached (TKT-0002)
  delayTarget = "TKT-9999";
  const p404Slow = h.hq.navigateToTicketKey("TKT-9999");
  await new Promise((r) => setImmediate(r));
  await h.hq.navigateToTicketKey("TKT-0002");
  await flush();
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.ok(deferred["TKT-9999"], "TKT-9999 404 fetch should be pending");
  deferred["TKT-9999"]();
  await p404Slow;
  await flush();
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(
    h.byId["boss-tickets-notice"].classList.contains("hidden"),
    true,
    `Stale 404 must not flash notice over TKT-0002: ${h.byId["boss-tickets-notice"].textContent}`
  );

  // 7c. Slow cached 200 (TKT-0001, id 1) followed by fast direct 404 (TKT-9999)
  delayTarget = "1";
  const pCachedSlow = h.hq.navigateToTicketKey("TKT-0001");
  await new Promise((r) => setImmediate(r));
  await h.hq.navigateToTicketKey("TKT-9999");
  await flush();
  assert.strictEqual(h.byId["boss-tickets-notice"].classList.contains("hidden"), false);
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));
  assert.ok(deferred["1"], "Slow cached TKT-0001 fetch should be pending");
  deferred["1"]();
  await pCachedSlow;
  await flush();
  assert.strictEqual(
    h.byId["boss-tickets-notice"].classList.contains("hidden"),
    false,
    "Stale TKT-0001 response must not wipe active TKT-9999 not-found notice"
  );
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_cycle2_preload_deeplink_cancellation_and_top_level_tab_hash_cleanup(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 8 (Cycle 2, AC-2): Pre-load tab switch cancels deep-link & tab cleanup."""
    script = r"""
(async () => {
  const tickets = [
    {
      id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      type: "feature",
      status: "open",
      title: "One",
    },
    {
      id: 15,
      ticket_key: "TKT-0015",
      project: "nostromo-hq",
      type: "feature",
      status: "done",
      title: "Fifteen",
    },
  ];

  function makeDeferredDashboardFetch() {
    let releaseDashboard = null;
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.startsWith("/api/dashboard")) {
        await new Promise((resolve) => {
          releaseDashboard = resolve;
        });
        return {
          ok: true,
          status: 200,
          async json() {
            return {
              generated_at: "2026-12-12T15:30:00+01:00",
              git_commit: "19c9a57",
              metrics: { status: "ok" },
              workspaces: { status: "ok", projects: [] },
              telemetry: { status: "ok", total_runs: 0, filtered_runs: 0, runs: [] },
              workloads: { status: "ok", processes: [], containers: [] },
              agents: { status: "ok", agents: [] },
              tickets: {
                status: "ok",
                total: tickets.length,
                by_status: { open: 1, done: 1 },
                tickets,
              },
              crew: { status: "ok", runs: [] },
            };
          },
        };
      }
      const m = /^\/api\/tickets\/([^/?#]+)$/.exec(u);
      if (m) {
        const key = decodeURIComponent(m[1]);
        const found = tickets.find((t) => String(t.id) === key || t.ticket_key === key);
        if (found) {
          return {
            ok: true,
            status: 200,
            async json() {
              return { ...found, description: `Desc ${found.ticket_key}`, context: [] };
            },
          };
        }
      }
      return { ok: false, status: 404, async json() { return {}; } };
    };
    return { fetchImpl, release: () => releaseDashboard && releaseDashboard() };
  }

  const flush = async () => {
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r));
  };

  // 8a. Start on #boss/TKT-0015, switch to #qa before /api/dashboard resolves -> no hijack!
  const d1 = makeDeferredDashboardFetch();
  const h1 = createDomHarness({ initialHash: "#boss/TKT-0015", fetchImpl: d1.fetchImpl });
  assert.strictEqual(h1.hq.state.pendingDeepLinkTicketKey, "TKT-0015");
  h1.byId["tab-qa"].click();
  assert.strictEqual(h1.hq.state.activeTab, "qa");
  assert.strictEqual(h1.getCurrentHash(), "#qa");
  assert.strictEqual(h1.hq.state.pendingDeepLinkTicketKey, null);
  d1.release();
  await flush();
  assert.strictEqual(
    h1.hq.state.activeTab,
    "qa",
    "Late /api/dashboard response must not hijack user back from QA to Boss"
  );
  assert.strictEqual(h1.getCurrentHash(), "#qa");

  // 8b. Start on #overview, hashchange to #boss/tkt-0015/ BEFORE /api/dashboard resolves
  const d2 = makeDeferredDashboardFetch();
  const h2 = createDomHarness({ initialHash: "#overview", fetchImpl: d2.fetchImpl });
  h2.triggerHashChange("#boss/tkt-0015/");
  assert.strictEqual(h2.hq.state.activeTab, "boss");
  assert.strictEqual(h2.getCurrentHash(), "#boss/TKT-0015");
  assert.strictEqual(h2.hq.state.pendingDeepLinkTicketKey, "TKT-0015");
  d2.release();
  await flush();
  assert.strictEqual(h2.byId["boss-ticket-key"].textContent, "TKT-0015");
  assert.strictEqual(h2.getCurrentHash(), "#boss/TKT-0015");

  // 8c. Clicking top-level Boss tab resets #boss/TKT-0015 cleanly to #boss
  h2.byId["tab-boss"].click();
  assert.strictEqual(h2.hq.state.activeTab, "boss");
  assert.strictEqual(h2.getCurrentHash(), "#boss");

  // Clicking QA tab after deep-link sets clean #qa without leaking /TKT-0015
  await h2.hq.navigateToTicketKey("TKT-0015");
  await flush();
  assert.strictEqual(h2.getCurrentHash(), "#boss/TKT-0015");
  h2.byId["tab-qa"].click();
  assert.strictEqual(h2.getCurrentHash(), "#qa");

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True


def test_qa_cycle2_backtick_unicode_and_boundary_tokenizer_paradoxes(tmp_path: Path) -> None:
    """GÖDEL Probe 9 (Cycle 2, AC-1.1, AC-3.2): Double/dangling backticks, unicode & traps."""
    script = r"""
(async () => {
  const h = createDomHarness();
  const isJump = (n) => n.tagName === "BUTTON" && n.classList.contains("note-token-link");

  // 9a. Latest Activity (renderRunNoteTokens): double backticks, padded backticks,
  // unicode adjacency, and lowercase/path traps
  const trickyLatest =
    "Check `` TKT-0018 ``, `  .agent-board/QA_REPORT.md  `, " +
    "—TKT-0022—, ✅SPEC.md, →UI_GRADE.md; ignore spec.md, tkt-0018, " +
    "foo.SPEC.md, SPEC.md/extra, docs/SPEC.md, TKT-0018/TKT-0019, and TKT-0018-beta.";

  h.hq.renderAgents({
    status: "ok",
    agents: [
      {
        role: "dev",
        label: "Dev",
        artifact_filename: "DEV_HANDOFF.md",
        total_runs: 1,
        ok_count: 1,
        pass_count: 0,
        fail_count: 0,
        success_rate_percent: 100,
        is_running: false,
        latest_status: "ok",
        artifacts: [],
        active_processes: [],
        active_containers: [],
        latest_run: {
          ts: "2026-12-12T15:30:00+01:00",
          project: "nostromo-hq",
          role: "dev",
          status: "ok",
          notes: trickyLatest,
        },
        runs: [],
      },
    ],
  });

  const devPanel = h.byId["panel-tab-dev"];
  const latestBox = h.findAll(devPanel, (n) => n.classList.contains("agent-latest-box"))[0];
  const latestBtns = h.findAll(latestBox, isJump).map((b) => [
    b.textContent,
    b.getAttribute("data-ticket-key"),
    b.getAttribute("data-artifact"),
    b.getAttribute("data-project"),
  ]);
  assert.deepStrictEqual(latestBtns, [
    ["TKT-0018", "TKT-0018", null, null],
    [".agent-board/QA_REPORT.md", null, "QA_REPORT.md", "nostromo-hq"],
    ["TKT-0022", "TKT-0022", null, null],
    ["SPEC.md", null, "SPEC.md", "nostromo-hq"],
    ["UI_GRADE.md", null, "UI_GRADE.md", "nostromo-hq"],
  ]);

  // 9b. Activity Row (buildActivityNoteRow) + Expanded note (renderStructuredInlineTokens)
  const wrap = h.hq.createClampableNote({
    text: trickyLatest,
    key: "qa-cycle2-paradox-note",
    activityRow: true,
    project: "nostromo-hq",
  });
  const collapsedRow = h.findAll(wrap, (n) => n.classList.contains("note-activity-row"))[0];
  const collapsedBtns = h.findAll(collapsedRow, isJump).map((b) => b.textContent);
  assert.deepStrictEqual(
    collapsedBtns,
    ["TKT-0018", ".agent-board/QA_REPORT.md", "TKT-0022", "SPEC.md", "UI_GRADE.md"],
    `Collapsed activity row tokenizer mismatch: ${JSON.stringify(collapsedBtns)}`
  );

  const toggleBtn = h.findAll(wrap, (n) => n.classList.contains("btn-text-toggle"))[0];
  assert.ok(toggleBtn, "Long note should clamp with Show more toggle");
  toggleBtn.click();
  const structEl = h.findAll(wrap, (n) => n.classList.contains("note-structured"))[0];
  const expandedBtns = h.findAll(structEl, isJump).map((b) => b.textContent);
  assert.deepStrictEqual(
    expandedBtns,
    ["TKT-0018", ".agent-board/QA_REPORT.md", "TKT-0022", "SPEC.md", "UI_GRADE.md"],
    `Expanded structured note tokenizer mismatch: ${JSON.stringify(expandedBtns)}`
  );

  // 9c. Unmatched dangling single backtick never swallows subsequent bare or double-tick tokens
  const danglingNote =
    "Dangling ` tick before TKT-0018 and .agent-board/QA_REPORT.md plus `` TKT-0022 ``.";
  const danglingLatest = h.hq.createClampableNote({
    text: danglingNote,
    key: "qa-cycle2-dangling-latest",
    activityRow: false,
    project: "nostromo-hq",
  });
  assert.deepStrictEqual(
    h.findAll(danglingLatest, isJump).map((b) => b.textContent),
    ["TKT-0018", ".agent-board/QA_REPORT.md", "TKT-0022"]
  );
  const danglingRow = h.hq.createClampableNote({
    text: danglingNote,
    key: "qa-cycle2-dangling-row",
    activityRow: true,
    project: "nostromo-hq",
  });
  assert.deepStrictEqual(
    h.findAll(danglingRow, isJump).map((b) => b.textContent),
    ["TKT-0018", ".agent-board/QA_REPORT.md", "TKT-0022"]
  );

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, _APP_JS_PATH, script)
    assert res["ok"] is True
