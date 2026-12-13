  /* ========================================================================
     Uber Agent IDE Live Mirror & 1-Click Continue (TKT-0113)
     ======================================================================== */

  const UBER_IDE_POLL_MS = 3000;
  const UBER_MODE_STORAGE_KEY = "nostromo_uber_drawer_mode";

  const ideMirrorState = {
    mode: "chat", // "chat" | "ide"
    userSelectedMode: false,
    selectedConversationId: null,
    payload: null,
    loading: false,
    handoffBusy: false,
    fetchInFlight: false,
    fetchSeq: 0,
    pollTimerId: null,
    pinnedToBottom: true,
    expandedStepIds: new Set(),
    lastThreadSignature: "",
    bound: false,
  };

  function getIdeMirrorDom() {
    return {
      switcher: document.getElementById("uber-mode-switcher"),
      tabChat: document.getElementById("uber-mode-tab-chat"),
      tabIde: document.getElementById("uber-mode-tab-ide"),
      liveDot: document.getElementById("uber-ide-live-dot"),
      chatThreadWrap: document.getElementById("uber-chat-thread-wrap"),
      composerDock: document.getElementById("uber-composer-dock"),
      idePane: document.getElementById("uber-ide-pane"),
      ideSessionTitle: document.getElementById("uber-ide-session-title"),
      ideSessionSelect: document.getElementById("uber-ide-session-select"),
      ideStatusMeta: document.getElementById("uber-ide-status-meta"),
      ideActivityBar: document.getElementById("uber-ide-activity-bar"),
      ideActivityText: document.getElementById("uber-ide-activity-text"),
      ideThread: document.getElementById("uber-ide-thread"),
      ideScrollBottomBtn: document.getElementById("uber-ide-scroll-bottom-btn"),
      ideActionDock: document.getElementById("uber-ide-action-dock"),
      ideHandoffBtn: document.getElementById("uber-ide-handoff-btn"),
    };
  }

  function isUberIdeModeActive() {
    return ideMirrorState.mode === "ide";
  }

  function stopUberIdePolling() {
    if (ideMirrorState.pollTimerId !== null) {
      clearInterval(ideMirrorState.pollTimerId);
      ideMirrorState.pollTimerId = null;
    }
  }

  function syncUberIdePolling() {
    const dom = getIdeMirrorDom();
    if (!dom.switcher || !state.uberAgent.open || ideMirrorState.mode !== "ide") {
      stopUberIdePolling();
      return;
    }
    if (ideMirrorState.pollTimerId === null) {
      ideMirrorState.pollTimerId = setInterval(() => {
        if (!state.uberAgent.open || ideMirrorState.mode !== "ide") {
          stopUberIdePolling();
          return;
        }
        void fetchUberIdeLiveSession({ silent: true });
      }, UBER_IDE_POLL_MS);
    }
  }

  function isIdePaneVisible() {
    const dom = getIdeMirrorDom();
    if (!dom.idePane || !dom.ideThread || !state.uberAgent.open) {
      return false;
    }
    return !(dom.idePane.classList && dom.idePane.classList.contains("hidden"));
  }

  function isIdeThreadPinnedToBottom() {
    const dom = getIdeMirrorDom();
    const thread = dom.ideThread;
    if (!thread) {
      return true;
    }
    const scrollHeight = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    const clientHeight = typeof thread.clientHeight === "number" ? thread.clientHeight : 0;
    const scrollTop = typeof thread.scrollTop === "number" ? thread.scrollTop : 0;
    if (scrollHeight <= clientHeight + 8) {
      return true;
    }
    return scrollHeight - scrollTop - clientHeight <= 48;
  }

  function updateIdeScrollBottomButton() {
    const dom = getIdeMirrorDom();
    if (!dom.ideThread || !dom.ideScrollBottomBtn || !isIdePaneVisible()) {
      return;
    }
    const scrollHeight =
      typeof dom.ideThread.scrollHeight === "number" ? dom.ideThread.scrollHeight : 0;
    const clientHeight =
      typeof dom.ideThread.clientHeight === "number" ? dom.ideThread.clientHeight : 0;
    const isOverflowing = scrollHeight > clientHeight + 48;
    const pinned = isIdeThreadPinnedToBottom();
    ideMirrorState.pinnedToBottom = pinned;
    dom.ideScrollBottomBtn.classList.toggle("hidden", !isOverflowing || pinned);
  }

  function scrollIdeThreadToBottom({ smooth = false } = {}) {
    const dom = getIdeMirrorDom();
    const thread = dom.ideThread;
    if (!thread || !isIdePaneVisible()) {
      return;
    }
    const targetTop = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    if (smooth && typeof thread.scrollTo === "function") {
      thread.scrollTo({ top: targetTop, behavior: getScrollBehavior() });
    } else {
      thread.scrollTop = targetTop;
    }
    ideMirrorState.pinnedToBottom = true;
    updateIdeScrollBottomButton();
  }

  function updateIdeHandoffButton() {
    const dom = getIdeMirrorDom();
    if (!dom.ideHandoffBtn) {
      return;
    }
    const payload = ideMirrorState.payload;
    const hasReadableSession = Boolean(
      payload &&
        payload.available &&
        payload.conversation_id &&
        Array.isArray(payload.messages) &&
        payload.messages.length > 0
    );
    const isSessionSwitchPending = Boolean(
      ideMirrorState.selectedConversationId &&
        payload &&
        payload.conversation_id &&
        payload.conversation_id !== ideMirrorState.selectedConversationId
    );
    const uberRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    dom.ideHandoffBtn.disabled =
      ideMirrorState.handoffBusy || isSessionSwitchPending || !hasReadableSession;
    dom.ideHandoffBtn.textContent = ideMirrorState.handoffBusy
      ? "Handing off…"
      : "Continue in Uber Chat →";
    const tooltip = ideMirrorState.handoffBusy
      ? "Importing recent IDE conversation turns…"
      : isSessionSwitchPending
        ? "Loading selected Antigravity IDE conversation…"
        : !hasReadableSession
          ? "No active Antigravity IDE conversation available to import"
          : uberRunning
            ? "Stop active Uber Agent turn before handing off"
            : "Snapshot recent IDE turns into Uber Chat and focus composer";
    setCustomTooltip(dom.ideHandoffBtn, tooltip, tooltip);
  }

  function buildIdeLiveMessageNode(msg, index) {
    if (msg.role === "user") {
      const turn = el("div", "uber-turn-user");
      turn.setAttribute("data-ide-message-id", msg.id || String(index));
      if (typeof msg.content === "string" && msg.content.trim()) {
        turn.appendChild(el("div", "uber-user-bubble", msg.content));
      }
      const relTime = formatUberRelativeTime(msg.timestamp);
      if (relTime) {
        const timeEl = el("time", "uber-msg-time", relTime);
        if (msg.timestamp) {
          timeEl.setAttribute("datetime", msg.timestamp);
        }
        turn.appendChild(timeEl);
      }
      return turn;
    }

    const turn = el("article", "uber-turn-assistant");
    turn.setAttribute("data-ide-message-id", msg.id || String(index));

    const steps = Array.isArray(msg.steps) ? msg.steps : [];
    if (steps.length > 0) {
      const traceId = `ide-${msg.id || index}`;
      const isExpanded = ideMirrorState.expandedStepIds.has(traceId);
      const stepLabel = `${steps.length} tool call${steps.length === 1 ? "" : "s"}`;
      const traceBlock = buildUberTraceBlock({
        traceId,
        label: stepLabel,
        steps,
        isRunning: false,
        isExpanded,
        onToggle: () => {
          if (ideMirrorState.expandedStepIds.has(traceId)) {
            ideMirrorState.expandedStepIds.delete(traceId);
          } else {
            ideMirrorState.expandedStepIds.add(traceId);
          }
          ideMirrorState.lastThreadSignature = "";
          if (ideMirrorState.payload) {
            renderUberIdeLivePayload(ideMirrorState.payload);
          }
        },
      });
      turn.appendChild(traceBlock);
    }

    if (typeof msg.content === "string" && msg.content.trim()) {
      const body = el("div", "uber-assistant-body md-prose");
      appendUberMarkdownProse(body, msg.content, { highlight: true, project: "" });
      turn.appendChild(body);
    }

    const footer = el("div", "uber-assistant-footer");
    if (typeof msg.content === "string" && msg.content.trim()) {
      const copyBtn = el("button", "uber-copy-btn");
      copyBtn.type = "button";
      setCustomTooltip(copyBtn, "Copy reply", "Copy reply");
      copyBtn.appendChild(createUberCopyIconSvg());
      copyBtn.appendChild(el("span", "uber-copy-label", "Copy"));
      copyBtn.addEventListener("click", () => {
        copyUberReplyText(msg.content, copyBtn);
      });
      footer.appendChild(copyBtn);
    }

    const relTime = formatUberRelativeTime(msg.timestamp);
    if (relTime) {
      const timeEl = el("time", "uber-msg-time", relTime);
      if (msg.timestamp) {
        timeEl.setAttribute("datetime", msg.timestamp);
      }
      footer.appendChild(timeEl);
    }

    if (footer.childNodes.length > 0) {
      turn.appendChild(footer);
    }
    return turn;
  }

  function buildIdeEmptyNode(titleText, subtitleText) {
    const empty = el("div", "uber-ide-empty-state");
    empty.setAttribute("data-ide-empty", "true");
    empty.appendChild(el("p", "uber-ide-empty-title", titleText));
    empty.appendChild(el("p", "uber-ide-empty-sub", subtitleText));
    return empty;
  }

  function renderUberIdeLivePayload(payload) {
    const dom = getIdeMirrorDom();
    if (!dom.switcher) {
      return;
    }
    ideMirrorState.payload = payload || null;
    const isAvailable = Boolean(payload && payload.available);
    const isRunning = Boolean(isAvailable && payload.status === "running");

    if (dom.liveDot) {
      dom.liveDot.classList.toggle("hidden", !isRunning);
    }

    const sessions =
      payload && Array.isArray(payload.available_sessions) ? payload.available_sessions : [];
    const activeConvId =
      payload && typeof payload.conversation_id === "string" ? payload.conversation_id : null;
    const titleText =
      payload && typeof payload.session_title === "string" && payload.session_title.trim()
        ? payload.session_title.trim()
        : isAvailable && activeConvId
          ? `Session ${activeConvId.slice(0, 8)}`
          : "Antigravity IDE";

    if (dom.ideSessionSelect && dom.ideSessionTitle) {
      if (sessions.length > 1) {
        dom.ideSessionTitle.classList.add("hidden");
        dom.ideSessionSelect.classList.remove("hidden");
        const optionsSig = JSON.stringify(
          sessions.map((s) => ({
            id: s.conversation_id,
            snippet: s.snippet,
            status: s.status,
          }))
        );
        const prevOptionsSig = dom.ideSessionSelect.dataset
          ? dom.ideSessionSelect.dataset.optionsSig
          : undefined;
        if (prevOptionsSig !== optionsSig) {
          if (dom.ideSessionSelect.dataset) {
            dom.ideSessionSelect.dataset.optionsSig = optionsSig;
          }
          clearNode(dom.ideSessionSelect);
          for (const sess of sessions) {
            const opt = el("option", "");
            opt.value = sess.conversation_id || "";
            const prefix = sess.status === "running" ? "● " : "";
            const label = sess.snippet || `Session ${String(sess.conversation_id || "").slice(0, 8)}`;
            opt.textContent = `${prefix}${label}`;
            dom.ideSessionSelect.appendChild(opt);
          }
        }
        if (activeConvId && dom.ideSessionSelect.value !== activeConvId) {
          dom.ideSessionSelect.value = activeConvId;
        }
      } else {
        dom.ideSessionSelect.classList.add("hidden");
        dom.ideSessionTitle.classList.remove("hidden");
        if (dom.ideSessionTitle.textContent !== titleText) {
          dom.ideSessionTitle.textContent = titleText;
        }
      }
    }

    if (dom.ideStatusMeta) {
      const rel = payload && payload.updated_at ? formatUberRelativeTime(payload.updated_at) : "";
      const metaText = !isAvailable
        ? ideMirrorState.loading
          ? "Connecting…"
          : "Offline"
        : isRunning
          ? rel
            ? `Live · ${rel}`
            : "Live"
          : rel
            ? `Idle · ${rel}`
            : "Idle";
      if (dom.ideStatusMeta.textContent !== metaText) {
        dom.ideStatusMeta.textContent = metaText;
      }
      dom.ideStatusMeta.classList.toggle("is-live", isRunning);
    }

    if (dom.ideActivityBar && dom.ideActivityText) {
      const ticker =
        isRunning && payload && typeof payload.activity_ticker === "string" && payload.activity_ticker.trim()
          ? payload.activity_ticker.trim()
          : isRunning
            ? "Working…"
            : "";
      dom.ideActivityBar.classList.toggle("hidden", !isRunning);
      if (dom.ideActivityText.textContent !== ticker) {
        dom.ideActivityText.textContent = ticker;
      }
    }

    updateIdeHandoffButton();
    if (typeof syncUberIdeBridgeUi === "function") {
      syncUberIdeBridgeUi(payload);
    }

    const thread = dom.ideThread;
    if (!thread) {
      return;
    }

    const messages = isAvailable && Array.isArray(payload.messages) ? payload.messages : [];
    const threadSig = JSON.stringify({
      loading: ideMirrorState.loading && !payload,
      available: isAvailable,
      convId: activeConvId,
      messages: messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        ts: m.timestamp,
        steps: Array.isArray(m.steps) ? m.steps.map((s) => s.label || s.tool) : [],
      })),
      expanded: Array.from(ideMirrorState.expandedStepIds).sort(),
    });

    if (threadSig === ideMirrorState.lastThreadSignature) {
      return;
    }

    const paneVisible = isIdePaneVisible();
    const wasPinned = paneVisible
      ? ideMirrorState.pinnedToBottom || isIdeThreadPinnedToBottom()
      : ideMirrorState.pinnedToBottom;
    const prevScrollTop = typeof thread.scrollTop === "number" ? thread.scrollTop : 0;

    ideMirrorState.lastThreadSignature = threadSig;
    clearNode(thread);

    if (ideMirrorState.loading && !payload) {
      thread.appendChild(
        buildIdeEmptyNode(
          "Connecting to Antigravity IDE…",
          "Reading the latest desktop IDE conversation transcript."
        )
      );
    } else if (!isAvailable || messages.length === 0) {
      thread.appendChild(
        buildIdeEmptyNode(
          "No active Antigravity IDE conversation found",
          "Start a conversation in the Antigravity desktop IDE to watch it live here."
        )
      );
    } else {
      messages.forEach((msg, idx) => {
        thread.appendChild(buildIdeLiveMessageNode(msg, idx));
      });
    }

    if (paneVisible) {
      if (wasPinned) {
        scrollIdeThreadToBottom({ smooth: false });
      } else {
        thread.scrollTop = prevScrollTop;
        updateIdeScrollBottomButton();
      }
    }
  }

  async function fetchUberIdeLiveSession({ silent = false, force = false } = {}) {
    const dom = getIdeMirrorDom();
    if (!dom.switcher || (!force && ideMirrorState.fetchInFlight)) {
      return;
    }
    const reqSeq = ideMirrorState.fetchSeq + 1;
    ideMirrorState.fetchSeq = reqSeq;
    const requestedConvId = ideMirrorState.selectedConversationId;
    ideMirrorState.fetchInFlight = true;
    if (!ideMirrorState.payload && !silent) {
      ideMirrorState.loading = true;
      renderUberIdeLivePayload(null);
    }
    try {
      const params = new URLSearchParams();
      params.set("limit", "40");
      if (requestedConvId) {
        params.set("conversation_id", requestedConvId);
      }
      const response = await fetch(`/api/uber-agent/ide-live?${params.toString()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (reqSeq !== ideMirrorState.fetchSeq) {
        return;
      }
      if (!response.ok) {
        if (
          response.status === 404 &&
          requestedConvId &&
          ideMirrorState.selectedConversationId === requestedConvId
        ) {
          ideMirrorState.selectedConversationId = null;
        }
        if (!silent && ideMirrorState.mode === "ide") {
          let detail = `Failed to read IDE transcript (HTTP ${response.status}).`;
          try {
            const errBody = await response.json();
            if (reqSeq !== ideMirrorState.fetchSeq) {
              return;
            }
            if (errBody && typeof errBody.detail === "string" && errBody.detail.trim()) {
              detail = errBody.detail.trim();
            }
          } catch (_err) {
            // ignore JSON parse failure
          }
          setUberAgentError(detail);
        }
        return;
      }
      const data = await response.json();
      if (reqSeq !== ideMirrorState.fetchSeq) {
        return;
      }
      if (
        ideMirrorState.selectedConversationId &&
        data &&
        typeof data.conversation_id === "string" &&
        data.conversation_id &&
        data.conversation_id !== ideMirrorState.selectedConversationId
      ) {
        return;
      }
      if (
        !ideMirrorState.userSelectedMode &&
        ideMirrorState.mode === "chat" &&
        state.uberAgent.open &&
        data &&
        data.available &&
        data.bridge_armed
      ) {
        setUberDrawerMode("ide", { userAction: false });
      }
      ideMirrorState.loading = false;
      renderUberIdeLivePayload(data);
    } catch (err) {
      if (reqSeq !== ideMirrorState.fetchSeq) {
        return;
      }
      ideMirrorState.loading = false;
      if (!silent && ideMirrorState.mode === "ide") {
        const msg = err instanceof Error ? err.message : "Network error reading IDE transcript.";
        setUberAgentError(msg);
      }
    } finally {
      if (reqSeq === ideMirrorState.fetchSeq) {
        ideMirrorState.fetchInFlight = false;
        ideMirrorState.loading = false;
      }
    }
  }

  function setUberDrawerMode(nextMode, { focusInput = false, userAction = false } = {}) {
    const dom = getIdeMirrorDom();
    if (!dom.switcher) {
      return;
    }
    const mode = nextMode === "ide" ? "ide" : "chat";
    ideMirrorState.mode = mode;
    if (userAction) {
      ideMirrorState.userSelectedMode = true;
      try {
        if (typeof localStorage !== "undefined") {
          localStorage.setItem(UBER_MODE_STORAGE_KEY, mode);
        }
      } catch (_storageErr) {
        // ignore private mode storage errors
      }
    }

    if (dom.tabChat) {
      dom.tabChat.classList.toggle("is-active", mode === "chat");
      dom.tabChat.setAttribute("aria-pressed", String(mode === "chat"));
    }
    if (dom.tabIde) {
      dom.tabIde.classList.toggle("is-active", mode === "ide");
      dom.tabIde.setAttribute("aria-pressed", String(mode === "ide"));
    }
    if (dom.chatThreadWrap) {
      dom.chatThreadWrap.classList.toggle("hidden", mode !== "chat");
    }
    if (dom.composerDock) {
      dom.composerDock.classList.toggle("hidden", mode !== "chat");
    }
    if (dom.idePane) {
      dom.idePane.classList.toggle("hidden", mode !== "ide");
    }
    if (dom.ideActionDock) {
      dom.ideActionDock.classList.toggle("hidden", mode !== "ide");
    }
    if (els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.classList.toggle("hidden", mode === "ide");
    }
    if (typeof syncUberToIdeCopyButtonVisibility === "function") {
      syncUberToIdeCopyButtonVisibility(mode);
    }
    if (mode === "ide") {
      setUberResetConfirmOpen(false);
    }

    if (mode === "ide") {
      setUberAgentError(null);
      if (ideMirrorState.payload) {
        renderUberIdeLivePayload(ideMirrorState.payload);
      } else {
        ideMirrorState.loading = true;
        renderUberIdeLivePayload(null);
      }
      if (ideMirrorState.pinnedToBottom) {
        scrollIdeThreadToBottom({ smooth: false });
      } else {
        updateIdeScrollBottomButton();
      }
      if (state.uberAgent.open) {
        void fetchUberIdeLiveSession({ silent: false });
        syncUberIdePolling();
      }
    } else {
      stopUberIdePolling();
      const isMobileViewport =
        typeof window !== "undefined" &&
        typeof window.matchMedia === "function" &&
        window.matchMedia("(max-width: 640px)").matches;
      if (
        !isMobileViewport &&
        focusInput &&
        els.uberAgentInput &&
        typeof els.uberAgentInput.focus === "function"
      ) {
        els.uberAgentInput.focus();
      }
    }
  }

  async function handleIdeHandoff() {
    if (ideMirrorState.handoffBusy) {
      return;
    }
    const payload = ideMirrorState.payload;
    if (!payload || !payload.available || !payload.conversation_id) {
      return;
    }
    if (
      ideMirrorState.selectedConversationId &&
      payload.conversation_id !== ideMirrorState.selectedConversationId
    ) {
      return;
    }
    ideMirrorState.handoffBusy = true;
    setUberAgentError(null);
    updateIdeHandoffButton();

    try {
      const convId = payload.conversation_id;
      const response = await fetch("/api/uber-agent/handoff-from-ide", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ conversation_id: convId }),
      });
      let body = null;
      try {
        body = await response.json();
      } catch (_parseErr) {
        body = null;
      }
      if (!response.ok) {
        const detail =
          body && typeof body.detail === "string" && body.detail.trim()
            ? body.detail.trim()
            : `Failed to continue in Uber Chat (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }
      setUberDrawerMode("chat", { focusInput: false });
      state.uberAgent.pinnedToBottom = true;
      state.uberAgent.completedSignature = "";
      if (body) {
        renderUberAgentState(body);
      }
      scrollUberThreadToBottom({ smooth: false });
      if (els.uberAgentInput && typeof els.uberAgentInput.focus === "function") {
        els.uberAgentInput.focus();
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error handing off IDE session.";
      setUberAgentError(msg);
    } finally {
      ideMirrorState.handoffBusy = false;
      updateIdeHandoffButton();
    }
  }

  function onUberDrawerOpenForIdeMirror() {
    const dom = getIdeMirrorDom();
    if (!dom.switcher) {
      return;
    }
    if (!ideMirrorState.userSelectedMode) {
      let savedMode = null;
      try {
        if (typeof localStorage !== "undefined") {
          savedMode = localStorage.getItem(UBER_MODE_STORAGE_KEY);
        }
      } catch (_storageErr) {
        savedMode = null;
      }
      if (savedMode === "ide" && ideMirrorState.mode !== "ide") {
        setUberDrawerMode("ide", { userAction: false });
        return;
      }
    }
    if (ideMirrorState.mode === "ide") {
      if (ideMirrorState.payload) {
        renderUberIdeLivePayload(ideMirrorState.payload);
      }
      if (ideMirrorState.pinnedToBottom) {
        scrollIdeThreadToBottom({ smooth: false });
      } else {
        updateIdeScrollBottomButton();
      }
      void fetchUberIdeLiveSession({ silent: false });
      syncUberIdePolling();
    } else {
      stopUberIdePolling();
      void fetchUberIdeLiveSession({ silent: true });
    }
  }

  function onUberDrawerCloseForIdeMirror() {
    stopUberIdePolling();
  }

  function bindUberIdeMirrorEvents() {
    const dom = getIdeMirrorDom();
    if (!dom.switcher || ideMirrorState.bound) {
      return;
    }
    ideMirrorState.bound = true;

    if (dom.tabChat) {
      dom.tabChat.addEventListener("click", () => {
        setUberDrawerMode("chat", { focusInput: true, userAction: true });
      });
    }
    if (dom.tabIde) {
      dom.tabIde.addEventListener("click", () => {
        setUberDrawerMode("ide", { userAction: true });
      });
    }
    if (dom.ideSessionSelect) {
      dom.ideSessionSelect.addEventListener("change", () => {
        const chosen = dom.ideSessionSelect.value || null;
        ideMirrorState.selectedConversationId = chosen;
        ideMirrorState.pinnedToBottom = true;
        ideMirrorState.lastThreadSignature = "";
        updateIdeHandoffButton();
        void fetchUberIdeLiveSession({ silent: false, force: true });
      });
    }
    if (dom.ideThread) {
      dom.ideThread.addEventListener("scroll", () => {
        updateIdeScrollBottomButton();
      });
    }
    if (dom.ideScrollBottomBtn) {
      dom.ideScrollBottomBtn.addEventListener("click", () => {
        scrollIdeThreadToBottom({ smooth: true });
      });
    }
    if (dom.ideHandoffBtn) {
      dom.ideHandoffBtn.addEventListener("click", () => {
        void handleIdeHandoff();
      });
    }
    if (typeof bindUberToIdeSyncEvents === "function") {
      bindUberToIdeSyncEvents();
    }
    if (typeof bindUberIdeBridgeEvents === "function") {
      bindUberIdeBridgeEvents();
    }
  }
