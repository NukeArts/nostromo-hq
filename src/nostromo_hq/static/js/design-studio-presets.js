  /* ========================================================================
     Project Design Studio Wizard (TKT-0055)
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

  const DS_MOOD_PRESETS = [
    {
      id: "crisp-light-editorial",
      title: "Crisp Light Editorial",
      note: "Airy off-white surfaces, sharp serif headlines, terracotta accent.",
      defaultTheme: "light",
      paletteHexes: ["#FAFAF8", "#FFFFFF", "#171717", "#B84A27"],
      typography: "Newsreader / Inter (sharp serif headlines, clean sans body)",
      moodSummary:
        "Airy off-white editorial surface with high-contrast ink and warm vermilion accent.",
      styleRules: [
        "Generous whitespace with crisp 1px hairlines and minimal drop shadows",
        "Reserve terracotta accent strictly for primary actions and active indicators",
        "Use editorial serif for display headings and 15px readable sans for body copy",
        "Keep WCAG AA >= 4.5:1 contrast across all text, badges, and controls",
      ],
    },
    {
      id: "warm-club-brand-shop",
      title: "Warm Club / Brand Shop",
      note: "Tactile cream parchment, deep espresso ink, heritage forest green.",
      defaultTheme: "light",
      paletteHexes: ["#F7F2EA", "#FFFDF9", "#1E1915", "#1F5E4B"],
      typography: "Fraunces / Plus Jakarta Sans (warm expressive serif + geometric sans)",
      moodSummary:
        "Tactile cream parchment surfaces paired with deep espresso ink and forest green.",
      styleRules: [
        "Lead with warm cream canvas and soft paper cards with subtle warm borders",
        "Pair deep forest green primary CTAs with quiet cream secondary controls",
        "Keep card corners gently rounded (10px panel / 6px controls) and never crowded",
        "Ensure crisp >= 4.5:1 contrast for body copy and muted captions",
      ],
    },
    {
      id: "bold-industrial",
      title: "Bold Industrial",
      note: "Utilitarian graphite chassis, tabular mono, safety orange focal cues.",
      defaultTheme: "dark",
      paletteHexes: ["#111315", "#1A1E22", "#F2F4F7", "#E86A17"],
      typography: "Space Grotesk / JetBrains Mono (technical neo-grotesk + monospace)",
      moodSummary:
        "Utilitarian graphite chassis with high-visibility safety orange focal accents.",
      styleRules: [
        "Structure layouts with disciplined grid lines and tabular monospace numerals",
        "Keep radii tight and machined (6px panels, 4px controls) with uniform strokes",
        "Limit high-visibility orange strictly to one primary CTA and active focus state",
        "Maintain clear luminance separation between canvas, cards, and interactive borders",
      ],
    },
    {
      id: "minimal-consumer-app",
      title: "Minimal Consumer App",
      note: "Calm neutral cards, quiet chrome, single confident cobalt CTA.",
      defaultTheme: "light",
      paletteHexes: ["#F6F8FB", "#FFFFFF", "#111827", "#2563EB"],
      typography: "Inter / Inter (clean humanist sans with clear weight hierarchy)",
      moodSummary:
        "Calm, focused consumer interface with bright neutral cards and confident blue accent.",
      styleRules: [
        "Surface only 3-5 highest-signal actions per screen using progressive disclosure",
        "Use soft neutral elevation and subtle borders instead of heavy visual chrome",
        "Keep interactive tap targets >= 36px with obvious hover and keyboard focus rings",
        "Use a single cobalt accent for primary actions and keep secondary buttons quiet",
      ],
    },
    {
      id: "playful-retro",
      title: "Playful / Retro",
      note: "Sunlit cream canvas, crisp ink outlines, punchy berry accent.",
      defaultTheme: "light",
      paletteHexes: ["#FFF9EC", "#FFFFFF", "#1E1B2E", "#D9386B"],
      typography: "Outfit / DM Sans (friendly geometric display + crisp body sans)",
      moodSummary:
        "Cheerful sunlit cream canvas with bold ink outlines and punchy berry accents.",
      styleRules: [
        "Use tactile crisp borders and subtle offset depth without cluttering readability",
        "Balance playful berry highlights with calm neutral reading surfaces",
        "Keep badge counts disciplined (<= 3 chips per card) with matching rounded corners",
        "Preserve WCAG AA >= 4.5:1 contrast on all buttons, pills, and form inputs",
      ],
    },
    {
      id: "dark-studio",
      title: "Dark Studio",
      note: "Deep obsidian creative canvas, slate elevation, electric iris accent.",
      defaultTheme: "dark",
      paletteHexes: ["#0D0F14", "#161A22", "#F1F5F9", "#7C6AF6"],
      typography: "Sora / Inter (refined modern sans with crisp low-glare dark hierarchy)",
      moodSummary:
        "Deep obsidian studio canvas with subtle slate elevation and electric iris accent.",
      styleRules: [
        "Layer obsidian canvas, charcoal panels, and fine borders to avoid muddy dark surfaces",
        "Use iris violet sparingly for primary CTA and active highlights",
        "Keep primary text crisp off-white (#F1F5F9) and secondary text >= 4.5:1 readable",
        "Keep all dialogs viewport-bounded with clean internal scroll and zero overflow",
      ],
    },
  ];

  function getDesignPresetById(id) {
    for (const preset of DS_MOOD_PRESETS) {
      if (preset.id === id) {
        return preset;
      }
    }
    return DS_MOOD_PRESETS[DS_MOOD_PRESETS.length - 1];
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

