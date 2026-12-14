"""Frontend Node DOM tests for clickable ticket and board artifact jump links."""

from __future__ import annotations

from pathlib import Path

from tests._clickable_jump_links_harness import _run_node_harness
from tests._static_bundle import materialized_app_js_path


def test_node_dom_all_four_surfaces_ticket_and_artifact_tokens_and_exclusions(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4, AC-5: All 4 surfaces render jump buttons with exclusions & clamping."""
    js_path = materialized_app_js_path()
    script = r"""
(async () => {
  const h = createDomHarness();
  const isJumpBtn = (n) => n.tagName === "BUTTON" && n.classList.contains("note-token-link");

  // 1. Overview Agent Telemetry (concise + clamped expanded + multiline markdown)
  h.hq.renderTelemetry({
    status: "ok",
    total_runs: 3,
    filtered_runs: 3,
    available_projects: ["nostromo-hq"],
    available_roles: ["dev", "qa"],
    available_crews: ["Crew 2"],
    available_statuses: ["ok", "pass"],
    runs: [
      {
        ts: "2026-12-12T15:00:00+01:00",
        project: "nostromo-hq",
        role: "dev",
        crew: "Crew 2",
        status: "ok",
        notes:
          "TKT-0029 C1 (ab12cd3): follows TKT-0018; updated .agent-board/DEV_HANDOFF.md " +
          "and `QA_REPORT.md` (not docs/SPEC.md or QA_REPORT.md.bak); 456/456 pytest pass.",
      },
      {
        ts: "2026-12-12T14:55:00+01:00",
        project: "nostromo-hq",
        role: "qa",
        crew: "Crew 2",
        status: "pass",
        notes:
          "QA Cycle 1 for TKT-0029: verified SPEC.md, .agent-board/DESIGN.md, and " +
          "`TKT-0015`; ignored docs/SPEC.md, src/SPEC.md, MY_SPEC.md, and QA_REPORT.md.bak; " +
          "confirmed clamp safety and full suite 460/460 pytest pass.",
      },
      {
        ts: "2026-12-12T14:50:00+01:00",
        project: "nostromo-hq",
        role: "boss",
        crew: "Crew 1",
        status: "ok",
        notes:
          "- Checked `TKT-0029` and `.agent-board/UI_GRADE.md`\n" +
          "- Link [TKT-0099 SPEC.md](https://example.com) must stay plain\n" +
          "```txt\nTKT-0088 SPEC.md\n```",
      },
    ],
  });

  const ovRows = h.byId["telemetry-table-body"].children;
  assert.strictEqual(ovRows.length, 3);

  // Row 0: lead TKT-0029 button + inline TKT-0018 button + artifact buttons; zero false positives
  const row0Btns = h.findAll(ovRows[0], isJumpBtn);
  const row0Meta = row0Btns.map((b) => ({
    text: b.textContent,
    cls: b.className,
    type: b.type,
    ticketKey: b.getAttribute("data-ticket-key"),
    artifact: b.getAttribute("data-artifact"),
    project: b.getAttribute("data-project"),
    tooltip: b.getAttribute("data-tooltip"),
    aria: b.getAttribute("aria-label"),
    hasTitle: b.hasAttribute("title"),
  }));
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === "TKT-0029" &&
        m.cls.includes("note-lead-ticket") &&
        m.ticketKey === "TKT-0029"
    )
  );
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === "TKT-0018" &&
        m.ticketKey === "TKT-0018" &&
        m.tooltip === "Open TKT-0018 in Boss tab"
    )
  );
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === ".agent-board/DEV_HANDOFF.md" &&
        m.artifact === "DEV_HANDOFF.md" &&
        m.project === "nostromo-hq" &&
        m.tooltip === "Open DEV_HANDOFF.md for nostromo-hq in Dev tab"
    )
  );
  assert.ok(
    row0Meta.some(
      (m) =>
        m.text === "QA_REPORT.md" &&
        m.artifact === "QA_REPORT.md" &&
        m.tooltip === "Open QA_REPORT.md for nostromo-hq in QA tab"
    )
  );
  assert.ok(row0Meta.every((m) => m.type === "button" && !m.hasTitle && m.tooltip === m.aria));
  assert.ok(!row0Meta.some((m) => m.text.includes("docs/SPEC") || m.text.includes(".bak")));

  // Row 1: Expand Show more -> verify expanded structured tokens + exclusions
  const row1Toggle = h.findAll(ovRows[1], (n) => n.classList.contains("btn-text-toggle"))[0];
  assert.ok(row1Toggle, "Row 1 should be clamped with Show more");
  row1Toggle.click();
  const row1Struct = h.findAll(ovRows[1], (n) => n.classList.contains("note-structured"))[0];
  const row1ExpandedBtns = h.findAll(row1Struct, isJumpBtn);
  const row1ExpTexts = row1ExpandedBtns.map((b) => b.textContent);
  assert.ok(row1ExpTexts.includes("TKT-0029"));
  assert.ok(row1ExpTexts.includes("TKT-0015"));
  assert.ok(row1ExpTexts.includes("SPEC.md"));
  assert.ok(row1ExpTexts.includes(".agent-board/DESIGN.md"));
  assert.strictEqual(
    row1ExpandedBtns.filter((b) => b.textContent === "SPEC.md").length,
    1,
    "docs/SPEC.md, src/SPEC.md, MY_SPEC.md must not become SPEC.md buttons"
  );
  assert.ok(!row1ExpTexts.some((t) => t.includes("QA_REPORT")));

  // Row 2: Expanded multiline markdown -> links and <pre> fences never get nested <button>
  const row2Toggle = h.findAll(ovRows[2], (n) => n.classList.contains("btn-text-toggle"))[0];
  if (row2Toggle) row2Toggle.click();
  const row2Struct = h.findAll(ovRows[2], (n) => n.classList.contains("note-structured"))[0];
  const row2AnchorBtns = h.findAll(row2Struct, (n) => n.tagName === "A")
    .flatMap((a) => h.findAll(a, (n) => n.tagName === "BUTTON"));
  const row2PreBtns = h.findAll(row2Struct, (n) => n.tagName === "PRE")
    .flatMap((p) => h.findAll(p, (n) => n.tagName === "BUTTON"));
  assert.strictEqual(row2AnchorBtns.length, 0, "Zero buttons inside <a>");
  assert.strictEqual(row2PreBtns.length, 0, "Zero buttons inside <pre>");
  const row2LinkBtns = h.findAll(row2Struct, isJumpBtn).map((b) => b.textContent);
  assert.ok(row2LinkBtns.includes("TKT-0029"));
  assert.ok(row2LinkBtns.includes(".agent-board/UI_GRADE.md"));
  assert.ok(!row2LinkBtns.includes("TKT-0088"));
  assert.ok(!row2LinkBtns.includes("TKT-0099"));

  // 2. Agent tab: Latest Activity & Run History
  const qaNote =
    "TKT-0029 PASS: wrote .agent-board/QA_REPORT.md & checked SPEC.md (not docs/SPEC.md).";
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
          ts: "2026-12-12T15:01:00+01:00",
          project: "nostromo-hq",
          role: "qa",
          status: "pass",
          notes: qaNote,
        },
        runs: [
          {
            ts: "2026-12-12T15:01:00+01:00",
            project: "nostromo-hq",
            role: "qa",
            status: "pass",
            notes: qaNote,
          },
        ],
      },
    ],
  });

  const qaPanel = h.byId["panel-tab-qa"];
  const latestBox = h.findAll(qaPanel, (n) => n.classList.contains("agent-latest-box"))[0];
  const latestBtns = h.findAll(latestBox, isJumpBtn).map((b) => [
    b.textContent,
    b.getAttribute("data-tooltip"),
  ]);
  assert.deepStrictEqual(latestBtns, [
    ["TKT-0029", "Open TKT-0029 in Boss tab"],
    [".agent-board/QA_REPORT.md", "Open QA_REPORT.md for nostromo-hq in QA tab"],
    ["SPEC.md", "Open SPEC.md for nostromo-hq in Boss tab"],
  ]);

  const historyPanel = h.findAll(qaPanel, (n) => n.classList.contains("agent-activity-panel"))[0];
  const historyBtns = h.findAll(historyPanel, isJumpBtn).map((b) => b.textContent);
  assert.deepStrictEqual(historyBtns, ["TKT-0029", ".agent-board/QA_REPORT.md", "SPEC.md"]);

  // 3. Boss Dialogue & Full Timeline (bare + standalone backticked + exclusions)
  h.hq.state.bossDialogueMode = "all";
  h.hq.renderBossTicketDetail({
    id: 29,
    ticket_key: "TKT-0029",
    project: "nostromo-hq",
    type: "feature",
    status: "in_progress",
    title: "Clickable chips",
    description: "Initial desc",
    context: [
      {
        id: 1,
        role: "boss",
        kind: "comment",
        created_at: "2026-12-12T15:02:00+01:00",
        content: [
          "Review TKT-0018 and `TKT-0015`, plus .agent-board/SPEC.md, `DEV_HANDOFF.md`, " +
            "and UI_GRADE.md.",
          "Keep `TKT-0018 SPEC.md` as static code, ignore docs/SPEC.md and QA_REPORT.md.bak " +
            "and [SPEC.md](file:///repo/.agent-board/SPEC.md) and " +
            "[TKT-0077 QA_REPORT.md](https://example.com).",
          "",
          "```md",
          "TKT-0066 .agent-board/DESIGN.md",
          "```",
        ].join("\n"),
      },
    ],
  });

  const thread = h.byId["boss-dialogue-thread"];
  const dlgBtns = h.findAll(thread, isJumpBtn);
  assert.deepStrictEqual(
    dlgBtns.map((b) => [
      b.textContent,
      b.getAttribute("data-ticket-key"),
      b.getAttribute("data-artifact"),
      b.getAttribute("data-project"),
    ]),
    [
      ["TKT-0018", "TKT-0018", null, null],
      ["TKT-0015", "TKT-0015", null, null],
      [".agent-board/SPEC.md", null, "SPEC.md", "nostromo-hq"],
      ["DEV_HANDOFF.md", null, "DEV_HANDOFF.md", "nostromo-hq"],
      ["UI_GRADE.md", null, "UI_GRADE.md", "nostromo-hq"],
    ]
  );
  // Zero nested buttons inside <a> or <pre>
  const dlgAnchorBtns = h.findAll(thread, (n) => n.tagName === "A")
    .flatMap((a) => h.findAll(a, (n) => n.tagName === "BUTTON"));
  const dlgPreBtns = h.findAll(thread, (n) => n.tagName === "PRE")
    .flatMap((p) => h.findAll(p, (n) => n.tagName === "BUTTON"));
  assert.strictEqual(dlgAnchorBtns.length, 0);
  assert.strictEqual(dlgPreBtns.length, 0);

  // Clicking a token button stops propagation so parent click listeners do not fire
  let parentClicked = 0;
  ovRows[0].addEventListener("click", () => { parentClicked += 1; });
  row0Btns[0].click();
  assert.strictEqual(parentClicked, 0, "Clicking token button must stopPropagation()");

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);
  console.log(JSON.stringify({ ok: true, row0Count: row0Btns.length, dlgCount: dlgBtns.length }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, js_path, script)
    assert res["ok"] is True


def test_node_dom_ticket_chip_jump_deep_link_routing_and_edge_cases(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-5 (GÖDEL a,b,c,f,g): Ticket jump, filter reset, list expand, races, mobile."""
    js_path = materialized_app_js_path()
    script = r"""
(async () => {
  // Build 10 tickets so ticket #10 (TKT-0015) is beyond DEFAULT_BOSS_TICKETS_LIMIT (8)
  const tickets = [];
  for (let i = 1; i <= 10; i += 1) {
    const num = i === 10 ? 15 : i;
    const key = `TKT-${String(num).padStart(4, "0")}`;
    tickets.push({
      id: num,
      ticket_key: key,
      project: "nostromo-hq",
      type: "feature",
      status: i === 10 ? "done" : "open",
      title: `Ticket ${key} title`,
      branch: `feat/${key}`,
    });
  }

  let slowResolve15 = null;
  let delayTicket15 = false;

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
            telemetry: {
              status: "ok",
              total_runs: 1,
              filtered_runs: 1,
              available_projects: ["nostromo-hq"],
              available_roles: ["dev"],
              available_crews: ["Crew 2"],
              available_statuses: ["ok"],
              runs: [
                {
                  ts: "2026-12-12T15:00:00+01:00",
                  project: "nostromo-hq",
                  role: "dev",
                  status: "ok",
                  notes: "TKT-0015 shipped; also see TKT-0002 and TKT-9999 and TKT-0099.",
                },
              ],
            },
            workloads: { status: "ok", processes: [], containers: [] },
            agents: { status: "ok", agents: [] },
            tickets: {
              status: "ok",
              total: tickets.length,
              by_status: { open: 9, done: 1 },
              tickets,
            },
            crew: { status: "ok", runs: [] },
          };
        },
      };
    }
    const detailMatch = /^\/api\/tickets\/([^/?#]+)$/.exec(u);
    if (detailMatch) {
      const idOrKey = decodeURIComponent(detailMatch[1]);
      if (idOrKey === "15" && delayTicket15) {
        await new Promise((resolve) => { slowResolve15 = resolve; });
      }
      if (idOrKey === "TKT-9999") {
        return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
      }
      if (idOrKey === "TKT-0099") {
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
              title: "Direct fetched TKT-0099",
              description: "Fetched directly",
              context: [],
            };
          },
        };
      }
      const found = tickets.find((t) => String(t.id) === idOrKey || t.ticket_key === idOrKey);
      if (found) {
        return {
          ok: true,
          status: 200,
          async json() {
            return { ...found, description: `Desc for ${found.ticket_key}`, context: [] };
          },
        };
      }
      return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
    }
    return { ok: false, status: 404, async json() { return {}; } };
  };

  // 1. Initial load deep-link #boss/tkt-0015/ (lowercase + trailing slash)
  const h = createDomHarness({ initialHash: "#boss/tkt-0015/", fetchImpl });
  const findTicketBtn = (root, key) =>
    h.findAll(root, (n) => n.tagName === "BUTTON" && n.getAttribute("data-ticket-key") === key)[0];
  assert.strictEqual(h.hq.state.activeTab, "boss", "Deep-link activates #boss immediately");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015", "Hash normalized to uppercase");
  assert.strictEqual(
    h.hq.state.pendingDeepLinkTicketKey,
    "TKT-0015",
    "Pending deep-link queued pre-load"
  );

  // Wait for initial refreshDashboard + pending deep-link ticket fetch
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(h.hq.state.pendingDeepLinkTicketKey, null);
  assert.strictEqual(h.hq.state.selectedBossTicketId, 15);
  assert.strictEqual(
    h.hq.state.bossTicketsExpanded,
    true,
    "List auto-expanded for ticket #10 (> 8)"
  );
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0015");
  assert.strictEqual(h.byId["boss-ticket-title"].textContent, "Ticket TKT-0015 title");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015");

  // 2. Top-level tab switch clears /TKT-XXXX from hash
  h.byId["tab-overview"].click();
  assert.strictEqual(h.hq.state.activeTab, "overview");
  assert.strictEqual(h.getCurrentHash(), "#overview");

  // 3. Reset mismatched Boss filter, expand list, verify tooltip lifecycle & re-click
  h.hq.state.bossTicketStatusFilter = "open";
  h.hq.state.bossTicketsExpanded = false;
  const ovRow0 = h.byId["telemetry-table-body"].children[0];
  const tkt15Btn = findTicketBtn(ovRow0, "TKT-0015");
  assert.ok(tkt15Btn, "TKT-0015 button must exist in Overview telemetry");
  tkt15Btn.dispatchEvent({ type: "mouseover", bubbles: true });
  h.flushTimers();
  assert.strictEqual(
    h.byId["nostromo-tooltip"].classList.contains("hidden"),
    false,
    "Tooltip opens on hover"
  );
  assert.strictEqual(h.byId["nostromo-tooltip"].textContent, "Open TKT-0015 in Boss tab");
  const scrollsBeforeReclick = h.scrollIntoViewCalls.length;
  tkt15Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015");
  assert.strictEqual(h.hq.state.bossTicketStatusFilter, "", "Mismatched filter reset to All");
  assert.strictEqual(h.hq.state.bossTicketsExpanded, true, "Ticket list auto-expanded");
  assert.strictEqual(
    h.byId["nostromo-tooltip"].classList.contains("hidden"),
    true,
    "Tooltip hidden on click"
  );
  assert.strictEqual(
    h.byId["boss-dialogue-detail"].classList.contains("hidden"),
    false,
    "Re-clicking already-selected ticket must not blank detail"
  );
  assert.ok(
    h.scrollIntoViewCalls.length > scrollsBeforeReclick,
    "Re-clicking still scrolls detail into view"
  );
  assert.strictEqual(
    h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1].opts.behavior,
    "smooth"
  );

  // 4. Reduced motion uses behavior: "auto"
  h.setReducedMotion(true);
  const tkt02Btn = findTicketBtn(ovRow0, "TKT-0002");
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0002");
  assert.strictEqual(h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1].opts.behavior, "auto");
  h.setReducedMotion(false);

  // 5. GÖDEL (b): Stale async race when rapidly clicking TKT-0015 (slow) then TKT-0002 (fast)
  delayTicket15 = true;
  tkt15Btn.click();
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.ok(slowResolve15, "Slow fetch for TKT-0015 should be in flight");
  slowResolve15();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(
    h.byId["boss-ticket-key"].textContent,
    "TKT-0002",
    "Stale TKT-0015 response must not overwrite TKT-0002"
  );
  delayTicket15 = false;

  // 6. GÖDEL (a): Missing ticket TKT-9999 (404) -> calm notice, preserves selection
  const tkt9999Btn = findTicketBtn(ovRow0, "TKT-9999");
  tkt9999Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(
    h.hq.state.selectedBossTicketId,
    2,
    "404 must not corrupt existing selected ticket"
  );
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));
  assert.strictEqual(h.byId["boss-tickets-notice"].classList.contains("hidden"), false);

  // Direct fetch succeeds for TKT-0099 not in cached list and clears stale TKT-9999 notice
  const tkt0099Btn = findTicketBtn(ovRow0, "TKT-0099");
  tkt0099Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0099");
  assert.strictEqual(
    h.byId["boss-tickets-notice"].classList.contains("hidden"),
    true,
    "Stale TKT-9999 not-found notice must clear after selecting valid TKT-0099"
  );
  assert.strictEqual(h.byId["boss-tickets-notice"].textContent, "");

  // When underlying tickets list has an offline error, clearing a transient 404 restores it
  const prevLatestTickets = h.hq.state.latestTickets;
  h.hq.state.latestTickets = {
    ...prevLatestTickets,
    status: "unavailable",
    error: "Tickets service offline",
  };
  tkt9999Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.ok(h.byId["boss-tickets-notice"].textContent.includes("TKT-9999"));
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.byId["boss-tickets-notice"].classList.contains("hidden"), false);
  assert.strictEqual(h.byId["boss-tickets-notice"].textContent, "Tickets service offline");
  h.hq.state.latestTickets = prevLatestTickets;
  h.hq.renderBossTicketsOverview(prevLatestTickets);
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // 7. hashchange routing: #qa, #boss/tkt-0015, and XSS malformed hash #boss/TKT-<img onerror=...>
  h.triggerHashChange("#qa");
  assert.strictEqual(h.hq.state.activeTab, "qa");
  h.triggerHashChange("#boss/tkt-0015");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0015");
  assert.strictEqual(h.getCurrentHash(), "#boss/TKT-0015");

  h.triggerHashChange("#boss/TKT-<img onerror=alert(1)>");
  assert.strictEqual(
    h.hq.state.activeTab,
    "overview",
    "Malformed XSS hash safely falls back to #overview"
  );

  // 8. GÖDEL (g): Mobile < 768px drill-down + Back-to-tickets return flow
  h.setViewportWidth(390);
  h.byId["tab-overview"].click();
  tkt02Btn.click();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "detail");
  assert.strictEqual(h.byId["boss-mobile-detail-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(
    h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1].id,
    "boss-mobile-detail-bar"
  );

  h.byId["boss-mobile-back-btn"].click();
  assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "list");

  const hygiene = h.getHygieneStats();
  assert.strictEqual(hygiene.innerHtmlWrites, 0);
  assert.strictEqual(hygiene.nativeTitleWrites, 0);
  console.log(JSON.stringify({ ok: true, scrolls: h.scrollIntoViewCalls.length }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, js_path, script)
    assert res["ok"] is True


def test_node_dom_board_artifact_jump_navigation_and_fallbacks(tmp_path: Path) -> None:
    """AC-3, AC-5 (GÖDEL e): Clicking board artifacts, Report switch, project & fallback."""
    js_path = materialized_app_js_path()
    script = r"""
(async () => {
  const mkAgent = (role, label, filename, projects) => ({
    role,
    label,
    artifact_filename: filename,
    total_runs: 1,
    ok_count: 1,
    pass_count: 0,
    fail_count: 0,
    success_rate_percent: 100,
    is_running: false,
    latest_status: "ok",
    active_processes: [],
    active_containers: [],
    artifacts: projects.map((p) => ({
      project: p,
      relative_path: `.agent-board/${filename}`,
      content: `# ${filename} for ${p}`,
      line_count: 1,
      size_bytes: 24,
      truncated: false,
      updated_at: "2026-12-12T15:00:00+01:00",
    })),
    runs: [],
  });

  const h = createDomHarness();
  const findArtBtn = (root, name) =>
    h.findAll(root, (n) => n.tagName === "BUTTON" && n.getAttribute("data-artifact") === name)[0];

  h.hq.renderAgents({
    status: "ok",
    agents: [
      mkAgent("boss", "Boss", "SPEC.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("ui-designer", "UI-Designer", "DESIGN.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("dev", "Dev", "DEV_HANDOFF.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("qa", "QA", "QA_REPORT.md", ["alpha-repo", "nostromo-hq"]),
      mkAgent("ui-grader", "UI-Grader", "UI_GRADE.md", ["alpha-repo"]),
    ],
  });

  // Put all roles onto "history" view and select "alpha-repo" first
  for (const r of ["boss", "ui-designer", "dev", "qa", "ui-grader"]) {
    h.hq.state.agentActiveView[r] = "history";
    h.hq.state.selectedArtifactProject[r] = "alpha-repo";
  }
  h.hq.state.bossAgentCoreExpanded = false;
  h.byId["boss-agent-details"].open = false;

  h.hq.renderTelemetry({
    status: "ok",
    total_runs: 2,
    filtered_runs: 2,
    available_projects: ["nostromo-hq"],
    available_roles: ["dev"],
    available_crews: [],
    available_statuses: ["ok"],
    runs: [
      {
        ts: "2026-12-12T15:00:00+01:00",
        project: "nostromo-hq",
        role: "dev",
        status: "ok",
        notes:
          "Updated SPEC.md, .agent-board/DESIGN.md, DEV_HANDOFF.md, " +
          ".agent-board/QA_REPORT.md, and UI_GRADE.md.",
      },
      {
        ts: "2026-12-12T14:55:00+01:00",
        project: "",
        role: "dev",
        status: "ok",
        notes: "No-project mention of QA_REPORT.md.",
      },
    ],
  });

  const row0 = h.byId["telemetry-table-body"].children[0];
  const row1 = h.byId["telemetry-table-body"].children[1];

  // Verify empty-project tooltip format
  const noProjBtn = findArtBtn(row1, "QA_REPORT.md");
  assert.strictEqual(noProjBtn.getAttribute("data-tooltip"), "Open QA_REPORT.md in QA tab");
  assert.strictEqual(noProjBtn.getAttribute("data-project"), null);

  // 1. Click SPEC.md -> #boss, opens #boss-agent-details, switches to Report, selects nostromo-hq
  findArtBtn(row0, "SPEC.md").click();
  assert.strictEqual(h.hq.state.activeTab, "boss");
  assert.strictEqual(h.getCurrentHash(), "#boss");
  assert.strictEqual(h.hq.state.bossAgentCoreExpanded, true);
  assert.strictEqual(h.byId["boss-agent-details"].open, true);
  assert.strictEqual(h.hq.state.agentActiveView.boss, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.boss, "nostromo-hq");

  // 2. Click .agent-board/DESIGN.md -> #ui-designer, Report view, nostromo-hq
  findArtBtn(row0, "DESIGN.md").click();
  assert.strictEqual(h.hq.state.activeTab, "ui-designer");
  assert.strictEqual(h.getCurrentHash(), "#ui-designer");
  assert.strictEqual(h.hq.state.agentActiveView["ui-designer"], "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject["ui-designer"], "nostromo-hq");

  // 3. Click DEV_HANDOFF.md -> #dev
  findArtBtn(row0, "DEV_HANDOFF.md").click();
  assert.strictEqual(h.hq.state.activeTab, "dev");
  assert.strictEqual(h.getCurrentHash(), "#dev");
  assert.strictEqual(h.hq.state.agentActiveView.dev, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.dev, "nostromo-hq");

  // 4. Click .agent-board/QA_REPORT.md -> #qa + scrolls .agent-artifact-panel into view
  const qaScrollsBefore = h.scrollIntoViewCalls.length;
  findArtBtn(row0, "QA_REPORT.md").click();
  assert.strictEqual(h.hq.state.activeTab, "qa");
  assert.strictEqual(h.getCurrentHash(), "#qa");
  assert.strictEqual(h.hq.state.agentActiveView.qa, "report");
  assert.strictEqual(h.hq.state.selectedArtifactProject.qa, "nostromo-hq");
  assert.ok(h.scrollIntoViewCalls.length > qaScrollsBefore);
  const lastScroll = h.scrollIntoViewCalls[h.scrollIntoViewCalls.length - 1];
  assert.ok(lastScroll.className.includes("agent-artifact-panel"));

  // 5. GÖDEL (e): Missing project artifact falls back to first available project
  findArtBtn(row0, "UI_GRADE.md").click();
  assert.strictEqual(h.hq.state.activeTab, "ui-grader");
  assert.strictEqual(h.hq.state.agentActiveView["ui-grader"], "report");
  assert.strictEqual(
    h.hq.state.selectedArtifactProject["ui-grader"],
    "alpha-repo",
    "Missing project artifact gracefully falls back to first available project"
  );

  // 6. DESIGN.md fallback to #boss when #panel-tab-ui-designer is absent
  const hNoDesigner = createDomHarness({ removeUiDesignerPanel: true });
  const wrap = hNoDesigner.hq.createClampableNote({
    text: "Reviewed .agent-board/DESIGN.md",
    project: "nostromo-hq",
  });
  const fallbackDesignBtn = hNoDesigner.findAll(
    wrap,
    (n) => n.tagName === "BUTTON" && n.getAttribute("data-artifact") === "DESIGN.md"
  )[0];
  assert.strictEqual(
    fallbackDesignBtn.getAttribute("data-tooltip"),
    "Open DESIGN.md for nostromo-hq in Boss tab"
  );
  fallbackDesignBtn.click();
  assert.strictEqual(hNoDesigner.hq.state.activeTab, "boss");
  assert.strictEqual(hNoDesigner.byId["boss-agent-details"].open, true);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node_harness(tmp_path, js_path, script)
    assert res["ok"] is True
