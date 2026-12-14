"""Frontend Node VM QA tests for Project Overview drawer, races, and modal lifecycle."""

from __future__ import annotations

from pathlib import Path

from tests._qa_project_overview_drawer_harness import _make_client, _run_app_js_vm

# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Async Race Conditions, XSS URL Rejection & Keyboard Isolation
# ---------------------------------------------------------------------------


def test_qa_modal_async_race_unsafe_urls_keyboard_and_boss_filter_edge_cases(
    tmp_path: Path,
) -> None:
    """GÖDEL 4: Stale fetch drop, unsafe URL rejection, child keydown isolation, crew jump."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body = r"""
const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
  }
};

const ts = "2026-12-12T10:00:00Z";
hq.state.latestTickets = {
  status: "ok",
  source: "mock",
  total: 3,
  by_status: { open: 0, in_progress: 1, in_review: 1, blocked: 0, done: 1 },
  projects: ["dual-proj", "yt-debloat"],
  tickets: [
    { id: 1, ticket_key: "TKT-0201", project: "dual-proj", type: "feature",
      title: "In progress", status: "in_progress", created_at: ts, updated_at: ts },
    { id: 2, ticket_key: "TKT-0202", project: "dual-proj", type: "feature",
      title: "In review", status: "in_review", created_at: ts, updated_at: ts },
    { id: 3, ticket_key: "TKT-0203", project: "yt-debloat", type: "bug",
      title: "Running crew ticket", status: "done", created_at: ts, updated_at: ts },
  ],
};

hq.renderWorkspaces({
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 2,
  dirty_projects: 1,
  projects: [
    {
      name: "dual-proj", path: "/w/dual-proj", is_git_repo: true, branch: "main",
      dirty: true, dirty_files_count: 1, dirty_files: [{ status: "M", path: "a.py" }],
      last_commit: null,
      agent_board_files: [".gitkeep", "DESIGN_CHECKUP.md", "SPEC.md"],
    },
    {
      name: "empty-proj", path: "/w/empty-proj", is_git_repo: false, branch: null,
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const dualCard = cards[0];
const emptyCard = cards[1];

// 1. Unrecognized doc (DESIGN_CHECKUP.md) & root .gitkeep must not appear as chips
const dualDocChips = dualCard.querySelectorAll(".board-doc-chip").map((n) => n.textContent);
const hasDesignCheckup = dualCard.textContent.includes("DESIGN_CHECKUP.md");

// 2. Keyboard isolation: Enter/Space on child controls must NOT open modal
const dirtyBtn = dualCard.querySelector(".dirty-pill-btn");
dirtyBtn.dispatchEvent({ type: "keydown", key: "Enter", target: dirtyBtn });
const specChip = dualCard.querySelector(".board-doc-chip");
specChip.dispatchEvent({ type: "keydown", key: " ", target: specChip });
const openLink = dualCard.querySelector(".workspace-ticket-open");
openLink.dispatchEvent({ type: "keydown", key: "Enter", target: openLink });
const modalOpenAfterChildKeys = hq.state.projectModalOpen;

// 3. Dual-active (in_progress + in_review) click sets project filter & keeps status=""
dualCard.querySelector(".workspace-ticket-active").click();
const dualBossProject = hq.state.bossTicketProjectFilter;
const dualBossStatus = hq.state.bossTicketStatusFilter;
const dualVisibleCount = hq.els.bossTicketList.querySelectorAll(".boss-ticket-card").length;

// 4. Zero-ticket project filter renders empty state AND retains clearable project chip
emptyCard.querySelector(".workspace-ticket-open").click();
const emptyChipPresent = Boolean(
  hq.els.bossTicketsStatusBar.querySelector(".boss-project-filter-chip")
);
const emptyListText = hq.els.bossTicketList.textContent;

// 5. Stale async fetch race condition: slow Project A must NOT overwrite fast Project B
let resolveSlowA;
let resolveSlowClosed;
fetchMockImpl = async (url) => {
  if (url === "/api/projects/slow-a") {
    return new Promise((resolve) => {
      resolveSlowA = () => resolve({
        ok: true,
        status: 200,
        json: async () => ({
          name: "slow-a", description: "Stale A", service: null,
          git: { is_git_repo: false }, tickets: { total: 0 }, downloads: [],
        }),
      });
    });
  }
  if (url === "/api/projects/fast-b") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "fast-b", description: "Fresh B", service: null,
        git: { is_git_repo: false }, tickets: { total: 0 }, downloads: [],
      }),
    };
  }
  if (url === "/api/projects/slow-closed") {
    return new Promise((resolve) => {
      resolveSlowClosed = () => resolve({
        ok: false,
        status: 500,
        json: async () => ({ detail: "Late failure" }),
      });
    });
  }
  return { ok: true, status: 200, json: async () => ({
    id: 3, ticket_key: "TKT-0203", project: "yt-debloat", type: "bug",
    title: "Running crew ticket", status: "done", description: "",
    created_at: ts, updated_at: ts, context_entries: [],
  }) };
};

