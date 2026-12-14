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

    const historyByRound = Object.create(null);
    let maxHistoryRound = 0;
    let peakFindings = 0;
    for (let idx = 0; idx < history.length; idx += 1) {
      const entry = history[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const rNum = Math.max(1, Number(entry.round) || idx + 1);
      historyByRound[rNum] = entry;
      if (rNum > maxHistoryRound) {
        maxHistoryRound = rNum;
      }
      const mCount = Math.max(0, Number(entry.matching_count) || 0);
      if (mCount > peakFindings) {
        peakFindings = mCount;
      }
    }
    const totalRounds = Math.max(1, round, maxHistoryRound);

    const graphRoot = el("div", "workflow-graph alm-workflow-graph");
    graphRoot.setAttribute("data-alm-graph", "true");

    // Header row: plain-English Loop Title · Round X of Y · Trend pill (no "bounce" jargon)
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
      setCustomTooltip(
        trendPill,
        `Matching ${sevLabel}+ findings per round (${trendText})`
      );
      headerLeft.appendChild(trendPill);
    }
    header.appendChild(headerLeft);
    header.appendChild(el("span", "workflow-graph-hint", "Click Audit or Crew Fix to inspect"));
    graphRoot.appendChild(header);

    const rail = el("div", "workflow-graph-rail alm-rounds-rail");
    const track = el("div", "workflow-graph-track alm-rounds-track");

    for (let r = 1; r <= totalRounds; r += 1) {
      const entry = historyByRound[r] || null;
      const isCurrent = r === totalRounds;
      const isPast = r < totalRounds;
      const matchCount = entry ? Math.max(0, Number(entry.matching_count) || 0) : null;
      const entryTickets =
        entry && Array.isArray(entry.ticket_keys)
          ? entry.ticket_keys.filter((k) => typeof k === "string" && k.trim())
          : [];
      const roundTickets =
        entryTickets.length > 0 ? entryTickets : isCurrent ? activeTickets : [];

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

      // Card Top Row: "Round N" (+ "Verify" tag on R2+ refactor) + crisp issue count badge
      const cardHead = el("div", "alm-round-card-head");
      const titleText = r === 1 ? "Round 1" : isRefactor ? `Round ${r} · Verify` : `Round ${r}`;
      cardHead.appendChild(el("span", "alm-round-card-title mono", titleText));

      let countPillText = "Pending";
      let countPillTone = "is-neutral";
      if (isCurrent && phase === "auditing" && isRunning) {
        countPillText = "Scanning…";
        countPillTone = "is-live";
      } else if (entry !== null) {
        if (matchCount === 0) {
          countPillText = "0 issues ✓";
          countPillTone = "is-clean";
        } else {
          countPillText = `${matchCount} ${matchCount === 1 ? "issue" : "issues"}`;
          countPillTone =
            isCurrent && (phase === "stalled" || phase === "max_rounds_reached")
              ? "is-warn"
              : "is-findings";
        }
      } else if (isCurrent && phase === "clean") {
        countPillText = "0 issues ✓";
        countPillTone = "is-clean";
      } else if (isCurrent && phase === "failed") {
        countPillText = "Failed";
        countPillTone = "is-danger";
      } else if (isCurrent && phase === "stopped") {
        countPillText = "Stopped";
        countPillTone = "is-neutral";
      }
      cardHead.appendChild(
        el("span", `alm-round-count-pill mono ${countPillTone}`, countPillText)
      );
      frame.appendChild(cardHead);

      // Visual shrinking bar: proportional to peak findings so convergence is visible at a glance
      const barTrack = el("div", "alm-round-bar-track");
      barTrack.setAttribute("aria-hidden", "true");
      let barPct = 0;
      let barTone = "is-neutral";
      if (isCurrent && phase === "auditing" && isRunning) {
        barPct = 100;
        barTone = "is-live";
      } else if (entry !== null) {
        if (matchCount === 0) {
          barPct = 100;
          barTone = "is-clean";
        } else {
          barPct = peakFindings > 0 ? Math.max(14, Math.round((matchCount / peakFindings) * 100)) : 100;
          barTone =
            isCurrent && (phase === "stalled" || phase === "max_rounds_reached")
              ? "is-warn"
              : "is-findings";
        }
      } else if (isCurrent && phase === "clean") {
        barPct = 100;
        barTone = "is-clean";
      }
      const barFill = el("span", `alm-round-bar-fill ${barTone}`);
      barFill.style.width = `${barPct}%`;
      barTrack.appendChild(barFill);
      frame.appendChild(barTrack);

      // Step track inside card: [Audit] -> [Crew Fix] (Crew Fix omitted when round ended clean/terminal)
      const stepsRow = el("div", "alm-round-steps");

      let auditWfState = "pending";
      let auditAlmState = "idle";
      let auditStatus = "Pending";
      let auditLiveStart = null;
      let auditGlyph = null;

      if (isCurrent && phase === "auditing" && isRunning) {
        auditWfState = "active";
        auditAlmState = "active";
        auditStatus = "Live";
        auditLiveStart = loop.updated_at || loop.started_at || null;
      } else if (entry !== null) {
        if (matchCount === 0) {
          auditWfState = "done";
          auditAlmState = "done";
          auditStatus = "Clean";
          auditGlyph = "✓";
        } else if (isCurrent && (phase === "stalled" || phase === "max_rounds_reached")) {
          auditWfState = "warn";
          auditAlmState = "warn";
          auditStatus = `${matchCount} left`;
          auditGlyph = "!";
        } else {
          // Finding issues during an audit is normal progress, NOT a red crash!
          auditWfState = "done";
          auditAlmState = isPast ? "done" : "warn";
          auditStatus = `Found ${matchCount}`;
          auditGlyph = "✓";
        }
      } else if (isCurrent && phase === "clean") {
        auditWfState = "done";
        auditAlmState = "done";
        auditStatus = "Clean";
      } else if (isCurrent && phase === "failed") {
        auditWfState = "fail";
        auditAlmState = "danger";
        auditStatus = "Error";
      } else if (isCurrent && phase === "stopped") {
        auditWfState = "pending";
        auditAlmState = "neutral";
        auditStatus = "Stopped";
      } else if (isPast) {
        auditWfState = "done";
        auditAlmState = "done";
        auditStatus = "Done";
      }

      const auditLabel = r === 1 ? "Audit" : "Re-Audit";
      const auditTooltip = entry
        ? `${typeLabel} ${auditLabel} (${sevLabel}+)\n${formatRoundCountsSummary(entry)}\nClick to open Audit Report`
        : `${typeLabel} ${auditLabel} (Round ${r}/${maxRounds} · ${sevLabel}+)\nClick to open Audit Report`;

      stepsRow.appendChild(
        _renderAlmWorkflowNode({
          label: auditLabel,
          statusText: auditStatus,
          wfState: auditWfState,
          almNode: r === 1 ? "auditor" : "re_audit",
          almState: auditAlmState,
          roundNum: r,
          glyph: auditGlyph,
          liveStartedAt: auditLiveStart,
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

        let fixWfState = "pending";
        let fixAlmState = "idle";
        let fixStatus = "Queued";
        let fixLiveStart = null;
        let fixLivePrefix = "Live · ";

        if (isPast) {
          fixWfState = "done";
          fixAlmState = "done";
          fixStatus =
            roundTickets.length > 1
              ? `${roundTickets.length} fixed`
              : roundTickets.length === 1
                ? `Fixed ${roundTickets[0]}`
                : "Fixed";
        } else if (isCurrent && phase === "fixing" && isRunning) {
          fixWfState = "active";
          fixAlmState = "active";
          fixStatus = "Filing…";
          fixLiveStart = loop.updated_at || loop.started_at || null;
          fixLivePrefix = "Filing · ";
        } else if (isCurrent && phase === "waiting_crews" && isRunning) {
          fixWfState = "active";
          fixAlmState = "active";
          const slot = crewSlots.length > 0 ? crewSlots[0] : null;
          const activeCount = crewSlots.length;
          fixStatus =
            activeCount > 1
              ? `${activeCount} crews`
              : slot
                ? `${slot.crew_id}`
                : roundTickets.length > 0
                  ? `${roundTickets.length} ${roundTickets.length === 1 ? "ticket" : "tickets"}`
                  : "Live";
          fixLiveStart = (slot && slot.started_at) || loop.updated_at || loop.started_at || null;
          fixLivePrefix =
            activeCount > 1
              ? `${activeCount} crews · `
              : slot
                ? `${slot.crew_id} · `
                : "Live · ";
        } else if (isCurrent && phase === "failed" && entry !== null) {
          fixWfState = "fail";
          fixAlmState = "danger";
          fixStatus = "Failed";
        } else if (isCurrent && phase === "stopped") {
          fixWfState = "pending";
          fixAlmState = "neutral";
          fixStatus = roundTickets.length > 0 ? `${roundTickets.length} stopped` : "Stopped";
        }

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
            statusText: fixStatus,
            wfState: fixWfState,
            almNode: "crew_fix",
            almState: fixAlmState,
            roundNum: r,
            liveStartedAt: fixLiveStart,
            livePrefix: fixLivePrefix,
            tooltip: fixTooltip,
            onClick: primaryTicket
              ? () => {
                  if (typeof navigateToTicketKey === "function") {
                    void navigateToTicketKey(primaryTicket);
                  }
                }
              : null,
          })
        );
      }

      frame.appendChild(stepsRow);
      track.appendChild(frame);

      // Clean forward connector arrow between rounds and into the outcome goal
      const outerArrow = el("span", "alm-round-connector", "→");
      outerArrow.setAttribute("aria-hidden", "true");
      track.appendChild(outerArrow);
    }

    // Right endcap: clear Outcome / Clean Goal node
    let termLabel = "Clean Goal";
    let termStatus = "0 issues";
    let termWfState = "pending";
    let termAlmState = "idle";
    let termGlyph = "○";
    if (phase === "clean") {
      termLabel = "Clean";
      termWfState = "done";
      termAlmState = "done";
      termStatus = "0 issues";
      termGlyph = "✓";
    } else if (phase === "stalled") {
      termLabel = "Stalled";
      termWfState = "warn";
      termAlmState = "warn";
      termStatus = "No change";
      termGlyph = "!";
    } else if (phase === "max_rounds_reached") {
      termLabel = "Round Cap";
      termWfState = "warn";
      termAlmState = "warn";
      termStatus = `${round}/${maxRounds} done`;
      termGlyph = "!";
    } else if (phase === "failed") {
      termLabel = "Failed";
      termWfState = "fail";
      termAlmState = "danger";
      termStatus = "Error";
      termGlyph = "✗";
    } else if (phase === "stopped") {
      termLabel = "Stopped";
      termWfState = "pending";
      termAlmState = "neutral";
      termStatus = `Round ${round}/${maxRounds}`;
      termGlyph = "■";
    }

    const goalNode = _renderAlmWorkflowNode({
      label: termLabel,
      statusText: termStatus,
      wfState: termWfState,
      almNode: "clean",
      almState: termAlmState,
      glyph: termGlyph,
      tooltip:
        phase === "clean"
          ? `Converged clean with 0 matching ${sevLabel}+ findings`
          : `Loop finishes cleanly once matching ${sevLabel}+ findings reach zero`,
    });
    goalNode.classList.add("alm-goal-node");
    track.appendChild(goalNode);

    rail.appendChild(track);
    graphRoot.appendChild(rail);
    return graphRoot;
  }
