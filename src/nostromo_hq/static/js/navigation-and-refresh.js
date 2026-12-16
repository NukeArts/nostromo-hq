  function resetArtifactPreviewsInRoot(root) {
    if (!root) {
      return;
    }
    if (typeof root.querySelectorAll === "function") {
      for (const preview of Array.from(root.querySelectorAll(".artifact-preview"))) {
        if (preview) {
          preview.scrollTop = 0;
          preview.scrollLeft = 0;
        }
      }
    } else if (typeof root.querySelector === "function") {
      const preview = root.querySelector(".artifact-preview");
      if (preview) {
        preview.scrollTop = 0;
        preview.scrollLeft = 0;
      }
    }
  }

  function saveOutgoingTabScrollState(prevTab) {
    // Preserve activity timeline scrollLeft before hiding Overview (display: none resets DOM scrollLeft to 0)
    if (
      prevTab === "overview" &&
      els.timelineScroller &&
      typeof els.timelineScroller.clientWidth === "number" &&
      els.timelineScroller.clientWidth > 0 &&
      typeof els.timelineScroller.scrollLeft === "number" &&
      Number.isFinite(els.timelineScroller.scrollLeft)
    ) {
      state.timeline.savedScrollLeft = els.timelineScroller.scrollLeft;
    }
    // Preserve live workload viewport scrollTop before hiding the previous tab panel
    if (state.workloadScrollTop) {
      if (
        prevTab === "overview" &&
        els.workloadsList &&
        typeof els.workloadsList.scrollTop === "number" &&
        Number.isFinite(els.workloadsList.scrollTop) &&
        els.workloadsList.scrollTop > 0
      ) {
        state.workloadScrollTop.overview = els.workloadsList.scrollTop;
      } else if (prevTab && els.agentContainers && els.agentContainers[prevTab]) {
        const prevAgentContainer = els.agentContainers[prevTab];
        const prevActivityPanel =
          typeof prevAgentContainer.querySelector === "function"
            ? prevAgentContainer.querySelector(".agent-activity-panel")
            : null;
        const prevWlList =
          prevActivityPanel &&
          !prevActivityPanel.hidden &&
          typeof prevActivityPanel.querySelector === "function"
            ? prevActivityPanel.querySelector(".agent-workloads-list")
            : null;
        if (
          prevWlList &&
          typeof prevWlList.scrollTop === "number" &&
          Number.isFinite(prevWlList.scrollTop) &&
          prevWlList.scrollTop > 0
        ) {
          state.workloadScrollTop[prevTab] = prevWlList.scrollTop;
        }
      }
    }
    resetArtifactPreviewsInRoot(els.tabPanels ? els.tabPanels[prevTab] : null);
    if (
      els.agentContainers &&
      els.agentContainers[prevTab] &&
      els.agentContainers[prevTab] !== (els.tabPanels && els.tabPanels[prevTab])
    ) {
      resetArtifactPreviewsInRoot(els.agentContainers[prevTab]);
    }
  }

  function restoreIncomingTabViewport(resolved) {
    if (resolved === "boss") {
      if (state.bossDialogueNeedsAnchorOnTabShow && els.bossDialogueViewport) {
        const vpMetrics = getBossDialogueScrollMetrics(els.bossDialogueViewport);
        if (vpMetrics.hasLayoutMetrics) {
          state.bossDialogueNeedsAnchorOnTabShow = false;
          scrollBossDialogueToBottom(els.bossDialogueViewport, { smooth: false });
        }
      }
      updateBossDialogueJumpLatest();
      const graphEl = els.bossWorkflowGraph || document.getElementById("boss-workflow-graph");
      scheduleWorkflowBounceAlignment(graphEl);
    }

    if (typeof updateUberContextPill === "function") {
      updateUberContextPill();
    }

    if (resolved === "overview") {
      if (els.timelineScroller && state.timeline.data) {
        const scrollerW =
          typeof els.timelineScroller.clientWidth === "number"
            ? els.timelineScroller.clientWidth
            : 0;
        const needsRelayout =
          state.timeline.needsRender ||
          (scrollerW > 0 && state.timeline.lastRenderedClientWidth !== scrollerW);
        const restoreTarget = state.timeline.pinnedToLive
          ? undefined
          : state.timeline.savedScrollLeft;
        if (needsRelayout) {
          renderActivityTimeline(state.timeline.data, {
            preserveScroll: true,
            targetScrollLeft: restoreTarget,
          });
        } else if (scrollerW > 0) {
          const maxScroll = getTimelineMaxScrollLeft();
          const nextLeft = state.timeline.pinnedToLive
            ? maxScroll
            : Math.max(0, Math.min(maxScroll, state.timeline.savedScrollLeft || 0));
          setTimelineScrollLeft(nextLeft);
          updateTimelineNowButtonState();
        }
      }
      if (typeof tickWorkloadExitedAges === "function") {
        tickWorkloadExitedAges();
      }
      if (
        els.workloadsList &&
        state.workloadScrollTop &&
        typeof state.workloadScrollTop.overview === "number" &&
        state.workloadScrollTop.overview > 0
      ) {
        els.workloadsList.scrollTop = state.workloadScrollTop.overview;
      }
    } else if (typeof updateMountedAgentWorkloadViewport === "function") {
      updateMountedAgentWorkloadViewport(resolved);
    }
    if (typeof syncWorkloadAgeTicker === "function") {
      syncWorkloadAgeTicker();
    }
  }

  function setActiveTab(
    tabId,
    { focusTab = false, updateHash = true, pushHistory = false } = {}
  ) {
    hideDarkTooltip();
    const resolved = VALID_TABS.has(tabId) ? tabId : "overview";
    const prevTab = state.activeTab;
    const isTabSwitch = prevTab !== resolved;
    state.activeTab = resolved;
    if (resolved !== "boss" || updateHash) {
      state.pendingDeepLinkTicketKey = null;
    }

    if (isTabSwitch) {
      saveOutgoingTabScrollState(prevTab);
    }

    for (const btn of els.tabButtons) {
      const isSelected = btn.dataset.tab === resolved;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-selected", String(isSelected));
      btn.tabIndex = isSelected ? 0 : -1;
      if (isSelected && focusTab) {
        btn.focus();
      }
      if (
        isSelected &&
        btn.parentNode &&
        typeof btn.parentNode.scrollWidth === "number" &&
        typeof btn.parentNode.clientWidth === "number" &&
        btn.parentNode.scrollWidth > btn.parentNode.clientWidth &&
        typeof btn.offsetLeft === "number" &&
        typeof btn.offsetWidth === "number"
      ) {
        const bar = btn.parentNode;
        const leftEdge = btn.offsetLeft;
        const rightEdge = leftEdge + btn.offsetWidth;
        if (leftEdge < bar.scrollLeft) {
          bar.scrollLeft = Math.max(0, leftEdge - 8);
        } else if (rightEdge > bar.scrollLeft + bar.clientWidth) {
          bar.scrollLeft = Math.max(0, rightEdge - bar.clientWidth + 8);
        }
      }
    }

    for (const [id, panel] of Object.entries(els.tabPanels)) {
      if (!panel) {
        continue;
      }
      const isVisible = id === resolved;
      panel.classList.toggle("hidden", !isVisible);
      panel.hidden = !isVisible;
    }

    if (isTabSwitch) {
      if (resolved !== "boss" && state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
      }
      resetArtifactPreviewsInRoot(els.tabPanels ? els.tabPanels[resolved] : null);
      if (
        els.agentContainers &&
        els.agentContainers[resolved] &&
        els.agentContainers[resolved] !== (els.tabPanels && els.tabPanels[resolved])
      ) {
        resetArtifactPreviewsInRoot(els.agentContainers[resolved]);
      }
      if (resolved === "boss" && els.bossDialogueThread) {
        els.bossDialogueThread.scrollTop = 0;
        els.bossDialogueThread.scrollLeft = 0;
      }
    }

    restoreIncomingTabViewport(resolved);

    if (updateHash) {
      syncUrlHash(`#${resolved}`, { push: Boolean(pushHistory && isTabSwitch) });
    }
  }

  function resolveInitialTabFromHash() {
    const route = parseHashRoute();
    if (route.ticketKey) {
      state.pendingDeepLinkTicketKey = route.ticketKey;
      syncUrlHash(`#boss/${route.ticketKey}`);
    }
    return route.tab;
  }

  function updateOverallHealth(dashboard) {
    const statuses = [
      dashboard.metrics.status,
      dashboard.workspaces.status,
      dashboard.telemetry.status,
      dashboard.workloads.status,
    ];
    if (dashboard.agents && dashboard.agents.status) {
      statuses.push(dashboard.agents.status);
    }
    if (statuses.every((s) => s === "ok")) {
      setBadge(els.overallHealthBadge, "Healthy", "ok");
    } else if (statuses.every((s) => s === "unavailable")) {
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
    } else {
      setBadge(els.overallHealthBadge, "Degraded", "warn");
    }
  }

  function buildTelemetryQuery() {
    const params = new URLSearchParams();
    if (state.filters.project) {
      params.set("project", state.filters.project);
    }
    if (state.filters.role) {
      params.set("role", state.filters.role);
    }
    if (state.filters.crew) {
      params.set("crew", state.filters.crew);
    }
    if (state.filters.status) {
      params.set("status", state.filters.status);
    }
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }

  async function refreshDashboard() {
    if (state.isRefreshing) {
      return;
    }
    state.isRefreshing = true;
    els.refreshBtn.disabled = true;
    els.refreshBtn.classList.add("is-refreshing");

    const overviewSeqBeforeFetch = state.bossTicketsOverviewSeq;
    const autopilotSeqBeforeFetch = state.autopilotMutationSeq;
    const autopilotBusyBeforeFetch = state.autopilotBusy;
    const crewLaunchSeqBeforeFetch = state.bossCrewLaunchSeq;
    const auditLoopsSeqBeforeFetch = state.auditLoopsMeta ? state.auditLoopsMeta.stopMutationSeq : 0;

    try {
      const response = await fetch(`/api/dashboard${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Dashboard request failed with HTTP ${response.status}`);
      }
      const data = await response.json();

      setNotice(els.globalErrorBanner, null);
      els.lastUpdated.textContent = formatTimestamp(data.generated_at);
      els.lastUpdated.setAttribute("datetime", data.generated_at || "");
      state.latestDashboardGeneratedAt = data.generated_at || null;
      const ticketsFresh = overviewSeqBeforeFetch === state.bossTicketsOverviewSeq;
      if (ticketsFresh) {
        state.latestTickets = data.tickets || null;
      }

      const crewFresh = crewLaunchSeqBeforeFetch === state.bossCrewLaunchSeq;
      if (crewFresh) {
        state.latestCrew = data.crew || null;
      }
      const autopilotFresh =
        Boolean(data.autopilot) &&
        !autopilotBusyBeforeFetch &&
        !state.autopilotBusy &&
        autopilotSeqBeforeFetch === state.autopilotMutationSeq;
      if (autopilotFresh) {
        state.latestAutopilot = data.autopilot;
        if (data.autopilot.sweep_running || data.autopilot.paused) {
          clearAutopilotTriggeredTimer();
        }
      }

      const scrollSnap =
        typeof snapshotScrollPositions === "function" ? snapshotScrollPositions() : null;

      updateOverallHealth(data);
      if (data.power_profile) {
        state.powerProfile = data.power_profile;
        if (typeof renderHeaderPowerProfile === "function") {
          renderHeaderPowerProfile(data.power_profile);
        }
      }
      renderMetrics(data.metrics);
      renderWorkspaces(data.workspaces);
      renderTelemetry(data.telemetry);
      renderWorkloads(data.workloads);
      if (data.services) {
        renderLocalServices(data.services);
      }
      if (data.containers !== undefined) {
        renderContainers(data.containers);
      }
      renderAgents(data.agents);
      if (crewFresh) {
        renderCrewRuns(data.crew);
      }
      if (autopilotFresh) {
        renderAutopilotControls(data.autopilot);
      }
      if (ticketsFresh) {
        renderBossTicketsOverview(data.tickets);
      }
      if (data.audit_loops && typeof applyAuditLoopsSnapshot === "function") {
        applyAuditLoopsSnapshot(data.audit_loops, {
          fromPoll: true,
          seqBeforeFetch: auditLoopsSeqBeforeFetch,
        });
      }
      renderFooter(data);
      if (scrollSnap && typeof restoreScrollPositions === "function") {
        restoreScrollPositions(scrollSnap);
      }
      if (typeof updateUberContextPill === "function") {
        updateUberContextPill();
      }
      if (
        els.uberAgentDrawer &&
        els.uberAgentToggleBtn &&
        typeof fetchUberAgentState === "function"
      ) {
        void fetchUberAgentState({ silent: true });
      }
      if (els.overviewTimeline && typeof fetchTimeline === "function") {
        void fetchTimeline({ silent: true });
      }
      if (els.localServicesBody && typeof fetchLocalServices === "function") {
        void fetchLocalServices();
      }
      if (els.overnightPoolBar && typeof fetchOvernightPool === "function") {
        void fetchOvernightPool();
      }
      if (
        document.getElementById("boss-quality-chain-panel") &&
        typeof fetchQualityChains === "function"
      ) {
        void fetchQualityChains({ silent: true });
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to refresh dashboard data";
      setNotice(els.globalErrorBanner, message, true);
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
      if (els.footerGitCommit && els.footerGitCommit.textContent === "—") {
        els.footerGitCommit.textContent = "N/A";
      }
      if (els.footerHostUptime && els.footerHostUptime.textContent === "—") {
        els.footerHostUptime.textContent = "N/A";
      }
    } finally {
      state.isRefreshing = false;
      els.refreshBtn.disabled = false;
      els.refreshBtn.classList.remove("is-refreshing");
    }
  }

  async function refreshTelemetryOnly() {
    try {
      const response = await fetch(`/api/telemetry${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Telemetry filter request failed with HTTP ${response.status}`);
      }
      const telemetry = await response.json();
      const scrollSnap =
        typeof snapshotScrollPositions === "function" ? snapshotScrollPositions() : null;
      setNotice(els.globalErrorBanner, null);
      renderTelemetry(telemetry);
      if (scrollSnap && typeof restoreScrollPositions === "function") {
        restoreScrollPositions(scrollSnap);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to filter telemetry";
      setNotice(els.globalErrorBanner, message, true);
    }
  }

  function stopAutoRefresh() {
    if (state.refreshTimerId !== null) {
      window.clearInterval(state.refreshTimerId);
      state.refreshTimerId = null;
    }
  }

  function syncLiveRefreshUi() {
    const isLive = Boolean(state.autoRefreshEnabled && state.intervalSeconds > 0);
    const resumeSeconds =
      state.lastActiveIntervalSeconds > 0 ? state.lastActiveIntervalSeconds : 15;

    if (els.liveRefreshPill) {
      els.liveRefreshPill.classList.toggle("is-live", isLive);
      els.liveRefreshPill.classList.toggle("is-paused", !isLive);
    }
    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.setAttribute("aria-pressed", isLive ? "true" : "false");
      const toggleTip = isLive
        ? "Pause auto-refresh"
        : `Resume auto-refresh (${resumeSeconds}s)`;
      setCustomTooltip(els.liveRefreshToggle, toggleTip, toggleTip);
    }
    if (els.liveRefreshLabel) {
      els.liveRefreshLabel.textContent = isLive ? "Live" : "Paused";
    }
    if (els.refreshInterval) {
      els.refreshInterval.value = isLive ? String(state.intervalSeconds) : "0";
    }
  }

  function applyAutoRefreshSchedule() {
    syncLiveRefreshUi();
    stopAutoRefresh();
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.refreshTimerId = window.setInterval(() => {
        void refreshDashboard();
      }, state.intervalSeconds * 1000);
    }
  }

  function toggleLiveRefresh() {
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.lastActiveIntervalSeconds = state.intervalSeconds;
      state.autoRefreshEnabled = false;
      state.intervalSeconds = 0;
    } else {
      const resumeSeconds =
        state.lastActiveIntervalSeconds > 0 ? state.lastActiveIntervalSeconds : 15;
      state.intervalSeconds = resumeSeconds;
      state.lastActiveIntervalSeconds = resumeSeconds;
      state.autoRefreshEnabled = true;
    }
    applyAutoRefreshSchedule();
  }

  function setRefreshIntervalSeconds(rawSeconds) {
    const seconds = Number(rawSeconds);
    if (Number.isFinite(seconds) && seconds > 0) {
      state.intervalSeconds = seconds;
      state.lastActiveIntervalSeconds = seconds;
      state.autoRefreshEnabled = true;
    } else {
      if (state.intervalSeconds > 0) {
        state.lastActiveIntervalSeconds = state.intervalSeconds;
      } else if (state.lastActiveIntervalSeconds <= 0) {
        state.lastActiveIntervalSeconds = 15;
      }
      state.intervalSeconds = 0;
      state.autoRefreshEnabled = false;
    }
    applyAutoRefreshSchedule();
  }

  function isEditableElement(node) {
    if (!node || typeof node !== "object") {
      return false;
    }
    const element = node.nodeType === 1 ? node : node.parentElement;
    if (!element || element.nodeType !== 1) {
      return false;
    }
    const tagName = typeof element.tagName === "string" ? element.tagName.toUpperCase() : "";
    if (tagName === "INPUT" || tagName === "SELECT" || tagName === "TEXTAREA") {
      return true;
    }
    if (typeof element.closest === "function" && element.closest("input, select, textarea")) {
      return true;
    }
    return element.isContentEditable === true;
  }

  function handleUberAgentGlobalShortcut(event) {
    if (
      !event ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      !els.uberAgentDrawer ||
      !els.uberAgentToggleBtn
    ) {
      return false;
    }
    const lowerKey = typeof event.key === "string" ? event.key.toLowerCase() : "";
    const isCtrlShiftK =
      (event.ctrlKey || event.metaKey) && event.shiftKey && !event.altKey && lowerKey === "k";
    const isAltA =
      event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && lowerKey === "a";
    if (isCtrlShiftK || isAltA) {
      if (typeof event.preventDefault === "function") {
        event.preventDefault();
      }
      toggleUberAgentDrawer();
      return true;
    }
    return false;
  }

  function handleGlobalKeydown(event) {
    if (
      typeof handleUberAgentGlobalShortcut === "function" &&
      handleUberAgentGlobalShortcut(event)
    ) {
      return;
    }

    if (event?.key === "Tab" && state.uberAgent.sessionsOpen) {
      trapUberSessionsFocus(event);
      return;
    }

    if (event && event.key === "Escape") {
      hideDarkTooltip();
      if (typeof closeOvernightPopoverIfOpen === "function" && closeOvernightPopoverIfOpen()) {
        return;
      }
      if (state && state.boardLightbox && state.boardLightbox.open) {
        closeBoardScreenshotLightbox({ restoreFocus: true });
        return;
      }
      if (state && state.uberAgent && state.uberAgent.lightboxOpen) {
        closeUberLightbox({ restoreFocus: true });
        return;
      }
      if (state && state.uberAgent && state.uberAgent.open) {
        if (state.uberAgent.sessionsOpen && typeof closeUberSessionsSheet === "function") {
          closeUberSessionsSheet({ restoreFocus: true });
          return;
        }
        if (state.uberAgent.resetConfirmOpen) {
          setUberResetConfirmOpen(false, { restoreFocus: true });
          return;
        }
        closeUberAgentDrawer({ restoreFocus: true });
        return;
      }
      if (typeof refAuditUi !== "undefined" && refAuditUi && refAuditUi.modalOpen) {
        closeRefactorAuditModal({ restoreFocus: true });
        return;
      }
      if (typeof secAuditUi !== "undefined" && secAuditUi && secAuditUi.modalOpen) {
        closeSecurityAuditModal({ restoreFocus: true });
        return;
      }
      if (state && state.designStudio && state.designStudio.open) {
        closeDesignStudioModal({ restoreFocus: true });
        return;
      }
      if (
        (state && state.infoGuideModalOpen) ||
        (typeof infoGuideUi !== "undefined" && infoGuideUi && infoGuideUi.open)
      ) {
        if (typeof closeInfoGuideModal === "function") {
          closeInfoGuideModal({ restoreFocus: true });
        }
        return;
      }
      if (
        (state && state.usageQuotasModalOpen) ||
        (typeof usageQuotasUi !== "undefined" && usageQuotasUi && usageQuotasUi.open)
      ) {
        if (typeof closeUsageQuotasModal === "function") {
          closeUsageQuotasModal({ restoreFocus: true });
        }
        return;
      }
      if (
        (state && state.dependenciesModalOpen) ||
        (typeof depsUi !== "undefined" && depsUi && depsUi.open)
      ) {
        if (typeof closeDependenciesModal === "function") {
          closeDependenciesModal({ restoreFocus: true });
        }
        return;
      }
      if (state && state.bossDialogueModalOpen) {
        closeBossDialogueModal({ restoreFocus: true });
        return;
      }
      if (state && state.metricsReportModalOpen) {
        closeMetricsReportModal({ restoreFocus: true });
        return;
      }
      if (state && state.archivedProjectsModalOpen) {
        closeArchivedProjectsModal({ restoreFocus: true });
        return;
      }
      if (state && state.projectModalOpen) {
        closeProjectOverviewModal({ restoreFocus: true });
        return;
      }
      if (
        state &&
        state.bossRerunDoneConfirmTicketId !== null &&
        state.bossRerunDoneConfirmTicketId !== undefined &&
        typeof closeBossRerunDoneConfirm === "function"
      ) {
        closeBossRerunDoneConfirm({ restoreFocus: true });
      }
      return;
    }
    if (state && state.boardLightbox && state.boardLightbox.open) {
      if (event && event.key === "ArrowLeft") {
        stepBoardScreenshotLightbox(-1);
      } else if (event && event.key === "ArrowRight") {
        stepBoardScreenshotLightbox(1);
      }
      return;
    }
    if (
      state &&
      (state.projectModalOpen ||
        state.bossDialogueModalOpen ||
        state.metricsReportModalOpen ||
        state.archivedProjectsModalOpen ||
        state.dependenciesModalOpen ||
        (typeof depsUi !== "undefined" && depsUi && depsUi.open) ||
        state.usageQuotasModalOpen ||
        (typeof usageQuotasUi !== "undefined" && usageQuotasUi && usageQuotasUi.open) ||
        state.infoGuideModalOpen ||
        (typeof infoGuideUi !== "undefined" && infoGuideUi && infoGuideUi.open) ||
        (typeof secAuditUi !== "undefined" && secAuditUi && secAuditUi.modalOpen) ||
        (typeof refAuditUi !== "undefined" && refAuditUi && refAuditUi.modalOpen) ||
        (state.designStudio && state.designStudio.open))
    ) {
      return;
    }
    if (
      !event ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      event.repeat ||
      event.ctrlKey ||
      event.metaKey ||
      event.altKey
    ) {
      return;
    }
    if (typeof event.key !== "string" || event.key.toLowerCase() !== "r") {
      return;
    }
    if (isEditableElement(event.target) || isEditableElement(document.activeElement)) {
      return;
    }
    if (!els.refreshBtn || els.refreshBtn.disabled || state.isRefreshing) {
      return;
    }
    event.preventDefault();
    els.refreshBtn.click();
  }

  let modalWindowsInitialized = false;
  let lastModalWindowInteractAt = 0;

