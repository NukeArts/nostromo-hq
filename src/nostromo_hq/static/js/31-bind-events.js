  function bindEvents() {
    initDarkTooltipController();
    if (
      els.headerPowerProfileSwitch &&
      typeof els.headerPowerProfileSwitch.querySelectorAll === "function"
    ) {
      els.headerPowerProfileSwitch.querySelectorAll(".power-profile-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const target = btn.getAttribute("data-power-profile");
          if (target && typeof setPowerProfile === "function") {
            void setPowerProfile(target);
          }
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
        if (event.key === "ArrowRight") {
          nextIdx = (idx + 1) % total;
        } else if (event.key === "ArrowLeft") {
          nextIdx = (idx - 1 + total) % total;
        } else if (event.key === "Home") {
          nextIdx = 0;
        } else if (event.key === "End") {
          nextIdx = total - 1;
        }
        if (nextIdx !== null) {
          event.preventDefault();
          const targetTab = els.tabButtons[nextIdx];
          setActiveTab(targetTab.dataset.tab || "overview", {
            focusTab: true,
            pushHistory: true,
          });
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

    if (els.bossTicketsPanel) {
      if (els.bossTicketsPanel.dataset) {
        els.bossTicketsPanel.dataset.mobileView = state.bossMobileView;
      }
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
      els.bossDialogueModeChat.addEventListener("click", () => {
        setBossDialogueMode("chat");
      });
    }
    if (els.bossDialogueModeAll) {
      els.bossDialogueModeAll.addEventListener("click", () => {
        setBossDialogueMode("all");
      });
    }
    if (els.bossDialogueViewport) {
      els.bossDialogueViewport.addEventListener("scroll", () => {
        updateBossDialogueJumpLatest();
      });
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
      window.addEventListener("resize", () => {
        updateBossDialogueJumpLatest();
      });
    }
    if (els.bossAskReasoningBtn) {
      els.bossAskReasoningBtn.addEventListener("click", () => {
        if (els.bossDialogueRole) {
          els.bossDialogueRole.value = "boss";
        }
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
        if (els.bossDialogueInput) {
          els.bossDialogueInput.focus();
        }
      });
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.addEventListener("click", () => {
        setBossComposerMode("preview");
      });
    }
    if (els.bossStartCrewBtn) {
      els.bossStartCrewBtn.addEventListener("click", () => {
        void handleStartCrewClick();
      });
    }
    if (els.bossBumpTicketBtn) {
      els.bossBumpTicketBtn.addEventListener("click", () => {
        void handleBossBumpTicketClick();
      });
    }
    if (els.bossReopenTicketBtn) {
      els.bossReopenTicketBtn.addEventListener("click", () => {
        void handleReopenTicketClick();
      });
    }
    if (els.bossRerunDoneBtn) {
      els.bossRerunDoneBtn.addEventListener("click", () => {
        openBossRerunDoneConfirm();
      });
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
        if (expectedProgrammatic === String(els.bossCrewLogDetails.open)) {
          return;
        }
        const ticketIdKey =
          els.bossCrewLogDetails.dataset.ticketId ||
          (state.selectedBossTicketId !== null ? String(state.selectedBossTicketId) : "");
        if (ticketIdKey) {
          state.bossCrewLogExpanded[ticketIdKey] = els.bossCrewLogDetails.open;
        }
      });
    }

    for (const cluster of getAutopilotClusters()) {
      if (cluster.switchEl) {
        cluster.switchEl.addEventListener("change", () => {
          void handleAutopilotToggle(cluster.switchEl.checked);
        });
      }
      if (cluster.sweepBtn) {
        cluster.sweepBtn.addEventListener("click", () => {
          void handleAutopilotTrigger();
        });
      }
    }

    els.refreshBtn.addEventListener("click", () => {
      void refreshDashboard();
    });

    if (els.workloadsViewResources) {
      els.workloadsViewResources.addEventListener("click", () => {
        setWorkloadsViewMode("resources");
      });
    }
    if (els.workloadsViewCommands) {
      els.workloadsViewCommands.addEventListener("click", () => {
        setWorkloadsViewMode("commands");
      });
    }
    if (els.workloadsFreezeBtn) {
      els.workloadsFreezeBtn.addEventListener("click", () => {
        toggleWorkloadFreeze("overview");
      });
    }
    if (els.workloadsClearBtn) {
      els.workloadsClearBtn.addEventListener("click", () => {
        clearRecentWorkloads("overview");
      });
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
    if (els.archivedProjectsBtn) {
      els.archivedProjectsBtn.addEventListener("click", () => {
        void openArchivedProjectsModal();
      });
    }
    if (els.archivedProjectsClose) {
      els.archivedProjectsClose.addEventListener("click", () => {
        closeArchivedProjectsModal();
      });
    }
    if (els.archivedProjectsBackdrop) {
      els.archivedProjectsBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.archivedProjectsBackdrop) {
          closeArchivedProjectsModal();
        }
      });
    }
    if (els.metricsReportBtn) {
      els.metricsReportBtn.addEventListener("click", () => {
        openMetricsReportModal();
      });
    }
    if (els.metricsReportClose) {
      els.metricsReportClose.addEventListener("click", () => {
        closeMetricsReportModal();
      });
    }
    if (els.metricsReportBackdrop) {
      els.metricsReportBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.metricsReportBackdrop) {
          closeMetricsReportModal();
        }
      });
    }
    if (els.metricsReportCsvBtn) {
      els.metricsReportCsvBtn.addEventListener("click", () => {
        const win = state.metricsReportWindow || "24h";
        if (typeof window !== "undefined" && typeof window.open === "function") {
          window.open(`/api/metrics/report.csv?window=${encodeURIComponent(win)}`, "_blank", "noopener,noreferrer");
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
    if (els.projectModalViewBoss) {
      els.projectModalViewBoss.addEventListener("click", () => {
        if (state.projectModalProject) {
          navigateToBossProjectFilter(state.projectModalProject, "");
        }
      });
    }

    initDraggableResizableModals();

    document.addEventListener("keydown", handleGlobalKeydown);

    if (els.liveRefreshToggle) {
      els.liveRefreshToggle.addEventListener("click", () => {
        toggleLiveRefresh();
      });
    }

    if (els.refreshInterval) {
      els.refreshInterval.addEventListener("change", () => {
        setRefreshIntervalSeconds(els.refreshInterval.value);
      });
    }

    const onFilterChange = () => {
      state.filters.project = els.filterProject.value;
      state.filters.role = els.filterRole.value;
      if (els.filterCrew) {
        state.filters.crew = els.filterCrew.value;
      }
      state.filters.status = els.filterStatus.value;
      void refreshTelemetryOnly();
    };

    els.filterProject.addEventListener("change", onFilterChange);
    els.filterRole.addEventListener("change", onFilterChange);
    if (els.filterCrew) {
      els.filterCrew.addEventListener("change", onFilterChange);
    }
    els.filterStatus.addEventListener("change", onFilterChange);

    els.filterResetBtn.addEventListener("click", () => {
      state.filters.project = "";
      state.filters.role = "";
      state.filters.crew = "";
      state.filters.status = "";
      state.overviewTelemetryExpanded = false;
      els.filterProject.value = "";
      els.filterRole.value = "";
      if (els.filterCrew) {
        els.filterCrew.value = "";
      }
      els.filterStatus.value = "";
      void refreshTelemetryOnly();
    });

    bindUberAgentEvents();
    bindDesignStudioEvents();
    bindThemeTextSizeAndLightboxEvents();
    if (typeof bindTimelineEvents === "function") {
      bindTimelineEvents();
    }
    if (typeof bindAuditLoopsMetaEvents === "function") {
      bindAuditLoopsMetaEvents();
    }
    if (typeof bindQualityChainEvents === "function") {
      bindQualityChainEvents();
    }
  }

  /* ========================================================================
     Pragmatic Theme Switcher (TKT-0066), Reading Size (TKT-0069),
     Screenshot Lightbox (TKT-0071), and Android Back Swipe (TKT-0079)
     ======================================================================== */
  const HQ_THEME_STORAGE_KEY = "nostromo-hq-theme";
  const HQ_TEXT_SIZE_STORAGE_KEY = "nostromo-hq-text-size";

  function readSavedHqTheme() {
    try {
      const saved = window.localStorage.getItem(HQ_THEME_STORAGE_KEY);
      if (saved === "light" || saved === "dark") {
        return saved;
      }
    } catch (_err) {
      // ignore storage errors
    }
    const attr =
      document.documentElement && typeof document.documentElement.getAttribute === "function"
        ? document.documentElement.getAttribute("data-theme")
        : null;
    return attr === "light" ? "light" : "dark";
  }

  function applyHqTheme(theme) {
    const normalized = theme === "light" ? "light" : "dark";
    state.theme = normalized;
    if (document.documentElement && typeof document.documentElement.setAttribute === "function") {
      document.documentElement.setAttribute("data-theme", normalized);
    }
    if (typeof document.querySelector === "function") {
      const cs = document.querySelector('meta[name="color-scheme"]');
      if (cs) {
        cs.setAttribute("content", normalized);
      }
      const tc = document.querySelector('meta[name="theme-color"]');
      if (tc) {
        tc.setAttribute("content", normalized === "light" ? "#f5f7fb" : "#0b1017");
      }
    }
    const isLight = normalized === "light";
    if (els.themeToggleBtn) {
      const label = isLight ? "Switch to dark theme" : "Switch to light theme";
      els.themeToggleBtn.setAttribute("aria-label", label);
      els.themeToggleBtn.setAttribute("aria-pressed", String(isLight));
      els.themeToggleBtn.setAttribute("data-tooltip", label);
    }
    if (els.themeIconSun) {
      els.themeIconSun.classList.toggle("hidden", isLight);
    }
    if (els.themeIconMoon) {
      els.themeIconMoon.classList.toggle("hidden", !isLight);
    }
  }

  function toggleHqTheme() {
    const next = state.theme === "light" ? "dark" : "light";
    applyHqTheme(next);
    try {
      window.localStorage.setItem(HQ_THEME_STORAGE_KEY, next);
    } catch (_err) {
      // ignore storage errors
    }
    hideDarkTooltip();
  }

  function readSavedHqTextSize() {
    try {
      const saved = window.localStorage.getItem(HQ_TEXT_SIZE_STORAGE_KEY);
      if (saved === "large") {
        return "large";
      }
    } catch (_err) {
      // ignore storage errors
    }
    return "normal";
  }

  function applyHqTextSize(size) {
    const normalized = size === "large" ? "large" : "normal";
    state.textSize = normalized;
    const isLarge = normalized === "large";
    if (document.documentElement) {
      if (isLarge && typeof document.documentElement.setAttribute === "function") {
        document.documentElement.setAttribute("data-text-size", "large");
      } else if (!isLarge && typeof document.documentElement.removeAttribute === "function") {
        document.documentElement.removeAttribute("data-text-size");
      }
    }
    const syncBtn = (btn) => {
      if (!btn) return;
      btn.textContent = isLarge ? "A−" : "A+";
      if (btn.classList) {
        btn.classList.toggle("is-active", isLarge);
      }
      if (typeof btn.setAttribute === "function") {
        btn.setAttribute("aria-pressed", String(isLarge));
        btn.setAttribute(
          "aria-label",
          isLarge ? "Use standard reading text size" : "Use larger reading text size"
        );
        btn.setAttribute(
          "data-tooltip",
          isLarge ? "Switch back to standard reading size" : "Enlarge reading text"
        );
      }
    };
    syncBtn(els.textSizeToggleBtn);
    if (typeof document.querySelectorAll === "function") {
      const toggles = document.querySelectorAll(".js-text-size-toggle");
      for (const btn of toggles) {
        syncBtn(btn);
      }
    }
  }

  function toggleHqTextSize() {
    const next = state.textSize === "large" ? "normal" : "large";
    applyHqTextSize(next);
    try {
      window.localStorage.setItem(HQ_TEXT_SIZE_STORAGE_KEY, next);
    } catch (_err) {
      // ignore storage errors
    }
    hideDarkTooltip();
  }

  function renderBoardScreenshotLightbox() {
    const lb = state.boardLightbox;
    if (!lb || !lb.open || !lb.items.length) {
      return;
    }
    const item = lb.items[lb.index];
    if (!item) {
      return;
    }
    if (els.boardLightboxTitle) {
      els.boardLightboxTitle.textContent = lb.project ? `${lb.project} · ${item.label}` : item.label;
    }
    if (els.boardLightboxCounter) {
      els.boardLightboxCounter.textContent = `${lb.index + 1} / ${lb.items.length}`;
    }
    if (els.boardLightboxImg) {
      els.boardLightboxImg.src = item.url;
      els.boardLightboxImg.alt = item.label;
    }
    if (els.boardLightboxOpenRaw) {
      els.boardLightboxOpenRaw.dataset.rawUrl = item.url;
    }
    const multi = lb.items.length > 1;
    if (els.boardLightboxPrev) {
      els.boardLightboxPrev.disabled = !multi;
    }
    if (els.boardLightboxNext) {
      els.boardLightboxNext.disabled = !multi;
    }
    if (els.boardLightboxStrip) {
      clearChildren(els.boardLightboxStrip);
      lb.items.forEach((thumbItem, idx) => {
        const thumbBtn = el(
          "button",
          `board-lightbox-thumb${idx === lb.index ? " is-active" : ""}`
        );
        thumbBtn.type = "button";
        thumbBtn.setAttribute("aria-label", `Show ${thumbItem.label}`);
        const thumbImg = el("img", "board-lightbox-thumb-img");
        thumbImg.src = thumbItem.url;
        thumbImg.alt = thumbItem.label;
        thumbImg.loading = "lazy";
        const thumbName = el("span", "board-lightbox-thumb-name mono", thumbItem.label);
        thumbBtn.appendChild(thumbImg);
        thumbBtn.appendChild(thumbName);
        thumbBtn.addEventListener("click", () => {
          lb.index = idx;
          renderBoardScreenshotLightbox();
        });
        els.boardLightboxStrip.appendChild(thumbBtn);
      });
    }
  }

  function openBoardScreenshotLightbox(projectName, items, index, triggerEl = null) {
    if (!els.boardLightbox || !Array.isArray(items) || items.length === 0) {
      return;
    }
    hideDarkTooltip();
    const validItems = items.filter((it) => it && it.url);
    if (validItems.length === 0) {
      return;
    }
    const safeIdx = Math.max(0, Math.min(Number(index) || 0, validItems.length - 1));
    state.boardLightbox.open = true;
    state.boardLightbox.project = String(projectName || "");
    state.boardLightbox.items = validItems;
    state.boardLightbox.index = safeIdx;
    state.boardLightbox.triggerEl = triggerEl || document.activeElement || null;

    if (
      !state.boardLightbox.historyPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqScreenshotLightbox: true }, "");
        state.boardLightbox.historyPushed = true;
      } catch (_histErr) {
        state.boardLightbox.historyPushed = false;
      }
    }

    renderBoardScreenshotLightbox();
    els.boardLightbox.classList.remove("hidden");
    els.boardLightbox.setAttribute("aria-hidden", "false");
    if (els.boardLightboxClose && typeof els.boardLightboxClose.focus === "function") {
      els.boardLightboxClose.focus();
    }
  }

  function stepBoardScreenshotLightbox(delta) {
    const lb = state.boardLightbox;
    if (!lb || !lb.open || lb.items.length <= 1) {
      return;
    }
    lb.index = (lb.index + delta + lb.items.length) % lb.items.length;
    renderBoardScreenshotLightbox();
  }

  function closeBoardScreenshotLightbox({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!state.boardLightbox || !state.boardLightbox.open) {
      return;
    }
    const prevTrigger = state.boardLightbox.triggerEl;
    state.boardLightbox.open = false;
    state.boardLightbox.triggerEl = null;

    if (els.boardLightbox) {
      els.boardLightbox.classList.add("hidden");
      els.boardLightbox.setAttribute("aria-hidden", "true");
    }

    if (state.boardLightbox.historyPushed) {
      state.boardLightbox.historyPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqScreenshotLightbox &&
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

    if (restoreFocus && prevTrigger && prevTrigger.isConnected !== false && typeof prevTrigger.focus === "function") {
      prevTrigger.focus();
    }
  }

  function buildTicketsBaseUrl() {
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const proto = loc && loc.protocol === "https:" ? "https:" : "http:";
    const host = (loc && loc.hostname) || "localhost";
    return `${proto}//${host}:8081`;
  }

  function openTicketInTracker(ticketKey, options = {}) {
    const base = buildTicketsBaseUrl();
    const cleaned = typeof ticketKey === "string" ? ticketKey.trim() : "";
    const theme = state.theme === "light" ? "light" : "dark";
    const textSize = state.textSize === "large" ? "large" : "normal";
    const query = `?theme=${encodeURIComponent(theme)}&textSize=${encodeURIComponent(textSize)}`;
    const url = cleaned ? `${base}/${query}#${encodeURIComponent(cleaned)}` : `${base}/${query}`;
    const forceNewTab = Boolean(options && options.newTab);
    if (typeof window === "undefined") {
      return;
    }
    if (!forceNewTab && window.location && typeof window.location.assign === "function") {
      window.location.assign(url);
      return;
    }
    if (typeof window.open === "function") {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  }

  function renderProjectModalDocs(overview, activeDoc = "readme") {
    if (!els.projectModalDocsSection || !els.projectModalDocsBody) {
      return;
    }
    const readme =
      overview && typeof overview.readme_markdown === "string"
        ? overview.readme_markdown.trim()
        : "";
    const changelog =
      overview && typeof overview.changelog_markdown === "string"
        ? overview.changelog_markdown.trim()
        : "";
    if (!readme && !changelog) {
      els.projectModalDocsSection.classList.add("hidden");
      clearNode(els.projectModalDocsBody);
      return;
    }
    const tab =
      activeDoc === "changelog" && changelog ? "changelog" : readme ? "readme" : "changelog";
    els.projectModalDocsSection.classList.remove("hidden");
    if (els.projectModalTabReadme) {
      els.projectModalTabReadme.classList.toggle("hidden", !readme);
      els.projectModalTabReadme.classList.toggle("is-active", tab === "readme");
      els.projectModalTabReadme.setAttribute("aria-pressed", String(tab === "readme"));
    }
    if (els.projectModalTabChangelog) {
      els.projectModalTabChangelog.classList.toggle("hidden", !changelog);
      els.projectModalTabChangelog.classList.toggle("is-active", tab === "changelog");
      els.projectModalTabChangelog.setAttribute("aria-pressed", String(tab === "changelog"));
    }
    const rawMd = tab === "changelog" ? changelog : readme;
    const md = cleanProjectDocMarkdown(rawMd);
    applyClampToMarkdownElement(els.projectModalDocsBody, null, {
      text: md,
      fallback: "No documentation.",
      maxLines: 99999,
      maxChars: 999999,
    });
    els.projectModalDocsBody.scrollTop = 0;
  }