hq.openProjectOverviewModal("slow-a", dualCard);
hq.openProjectOverviewModal("fast-b", emptyCard);
await flush();
resolveSlowA();
await flush();
const titleAfterRace = hq.els.projectModalTitle.textContent;
const descAfterRace = hq.els.projectModalDescription.textContent;

// Close before late failure resolves -> modal must stay closed & error stays hidden
hq.openProjectOverviewModal("slow-closed", dualCard);
hq.closeProjectOverviewModal({ restoreFocus: false });
resolveSlowClosed();
await flush();
const openAfterLateFail = hq.state.projectModalOpen;
const errorHiddenAfterLateFail = hq.els.projectModalError.classList.contains("hidden");

// 6. Unsafe URL injection in payload -> rejected (Open App hidden, unsafe downloads skipped)
hq.renderProjectModalData({
  name: "evil-test",
  description: "Testing URL guards",
  service: {
    service_name: "evil-test.service",
    active: true,
    port: 8080,
    lan_url: "javascript:alert(1)",
    local_url: "data:text/html,xss",
  },
  git: { is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null },
  tickets: {
    total: 1, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 1,
    active_crew: { crew_id: "Crew 2", ticket_key: "TKT-0203", stage: "qa_review", title: "Test" },
  },
  downloads: [
    { id: "bad1", label: "Bad 1", kind: "release_file", filename: "a.zip", size_bytes: 10,
      download_url: "javascript:alert(2)" },
    { id: "bad2", label: "Bad 2", kind: "release_file", filename: "b.zip", size_bytes: 10,
      download_url: "https://evil.example/b.zip" },
  ],
});

const unsafeOpenAppHidden = hq.els.projectModalOpenApp.classList.contains("hidden");
const unsafeOpenAppHref = hq.els.projectModalOpenApp.href;
const unsafeDownloadsText = hq.els.projectModalDownloadsBody.textContent;
const unsafeDownloadLinks = hq.els.projectModalDownloadsBody.querySelectorAll("a").length;
const crewStageText = hq.els.projectModalCrewStrip.textContent;

// 7. Clicking Active Crew strip closes modal & clears conflicting boss project filter
hq.state.projectModalOpen = true;
hq.state.bossTicketProjectFilter = "dual-proj";
hq.els.projectModalCrewStrip.querySelector(".project-modal-crew-btn").click();
await flush();
const modalOpenAfterCrewJump = hq.state.projectModalOpen;
const projectFilterAfterCrewJump = hq.state.bossTicketProjectFilter;
const tabAfterCrewJump = hq.state.activeTab;

