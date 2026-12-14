  const AUDIT_LOOP_POLL_INTERVAL_MS = 3000;
  const AUDIT_LOOP_VALID_SCOPES = new Set(["high", "medium", "low"]);
  const AUDIT_LOOP_VALID_ROUNDS = new Set([2, 3, 5]);

  function formatPhaseBadge(data, fallbackMaxRounds = 3) {
    if (!data || typeof data !== "object") {
      return { text: "Idle", variant: "idle" };
    }
    const phase = String(data.phase || "idle").toLowerCase();
    const round = Math.max(1, Number(data.round) || 1);
    const maxRounds = Math.max(1, Number(data.max_rounds) || fallbackMaxRounds || 3);

    if (phase === "auditing") {
      return {
        text:
          round > 1
            ? `Cycle ${round}/${maxRounds} · Re-auditing…`
            : `Cycle ${round}/${maxRounds} · Auditing…`,
        variant: "running",
      };
    }
    if (phase === "fixing") {
      return { text: `Cycle ${round}/${maxRounds} · Dispatching…`, variant: "running" };
    }
    if (phase === "waiting_crews") {
      return { text: `Cycle ${round}/${maxRounds} · Fixing…`, variant: "running" };
    }
    if (phase === "clean") {
      return { text: "Clean ✓", variant: "clean" };
    }
    if (phase === "stalled") {
      return { text: "Stalled", variant: "stalled" };
    }
    if (phase === "max_rounds_reached") {
      return { text: "Max Rounds", variant: "max-rounds" };
    }
    if (phase === "stopped") {
      return { text: "Stopped", variant: "stopped" };
    }
    if (phase === "failed") {
      return { text: "Failed", variant: "failed" };
    }
    return { text: "Idle", variant: "idle" };
  }

  function formatTrend(history) {
    if (!Array.isArray(history) || history.length === 0) {
      return "";
    }
    const parts = [];
    for (const item of history) {
      if (!item || typeof item !== "object") {
        continue;
      }
      const roundNum = Number(item.round) || parts.length + 1;
      const count = Number(item.matching_count);
      const safeCount = Number.isFinite(count) ? count : 0;
      parts.push(`R${roundNum}: ${safeCount}`);
    }
    return parts.join(" → ");
  }

  function _syncAuditLoopControls(container, prefix, activeScope, activeRounds, disabled) {
    for (const btn of container.querySelectorAll(`[data-${prefix}-loop-scope]`)) {
      const selected = btn.getAttribute(`data-${prefix}-loop-scope`) === activeScope;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-pressed", String(selected));
      btn.disabled = disabled;
    }
    for (const btn of container.querySelectorAll(`[data-${prefix}-loop-rounds]`)) {
      const selected = Number(btn.getAttribute(`data-${prefix}-loop-rounds`)) === activeRounds;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-pressed", String(selected));
      btn.disabled = disabled;
    }
  }

  function _syncAuditLoopToggleButton(toggleBtn, ctx, surface, isRunning, isBusy) {
    if (!toggleBtn) return;
    const { prefix, ui, auditSurfaceIdleBtnClass, startLabel, startTooltip, stopTooltip } = ctx;
    const idleVariant = surface === "audit" ? auditSurfaceIdleBtnClass : "btn-accent";
    const idleBtnClass = `${idleVariant} audit-loop-toggle-btn ${prefix}-loop-toggle-btn`;
    const stopBtnClass = `btn-danger-outline audit-loop-toggle-btn ${prefix}-loop-toggle-btn`;
    toggleBtn.disabled = isBusy;
    if (ui.busyAction === "starting") {
      toggleBtn.className = idleBtnClass;
      toggleBtn.textContent = "Starting…";
    } else if (ui.busyAction === "stopping") {
      toggleBtn.className = stopBtnClass;
      toggleBtn.textContent = "Stopping…";
    } else if (isRunning) {
      toggleBtn.className = stopBtnClass;
      toggleBtn.textContent = "Stop Loop";
      setCustomTooltip(toggleBtn, stopTooltip);
    } else {
      toggleBtn.className = idleBtnClass;
      toggleBtn.textContent = startLabel;
      setCustomTooltip(toggleBtn, startTooltip);
    }
  }

  function _renderAuditLoopSubrow(container, ctx, activeTickets, frictionText, isDangerFriction) {
    const { prefix, ui, renderExtraSubrow, jumpToTicket } = ctx;
    const subrowEl = container.querySelector(`[data-${prefix}-loop-subrow]`);
    const ticketsEl = container.querySelector(`[data-${prefix}-loop-tickets]`);
    const frictionEl = container.querySelector(`[data-${prefix}-loop-friction]`);

    const hasExtra = renderExtraSubrow
      ? Boolean(renderExtraSubrow(container, ui.loopData, { formatTrend, jumpToTicket }))
      : false;
    const hasTickets = activeTickets.length > 0;
    const hasFriction = Boolean(frictionText);

    if (ticketsEl) {
      if (hasTickets) {
        const nodes = [
          el("span", `audit-loop-tickets-label ${prefix}-loop-tickets-label`, "Active fixes:"),
        ];
        for (const key of activeTickets) {
          const chip = el("button", "workload-resource-ticket", `${key} ↗`);
          chip.type = "button";
          setCustomTooltip(chip, `Inspect ${key} in Boss tab`);
          chip.addEventListener("click", () => {
            jumpToTicket(key);
          });
          nodes.push(chip);
        }
        replaceNodeChildren(ticketsEl, ...nodes);
        ticketsEl.classList.remove("hidden");
      } else {
        clearNode(ticketsEl);
        ticketsEl.classList.add("hidden");
      }
    }

    if (frictionEl) {
      if (hasFriction) {
        frictionEl.textContent = frictionText;
        frictionEl.className = isDangerFriction
          ? `audit-loop-friction ${prefix}-loop-friction is-danger`
          : `audit-loop-friction ${prefix}-loop-friction`;
      } else {
        frictionEl.textContent = "";
        frictionEl.className = `audit-loop-friction ${prefix}-loop-friction hidden`;
      }
    }

    if (subrowEl) {
      subrowEl.classList.toggle("hidden", !hasExtra && !hasTickets && !hasFriction);
    }
  }

  function _renderAuditLoopContainer(ctx, container) {
    if (!container || typeof container.querySelector !== "function") {
      return;
    }
    const { prefix, ui } = ctx;
    const surface = container.getAttribute(`data-${prefix}-loop-surface`) || "project";
    const data = ui.loopData;
    const isRunning = Boolean(data && data.running);
    const isBusy = Boolean(ui.busyAction);
    const phaseInfo = formatPhaseBadge(data, ui.maxRounds);
    const trendText = data ? formatTrend(data.history) : "";
    const activeTickets =
      data && Array.isArray(data.active_ticket_keys)
        ? data.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
        : [];
    const frictionText =
      ui.inlineError ||
      (data && typeof data.friction_summary === "string" && data.friction_summary.trim()) ||
      (data && typeof data.last_error === "string" && data.last_error.trim()) ||
      "";
    const isDangerFriction = Boolean(ui.inlineError || phaseInfo.variant === "failed");

    const badgeEl = container.querySelector(`[data-${prefix}-loop-badge]`);
    if (badgeEl) {
      badgeEl.className = `audit-loop-phase-badge ${prefix}-loop-phase-badge is-${phaseInfo.variant}`;
      badgeEl.textContent = phaseInfo.text;
    }

    const trendEl = container.querySelector(`[data-${prefix}-loop-trend]`);
    if (trendEl) {
      trendEl.textContent = trendText;
      trendEl.classList.toggle("hidden", !trendText);
    }

    const activeScope =
      isRunning && data && AUDIT_LOOP_VALID_SCOPES.has(data.target_severity)
        ? data.target_severity
        : ui.targetSeverity;
    const activeRounds =
      isRunning && data && AUDIT_LOOP_VALID_ROUNDS.has(Number(data.max_rounds))
        ? Number(data.max_rounds)
        : ui.maxRounds;

    _syncAuditLoopControls(container, prefix, activeScope, activeRounds, isRunning || isBusy);
    _syncAuditLoopToggleButton(
      container.querySelector(`[data-${prefix}-loop-toggle]`),
      ctx,
      surface,
      isRunning,
      isBusy
    );
    _renderAuditLoopSubrow(container, ctx, activeTickets, frictionText, isDangerFriction);
  }

  function _notifyAuditLoopProgress(ctx, projectName, data) {
    const { getAuditUi, fetchAuditReportData, renderAuditModalBody, refreshProjectAudit } = ctx;
    const auditUi = typeof getAuditUi === "function" ? getAuditUi() : null;
    if (
      auditUi &&
      auditUi.modalOpen &&
      auditUi.project === projectName &&
      typeof fetchAuditReportData === "function"
    ) {
      void fetchAuditReportData(projectName)
        .then(() => {
          const latestAuditUi = typeof getAuditUi === "function" ? getAuditUi() : null;
          if (
            latestAuditUi &&
            latestAuditUi.modalOpen &&
            latestAuditUi.project === projectName &&
            typeof renderAuditModalBody === "function"
          ) {
            renderAuditModalBody();
          }
        })
        .catch(() => {});
    }
    if (
      state.projectModalOpen &&
      state.projectModalProject === projectName &&
      typeof refreshProjectAudit === "function"
    ) {
      void refreshProjectAudit(projectName, { resetReport: false });
    }
    if (typeof refreshDashboard === "function" && !data.running) {
      void refreshDashboard({ silent: true });
    }
  }

  function _applyAuditLoopData(ctx, projectName, data, { fromPoll = false } = {}) {
    const { ui, renderStrips, syncPoll } = ctx;
    if (!data || typeof data !== "object" || ui.project !== projectName) {
      return;
    }
    const prevHistoryLen = ui.lastHistoryLen;
    const prevPhase = ui.lastPhase;
    const nextHistoryLen = Array.isArray(data.history) ? data.history.length : 0;
    const nextPhase = String(data.phase || "idle").toLowerCase();

    ui.loopData = data;
    ui.lastHistoryLen = nextHistoryLen;
    ui.lastPhase = nextPhase;

    if (AUDIT_LOOP_VALID_SCOPES.has(data.target_severity) && (data.running || !fromPoll)) {
      ui.targetSeverity = data.target_severity;
    }
    if (AUDIT_LOOP_VALID_ROUNDS.has(Number(data.max_rounds)) && (data.running || !fromPoll)) {
      ui.maxRounds = Number(data.max_rounds);
    }

    renderStrips();
    syncPoll(projectName);

    if (fromPoll && (nextHistoryLen > prevHistoryLen || nextPhase !== prevPhase)) {
      _notifyAuditLoopProgress(ctx, projectName, data);
    }
  }

  async function _toggleAuditLoop(ctx, surfaceHint = null) {
    const {
      apiSlug,
      startSuffix,
      loopNoun,
      apiLabel,
      getAuditUi,
      ui,
      stopPoll,
      renderStrips,
      applyData,
    } = ctx;
    const auditUi = typeof getAuditUi === "function" ? getAuditUi() : null;
    const rawProject =
      (surfaceHint === "audit" && auditUi && auditUi.project) ||
      ui.project ||
      state.projectModalProject;
    const projectName = String(rawProject || "").trim();
    if (!projectName || ui.busyAction) {
      return;
    }
    if (ui.project !== projectName) {
      stopPoll();
      ui.project = projectName;
      ui.loopData = null;
      ui.lastHistoryLen = 0;
      ui.lastPhase = "idle";
    }
    const isRunning = Boolean(ui.loopData && ui.loopData.running);
    const reqSeq = (ui.fetchSeq += 1);
    ui.busyAction = isRunning ? "stopping" : "starting";
    ui.inlineError = "";
    renderStrips();

    const url = isRunning
      ? `/api/projects/${encodeURIComponent(projectName)}/${apiSlug}/loop/stop`
      : `/api/projects/${encodeURIComponent(projectName)}/${apiSlug}${startSuffix}`;
    const fetchOpts = isRunning
      ? { method: "POST", headers: { Accept: "application/json" } }
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({
            target_severity: ui.targetSeverity,
            max_rounds: ui.maxRounds,
          }),
        };

    try {
      const resp = await fetch(url, fetchOpts);
      const data = await resp.json().catch(() => null);
      if (reqSeq !== ui.fetchSeq || ui.project !== projectName) {
        return;
      }
      if (!resp.ok || !data) {
        ui.inlineError =
          (data && data.detail) ||
          `Unable to ${isRunning ? "stop" : "start"} ${loopNoun} (HTTP ${resp.status}).`;
      } else {
        ui.inlineError = "";
        applyData(projectName, data, { fromPoll: false });
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      if (reqSeq !== ui.fetchSeq || ui.project !== projectName) {
        return;
      }
      ui.inlineError =
        err instanceof Error ? err.message : `Network error communicating with ${apiLabel}.`;
    } finally {
      if (reqSeq === ui.fetchSeq) {
        ui.busyAction = null;
        renderStrips();
      }
    }
  }

  function _bindAuditLoopEvents(ctx) {
    const { prefix, ui, getContainers, renderStrips, toggleLoop } = ctx;
    for (const container of getContainers()) {
      if (!container || typeof container.querySelectorAll !== "function") {
        continue;
      }
      const surfaceHint = container.getAttribute(`data-${prefix}-loop-surface`);
      for (const btn of container.querySelectorAll(`[data-${prefix}-loop-scope]`)) {
        btn.addEventListener("click", () => {
          if (ui.busyAction || (ui.loopData && ui.loopData.running)) return;
          const nextScope = btn.getAttribute(`data-${prefix}-loop-scope`);
          if (AUDIT_LOOP_VALID_SCOPES.has(nextScope)) {
            ui.targetSeverity = nextScope;
            ui.inlineError = "";
            renderStrips();
          }
        });
      }
      for (const btn of container.querySelectorAll(`[data-${prefix}-loop-rounds]`)) {
        btn.addEventListener("click", () => {
          if (ui.busyAction || (ui.loopData && ui.loopData.running)) return;
          const nextRounds = Number(btn.getAttribute(`data-${prefix}-loop-rounds`));
          if (AUDIT_LOOP_VALID_ROUNDS.has(nextRounds)) {
            ui.maxRounds = nextRounds;
            ui.inlineError = "";
            renderStrips();
          }
        });
      }
      const toggleBtn = container.querySelector(`[data-${prefix}-loop-toggle]`);
      if (toggleBtn) {
        toggleBtn.addEventListener("click", () => {
          void toggleLoop(surfaceHint);
        });
      }
    }
  }

  function createAuditLoopController(config) {
    const ui = {
      project: null,
      targetSeverity: "medium",
      maxRounds: 3,
      busyAction: null,
      inlineError: "",
      loopData: null,
      pollTimerId: null,
      fetchSeq: 0,
      lastHistoryLen: 0,
      lastPhase: "idle",
    };
    const ctx = {
      prefix: config.prefix,
      apiSlug: config.apiSlug,
      startSuffix: config.startEndpointSuffix || "/loop/start",
      startLabel: config.startLabel || "Start Loop",
      startTooltip: config.startTooltip || "Run autonomous Audit → Fix → Re-Audit rounds",
      stopTooltip: config.stopTooltip || "Stop the active loop cleanly after the current check",
      loopNoun: config.loopNoun || "audit loop",
      apiLabel: config.apiLabel || "Audit Loop API",
      getContainers: config.getContainers,
      getAuditUi: config.getAuditUi,
      closeAuditModal: config.closeAuditModal,
      fetchAuditReportData: config.fetchAuditReportData,
      renderAuditModalBody: config.renderAuditModalBody,
      refreshProjectAudit: config.refreshProjectAudit,
      auditSurfaceIdleBtnClass: config.auditSurfaceIdleBtnClass || "btn-secondary",
      renderExtraSubrow:
        typeof config.renderExtraSubrow === "function" ? config.renderExtraSubrow : null,
      ui,
    };

    ctx.isAnySurfaceOpenFor = (projectName) => {
      if (!projectName) return false;
      const projectOpen = Boolean(
        state.projectModalOpen && state.projectModalProject === projectName
      );
      const auditUi = typeof ctx.getAuditUi === "function" ? ctx.getAuditUi() : null;
      return projectOpen || Boolean(auditUi && auditUi.modalOpen && auditUi.project === projectName);
    };
    ctx.stopPoll = () => {
      if (ui.pollTimerId !== null) {
        window.clearInterval(ui.pollTimerId);
        ui.pollTimerId = null;
      }
    };
    ctx.teardownIfClosed = () => {
      const activeProject = ui.project;
      if (!activeProject || !ctx.isAnySurfaceOpenFor(activeProject)) {
        ctx.stopPoll();
        ui.fetchSeq += 1;
        ui.busyAction = null;
        ui.inlineError = "";
      }
    };
    ctx.jumpToTicket = (ticketKey) => {
      if (!ticketKey) return;
      if (typeof ctx.closeAuditModal === "function") ctx.closeAuditModal({ restoreFocus: false });
      if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
        closeProjectOverviewModal({ restoreFocus: false });
      }
      if (typeof setActiveTab === "function") setActiveTab("boss");
      if (typeof navigateToTicketKey === "function") void navigateToTicketKey(ticketKey);
    };
    ctx.renderContainer = (container) => _renderAuditLoopContainer(ctx, container);
    ctx.renderStrips = () => {
      for (const container of ctx.getContainers()) ctx.renderContainer(container);
    };
    ctx.syncPoll = (projectName) => {
      if (!Boolean(ui.loopData && ui.loopData.running) || !ctx.isAnySurfaceOpenFor(projectName)) {
        ctx.stopPoll();
        return;
      }
      if (ui.pollTimerId === null) {
        ui.pollTimerId = window.setInterval(() => {
          if (!ui.project || !ctx.isAnySurfaceOpenFor(ui.project)) {
            ctx.stopPoll();
            return;
          }
          if (!ui.busyAction) void ctx.fetchStatus(ui.project, { fromPoll: true });
        }, AUDIT_LOOP_POLL_INTERVAL_MS);
      }
    };
    ctx.applyData = (projectName, data, opts) => _applyAuditLoopData(ctx, projectName, data, opts);
    ctx.fetchStatus = async (projectName, { fromPoll = false } = {}) => {
      if (!projectName || (ui.project === projectName && ui.busyAction)) return null;
      const reqSeq = (ui.fetchSeq += 1);
      try {
        const resp = await fetch(
          `/api/projects/${encodeURIComponent(projectName)}/${ctx.apiSlug}/loop`,
          { cache: "no-store" }
        );
        if (!resp.ok) return null;
        const data = await resp.json().catch(() => null);
        if (
          !data ||
          reqSeq !== ui.fetchSeq ||
          ui.project !== projectName ||
          !ctx.isAnySurfaceOpenFor(projectName)
        ) {
          return null;
        }
        ctx.applyData(projectName, data, { fromPoll });
        return data;
      } catch (_err) {
        return null;
      }
    };
    ctx.loadLoop = (projectName) => {
      const trimmed = String(projectName || "").trim();
      if (!trimmed) return;
      if (ui.project === trimmed && ui.busyAction) {
        ctx.renderStrips();
        return;
      }
      ctx.stopPoll();
      if (ui.project !== trimmed) {
        ui.project = trimmed;
        ui.loopData = null;
        ui.inlineError = "";
        ui.busyAction = null;
        ui.lastHistoryLen = 0;
        ui.lastPhase = "idle";
        ui.targetSeverity = "medium";
        ui.maxRounds = 3;
      } else {
        ui.inlineError = "";
      }
      ctx.renderStrips();
      void ctx.fetchStatus(trimmed, { fromPoll: false });
    };
    ctx.toggleLoop = (surfaceHint = null) => _toggleAuditLoop(ctx, surfaceHint);
    ctx.bindEvents = () => _bindAuditLoopEvents(ctx);

    return {
      ui,
      getContainers: ctx.getContainers,
      isAnySurfaceOpenFor: ctx.isAnySurfaceOpenFor,
      stopPoll: ctx.stopPoll,
      teardownIfClosed: ctx.teardownIfClosed,
      formatPhaseBadge: (data) => formatPhaseBadge(data, ui.maxRounds),
      formatTrend,
      jumpToTicket: ctx.jumpToTicket,
      renderContainer: ctx.renderContainer,
      renderStrips: ctx.renderStrips,
      syncPoll: ctx.syncPoll,
      applyData: ctx.applyData,
      fetchStatus: ctx.fetchStatus,
      loadLoop: ctx.loadLoop,
      toggleLoop: ctx.toggleLoop,
      bindEvents: ctx.bindEvents,
    };
  }
