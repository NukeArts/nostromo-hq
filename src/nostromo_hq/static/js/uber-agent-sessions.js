  /* ========================================================================
     Uber Agent Chats Switcher Sheet (TKT-0304)
     ======================================================================== */

  function setUberSessionsError(message) {
    state.uberAgent.sessionsError = message ? String(message) : null;
    if (!els.uberSessionsError || !els.uberSessionsErrorText) {
      return;
    }
    if (state.uberAgent.sessionsError) {
      els.uberSessionsErrorText.textContent = state.uberAgent.sessionsError;
      els.uberSessionsError.classList.remove("hidden");
    } else {
      els.uberSessionsErrorText.textContent = "";
      els.uberSessionsError.classList.add("hidden");
    }
  }

  function setUberSessionsSwitchConfirm(sessionId, sessionTitle) {
    state.uberAgent.pendingSwitchSessionId = sessionId || null;
    if (!els.uberSessionsSwitchConfirm) {
      return;
    }
    const open = Boolean(sessionId);
    els.uberSessionsSwitchConfirm.classList.toggle("hidden", !open);
    if (els.uberSessionsSwitchConfirmText) {
      els.uberSessionsSwitchConfirmText.textContent = open
        ? `Stop active turn & switch to "${sessionTitle || "chat"}"?`
        : "Stop active turn & switch chat?";
    }
  }

  function openUberSessionsSheet({ fromPopstate = false } = {}) {
    if (!els.uberSessionsSheet || state.uberAgent.sessionsOpen) {
      return;
    }
    hideDarkTooltip();
    setUberResetConfirmOpen(false);
    setUberSessionsSwitchConfirm(null);
    setUberSessionsError(null);
    state.uberAgent.sessionsOpen = true;
    const historyState = window.history.state;
    if (!fromPopstate && historyState?.__uberAgentDrawer && !historyState.__uberAgentSessions) {
      pushModalHistoryEntry("__uberAgentSessions");
    }

    els.uberSessionsBackdrop?.classList.remove("hidden");
    for (const child of els.uberAgentDrawer.children) {
      if (child !== els.uberSessionsSheet) child.inert = true;
    }

    els.uberSessionsSheet.classList.remove("hidden");
    els.uberSessionsSheet.setAttribute("aria-hidden", "false");
    if (els.uberSessionsBtn) {
      els.uberSessionsBtn.setAttribute("aria-expanded", "true");
    }

    renderUberSessionsList();
    void fetchUberSessionsList();
    if (els.uberSessionsCloseBtn && typeof els.uberSessionsCloseBtn.focus === "function") {
      els.uberSessionsCloseBtn.focus();
    }
  }

  function closeUberSessionsSheet({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!state.uberAgent.sessionsOpen && (!els.uberSessionsSheet || els.uberSessionsSheet.classList.contains("hidden"))) {
      return;
    }
    if (!fromPopstate && window.history.state?.__uberAgentSessions) {
      if (state.uberAgent.sessionsDismissFocus !== null) return;
      state.uberAgent.sessionsDismissFocus = restoreFocus;
      window.history.back();
      return;
    }
    hideDarkTooltip();
    state.uberAgent.sessionsOpen = false;
    state.uberAgent.sessionsDismissFocus = null;
    els.uberSessionsBackdrop?.classList.add("hidden");
    for (const child of els.uberAgentDrawer.children) {
      if (child !== els.uberSessionsSheet) child.inert = false;
    }
    setUberSessionsSwitchConfirm(null);
    if (els.uberSessionsSheet) {
      els.uberSessionsSheet.classList.add("hidden");
      els.uberSessionsSheet.setAttribute("aria-hidden", "true");
    }
    if (els.uberSessionsBtn) {
      els.uberSessionsBtn.setAttribute("aria-expanded", "false");
    }
    if (restoreFocus && els.uberSessionsBtn && typeof els.uberSessionsBtn.focus === "function") {
      els.uberSessionsBtn.focus();
    }
  }

  function createTrashIconSvg() {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute(
      "d",
      "M3 4.5h10M6 4.5V3.25c0-.41.34-.75.75-.75h2.5c.41 0 .75.34.75.75V4.5m-5.5 0 .6 8.1c.04.5.46.9.96.9h3.88c.5 0 .92-.4.96-.9l.6-8.1"
    );
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.4");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    svg.appendChild(path);
    return svg;
  }

  function renderUberSessionsList() {
    const uberList = els.uberSessionsUberList;
    const ideList = els.uberSessionsIdeList;
    if (!uberList || !ideList) {
      return;
    }

    uberList.textContent = "";
    ideList.textContent = "";

    const data = state.uberAgent.sessionsData;
    if (state.uberAgent.sessionsLoading && !data) {
      for (let i = 0; i < 3; i += 1) {
        uberList.appendChild(el("div", "uber-sessions-skeleton"));
      }
      return;
    }

    const sessions = (data && Array.isArray(data.sessions) && data.sessions) || [];
    if (sessions.length === 0) {
      uberList.appendChild(el("p", "uber-sessions-empty", "No saved chats yet."));
    } else {
      for (const item of sessions) {
        const row = el("div", item.is_active ? "uber-session-row is-active" : "uber-session-row");
        row.dataset.sessionId = item.session_id;

        const selectBtn = el("button", "uber-session-select");
        selectBtn.type = "button";
        selectBtn.setAttribute("aria-label", `Switch to chat ${item.title || "New chat"}`);

        const top = el("div", "uber-session-row-top");
        top.appendChild(el("span", "uber-session-row-title", item.title || "New chat"));

        const badges = el("span", "uber-session-row-badges");
        if (item.is_active && item.status === "running") {
          badges.appendChild(el("span", "uber-session-badge uber-session-badge-live", "Running"));
        } else if (item.is_active) {
          badges.appendChild(el("span", "uber-session-badge uber-session-badge-active", "Active"));
        }
        if (badges.childNodes.length > 0) {
          top.appendChild(badges);
        }
        selectBtn.appendChild(top);

        const count = Number.isFinite(item.message_count) ? item.message_count : 0;
        const rel = formatUberRelativeTime(item.updated_at);
        const metaParts = [];
        if (rel) metaParts.push(rel);
        metaParts.push(count === 1 ? "1 msg" : `${count} msgs`);
        selectBtn.appendChild(el("div", "uber-session-row-meta", metaParts.join(" · ")));

        if (item.preview) {
          selectBtn.appendChild(el("div", "uber-session-row-preview", item.preview));
        }

        selectBtn.addEventListener("click", () => {
          void handleUberSessionSelect(item);
        });
        row.appendChild(selectBtn);

        const deleteBtn = el("button", "uber-session-delete");
        deleteBtn.type = "button";
        deleteBtn.setAttribute("aria-label", `Delete chat ${item.title || "New chat"}`);
        deleteBtn.appendChild(createTrashIconSvg());
        const isRunningSession = Boolean(item.is_active && item.status === "running");
        if (isRunningSession) {
          deleteBtn.disabled = true;
          setCustomTooltip(deleteBtn, "Cannot delete while running", "Cannot delete while running");
        } else {
          setCustomTooltip(deleteBtn, "Delete chat", "Delete chat");
          deleteBtn.addEventListener("click", () => {
            void handleUberSessionDelete(item.session_id);
          });
        }
        row.appendChild(deleteBtn);
        uberList.appendChild(row);
      }
    }

    const pinnedId = (data && data.ide_pinned_conversation_id) || null;
    const ideAutoSync = data ? data.ide_auto_sync !== false : true;
    const isAutoFollow = ideAutoSync && !pinnedId;

    const autoBtn = el(
      "button",
      isAutoFollow ? "uber-ide-session-btn is-linked" : "uber-ide-session-btn"
    );
    autoBtn.type = "button";
    autoBtn.id = "uber-ide-auto-follow-btn";
    const autoTop = el("div", "uber-session-row-top");
    autoTop.appendChild(el("span", "uber-session-row-title", "Auto-follow latest"));
    if (isAutoFollow) {
      const autoBadges = el("span", "uber-session-row-badges");
      autoBadges.appendChild(el("span", "uber-session-badge uber-session-badge-active", "Auto"));
      autoTop.appendChild(autoBadges);
    }
    autoBtn.appendChild(autoTop);
    autoBtn.appendChild(
      el("div", "uber-session-row-meta", "Follow the most recently active IDE conversation")
    );
    autoBtn.addEventListener("click", () => {
      void handleUberIdeSessionSelect(null);
    });
    ideList.appendChild(autoBtn);

    const ideSessions = (data && Array.isArray(data.ide_sessions) && data.ide_sessions) || [];
    if (ideSessions.length === 0) {
      ideList.appendChild(el("p", "uber-sessions-empty", "No recent IDE chats detected."));
      return;
    }

    for (const ide of ideSessions) {
      const isPinned = Boolean(pinnedId && pinnedId === ide.conversation_id);
      const isLinked = Boolean(ide.is_linked || isPinned);
      const isRunning = ide.live_status === "running";

      const ideBtn = el(
        "button",
        isLinked ? "uber-ide-session-btn is-linked" : "uber-ide-session-btn"
      );
      ideBtn.type = "button";
      ideBtn.dataset.ideConversationId = ide.conversation_id;

      const top = el("div", "uber-session-row-top");
      const titleWrap = el("span", "uber-ide-session-title-wrap");
      const dotClass = isRunning
        ? "uber-ide-dot is-running"
        : isLinked
          ? "uber-ide-dot is-linked"
          : "uber-ide-dot";
      titleWrap.appendChild(el("span", dotClass));
      titleWrap.appendChild(el("span", "uber-session-row-title", ide.title || ide.conversation_id));
      top.appendChild(titleWrap);

      const badges = el("span", "uber-session-row-badges");
      if (isRunning) {
        badges.appendChild(el("span", "uber-session-badge uber-session-badge-live", "Live"));
      }
      if (isLinked) {
        badges.appendChild(
          el("span", "uber-session-badge uber-session-badge-active", isPinned ? "Pinned" : "Linked")
        );
      }
      if (badges.childNodes.length > 0) {
        top.appendChild(badges);
      }
      ideBtn.appendChild(top);

      const metaParts = [];
      const rel = formatUberRelativeTime(ide.updated_at);
      if (rel) metaParts.push(rel);
      metaParts.push(isRunning ? "Running" : "Idle");
      ideBtn.appendChild(el("div", "uber-session-row-meta", metaParts.join(" · ")));

      ideBtn.addEventListener("click", () => {
        void handleUberIdeSessionSelect(ide.conversation_id);
      });
      ideList.appendChild(ideBtn);
    }
  }

  async function fetchUberSessionsList() {
    state.uberAgent.sessionsLoading = true;
    renderUberSessionsList();
    try {
      const response = await fetch("/api/uber-agent/sessions", {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        setUberSessionsError(`Failed to load chats (HTTP ${response.status}).`);
        return;
      }
      const data = await response.json();
      state.uberAgent.sessionsData = data;
      setUberSessionsError(null);
    } catch (err) {
      setUberSessionsError(err instanceof Error ? err.message : "Network error loading chats.");
    } finally {
      state.uberAgent.sessionsLoading = false;
      renderUberSessionsList();
    }
  }

  async function handleUberSessionSelect(item) {
    if (!item || !item.session_id) {
      return;
    }
    if (item.is_active) {
      closeUberSessionsSheet({ restoreFocus: true });
      return;
    }
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    if (isRunning) {
      setUberSessionsSwitchConfirm(item.session_id, item.title);
      return;
    }
    await performUberSessionSwitch(item.session_id, false);
  }

  async function performUberSessionSwitch(sessionId, stopRunning) {
    if (!sessionId || state.uberAgent.sessionsBusy) {
      return;
    }
    state.uberAgent.sessionsBusy = true;
    setUberSessionsError(null);
    try {
      const response = await fetch(
        `/api/uber-agent/sessions/${encodeURIComponent(sessionId)}/switch`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({ stop_running: Boolean(stopRunning) }),
        }
      );
      let payload = null;
      try {
        payload = await response.json();
      } catch (_parseErr) {
        payload = null;
      }
      if (!response.ok) {
        if (response.status === 409 && !stopRunning) {
          setUberSessionsSwitchConfirm(sessionId, "");
          return;
        }
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : `Failed to switch chat (HTTP ${response.status}).`;
        setUberSessionsError(detail);
        return;
      }
      setUberSessionsSwitchConfirm(null);
      state.uberAgent.resetGeneration += 1;
      state.uberAgent.expandedStepIds.clear();
      state.uberAgent.liveStepsExpanded = false;
      state.uberAgent.completedSignature = "";
      state.uberAgent.lastLiveSignature = "";
      state.uberAgent.lastLiveStepsSignature = "";
      state.uberAgent.lastLivePartial = null;
      if (payload) {
        renderUberAgentState(payload);
      }
      closeUberSessionsSheet({ restoreFocus: false });
      scrollUberThreadToBottom({ smooth: false });
    } catch (err) {
      setUberSessionsError(err instanceof Error ? err.message : "Network error switching chat.");
    } finally {
      state.uberAgent.sessionsBusy = false;
    }
  }

  async function handleUberSessionDelete(sessionId) {
    if (!sessionId || state.uberAgent.sessionsBusy) {
      return;
    }
    state.uberAgent.sessionsBusy = true;
    setUberSessionsError(null);
    try {
      const response = await fetch(`/api/uber-agent/sessions/${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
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
            : `Failed to delete chat (HTTP ${response.status}).`;
        setUberSessionsError(detail);
        return;
      }
      if (payload) {
        state.uberAgent.completedSignature = "";
        renderUberAgentState(payload);
      }
      await fetchUberSessionsList();
    } catch (err) {
      setUberSessionsError(err instanceof Error ? err.message : "Network error deleting chat.");
    } finally {
      state.uberAgent.sessionsBusy = false;
    }
  }

  async function handleUberIdeSessionSelect(conversationId) {
    if (state.uberAgent.sessionsBusy) {
      return;
    }
    state.uberAgent.sessionsBusy = true;
    setUberSessionsError(null);
    try {
      const response = await fetch("/api/uber-agent/ide-sync/select", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ conversation_id: conversationId }),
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
            : `Failed to select IDE chat (HTTP ${response.status}).`;
        setUberSessionsError(detail);
        return;
      }
      if (payload) {
        state.uberAgent.completedSignature = "";
        renderUberAgentState(payload);
      }
      closeUberSessionsSheet({ restoreFocus: false });
      scrollUberThreadToBottom({ smooth: false });
    } catch (err) {
      setUberSessionsError(err instanceof Error ? err.message : "Network error selecting IDE chat.");
    } finally {
      state.uberAgent.sessionsBusy = false;
    }
  }

  function trapUberSessionsFocus(event) {
    const buttons = Array.from(els.uberSessionsSheet.querySelectorAll("button:not(:disabled)"))
      .filter((button) => button.getClientRects().length > 0);
    const first = buttons[0];
    const last = buttons[buttons.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function bindUberSessionsEvents() {
    els.uberSessionsBackdrop?.addEventListener("click", () => closeUberSessionsSheet());
    if (els.uberSessionsBtn) {
      els.uberSessionsBtn.addEventListener("click", () => {
        if (state.uberAgent.sessionsOpen) {
          closeUberSessionsSheet({ restoreFocus: true });
        } else {
          openUberSessionsSheet();
        }
      });
    }
    if (els.uberSessionsCloseBtn) {
      els.uberSessionsCloseBtn.addEventListener("click", () => {
        closeUberSessionsSheet({ restoreFocus: true });
      });
    }
    if (els.uberSessionsNewChatBtn) {
      els.uberSessionsNewChatBtn.addEventListener("click", () => {
        closeUberSessionsSheet({ restoreFocus: false });
        void handleUberAgentReset();
      });
    }
    if (els.uberSessionsSwitchConfirmBtn) {
      els.uberSessionsSwitchConfirmBtn.addEventListener("click", () => {
        const targetId = state.uberAgent.pendingSwitchSessionId;
        if (targetId) {
          void performUberSessionSwitch(targetId, true);
        }
      });
    }
    if (els.uberSessionsSwitchCancelBtn) {
      els.uberSessionsSwitchCancelBtn.addEventListener("click", () => {
        setUberSessionsSwitchConfirm(null);
      });
    }
    if (els.uberSessionsErrorDismiss) {
      els.uberSessionsErrorDismiss.addEventListener("click", () => {
        setUberSessionsError(null);
      });
    }
  }