return {
  dualDocChips,
  hasDesignCheckup,
  modalOpenAfterChildKeys,
  dualBossProject,
  dualBossStatus,
  dualVisibleCount,
  emptyChipPresent,
  emptyListText,
  titleAfterRace,
  descAfterRace,
  openAfterLateFail,
  errorHiddenAfterLateFail,
  unsafeOpenAppHidden,
  unsafeOpenAppHref,
  unsafeDownloadsText,
  unsafeDownloadLinks,
  crewStageText,
  modalOpenAfterCrewJump,
  projectFilterAfterCrewJump,
  tabAfterCrewJump,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert res["dualDocChips"] == ["SPEC.md"]
    assert res["hasDesignCheckup"] is False
    assert res["modalOpenAfterChildKeys"] is False
    assert res["dualBossProject"] == "dual-proj"
    assert res["dualBossStatus"] == ""
    assert res["dualVisibleCount"] == 2
    assert res["emptyChipPresent"] is True
    assert "No tickets match" in res["emptyListText"]
    assert res["titleAfterRace"] == "fast-b"
    assert res["descAfterRace"] == "Fresh B"
    assert res["openAfterLateFail"] is False
    assert res["errorHiddenAfterLateFail"] is True
    assert res["unsafeOpenAppHidden"] is True
    assert res["unsafeOpenAppHref"] == ""
    assert res["unsafeDownloadsText"] == "No downloadable packages"
    assert res["unsafeDownloadLinks"] == 0
    assert "Qa Review" in res["crewStageText"]
    assert "qa_review" not in res["crewStageText"]
    assert res["modalOpenAfterCrewJump"] is False
    assert res["projectFilterAfterCrewJump"] == ""
    assert res["tabAfterCrewJump"] == "boss"


# ---------------------------------------------------------------------------
# GÖDEL Probe 5 (Cycle 2): Card Bubbling vs Child Isolation & Nested Dotfiles
# ---------------------------------------------------------------------------


def test_qa_cycle2_card_bubbling_isolation_and_nested_dotfile_boundaries(
    tmp_path: Path,
) -> None:
    """GÖDEL 5: Card whitespace bubbles cleanly while all nested child controls stay isolated."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body = r"""
fetchMockImpl = async (url) => ({
  ok: true,
  status: 200,
  json: async () => ({
    name: decodeURIComponent(url.split("/").pop()),
    description: "Stub overview",
    service: null,
    git: {
      is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null,
    },
    tickets: { total: 0, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
    downloads: [],
  }),
});

const ts = "2026-12-12T12:00:00Z";
hq.state.latestTickets = {
  status: "ok",
  source: "mock",
  total: 3,
  by_status: { open: 1, in_progress: 1, in_review: 0, blocked: 1, done: 0 },
  projects: ["rich-proj"],
  tickets: [
    { id: 1, ticket_key: "TKT-0301", project: "rich-proj", type: "feature",
      title: "Open", status: "open", created_at: ts, updated_at: ts },
    { id: 2, ticket_key: "TKT-0302", project: "rich-proj", type: "feature",
      title: "Active", status: "in_progress", created_at: ts, updated_at: ts },
    { id: 3, ticket_key: "TKT-0303", project: "rich-proj", type: "bug",
      title: "Blocked", status: "blocked", created_at: ts, updated_at: ts },
  ],
};

hq.renderWorkspaces({
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 4,
  dirty_projects: 1,
  projects: [
    {
      name: "rich-proj", path: "/w/rich-proj", is_git_repo: true, branch: "main",
      dirty: true, dirty_files_count: 1, dirty_files: [{ status: "M", path: "app.py" }],
      last_commit: null,
      agent_board_files: [
        "SPEC.md",
        "screenshots/.gitkeep",
        "screenshots/.thumb.jpg",
        "screenshots/real.png",
      ],
    },
    {
      name: "inline-proj", path: "/w/inline-proj", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: ["QA_REPORT.md"],
    },
    {
      name: "dotfiles-only", path: "/w/dotfiles-only", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: ["screenshots/.gitkeep", ".hidden/cap.png", "screenshots/.DS_Store"],
    },
    {
      name: "empty-board", path: "/w/empty-board", is_git_repo: false, branch: null,
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const [richCard, inlineCard, dotfilesCard, emptyCard] = cards;

// 1. Nested dotfiles excluded BEFORE screenshot counting
const richDocsText = richCard.querySelector(".board-docs-panel").textContent;
const dotfilesDocsText = dotfilesCard.querySelector(".board-docs-panel").textContent;
const dotfilesHasScreenshotBadge = Boolean(
  dotfilesCard.querySelector(".board-screenshots-count")
);

// 2. Non-interactive whitespace & labels MUST bubble to card and open modal
richCard.querySelector(".workspace-ticket-sep").click();
const openedFromTicketSep =
  hq.state.projectModalOpen && hq.state.projectModalProject === "rich-proj";
hq.closeProjectOverviewModal({ restoreFocus: false });

richCard.querySelector(".workspace-ticket-stats").click();
const openedFromTicketRow =
  hq.state.projectModalOpen && hq.state.projectModalProject === "rich-proj";
hq.closeProjectOverviewModal({ restoreFocus: false });

emptyCard.querySelector(".board-files-row").click();
const openedFromEmptyBoardRow =
  hq.state.projectModalOpen && hq.state.projectModalProject === "empty-board";
hq.closeProjectOverviewModal({ restoreFocus: false });

emptyCard.querySelector(".panel-meta").click();
const openedFromNoneLabel =
  hq.state.projectModalOpen && hq.state.projectModalProject === "empty-board";
hq.closeProjectOverviewModal({ restoreFocus: false });

// 3. Interactive child controls (including child spans inside <summary>) MUST NOT open modal
const summaryLabelChild = richCard.querySelector(".board-files-summary").children[0];
summaryLabelChild.click();
const modalAfterSummaryChild = hq.state.projectModalOpen;

richCard.querySelector(".dirty-pill-btn").click();
const modalAfterDirtyBtn = hq.state.projectModalOpen;
richCard.querySelector(".workspace-dirty-panel").click();
const modalAfterDirtyPanel = hq.state.projectModalOpen;

richCard.querySelector(".board-doc-chip").click();
const modalAfterDisclosureChip = hq.state.projectModalOpen;

inlineCard.querySelector(".board-doc-chip").click();
const modalAfterInlineChip = hq.state.projectModalOpen;

richCard.querySelector(".workspace-ticket-blocked").click();
const modalAfterBlockedBtn = hq.state.projectModalOpen;
const bossFilterAfterBlocked = {
  project: hq.state.bossTicketProjectFilter,
  status: hq.state.bossTicketStatusFilter,
};

return {
  richDocsText,
  dotfilesDocsText,
  dotfilesHasScreenshotBadge,
  openedFromTicketSep,
  openedFromTicketRow,
  openedFromEmptyBoardRow,
  openedFromNoneLabel,
  modalAfterSummaryChild,
  modalAfterDirtyBtn,
  modalAfterDirtyPanel,
  modalAfterDisclosureChip,
  modalAfterInlineChip,
  modalAfterBlockedBtn,
  bossFilterAfterBlocked,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert "SPEC.md" in res["richDocsText"]
    assert "1 screenshot" in res["richDocsText"]
    assert "2 screenshots" not in res["richDocsText"]
    assert ".gitkeep" not in res["richDocsText"]
    assert ".thumb.jpg" not in res["richDocsText"]
    assert res["dotfilesDocsText"] == "None"
    assert res["dotfilesHasScreenshotBadge"] is False
    assert res["openedFromTicketSep"] is True
    assert res["openedFromTicketRow"] is True
    assert res["openedFromEmptyBoardRow"] is True
    assert res["openedFromNoneLabel"] is True
    assert res["modalAfterSummaryChild"] is False
    assert res["modalAfterDirtyBtn"] is False
    assert res["modalAfterDirtyPanel"] is False
    assert res["modalAfterDisclosureChip"] is False
    assert res["modalAfterInlineChip"] is False
    assert res["modalAfterBlockedBtn"] is False
    assert res["bossFilterAfterBlocked"] == {"project": "rich-proj", "status": "blocked"}


# ---------------------------------------------------------------------------
# GÖDEL Probe 6 (Cycle 2): Modal Error Lifecycle, Retry Races & Post-Poll Focus
# ---------------------------------------------------------------------------


def test_qa_cycle2_modal_error_lifecycle_races_and_post_poll_focus_restore(
    tmp_path: Path,
) -> None:
    """GÖDEL 6: Non-JSON 502 error cleanup, Retry race drop, reopen recovery, post-poll focus."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body = r"""
const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
  }
};

const workspacesFixture = {
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 2,
  dirty_projects: 0,
  projects: [
    {
      name: "proj-a", path: "/w/proj-a", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [], last_commit: null,
      agent_board_files: [],
    },
    {
      name: "proj-b", path: "/w/proj-b", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [], last_commit: null,
      agent_board_files: [],
    },
  ],
};

hq.renderWorkspaces(workspacesFixture);
const firstCardA = hq.els.workspacesBody.querySelectorAll(".workspace-card")[0];
const firstCardB = hq.els.workspacesBody.querySelectorAll(".workspace-card")[1];

let mode = "rich";
let rejectSlowRetry1 = null;

fetchMockImpl = async (url) => {
  if (mode === "rich") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "proj-a",
        description: "Healthy app description.",
        service: {
          service_name: "proj-a.service",
          active: true,
          port: 8787,
          lan_url: "http://192.168.1.50:8787/",
          local_url: "http://127.0.0.1:8787/",
        },
        git: {
          is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null,
        },
        tickets: {
          total: 2, open: 1, in_progress: 1, in_review: 0, blocked: 0, done: 0,
          active_crew: {
            crew_id: "Crew 1", ticket_key: "TKT-0053", stage: "qa_review", title: "QA",
          },
        },
        downloads: [
          {
            id: "extension-zip",
            label: "Chrome/Browser Extension (.zip)",
            kind: "extension_zip",
            filename: "proj-a-extension.zip",
            size_bytes: 2048,
            download_url: "/api/projects/proj-a/download/extension-zip",
          },
        ],
      }),
    };
  }
  if (mode === "html-502") {
    return {
      ok: false,
      status: 502,
      json: async () => {
        throw new SyntaxError("Unexpected token < in JSON");
      },
    };
  }
  if (mode === "retry-race-1") {
    mode = "retry-race-2";
    return new Promise((_resolve, reject) => {
      rejectSlowRetry1 = () => reject(new TypeError("Stale network reset"));
    });
  }
  if (mode === "retry-race-2") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "proj-a",
        description: "Recovered after double retry.",
        service: null,
        git: {
          is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null,
        },
        tickets: { total: 0, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
        downloads: [],
      }),
    };
  }
  return {
    ok: true,
    status: 200,
    json: async () => ({
      name: decodeURIComponent(url.split("/").pop()),
      description: "Fresh project B loaded.",
      service: null,
      git: { is_git_repo: false },
      tickets: { total: 0, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      downloads: [],
    }),
  };
};

