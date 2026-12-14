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

  const _refLoopController = createAuditLoopController({
    prefix: "ref",
    apiSlug: "refactor-audit",
    startEndpointSuffix: "/loop/start",
    startLabel: "Start Refactor Loop",
    startTooltip:
      "Run autonomous Audit → Fix → Re-Audit rounds until matching refactoring findings reach zero",
    stopTooltip: "Stop the active refactor loop cleanly after the current check",
    loopNoun: "refactor loop",
    apiLabel: "Refactor Loop API",
    auditSurfaceIdleBtnClass: "btn-secondary",
    getContainers() {
      const nodes = [];
      if (els.projectModalRefLoopStrip) {
        nodes.push(els.projectModalRefLoopStrip);
      }
      if (els.refAuditLoopStrip) {
        nodes.push(els.refAuditLoopStrip);
      }
      return nodes;
    },
    getAuditUi() {
      return typeof refAuditUi !== "undefined" ? refAuditUi : null;
    },
    closeAuditModal(opts) {
      if (typeof closeRefactorAuditModal === "function") {
        closeRefactorAuditModal(opts);
      }
    },
    fetchAuditReportData(projectName) {
      return typeof fetchRefactorAuditReportData === "function"
        ? fetchRefactorAuditReportData(projectName)
        : Promise.resolve(null);
    },
    renderAuditModalBody() {
      if (typeof renderRefactorAuditModalBody === "function") {
        renderRefactorAuditModalBody();
      }
    },
    refreshProjectAudit(projectName, opts) {
      if (typeof refreshProjectRefactorAudit === "function") {
        return refreshProjectRefactorAudit(projectName, opts);
      }
      return Promise.resolve();
    },
    renderExtraSubrow(container, data) {
      const graphEl = container.querySelector("[data-ref-loop-graph]");
      return renderRefactorLoopWorkflowGraph(graphEl, data);
    },
  });

  const refLoopUi = _refLoopController.ui;

  function getRefLoopContainers() {
    return _refLoopController.getContainers();
  }

  function isAnyRefLoopSurfaceOpenFor(projectName) {
    return _refLoopController.isAnySurfaceOpenFor(projectName);
  }

  function stopRefactorAuditLoopPoll() {
    _refLoopController.stopPoll();
  }

  function teardownRefactorAuditLoopIfClosed() {
    _refLoopController.teardownIfClosed();
  }

  function formatRefLoopPhaseBadge(data) {
    return _refLoopController.formatPhaseBadge(data);
  }

  function formatRefLoopTrend(history) {
    return _refLoopController.formatTrend(history);
  }

  function jumpFromRefactorLoopToTicket(ticketKey) {
    _refLoopController.jumpToTicket(ticketKey);
  }

  function renderRefLoopContainer(container) {
    _refLoopController.renderContainer(container);
  }

  function renderRefactorAuditLoopStrips() {
    _refLoopController.renderStrips();
  }

  function syncRefactorAuditLoopPoll(projectName) {
    _refLoopController.syncPoll(projectName);
  }

  function applyRefactorAuditLoopData(projectName, data, opts) {
    _refLoopController.applyData(projectName, data, opts);
  }

  function fetchRefactorAuditLoopStatus(projectName, opts) {
    return _refLoopController.fetchStatus(projectName, opts);
  }

  function loadProjectRefactorAuditLoop(projectName) {
    _refLoopController.loadLoop(projectName);
  }

  function toggleRefactorAuditLoop(surfaceHint = null) {
    return _refLoopController.toggleLoop(surfaceHint);
  }

  function bindRefactorAuditLoopEvents() {
    _refLoopController.bindEvents();
  }
