  function appendUberMarkdownProse(container, markdownText, { highlight = false, project = "" } = {}) {
    if (!container || typeof markdownText !== "string" || !markdownText.trim()) {
      return;
    }
    if (container.classList) {
      container.classList.add("md-prose");
    }
    container.appendChild(renderMarkdownToFragment(markdownText, ""));
    if (highlight && typeof highlightDialogueTechnicalTokensInElement === "function") {
      highlightDialogueTechnicalTokensInElement(container, "", { project: project || "" });
    }
  }

  function buildUberMessageNode(msg) {
    if (msg.role === "user") {
      const turn = el("div", "uber-turn-user");
      turn.setAttribute("data-message-id", msg.id || "");
      if (Array.isArray(msg.attachments) && msg.attachments.length > 0) {
        const attRow = el("div", "uber-user-attachments");
        for (const att of msg.attachments) {
          if (!att || !att.url) {
            continue;
          }
          const wrap = el("div", "uber-user-thumb-item");
          const btn = el("button", "uber-attachment-thumb-btn");
          btn.type = "button";
          setCustomTooltip(
            btn,
            att.original_name ? `View ${att.original_name}` : "View attached screenshot",
            "View attached screenshot"
          );
          const img = el("img", "uber-attachment-thumb");
          img.src = att.url;
          img.alt = att.original_name || "Attached screenshot";
          btn.appendChild(img);
          btn.addEventListener("click", () => {
            openUberLightbox(att.url, btn);
          });
          wrap.appendChild(btn);
          attRow.appendChild(wrap);
        }
        turn.appendChild(attRow);
      }
      if (typeof msg.content === "string" && msg.content.trim()) {
        turn.appendChild(el("div", "uber-user-bubble", msg.content));
      }
      return turn;
    }

    if (msg.is_handoff) {
      const card = el("article", "uber-turn-assistant uber-handoff-card");
      card.setAttribute("data-message-id", msg.id || "");
      card.setAttribute("data-uber-handoff", "true");

      const header = el("div", "uber-handoff-card-header");
      header.appendChild(el("span", "uber-handoff-card-badge", "IDE Handoff"));
      const relTime = formatUberRelativeTime(msg.timestamp);
      if (relTime) {
        const timeEl = el("time", "uber-msg-time", relTime);
        if (msg.timestamp) {
          timeEl.setAttribute("datetime", msg.timestamp);
        }
        header.appendChild(timeEl);
      }
      card.appendChild(header);

      const rawText = typeof msg.content === "string" ? msg.content.trim() : "";
      const rawLines = rawText ? rawText.split("\n") : [];
      const firstLine = rawLines.length > 0
        ? rawLines[0].replace(/[`*]/g, "").trim()
        : "Imported IDE conversation context.";
      const detailText = rawLines.slice(1).join("\n").trim();
      card.appendChild(el("p", "uber-handoff-headline", firstLine));

      if (detailText) {
        const details = el("details", "uber-handoff-details");
        const summary = el("summary", "uber-handoff-summary");
        summary.appendChild(
          el("span", "uber-handoff-summary-label", "View imported context details")
        );
        const chevron = el("span", "uber-handoff-chevron", "▸");
        chevron.setAttribute("aria-hidden", "true");
        summary.appendChild(chevron);
        details.appendChild(summary);
        const body = el("div", "uber-handoff-details-body md-prose");
        appendUberMarkdownProse(body, detailText);
        details.appendChild(body);
        card.appendChild(details);
      }
      return card;
    }

    const turn = el("article", "uber-turn-assistant");
    turn.setAttribute("data-message-id", msg.id || "");

    const steps = Array.isArray(msg.steps) ? msg.steps : [];
    const hasDuration = typeof msg.duration_seconds === "number" && Number.isFinite(msg.duration_seconds);
    if (hasDuration || steps.length > 0) {
      const durationLabel = hasDuration
        ? `Worked for ${formatUberElapsedSeconds(msg.duration_seconds)}`
        : `${steps.length} step${steps.length === 1 ? "" : "s"}`;
      const traceId = `msg-${msg.id || ""}`;
      const isExpanded = state.uberAgent.expandedStepIds.has(traceId);
      const traceBlock = buildUberTraceBlock({
        traceId,
        label: durationLabel,
        steps,
        isRunning: false,
        isExpanded,
        onToggle: () => {
          if (state.uberAgent.expandedStepIds.has(traceId)) {
            state.uberAgent.expandedStepIds.delete(traceId);
          } else {
            state.uberAgent.expandedStepIds.add(traceId);
          }
          state.uberAgent.completedSignature = "";
          if (state.uberAgent.stateData) {
            renderUberAgentState(state.uberAgent.stateData);
          }
        },
      });
      turn.appendChild(traceBlock);
    }

    if (typeof msg.content === "string" && msg.content.trim()) {
      const body = el("div", "uber-assistant-body md-prose");
      const ctx = getCurrentUberViewContext();
      appendUberMarkdownProse(body, msg.content, { highlight: true, project: ctx.project || "" });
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

    if (msg.interrupted) {
      footer.appendChild(el("span", "uber-msg-interrupted", "Interrupted"));
    }

    if (footer.childNodes.length > 0) {
      turn.appendChild(footer);
    }
    return turn;
  }

  function buildUberEmptyStateNode() {
    const empty = el("div", "uber-empty-state");
    empty.setAttribute("data-uber-empty", "true");
    empty.appendChild(el("p", "uber-empty-heading", "Ask Uber Agent anything about nostromo-hq"));
    empty.appendChild(
      el(
        "p",
        "uber-empty-sub",
        "Inspect crews, triage tickets, or paste screenshots directly into the composer."
      )
    );
    const chips = el("div", "uber-starter-chips");
    for (const promptText of UBER_AGENT_STARTER_PROMPTS) {
      const chip = el("button", "uber-starter-chip", promptText);
      chip.type = "button";
      chip.addEventListener("click", () => {
        if (els.uberAgentInput) {
          els.uberAgentInput.value = promptText;
          autoResizeUberInput();
          updateUberComposerControls();
          els.uberAgentInput.focus();
        }
        void handleUberAgentSend();
      });
      chips.appendChild(chip);
    }
    empty.appendChild(chips);
    return empty;
  }

  function renderUberLiveTurnInPlace(thread, data) {
    const existingLive =
      typeof thread.querySelector === "function"
        ? thread.querySelector("#uber-agent-live-turn")
        : null;

    if (!data || data.status !== "running") {
      if (existingLive && existingLive.parentNode === thread) {
        thread.removeChild(existingLive);
      }
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      return;
    }

    const elapsedSec = computeUberLiveElapsedSeconds(data.started_at);
    const ticker =
      typeof data.activity_ticker === "string" && data.activity_ticker.trim()
        ? data.activity_ticker.trim()
        : "Thinking…";
    const liveLabel = `Working… ${formatUberElapsedSeconds(elapsedSec)} · ${ticker}`;
    const activeSteps = Array.isArray(data.active_steps) ? data.active_steps : [];
    const partial = typeof data.partial_reply === "string" ? data.partial_reply : "";
    const hasSteps = activeSteps.length > 0;
    const isExpanded = Boolean(state.uberAgent.liveStepsExpanded && hasSteps);
    const stepsSig = JSON.stringify({
      steps: activeSteps.map((s) => (s && typeof s.label === "string" ? s.label : s && s.tool)),
      expanded: isExpanded,
    });

    let liveTurn = existingLive;
    let isNewLiveTurn = false;
    if (!liveTurn) {
      liveTurn = el("article", "uber-turn-assistant uber-turn-live");
      liveTurn.id = "uber-agent-live-turn";
      thread.appendChild(liveTurn);
      isNewLiveTurn = true;
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
    }

    let traceBlock =
      typeof liveTurn.querySelector === "function"
        ? liveTurn.querySelector(".uber-trace-block")
        : null;

    if (!traceBlock) {
      traceBlock = buildUberTraceBlock({
        traceId: "live-active",
        label: liveLabel,
        steps: activeSteps,
        isRunning: true,
        isExpanded,
        onToggle: () => {
          const curSteps =
            state.uberAgent.stateData && Array.isArray(state.uberAgent.stateData.active_steps)
              ? state.uberAgent.stateData.active_steps
              : [];
          if (curSteps.length === 0) {
            return;
          }
          state.uberAgent.liveStepsExpanded = !state.uberAgent.liveStepsExpanded;
          state.uberAgent.lastLiveStepsSignature = "";
          if (state.uberAgent.stateData) {
            renderUberLiveTurnInPlace(thread, state.uberAgent.stateData);
          }
        },
      });
      liveTurn.appendChild(traceBlock);
      state.uberAgent.lastLiveStepsSignature = stepsSig;
    } else {
      const labelNode =
        typeof traceBlock.querySelector === "function"
          ? traceBlock.querySelector(".uber-trace-label")
          : null;
      if (labelNode && labelNode.textContent !== liveLabel) {
        labelNode.textContent = liveLabel;
      }

      if (stepsSig !== state.uberAgent.lastLiveStepsSignature) {
        state.uberAgent.lastLiveStepsSignature = stepsSig;
        const toggleNode =
          typeof traceBlock.querySelector === "function"
            ? traceBlock.querySelector(".uber-trace-toggle")
            : null;
        if (toggleNode) {
          toggleNode.classList.toggle("uber-trace-toggle-static", !hasSteps);
          toggleNode.setAttribute("aria-expanded", String(isExpanded));
        }
        let stepsList =
          typeof traceBlock.querySelector === "function"
            ? traceBlock.querySelector(".uber-trace-steps")
            : null;
        if (!stepsList) {
          stepsList = el("ul", "uber-trace-steps hidden");
          traceBlock.appendChild(stepsList);
        }
        stepsList.classList.toggle("hidden", !isExpanded);
        clearNode(stepsList);
        for (const step of activeSteps) {
          const text =
            step && typeof step.label === "string" && step.label.trim()
              ? step.label.trim()
              : step && typeof step.tool === "string"
                ? step.tool
                : "";
          if (text) {
            stepsList.appendChild(el("li", "uber-trace-step-item", text));
          }
        }
      }
    }

    if (isNewLiveTurn || partial !== state.uberAgent.lastLivePartial) {
      state.uberAgent.lastLivePartial = partial;
      const existingBody =
        typeof liveTurn.querySelector === "function"
          ? liveTurn.querySelector(".uber-assistant-body")
          : null;
      if (partial.trim()) {
        const body = existingBody || el("div", "uber-assistant-body md-prose");
        clearNode(body);
        body.appendChild(renderMarkdownToFragment(partial, ""));
        if (typeof highlightDialogueTechnicalTokensInElement === "function") {
          const ctx = getCurrentUberViewContext();
          highlightDialogueTechnicalTokensInElement(body, "", { project: ctx.project || "" });
        }
        if (!existingBody) {
          liveTurn.appendChild(body);
        }
      } else if (existingBody && existingBody.parentNode === liveTurn) {
        liveTurn.removeChild(existingBody);
      }
    }
  }

  function renderUberAgentState(data) {
    state.uberAgent.stateData = data || {
      conversation_id: null,
      status: "idle",
      activity_ticker: null,
      started_at: null,
      partial_reply: "",
      active_steps: [],
      messages: [],
      error: null,
    };

    const current = state.uberAgent.stateData;
    const messages = Array.isArray(current.messages) ? current.messages : [];
    const isRunning = current.status === "running";

    updateUberTriggerDot();
    updateUberComposerControls();

    if (els.uberAgentChatTitle) {
      const titleText = deriveUberChatTitle(messages);
      els.uberAgentChatTitle.textContent = titleText;
      els.uberAgentChatTitle.classList.toggle("hidden", !titleText);
    }

    if (current.status === "error" && current.error) {
      setUberAgentError(current.error);
    } else if (isRunning) {
      setUberAgentError(null);
    }

    if (isRunning) {
      setUberResetConfirmOpen(false);
    }

    const thread = els.uberAgentThread;
    if (!thread) {
      return;
    }

    const wasPinned = state.uberAgent.pinnedToBottom || isUberThreadPinnedToBottom();
    const prevScrollTop = typeof thread.scrollTop === "number" ? thread.scrollTop : 0;

    const completedSig = JSON.stringify({
      empty: messages.length === 0 && !isRunning,
      messages: messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        ts: m.timestamp,
        dur: m.duration_seconds,
        int: m.interrupted,
        handoff: Boolean(m.is_handoff),
        steps: Array.isArray(m.steps) ? m.steps.length : 0,
        atts: Array.isArray(m.attachments) ? m.attachments.map((a) => a.filename) : [],
      })),
      expanded: Array.from(state.uberAgent.expandedStepIds).sort(),
    });

    if (completedSig !== state.uberAgent.completedSignature) {
      state.uberAgent.completedSignature = completedSig;
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      clearNode(thread);
      if (messages.length === 0 && !isRunning) {
        thread.appendChild(buildUberEmptyStateNode());
      } else {
        for (const msg of messages) {
          thread.appendChild(buildUberMessageNode(msg));
        }
      }
    }

    renderUberLiveTurnInPlace(thread, current);

    if (wasPinned) {
      scrollUberThreadToBottom({ smooth: false });
    } else {
      thread.scrollTop = prevScrollTop;
      updateUberScrollBottomButton();
    }

    syncUberPollingTimers();
  }

  const UBER_CHAT_LIVE_SYNC_MS = 2500;

  function stopUberPollingTimers() {
    if (state.uberAgent.pollTimerId !== null) {
      clearInterval(state.uberAgent.pollTimerId);
      state.uberAgent.pollTimerId = null;
      state.uberAgent.pollIntervalMs = null;
    }
    if (state.uberAgent.elapsedTimerId !== null) {
      clearInterval(state.uberAgent.elapsedTimerId);
      state.uberAgent.elapsedTimerId = null;
    }
  }

  function syncUberPollingTimers() {
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    const inIdeMode = typeof isUberIdeModeActive === "function" && isUberIdeModeActive();
    const isChatOpenLive = Boolean(state.uberAgent.open) && !inIdeMode;
    if (!isRunning && !isChatOpenLive) {
      stopUberPollingTimers();
      return;
    }
    const desiredMs = isRunning ? UBER_AGENT_POLL_MS : UBER_CHAT_LIVE_SYNC_MS;
    if (state.uberAgent.pollTimerId !== null && state.uberAgent.pollIntervalMs !== desiredMs) {
      clearInterval(state.uberAgent.pollTimerId);
      state.uberAgent.pollTimerId = null;
      state.uberAgent.pollIntervalMs = null;
    }
    if (state.uberAgent.pollTimerId === null) {
      state.uberAgent.pollIntervalMs = desiredMs;
      state.uberAgent.pollTimerId = setInterval(() => {
        if (
          !isRunning &&
          typeof document !== "undefined" &&
          document.visibilityState === "hidden"
        ) {
          return;
        }
        void fetchUberAgentState({ silent: true });
      }, desiredMs);
    }
    if (isRunning && state.uberAgent.elapsedTimerId === null) {
      state.uberAgent.elapsedTimerId = setInterval(() => {
        if (
          state.uberAgent.open &&
          els.uberAgentThread &&
          state.uberAgent.stateData &&
          state.uberAgent.stateData.status === "running"
        ) {
          renderUberLiveTurnInPlace(els.uberAgentThread, state.uberAgent.stateData);
        }
      }, 1000);
    } else if (!isRunning && state.uberAgent.elapsedTimerId !== null) {
      clearInterval(state.uberAgent.elapsedTimerId);
      state.uberAgent.elapsedTimerId = null;
    }
  }

  async function fetchUberAgentState({ silent = false } = {}) {
    if (state.uberAgent.fetchInFlight) {
      return;
    }
    state.uberAgent.fetchInFlight = true;
    try {
      const response = await fetch("/api/uber-agent/state", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        if (!silent) {
          setUberAgentError(`Failed to sync Uber Agent state (HTTP ${response.status}).`);
        }
        return;
      }
      const data = await response.json();
      renderUberAgentState(data);
    } catch (err) {
      if (!silent) {
        const msg = err instanceof Error ? err.message : "Network error syncing Uber Agent.";
        setUberAgentError(msg);
      }
    } finally {
      state.uberAgent.fetchInFlight = false;
    }
  }

  function encodeUploadFilenameHeader(name) {
    const raw = String(name || "");
    if (!raw) {
      return "";
    }
    try {
      return encodeURIComponent(raw);
    } catch (_err) {
      return raw.replace(/[^\x20-\x7e]/g, "_");
    }
  }

  async function uploadUberAttachment(file) {
    if (!file) {
      return;
    }
    if (typeof file.size === "number" && file.size > UBER_AGENT_MAX_UPLOAD_BYTES) {
      setUberAgentError("Screenshot exceeds the 5 MiB size limit.");
      return;
    }
    state.uberAgent.uploadingCount += 1;
    renderUberAttachmentsPreview();
    setUberAgentError(null);
    try {
      const safeContentType =
        typeof file.type === "string"
          ? file.type.replace(/[^\x20-\x7e]/g, "").trim()
          : "";
      const headers = {
        Accept: "application/json",
        "Content-Type": safeContentType || "application/octet-stream",
      };
      if (file.name) {
        const encodedName = encodeUploadFilenameHeader(file.name);
        if (encodedName) {
          headers["X-Upload-Filename"] = encodedName;
        }
      }
      const response = await fetch("/api/uber-agent/upload", {
        method: "POST",
        headers,
        body: file,
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Upload failed (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }
      if (payload && payload.filename && payload.url) {
        state.uberAgent.pendingAttachments.push(payload);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to upload screenshot.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.uploadingCount = Math.max(0, state.uberAgent.uploadingCount - 1);
      renderUberAttachmentsPreview();
    }
  }

  async function handleUberAgentSend() {
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    if (isRunning) {
      await handleUberAgentStop();
      return;
    }
    if (state.uberAgent.sending || state.uberAgent.uploadingCount > 0) {
      return;
    }

    const messageText = els.uberAgentInput ? els.uberAgentInput.value.trim() : "";
    const attachmentFilenames = state.uberAgent.pendingAttachments.map((a) => a.filename);
    if (!messageText && attachmentFilenames.length === 0) {
      return;
    }

    state.uberAgent.sending = true;
    setUberAgentError(null);
    updateUberComposerControls();

    try {
      const body = {
        message: messageText,
        context: state.uberAgent.contextEnabled ? getCurrentUberViewContext() : null,
        attachments: attachmentFilenames,
      };
      const response = await fetch("/api/uber-agent/message", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(body),
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Failed to send message (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }

      if (els.uberAgentInput) {
        els.uberAgentInput.value = "";
        autoResizeUberInput();
      }
      state.uberAgent.pendingAttachments = [];
      state.uberAgent.liveStepsExpanded = false;
      state.uberAgent.pinnedToBottom = true;
      renderUberAttachmentsPreview();
      if (payload) {
        renderUberAgentState(payload);
      }
      scrollUberThreadToBottom({ smooth: false });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error sending message.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.sending = false;
      updateUberComposerControls();
    }
  }

  async function handleUberAgentStop() {
    if (state.uberAgent.stopping) {
      return;
    }
    state.uberAgent.stopping = true;
    updateUberComposerControls();
    try {
      const response = await fetch("/api/uber-agent/stop", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (response.ok) {
        const data = await response.json();
        renderUberAgentState(data);
      } else {
        setUberAgentError(`Failed to stop turn (HTTP ${response.status}).`);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error stopping turn.";
      setUberAgentError(msg);
    } finally {
      state.uberAgent.stopping = false;
      updateUberComposerControls();
    }
  }

  async function handleUberAgentReset() {
    setUberAgentError(null);
    try {
      const response = await fetch("/api/uber-agent/reset", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Reset failed (HTTP ${response.status}).`;
        setUberAgentError(detail);
        return;
      }
      state.uberAgent.expandedStepIds.clear();
      state.uberAgent.liveStepsExpanded = false;
      state.uberAgent.completedSignature = "";
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      setUberResetConfirmOpen(false);
      if (payload) {
        renderUberAgentState(payload);
      }
      if (els.uberAgentInput && typeof els.uberAgentInput.focus === "function") {
        els.uberAgentInput.focus();
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Network error resetting chat.";
      setUberAgentError(msg);
    }
  }

  function openUberAgentDrawer({ focusInput = true } = {}) {
    if (!els.uberAgentDrawer || !els.uberAgentToggleBtn) {
      return;
    }
    if (state.uberAgent.open) {
      if (focusInput && els.uberAgentInput && typeof els.uberAgentInput.focus === "function") {
        els.uberAgentInput.focus();
      }
      return;
    }

    hideDarkTooltip();
    state.uberAgent.open = true;
    state.uberAgent.triggerEl = document.activeElement || els.uberAgentToggleBtn;
    state.uberAgent.savedScrollY = typeof window.scrollY === "number" ? window.scrollY : 0;
    state.uberAgent.openedHash =
      typeof window !== "undefined" && window.location ? String(window.location.hash || "") : "";
    state.uberAgent.openedTab = state.activeTab;
    state.uberAgent.navigatedWhileOpen = false;

    if (
      !state.uberAgent.historyPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __uberAgentDrawer: true }, "");
        state.uberAgent.historyPushed = true;
      } catch (_histErr) {
        state.uberAgent.historyPushed = false;
      }
    }

    els.uberAgentDrawer.classList.remove("hidden");
    els.uberAgentDrawer.setAttribute("aria-hidden", "false");
    if (els.uberAgentDrawer.style) {
      els.uberAgentDrawer.style.transform = "";
    }
    els.uberAgentToggleBtn.classList.add("is-open");
    els.uberAgentToggleBtn.setAttribute("aria-expanded", "true");

    updateUberTriggerDot();
    updateUberContextPill();
    updateUberComposerControls();
    autoResizeUberInput();

    if (state.uberAgent.stateData) {
      renderUberAgentState(state.uberAgent.stateData);
    }
    void fetchUberAgentState({ silent: false });
    syncUberPollingTimers();
    if (typeof onUberDrawerOpenForIdeMirror === "function") {
      onUberDrawerOpenForIdeMirror();
    }

    const inIdeMode = typeof isUberIdeModeActive === "function" && isUberIdeModeActive();
    const isMobileViewport =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(max-width: 640px)").matches;
    if (
      !inIdeMode &&
      !isMobileViewport &&
      focusInput &&
      els.uberAgentInput &&
      typeof els.uberAgentInput.focus === "function"
    ) {
      els.uberAgentInput.focus();
    }
  }

