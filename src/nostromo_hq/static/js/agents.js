  function renderAgents(agentsPayload) {
    if (!agentsPayload || !Array.isArray(agentsPayload.agents)) {
      return;
    }
    state.latestAgents = agentsPayload;
    for (const agent of agentsPayload.agents) {
      renderAgentView(agent);
    }
    if (typeof syncAgentElapsedTicker === "function") {
      syncAgentElapsedTicker();
    }
  }

  function ticketStatusVariant(status) {
    const s = String(status || "").trim().toLowerCase();
    if (s === "done") return "ok";
    if (s === "blocked") return "danger";
    if (s === "in_progress" || s === "in_review") return "warn";
    if (s === "open") return "info";
    return "neutral";
  }

  const CREW_SOURCE_LABELS = Object.assign(Object.create(null), {
    autopilot: "Autopilot",
    ui: "Boss UI",
    cli: "CLI",
  });

  function formatCrewSourceLabel(source) {
    const key = source === null || source === undefined ? "" : String(source).trim().toLowerCase();
    return CREW_SOURCE_LABELS[key] || "CLI";
  }

  function normalizeTicketKey(ticketKey) {
    return typeof ticketKey === "string" ? ticketKey.trim().toUpperCase() : "";
  }

  function parseIsoTimestampMs(isoString) {
    if (typeof isoString !== "string" || !isoString.trim()) {
      return NaN;
    }
    const parsed = Date.parse(isoString);
    return Number.isFinite(parsed) ? parsed : NaN;
  }

  function crewSlotSortKey(crewId) {
    if (typeof crewId !== "string") {
      return 999;
    }
    const match = crewId.trim().match(/^crew\s+([1-9]\d*)$/i);
    return match ? Number(match[1]) : 999;
  }

  function getLiveCrewRuns() {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    return runs
      .filter((run) => run && run.status === "running")
      .sort((a, b) => {
        const slotDiff = crewSlotSortKey(a.crew_id) - crewSlotSortKey(b.crew_id);
        if (slotDiff !== 0) {
          return slotDiff;
        }
        const aStarted = typeof a.started_at === "string" ? a.started_at : "";
        const bStarted = typeof b.started_at === "string" ? b.started_at : "";
        return bStarted.localeCompare(aStarted);
      });
  }

  function getMaxConcurrentCrews() {
    const raw = state.latestCrew ? Number(state.latestCrew.max_concurrent_crews) : NaN;
    if (Number.isFinite(raw) && raw >= 1) {
      return raw;
    }
    const domRaw =
      els.overviewActiveCrewsGrid && typeof els.overviewActiveCrewsGrid.getAttribute === "function"
        ? Number(els.overviewActiveCrewsGrid.getAttribute("data-max-slots"))
        : NaN;
    return Number.isFinite(domRaw) && domRaw >= 1 ? domRaw : 2;
  }

  function crewRunMatchesTicket(run, ticketOrId, ticketKey = null) {
    if (!run || typeof run !== "object") {
      return false;
    }
    let targetId = ticketOrId;
    let targetKey = ticketKey;
    if (ticketOrId && typeof ticketOrId === "object") {
      targetId = ticketOrId.id;
      targetKey = ticketOrId.ticket_key;
    }
    const normRunKey = normalizeTicketKey(run.ticket_key);
    const normTargetKey = normalizeTicketKey(targetKey);
    if (normRunKey && normTargetKey) {
      return normRunKey === normTargetKey;
    }
    if (
      targetId !== null &&
      targetId !== undefined &&
      run.ticket_id !== null &&
      run.ticket_id !== undefined
    ) {
      return String(run.ticket_id) === String(targetId);
    }
    return false;
  }

  function findLatestCrewRunForTicket(ticketOrId, ticketKey = null) {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const runningMatch = runs.find(
      (run) => run && run.status === "running" && crewRunMatchesTicket(run, ticketOrId, ticketKey)
    );
    if (runningMatch) {
      return runningMatch;
    }
    return runs.find((run) => crewRunMatchesTicket(run, ticketOrId, ticketKey)) || null;
  }

  function isTicketStatusReopenable(status) {
    return REOPENABLE_TICKET_STATUSES.has(String(status || "").trim().toLowerCase());
  }

  function buildCrewRunFingerprint(run) {
    if (!run) {
      return "";
    }
    return [
      normalizeTicketKey(run.ticket_key),
      String(run.ticket_id ?? ""),
      String(run.started_at || ""),
      String(run.finished_at || ""),
      String(run.pid ?? ""),
      String(run.log_file || ""),
      String(run.crew_id || ""),
      String(run.exit_code ?? ""),
      String(run.failure_reason || ""),
      String(run.friction_summary || ""),
    ].join("|");
  }

  function clearReopenedSuppressionForRunningCrews(crewPayload) {
    const runs = crewPayload && Array.isArray(crewPayload.runs) ? crewPayload.runs : [];
    for (const run of runs) {
      if (!run || run.status !== "running") {
        continue;
      }
      if (run.ticket_id !== null && run.ticket_id !== undefined) {
        const key = String(run.ticket_id);
        delete state.bossReopenedSuppressedRuns[key];
        delete state.bossDismissedFrictionRuns[key];
      }
      const matchedTicket = findTicketInListForRun(run);
      if (matchedTicket && matchedTicket.id !== null && matchedTicket.id !== undefined) {
        const key = String(matchedTicket.id);
        delete state.bossReopenedSuppressedRuns[key];
        delete state.bossDismissedFrictionRuns[key];
      }
    }
  }

  function clearBossCrewNoticeTimer(ticketIdKey) {
    const key = String(ticketIdKey ?? "");
    if (!key) {
      return;
    }
    const timerId = state.bossCrewNoticeTimers[key];
    if (timerId !== undefined && timerId !== null) {
      const clearFn =
        typeof window.clearTimeout === "function" ? window.clearTimeout : clearTimeout;
      clearFn(timerId);
      delete state.bossCrewNoticeTimers[key];
    }
  }

  function clearBossCrewNotice(ticketIdKey) {
    const key = String(ticketIdKey ?? "");
    if (!key) {
      return;
    }
    clearBossCrewNoticeTimer(key);
    delete state.bossCrewNotices[key];
  }

  function clearTransientReopenNotices(exceptTicketIdKey = null) {
    const exceptKey =
      exceptTicketIdKey !== null && exceptTicketIdKey !== undefined
        ? String(exceptTicketIdKey)
        : null;
    for (const key of Object.keys(state.bossCrewNotices)) {
      if (exceptKey !== null && key === exceptKey) {
        continue;
      }
      const entry = state.bossCrewNotices[key];
      if (entry && entry.isTransientReopenNotice) {
        clearBossCrewNotice(key);
      }
    }
  }

  function setBossCrewNotice(ticketIdKey, entry, { autoDismissMs = 0 } = {}) {
    const key = String(ticketIdKey ?? "");
    if (!key) {
      return;
    }
    clearBossCrewNoticeTimer(key);
    if (!entry || !entry.message) {
      delete state.bossCrewNotices[key];
      return;
    }
    state.bossCrewNotices[key] = entry;
    if (autoDismissMs > 0) {
      const scheduleFn =
        typeof window.setTimeout === "function" ? window.setTimeout : setTimeout;
      state.bossCrewNoticeTimers[key] = scheduleFn(() => {
        delete state.bossCrewNoticeTimers[key];
        if (state.bossCrewNotices[key] === entry) {
          delete state.bossCrewNotices[key];
          if (
            state.selectedBossTicketDetail &&
            String(state.selectedBossTicketDetail.id) === key &&
            String(state.selectedBossTicketId) === key
          ) {
            syncBossCrewNotice(state.selectedBossTicketDetail);
          }
        }
      }, autoDismissMs);
    }
  }

  const WORKFLOW_REOPEN_BOUNDARY_RE =
    /\bfrom\s+`?(?:done|blocked)`?\s+to\s+`?(?:open|in[_ ]progress)`?\b|\b`?(?:done|blocked)`?\s*(?:->|→)\s*`?(?:open|in[_ ]progress)`?\b/i;

  function findWorkflowReopenBoundary(detail) {
    if (!detail || !Array.isArray(detail.context) || detail.context.length === 0) {
      return { index: -1, entry: null, timestampMs: Number.NaN };
    }
    for (let idx = detail.context.length - 1; idx >= 0; idx -= 1) {
      const entry = detail.context[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const kind = String(entry.kind || "").trim().toLowerCase();
      if (kind !== "status_change") {
        continue;
      }
      const content = typeof entry.content === "string" ? entry.content : "";
      if (WORKFLOW_REOPEN_BOUNDARY_RE.test(content)) {
        return {
          index: idx,
          entry,
          timestampMs: parseIsoTimestampMs(entry.created_at),
        };
      }
    }
    return { index: -1, entry: null, timestampMs: Number.NaN };
  }

  function isStalePreReopenRun(ticket, run, reopenBoundary = null) {
    if (!ticket || !run || run.status === "running") {
      return false;
    }
    const statusLower = String(ticket.status || "").trim().toLowerCase();
    if (statusLower === "open" && ticket.id !== null && ticket.id !== undefined) {
      const suppressed = state.bossReopenedSuppressedRuns[String(ticket.id)];
      if (
        suppressed &&
        suppressed.fingerprint &&
        buildCrewRunFingerprint(run) === suppressed.fingerprint
      ) {
        return true;
      }
    }
    const runTerminalTs = run.finished_at || run.updated_at || run.started_at;
    const runTerminalMs = parseIsoTimestampMs(runTerminalTs);
    const ticketUpdatedMs = parseIsoTimestampMs(ticket.updated_at);
    const boundary = reopenBoundary || findWorkflowReopenBoundary(ticket);
    if (boundary.index >= 0) {
      if (!Number.isFinite(runTerminalMs)) {
        return true;
      }
      if (Number.isFinite(boundary.timestampMs)) {
        if (runTerminalMs <= boundary.timestampMs) {
          return true;
        }
      } else if (
        (Number.isFinite(ticketUpdatedMs) && runTerminalMs <= ticketUpdatedMs) ||
        statusLower === "open"
      ) {
        return true;
      }
    }
    if (statusLower === "open") {
      if (Number.isFinite(ticketUpdatedMs) && Number.isFinite(runTerminalMs)) {
        if (ticketUpdatedMs > runTerminalMs) {
          return true;
        }
      }
    }
    return false;
  }

  function isStalePreReopenFailure(ticket, run) {
    if (!ticket || !run || run.status !== "failed") {
      return false;
    }
    if (String(ticket.status || "").trim().toLowerCase() !== "open") {
      return false;
    }
    return isStalePreReopenRun(ticket, run);
  }

  function getEffectiveTicketRun(ticket) {
    const rawRun = findLatestCrewRunForTicket(ticket);
    if (!rawRun) {
      return null;
    }
    if (isStalePreReopenRun(ticket, rawRun)) {
      return null;
    }
    return rawRun;
  }

  function findTicketInListForRun(run) {
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    if (!run) {
      return null;
    }
    const targetKey = normalizeTicketKey(run.ticket_key);
    if (targetKey) {
      const byKey = allTickets.find((t) => normalizeTicketKey(t.ticket_key) === targetKey);
      if (byKey) {
        return byKey;
      }
    }
    if (run.ticket_id !== null && run.ticket_id !== undefined) {
      return allTickets.find((t) => String(t.id) === String(run.ticket_id)) || null;
    }
    return null;
  }

  function pruneStaleLaunchNoticesForTicket(ticket) {
    if (!ticket || ticket.id === null || ticket.id === undefined) {
      return;
    }
    const key = String(ticket.id);
    const entry = state.bossCrewNotices[key];
    if (!entry || !entry.isLaunchNotice) {
      return;
    }
    const rawRun = findLatestCrewRunForTicket(ticket);
    const isTerminal = Boolean(rawRun && rawRun.status !== "running");
    const isReopenedIdle =
      String(ticket.status || "").trim().toLowerCase() === "open" &&
      (!rawRun || rawRun.status !== "running");
    if (isTerminal || isReopenedIdle) {
      clearBossCrewNotice(key);
    }
  }

  function pruneAllStaleLaunchNotices() {
    const allTickets =
      state.latestTickets && Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
    for (const ticket of allTickets) {
      pruneStaleLaunchNoticesForTicket(ticket);
    }
    if (state.selectedBossTicketDetail) {
      pruneStaleLaunchNoticesForTicket(state.selectedBossTicketDetail);
    }
    for (const ticketIdKey of Object.keys(state.bossCrewNotices)) {
      const entry = state.bossCrewNotices[ticketIdKey];
      if (!entry || !entry.isLaunchNotice) {
        continue;
      }
      const matchedRun = findLatestCrewRunForTicket(ticketIdKey, entry.ticketKey || null);
      if (matchedRun && matchedRun.status !== "running") {
        clearBossCrewNotice(ticketIdKey);
      }
    }
  }

  function isResearchProject(project) {
    return typeof project === "string" && project.trim().toLowerCase() === "research";
  }

  function isResearchRun(run) {
    if (!run || typeof run !== "object") {
      return false;
    }
    if (isResearchProject(run.project)) {
      return true;
    }
    const stage =
      typeof run.current_stage === "string" ? run.current_stage.trim().toUpperCase() : "";
    if (stage === "RESEARCH") {
      return true;
    }
    if (
      Array.isArray(run.stage_history) &&
      run.stage_history.some(
        (step) =>
          step &&
          typeof step.stage === "string" &&
          step.stage.trim().toUpperCase() === "RESEARCH"
      )
    ) {
      return true;
    }
    return false;
  }

  function inferRolesAndCycleFromStage(run) {
    const roles = Array.isArray(run && run.active_roles) ? run.active_roles.slice() : [];
    const stage = String((run && run.current_stage) || "").trim().toUpperCase();
    let cycle = run ? run.current_cycle : null;
    if (roles.length === 0 && stage) {
      if (stage.includes("QA-C")) {
        roles.push("qa");
      }
      if (stage.includes("UI-GRADER-C")) {
        roles.push("ui-grader");
      }
      if (stage.includes("DEV-C")) {
        roles.push("dev");
      }
      if (stage === "UI-DESIGNER") {
        roles.push("ui-designer");
      }
      if (stage === "BOSS-PLAN" || stage === "BOSS-SHIP" || stage === "RESEARCH") {
        roles.push("boss");
      }
    } else if (roles.length === 0 && isResearchRun(run)) {
      roles.push("boss");
    }
    if ((cycle === null || cycle === undefined) && stage) {
      const m = stage.match(/-C([1-9]\d*)\b/);
      if (m) {
        cycle = Number(m[1]);
      }
    }
    return { roles, stage, cycle };
  }

  function formatCrewLiveActorLabel(run) {
    if (!run || run.status !== "running") {
      return "Starting…";
    }
    const { roles, stage, cycle } = inferRolesAndCycleFromStage(run);
    if (stage === "RESEARCH" || isResearchRun(run)) {
      return "Research";
    }
    const maxCycles = run.max_cycles || 3;
    const cycleSuffix = cycle !== null && cycle !== undefined ? ` · C${cycle}/${maxCycles}` : "";

    const hasQa = roles.includes("qa");
    const hasUi = roles.includes("ui-grader");
    if (hasQa && hasUi) {
      return `QA + UI${cycleSuffix}`;
    }
    if (hasQa) {
      return `QA${cycleSuffix}`;
    }
    if (hasUi) {
      return `UI${cycleSuffix}`;
    }
    if (roles.includes("dev")) {
      return `Dev${cycleSuffix}`;
    }
    if (roles.includes("ui-designer")) {
      return "Design";
    }
    if (roles.includes("boss")) {
      if (stage === "BOSS-SHIP") {
        return "Boss · Ship";
      }
      if (stage === "BOSS-PLAN") {
        return "Boss · Plan";
      }
      return "Boss";
    }
    return "Starting…";
  }

  function formatCrewCompactStageLabel(run) {
    if (!run || run.status !== "running") {
      return "Running";
    }
    const { roles, stage, cycle } = inferRolesAndCycleFromStage(run);
    if (stage === "RESEARCH" || isResearchRun(run)) {
      return "Research";
    }
    const cSuffix = cycle !== null && cycle !== undefined ? ` C${cycle}` : "";
    const hasQa = roles.includes("qa");
    const hasUi = roles.includes("ui-grader");
    if (hasQa && hasUi) {
      return `QA+UI${cSuffix}`;
    }
    if (hasQa) {
      return `QA${cSuffix}`;
    }
    if (hasUi) {
      return `UI${cSuffix}`;
    }
    if (roles.includes("dev")) {
      return `Dev${cSuffix}`;
    }
    if (roles.includes("ui-designer")) {
      return "Design";
    }
    if (roles.includes("boss")) {
      if (stage === "BOSS-SHIP") {
        return "Boss Ship";
      }
      if (stage === "BOSS-PLAN") {
        return "Boss Plan";
      }
      return "Boss";
    }
    return "Starting…";
  }

  function formatTicketCardCrewBadgeLabel(run) {
    const slot = run && typeof run.crew_id === "string" ? run.crew_id.trim() : "";
    if (slot) {
      return `${slot} · ${formatCrewCompactStageLabel(run)}`;
    }
    return formatCrewLiveActorLabel(run);
  }

  function formatSelectedHeaderCrewBadgeLabel(run) {
    const stageLabel = formatCrewLiveActorLabel(run);
    const slot = run && typeof run.crew_id === "string" ? run.crew_id.trim() : "";
    return slot ? `${slot} · ${stageLabel}` : stageLabel;
  }

  function formatCrewEnvLabel(run) {
    if (!run) {
      return "";
    }
    if (isResearchRun(run)) {
      return "read-only";
    }
    const mode = run.worktree ? "worktree" : "direct";
    if (run.ui_port) {
      return `${mode} · :${run.ui_port}`;
    }
    return mode;
  }

  function formatCrewOriginPortMeta(run) {
    if (!run) {
      return "";
    }
    if (isResearchRun(run)) {
      return [formatCrewSourceLabel(run.source), "read-only"].filter(Boolean).join(" · ");
    }
    const parts = [
      formatCrewSourceLabel(run.source),
      run.ui_port ? `:${run.ui_port}` : null,
    ].filter(Boolean);
    return parts.join(" · ");
  }

  function formatCrewEffortLabel(effort, { compact = false } = {}) {
    if (!effort || typeof effort !== "string") return "";
    const norm = effort.trim().toLowerCase();
    if (!norm) return "";
    if (norm === "medium") return compact ? "med" : "Medium";
    if (norm === "low") return compact ? "low" : "Low";
    if (norm === "high") return compact ? "high" : "High";
    if (norm === "xhigh") return compact ? "xhigh" : "XHigh";
    return compact ? norm : norm.charAt(0).toUpperCase() + norm.slice(1);
  }

  function formatCrewFastTrackLabel(fastTrack, { compact = false } = {}) {
    if (!fastTrack || typeof fastTrack !== "string") return "";
    const norm = fastTrack.trim().toLowerCase();
    if (!norm) return "";
    if (norm === "full") return compact ? "" : "Full";
    if (norm === "fast_3" || norm === "fast-3") return compact ? "fast-3" : "Fast-3";
    if (norm === "fast_2" || norm === "fast-2") return compact ? "fast-2" : "Fast-2";
    return compact ? norm.replace(/_/g, "-") : norm.replace(/_/g, "-");
  }

  function formatCrewEngineLabel(engine) {
    if (!engine || typeof engine !== "string") return "";
    const norm = engine.trim().toLowerCase();
    if (norm === "codex") return "Codex";
    if (norm === "agy") return "AGY";
    return engine.trim();
  }

  function formatCrewRuntimeBadge(run) {
    if (!run) return "";
    const rawModel = typeof run.active_model === "string" ? run.active_model.trim() : "";
    const rawEffort = typeof run.active_effort === "string" ? run.active_effort.trim().toLowerCase() : "";
    let modelPart = rawModel;
    if (modelPart && rawEffort && modelPart.toLowerCase().endsWith(`-${rawEffort}`)) {
      modelPart = modelPart.slice(0, -(rawEffort.length + 1));
    }
    const leadPart = modelPart || formatCrewEngineLabel(run.active_engine);
    const effortPart = formatCrewEffortLabel(run.active_effort, { compact: true });
    const fastPart = formatCrewFastTrackLabel(run.fast_track, { compact: true });
    return [leadPart, effortPart, fastPart].filter(Boolean).join(" · ");
  }

  function formatCrewRuntimeTooltipLine(run) {
    if (!run) return "";
    const parts = [];
    const eng = formatCrewEngineLabel(run.active_engine);
    if (eng) parts.push(`Engine: ${eng}`);
    if (typeof run.active_model === "string" && run.active_model.trim()) {
      parts.push(`Model: ${run.active_model.trim()}`);
    }
    const eff = formatCrewEffortLabel(run.active_effort, { compact: false });
    if (eff) parts.push(`Effort: ${eff}`);
    const pipe = formatCrewFastTrackLabel(run.fast_track, { compact: false });
    if (pipe) parts.push(`Pipeline: ${pipe}`);
    return parts.join(" · ");
  }

  function formatCrewRunLiveTooltip(run) {
    if (!run) {
      return "";
    }
    const research = isResearchRun(run);
    const stageText =
      research &&
        (!run.current_stage || String(run.current_stage).trim().toUpperCase() === "RESEARCH")
        ? "Research"
        : run.current_stage;
    const lines = [];
    const head = [
      run.crew_id,
      formatCrewSourceLabel(run.source),
      stageText,
      run.pid ? `PID ${run.pid}` : null,
    ]
      .filter(Boolean)
      .join(" · ");
    if (head) {
      lines.push(head);
    }
    const runtimeLine = formatCrewRuntimeTooltipLine(run);
    if (runtimeLine) {
      lines.push(runtimeLine);
    }
    if (research) {
      lines.push("Read-only research mode (no repository or worktree modifications)");
    } else {
      if (run.worktree) {
        lines.push(`Worktree: ${run.worktree}`);
      }
      if (run.branch) {
        lines.push(`Branch: ${run.branch}`);
      }
    }
    return lines.join("\n");
  }

  function formatCrewWorktreeTooltip(run) {
    if (!run) {
      return "";
    }
    const lines = [];
    if (isResearchRun(run)) {
      lines.push("Read-only research mode (no repository or worktree modifications)");
      if (run.pid) {
        lines.push(`PID ${run.pid}`);
      }
      return lines.join("\n");
    }
    if (run.worktree) {
      lines.push(`Worktree: ${run.worktree}`);
    } else {
      lines.push("Direct workspace checkout");
    }
    if (run.ui_port) {
      lines.push(`UI preview port: :${run.ui_port}`);
    }
    if (run.pid) {
      lines.push(`PID ${run.pid}`);
    }
    return lines.join("\n");
  }

  function formatStageTooltip(entries) {
    if (!entries || entries.length === 0) {
      return "";
    }
    return entries
      .map((entry) => {
        const parts = [entry.stage];
        if (entry.verdict) {
          parts.push(`verdict=${entry.verdict}`);
        }
        if (entry.exit_code !== null && entry.exit_code !== undefined) {
          parts.push(`exit=${entry.exit_code}`);
        }
        if (entry.started_at) {
          parts.push(`started ${formatTimestamp(entry.started_at)}`);
        }
        if (entry.finished_at) {
          parts.push(`finished ${formatTimestamp(entry.finished_at)}`);
        }
        return parts.join(" · ");
      })
      .join("\n");
  }

