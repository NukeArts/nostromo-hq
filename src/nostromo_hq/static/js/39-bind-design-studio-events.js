  function bindDesignStudioEvents() {
    if (els.projectModalSecTicketsToggle) {
      els.projectModalSecTicketsToggle.addEventListener("click", () => {
        secAuditUi.fileTickets = !secAuditUi.fileTickets;
        els.projectModalSecTicketsToggle.classList.toggle("is-active", secAuditUi.fileTickets);
        els.projectModalSecTicketsToggle.setAttribute(
          "aria-pressed",
          secAuditUi.fileTickets ? "true" : "false"
        );
        els.projectModalSecTicketsToggle.textContent = secAuditUi.fileTickets
          ? "Report + Tickets"
          : "Report only";
      });
    }
    if (els.projectModalSecRunBtn) {
      els.projectModalSecRunBtn.addEventListener("click", () => {
        void triggerProjectSecurityAudit();
      });
    }
    if (els.projectModalSecViewBtn) {
      els.projectModalSecViewBtn.addEventListener("click", () => {
        void openProjectSecurityAuditReport(state.projectModalProject, els.projectModalSecViewBtn);
      });
    }
    if (els.secAuditClose) {
      els.secAuditClose.addEventListener("click", () => {
        closeSecurityAuditModal({ restoreFocus: true });
      });
    }
    if (els.secAuditBackdrop) {
      els.secAuditBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.secAuditBackdrop) {
          if (Date.now() - lastModalWindowInteractAt < 250) {
            return;
          }
          closeSecurityAuditModal({ restoreFocus: true });
        }
      });
    }
    if (els.secAuditFontBtn) {
      els.secAuditFontBtn.addEventListener("click", () => {
        secAuditUi.fontStep = (secAuditUi.fontStep + 1) % 3;
        applySecAuditFontSize();
      });
    }
    if (els.secAuditViewSwitch && typeof els.secAuditViewSwitch.querySelectorAll === "function") {
      const vBtns = els.secAuditViewSwitch.querySelectorAll("[data-sec-view]");
      for (const btn of vBtns) {
        btn.addEventListener("click", () => {
          const mode = btn.getAttribute("data-sec-view");
          if (mode === "findings" || mode === "full") {
            secAuditUi.viewMode = mode;
            renderSecurityAuditModalBody();
          }
        });
      }
    }
    if (els.secAuditScopeSwitch && typeof els.secAuditScopeSwitch.querySelectorAll === "function") {
      const sBtns = els.secAuditScopeSwitch.querySelectorAll("[data-sec-scope]");
      for (const btn of sBtns) {
        btn.addEventListener("click", () => {
          const nextScope = btn.getAttribute("data-sec-scope");
          if (nextScope === "high_plus" || nextScope === "medium_plus" || nextScope === "all") {
            secAuditUi.bulkScope = nextScope;
            renderSecurityAuditModalBody();
          }
        });
      }
    }
    if (els.secAuditTicketsHighBtn) {
      els.secAuditTicketsHighBtn.addEventListener("click", () => {
        void dispatchSecurityAuditFix({ scope: secAuditUi.bulkScope, startCrew: false });
      });
    }
    if (els.secAuditFixHighBtn) {
      els.secAuditFixHighBtn.addEventListener("click", () => {
        void dispatchSecurityAuditFix({ scope: secAuditUi.bulkScope, startCrew: true });
      });
    }
    if (typeof bindSecurityAuditLoopEvents === "function") {
      bindSecurityAuditLoopEvents();
    }
    if (typeof bindRefactorAuditEvents === "function") {
      bindRefactorAuditEvents();
    }
    if (typeof bindRefactorAuditLoopEvents === "function") {
      bindRefactorAuditLoopEvents();
    }
    if (typeof bindDependenciesEvents === "function") {
      bindDependenciesEvents();
    }

    if (els.projectModalOpenDesignStudio) {
      els.projectModalOpenDesignStudio.addEventListener("click", () => {
        if (state.projectModalProject) {
          openDesignStudioModal(state.projectModalProject, els.projectModalOpenDesignStudio);
        }
      });
    }

    if (els.dsModalClose) {
      els.dsModalClose.addEventListener("click", () => {
        closeDesignStudioModal({ restoreFocus: true });
      });
    }

    if (els.dsFooterCancelBtn) {
      els.dsFooterCancelBtn.addEventListener("click", () => {
        closeDesignStudioModal({ restoreFocus: true });
      });
    }

    if (els.dsBackdrop) {
      els.dsBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.dsBackdrop) {
          closeDesignStudioModal({ restoreFocus: true });
        }
      });
    }

    if (els.dsAlertDismiss) {
      els.dsAlertDismiss.addEventListener("click", () => {
        setDesignStudioAlert("");
      });
    }

    for (const btn of els.dsModeButtons) {
      btn.addEventListener("click", () => {
        const nextMode = btn.getAttribute("data-ds-mode");
        if (!nextMode || state.designStudio.modeChoice === nextMode) {
          return;
        }
        state.designStudio.modeChoice = nextMode;
        state.designStudio.dirty = true;
        setDesignStudioAlert("");
        if (nextMode === "custom") {
          ensureDesignProposalSeeded(false);
        }
        renderDesignStudioModal();
      });
    }

    if (els.dsStepBar && typeof els.dsStepBar.querySelectorAll === "function") {
      const stepBtns = els.dsStepBar.querySelectorAll(".ds-step-btn");
      for (const btn of stepBtns) {
        btn.addEventListener("click", () => {
          const stepNum = Number(btn.getAttribute("data-ds-step"));
          if (stepNum >= 1 && stepNum <= 4) {
            state.designStudio.step = stepNum;
            setDesignStudioAlert("");
            renderDesignStudioModal();
          }
        });
      }
    }

    if (els.dsVibeInput) {
      els.dsVibeInput.addEventListener("input", () => {
        state.designStudio.vibeNote = els.dsVibeInput.value || "";
        state.designStudio.dirty = true;
        if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        }
        renderDesignStudioHeader();
      });
    }

    if (els.dsCustomThemeLight) {
      els.dsCustomThemeLight.addEventListener("click", () => {
        state.designStudio.customDefaultTheme = "light";
        state.designStudio.dirty = true;
        if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        } else {
          if (state.designStudio.brandMarkdown) {
            state.designStudio.brandMarkdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.brandMarkdown,
              "light"
            );
          }
          if (state.designStudio.proposal) {
            state.designStudio.proposal.default_theme = "light";
            state.designStudio.proposal.brand_markdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.proposal.brand_markdown,
              "light"
            );
          }
        }
        renderDesignStudioModal();
      });
    }

    if (els.dsCustomThemeDark) {
      els.dsCustomThemeDark.addEventListener("click", () => {
        state.designStudio.customDefaultTheme = "dark";
        state.designStudio.dirty = true;
        if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
          ensureDesignProposalSeeded(true);
        } else {
          if (state.designStudio.brandMarkdown) {
            state.designStudio.brandMarkdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.brandMarkdown,
              "dark"
            );
          }
          if (state.designStudio.proposal) {
            state.designStudio.proposal.default_theme = "dark";
            state.designStudio.proposal.brand_markdown = syncDesignStudioBrandFrontmatterTheme(
              state.designStudio.proposal.brand_markdown,
              "dark"
            );
          }
        }
        renderDesignStudioModal();
      });
    }

    if (els.dsUrlForm && els.dsUrlInput) {
      els.dsUrlForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        const raw = (els.dsUrlInput.value || "").trim();
        if (!raw) {
          return;
        }
        const normalizedUrl = normalizeDesignExampleUrl(raw);
        if (!normalizedUrl) {
          setDesignStudioAlert("Enter a valid HTTP(S) inspiration URL (e.g. linear.app).", "danger");
          return;
        }
        if (state.designStudio.exampleUrls.length >= 12) {
          setDesignStudioAlert("Up to 12 example URLs are allowed.", "warn");
          return;
        }
        if (!state.designStudio.exampleUrls.includes(normalizedUrl)) {
          state.designStudio.exampleUrls.push(normalizedUrl);
          state.designStudio.dirty = true;
          if (state.designStudio.messages.length === 0 && !state.designStudio.brandEditedManually) {
            ensureDesignProposalSeeded(true);
          }
        }
        els.dsUrlInput.value = "";
        setDesignStudioAlert("");
        renderDesignStudioInspiration();
        renderDesignStudioHeader();
      });
    }

    if (els.dsRefDropzone && els.dsRefFileInput) {
      els.dsRefDropzone.addEventListener("click", () => {
        els.dsRefFileInput.click();
      });
      els.dsRefDropzone.addEventListener("keydown", (event) => {
        if (event && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          els.dsRefFileInput.click();
        }
      });
      els.dsRefDropzone.addEventListener("dragover", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        els.dsRefDropzone.classList.add("is-dragover");
      });
      els.dsRefDropzone.addEventListener("dragleave", () => {
        els.dsRefDropzone.classList.remove("is-dragover");
      });
      els.dsRefDropzone.addEventListener("drop", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        els.dsRefDropzone.classList.remove("is-dragover");
        const files = event && event.dataTransfer ? event.dataTransfer.files : null;
        if (files && files.length > 0) {
          void uploadDesignStudioRefFiles(files);
        }
      });
      els.dsRefFileInput.addEventListener("change", () => {
        if (els.dsRefFileInput.files && els.dsRefFileInput.files.length > 0) {
          void uploadDesignStudioRefFiles(els.dsRefFileInput.files);
          els.dsRefFileInput.value = "";
        }
      });
    }

    if (els.dsStageStep3 && typeof els.dsStageStep3.querySelectorAll === "function") {
      const starterChips = els.dsStageStep3.querySelectorAll(".ds-starter-chip");
      for (const chip of starterChips) {
        chip.addEventListener("click", () => {
          const prompt = chip.getAttribute("data-ds-prompt") || chip.textContent || "";
          void sendDesignStudioChat(prompt);
        });
      }
    }

    if (els.dsChatForm && els.dsChatInput) {
      els.dsChatForm.addEventListener("submit", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        void sendDesignStudioChat(els.dsChatInput.value || "");
      });
    }

    if (els.dsStep3TabChat) {
      els.dsStep3TabChat.addEventListener("click", () => {
        state.designStudio.step3MobilePane = "chat";
        renderDesignStudioChatAndBrief();
      });
    }

    if (els.dsStep3TabBrief) {
      els.dsStep3TabBrief.addEventListener("click", () => {
        state.designStudio.step3MobilePane = "brief";
        renderDesignStudioChatAndBrief();
      });
    }

    if (els.dsBrandModePreview) {
      els.dsBrandModePreview.addEventListener("click", () => {
        if (els.dsBrandEditTextarea && state.designStudio.brandViewMode === "edit") {
          state.designStudio.brandMarkdown = els.dsBrandEditTextarea.value;
        }
        state.designStudio.brandViewMode = "preview";
        renderDesignStudioStep4();
      });
    }

    if (els.dsBrandModeEdit) {
      els.dsBrandModeEdit.addEventListener("click", () => {
        state.designStudio.brandViewMode = "edit";
        renderDesignStudioStep4();
      });
    }

    if (els.dsBrandEditTextarea) {
      els.dsBrandEditTextarea.addEventListener("input", () => {
        state.designStudio.brandMarkdown = els.dsBrandEditTextarea.value;
        state.designStudio.brandEditedManually = true;
        state.designStudio.dirty = true;
        renderDesignStudioHeader();
      });
    }

    if (els.dsPragmaticRestyleSwitch) {
      els.dsPragmaticRestyleSwitch.addEventListener("change", () => {
        state.designStudio.createRestyleTicket = Boolean(els.dsPragmaticRestyleSwitch.checked);
      });
    }

    if (els.dsCustomRestyleSwitch) {
      els.dsCustomRestyleSwitch.addEventListener("change", () => {
        state.designStudio.createRestyleTicket = Boolean(els.dsCustomRestyleSwitch.checked);
      });
    }

    if (els.dsFooterBackBtn) {
      els.dsFooterBackBtn.addEventListener("click", () => {
        if (state.designStudio.modeChoice === "custom" && state.designStudio.step > 1) {
          state.designStudio.step -= 1;
          setDesignStudioAlert("");
          renderDesignStudioModal();
        }
      });
    }

    if (els.dsFooterPrimaryBtn) {
      els.dsFooterPrimaryBtn.addEventListener("click", () => {
        const ds = state.designStudio;
        if (ds.modeChoice === "custom" && ds.step < 4) {
          ds.step += 1;
          setDesignStudioAlert("");
          renderDesignStudioModal();
        } else {
          void saveDesignStudioBrand();
        }
      });
    }
  }

  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });
  bindEvents();
  applyAutoRefreshSchedule();
  void refreshDashboard();