// 1. Load rich modal, close it, then reopen under non-JSON 502 error
hq.openProjectOverviewModal("proj-a", firstCardA);
await flush();
const loadedHadCrew = !hq.els.projectModalCrewStrip.classList.contains("hidden");
const loadedHadOpenApp = !hq.els.projectModalOpenApp.classList.contains("hidden");
hq.closeProjectOverviewModal({ restoreFocus: false });

mode = "html-502";
hq.openProjectOverviewModal("proj-a", firstCardA);
await flush();

const errorBannerText = hq.els.projectModalError.textContent;
const bodyHiddenOn502 = hq.els.projectModalBody.classList.contains("hidden");
const openAppHiddenOn502 = hq.els.projectModalOpenApp.classList.contains("hidden");
const openAppHrefOn502 = hq.els.projectModalOpenApp.href;
const crewHiddenOn502 = hq.els.projectModalCrewStrip.classList.contains("hidden");
const staleBodyTextOn502 =
  hq.els.projectModalGitBody.textContent +
  hq.els.projectModalTicketsBody.textContent +
  hq.els.projectModalCrewStrip.textContent +
  hq.els.projectModalDownloadsBody.textContent;

// 2. Rapid Retry double-click: Retry #1 fails late, Retry #2 succeeds first -> must stay healthy
mode = "retry-race-1";
const retryBtn = hq.els.projectModalError.querySelector(".project-modal-retry-btn");
retryBtn.click();
retryBtn.click();
await flush();
rejectSlowRetry1();
await flush();

