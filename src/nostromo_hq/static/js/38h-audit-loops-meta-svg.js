  /* ========================================================================
     Autonomous Audit Loops Meta-View — SVG Bounce Meta-Diagram (TKT-0140)
     ======================================================================== */

  const ALM_STAGES = [
    { id: "auditor", label: "Auditor", x: 16, cx: 70 },
    { id: "findings", label: "Findings", x: 151, cx: 205 },
    { id: "crew_fix", label: "Crew Fix", x: 286, cx: 340 },
    { id: "re_audit", label: "Re-Audit", x: 421, cx: 475 },
    { id: "clean", label: "Clean", x: 556, cx: 610 },
  ];
  const ALM_NODE_W = 108;
  const ALM_NODE_H = 48;
  const ALM_NODE_Y = 16;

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
    const firstMatch = firstEntry ? Number(firstEntry.matching_count) || 0 : 0;
    const roundTickets = getAuditLoopTickets(loop);

    const subs = {
      auditor:
        phase === "auditing" && round <= 1
          ? `R1/${maxRounds} · live`
          : firstEntry
            ? `R1: ${firstMatch} found`
            : `${typeLabel}`,
      findings:
        phase === "fixing"
          ? "Dispatching…"
          : roundTickets.length > 0
            ? `${roundTickets.length} ${roundTickets.length === 1 ? "ticket" : "tickets"}`
            : latestEntry
              ? `${latestMatch} matching`
              : `${sevLabel}+`,
      crew_fix:
        crewSlots.length > 0
          ? crewSlots.map((s) => s.crew_id).join(", ")
          : phase === "waiting_crews"
            ? `${activeTickets.length || 1} active`
            : round > 1 || phase === "clean"
              ? "Applied"
              : "Waiting",
      re_audit:
        phase === "auditing" && round > 1
          ? `R${round}/${maxRounds} · live`
          : phase === "stalled"
            ? "Stalled"
            : phase === "max_rounds_reached"
              ? `Cap ${maxRounds}/${maxRounds}`
              : round > 1
                ? `R${round}: ${latestMatch}`
                : "Pending",
      clean:
        phase === "clean"
          ? "0 matching ✓"
          : phase === "stopped"
            ? "Stopped"
            : phase === "failed"
              ? "Failed"
              : "Target: 0",
    };

    const historyLines = history.map(formatRoundCountsSummary).filter(Boolean);
    const historyBlock = historyLines.length > 0 ? `\n${historyLines.join("\n")}` : "";

    const tooltips = {
      auditor: `${typeLabel} Auditor (${sevLabel}+ target, max ${maxRounds} rounds)${historyBlock}`,
      findings:
        roundTickets.length > 0
          ? `Findings & Tickets: ${roundTickets.join(", ")}${historyBlock}`
          : `Findings matching ${sevLabel}+ severity${historyBlock}`,
      crew_fix:
        crewSlots.length > 0
          ? `Active Crew Slots:\n${crewSlots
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

  function buildAuditLoopMetaSvg(loop) {
    const svg = createWorkflowSvgEl("svg", {
      class: "alm-svg",
      viewBox: "0 0 680 128",
      role: "img",
      "aria-label": `${loop.project} ${formatAuditLoopTypeLabel(loop.loop_type)} audit loop workflow`,
    });

    const { states, subs, tooltips } = deriveAuditLoopNodeStates(loop);
    const bounceCount = Math.max(0, Number(loop.bounce_count) || 0);
    const round = Math.max(0, Number(loop.round) || 0);
    const maxRounds = Math.max(1, Number(loop.max_rounds) || 3);
    const showBounceArc = bounceCount > 0 || round > 1;
    const trendText = formatAuditLoopTrend(loop.history);

    const edgesGroup = createWorkflowSvgEl("g", {
      class: "alm-svg-edges",
      "aria-hidden": "true",
    });
    for (let idx = 0; idx < ALM_STAGES.length - 1; idx += 1) {
      const from = ALM_STAGES[idx];
      const to = ALM_STAGES[idx + 1];
      const x1 = from.x + ALM_NODE_W + 2;
      const x2 = to.x - 7;
      const y = ALM_NODE_Y + ALM_NODE_H / 2;
      const isLit = states[from.id] === "done" && states[to.id] !== "idle";
      edgesGroup.appendChild(
        createWorkflowSvgEl("line", {
          class: `alm-svg-edge-line${isLit ? " is-done" : ""}`,
          x1,
          y1: y,
          x2,
          y2: y,
        })
      );
      edgesGroup.appendChild(
        createWorkflowSvgEl("polygon", {
          class: `alm-svg-edge-head${isLit ? " is-done" : ""}`,
          points: `${x2 - 1},${y - 3.5} ${to.x - 2},${y} ${x2 - 1},${y + 3.5}`,
        })
      );
    }
    svg.appendChild(edgesGroup);

    const nodesGroup = createWorkflowSvgEl("g", { class: "alm-svg-nodes" });
    for (const stage of ALM_STAGES) {
      const nodeState = states[stage.id] || "idle";
      const g = createWorkflowSvgEl("g", {
        class: `alm-svg-node is-${nodeState}`,
        "data-alm-node": stage.id,
        "data-alm-state": nodeState,
        tabindex: "0",
      });
      if (tooltips[stage.id]) {
        setCustomTooltip(g, tooltips[stage.id]);
      }
      g.appendChild(
        createWorkflowSvgEl("rect", {
          class: "alm-svg-node-box",
          x: stage.x,
          y: ALM_NODE_Y,
          width: ALM_NODE_W,
          height: ALM_NODE_H,
          rx: 6,
          ry: 6,
        })
      );
      const labelEl = createWorkflowSvgEl("text", {
        class: "alm-svg-node-label",
        x: stage.cx,
        y: ALM_NODE_Y + 20,
        "text-anchor": "middle",
      });
      labelEl.textContent = stage.label;
      g.appendChild(labelEl);

      const subEl = createWorkflowSvgEl("text", {
        class: "alm-svg-node-sub mono",
        x: stage.cx,
        y: ALM_NODE_Y + 37,
        "text-anchor": "middle",
      });
      subEl.textContent = subs[stage.id] || "";
      g.appendChild(subEl);
      nodesGroup.appendChild(g);
    }
    svg.appendChild(nodesGroup);

    if (showBounceArc) {
      const bounceTone =
        loop.phase === "stalled" || loop.phase === "max_rounds_reached"
          ? "warn"
          : loop.running
            ? "active"
            : "done";
      const bounceNoun = bounceCount === 1 ? "bounce" : "bounces";
      const labelText = trendText
        ? `${trendText} · ${bounceCount} ${bounceNoun}`
        : `Round ${round}/${maxRounds} · ${bounceCount} ${bounceNoun}`;

      const bounceGroup = createWorkflowSvgEl("g", {
        class: `alm-svg-bounce is-${bounceTone}`,
        "data-alm-bounce-arc": "true",
        tabindex: "0",
      });
      setCustomTooltip(
        bounceGroup,
        `Auditor threw findings back to Crews ${bounceCount} ${bounceCount === 1 ? "time" : "times"}${
          trendText ? `\nTrend: ${trendText}` : ""
        }`
      );
      bounceGroup.appendChild(
        createWorkflowSvgEl("path", {
          class: "alm-svg-bounce-path",
          d: "M 475 65 C 475 99, 205 99, 205 70",
          fill: "none",
        })
      );
      bounceGroup.appendChild(
        createWorkflowSvgEl("polygon", {
          class: "alm-svg-bounce-head",
          points: "200.5,73 205,65 209.5,73",
        })
      );
      const pillW = Math.min(540, Math.max(150, Math.ceil(labelText.length * 6.8 + 22)));
      bounceGroup.appendChild(
        createWorkflowSvgEl("rect", {
          class: "alm-svg-bounce-pill",
          x: 340 - pillW / 2,
          y: 101,
          width: pillW,
          height: 22,
          rx: 4,
          ry: 4,
        })
      );
      const bounceLabelEl = createWorkflowSvgEl("text", {
        class: "alm-svg-bounce-label mono",
        x: 340,
        y: 115.5,
        "text-anchor": "middle",
      });
      bounceLabelEl.textContent = labelText;
      bounceGroup.appendChild(bounceLabelEl);
      svg.appendChild(bounceGroup);
    } else {
      const caption = createWorkflowSvgEl("text", {
        class: "alm-svg-caption mono",
        x: 340,
        y: 108,
        "text-anchor": "middle",
      });
      caption.textContent =
        loop.phase === "clean"
          ? `Converged clean in Round ${Math.max(1, round)} · 0 throw-back bounces`
          : trendText
            ? `${trendText} · Round ${Math.max(1, round)}/${maxRounds}`
            : `Round ${Math.max(1, round)}/${maxRounds} · No throw-back bounces yet`;
      svg.appendChild(caption);
    }

    return svg;
  }
