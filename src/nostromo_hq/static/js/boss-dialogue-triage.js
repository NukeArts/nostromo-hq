  async function handleStartCrewClick({ allowDone = false } = {}) {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const isResearch = isResearchProject(detail.project);
    const ticketIdKey = String(detail.id);
    const ticketKey = detail.ticket_key || `#${ticketIdKey}`;
    if (
      state.bossReopeningTicketIds.has(ticketIdKey) ||
      state.bossLaunchingTicketIds.has(ticketIdKey)
    ) {
      return;
    }
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";
    if (isDone && !allowDone) {
      return;
    }

    hideDarkTooltip();
    state.bossLaunchingTicketIds.add(ticketIdKey);
    state.bossCrewLaunchSeq += 1;
    if (state.bossRerunDoneConfirmTicketId === ticketIdKey) {
      state.bossRerunDoneConfirmTicketId = null;
    }
    delete state.bossReopenedSuppressedRuns[ticketIdKey];
    delete state.bossDismissedFrictionRuns[ticketIdKey];
    clearBossCrewNoticeTimer(ticketIdKey);
    delete state.bossCrewNotices[ticketIdKey];
    renderBossCrewControls(detail);

    try {
      const requestPayload = isResearch
        ? {}
        : {
          skip_ui: Boolean(els.bossCrewSkipUi && els.bossCrewSkipUi.checked),
        };
      if (allowDone) {
        requestPayload.allow_done = true;
      }
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(ticketIdKey)}/start-crew`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify(requestPayload),
        }
      );
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        const errMsg =
          body && typeof body.detail === "string"
            ? body.detail
            : isResearch
              ? `Failed to start research (HTTP ${response.status})`
              : `Failed to start crew (HTTP ${response.status})`;
        throw new Error(errMsg);
      }

      state.bossLaunchingTicketIds.delete(ticketIdKey);
      state.bossCrewLaunchSeq += 1;
      delete state.bossDismissedFrictionRuns[ticketIdKey];

      const existingRuns =
        state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
      const filteredRuns = existingRuns.filter(
        (run) => !crewRunMatchesTicket(run, detail, (body && body.ticket_key) || ticketKey)
      );
      const nextCrew = {
        status: "ok",
        error: null,
        max_concurrent_crews: getMaxConcurrentCrews(),
        active_projects: Array.from(
          new Set([...(state.latestCrew?.active_projects || []), body.project])
        ).sort(),
        runs: [body, ...filteredRuns],
      };

      clearBossCrewNoticeTimer(ticketIdKey);
      state.bossCrewNotices[ticketIdKey] = {
        message: isResearch
          ? `Launched read-only research for ${body.ticket_key} (PID ${body.pid ?? "?"}). Output refreshes automatically.`
          : `Launched nostromo-crew for ${body.ticket_key} (PID ${body.pid ?? "?"}). Output refreshes automatically.`,
        isDanger: false,
        variant: "warn",
        isLaunchNotice: true,
        isTransientReopenNotice: false,
        ticketKey: body.ticket_key,
      };
      renderCrewRuns(nextCrew);
    } catch (err) {
      state.bossLaunchingTicketIds.delete(ticketIdKey);
      const message = err instanceof Error ? err.message : "Failed to start agent crew";
      clearBossCrewNoticeTimer(ticketIdKey);
      state.bossCrewNotices[ticketIdKey] = {
        message,
        isDanger: true,
        variant: "danger",
        isLaunchNotice: false,
        isTransientReopenNotice: false,
        ticketKey,
      };
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId) &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        renderBossCrewControls(state.selectedBossTicketDetail);
      }
    }
  }

  const BOSS_TRIAGE_WATCHED_STATUSES = new Set(["blocked", "done"]);
  const BOSS_TRIAGE_COPY = {
    awaiting: {
      label: "Awaiting Boss triage…",
      tooltip:
        "Latest comment is from the ticket author — Boss Comment Watcher will triage automatically on the next autopilot sweep.",
    },
    handled: {
      label: "Handled by Boss",
      tooltip: "Boss has already replied to the latest author comment on this ticket.",
    },
  };

  function deriveBossDialogueTriageState(detail) {
    if (!detail || typeof detail !== "object") {
      return "none";
    }
    const status = String(detail.status || "").trim().toLowerCase();
    if (!BOSS_TRIAGE_WATCHED_STATUSES.has(status)) {
      return "none";
    }
    const context = Array.isArray(detail.context) ? detail.context : [];
    const comments = context.filter(
      (entry) => String(entry && entry.kind ? entry.kind : "").trim().toLowerCase() === "comment"
    );
    if (comments.length === 0) {
      return "none";
    }
    let lastUserIdx = -1;
    let lastBossIdx = -1;
    for (let i = 0; i < comments.length; i += 1) {
      const role = String(comments[i] && comments[i].role ? comments[i].role : "")
        .trim()
        .toLowerCase();
      if (role === "user") {
        lastUserIdx = i;
      } else if (role === "boss") {
        lastBossIdx = i;
      }
    }
    if (lastUserIdx === -1) {
      return "none";
    }
    if (lastUserIdx === comments.length - 1) {
      return "awaiting";
    }
    if (lastBossIdx > lastUserIdx) {
      return "handled";
    }
    return "none";
  }

  function renderBossDialogueTriageStatus(detail) {
    const pill = els.bossDialogueTriageStatus;
    if (!pill) {
      return "none";
    }
    const triageState = deriveBossDialogueTriageState(detail);
    pill.setAttribute("data-triage-state", triageState);
    if (pill.dataset) {
      pill.dataset.triageState = triageState;
    }
    pill.classList.remove("is-awaiting", "is-handled");
    if (triageState === "awaiting" || triageState === "handled") {
      const meta = BOSS_TRIAGE_COPY[triageState];
      pill.textContent = meta.label;
      pill.classList.add(triageState === "awaiting" ? "is-awaiting" : "is-handled");
      pill.classList.remove("hidden");
      setCustomTooltip(pill, meta.tooltip);
    } else {
      pill.textContent = "";
      pill.classList.add("hidden");
      setCustomTooltip(pill, "");
    }
    return triageState;
  }

  function getBossDialogueScrollContainer() {
    return els.bossDialogueViewport || els.bossDialogueThread || null;
  }

  function getBossDialogueScrollMetrics(container) {
    if (!container) {
      return {
        scrollTop: 0,
        scrollLeft: 0,
        scrollHeight: 0,
        clientHeight: 0,
        maxScrollTop: 0,
        distanceFromBottom: 0,
        hasOverflow: false,
        hasLayoutMetrics: false,
      };
    }
    const scrollTop =
      typeof container.scrollTop === "number" && Number.isFinite(container.scrollTop)
        ? Math.max(0, container.scrollTop)
        : 0;
    const scrollLeft =
      typeof container.scrollLeft === "number" && Number.isFinite(container.scrollLeft)
        ? Math.max(0, container.scrollLeft)
        : 0;
    const scrollHeight =
      typeof container.scrollHeight === "number" && Number.isFinite(container.scrollHeight)
        ? Math.max(0, container.scrollHeight)
        : 0;
    const clientHeight =
      typeof container.clientHeight === "number" && Number.isFinite(container.clientHeight)
        ? Math.max(0, container.clientHeight)
        : 0;
    const hasLayoutMetrics = scrollHeight > 0 && clientHeight > 0;
    const maxScrollTop = hasLayoutMetrics ? Math.max(0, scrollHeight - clientHeight) : 0;
    const hasOverflow = hasLayoutMetrics && maxScrollTop > 1;
    const distanceFromBottom = hasLayoutMetrics ? Math.max(0, maxScrollTop - scrollTop) : 0;
    return {
      scrollTop,
      scrollLeft,
      scrollHeight,
      clientHeight,
      maxScrollTop,
      distanceFromBottom,
      hasOverflow,
      hasLayoutMetrics,
    };
  }

  function scrollBossDialogueToBottom(container, { smooth = false } = {}) {
    if (!container) {
      return;
    }
    const metrics = getBossDialogueScrollMetrics(container);
    const targetTop = metrics.maxScrollTop;
    if (smooth && typeof container.scrollTo === "function") {
      container.scrollTo({
        top: targetTop,
        behavior: getScrollBehavior(),
      });
    } else {
      container.scrollTop = targetTop;
    }
    if (container.dataset) {
      container.dataset.scrollAutoFollowed = "1";
    }
  }

  function updateBossDialogueJumpLatest() {
    const btn = els.bossDialogueJumpLatest;
    if (!btn) {
      return;
    }
    const viewport = els.bossDialogueViewport;
    if (
      !viewport ||
      !state.selectedBossTicketDetail ||
      (els.bossDialogueDetail && els.bossDialogueDetail.classList.contains("hidden"))
    ) {
      btn.classList.add("hidden");
      return;
    }
    const metrics = getBossDialogueScrollMetrics(viewport);
    const shouldShow =
      metrics.hasOverflow &&
      metrics.distanceFromBottom > BOSS_DIALOGUE_JUMP_LATEST_THRESHOLD_PX;
    btn.classList.toggle("hidden", !shouldShow);
  }

  function buildBossDialogueEntryNode(
    detail,
    entry,
    origIdx,
    { clamp = true, noteIdPrefix = "boss-msg" } = {}
  ) {
    const entryKey = `ticket-msg|${detail.id}|${entry.id ?? origIdx}|${entry.created_at || ""}`;
    const roleClass =
      entry.role === "boss" ? "is-boss" : entry.role === "user" ? "is-user" : "";
    const li = el("li", `boss-dialogue-msg ${roleClass}`.trim());
    li.setAttribute("data-context-entry-key", entryKey);

    const hdr = el("div", "boss-dialogue-msg-header");
    const leftMeta = el("div", "boss-dialogue-meta-group");
    const roleVariant =
      entry.role === "boss" ? "info" : entry.role === "user" ? "ok" : "neutral";
    const roleLabel = formatActorRoleLabel(entry.role);
    leftMeta.appendChild(el("span", `badge badge-${roleVariant}`, roleLabel));

    const kindLabel = formatTimelineKindLabel(entry.kind);
    const detailMetaParts = [kindLabel, entry.artifact_path].filter(Boolean);
    if (detailMetaParts.length > 0) {
      leftMeta.appendChild(el("span", "panel-meta mono", detailMetaParts.join(" · ")));
    }
    hdr.appendChild(leftMeta);
    hdr.appendChild(el("span", "panel-meta mono", formatTimestamp(entry.created_at)));

    const isStatusChange =
      String(entry.kind || "").trim().toLowerCase() === "status_change";
    const displayContent = isStatusChange
      ? formatStatusChangeContent(entry.content)
      : entry.content;

    li.appendChild(hdr);
    li.appendChild(
      createClampableMarkdown({
        text: displayContent,
        fallback: "—",
        clampClass: "md-clamped-msg",
        maxLines: MSG_CLAMP_4_LINES,
        maxChars: MSG_CLAMP_4_CHARS,
        key: entryKey,
        bodyClass: "boss-dialogue-msg-body",
        noteIdPrefix,
        allowClamp: clamp,
        project: detail.project || "",
      })
    );
    return li;
  }

  function renderBossDialogueModal(detail, { resetScroll = false } = {}) {
    if (!state.bossDialogueModalOpen || !els.bossDialogueModalThread) {
      return;
    }
    if (!detail) {
      closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      return;
    }

    state.bossDialogueModalTicketId = String(detail.id);
    const allEntries = Array.isArray(detail.context) ? detail.context : [];
    const dialogueEntries = allEntries.filter(
      (entry) => entry.kind === "comment" && (entry.role === "boss" || entry.role === "user")
    );
    const visibleEntries =
      state.bossDialogueMode === "chat" ? dialogueEntries : allEntries;

    if (els.bossDialogueModalKey) {
      els.bossDialogueModalKey.textContent = detail.ticket_key || "—";
    }
    if (els.bossDialogueModalTitle) {
      els.bossDialogueModalTitle.textContent = detail.title || "—";
    }
    if (els.bossDialogueModalModeChat) {
      const isChat = state.bossDialogueMode === "chat";
      els.bossDialogueModalModeChat.classList.toggle("is-active", isChat);
      els.bossDialogueModalModeChat.setAttribute("aria-pressed", String(isChat));
    }
    if (els.bossDialogueModalModeAll) {
      const isAll = state.bossDialogueMode === "all";
      els.bossDialogueModalModeAll.classList.toggle("is-active", isAll);
      els.bossDialogueModalModeAll.setAttribute("aria-pressed", String(isAll));
    }
    if (els.bossDialogueModalCount) {
      els.bossDialogueModalCount.textContent =
        state.bossDialogueMode === "chat"
          ? `${dialogueEntries.length} dialogue (${allEntries.length} total)`
          : `${allEntries.length} timeline entries`;
    }

    const modalThreadEl = els.bossDialogueModalThread;
    const modalBodyEl = els.bossDialogueModalBody;
    const nextFingerprint = buildBossDialogueThreadFingerprint(
      detail,
      state.bossDialogueMode,
      true,
      visibleEntries.length,
      visibleEntries,
      0
    );
    const prevFingerprint =
      typeof modalThreadEl.getAttribute === "function"
        ? modalThreadEl.getAttribute("data-render-fingerprint")
        : null;
    const hasModalChildren = Boolean(
      (modalThreadEl.children && modalThreadEl.children.length > 0) ||
      (modalThreadEl.childNodes && modalThreadEl.childNodes.length > 0)
    );
    if (prevFingerprint === nextFingerprint && hasModalChildren) {
      if (resetScroll && modalBodyEl) {
        modalBodyEl.scrollTop = 0;
        modalBodyEl.scrollLeft = 0;
      }
      return;
    }

    const prevModalTicketId =
      typeof modalThreadEl.getAttribute === "function"
        ? modalThreadEl.getAttribute("data-rendered-ticket-id") || ""
        : "";
    const sameModalTicket = prevModalTicketId === String(detail.id);
    const prevMetrics = getBossDialogueScrollMetrics(modalBodyEl);

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) return;
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            clearNode(target);
            for (const child of nodes) {
              if (child !== null && child !== undefined) target.appendChild(child);
            }
          }
        };

    if (visibleEntries.length === 0) {
      const emptyLi = el("li", "workload-idle-strip");
      emptyLi.textContent =
        state.bossDialogueMode === "chat"
          ? "No Boss ↔ Author dialogue yet — ask the author about the reasoning below."
          : "No timeline entries recorded yet.";
      swapChildren(modalThreadEl, emptyLi);
    } else {
      const frag =
        typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : null;
      const nodes = [];
      for (let i = 0; i < visibleEntries.length; i += 1) {
        const li = buildBossDialogueEntryNode(detail, visibleEntries[i], i, {
          clamp: false,
          noteIdPrefix: "boss-modal-msg",
        });
        if (frag) {
          frag.appendChild(li);
        } else {
          nodes.push(li);
        }
      }
      if (frag) {
        swapChildren(modalThreadEl, frag);
      } else {
        swapChildren(modalThreadEl, ...nodes);
      }
    }

    if (typeof modalThreadEl.setAttribute === "function") {
      modalThreadEl.setAttribute("data-render-fingerprint", nextFingerprint);
      modalThreadEl.setAttribute("data-rendered-ticket-id", String(detail.id));
    }
    if (modalBodyEl && typeof modalBodyEl.setAttribute === "function") {
      modalBodyEl.setAttribute("data-rendered-ticket-id", String(detail.id));
    }

    if (modalBodyEl) {
      if (resetScroll || !sameModalTicket) {
        modalBodyEl.scrollTop = 0;
        modalBodyEl.scrollLeft = 0;
      } else if (
        prevMetrics.hasLayoutMetrics &&
        prevMetrics.hasOverflow &&
        prevMetrics.distanceFromBottom <= BOSS_DIALOGUE_AUTO_FOLLOW_THRESHOLD_PX
      ) {
        scrollBossDialogueToBottom(modalBodyEl, { smooth: false });
      } else {
        modalBodyEl.scrollTop = prevMetrics.scrollTop;
        modalBodyEl.scrollLeft = prevMetrics.scrollLeft;
      }
    }
  }

  function openBossDialogueModal(triggerEl = null) {
    if (
      !state.selectedBossTicketDetail ||
      !els.bossDialogueModalBackdrop ||
      !els.bossDialogueModal
    ) {
      return;
    }
    hideDarkTooltip();
    state.bossDialogueModalOpen = true;
    state.bossDialogueModalTicketId = String(state.selectedBossTicketDetail.id);
    state.bossDialogueModalTriggerEl =
      triggerEl || els.bossDialogueExpandBtn || document.activeElement || null;

    if (
      !state.bossDialogueModalHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __bossDialogueModal: true }, "");
        state.bossDialogueModalHistoryPushed = true;
      } catch (_histErr) {
        state.bossDialogueModalHistoryPushed = false;
      }
    }

    els.bossDialogueModalBackdrop.classList.remove("hidden");
    els.bossDialogueModalBackdrop.setAttribute("aria-hidden", "false");
    syncModalBodyLock();

    renderBossDialogueModal(state.selectedBossTicketDetail, { resetScroll: true });

    if (els.bossDialogueModalClose && typeof els.bossDialogueModalClose.focus === "function") {
      els.bossDialogueModalClose.focus();
    } else if (typeof els.bossDialogueModal.focus === "function") {
      els.bossDialogueModal.focus();
    }
  }

  function closeBossDialogueModal({
    restoreFocus = true,
    fromPopstate = false,
    preserveNavigation = false,
  } = {}) {
    if (!state.bossDialogueModalOpen) {
      return;
    }
    const prevTrigger = state.bossDialogueModalTriggerEl || els.bossDialogueExpandBtn;

    state.bossDialogueModalOpen = false;
    state.bossDialogueModalTicketId = null;
    state.bossDialogueModalTriggerEl = null;

    hideDarkTooltip();
    if (els.bossDialogueModalBackdrop) {
      els.bossDialogueModalBackdrop.classList.add("hidden");
      els.bossDialogueModalBackdrop.setAttribute("aria-hidden", "true");
    }
    if (
      els.bossDialogueModalThread &&
      typeof els.bossDialogueModalThread.removeAttribute === "function"
    ) {
      els.bossDialogueModalThread.removeAttribute("data-render-fingerprint");
      els.bossDialogueModalThread.removeAttribute("data-rendered-ticket-id");
    }
    if (
      els.bossDialogueModalBody &&
      typeof els.bossDialogueModalBody.removeAttribute === "function"
    ) {
      els.bossDialogueModalBody.removeAttribute("data-rendered-ticket-id");
    }
    syncModalBodyLock();

    if (state.bossDialogueModalHistoryPushed) {
      state.bossDialogueModalHistoryPushed = false;
      if (!fromPopstate && typeof window !== "undefined" && window.history) {
        if (!preserveNavigation && typeof window.history.back === "function") {
          state.bossDialogueModalIgnoringPopstate = true;
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.bossDialogueModalIgnoringPopstate = false;
            state.ignoringOverlayPopstate = false;
          }
        } else if (
          typeof window.history.replaceState === "function" &&
          window.history.state &&
          typeof window.history.state === "object" &&
          window.history.state.__bossDialogueModal
        ) {
          const cleaned = { ...window.history.state };
          delete cleaned.__bossDialogueModal;
          try {
            window.history.replaceState(
              Object.keys(cleaned).length > 0 ? cleaned : null,
              ""
            );
          } catch (_replaceErr) {
            // ignore history replace errors
          }
        }
      }
    }

    if (restoreFocus) {
      const targetFocus =
        (prevTrigger &&
          prevTrigger.isConnected !== false &&
          typeof prevTrigger.focus === "function" &&
          prevTrigger) ||
        (els.bossDialogueExpandBtn &&
          els.bossDialogueExpandBtn.isConnected !== false &&
          typeof els.bossDialogueExpandBtn.focus === "function" &&
          els.bossDialogueExpandBtn) ||
        null;
      if (targetFocus) {
        targetFocus.focus();
      }
    }
  }

  function setBossDialogueMode(nextMode, { fromModal = false } = {}) {
    const resolvedMode = nextMode === "all" ? "all" : "chat";
    const changed = state.bossDialogueMode !== resolvedMode;
    state.bossDialogueMode = resolvedMode;
    if (changed) {
      state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
    }
    if (state.selectedBossTicketDetail) {
      renderBossTicketDetail(state.selectedBossTicketDetail);
      if (fromModal && state.bossDialogueModalOpen) {
        renderBossDialogueModal(state.selectedBossTicketDetail, { resetScroll: changed });
      }
    }
  }

