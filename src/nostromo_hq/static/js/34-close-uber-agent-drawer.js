  function closeUberAgentDrawer({
    restoreFocus = true,
    fromPopstate = false,
    preserveNavigation = false,
  } = {}) {
    if (!state.uberAgent.open) {
      return;
    }

    hideDarkTooltip();
    closeUberLightbox({ restoreFocus: false });
    setUberResetConfirmOpen(false);
    state.uberAgent.open = false;
    if (typeof syncUberPollingTimers === "function") {
      syncUberPollingTimers();
    }

    if (els.uberAgentDrawer) {
      els.uberAgentDrawer.classList.add("hidden");
      els.uberAgentDrawer.classList.remove("is-dragging");
      els.uberAgentDrawer.setAttribute("aria-hidden", "true");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
    }
    if (els.uberAgentToggleBtn) {
      els.uberAgentToggleBtn.classList.remove("is-open");
      els.uberAgentToggleBtn.setAttribute("aria-expanded", "false");
    }

    updateUberTriggerDot();

    const currentHash =
      typeof window !== "undefined" && window.location ? String(window.location.hash || "") : "";
    const didNavigateWhileOpen =
      state.uberAgent.navigatedWhileOpen ||
      currentHash !== state.uberAgent.openedHash ||
      state.activeTab !== state.uberAgent.openedTab;
    const shouldPreserveNavigation = Boolean(preserveNavigation || didNavigateWhileOpen);
    state.uberAgent.navigatedWhileOpen = false;

    const savedY = state.uberAgent.savedScrollY;
    if (
      !shouldPreserveNavigation &&
      typeof window !== "undefined" &&
      typeof window.scrollTo === "function"
    ) {
      window.scrollTo(0, savedY);
    }

    if (fromPopstate) {
      state.uberAgent.ignoringPopstate = false;
    }

    if (state.uberAgent.historyPushed) {
      state.uberAgent.historyPushed = false;
      if (!fromPopstate && typeof window !== "undefined" && window.history) {
        if (!shouldPreserveNavigation && typeof window.history.back === "function") {
          state.uberAgent.ignoringPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.uberAgent.ignoringPopstate = false;
          }
        } else if (
          typeof window.history.replaceState === "function" &&
          window.history.state &&
          typeof window.history.state === "object" &&
          window.history.state.__uberAgentDrawer
        ) {
          const cleaned = { ...window.history.state };
          delete cleaned.__uberAgentDrawer;
          try {
            window.history.replaceState(Object.keys(cleaned).length > 0 ? cleaned : null, "");
          } catch (_replaceErr) {
            // ignore history replace errors
          }
        }
      }
    }

    if (restoreFocus && els.uberAgentToggleBtn && typeof els.uberAgentToggleBtn.focus === "function") {
      els.uberAgentToggleBtn.focus();
    }
  }

  function toggleUberAgentDrawer() {
    if (state.uberAgent.open) {
      closeUberAgentDrawer({ restoreFocus: true });
    } else {
      openUberAgentDrawer({ focusInput: true });
    }
  }

  function isInsideHorizontalUberScroller(targetNode) {
    let cursor =
      targetNode && targetNode.nodeType === 1
        ? targetNode
        : targetNode && (targetNode.parentElement || targetNode.parentNode);
    while (cursor && cursor !== els.uberAgentDrawer && cursor.nodeType === 1) {
      const tag = typeof cursor.tagName === "string" ? cursor.tagName.toUpperCase() : "";
      const isScrollCandidate =
        tag === "PRE" ||
        tag === "CODE" ||
        tag === "TABLE" ||
        (cursor.classList &&
          (cursor.classList.contains("md-table-wrap") ||
            cursor.classList.contains("table-scroll") ||
            cursor.classList.contains("timeline-scroller") ||
            cursor.classList.contains("uber-attachments-preview")));
      if (
        isScrollCandidate &&
        typeof cursor.scrollWidth === "number" &&
        typeof cursor.clientWidth === "number" &&
        cursor.scrollWidth > cursor.clientWidth + 1
      ) {
        return true;
      }
      cursor = cursor.parentElement;
    }
    return false;
  }

  function bindUberAgentEvents() {
    if (!els.uberAgentDrawer || !els.uberAgentToggleBtn) {
      return;
    }

    els.uberAgentToggleBtn.addEventListener("click", () => {
      toggleUberAgentDrawer();
    });

    if (els.uberAgentCloseBtn) {
      els.uberAgentCloseBtn.addEventListener("click", () => {
        closeUberAgentDrawer({ restoreFocus: true });
      });
    }

    if (els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.addEventListener("click", () => {
        const messages =
          state.uberAgent.stateData && Array.isArray(state.uberAgent.stateData.messages)
            ? state.uberAgent.stateData.messages
            : [];
        if (messages.length === 0) {
          void handleUberAgentReset();
        } else {
          setUberResetConfirmOpen(!state.uberAgent.resetConfirmOpen);
        }
      });
    }

    if (els.uberAgentResetConfirmBtn) {
      els.uberAgentResetConfirmBtn.addEventListener("click", () => {
        void handleUberAgentReset();
      });
    }

    if (els.uberAgentResetCancelBtn) {
      els.uberAgentResetCancelBtn.addEventListener("click", () => {
        setUberResetConfirmOpen(false, { restoreFocus: true });
      });
    }

    if (els.uberAgentErrorDismiss) {
      els.uberAgentErrorDismiss.addEventListener("click", () => {
        setUberAgentError(null);
      });
    }

    if (els.uberAgentContextBtn) {
      els.uberAgentContextBtn.addEventListener("click", () => {
        state.uberAgent.contextEnabled = !state.uberAgent.contextEnabled;
        updateUberContextPill();
      });
    }

    if (els.uberAgentAttachBtn && els.uberAgentFileInput) {
      els.uberAgentAttachBtn.addEventListener("click", () => {
        els.uberAgentFileInput.value = "";
        els.uberAgentFileInput.click();
      });
      els.uberAgentFileInput.addEventListener("change", () => {
        const files = els.uberAgentFileInput.files ? Array.from(els.uberAgentFileInput.files) : [];
        for (const file of files) {
          void uploadUberAttachment(file);
        }
      });
    }

    if (els.uberAgentInput) {
      els.uberAgentInput.addEventListener("input", () => {
        autoResizeUberInput();
        updateUberComposerControls();
      });
      els.uberAgentInput.addEventListener("keydown", (event) => {
        if (
          event &&
          event.key === "Enter" &&
          !event.shiftKey &&
          !event.isComposing &&
          event.keyCode !== 229
        ) {
          event.preventDefault();
          void handleUberAgentSend();
        }
      });
      els.uberAgentInput.addEventListener("paste", (event) => {
        const items =
          event && event.clipboardData && event.clipboardData.items
            ? Array.from(event.clipboardData.items)
            : [];
        const imageItems = items.filter(
          (item) => item && typeof item.type === "string" && item.type.startsWith("image/")
        );
        if (imageItems.length === 0) {
          return;
        }
        event.preventDefault();
        for (const item of imageItems) {
          const file = typeof item.getAsFile === "function" ? item.getAsFile() : null;
          if (file) {
            void uploadUberAttachment(file);
          }
        }
      });
    }

    if (els.uberAgentComposerForm) {
      els.uberAgentComposerForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        void handleUberAgentSend();
      });
    }

    if (els.uberAgentSubmitBtn) {
      els.uberAgentSubmitBtn.addEventListener("click", (event) => {
        const isRunning =
          Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
        if (isRunning) {
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          void handleUberAgentStop();
        }
      });
    }

    if (els.uberAgentThread) {
      els.uberAgentThread.addEventListener("scroll", () => {
        updateUberScrollBottomButton();
      });
    }

    if (els.uberAgentScrollBottomBtn) {
      els.uberAgentScrollBottomBtn.addEventListener("click", () => {
        scrollUberThreadToBottom({ smooth: true });
      });
    }

    if (els.uberAgentLightbox) {
      els.uberAgentLightbox.addEventListener("click", (event) => {
        if (event && event.target === els.uberAgentLightbox) {
          closeUberLightbox({ restoreFocus: true });
        }
      });
    }
    if (els.uberAgentLightboxClose) {
      els.uberAgentLightboxClose.addEventListener("click", () => {
        closeUberLightbox({ restoreFocus: true });
      });
    }

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", (event) => {
        if (state.uberAgent.ignoringPopstate) {
          state.uberAgent.ignoringPopstate = false;
          if (state.uberAgent.open) {
            const poppedHasDrawerFlag = Boolean(
              event && event.state && typeof event.state === "object" && event.state.__uberAgentDrawer
            );
            if (poppedHasDrawerFlag) {
              state.uberAgent.historyPushed = true;
            } else if (window.history && typeof window.history.pushState === "function") {
              const baseState =
                event && event.state && typeof event.state === "object" ? event.state : null;
              try {
                window.history.pushState({ ...(baseState || {}), __uberAgentDrawer: true }, "");
                state.uberAgent.historyPushed = true;
              } catch (_repushErr) {
                state.uberAgent.historyPushed = false;
              }
            }
          }
          return;
        }
        if (state.uberAgent.open && !(event && event.state && event.state.__uberAgentDrawer)) {
          closeUberAgentDrawer({ restoreFocus: true, fromPopstate: true });
        }
      });
    }

    // Natural mobile swipe-right dismiss (ignoring horizontal code/table scrollers)
    let swipeStartX = 0;
    let swipeStartY = 0;
    let swipeLastDx = 0;
    let swipeLastDy = 0;
    let swipeIgnored = false;
    let swipeDragging = false;

    els.uberAgentDrawer.addEventListener(
      "touchstart",
      (event) => {
        if (!state.uberAgent.open || !event || !event.touches || event.touches.length !== 1) {
          swipeIgnored = true;
          return;
        }
        const touch = event.touches[0];
        swipeStartX = touch.clientX;
        swipeStartY = touch.clientY;
        swipeLastDx = 0;
        swipeLastDy = 0;
        swipeDragging = false;
        swipeIgnored = isInsideHorizontalUberScroller(event.target);
      },
      { passive: true }
    );

    els.uberAgentDrawer.addEventListener(
      "touchmove",
      (event) => {
        if (swipeIgnored || !state.uberAgent.open || !event || !event.touches || event.touches.length !== 1) {
          return;
        }
        const touch = event.touches[0];
        const dx = touch.clientX - swipeStartX;
        const dy = touch.clientY - swipeStartY;
        swipeLastDx = dx;
        swipeLastDy = dy;
        if (!swipeDragging) {
          if (dx > 12 && Math.abs(dx) > Math.abs(dy) * 1.6) {
            swipeDragging = true;
            els.uberAgentDrawer.classList.add("is-dragging");
          } else if (Math.abs(dy) > 16) {
            swipeIgnored = true;
            return;
          }
        }
        if (swipeDragging && els.uberAgentDrawer.style) {
          els.uberAgentDrawer.style.transform = `translateX(${Math.max(0, dx)}px)`;
        }
      },
      { passive: true }
    );

    const finishSwipe = () => {
      if (!swipeDragging) {
        swipeIgnored = false;
        return;
      }
      const shouldDismiss =
        swipeLastDx >= 72 && Math.abs(swipeLastDx) > Math.abs(swipeLastDy) * 1.6;
      swipeDragging = false;
      swipeIgnored = false;
      els.uberAgentDrawer.classList.remove("is-dragging");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
      if (shouldDismiss) {
        closeUberAgentDrawer({ restoreFocus: true });
      }
    };

    els.uberAgentDrawer.addEventListener("touchend", finishSwipe, { passive: true });
    els.uberAgentDrawer.addEventListener("touchcancel", () => {
      swipeDragging = false;
      swipeIgnored = false;
      els.uberAgentDrawer.classList.remove("is-dragging");
      if (els.uberAgentDrawer.style) {
        els.uberAgentDrawer.style.transform = "";
      }
    });

    if (typeof bindUberAgentSwipeOpenGesture === "function") {
      bindUberAgentSwipeOpenGesture();
    }

    updateUberContextPill();
    updateUberComposerControls();
  }

  /* ========================================================================
     Compact ManicTime-Style Overview Activity Timeline (TKT-0072)
     ======================================================================== */

  const TIMELINE_MIN_ZOOM = 1;
  const TIMELINE_MAX_ZOOM = 24;
  const TIMELINE_ZOOM_STEP = 1.5;
  const TIMELINE_LABEL_MIN_WIDTH_PX = 58;
  const TIMELINE_BAR_MIN_WIDTH_PX = 4;
  const TIMELINE_RAIL_WIDTH_DESKTOP = 76;
  const TIMELINE_RAIL_WIDTH_MOBILE = 64;
  const TIMELINE_MONTH_NAMES = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
  ];
  const TIMELINE_ROLE_LABELS = {
    boss: "Boss",
    "ui-designer": "Design",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI-Grader",
    "security-auditor": "Security Auditor",
    "refactor-auditor": "Refactor Auditor",
  };

  function getTimelineRailWidthPx() {
    if (typeof window !== "undefined" && typeof window.innerWidth === "number" && window.innerWidth <= 720) {
      return TIMELINE_RAIL_WIDTH_MOBILE;
    }
    return TIMELINE_RAIL_WIDTH_DESKTOP;
  }

  function formatTimelineDuration(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
      return "0m";
    }
    const whole = Math.round(seconds);
    if (whole < 60) {
      return `${whole}s`;
    }
    const totalMinutes = Math.floor(whole / 60);
    if (totalMinutes < 60) {
      return `${totalMinutes}m`;
    }
    const hours = Math.floor(totalMinutes / 60);
    const remMins = totalMinutes % 60;
    if (hours < 24) {
      return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`;
    }
    const days = Math.floor(hours / 24);
    const remHours = hours % 24;
    return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
  }

  function formatTimelineBytes(bytes) {
    if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) {
      return "0 B";
    }
    if (bytes < 1024) {
      return `${Math.round(bytes)} B`;
    }
    const kib = bytes / 1024;
    if (kib < 1024) {
      return `${kib >= 100 ? Math.round(kib) : kib.toFixed(1)} KiB`;
    }
    const mib = kib / 1024;
    if (mib < 1024) {
      return `${mib >= 100 ? Math.round(mib) : mib.toFixed(1)} MiB`;
    }
    const gib = mib / 1024;
    return `${gib >= 100 ? Math.round(gib) : gib.toFixed(2)} GiB`;
  }

  function formatTimelineTokens(count) {
    if (typeof count !== "number" || !Number.isFinite(count) || count <= 0) {
      return "0";
    }
    if (count >= 1000000) {
      return `${(count / 1000000).toFixed(1)}M`;
    }
    if (count >= 1000) {
      return `${(count / 1000).toFixed(1)}k`;
    }
    return String(Math.round(count));
  }

  function formatTimelineClock(ms, includeDate = false) {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) {
      return "—";
    }
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    if (!includeDate) {
      return `${hh}:${mm}`;
    }
    const mon = TIMELINE_MONTH_NAMES[dt.getMonth()] || "";
    return `${mon} ${dt.getDate()} ${hh}:${mm}`;
  }

  function formatTimelineTickLabel(ms, stepMs, spanMs) {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) {
      return "";
    }
    const mon = TIMELINE_MONTH_NAMES[dt.getMonth()] || "";
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    if (spanMs > 36 * 3600 * 1000 && stepMs >= 12 * 3600 * 1000) {
      return `${mon} ${dt.getDate()}`;
    }
    if (spanMs > 36 * 3600 * 1000 && dt.getHours() === 0 && dt.getMinutes() === 0) {
      return `${mon} ${dt.getDate()}`;
    }
    return `${hh}:${mm}`;
  }

  function resolveTimelineRoleClass(role) {
    const normalized = String(role || "").trim().toLowerCase();
    if (normalized === "boss") {
      return "tl-role-boss";
    }
    if (normalized === "ui-designer" || normalized === "design") {
      return "tl-role-design";
    }
    if (normalized === "qa") {
      return "tl-role-qa";
    }
    if (normalized === "ui-grader" || normalized === "grader") {
      return "tl-role-grader";
    }
    if (normalized === "refactor-auditor" || normalized === "refactor-audit") {
      return "tl-role-refactor";
    }
    return "tl-role-dev";
  }

  function formatTimelineRoleLabel(role) {
    const normalized = String(role || "").trim().toLowerCase();
    return TIMELINE_ROLE_LABELS[normalized] || (normalized ? normalized.toUpperCase() : "Dev");
  }

  function chooseTimelineTickStepMs(spanMs, trackWidthPx) {
    const targetTicks = Math.max(3, Math.floor(trackWidthPx / 110));
    const rawStepMs = spanMs / targetTicks;
    const candidates = [
      5 * 60 * 1000,
      10 * 60 * 1000,
      15 * 60 * 1000,
      30 * 60 * 1000,
      60 * 60 * 1000,
      2 * 60 * 60 * 1000,
      3 * 60 * 60 * 1000,
      6 * 60 * 60 * 1000,
      12 * 60 * 60 * 1000,
      24 * 60 * 60 * 1000,
      48 * 60 * 60 * 1000,
    ];
    for (const step of candidates) {
      if (step >= rawStepMs) {
        return step;
      }
    }
    return candidates[candidates.length - 1];
  }

  function computeTimelineTrackWidthPx() {
    const railW = getTimelineRailWidthPx();
    const scrollerWidth =
      els.timelineScroller &&
        typeof els.timelineScroller.clientWidth === "number" &&
        els.timelineScroller.clientWidth > 0
        ? els.timelineScroller.clientWidth
        : 1200;
    const baseTrackWidth = Math.max(240, scrollerWidth - railW);
    return Math.max(baseTrackWidth, Math.round(baseTrackWidth * state.timeline.zoom));
  }

  function getTimelineMaxScrollLeft() {
    if (!els.timelineScroller) {
      return 0;
    }
    const clientW = els.timelineScroller.clientWidth || 0;
    const computedW = getTimelineRailWidthPx() + computeTimelineTrackWidthPx();
    const scrollW = Math.max(els.timelineScroller.scrollWidth || 0, computedW);
    return Math.max(0, scrollW - clientW);
  }

  function updateTimelineNowButtonState() {
    if (!els.timelineSnapNow || !els.timelineScroller) {
      return;
    }
    const maxScroll = getTimelineMaxScrollLeft();
    const inHistory = maxScroll > 4 && !state.timeline.pinnedToLive;
    els.timelineSnapNow.classList.toggle("is-history-mode", inHistory);
  }

  function syncTimelineRangeButtons() {
    if (!Array.isArray(els.timelineRangeButtons)) {
      return;
    }
    const isZoomed = Math.abs((state.timeline.zoom || 1) - 1) > 0.001;
    els.timelineRangeButtons.forEach((btn) => {
      if (!btn || !btn.dataset) {
        return;
      }
      const btnHours = Number(btn.dataset.timelineHours);
      const isActive = !isZoomed && btnHours === state.timeline.rangeHours;
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-pressed", isActive ? "true" : "false");
    });
  }

  function renderTimelineSummaryStrip(summary) {
    if (!summary) {
      return;
    }
    if (els.timelineMetricUtil) {
      const activeText = formatTimelineDuration(summary.active_seconds);
      const idleText = formatTimelineDuration(summary.idle_seconds);
      els.timelineMetricUtil.textContent = `Active ${activeText} · Idle ${idleText}`;
      const utilPct =
        typeof summary.utilization_pct === "number" ? summary.utilization_pct.toFixed(1) : "0.0";
      const gaps = typeof summary.idle_gaps_count === "number" ? summary.idle_gaps_count : 0;
      const utilTip = `Utilization ${utilPct}% · ${gaps} idle gap${gaps === 1 ? "" : "s"}`;
      els.timelineMetricUtil.setAttribute("data-tooltip-compact", "true");
      setCustomTooltip(els.timelineMetricUtil, utilTip, utilTip);
    }

    if (els.timelineMetricCompute) {
      const cloudSec = typeof summary.cloud_seconds === "number" ? summary.cloud_seconds : 0;
      const localSec = typeof summary.local_seconds === "number" ? summary.local_seconds : 0;
      if (cloudSec + localSec > 0) {
        const cloudPct = Math.max(0, Math.min(100, Math.round(summary.cloud_pct || 0)));
        const localPct = Math.max(0, 100 - cloudPct);
        els.timelineMetricCompute.textContent = `Cloud ${cloudPct}% · Local ${localPct}%`;
        const inTok = formatTimelineTokens(summary.total_input_tokens);
        const outTok = formatTimelineTokens(summary.total_output_tokens);
        const computeTip =
          `Cloud AI ${formatTimelineDuration(cloudSec)} · Local ${formatTimelineDuration(localSec)}\n` +
          `Tokens: ${inTok} in · ${outTok} out`;
        els.timelineMetricCompute.setAttribute("data-tooltip-compact", "true");
        setCustomTooltip(els.timelineMetricCompute, computeTip, computeTip);
      } else {
        els.timelineMetricCompute.textContent = "Cloud — · Local —";
        els.timelineMetricCompute.setAttribute("data-tooltip-compact", "true");
        setCustomTooltip(els.timelineMetricCompute, "No transcript activity in this window");
      }
    }

    if (els.timelineMetricNet) {
      const rxText = formatTimelineBytes(summary.net_rx_bytes);
      const txText = formatTimelineBytes(summary.net_tx_bytes);
      els.timelineMetricNet.textContent = `Net ↓ ${rxText} · ↑ ${txText}`;
      const netTip = `Non-loopback network transfer in window\nRX ${rxText} · TX ${txText}`;
      els.timelineMetricNet.setAttribute("data-tooltip-compact", "true");
      setCustomTooltip(els.timelineMetricNet, netTip, netTip);
    }
  }

