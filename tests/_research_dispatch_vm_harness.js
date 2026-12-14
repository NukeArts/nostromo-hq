const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[2], "utf8");

const { createBossMockDom } = require("./_boss_mock_dom.js");
const { MockElement } = createBossMockDom();
MockElement.prototype.focus = function () {
  this.focusedCount += 1;
  if (typeof documentMock !== "undefined") documentMock.activeElement = this;
};
const byId = Object.create(null);
function register(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  byId[id] = node;
  return node;
}

[
  ["overall-health-badge", "span"],
  ["last-updated", "time"],
  ["live-refresh-pill", "div"],
  ["live-refresh-toggle", "button"],
  ["live-refresh-label", "span"],
  ["refresh-interval", "select"],
  ["refresh-btn", "button"],
  ["global-error-banner", "div", "alert-banner alert-danger hidden"],
  ["panel-tab-overview", "div"],
  ["panel-tab-boss", "section"],
  ["panel-tab-ui-designer", "section"],
  ["panel-tab-dev", "section"],
  ["panel-tab-qa", "section"],
  ["panel-tab-ui-grader", "section"],
  ["tab-overview", "button"],
  ["tab-boss", "button"],
  ["tab-ui-designer", "button"],
  ["tab-dev", "button"],
  ["tab-qa", "button"],
  ["tab-ui-grader", "button"],
  ["tab-status-overview", "span", "badge badge-info tab-badge is-live-running hidden"],
  ["tab-status-boss", "span", "badge badge-neutral tab-badge"],
  ["tab-status-ui-designer", "span", "badge badge-neutral tab-badge"],
  ["tab-status-dev", "span", "badge badge-neutral tab-badge"],
  ["tab-status-qa", "span", "badge badge-neutral tab-badge"],
  ["tab-status-ui-grader", "span", "badge badge-neutral tab-badge"],
  ["overview-active-crews", "section"],
  ["overview-active-crews-badge", "span"],
  ["overview-active-crews-notice", "div", "hidden"],
  ["overview-active-crews-grid", "div"],
  ["metrics-source", "span"],
  ["metrics-body", "div"],
  ["metrics-status-badge", "span"],
  ["metrics-notice", "div", "hidden"],
  ["workspaces-body", "div"],
  ["workspaces-summary", "span"],
  ["workspaces-status-badge", "span"],
  ["workspaces-notice", "div", "hidden"],
  ["workloads-list", "div"],
  ["workloads-user", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["count-pytest", "span"],
  ["count-chromium", "span"],
  ["count-podman", "span"],
  ["telemetry-table-body", "tbody"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["telemetry-disclosure-bar", "div", "hidden"],
  ["kpi-shipped-value", "span"],
  ["kpi-shipped-sub", "span"],
  ["kpi-velocity-value", "span"],
  ["kpi-velocity-sub", "span"],
  ["kpi-gates-value", "span"],
  ["kpi-gates-sub", "span"],
  ["kpi-friction-value", "span"],
  ["kpi-friction-sub", "span"],
  ["filter-project", "select"],
  ["filter-role", "select"],
  ["filter-crew", "select"],
  ["filter-status", "select"],
  ["filter-reset-btn", "button"],
  ["boss-active-crews", "section"],
  ["boss-tickets-panel", "section"],
  ["boss-tickets-summary", "span"],
  ["boss-tickets-status-badge", "span"],
  ["boss-tickets-notice", "div", "hidden"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div", "hidden"],
  ["boss-mobile-detail-bar", "div"],
  ["boss-mobile-back-btn", "button"],
  ["boss-mobile-detail-ticket-key", "span"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-detail", "div", "hidden"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div", "hidden"],
  ["boss-start-crew-btn", "button", "btn-primary"],
  ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
  ["boss-crew-skip-toggle", "label", "toggle-control boss-crew-skip-toggle"],
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol", "crew-stepper-list"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-notice", "div", "alert-banner hidden"],
  ["boss-crew-log-box", "div", "hidden"],
  ["boss-crew-log-details", "details"],
  ["boss-crew-log-meta", "span"],
  ["boss-crew-log-tail", "pre"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-dialogue-mode-chat", "button"],
  ["boss-dialogue-mode-all", "button"],
  ["boss-dialogue-heading", "h4"],
  ["boss-dialogue-triage-status", "span", "hidden"],
  ["boss-dialogue-count", "span"],
  ["boss-dialogue-disclosure-bar", "div", "hidden"],
  ["boss-dialogue-thread", "ol"],
  ["boss-dialogue-error", "div", "hidden"],
  ["boss-dialogue-form", "form"],
  ["boss-dialogue-role", "select"],
  ["boss-ask-reasoning-btn", "button"],
  ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"],
  ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div", "hidden"],
  ["boss-dialogue-submit-btn", "button"],
  ["boss-agent-details", "details"],
  ["boss-agent-details-meta", "span"],
  ["boss-agent-core", "div"],
  ["footer-git-commit", "span"],
  ["footer-host-uptime", "span"],
  ["nostromo-tooltip", "div", "nostromo-tooltip hidden"],
].forEach(([id, tag, cls]) => register(id, tag, cls));

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = byId[`tab-${t}`];
  b.className = "tab-btn";
  b.dataset.tab = t;
  return b;
});

const bodyEl = new MockElement("body", "body");
const documentMock = {
  body: bodyEl,
  documentElement: new MockElement("html"),
  activeElement: bodyEl,
  visibilityState: "visible",
  getElementById: (id) => byId[id] || null,
  createElement: (tag) => new MockElement(tag),
  createTextNode: (txt) => {
    const n = new MockElement("#TEXT");
    n._textContent = String(txt ?? "");
    return n;
  },
  createDocumentFragment: () => new MockElement("#FRAGMENT"),
  querySelector: () => null,
  querySelectorAll: (sel) => {
    if (sel === ".tab-btn" || sel === ".tab-btn[data-tab]") {
      return tabButtons;
    }
    return [];
  },
  addEventListener() {},
};

const researchTicket = {
  id: 38,
  ticket_key: "TKT-0038",
  project: "research",
  type: "task",
  title: "Compare local embeddings runtimes",
  description: "Read-only research comparison.",
  status: "open",
  branch: null,
  commit_hash: null,
  created_at: "2026-12-12T12:00:00+01:00",
  updated_at: "2026-12-12T12:05:00+01:00",
  context: [],
};

const codeTicket = {
  id: 41,
  ticket_key: "TKT-0041",
  project: "nostromo-hq",
  type: "feature",
  title: "Regular code feature ticket",
  description: "Code repo ticket.",
  status: "open",
  branch: "feat/tkt-0041-code",
  commit_hash: null,
  created_at: "2026-12-12T12:00:00+01:00",
  updated_at: "2026-12-12T12:05:00+01:00",
  context: [],
};

function makeAgent(role, label, description, artifact_filename, workload_categories = []) {
  return {
    role,
    label,
    description,
    artifact_filename,
    is_running: false,
    active_crews: [],
    runs: [],
    active_processes: [],
    active_containers: [],
    artifacts: [],
    workload_categories,
    total_runs: 0,
    ok_count: 0,
    pass_count: 0,
    fail_count: 0,
    other_count: 0,
    success_rate_percent: null,
  };
}

let currentTickets = [researchTicket, codeTicket];
let currentCrew = {
  status: "ok",
  error: null,
  max_concurrent_crews: 2,
  active_projects: [],
  runs: [],
};
let currentAgents = {
  status: "ok",
  error: null,
  agents: [
    makeAgent("boss", "Boss", "Tech Lead", "SPEC.md"),
    makeAgent("ui-designer", "UI-Designer", "UI/UX", "DESIGN.md"),
    makeAgent("dev", "Dev", "Implementation", "DEV_HANDOFF.md", ["pytest", "podman"]),
    makeAgent("qa", "QA", "Verification", "QA_REPORT.md", ["pytest"]),
    makeAgent("ui-grader", "UI-Grader", "Browser audit", "UI_GRADE.md", ["chromium"]),
  ],
};

const startRequests = [];
let resolveStartPost = null;

function makeJsonResp(data, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() { return JSON.parse(JSON.stringify(data)); },
  };
}

