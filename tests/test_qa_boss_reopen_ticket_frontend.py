"""Frontend Node DOM & race-condition QA tests for Boss reopen-ticket flow."""

from __future__ import annotations

from pathlib import Path

from tests._qa_boss_reopen_harness import _NODE_DOM_PRELUDE, _run_node_harness

# ---------------------------------------------------------------------------
# Frontend GÖDEL Probes (Passing Invariants)
# ---------------------------------------------------------------------------


def test_qa_node_dom_legacy_dom_missing_ts_start_crew_cancel_mobile_and_error_switch(
    tmp_path: Path,
) -> None:
    """Probes 2..6 (GÖDEL): Legacy DOM null-guards, missing-ts clear, Start Crew cancel, mobile."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  // Part A: Legacy DOM WITHOUT #boss-reopen-ticket-btn must never throw
  {
    const h = createHarness({ includeReopenBtn: false });
    const ticketsById = { 1: makeTicket(1, "TKT-0001", "blocked", "Blocked legacy") };
    const fetchMock = async (url) => {
      if (String(url).startsWith("/api/dashboard")) {
        return {
          ok: true,
          status: 200,
          async json() { return makeDashboard(buildOverview(ticketsById), []); },
        };
      }
      if (String(url) === "/api/tickets/1") {
        return { ok: true, status: 200, async json() { return ticketsById[1]; } };
      }
      return { ok: true, status: 200, async json() { return {}; } };
    };
    vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
    await h.flush();
    assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0001");
  }

  // Part B: Missing finished_at, mid-flight 502 isolation, Start Crew cancel, mobile detail stay
  {
    const h = createHarness({ includeReopenBtn: true, innerWidth: 390, innerHeight: 844 });
    const ticketsById = {
      1: makeTicket(1, "TKT-0001", "blocked", "Blocked missing ts"),
      2: makeTicket(2, "TKT-0002", "blocked", "Blocked fail switch"),
    };
    const crewRuns = [
      {
        ticket_id: 1,
        ticket_key: "TKT-0001",
        project: "nostromo-hq",
        status: "failed",
        pid: 5501,
        exit_code: 2,
        started_at: null,
        finished_at: null,
        log_file: "/tmp/tkt1-missing-ts.log",
        log_tail: "Aborted",
        current_stage: "DEV-C1",
        friction_summary: "Aborted with missing timestamps",
        failure_reason: "Aborted",
        stage_history: [
          { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" },
        ],
        active_roles: [],
      },
    ];
    let resolveSlowErrorPatch2 = null;

    const fetchMock = async (url, opts = {}) => {
      const p = String(url);
      const m = String(opts.method || "GET").toUpperCase();
      if (p.startsWith("/api/dashboard")) {
        return {
          ok: true,
          status: 200,
          async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
        };
      }
      if (p === "/api/tickets" && m === "GET") {
        return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
      }
      if (p === "/api/tickets/2/status" && m === "PATCH") {
        return new Promise((resolve) => {
          resolveSlowErrorPatch2 = () =>
            resolve({
              ok: false,
              status: 502,
              async json() { return { detail: "Upstream 502 for TKT-0002" }; },
            });
        });
      }
      if (p === "/api/tickets/1/status" && m === "PATCH") {
        const updated = { ...ticketsById[1], status: "open", updated_at: "2026-12-10T02:00:00Z" };
        ticketsById[1] = updated;
        return { ok: true, status: 200, async json() { return updated; } };
      }
      if (p === "/api/tickets/1/start-crew" && m === "POST") {
        return {
          ok: true,
          status: 202,
          async json() {
            return {
              ticket_id: 1,
              ticket_key: "TKT-0001",
              project: "nostromo-hq",
              status: "running",
              pid: 8801,
              started_at: "2026-12-10T04:10:00Z",
              log_file: "/tmp/new-1.log",
              log_tail: "Starting",
              stage_history: [],
              active_roles: ["boss"],
            };
          },
        };
      }
      const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
      if (tm && m === "GET") {
        return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
      }
      return { ok: true, status: 200, async json() { return {}; } };
    };

    vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
    await h.flush();

    // Filter to Blocked and drill into TKT-0002 on mobile (390x844)
    h.getStatusFilterButton("blocked").click();
    h.getTicketCardByKey("TKT-0002").click();
    await h.flush();
    assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "detail");

    // Start reopening TKT-0002, then switch to TKT-0001 BEFORE TKT-0002 fails with 502
    h.byId["boss-reopen-ticket-btn"].click();
    assert.strictEqual(h.byId["boss-reopen-ticket-btn"].textContent, "Reopening…");
    h.getTicketCardByKey("TKT-0001").click();
    await h.flush();
    resolveSlowErrorPatch2();
    await h.flush();

    // TKT-0001 must NOT receive TKT-0002's 502 error notice
    assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0001");
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("hidden"), true);
    assert.strictEqual(h.byId["boss-reopen-ticket-btn"].disabled, false);

    // Reopen TKT-0001 (missing started_at/finished_at on failed run)
    h.byId["boss-reopen-ticket-btn"].click();
    await h.flush();
    assert.strictEqual(h.byId["boss-ticket-status"].textContent, "Open");
    assert.strictEqual(
      h.byId["boss-crew-friction"].classList.contains("hidden"),
      true,
      "Missing-timestamp failure cleared"
    );
    assert.strictEqual(h.byId["boss-crew-status-badge"].textContent, "Ready");
    assert.strictEqual(
      h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"),
      "detail",
      "Mobile stays in detail view"
    );
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("alert-ok"), true);

    // Start Crew BEFORE 4.5s timer expires cancels reopen timer so launch notice is NOT wiped
    assert.strictEqual(h.countScheduledTimers(4000), 1);
    h.byId["boss-start-crew-btn"].click();
    await h.flush();
    assert.strictEqual(
      h.countScheduledTimers(4000),
      0,
      "Start Crew cancelled pending reopen notice timer"
    );
    assert.ok(h.byId["boss-crew-notice"].textContent.includes("Launched nostromo-crew"));
    h.runScheduledTimers(0);
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("hidden"), false);

    // Returning to TKT-0002 shows its isolated 502 error notice and enabled retry button
    h.getTicketCardByKey("TKT-0002").click();
    await h.flush();
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("alert-danger"), true);
    assert.ok(h.byId["boss-crew-notice"].textContent.includes("Upstream 502 for TKT-0002"));
    assert.strictEqual(h.byId["boss-reopen-ticket-btn"].disabled, false);
  }

  console.log("QA_PASSING_PROBES_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_passing_probes.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "QA_PASSING_PROBES_OK" in proc.stdout


# ---------------------------------------------------------------------------
# Frontend GÖDEL Regression Tests (Exposing Defects 1, 2, 3)
# ---------------------------------------------------------------------------


def test_qa_godel_defect1_stale_inflight_ticket_detail_must_not_revert_reopened_ticket(
    tmp_path: Path,
) -> None:
    """GÖDEL Defect 1: Pre-reopen GET /api/tickets/{id} must not revert Open -> Blocked."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked ticket racing with auto-refresh"),
  };
  const crewRuns = [
    {
      ticket_id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      status: "failed",
      pid: 4101,
      exit_code: 2,
      started_at: "2026-12-10T01:50:00Z",
      finished_at: "2026-12-10T02:00:00Z",
      log_file: "/tmp/tkt1.log",
      log_tail: "MERGE-CONFLICT",
      current_stage: "MERGE-CONFLICT",
      friction_summary: "Merge conflict on app.js",
      failure_reason: "Merge conflict on app.js",
      stage_history: [
        { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" },
      ],
      active_roles: [],
    },
  ];
  let holdNextDetailGet = false;
  let resolveStaleDetailGet = null;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const m = String(opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
      };
    }
    if (p === "/api/tickets" && m === "GET") {
      return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
    }
    if (p === "/api/tickets/1" && m === "GET") {
      const snapshot = { ...ticketsById[1] };
      if (holdNextDetailGet) {
        holdNextDetailGet = false;
        return new Promise((resolve) => {
          resolveStaleDetailGet = () =>
            resolve({ ok: true, status: 200, async json() { return snapshot; } });
        });
      }
      return { ok: true, status: 200, async json() { return snapshot; } };
    }
    if (p === "/api/tickets/1/status" && m === "PATCH") {
      const updated = {
        ...ticketsById[1],
        status: "open",
        updated_at: "2026-12-10T02:00:00Z",
        context: [
          {
            id: 10,
            ticket_id: 1,
            role: "system",
            kind: "status_change",
            content: "Status changed from blocked to open",
            artifact_path: null,
            created_at: "2026-12-10T02:00:00Z",
          },
        ],
      };
      ticketsById[1] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  // Background refresh starts GET /api/tickets/1 capturing pre-reopen Blocked state
  holdNextDetailGet = true;
  h.byId["refresh-btn"].click();
  await h.flush();
  assert.strictEqual(typeof resolveStaleDetailGet, "function");

  // User clicks Reopen Ticket while stale GET is in flight; PATCH succeeds
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(h.byId["boss-ticket-status"].textContent, "Open");
  assert.strictEqual(h.byId["boss-reopen-ticket-btn"].classList.contains("hidden"), true);
  assert.strictEqual(h.byId["boss-crew-friction"].classList.contains("hidden"), true);

  // Stale pre-reopen GET /api/tickets/1 resolves late with status: "blocked"
  resolveStaleDetailGet();
  await h.flush();

  // Invariant: UI must NOT revert to Blocked or re-show conflict banner / Reopen Ticket
  assert.strictEqual(
    h.byId["boss-ticket-status"].textContent,
    "Open",
    "Stale GET must not revert status back to Blocked"
  );
  assert.strictEqual(
    h.byId["boss-reopen-ticket-btn"].classList.contains("hidden"),
    true,
    "Stale GET must not re-show Reopen Ticket"
  );
  assert.strictEqual(
    h.byId["boss-crew-friction"].classList.contains("hidden"),
    true,
    "Stale GET must not re-show conflict banner"
  );
  console.log("DEFECT1_FIXED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_defect1.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DEFECT1_FIXED" in proc.stdout


def test_qa_godel_defect2_out_of_order_overview_refresh_must_not_revert_reopen_counts(
    tmp_path: Path,
) -> None:
    """GÖDEL Defect 2: Slow GET /api/tickets from Reopen A must not revert Reopen B counts."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked A"),
    2: makeTicket(2, "TKT-0002", "blocked", "Blocked B"),
  };
  let resolveSlowOverview1 = null;
  let overviewCalls = 0;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const m = String(opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), []); },
      };
    }
    if (p === "/api/tickets" && m === "GET") {
      overviewCalls += 1;
      const snapshot = buildOverview(ticketsById);
      if (overviewCalls === 1) {
        return new Promise((resolve) => {
          resolveSlowOverview1 = () =>
            resolve({ ok: true, status: 200, async json() { return snapshot; } });
        });
      }
      return { ok: true, status: 200, async json() { return snapshot; } };
    }
    const sm = /^\/api\/tickets\/(\d+)\/status$/.exec(p);
    if (sm && m === "PATCH") {
      const id = sm[1];
      const updated = { ...ticketsById[id], status: "open", updated_at: "2026-12-10T04:10:00Z" };
      ticketsById[id] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm && m === "GET") {
      return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    }
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  // Reopen TKT-0001 -> triggers slow GET /api/tickets #1 (snapshot still has TKT-0002 blocked)
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(typeof resolveSlowOverview1, "function");

  // Switch to TKT-0002 and reopen it -> fast GET /api/tickets #2 (Blocked 0, Open 2)
  h.getTicketCardByKey("TKT-0002").click();
  await h.flush();
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(h.getStatusFilterButton("blocked").textContent, "Blocked (0)");
  assert.strictEqual(h.getStatusFilterButton("open").textContent, "Open (2)");

  // Now stale GET /api/tickets #1 resolves out of order
  resolveSlowOverview1();
  await h.flush();

  assert.strictEqual(
    h.getStatusFilterButton("blocked").textContent,
    "Blocked (0)",
    "Out-of-order overview must not revert Blocked count"
  );
  assert.strictEqual(
    h.getStatusFilterButton("open").textContent,
    "Open (2)",
    "Out-of-order overview must not revert Open count"
  );
  console.log("DEFECT2_FIXED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_defect2.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DEFECT2_FIXED" in proc.stdout


def test_qa_godel_defect3_reopen_button_clears_stale_disabled_aria_label(
    tmp_path: Path,
) -> None:
    """GÖDEL Defect 3: Enabled Reopen Ticket must not retain stale active-run aria-label."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked running"),
    2: makeTicket(2, "TKT-0002", "blocked", "Blocked idle"),
  };
  const crewRuns = [
    {
      ticket_id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      status: "running",
      pid: 9101,
      started_at: "2026-12-10T04:00:00Z",
      active_roles: ["dev"],
      stage_history: [],
    },
  ];

  const fetchMock = async (url) => {
    const p = String(url);
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
      };
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm) return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  const btn = h.byId["boss-reopen-ticket-btn"];
  // TKT-0001 has active running crew -> disabled with explanatory aria-label
  assert.strictEqual(btn.disabled, true);
  assert.ok(
    (btn.getAttribute("aria-label") || "").includes("disabled while a crew run is active")
  );

  // Switch to idle Blocked ticket TKT-0002 -> enabled button must clear stale aria-label
  h.getTicketCardByKey("TKT-0002").click();
  await h.flush();
  assert.strictEqual(btn.disabled, false);
  assert.strictEqual(
    btn.hasAttribute("aria-label"),
    false,
    `Enabled Reopen Ticket button leaked stale aria-label: ${btn.getAttribute("aria-label")}`
  );
  console.log("DEFECT3_FIXED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_defect3.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DEFECT3_FIXED" in proc.stdout


def test_qa_godel_c2_refresh_dashboard_stale_overview_must_not_revert_reopen(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe A: Slow /api/dashboard started before reopen must not revert counts,
    while a subsequent /api/dashboard started after reopen still applies fresh server truth."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked conflict ticket"),
  };
  const crewRuns = [
    {
      ticket_id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      status: "failed",
      exit_code: 2,
      started_at: "2026-12-10T04:00:00Z",
      finished_at: "2026-12-10T04:10:00Z",
      failure_reason: "merge_conflict",
      friction_summary: "MERGE-CONFLICT in app.js",
      active_roles: [],
      stage_history: [{ role: "boss", status: "failed" }],
    },
  ];

  let dashboardCall = 0;
  let resolveStaleDashboard = null;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const method = (opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      dashboardCall += 1;
      if (dashboardCall === 1) {
        return {
          ok: true,
          status: 200,
          async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
        };
      }
      if (dashboardCall === 2) {
        // Stale snapshot captured BEFORE reopen, resolved AFTER reopen settles.
        const staleOverview = buildOverview(ticketsById);
        return new Promise((resolve) => {
          resolveStaleDashboard = () =>
            resolve({
              ok: true,
              status: 200,
              async json() { return makeDashboard(staleOverview, crewRuns); },
            });
        });
      }
      // Subsequent fresh dashboard poll AFTER reopen includes a newly created Ticket 2.
      const freshOverview = buildOverview({
        ...ticketsById,
        2: makeTicket(2, "TKT-0002", "open", "Fresh server ticket"),
      });
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(freshOverview, crewRuns); },
      };
    }
    if (p === "/api/tickets") {
      return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
    }
    const pm = /^\/api\/tickets\/(\d+)\/status$/.exec(p);
    if (pm && method === "PATCH") {
      const updated = {
        ...ticketsById[pm[1]],
        status: "open",
        updated_at: "2026-12-10T04:10:00Z",
      };
      ticketsById[pm[1]] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm) return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  assert.strictEqual(h.getStatusFilterButton("blocked").textContent, "Blocked (1)");
  assert.strictEqual(h.byId["boss-crew-friction"].classList.contains("hidden"), false);

  // Trigger a slow /api/dashboard refresh BEFORE clicking Reopen Ticket.
  h.byId["refresh-btn"].click();
  await h.flush();
  assert.ok(resolveStaleDashboard, "Second /api/dashboard call must be in flight");

  // Reopen TKT-0001 while stale /api/dashboard is pending.
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(h.getStatusFilterButton("blocked").textContent, "Blocked (0)");
  assert.strictEqual(h.getStatusFilterButton("open").textContent, "Open (1)");
  assert.strictEqual(h.byId["boss-ticket-status"].textContent, "Open");
  assert.strictEqual(h.byId["boss-crew-friction"].classList.contains("hidden"), true);
  assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("alert-ok"), true);

  // Now resolve the stale /api/dashboard response.
  resolveStaleDashboard();
  await h.flush();

  assert.strictEqual(
    h.getStatusFilterButton("blocked").textContent,
    "Blocked (0)",
    "Stale /api/dashboard must not revert Blocked count"
  );
  assert.strictEqual(
    h.getStatusFilterButton("open").textContent,
    "Open (1)",
    "Stale /api/dashboard must not revert Open count"
  );
  assert.strictEqual(
    h.byId["boss-ticket-status"].textContent,
    "Open",
    "Stale /api/dashboard must not revert ticket detail status"
  );
  assert.strictEqual(
    h.byId["boss-reopen-ticket-btn"].classList.contains("hidden"),
    true,
    "Reopen button must remain hidden after stale /api/dashboard"
  );
  assert.strictEqual(
    h.byId["boss-crew-friction"].classList.contains("hidden"),
    true,
    "Suppressed pre-reopen conflict banner must stay cleared after stale /api/dashboard"
  );
  assert.strictEqual(
    h.byId["boss-crew-notice"].classList.contains("alert-ok"),
    true,
    "Reopen confirmation banner must remain intact"
  );

  // A subsequent fresh /api/dashboard refresh MUST still apply normally (no lockout).
  h.byId["refresh-btn"].click();
  await h.flush();
  assert.strictEqual(h.getStatusFilterButton("open").textContent, "Open (2)");
  assert.strictEqual(h.getStatusFilterButton("").textContent, "All (2)");
  console.log("C2_PROBE_A_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_c2_probe_a.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "C2_PROBE_A_OK" in proc.stdout


def test_qa_godel_c2_focus_migration_non_stealing_and_busy_slot_fallback(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe B: Focus migration must not steal focus moved mid-flight,
    and falls back to #boss-crew-skip-ui when Start Crew is disabled (slots busy)."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked ticket A"),
    2: makeTicket(2, "TKT-0002", "done", "Done ticket B"),
  };
  let crewRuns = [];
  let resolvePatch = null;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const method = (opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), crewRuns, 2); },
      };
    }
    if (p === "/api/tickets") {
      return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
    }
    const pm = /^\/api\/tickets\/(\d+)\/status$/.exec(p);
    if (pm && method === "PATCH") {
      const id = pm[1];
      return new Promise((resolve) => {
        resolvePatch = () => {
          const updated = {
            ...ticketsById[id],
            status: "open",
            updated_at: "2026-12-10T05:00:00Z",
          };
          ticketsById[id] = updated;
          resolve({ ok: true, status: 200, async json() { return updated; } });
        };
      });
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm) return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  const reopenBtn = h.byId["boss-reopen-ticket-btn"];
  const startBtn = h.byId["boss-start-crew-btn"];
  const skipUi = h.byId["boss-crew-skip-ui"];
  const dialogueInput = h.byId["boss-dialogue-input"];

  // Part 1: User focuses & clicks Reopen Ticket, Chromium blurs to body, then user
  // intentionally focuses the dialogue composer mid-flight -> MUST NOT steal focus.
  reopenBtn.focus();
  reopenBtn.click();
  global.documentMock.activeElement = global.documentMock.body;
  dialogueInput.focus();
  assert.strictEqual(global.documentMock.activeElement, dialogueInput);
  resolvePatch();
  await h.flush();
  assert.strictEqual(
    global.documentMock.activeElement,
    dialogueInput,
    "Reopen settlement must not steal focus moved elsewhere mid-flight"
  );

  // Part 2: All 2/2 crew slots busy on OTHER tickets -> Start Crew disabled ("All Crews Busy").
  // Reopening Done TKT-0002 with Chromium blur-to-body must migrate focus to #boss-crew-skip-ui.
  crewRuns = [
    {
      ticket_id: 91,
      ticket_key: "TKT-0091",
      project: "nostromo-hq",
      status: "running",
      pid: 7001,
      started_at: "2026-12-10T04:50:00Z",
      active_roles: ["dev"],
      stage_history: [],
    },
    {
      ticket_id: 92,
      ticket_key: "TKT-0092",
      project: "nostromo-hq",
      status: "running",
      pid: 7002,
      started_at: "2026-12-10T04:51:00Z",
      active_roles: ["qa"],
      stage_history: [],
    },
  ];
  h.byId["refresh-btn"].click();
  await h.flush();
  h.getTicketCardByKey("TKT-0002").click();
  await h.flush();

  assert.strictEqual(
    reopenBtn.disabled,
    false,
    "Reopen stays enabled when slots busy on other tickets"
  );
  reopenBtn.focus();
  reopenBtn.click();
  global.documentMock.activeElement = global.documentMock.body;
  resolvePatch();
  await h.flush();

  assert.strictEqual(startBtn.disabled, true, "Start Crew remains disabled while all slots busy");
  assert.strictEqual(
    global.documentMock.activeElement,
    skipUi,
    "When Start Crew is disabled, focus must fall back to #boss-crew-skip-ui instead of body"
  );
  console.log("C2_PROBE_B_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_c2_probe_b.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "C2_PROBE_B_OK" in proc.stdout
