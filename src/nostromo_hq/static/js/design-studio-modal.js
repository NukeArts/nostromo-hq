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
      if (typeof hydrateDesignStudioBreakoutFromConfig === "function") {
        hydrateDesignStudioBreakoutFromConfig(ds, data);
      }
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
    if (typeof resetDesignStudioBreakoutState === "function") {
      resetDesignStudioBreakoutState(ds);
    } else {
      ds.mood = "obsidian-instrument";
    }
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
    if (typeof resetDesignStudioConceptState === "function") {
      resetDesignStudioConceptState(ds);
    }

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
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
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
    if (typeof stopDesignStudioConceptTimer === "function") {
      stopDesignStudioConceptTimer(ds);
    }
    ds.conceptGenerating = false;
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
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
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
      if (ds.conceptLatestRef && ds.conceptLatestRef.filename === filename) {
        ds.conceptLatestRef = null;
        ds.conceptSummary = "";
      }
      ds.dirty = true;
      renderDesignStudioInspiration();
      if (typeof renderDesignStudioConceptPanel === "function") {
        renderDesignStudioConceptPanel();
      }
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
      const preset = getDesignPresetById(ds.archetype || ds.mood);
      const breakoutFields =
        typeof buildDesignBreakoutPayloadFields === "function"
          ? buildDesignBreakoutPayloadFields(ds)
          : {};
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
            ...breakoutFields,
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
      const breakoutFields =
        isCustom && typeof buildDesignBreakoutPayloadFields === "function"
          ? buildDesignBreakoutPayloadFields(ds)
          : {};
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
            ...breakoutFields,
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