const bodyVisibleAfterRetryRace = !hq.els.projectModalBody.classList.contains("hidden");
const errorHiddenAfterRetryRace = hq.els.projectModalError.classList.contains("hidden");
const descAfterRetryRace = hq.els.projectModalDescription.textContent;

// 3. Error -> Escape close -> Reopen healthy proj-b restores body cleanly
mode = "html-502";
hq.closeProjectOverviewModal({ restoreFocus: false });
hq.openProjectOverviewModal("proj-a", firstCardA);
await flush();
const escListeners = docListeners.get("keydown") || [];
for (const fn of escListeners) fn({ key: "Escape", target: documentMock.body });
const closedByEscFromError = !hq.state.projectModalOpen;

mode = "healthy-b";
hq.openProjectOverviewModal("proj-b", firstCardB);
await flush();
const bodyVisibleOnReopenB = !hq.els.projectModalBody.classList.contains("hidden");
const errorHiddenOnReopenB = hq.els.projectModalError.classList.contains("hidden");
const titleOnReopenB = hq.els.projectModalTitle.textContent;

// 4. Background poll replaces card DOM nodes while modal is open -> Escape focuses NEW card
hq.renderWorkspaces(workspacesFixture);
const oldCardDisconnected = firstCardB.isConnected === false;
const newCardB = hq.els.workspacesBody.querySelectorAll(".workspace-card")[1];
const modalStillOpenAfterPoll = hq.state.projectModalOpen;
for (const fn of escListeners) fn({ key: "Escape", target: documentMock.body });
const focusRestoredToNewCardB = activeElementRef === newCardB;

