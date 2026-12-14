  function cleanProjectDocMarkdown(markdownText) {
    if (typeof markdownText !== "string" || !markdownText) {
      return "";
    }
    const lines = markdownText.split(/\r?\n/);
    const out = [];
    let inFence = false;
    for (const line of lines) {
      if (/^\s*(?:```|~~~)/.test(line)) {
        inFence = !inFence;
        out.push(line);
        continue;
      }
      if (inFence) {
        out.push(line);
        continue;
      }
      // Strip invisible HTML marker comments (e.g., <!-- AUTO:VERSION -->)
      let cleaned = line.replace(/\s*<!--[\s\S]*?-->\s*/g, (m, offset) =>
        offset === 0 ? "" : " "
      );
      // Render relative repo file links like [VERSION](VERSION) or [CHANGELOG.md](CHANGELOG.md)
      // as clean inline code/labels rather than raw markdown brackets
      cleaned = cleaned.replace(
        /(?<!!)\[([^\]]+)\]\((?!https?:\/\/|mailto:|file:|\/|#)([A-Za-z0-9._/-]+)\)/g,
        (_m, label) => (label.includes("`") ? label : `\`${label}\``)
      );
      if (line.trim().startsWith("<!--") && !cleaned.trim()) {
        continue;
      }
      out.push(cleaned.trimEnd());
    }
    return out.join("\n").trim();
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
          state.usageQuotasModalOpen &&
          !evState.__hqUsageQuotasModal &&
          typeof closeUsageQuotasModal === "function"
        ) {
          closeUsageQuotasModal({ restoreFocus: true, fromPopstate: true });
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

  /* ========================================================================
     Uber Agent Collapsible Chat Sidebar (TKT-0081)
     ======================================================================== */

  const UBER_AGENT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
  const UBER_AGENT_POLL_MS = 1000;
  const UBER_AGENT_STARTER_PROMPTS = [
    "Summarize active crews",
    "Review blocked tickets",
    "Check host health",
  ];
  const UBER_TAB_LABELS = {
    overview: "Overview",
    boss: "Boss",
    "ui-designer": "UI-Designer",
    dev: "Dev",
    qa: "QA",
    "ui-grader": "UI-Grader",
  };

  function isMobileUberViewport() {
    return typeof window !== "undefined" && typeof window.innerWidth === "number"
      ? window.innerWidth <= 640
      : false;
  }

  function formatUberRelativeTime(isoString, nowMs = Date.now()) {
    const ts = parseStrictIsoTimestampMs(isoString);
    if (ts === null || !Number.isFinite(nowMs)) {
      return "";
    }
    const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
    if (diffSec < 45) {
      return "just now";
    }
    if (diffSec < 3600) {
      return `${Math.floor(diffSec / 60)}m ago`;
    }
    if (diffSec < 86400) {
      return `${Math.floor(diffSec / 3600)}h ago`;
    }
    return `${Math.floor(diffSec / 86400)}d ago`;
  }

  function formatUberElapsedSeconds(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
      return "0s";
    }
    const whole = Math.max(0, Math.round(seconds));
    if (whole < 60) {
      return `${whole}s`;
    }
    const mins = Math.floor(whole / 60);
    const rem = whole % 60;
    return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
  }

  function computeUberLiveElapsedSeconds(startedAtIso, nowMs = Date.now()) {
    const startMs = parseStrictIsoTimestampMs(startedAtIso);
    if (startMs === null || !Number.isFinite(nowMs)) {
      return 0;
    }
    return Math.max(0, Math.floor((nowMs - startMs) / 1000));
  }

  function deriveUberChatTitle(messages) {
    if (!Array.isArray(messages)) {
      return "";
    }
    const firstUser = messages.find(
      (item) => item && item.role === "user" && typeof item.content === "string" && item.content.trim()
    );
    if (!firstUser) {
      return "";
    }
    const singleLine = firstUser.content.replace(/\s+/g, " ").trim();
    if (singleLine.length <= 44) {
      return singleLine;
    }
    return `${singleLine.slice(0, 43).trimEnd()}…`;
  }

  function getCurrentUberViewContext() {
    const tab = VALID_TABS.has(state.activeTab) ? state.activeTab : "overview";
    let ticketKey = null;
    let project = null;
    if (
      tab === "boss" &&
      state.selectedBossTicketDetail &&
      typeof state.selectedBossTicketDetail.ticket_key === "string" &&
      state.selectedBossTicketDetail.ticket_key.trim()
    ) {
      ticketKey = state.selectedBossTicketDetail.ticket_key.trim();
      if (
        typeof state.selectedBossTicketDetail.project === "string" &&
        state.selectedBossTicketDetail.project.trim()
      ) {
        project = state.selectedBossTicketDetail.project.trim();
      }
    } else if (state.projectModalOpen && state.projectModalProject) {
      project = String(state.projectModalProject).trim() || null;
    } else if (
      tab !== "overview" &&
      state.selectedArtifactProject &&
      typeof state.selectedArtifactProject[tab] === "string" &&
      state.selectedArtifactProject[tab].trim()
    ) {
      project = state.selectedArtifactProject[tab].trim();
    }
    return { tab, ticket_key: ticketKey, project };
  }

  function updateUberContextPill() {
    if (!els.uberAgentContextBtn || !els.uberAgentContextLabel) {
      return;
    }
    const ctx = getCurrentUberViewContext();
    const tabLabel = UBER_TAB_LABELS[ctx.tab] || "Overview";
    const summary = ctx.ticket_key
      ? ctx.ticket_key
      : ctx.project
        ? `${tabLabel} · ${ctx.project}`
        : tabLabel;
    const enabled = Boolean(state.uberAgent.contextEnabled);
    els.uberAgentContextBtn.classList.toggle("is-enabled", enabled);
    els.uberAgentContextBtn.setAttribute("aria-pressed", String(enabled));
    els.uberAgentContextLabel.textContent = enabled
      ? `Context · ${summary}`
      : "Context · Off";
    setCustomTooltip(
      els.uberAgentContextBtn,
      enabled
        ? `Including view context (${summary}) — click to exclude`
        : `View context excluded — click to include (${summary})`,
      enabled ? `View context enabled: ${summary}` : "View context disabled"
    );
  }

  function setUberAgentError(message) {
    state.uberAgent.error = message ? String(message) : null;
    if (!els.uberAgentError || !els.uberAgentErrorText) {
      return;
    }
    if (state.uberAgent.error) {
      els.uberAgentErrorText.textContent = state.uberAgent.error;
      els.uberAgentError.classList.remove("hidden");
    } else {
      els.uberAgentErrorText.textContent = "";
      els.uberAgentError.classList.add("hidden");
    }
  }

  function setUberResetConfirmOpen(isOpen, { restoreFocus = false } = {}) {
    state.uberAgent.resetConfirmOpen = Boolean(isOpen);
    if (els.uberAgentResetConfirm) {
      els.uberAgentResetConfirm.classList.toggle("hidden", !state.uberAgent.resetConfirmOpen);
    }
    if (!state.uberAgent.resetConfirmOpen && restoreFocus && els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.focus();
    }
  }

  function openUberLightbox(url, triggerEl = null) {
    if (!els.uberAgentLightbox || !els.uberAgentLightboxImg || !url) {
      return;
    }
    state.uberAgent.lightboxOpen = true;
    state.uberAgent.lightboxTriggerEl = triggerEl || document.activeElement || null;
    els.uberAgentLightboxImg.src = url;
    els.uberAgentLightbox.classList.remove("hidden");
    els.uberAgentLightbox.setAttribute("aria-hidden", "false");
    if (els.uberAgentLightboxClose && typeof els.uberAgentLightboxClose.focus === "function") {
      els.uberAgentLightboxClose.focus();
    }
  }

  function closeUberLightbox({ restoreFocus = true } = {}) {
    if (!state.uberAgent.lightboxOpen) {
      return;
    }
    state.uberAgent.lightboxOpen = false;
    if (els.uberAgentLightbox) {
      els.uberAgentLightbox.classList.add("hidden");
      els.uberAgentLightbox.setAttribute("aria-hidden", "true");
    }
    if (els.uberAgentLightboxImg) {
      els.uberAgentLightboxImg.removeAttribute("src");
    }
    const target = state.uberAgent.lightboxTriggerEl;
    state.uberAgent.lightboxTriggerEl = null;
    if (restoreFocus && target && typeof target.focus === "function") {
      target.focus();
    }
  }

  function updateUberTriggerDot() {
    if (!els.uberAgentTriggerDot) {
      return;
    }
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    const showDot = isRunning && !state.uberAgent.open;
    els.uberAgentTriggerDot.classList.toggle("hidden", !showDot);
  }

  function autoResizeUberInput() {
    const input = els.uberAgentInput;
    if (!input || !input.style) {
      return;
    }
    input.style.height = "auto";
    const scrollH = typeof input.scrollHeight === "number" ? input.scrollHeight : 0;
    if (scrollH > 0) {
      input.style.height = `${Math.min(140, Math.max(24, scrollH))}px`;
    }
  }

  function updateUberComposerControls() {
    const isRunning =
      Boolean(state.uberAgent.stateData) && state.uberAgent.stateData.status === "running";
    const hasDraft = Boolean(
      els.uberAgentInput &&
      typeof els.uberAgentInput.value === "string" &&
      els.uberAgentInput.value.trim()
    );
    const hasAttachments = state.uberAgent.pendingAttachments.length > 0;
    const isUploading = state.uberAgent.uploadingCount > 0;

    if (els.uberAgentNewChatBtn) {
      els.uberAgentNewChatBtn.disabled = isRunning || state.uberAgent.sending;
      setCustomTooltip(
        els.uberAgentNewChatBtn,
        isRunning ? "Stop active turn before starting a new chat" : "New chat",
        isRunning ? "New chat disabled while running" : "Start new chat"
      );
    }

    if (els.uberAgentAttachBtn) {
      els.uberAgentAttachBtn.disabled = isRunning || state.uberAgent.sending;
    }

    if (els.uberAgentSubmitBtn && els.uberAgentSubmitIcon) {
      if (isRunning) {
        els.uberAgentSubmitBtn.classList.add("is-stop");
        els.uberAgentSubmitBtn.type = "button";
        els.uberAgentSubmitBtn.disabled = state.uberAgent.stopping;
        els.uberAgentSubmitIcon.textContent = "■";
        setCustomTooltip(els.uberAgentSubmitBtn, "Stop generation", "Stop Uber Agent");
      } else {
        els.uberAgentSubmitBtn.classList.remove("is-stop");
        els.uberAgentSubmitBtn.type = "submit";
        els.uberAgentSubmitBtn.disabled =
          state.uberAgent.sending || isUploading || (!hasDraft && !hasAttachments);
        els.uberAgentSubmitIcon.textContent = "→";
        setCustomTooltip(els.uberAgentSubmitBtn, "Send (Enter)", "Send message");
      }
    }
  }

  function renderUberAttachmentsPreview() {
    const container = els.uberAgentAttachmentsPreview;
    if (!container) {
      return;
    }
    clearNode(container);
    const items = state.uberAgent.pendingAttachments;
    const uploading = state.uberAgent.uploadingCount > 0;
    if (items.length === 0 && !uploading) {
      container.classList.add("hidden");
      updateUberComposerControls();
      return;
    }
    container.classList.remove("hidden");

    for (const att of items) {
      const wrap = el("div", "uber-attachment-item");
      const thumbBtn = el("button", "uber-attachment-thumb-btn");
      thumbBtn.type = "button";
      setCustomTooltip(
        thumbBtn,
        att.original_name ? `Preview ${att.original_name}` : "Preview attached screenshot",
        "Preview attached screenshot"
      );
      const img = el("img", "uber-attachment-thumb");
      img.src = att.url;
      img.alt = att.original_name || "Attached screenshot";
      thumbBtn.appendChild(img);
      thumbBtn.addEventListener("click", () => {
        openUberLightbox(att.url, thumbBtn);
      });

      const removeBtn = el("button", "uber-attachment-remove", "×");
      removeBtn.type = "button";
      setCustomTooltip(removeBtn, "Remove attachment", "Remove attachment");
      removeBtn.addEventListener("click", () => {
        state.uberAgent.pendingAttachments = state.uberAgent.pendingAttachments.filter(
          (entry) => entry.filename !== att.filename
        );
        renderUberAttachmentsPreview();
      });

      wrap.appendChild(thumbBtn);
      wrap.appendChild(removeBtn);
      container.appendChild(wrap);
    }

    if (uploading) {
      container.appendChild(el("span", "uber-uploading-pill", "Uploading…"));
    }

    updateUberComposerControls();
  }

  function isUberThreadPinnedToBottom() {
    const thread = els.uberAgentThread;
    if (!thread) {
      return true;
    }
    const scrollHeight = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    const clientHeight = typeof thread.clientHeight === "number" ? thread.clientHeight : 0;
    const scrollTop = typeof thread.scrollTop === "number" ? thread.scrollTop : 0;
    if (scrollHeight <= clientHeight + 8) {
      return true;
    }
    return scrollHeight - scrollTop - clientHeight <= 48;
  }

  function updateUberScrollBottomButton() {
    const thread = els.uberAgentThread;
    const btn = els.uberAgentScrollBottomBtn;
    if (!thread || !btn) {
      return;
    }
    const scrollHeight = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    const clientHeight = typeof thread.clientHeight === "number" ? thread.clientHeight : 0;
    const isOverflowing = scrollHeight > clientHeight + 48;
    const pinned = isUberThreadPinnedToBottom();
    state.uberAgent.pinnedToBottom = pinned;
    btn.classList.toggle("hidden", !isOverflowing || pinned);
  }

  function scrollUberThreadToBottom({ smooth = false } = {}) {
    const thread = els.uberAgentThread;
    if (!thread) {
      return;
    }
    const targetTop = typeof thread.scrollHeight === "number" ? thread.scrollHeight : 0;
    if (smooth && typeof thread.scrollTo === "function") {
      thread.scrollTo({ top: targetTop, behavior: getScrollBehavior() });
    } else {
      thread.scrollTop = targetTop;
    }
    state.uberAgent.pinnedToBottom = true;
    updateUberScrollBottomButton();
  }

  function buildUberTraceBlock({ traceId, label, steps, isRunning, isExpanded, onToggle }) {
    const block = el("div", "uber-trace-block");
    const hasSteps = Array.isArray(steps) && steps.length > 0;
    const toggle = el(
      "button",
      hasSteps ? "uber-trace-toggle" : "uber-trace-toggle uber-trace-toggle-static"
    );
    toggle.type = "button";
    toggle.setAttribute("data-trace-id", traceId);
    if (hasSteps) {
      toggle.setAttribute("aria-expanded", String(Boolean(isExpanded)));
    } else {
      toggle.setAttribute("aria-expanded", "false");
    }

    if (isRunning) {
      const dot = el("span", "uber-trace-dot");
      dot.setAttribute("aria-hidden", "true");
      toggle.appendChild(dot);
    }

    toggle.appendChild(el("span", "uber-trace-label", label));

    const chevron = el("span", "uber-trace-chevron", "›");
    chevron.setAttribute("aria-hidden", "true");
    toggle.appendChild(chevron);

    const list = el("ul", isExpanded && hasSteps ? "uber-trace-steps" : "uber-trace-steps hidden");
    if (hasSteps) {
      for (const step of steps) {
        const text =
          step && typeof step.label === "string" && step.label.trim()
            ? step.label.trim()
            : step && typeof step.tool === "string"
              ? step.tool
              : "";
        if (text) {
          list.appendChild(el("li", "uber-trace-step-item", text));
        }
      }
    }
    if (hasSteps || isRunning) {
      toggle.addEventListener("click", () => {
        onToggle();
      });
    }

    block.appendChild(toggle);
    if (hasSteps || isRunning) {
      block.appendChild(list);
    }
    return block;
  }

  function createUberCopyIconSvg() {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("width", "13");
    svg.setAttribute("height", "13");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("aria-hidden", "true");

    const rect1 = document.createElementNS(SVG_NS, "rect");
    rect1.setAttribute("x", "5.5");
    rect1.setAttribute("y", "5.5");
    rect1.setAttribute("width", "8");
    rect1.setAttribute("height", "8");
    rect1.setAttribute("rx", "1.5");
    rect1.setAttribute("stroke", "currentColor");
    rect1.setAttribute("stroke-width", "1.35");

    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", "M3.5 10.5H3A1.5 1.5 0 0 1 1.5 9V3A1.5 1.5 0 0 1 3 1.5h6A1.5 1.5 0 0 1 10.5 3v.5");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.35");
    path.setAttribute("stroke-linecap", "round");

    svg.appendChild(rect1);
    svg.appendChild(path);
    return svg;
  }

  function copyUberReplyText(text, btn) {
    const raw = typeof text === "string" ? text : "";
    const markCopied = () => {
      if (!btn) {
        return;
      }
      btn.classList.add("is-copied");
      const labelNode = btn.querySelector(".uber-copy-label");
      if (labelNode) {
        labelNode.textContent = "Copied";
      }
      setTimeout(() => {
        btn.classList.remove("is-copied");
        if (labelNode) {
          labelNode.textContent = "Copy";
        }
      }, 1500);
    };

    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard &&
      typeof navigator.clipboard.writeText === "function"
    ) {
      navigator.clipboard
        .writeText(raw)
        .then(markCopied)
        .catch(() => { });
    } else {
      markCopied();
    }
  }

