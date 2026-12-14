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
    const bounceCount = Math.max(0, Number(loop && loop.bounce_count) || 0);
    const history = Array.isArray(loop && loop.history) ? loop.history : [];
    const activeTickets = Array.isArray(loop && loop.active_ticket_keys)
      ? loop.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
      : [];
    const crewSlots = Array.isArray(loop && loop.active_crew_slots)
      ? loop.active_crew_slots.filter((s) => s && typeof s === "object")
      : [];
    const typeLabel = formatAuditLoopTypeLabel(loop && loop.loop_type);
    const sevLabel = String((loop && loop.target_severity) || "medium").toUpperCase();
    const phaseInfo = formatAuditLoopPhaseInfo(loop);
    const trendText = formatAuditLoopTrend(history);

    const historyByRound = Object.create(null);
    let maxHistoryRound = 0;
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
    }
    const totalRounds = Math.max(1, round, maxHistoryRound);

    const graphRoot = el("div", "workflow-graph alm-workflow-graph");
    graphRoot.setAttribute("data-alm-graph", "true");

    // Header row matching Boss WORKFLOW header identically
    const header = el("div", "workflow-graph-header");
    const headerLeft = el("div", "workflow-graph-header-left");
    headerLeft.appendChild(el("span", "workflow-graph-title", `${typeLabel} Loop`));
    const sep = el("span", "workflow-graph-sep", "·");
    sep.setAttribute("aria-hidden", "true");
    headerLeft.appendChild(sep);
    const summaryParts = [
      `${totalRounds} ${totalRounds === 1 ? "round" : "rounds"}`,
    ];
    if (bounceCount > 0) {
      summaryParts.push(`${bounceCount} ${bounceCount === 1 ? "bounce" : "bounces"}`);
    }
    summaryParts.push(isRunning ? "Live" : phaseInfo.text);
    headerLeft.appendChild(el("span", "workflow-graph-meta mono", summaryParts.join(" · ")));
    header.appendChild(headerLeft);
    header.appendChild(el("span", "workflow-graph-hint", "Click node to inspect"));
    graphRoot.appendChild(header);

    const rail = el("div", "workflow-graph-rail");
    const canvas = el("div", "workflow-graph-canvas");
    const track = el("div", "workflow-graph-track");

    const roundCenters = [];
    let cursorX = 0;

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

      const frameActive = isCurrent && isRunning;
      const frameFailed =
        isCurrent &&
        (phase === "failed" || phase === "stalled" || phase === "max_rounds_reached");
      const frameCls = `workflow-cycle-frame alm-round-frame${
        frameFailed ? " is-failed" : frameActive ? " is-active" : ""
      }`;
      const frame = el("div", frameCls);
      frame.setAttribute("data-cycle", String(r));
      frame.setAttribute("data-alm-round-frame", `R${r}`);

      const tag = el("span", "workflow-cycle-tag mono", `R${r}`);
      tag.setAttribute("aria-hidden", "true");
      frame.appendChild(tag);

      // 1. Auditor / Re-Audit node inside frame Rr
      let auditWfState = "pending";
      let auditAlmState = "idle";
      let auditStatus = "Pending";
      let auditLiveStart = null;

      if (isCurrent && phase === "auditing" && isRunning) {
        auditWfState = "active";
        auditAlmState = "active";
        auditStatus = "Live";
        auditLiveStart = loop.updated_at || loop.started_at || null;
      } else if (entry !== null) {
        if (matchCount === 0) {
          auditWfState = "done";
          auditAlmState = "done";
          auditStatus = "Clean · 0";
        } else if (isCurrent && (phase === "stalled" || phase === "max_rounds_reached")) {
          auditWfState = "fail";
          auditAlmState = "warn";
          auditStatus = `${matchCount} left`;
        } else {
          auditWfState = "fail";
          auditAlmState = isPast ? "done" : "warn";
          auditStatus = `${matchCount} ${matchCount === 1 ? "finding" : "findings"}`;
        }
      } else if (isCurrent && phase === "clean") {
        auditWfState = "done";
        auditAlmState = "done";
        auditStatus = "Clean · 0";
      } else if (isCurrent && phase === "failed") {
        auditWfState = "fail";
        auditAlmState = "danger";
        auditStatus = "Failed";
      } else if (isCurrent && phase === "stopped") {
        auditWfState = "pending";
        auditAlmState = "neutral";
        auditStatus = "Stopped";
      } else if (isPast) {
        auditWfState = "done";
        auditAlmState = "done";
        auditStatus = "Done";
      }

      const auditLabel = r === 1 ? "Auditor" : "Re-Audit";
      const auditTooltip = entry
        ? `${typeLabel} ${auditLabel} (${sevLabel}+)\n${formatRoundCountsSummary(entry)}\nClick to open Audit Report`
        : `${typeLabel} ${auditLabel} (Round ${r}/${maxRounds} · ${sevLabel}+)\nClick to open Audit Report`;

      frame.appendChild(
        _renderAlmWorkflowNode({
          label: auditLabel,
          statusText: auditStatus,
          wfState: auditWfState,
          almNode: r === 1 ? "auditor" : "re_audit",
          almState: auditAlmState,
          roundNum: r,
          liveStartedAt: auditLiveStart,
          livePrefix: "Live · ",
          tooltip: auditTooltip,
          onClick: (ev) => _openAuditLoopReportModal(loop, ev && ev.currentTarget ? ev.currentTarget : null),
        })
      );

      // 2. Crew Fix node inside frame Rr (skip only when this round already audited Clean with 0 issues)
      const roundEndedClean =
        (entry !== null && matchCount === 0 && roundTickets.length === 0) ||
        (isCurrent && phase === "clean" && roundTickets.length === 0);

      let frameWidth = 104;
      if (!roundEndedClean) {
        frame.appendChild(createWorkflowForwardArrowSvg());
        let fixWfState = "pending";
        let fixAlmState = "idle";
        let fixStatus = "Pending";
        let fixLiveStart = null;
        let fixLivePrefix = "Live · ";

        if (isPast) {
          fixWfState = "done";
          fixAlmState = "done";
          fixStatus = roundTickets.length > 0 ? `Done · ${roundTickets[0]}` : "Done";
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
          fixStatus = slot ? `${slot.crew_id}` : "Live";
          fixLiveStart = (slot && slot.started_at) || loop.updated_at || loop.started_at || null;
          fixLivePrefix = slot ? `${slot.crew_id} · ` : "Live · ";
        } else if (isCurrent && phase === "failed" && entry !== null) {
          fixWfState = "fail";
          fixAlmState = "danger";
          fixStatus = "Failed";
        } else if (isCurrent && phase === "stopped") {
          fixWfState = "pending";
          fixAlmState = "neutral";
          fixStatus = roundTickets.length > 0 ? roundTickets[0] : "Stopped";
        } else if (isCurrent && (phase === "stalled" || phase === "max_rounds_reached")) {
          fixWfState = "fail";
          fixAlmState = "warn";
          fixStatus = phase === "stalled" ? "Stalled" : `Max ${maxRounds}`;
        }

        const primaryTicket = roundTickets.length === 1 ? roundTickets[0] : null;
        const fixTooltip =
          crewSlots.length > 0 && isCurrent
            ? `Crew Remediation:\n${crewSlots
                .map((s) => `${s.crew_id}: ${s.ticket_key}${s.stage ? ` (${s.stage})` : ""}`)
                .join("\n")}\nUse a ticket chip below to inspect its workflow`
            : roundTickets.length > 1
              ? `Round ${r} fix tickets (${roundTickets.length}): ${roundTickets.join(", ")}\nPick a ticket chip below to open it in Boss Tickets`
              : primaryTicket
                ? `Round ${r} fix ticket: ${primaryTicket}\nClick to select ${primaryTicket} in Boss Tickets below`
                : "Crew executes full Spec → Dev → QA (+ UI) pipeline on filed findings";

        frame.appendChild(
          _renderAlmWorkflowNode({
            label: "Crew Fix",
            statusText:
              isPast && roundTickets.length > 1
                ? `Done · ${roundTickets.length} tickets`
                : fixStatus,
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
        frameWidth = 212;
      }

      roundCenters.push({
        round: r,
        auditX: cursorX + 52,
        endX: cursorX + frameWidth - 44,
      });

      track.appendChild(frame);
      track.appendChild(createWorkflowForwardArrowSvg());
      cursorX += frameWidth + 24;
    }

    // Terminal Clean / Outcome node (matches Ship node in Boss WORKFLOW)
    let termLabel = "Clean";
    let termStatus = "Pending";
    let termWfState = "pending";
    let termAlmState = "idle";
    if (phase === "clean") {
      termWfState = "done";
      termAlmState = "done";
      termStatus = "Done · 0";
    } else if (phase === "stalled") {
      termLabel = "Stalled";
      termWfState = "fail";
      termAlmState = "warn";
      termStatus = "No progress";
    } else if (phase === "max_rounds_reached") {
      termLabel = "Max Rounds";
      termWfState = "fail";
      termAlmState = "warn";
      termStatus = `R${round}/${maxRounds}`;
    } else if (phase === "failed") {
      termLabel = "Failed";
      termWfState = "fail";
      termAlmState = "danger";
      termStatus = "Error";
    } else if (phase === "stopped") {
      termLabel = "Stopped";
      termWfState = "pending";
      termAlmState = "neutral";
      termStatus = `R${round}/${maxRounds}`;
    }

    track.appendChild(
      _renderAlmWorkflowNode({
        label: termLabel,
        statusText: termStatus,
        wfState: termWfState,
        almNode: "clean",
        almState: termAlmState,
        tooltip:
          phase === "clean"
            ? `Converged clean with 0 matching ${sevLabel}+ findings`
            : `Loop completes cleanly once matching ${sevLabel}+ findings reach zero`,
      })
    );
    const estimatedTotalW = Math.max(360, cursorX + 104);
    canvas.appendChild(track);

    // Bottom throw-back bounce lane (identical to WORKFLOW's .workflow-bounce-lane)
    const showBounceArc = bounceCount > 0 || totalRounds > 1;
    if (showBounceArc) {
      const lane = el("div", "workflow-bounce-lane alm-bounce-lane");
      const bounceSvg = createWorkflowSvgEl("svg", {
        class: "workflow-bounce-svg alm-bounce-svg",
        height: "28",
        viewBox: `0 0 ${estimatedTotalW} 28`,
        role: "img",
        "aria-label": `${bounceCount} audit loop bounces`,
      });

      const fromCenter = roundCenters[0] || { endX: 160 };
      const toCenter =
        roundCenters.length > 1 ? roundCenters[roundCenters.length - 1] : { auditX: 48 };
      const x1 = roundCenters.length > 1 ? fromCenter.endX : fromCenter.endX;
      const x2 = roundCenters.length > 1 ? toCenter.auditX : Math.max(36, fromCenter.auditX);
      const midX = Math.round((x1 + x2) / 2);
      const bounceNoun = bounceCount === 1 ? "bounce" : "bounces";
      const bounceLabelText = trendText
        ? `${trendText} · ${bounceCount} ${bounceNoun}`
        : `Round ${round}/${maxRounds} · ${bounceCount} ${bounceNoun}`;

      const grp = createWorkflowSvgEl("g", {
        class: "workflow-bounce-group alm-svg-bounce",
        "data-alm-bounce-arc": "true",
        tabindex: "0",
      });
      setCustomTooltip(
        grp,
        `Auditor bounced findings back for remediation ${bounceCount} ${bounceNoun}${
          trendText ? `\nTrend: ${trendText}` : ""
        }`
      );
      grp.appendChild(
        createWorkflowSvgEl("path", {
          class: "workflow-bounce-path",
          d: `M ${x1} 2 Q ${midX} 19 ${x2} 6`,
          fill: "none",
        })
      );
      const dir = x2 >= x1 ? 1 : -1;
      grp.appendChild(
        createWorkflowSvgEl("polygon", {
          class: "workflow-bounce-head",
          points: `${x2 - 4 * dir},2 ${x2 + 2 * dir},6 ${x2 - 4 * dir},10`,
        })
      );
      const labelEl = createWorkflowSvgEl("text", {
        class: "workflow-bounce-label alm-svg-bounce-label mono",
        x: String(midX),
        y: "25",
        "text-anchor": "middle",
      });
      labelEl.textContent = bounceLabelText;
      grp.appendChild(labelEl);
      bounceSvg.appendChild(grp);
      lane.appendChild(bounceSvg);
      canvas.appendChild(lane);
    }

    rail.appendChild(canvas);
    graphRoot.appendChild(rail);
    return graphRoot;
  }
