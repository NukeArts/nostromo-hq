  function buildAgentRunningStrip(agent, activeCrews) {
    const slotKey = (crewId) => {
      if (typeof crewSlotSortKey === "function") {
        return crewSlotSortKey(crewId);
      }
      if (typeof crewId !== "string") {
        return 999;
      }
      const m = crewId.trim().match(/^crew\s+([1-9]\d*)$/i);
      return m ? Number(m[1]) : 999;
    };
    const normKey = (key) =>
      typeof normalizeTicketKey === "function"
        ? normalizeTicketKey(key)
        : nonEmptyString(key).toUpperCase();

    const sortedCrews = [...activeCrews].sort((a, b) => {
      const slotDiff = slotKey(a.crew_id) - slotKey(b.crew_id);
      if (slotDiff !== 0) {
        return slotDiff;
      }
      return normKey(a.ticket_key).localeCompare(normKey(b.ticket_key));
    });

    const strip = el("div", "agent-running-strip");
    strip.setAttribute("role", "region");
    strip.setAttribute("aria-label", `Currently running crews for ${agent.label || agent.role}`);

    const header = el("div", "agent-running-header");
    const kicker = el("span", "agent-running-kicker");
    const liveDot = el("span", "agent-running-live-dot");
    liveDot.setAttribute("aria-hidden", "true");
    kicker.appendChild(liveDot);
    kicker.appendChild(el("span", "", "Currently Running"));
    header.appendChild(kicker);

    const hint = el("span", "agent-running-hint");
    hint.appendChild(
      el(
        "span",
        "agent-running-count",
        `${sortedCrews.length} active crew${sortedCrews.length === 1 ? "" : "s"}`
      )
    );
    hint.appendChild(el("span", "agent-running-hint-suffix", " · Click to inspect in Boss"));
    header.appendChild(hint);
    strip.appendChild(header);

    const list = el("div", "agent-running-list");
    const nowMs = Date.now();

    for (const crew of sortedCrews) {
      const vm = resolveAgentRunningCrewViewModel(agent, crew, nowMs);
      list.appendChild(buildAgentRunningRowNode(vm));
    }

    strip.appendChild(list);
    return strip;
  }

  function resolveAgentRunningCrewViewModel(agent, crew, nowMs) {
    const ticketKey = String(crew.ticket_key).trim();
    const slotLabel =
      typeof crew.crew_id === "string" && crew.crew_id.trim() ? crew.crew_id.trim() : "Crew";
    const matchedTicket =
      typeof findTicketInListForRun === "function"
        ? findTicketInListForRun({
          ticket_key: ticketKey,
          ticket_id: crew.ticket_id,
        })
        : null;
    const matchedRun = findCrewRunInStateForActiveCrew(crew);

    const resolvedTitle =
      nonEmptyString(crew.title) ||
      nonEmptyString(matchedTicket && matchedTicket.title) ||
      nonEmptyString(matchedRun && matchedRun.title) ||
      ticketKey;
    const resolvedProject =
      nonEmptyString(crew.project) ||
      nonEmptyString(matchedTicket && matchedTicket.project) ||
      nonEmptyString(matchedRun && matchedRun.project);
    const resolvedBranch =
      nonEmptyString(crew.branch) ||
      nonEmptyString(matchedTicket && matchedTicket.branch) ||
      nonEmptyString(matchedRun && matchedRun.branch);
    const resolvedTicketId =
      typeof crew.ticket_id === "number" && Number.isInteger(crew.ticket_id)
        ? crew.ticket_id
        : matchedTicket && matchedTicket.id !== null && matchedTicket.id !== undefined
          ? matchedTicket.id
          : matchedRun && matchedRun.ticket_id !== null && matchedRun.ticket_id !== undefined
            ? matchedRun.ticket_id
            : null;
    const resolvedSource = crew.source || (matchedRun ? matchedRun.source : null);
    const resolvedStartedAt = resolveAgentRunningStartedAt(crew, matchedRun);
    const validMaxCycles = resolvePositiveInt(crew.max_cycles);
    const stageLabel = formatAgentRunningStageLabel(agent.role, crew);
    const elapsedText = resolvedStartedAt ? formatElapsedFromIso(resolvedStartedAt, nowMs) : "—";
    const rawStage = typeof crew.stage === "string" && crew.stage.trim() ? crew.stage.trim() : "";


    const tipLines = [
      resolvedTitle && resolvedTitle !== ticketKey ? `${ticketKey}: ${resolvedTitle}` : ticketKey,
    ];
    const sourceLabel =
      typeof formatCrewSourceLabel === "function"
        ? formatCrewSourceLabel(resolvedSource)
        : resolvedSource === "autopilot"
          ? "Autopilot"
          : resolvedSource === "ui"
            ? "Boss UI"
            : "CLI";
    const originLine = [slotLabel, sourceLabel];
    if (rawStage) {
      originLine.push(rawStage);
    }
    tipLines.push(originLine.join(" · "));
    if (resolvedBranch) {
      tipLines.push(`Branch: ${resolvedBranch}`);
    }
    if (resolvedStartedAt) {
      tipLines.push(`Started: ${formatTimestamp(resolvedStartedAt)}`);
    }
    const ariaParts = [slotLabel, ticketKey];
    if (resolvedTitle && resolvedTitle !== ticketKey) {
      ariaParts.push(resolvedTitle);
    }
    ariaParts.push(stageLabel);
    if (elapsedText && elapsedText !== "—") {
      ariaParts.push(`elapsed ${elapsedText}`);
    }

    const runObj = {
      ticket_id: resolvedTicketId,
      ticket_key: ticketKey,
      project: resolvedProject,
      crew_id: slotLabel,
      title: resolvedTitle,
      branch: resolvedBranch || null,
      stage: rawStage || null,
      cycle: resolvePositiveInt(crew.cycle),
      max_cycles: validMaxCycles,
      source: resolvedSource,
      started_at: resolvedStartedAt,
      stage_started_at:
        typeof crew.stage_started_at === "string" && crew.stage_started_at.trim()
          ? crew.stage_started_at.trim()
          : null,
    };

    return {
      runObj,
      stageLabel,
      elapsedText,
      tooltip: tipLines.join("\n"),
      ariaLabel: `${ariaParts.join(", ")} — open in Boss tab`,
    };
  }

  function buildAgentRunningRowNode({ runObj, stageLabel, elapsedText, tooltip, ariaLabel }) {
    const {
      ticket_key: ticketKey,
      crew_id: slotLabel,
      title: resolvedTitle,
      project: resolvedProject,
      branch: resolvedBranch,
      started_at: resolvedStartedAt,
    } = runObj;
    const rowBtn = el("button", "agent-running-row");
    rowBtn.type = "button";
    rowBtn.setAttribute("data-ticket-key", ticketKey);
    rowBtn.setAttribute("data-crew-slot", slotLabel);

    setCustomTooltip(rowBtn, tooltip, ariaLabel);

    const rowTop = el("div", "agent-running-row-top");
    const badges = el("div", "agent-running-badges");
    badges.appendChild(el("span", "badge badge-info is-live-running", slotLabel));
    badges.appendChild(el("span", "badge badge-neutral mono agent-running-key", ticketKey));
    rowTop.appendChild(badges);

    rowTop.appendChild(el("span", "agent-running-title", resolvedTitle));

    const telemetry = el("div", "agent-running-telemetry");
    telemetry.appendChild(el("span", "agent-running-stage", stageLabel));

    const elapsedEl = el("span", "agent-running-elapsed mono", elapsedText);
    if (resolvedStartedAt) {
      elapsedEl.setAttribute("data-started-at", resolvedStartedAt);
    }
    telemetry.appendChild(elapsedEl);

    const jumpCue = el("span", "agent-running-jump");
    jumpCue.setAttribute("aria-hidden", "true");
    jumpCue.appendChild(el("span", "agent-running-jump-label", "Boss"));
    jumpCue.appendChild(el("span", "agent-running-jump-arrow", "→"));
    telemetry.appendChild(jumpCue);

    rowTop.appendChild(telemetry);
    rowBtn.appendChild(rowTop);

    if (resolvedProject || resolvedBranch) {
      const metaRow = el("div", "agent-running-meta");
      if (resolvedProject) {
        metaRow.appendChild(el("span", "agent-running-project mono", resolvedProject));
      }
      if (resolvedProject && resolvedBranch) {
        const sep = el("span", "agent-running-meta-sep", "·");
        sep.setAttribute("aria-hidden", "true");
        metaRow.appendChild(sep);
      }
      if (resolvedBranch) {
        metaRow.appendChild(el("span", "agent-running-branch mono", resolvedBranch));
      }
      rowBtn.appendChild(metaRow);
    }

    rowBtn.addEventListener("click", () => {
      if (typeof hideDarkTooltip === "function") {
        hideDarkTooltip();
      }
      if (typeof setActiveTab === "function") {
        setActiveTab("boss");
      }
      if (typeof selectBossTicketByRun === "function") {
        void selectBossTicketByRun(runObj, { openMobileDetail: true, scrollToDetail: true });
      }
    });

    return rowBtn;
  }
