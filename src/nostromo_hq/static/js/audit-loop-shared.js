  const AUDIT_LOOP_POLL_INTERVAL_MS = 3000;
  const AUDIT_LOOP_VALID_SCOPES = new Set(["high", "medium", "low"]);
  const AUDIT_LOOP_VALID_ROUNDS = new Set([2, 3, 5]);

  function createAuditLoopController(config) {
    const prefix = config.prefix;
    const apiSlug = config.apiSlug;
    const startSuffix = config.startEndpointSuffix || "/loop/start";
    const startLabel = config.startLabel || "Start Loop";
    const startTooltip = config.startTooltip || "Run autonomous Audit → Fix → Re-Audit rounds";
    const stopTooltip = config.stopTooltip || "Stop the active loop cleanly after the current check";
    const loopNoun = config.loopNoun || "audit loop";
    const apiLabel = config.apiLabel || "Audit Loop API";
    const getContainers = config.getContainers;
    const getAuditUi = config.getAuditUi;
    const closeAuditModal = config.closeAuditModal;
    const fetchAuditReportData = config.fetchAuditReportData;
    const renderAuditModalBody = config.renderAuditModalBody;
    const refreshProjectAudit = config.refreshProjectAudit;
    const auditSurfaceIdleBtnClass = config.auditSurfaceIdleBtnClass || "btn-secondary";
    const renderExtraSubrow =
      typeof config.renderExtraSubrow === "function" ? config.renderExtraSubrow : null;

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

    function isAnySurfaceOpenFor(projectName) {
      if (!projectName) {
        return false;
      }
      const projectOpen = Boolean(
        state.projectModalOpen && state.projectModalProject === projectName
      );
      const auditUi = typeof getAuditUi === "function" ? getAuditUi() : null;
      const auditOpen = Boolean(auditUi && auditUi.modalOpen && auditUi.project === projectName);
      return projectOpen || auditOpen;
    }

    function stopPoll() {
      if (ui.pollTimerId !== null) {
        window.clearInterval(ui.pollTimerId);
        ui.pollTimerId = null;
      }
    }

    function teardownIfClosed() {
      const activeProject = ui.project;
      if (!activeProject || !isAnySurfaceOpenFor(activeProject)) {
        stopPoll();
        ui.fetchSeq += 1;
        ui.busyAction = null;
        ui.inlineError = "";
      }
    }

    function formatPhaseBadge(data) {
      if (!data || typeof data !== "object") {
        return { text: "Idle", variant: "idle" };
      }
      const phase = String(data.phase || "idle").toLowerCase();
      const round = Math.max(1, Number(data.round) || 1);
      const maxRounds = Math.max(1, Number(data.max_rounds) || ui.maxRounds || 3);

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

    function jumpToTicket(ticketKey) {
      if (!ticketKey) {
        return;
      }
      if (typeof closeAuditModal === "function") {
        closeAuditModal({ restoreFocus: false });
      }
      if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
        closeProjectOverviewModal({ restoreFocus: false });
      }
      if (typeof setActiveTab === "function") {
        setActiveTab("boss");
      }
      if (typeof navigateToTicketKey === "function") {
        void navigateToTicketKey(ticketKey);
      }
    }

    function renderContainer(container) {
      if (!container || typeof container.querySelector !== "function") {
        return;
      }
      const surface = container.getAttribute(`data-${prefix}-loop-surface`) || "project";
      const data = ui.loopData;
      const isRunning = Boolean(data && data.running);
      const isBusy = Boolean(ui.busyAction);
      const phaseInfo = formatPhaseBadge(data);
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

      const scopeBtns = container.querySelectorAll(`[data-${prefix}-loop-scope]`);
      for (const btn of scopeBtns) {
        const val = btn.getAttribute(`data-${prefix}-loop-scope`);
        const selected = val === activeScope;
        btn.classList.toggle("is-active", selected);
        btn.setAttribute("aria-pressed", String(selected));
        btn.disabled = isRunning || isBusy;
      }

      const roundBtns = container.querySelectorAll(`[data-${prefix}-loop-rounds]`);
      for (const btn of roundBtns) {
        const val = Number(btn.getAttribute(`data-${prefix}-loop-rounds`));
        const selected = val === activeRounds;
        btn.classList.toggle("is-active", selected);
        btn.setAttribute("aria-pressed", String(selected));
        btn.disabled = isRunning || isBusy;
      }

      const idleVariant = surface === "audit" ? auditSurfaceIdleBtnClass : "btn-accent";
      const idleBtnClass = `${idleVariant} audit-loop-toggle-btn ${prefix}-loop-toggle-btn`;
      const stopBtnClass = `btn-danger-outline audit-loop-toggle-btn ${prefix}-loop-toggle-btn`;
      const toggleBtn = container.querySelector(`[data-${prefix}-loop-toggle]`);
      if (toggleBtn) {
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

      const subrowEl = container.querySelector(`[data-${prefix}-loop-subrow]`);
      const ticketsEl = container.querySelector(`[data-${prefix}-loop-tickets]`);
      const frictionEl = container.querySelector(`[data-${prefix}-loop-friction]`);

      const hasExtra = renderExtraSubrow
        ? Boolean(renderExtraSubrow(container, data, { formatTrend, jumpToTicket }))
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

    function renderStrips() {
      for (const container of getContainers()) {
        renderContainer(container);
      }
    }

    function syncPoll(projectName) {
      const isRunning = Boolean(ui.loopData && ui.loopData.running);
      if (!isRunning || !isAnySurfaceOpenFor(projectName)) {
        stopPoll();
        return;
      }
      if (ui.pollTimerId === null) {
        ui.pollTimerId = window.setInterval(() => {
          if (!ui.project || !isAnySurfaceOpenFor(ui.project)) {
            stopPoll();
            return;
          }
          if (ui.busyAction) {
            return;
          }
          void fetchStatus(ui.project, { fromPoll: true });
        }, AUDIT_LOOP_POLL_INTERVAL_MS);
      }
    }

    function applyData(projectName, data, { fromPoll = false } = {}) {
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

      const progressed = fromPoll && (nextHistoryLen > prevHistoryLen || nextPhase !== prevPhase);
      if (progressed) {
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
    }

    async function fetchStatus(projectName, { fromPoll = false } = {}) {
      if (!projectName || (ui.project === projectName && ui.busyAction)) {
        return null;
      }
      const reqSeq = (ui.fetchSeq += 1);
      try {
        const resp = await fetch(
          `/api/projects/${encodeURIComponent(projectName)}/${apiSlug}/loop`,
          { cache: "no-store" }
        );
        if (!resp.ok) {
          return null;
        }
        const data = await resp.json().catch(() => null);
        if (
          !data ||
          reqSeq !== ui.fetchSeq ||
          ui.project !== projectName ||
          !isAnySurfaceOpenFor(projectName)
        ) {
          return null;
        }
        applyData(projectName, data, { fromPoll });
        return data;
      } catch (_err) {
        return null;
      }
    }

    function loadLoop(projectName) {
      const trimmed = String(projectName || "").trim();
      if (!trimmed) {
        return;
      }
      if (ui.project === trimmed && ui.busyAction) {
        renderStrips();
        return;
      }
      stopPoll();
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
      renderStrips();
      void fetchStatus(trimmed, { fromPoll: false });
    }

    async function toggleLoop(surfaceHint = null) {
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

    function bindEvents() {
      for (const container of getContainers()) {
        if (!container || typeof container.querySelectorAll !== "function") {
          continue;
        }
        const surfaceHint = container.getAttribute(`data-${prefix}-loop-surface`);
        for (const btn of container.querySelectorAll(`[data-${prefix}-loop-scope]`)) {
          btn.addEventListener("click", () => {
            if (ui.busyAction || (ui.loopData && ui.loopData.running)) {
              return;
            }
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
            if (ui.busyAction || (ui.loopData && ui.loopData.running)) {
              return;
            }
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

    return {
      ui,
      getContainers,
      isAnySurfaceOpenFor,
      stopPoll,
      teardownIfClosed,
      formatPhaseBadge,
      formatTrend,
      jumpToTicket,
      renderContainer,
      renderStrips,
      syncPoll,
      applyData,
      fetchStatus,
      loadLoop,
      toggleLoop,
      bindEvents,
    };
  }
