  function isCompletedPipelineEntry(entry) {
    return entry.status === "passed" || entry.status === "completed";
  }

  function pipelineFailureLabel(exitCode, fallback) {
    return exitCode == null ? fallback : `Exit ${exitCode}`;
  }

  function resolveStandardPipelineStep(entry, spec, isRunActive) {
    const { key, title, active, passed = "Done", failed = "Failed", skipWithoutEntry } = spec;
    const step = { key, title, state: "pending", sub: "Pending", entries: entry ? [entry] : [] };
    if (entry?.status === "running" && isRunActive) {
      return { ...step, state: "active", sub: active };
    }
    if (entry?.status === "failed") {
      return { ...step, state: "failed", sub: pipelineFailureLabel(entry.exit_code, failed) };
    }
    if (entry && isCompletedPipelineEntry(entry)) {
      return { ...step, state: "passed", sub: passed };
    }
    if (key === "design" && (entry ? entry.status === "skipped" : skipWithoutEntry)) {
      return { ...step, state: "skipped", sub: "Skipped" };
    }
    return step;
  }

  function computeResearchPipelineSteps(ticketRun, history, isRunActive) {
    let researchEntry = null;
    for (let i = history.length - 1; i >= 0; i -= 1) {
      const item = history[i];
      if (
        item &&
        ((typeof item.stage === "string" && item.stage.trim().toUpperCase() === "RESEARCH") ||
          item.step === "boss")
      ) {
        researchEntry = item;
        break;
      }
    }
    const researchEntries = researchEntry ? [researchEntry] : [];
    const researchStep = {
      key: "research",
      title: "Research",
      state: "pending",
      sub: "Pending",
      entries: researchEntries,
    };
    const reportStep = {
      key: "report",
      title: "Report",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (isRunActive) {
      researchStep.state = "active";
      researchStep.sub = "read-only";
    } else if (
      ticketRun.status === "succeeded" ||
      (ticketRun.status !== "failed" && researchEntry && isCompletedPipelineEntry(researchEntry))
    ) {
      researchStep.state = "passed";
      researchStep.sub = "Done";
      reportStep.state = "passed";
      reportStep.sub = "Attached";
    } else if (
      ticketRun.status === "failed" ||
      (researchEntry && researchEntry.status === "failed")
    ) {
      const resolvedExit = researchEntry?.exit_code ?? ticketRun.exit_code;
      researchStep.state = "failed";
      researchStep.sub = pipelineFailureLabel(resolvedExit, "Failed");
      reportStep.state = "skipped";
      reportStep.sub = "Skipped";
    }
    return [researchStep, reportStep];
  }

  function computeVerifyPipelineStep(history, ticketRun, isRunActive) {
    const verifyEntries = history.filter((item) => item.step === "verify");
    const step = { key: "verify", title: "QA/UI", state: "pending", sub: "Pending", entries: [] };
    if (verifyEntries.length === 0) {
      return step;
    }

    let latestCycle = verifyEntries[verifyEntries.length - 1].cycle;
    for (const item of verifyEntries) {
      if (item.cycle != null && (latestCycle == null || item.cycle > latestCycle)) {
        latestCycle = item.cycle;
      }
    }
    step.entries = verifyEntries.filter((item) => item.cycle === latestCycle);
    const cycleLabel = latestCycle == null ? "C1" : `C${latestCycle}`;
    const runningEntries = isRunActive
      ? step.entries.filter((item) => item.status === "running")
      : [];
    if (runningEntries.length > 0) {
      const qaActive = runningEntries.some((item) => item.role === "qa");
      const uiActive = runningEntries.some((item) => item.role === "ui-grader");
      const roleLabel = qaActive ? (uiActive ? "QA+UI" : "QA") : "UI";
      return { ...step, state: "active", sub: `${roleLabel} · ${cycleLabel}` };
    }
    if (step.entries.some((item) => item.verdict === "fail" || item.status === "failed")) {
      return { ...step, state: "failed", sub: `${cycleLabel} fail` };
    }
    if (
      step.entries.every(
        (item) =>
          item.status === "passed" ||
          (item.status === "completed" && ticketRun && ticketRun.status === "succeeded")
      )
    ) {
      return { ...step, state: "passed", sub: `${cycleLabel} pass` };
    }
    if (step.entries.some((item) => item.status === "completed")) {
      return isRunActive
        ? { ...step, state: "active", sub: `${cycleLabel}…` }
        : { ...step, state: "failed", sub: `${cycleLabel} fail` };
    }
    return step;
  }

  function computeCrewPipelineSteps(ticketRun) {
    const history =
      ticketRun && Array.isArray(ticketRun.stage_history) ? ticketRun.stage_history : [];
    const maxCycles = (ticketRun && ticketRun.max_cycles) || 3;
    const isRunActive = Boolean(ticketRun && ticketRun.status === "running");

    if (ticketRun && isResearchRun(ticketRun)) {
      return computeResearchPipelineSteps(ticketRun, history, isRunActive);
    }

    const latestByStep = (stepName) => {
      for (let i = history.length - 1; i >= 0; i -= 1) {
        if (history[i].step === stepName) {
          return history[i];
        }
      }
      return null;
    };

    const bossStep = resolveStandardPipelineStep(
      latestByStep("boss"),
      { key: "boss", title: "Boss", active: "Plan" },
      isRunActive
    );
    const designEntry = latestByStep("design");
    const progressedPastDesign = history.some(
      (item) => item.step === "dev" || item.step === "verify" || item.step === "ship"
    );
    const designStep = resolveStandardPipelineStep(
      designEntry,
      {
        key: "design",
        title: "Design",
        active: "Active",
        skipWithoutEntry: (ticketRun && ticketRun.skip_ui) || progressedPastDesign,
      },
      isRunActive
    );
    const devEntry = latestByStep("dev");
    const cycle = devEntry?.cycle;
    const cycleLabel = cycle == null ? "C1" : `C${cycle}`;
    const devStep = resolveStandardPipelineStep(
      devEntry,
      {
        key: "dev",
        title: "Dev",
        active: cycle == null ? "Active" : `${cycleLabel}/${maxCycles}`,
        failed: `${cycleLabel} fail`,
        passed: `${cycleLabel} ok`,
      },
      isRunActive
    );
    const verifyStep = computeVerifyPipelineStep(history, ticketRun, isRunActive);
    const shipStep = resolveStandardPipelineStep(
      latestByStep("ship"),
      { key: "ship", title: "Ship", active: "Ship", passed: "Shipped" },
      isRunActive
    );

    return [bossStep, designStep, devStep, verifyStep, shipStep];
  }

  const STEPPER_STATE_GLYPHS = {
    pending: "○",
    active: "●",
    passed: "✓",
    failed: "✕",
    skipped: "–",
  };

  const WORKFLOW_MAX_EXPLICIT_CYCLE = 20;
  const WORKFLOW_TOOLTIP_MAX_CHARS = 240;
  const WORKFLOW_TERMINAL_STATUS_CHANGE_RE =
    /\bto\s+`?(?:done|blocked)`?\b|(?:->|→)\s*`?(?:done|blocked)`?\b/i;

  function createWorkflowSvgEl(tag, attrs = {}) {
    const node =
      typeof document.createElementNS === "function"
        ? document.createElementNS(SVG_NS, tag)
        : document.createElement(tag);
    for (const [key, val] of Object.entries(attrs)) {
      if (val !== null && val !== undefined && typeof node.setAttribute === "function") {
        node.setAttribute(key, String(val));
      }
    }
    return node;
  }

  function isDesignArtifactEntry(entry) {
    if (!entry || typeof entry !== "object") {
      return false;
    }
    const kind = String(entry.kind || "").trim().toLowerCase();
    if (kind !== "artifact") {
      return false;
    }
    const artifactPath = String(entry.artifact_path || "").trim().toLowerCase();
    if (artifactPath && /(?:^|[\\/])design\.md$/.test(artifactPath)) {
      return true;
    }
    const role = String(entry.role || "").trim().toLowerCase();
    if (role === "ui-designer") {
      return true;
    }
    const content = typeof entry.content === "string" ? entry.content : "";
    const firstNonEmpty = content
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map((line) => line.trim())
      .find(Boolean);
    return Boolean(firstNonEmpty && /^#\s*design\b/i.test(firstNonEmpty));
  }

  function getScopedWorkflowContextEntries(detail, reopenBoundary = null) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return [];
    }
    const boundary = reopenBoundary || findWorkflowReopenBoundary(detail);
    const scoped = [];
    for (let idx = boundary.index + 1; idx < detail.context.length; idx += 1) {
      const entry = detail.context[idx];
      if (entry && typeof entry === "object") {
        scoped.push({ entry, contextIndex: idx });
      }
    }
    return scoped;
  }

  function parseWorkflowCycleHint(content) {
    const parsed = parseReportCycleNumber(content);
    if (Number.isInteger(parsed) && parsed >= 1 && parsed <= WORKFLOW_MAX_EXPLICIT_CYCLE) {
      return parsed;
    }
    return null;
  }

  function sanitizeWorkflowTooltipSegment(raw, maxLen = 72) {
    const cleaned = String(raw || "")
      .replace(/[\u0000-\u001f\u007f]+/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= maxLen) {
      return cleaned;
    }
    return `${cleaned.slice(0, Math.max(1, maxLen - 1)).trimEnd()}…`;
  }

  function formatWorkflowTimestampSafe(rawTs) {
    const cleanTs = sanitizeWorkflowTooltipSegment(rawTs, 48);
    if (!cleanTs) {
      return "";
    }
    const parsed = new Date(cleanTs);
    if (Number.isNaN(parsed.getTime())) {
      return sanitizeWorkflowTooltipSegment(cleanTs, 36);
    }
    return sanitizeWorkflowTooltipSegment(formatTimestamp(cleanTs), 40);
  }

  function formatWorkflowNodeTooltip(node) {
    if (!node) {
      return "";
    }
    const line1 = sanitizeWorkflowTooltipSegment(`${node.fullLabel} — ${node.statusText}`, 68);
    const lines = [line1];
    const llmLine =
      node.runtime && typeof formatFullLlmTooltipLine === "function"
        ? sanitizeWorkflowTooltipSegment(formatFullLlmTooltipLine(node.runtime), 72)
        : "";
    if (llmLine) {
      lines.push(llmLine);
    }
    const tsText = formatWorkflowTimestampSafe(node.timestamp);
    if (tsText) {
      lines.push(tsText);
    }
    if (node.entryMeta) {
      lines.push("Click to inspect in Full Timeline");
    } else if (node.detailNote) {
      const note = sanitizeWorkflowTooltipSegment(node.detailNote, 56);
      if (note) {
        lines.push(note);
      }
    }
    const maxLines = llmLine ? 4 : 3;
    let joined = lines.slice(0, maxLines).join("\n");
    if (joined.length > WORKFLOW_TOOLTIP_MAX_CHARS) {
      joined = `${joined.slice(0, WORKFLOW_TOOLTIP_MAX_CHARS - 1).trimEnd()}…`;
    }
    return joined;
  }

