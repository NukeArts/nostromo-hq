  function computeCrewPipelineSteps(ticketRun) {
    const history =
      ticketRun && Array.isArray(ticketRun.stage_history) ? ticketRun.stage_history : [];
    const maxCycles = (ticketRun && ticketRun.max_cycles) || 3;
    const isRunActive = Boolean(ticketRun && ticketRun.status === "running");

    if (ticketRun && isResearchRun(ticketRun)) {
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
      } else if (ticketRun.status === "succeeded") {
        researchStep.state = "passed";
        researchStep.sub = "Done";
        reportStep.state = "passed";
        reportStep.sub = "Attached";
      } else if (
        ticketRun.status === "failed" ||
        (researchEntry && researchEntry.status === "failed")
      ) {
        const resolvedExit =
          researchEntry && researchEntry.exit_code !== null && researchEntry.exit_code !== undefined
            ? researchEntry.exit_code
            : ticketRun.exit_code;
        researchStep.state = "failed";
        researchStep.sub =
          resolvedExit !== null && resolvedExit !== undefined ? `Exit ${resolvedExit}` : "Failed";
        reportStep.state = "skipped";
        reportStep.sub = "Skipped";
      } else if (researchEntry && (researchEntry.status === "passed" || researchEntry.status === "completed")) {
        researchStep.state = "passed";
        researchStep.sub = "Done";
        reportStep.state = "passed";
        reportStep.sub = "Attached";
      }
      return [researchStep, reportStep];
    }

    const latestByStep = (stepName) => {
      for (let i = history.length - 1; i >= 0; i -= 1) {
        if (history[i].step === stepName) {
          return history[i];
        }
      }
      return null;
    };

    // 1. Boss (BOSS-PLAN)
    const bossEntry = latestByStep("boss");
    let bossStep = { key: "boss", title: "Boss", state: "pending", sub: "Pending", entries: [] };
    if (bossEntry) {
      bossStep.entries = [bossEntry];
      if (bossEntry.status === "running" && isRunActive) {
        bossStep.state = "active";
        bossStep.sub = "Plan";
      } else if (bossEntry.status === "failed") {
        bossStep.state = "failed";
        bossStep.sub =
          bossEntry.exit_code !== null && bossEntry.exit_code !== undefined
            ? `Exit ${bossEntry.exit_code}`
            : "Failed";
      } else if (bossEntry.status === "passed" || bossEntry.status === "completed") {
        bossStep.state = "passed";
        bossStep.sub = "Done";
      }
    }

    // 2. Design (UI-DESIGNER)
    const designEntry = latestByStep("design");
    const progressedPastDesign = history.some(
      (item) => item.step === "dev" || item.step === "verify" || item.step === "ship"
    );
    let designStep = {
      key: "design",
      title: "Design",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (designEntry) {
      designStep.entries = [designEntry];
      if (designEntry.status === "running" && isRunActive) {
        designStep.state = "active";
        designStep.sub = "Active";
      } else if (designEntry.status === "failed") {
        designStep.state = "failed";
        designStep.sub =
          designEntry.exit_code !== null && designEntry.exit_code !== undefined
            ? `Exit ${designEntry.exit_code}`
            : "Failed";
      } else if (designEntry.status === "passed" || designEntry.status === "completed") {
        designStep.state = "passed";
        designStep.sub = "Done";
      } else if (designEntry.status === "skipped") {
        designStep.state = "skipped";
        designStep.sub = "Skipped";
      }
    } else if ((ticketRun && ticketRun.skip_ui) || progressedPastDesign) {
      designStep.state = "skipped";
      designStep.sub = "Skipped";
    }

    // 3. Dev (latest DEV-C#)
    const devEntry = latestByStep("dev");
    let devStep = { key: "dev", title: "Dev", state: "pending", sub: "Pending", entries: [] };
    if (devEntry) {
      devStep.entries = [devEntry];
      const cLabel = devEntry.cycle !== null && devEntry.cycle !== undefined ? `C${devEntry.cycle}` : "C1";
      if (devEntry.status === "running" && isRunActive) {
        devStep.state = "active";
        devStep.sub =
          devEntry.cycle !== null && devEntry.cycle !== undefined
            ? `C${devEntry.cycle}/${maxCycles}`
            : "Active";
      } else if (devEntry.status === "failed") {
        devStep.state = "failed";
        devStep.sub =
          devEntry.exit_code !== null && devEntry.exit_code !== undefined
            ? `Exit ${devEntry.exit_code}`
            : `${cLabel} fail`;
      } else if (devEntry.status === "passed" || devEntry.status === "completed") {
        devStep.state = "passed";
        devStep.sub = `${cLabel} ok`;
      }
    }

    // 4. QA/UI (latest verify cycle)
    const verifyEntries = history.filter((item) => item.step === "verify");
    let verifyStep = {
      key: "verify",
      title: "QA/UI",
      state: "pending",
      sub: "Pending",
      entries: [],
    };
    if (verifyEntries.length > 0) {
      let latestCycle = verifyEntries[verifyEntries.length - 1].cycle;
      for (const item of verifyEntries) {
        if (item.cycle !== null && item.cycle !== undefined) {
          if (latestCycle === null || latestCycle === undefined || item.cycle > latestCycle) {
            latestCycle = item.cycle;
          }
        }
      }
      const latestVerifyEntries = verifyEntries.filter((item) => item.cycle === latestCycle);
      verifyStep.entries = latestVerifyEntries;
      const cTag = latestCycle !== null && latestCycle !== undefined ? `C${latestCycle}` : "C1";
      const runningVerify = isRunActive
        ? latestVerifyEntries.filter((item) => item.status === "running")
        : [];
      if (runningVerify.length > 0) {
        const qaActive = runningVerify.some((item) => item.role === "qa");
        const uiActive = runningVerify.some((item) => item.role === "ui-grader");
        verifyStep.state = "active";
        if (qaActive && uiActive) {
          verifyStep.sub = `QA+UI · ${cTag}`;
        } else if (qaActive) {
          verifyStep.sub = `QA · ${cTag}`;
        } else {
          verifyStep.sub = `UI · ${cTag}`;
        }
      } else if (
        latestVerifyEntries.some((item) => item.verdict === "fail" || item.status === "failed")
      ) {
        verifyStep.state = "failed";
        verifyStep.sub = `${cTag} fail`;
      } else if (
        latestVerifyEntries.every(
          (item) =>
            item.status === "passed" ||
            (item.status === "completed" && ticketRun && ticketRun.status === "succeeded")
        )
      ) {
        verifyStep.state = "passed";
        verifyStep.sub = `${cTag} pass`;
      } else if (latestVerifyEntries.some((item) => item.status === "completed")) {
        if (isRunActive) {
          verifyStep.state = "active";
          verifyStep.sub = `${cTag}…`;
        } else {
          verifyStep.state = "failed";
          verifyStep.sub = `${cTag} fail`;
        }
      }
    }

    // 5. Ship (BOSS-SHIP)
    const shipEntry = latestByStep("ship");
    let shipStep = { key: "ship", title: "Ship", state: "pending", sub: "Pending", entries: [] };
    if (shipEntry) {
      shipStep.entries = [shipEntry];
      if (shipEntry.status === "running" && isRunActive) {
        shipStep.state = "active";
        shipStep.sub = "Ship";
      } else if (shipEntry.status === "failed") {
        shipStep.state = "failed";
        shipStep.sub =
          shipEntry.exit_code !== null && shipEntry.exit_code !== undefined
            ? `Exit ${shipEntry.exit_code}`
            : "Failed";
      } else if (shipEntry.status === "passed" || shipEntry.status === "completed") {
        shipStep.state = "passed";
        shipStep.sub = "Shipped";
      }
    }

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
  const WORKFLOW_TOOLTIP_MAX_CHARS = 160;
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
    let joined = lines.slice(0, 3).join("\n");
    if (joined.length > WORKFLOW_TOOLTIP_MAX_CHARS) {
      joined = `${joined.slice(0, WORKFLOW_TOOLTIP_MAX_CHARS - 1).trimEnd()}…`;
    }
    return joined;
  }

