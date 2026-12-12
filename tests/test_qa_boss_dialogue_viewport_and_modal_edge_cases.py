"""Adversarial QA GÖDEL Check regression tests for TKT-0054 (Boss Chat Viewport & Expand Modal)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any


def _load_base_module() -> Any:
    base_path = Path(__file__).resolve().parent / "test_boss_dialogue_viewport_and_modal.py"
    spec = importlib.util.spec_from_file_location("_tkt0054_base", base_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_BASE = _load_base_module()
APP_JS_PATH: Path = _BASE.APP_JS_PATH
_VIEWPORT_HARNESS: str = _BASE._VIEWPORT_HARNESS
_run_node_harness = _BASE._run_node_harness


def _load_extended_app_snippet() -> str:
    """Return JS helper that loads app.js exposing extra navigation & modal internals."""
    return r"""
function loadExtendedApp(env, fetchImpl) {
  let src = fs.readFileSync(APP_JS_PATH, "utf8");
  const marker = "  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });";
  const idx = src.lastIndexOf(marker);
  assert.ok(idx !== -1, "Expected bootstrap marker in app.js");
  src =
    src.slice(0, idx) +
    "  globalThis.__hq = {\n" +
    "    state, els, setActiveTab, refreshDashboard, selectBossTicket,\n" +
    "    renderBossTicketDetail, jumpToBossTimelineEntry, openBossDialogueModal,\n" +
    "    closeBossDialogueModal, updateBossDialogueJumpLatest,\n" +
    "    navigateToTicketKey, navigateToBoardArtifact, setBossMobileView,\n" +
    "    snapshotScrollPositions, restoreScrollPositions,\n" +
    "    openProjectOverviewModal, closeProjectOverviewModal,\n" +
    "  };\n" +
    src.slice(idx);

  const ctx = {
    window: env.windowMock,
    document: env.documentMock,
    fetch: fetchImpl,
    URLSearchParams,
    console,
    setTimeout: env.windowMock.setTimeout,
    clearTimeout: env.windowMock.clearTimeout,
    setInterval: env.windowMock.setInterval,
    clearInterval: env.windowMock.clearInterval,
    requestAnimationFrame: env.windowMock.requestAnimationFrame,
    cancelAnimationFrame: env.windowMock.cancelAnimationFrame,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    Set,
    Map,
    RegExp,
    JSON,
    Error,
    Promise,
    encodeURIComponent,
    decodeURIComponent,
  };
  ctx.globalThis = ctx;
  vm.runInNewContext(src, ctx, { filename: "app.js" });
  return ctx.__hq;
}
"""


def test_qa_godel_navigate_to_ticket_key_from_open_expand_modal_closes_and_preserves_history() -> (
    None
):
    """GÖDEL Probe 1: Ticket-chip navigation from Expand modal must close modal & preserve URL.

    Real browsers restore both history.state AND location.hash on window.history.back().
    Clicking a TKT-XXXX chip inside #boss-dialogue-modal (unlisted ticket, 404 ticket,
    or self-reference) must close the modal with preserveNavigation: true — matching
    navigateToBoardArtifact — so closing does not pop #boss/TKT-XXXX back to #boss and
    not-found notices are never buried behind the modal backdrop.
    """
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportClientHeight: 360,
    modalClientHeight: 500,
    msgHeight: 120,
  });

  // Upgrade history mock to match real browser semantics: history.back() restores hash too
  const realStack = [{ state: null, hash: "#boss" }];
  let realIdx = 0;
  let realBackCount = 0;
  env.windowMock.location.hash = "#boss";
  env.windowMock.history = {
    get state() { return realStack[realIdx].state; },
    pushState(st, _title, url) {
      realStack.splice(realIdx + 1);
      const nextHash = url || env.windowMock.location.hash;
      realStack.push({ state: st, hash: nextHash });
      realIdx = realStack.length - 1;
      env.windowMock.location.hash = nextHash;
    },
    replaceState(st, _title, url) {
      const nextHash = url || realStack[realIdx].hash;
      realStack[realIdx] = { state: st, hash: nextHash };
      env.windowMock.location.hash = nextHash;
    },
    back() {
      realBackCount += 1;
      if (realIdx > 0) {
        realIdx -= 1;
        env.windowMock.location.hash = realStack[realIdx].hash;
        env.windowMock.dispatchEvent({ type: "popstate", state: realStack[realIdx].state });
      }
    },
  };

  const t1 = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Primary Ticket", description: "Desc 1",
    context: [
      {
        id: 101, role: "boss", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T10:00:00Z",
        content: "Related: TKT-0099, self TKT-0054, missing TKT-9999, and SPEC.md.",
      },
    ],
  };
  const t99 = {
    id: 99, ticket_key: "TKT-0099", project: "nostromo-hq", type: "bug",
    status: "done", title: "Unlisted Archived Ticket", description: "Archived",
    context: [
      {
        id: 991, role: "user", kind: "comment", artifact_path: null,
        created_at: "2026-12-12T11:00:00Z",
        content: "Archived ticket comment.",
      },
    ],
  };

  const hq = loadExtendedApp(env, async (url) => {
    const u = String(url);
    if (u.includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([t1]) };
    }
    if (u.includes("/api/tickets/TKT-0099")) {
      return { ok: true, status: 200, json: async () => t99 };
    }
    if (u.includes("/api/tickets/TKT-9999")) {
      return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
    }
    return { ok: true, status: 200, json: async () => t1 };
  });
  await flush();

  // 1a) Open Expand modal on TKT-0054, navigate to unlisted TKT-0099 via ticket chip
  env.byId.get("boss-dialogue-expand-btn").click();
  await hq.navigateToTicketKey("TKT-0099");
  await flush();
  const afterUnlistedJump = {
    modalOpen: hq.state.bossDialogueModalOpen,
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    selectedKey: env.byId.get("boss-ticket-key").textContent,
    hash: env.windowMock.location.hash,
    historyPushedFlag: hq.state.bossDialogueModalHistoryPushed,
    backCount: realBackCount,
  };

  // If modal was left open, closing it must NOT revert #boss/TKT-0099 back to #boss
  if (hq.state.bossDialogueModalOpen) {
    env.byId.get("boss-dialogue-modal-close").click();
  }
  const hashAfterAnyClose = env.windowMock.location.hash;

  // 1b) Open Expand modal, navigate to 404 TKT-9999 -> modal must close so error notice is visible
  env.byId.get("boss-dialogue-expand-btn").click();
  await hq.navigateToTicketKey("TKT-9999");
  await flush();
  const after404Jump = {
    modalOpen: hq.state.bossDialogueModalOpen,
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    noticeVisible: !env.byId.get("boss-tickets-notice").classList.contains("hidden"),
  };

  // 1c) Reset to TKT-0054, open modal, click self-reference TKT-0054 -> must close & keep hash
  await hq.selectBossTicket(1);
  await flush();
  env.windowMock.location.hash = "#boss";
  env.byId.get("boss-dialogue-expand-btn").click();
  await hq.navigateToTicketKey("TKT-0054");
  await flush();
  const afterSelfJump = {
    modalOpen: hq.state.bossDialogueModalOpen,
    hash: env.windowMock.location.hash,
    historyPushedFlag: hq.state.bossDialogueModalHistoryPushed,
  };

  // 1d) Control: artifact jump from open modal closes cleanly & preserves navigation
  env.byId.get("boss-dialogue-expand-btn").click();
  hq.navigateToBoardArtifact("SPEC.md", { project: "nostromo-hq" });
  const afterArtifactJump = {
    modalOpen: hq.state.bossDialogueModalOpen,
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
  };

  process.stdout.write(JSON.stringify({
    afterUnlistedJump,
    hashAfterAnyClose,
    after404Jump,
    afterSelfJump,
    afterArtifactJump,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterArtifactJump"] == {"modalOpen": False, "bodyLocked": False}
    assert res["afterUnlistedJump"]["selectedKey"] == "TKT-0099"
    assert res["afterUnlistedJump"]["modalOpen"] is False
    assert res["afterUnlistedJump"]["bodyLocked"] is False
    assert res["afterUnlistedJump"]["historyPushedFlag"] is False
    assert res["afterUnlistedJump"]["hash"] == "#boss/TKT-0099"
    assert res["hashAfterAnyClose"] == "#boss/TKT-0099"
    assert res["after404Jump"]["modalOpen"] is False
    assert res["after404Jump"]["bodyLocked"] is False
    assert res["afterSelfJump"]["modalOpen"] is False
    assert res["afterSelfJump"]["historyPushedFlag"] is False
    assert res["afterSelfJump"]["hash"] == "#boss/TKT-0054"


def test_qa_godel_exact_scroll_threshold_boundaries_and_subpixel_noise() -> None:
    """GÖDEL Probe 2: Exact 48/49px auto-follow, 80/81px jump pill, 5/6 limit, 1px noise, NaN."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  let entries = makeEntries(5);
  const makeTicket = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Boundary Probes", description: "Desc",
    context: entries.slice(),
  });

  const hq = loadExtendedApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket()]) };
    }
    return { ok: true, status: 200, json: async () => makeTicket() };
  });
  await flush();

  const vp = env.byId.get("boss-dialogue-viewport");
  const discBar = env.byId.get("boss-dialogue-disclosure-bar");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");

  // Exactly 5 entries -> disclosure bar hidden
  const at5Hidden = discBar.classList.contains("hidden");

  // Exactly 6 entries -> disclosure bar visible with "Earlier messages (1)"
  entries = makeEntries(6);
  await hq.refreshDashboard();
  await flush();
  const at6Text = discBar.classList.contains("hidden") ? null : discBar.children[0].textContent;

  // Expand to 12 entries for exact pixel threshold tests
  entries = makeEntries(12);
  hq.state.bossThreadExpanded[1] = true;
  await hq.refreshDashboard();
  await flush();

  const max12 = vp.scrollHeight - vp.clientHeight;

  // Jump-to-latest threshold: distanceFromBottom === 80 -> hidden; 81 -> visible
  vp.scrollTop = max12 - 80;
  vp.dispatchEvent({ type: "scroll" });
  const jumpHiddenAt80 = jumpBtn.classList.contains("hidden");

  vp.scrollTop = max12 - 81;
  vp.dispatchEvent({ type: "scroll" });
  const jumpVisibleAt81 = !jumpBtn.classList.contains("hidden");

  // Auto-follow threshold: distanceFromBottom === 49 -> preserves exact scrollTop on new message
  const topAt49 = max12 - 49;
  vp.scrollTop = topAt49;
  vp.dispatchEvent({ type: "scroll" });
  entries = [
    ...entries,
    {
      id: 901, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:40:00Z", content: "Boundary msg at 49px.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const scrollAfterPollAt49 = vp.scrollTop;

  // Auto-follow threshold: distanceFromBottom === 48 -> auto-follows to bottom on new message
  const max13 = vp.scrollHeight - vp.clientHeight;
  vp.scrollTop = max13 - 48;
  vp.dispatchEvent({ type: "scroll" });
  entries = [
    ...entries,
    {
      id: 902, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:41:00Z", content: "Boundary msg at 48px.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const max14 = vp.scrollHeight - vp.clientHeight;
  const followedAt48 = vp.scrollTop === max14;

  // 1px subpixel overflow noise (scrollHeight = clientHeight + 1) -> Jump pill stays hidden
  vp.clientHeight = 360;
  vp.scrollHeight = 361;
  vp.scrollTop = 0;
  hq.updateBossDialogueJumpLatest();
  const jumpHiddenOnSubpixelNoise = jumpBtn.classList.contains("hidden");

  // NaN / negative metrics resilience -> no crash, Jump pill hidden
  vp.clientHeight = Number.NaN;
  vp.scrollHeight = -10;
  vp.scrollTop = Number.NaN;
  hq.updateBossDialogueJumpLatest();
  const jumpHiddenOnNaN = jumpBtn.classList.contains("hidden");

  process.stdout.write(JSON.stringify({
    at5Hidden,
    at6Text,
    jumpHiddenAt80,
    jumpVisibleAt81,
    preservedAt49: scrollAfterPollAt49 === topAt49,
    followedAt48,
    jumpHiddenOnSubpixelNoise,
    jumpHiddenOnNaN,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res == {
        "at5Hidden": True,
        "at6Text": "Earlier messages (1)",
        "jumpHiddenAt80": True,
        "jumpVisibleAt81": True,
        "preservedAt49": True,
        "followedAt48": True,
        "jumpHiddenOnSubpixelNoise": True,
        "jumpHiddenOnNaN": True,
    }


def test_qa_godel_collapsed_default_view_live_poll_and_prepend_anchor() -> None:
    """GÖDEL Probe 3: Default collapsed view (5 of 15) live poll scrolled-up + prepend anchor."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  let entries = makeEntries(15);
  const makeTicket = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Collapsed Poll Anchor", description: "Desc",
    context: entries.slice(),
  });

  const hq = loadExtendedApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket()]) };
    }
    return { ok: true, status: 200, json: async () => makeTicket() };
  });
  await flush();

  const vp = env.byId.get("boss-dialogue-viewport");
  const discBar = env.byId.get("boss-dialogue-disclosure-bar");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");

  // Stay in DEFAULT collapsed view (bossThreadExpanded[1] falsy) and scroll up to 30px
  const initiallyCollapsed = !hq.state.bossThreadExpanded[1];
  const initialDiscLabel = discBar.children[0].textContent;
  vp.scrollTop = 30;
  vp.dispatchEvent({ type: "scroll" });

  // Live poll appends entry #16 while scrolled up in collapsed view
  entries = [
    ...entries,
    {
      id: 701, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:50:00Z", content: "Collapsed poll message 16.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterCollapsedPoll = {
    scrollTop: vp.scrollTop,
    discLabel: discBar.children[0].textContent,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
    renderedCount: env.byId.get("boss-dialogue-thread").children.length,
  };

  // Now click "Earlier messages (11)" from scrollTop = 30 -> anchor preserves reading position
  const heightBeforeExpand = vp.scrollHeight;
  discBar.children[0].click();
  const heightAfterExpand = vp.scrollHeight;
  const afterPrepend = {
    scrollTop: vp.scrollTop,
    expectedTop: 30 + (heightAfterExpand - heightBeforeExpand),
    renderedCount: env.byId.get("boss-dialogue-thread").children.length,
  };

  process.stdout.write(JSON.stringify({
    initiallyCollapsed,
    initialDiscLabel,
    afterCollapsedPoll,
    afterPrepend,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["initiallyCollapsed"] is True
    assert res["initialDiscLabel"] == "Earlier messages (10)"
    assert res["afterCollapsedPoll"] == {
        "scrollTop": 30,
        "discLabel": "Earlier messages (11)",
        "jumpVisible": True,
        "renderedCount": 5,
    }
    assert res["afterPrepend"]["renderedCount"] == 16
    assert res["afterPrepend"]["scrollTop"] == res["afterPrepend"]["expectedTop"]


def test_qa_godel_same_fingerprint_spotlight_and_mobile_hidden_detail_anchor() -> None:
    """GÖDEL Probe 4: Same-fingerprint spotlight jump + mobile 390x844 hidden-detail anchor."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  // Part A: Same-fingerprint spotlight jump (already in Full Timeline & expanded)
  const envA = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  const entries = makeEntries(12, { includeSystem: true });
  const ticketA = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "in_progress", title: "Same Fingerprint Spotlight", description: "Desc",
    context: entries,
  };
  const hqA = loadExtendedApp(envA, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticketA]) };
    }
    return { ok: true, status: 200, json: async () => ticketA };
  });
  await flush();

  hqA.state.bossDialogueMode = "all";
  hqA.state.bossThreadExpanded[1] = true;
  hqA.renderBossTicketDetail(ticketA);
  const vpA = envA.byId.get("boss-dialogue-viewport");
  vpA.scrollTop = 95;
  envA.clearScrollIntoViewCalls();

  // Trigger spotlight jump when fingerprint is ALREADY identical
  hqA.jumpToBossTimelineEntry(ticketA, { entry: entries[2], contextIndex: 2 });
  const maxScrollA = vpA.scrollHeight - vpA.clientHeight;
  const partA = {
    scrollIntoViewCount: envA.getScrollIntoViewCalls().length,
    targetKeyMatched: envA.getScrollIntoViewCalls()[0]?.key.includes("|103|"),
    notClobberedToBottom: vpA.scrollTop !== maxScrollA,
    highlighted: envA.byId.get("boss-dialogue-thread").children[2].classList.contains(
      "is-spotlight-target"
    ),
  };

  // Part B: Mobile 390x844 initial load in list view (detail hidden -> clientHeight 0)
  const envB = createBossViewportEnv({
    viewportWidth: 390,
    viewportHeight: 844,
    viewportClientHeight: 340,
    msgHeight: 120,
  });
  // Override viewport layout metrics to return 0 whenever mobile view is "list"
  const vpB = envB.byId.get("boss-dialogue-viewport");
  const panelB = envB.byId.get("boss-tickets-panel");
  const origClientH = Object.getOwnPropertyDescriptor(vpB, "clientHeight").get;
  const origScrollH = Object.getOwnPropertyDescriptor(vpB, "scrollHeight").get;
  Object.defineProperty(vpB, "clientHeight", {
    get() {
      if (panelB.dataset.mobileView === "list") return 0;
      return origClientH.call(this);
    },
  });
  Object.defineProperty(vpB, "scrollHeight", {
    get() {
      if (panelB.dataset.mobileView === "list") return 0;
      return origScrollH.call(this);
    },
  });

  const ticketB = {
    id: 2, ticket_key: "TKT-0055", project: "nostromo-hq", type: "feature",
    status: "open", title: "Mobile Hidden Detail", description: "Desc",
    context: makeEntries(10),
  };
  const hqB = loadExtendedApp(envB, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticketB]) };
    }
    return { ok: true, status: 200, json: async () => ticketB };
  });
  await flush();
  const deferredFlagWhileHidden = hqB.state.bossDialogueNeedsAnchorOnTabShow;

  // User drills down to detail on mobile -> anchors immediately to bottom
  hqB.setBossMobileView("detail", { ticketKey: "TKT-0055" });
  const partB = {
    deferredFlagWhileHidden,
    deferredFlagAfterShow: hqB.state.bossDialogueNeedsAnchorOnTabShow,
    scrollTop: vpB.scrollTop,
    maxScrollTop: vpB.scrollHeight - vpB.clientHeight,
    jumpHidden: envB.byId.get("boss-dialogue-jump-latest").classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({ partA, partB }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["partA"] == {
        "scrollIntoViewCount": 1,
        "targetKeyMatched": True,
        "notClobberedToBottom": True,
        "highlighted": True,
    }
    assert res["partB"]["deferredFlagWhileHidden"] is True
    assert res["partB"]["deferredFlagAfterShow"] is False
    assert res["partB"]["maxScrollTop"] > 0
    assert res["partB"]["scrollTop"] == res["partB"]["maxScrollTop"]
    assert res["partB"]["jumpHidden"] is True


def test_qa_godel_45_entry_stress_xss_unicode_dual_modal_and_minimal_stub_fallback() -> None:
    """GÖDEL Probe 5: 45-entry stress, XSS/Unicode escaping, unclamped modal, dual lock, stub."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportClientHeight: 414,
    modalClientHeight: 720,
    msgHeight: 120,
  });

  // Add minimal project overview modal nodes so we can test dual-modal body lock coexistence
  const projBd = env.documentMock.createElement("div");
  projBd.id = "project-overview-backdrop";
  projBd.className = "hidden";
  const projModal = env.documentMock.createElement("div");
  projModal.id = "project-overview-modal";
  projBd.appendChild(projModal);
  env.documentMock.body.appendChild(projBd);

  const longParagraph = Array.from({ length: 10 }, (_, k) => (
    `Line ${k + 1}: Long prose with emoji 🚀 and RTL مرحبا ` +
    `and <script>window.__xss=1</script> and <img src=x onerror=alert(1)>`
  )).join("\n");

  const stressEntries = Array.from({ length: 45 }, (_, i) => ({
    id: 1000 + i,
    role: i % 2 === 0 ? "boss" : "user",
    kind: "comment",
    artifact_path: null,
    created_at: `2026-12-12T08:${String(i).padStart(2, "0")}:00Z`,
    content: i === 44 ? longParagraph : `Entry #${i + 1}: <b>raw</b> 🚀 مرحبا`,
  }));

  const ticket = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "45-Entry Stress <script>alert(1)</script>", description: "Desc",
    context: stressEntries,
  };

  const hq = loadExtendedApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket]) };
    }
    return { ok: true, status: 200, json: async () => ticket };
  });
  await flush();

  const mainThread = env.byId.get("boss-dialogue-thread");
  const discBar = env.byId.get("boss-dialogue-disclosure-bar");
  const modalThread = env.byId.get("boss-dialogue-modal-thread");

  // Main viewport: shows latest 5, "Earlier messages (40)", clamps long prose, zero XSS elements
  const mainStats = {
    count: mainThread.children.length,
    discText: discBar.children[0].textContent,
    hasClampedMsg: mainThread.querySelectorAll(".md-clamped-msg").length > 0,
    scriptTagCount: mainThread.querySelectorAll("script").length,
    imgTagCount: mainThread.querySelectorAll("img").length,
  };

  // Open Expand modal: renders all 45 entries UNCLAMPED with zero XSS elements
  env.byId.get("boss-dialogue-expand-btn").click();
  const modalStats = {
    count: modalThread.children.length,
    clampedInModal: modalThread.querySelectorAll(".md-clamped-msg").length,
    scriptTagCount: modalThread.querySelectorAll("script").length,
    imgTagCount: modalThread.querySelectorAll("img").length,
    preservesLiteralScriptText: modalThread.textContent.includes("<script>window.__xss=1</script>"),
    preservesUnicode: (
      modalThread.textContent.includes("🚀") &&
      modalThread.textContent.includes("مرحبا")
    ),
  };

  // Dual-modal body lock: if projectModalOpen is also true, closing Boss modal keeps lock
  hq.state.projectModalOpen = true;
  hq.closeBossDialogueModal({ restoreFocus: false });
  const bodyStillLockedWithProjectModal = env.documentMock.body.classList.contains(
    "has-open-modal"
  );
  hq.closeProjectOverviewModal({ restoreFocus: false });
  const bodyUnlockedWhenBothClosed = !env.documentMock.body.classList.contains("has-open-modal");

  // Minimal DOM stub fallback: remove bossDialogueViewport reference -> degrades to thread cleanly
  hq.els.bossDialogueViewport = null;
  const threadEl = hq.els.bossDialogueThread;
  threadEl.scrollTop = 75;
  const snap = hq.snapshotScrollPositions();
  hq.renderBossTicketDetail(ticket);
  hq.restoreScrollPositions(snap);
  const minimalStubScrollPreserved = threadEl.scrollTop === 75;

  process.stdout.write(JSON.stringify({
    mainStats,
    modalStats,
    bodyStillLockedWithProjectModal,
    bodyUnlockedWhenBothClosed,
    minimalStubScrollPreserved,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["mainStats"] == {
        "count": 5,
        "discText": "Earlier messages (40)",
        "hasClampedMsg": True,
        "scriptTagCount": 0,
        "imgTagCount": 0,
    }
    assert res["modalStats"] == {
        "count": 45,
        "clampedInModal": 0,
        "scriptTagCount": 0,
        "imgTagCount": 0,
        "preservesLiteralScriptText": True,
        "preservesUnicode": True,
    }
    assert res["bodyStillLockedWithProjectModal"] is True
    assert res["bodyUnlockedWhenBothClosed"] is True
    assert res["minimalStubScrollPreserved"] is True


def test_qa_godel_mobile_list_mid_poll_and_tab_bounce_reanchor_invariant() -> None:
    """GÖDEL Probe 6: Mobile list tab-bounce & poll re-anchor; desktop keeps scroll."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  // Part A: Mobile 390x844 — detail -> list -> tab bounce -> live poll appends msg -> reopen same
  const envM = createBossViewportEnv({
    viewportWidth: 390,
    viewportHeight: 844,
    viewportClientHeight: 340,
    msgHeight: 120,
  });
  envM.windowMock.matchMedia = (query) => ({
    matches: String(query || "").includes("max-width: 767px"),
    addEventListener() {},
  });
  const vpM = envM.byId.get("boss-dialogue-viewport");
  const panelM = envM.byId.get("boss-tickets-panel");
  const origClientH = Object.getOwnPropertyDescriptor(vpM, "clientHeight").get;
  const origScrollH = Object.getOwnPropertyDescriptor(vpM, "scrollHeight").get;
  Object.defineProperty(vpM, "clientHeight", {
    get() {
      if (panelM.dataset.mobileView === "list") return 0;
      return origClientH.call(this);
    },
  });
  Object.defineProperty(vpM, "scrollHeight", {
    get() {
      if (panelM.dataset.mobileView === "list") return 0;
      return origScrollH.call(this);
    },
  });

  let entries = makeEntries(10);
  const makeTicket = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Mobile Tab Bounce & Poll", description: "Desc",
    context: entries.slice(),
  });
  const hqM = loadExtendedApp(envM, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket()]) };
    }
    return { ok: true, status: 200, json: async () => makeTicket() };
  });
  await flush();

  // Open detail on mobile -> scroll up -> return to list (simulate display:none scrollTop=0)
  await hqM.selectBossTicket(1, { openMobileDetail: true, ticketKey: "TKT-0054" });
  await flush();
  vpM.scrollTop = 40;
  hqM.setBossMobileView("list");
  vpM.scrollTop = 0;

  // Bounce away to Overview and back to Boss while still in mobile list view
  hqM.setActiveTab("overview", { updateHash: false });
  hqM.setActiveTab("boss", { updateHash: false });
  const flagAfterTabBounceInList = hqM.state.bossDialogueNeedsAnchorOnTabShow;

  // Live poll arrives while still hidden in mobile list view and appends entry #11
  entries = [
    ...entries,
    {
      id: 999, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T23:10:00Z", content: "Arrived while in mobile list view.",
    },
  ];
  await hqM.refreshDashboard();
  await flush();
  const flagAfterMidPollInList = hqM.state.bossDialogueNeedsAnchorOnTabShow;

  // Tap same ticket -> re-anchors to bottom including new entry #11
  await hqM.selectBossTicket(1, { openMobileDetail: true, ticketKey: "TKT-0054" });
  await flush();
  const maxAfterReopen = vpM.scrollHeight - vpM.clientHeight;
  const mobilePart = {
    flagAfterTabBounceInList,
    flagAfterMidPollInList,
    flagAfterReopen: hqM.state.bossDialogueNeedsAnchorOnTabShow,
    anchoredAtBottom: maxAfterReopen > 0 && vpM.scrollTop === maxAfterReopen,
    jumpHidden: envM.byId.get("boss-dialogue-jump-latest").classList.contains("hidden"),
  };

  // Part B: Desktop — scrolled-up reader bounces Overview -> Boss without losing reading offset
  const envD = createBossViewportEnv({
    viewportWidth: 1440,
    viewportHeight: 900,
    viewportClientHeight: 400,
    msgHeight: 120,
  });
  const ticketD = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Desktop Tab Bounce", description: "Desc",
    context: makeEntries(12),
  };
  const hqD = loadExtendedApp(envD, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticketD]) };
    }
    return { ok: true, status: 200, json: async () => ticketD };
  });
  await flush();

  const vpD = envD.byId.get("boss-dialogue-viewport");
  hqD.state.bossThreadExpanded[1] = true;
  hqD.renderBossTicketDetail(ticketD);
  vpD.scrollTop = 120;
  vpD.dispatchEvent({ type: "scroll" });
  hqD.setActiveTab("overview", { updateHash: false });
  hqD.setActiveTab("boss", { updateHash: false });
  const desktopPart = {
    needsAnchor: hqD.state.bossDialogueNeedsAnchorOnTabShow,
    scrollTopPreserved: vpD.scrollTop === 120,
    jumpStillVisible: !envD.byId.get("boss-dialogue-jump-latest").classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({ mobilePart, desktopPart }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["mobilePart"] == {
        "flagAfterTabBounceInList": True,
        "flagAfterMidPollInList": True,
        "flagAfterReopen": False,
        "anchoredAtBottom": True,
        "jumpHidden": True,
    }
    assert res["desktopPart"] == {
        "needsAnchor": False,
        "scrollTopPreserved": True,
        "jumpStillVisible": True,
    }


def test_qa_godel_modal_idempotency_and_disappearing_ticket_poll_cleanup() -> None:
    """GÖDEL Probe 7: Double-open history idempotency + disappearing ticket cleanup."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportClientHeight: 360,
    modalClientHeight: 500,
    msgHeight: 120,
  });

  const t1 = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Ticket One", description: "Desc 1",
    context: makeEntries(8),
  };
  const t2 = {
    id: 2, ticket_key: "TKT-0055", project: "nostromo-hq", type: "feature",
    status: "open", title: "Ticket Two Replacement", description: "Desc 2",
    context: makeEntries(8),
  };
  let currentTickets = [t1];

  const hq = loadExtendedApp(env, async (url) => {
    const u = String(url);
    if (u.includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard(currentTickets) };
    }
    if (u.includes("/api/tickets/2")) {
      return { ok: true, status: 200, json: async () => t2 };
    }
    return { ok: true, status: 200, json: async () => t1 };
  });
  await flush();

  // 7a) Double-open idempotency: opening modal twice pushes history ONLY once
  const statsBeforeDouble = env.getHistoryStats();
  hq.openBossDialogueModal(env.byId.get("boss-dialogue-expand-btn"));
  hq.openBossDialogueModal(env.byId.get("boss-dialogue-expand-btn"));
  const stackDeltaAfterDoubleOpen =
    env.getHistoryStats().pushStateCount - statsBeforeDouble.pushStateCount;
  const backCountBeforeClose = env.getHistoryStats().backCount;
  hq.closeBossDialogueModal({ restoreFocus: true });
  const doubleOpenClean = {
    stackDeltaAfterDoubleOpen,
    backDeltaOnSingleClose: env.getHistoryStats().backCount - backCountBeforeClose,
    modalOpen: hq.state.bossDialogueModalOpen,
    historyPushed: hq.state.bossDialogueModalHistoryPushed,
  };

  // 7b) Ticket disappears and another ticket replaces it during live poll while modal is open
  hq.openBossDialogueModal(env.byId.get("boss-dialogue-expand-btn"));
  const backBeforeReplacePoll = env.getHistoryStats().backCount;
  currentTickets = [t2];
  await hq.refreshDashboard();
  await flush();
  const afterReplacePoll = {
    modalOpen: hq.state.bossDialogueModalOpen,
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    selectedKey: env.byId.get("boss-ticket-key").textContent,
    backCallsDuringPoll: env.getHistoryStats().backCount - backBeforeReplacePoll,
    historyStateFlag: Boolean(
      env.windowMock.history.state && env.windowMock.history.state.__bossDialogueModal
    ),
  };

  // 7c) All tickets disappear (empty list) during live poll while modal is open
  hq.openBossDialogueModal(env.byId.get("boss-dialogue-expand-btn"));
  const backBeforeEmptyPoll = env.getHistoryStats().backCount;
  currentTickets = [];
  await hq.refreshDashboard();
  await flush();
  const afterEmptyPoll = {
    modalOpen: hq.state.bossDialogueModalOpen,
    modalTicketId: hq.state.bossDialogueModalTicketId,
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    emptyStateVisible: !env.byId.get("boss-dialogue-empty").classList.contains("hidden"),
    backCallsDuringPoll: env.getHistoryStats().backCount - backBeforeEmptyPoll,
    historyStateFlag: Boolean(
      env.windowMock.history.state && env.windowMock.history.state.__bossDialogueModal
    ),
  };

  process.stdout.write(JSON.stringify({
    doubleOpenClean,
    afterReplacePoll,
    afterEmptyPoll,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["doubleOpenClean"] == {
        "stackDeltaAfterDoubleOpen": 1,
        "backDeltaOnSingleClose": 1,
        "modalOpen": False,
        "historyPushed": False,
    }
    assert res["afterReplacePoll"] == {
        "modalOpen": False,
        "bodyLocked": False,
        "selectedKey": "TKT-0055",
        "backCallsDuringPoll": 0,
        "historyStateFlag": False,
    }
    assert res["afterEmptyPoll"] == {
        "modalOpen": False,
        "modalTicketId": None,
        "bodyLocked": False,
        "emptyStateVisible": True,
        "backCallsDuringPoll": 0,
        "historyStateFlag": False,
    }


def test_qa_godel_modal_poll_scroll_autofollow_and_same_mode_noop() -> None:
    """GÖDEL Probe 8: Modal scrolled-up vs bottom auto-follow on poll + same-mode click no-op."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + _load_extended_app_snippet()
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportClientHeight: 360,
    modalClientHeight: 480,
    msgHeight: 120,
  });
  let entries = makeEntries(14, { includeSystem: true });
  const makeTicket = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Modal Scroll Invariants", description: "Desc",
    context: entries.slice(),
  });

  const hq = loadExtendedApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket()]) };
    }
    return { ok: true, status: 200, json: async () => makeTicket() };
  });
  await flush();

  const modalBody = env.byId.get("boss-dialogue-modal-body");
  const modalThread = env.byId.get("boss-dialogue-modal-thread");
  const modalModeAll = env.byId.get("boss-dialogue-modal-mode-all");

  // Open modal -> starts at top (scrollTop = 0)
  env.byId.get("boss-dialogue-expand-btn").click();
  const initialModalTop = modalBody.scrollTop;

  // Switch to Full Timeline inside modal and scroll down to 220px
  modalModeAll.click();
  modalBody.scrollTop = 220;

  // Clicking the ALREADY-ACTIVE "Full Timeline" button must be a no-op (keep scrollTop = 220)
  modalModeAll.click();
  const topAfterSameModeClick = modalBody.scrollTop;

  // Live poll appends entry #15 while scrolled up in modal -> strictly preserves scrollTop = 220
  entries = [
    ...entries,
    {
      id: 801, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T23:15:00Z", content: "Modal poll msg while scrolled up.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterScrolledUpPoll = {
    scrollTop: modalBody.scrollTop,
    count: modalThread.children.length,
  };

  // Pin modal near bottom (distanceFromBottom = 30 <= 48) -> live poll appends #16 & auto-follows
  const max15 = modalBody.scrollHeight - modalBody.clientHeight;
  modalBody.scrollTop = max15 - 30;
  entries = [
    ...entries,
    {
      id: 802, role: "user", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T23:16:00Z", content: "Modal poll msg while pinned to bottom.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const max16 = modalBody.scrollHeight - modalBody.clientHeight;
  const afterPinnedBottomPoll = {
    scrollTop: modalBody.scrollTop,
    maxScrollTop: max16,
    followedToBottom: modalBody.scrollTop === max16 && max16 > max15,
    count: modalThread.children.length,
  };

  process.stdout.write(JSON.stringify({
    initialModalTop,
    topAfterSameModeClick,
    afterScrolledUpPoll,
    afterPinnedBottomPoll,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["initialModalTop"] == 0
    assert res["topAfterSameModeClick"] == 220
    assert res["afterScrolledUpPoll"] == {"scrollTop": 220, "count": 15}
    assert res["afterPinnedBottomPoll"]["followedToBottom"] is True
    assert res["afterPinnedBottomPoll"]["count"] == 16
