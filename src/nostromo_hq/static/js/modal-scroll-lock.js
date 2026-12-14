  function syncModalBodyScrollLock() {
    if (typeof document === "undefined" || !document.body || !document.body.classList) {
      return;
    }
    const selector =
      ".project-modal-backdrop, .boss-dialogue-modal-backdrop, .ds-backdrop, .board-lightbox, .uber-lightbox, .report-modal-backdrop";
    let anyOpen = false;
    if (typeof document.querySelectorAll === "function") {
      const backdrops = document.querySelectorAll(selector);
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
      anyOpen = Boolean(
        (hasState &&
          (state.projectModalOpen ||
            state.bossDialogueModalOpen ||
            state.metricsReportModalOpen ||
            state.archivedProjectsModalOpen ||
            (state.designStudio && state.designStudio.open) ||
            (state.boardLightbox && state.boardLightbox.open) ||
            (state.uberAgent && state.uberAgent.lightboxOpen))) ||
          secOpen ||
          refOpen ||
          depsOpen ||
          usageQuotasOpen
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
    const selector =
      ".project-modal-backdrop, .boss-dialogue-modal-backdrop, .ds-backdrop, .board-lightbox, .uber-lightbox";
    const backdrops = document.querySelectorAll(selector);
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

  initModalScrollLock();
