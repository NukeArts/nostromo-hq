  /* ========================================================================
     Autonomous Audit Loops Meta-View — WORKFLOW-Style Round Graph (TKT-0140)
     Matches Boss inner WORKFLOW visual language (R1/R2/R3 cycle frames,
     crisp .wf-node state boxes, live elapsed tickers, and bottom bounce arcs).
     ======================================================================== */

  function formatRoundCountsSummary(entry) {
    if (!entry || typeof entry !== "object") {
      return "";
    }
    const counts = entry.counts && typeof entry.counts === "object" ? entry.counts : {};
    const order = [
      ["critical", "C"],
      ["high", "H"],
      ["medium", "M"],
      ["low", "L"],
    ];
    const chips = [];
    for (const [k, short] of order) {
      const n = Number(counts[k]) || 0;
      if (n > 0) {
        chips.push(`${short}:${n}`);
      }
    }
    const match = Number(entry.matching_count) || 0;
    const base = `Round ${entry.round || "?"}: ${match} matching`;
    return chips.length > 0 ? `${base} (${chips.join(" ")})` : base;
  }

  function deriveAuditLoopNodeStates(loop) {
    const phase = String((loop && loop.phase) || "idle").trim().toLowerCase();
    const round = Math.max(0, Number(loop && loop.round) || 0);
    const maxRounds = Math.max(1, Number(loop && loop.max_rounds) || 3);
    const history = Array.isArray(loop && loop.history) ? loop.history : [];
    const activeTickets = Array.isArray(loop && loop.active_ticket_keys)
      ? loop.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
      : [];
    const crewSlots = Array.isArray(loop && loop.active_crew_slots)
      ? loop.active_crew_slots.filter((s) => s && typeof s === "object")
      : [];
    const latestEntry = history.length > 0 ? history[history.length - 1] : null;
    const firstEntry = history.length > 0 ? history[0] : null;

    const states = {
      auditor: "idle",
      findings: "idle",
      crew_fix: "idle",
      re_audit: "idle",
      clean: "idle",
    };

    if (phase === "auditing") {
      if (round > 1) {
        states.auditor = "done";
        states.findings = "done";
        states.crew_fix = "done";
        states.re_audit = "active";
      } else {
        states.auditor = "active";
      }
    } else if (phase === "fixing") {
      states.auditor = "done";
      states.findings = "active";
    } else if (phase === "waiting_crews") {
      states.auditor = "done";
      states.findings = "done";
      states.crew_fix = "active";
    } else if (phase === "clean") {
      states.auditor = "done";
      states.findings = "done";
      states.crew_fix = "done";
      states.re_audit = "done";
      states.clean = "done";
    } else if (phase === "stalled" || phase === "max_rounds_reached") {
      states.auditor = "done";
      states.findings = "done";
      states.crew_fix = "done";
      states.re_audit = "warn";
    } else if (phase === "failed") {
      if (round > 1 || history.length > 1) {
        states.auditor = "done";
        states.findings = "done";
        states.crew_fix = "done";
        states.re_audit = "danger";
      } else if (history.length === 1 && activeTickets.length > 0) {
        states.auditor = "done";
        states.findings = "done";
        states.crew_fix = "danger";
      } else if (history.length === 1) {
        states.auditor = "done";
        states.findings = "danger";
      } else {
        states.auditor = "danger";
      }
    } else if (phase === "stopped") {
      if (round > 1 || history.length > 1) {
        states.auditor = "neutral";
        states.findings = "neutral";
        states.crew_fix = "neutral";
        states.re_audit = "neutral";
      } else if (history.length >= 1) {
        states.auditor = "neutral";
        states.findings = "neutral";
      } else {
        states.auditor = "neutral";
      }
    }

    const typeLabel = formatAuditLoopTypeLabel(loop && loop.loop_type);
    const sevLabel = String((loop && loop.target_severity) || "medium").toUpperCase();
    const latestMatch = latestEntry ? Number(latestEntry.matching_count) || 0 : 0;

    const subs = {
      auditor:
        states.auditor === "active"
          ? `R1 · ${sevLabel}+`
          : firstEntry
            ? `R1 · ${Number(firstEntry.matching_count) || 0} found`
            : `${typeLabel}`,
      findings:
        states.findings === "active"
          ? "Filing…"
          : latestEntry
            ? `${latestMatch} ${latestMatch === 1 ? "item" : "items"}`
            : "Pending",
      crew_fix:
        states.crew_fix === "active"
          ? crewSlots.length > 0
            ? `${crewSlots[0].crew_id}`
            : activeTickets.length > 0
              ? `${activeTickets.length} ${activeTickets.length === 1 ? "ticket" : "tickets"}`
              : "Running…"
          : activeTickets.length > 0
            ? `${activeTickets[0]}`
            : states.crew_fix === "done"
              ? "Verified"
              : "Pending",
      re_audit:
        states.re_audit === "active"
          ? `R${round}/${maxRounds}`
          : states.re_audit === "warn"
            ? phase === "stalled"
              ? "Stalled"
              : `Max ${maxRounds}/${maxRounds}`
            : round > 1
              ? `R${round}/${maxRounds}`
              : "Pending",
      clean:
        states.clean === "done"
          ? "0 issues"
          : phase === "stopped"
            ? "Stopped"
            : phase === "failed"
              ? "Failed"
              : "Target",
    };

    const historyLines = history.map((entry) => formatRoundCountsSummary(entry)).filter(Boolean);
    const historyBlock = historyLines.length > 0 ? `\n${historyLines.join("\n")}` : "";
    const tooltips = {
      auditor: `${typeLabel} Auditor (${sevLabel}+ threshold)${historyBlock}`,
      findings:
        historyLines.length > 0
          ? `Findings breakdown:${historyBlock}`
          : `Matching ${sevLabel}+ findings dispatched as fix tickets`,
      crew_fix:
        crewSlots.length > 0
          ? `Active Crew remediation:\n${crewSlots
              .map((s) => `${s.crew_id}: ${s.ticket_key}${s.stage ? ` (${s.stage})` : ""}`)
              .join("\n")}`
          : "Crew remediation execution stage for dispatched fix tickets",
      re_audit:
        round > 1
          ? `Re-Audit round ${round}/${maxRounds}${historyBlock}`
          : "Re-Audit verifies fixes after Crew remediation completes",
      clean:
        phase === "clean"
          ? `Loop converged clean with 0 matching ${sevLabel}+ findings`
          : `Loop finishes cleanly when matching ${sevLabel}+ findings reach zero`,
    };

    return { states, subs, tooltips };
  }

  function _openAuditLoopReportModal(loop, triggerEl = null) {
    if (!loop || !loop.project) {
      return;
    }
    if (String(loop.loop_type || "").toLowerCase() === "refactor") {
      if (typeof openProjectRefactorAuditReport === "function") {
        void openProjectRefactorAuditReport(loop.project, triggerEl);
      }
    } else if (typeof openProjectSecurityAuditReport === "function") {
      void openProjectSecurityAuditReport(loop.project, triggerEl);
    }
  }

  function _renderAlmWorkflowNode(opts) {
    const isClickable = typeof opts.onClick === "function";
    const tagName = isClickable ? "button" : "div";
    const wfState = opts.wfState || "pending";
    const cls = `wf-node crew-step-node alm-wf-node is-${wfState}${isClickable ? " is-clickable" : ""}`;
    const nodeEl = el(tagName, cls);
    if (isClickable) {
      nodeEl.type = "button";
      nodeEl.addEventListener("click", opts.onClick);
    } else {
      nodeEl.tabIndex = 0;
    }
    if (opts.almNode) {
      nodeEl.setAttribute("data-alm-node", opts.almNode);
    }
    if (opts.almState) {
      nodeEl.setAttribute("data-alm-state", opts.almState);
    }
    if (opts.roundNum) {
      nodeEl.setAttribute("data-alm-round", `R${opts.roundNum}`);
    }
    if (wfState === "active") {
      nodeEl.setAttribute("aria-current", "step");
    }
    if (opts.tooltip) {
      setCustomTooltip(nodeEl, opts.tooltip);
    }

    const head = el("span", "wf-node-head");
    const glyphChar =
      opts.glyph ||
      (wfState === "done"
        ? "✓"
        : wfState === "active"
          ? "●"
          : wfState === "fail"
            ? "✗"
            : "○");
    const glyph = el("span", "wf-node-glyph", glyphChar);
    glyph.setAttribute("aria-hidden", "true");
    head.appendChild(glyph);
    head.appendChild(el("span", "wf-node-label", opts.label));
    nodeEl.appendChild(head);

    const statusSpan = el("span", "wf-node-status mono", opts.statusText || "");
    if (wfState === "active" && opts.liveStartedAt) {
      const sec = computeElapsedSeconds(opts.liveStartedAt);
      const prefix = opts.livePrefix || "Live · ";
      statusSpan.textContent = `${prefix}${formatCompactElapsed(sec)}`;
      statusSpan.setAttribute("data-crew-elapsed-run", opts.liveStartedAt);
      statusSpan.setAttribute("data-crew-elapsed-prefix", prefix);
    }
    nodeEl.appendChild(statusSpan);
    return nodeEl;
  }

  function indexRoundHistory(history) {
    const historyByRound = Object.create(null);
    let maxHistoryRound = 0;
    let peakFindings = 0;
    for (let idx = 0; idx < history.length; idx += 1) {
      const entry = history[idx];
      if (!entry || typeof entry !== "object") continue;
      const rNum = Math.max(1, Number(entry.round) || idx + 1);
      historyByRound[rNum] = entry;
      if (rNum > maxHistoryRound) maxHistoryRound = rNum;
      const mCount = Math.max(0, Number(entry.matching_count) || 0);
      if (mCount > peakFindings) peakFindings = mCount;
    }
    return { historyByRound, maxHistoryRound, peakFindings };
  }

  function _resolveRoundCountBadge(roundData, ctx) {
    const { entry, isCurrent, matchCount } = roundData;
    const { phase, isRunning, peakFindings } = ctx;
    if (isCurrent && phase === "auditing" && isRunning) {
      return { text: "Scanning…", tone: "is-live", barPct: 100, barTone: "is-live" };
    }
    if (entry !== null) {
      if (matchCount === 0) {
        return { text: "0 issues ✓", tone: "is-clean", barPct: 100, barTone: "is-clean" };
      }
      const warnTerminal = isCurrent && (phase === "stalled" || phase === "max_rounds_reached");
      const tone = warnTerminal ? "is-warn" : "is-findings";
      const barPct =
        peakFindings > 0 ? Math.max(14, Math.round((matchCount / peakFindings) * 100)) : 100;
      return {
        text: `${matchCount} ${matchCount === 1 ? "issue" : "issues"}`,
        tone,
        barPct,
        barTone: tone,
      };
    }
    if (isCurrent && phase === "clean") {
      return { text: "0 issues ✓", tone: "is-clean", barPct: 100, barTone: "is-clean" };
    }
    if (isCurrent && phase === "failed") {
      return { text: "Failed", tone: "is-danger", barPct: 0, barTone: "is-neutral" };
    }
    if (isCurrent && phase === "stopped") {
      return { text: "Stopped", tone: "is-neutral", barPct: 0, barTone: "is-neutral" };
    }
    return { text: "Pending", tone: "is-neutral", barPct: 0, barTone: "is-neutral" };
  }

  function _resolveRoundAuditStep(roundData, ctx) {
    const { entry, isCurrent, isPast, matchCount } = roundData;
    const { loop, phase, isRunning } = ctx;
    if (isCurrent && phase === "auditing" && isRunning) {
      return {
        wfState: "active",
        almState: "active",
        statusText: "Live",
        liveStart: loop.updated_at || loop.started_at || null,
        glyph: null,
      };
    }
    if (entry !== null) {
      if (matchCount === 0) {
        return { wfState: "done", almState: "done", statusText: "Clean", liveStart: null, glyph: "✓" };
      }
      if (isCurrent && (phase === "stalled" || phase === "max_rounds_reached")) {
        return {
          wfState: "warn",
          almState: "warn",
          statusText: `${matchCount} left`,
          liveStart: null,
          glyph: "!",
        };
      }
      return {
        wfState: "done",
        almState: isPast ? "done" : "warn",
        statusText: `Found ${matchCount}`,
        liveStart: null,
        glyph: "✓",
      };
    }
    if (isCurrent && phase === "clean") {
      return { wfState: "done", almState: "done", statusText: "Clean", liveStart: null, glyph: null };
    }
    if (isCurrent && phase === "failed") {
      return { wfState: "fail", almState: "danger", statusText: "Error", liveStart: null, glyph: null };
    }
    if (isCurrent && phase === "stopped") {
      return {
        wfState: "pending",
        almState: "neutral",
        statusText: "Stopped",
        liveStart: null,
        glyph: null,
      };
    }
    if (isPast) {
      return { wfState: "done", almState: "done", statusText: "Done", liveStart: null, glyph: null };
    }
    return { wfState: "pending", almState: "idle", statusText: "Pending", liveStart: null, glyph: null };
  }

  function _resolveRoundFixStep(roundData, ctx) {
    const { entry, isCurrent, isPast, roundTickets } = roundData;
    const { loop, phase, isRunning, crewSlots } = ctx;
    if (isPast) {
      const statusText =
        roundTickets.length > 1
          ? `${roundTickets.length} fixed`
          : roundTickets.length === 1
            ? `Fixed ${roundTickets[0]}`
            : "Fixed";
      return { wfState: "done", almState: "done", statusText, liveStart: null, livePrefix: "Live · " };
    }
    if (isCurrent && phase === "fixing" && isRunning) {
      return {
        wfState: "active",
        almState: "active",
        statusText: "Filing…",
        liveStart: loop.updated_at || loop.started_at || null,
        livePrefix: "Filing · ",
      };
    }
    if (isCurrent && phase === "waiting_crews" && isRunning) {
      const slot = crewSlots.length > 0 ? crewSlots[0] : null;
      const activeCount = crewSlots.length;
      const statusText =
        activeCount > 1
          ? `${activeCount} crews`
          : slot
            ? `${slot.crew_id}`
            : roundTickets.length > 0
              ? `${roundTickets.length} ${roundTickets.length === 1 ? "ticket" : "tickets"}`
              : "Live";
      const livePrefix =
        activeCount > 1 ? `${activeCount} crews · ` : slot ? `${slot.crew_id} · ` : "Live · ";
      return {
        wfState: "active",
        almState: "active",
        statusText,
        liveStart: (slot && slot.started_at) || loop.updated_at || loop.started_at || null,
        livePrefix,
      };
    }
    if (isCurrent && phase === "failed" && entry !== null) {
      return { wfState: "fail", almState: "danger", statusText: "Failed", liveStart: null, livePrefix: "Live · " };
    }
    if (isCurrent && phase === "stopped") {
      return {
        wfState: "pending",
        almState: "neutral",
        statusText: roundTickets.length > 0 ? `${roundTickets.length} stopped` : "Stopped",
        liveStart: null,
        livePrefix: "Live · ",
      };
    }
    return { wfState: "pending", almState: "idle", statusText: "Queued", liveStart: null, livePrefix: "Live · " };
  }

  function buildConvergenceRoundCard(roundData, ctx) {
    const { r, entry, isCurrent, isPast, matchCount, roundTickets } = roundData;
    const { loop, phase, isRunning, isRefactor, typeLabel, sevLabel, maxRounds, crewSlots } = ctx;
    const roundEndedClean =
      (entry !== null && matchCount === 0 && roundTickets.length === 0) ||
      (isCurrent && phase === "clean" && roundTickets.length === 0);
    const roundEndedTerminalNoFix =
      isCurrent &&
      (phase === "stalled" || phase === "max_rounds_reached" || phase === "stopped") &&
      roundTickets.length === 0;

    const cardStateCls =
      isCurrent && isRunning
        ? " is-active"
        : roundEndedClean
          ? " is-clean"
          : isCurrent && phase === "failed"
            ? " is-failed"
            : isCurrent && (phase === "stalled" || phase === "max_rounds_reached")
              ? " is-warn"
              : isPast
                ? " is-past"
                : "";
    const frame = el("div", `alm-round-frame alm-round-card${cardStateCls}`);
    frame.setAttribute("data-cycle", String(r));
    frame.setAttribute("data-alm-round-frame", `R${r}`);

    const cardHead = el("div", "alm-round-card-head");
    const titleText = r === 1 ? "Round 1" : isRefactor ? `Round ${r} · Verify` : `Round ${r}`;
    cardHead.appendChild(el("span", "alm-round-card-title mono", titleText));
    const badge = _resolveRoundCountBadge(roundData, ctx);
    cardHead.appendChild(el("span", `alm-round-count-pill mono ${badge.tone}`, badge.text));
    frame.appendChild(cardHead);

    const barTrack = el("div", "alm-round-bar-track");
    barTrack.setAttribute("aria-hidden", "true");
    const barFill = el("span", `alm-round-bar-fill ${badge.barTone}`);
    barFill.style.width = `${badge.barPct}%`;
    barTrack.appendChild(barFill);
    frame.appendChild(barTrack);

    const stepsRow = el("div", "alm-round-steps");
    const auditStep = _resolveRoundAuditStep(roundData, ctx);
    const auditLabel = r === 1 ? "Audit" : "Re-Audit";
    const auditTooltip = entry
      ? `${typeLabel} ${auditLabel} (${sevLabel}+)\n${formatRoundCountsSummary(entry)}\nClick to open Audit Report`
      : `${typeLabel} ${auditLabel} (Round ${r}/${maxRounds} · ${sevLabel}+)\nClick to open Audit Report`;

    stepsRow.appendChild(
      _renderAlmWorkflowNode({
        label: auditLabel,
        statusText: auditStep.statusText,
        wfState: auditStep.wfState,
        almNode: r === 1 ? "auditor" : "re_audit",
        almState: auditStep.almState,
        roundNum: r,
        glyph: auditStep.glyph,
        liveStartedAt: auditStep.liveStart,
        livePrefix: "Live · ",
        tooltip: auditTooltip,
        onClick: (ev) =>
          _openAuditLoopReportModal(loop, ev && ev.currentTarget ? ev.currentTarget : null),
      })
    );

    if (!roundEndedClean && !roundEndedTerminalNoFix) {
      const innerArrow = el("span", "alm-step-arrow", "→");
      innerArrow.setAttribute("aria-hidden", "true");
      stepsRow.appendChild(innerArrow);

      const fixStep = _resolveRoundFixStep(roundData, ctx);
      const primaryTicket = roundTickets.length === 1 ? roundTickets[0] : null;
      const fixTooltip =
        crewSlots.length > 0 && isCurrent
          ? `Active Crew fixes:\n${crewSlots
              .map((s) => `${s.crew_id}: ${s.ticket_key}${s.stage ? ` (${s.stage})` : ""}`)
              .join("\n")}\nClick a ticket chip below to inspect its workflow`
          : roundTickets.length > 1
            ? `Round ${r} fix tickets (${roundTickets.length}): ${roundTickets.join(", ")}\nPick a ticket chip below to open in Boss`
            : primaryTicket
              ? `Round ${r} fix ticket: ${primaryTicket}\nClick to open ${primaryTicket} in Boss`
              : "Crews fix all matching findings before the next verification round";

      stepsRow.appendChild(
        _renderAlmWorkflowNode({
          label: "Crew Fix",
          statusText: fixStep.statusText,
          wfState: fixStep.wfState,
          almNode: "crew_fix",
          almState: fixStep.almState,
          roundNum: r,
          liveStartedAt: fixStep.liveStart,
          livePrefix: fixStep.livePrefix,
          tooltip: fixTooltip,
          onClick: primaryTicket
            ? () => {
                if (typeof navigateToTicketKey === "function") void navigateToTicketKey(primaryTicket);
              }
            : null,
        })
      );
    }

    frame.appendChild(stepsRow);
    return frame;
  }

  function buildActiveLoopFooter(loop, activeTickets, crewSlots) {
    const phase = String((loop && loop.phase) || "idle").trim().toLowerCase();
    const round = Math.max(1, Number(loop && loop.round) || 1);
    const maxRounds = Math.max(1, Number(loop && loop.max_rounds) || 3);
    const sevLabel = String((loop && loop.target_severity) || "medium").toUpperCase();

    const outcomes = {
      clean: { label: "Clean", wfState: "done", almState: "done", status: "0 issues", glyph: "✓" },
      stalled: { label: "Stalled", wfState: "warn", almState: "warn", status: "No change", glyph: "!" },
      max_rounds_reached: {
        label: "Round Cap",
        wfState: "warn",
        almState: "warn",
        status: `${round}/${maxRounds} done`,
        glyph: "!",
      },
      failed: { label: "Failed", wfState: "fail", almState: "danger", status: "Error", glyph: "✗" },
      stopped: {
        label: "Stopped",
        wfState: "pending",
        almState: "neutral",
        status: `Round ${round}/${maxRounds}`,
        glyph: "■",
      },
    };
    const term = outcomes[phase] || {
      label: "Clean Goal",
      wfState: "pending",
      almState: "idle",
      status: "0 issues",
      glyph: "○",
    };

    const goalNode = _renderAlmWorkflowNode({
      label: term.label,
      statusText: term.status,
      wfState: term.wfState,
      almNode: "clean",
      almState: term.almState,
      glyph: term.glyph,
      tooltip:
        phase === "clean"
          ? `Converged clean with 0 matching ${sevLabel}+ findings`
          : `Loop finishes cleanly once matching ${sevLabel}+ findings reach zero`,
    });
    goalNode.classList.add("alm-goal-node");
    return goalNode;
  }

  function buildAuditLoopMetaSvg(loop) {
    const phase = String((loop && loop.phase) || "idle").trim().toLowerCase();
    const isRunning = Boolean(loop && loop.running);
    const round = Math.max(1, Number(loop && loop.round) || 1);
    const maxRounds = Math.max(1, Number(loop && loop.max_rounds) || 3);
    const history = Array.isArray(loop && loop.history) ? loop.history : [];
    const activeTickets = Array.isArray(loop && loop.active_ticket_keys)
      ? loop.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
      : [];
    const crewSlots = Array.isArray(loop && loop.active_crew_slots)
      ? loop.active_crew_slots.filter((s) => s && typeof s === "object")
      : [];
    const typeLabel = formatAuditLoopTypeLabel(loop && loop.loop_type);
    const isRefactor = String((loop && loop.loop_type) || "").toLowerCase() === "refactor";
    const sevLabel = String((loop && loop.target_severity) || "medium").toUpperCase();
    const phaseInfo = formatAuditLoopPhaseInfo(loop);
    const trendText = formatAuditLoopTrend(history);

    const { historyByRound, maxHistoryRound, peakFindings } = indexRoundHistory(history);
    const totalRounds = Math.max(1, round, maxHistoryRound);

    const graphRoot = el("div", "workflow-graph alm-workflow-graph");
    graphRoot.setAttribute("data-alm-graph", "true");

    const header = el("div", "workflow-graph-header alm-flow-header");
    const headerLeft = el("div", "workflow-graph-header-left alm-flow-header-left");
    headerLeft.appendChild(
      el("span", "workflow-graph-title", `${typeLabel} Loop · ${sevLabel}+`)
    );
    const sep = el("span", "workflow-graph-sep", "·");
    sep.setAttribute("aria-hidden", "true");
    headerLeft.appendChild(sep);
    headerLeft.appendChild(
      el(
        "span",
        "workflow-graph-meta mono",
        `Round ${Math.min(round, maxRounds)} of ${maxRounds} · ${isRunning ? "Live" : phaseInfo.text}`
      )
    );
    if (trendText) {
      const trendTone =
        phase === "clean"
          ? "is-clean"
          : phase === "stalled" || phase === "max_rounds_reached"
            ? "is-warn"
            : phase === "failed"
              ? "is-danger"
              : "is-progress";
      const trendPill = el("span", `alm-trend-pill mono ${trendTone}`, trendText);
      trendPill.setAttribute("data-alm-trend", "true");
      setCustomTooltip(trendPill, `Matching ${sevLabel}+ findings per round (${trendText})`);
      headerLeft.appendChild(trendPill);
    }
    header.appendChild(headerLeft);
    header.appendChild(el("span", "workflow-graph-hint", "Click Audit or Crew Fix to inspect"));
    graphRoot.appendChild(header);

    const rail = el("div", "workflow-graph-rail alm-rounds-rail");
    const track = el("div", "workflow-graph-track alm-rounds-track");
    const ctx = {
      loop, phase, isRunning, isRefactor, typeLabel, sevLabel, maxRounds, crewSlots, peakFindings,
    };

    for (let r = 1; r <= totalRounds; r += 1) {
      const entry = historyByRound[r] || null;
      const isCurrent = r === totalRounds;
      const entryTickets =
        entry && Array.isArray(entry.ticket_keys)
          ? entry.ticket_keys.filter((k) => typeof k === "string" && k.trim())
          : [];
      const roundData = {
        r,
        entry,
        isCurrent,
        isPast: r < totalRounds,
        matchCount: entry ? Math.max(0, Number(entry.matching_count) || 0) : null,
        roundTickets: entryTickets.length > 0 ? entryTickets : isCurrent ? activeTickets : [],
      };
      track.appendChild(buildConvergenceRoundCard(roundData, ctx));
      const outerArrow = el("span", "alm-round-connector", "→");
      outerArrow.setAttribute("aria-hidden", "true");
      track.appendChild(outerArrow);
    }

    track.appendChild(buildActiveLoopFooter(loop, activeTickets, crewSlots));
    rail.appendChild(track);
    graphRoot.appendChild(rail);
    return graphRoot;
  }