return {
  loadedHadCrew,
  loadedHadOpenApp,
  errorBannerText,
  bodyHiddenOn502,
  openAppHiddenOn502,
  openAppHrefOn502,
  crewHiddenOn502,
  staleBodyTextOn502,
  bodyVisibleAfterRetryRace,
  errorHiddenAfterRetryRace,
  descAfterRetryRace,
  closedByEscFromError,
  bodyVisibleOnReopenB,
  errorHiddenOnReopenB,
  titleOnReopenB,
  oldCardDisconnected,
  modalStillOpenAfterPoll,
  focusRestoredToNewCardB,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert res["loadedHadCrew"] is True
    assert res["loadedHadOpenApp"] is True
    assert "HTTP 502" in res["errorBannerText"]
    assert res["bodyHiddenOn502"] is True
    assert res["openAppHiddenOn502"] is True
    assert res["openAppHrefOn502"] == ""
    assert res["crewHiddenOn502"] is True
    assert res["staleBodyTextOn502"] == ""
    assert res["bodyVisibleAfterRetryRace"] is True
    assert res["errorHiddenAfterRetryRace"] is True
    assert res["descAfterRetryRace"] == "Recovered after double retry."
    assert res["closedByEscFromError"] is True
    assert res["bodyVisibleOnReopenB"] is True
    assert res["errorHiddenOnReopenB"] is True
    assert res["titleOnReopenB"] == "proj-b"
    assert res["oldCardDisconnected"] is True
    assert res["modalStillOpenAfterPoll"] is True
    assert res["focusRestoredToNewCardB"] is True
