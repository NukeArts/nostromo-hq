  const MODAL_BACKDROP_SELECTOR =
    ".project-modal-backdrop, .boss-dialogue-modal-backdrop, .ds-backdrop, .board-lightbox, .uber-lightbox, .uber-sessions-backdrop, .report-modal-backdrop";

  const MODAL_FOCUSABLE_SELECTOR =
    "button, input, select, textarea, [href], [tabindex]:not([tabindex='-1'])";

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
    if (!anyOpen) {
      let hasState = false;
      try {
        hasState = typeof state !== "undefined" && Boolean(state);
      } catch (_err) {
        hasState = false;
      }
      let secOpen = false;
      try {
        secOpen = Boolean(typeof secAuditUi !== "undefined" && secAuditUi && secAuditUi.modalOpen);
      } catch (_err) {
        secOpen = false;
      }
      let refOpen = false;
      try {
        refOpen = Boolean(typeof refAuditUi !== "undefined" && refAuditUi && refAuditUi.modalOpen);
      } catch (_err) {
        refOpen = false;
      }
      let depsOpen = Boolean(hasState && state.dependenciesModalOpen);
      if (!depsOpen) {
        try {
          depsOpen = Boolean(typeof depsUi !== "undefined" && depsUi && depsUi.open);
        } catch (_err) {
          depsOpen = false;
        }
      }
      let usageQuotasOpen = Boolean(hasState && state.usageQuotasModalOpen);
      if (!usageQuotasOpen) {
        try {
          usageQuotasOpen = Boolean(
            typeof usageQuotasUi !== "undefined" && usageQuotasUi && usageQuotasUi.open
          );
        } catch (_err) {
          usageQuotasOpen = false;
        }
      }
      let infoGuideOpen = Boolean(hasState && state.infoGuideModalOpen);
      if (!infoGuideOpen) {
        try {
          infoGuideOpen = Boolean(
            typeof infoGuideUi !== "undefined" && infoGuideUi && infoGuideUi.open
          );
        } catch (_err) {
          infoGuideOpen = false;
        }
      }
      let reportModalOpen = false;
      try {
        reportModalOpen = Boolean(
          typeof reportModalUi !== "undefined" && reportModalUi && reportModalUi.open
        );
      } catch (_err) {
        reportModalOpen = false;
      }
      anyOpen = Boolean(
        (hasState &&
          (state.projectModalOpen ||
            state.bossDialogueModalOpen ||
            state.metricsReportModalOpen ||
            state.archivedProjectsModalOpen ||
            state.overviewInspectModalOpen ||
            (state.designStudio && state.designStudio.open) ||
            (state.boardLightbox && state.boardLightbox.open) ||
            (state.uberAgent && state.uberAgent.lightboxOpen))) ||
          secOpen ||
          refOpen ||
          depsOpen ||
          usageQuotasOpen ||
          infoGuideOpen ||
          reportModalOpen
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
