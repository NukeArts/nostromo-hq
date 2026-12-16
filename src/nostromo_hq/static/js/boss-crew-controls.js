  function syncCrewElapsedTicker() {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
      return;
    }
    let nodes = null;
    try {
      nodes = document.querySelectorAll("[data-crew-elapsed-run]");
    } catch {
      return;
    }
    const hasLive = Boolean(nodes && nodes.length > 0);
    if (!hasLive) {
      if (state.crewElapsedTimerId !== null) {
        clearInterval(state.crewElapsedTimerId);
        state.crewElapsedTimerId = null;
      }
      return;
    }
    const tick = () => {
      if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
        return;
      }
      let liveNodes = null;
      try {
        liveNodes = document.querySelectorAll("[data-crew-elapsed-run]");
      } catch {
        return;
      }
      for (const elNode of liveNodes || []) {
        if (!elNode || typeof elNode.getAttribute !== "function") continue;
        const runStart = elNode.getAttribute("data-crew-elapsed-run") || "";
        const stageStart = elNode.getAttribute("data-crew-elapsed-stage") || "";
        const prefix = elNode.getAttribute("data-crew-elapsed-prefix") || "";
        const elapsedCompact = formatCompactElapsed(computeElapsedSeconds(runStart));
        let label = "";
        if (prefix === "Running · ") {
          label = `Running · ${elapsedCompact}`;
        } else if (prefix === "standalone") {
          label = elapsedCompact;
        } else if (prefix) {
          label = `${prefix}${elapsedCompact}`;
        } else {
          label = formatCrewSlotElapsedLabel(stageStart, runStart);
        }
        if (label && elNode.textContent !== label) {
          elNode.textContent = label;
        }
        const parentNode = elNode.parentNode;
        if (
          parentNode &&
          typeof parentNode.getAttribute === "function" &&
          parentNode.getAttribute("data-wf-tooltip-base")
        ) {
          const baseTip = parentNode.getAttribute("data-wf-tooltip-base");
          const nextTip = `${baseTip}\nDuration: ${elapsedCompact}`;
          if (parentNode.getAttribute("data-tooltip") !== nextTip) {
            setCustomTooltip(parentNode, nextTip);
          }
        }
      }
    };
    tick();
    if (state.crewElapsedTimerId === null && typeof setInterval === "function") {
      state.crewElapsedTimerId = setInterval(tick, 1000);
    }
  }

  function renderBossBumpButton(detail, { isThisRunning = false, isDone = false, isLaunching = false } = {}) {
    if (!els.bossBumpTicketBtn) return;
    if (!detail || isDone || isThisRunning || isLaunching) {
      els.bossBumpTicketBtn.classList.add("hidden");
      els.bossBumpTicketBtn.classList.remove("is-bumped");
      els.bossBumpTicketBtn.disabled = true;
      setCustomTooltip(els.bossBumpTicketBtn, "");
      return;
    }
    const ticketIdKey = String(detail.id);
    const isBumping = state.bossBumpingTicketIds.has(ticketIdKey);
    const isBumped = Number(detail.priority || 0) > 0;
    els.bossBumpTicketBtn.classList.remove("hidden");
    els.bossBumpTicketBtn.classList.toggle("is-bumped", isBumped);
    els.bossBumpTicketBtn.disabled = isBumping;
    if (isBumping) {
      els.bossBumpTicketBtn.textContent = isBumped ? "Clearing…" : "Bumping…";
    } else if (isBumped) {
      els.bossBumpTicketBtn.textContent = "Bumped ↑ · Unbump";
      setCustomTooltip(
        els.bossBumpTicketBtn,
        "Ticket is prioritized #1 in Autopilot queue — click to unbump back to normal priority"
      );
    } else {
      els.bossBumpTicketBtn.textContent = "Bump ↑";
      setCustomTooltip(
        els.bossBumpTicketBtn,
        "Push this ticket to #1 so Autopilot picks it up next"
      );
    }
  }

  async function handleBossBumpTicketClick() {
    const detail = state.selectedBossTicketDetail;
    if (!detail || !detail.id) return;
    const ticketIdKey = String(detail.id);
    if (state.bossBumpingTicketIds.has(ticketIdKey)) return;
    const isBumped = Number(detail.priority || 0) > 0;
    const action = isBumped ? "unbump" : "bump";
    state.bossBumpingTicketIds.add(ticketIdKey);
    renderBossBumpButton(detail);
    try {
      const resp = await fetch(`/api/tickets/${encodeURIComponent(detail.ticket_key || detail.id)}/${action}`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) {
        const errPayload = await resp.json().catch(() => null);
        throw new Error(
          (errPayload && errPayload.detail) || `Failed to ${action} ticket (HTTP ${resp.status})`
        );
      }
      const updated = await resp.json();
      if (state.selectedBossTicketDetail && String(state.selectedBossTicketDetail.id) === ticketIdKey) {
        state.selectedBossTicketDetail = updated;
        renderBossTicketDetail(updated);
      }
      if (typeof refreshAll === "function") {
        void refreshAll({ quiet: true });
      }
    } catch (err) {
      setNotice(els.bossDialogueError, err && err.message ? err.message : `Could not ${action} ticket`, true);
    } finally {
      state.bossBumpingTicketIds.delete(ticketIdKey);
      if (state.selectedBossTicketDetail && String(state.selectedBossTicketDetail.id) === ticketIdKey) {
        renderBossBumpButton(state.selectedBossTicketDetail);
      }
    }
  }

  function _setBossCrewLiveStripMode(isLiveStrip, ticketRun = null) {
    const barEl =
      els.bossCrewBar ||
      (typeof document !== "undefined" && typeof document.getElementById === "function"
        ? document.getElementById("boss-crew-bar")
        : null);
    if (barEl && barEl.classList) {
      barEl.classList.toggle("is-live-strip", Boolean(isLiveStrip));
    }
    if (els.bossStartCrewBtn && els.bossStartCrewBtn.classList) {
      els.bossStartCrewBtn.classList.toggle("hidden", Boolean(isLiveStrip));
    }
    const chipEl =
      els.bossCrewLlmChip ||
      (typeof document !== "undefined" && typeof document.getElementById === "function"
        ? document.getElementById("boss-crew-llm-chip")
        : null);
    if (!chipEl) return;
    if (!isLiveStrip || !ticketRun || typeof resolveLiveRunPrimaryRuntime !== "function") {
      replaceNodeChildren(chipEl);
      chipEl.classList.add("hidden");
      if (typeof chipEl.removeAttribute === "function") {
        chipEl.removeAttribute("data-provider");
      }
      setCustomTooltip(chipEl, "");
      return;
    }
    const runtime = resolveLiveRunPrimaryRuntime(ticketRun);
    const info =
      runtime && typeof formatCompactLlmInfo === "function"
        ? formatCompactLlmInfo(runtime.model, runtime.effort, runtime.engine)
        : null;
    if (!info) {
      replaceNodeChildren(chipEl);
      chipEl.classList.add("hidden");
      if (typeof chipEl.removeAttribute === "function") {
        chipEl.removeAttribute("data-provider");
      }
      setCustomTooltip(chipEl, "");
      return;
    }
    const dot = el("span", `llm-prov-dot is-${info.provider}`);
    dot.setAttribute("aria-hidden", "true");
    const txt = el("span", "boss-crew-llm-chip-text", info.label);
    replaceNodeChildren(chipEl, dot, txt);
    chipEl.setAttribute("data-provider", info.provider);
    chipEl.classList.remove("hidden");
    const tip =
      typeof formatFullLlmTooltipLine === "function"
        ? formatFullLlmTooltipLine(runtime)
        : info.label;
    setCustomTooltip(chipEl, tip || info.label, `Active LLM: ${info.label}`);
  }

  function _resetBossCrewControlsEmpty() {
    state.bossRerunDoneConfirmTicketId = null;
    setBossCrewSkipToggleVisibility(true);
    setBossStartCrewButtonVariant(false);
    _setBossCrewLiveStripMode(false, null);
    els.bossStartCrewBtn.disabled = true;
    els.bossStartCrewBtn.textContent = "Start Crew";
    setCustomTooltip(els.bossStartCrewBtn, "");
    renderBossBumpButton(null);
    if (typeof renderBossOvernightButton === "function") renderBossOvernightButton(null);
    renderBossReopenButton(null);
    renderBossRerunDoneControls(null);
    setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
    setCustomTooltip(els.bossCrewStatusBadge, "");
    renderBossCrewMeta(null);
    syncBossCrewNotice(null);
    state.bossWorkflowActiveDetail = null;
    renderBossCrewStepper(null);
    renderBossCrewFriction(null, null);
    if (els.bossCrewLogBox) els.bossCrewLogBox.classList.add("hidden");
    if (els.bossCrewLogTail && typeof els.bossCrewLogTail.removeAttribute === "function") {
      els.bossCrewLogTail.removeAttribute("data-log-ticket-id");
    }
  }

  function _renderBossCrewLaunchingState(detail, isResearch, isDone, isReopening) {
    setBossStartCrewButtonVariant(false);
    _setBossCrewLiveStripMode(false, null);
    els.bossStartCrewBtn.disabled = true;
    els.bossStartCrewBtn.textContent = isResearch ? "Starting Research…" : "Starting…";
    setCustomTooltip(els.bossStartCrewBtn, "");
    setBadge(
      els.bossCrewStatusBadge,
      isResearch ? "Starting Research…" : "Starting…",
      "info"
    );
    setCustomTooltip(els.bossCrewStatusBadge, "");
    renderBossCrewMeta(null);
    renderBossBumpButton(detail, { isThisRunning: false, isDone, isLaunching: true });
    if (typeof renderBossOvernightButton === "function") {
      renderBossOvernightButton(detail, { isThisRunning: false, isDone, isLaunching: true });
    }
    renderBossReopenButton(detail, { isThisRunning: false, isReopening, isLaunching: true });
    renderBossRerunDoneControls(detail, {
      isDone,
      isThisRunning: false,
      isLaunching: true,
      isReopening,
      isAllSlotsBusy: false,
      allBusyTip: "",
    });
    state.bossWorkflowActiveDetail = null;
    renderBossCrewStepper(null);
    renderBossCrewFriction(null, detail);
    if (els.bossCrewLogBox) els.bossCrewLogBox.classList.add("hidden");
    if (els.bossCrewLogTail && typeof els.bossCrewLogTail.removeAttribute === "function") {
      els.bossCrewLogTail.removeAttribute("data-log-ticket-id");
    }
  }

  function _renderBossCrewPrimaryState(opts) {
    const {
      isResearch, isThisRunning, isDone, isAllSlotsBusy, isReopening,
      ticketRun, liveRuns, maxSlots, allBusyTip,
    } = opts;
    if (isThisRunning) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = isResearch ? "Research Running…" : "Crew Running…";
      setCustomTooltip(els.bossStartCrewBtn, "");
      const badgeLabel = formatSelectedHeaderCrewBadgeLabel(ticketRun);
      els.bossCrewStatusBadge.textContent = badgeLabel;
      els.bossCrewStatusBadge.className = "badge badge-info is-live-running";
      setCustomTooltip(els.bossCrewStatusBadge, formatCrewRunLiveTooltip(ticketRun), badgeLabel);
      _setBossCrewLiveStripMode(true, ticketRun);
      renderBossCrewMeta(ticketRun);
      return;
    }
    _setBossCrewLiveStripMode(false, null);
    if (isDone) {
      setBossStartCrewButtonVariant(true);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Completed";
      setCustomTooltip(els.bossStartCrewBtn, "");
      if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(
          els.bossCrewStatusBadge,
          isResearch ? "Research Done (exit 0)" : "Shipped (exit 0)",
          "ok"
        );
      } else {
        setBadge(els.bossCrewStatusBadge, "Ticket Done", "ok");
      }
      setCustomTooltip(els.bossCrewStatusBadge, "");
      renderBossCrewMeta(ticketRun);
      return;
    }
    if (isAllSlotsBusy) {
      setBossStartCrewButtonVariant(false);
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "All Crews Busy";
      setCustomTooltip(els.bossStartCrewBtn, allBusyTip, "All Crews Busy");
      const busyBadgeLabel = `${liveRuns.length}/${maxSlots} Crews Busy`;
      setBadge(els.bossCrewStatusBadge, busyBadgeLabel, "warn");
      const busyTip = liveRuns
        .map((run, idx) => `${run.crew_id || `Crew ${idx + 1}`}: ${run.ticket_key} (${run.project})`)
        .join("\n");
      setCustomTooltip(els.bossCrewStatusBadge, busyTip, busyBadgeLabel);
      renderBossCrewMeta(null);
      return;
    }
    setBossStartCrewButtonVariant(false);
    els.bossStartCrewBtn.disabled = isReopening;
    setCustomTooltip(els.bossStartCrewBtn, "");
    const isFailedRun = Boolean(ticketRun && ticketRun.status === "failed");
    els.bossStartCrewBtn.textContent = isResearch
      ? isFailedRun ? "Rerun Research" : "Start Research"
      : isFailedRun ? "Rerun Crew" : "Start Crew";
    if (isFailedRun) {
      setBadge(
        els.bossCrewStatusBadge,
        `Last run failed (exit ${ticketRun.exit_code ?? "?"})`,
        "danger"
      );
    } else if (ticketRun && ticketRun.status === "succeeded") {
      setBadge(els.bossCrewStatusBadge, "Last run succeeded", "ok");
    } else {
      setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
    }
    setCustomTooltip(els.bossCrewStatusBadge, "");
    renderBossCrewMeta(ticketRun);
  }

  function _renderBossCrewLogPanel(detail, ticketRun) {
    if (!els.bossCrewLogBox || !els.bossCrewLogTail || !els.bossCrewLogMeta) return;
    const hasLocalLog = Boolean(
      ticketRun &&
      ((typeof ticketRun.log_file === "string" && ticketRun.log_file.trim()) ||
        (typeof ticketRun.log_tail === "string" && ticketRun.log_tail.trim()))
    );
    if (!hasLocalLog) {
      els.bossCrewLogBox.classList.add("hidden");
      return;
    }
    els.bossCrewLogBox.classList.remove("hidden");
    const nextMetaText = [
      ticketRun.crew_id || null,
      ticketRun.ticket_key,
      ticketRun.status.toUpperCase(),
      ticketRun.pid ? `PID ${ticketRun.pid}` : null,
      `Started ${formatTimestamp(ticketRun.started_at)}`,
    ]
      .filter(Boolean)
      .join(" · ");
    if (els.bossCrewLogMeta.textContent !== nextMetaText) {
      els.bossCrewLogMeta.textContent = nextMetaText;
    }

    const logEl = els.bossCrewLogTail;
    const ticketIdKey = String(detail.id);
    const nextLogText =
      ticketRun.log_tail && ticketRun.log_tail.trim()
        ? ticketRun.log_tail
        : "Crew launched — waiting for log output…";

    const excerpt = buildTextExcerpt(nextLogText, CREW_LOG_EXCERPT_MAX_LINES, true, CREW_LOG_EXCERPT_MAX_CHARS);
    registerReportFullText(`crew-log:${ticketIdKey}`, nextLogText);

    if (els.bossCrewLogDetails) {
      const savedOpen = state.bossCrewLogExpanded[ticketIdKey];
      const shouldOpen = savedOpen !== undefined ? Boolean(savedOpen) : false;
      els.bossCrewLogDetails.dataset.ticketId = ticketIdKey;
      if (els.bossCrewLogDetails.open !== shouldOpen) {
        els.bossCrewLogDetails.dataset.programmaticOpen = String(shouldOpen);
        els.bossCrewLogDetails.open = shouldOpen;
      }
    }

    if (logEl.textContent !== excerpt.text) logEl.textContent = excerpt.text;
    if (logEl.classList) logEl.classList.toggle("is-excerpt-truncated", excerpt.truncated);
    if (typeof logEl.setAttribute === "function") {
      logEl.setAttribute("data-log-ticket-id", ticketIdKey);
      if (excerpt.truncated) logEl.setAttribute("data-excerpt-note", excerptNote(excerpt));
      else if (logEl.removeAttribute) logEl.removeAttribute("data-excerpt-note");
    }
    if (els.bossCrewLogFullBtn && els.bossCrewLogFullBtn.dataset) {
      els.bossCrewLogFullBtn.dataset.ticketId = ticketIdKey;
    }
  }

  function renderBossCrewControls(detail) {
    if (!els.bossStartCrewBtn || !els.bossCrewStatusBadge) return;
    if (!detail) {
      _resetBossCrewControlsEmpty();
      return;
    }

    syncBossCrewNotice(detail);
    const isResearch = isResearchProject(detail.project);
    setBossCrewSkipToggleVisibility(!isResearch);

    const ticketIdKey = String(detail.id);
    const isReopening = state.bossReopeningTicketIds.has(ticketIdKey);
    const isLaunching = state.bossLaunchingTicketIds.has(ticketIdKey);
    const ticketRun = getEffectiveTicketRun(detail);
    const liveRuns = getLiveCrewRuns();
    const maxSlots = getMaxConcurrentCrews();
    const isThisRunning = Boolean(ticketRun && ticketRun.status === "running");
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";
    const isAllSlotsBusy = !isThisRunning && !isLaunching && liveRuns.length >= maxSlots;
    const allBusyTip = isAllSlotsBusy ? formatAllCrewSlotsBusyTooltip(liveRuns, maxSlots) : "";

    if (isLaunching) {
      _renderBossCrewLaunchingState(detail, isResearch, isDone, isReopening);
      return;
    }

    _renderBossCrewPrimaryState({
      isResearch, isThisRunning, isDone, isAllSlotsBusy, isReopening,
      ticketRun, liveRuns, maxSlots, allBusyTip,
    });
    if (isReopening) els.bossStartCrewBtn.disabled = true;

    renderBossBumpButton(detail, { isThisRunning, isDone, isLaunching: false });
    if (typeof renderBossOvernightButton === "function") {
      renderBossOvernightButton(detail, { isThisRunning, isDone, isLaunching: false });
    }
    renderBossReopenButton(detail, { isThisRunning, isReopening, isLaunching: false });
    renderBossRerunDoneControls(detail, {
      isDone, isThisRunning, isLaunching: false, isReopening, isAllSlotsBusy, allBusyTip,
    });

    state.bossWorkflowActiveDetail = detail;
    renderBossCrewStepper(ticketRun);
    renderBossCrewFriction(ticketRun, detail);
    _renderBossCrewLogPanel(detail, ticketRun);
  }

  function isCrewRunSelected(run) {
    if (!run) {
      return false;
    }
    if (state.selectedBossTicketDetail && crewRunMatchesTicket(run, state.selectedBossTicketDetail)) {
      return true;
    }
    if (state.selectedBossTicketId !== null && state.selectedBossTicketId !== undefined) {
      const matched = findTicketInListForRun(run);
      if (matched && String(matched.id) === String(state.selectedBossTicketId)) {
        return true;
      }
      if (
        run.ticket_id !== null &&
        run.ticket_id !== undefined &&
        String(run.ticket_id) === String(state.selectedBossTicketId)
      ) {
        return true;
      }
    }
    return false;
  }

  function isMobileBossViewport() {
    if (typeof window.matchMedia === "function") {
      const mq = window.matchMedia("(max-width: 767px)");
      if (mq && typeof mq.matches === "boolean") {
        return mq.matches;
      }
    }
    return (
      typeof window.innerWidth === "number" &&
      window.innerWidth > 0 &&
      window.innerWidth <= 767
    );
  }

  function prefersReducedMotion() {
    if (typeof window.matchMedia === "function") {
      const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
      if (mq && typeof mq.matches === "boolean") {
        return mq.matches;
      }
    }
    return false;
  }

  function getScrollBehavior() {
    return prefersReducedMotion() ? "auto" : "smooth";
  }

  function getWindowScrollY() {
    if (typeof window.scrollY === "number" && Number.isFinite(window.scrollY)) {
      return Math.max(0, window.scrollY);
    }
    if (typeof window.pageYOffset === "number" && Number.isFinite(window.pageYOffset)) {
      return Math.max(0, window.pageYOffset);
    }
    return 0;
  }

  function resolveBossTicketKey(ticketId, fallbackKey = "") {
    if (typeof fallbackKey === "string" && fallbackKey.trim()) {
      return fallbackKey.trim();
    }
    if (
      state.selectedBossTicketDetail &&
      ticketId !== null &&
      ticketId !== undefined &&
      String(state.selectedBossTicketDetail.id) === String(ticketId) &&
      state.selectedBossTicketDetail.ticket_key
    ) {
      return state.selectedBossTicketDetail.ticket_key;
    }
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    const found = allTickets.find((t) => String(t.id) === String(ticketId));
    if (found && found.ticket_key) {
      return found.ticket_key;
    }
    const liveRuns = getLiveCrewRuns();
    const foundRun = liveRuns.find(
      (r) =>
        r &&
        r.ticket_id !== null &&
        r.ticket_id !== undefined &&
        String(r.ticket_id) === String(ticketId) &&
        r.ticket_key
    );
    if (foundRun) {
      return foundRun.ticket_key;
    }
    if (ticketId !== null && ticketId !== undefined && String(ticketId).trim()) {
      return `#${ticketId}`;
    }
    return "—";
  }

  function syncBossMobileDetailTicketKey(ticketKey) {
    if (!els.bossMobileDetailTicketKey) {
      return;
    }
    const label =
      typeof ticketKey === "string" && ticketKey.trim()
        ? ticketKey.trim()
        : resolveBossTicketKey(state.selectedBossTicketId);
    els.bossMobileDetailTicketKey.textContent = label || "—";
  }

  function clearBossDetailFetchErrorNotice() {
    if (!state.bossDetailFetchError) {
      return;
    }
    state.bossDetailFetchError = null;
    if (els.bossTicketsNotice) {
      const listError = state.latestTickets ? state.latestTickets.error : null;
      const isUnavailable = Boolean(
        state.latestTickets && state.latestTickets.status === "unavailable"
      );
      setNotice(els.bossTicketsNotice, listError, isUnavailable);
    }
  }

  function scrollBossMobileDetailIntoView() {
    if (!isMobileBossViewport()) {
      return;
    }
    const scrollTarget = els.bossMobileDetailBar || els.bossTicketsPanel;
    if (scrollTarget && typeof scrollTarget.scrollIntoView === "function") {
      scrollTarget.scrollIntoView({
        behavior: getScrollBehavior(),
        block: "start",
      });
    }
  }

  function setBossMobileView(
    view,
    {
      scroll = false,
      restoreScroll = false,
      focusReturn = false,
      ticketKey = "",
      fromPopstate = false,
    } = {}
  ) {
    const nextView = view === "detail" ? "detail" : "list";
    const prevView = state.bossMobileView;

    if (nextView === "detail" && prevView === "list") {
      state.bossMobileListScrollY = getWindowScrollY();
      const curHash =
        typeof window !== "undefined" && window.location ? String(window.location.hash || "") : "";
      const isDeepLinkHash = BOSS_TICKET_HASH_RE.test(curHash.replace(/^#/, ""));
      if (
        isMobileBossViewport() &&
        !isDeepLinkHash &&
        !(state.uberAgent && state.uberAgent.open) &&
        !state.bossMobileDetailHistoryPushed &&
        typeof window !== "undefined" &&
        window.history &&
        typeof window.history.pushState === "function"
      ) {
        try {
          const prevState =
            window.history.state && typeof window.history.state === "object"
              ? window.history.state
              : {};
          window.history.pushState({ ...prevState, __hqBossMobileDetail: true }, "");
          state.bossMobileDetailHistoryPushed = true;
        } catch (_histErr) {
          state.bossMobileDetailHistoryPushed = false;
        }
      }
    } else if (nextView === "list" && prevView === "detail" && state.bossMobileDetailHistoryPushed) {
      state.bossMobileDetailHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqBossMobileDetail &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }

    state.bossMobileView = nextView;
    if (els.bossTicketsPanel) {
      if (els.bossTicketsPanel.dataset) {
        els.bossTicketsPanel.dataset.mobileView = nextView;
      }
      if (typeof els.bossTicketsPanel.setAttribute === "function") {
        els.bossTicketsPanel.setAttribute("data-mobile-view", nextView);
      }
    }

    if (nextView === "detail") {
      syncBossMobileDetailTicketKey(ticketKey);
      if (state.bossDialogueNeedsAnchorOnTabShow && els.bossDialogueViewport) {
        const vpMetrics = getBossDialogueScrollMetrics(els.bossDialogueViewport);
        if (vpMetrics.hasLayoutMetrics) {
          state.bossDialogueNeedsAnchorOnTabShow = false;
          scrollBossDialogueToBottom(els.bossDialogueViewport, { smooth: false });
          updateBossDialogueJumpLatest();
        }
      }
      if (scroll && isMobileBossViewport()) {
        scrollBossMobileDetailIntoView();
      }
    } else {
      if (prevView === "detail" && els.bossDialogueViewport) {
        state.bossDialogueNeedsAnchorOnTabShow = true;
      }
      if (state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      clearBossDetailFetchErrorNotice();
      if (restoreScroll && isMobileBossViewport() && typeof window.scrollTo === "function") {
        window.scrollTo({
          top: state.bossMobileListScrollY,
          behavior: getScrollBehavior(),
        });
      }
      if (focusReturn) {
        let focusTarget = null;
        if (els.bossTicketList && typeof els.bossTicketList.querySelector === "function") {
          focusTarget = els.bossTicketList.querySelector(".boss-ticket-card.is-selected");
        }
        if (
          !focusTarget &&
          els.bossTicketsStatusBar &&
          typeof els.bossTicketsStatusBar.querySelector === "function"
        ) {
          focusTarget = els.bossTicketsStatusBar.querySelector("button");
        }
        if (!focusTarget) {
          focusTarget = els.bossTicketsStatusBar;
        }
        if (focusTarget && typeof focusTarget.focus === "function") {
          focusTarget.focus({ preventScroll: true });
        }
      }
    }
  }

  async function selectBossTicketByRun(
    run,
    { openMobileDetail = true, scrollToDetail = true } = {}
  ) {
    if (!run) {
      return;
    }
    const matched = findTicketInListForRun(run);
    if (matched) {
      if (state.bossTicketProjectFilter && matched.project !== state.bossTicketProjectFilter) {
        state.bossTicketProjectFilter = "";
      }
      if (state.bossTicketStatusFilter && matched.status !== state.bossTicketStatusFilter) {
        state.bossTicketStatusFilter = "";
      }
      const allTickets =
        state.latestTickets && Array.isArray(state.latestTickets.tickets)
          ? state.latestTickets.tickets
          : [];
      const idx = allTickets.findIndex((t) => String(t.id) === String(matched.id));
      if (idx >= DEFAULT_BOSS_TICKETS_LIMIT) {
        state.bossTicketsExpanded = true;
      }
      await selectBossTicket(matched.id, {
        openMobileDetail,
        scrollToDetail,
        ticketKey: matched.ticket_key || run.ticket_key || "",
      });
      return;
    }
    if (run.ticket_id !== null && run.ticket_id !== undefined) {
      await selectBossTicket(run.ticket_id, {
        openMobileDetail,
        scrollToDetail,
        ticketKey: run.ticket_key || "",
      });
      return;
    }
    if (els.bossTicketsNotice) {
      setNotice(
        els.bossTicketsNotice,
        `Ticket ${run.ticket_key || "unknown"} is active but not present in the current ticket list.`,
        false
      );
    }
  }

