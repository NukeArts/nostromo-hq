"""Frontend Node VM tests for Boss dialogue author-default & triage pill."""

from __future__ import annotations

from pathlib import Path

from tests._boss_dialogue_triage_harness import _run_node_scenario


def test_node_vm_speak_as_default_submit_switch_reset_and_poll_preservation(
    tmp_path: Path,
) -> None:
    """AC-1 & AC-3: Default author submit, Boss override, reasoning helper, switch & poll."""
    scenario = r"""
const ticketsById = {
  1: {
    id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    type: "feature",
    title: "Blocked ticket A",
    description: "Needs author clarification.",
    status: "blocked",
    branch: "feat/TKT-0001",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [],
  },
  2: {
    id: 2,
    ticket_key: "TKT-0002",
    project: "nostromo-hq",
    type: "bug",
    title: "Blocked ticket B",
    description: "Second blocked ticket.",
    status: "blocked",
    branch: "fix/TKT-0002",
    commit_hash: null,
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [],
  },
};

const dialoguePosts = [];
let nextCommentId = 100;
let failNextPost = false;

function buildTicketsPayload() {
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T08:00:00Z",
          git_commit: "ae5ffbf",
          metrics: { status: "ok", source: "test" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: buildTicketsPayload(),
          crew: {
            status: "ok",
            error: null,
            active_projects: [],
            max_concurrent_crews: 2,
            runs: [],
          },
        };
      },
    };
  }
  const dlgMatch = /^\/api\/tickets\/(\d+)\/dialogue$/.exec(path);
  if (dlgMatch && method === "POST") {
    const id = Number(dlgMatch[1]);
    const body = JSON.parse(opts.body || "{}");
    dialoguePosts.push({ id, body });
    if (failNextPost) {
      failNextPost = false;
      return { ok: false, status: 502, async json() { return { detail: "Upstream failure" }; } };
    }
    const entry = {
      id: nextCommentId++,
      ticket_id: id,
      role: body.role,
      kind: "comment",
      content: body.content,
      artifact_path: null,
      created_at: "2026-12-10T08:05:00Z",
    };
    ticketsById[id].context.push(entry);
    return { ok: true, status: 201, async json() { return entry; } };
  }
  const detailMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (detailMatch && method === "GET") {
    const id = Number(detailMatch[1]);
    const item = ticketsById[id];
    return { ok: true, status: 200, async json() { return JSON.parse(JSON.stringify(item)); } };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  console,
  document: documentMock,
  window: {
    location: { hash: "#boss" },
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    history: { replaceState() {} },
    addEventListener() {},
    scrollTo() {},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  },
  location: { hash: "#boss" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: fetchMock,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  URLSearchParams,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSource, sandbox);

(async () => {
  await flushMicrotasks();

  const roleSelect = byId["boss-dialogue-role"];
  const input = byId["boss-dialogue-input"];
  const form = byId["boss-dialogue-form"];
  const pill = byId["boss-dialogue-triage-status"];
  const askBtn = byId["boss-ask-reasoning-btn"];
  const errBanner = byId["boss-dialogue-error"];

  // 1. Initial load: Ticket 1 selected, default role is "user", pill hidden (0 comments)
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);

  // 2. Submit without touching dropdown -> posts role: "user" & flips pill to Awaiting Boss triage…
  input.value = "Please reopen this with the updated requirement.";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();

  assert.strictEqual(dialoguePosts.length, 1);
  assert.deepStrictEqual(dialoguePosts[0], {
    id: 1,
    body: { role: "user", content: "Please reopen this with the updated requirement." },
  });
  assert.strictEqual(input.value, "");
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.classList.contains("is-awaiting"), true);
  assert.strictEqual(pill.classList.contains("is-handled"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.ok(pill.getAttribute("data-tooltip").includes("Boss Comment Watcher"));
  assert.strictEqual(pill.hasAttribute("title"), false);

  // 3. Submit failure preserves role, draft, and triage pill untouched
  roleSelect.value = "boss";
  input.value = "Draft that fails";
  failNextPost = true;
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();

  assert.strictEqual(errBanner.classList.contains("hidden"), false);
  assert.strictEqual(roleSelect.value, "boss");
  assert.strictEqual(input.value, "Draft that fails");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");

  // 4. Successful submit with manually chosen "boss" role -> posts role: "boss" & flips to Handled
  input.value = "Triaged: reopening now.";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();

  assert.strictEqual(dialoguePosts[dialoguePosts.length - 1].body.role, "boss");
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.classList.contains("is-handled"), true);
  assert.strictEqual(pill.classList.contains("is-awaiting"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");
  assert.ok(pill.getAttribute("data-tooltip").includes("already replied"));
  assert.strictEqual(pill.hasAttribute("title"), false);

  // 5. Fallback safety: if roleSelect.value is unexpected/blank, fallback resolves to "user"
  roleSelect.value = "";
  input.value = "Follow-up after unexpected select state";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();
  assert.strictEqual(dialoguePosts[dialoguePosts.length - 1].body.role, "user");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // 6. Click "Ask author about reasoning" -> sets role="boss", prefills prompt, focuses input
  askBtn.click();
  assert.strictEqual(roleSelect.value, "boss");
  assert.ok(input.value.includes("Reasoning check for TKT-0001:"));
  assert.strictEqual(documentMock.activeElement, input);
  assert.strictEqual(byId["boss-dialogue-mode-write"].getAttribute("aria-pressed"), "true");

  // 7. Same-ticket background refresh poll MUST preserve role="boss" and typed draft
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(roleSelect.value, "boss");
  assert.ok(input.value.includes("Reasoning check for TKT-0001:"));

  // 8. Switch to Ticket 2 -> resets role to "user", clears pill cleanly, next submit sends "user"
  const ticketCards = byId["boss-ticket-list"].children;
  assert.strictEqual(ticketCards.length, 2);
  ticketCards[1].click();
  // Immediately upon switch (before fetch resolves), role is reset & pill is hidden
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);

  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.strictEqual(roleSelect.value, "user");
  assert.strictEqual(pill.classList.contains("hidden"), true);

  input.value = "Author reply on Ticket 2";
  form.dispatchEvent({ type: "submit" });
  await flushMicrotasks();
  assert.deepStrictEqual(dialoguePosts[dialoguePosts.length - 1], {
    id: 2,
    body: { role: "user", content: "Author reply on Ticket 2" },
  });
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_scenario(tmp_path, scenario)


def test_node_vm_triage_state_matrix_edge_guards_modes_reopen_and_tooltips(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, AC-5: State matrix, non-comment isolation, multi-turn, reopen, null detail."""
    scenario = r"""
let commentSeq = 1;
function makeEntry(ticketId, role, kind, content) {
  return {
    id: commentSeq++,
    ticket_id: ticketId,
    role,
    kind,
    content,
    artifact_path: null,
    created_at: `2026-12-10T08:${String(commentSeq).padStart(2, "0")}:00Z`,
  };
}

let ticketsById = {
  // 1: Blocked with 8 multi-turn comments ending in user (tests truncation + mode toggle + reopen)
  1: {
    id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    type: "feature",
    title: "Multi-turn blocked ticket",
    description: "Has 8 dialogue entries.",
    status: "blocked",
    branch: "feat/TKT-0001",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [
      makeEntry(1, "user", "comment", "Turn 1 user"),
      makeEntry(1, "boss", "comment", "Turn 2 boss"),
      makeEntry(1, "user", "comment", "Turn 3 user"),
      makeEntry(1, "boss", "comment", "Turn 4 boss"),
      makeEntry(1, "user", "comment", "Turn 5 user"),
      makeEntry(1, "boss", "comment", "Turn 6 boss"),
      makeEntry(1, "system", "status_change", "Status changed from in_review to blocked"),
      makeEntry(1, "user", "comment", "Turn 7 latest user"),
      makeEntry(1, "system", "git_event", "Commit abc1234"),
      makeEntry(1, "qa", "qa_report", "QA failed cycle 1"),
    ],
  },
  // 2: Done ticket with 0 dialogue entries (tests visibleEntries.length === 0 early return)
  2: {
    id: 2,
    ticket_key: "TKT-0002",
    project: "nostromo-hq",
    type: "task",
    title: "Done ticket with zero dialogue",
    description: "No comments.",
    status: "done",
    branch: null,
    commit_hash: "abc1234",
    created_at: "2026-12-10T01:01:00Z",
    updated_at: "2026-12-10T02:01:00Z",
    context: [
      makeEntry(2, "system", "status_change", "Status changed from in_review to done"),
    ],
  },
  // 3: Done ticket with boss-only comments (0 user comments -> MUST be none)
  3: {
    id: 3,
    ticket_key: "TKT-0003",
    project: "nostromo-hq",
    type: "bug",
    title: "Done with boss-only comments",
    description: "Boss notes only.",
    status: "done",
    branch: null,
    commit_hash: "def5678",
    created_at: "2026-12-10T01:02:00Z",
    updated_at: "2026-12-10T02:02:00Z",
    context: [
      makeEntry(3, "boss", "comment", "Merged and verified."),
    ],
  },
  // 4: Done ticket with user comment followed by non-comment entries -> awaiting
  4: {
    id: 4,
    ticket_key: "TKT-0004",
    project: "nostromo-hq",
    type: "feature",
    title: "Done with user comment + non-comment timeline",
    description: "Non-comments must not clear awaiting.",
    status: "done",
    branch: null,
    commit_hash: "fed9876",
    created_at: "2026-12-10T01:03:00Z",
    updated_at: "2026-12-10T02:03:00Z",
    context: [
      makeEntry(4, "user", "comment", "Actually one tweak needed!"),
      makeEntry(4, "system", "status_change", "Status changed from in_review to done"),
      makeEntry(4, "dev", "git_event", "Pushed branch"),
      makeEntry(4, "boss", "spec", "SPEC.md"),
      makeEntry(4, "ui-designer", "design", "DESIGN.md"),
      makeEntry(4, "dev", "handoff", "DEV_HANDOFF.md"),
      makeEntry(4, "qa", "qa_report", "QA_REPORT.md"),
      makeEntry(4, "ui-grader", "ui_grade", "UI_GRADE.md"),
    ],
  },
  // 5: Done ticket with user comment followed by system comment (no boss reply) -> none
  5: {
    id: 5,
    ticket_key: "TKT-0005",
    project: "nostromo-hq",
    type: "bug",
    title: "Done with system comment after user",
    description: "Edge guard.",
    status: "done",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:04:00Z",
    updated_at: "2026-12-10T02:04:00Z",
    context: [
      makeEntry(5, "boss", "comment", "Earlier boss note"),
      makeEntry(5, "user", "comment", "Author comment"),
      makeEntry(5, "system", "comment", "Automated system audit note"),
    ],
  },
  // 6: Done ticket with user -> boss -> system comment -> handled (lastBossIdx > lastUserIdx)
  6: {
    id: 6,
    ticket_key: "TKT-0006",
    project: "nostromo-hq",
    type: "task",
    title: "Done with user -> boss -> system",
    description: "Boss already replied after latest user comment.",
    status: "done",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [
      makeEntry(6, "user", "comment", "Question"),
      makeEntry(6, "boss", "comment", "Answered"),
      makeEntry(6, "system", "comment", "Post-triage log"),
    ],
  },
  // 7: Open ticket with latest user comment -> none
  7: {
    id: 7,
    ticket_key: "TKT-0007",
    project: "nostromo-hq",
    type: "feature",
    title: "Open ticket with user comment",
    description: "Not watched.",
    status: "open",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:06:00Z",
    updated_at: "2026-12-10T02:06:00Z",
    context: [makeEntry(7, "user", "comment", "Note on open ticket")],
  },
  // 8: In-progress ticket with user -> boss -> none
  8: {
    id: 8,
    ticket_key: "TKT-0008",
    project: "nostromo-hq",
    type: "feature",
    title: "In-progress ticket",
    description: "Not watched.",
    status: "in_progress",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:07:00Z",
    updated_at: "2026-12-10T02:07:00Z",
    context: [
      makeEntry(8, "user", "comment", "User"),
      makeEntry(8, "boss", "comment", "Boss"),
    ],
  },
  // 9: In-review ticket with user comment -> none
  9: {
    id: 9,
    ticket_key: "TKT-0009",
    project: "nostromo-hq",
    type: "feature",
    title: "In-review ticket",
    description: "Not watched.",
    status: "in_review",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:08:00Z",
    updated_at: "2026-12-10T02:08:00Z",
    context: [makeEntry(9, "user", "comment", "Checking in")],
  },
};

let emptyTicketListMode = false;

function buildTicketsPayload() {
  if (emptyTicketListMode) {
    return {
      status: "ok",
      error: null,
      source: "test",
      total: 0,
      by_status: { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      projects: [],
      tickets: [],
    };
  }
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T08:00:00Z",
          git_commit: "ae5ffbf",
          metrics: { status: "ok", source: "test" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: buildTicketsPayload(),
          crew: {
            status: "ok",
            error: null,
            active_projects: [],
            max_concurrent_crews: 2,
            runs: [],
          },
        };
      },
    };
  }
  if (path === "/api/tickets" && method === "GET") {
    return { ok: true, status: 200, async json() { return buildTicketsPayload(); } };
  }
  const statusMatch = /^\/api\/tickets\/(\d+)\/status$/.exec(path);
  if (statusMatch && method === "PATCH") {
    const id = Number(statusMatch[1]);
    const body = JSON.parse(opts.body || "{}");
    ticketsById[id].status = body.status;
    ticketsById[id].context.push(
      makeEntry(id, "system", "status_change", `Status changed from blocked to ${body.status}`)
    );
    return {
      ok: true,
      status: 200,
      async json() { return JSON.parse(JSON.stringify(ticketsById[id])); },
    };
  }
  const detailMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (detailMatch && method === "GET") {
    const id = Number(detailMatch[1]);
    return {
      ok: true,
      status: 200,
      async json() { return JSON.parse(JSON.stringify(ticketsById[id])); },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  console,
  document: documentMock,
  window: {
    location: { hash: "#boss" },
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    history: { replaceState() {} },
    addEventListener() {},
    scrollTo() {},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  },
  location: { hash: "#boss" },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: fetchMock,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  URLSearchParams,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Error,
  Promise,
  Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSource, sandbox);

function findTicketCard(key) {
  // Expand ticket list if disclosure toggle is present
  const disclosure = byId["boss-ticket-list-disclosure"];
  if (!disclosure.classList.contains("hidden")) {
    const btn = disclosure.children.find((c) => c.tagName === "BUTTON");
    if (btn && btn.textContent.startsWith("Show all")) btn.click();
  }
  return byId["boss-ticket-list"].children.find((c) => c.textContent.includes(key));
}

(async () => {
  await flushMicrotasks();

  const pill = byId["boss-dialogue-triage-status"];
  const tooltip = byId["nostromo-tooltip"];

  // Open ticket TKT-0007 is auto-selected first -> MUST be hidden ("none")
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0007");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // Select TKT-0001 (Blocked, 7 comments ending in user + trailing non-comments, collapsed to 5)
  findTicketCard("TKT-0001").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(byId["boss-dialogue-thread"].children.length, 5);

  // Keyboard focusin on visible pill triggers dark custom tooltip
  documentMock.dispatchEvent({ type: "focusin", target: pill });
  assert.strictEqual(tooltip.classList.contains("hidden"), false);
  assert.ok(tooltip.textContent.includes("Boss Comment Watcher"));

  // Expand thread from 5 to all 7 entries -> pill stays Awaiting Boss triage…
  const expandBtn = byId["boss-dialogue-disclosure-bar"].children.find(
    (c) => c.tagName === "BUTTON"
  );
  assert.ok(expandBtn);
  expandBtn.click();
  assert.strictEqual(byId["boss-dialogue-thread"].children.length, 7);
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // Switch to Full Timeline mode -> pill stays Awaiting Boss triage…
  byId["boss-dialogue-mode-all"].click();
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  // Switch back to Author Dialogue mode -> pill stays Awaiting Boss triage…
  byId["boss-dialogue-mode-chat"].click();
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");

  // Background poll appends boss reply -> pill transitions immediately to Handled by Boss
  ticketsById[1].context.push(makeEntry(1, "boss", "comment", "Boss triage reply"));
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.classList.contains("is-handled"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");

  // Reopen TKT-0001 -> status becomes "open" -> pill hides immediately & tooltip closes
  byId["boss-reopen-ticket-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-status"].textContent, "Open");
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);
  assert.strictEqual(tooltip.classList.contains("hidden"), true);

  // Select TKT-0004 (Done, user comment + 7 non-comment entries) -> Awaiting Boss triage…
  findTicketCard("TKT-0004").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");
  assert.strictEqual(pill.textContent, "Awaiting Boss triage…");

  // Switch directly from awaiting TKT-0004 to TKT-0002 (Done, 0 dialogue entries -> early return!)
  findTicketCard("TKT-0002").click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0002");
  assert.ok(byId["boss-dialogue-thread"].textContent.includes("No Boss ↔ Author dialogue yet"));
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);

  // TKT-0003 (Done, boss-only comments) -> none
  findTicketCard("TKT-0003").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // TKT-0005 (Done, boss -> user -> system comment, no boss after user) -> none
  findTicketCard("TKT-0005").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // TKT-0006 (Done, user -> boss -> system comment) -> handled
  findTicketCard("TKT-0006").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), false);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "handled");
  assert.strictEqual(pill.textContent, "Handled by Boss");

  // TKT-0008 (In Progress) -> none
  findTicketCard("TKT-0008").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // TKT-0009 (In Review) -> none
  findTicketCard("TKT-0009").click();
  await flushMicrotasks();
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");

  // Select awaiting TKT-0004 again, then poll empty ticket list (detail === null) -> pill cleared
  findTicketCard("TKT-0004").click();
  await flushMicrotasks();
  assert.strictEqual(pill.getAttribute("data-triage-state"), "awaiting");

  emptyTicketListMode = true;
  byId["refresh-btn"].click();
  await flushMicrotasks();
  assert.strictEqual(byId["boss-dialogue-detail"].classList.contains("hidden"), true);
  assert.strictEqual(pill.classList.contains("hidden"), true);
  assert.strictEqual(pill.getAttribute("data-triage-state"), "none");
  assert.strictEqual(pill.textContent, "");
  assert.strictEqual(pill.getAttribute("data-tooltip"), null);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_scenario(tmp_path, scenario)
