"""Frontend Node DOM tests for Boss dialogue viewport anchoring and expand modal."""

from __future__ import annotations

import json

from tests._boss_dialogue_viewport_harness import _VIEWPORT_HARNESS, _run_node_harness
from tests._static_bundle import materialized_app_js_path

APP_JS_PATH = materialized_app_js_path()


def test_auto_anchor_on_ticket_open_mode_switch_reply_submit_and_hidden_tab() -> None:
    """AC-2: Auto-anchor on ticket open, mode switch, reply submit, and hidden tab show."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  env.windowMock.location.hash = "#overview";
  const ticket1 = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Bounded Boss Chat Viewport", description: "Desc",
    context: makeEntries(12, { includeSystem: true }),
  };
  let nextPostId = 900;

  const hq = loadApp(env, async (url, opts) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket1]) };
    }
    if (String(url).endsWith("/dialogue") && opts && opts.method === "POST") {
      const body = JSON.parse(opts.body);
      nextPostId += 1;
      const entry = {
        id: nextPostId, role: body.role, kind: "comment", artifact_path: null,
        created_at: "2026-12-12T22:10:00Z", content: body.content,
      };
      ticket1.context = [...ticket1.context, entry];
      return { ok: true, status: 201, json: async () => entry };
    }
    return { ok: true, status: 200, json: async () => ({ ...ticket1 }) };
  });
  await flush();

  // Rendered while on Overview tab -> switching to Boss tab anchors to bottom immediately
  hq.setActiveTab("boss", { updateHash: false });
  await flush();
  const vp = env.byId.get("boss-dialogue-viewport");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");
  const afterTabShow = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  // Scroll up, then switch mode to Full Timeline -> auto-anchors to bottom
  vp.scrollTop = 20;
  vp.dispatchEvent({ type: "scroll" });
  const jumpVisibleAfterScrollUp = !jumpBtn.classList.contains("hidden");
  env.byId.get("boss-dialogue-mode-all").click();
  const afterModeSwitch = {
    mode: hq.state.bossDialogueMode,
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  // Scroll up, then submit a new reply -> appends & auto-anchors to bottom
  vp.scrollTop = 10;
  vp.dispatchEvent({ type: "scroll" });
  env.byId.get("boss-dialogue-input").value = "Confirmed compact viewport behavior.";
  env.byId.get("boss-dialogue-form").dispatchEvent({ type: "submit" });
  await flush();
  const afterSubmit = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
    lastMsgText: env.byId.get("boss-dialogue-thread").children.slice(-1)[0].textContent,
  };

  process.stdout.write(JSON.stringify({
    afterTabShow,
    jumpVisibleAfterScrollUp,
    afterModeSwitch,
    afterSubmit,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterTabShow"]["maxScrollTop"] > 0
    assert res["afterTabShow"]["scrollTop"] == res["afterTabShow"]["maxScrollTop"]
    assert res["afterTabShow"]["jumpHidden"] is True
    assert res["jumpVisibleAfterScrollUp"] is True
    assert res["afterModeSwitch"]["mode"] == "all"
    assert res["afterModeSwitch"]["scrollTop"] == res["afterModeSwitch"]["maxScrollTop"]
    assert res["afterModeSwitch"]["jumpHidden"] is True
    assert res["afterSubmit"]["scrollTop"] == res["afterSubmit"]["maxScrollTop"]
    assert res["afterSubmit"]["jumpHidden"] is True
    assert "Confirmed compact viewport behavior." in res["afterSubmit"]["lastMsgText"]


def test_live_poll_scroll_preservation_scrolled_up_vs_pinned_bottom() -> None:
    """AC-2 & GÖDEL 1: Poll preserves scrollTop when scrolled up; auto-follows when pinned."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  let entries = makeEntries(12);
  const makeTicket = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Live Poll Scroll", description: "Desc",
    context: entries.slice(),
  });

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket()]) };
    }
    return { ok: true, status: 200, json: async () => makeTicket() };
  });
  await flush();
  hq.state.bossThreadExpanded[1] = true;
  hq.renderBossTicketDetail(hq.state.selectedBossTicketDetail);

  const vp = env.byId.get("boss-dialogue-viewport");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");

  // 1) User scrolls up to read older history (scrollTop = 180)
  vp.scrollTop = 180;
  vp.dispatchEvent({ type: "scroll" });
  const jumpBeforePoll = !jumpBtn.classList.contains("hidden");

  // Poll 1: unchanged content -> exact scrollTop preserved
  await hq.refreshDashboard();
  await flush();
  const afterUnchangedPoll = {
    scrollTop: vp.scrollTop,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
  };

  // Poll 2: new message arrives while scrolled up -> NO scroll jump, Jump to latest stays visible!
  entries = [
    ...entries,
    {
      id: 501, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:15:00Z", content: "Fresh poll message 1",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterNewMsgScrolledUp = {
    scrollTop: vp.scrollTop,
    count: env.byId.get("boss-dialogue-thread").children.length,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
  };

  // Poll 3: user scrolled all the way to scrollTop = 0 -> new message MUST NOT jump to bottom!
  vp.scrollTop = 0;
  vp.dispatchEvent({ type: "scroll" });
  entries = [
    ...entries,
    {
      id: 502, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:16:00Z", content: "Fresh poll message 2",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterNewMsgAtZero = {
    scrollTop: vp.scrollTop,
    count: env.byId.get("boss-dialogue-thread").children.length,
    jumpVisible: !jumpBtn.classList.contains("hidden"),
  };

  // Poll 4: user scrolls within 30px of bottom (<= 48px threshold) -> auto-follows new message!
  const maxBeforePin = vp.scrollHeight - vp.clientHeight;
  vp.scrollTop = maxBeforePin - 30;
  vp.dispatchEvent({ type: "scroll" });
  entries = [
    ...entries,
    {
      id: 503, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:17:00Z", content: "Fresh poll message 3",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterNewMsgPinned = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    count: env.byId.get("boss-dialogue-thread").children.length,
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({
    jumpBeforePoll,
    afterUnchangedPoll,
    afterNewMsgScrolledUp,
    afterNewMsgAtZero,
    afterNewMsgPinned,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["jumpBeforePoll"] is True
    assert res["afterUnchangedPoll"] == {"scrollTop": 180, "jumpVisible": True}
    assert res["afterNewMsgScrolledUp"] == {"scrollTop": 180, "count": 13, "jumpVisible": True}
    assert res["afterNewMsgAtZero"] == {"scrollTop": 0, "count": 14, "jumpVisible": True}
    assert res["afterNewMsgPinned"]["count"] == 15
    assert res["afterNewMsgPinned"]["scrollTop"] == res["afterNewMsgPinned"]["maxScrollTop"]
    assert res["afterNewMsgPinned"]["jumpHidden"] is True


def test_earlier_messages_anchor_jump_latest_and_empty_short_threads() -> None:
    """AC-2 & GÖDEL 4: Earlier messages anchor preservation, Jump to latest, empty/short."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  const ticketLong = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Long Thread", description: "Desc",
    context: makeEntries(15),
  };
  const ticketShort = {
    id: 2, ticket_key: "TKT-0055", project: "nostromo-hq", type: "task",
    status: "open", title: "Short Thread", description: "Desc",
    context: makeEntries(2),
  };
  const ticketEmpty = {
    id: 3, ticket_key: "TKT-0056", project: "nostromo-hq", type: "task",
    status: "open", title: "Empty Thread", description: "Desc",
    context: [],
  };
  const byTicketId = { "1": ticketLong, "2": ticketShort, "3": ticketEmpty };

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      const tickets = [ticketLong, ticketShort, ticketEmpty];
      return { ok: true, status: 200, json: async () => makeDashboard(tickets) };
    }
    const m = /\/api\/tickets\/(\d+)/.exec(String(url));
    return { ok: true, status: 200, json: async () => byTicketId[m[1]] };
  });
  await flush();

  const vp = env.byId.get("boss-dialogue-viewport");
  const discBar = env.byId.get("boss-dialogue-disclosure-bar");
  const thread = env.byId.get("boss-dialogue-thread");
  const jumpBtn = env.byId.get("boss-dialogue-jump-latest");

  // Default collapsed view on 15-message ticket: single compact "Earlier messages (10)" button
  const discChildrenBefore = discBar.children.map((c) => ({
    tag: c.tagName,
    text: c.textContent,
    expanded: c.getAttribute("aria-expanded"),
  }));
  const countBefore = thread.children.length;

  // Scroll to top of collapsed view (scrollTop = 25), then click Earlier messages (10)
  vp.scrollTop = 25;
  const scrollHeightBefore = vp.scrollHeight;
  discBar.children[0].click();
  const scrollHeightAfter = vp.scrollHeight;
  const expectedAnchoredTop = 25 + (scrollHeightAfter - scrollHeightBefore);
  const afterExpand = {
    count: thread.children.length,
    buttonText: discBar.children[0].textContent,
    ariaExpanded: discBar.children[0].getAttribute("aria-expanded"),
    scrollTop: vp.scrollTop,
    expectedAnchoredTop,
  };

  // Scroll up (> 80px) -> Jump to latest visible; click -> smoothly scrolls to bottom & hides
  vp.scrollTop = 40;
  vp.dispatchEvent({ type: "scroll" });
  const jumpVisibleUp = !jumpBtn.classList.contains("hidden");
  jumpBtn.click();
  const afterJumpClick = {
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: jumpBtn.classList.contains("hidden"),
    scrollToCallCount: env.getViewportScrollToCalls().length,
  };

  // Collapse back via "Show latest 5"
  discBar.children[0].click();
  const afterCollapse = {
    count: thread.children.length,
    buttonText: discBar.children[0].textContent,
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
  };

  // Switch to short (2 messages, no overflow) -> both controls hidden
  await hq.selectBossTicket(2);
  await flush();
  const shortState = {
    count: thread.children.length,
    discHidden: discBar.classList.contains("hidden"),
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  // Switch to empty (0 messages) -> both controls hidden
  await hq.selectBossTicket(3);
  await flush();
  const emptyState = {
    discHidden: discBar.classList.contains("hidden"),
    jumpHidden: jumpBtn.classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({
    discChildrenBefore,
    countBefore,
    afterExpand,
    jumpVisibleUp,
    afterJumpClick,
    afterCollapse,
    shortState,
    emptyState,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["countBefore"] == 5
    assert res["discChildrenBefore"] == [
        {"tag": "BUTTON", "text": "Earlier messages (10)", "expanded": "false"}
    ]
    assert res["afterExpand"]["count"] == 15
    assert res["afterExpand"]["buttonText"] == "Show latest 5"
    assert res["afterExpand"]["ariaExpanded"] == "true"
    assert res["afterExpand"]["scrollTop"] == res["afterExpand"]["expectedAnchoredTop"]
    assert res["jumpVisibleUp"] is True
    assert res["afterJumpClick"]["scrollToCallCount"] == 1
    assert res["afterJumpClick"]["scrollTop"] == res["afterJumpClick"]["maxScrollTop"]
    assert res["afterJumpClick"]["jumpHidden"] is True
    assert res["afterCollapse"]["count"] == 5
    assert res["afterCollapse"]["buttonText"] == "Earlier messages (10)"
    assert res["afterCollapse"]["scrollTop"] == res["afterCollapse"]["maxScrollTop"]
    assert res["shortState"] == {"count": 2, "discHidden": True, "jumpHidden": True}
    assert res["emptyState"] == {"discHidden": True, "jumpHidden": True}


def test_fix_loop_spotlight_expands_hidden_entry_without_bottom_override() -> None:
    """GÖDEL Probe 3: Spotlight jump expands hidden older entry & scrolls it without bottom jump."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({ viewportClientHeight: 360, msgHeight: 120 });
  const entries = makeEntries(15, { includeSystem: true });
  const ticket = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "in_progress", title: "Fix Loop Spotlight", description: "Desc",
    context: entries,
  };

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket]) };
    }
    return { ok: true, status: 200, json: async () => ticket };
  });
  await flush();

  const vp = env.byId.get("boss-dialogue-viewport");
  // Set viewport scrollTop to a known mid value and clear scrollIntoView log
  vp.scrollTop = 100;
  env.clearScrollIntoViewCalls();

  // Jump to older QA report at contextIndex 2 (hidden behind Earlier messages)
  hq.jumpToBossTimelineEntry(ticket, { entry: entries[2], contextIndex: 2 });

  const thread = env.byId.get("boss-dialogue-thread");
  const targetLi = thread.children[2];
  const maxScrollAfter = vp.scrollHeight - vp.clientHeight;

  process.stdout.write(JSON.stringify({
    mode: hq.state.bossDialogueMode,
    expanded: Boolean(hq.state.bossThreadExpanded[1]),
    renderedCount: thread.children.length,
    targetHighlighted: targetLi.classList.contains("is-spotlight-target"),
    scrollIntoViewCalls: env.getScrollIntoViewCalls(),
    didNotClobberToBottom: vp.scrollTop !== maxScrollAfter,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["mode"] == "all"
    assert res["expanded"] is True
    assert res["renderedCount"] == 15
    assert res["targetHighlighted"] is True
    assert len(res["scrollIntoViewCalls"]) == 1
    assert "|103|" in res["scrollIntoViewCalls"][0]["key"]
    assert res["didNotClobberToBottom"] is True


def test_expand_modal_lifecycle_poll_sync_history_and_ticket_switch_race() -> None:
    """AC-3 & GÖDEL 2: Expand modal open/switch/poll-sync/close & ticket switch race."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportClientHeight: 360,
    modalClientHeight: 500,
    msgHeight: 120,
  });
  let ticket1Entries = makeEntries(12, { includeSystem: true });
  const ticket2 = {
    id: 2, ticket_key: "TKT-0099", project: "nostromo-hq", type: "bug",
    status: "open", title: "Second Ticket Clean Switch", description: "Desc 2",
    context: makeEntries(3),
  };
  let holdTicket1 = null;

  const makeTicket1 = () => ({
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "First Ticket Deep Reader", description: "Desc 1",
    context: ticket1Entries.slice(),
  });

  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([makeTicket1(), ticket2]) };
    }
    if (String(url).includes("/api/tickets/1")) {
      if (holdTicket1 === "ARM") {
        return await new Promise((resolve) => {
          holdTicket1 = () => resolve({ ok: true, status: 200, json: async () => makeTicket1() });
        });
      }
      return { ok: true, status: 200, json: async () => makeTicket1() };
    }
    return { ok: true, status: 200, json: async () => ticket2 };
  });
  await flush();

  const expandBtn = env.byId.get("boss-dialogue-expand-btn");
  const backdrop = env.byId.get("boss-dialogue-modal-backdrop");
  const closeBtn = env.byId.get("boss-dialogue-modal-close");
  const modalBody = env.byId.get("boss-dialogue-modal-body");
  const modalThread = env.byId.get("boss-dialogue-modal-thread");

  // 1) Open Expand modal -> shows all Author Dialogue entries, pushes history, locks body
  expandBtn.click();
  const afterOpen = {
    open: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    key: env.byId.get("boss-dialogue-modal-key").textContent,
    title: env.byId.get("boss-dialogue-modal-title").textContent,
    count: modalThread.children.length,
    focusedId: env.getActiveElement() && env.getActiveElement().id,
    history: env.getHistoryStats(),
  };

  // 2) Switch mode inside modal to Full Timeline -> renders all 12 entries & syncs main view
  env.byId.get("boss-dialogue-modal-mode-all").click();
  const afterModalModeAll = {
    mode: hq.state.bossDialogueMode,
    modalCount: modalThread.children.length,
    mainAllActive: env.byId.get("boss-dialogue-mode-all").classList.contains("is-active"),
    modalAllActive: env.byId.get("boss-dialogue-modal-mode-all").classList.contains("is-active"),
  };

  // 3) Scroll modal down & live poll with new message -> preserves scrollTop & no history push
  modalBody.scrollTop = 320;
  ticket1Entries = [
    ...ticket1Entries,
    {
      id: 777, role: "boss", kind: "comment", artifact_path: null,
      created_at: "2026-12-12T22:25:00Z", content: "Live poll entry inside modal.",
    },
  ];
  await hq.refreshDashboard();
  await flush();
  const afterModalPoll = {
    modalCount: modalThread.children.length,
    modalScrollTop: modalBody.scrollTop,
    pushCountAfterPoll: env.getHistoryStats().pushStateCount,
  };

  // 4) Close via Escape -> restores focus to Expand button & unlocks body
  env.documentMock.dispatchEvent({ type: "keydown", key: "Escape" });
  const afterEscClose = {
    open: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    focusedId: env.getActiveElement() && env.getActiveElement().id,
  };

  // 5) Reopen & close via backdrop click
  expandBtn.click();
  backdrop.dispatchEvent({ type: "click", target: backdrop });
  const closedByBackdrop =
    !hq.state.bossDialogueModalOpen &&
    env.getActiveElement().id === "boss-dialogue-expand-btn";

  // 6) Reopen & close via close × button
  expandBtn.click();
  closeBtn.click();
  const closedByButton =
    !hq.state.bossDialogueModalOpen &&
    env.getActiveElement().id === "boss-dialogue-expand-btn";

  // 7) Reopen & close via browser/Android popstate Back gesture
  expandBtn.click();
  const backCountBeforePop = env.getHistoryStats().backCount;
  env.simulateBrowserBack();
  const afterPopstate = {
    open: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    focusedId: env.getActiveElement() && env.getActiveElement().id,
    noExtraHistoryBack: env.getHistoryStats().backCount === backCountBeforePop,
  };

  // 8) GÖDEL Probe 2: Open modal on Ticket 1, arm slow poll, switch to Ticket 2, resolve stale poll
  expandBtn.click();
  holdTicket1 = "ARM";
  const stalePollPromise = hq.selectBossTicket(1);
  await flush();
  await hq.selectBossTicket(2);
  await flush();
  holdTicket1();
  await stalePollPromise;
  await flush();
  const afterTicketSwitchRace = {
    modalOpen: hq.state.bossDialogueModalOpen,
    backdropHidden: backdrop.classList.contains("hidden"),
    bodyLocked: env.documentMock.body.classList.contains("has-open-modal"),
    selectedTicketId: hq.state.selectedBossTicketId,
    renderedKey: env.byId.get("boss-ticket-key").textContent,
    renderedTitle: env.byId.get("boss-ticket-title").textContent,
  };

  process.stdout.write(JSON.stringify({
    afterOpen,
    afterModalModeAll,
    afterModalPoll,
    afterEscClose,
    closedByBackdrop,
    closedByButton,
    afterPopstate,
    afterTicketSwitchRace,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["afterOpen"]["open"] is True
    assert res["afterOpen"]["backdropHidden"] is False
    assert res["afterOpen"]["bodyLocked"] is True
    assert res["afterOpen"]["key"] == "TKT-0054"
    assert res["afterOpen"]["title"] == "First Ticket Deep Reader"
    assert res["afterOpen"]["count"] == 8
    assert res["afterOpen"]["focusedId"] == "boss-dialogue-modal-close"
    assert res["afterOpen"]["history"]["pushStateCount"] == 1
    assert res["afterOpen"]["history"]["currentState"] == {"__bossDialogueModal": True}

    assert res["afterModalModeAll"] == {
        "mode": "all",
        "modalCount": 12,
        "mainAllActive": True,
        "modalAllActive": True,
    }
    assert res["afterModalPoll"] == {
        "modalCount": 13,
        "modalScrollTop": 320,
        "pushCountAfterPoll": 1,
    }
    assert res["afterEscClose"] == {
        "open": False,
        "backdropHidden": True,
        "bodyLocked": False,
        "focusedId": "boss-dialogue-expand-btn",
    }
    assert res["closedByBackdrop"] is True
    assert res["closedByButton"] is True
    assert res["afterPopstate"] == {
        "open": False,
        "backdropHidden": True,
        "bodyLocked": False,
        "focusedId": "boss-dialogue-expand-btn",
        "noExtraHistoryBack": True,
    }
    assert res["afterTicketSwitchRace"] == {
        "modalOpen": False,
        "backdropHidden": True,
        "bodyLocked": False,
        "selectedTicketId": 2,
        "renderedKey": "TKT-0099",
        "renderedTitle": "Second Ticket Clean Switch",
    }


def test_mobile_return_to_list_and_reopen_same_ticket_reanchors_viewport() -> None:
    """Leaving mobile detail to list sets re-anchor flag so reopening same ticket re-anchors."""
    script = (
        f"const APP_JS_PATH = {json.dumps(str(APP_JS_PATH))};\n"
        + _VIEWPORT_HARNESS
        + r"""
(async () => {
  const env = createBossViewportEnv({
    viewportWidth: 390,
    viewportHeight: 844,
    viewportClientHeight: 340,
    msgHeight: 120,
  });
  env.windowMock.matchMedia = (query) => ({
    matches: String(query || "").includes("max-width: 767px"),
    addEventListener() {},
  });
  const vp = env.byId.get("boss-dialogue-viewport");
  const panel = env.byId.get("boss-tickets-panel");
  const origClientH = Object.getOwnPropertyDescriptor(vp, "clientHeight").get;
  const origScrollH = Object.getOwnPropertyDescriptor(vp, "scrollHeight").get;
  Object.defineProperty(vp, "clientHeight", {
    get() {
      if (panel.dataset.mobileView === "list") return 0;
      return origClientH.call(this);
    },
  });
  Object.defineProperty(vp, "scrollHeight", {
    get() {
      if (panel.dataset.mobileView === "list") return 0;
      return origScrollH.call(this);
    },
  });

  const ticket = {
    id: 1, ticket_key: "TKT-0054", project: "nostromo-hq", type: "feature",
    status: "open", title: "Mobile Re-anchor", description: "Desc",
    context: makeEntries(10),
  };
  const hq = loadApp(env, async (url) => {
    if (String(url).includes("/api/dashboard")) {
      return { ok: true, status: 200, json: async () => makeDashboard([ticket]) };
    }
    return { ok: true, status: 200, json: async () => ticket };
  });
  await flush();

  // Drill into detail on mobile -> anchors to bottom
  await hq.selectBossTicket(1, { openMobileDetail: true, ticketKey: "TKT-0054" });
  await flush();
  const maxScroll = vp.scrollHeight - vp.clientHeight;
  const anchoredFirstOpen = vp.scrollTop === maxScroll && maxScroll > 0;

  // Open Expand modal, then return to list -> closes modal & marks re-anchor needed;
  // simulate browser CSS display:none resetting scrollTop to 0.
  env.byId.get("boss-dialogue-expand-btn").click();
  hq.setBossMobileView("list");
  vp.scrollTop = 0;
  const afterBackToList = {
    modalOpen: hq.state.bossDialogueModalOpen,
    needsAnchor: hq.state.bossDialogueNeedsAnchorOnTabShow,
  };

  // Re-open the same ticket on mobile -> re-anchors to latest message
  await hq.selectBossTicket(1, { openMobileDetail: true, ticketKey: "TKT-0054" });
  await flush();
  const afterReopenSameTicket = {
    needsAnchor: hq.state.bossDialogueNeedsAnchorOnTabShow,
    scrollTop: vp.scrollTop,
    maxScrollTop: vp.scrollHeight - vp.clientHeight,
    jumpHidden: env.byId.get("boss-dialogue-jump-latest").classList.contains("hidden"),
  };

  process.stdout.write(JSON.stringify({
    anchoredFirstOpen,
    afterBackToList,
    afterReopenSameTicket,
  }));
})();
"""
    )
    res = _run_node_harness(script)
    assert res["anchoredFirstOpen"] is True
    assert res["afterBackToList"] == {"modalOpen": False, "needsAnchor": True}
    assert res["afterReopenSameTicket"]["needsAnchor"] is False
    assert res["afterReopenSameTicket"]["maxScrollTop"] > 0
    assert res["afterReopenSameTicket"]["scrollTop"] == res["afterReopenSameTicket"]["maxScrollTop"]
    assert res["afterReopenSameTicket"]["jumpHidden"] is True
