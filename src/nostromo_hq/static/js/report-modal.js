  // Shared scroll-contained "full report / full log" modal (TKT-0266).
  // Inline excerpts never scroll; the full content lives here, where the modal
  // body is the single scroller.
  const REPORT_EXCERPT_MAX_LINES = 18;
  const REPORT_EXCERPT_MAX_CHARS = 1600;
  const CREW_LOG_EXCERPT_MAX_LINES = 12;
  const CREW_LOG_EXCERPT_MAX_CHARS = 1200;
  const reportModalUi = { open: false, backdrop: null, trigger: null, onKeydown: null };
  const reportFullTextRegistry = new Map();

  function buildTextExcerpt(text, maxLines, fromEnd, maxChars) {
    const normalized = String(text === undefined || text === null ? "" : text).replace(/\r\n?/g, "\n");
    const lines = normalized.split("\n");
    while (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
    const total = lines.length;
    const limit = maxChars > 0 ? maxChars : 0;
    const overChars = limit > 0 && lines.join("\n").length > limit;
    if (total <= maxLines && !overChars) {
      return { text: lines.join("\n"), truncated: false, total, shown: total };
    }
    let picked = fromEnd ? lines.slice(Math.max(0, total - maxLines)) : lines.slice(0, maxLines);
    if (limit > 0) {
      // Bound by characters too, so a few very long wrapped lines cannot make the excerpt tall.
      const kept = [];
      let used = 0;
      const ordered = fromEnd ? picked.slice().reverse() : picked;
      for (const line of ordered) {
        const room = limit - used;
        if (room <= 0) break;
        if (line.length > room) {
          if (kept.length === 0) kept.push(fromEnd ? line.slice(line.length - room) : line.slice(0, room));
          break;
        }
        kept.push(line);
        used += line.length + 1;
      }
      picked = fromEnd ? kept.reverse() : kept;
    }
    const shown = picked.length;
    if (!fromEnd) {
      const fences = picked.filter((line) => /^\s*```/.test(line)).length;
      if (fences % 2 === 1) picked = picked.concat(["```"]);
    }
    return { text: picked.join("\n"), truncated: true, total, shown };
  }

  function excerptNote(excerpt) {
    return `Showing ${excerpt.shown} of ${excerpt.total} lines`;
  }

  function registerReportFullText(key, text) {
    if (key) reportFullTextRegistry.set(String(key), String(text || ""));
  }

  function getReportFullText(key) {
    return reportFullTextRegistry.get(String(key)) || "";
  }

  function _reportModalFocusables(root) {
    return Array.from(root.querySelectorAll("button, [href], [tabindex]:not([tabindex='-1'])")).filter(
      (node) => !node.disabled && !node.hidden
    );
  }

  function closeReportModal(fromPopState) {
    if (!reportModalUi.open) return;
    const { backdrop, trigger, onKeydown } = reportModalUi;
    reportModalUi.open = false;
    reportModalUi.backdrop = null;
    reportModalUi.trigger = null;
    reportModalUi.onKeydown = null;
    if (onKeydown) document.removeEventListener("keydown", onKeydown, true);
    if (backdrop && backdrop.parentNode) backdrop.parentNode.removeChild(backdrop);
    if (typeof syncModalBodyScrollLock === "function") syncModalBodyScrollLock();
    if (!fromPopState && window.history && window.history.state && window.history.state.reportModal) {
      window.history.back();
    }
    if (trigger && typeof trigger.focus === "function" && trigger.isConnected !== false) trigger.focus();
  }

  function openReportModal(opts) {
    if (reportModalUi.open) closeReportModal(false);
    const { title, text, markdown, trigger, emptyText } = opts;
    const backdrop = el("div", "report-modal-backdrop");
    backdrop.id = "report-modal-backdrop";
    const dialog = el("div", "report-modal");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "report-modal-title");
    dialog.tabIndex = -1;

    const header = el("div", "report-modal-header");
    const heading = el("h3", "report-modal-title", title);
    heading.id = "report-modal-title";
    const controls = el("div", "report-modal-controls");
    const copyBtn = el("button", "btn-ghost report-modal-btn", "Copy");
    copyBtn.type = "button";
    copyBtn.setAttribute("data-report-modal-copy", "1");
    copyBtn.addEventListener("click", () => {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(String(text || "")).then(
          () => {
            copyBtn.textContent = "Copied";
          },
          () => {
            copyBtn.textContent = "Copy failed";
          }
        );
      }
    });
    const closeBtn = el("button", "btn-ghost report-modal-btn report-modal-close-btn", "×");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "Close");
    closeBtn.setAttribute("data-report-modal-close", "1");
    closeBtn.addEventListener("click", () => closeReportModal(false));
    controls.appendChild(copyBtn);
    controls.appendChild(closeBtn);
    header.appendChild(heading);
    header.appendChild(controls);

    const body = el("div", "report-modal-body");
    body.setAttribute("data-report-modal-body", "1");
    if (markdown) {
      const prose = el("div", "md-preview report-modal-prose");
      prose.appendChild(renderMarkdownToFragment(text, emptyText));
      body.appendChild(prose);
    } else {
      body.appendChild(el("pre", "report-modal-pre mono", text || emptyText || "(Empty)"));
    }
    dialog.appendChild(header);
    dialog.appendChild(body);
    backdrop.appendChild(dialog);
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) closeReportModal(false);
    });

    const onKeydown = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeReportModal(false);
        return;
      }
      if (event.key !== "Tab") return;
      const focusables = _reportModalFocusables(dialog);
      if (focusables.length === 0) {
        event.preventDefault();
        dialog.focus();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeydown, true);

    document.body.appendChild(backdrop);
    reportModalUi.open = true;
    reportModalUi.backdrop = backdrop;
    reportModalUi.trigger = trigger || null;
    reportModalUi.onKeydown = onKeydown;
    if (typeof syncModalBodyScrollLock === "function") syncModalBodyScrollLock();
    if (window.history && typeof window.history.pushState === "function") {
      try {
        window.history.pushState({ ...(window.history.state || {}), reportModal: true }, "");
      } catch (_err) {
        /* history unavailable; Esc/backdrop/Close still work */
      }
    }
    closeBtn.focus();
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("popstate", () => {
      if (reportModalUi.open) closeReportModal(true);
    });
  }
