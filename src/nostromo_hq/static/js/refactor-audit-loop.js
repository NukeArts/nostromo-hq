  const REF_LOOP_POLL_INTERVAL_MS = 3000;
  const REF_LOOP_VALID_SCOPES = new Set(["high", "medium", "low"]);
  const REF_LOOP_VALID_ROUNDS = new Set([2, 3, 5]);

  const refLoopUi = {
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

  function getRefLoopContainers() {
    const nodes = [];
    if (els.projectModalRefLoopStrip) {
      nodes.push(els.projectModalRefLoopStrip);
    }
    if (els.refAuditLoopStrip) {
      nodes.push(els.refAuditLoopStrip);
    }
    return nodes;
  }

  function isAnyRefLoopSurfaceOpenFor(projectName) {
    if (!projectName) {
      return false;
    }
    const projectOpen = Boolean(state.projectModalOpen && state.projectModalProject === projectName);
    const auditOpen = Boolean(
      typeof refAuditUi !== "undefined" &&
        refAuditUi &&
        refAuditUi.modalOpen &&
        refAuditUi.project === projectName
    );
    return projectOpen || auditOpen;
  }

  function stopRefactorAuditLoopPoll() {
    if (refLoopUi.pollTimerId !== null) {
      window.clearInterval(refLoopUi.pollTimerId);
      refLoopUi.pollTimerId = null;
    }
  }

  function teardownRefactorAuditLoopIfClosed() {
    const activeProject = refLoopUi.project;
    if (!activeProject || !isAnyRefLoopSurfaceOpenFor(activeProject)) {
      stopRefactorAuditLoopPoll();
      refLoopUi.fetchSeq += 1;
      refLoopUi.busyAction = null;
      refLoopUi.inlineError = "";
    }
  }

  function formatRefLoopPhaseBadge(data) {
    if (!data || typeof data !== "object") {
      return { text: "Idle", variant: "idle" };
    }
    const phase = String(data.phase || "idle").toLowerCase();
    const round = Math.max(1, Number(data.round) || 1);
    const maxRounds = Math.max(1, Number(data.max_rounds) || refLoopUi.maxRounds || 3);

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

  function formatRefLoopTrend(history) {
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

  function jumpFromRefactorLoopToTicket(ticketKey) {
    if (!ticketKey) return;
    if (typeof closeRefactorAuditModal === "function") {
      closeRefactorAuditModal({ restoreFocus: false });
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

  function createRefactorWorkflowArrow() {
    if (typeof createWorkflowForwardArrowSvg === "function") {
      return createWorkflowForwardArrowSvg();
    }
    return el("span", "wf-arrow-fallback", "→");
  }

  function buildRefactorWorkflowNodes(data) {
    if (!data || typeof data !== "object") {
      return [];
    }
    const phase = String(data.phase || "idle").toLowerCase();
    const isRunning = Boolean(data.running);
    const history = Array.isArray(data.history) ? data.history : [];
    const curRound = Math.max(1, Number(data.round) || history.length || 1);
    const activeTickets = Array.isArray(data.active_ticket_keys)
      ? data.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
      : [];

    if (phase === "idle" && history.length === 0 && !isRunning) {
      return [];
    }

    const nodes = [];
    for (let idx = 0; idx < history.length; idx += 1) {
      const h = history[idx];
      if (!h || typeof h !== "object") continue;
      const rNum = Number(h.round) || idx + 1;
      const count = Number.isFinite(Number(h.matching_count)) ? Number(h.matching_count) : 0;
      const roundTickets = Array.isArray(h.ticket_keys)
        ? h.ticket_keys.filter((k) => typeof k === "string" && k.trim())
        : [];
      const auditLabel = rNum === 1 ? "Audit" : `Re-Audit ${rNum}`;
      const auditState = count === 0 ? "passed" : "warn";
      const auditGlyph = count === 0 ? "✓" : "!";
      nodes.push({
        label: auditLabel,
        status: count === 0 ? "0 found" : `${count} found`,
        state: auditState,
        glyph: auditGlyph,
        tooltip: `${auditLabel} (Round ${rNum}): ${count} matching finding${count === 1 ? "" : "s"}`,
        ticketKey: null,
      });

      const isCurrentRoundFix =
        isRunning && rNum === curRound && (phase === "fixing" || phase === "waiting_crews");
      if (roundTickets.length > 0 || isCurrentRoundFix) {
        const hasNextRound = idx + 1 < history.length || (isRunning && curRound > rNum);
        let fixState = "passed";
        let fixGlyph = "✓";
        let fixStatus =
          roundTickets.length === 1 ? roundTickets[0] : `${roundTickets.length} tickets`;
        if (isCurrentRoundFix) {
          fixState = "active";
          fixGlyph = "●";
          fixStatus =
            phase === "fixing"
              ? "Dispatching…"
              : activeTickets.length > 0
                ? `${activeTickets.length} active`
                : "Fixing…";
        } else if (!hasNextRound && phase === "stopped") {
          fixState = "skipped";
          fixGlyph = "–";
        } else if (!hasNextRound && phase === "failed") {
          fixState = "failed";
          fixGlyph = "✕";
        }
        const firstKey = roundTickets[0] || activeTickets[0] || null;
        const ticketListText = (roundTickets.length > 0 ? roundTickets : activeTickets).join(", ");
        nodes.push({
          label: rNum === 1 ? "Fix" : `Fix ${rNum}`,
          status: fixStatus,
          state: fixState,
          glyph: fixGlyph,
          tooltip: ticketListText
            ? `Fix Round ${rNum}: ${ticketListText} (click to open in Boss)`
            : `Fix Round ${rNum}: dispatching refactoring crews`,
          ticketKey: firstKey,
        });
      }
    }

    if (isRunning && phase === "auditing" && history.length < curRound) {
      const label = curRound === 1 ? "Audit" : `Re-Audit ${curRound}`;
      nodes.push({
        label,
        status: "Running…",
        state: "active",
        glyph: "●",
        tooltip: `${label} in progress (Round ${curRound})`,
        ticketKey: null,
      });
    }

    if (isRunning) {
      nodes.push({
        label: "Clean",
        status: "Target",
        state: "pending",
        glyph: "○",
        tooltip: "Loop completes cleanly when matching findings reach zero",
        ticketKey: null,
      });
    } else if (phase === "clean") {
      nodes.push({
        label: "Clean ✓",
        status: "0 matching",
        state: "passed",
        glyph: "✓",
        tooltip: "Refactor Until Clean succeeded with zero matching findings",
        ticketKey: null,
      });
    } else if (phase === "stalled") {
      nodes.push({
        label: "Stalled",
        status: "No progress",
        state: "warn",
        glyph: "!",
        tooltip: data.friction_summary || "Loop halted because findings did not change across rounds",
        ticketKey: null,
      });
    } else if (phase === "max_rounds_reached") {
      nodes.push({
        label: "Max Rounds",
        status: "Cap reached",
        state: "warn",
        glyph: "!",
        tooltip: data.friction_summary || "Loop reached configured maximum rounds",
        ticketKey: null,
      });
    } else if (phase === "stopped") {
      nodes.push({
        label: "Stopped",
        status: "Cancelled",
        state: "skipped",
        glyph: "–",
        tooltip: data.friction_summary || "Refactor loop was stopped",
        ticketKey: null,
      });
    } else if (phase === "failed") {
      nodes.push({
        label: "Failed",
        status: "Error",
        state: "failed",
        glyph: "✕",
        tooltip: data.last_error || data.friction_summary || "Refactor loop failed",
        ticketKey: null,
      });
    }

    return nodes;
  }

  function renderRefactorLoopWorkflowGraph(graphEl, data) {
    if (!graphEl) return false;
    const nodes = buildRefactorWorkflowNodes(data);
    if (nodes.length === 0) {
      clearNode(graphEl);
      graphEl.classList.add("hidden");
      return false;
    }

    const round = Math.max(1, Number(data.round) || 1);
    const maxRounds = Math.max(1, Number(data.max_rounds) || refLoopUi.maxRounds || 3);
    const trend = formatRefLoopTrend(data.history);
    const metaText = trend ? `Round ${round}/${maxRounds} · ${trend}` : `Round ${round}/${maxRounds}`;
    const hasClickable = nodes.some((n) => Boolean(n.ticketKey));

    const header = el("div", "workflow-graph-header");
    const headerLeft = el("div", "workflow-graph-header-left");
    headerLeft.appendChild(el("span", "workflow-graph-title", "Workflow"));
    headerLeft.appendChild(el("span", "workflow-graph-sep", "·"));
    headerLeft.appendChild(el("span", "workflow-graph-meta mono", metaText));
    header.appendChild(headerLeft);
    if (hasClickable) {
      header.appendChild(el("span", "workflow-graph-hint", "Click Fix to open ticket"));
    }

    const rail = el("div", "workflow-graph-rail");
    const canvas = el("div", "workflow-graph-canvas");
    const track = el("div", "workflow-graph-track");

    nodes.forEach((node, idx) => {
      if (idx > 0) {
        track.appendChild(createRefactorWorkflowArrow());
      }
      const clickable = Boolean(node.ticketKey);
      const tag = clickable ? "button" : "div";
      const nodeEl = el(
        tag,
        `wf-node crew-step-node is-${node.state}${clickable ? " is-clickable" : ""}`
      );
      if (clickable) {
        nodeEl.type = "button";
        nodeEl.addEventListener("click", () => {
          jumpFromRefactorLoopToTicket(node.ticketKey);
        });
      }
      if (node.tooltip) {
        setCustomTooltip(nodeEl, node.tooltip);
      }
      const head = el("span", "wf-node-head");
      const glyph = el("span", "wf-node-glyph", node.glyph || "○");
      glyph.setAttribute("aria-hidden", "true");
      head.appendChild(glyph);
      head.appendChild(el("span", "wf-node-label", node.label));
      nodeEl.appendChild(head);
      nodeEl.appendChild(el("span", "wf-node-status mono", node.status));
      track.appendChild(nodeEl);
    });

    canvas.appendChild(track);
    rail.appendChild(canvas);
    replaceNodeChildren(graphEl, header, rail);
    graphEl.classList.remove("hidden");
    return true;
  }

  function renderRefLoopContainer(container) {
    if (!container || typeof container.querySelector !== "function") {
      return;
    }
    const surface = container.getAttribute("data-ref-loop-surface") || "project";
    const data = refLoopUi.loopData;
    const isRunning = Boolean(data && data.running);
    const isBusy = Boolean(refLoopUi.busyAction);
    const phaseInfo = formatRefLoopPhaseBadge(data);
    const trendText = data ? formatRefLoopTrend(data.history) : "";
    const activeTickets =
      data && Array.isArray(data.active_ticket_keys)
        ? data.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
        : [];
    const frictionText =
      refLoopUi.inlineError ||
      (data && typeof data.friction_summary === "string" && data.friction_summary.trim()) ||
      (data && typeof data.last_error === "string" && data.last_error.trim()) ||
      "";
    const isDangerFriction = Boolean(refLoopUi.inlineError || phaseInfo.variant === "failed");

    const badgeEl = container.querySelector("[data-ref-loop-badge]");
    if (badgeEl) {
      badgeEl.className = `ref-loop-phase-badge is-${phaseInfo.variant}`;
      badgeEl.textContent = phaseInfo.text;
    }

    const trendEl = container.querySelector("[data-ref-loop-trend]");
    if (trendEl) {
      trendEl.textContent = trendText;
      trendEl.classList.toggle("hidden", !trendText);
    }

    const activeScope =
      isRunning && data && REF_LOOP_VALID_SCOPES.has(data.target_severity)
        ? data.target_severity
        : refLoopUi.targetSeverity;
    const activeRounds =
      isRunning && data && REF_LOOP_VALID_ROUNDS.has(Number(data.max_rounds))
        ? Number(data.max_rounds)
        : refLoopUi.maxRounds;

    const scopeBtns = container.querySelectorAll("[data-ref-loop-scope]");
    for (const btn of scopeBtns) {
      const val = btn.getAttribute("data-ref-loop-scope");
      const selected = val === activeScope;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-pressed", String(selected));
      btn.disabled = isRunning || isBusy;
    }

    const roundBtns = container.querySelectorAll("[data-ref-loop-rounds]");
    for (const btn of roundBtns) {
      const val = Number(btn.getAttribute("data-ref-loop-rounds"));
      const selected = val === activeRounds;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-pressed", String(selected));
      btn.disabled = isRunning || isBusy;
    }

    const idleBtnClass =
      surface === "audit" ? "btn-secondary ref-loop-toggle-btn" : "btn-accent ref-loop-toggle-btn";
    const toggleBtn = container.querySelector("[data-ref-loop-toggle]");
    if (toggleBtn) {
      toggleBtn.disabled = isBusy;
      if (refLoopUi.busyAction === "starting") {
        toggleBtn.className = idleBtnClass;
        toggleBtn.textContent = "Starting…";
      } else if (refLoopUi.busyAction === "stopping") {
        toggleBtn.className = "btn-danger-outline ref-loop-toggle-btn";
        toggleBtn.textContent = "Stopping…";
      } else if (isRunning) {
        toggleBtn.className = "btn-danger-outline ref-loop-toggle-btn";
        toggleBtn.textContent = "Stop Loop";
        setCustomTooltip(
          toggleBtn,
          "Stop the active refactor loop cleanly after the current check"
        );
      } else {
        toggleBtn.className = idleBtnClass;
        toggleBtn.textContent = "Start Refactor Loop";
        setCustomTooltip(
          toggleBtn,
          "Run autonomous Audit → Fix → Re-Audit rounds until matching refactoring findings reach zero"
        );
      }
    }

    const subrowEl = container.querySelector("[data-ref-loop-subrow]");
    const graphEl = container.querySelector("[data-ref-loop-graph]");
    const ticketsEl = container.querySelector("[data-ref-loop-tickets]");
    const frictionEl = container.querySelector("[data-ref-loop-friction]");

    const hasGraph = renderRefactorLoopWorkflowGraph(graphEl, data);
    const hasTickets = activeTickets.length > 0;
    const hasFriction = Boolean(frictionText);

    if (ticketsEl) {
      if (hasTickets) {
        const nodes = [el("span", "ref-loop-tickets-label", "Active fixes:")];
        for (const key of activeTickets) {
          const chip = el("button", "workload-resource-ticket", `${key} ↗`);
          chip.type = "button";
          setCustomTooltip(chip, `Inspect ${key} in Boss tab`);
          chip.addEventListener("click", () => {
            jumpFromRefactorLoopToTicket(key);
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
          ? "ref-loop-friction is-danger"
          : "ref-loop-friction";
      } else {
        frictionEl.textContent = "";
        frictionEl.className = "ref-loop-friction hidden";
      }
    }

    if (subrowEl) {
      subrowEl.classList.toggle("hidden", !hasGraph && !hasTickets && !hasFriction);
    }
  }

  function renderRefactorAuditLoopStrips() {
    for (const container of getRefLoopContainers()) {
      renderRefLoopContainer(container);
    }
  }

  function syncRefactorAuditLoopPoll(projectName) {
    const isRunning = Boolean(refLoopUi.loopData && refLoopUi.loopData.running);
    if (!isRunning || !isAnyRefLoopSurfaceOpenFor(projectName)) {
      stopRefactorAuditLoopPoll();
      return;
    }
    if (refLoopUi.pollTimerId === null) {
      refLoopUi.pollTimerId = window.setInterval(() => {
        if (!refLoopUi.project || !isAnyRefLoopSurfaceOpenFor(refLoopUi.project)) {
          stopRefactorAuditLoopPoll();
          return;
        }
        if (refLoopUi.busyAction) {
          return;
        }
        void fetchRefactorAuditLoopStatus(refLoopUi.project, { fromPoll: true });
      }, REF_LOOP_POLL_INTERVAL_MS);
    }
  }

  function applyRefactorAuditLoopData(projectName, data, { fromPoll = false } = {}) {
    if (!data || typeof data !== "object" || refLoopUi.project !== projectName) {
      return;
    }
    const prevHistoryLen = refLoopUi.lastHistoryLen;
    const prevPhase = refLoopUi.lastPhase;
    const nextHistoryLen = Array.isArray(data.history) ? data.history.length : 0;
    const nextPhase = String(data.phase || "idle").toLowerCase();

    refLoopUi.loopData = data;
    refLoopUi.lastHistoryLen = nextHistoryLen;
    refLoopUi.lastPhase = nextPhase;

    if (REF_LOOP_VALID_SCOPES.has(data.target_severity) && (data.running || !fromPoll)) {
      refLoopUi.targetSeverity = data.target_severity;
    }
    if (REF_LOOP_VALID_ROUNDS.has(Number(data.max_rounds)) && (data.running || !fromPoll)) {
      refLoopUi.maxRounds = Number(data.max_rounds);
    }

    renderRefactorAuditLoopStrips();
    syncRefactorAuditLoopPoll(projectName);

    const progressed = fromPoll && (nextHistoryLen > prevHistoryLen || nextPhase !== prevPhase);
    if (progressed) {
      if (
        typeof refAuditUi !== "undefined" &&
        refAuditUi &&
        refAuditUi.modalOpen &&
        refAuditUi.project === projectName &&
        typeof fetchRefactorAuditReportData === "function"
      ) {
        void fetchRefactorAuditReportData(projectName)
          .then(() => {
            if (refAuditUi.modalOpen && refAuditUi.project === projectName) {
              renderRefactorAuditModalBody();
            }
          })
          .catch(() => {});
      }
      if (
        state.projectModalOpen &&
        state.projectModalProject === projectName &&
        typeof refreshProjectRefactorAudit === "function"
      ) {
        void refreshProjectRefactorAudit(projectName, { resetReport: false });
      }
      if (typeof refreshDashboard === "function" && !data.running) {
        void refreshDashboard({ silent: true });
      }
    }
  }

  async function fetchRefactorAuditLoopStatus(projectName, { fromPoll = false } = {}) {
    if (!projectName || (refLoopUi.project === projectName && refLoopUi.busyAction)) {
      return null;
    }
    const reqSeq = (refLoopUi.fetchSeq += 1);
    try {
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectName)}/refactor-audit/loop`,
        { cache: "no-store" }
      );
      if (!resp.ok) {
        return null;
      }
      const data = await resp.json().catch(() => null);
      if (
        !data ||
        reqSeq !== refLoopUi.fetchSeq ||
        refLoopUi.project !== projectName ||
        !isAnyRefLoopSurfaceOpenFor(projectName)
      ) {
        return null;
      }
      applyRefactorAuditLoopData(projectName, data, { fromPoll });
      return data;
    } catch (_err) {
      return null;
    }
  }

  function loadProjectRefactorAuditLoop(projectName) {
    const trimmed = String(projectName || "").trim();
    if (!trimmed) {
      return;
    }
    if (refLoopUi.project === trimmed && refLoopUi.busyAction) {
      renderRefactorAuditLoopStrips();
      return;
    }
    stopRefactorAuditLoopPoll();
    if (refLoopUi.project !== trimmed) {
      refLoopUi.project = trimmed;
      refLoopUi.loopData = null;
      refLoopUi.inlineError = "";
      refLoopUi.busyAction = null;
      refLoopUi.lastHistoryLen = 0;
      refLoopUi.lastPhase = "idle";
      refLoopUi.targetSeverity = "medium";
      refLoopUi.maxRounds = 3;
    } else {
      refLoopUi.inlineError = "";
    }
    renderRefactorAuditLoopStrips();
    void fetchRefactorAuditLoopStatus(trimmed, { fromPoll: false });
  }

  async function toggleRefactorAuditLoop(surfaceHint = null) {
    const projectName =
      (surfaceHint === "audit" && typeof refAuditUi !== "undefined" && refAuditUi.project) ||
      refLoopUi.project ||
      state.projectModalProject;
    if (!projectName || refLoopUi.busyAction) {
      return;
    }
    const isRunning = Boolean(refLoopUi.loopData && refLoopUi.loopData.running);
    const reqSeq = (refLoopUi.fetchSeq += 1);
    refLoopUi.busyAction = isRunning ? "stopping" : "starting";
    refLoopUi.inlineError = "";
    renderRefactorAuditLoopStrips();

    const url = isRunning
      ? `/api/projects/${encodeURIComponent(projectName)}/refactor-audit/loop/stop`
      : `/api/projects/${encodeURIComponent(projectName)}/refactor-audit/loop/start`;
    const fetchOpts = isRunning
      ? { method: "POST", headers: { Accept: "application/json" } }
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({
            target_severity: refLoopUi.targetSeverity,
            max_rounds: refLoopUi.maxRounds,
          }),
        };

    try {
      const resp = await fetch(url, fetchOpts);
      const data = await resp.json().catch(() => null);
      if (reqSeq !== refLoopUi.fetchSeq || refLoopUi.project !== projectName) {
        return;
      }
      if (!resp.ok || !data) {
        refLoopUi.inlineError =
          (data && data.detail) ||
          `Unable to ${isRunning ? "stop" : "start"} refactor loop (HTTP ${resp.status}).`;
      } else {
        refLoopUi.inlineError = "";
        applyRefactorAuditLoopData(projectName, data, { fromPoll: false });
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      if (reqSeq !== refLoopUi.fetchSeq || refLoopUi.project !== projectName) {
        return;
      }
      refLoopUi.inlineError =
        err instanceof Error ? err.message : "Network error communicating with Refactor Loop API.";
    } finally {
      if (reqSeq === refLoopUi.fetchSeq && refLoopUi.project === projectName) {
        refLoopUi.busyAction = null;
        renderRefactorAuditLoopStrips();
      }
    }
  }

  function bindRefactorAuditLoopEvents() {
    for (const container of getRefLoopContainers()) {
      if (!container || typeof container.querySelectorAll !== "function") {
        continue;
      }
      const surfaceHint = container.getAttribute("data-ref-loop-surface");
      for (const btn of container.querySelectorAll("[data-ref-loop-scope]")) {
        btn.addEventListener("click", () => {
          if (refLoopUi.busyAction || (refLoopUi.loopData && refLoopUi.loopData.running)) {
            return;
          }
          const nextScope = btn.getAttribute("data-ref-loop-scope");
          if (REF_LOOP_VALID_SCOPES.has(nextScope)) {
            refLoopUi.targetSeverity = nextScope;
            refLoopUi.inlineError = "";
            renderRefactorAuditLoopStrips();
          }
        });
      }
      for (const btn of container.querySelectorAll("[data-ref-loop-rounds]")) {
        btn.addEventListener("click", () => {
          if (refLoopUi.busyAction || (refLoopUi.loopData && refLoopUi.loopData.running)) {
            return;
          }
          const nextRounds = Number(btn.getAttribute("data-ref-loop-rounds"));
          if (REF_LOOP_VALID_ROUNDS.has(nextRounds)) {
            refLoopUi.maxRounds = nextRounds;
            refLoopUi.inlineError = "";
            renderRefactorAuditLoopStrips();
          }
        });
      }
      const toggleBtn = container.querySelector("[data-ref-loop-toggle]");
      if (toggleBtn) {
        toggleBtn.addEventListener("click", () => {
          void toggleRefactorAuditLoop(surfaceHint);
        });
      }
    }
  }
