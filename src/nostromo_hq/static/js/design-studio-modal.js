  async function fetchProjectDesignConfig(projectName) {
    const ds = state.designStudio;
    ds.requestSeq += 1;
    const reqSeq = ds.requestSeq;
    ds.loading = true;
    renderDesignStudioModal();

    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(projectName)}/design`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
        try {
          const errBody = await response.json();
          if (errBody && typeof errBody.detail === "string") {
            detail = errBody.detail;
          }
        } catch (_err) {
          // Ignore non-JSON error
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== projectName) {
        return;
      }
      ds.loading = false;
      ds.refs = Array.isArray(data.refs) ? data.refs : [];
      if (data.mode === "custom") {
        ds.modeChoice = "custom";
        ds.customDefaultTheme = data.default_theme === "light" ? "light" : "dark";
        ds.brandMarkdown = typeof data.brand_markdown === "string" ? data.brand_markdown : "";
        ds.brandEditedManually = Boolean(ds.brandMarkdown.trim());
        ds.proposal = buildSeedProposalFromStep1();
        if (ds.brandMarkdown.trim()) {
          ds.proposal.brand_markdown = ds.brandMarkdown;
          const foundHexes = ds.brandMarkdown.match(/#[0-9a-fA-F]{6}\b/g);
          if (foundHexes && foundHexes.length >= 2) {
            ds.proposal.palette_hexes = [...new Set(foundHexes.map((h) => h.toUpperCase()))].slice(0, 6);
          }
        }
      } else {
        ds.modeChoice = data.default_theme === "light" ? "pragmatic-light" : "pragmatic-dark";
        ds.customDefaultTheme = data.default_theme === "light" ? "light" : "dark";
        ds.brandMarkdown = "";
        ds.brandEditedManually = false;
        ds.proposal = buildSeedProposalFromStep1();
      }
      ds.dirty = false;
      renderDesignStudioModal();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open) {
        return;
      }
      ds.loading = false;
      const msg = err instanceof Error ? err.message : "Failed to load project design configuration.";
      setDesignStudioAlert(msg, "danger");
      renderDesignStudioModal();
    }
  }

  function openDesignStudioModal(projectName, triggerEl = null) {
    const trimmed = String(projectName || "").trim();
    if (!trimmed || !els.dsBackdrop || !els.dsModal) {
      return;
    }
    hideDarkTooltip();
    const ds = state.designStudio;
    ds.open = true;
    ds.project = trimmed;
    ds.loading = true;
    ds.saving = false;
    ds.chatting = false;
    ds.uploading = false;
    ds.triggerEl = triggerEl || document.activeElement || null;
    ds.dirty = false;
    ds.step = 1;
    ds.mood = "dark-studio";
    ds.vibeNote = "";
    ds.customDefaultTheme = "dark";
    ds.exampleUrls = [];
    ds.refs = [];
    ds.messages = [];
    ds.proposal = null;
    ds.brandMarkdown = "";
    ds.brandEditedManually = false;
    ds.brandViewMode = "preview";
    ds.step3MobilePane = "chat";
    ds.createRestyleTicket = false;
    ds.alertText = "";
    ds.alertVariant = "danger";

    const known = findWorkspaceProjectRecord(trimmed);
    if (known && known.design_mode === "custom") {
      ds.modeChoice = "custom";
      ds.customDefaultTheme = known.design_default_theme === "light" ? "light" : "dark";
    } else if (known && known.design_default_theme === "light") {
      ds.modeChoice = "pragmatic-light";
    } else {
      ds.modeChoice = "pragmatic-dark";
    }

    if (
      !ds.historyPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqDesignStudioModal: true }, "");
        ds.historyPushed = true;
      } catch (_histErr) {
        ds.historyPushed = false;
      }
    }

    els.dsBackdrop.classList.remove("hidden");
    els.dsBackdrop.setAttribute("aria-hidden", "false");
    if (document.body && document.body.classList) {
      document.body.classList.add("has-open-modal");
    }

    renderDesignStudioModal();
    if (els.dsModalClose && typeof els.dsModalClose.focus === "function") {
      els.dsModalClose.focus();
    } else if (typeof els.dsModal.focus === "function") {
      els.dsModal.focus();
    }

    void fetchProjectDesignConfig(trimmed);
  }

  function closeDesignStudioModal({ restoreFocus = true, fromPopstate = false } = {}) {
    const ds = state.designStudio;
    if (!ds.open) {
      return;
    }
    const prevTrigger = ds.triggerEl;
    ds.open = false;
    ds.loading = false;
    ds.saving = false;
    ds.chatting = false;
    ds.requestSeq += 1;
    ds.triggerEl = null;

    if (ds.historyPushed) {
      ds.historyPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqDesignStudioModal
      ) {
        if (typeof window.history.back === "function") {
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_backErr) {
            state.ignoringOverlayPopstate = false;
          }
        }
      }
    }

    hideDarkTooltip();
    if (els.dsBackdrop) {
      els.dsBackdrop.classList.add("hidden");
      els.dsBackdrop.setAttribute("aria-hidden", "true");
    }
    if (document.body && document.body.classList && !state.projectModalOpen) {
      document.body.classList.remove("has-open-modal");
    }

    if (
      restoreFocus &&
      prevTrigger &&
      prevTrigger.isConnected !== false &&
      typeof prevTrigger.focus === "function"
    ) {
      prevTrigger.focus();
    }
  }

  async function uploadDesignStudioRefFiles(fileList) {
    const ds = state.designStudio;
    if (!ds.project || !fileList || fileList.length === 0) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");
    ds.uploading = true;
    for (const file of Array.from(fileList)) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      if (!file) {
        continue;
      }
      if (file.size > DS_MAX_UPLOAD_BYTES) {
        setDesignStudioAlert(
          `${file.name || "Image"} exceeds the 5 MiB limit.`,
          "danger"
        );
        continue;
      }
      if (
        file.type &&
        !DS_ALLOWED_UPLOAD_MIMES.has(file.type.toLowerCase()) &&
        !DS_ALLOWED_UPLOAD_EXTS.test(file.name || "")
      ) {
        setDesignStudioAlert(
          `${file.name || "File"} must be PNG, JPEG, or WebP.`,
          "danger"
        );
        continue;
      }

      try {
        const formData = new FormData();
        formData.append("file", file, file.name || "ref.png");
        const response = await fetch(
          `/api/projects/${encodeURIComponent(targetProject)}/design/refs`,
          {
            method: "POST",
            body: formData,
          }
        );
        if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
          return;
        }
        if (!response.ok) {
          let detail = `Upload failed (HTTP ${response.status})`;
          try {
            const errJson = await response.json();
            if (errJson && typeof errJson.detail === "string") {
              detail = errJson.detail;
            }
          } catch (_err) {
            // Ignore
          }
          throw new Error(detail);
        }
        const savedRef = await response.json();
        if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
          return;
        }
        ds.refs.push(savedRef);
        ds.dirty = true;
        if (ds.messages.length === 0 && !ds.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        }
      } catch (err) {
        if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
          return;
        }
        setDesignStudioAlert(
          err instanceof Error ? err.message : "Failed to upload reference screenshot.",
          "danger"
        );
      }
    }
    if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
      return;
    }
    ds.uploading = false;
    renderDesignStudioInspiration();
    renderDesignStudioHeader();
  }

  async function deleteDesignStudioRef(filename) {
    const ds = state.designStudio;
    if (!ds.project || !filename) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");
    try {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/refs/${encodeURIComponent(filename)}`,
        {
          method: "DELETE",
          headers: { Accept: "application/json" },
        }
      );
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      if (!response.ok) {
        let detail = `Delete failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") {
            detail = errJson.detail;
          }
        } catch (_err) {
          // Ignore
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.refs = Array.isArray(data.refs)
        ? data.refs
        : ds.refs.filter((r) => r && r.filename !== filename);
      ds.dirty = true;
      renderDesignStudioInspiration();
      renderDesignStudioHeader();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      setDesignStudioAlert(
        err instanceof Error ? err.message : "Failed to remove reference screenshot.",
        "danger"
      );
    }
  }

  async function sendDesignStudioChat(promptText) {
    const ds = state.designStudio;
    const trimmed = String(promptText || "").trim();
    if (!ds.project || !trimmed || ds.chatting) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");
    ds.messages.push({ role: "user", content: trimmed });
    ds.chatting = true;
    ds.dirty = true;
    if (els.dsChatInput) {
      els.dsChatInput.value = "";
    }
    renderDesignStudioChatAndBrief();
    renderDesignStudioHeader();

    try {
      const preset = getDesignPresetById(ds.mood);
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/chat`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            mood: preset.title,
            vibe_note: ds.vibeNote,
            example_urls: ds.exampleUrls,
            ref_filenames: ds.refs.map((r) => r.filename).filter(Boolean),
            messages: ds.messages,
            draft_brand: ds.brandMarkdown || (ds.proposal ? ds.proposal.brand_markdown : ""),
            default_theme: ds.customDefaultTheme,
          }),
        }
      );
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      if (!response.ok) {
        let detail = `Designer consultation failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") {
            detail = errJson.detail;
          }
        } catch (_err) {
          // Ignore
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.chatting = false;
      if (typeof data.reply === "string" && data.reply.trim()) {
        ds.messages.push({ role: "assistant", content: data.reply.trim() });
      }
      if (data.proposal && typeof data.proposal === "object") {
        ds.proposal = data.proposal;
        if (data.proposal.default_theme === "light" || data.proposal.default_theme === "dark") {
          ds.customDefaultTheme = data.proposal.default_theme;
        }
        if (typeof data.proposal.brand_markdown === "string" && data.proposal.brand_markdown.trim()) {
          ds.brandMarkdown = data.proposal.brand_markdown;
          ds.brandEditedManually = false;
        }
      }
      if (data.used_fallback) {
        setDesignStudioAlert(
          "Designer returned plain text; structured brief fields were preserved automatically.",
          "warn"
        );
      }
      renderDesignStudioChatAndBrief();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.chatting = false;
      setDesignStudioAlert(
        err instanceof Error ? err.message : "UI Designer consultation failed. Try again.",
        "danger"
      );
      renderDesignStudioChatAndBrief();
    }
  }

  async function saveDesignStudioBrand() {
    const ds = state.designStudio;
    if (!ds.project || ds.saving) {
      return;
    }
    const reqSeq = ds.requestSeq;
    const targetProject = ds.project;
    setDesignStudioAlert("");

    const isCustom = ds.modeChoice === "custom";
    const mode = isCustom ? "custom" : "pragmatic";
    const defaultTheme = isCustom
      ? ds.customDefaultTheme
      : ds.modeChoice === "pragmatic-light"
        ? "light"
        : "dark";

    let brandMarkdown = "";
    if (isCustom) {
      ensureDesignProposalSeeded(false);
      brandMarkdown =
        (els.dsBrandEditTextarea && ds.brandViewMode === "edit"
          ? els.dsBrandEditTextarea.value
          : ds.brandMarkdown) ||
        (ds.proposal ? ds.proposal.brand_markdown : "");
      if (!brandMarkdown.trim()) {
        setDesignStudioAlert("Brand brief Markdown cannot be empty.", "danger");
        return;
      }
      ds.brandMarkdown = brandMarkdown;
    }

    ds.saving = true;
    renderDesignStudioModal();

    try {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(targetProject)}/design/brand`,
        {
          method: "PUT",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            mode,
            default_theme: defaultTheme,
            brand_markdown: brandMarkdown,
            create_restyle_ticket: Boolean(ds.createRestyleTicket),
          }),
        }
      );
      if (!response.ok) {
        let detail = `Save failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && typeof errJson.detail === "string") {
            detail = errJson.detail;
          }
        } catch (_err) {
          // Ignore
        }
        throw new Error(detail);
      }
      const data = await response.json();
      if (data && data.design) {
        applySavedDesignToDashboardState(data.design);
      }
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.saving = false;
      ds.dirty = false;
      if (isCustom && data && data.design && typeof data.design.brand_markdown === "string") {
        ds.brandMarkdown = data.design.brand_markdown;
      }
      if (data && data.ticket_error) {
        setDesignStudioAlert(
          `Saved design config, but restyle ticket could not be queued: ${data.ticket_error}`,
          "warn"
        );
      } else if (data && data.created_ticket && data.created_ticket.ticket_key) {
        setDesignStudioAlert(
          `Saved design config and queued ${data.created_ticket.ticket_key}.`,
          "ok"
        );
      } else {
        setDesignStudioAlert(
          isCustom
            ? `Saved ${targetProject}/.design/BRAND.md.`
            : defaultTheme === "light"
              ? `Saved Pragmatic · Light default for ${targetProject}.`
              : `Restored Pragmatic · Dark default for ${targetProject}.`,
          "ok"
        );
      }
      renderDesignStudioModal();
    } catch (err) {
      if (reqSeq !== ds.requestSeq || !ds.open || ds.project !== targetProject) {
        return;
      }
      ds.saving = false;
      setDesignStudioAlert(
        err instanceof Error ? err.message : "Failed to save design configuration.",
        "danger"
      );
      renderDesignStudioModal();
    }
  }

  const secAuditUi = {
    pollTimer: null,
    fileTickets: false,
    running: false,
    modalOpen: false,
    project: "",
    reportData: null,
    viewMode: "findings",
    severityFilter: "all",
    bulkScope: "high_plus",
    fontStep: 0,
    busyAction: false,
    justStartedSlots: Object.create(null),
    lastTriggerEl: null,
  };

  function stopProjectSecurityAuditPoll() {
    if (secAuditUi.pollTimer !== null) {
      window.clearInterval(secAuditUi.pollTimer);
      secAuditUi.pollTimer = null;
    }
  }

  function formatSeveritySummaryChip(counts) {
    if (!counts || typeof counts !== "object") {
      return "Report ready";
    }
    const parts = [];
    if (counts.critical > 0) parts.push(`${counts.critical} Crit`);
    if (counts.high > 0) parts.push(`${counts.high} High`);
    if (counts.medium > 0) parts.push(`${counts.medium} Med`);
    if (counts.low > 0) parts.push(`${counts.low} Low`);
    return parts.length > 0 ? parts.join(" · ") : "0 findings";
  }

  function applySecurityAuditStatus(data) {
    if (!data) {
      return;
    }
    secAuditUi.running = Boolean(data.running);
    if (els.projectModalSecChip) {
      els.projectModalSecChip.className = "ds-mode-chip";
      if (data.running) {
        els.projectModalSecChip.classList.add("is-custom");
        els.projectModalSecChip.textContent = "Auditing…";
      } else if (data.last_exit_code && data.last_exit_code !== 0) {
        els.projectModalSecChip.textContent = "Last run failed";
      } else if (data.report_exists) {
        els.projectModalSecChip.classList.add("is-pragmatic");
        els.projectModalSecChip.textContent = formatSeveritySummaryChip(data.severity_counts);
      } else {
        els.projectModalSecChip.textContent = "Not run";
      }
    }
    if (els.projectModalSecRunBtn) {
      els.projectModalSecRunBtn.disabled = Boolean(data.running);
      els.projectModalSecRunBtn.textContent = data.running ? "Auditing…" : "Run Security Audit";
    }
    if (els.projectModalSecViewBtn) {
      els.projectModalSecViewBtn.classList.toggle("hidden", !data.report_exists);
      const total = data.severity_counts && typeof data.severity_counts.total === "number"
        ? data.severity_counts.total
        : 0;
      els.projectModalSecViewBtn.textContent =
        total > 0 ? `Open Report (${total})` : "Open Report";
    }
    if (data.running) {
      if (secAuditUi.pollTimer === null) {
        secAuditUi.pollTimer = window.setInterval(() => {
          if (state.projectModalOpen && state.projectModalProject) {
            void refreshProjectSecurityAudit(state.projectModalProject, { resetReport: false });
          } else {
            stopProjectSecurityAuditPoll();
          }
        }, 4000);
      }
    } else {
      stopProjectSecurityAuditPoll();
    }
  }

  async function refreshProjectSecurityAudit(projectName, { resetReport = false } = {}) {
    if (resetReport) {
      secAuditUi.reportData = null;
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/security-audit`, {
        cache: "no-store",
      });
      if (!resp.ok) {
        return;
      }
      const data = await resp.json();
      if (state.projectModalOpen && state.projectModalProject === projectName) {
        applySecurityAuditStatus(data);
      }
    } catch (_err) {
      // ignore transient poll failure
    }
  }

  async function triggerProjectSecurityAudit() {
    const projectName = state.projectModalProject;
    if (!projectName || secAuditUi.running) {
      return;
    }
    if (els.projectModalSecRunBtn) {
      els.projectModalSecRunBtn.disabled = true;
      els.projectModalSecRunBtn.textContent = "Starting…";
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/security-audit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_tickets: secAuditUi.fileTickets }),
      });
      const data = await resp.json().catch(() => null);
      if (resp.ok && data) {
        applySecurityAuditStatus(data);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      } else {
        if (els.projectModalSecChip) {
          els.projectModalSecChip.textContent = (data && data.detail) || "Unable to start audit";
        }
        if (els.projectModalSecRunBtn) {
          els.projectModalSecRunBtn.disabled = false;
          els.projectModalSecRunBtn.textContent = "Run Security Audit";
        }
      }
    } catch (_err) {
      if (els.projectModalSecRunBtn) {
        els.projectModalSecRunBtn.disabled = false;
        els.projectModalSecRunBtn.textContent = "Run Security Audit";
      }
    }
  }

  function renderSecAuditMarkdown(container, mdText, fallbackText) {
    if (!container) return;
    container.className = "md-prose";
    container.textContent = "";
    container.appendChild(renderMarkdownToFragment(mdText || "", fallbackText || "Empty content."));
  }

  function setSecAuditFeedback(message, variant = "ok", ticketKeys = []) {
    if (!els.secAuditFeedback) return;
    if (!message) {
      els.secAuditFeedback.className = "alert-banner hidden";
      clearNode(els.secAuditFeedback);
      return;
    }
    const cls =
      variant === "danger"
        ? "alert-banner alert-danger"
        : variant === "warn"
          ? "alert-banner alert-warn"
          : "alert-banner alert-ok";
    els.secAuditFeedback.className = cls;
    clearNode(els.secAuditFeedback);
    els.secAuditFeedback.appendChild(el("span", "", message));
    if (Array.isArray(ticketKeys) && ticketKeys.length > 0) {
      const linksWrap = el("span", "sec-audit-feedback-links");
      for (const key of ticketKeys) {
        const btn = el("button", "workload-resource-ticket", `${key} ↗`);
        btn.type = "button";
        btn.addEventListener("click", () => {
          closeSecurityAuditModal({ restoreFocus: false });
          if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
            closeProjectOverviewModal({ restoreFocus: false });
          }
          setActiveTab("boss");
          if (typeof navigateToTicketKey === "function") {
            void navigateToTicketKey(key);
          }
        });
        linksWrap.appendChild(btn);
      }
      els.secAuditFeedback.appendChild(linksWrap);
    }
  }

  function applySecAuditFontSize() {
    if (!els.secAuditBody) return;
    els.secAuditBody.classList.toggle("is-font-lg", secAuditUi.fontStep === 1);
    els.secAuditBody.classList.toggle("is-font-xl", secAuditUi.fontStep === 2);
    if (els.secAuditFontBtn) {
      const labels = ["A+", "A++", "A"];
      els.secAuditFontBtn.textContent = labels[secAuditUi.fontStep] || "A+";
    }
  }

  function syncSecAuditViewButtons() {
    if (els.secAuditViewSwitch && typeof els.secAuditViewSwitch.querySelectorAll === "function") {
      const btns = els.secAuditViewSwitch.querySelectorAll("[data-sec-view]");
      for (const btn of btns) {
        const isActive = btn.getAttribute("data-sec-view") === secAuditUi.viewMode;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      }
    }
  }

