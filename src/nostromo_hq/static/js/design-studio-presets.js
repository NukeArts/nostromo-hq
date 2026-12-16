  /* ========================================================================
     Project Design Studio Wizard (TKT-0055 / TKT-0337 Anti-AI-Slop Phase 2)
     ======================================================================== */

  const DS_MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
  const DS_ALLOWED_UPLOAD_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);
  const DS_ALLOWED_UPLOAD_EXTS = /\.(png|jpe?g|webp)$/i;

  const DS_PRAGMATIC_SWATCHES = {
    dark: [
      { label: "Canvas", hex: "#0B1017" },
      { label: "Panel", hex: "#121A24" },
      { label: "Ink", hex: "#EEF3F9" },
      { label: "Accent", hex: "#1763B0" },
    ],
    light: [
      { label: "Canvas", hex: "#F5F7FB" },
      { label: "Panel", hex: "#FFFFFF" },
      { label: "Ink", hex: "#0F172A" },
      { label: "Accent", hex: "#1D5FA7" },
    ],
  };

  const DS_DEFAULT_ARCHETYPE_ID = "obsidian-instrument";

  const DS_MOOD_PRESETS = [
    {
      id: "swiss-hardware",
      title: "Swiss Braun/TE Hardware",
      note: "Space Grotesk · Instrument Sans · JetBrains Mono",
      pairingSubtitle: "Space Grotesk · Instrument Sans · JetBrains Mono",
      typographyVoiceLabel: "Swiss Grotesk + Mono",
      typographyVoice: "swiss-grotesk-mono",
      craftRule:
        "Recessed tactile bezels, 1px hairline seams, and single-hue safety-orange focal cue.",
      layoutRhythm: "tactile-bento",
      surfaceMaterial: "matte-hardware",
      defaultTheme: "light",
      paletteHexes: ["#F3EFE6", "#FAF8F3", "#1E2022", "#E85D2A"],
      typography: "Space Grotesk / Instrument Sans / JetBrains Mono (Swiss Grotesk + Mono)",
      moodSummary:
        "Braun & Teenage Engineering inspired tactile pocket instrument with machined controls.",
      styleRules: [
        "Recessed tactile bezels, 1px hairline seams, and single-hue safety-orange focal cue",
        "Keep corner radii machined (6px panels, 4px controls) with uniform stroke weight",
        "Bundle self-hosted .woff2 fonts in static/fonts/ with tabular-nums on live readouts",
        "Maintain WCAG AA >= 4.5:1 contrast across both Light and Dark themes",
      ],
    },
    {
      id: "editorial-print",
      title: "Editorial Kinfolk",
      note: "Fraunces · Plus Jakarta Sans · IBM Plex Mono",
      pairingSubtitle: "Fraunces · Plus Jakarta Sans · IBM Plex Mono",
      typographyVoiceLabel: "Editorial Serif + Sans",
      typographyVoice: "editorial-serif-sans",
      craftRule:
        "Boxless editorial rhythm separated by 1px rules, generous margins, and crisp serif display.",
      layoutRhythm: "editorial",
      surfaceMaterial: "layered-paper",
      defaultTheme: "light",
      paletteHexes: ["#F7F5F0", "#FFFFFF", "#161514", "#B84A27"],
      typography: "Fraunces / Plus Jakarta Sans / IBM Plex Mono (Editorial Serif + Sans)",
      moodSummary:
        "Boxless Kinfolk editorial canvas driven by expressive serif typography and quiet 1px rules.",
      styleRules: [
        "Boxless editorial rhythm separated by 1px rules, generous margins, and crisp serif display",
        "Reserve warm terracotta strictly for primary actions and active section markers",
        "Bundle self-hosted .woff2 serif and sans fonts with 15px readable body copy",
        "Keep WCAG AA >= 4.5:1 contrast across all ink, captions, and form controls",
      ],
    },
    {
      id: "neo-brutalist-poster",
      title: "Neo-Brutalist Poster",
      note: "Syne · Space Grotesk · JetBrains Mono",
      pairingSubtitle: "Syne · Space Grotesk · JetBrains Mono",
      typographyVoiceLabel: "Expressive Poster Display",
      typographyVoice: "expressive-display",
      craftRule:
        "Razor-sharp 0-2px geometry, high-contrast ink rules, and disciplined hard-offset shadows.",
      layoutRhythm: "swiss-grid",
      surfaceMaterial: "brutalist-ink",
      defaultTheme: "light",
      paletteHexes: ["#F4F1E8", "#FFFFFF", "#0E0E0E", "#D92B2B"],
      typography: "Syne / Space Grotesk / JetBrains Mono (Expressive Poster Display)",
      moodSummary:
        "Razor-sharp Swiss poster geometry with hard-offset ink shadows and vermilion emphasis.",
      styleRules: [
        "Razor-sharp 0-2px geometry, high-contrast ink rules, and disciplined hard-offset shadows",
        "Use asymmetric Swiss poster hierarchy with zero decorative gradients or glass blobs",
        "Bundle self-hosted .woff2 display and mono fonts for unmistakable typographic voice",
        "Preserve WCAG AA >= 4.5:1 contrast and 0px hover layout shift on every control",
      ],
    },
    {
      id: "japanese-minimal",
      title: "Japanese Wabi-Sabi",
      note: "Newsreader · DM Sans · IBM Plex Mono",
      pairingSubtitle: "Newsreader · DM Sans · IBM Plex Mono",
      typographyVoiceLabel: "Poetic Serif + Sans",
      typographyVoice: "poetic-serif",
      craftRule:
        "Asymmetric negative space, warm paper tonal shifts, and a single vermilion seal accent.",
      layoutRhythm: "editorial",
      surfaceMaterial: "layered-paper",
      defaultTheme: "light",
      paletteHexes: ["#F4F1EA", "#FBF9F5", "#1E1D1A", "#C83E2B"],
      typography: "Newsreader / DM Sans / IBM Plex Mono (Poetic Serif + Sans)",
      moodSummary:
        "Wabi-sabi paper stillness with asymmetric breathing room and restrained vermilion seal.",
      styleRules: [
        "Asymmetric negative space, warm paper tonal shifts, and a single vermilion seal accent",
        "Separate content bands through quiet whitespace and hairlines instead of heavy boxes",
        "Bundle self-hosted .woff2 serif and humanist sans with unhurried line height",
        "Keep interactive controls >= 36px tall with clear >= 4.5:1 ink contrast",
      ],
    },
    {
      id: "obsidian-instrument",
      title: "Obsidian Instrument",
      note: "Space Grotesk · Instrument Sans · JetBrains Mono",
      pairingSubtitle: "Space Grotesk · Instrument Sans · JetBrains Mono",
      typographyVoiceLabel: "Instrument Grotesk + Mono",
      typographyVoice: "swiss-grotesk-mono",
      craftRule:
        "Keyboard-first obsidian telemetry deck with hairline rim lighting and tabular numerals.",
      layoutRhythm: "instrument",
      surfaceMaterial: "matte-hardware",
      defaultTheme: "dark",
      paletteHexes: ["#0D1016", "#141923", "#EEF2F8", "#DDF247"],
      typography: "Space Grotesk / Instrument Sans / JetBrains Mono (Instrument Grotesk + Mono)",
      moodSummary:
        "Keyboard-first obsidian telemetry instrument with crisp top-rim lighting and acid-lime cue.",
      styleRules: [
        "Keyboard-first obsidian telemetry deck with hairline rim lighting and tabular numerals",
        "Layer deep obsidian canvas and charcoal bays with crisp 1px structural dividers",
        "Bundle self-hosted .woff2 grotesk and monospace fonts for dense scannable telemetry",
        "Keep primary text crisp off-white and secondary labels >= 4.5:1 in Dark and Light",
      ],
    },
    {
      id: "cassette-futurism",
      title: "Cassette Futurism",
      note: "IBM Plex Mono · Space Grotesk · JetBrains Mono",
      pairingSubtitle: "IBM Plex Mono · Space Grotesk · JetBrains Mono",
      typographyVoiceLabel: "Technical Mono + Grotesk",
      typographyVoice: "technical-mono",
      craftRule:
        "Analog hi-fi telemetry chassis with recessed status bays and warm amber indicators.",
      layoutRhythm: "instrument",
      surfaceMaterial: "matte-hardware",
      defaultTheme: "dark",
      paletteHexes: ["#141714", "#1D221D", "#E7E5D8", "#F2A900"],
      typography: "IBM Plex Mono / Space Grotesk / JetBrains Mono (Technical Mono + Grotesk)",
      moodSummary:
        "Analog hi-fi telemetry deck with recessed displays and high-legibility amber indicators.",
      styleRules: [
        "Analog hi-fi telemetry chassis with recessed status bays and warm amber indicators",
        "Use crisp monospace labels, tabular readouts, and tactile segmented hardware switches",
        "Bundle self-hosted .woff2 technical mono and grotesk fonts (no external CDN fonts)",
        "Ensure warm amber cues and parchment ink sustain >= 4.5:1 contrast across both themes",
      ],
    },
    {
      id: "technical-blueprint",
      title: "Architectural Blueprint",
      note: "IBM Plex Mono · Instrument Sans · JetBrains Mono",
      pairingSubtitle: "IBM Plex Mono · Instrument Sans · JetBrains Mono",
      typographyVoiceLabel: "Drafting Mono + Sans",
      typographyVoice: "technical-mono",
      craftRule:
        "Drafting-grade structural grid with crisp 1px hairlines, coordinate labels, and cyan focal lines.",
      layoutRhythm: "swiss-grid",
      surfaceMaterial: "hairline-flat",
      defaultTheme: "dark",
      paletteHexes: ["#0E1726", "#142238", "#E6F0FF", "#38BDF8"],
      typography: "IBM Plex Mono / Instrument Sans / JetBrains Mono (Drafting Mono + Sans)",
      moodSummary:
        "Drafting-grade architectural blueprint grid with hairline precision and cyan focal callouts.",
      styleRules: [
        "Drafting-grade structural grid with crisp 1px hairlines, coordinate labels, and cyan focal lines",
        "Keep elevations flat and architectural with zero soft blur shadows or rounded pill clutter",
        "Bundle self-hosted .woff2 drafting mono and sans fonts with aligned tabular columns",
        "Verify >= 4.5:1 contrast for blueprint labels in both Dark navy and Light drafting modes",
      ],
    },
    {
      id: "warm-atelier",
      title: "Warm Atelier",
      note: "Fraunces · Plus Jakarta Sans · IBM Plex Mono",
      pairingSubtitle: "Fraunces · Plus Jakarta Sans · IBM Plex Mono",
      typographyVoiceLabel: "Atelier Serif + Sans",
      typographyVoice: "editorial-serif-sans",
      craftRule:
        "Tactile parchment elevation, espresso ink contrast, and deep botanical green primary actions.",
      layoutRhythm: "tactile-bento",
      surfaceMaterial: "layered-paper",
      defaultTheme: "light",
      paletteHexes: ["#F7F2EA", "#FFFDF9", "#1E1915", "#1B5E4A"],
      typography: "Fraunces / Plus Jakarta Sans / IBM Plex Mono (Atelier Serif + Sans)",
      moodSummary:
        "Tactile atelier parchment surfaces paired with deep espresso ink and botanical forest accent.",
      styleRules: [
        "Tactile parchment elevation, espresso ink contrast, and deep botanical green primary actions",
        "Pair warm cream canvas and layered paper cards with quiet secondary controls",
        "Bundle self-hosted .woff2 display serif and geometric sans with generous breathing room",
        "Ensure crisp >= 4.5:1 contrast for body copy, muted metadata, and interactive states",
      ],
    },
  ];

  const DS_ARCHETYPE_PRESETS = DS_MOOD_PRESETS;

  const DS_LEGACY_ARCHETYPE_MAP = {
    "crisp-light-editorial": "editorial-print",
    "warm-club-brand-shop": "warm-atelier",
    "bold-industrial": "swiss-hardware",
    "minimal-consumer-app": "japanese-minimal",
    "playful-retro": "neo-brutalist-poster",
    "dark-studio": "obsidian-instrument",
  };

  function getDesignPresetById(id) {
    const raw = String(id || "").trim().toLowerCase();
    const mapped = DS_LEGACY_ARCHETYPE_MAP[raw] || raw;
    for (const preset of DS_MOOD_PRESETS) {
      if (preset.id === mapped || preset.title.toLowerCase() === raw) {
        return preset;
      }
    }
    for (const preset of DS_MOOD_PRESETS) {
      if (preset.id === DS_DEFAULT_ARCHETYPE_ID) {
        return preset;
      }
    }
    return DS_MOOD_PRESETS[0];
  }

  function formatDesignModeLabel(mode, defaultTheme) {
    const normalizedMode = String(mode || "pragmatic").toLowerCase();
    const normalizedTheme = String(defaultTheme || "dark").toLowerCase() === "light" ? "Light" : "Dark";
    if (normalizedMode === "custom") {
      return `Custom · ${normalizedTheme}`;
    }
    return `Pragmatic · ${normalizedTheme}`;
  }

  function applyDesignModeChip(chipEl, mode, defaultTheme) {
    if (!chipEl) {
      return;
    }
    const normalizedMode = String(mode || "pragmatic").toLowerCase();
    const normalizedTheme = String(defaultTheme || "dark").toLowerCase() === "light" ? "light" : "dark";
    chipEl.textContent = formatDesignModeLabel(normalizedMode, normalizedTheme);
    chipEl.className = "ds-mode-chip";
    if (normalizedMode === "custom") {
      chipEl.classList.add("is-custom");
    } else if (normalizedTheme === "light") {
      chipEl.classList.add("is-pragmatic-light");
    } else {
      chipEl.classList.add("is-pragmatic");
    }
  }

  function findDesignDirectChildByClass(parent, className) {
    if (!parent || !parent.children) {
      return null;
    }
    const children = Array.from(parent.children);
    for (const child of children) {
      if (child && child.classList && child.classList.contains(className)) {
        return child;
      }
    }
    return null;
  }

  function findWorkspaceProjectRecord(projectName) {
    const projects =
      state.latestWorkspaces && Array.isArray(state.latestWorkspaces.projects)
        ? state.latestWorkspaces.projects
        : [];
    for (const proj of projects) {
      if (proj && proj.name === projectName) {
        return proj;
      }
    }
    return null;
  }