async function fetchMock(url, opts = {}) {
  if (url.startsWith("/api/dashboard")) {
    return makeJsonResp({
      generated_at: "2026-12-12T13:00:00+01:00",
      git_commit: "abc1234",
      metrics: { status: "ok", error: null, source: "test" },
      workspaces: { status: "ok", error: null, workspace_dir: "/tmp", projects: [] },
      telemetry: { status: "ok", error: null, telemetry_file: "/tmp/runs.jsonl", runs: [] },
      workloads: { status: "ok", error: null, user: "agent", processes: [], containers: [] },
      agents: currentAgents,
      tickets: {
        status: "ok",
        error: null,
        source: "test",
        total: currentTickets.length,
        by_status: { open: 2 },
        projects: ["research", "nostromo-hq"],
        tickets: currentTickets,
      },
      crew: currentCrew,
    });
  }
  if (url === "/api/tickets" || url.startsWith("/api/tickets?")) {
    return makeJsonResp({
      status: "ok",
      error: null,
      source: "test",
      total: currentTickets.length,
      by_status: {},
      projects: ["research", "nostromo-hq"],
      tickets: currentTickets,
    });
  }
  if (url === "/api/tickets/38") {
    return makeJsonResp(researchTicket);
  }
  if (url === "/api/tickets/41") {
    return makeJsonResp(codeTicket);
  }
  if (url === "/api/tickets/38/start-crew" && opts.method === "POST") {
    startRequests.push({ url, body: JSON.parse(opts.body) });
    return await new Promise((resolve) => {
      resolveStartPost = resolve;
    });
  }
  if (url === "/api/tickets/38/status" && opts.method === "PATCH") {
    researchTicket.status = "open";
    researchTicket.updated_at = "2026-12-12T13:20:00+01:00";
    return makeJsonResp(researchTicket);
  }
  return makeJsonResp({}, 404);
}

