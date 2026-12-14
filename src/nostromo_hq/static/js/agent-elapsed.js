  function agentStatusBadgeMeta(agent) {
    if (!agent || typeof agent !== "object") {
      return { label: "Idle", variant: "neutral", isLive: false, title: "" };
    }
    if (agent.is_running) {
      const activeCrews = Array.isArray(agent.active_crews)
        ? agent.active_crews.filter(
          (item) =>
            item &&
            typeof item === "object" &&
            typeof item.ticket_key === "string" &&
            item.ticket_key.trim().length > 0
        )
        : [];
      if (activeCrews.length >= 2) {
        const title = activeCrews
          .map((crew) => {
            const rawStage = crew.stage && String(crew.stage).trim();
            const stageLabel =
              rawStage && rawStage.toUpperCase() === "RESEARCH" ? "Research" : rawStage;
            return [
              crew.crew_id && String(crew.crew_id).trim(),
              String(crew.ticket_key).trim(),
              stageLabel,
            ]
              .filter(Boolean)
              .join(" · ");
          })
          .filter(Boolean)
          .join("\n");
        return {
          label: `${activeCrews.length} Running`,
          variant: "info",
          isLive: true,
          title,
        };
      }

      const soleCrew = activeCrews.length === 1 ? activeCrews[0] : null;
      const activeStage = (soleCrew && soleCrew.stage) || agent.active_stage;
      const normalizedActiveStage =
        typeof activeStage === "string" ? activeStage.trim().toUpperCase() : "";
      const activeTicketKey = (soleCrew && soleCrew.ticket_key) || agent.active_ticket_key;
      const activeCrewId =
        soleCrew && soleCrew.crew_id ? String(soleCrew.crew_id).trim() : "";

      let label = activeCrewId || "Running";
      if (soleCrew && soleCrew.cycle !== null && soleCrew.cycle !== undefined) {
        label = activeCrewId ? `${activeCrewId} · C${soleCrew.cycle}` : `Running · C${soleCrew.cycle}`;
      } else if (agent.active_cycle !== null && agent.active_cycle !== undefined) {
        label = activeCrewId ? `${activeCrewId} · C${agent.active_cycle}` : `Running · C${agent.active_cycle}`;
      } else if (normalizedActiveStage === "RESEARCH") {
        label = activeCrewId ? `${activeCrewId} · Research` : "Running · Research";
      } else if (normalizedActiveStage === "BOSS-PLAN") {
        label = activeCrewId ? `${activeCrewId} · Plan` : "Running · Plan";
      } else if (normalizedActiveStage === "BOSS-SHIP") {
        label = activeCrewId ? `${activeCrewId} · Ship` : "Running · Ship";
      } else if (normalizedActiveStage === "UI-DESIGNER") {
        label = activeCrewId ? `${activeCrewId} · Design` : "Running · Design";
      }
      const displayStage = normalizedActiveStage === "RESEARCH" ? "Research" : activeStage;
      const title = [activeCrewId, activeTicketKey, displayStage].filter(Boolean).join(" · ");
      return { label, variant: "info", isLive: true, title };
    }
    const runs = Array.isArray(agent.runs) ? agent.runs.filter(Boolean) : [];
    const fallbackRun =
      runs[0] || (agent.latest_run && typeof agent.latest_run === "object" ? agent.latest_run : null);
    const resolvedStatus = agent.latest_status || (fallbackRun ? fallbackRun.status : null);
    if (resolvedStatus) {
      return {
        label: String(resolvedStatus).toUpperCase(),
        variant: runStatusBadgeVariant(resolvedStatus),
        isLive: false,
        title: "",
      };
    }
    return { label: "Idle", variant: "neutral", isLive: false, title: "" };
  }

  const AGENT_REPORT_LABELS = Object.freeze({
    boss: "Spec",
    "ui-designer": "Design",
    dev: "Dev Handoff",
    qa: "QA Report",
    "ui-grader": "UI Grade",
  });

  function getAgentActiveView(role) {
    return state.agentActiveView && state.agentActiveView[role] === "history"
      ? "history"
      : "report";
  }

  function getAgentReportLabel(agent) {
    const role = agent && typeof agent.role === "string" ? agent.role : "";
    if (Object.prototype.hasOwnProperty.call(AGENT_REPORT_LABELS, role)) {
      return AGENT_REPORT_LABELS[role];
    }
    return (agent && agent.artifact_filename) || "Report";
  }

  function formatAgentLiveContext(agent, activeCount) {
    const activeCrews =
      agent && Array.isArray(agent.active_crews)
        ? agent.active_crews.filter(
          (item) =>
            item &&
            typeof item === "object" &&
            typeof item.ticket_key === "string" &&
            item.ticket_key.trim().length > 0
        )
        : [];
    if (activeCrews.length >= 2) {
      const crewItems = activeCrews
        .map((crew) => {
          let stageToken = "";
          const stageUpper =
            typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
          if (crew.cycle !== null && crew.cycle !== undefined) {
            stageToken = `C${crew.cycle}`;
          } else if (stageUpper === "RESEARCH") {
            stageToken = "Research";
          } else if (stageUpper === "BOSS-PLAN") {
            stageToken = "Plan";
          } else if (stageUpper === "BOSS-SHIP") {
            stageToken = "Ship";
          } else if (stageUpper === "UI-DESIGNER") {
            stageToken = "Design";
          } else if (crew.stage) {
            stageToken = String(crew.stage).trim();
          }
          return [
            crew.crew_id && String(crew.crew_id).trim(),
            String(crew.ticket_key).trim(),
            stageToken,
          ]
            .filter(Boolean)
            .join(" · ");
        })
        .filter(Boolean);
      if (activeCount > 0) {
        crewItems.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
      }
      return crewItems.join(" | ");
    }

    const parts = [];
    if (activeCrews.length === 1) {
      const sole = activeCrews[0];
      if (sole.crew_id && String(sole.crew_id).trim()) {
        parts.push(String(sole.crew_id).trim());
      }
      parts.push(String(sole.ticket_key).trim());
      const soleStage = sole.stage || agent.active_stage;
      if (soleStage) {
        parts.push(
          String(soleStage).trim().toUpperCase() === "RESEARCH"
            ? "Research"
            : String(soleStage)
        );
      }
    } else {
      if (agent && agent.active_ticket_key) {
        parts.push(String(agent.active_ticket_key));
      }
      if (agent && agent.active_stage) {
        parts.push(
          String(agent.active_stage).trim().toUpperCase() === "RESEARCH"
            ? "Research"
            : String(agent.active_stage)
        );
      }
    }
    if (activeCount > 0) {
      parts.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
    }
    return parts.join(" · ");
  }

  function getArtifactPreviewMode(role) {
    return state.artifactPreviewMode[role] === "raw" ? "raw" : "rendered";
  }

  function nonEmptyString(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function formatElapsedFromIso(isoString, nowMs = Date.now()) {
    const startedMs = parseStrictIsoTimestampMs(isoString);
    if (startedMs === null || !Number.isFinite(nowMs)) {
      return "—";
    }
    const elapsedSeconds = Math.max(0, Math.floor((nowMs - startedMs) / 1000));
    return formatDuration(elapsedSeconds);
  }

  function resolvePositiveInt(value) {
    return typeof value === "number" && Number.isInteger(value) && value >= 1 ? value : null;
  }

  function findCrewRunInStateForActiveCrew(crew) {
    const runs =
      state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const targetKey =
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(crew && crew.ticket_key)
        : nonEmptyString(crew && crew.ticket_key).toUpperCase();
    if (!targetKey) {
      return null;
    }
    const keyOf = (item) =>
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(item && item.ticket_key)
        : nonEmptyString(item && item.ticket_key).toUpperCase();
    return (
      runs.find((run) => run && run.status === "running" && keyOf(run) === targetKey) ||
      runs.find((run) => run && keyOf(run) === targetKey) ||
      null
    );
  }

  function resolveAgentRunningStartedAt(crew, matchedRun) {
    const candidates = [
      crew && crew.started_at,
      crew && crew.stage_started_at,
      matchedRun && matchedRun.started_at,
      matchedRun && matchedRun.stage_started_at,
    ];
    for (const candidate of candidates) {
      if (typeof candidate === "string" && parseStrictIsoTimestampMs(candidate) !== null) {
        return candidate.trim();
      }
    }
    return null;
  }

  function formatAgentRunningStageLabel(role, crew) {
    const normalizedRole = String(role || "").trim().toLowerCase();
    const rawStage =
      crew && typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
    const cycle = resolvePositiveInt(crew && crew.cycle);
    const maxCycles = resolvePositiveInt(crew && crew.max_cycles);
    const cycleSuffix =
      cycle !== null ? (maxCycles !== null ? ` · C${cycle}/${maxCycles}` : ` · C${cycle}`) : "";

    if (normalizedRole === "boss") {
      if (rawStage === "RESEARCH") {
        return "Boss · Research";
      }
      if (rawStage === "BOSS-PLAN") {
        return "Boss · Plan";
      }
      if (rawStage === "BOSS-SHIP") {
        return "Boss · Ship";
      }
      return "Boss";
    }
    if (normalizedRole === "ui-designer") {
      return "UI-Designer";
    }
    if (normalizedRole === "dev") {
      return `Dev${cycleSuffix}`;
    }
    if (normalizedRole === "qa") {
      return `QA${cycleSuffix}`;
    }
    if (normalizedRole === "ui-grader") {
      return `UI-Grader${cycleSuffix}`;
    }
    return "Active";
  }

  function getMountedAgentElapsedNodes() {
    const found = [];
    const seen = new Set();
    const collectFromRoot = (root) => {
      if (!root || typeof root.querySelectorAll !== "function") {
        return;
      }
      const nodes = root.querySelectorAll(".agent-running-elapsed");
      if (!nodes) {
        return;
      }
      for (const node of Array.from(nodes)) {
        if (!node || seen.has(node) || typeof node.getAttribute !== "function") {
          continue;
        }
        const iso = node.getAttribute("data-started-at");
        if (parseStrictIsoTimestampMs(iso) !== null) {
          seen.add(node);
          found.push(node);
        }
      }
    };
    if (els.agentContainers) {
      for (const container of Object.values(els.agentContainers)) {
        collectFromRoot(container);
      }
    }
    if (found.length === 0 && typeof document.querySelectorAll === "function") {
      collectFromRoot(document);
    }
    return found;
  }

  function stopAgentElapsedTicker() {
    if (state.agentElapsedTimerId !== null) {
      if (typeof window.clearInterval === "function") {
        window.clearInterval(state.agentElapsedTimerId);
      }
      state.agentElapsedTimerId = null;
    }
  }

  function tickAgentRunningElapsed() {
    const nodes = getMountedAgentElapsedNodes();
    if (nodes.length === 0) {
      stopAgentElapsedTicker();
      return;
    }
    const nowMs = Date.now();
    for (const node of nodes) {
      const iso = node.getAttribute("data-started-at");
      const nextText = formatElapsedFromIso(iso, nowMs);
      if (node.textContent !== nextText) {
        node.textContent = nextText;
      }
    }
  }

  function syncAgentElapsedTicker() {
    const nodes = getMountedAgentElapsedNodes();
    if (nodes.length === 0) {
      stopAgentElapsedTicker();
      return;
    }
    tickAgentRunningElapsed();
    if (state.agentElapsedTimerId === null && typeof window.setInterval === "function") {
      state.agentElapsedTimerId = window.setInterval(tickAgentRunningElapsed, 1000);
    }
  }

