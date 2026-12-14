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

  function bindThemeTextSizeAndLightboxEvents() {
    applyHqTheme(readSavedHqTheme());
    applyHqTextSize(readSavedHqTextSize());

    if (els.ticketsNavBtn) {
      els.ticketsNavBtn.addEventListener("click", (event) => {
        const newTab = Boolean(event && (event.ctrlKey || event.metaKey || event.shiftKey));
        openTicketInTracker("", { newTab });
      });
    }
    if (els.bossOpenTicketsBtn) {
      els.bossOpenTicketsBtn.addEventListener("click", (event) => {
        const key = els.bossOpenTicketsBtn.dataset ? els.bossOpenTicketsBtn.dataset.ticketKey : "";
        const newTab = Boolean(event && (event.ctrlKey || event.metaKey || event.shiftKey));
        openTicketInTracker(key, { newTab });
      });
    }
    if (els.projectModalTabReadme) {
      els.projectModalTabReadme.addEventListener("click", () => {
        if (state.projectModalData) {
          renderProjectModalDocs(state.projectModalData, "readme");
        }
      });
    }
    if (els.projectModalTabChangelog) {
      els.projectModalTabChangelog.addEventListener("click", () => {
        if (state.projectModalData) {
          renderProjectModalDocs(state.projectModalData, "changelog");
        }
      });
    }

    if (els.themeToggleBtn) {
      els.themeToggleBtn.addEventListener("click", toggleHqTheme);
    }
    if (typeof document.querySelectorAll === "function") {
      const textToggles = document.querySelectorAll(".js-text-size-toggle");
      for (const btn of textToggles) {
        btn.addEventListener("click", toggleHqTextSize);
      }
    } else if (els.textSizeToggleBtn) {
      els.textSizeToggleBtn.addEventListener("click", toggleHqTextSize);
    }
    if (els.boardLightboxBackdrop) {
      els.boardLightboxBackdrop.addEventListener("click", () => {
        closeBoardScreenshotLightbox({ restoreFocus: true });
      });
    }
    if (els.boardLightboxClose) {
      els.boardLightboxClose.addEventListener("click", () => {
        closeBoardScreenshotLightbox({ restoreFocus: true });
      });
    }
    if (els.boardLightboxPrev) {
      els.boardLightboxPrev.addEventListener("click", () => stepBoardScreenshotLightbox(-1));
    }
    if (els.boardLightboxNext) {
      els.boardLightboxNext.addEventListener("click", () => stepBoardScreenshotLightbox(1));
    }
    if (els.boardLightboxOpenRaw) {
      els.boardLightboxOpenRaw.addEventListener("click", () => {
        const rawUrl = els.boardLightboxOpenRaw.dataset ? els.boardLightboxOpenRaw.dataset.rawUrl : "";
        if (rawUrl && typeof window !== "undefined" && typeof window.open === "function") {
          window.open(rawUrl, "_blank", "noopener,noreferrer");
        }
      });
    }

    // Unified SPA popstate handler for Android Back swipe across overlays, mobile detail, and tabs
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", (event) => {
        if (state.ignoringOverlayPopstate) {
          state.ignoringOverlayPopstate = false;
          return;
        }
        const evState = event && event.state && typeof event.state === "object" ? event.state : {};
        if (state.boardLightbox && state.boardLightbox.open && !evState.__hqScreenshotLightbox) {
          closeBoardScreenshotLightbox({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.designStudio && state.designStudio.open && !evState.__hqDesignStudioModal) {
          closeDesignStudioModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (
          state.dependenciesModalOpen &&
          !evState.__hqDependenciesModal &&
          typeof closeDependenciesModal === "function"
        ) {
          closeDependenciesModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.metricsReportModalOpen && !evState.__hqMetricsReportModal) {
          closeMetricsReportModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.archivedProjectsModalOpen && !evState.__hqArchivedProjectsModal) {
          closeArchivedProjectsModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (state.projectModalOpen && !evState.__hqProjectModal) {
          closeProjectOverviewModal({ restoreFocus: true, fromPopstate: true });
          return;
        }
        if (!(state.uberAgent && state.uberAgent.open)) {
          const route = parseHashRoute();
          if (
            state.bossMobileView === "detail" &&
            isMobileBossViewport() &&
            !evState.__hqBossMobileDetail
          ) {
            if (route.tab === "boss" && !route.ticketKey) {
              setBossMobileView("list", {
                restoreScroll: true,
                focusReturn: true,
                fromPopstate: true,
              });
              return;
            }
            if (route.tab !== "boss") {
              setBossMobileView("list", {
                restoreScroll: false,
                focusReturn: false,
                fromPopstate: true,
              });
            }
          }
          if (route.ticketKey) {
            void navigateToTicketKey(route.ticketKey, { updateHash: false, pushHistory: false });
          } else if (route.tab !== state.activeTab) {
            setActiveTab(route.tab, { updateHash: false });
          }
        }
      });
    }

    // Mobile in-content swipe-right on Boss ticket detail to return to ticket list
    if (els.bossDialogueDetail && typeof els.bossDialogueDetail.addEventListener === "function") {
      let sx = 0;
      let sy = 0;
      let ignoreSwipe = false;
      els.bossDialogueDetail.addEventListener(
        "touchstart",
        (ev) => {
          if (
            !isMobileBossViewport() ||
            state.bossMobileView !== "detail" ||
            !ev ||
            !ev.touches ||
            ev.touches.length !== 1
          ) {
            ignoreSwipe = true;
            return;
          }
          const t = ev.touches[0];
          sx = t.clientX;
          sy = t.clientY;
          ignoreSwipe = isInsideHorizontalUberScroller(ev.target);
        },
        { passive: true }
      );
      els.bossDialogueDetail.addEventListener(
        "touchend",
        (ev) => {
          if (ignoreSwipe || !ev || !ev.changedTouches || ev.changedTouches.length !== 1) {
            return;
          }
          const t = ev.changedTouches[0];
          const dx = t.clientX - sx;
          const dy = t.clientY - sy;
          if (dx >= 72 && Math.abs(dx) > Math.abs(dy) * 1.6) {
            setBossMobileView("list", { restoreScroll: true, focusReturn: true });
          }
        },
        { passive: true }
      );
    }
  }

