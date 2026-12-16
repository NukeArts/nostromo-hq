  /* Shared compact LLM model + effort formatting & provider dot helpers (TKT-0340) */

  const LLM_EFFORT_COMPACT_MAP = Object.assign(Object.create(null), {
    minimal: "min",
    min: "min",
    low: "low",
    medium: "med",
    med: "med",
    high: "high",
    xhigh: "xhigh",
  });

  const LLM_MODEL_EFFORT_SUFFIX_RE = /-(minimal|xhigh|medium|high|low)$/i;

  function detectLlmProvider(model, engine) {
    const m = typeof model === "string" ? model.trim().toLowerCase() : "";
    if (m) {
      if (
        m.includes("claude") ||
        m.includes("sonnet") ||
        m.includes("opus") ||
        m.includes("haiku")
      ) {
        return "claude";
      }
      if (
        m.includes("gemini") ||
        m.includes("neon") ||
        m.includes("hydrogen") ||
        m.includes("carbon") ||
        m.includes("flash")
      ) {
        return "gemini";
      }
      if (
        m.includes("gpt") ||
        m.includes("codex") ||
        m.includes("openai") ||
        /\bsol\b|\bluna\b|\bspark\b|-sol\b|-luna\b|-spark\b/.test(m) ||
        /^o[134](?:-|$)/.test(m)
      ) {
        return "codex";
      }
    }
    const e = typeof engine === "string" ? engine.trim().toLowerCase() : "";
    if (e === "codex" || e === "openai") return "codex";
    if (e === "claude" || e === "anthropic") return "claude";
    if (e === "agy" || e === "gemini" || e === "google") return "gemini";
    return "unknown";
  }

  function formatCompactEffort(rawEffort) {
    if (typeof rawEffort !== "string") return "";
    const norm = rawEffort.trim().toLowerCase();
    if (!norm) return "";
    return LLM_EFFORT_COMPACT_MAP[norm] || norm;
  }

  function shortenLlmModelName(rawModel) {
    if (typeof rawModel !== "string") return "";
    const cleaned = rawModel.trim();
    if (!cleaned) return "";
    const lower = cleaned.toLowerCase();
    if (lower === "null" || lower === "undefined" || lower === "none") return "";

    const geminiMatch = /^gemini-[\d.]+-([a-z0-9][a-z0-9.-]*)$/i.exec(lower);
    if (geminiMatch) return geminiMatch[1];

    const gptNamedMatch = /^gpt-[\d.]+-(?:codex-)?([a-z][a-z0-9.-]*)$/i.exec(lower);
    if (gptNamedMatch) return gptNamedMatch[1];

    const claudeMatch = /^claude-(sonnet|opus|haiku)(?:-[\d.]+)*$/i.exec(lower);
    if (claudeMatch) return claudeMatch[1];

    if (cleaned.length <= 16) return lower;
    return `${lower.slice(0, 15)}…`;
  }

  function formatCompactLlmInfo(rawModel, rawEffort, rawEngine) {
    const modelStr = typeof rawModel === "string" ? rawModel.trim() : "";
    const effortStr = typeof rawEffort === "string" ? rawEffort.trim().toLowerCase() : "";
    const engineStr = typeof rawEngine === "string" ? rawEngine.trim().toLowerCase() : "";

    let baseModel = modelStr;
    let embeddedEffort = "";
    if (baseModel) {
      const suffixMatch = LLM_MODEL_EFFORT_SUFFIX_RE.exec(baseModel);
      if (suffixMatch) {
        embeddedEffort = suffixMatch[1].toLowerCase();
        baseModel = baseModel.slice(0, suffixMatch.index);
      }
    }

    const resolvedEffort = effortStr || embeddedEffort;
    const shortModel = shortenLlmModelName(baseModel);
    const compactEffort = formatCompactEffort(resolvedEffort);
    const provider = detectLlmProvider(modelStr || baseModel, engineStr);

    let label = "";
    if (shortModel && compactEffort) {
      label = `${shortModel} · ${compactEffort}`;
    } else if (shortModel) {
      label = shortModel;
    } else if (engineStr) {
      const engName =
        engineStr === "codex" ? "codex" : engineStr === "agy" ? "agy" : engineStr;
      label = compactEffort ? `${engName} · ${compactEffort}` : engName;
    }

    if (!label) return null;
    return {
      shortModel,
      compactEffort,
      label,
      provider,
      rawEngine: engineStr || null,
      rawModel: modelStr || null,
      rawEffort: resolvedEffort || null,
    };
  }

  function formatFullLlmTooltipLine(runtime) {
    if (!runtime || typeof runtime !== "object") return "";
    const parts = [];
    const engine = typeof runtime.engine === "string" ? runtime.engine.trim() : "";
    const model = typeof runtime.model === "string" ? runtime.model.trim() : "";
    const effort = typeof runtime.effort === "string" ? runtime.effort.trim().toLowerCase() : "";
    if (engine) parts.push(engine);
    if (model) parts.push(model);
    if (effort && (!model || !model.toLowerCase().endsWith(`-${effort}`))) {
      parts.push(effort);
    }
    if (parts.length === 0) return "";
    return `LLM: ${parts.join(" · ")}`;
  }

  const WORKFLOW_KIND_TO_ROLE_KEYS = Object.assign(Object.create(null), {
    spec: ["boss", "boss-plan", "spec"],
    design: ["ui-designer", "design"],
    dev: ["dev"],
    qa: ["qa"],
    ui: ["ui-grader", "ui"],
    ship: ["boss", "boss-ship", "ship"],
  });

  function lookupActiveRoleRuntime(run, nodeKind) {
    if (!run || !run.active_role_runtimes || typeof run.active_role_runtimes !== "object") {
      return null;
    }
    const keys = WORKFLOW_KIND_TO_ROLE_KEYS[String(nodeKind || "").toLowerCase()] || [];
    const map = run.active_role_runtimes;
    const loweredEntries = Object.keys(map).map((k) => [k.trim().toLowerCase(), map[k]]);
    for (const candidate of keys) {
      for (const [k, val] of loweredEntries) {
        if (k === candidate && val && typeof val === "object") {
          if (val.model || val.engine) {
            return {
              engine: typeof val.engine === "string" ? val.engine.trim() || null : null,
              model: typeof val.model === "string" ? val.model.trim() || null : null,
              effort: typeof val.effort === "string" ? val.effort.trim() || null : null,
            };
          }
        }
      }
    }
    return null;
  }

  function resolveWorkflowNodeRuntime(run, nodeKind, cycleNum, nodeState) {
    if (!run || typeof run !== "object") return null;
    const timingEntry =
      typeof findStageTimingEntry === "function"
        ? findStageTimingEntry(run, nodeKind, cycleNum)
        : null;

    if (nodeState === "active" && run.status === "running") {
      const perRole = lookupActiveRoleRuntime(run, nodeKind);
      if (perRole) return perRole;
      if (timingEntry && (timingEntry.model || timingEntry.engine)) {
        return {
          engine: timingEntry.engine || null,
          model: timingEntry.model || null,
          effort: timingEntry.effort || null,
        };
      }
      if (run.active_model || run.active_engine) {
        return {
          engine: run.active_engine || null,
          model: run.active_model || null,
          effort: run.active_effort || null,
        };
      }
      return null;
    }

    if (
      (nodeState === "passed" || nodeState === "failed") &&
      timingEntry &&
      (timingEntry.model || timingEntry.engine)
    ) {
      return {
        engine: timingEntry.engine || null,
        model: timingEntry.model || null,
        effort: timingEntry.effort || null,
      };
    }

    return null;
  }

  function resolveLiveRunPrimaryRuntime(run) {
    if (!run || run.status !== "running") return null;
    if (run.active_model || run.active_engine) {
      return {
        engine: run.active_engine || null,
        model: run.active_model || null,
        effort: run.active_effort || null,
      };
    }
    if (run.active_role_runtimes && typeof run.active_role_runtimes === "object") {
      for (const val of Object.values(run.active_role_runtimes)) {
        if (val && typeof val === "object" && (val.model || val.engine)) {
          return {
            engine: val.engine || null,
            model: val.model || null,
            effort: val.effort || null,
          };
        }
      }
    }
    return null;
  }

  function buildLlmTagEl(runtime, { tagName = "span", className = "llm-chip", textClass = "llm-chip-text" } = {}) {
    if (!runtime) return null;
    const info = formatCompactLlmInfo(runtime.model, runtime.effort, runtime.engine);
    if (!info) return null;
    const wrap = el(tagName, `${className} mono`);
    wrap.setAttribute("data-provider", info.provider);
    const dot = el("span", `llm-prov-dot is-${info.provider}`);
    dot.setAttribute("aria-hidden", "true");
    wrap.appendChild(dot);
    wrap.appendChild(el("span", textClass, info.label));
    return wrap;
  }
