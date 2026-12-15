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
    if (typeof closeUberSessionsSheet === "function") {
      closeUberSessionsSheet({ restoreFocus: false, fromPopstate: true });
    }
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
            if (window.history.state?.__uberAgentSessions) {
              window.history.go(-2);
            } else {
              window.history.back();
            }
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
          delete cleaned.__uberAgentSessions;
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

  function handleUberAgentPopstate(event) {
    if (state.uberAgent.ignoringPopstate) {
      state.uberAgent.ignoringPopstate = false;
      if (!state.uberAgent.open) return;
      const poppedHasDrawerFlag = Boolean(
        event && event.state && typeof event.state === "object" && event.state.__uberAgentDrawer
      );
      if (poppedHasDrawerFlag) {
        state.uberAgent.historyPushed = true;
        return;
      }
      if (!window.history || typeof window.history.pushState !== "function") return;
      const baseState = event && event.state && typeof event.state === "object" ? event.state : null;
      try {
        window.history.pushState({ ...(baseState || {}), __uberAgentDrawer: true }, "");
        state.uberAgent.historyPushed = true;
      } catch (_repushErr) {
        state.uberAgent.historyPushed = false;
      }
      return;
    }
    if (!state.uberAgent.open) return;
    if (!event.state?.__uberAgentDrawer) {
      closeUberAgentDrawer({ restoreFocus: true, fromPopstate: true });
    } else if (event.state.__uberAgentSessions) {
      openUberSessionsSheet({ fromPopstate: true });
    } else if (state.uberAgent.sessionsOpen) {
      closeUberSessionsSheet({
        restoreFocus: state.uberAgent.sessionsDismissFocus ?? true,
        fromPopstate: true,
      });
    }
  }

  function bindUberComposerEvents() {
    if (els.uberAgentFileInput) {
      els.uberAgentFileInput.addEventListener("change", () => {
        const files = els.uberAgentFileInput.files ? Array.from(els.uberAgentFileInput.files) : [];
        els.uberAgentFileInput.value = "";
        for (const file of files) void uploadUberAttachment(file);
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
        if (imageItems.length === 0) return;
        event.preventDefault();
        for (const item of imageItems) {
          const file = typeof item.getAsFile === "function" ? item.getAsFile() : null;
          if (file) void uploadUberAttachment(file);
        }
      });
    }

    if (els.uberAgentComposerForm) {
      els.uberAgentComposerForm.addEventListener("dragover", (event) => {
        if (event.dataTransfer?.types.includes("Files")) {
          event.preventDefault();
        }
      });
      els.uberAgentComposerForm.addEventListener("drop", (event) => {
        const files = event.dataTransfer?.files;
        if (!files?.length) return;
        event.preventDefault();
        for (const file of files) {
          if (file.type.startsWith("image/")) void uploadUberAttachment(file);
        }
      });
      els.uberAgentComposerForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        void handleUberAgentSend();
      });
    }
    if (els.uberAgentSubmitBtn) {
      els.uberAgentSubmitBtn.addEventListener("click", (event) => {
        const isRunning =
          Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
        if (!isRunning) return;
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        void handleUberAgentStop();
      });
    }
  }

  function bindUberPopstateAndSwipeEvents() {
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", handleUberAgentPopstate);
    }

    // Natural mobile swipe-right dismiss (ignoring horizontal code/table scrollers)
    let swipeStartX = 0;
    let swipeStartY = 0;
    let swipeLastDx = 0;
    let swipeLastDy = 0;
    let swipeIgnored = false;
    let swipeDragging = false;

    const resetSwipe = () => {
      swipeDragging = false;
      swipeIgnored = false;
      els.uberAgentDrawer.classList.remove("is-dragging");
      if (els.uberAgentDrawer.style) els.uberAgentDrawer.style.transform = "";
    };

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
        if (!swipeDragging && dx > 12 && Math.abs(dx) > Math.abs(dy) * 1.6) {
          swipeDragging = true;
          els.uberAgentDrawer.classList.add("is-dragging");
        } else if (!swipeDragging && Math.abs(dy) > 16) {
          swipeIgnored = true;
          return;
        }
        if (swipeDragging && !state.uberAgent.sessionsOpen && els.uberAgentDrawer.style) {
          els.uberAgentDrawer.style.transform = `translateX(${Math.max(0, dx)}px)`;
        }
      },
      { passive: true }
    );

    els.uberAgentDrawer.addEventListener(
      "touchend",
      () => {
        if (!swipeDragging) {
          swipeIgnored = false;
          return;
        }
        const shouldDismiss =
          swipeLastDx >= 72 && Math.abs(swipeLastDx) > Math.abs(swipeLastDy) * 1.6;
        resetSwipe();
        if (shouldDismiss) {
          if (state.uberAgent.sessionsOpen) {
            closeUberSessionsSheet();
          } else {
            closeUberAgentDrawer({ restoreFocus: true });
          }
        }
      },
      { passive: true }
    );
    els.uberAgentDrawer.addEventListener("touchcancel", resetSwipe);

    if (typeof bindUberAgentSwipeOpenGesture === "function") {
      bindUberAgentSwipeOpenGesture();
    }
  }

  function bindUberAgentEvents() {
    if (!els.uberAgentDrawer || !els.uberAgentToggleBtn) return;

    els.uberAgentToggleBtn.addEventListener("click", () => toggleUberAgentDrawer());
    if (els.uberAgentIdeSyncBtn) {
      els.uberAgentIdeSyncBtn.addEventListener("click", () => {
        if (typeof handleUberIdeAutoSyncToggle === "function") {
          void handleUberIdeAutoSyncToggle();
        }
      });
    }
    if (els.uberAgentCloseBtn) {
      els.uberAgentCloseBtn.addEventListener("click", () => {
        closeUberAgentDrawer({ restoreFocus: true });
      });
    }
    if (els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.addEventListener("click", () => {
        if (state.uberAgent.resetting) return;
        setUberResetConfirmOpen(!state.uberAgent.resetConfirmOpen);
      });
    }
    if (els.uberAgentResetConfirmBtn) {
      els.uberAgentResetConfirmBtn.addEventListener("click", () => void handleUberAgentReset());
    }
    if (els.uberAgentResetCancelBtn) {
      els.uberAgentResetCancelBtn.addEventListener("click", () => {
        setUberResetConfirmOpen(false, { restoreFocus: true });
      });
    }
    if (els.uberAgentErrorDismiss) {
      els.uberAgentErrorDismiss.addEventListener("click", () => setUberAgentError(null));
    }
    if (els.uberAgentContextBtn) {
      els.uberAgentContextBtn.addEventListener("click", () => {
        state.uberAgent.contextEnabled = !state.uberAgent.contextEnabled;
        updateUberContextPill();
      });
    }

    bindUberComposerEvents();

    if (els.uberAgentThread) {
      els.uberAgentThread.addEventListener("scroll", () => updateUberScrollBottomButton());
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

    bindUberPopstateAndSwipeEvents();
    if (typeof bindUberSessionsEvents === "function") {
      bindUberSessionsEvents();
    }
    updateUberContextPill();
    updateUberComposerControls();
  }