const windowMock = {
  location: { hash: "#boss", pathname: "/", search: "" },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  getSelection: () => ({ isCollapsed: true }),
  addEventListener() {},
  setTimeout: () => 1,
  clearTimeout() {},
  setInterval: () => 1,
  clearInterval() {},
  requestAnimationFrame: (fn) => { fn(); return 1; },
  scrollTo() {},
  history: { replaceState() {} },
  document: documentMock,
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
  requestAnimationFrame: windowMock.requestAnimationFrame,
  URLSearchParams,
  AbortController,
};

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

(async () => {
  vm.runInNewContext(appJs, sandbox);
  await flush();
  await flush();
  await flush();

  // 1. Auto-selected first ticket is researchTicket (TKT-0038)
  if (byId["global-error-banner"].textContent) {
    throw new Error("Global error banner: " + byId["global-error-banner"].textContent);
  }
  const startBtn = byId["boss-start-crew-btn"];
  const skipToggle = byId["boss-crew-skip-toggle"];
  const skipInput = byId["boss-crew-skip-ui"];
  const statusBadge = byId["boss-crew-status-badge"];
  const crewMeta = byId["boss-crew-meta"];
  const stepper = byId["boss-crew-stepper"];
  const stepperList = byId["boss-crew-stepper-list"];
  const crewNotice = byId["boss-crew-notice"];
  const reopenBtn = byId["boss-reopen-ticket-btn"];

  assert.strictEqual(startBtn.textContent, "Start Research");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(skipToggle.classList.contains("hidden"), true);
  assert.strictEqual(skipToggle.hidden, true);
  assert.strictEqual(statusBadge.textContent, "Ready");

  // 2. Switch to code ticket -> Skip UI Grader restored, CTA = Start Crew, check toggle
  const ticketCards = byId["boss-ticket-list"].querySelectorAll(".boss-ticket-card");
  assert.strictEqual(ticketCards.length, 2);
  ticketCards[1].click();
  await flush();
  await flush();
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(skipToggle.classList.contains("hidden"), false);
  assert.strictEqual(skipToggle.hidden, false);
  skipInput.checked = true;

  // 3. Switch back to research ticket -> Skip UI Grader hidden again; click Start Research
  ticketCards[0].click();
  await flush();
  await flush();
  assert.strictEqual(startBtn.textContent, "Start Research");
  assert.strictEqual(skipToggle.classList.contains("hidden"), true);
  assert.strictEqual(skipToggle.hidden, true);

  startBtn.click();
  await flush();
  // In-flight state
  assert.strictEqual(startBtn.textContent, "Starting Research…");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startRequests.length, 1);
  assert.deepStrictEqual(startRequests[0].body, {});

  // Resolve 202 response for running research crew
  const runningResearchRun = {
    ticket_id: 38,
    ticket_key: "TKT-0038",
    project: "research",
    status: "running",
    pid: 8421,
    crew_id: "Crew 1",
    source: "ui",
    ui_port: null,
    worktree: null,
    branch: null,
    skip_ui: false,
    max_cycles: 1,
    current_stage: "RESEARCH",
    active_roles: ["boss"],
    title: "Compare local embeddings runtimes",
    started_at: "2026-12-12T13:01:00+01:00",
    stage_history: [
      {
        stage: "RESEARCH",
        role: "boss",
        step: "boss",
        cycle: null,
        status: "running",
        started_at: "2026-12-12T13:01:00+01:00",
      },
    ],
    log_file: "/tmp/TKT-0038.log",
    log_tail: "13:01:00 [INFO] ==> Starting RESEARCH",
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: ["research"],
    runs: [runningResearchRun],
  };
  currentAgents.agents[0].is_running = true;
  currentAgents.agents[0].active_ticket_key = "TKT-0038";
  currentAgents.agents[0].active_stage = "RESEARCH";
  currentAgents.agents[0].active_cycle = null;
  currentAgents.agents[0].active_crews = [
    {
      crew_id: "Crew 1",
      ticket_key: "TKT-0038",
      ticket_id: 38,
      title: "Compare local embeddings runtimes",
      project: "research",
      branch: null,
      stage: "RESEARCH",
      cycle: null,
      max_cycles: 1,
      source: "ui",
      started_at: "2026-12-12T13:01:00+01:00",
      stage_started_at: "2026-12-12T13:01:00+01:00",
    },
  ];

  resolveStartPost(makeJsonResp(runningResearchRun, 202));
  await flush();
  await flush();

  // Verify running research UI across controls, stepper, Active Crews cards, and Boss tab
  assert.strictEqual(startBtn.textContent, "Research Running…");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(statusBadge.textContent, "Crew 1 · Research");
  assert.strictEqual(statusBadge.classList.contains("is-live-running"), true);
  assert.strictEqual(crewMeta.textContent, "Boss UI · read-only");
  assert.ok(
    (crewMeta.getAttribute("data-tooltip") || "").includes("Read-only research mode"),
    "Crew meta tooltip must explain read-only research mode"
  );
  assert.ok(!(crewMeta.getAttribute("data-tooltip") || "").includes("Direct workspace checkout"));
  assert.ok(crewNotice.textContent.includes("Launched read-only research for TKT-0038"));

  // 2-step research stepper
  assert.strictEqual(stepper.classList.contains("hidden"), false);
  assert.strictEqual(stepperList.classList.contains("is-research"), true);
  assert.strictEqual(stepperList.children.length, 2);
  assert.strictEqual(stepperList.children[0].getAttribute("data-step"), "research");
  assert.strictEqual(stepperList.children[0].getAttribute("data-state"), "active");
  assert.ok(stepperList.children[0].textContent.includes("Research"));
  assert.ok(stepperList.children[0].textContent.includes("read-only"));
  assert.strictEqual(stepperList.children[1].getAttribute("data-step"), "report");
  assert.strictEqual(stepperList.children[1].getAttribute("data-state"), "pending");
  assert.ok(stepperList.children[1].textContent.includes("Report"));
  assert.ok(stepperList.children[1].textContent.includes("Pending"));

  // Active Crews cards on both Overview and Boss
  for (const containerId of ["overview-active-crews-grid", "boss-active-crews"]) {
    const slotCard = byId[containerId].querySelector(".crew-slot-card");
    assert.ok(slotCard, `Missing active crew slot card in #${containerId}`);
    const cardText = slotCard.textContent;
    assert.ok(cardText.includes("Crew 1"), cardText);
    assert.ok(cardText.includes("TKT-0038"), cardText);
    assert.ok(cardText.includes("research"), cardText);
    assert.ok(cardText.includes("Research"), cardText);
    assert.ok(cardText.includes("read-only"), cardText);
    assert.ok(!cardText.includes("worktree"), cardText);
    assert.ok(!cardText.includes("direct"), cardText);
    assert.ok(!cardText.includes(":18082"), cardText);
  }

  // Trigger overview refresh to verify Boss tab badge & Boss running strip
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  const bossTabBadge = byId["tab-status-boss"];
  assert.strictEqual(bossTabBadge.textContent, "Crew 1 · Research");
  assert.strictEqual(bossTabBadge.classList.contains("is-live-running"), true);
  assert.strictEqual(byId["tab-status-dev"].classList.contains("is-live-running"), false);
  const bossCoreText = byId["boss-agent-core"].textContent;
  assert.ok(bossCoreText.includes("Boss · Research"), bossCoreText);

  // 4. Failed research run -> Rerun Research + failed stepper + friction banner
  researchTicket.status = "blocked";
  const failedResearchRun = {
    ...runningResearchRun,
    status: "failed",
    exit_code: 1,
    active_roles: [],
    friction_summary: "Aborted: RESEARCH exited with code 1",
    stage_history: [
      {
        stage: "RESEARCH",
        role: "boss",
        step: "boss",
        cycle: null,
        status: "failed",
        exit_code: 1,
      },
    ],
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [failedResearchRun],
  };
  currentAgents.agents[0].is_running = false;
  currentAgents.agents[0].active_crews = [];
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  assert.strictEqual(startBtn.textContent, "Rerun Research");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(statusBadge.textContent, "Last run failed (exit 1)");
  assert.strictEqual(stepperList.classList.contains("is-research"), true);
  assert.strictEqual(stepperList.children[0].getAttribute("data-state"), "failed");
  assert.ok(stepperList.children[0].textContent.includes("Exit 1"));
  assert.strictEqual(stepperList.children[1].getAttribute("data-state"), "skipped");
  assert.ok(stepperList.children[1].textContent.includes("Skipped"));
  assert.ok(
    byId["boss-crew-friction-text"].textContent.includes("Aborted: RESEARCH exited with code 1")
  );

  // 5. Reopen failed research ticket when 2/2 slots busy -> never focus hidden skip checkbox
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [
      {
        ticket_id: 90,
        ticket_key: "TKT-0090",
        project: "nostromo-hq",
        status: "running",
        crew_id: "Crew 1",
        source: "ui",
        current_stage: "DEV-C1",
        active_roles: ["dev"],
      },
      {
        ticket_id: 91,
        ticket_key: "TKT-0091",
        project: "nostromo-hq",
        status: "running",
        crew_id: "Crew 2",
        source: "ui",
        current_stage: "QA-C1",
        active_roles: ["qa"],
      },
      failedResearchRun,
    ],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  assert.strictEqual(startBtn.textContent, "All Crews Busy");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false);

  reopenBtn.focus();
  reopenBtn.click();
  await flush();
  await flush();
  await flush();

  assert.ok(crewNotice.textContent.includes("ready for autopilot or Start Research."));
  assert.notStrictEqual(
    documentMock.activeElement,
    skipInput,
    "Focus must NEVER land on hidden skip checkbox"
  );
  assert.strictEqual(documentMock.activeElement, byId["boss-ticket-title"]);

  // Clear busy crews -> CTA resets to Start Research (failed run suppressed by reopen)
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [failedResearchRun],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();
  assert.strictEqual(startBtn.textContent, "Start Research");
  assert.strictEqual(startBtn.disabled, false);

  // 6. Done + succeeded research ticket -> Completed, Research Done (exit 0), 2-step passed
  researchTicket.status = "done";
  const doneResearchRun = {
    ...runningResearchRun,
    status: "succeeded",
    exit_code: 0,
    active_roles: [],
    current_stage: "DONE",
    stage_history: [
      {
        stage: "RESEARCH",
        role: "boss",
        step: "boss",
        cycle: null,
        status: "passed",
        exit_code: 0,
      },
    ],
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: [],
    runs: [doneResearchRun],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  await flush();

  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);
  assert.strictEqual(statusBadge.textContent, "Research Done (exit 0)");
  assert.strictEqual(stepperList.classList.contains("is-research"), true);
  assert.strictEqual(stepperList.children.length, 2);
  assert.strictEqual(stepperList.children[0].getAttribute("data-state"), "passed");
  assert.ok(stepperList.children[0].textContent.includes("Done"));
  assert.strictEqual(stepperList.children[1].getAttribute("data-state"), "passed");
  assert.ok(stepperList.children[1].textContent.includes("Attached"));

  // 7. Switch to code ticket with code run -> 5-step stepper & Skip UI Grader restored
  const codeRun = {
    ticket_id: 41,
    ticket_key: "TKT-0041",
    project: "nostromo-hq",
    status: "running",
    crew_id: "Crew 1",
    source: "ui",
    ui_port: 18082,
    worktree: "/tmp/wt/TKT-0041",
    current_stage: "DEV-C1",
    active_roles: ["dev"],
    max_cycles: 3,
    stage_history: [
      { stage: "BOSS-PLAN", role: "boss", step: "boss", status: "passed" },
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "running" },
    ],
  };
  currentCrew = {
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [codeRun],
  };
  byId["refresh-btn"].click();
  await flush();
  await flush();
  const refreshedCards = byId["boss-ticket-list"].querySelectorAll(".boss-ticket-card");
  refreshedCards[1].click();
  await flush();
  await flush();
  assert.strictEqual(skipToggle.classList.contains("hidden"), false);
  assert.strictEqual(skipToggle.hidden, false);
  assert.strictEqual(startBtn.textContent, "Crew Running…");
  assert.strictEqual(stepperList.classList.contains("is-research"), false);
  assert.strictEqual(stepperList.children.length, 5);
  assert.strictEqual(crewMeta.textContent, "Boss UI · :18082");

  console.log("NODE_VM_RESEARCH_UI_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
