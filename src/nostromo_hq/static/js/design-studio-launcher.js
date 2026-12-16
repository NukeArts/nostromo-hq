  function syncUiDesignerStudioLauncher(subviewBar) {
    if (!subviewBar) {
      return;
    }
    const projects =
      state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)
        ? state.latestWorkspaces.projects
        : [];
    let launcher = findDesignDirectChildByClass(subviewBar, "ds-subview-launcher");
    let selectEl =
      launcher && typeof launcher.querySelector === "function"
        ? launcher.querySelector(".ds-subview-select")
        : null;
    let modeChip =
      launcher && typeof launcher.querySelector === "function"
        ? launcher.querySelector(".ds-mode-chip")
        : null;
    let openBtn =
      launcher && typeof launcher.querySelector === "function"
        ? launcher.querySelector(".ds-subview-open-btn")
        : null;

    if (!launcher) {
      launcher = el("div", "ds-subview-launcher");
      launcher.id = "ui-designer-studio-launcher";
      launcher.setAttribute("role", "group");
      launcher.setAttribute("aria-label", "Project Design Studio launcher");

      selectEl = el("select", "ds-subview-select");
      selectEl.id = "ui-designer-studio-project";
      selectEl.setAttribute("aria-label", "Select project for Design Studio");
      setCustomTooltip(selectEl, "Select project to configure in Design Studio");

      modeChip = el("span", "ds-mode-chip");
      modeChip.id = "ui-designer-studio-mode-chip";

      openBtn = el("button", "btn-secondary ds-subview-open-btn", "Design Studio");
      openBtn.type = "button";
      openBtn.id = "ui-designer-studio-open-btn";
      setCustomTooltip(openBtn, "Open Project Design Studio wizard");

      selectEl.addEventListener("change", () => {
        state.uiDesignerStudioProject = selectEl.value || "";
        const rec = findWorkspaceProjectRecord(state.uiDesignerStudioProject);
        applyDesignModeChip(
          modeChip,
          rec ? rec.design_mode : "pragmatic",
          rec ? rec.design_default_theme : "dark"
        );
        openBtn.disabled = !state.uiDesignerStudioProject;
      });

      openBtn.addEventListener("click", () => {
        const targetProject = state.uiDesignerStudioProject || (selectEl ? selectEl.value : "");
        if (targetProject) {
          openDesignStudioModal(targetProject, openBtn);
        }
      });

      launcher.appendChild(selectEl);
      launcher.appendChild(modeChip);
      launcher.appendChild(openBtn);
      subviewBar.appendChild(launcher);
    }

    if (!selectEl || !modeChip || !openBtn) {
      return;
    }

    const projectNames = projects.map((p) => p.name).filter(Boolean);
    if (!state.uiDesignerStudioProject || !projectNames.includes(state.uiDesignerStudioProject)) {
      const selectedArtifact = state.selectedArtifactProject && state.selectedArtifactProject["ui-designer"];
      if (selectedArtifact && projectNames.includes(selectedArtifact)) {
        state.uiDesignerStudioProject = selectedArtifact;
      } else {
        state.uiDesignerStudioProject = projectNames[0] || "";
      }
    }

    const currentOptionValues = Array.from(selectEl.options || []).map((o) => o.value);
    const needsRebuild =
      currentOptionValues.length !== projectNames.length ||
      projectNames.some((name, idx) => currentOptionValues[idx] !== name);

    if (needsRebuild) {
      clearNode(selectEl);
      if (projectNames.length === 0) {
        const emptyOpt = el("option", "", "No projects");
        emptyOpt.value = "";
        selectEl.appendChild(emptyOpt);
      } else {
        for (const name of projectNames) {
          const opt = el("option", "", name);
          opt.value = name;
          selectEl.appendChild(opt);
        }
      }
    }
    selectEl.value = state.uiDesignerStudioProject;
    selectEl.disabled = projectNames.length === 0;
    openBtn.disabled = !state.uiDesignerStudioProject;

    const activeRec = findWorkspaceProjectRecord(state.uiDesignerStudioProject);
    applyDesignModeChip(
      modeChip,
      activeRec ? activeRec.design_mode : "pragmatic",
      activeRec ? activeRec.design_default_theme : "dark"
    );
  }

  function isValidDesignExampleUrl(rawValue) {
    const trimmed = String(rawValue || "").trim();
    if (!trimmed || trimmed.length > 512 || /\s/.test(trimmed)) {
      return false;
    }
    try {
      const parsed = new URL(trimmed);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        return false;
      }
      if (!parsed.hostname || parsed.username || parsed.password) {
        return false;
      }
      return true;
    } catch (_err) {
      return false;
    }
  }

  function normalizeDesignExampleUrl(rawValue) {
    const trimmed = String(rawValue || "").trim();
    if (!trimmed || trimmed.length > 512 || /\s/.test(trimmed)) {
      return null;
    }
    let candidate = trimmed;
    if (
      !/^[a-zA-Z][a-zA-Z0-9+.-]*:(?:\/\/|[^0-9])/.test(trimmed) &&
      /^[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+(:[0-9]{1,5})?(\/.*)?$/.test(trimmed)
    ) {
      candidate = `${"https:"}//${trimmed}`;
    }
    return isValidDesignExampleUrl(candidate) ? candidate : null;
  }

  function syncDesignStudioBrandFrontmatterTheme(markdownText, theme) {
    const text = String(markdownText || "");
    if (!text.trim()) {
      return text;
    }
    const safeTheme = theme === "light" ? "light" : "dark";
    const match = text.match(/^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)/);
    if (!match) {
      return text;
    }
    const rawLines = match[1].split(/\r?\n/);
    const body = text.slice(match[0].length);
    let updatedTheme = false;
    const nextLines = rawLines.map((line) => {
      if (/^\s*(?:default_theme|theme)\s*:/i.test(line)) {
        updatedTheme = true;
        return `default_theme: ${safeTheme}`;
      }
      return line;
    });
    if (!updatedTheme) {
      nextLines.push(`default_theme: ${safeTheme}`);
    }
    return `---\n${nextLines.join("\n")}\n---\n${body}`;
  }

  function splitBrandFrontmatterForPreview(markdownText) {
    const text = String(markdownText || "");
    const match = text.match(/^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)/);
    if (!match) {
      return { metaEntries: [], body: text };
    }
    const metaEntries = [];
    for (const rawLine of match[1].split(/\r?\n/)) {
      const trimmed = rawLine.trim();
      if (!trimmed || trimmed.startsWith("#")) {
        continue;
      }
      const colonIdx = trimmed.indexOf(":");
      if (colonIdx <= 0) {
        continue;
      }
      const key = trimmed.slice(0, colonIdx).trim();
      const val = trimmed.slice(colonIdx + 1).trim().replace(/^["']|["']$/g, "");
      if (key && val) {
        metaEntries.push({ key, val });
      }
    }
    return {
      metaEntries,
      body: text.slice(match[0].length).replace(/^\s+/, ""),
    };
  }

  function buildSeedProposalFromStep1() {
    const ds = state.designStudio;
    const preset = getDesignPresetById(ds.archetype || ds.mood);
    const axes =
      typeof buildDesignBreakoutPayloadFields === "function"
        ? buildDesignBreakoutPayloadFields(ds)
        : {
            archetype: preset.id,
            boldness: "distinctive",
            layout_rhythm: preset.layoutRhythm,
            composition: "asymmetric-split",
            surface_material: preset.surfaceMaterial,
            typography_voice: preset.typographyVoice,
          };
    const theme = ds.customDefaultTheme === "light" ? "light" : "dark";
    const summary = ds.vibeNote.trim() || preset.moodSummary;
    const swatchesLine = preset.paletteHexes.map((hx) => `\`${hx}\``).join(", ");
    const rulesLines = preset.styleRules.map((rule) => `- ${rule}`);
    const lines = [
      "---",
      "mode: custom",
      `default_theme: ${theme}`,
      "user_theme_switch: true",
      `mood: ${preset.title}`,
      `archetype: ${axes.archetype}`,
      `boldness: ${axes.boldness}`,
      `layout_rhythm: ${axes.layout_rhythm}`,
      `composition: ${axes.composition}`,
      `surface_material: ${axes.surface_material}`,
      `typography_voice: ${axes.typography_voice}`,
      "---",
      "",
      `# Brand Brief — ${ds.project || "project"}`,
      "",
      `> ${summary}`,
      "",
      "## Anti-AI-Slop Craft Direction",
      `- **Archetype:** ${preset.title} (\`${axes.archetype}\`)`,
      `- **Boldness:** \`${axes.boldness}\` · **Layout Rhythm:** \`${axes.layout_rhythm}\` · **Surface Material:** \`${axes.surface_material}\``,
      `- **Signature Craft Rule:** ${preset.craftRule || preset.note}`,
      "",
      "## Palette",
      `- **Core Swatches:** ${swatchesLine}`,
      `- **Default Lighting:** \`${theme}\``,
      "",
      "## Typography",
      `- ${preset.typography}`,
      "",
      "## Style Rules",
      ...rulesLines,
    ];
    if (ds.exampleUrls.length > 0) {
      lines.push("", "## Inspiration URLs (Metadata Only)");
      for (const url of ds.exampleUrls) {
        lines.push(`- ${url}`);
      }
    }
    if (ds.refs.length > 0) {
      lines.push("", "## Reference Screenshots (`.design/refs/`)");
      for (const ref of ds.refs) {
        if (ref && ref.filename) {
          lines.push(`- \`.design/refs/${ref.filename}\``);
        }
      }
    }
    return {
      palette_hexes: [...preset.paletteHexes],
      typography: preset.typography,
      mood_summary: summary,
      style_rules: [...preset.styleRules],
      default_theme: theme,
      brand_markdown: `${lines.join("\n")}\n`,
    };
  }

  function ensureDesignProposalSeeded(forceReseed = false) {
    const ds = state.designStudio;
    if (forceReseed || !ds.proposal) {
      const seeded = buildSeedProposalFromStep1();
      ds.proposal = seeded;
      if (!ds.brandEditedManually) {
        ds.brandMarkdown = seeded.brand_markdown;
      }
    }
  }

  function setDesignStudioAlert(message, variant = "danger") {
    const ds = state.designStudio;
    ds.alertText = String(message || "").trim();
    ds.alertVariant = variant;
    renderDesignStudioAlert();
  }

  function renderDesignStudioAlert() {
    if (!els.dsAlertBanner || !els.dsAlertText) {
      return;
    }
    const ds = state.designStudio;
    if (!ds.alertText) {
      els.dsAlertBanner.classList.add("hidden");
      els.dsAlertText.textContent = "";
      return;
    }
    els.dsAlertText.textContent = ds.alertText;
    els.dsAlertBanner.className = "ds-alert";
    if (ds.alertVariant === "ok") {
      els.dsAlertBanner.classList.add("is-ok");
    } else if (ds.alertVariant === "warn") {
      els.dsAlertBanner.classList.add("is-warn");
    }
    els.dsAlertBanner.classList.remove("hidden");
  }

  function renderDesignStudioPragmaticStage() {
    const ds = state.designStudio;
    const isLight = ds.modeChoice === "pragmatic-light";
    if (els.dsPragmaticPreviewLabel) {
      els.dsPragmaticPreviewLabel.textContent = isLight
        ? "Pragmatic · Light Preview"
        : "Pragmatic · Dark Preview";
    }
    if (els.dsPragmaticMiniUi) {
      els.dsPragmaticMiniUi.classList.toggle("is-light", isLight);
      els.dsPragmaticMiniUi.classList.toggle("is-dark", !isLight);
    }
    if (els.dsPragmaticHeading) {
      els.dsPragmaticHeading.textContent = isLight
        ? "Pragmatic · Light (Default)"
        : "Pragmatic · Dark (Default)";
    }
    if (els.dsPragmaticDesc) {
      els.dsPragmaticDesc.textContent = isLight
        ? "Uses the shared Nostromo Pragmatic dual-theme tokens with Light as the initial default theme."
        : "Uses the shared Nostromo Pragmatic dual-theme tokens with Dark as the initial default theme.";
    }
    if (els.dsPragmaticFileFact) {
      clearNode(els.dsPragmaticFileFact);
      if (isLight) {
        els.dsPragmaticFileFact.appendChild(document.createTextNode("Writes minimal "));
        els.dsPragmaticFileFact.appendChild(el("code", "mono", ".design/BRAND.md"));
        els.dsPragmaticFileFact.appendChild(
          document.createTextNode(" with mode: pragmatic & default_theme: light")
        );
      } else {
        els.dsPragmaticFileFact.appendChild(document.createTextNode("Removes "));
        els.dsPragmaticFileFact.appendChild(el("code", "mono", ".design/BRAND.md"));
        els.dsPragmaticFileFact.appendChild(
          document.createTextNode(" to restore default Pragmatic Dark")
        );
      }
    }
    if (els.dsPragmaticSwatches) {
      clearNode(els.dsPragmaticSwatches);
      const swatches = isLight ? DS_PRAGMATIC_SWATCHES.light : DS_PRAGMATIC_SWATCHES.dark;
      for (const sw of swatches) {
        const item = el("span", "ds-swatch-item mono");
        const chip = el("span", "ds-swatch-chip");
        chip.style.backgroundColor = sw.hex;
        item.appendChild(chip);
        item.appendChild(document.createTextNode(`${sw.label} ${sw.hex}`));
        els.dsPragmaticSwatches.appendChild(item);
      }
    }
    if (els.dsPragmaticRestyleSwitch) {
      els.dsPragmaticRestyleSwitch.checked = Boolean(ds.createRestyleTicket);
    }
  }

  function renderDesignStudioMoodGrid() {
    const ds = state.designStudio;
    if (typeof renderDesignStudioBreakoutStep1 === "function") {
      renderDesignStudioBreakoutStep1();
    }

    if (els.dsVibeInput && els.dsVibeInput.value !== ds.vibeNote) {
      els.dsVibeInput.value = ds.vibeNote;
    }
    if (els.dsCustomThemeLight) {
      const isLight = ds.customDefaultTheme === "light";
      els.dsCustomThemeLight.classList.toggle("is-active", isLight);
      els.dsCustomThemeLight.setAttribute("aria-checked", String(isLight));
    }
    if (els.dsCustomThemeDark) {
      const isDark = ds.customDefaultTheme !== "light";
      els.dsCustomThemeDark.classList.toggle("is-active", isDark);
      els.dsCustomThemeDark.setAttribute("aria-checked", String(isDark));
    }
    if (typeof renderDesignStudioConceptPanel === "function") {
      renderDesignStudioConceptPanel();
    }
  }

  function renderDesignStudioInspiration() {
    const ds = state.designStudio;
    if (els.dsUrlList) {
      clearNode(els.dsUrlList);
      if (ds.exampleUrls.length === 0) {
        els.dsUrlList.appendChild(
          el("div", "ds-empty-hint", "Add 1-5 http(s) inspiration URLs to guide the UI Designer.")
        );
      } else {
        ds.exampleUrls.forEach((url, idx) => {
          const row = el("div", "ds-url-item");
          row.setAttribute("role", "listitem");
          const textEl = el("span", "ds-url-text mono", url);
          setCustomTooltip(textEl, url);
          row.appendChild(textEl);
          const rmBtn = el("button", "ds-remove-btn", "×");
          rmBtn.type = "button";
          rmBtn.setAttribute("aria-label", `Remove ${url}`);
          setCustomTooltip(rmBtn, "Remove URL");
          rmBtn.addEventListener("click", () => {
            ds.exampleUrls.splice(idx, 1);
            ds.dirty = true;
            if (ds.messages.length === 0 && !ds.brandEditedManually) {
              ensureDesignProposalSeeded(true);
            }
            renderDesignStudioInspiration();
            renderDesignStudioHeader();
          });
          row.appendChild(rmBtn);
          els.dsUrlList.appendChild(row);
        });
      }
    }

    if (els.dsRefGrid) {
      clearNode(els.dsRefGrid);
      if (ds.refs.length === 0) {
        els.dsRefGrid.appendChild(
          el("div", "ds-empty-hint", "No reference screenshots yet. Drop or pick PNG/JPEG/WebP.")
        );
      } else {
        for (const ref of ds.refs) {
          if (!ref || !ref.filename) {
            continue;
          }
          const tile = el("div", "ds-ref-tile");
          tile.setAttribute("role", "listitem");
          const img = el("img", "ds-ref-thumb");
          img.src = ref.url || `/api/projects/${encodeURIComponent(ds.project || "")}/design/refs/${encodeURIComponent(ref.filename)}`;
          img.alt = ref.filename;
          img.loading = "lazy";
          tile.appendChild(img);

          const cap = el("span", "ds-ref-caption mono", ref.filename);
          setCustomTooltip(cap, ref.filename);
          tile.appendChild(cap);

          const rmBtn = el("button", "ds-ref-remove-btn", "×");
          rmBtn.type = "button";
          rmBtn.setAttribute("aria-label", `Delete ${ref.filename}`);
          setCustomTooltip(rmBtn, `Remove ${ref.filename}`);
          rmBtn.addEventListener("click", () => {
            void deleteDesignStudioRef(ref.filename);
          });
          tile.appendChild(rmBtn);
          els.dsRefGrid.appendChild(tile);
        }
      }
    }
  }

  function renderDesignStudioChatAndBrief() {
    const ds = state.designStudio;
    ensureDesignProposalSeeded(false);

    if (els.dsStep3Grid) {
      els.dsStep3Grid.setAttribute("data-mobile-pane", ds.step3MobilePane || "chat");
    }
    if (els.dsStep3TabChat) {
      const active = ds.step3MobilePane !== "brief";
      els.dsStep3TabChat.classList.toggle("is-active", active);
      els.dsStep3TabChat.setAttribute("aria-pressed", String(active));
    }
    if (els.dsStep3TabBrief) {
      const active = ds.step3MobilePane === "brief";
      els.dsStep3TabBrief.classList.toggle("is-active", active);
      els.dsStep3TabBrief.setAttribute("aria-pressed", String(active));
    }

    if (els.dsChatLog) {
      clearNode(els.dsChatLog);
      if (ds.messages.length === 0) {
        els.dsChatLog.appendChild(
          el(
            "div",
            "ds-empty-hint",
            "Pick a starter prompt above or ask the UI Designer to tune colors, fonts, or rules."
          )
        );
      } else {
        for (const msg of ds.messages) {
          const bubble = el(
            "div",
            `ds-chat-bubble ${msg.role === "user" ? "is-user" : "is-assistant"}`,
            msg.content || ""
          );
          els.dsChatLog.appendChild(bubble);
        }
      }
      if (ds.chatting) {
        els.dsChatLog.appendChild(
          el("div", "ds-chat-bubble is-assistant", "UI Designer is tuning your brief…")
        );
      }
      if (typeof els.dsChatLog.scrollTop === "number" && typeof els.dsChatLog.scrollHeight === "number") {
        els.dsChatLog.scrollTop = els.dsChatLog.scrollHeight;
      }
    }

    if (els.dsChatSendBtn) {
      els.dsChatSendBtn.disabled = Boolean(ds.chatting);
      els.dsChatSendBtn.textContent = ds.chatting ? "Tuning…" : "Ask";
    }
    if (els.dsChatInput) {
      els.dsChatInput.disabled = Boolean(ds.chatting);
    }

    const prop = ds.proposal || buildSeedProposalFromStep1();
    if (typeof renderDesignStudioBreakoutBriefSummary === "function") {
      renderDesignStudioBreakoutBriefSummary();
    }
    if (els.dsBriefThemeChip) {
      els.dsBriefThemeChip.textContent =
        prop.default_theme === "light" ? "Light Default" : "Dark Default";
    }
    if (els.dsBriefSwatches) {
      clearNode(els.dsBriefSwatches);
      const hexes = Array.isArray(prop.palette_hexes) ? prop.palette_hexes : [];
      for (const hex of hexes) {
        const item = el("span", "ds-swatch-item mono");
        const chip = el("span", "ds-swatch-chip");
        chip.style.backgroundColor = hex;
        item.appendChild(chip);
        item.appendChild(document.createTextNode(hex));
        els.dsBriefSwatches.appendChild(item);
      }
    }
    if (els.dsBriefTypography) {
      els.dsBriefTypography.textContent = prop.typography || "—";
    }
    if (els.dsBriefMood) {
      els.dsBriefMood.textContent = prop.mood_summary || "—";
    }
    if (els.dsBriefRules) {
      clearNode(els.dsBriefRules);
      const rules = Array.isArray(prop.style_rules) ? prop.style_rules : [];
      for (const rule of rules) {
        els.dsBriefRules.appendChild(el("li", "", rule));
      }
    }
  }

  function renderDesignStudioStep4() {
    const ds = state.designStudio;
    ensureDesignProposalSeeded(false);
    const mdText = ds.brandMarkdown || (ds.proposal ? ds.proposal.brand_markdown : "");
    const themeLabel = ds.customDefaultTheme === "light" ? "Light" : "Dark";
    const refCount = ds.refs.length;

    if (els.dsStep4SummaryMeta) {
      els.dsStep4SummaryMeta.textContent = `Custom · ${themeLabel} · ${refCount} ref${refCount === 1 ? "" : "s"}`;
    }
    if (els.dsCustomRestyleSub) {
      els.dsCustomRestyleSub.textContent = `Creates "Restyle ${ds.project || "project"} using .design/BRAND.md" in nostromo-tickets`;
    }
    if (els.dsCustomRestyleSwitch) {
      els.dsCustomRestyleSwitch.checked = Boolean(ds.createRestyleTicket);
    }

    const isEdit = ds.brandViewMode === "edit";
    if (els.dsBrandModePreview) {
      els.dsBrandModePreview.classList.toggle("is-active", !isEdit);
      els.dsBrandModePreview.setAttribute("aria-pressed", String(!isEdit));
    }
    if (els.dsBrandModeEdit) {
      els.dsBrandModeEdit.classList.toggle("is-active", isEdit);
      els.dsBrandModeEdit.setAttribute("aria-pressed", String(isEdit));
    }
    if (els.dsBrandPreviewBox) {
      els.dsBrandPreviewBox.classList.toggle("hidden", isEdit);
      if (!isEdit) {
        clearNode(els.dsBrandPreviewBox);
        const { metaEntries, body } = splitBrandFrontmatterForPreview(mdText);
        if (metaEntries.length > 0) {
          const strip = el("div", "ds-frontmatter-strip");
          strip.setAttribute("aria-label", "Brand frontmatter metadata");
          for (const entry of metaEntries) {
            strip.appendChild(el("span", "ds-chip mono", `${entry.key}: ${entry.val}`));
          }
          els.dsBrandPreviewBox.appendChild(strip);
        }
        els.dsBrandPreviewBox.classList.add("md-prose");
        els.dsBrandPreviewBox.appendChild(
          renderMarkdownToFragment(body, "No BRAND.md draft yet.")
        );
      }
    }
    if (els.dsBrandEditTextarea) {
      els.dsBrandEditTextarea.classList.toggle("hidden", !isEdit);
      if (els.dsBrandEditTextarea.value !== mdText) {
        els.dsBrandEditTextarea.value = mdText;
      }
    }
  }

  function renderDesignStudioHeader() {
    const ds = state.designStudio;
    if (els.dsProjectNameChip) {
      els.dsProjectNameChip.textContent = ds.project || "—";
    }
    if (els.dsUnsavedBadge) {
      els.dsUnsavedBadge.classList.toggle("hidden", !ds.dirty);
    }
  }

  function renderDesignStudioModal() {
    const ds = state.designStudio;
    renderDesignStudioHeader();
    renderDesignStudioAlert();

    const isCustom = ds.modeChoice === "custom";
    for (const btn of els.dsModeButtons) {
      const active = btn.getAttribute("data-ds-mode") === ds.modeChoice;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    }

    if (els.dsStepBar) {
      els.dsStepBar.classList.toggle("hidden", !isCustom);
      const stepBtns =
        typeof els.dsStepBar.querySelectorAll === "function"
          ? els.dsStepBar.querySelectorAll(".ds-step-btn")
          : [];
      for (const btn of stepBtns) {
        const stepNum = Number(btn.getAttribute("data-ds-step"));
        const isActive = stepNum === ds.step;
        btn.classList.toggle("is-active", isActive);
        if (isActive) {
          btn.setAttribute("aria-current", "step");
        } else {
          btn.removeAttribute("aria-current");
        }
      }
    }

    // Strictly 1 active stage visible at a time
    if (els.dsStagePragmatic) {
      els.dsStagePragmatic.classList.toggle("hidden", isCustom);
    }
    if (els.dsStageStep1) {
      els.dsStageStep1.classList.toggle("hidden", !isCustom || ds.step !== 1);
    }
    if (els.dsStageStep2) {
      els.dsStageStep2.classList.toggle("hidden", !isCustom || ds.step !== 2);
    }
    if (els.dsStageStep3) {
      els.dsStageStep3.classList.toggle("hidden", !isCustom || ds.step !== 3);
    }
    if (els.dsStageStep4) {
      els.dsStageStep4.classList.toggle("hidden", !isCustom || ds.step !== 4);
    }

    if (!isCustom) {
      renderDesignStudioPragmaticStage();
    } else if (ds.step === 1) {
      renderDesignStudioMoodGrid();
    } else if (ds.step === 2) {
      renderDesignStudioInspiration();
    } else if (ds.step === 3) {
      renderDesignStudioChatAndBrief();
    } else {
      renderDesignStudioStep4();
    }

    // Footer buttons & single primary CTA
    if (els.dsFooterBackBtn) {
      els.dsFooterBackBtn.classList.toggle("hidden", !isCustom || ds.step <= 1);
      els.dsFooterBackBtn.disabled = Boolean(ds.saving);
    }
    if (els.dsFooterHint) {
      els.dsFooterHint.textContent = ds.loading
        ? "Loading current design config…"
        : `${ds.project || "project"}/.design/BRAND.md`;
    }
    if (els.dsFooterPrimaryBtn) {
      els.dsFooterPrimaryBtn.disabled = Boolean(ds.saving || ds.loading);
      if (ds.saving) {
        els.dsFooterPrimaryBtn.textContent = "Saving…";
      } else if (!isCustom) {
        els.dsFooterPrimaryBtn.textContent = "Save Pragmatic Config";
      } else if (ds.step < 4) {
        els.dsFooterPrimaryBtn.textContent = "Next →";
      } else {
        els.dsFooterPrimaryBtn.textContent = "Save Brand Brief";
      }
    }
  }

  function applySavedDesignToDashboardState(designConfig) {
    if (!designConfig || !designConfig.project) {
      return;
    }
    const projName = designConfig.project;
    const mode = designConfig.mode || "pragmatic";
    const theme = designConfig.default_theme || "dark";

    if (state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)) {
      let updated = false;
      for (const proj of state.latestWorkspaces.projects) {
        if (proj && proj.name === projName) {
          proj.design_mode = mode;
          proj.design_default_theme = theme;
          updated = true;
        }
      }
      if (updated) {
        renderWorkspaces(state.latestWorkspaces);
      }
    }

    if (state.projectModalOpen && state.projectModalProject === projName) {
      if (state.projectModalData) {
        state.projectModalData.design_mode = mode;
        state.projectModalData.design_default_theme = theme;
      }
      if (els.projectModalDesignChip) {
        applyDesignModeChip(els.projectModalDesignChip, mode, theme);
      }
    }

    const uiDesignerPanel = document.getElementById("panel-tab-ui-designer");
    if (
      uiDesignerPanel &&
      typeof findDesignDirectChildByClass === "function" &&
      typeof syncUiDesignerStudioLauncher === "function"
    ) {
      const subviewBar = findDesignDirectChildByClass(uiDesignerPanel, "agent-subview-bar");
      if (subviewBar) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    }
  }

