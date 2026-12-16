  const MODAL_BACKDROP_SELECTOR =
    ".project-modal-backdrop, .boss-dialogue-modal-backdrop, .ds-backdrop, .dfr-backdrop, .board-lightbox, .uber-lightbox, .uber-sessions-backdrop, .report-modal-backdrop";

  const MODAL_FOCUSABLE_SELECTOR =
    "button, input, select, textarea, [href], [tabindex]:not([tabindex='-1'])";

  function getRegisteredModalOverlays() {
    const readFlag = (reader) => {
      try {
        return Boolean(reader());
      } catch (_err) {
        return false;
      }
    };
    const callClose = (resolver, options) => {
      try {
        const fn = resolver();
        if (typeof fn === "function") {
          fn(options);
          return true;
        }
      } catch (_err) {
        // Ignore TDZ or absent close handlers in partial test harnesses.
      }
      return false;
    };

    return [
      {
        id: "boardLightbox",
        isOpen: () => readFlag(() => state && state.boardLightbox && state.boardLightbox.open),
        close: (options) => callClose(() => closeBoardScreenshotLightbox, options),
        historyKey: "__hqScreenshotLightbox",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "uberLightbox",
        isOpen: () => readFlag(() => state && state.uberAgent && state.uberAgent.lightboxOpen),
        close: (options) => callClose(() => closeUberLightbox, options),
        historyKey: null,
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "uberAgent",
        isOpen: () => readFlag(() => state && state.uberAgent && state.uberAgent.open),
        close: (options) => {
          if (readFlag(() => state && state.uberAgent && state.uberAgent.sessionsOpen)) {
            if (callClose(() => closeUberSessionsSheet, options)) return true;
          }
          if (readFlag(() => state && state.uberAgent && state.uberAgent.resetConfirmOpen)) {
            return callClose(
              () =>
                typeof setUberResetConfirmOpen === "function"
                  ? (opts) => setUberResetConfirmOpen(false, opts)
                  : null,
              options
            );
          }
          return callClose(() => closeUberAgentDrawer, options);
        },
        historyKey: null,
        blocksScrollLock: false,
        blocksRefreshShortcut: false,
      },
      {
        id: "reportModal",
        isOpen: () => readFlag(() => reportModalUi && reportModalUi.open),
        close: (options) =>
          callClose(
            () =>
              typeof closeReportModal === "function"
                ? (opts) => closeReportModal(Boolean(opts && opts.fromPopstate))
                : null,
            options
          ),
        historyKey: "reportModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "overviewInspect",
        isOpen: () => readFlag(() => state && state.overviewInspectModalOpen),
        close: (options) => callClose(() => closeOverviewInspectModal, options),
        historyKey: "__hqOverviewInspect",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "refactorAudit",
        isOpen: () => readFlag(() => refAuditUi && refAuditUi.modalOpen),
        close: (options) => callClose(() => closeRefactorAuditModal, options),
        historyKey: null,
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "securityAudit",
        isOpen: () => readFlag(() => secAuditUi && secAuditUi.modalOpen),
        close: (options) => callClose(() => closeSecurityAuditModal, options),
        historyKey: null,
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "designFleetRerun",
        isOpen: () => readFlag(() => state && state.designFleetRerunOpen),
        close: (options) => callClose(() => closeDesignFleetRerunModal, options),
        historyKey: "__hqDesignFleetRerunModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "designStudio",
        isOpen: () => readFlag(() => state && state.designStudio && state.designStudio.open),
        close: (options) => callClose(() => closeDesignStudioModal, options),
        historyKey: "__hqDesignStudioModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "infoGuide",
        isOpen: () =>
          readFlag(() => state && state.infoGuideModalOpen) ||
          readFlag(() => infoGuideUi && infoGuideUi.open),
        close: (options) => callClose(() => closeInfoGuideModal, options),
        historyKey: "__hqInfoGuideModal",
        onPopstate: (evState) =>
          readFlag(
            () => typeof handleInfoGuidePopstate === "function" && handleInfoGuidePopstate(evState)
          ),
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "usageQuotas",
        isOpen: () =>
          readFlag(() => state && state.usageQuotasModalOpen) ||
          readFlag(() => usageQuotasUi && usageQuotasUi.open),
        close: (options) => callClose(() => closeUsageQuotasModal, options),
        historyKey: "__hqUsageQuotasModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "dependencies",
        isOpen: () =>
          readFlag(() => state && state.dependenciesModalOpen) ||
          readFlag(() => depsUi && depsUi.open),
        close: (options) => callClose(() => closeDependenciesModal, options),
        historyKey: "__hqDependenciesModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "bossDialogue",
        isOpen: () => readFlag(() => state && state.bossDialogueModalOpen),
        close: (options) => callClose(() => closeBossDialogueModal, options),
        historyKey: "__bossDialogueModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "metricsReport",
        isOpen: () => readFlag(() => state && state.metricsReportModalOpen),
        close: (options) => callClose(() => closeMetricsReportModal, options),
        historyKey: "__hqMetricsReportModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "archivedProjects",
        isOpen: () => readFlag(() => state && state.archivedProjectsModalOpen),
        close: (options) => callClose(() => closeArchivedProjectsModal, options),
        historyKey: "__hqArchivedProjectsModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "projectOverview",
        isOpen: () => readFlag(() => state && state.projectModalOpen),
        close: (options) => callClose(() => closeProjectOverviewModal, options),
        historyKey: "__hqProjectModal",
        blocksScrollLock: true,
        blocksRefreshShortcut: true,
      },
      {
        id: "bossRerunDoneConfirm",
        isOpen: () =>
          readFlag(
            () =>
              state &&
              state.bossRerunDoneConfirmTicketId !== null &&
              state.bossRerunDoneConfirmTicketId !== undefined
          ),
        close: (options) => callClose(() => closeBossRerunDoneConfirm, options),
        historyKey: null,
        blocksScrollLock: false,
        blocksRefreshShortcut: false,
      },
    ];
  }

  function syncModalBodyScrollLock() {
    if (typeof document === "undefined" || !document.body || !document.body.classList) {
      return;
    }
    let anyOpen = false;
    const backdropSelector =
      typeof MODAL_BACKDROP_SELECTOR === "string" ? MODAL_BACKDROP_SELECTOR : "";
    if (backdropSelector && typeof document.querySelectorAll === "function") {
      const backdrops = document.querySelectorAll(backdropSelector);
      for (const node of backdrops) {
        if (node && node.classList && !node.classList.contains("hidden") && !node.hidden) {
          anyOpen = true;
          break;
        }
      }
    }
    if (!anyOpen && typeof getRegisteredModalOverlays === "function") {
      anyOpen = getRegisteredModalOverlays().some(
        (overlay) => overlay.blocksScrollLock && overlay.isOpen()
      );
    }
    document.body.classList.toggle("is-modal-open", anyOpen);
    document.body.classList.toggle("has-open-modal", anyOpen);
    if (document.documentElement && document.documentElement.classList) {
      document.documentElement.classList.toggle("is-modal-open", anyOpen);
    }
  }

  function syncModalBodyLock() {
    syncModalBodyScrollLock();
  }

  function initModalScrollLock() {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
      return;
    }
    const backdrops = document.querySelectorAll(MODAL_BACKDROP_SELECTOR);
    if (!backdrops || backdrops.length === 0) return;

    syncModalBodyScrollLock();

    if (typeof MutationObserver === "function") {
      const observer = new MutationObserver(() => {
        syncModalBodyScrollLock();
      });
      for (const backdrop of backdrops) {
        observer.observe(backdrop, {
          attributes: true,
          attributeFilter: ["class", "hidden"],
        });
      }
    }
  }

  function trapModalTabFocus(container, event, { fallbackEl } = {}) {
    if (!container || !event || event.key !== "Tab") {
      return false;
    }
    const focusables = Array.from(container.querySelectorAll(MODAL_FOCUSABLE_SELECTOR)).filter(
      (node) => !node.disabled && !node.hidden
    );
    if (focusables.length === 0) {
      if (fallbackEl && typeof fallbackEl.focus === "function") {
        event.preventDefault();
        fallbackEl.focus();
        return true;
      }
      return false;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const active = typeof document !== "undefined" ? document.activeElement : null;
    const outsideContainer =
      !active || (typeof container.contains === "function" && !container.contains(active));
    const onFallback = Boolean(fallbackEl && active === fallbackEl);
    if (event.shiftKey && (active === first || onFallback || outsideContainer)) {
      event.preventDefault();
      last.focus();
      return true;
    }
    if (!event.shiftKey && (active === last || outsideContainer)) {
      event.preventDefault();
      first.focus();
      return true;
    }
    return false;
  }

  function pushModalHistoryEntry(flagKey) {
    if (
      !flagKey ||
      typeof window === "undefined" ||
      !window.history ||
      typeof window.history.pushState !== "function"
    ) {
      return false;
    }
    try {
      const prevState =
        window.history.state && typeof window.history.state === "object"
          ? window.history.state
          : {};
      window.history.pushState({ ...prevState, [flagKey]: true }, "");
      return true;
    } catch (_err) {
      return false;
    }
  }

  function popModalHistoryEntry(
    flagKey,
    { fromPopstate = false, preserveNavigation = false, steps = 1 } = {}
  ) {
    if (fromPopstate || typeof window === "undefined" || !window.history) {
      return false;
    }
    let hasState = false;
    try {
      hasState = typeof state !== "undefined" && Boolean(state);
    } catch (_err) {
      hasState = false;
    }
    const history = window.history;
    const canTraverse =
      steps === 1 ? typeof history.back === "function" : typeof history.go === "function";
    if (!preserveNavigation && canTraverse) {
      if (hasState) {
        state.ignoringOverlayPopstate = true;
      }
      try {
        if (steps === 1) {
          history.back();
        } else {
          history.go(-steps);
        }
        return true;
      } catch (_backErr) {
        if (hasState) {
          state.ignoringOverlayPopstate = false;
        }
        return false;
      }
    }
    if (
      flagKey &&
      typeof window.history.replaceState === "function" &&
      window.history.state &&
      typeof window.history.state === "object" &&
      window.history.state[flagKey]
    ) {
      const cleaned = { ...window.history.state };
      delete cleaned[flagKey];
      try {
        window.history.replaceState(Object.keys(cleaned).length > 0 ? cleaned : null, "");
        return true;
      } catch (_replaceErr) {
        return false;
      }
    }
    return false;
  }

  initModalScrollLock();
