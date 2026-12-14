  function bindTabAndHeaderEvents() {
    if (
      els.headerPowerProfileSwitch &&
      typeof els.headerPowerProfileSwitch.querySelectorAll === "function"
    ) {
      els.headerPowerProfileSwitch.querySelectorAll(".power-profile-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const target = btn.getAttribute("data-power-profile");
          if (target && typeof setPowerProfile === "function") void setPowerProfile(target);
        });
      });
    }
    els.tabButtons.forEach((btn, idx) => {
      btn.addEventListener("click", () => {
        setActiveTab(btn.dataset.tab || "overview", { pushHistory: true });
      });
      btn.addEventListener("keydown", (event) => {
        const total = els.tabButtons.length;
        let nextIdx = null;
        if (event.key === "ArrowRight") nextIdx = (idx + 1) % total;
        else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + total) % total;
        else if (event.key === "Home") nextIdx = 0;
        else if (event.key === "End") nextIdx = total - 1;
        if (nextIdx !== null) {
          event.preventDefault();
          const targetTab = els.tabButtons[nextIdx];
          setActiveTab(targetTab.dataset.tab || "overview", { focusTab: true, pushHistory: true });
        }
      });
    });

    window.addEventListener("hashchange", () => {
      const route = parseHashRoute();
      if (route.ticketKey) {
        void navigateToTicketKey(route.ticketKey, { updateHash: true, pushHistory: false });
      } else {
        state.pendingDeepLinkTicketKey = null;
        setActiveTab(route.tab, { updateHash: false });
      }
    });

    els.refreshBtn.addEventListener("click", () => {
      void refreshDashboard();
    });
    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.addEventListener("click", () => toggleLiveRefresh());
    }
    if (els.refreshInterval) {
      els.refreshInterval.addEventListener("change", () => {
        setRefreshIntervalSeconds(els.refreshInterval.value);
      });
    }
  }

  function bindBossDialogueEvents() {
    if (els.bossTicketsPanel) {
      if (els.bossTicketsPanel.dataset) els.bossTicketsPanel.dataset.mobileView = state.bossMobileView;
      if (typeof els.bossTicketsPanel.setAttribute === "function") {
        els.bossTicketsPanel.setAttribute("data-mobile-view", state.bossMobileView);
      }
    }
    if (els.bossMobileBackBtn) {
      els.bossMobileBackBtn.addEventListener("click", () => {
        setNotice(els.bossDialogueError, null);
        setBossMobileView("list", { restoreScroll: true, focusReturn: true });
      });
    }
    if (els.bossDialogueModeChat) {
      els.bossDialogueModeChat.addEventListener("click", () => setBossDialogueMode("chat"));
    }
    if (els.bossDialogueModeAll) {
      els.bossDialogueModeAll.addEventListener("click", () => setBossDialogueMode("all"));
    }
    if (els.bossDialogueViewport) {
      els.bossDialogueViewport.addEventListener("scroll", () => updateBossDialogueJumpLatest());
    }
    if (els.bossDialogueJumpLatest) {
      els.bossDialogueJumpLatest.addEventListener("click", () => {
        const container = getBossDialogueScrollContainer();
        scrollBossDialogueToBottom(container, { smooth: true });
        els.bossDialogueJumpLatest.classList.add("hidden");
      });
    }
    if (els.bossDialogueExpandBtn) {
      els.bossDialogueExpandBtn.addEventListener("click", () => {
        openBossDialogueModal(els.bossDialogueExpandBtn);
      });
    }
    if (els.bossAskReasoningBtn) {
      els.bossAskReasoningBtn.addEventListener("click", () => {
        if (els.bossDialogueRole) els.bossDialogueRole.value = "boss";
        const key = state.selectedBossTicketDetail
          ? state.selectedBossTicketDetail.ticket_key
          : "this ticket";
        els.bossDialogueInput.value = `Reasoning check for ${key}: What motivated this ticket, and what outcome do you expect?`;
        setBossComposerMode("write");
        els.bossDialogueInput.focus();
      });
    }
    if (els.bossDialogueModeWrite) {
      els.bossDialogueModeWrite.addEventListener("click", () => {
        setBossComposerMode("write");
        if (els.bossDialogueInput) els.bossDialogueInput.focus();
      });
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.addEventListener("click", () => {
        setBossComposerMode("preview");
      });
    }
    if (els.bossStartCrewBtn) {
      els.bossStartCrewBtn.addEventListener("click", () => void handleStartCrewClick());
    }
    if (els.bossBumpTicketBtn) {
      els.bossBumpTicketBtn.addEventListener("click", () => void handleBossBumpTicketClick());
    }
    if (els.bossReopenTicketBtn) {
      els.bossReopenTicketBtn.addEventListener("click", () => void handleReopenTicketClick());
    }
    if (els.bossRerunDoneBtn) {
      els.bossRerunDoneBtn.addEventListener("click", () => openBossRerunDoneConfirm());
    }
    if (els.bossRerunDoneConfirmBtn) {
      els.bossRerunDoneConfirmBtn.addEventListener("click", () => {
        void handleStartCrewClick({ allowDone: true });
      });
    }
    if (els.bossRerunDoneCancelBtn) {
      els.bossRerunDoneCancelBtn.addEventListener("click", () => {
        closeBossRerunDoneConfirm({ restoreFocus: true });
      });
    }
    if (els.bossDialogueForm) {
      els.bossDialogueForm.addEventListener("submit", (event) => {
        void handleBossDialogueSubmit(event);
      });
    }
    if (els.bossAgentDetails) {
      els.bossAgentDetails.open = Boolean(state.bossAgentCoreExpanded);
      els.bossAgentDetails.addEventListener("toggle", () => {
        state.bossAgentCoreExpanded = els.bossAgentDetails.open;
      });
    }
    if (els.bossCrewLogDetails) {
      els.bossCrewLogDetails.addEventListener("toggle", () => {
        const expectedProgrammatic = els.bossCrewLogDetails.dataset.programmaticOpen;
        delete els.bossCrewLogDetails.dataset.programmaticOpen;
        if (expectedProgrammatic === String(els.bossCrewLogDetails.open)) return;
        const ticketIdKey =
          els.bossCrewLogDetails.dataset.ticketId ||
          (state.selectedBossTicketId !== null ? String(state.selectedBossTicketId) : "");
        if (ticketIdKey) state.bossCrewLogExpanded[ticketIdKey] = els.bossCrewLogDetails.open;
      });
    }
  }

  function bindBossCrewLogFullEvents() {
    const btn = els.bossCrewLogFullBtn;
    if (!btn) return;
    btn.addEventListener("click", (event) => {
      // The button lives inside <summary>: keep it from toggling the disclosure.
      event.preventDefault();
      event.stopPropagation();
      const ticketIdKey = (btn.dataset && btn.dataset.ticketId) || "";
      openReportModal({
        title: "Crew Output — Full Log",
        text: getReportFullText(`crew-log:${ticketIdKey}`),
        markdown: false,
        trigger: btn,
        emptyText: "Crew launched — waiting for log output…",
      });
    });
  }

  function bindBossFilterEvents() {
    for (const cluster of getAutopilotClusters()) {
      if (cluster.switchEl) {
        cluster.switchEl.addEventListener("change", () => {
          void handleAutopilotToggle(cluster.switchEl.checked);
        });
      }
      if (cluster.sweepBtn) {
        cluster.sweepBtn.addEventListener("click", () => void handleAutopilotTrigger());
      }
    }

    if (els.workloadsViewResources) {
      els.workloadsViewResources.addEventListener("click", () => setWorkloadsViewMode("resources"));
    }
    if (els.workloadsViewCommands) {
      els.workloadsViewCommands.addEventListener("click", () => setWorkloadsViewMode("commands"));
    }
    if (els.workloadsFreezeBtn) {
      els.workloadsFreezeBtn.addEventListener("click", () => toggleWorkloadFreeze("overview"));
    }
    if (els.workloadsClearBtn) {
      els.workloadsClearBtn.addEventListener("click", () => clearRecentWorkloads("overview"));
    }
    if (els.workloadsList) {
      els.workloadsList.addEventListener("scroll", () => {
        if (
          typeof els.workloadsList.scrollTop === "number" &&
          Number.isFinite(els.workloadsList.scrollTop) &&
          (isWorkloadScopeVisible("overview") || els.workloadsList.scrollTop > 0)
        ) {
          state.workloadScrollTop.overview = els.workloadsList.scrollTop;
        }
      });
    }

    const onFilterChange = () => {
      state.filters.project = els.filterProject.value;
      state.filters.role = els.filterRole.value;
      if (els.filterCrew) state.filters.crew = els.filterCrew.value;
      state.filters.status = els.filterStatus.value;
      void refreshTelemetryOnly();
    };

    els.filterProject.addEventListener("change", onFilterChange);
    els.filterRole.addEventListener("change", onFilterChange);
    if (els.filterCrew) els.filterCrew.addEventListener("change", onFilterChange);
    els.filterStatus.addEventListener("change", onFilterChange);

    els.filterResetBtn.addEventListener("click", () => {
      state.filters.project = "";
      state.filters.role = "";
      state.filters.crew = "";
      state.filters.status = "";
      state.overviewTelemetryExpanded = false;
      els.filterProject.value = "";
      els.filterRole.value = "";
      if (els.filterCrew) els.filterCrew.value = "";
      els.filterStatus.value = "";
      void refreshTelemetryOnly();
    });
  }

  function bindMetricsWindowEvents() {
    if (els.metricsReportCsvBtn) {
      els.metricsReportCsvBtn.addEventListener("click", () => {
        const win = state.metricsReportWindow || "24h";
        if (typeof window !== "undefined" && typeof window.open === "function") {
          window.open(
            `/api/metrics/report.csv?window=${encodeURIComponent(win)}`,
            "_blank",
            "noopener,noreferrer"
          );
        }
      });
    }
    if (
      els.metricsReportWindowSwitch &&
      typeof els.metricsReportWindowSwitch.querySelectorAll === "function"
    ) {
      const rBtns = els.metricsReportWindowSwitch.querySelectorAll("[data-report-window]");
      for (const btn of rBtns) {
        btn.addEventListener("click", () => {
          const w = btn.getAttribute("data-report-window");
          if (w) void fetchMetricsReport(w);
        });
      }
    }
    state.metricsHistoryWindow = loadSavedMetricsWindow();
    syncMetricsWindowButtons(state.metricsHistoryWindow);
    if (els.metricsWindowSwitch && typeof els.metricsWindowSwitch.querySelectorAll === "function") {
      const winBtns = els.metricsWindowSwitch.querySelectorAll("[data-metrics-window]");
      for (const btn of winBtns) {
        btn.addEventListener("click", () => {
          const w = btn.getAttribute("data-metrics-window");
          if (!w) return;
          try {
            if (typeof window !== "undefined" && window.localStorage) {
              window.localStorage.setItem("nostromo_hq_metrics_window", w);
            }
          } catch {
            // Ignore storage errors
          }
          void fetchMetricsHistory(w);
        });
      }
      if (
        typeof window !== "undefined" &&
        window.location &&
        /^https?:$/i.test(String(window.location.protocol || ""))
      ) {
        void fetchMetricsHistory(state.metricsHistoryWindow);
      }
    }
  }

  function bindModalCloseEvents() {
    if (els.bossDialogueModalBackdrop) {
      els.bossDialogueModalBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.bossDialogueModalBackdrop) {
          closeBossDialogueModal({ restoreFocus: true });
        }
      });
    }
    if (els.bossDialogueModalClose) {
      els.bossDialogueModalClose.addEventListener("click", () => {
        closeBossDialogueModal({ restoreFocus: true });
      });
    }
    if (els.bossDialogueModalModeChat) {
      els.bossDialogueModalModeChat.addEventListener("click", () => {
        setBossDialogueMode("chat", { fromModal: true });
      });
    }
    if (els.bossDialogueModalModeAll) {
      els.bossDialogueModalModeAll.addEventListener("click", () => {
        setBossDialogueMode("all", { fromModal: true });
      });
    }
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", (event) => {
        if (state.bossDialogueModalIgnoringPopstate) {
          state.bossDialogueModalIgnoringPopstate = false;
          return;
        }
        if (
          state.bossDialogueModalOpen &&
          !(event && event.state && event.state.__bossDialogueModal)
        ) {
          closeBossDialogueModal({ restoreFocus: true, fromPopstate: true });
        }
      });
      window.addEventListener("resize", () => updateBossDialogueJumpLatest());
    }

    if (els.projectOverviewBackdrop) {
      els.projectOverviewBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.projectOverviewBackdrop) {
          closeProjectOverviewModal({ restoreFocus: true });
        }
      });
    }
    if (els.projectModalClose) {
      els.projectModalClose.addEventListener("click", () => {
        closeProjectOverviewModal({ restoreFocus: true });
      });
    }
    if (els.projectModalViewBoss) {
      els.projectModalViewBoss.addEventListener("click", () => {
        if (state.projectModalProject) {
          navigateToBossProjectFilter(state.projectModalProject, "");
        }
      });
    }
    if (els.archivedProjectsBtn) {
      els.archivedProjectsBtn.addEventListener("click", () => void openArchivedProjectsModal());
    }
    if (els.archivedProjectsClose) {
      els.archivedProjectsClose.addEventListener("click", () => closeArchivedProjectsModal());
    }
    if (els.archivedProjectsBackdrop) {
      els.archivedProjectsBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.archivedProjectsBackdrop) closeArchivedProjectsModal();
      });
    }
    if (els.metricsReportBtn) {
      els.metricsReportBtn.addEventListener("click", () => openMetricsReportModal());
    }
    if (els.metricsReportClose) {
      els.metricsReportClose.addEventListener("click", () => closeMetricsReportModal());
    }
    if (els.metricsReportBackdrop) {
      els.metricsReportBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.metricsReportBackdrop) closeMetricsReportModal();
      });
    }

    initDraggableResizableModals();
  }

  function bindEvents() {
    initDarkTooltipController();
    bindTabAndHeaderEvents();
    bindBossDialogueEvents();
    bindBossFilterEvents();
    bindBossCrewLogFullEvents();
    bindMetricsWindowEvents();
    bindModalCloseEvents();
    document.addEventListener("keydown", handleGlobalKeydown);

    bindUberAgentEvents();
    bindDesignStudioEvents();
    bindThemeTextSizeAndLightboxEvents();
    if (typeof bindTimelineEvents === "function") bindTimelineEvents();
    if (typeof bindAuditLoopsMetaEvents === "function") bindAuditLoopsMetaEvents();
    if (typeof bindQualityChainEvents === "function") bindQualityChainEvents();
  }

