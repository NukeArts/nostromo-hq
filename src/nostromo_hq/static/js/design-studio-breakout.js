  /* ========================================================================
     Design Studio Phase 2: Anti-AI-Slop Breakout Knobs & Surprise Me (TKT-0337)
     ======================================================================== */

  const DS_BOLDNESS_OPTIONS = [
    { value: "restrained", label: "Restrained" },
    { value: "distinctive", label: "Distinctive" },
    { value: "experimental", label: "Experimental" },
  ];
  const DS_LAYOUT_RHYTHM_OPTIONS = [
    { value: "swiss-grid", label: "Swiss Grid", composition: "swiss-grid" },
    { value: "editorial", label: "Editorial", composition: "boxless-editorial" },
    { value: "tactile-bento", label: "Tactile Bento", composition: "floating-object" },
    { value: "instrument", label: "Instrument", composition: "asymmetric-split" },
  ];
  const DS_SURFACE_MATERIAL_OPTIONS = [
    { value: "hairline-flat", label: "Hairline" },
    { value: "matte-hardware", label: "Matte Hardware" },
    { value: "layered-paper", label: "Layered Paper" },
    { value: "brutalist-ink", label: "Brutalist Ink" },
  ];
  const DS_COMPOSITION_TO_LAYOUT_RHYTHM = {
    "swiss-grid": "swiss-grid", "boxless-editorial": "editorial",
    "floating-object": "tactile-bento", "asymmetric-split": "instrument",
  };
  const DS_LEGACY_SURFACE_MATERIAL_MAP = {
    "hairline-flat": "hairline-flat", "matte-hardware": "matte-hardware",
    "brushed-chassis": "matte-hardware", "deep-obsidian": "matte-hardware",
    "layered-paper": "layered-paper", "matte-paper": "layered-paper",
    "warm-ceramic": "layered-paper", "brutalist-ink": "brutalist-ink", "ink-print": "brutalist-ink",
  };
  const DS_FRONTMATTER_AXIS_KEYS = [
    "archetype", "boldness", "layout_rhythm", "composition", "surface_material", "typography_voice",
  ];

  function normalizeDesignBoldness(rawValue, fallback = "distinctive") {
    const cleaned = String(rawValue || "").trim().toLowerCase();
    return DS_BOLDNESS_OPTIONS.some((o) => o.value === cleaned) ? cleaned : fallback;
  }

  function normalizeDesignLayoutRhythm(rawValue, fallback = "instrument") {
    const cleaned = String(rawValue || "").trim().toLowerCase().replace(/_/g, "-");
    if (DS_LAYOUT_RHYTHM_OPTIONS.some((o) => o.value === cleaned)) return cleaned;
    return DS_COMPOSITION_TO_LAYOUT_RHYTHM[cleaned] || fallback;
  }

  function normalizeDesignSurfaceMaterial(rawValue, fallback = "matte-hardware") {
    const cleaned = String(rawValue || "").trim().toLowerCase().replace(/_/g, "-");
    return DS_LEGACY_SURFACE_MATERIAL_MAP[cleaned] || fallback;
  }

  function mapLayoutRhythmToComposition(layoutRhythm) {
    const norm = normalizeDesignLayoutRhythm(layoutRhythm, "instrument");
    const found = DS_LAYOUT_RHYTHM_OPTIONS.find((o) => o.value === norm);
    return found ? found.composition : "asymmetric-split";
  }

  function getDesignKnobOptionLabel(options, value) {
    const found = options.find((o) => o.value === value);
    return found ? found.label : value || "—";
  }

  function resetDesignStudioBreakoutState(ds) {
    const preset = getDesignPresetById(DS_DEFAULT_ARCHETYPE_ID);
    ds.mood = preset.id;
    ds.archetype = preset.id;
    ds.boldness = "distinctive";
    ds.layoutRhythm = preset.layoutRhythm;
    ds.surfaceMaterial = preset.surfaceMaterial;
    ds.typographyVoice = preset.typographyVoice;
  }

  function hydrateDesignStudioBreakoutFromConfig(ds, data) {
    const cfg = data && typeof data === "object" ? data : {};
    const fallbackId = cfg.default_theme === "light" ? "editorial-print" : DS_DEFAULT_ARCHETYPE_ID;
    const rawArch = typeof cfg.archetype === "string" ? cfg.archetype.trim().toLowerCase() : "";
    const matched = rawArch
      ? DS_MOOD_PRESETS.find((p) => p.id === rawArch || p.id === DS_LEGACY_ARCHETYPE_MAP[rawArch])
      : null;
    const preset = matched || getDesignPresetById(fallbackId);

    ds.mood = preset.id;
    ds.archetype = preset.id;
    ds.boldness = normalizeDesignBoldness(cfg.boldness, "distinctive");
    ds.layoutRhythm = normalizeDesignLayoutRhythm(
      cfg.layout_rhythm || cfg.composition || "",
      preset.layoutRhythm
    );
    ds.surfaceMaterial = normalizeDesignSurfaceMaterial(cfg.surface_material, preset.surfaceMaterial);
    ds.typographyVoice =
      typeof cfg.typography_voice === "string" && cfg.typography_voice.trim()
        ? cfg.typography_voice.trim().toLowerCase()
        : preset.typographyVoice;
  }

  function buildDesignBreakoutPayloadFields(ds) {
    const preset = getDesignPresetById(ds.archetype || ds.mood);
    const layoutRhythm = normalizeDesignLayoutRhythm(ds.layoutRhythm, preset.layoutRhythm);
    return {
      archetype: preset.id,
      boldness: normalizeDesignBoldness(ds.boldness, "distinctive"),
      layout_rhythm: layoutRhythm,
      composition: mapLayoutRhythmToComposition(layoutRhythm),
      surface_material: normalizeDesignSurfaceMaterial(ds.surfaceMaterial, preset.surfaceMaterial),
      typography_voice:
        typeof ds.typographyVoice === "string" && ds.typographyVoice.trim()
          ? ds.typographyVoice.trim()
          : preset.typographyVoice,
    };
  }

  function syncDesignStudioBrandFrontmatterAxes(markdownText, axes) {
    const text = String(markdownText || "");
    if (!text.trim() || !axes || typeof axes !== "object") return text;
    const match = text.match(/^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)/);
    if (!match) return text;
    const clean = {};
    for (const key of DS_FRONTMATTER_AXIS_KEYS) {
      if (typeof axes[key] === "string" && axes[key].trim()) clean[key] = axes[key].trim();
    }
    const body = text.slice(match[0].length);
    const seen = new Set();
    const nextLines = [];
    for (const line of match[1].split(/\r?\n/)) {
      const kv = line.match(/^\s*([a-zA-Z0-9_-]+)\s*:/);
      const normKey = kv ? kv[1].trim().toLowerCase().replace(/-/g, "_") : "";
      if (normKey && Object.prototype.hasOwnProperty.call(clean, normKey)) {
        if (!seen.has(normKey)) {
          nextLines.push(`${normKey}: ${clean[normKey]}`);
          seen.add(normKey);
        }
        continue;
      }
      nextLines.push(line);
    }
    for (const key of DS_FRONTMATTER_AXIS_KEYS) {
      if (Object.prototype.hasOwnProperty.call(clean, key) && !seen.has(key)) {
        nextLines.push(`${key}: ${clean[key]}`);
      }
    }
    return `---\n${nextLines.join("\n")}\n---\n${body}`;
  }

  function _syncProposalAfterBreakoutChange(ds) {
    if (ds.messages.length === 0 && !ds.brandEditedManually) {
      ensureDesignProposalSeeded(true);
      return;
    }
    const axes = buildDesignBreakoutPayloadFields(ds);
    if (ds.brandMarkdown) {
      ds.brandMarkdown = syncDesignStudioBrandFrontmatterTheme(
        syncDesignStudioBrandFrontmatterAxes(ds.brandMarkdown, axes),
        ds.customDefaultTheme
      );
    }
    if (ds.proposal && typeof ds.proposal === "object") {
      ds.proposal.default_theme = ds.customDefaultTheme;
      if (ds.proposal.brand_markdown) {
        ds.proposal.brand_markdown = syncDesignStudioBrandFrontmatterTheme(
          syncDesignStudioBrandFrontmatterAxes(ds.proposal.brand_markdown, axes),
          ds.customDefaultTheme
        );
      }
    }
  }

  function applyDesignArchetypeSelection(preset, { markDirty = true } = {}) {
    if (!preset) return;
    const ds = state.designStudio;
    ds.mood = preset.id;
    ds.archetype = preset.id;
    ds.customDefaultTheme = preset.defaultTheme === "light" ? "light" : "dark";
    ds.layoutRhythm = preset.layoutRhythm;
    ds.surfaceMaterial = preset.surfaceMaterial;
    ds.typographyVoice = preset.typographyVoice;
    if (markDirty) ds.dirty = true;
    _syncProposalAfterBreakoutChange(ds);
    renderDesignStudioModal();
  }

  function triggerDesignStudioSurpriseMe() {
    const ds = state.designStudio;
    const currentId = ds.archetype || ds.mood || DS_DEFAULT_ARCHETYPE_ID;
    const candidates = DS_MOOD_PRESETS.filter((p) => p.id !== currentId);
    if (candidates.length === 0) return;
    const nextPreset = candidates[Math.floor(Math.random() * candidates.length) % candidates.length];
    ds.mood = nextPreset.id;
    ds.archetype = nextPreset.id;
    ds.boldness = ds.boldness === "experimental" ? "distinctive" : "experimental";
    ds.layoutRhythm = nextPreset.layoutRhythm;
    ds.surfaceMaterial = nextPreset.surfaceMaterial;
    ds.typographyVoice = nextPreset.typographyVoice;
    ds.customDefaultTheme = nextPreset.defaultTheme === "light" ? "light" : "dark";
    ds.dirty = true;
    _syncProposalAfterBreakoutChange(ds);
    renderDesignStudioModal();
  }

  function applyDesignBreakoutKnob(knobName, rawValue) {
    const ds = state.designStudio;
    const specs = {
      boldness: [normalizeDesignBoldness, ds.boldness || "distinctive"],
      layoutRhythm: [normalizeDesignLayoutRhythm, ds.layoutRhythm || "instrument"],
      surfaceMaterial: [normalizeDesignSurfaceMaterial, ds.surfaceMaterial || "matte-hardware"],
    };
    const spec = specs[knobName];
    if (!spec) return;
    const next = spec[0](rawValue, spec[1]);
    if (ds[knobName] === next) return;
    ds[knobName] = next;
    ds.dirty = true;
    _syncProposalAfterBreakoutChange(ds);
    renderDesignStudioModal();
  }

  function _syncKnobGroupButtons(containerEl, attrName, activeValue) {
    if (!containerEl || typeof containerEl.querySelectorAll !== "function") return;
    for (const btn of containerEl.querySelectorAll(".ds-knob-btn")) {
      const isActive = btn.getAttribute(attrName) === activeValue;
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-checked", String(isActive));
    }
  }

  function renderDesignStudioBreakoutStep1() {
    const ds = state.designStudio;
    const activePreset = getDesignPresetById(ds.archetype || ds.mood);
    ds.mood = activePreset.id;
    ds.archetype = activePreset.id;

    if (els.dsMoodGrid) {
      clearNode(els.dsMoodGrid);
      for (const preset of DS_MOOD_PRESETS) {
        const isSelected = activePreset.id === preset.id;
        const card = el("button", `ds-mood-card${isSelected ? " is-selected" : ""}`);
        card.type = "button";
        card.setAttribute("role", "radio");
        card.setAttribute("aria-checked", String(isSelected));
        card.setAttribute("data-ds-mood", preset.id);
        card.setAttribute("data-ds-archetype", preset.id);
        setCustomTooltip(
          card,
          `${preset.title} (${preset.typographyVoiceLabel}) — ${preset.craftRule}`
        );

        const bar = el("div", "ds-mood-swatch-bar");
        bar.setAttribute("aria-hidden", "true");
        for (const hex of preset.paletteHexes) {
          const seg = el("span", "ds-mood-swatch-seg");
          if (seg.style && typeof seg.style.setProperty === "function") {
            seg.style.setProperty("--ds-swatch", hex);
          } else {
            seg.style["--ds-swatch"] = hex;
          }
          bar.appendChild(seg);
        }
        card.appendChild(bar);
        card.appendChild(el("span", "ds-mood-card-title", preset.title));
        card.appendChild(el("span", "ds-mood-card-note", preset.pairingSubtitle || preset.note));
        card.addEventListener("click", () => applyDesignArchetypeSelection(preset));
        els.dsMoodGrid.appendChild(card);
      }
    }

    if (els.dsActiveCraftRule) {
      els.dsActiveCraftRule.textContent = `${activePreset.title}: ${activePreset.craftRule}`;
    }
    _syncKnobGroupButtons(els.dsKnobBoldness, "data-ds-boldness", ds.boldness || "distinctive");
    _syncKnobGroupButtons(
      els.dsKnobLayoutRhythm,
      "data-ds-layout-rhythm",
      ds.layoutRhythm || activePreset.layoutRhythm
    );
    _syncKnobGroupButtons(
      els.dsKnobSurfaceMaterial,
      "data-ds-surface-material",
      ds.surfaceMaterial || activePreset.surfaceMaterial
    );
  }

  function renderDesignStudioBreakoutBriefSummary() {
    if (!els.dsBriefCraftDirection) return;
    const ds = state.designStudio;
    const preset = getDesignPresetById(ds.archetype || ds.mood);
    const boldness = getDesignKnobOptionLabel(
      DS_BOLDNESS_OPTIONS,
      normalizeDesignBoldness(ds.boldness, "distinctive")
    );
    const rhythm = getDesignKnobOptionLabel(
      DS_LAYOUT_RHYTHM_OPTIONS,
      normalizeDesignLayoutRhythm(ds.layoutRhythm, preset.layoutRhythm)
    );
    const surface = getDesignKnobOptionLabel(
      DS_SURFACE_MATERIAL_OPTIONS,
      normalizeDesignSurfaceMaterial(ds.surfaceMaterial, preset.surfaceMaterial)
    );
    els.dsBriefCraftDirection.textContent = `${preset.title} · ${boldness} · ${rhythm} · ${surface}`;
  }

  function bindDesignStudioBreakoutEvents() {
    if (els.dsSurpriseMeBtn) {
      els.dsSurpriseMeBtn.addEventListener("click", () => triggerDesignStudioSurpriseMe());
    }
    const groups = [
      [els.dsKnobBoldness, "data-ds-boldness", "boldness"],
      [els.dsKnobLayoutRhythm, "data-ds-layout-rhythm", "layoutRhythm"],
      [els.dsKnobSurfaceMaterial, "data-ds-surface-material", "surfaceMaterial"],
    ];
    for (const [groupEl, attrName, knobName] of groups) {
      if (!groupEl || typeof groupEl.querySelectorAll !== "function") continue;
      for (const btn of groupEl.querySelectorAll(".ds-knob-btn")) {
        btn.addEventListener("click", () => applyDesignBreakoutKnob(knobName, btn.getAttribute(attrName)));
      }
    }
  }
