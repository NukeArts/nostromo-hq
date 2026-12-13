  const SEC_LOOP_POLL_INTERVAL_MS = 3000;
  const SEC_LOOP_VALID_SCOPES = new Set(["high", "medium", "low"]);
  const SEC_LOOP_VALID_ROUNDS = new Set([2, 3, 5]);

  const secLoopUi = {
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

  function getSecLoopContainers() {
    const nodes = [];
    if (els.projectModalSecLoopStrip) {
      nodes.push(els.projectModalSecLoopStrip);
    }
    if (els.secAuditLoopStrip) {
      nodes.push(els.secAuditLoopStrip);
    }
    return nodes;
  }

  function isAnySecLoopSurfaceOpenFor(projectName) {
    if (!projectName) {
      return false;
    }
    const projectOpen = Boolean(state.projectModalOpen && state.projectModalProject === projectName);
    const auditOpen = Boolean(
      typeof secAuditUi !== "undefined" &&
        secAuditUi &&
        secAuditUi.modalOpen &&
        secAuditUi.project === projectName
    );
    return projectOpen || auditOpen;
  }

  function stopSecurityAuditLoopPoll() {
    if (secLoopUi.pollTimerId !== null) {
      window.clearInterval(secLoopUi.pollTimerId);
      secLoopUi.pollTimerId = null;
    }
  }

  function teardownSecurityAuditLoopIfClosed() {
    const activeProject = secLoopUi.project;
    if (!activeProject || !isAnySecLoopSurfaceOpenFor(activeProject)) {
      stopSecurityAuditLoopPoll();
      secLoopUi.fetchSeq += 1;
      secLoopUi.busyAction = null;
      secLoopUi.inlineError = "";
    }
  }

  function formatSecLoopPhaseBadge(data) {
    if (!data || typeof data !== "object") {
      return { text: "Idle", variant: "idle" };
    }
    const phase = String(data.phase || "idle").toLowerCase();
    const round = Math.max(1, Number(data.round) || 1);
    const maxRounds = Math.max(1, Number(data.max_rounds) || secLoopUi.maxRounds || 3);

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
      return {
        text: `Cycle ${round}/${maxRounds} · Dispatching…`,
        variant: "running",
      };
    }
    if (phase === "waiting_crews") {
      return {
        text: `Cycle ${round}/${maxRounds} · Fixing…`,
        variant: "running",
      };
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

  function formatSecLoopTrend(history) {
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

  function renderSecLoopContainer(container) {
    if (!container || typeof container.querySelector !== "function") {
      return;
    }
    const data = secLoopUi.loopData;
    const isRunning = Boolean(data && data.running);
    const isBusy = Boolean(secLoopUi.busyAction);
    const phaseInfo = formatSecLoopPhaseBadge(data);
    const trendText = data ? formatSecLoopTrend(data.history) : "";
    const activeTickets =
      data && Array.isArray(data.active_ticket_keys)
        ? data.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
        : [];
    const frictionText =
      secLoopUi.inlineError ||
      (data && typeof data.friction_summary === "string" && data.friction_summary.trim()) ||
      (data && typeof data.last_error === "string" && data.last_error.trim()) ||
      "";
    const isDangerFriction = Boolean(secLoopUi.inlineError || phaseInfo.variant === "failed");

    const badgeEl = container.querySelector("[data-sec-loop-badge]");
    if (badgeEl) {
      badgeEl.className = `sec-loop-phase-badge is-${phaseInfo.variant}`;
      badgeEl.textContent = phaseInfo.text;
    }

    const trendEl = container.querySelector("[data-sec-loop-trend]");
    if (trendEl) {
      trendEl.textContent = trendText;
      trendEl.classList.toggle("hidden", !trendText);
    }

    const activeScope =
      isRunning && data && SEC_LOOP_VALID_SCOPES.has(data.target_severity)
        ? data.target_severity
        : secLoopUi.targetSeverity;
    const activeRounds =
      isRunning && data && SEC_LOOP_VALID_ROUNDS.has(Number(data.max_rounds))
        ? Number(data.max_rounds)
        : secLoopUi.maxRounds;

    const scopeBtns = container.querySelectorAll("[data-sec-loop-scope]");
    for (const btn of scopeBtns) {
      const val = btn.getAttribute("data-sec-loop-scope");
      const selected = val === activeScope;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-pressed", String(selected));
      btn.disabled = isRunning || isBusy;
    }

    const roundBtns = container.querySelectorAll("[data-sec-loop-rounds]");
    for (const btn of roundBtns) {
      const val = Number(btn.getAttribute("data-sec-loop-rounds"));
      const selected = val === activeRounds;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-pressed", String(selected));
      btn.disabled = isRunning || isBusy;
    }

    const toggleBtn = container.querySelector("[data-sec-loop-toggle]");
    if (toggleBtn) {
      toggleBtn.disabled = isBusy;
      if (secLoopUi.busyAction === "starting") {
        toggleBtn.className = "btn-accent sec-loop-toggle-btn";
        toggleBtn.textContent = "Starting…";
      } else if (secLoopUi.busyAction === "stopping") {
        toggleBtn.className = "btn-danger-outline sec-loop-toggle-btn";
        toggleBtn.textContent = "Stopping…";
      } else if (isRunning) {
        toggleBtn.className = "btn-danger-outline sec-loop-toggle-btn";
        toggleBtn.textContent = "Stop Loop";
        setCustomTooltip(
          toggleBtn,
          "Stop the active hardening loop cleanly after the current check"
        );
      } else {
        toggleBtn.className = "btn-accent sec-loop-toggle-btn";
        toggleBtn.textContent = "Start Harden Loop";
        setCustomTooltip(
          toggleBtn,
          "Run autonomous Audit → Fix → Re-Audit rounds until matching findings reach zero"
        );
      }
    }

    const subrowEl = container.querySelector("[data-sec-loop-subrow]");
    const ticketsEl = container.querySelector("[data-sec-loop-tickets]");
    const frictionEl = container.querySelector("[data-sec-loop-friction]");

    const hasTickets = activeTickets.length > 0;
    const hasFriction = Boolean(frictionText);

    if (ticketsEl) {
      if (hasTickets) {
        const nodes = [el("span", "sec-loop-tickets-label", "Active fixes:")];
        for (const key of activeTickets) {
          const chip = el("button", "workload-resource-ticket", `${key} ↗`);
          chip.type = "button";
          setCustomTooltip(chip, `Inspect ${key} in Boss tab`);
          chip.addEventListener("click", () => {
            if (typeof closeSecurityAuditModal === "function") {
              closeSecurityAuditModal({ restoreFocus: false });
            }
            if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
              closeProjectOverviewModal({ restoreFocus: false });
            }
            if (typeof setActiveTab === "function") {
              setActiveTab("boss");
            }
            if (typeof navigateToTicketKey === "function") {
              void navigateToTicketKey(key);
            }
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
          ? "sec-loop-friction is-danger"
          : "sec-loop-friction";
      } else {
        frictionEl.textContent = "";
        frictionEl.className = "sec-loop-friction hidden";
      }
    }

    if (subrowEl) {
      subrowEl.classList.toggle("hidden", !hasTickets && !hasFriction);
    }
  }

  function renderSecurityAuditLoopStrips() {
    for (const container of getSecLoopContainers()) {
      renderSecLoopContainer(container);
    }
  }

  function syncSecurityAuditLoopPoll(projectName) {
    const isRunning = Boolean(secLoopUi.loopData && secLoopUi.loopData.running);
    if (!isRunning || !isAnySecLoopSurfaceOpenFor(projectName)) {
      stopSecurityAuditLoopPoll();
      return;
    }
    if (secLoopUi.pollTimerId === null) {
      secLoopUi.pollTimerId = window.setInterval(() => {
        if (!secLoopUi.project || !isAnySecLoopSurfaceOpenFor(secLoopUi.project)) {
          stopSecurityAuditLoopPoll();
          return;
        }
        if (secLoopUi.busyAction) {
          return;
        }
        void fetchSecurityAuditLoopStatus(secLoopUi.project, { fromPoll: true });
      }, SEC_LOOP_POLL_INTERVAL_MS);
    }
  }

  function applySecurityAuditLoopData(projectName, data, { fromPoll = false } = {}) {
    if (!data || typeof data !== "object" || secLoopUi.project !== projectName) {
      return;
    }
    const prevHistoryLen = secLoopUi.lastHistoryLen;
    const prevPhase = secLoopUi.lastPhase;
    const nextHistoryLen = Array.isArray(data.history) ? data.history.length : 0;
    const nextPhase = String(data.phase || "idle").toLowerCase();

    secLoopUi.loopData = data;
    secLoopUi.lastHistoryLen = nextHistoryLen;
    secLoopUi.lastPhase = nextPhase;

    if (SEC_LOOP_VALID_SCOPES.has(data.target_severity) && (data.running || !fromPoll)) {
      secLoopUi.targetSeverity = data.target_severity;
    }
    if (SEC_LOOP_VALID_ROUNDS.has(Number(data.max_rounds)) && (data.running || !fromPoll)) {
      secLoopUi.maxRounds = Number(data.max_rounds);
    }

    renderSecurityAuditLoopStrips();
    syncSecurityAuditLoopPoll(projectName);

    const progressed = fromPoll && (nextHistoryLen > prevHistoryLen || nextPhase !== prevPhase);
    if (progressed) {
      if (
        typeof secAuditUi !== "undefined" &&
        secAuditUi &&
        secAuditUi.modalOpen &&
        secAuditUi.project === projectName &&
        typeof fetchSecurityAuditReportData === "function"
      ) {
        void fetchSecurityAuditReportData(projectName)
          .then(() => {
            if (secAuditUi.modalOpen && secAuditUi.project === projectName) {
              renderSecurityAuditModalBody();
            }
          })
          .catch(() => {});
      }
      if (
        state.projectModalOpen &&
        state.projectModalProject === projectName &&
        typeof refreshProjectSecurityAudit === "function"
      ) {
        void refreshProjectSecurityAudit(projectName, { resetReport: false });
      }
      if (typeof refreshDashboard === "function" && !data.running) {
        void refreshDashboard({ silent: true });
      }
    }
  }

  async function fetchSecurityAuditLoopStatus(projectName, { fromPoll = false } = {}) {
    if (!projectName || (secLoopUi.project === projectName && secLoopUi.busyAction)) {
      return null;
    }
    const reqSeq = (secLoopUi.fetchSeq += 1);
    try {
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectName)}/security-audit/loop`,
        { cache: "no-store" }
      );
      if (!resp.ok) {
        return null;
      }
      const data = await resp.json().catch(() => null);
      if (
        !data ||
        reqSeq !== secLoopUi.fetchSeq ||
        secLoopUi.project !== projectName ||
        !isAnySecLoopSurfaceOpenFor(projectName)
      ) {
        return null;
      }
      applySecurityAuditLoopData(projectName, data, { fromPoll });
      return data;
    } catch (_err) {
      return null;
    }
  }

  function loadProjectSecurityAuditLoop(projectName) {
    const trimmed = String(projectName || "").trim();
    if (!trimmed) {
      return;
    }
    if (secLoopUi.project === trimmed && secLoopUi.busyAction) {
      renderSecurityAuditLoopStrips();
      return;
    }
    stopSecurityAuditLoopPoll();
    if (secLoopUi.project !== trimmed) {
      secLoopUi.project = trimmed;
      secLoopUi.loopData = null;
      secLoopUi.inlineError = "";
      secLoopUi.busyAction = null;
      secLoopUi.lastHistoryLen = 0;
      secLoopUi.lastPhase = "idle";
      secLoopUi.targetSeverity = "medium";
      secLoopUi.maxRounds = 3;
    } else {
      secLoopUi.inlineError = "";
    }
    renderSecurityAuditLoopStrips();
    void fetchSecurityAuditLoopStatus(trimmed, { fromPoll: false });
  }

  async function toggleSecurityAuditLoop(surfaceHint = null) {
    const projectName =
      (surfaceHint === "audit" && typeof secAuditUi !== "undefined" && secAuditUi.project) ||
      secLoopUi.project ||
      state.projectModalProject;
    if (!projectName || secLoopUi.busyAction) {
      return;
    }
    const isRunning = Boolean(secLoopUi.loopData && secLoopUi.loopData.running);
    const reqSeq = (secLoopUi.fetchSeq += 1);
    secLoopUi.busyAction = isRunning ? "stopping" : "starting";
    secLoopUi.inlineError = "";
    renderSecurityAuditLoopStrips();

    const url = isRunning
      ? `/api/projects/${encodeURIComponent(projectName)}/security-audit/loop/stop`
      : `/api/projects/${encodeURIComponent(projectName)}/security-audit/loop`;
    const fetchOpts = isRunning
      ? { method: "POST", headers: { Accept: "application/json" } }
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({
            target_severity: secLoopUi.targetSeverity,
            max_rounds: secLoopUi.maxRounds,
          }),
        };

    try {
      const resp = await fetch(url, fetchOpts);
      const data = await resp.json().catch(() => null);
      if (reqSeq !== secLoopUi.fetchSeq || secLoopUi.project !== projectName) {
        return;
      }
      if (!resp.ok || !data) {
        secLoopUi.inlineError =
          (data && data.detail) ||
          `Unable to ${isRunning ? "stop" : "start"} harden loop (HTTP ${resp.status}).`;
      } else {
        secLoopUi.inlineError = "";
        applySecurityAuditLoopData(projectName, data, { fromPoll: false });
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      if (reqSeq !== secLoopUi.fetchSeq || secLoopUi.project !== projectName) {
        return;
      }
      secLoopUi.inlineError =
        err instanceof Error ? err.message : "Network error communicating with Harden Loop API.";
    } finally {
      if (reqSeq === secLoopUi.fetchSeq && secLoopUi.project === projectName) {
        secLoopUi.busyAction = null;
        renderSecurityAuditLoopStrips();
      }
    }
  }

  function bindSecurityAuditLoopEvents() {
    for (const container of getSecLoopContainers()) {
      if (!container || typeof container.querySelectorAll !== "function") {
        continue;
      }
      const surfaceHint = container.getAttribute("data-sec-loop-surface");
      for (const btn of container.querySelectorAll("[data-sec-loop-scope]")) {
        btn.addEventListener("click", () => {
          if (secLoopUi.busyAction || (secLoopUi.loopData && secLoopUi.loopData.running)) {
            return;
          }
          const nextScope = btn.getAttribute("data-sec-loop-scope");
          if (SEC_LOOP_VALID_SCOPES.has(nextScope)) {
            secLoopUi.targetSeverity = nextScope;
            secLoopUi.inlineError = "";
            renderSecurityAuditLoopStrips();
          }
        });
      }
      for (const btn of container.querySelectorAll("[data-sec-loop-rounds]")) {
        btn.addEventListener("click", () => {
          if (secLoopUi.busyAction || (secLoopUi.loopData && secLoopUi.loopData.running)) {
            return;
          }
          const nextRounds = Number(btn.getAttribute("data-sec-loop-rounds"));
          if (SEC_LOOP_VALID_ROUNDS.has(nextRounds)) {
            secLoopUi.maxRounds = nextRounds;
            secLoopUi.inlineError = "";
            renderSecurityAuditLoopStrips();
          }
        });
      }
      const toggleBtn = container.querySelector("[data-sec-loop-toggle]");
      if (toggleBtn) {
        toggleBtn.addEventListener("click", () => {
          void toggleSecurityAuditLoop(surfaceHint);
        });
      }
    }
  }
