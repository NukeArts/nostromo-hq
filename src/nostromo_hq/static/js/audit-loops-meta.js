  /* ========================================================================
     Autonomous Audit Loops Meta-View — Inspector & Controls (TKT-0140)
     ======================================================================== */

  const ALM_ALERT_CLAMP_CHARS = 140;
  const ALM_EXPANDED_STORAGE_KEY = "nostromo_hq_audit_loops_expanded";

  function loadStoredAuditLoopsExpanded() {
    try {
      if (typeof localStorage === "undefined") {
        return null;
      }
      const raw = localStorage.getItem(ALM_EXPANDED_STORAGE_KEY);
      if (raw === "true") return true;
      if (raw === "false") return false;
    } catch {
      // Ignore storage errors in restricted environments
    }
    return null;
  }

  function saveStoredAuditLoopsExpanded(expanded) {
    try {
      if (typeof localStorage === "undefined") {
        return;
      }
      localStorage.setItem(ALM_EXPANDED_STORAGE_KEY, expanded ? "true" : "false");
    } catch {
      // Ignore storage errors
    }
  }

  function getAuditLoopKey(loop) {
    if (!loop || typeof loop !== "object") {
      return "";
    }
    const project = String(loop.project || "").trim();
    const loopType = String(loop.loop_type || "security").trim().toLowerCase();
    return `${project}::${loopType}`;
  }

  function formatAuditLoopTypeLabel(loopType) {
    return String(loopType || "").toLowerCase() === "refactor" ? "Refactor" : "Security";
  }

  function formatAuditLoopPhaseInfo(loop) {
    const phase = String((loop && loop.phase) || "idle").trim().toLowerCase();
    const round = Math.max(0, Number(loop && loop.round) || 0);
    if (phase === "auditing") {
      return { text: round > 1 ? "Re-Auditing" : "Auditing", variant: "running" };
    }
    if (phase === "fixing") {
      return { text: "Dispatching", variant: "running" };
    }
    if (phase === "waiting_crews") {
      return { text: "Crew Fixing", variant: "running" };
    }
    if (phase === "clean") {
      return { text: "Clean ✓", variant: "clean" };
    }
    if (phase === "stalled") {
      return { text: "Stalled", variant: "warn" };
    }
    if (phase === "max_rounds_reached") {
      return { text: "Max Rounds", variant: "warn" };
    }
    if (phase === "stopped") {
      return { text: "Stopped", variant: "neutral" };
    }
    if (phase === "failed") {
      return { text: "Failed", variant: "danger" };
    }
    return { text: "Idle", variant: "neutral" };
  }

  function formatAuditLoopTrend(history) {
    if (!Array.isArray(history) || history.length === 0) {
      return "";
    }
    const parts = [];
    for (let idx = 0; idx < history.length; idx += 1) {
      const entry = history[idx];
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const rNum = Number(entry.round) || idx + 1;
      const count = Number(entry.matching_count);
      const safeCount = Number.isFinite(count) ? Math.max(0, count) : 0;
      parts.push(`R${rNum}: ${safeCount}`);
    }
    return parts.join(" → ");
  }

  function formatAuditLoopStaticElapsed(loop) {
    if (!loop || !loop.started_at) {
      return "";
    }
    const endTs = loop.finished_at || loop.updated_at || null;
    if (!endTs) {
      return "";
    }
    const sec = computeElapsedSeconds(loop.started_at, endTs);
    if (sec === null || sec === undefined) {
      return "";
    }
    return formatCompactElapsed(sec);
  }

  function getAuditLoopTickets(loop) {
    if (!loop || typeof loop !== "object") {
      return [];
    }
    const active = Array.isArray(loop.active_ticket_keys)
      ? loop.active_ticket_keys.filter((k) => typeof k === "string" && k.trim())
      : [];
    if (active.length > 0) {
      return active;
    }
    const history = Array.isArray(loop.history) ? loop.history : [];
    for (let idx = history.length - 1; idx >= 0; idx -= 1) {
      const entry = history[idx];
      if (entry && Array.isArray(entry.ticket_keys)) {
        const keys = entry.ticket_keys.filter((k) => typeof k === "string" && k.trim());
        if (keys.length > 0) {
          return keys;
        }
      }
    }
    return [];
  }

  function renderAuditLoopDetailBar(loop) {
    if (!els.bossAuditLoopsDetailBar) {
      return;
    }
    if (!loop) {
      clearNode(els.bossAuditLoopsDetailBar);
      return;
    }
    const meta = state.auditLoopsMeta;
    const loopKey = getAuditLoopKey(loop);
    const isStopping = Boolean(meta && meta.stoppingKeys && meta.stoppingKeys.has(loopKey));
    const isRunning = Boolean(loop.running);

    const infoGroup = el("div", "alm-detail-info");

    if (isRunning && loop.started_at) {
      const elapsedSec = computeElapsedSeconds(loop.started_at);
      const elapsedSpan = el(
        "span",
        "alm-detail-elapsed mono is-live",
        `Running · ${formatCompactElapsed(elapsedSec)}`
      );
      elapsedSpan.setAttribute("data-crew-elapsed-run", loop.started_at);
      elapsedSpan.setAttribute("data-crew-elapsed-prefix", "Running · ");
      infoGroup.appendChild(elapsedSpan);
    } else {
      const staticElapsed = formatAuditLoopStaticElapsed(loop);
      if (staticElapsed) {
        infoGroup.appendChild(el("span", "alm-detail-elapsed mono", `Elapsed · ${staticElapsed}`));
      }
    }

    const crewSlots = Array.isArray(loop.active_crew_slots)
      ? loop.active_crew_slots.filter((s) => s && typeof s === "object")
      : [];
    if (crewSlots.length > 0) {
      const crewText = crewSlots
        .map((s) => `${s.crew_id} · ${s.ticket_key}${s.stage ? ` (${s.stage})` : ""}`)
        .join(" · ");
      const crewSpan = el("span", "alm-detail-crew mono", crewText);
      setCustomTooltip(crewSpan, `Live Crew slot executing fix ticket for ${loop.project}`);
      infoGroup.appendChild(crewSpan);
    }

    const tickets = getAuditLoopTickets(loop);
    if (tickets.length > 0) {
      const ticketsWrap = el("div", "alm-detail-tickets");
      const activeRound = Math.max(1, Number(loop.round) || 1);
      ticketsWrap.appendChild(
        el("span", "alm-detail-tickets-label", `Round ${activeRound} tickets:`)
      );
      for (const key of tickets) {
        const chip = el("button", "workload-resource-ticket alm-ticket-chip mono", `${key} ↗`);
        chip.type = "button";
        chip.setAttribute("data-alm-ticket", key);
        setCustomTooltip(chip, `Select ${key} in Boss tickets`);
        chip.addEventListener("click", () => {
          if (typeof navigateToTicketKey === "function") {
            void navigateToTicketKey(key);
          }
        });
        ticketsWrap.appendChild(chip);
      }
      infoGroup.appendChild(ticketsWrap);
    }

    const actionsGroup = el("div", "alm-detail-actions");

    const reportBtn = el("button", "btn-secondary alm-report-btn", "Audit Report");
    reportBtn.type = "button";
    reportBtn.setAttribute("data-alm-open-report", loop.loop_type);
    const modalLabel =
      loop.loop_type === "refactor" ? "Refactor Audit report" : "Security Audit report";
    setCustomTooltip(reportBtn, `Open ${loop.project} ${modalLabel}`);
    reportBtn.addEventListener("click", () => {
      if (loop.loop_type === "refactor") {
        if (typeof openProjectRefactorAuditReport === "function") {
          void openProjectRefactorAuditReport(loop.project, reportBtn);
        }
      } else if (typeof openProjectSecurityAuditReport === "function") {
        void openProjectSecurityAuditReport(loop.project, reportBtn);
      }
    });
    actionsGroup.appendChild(reportBtn);

    if (isRunning || isStopping) {
      const stopBtn = el(
        "button",
        "btn-danger-outline alm-stop-btn",
        isStopping ? "Stopping…" : "Stop Loop"
      );
      stopBtn.type = "button";
      stopBtn.disabled = isStopping;
      stopBtn.setAttribute("data-alm-stop-loop", loopKey);
      if (!isStopping) {
        setCustomTooltip(
          stopBtn,
          `Stop the active ${formatAuditLoopTypeLabel(loop.loop_type)} loop for ${loop.project}`
        );
      }
      stopBtn.addEventListener("click", () => {
        void handleStopAuditLoopFromMeta(loop);
      });
      actionsGroup.appendChild(stopBtn);
    }

    replaceNodeChildren(els.bossAuditLoopsDetailBar, infoGroup, actionsGroup);
  }

  function renderAuditLoopAlert(loop) {
    if (!els.bossAuditLoopsAlert) {
      return;
    }
    if (!loop) {
      clearNode(els.bossAuditLoopsAlert);
      els.bossAuditLoopsAlert.classList.add("hidden");
      return;
    }
    const meta = state.auditLoopsMeta;
    const loopKey = getAuditLoopKey(loop);
    const inlineErr =
      meta && meta.inlineError && meta.inlineErrorKey === loopKey ? String(meta.inlineError) : "";
    const friction =
      typeof loop.friction_summary === "string" && loop.friction_summary.trim()
        ? loop.friction_summary.trim()
        : "";
    const lastErr =
      typeof loop.last_error === "string" && loop.last_error.trim() ? loop.last_error.trim() : "";
    const message = inlineErr || friction || lastErr;

    if (!message) {
      clearNode(els.bossAuditLoopsAlert);
      els.bossAuditLoopsAlert.classList.add("hidden");
      return;
    }

    const isDanger = Boolean(inlineErr || loop.phase === "failed");
    const needsClamp = message.length > ALM_ALERT_CLAMP_CHARS || message.includes("\n");
    const isExpanded = Boolean(
      meta && meta.expandedAlertKeys && meta.expandedAlertKeys.has(loopKey)
    );

    els.bossAuditLoopsAlert.className = `alm-alert${isDanger ? " is-danger" : " is-warn"}`;
    const textEl = el(
      "span",
      `alm-alert-text${needsClamp && !isExpanded ? " is-clamped" : ""}`,
      message
    );
    const children = [textEl];
    if (needsClamp) {
      const toggleBtn = el(
        "button",
        "btn-ghost alm-alert-more-btn",
        isExpanded ? "Show less" : "Show more"
      );
      toggleBtn.type = "button";
      toggleBtn.addEventListener("click", () => {
        if (!meta.expandedAlertKeys) {
          meta.expandedAlertKeys = new Set();
        }
        if (meta.expandedAlertKeys.has(loopKey)) {
          meta.expandedAlertKeys.delete(loopKey);
        } else {
          meta.expandedAlertKeys.add(loopKey);
        }
        renderAuditLoopAlert(loop);
      });
      children.push(toggleBtn);
    }
    replaceNodeChildren(els.bossAuditLoopsAlert, ...children);
  }

  function buildAuditLoopSelectorCard(loop, isSelected) {
    const loopKey = getAuditLoopKey(loop);
    const phaseInfo = formatAuditLoopPhaseInfo(loop);
    const typeLabel = formatAuditLoopTypeLabel(loop.loop_type);
    const round = Math.max(0, Number(loop.round) || 0);
    const maxRounds = Math.max(1, Number(loop.max_rounds) || 3);
    const bounceCount = Math.max(0, Number(loop.bounce_count) || 0);
    const isRunning = Boolean(loop.running);

    const card = el(
      "button",
      `alm-selector-card is-type-${loop.loop_type === "refactor" ? "refactor" : "security"}${
        isSelected ? " is-selected" : ""
      }`
    );
    card.type = "button";
    card.setAttribute("aria-pressed", String(Boolean(isSelected)));
    card.setAttribute("data-alm-loop-key", loopKey);

    const topRow = el("span", "alm-card-top");
    topRow.appendChild(el("span", "alm-card-project", loop.project));

    // Strictly max 2 badges per selector card: Loop Type + Phase
    const badgesWrap = el("span", "alm-card-badges");
    const typeGlyph = loop.loop_type === "refactor" ? "⇄ " : "🛡 ";
    badgesWrap.appendChild(
      el("span", `alm-badge alm-type-badge is-${loop.loop_type}`, `${typeGlyph}${typeLabel}`)
    );
    badgesWrap.appendChild(
      el("span", `alm-badge alm-phase-badge is-${phaseInfo.variant}`, phaseInfo.text)
    );
    topRow.appendChild(badgesWrap);
    card.appendChild(topRow);

    const metaRow = el("span", "alm-card-meta mono");
    metaRow.appendChild(el("span", "alm-card-round", `Round ${Math.max(1, round)}/${maxRounds}`));
    const historyCounts = Array.isArray(loop.history)
      ? loop.history
          .filter((h) => h && typeof h === "object")
          .map((h) => Math.max(0, Number(h.matching_count) || 0))
      : [];
    if (historyCounts.length > 0) {
      metaRow.appendChild(el("span", "alm-card-sep", "·"));
      metaRow.appendChild(el("span", "alm-card-trend", historyCounts.join(" → ")));
    } else if (bounceCount > 0) {
      metaRow.appendChild(el("span", "alm-card-sep", "·"));
      metaRow.appendChild(el("span", "alm-card-bounces", `${bounceCount + 1} rounds`));
    }

    if (isRunning && loop.started_at) {
      metaRow.appendChild(el("span", "alm-card-sep", "·"));
      const elapsedEl = el(
        "span",
        "alm-card-elapsed",
        formatCompactElapsed(computeElapsedSeconds(loop.started_at))
      );
      elapsedEl.setAttribute("data-crew-elapsed-run", loop.started_at);
      elapsedEl.setAttribute("data-crew-elapsed-prefix", "standalone");
      metaRow.appendChild(elapsedEl);
    } else {
      const staticElapsed = formatAuditLoopStaticElapsed(loop);
      if (staticElapsed) {
        metaRow.appendChild(el("span", "alm-card-sep", "·"));
        metaRow.appendChild(el("span", "alm-card-elapsed", staticElapsed));
      }
    }

    const crewSlots = Array.isArray(loop.active_crew_slots) ? loop.active_crew_slots : [];
    if (crewSlots.length > 0 && crewSlots[0] && crewSlots[0].crew_id) {
      metaRow.appendChild(el("span", "alm-card-sep", "·"));
      metaRow.appendChild(el("span", "alm-card-crew", crewSlots[0].crew_id));
    }

    card.appendChild(metaRow);
    card.addEventListener("click", () => {
      state.auditLoopsMeta.selectedKey = loopKey;
      renderAuditLoopsMeta(state.latestAuditLoops);
    });
    return card;
  }

  function renderOverviewAuditLoopsStrip(payload) {
    if (!els.overviewAuditLoopsStrip) {
      return;
    }
    const loops = payload && Array.isArray(payload.loops) ? payload.loops : [];
    // Loops whose project already shows a running quality chain are listed under that chain.
    const chainProjects = getQualityChainProjects(
      state.latestCrew && state.latestCrew.standalone_runs
    );
    const activeLoops = loops.filter(
      (item) => item && item.running && !chainProjects.has(String(item.project || ""))
    );
    if (activeLoops.length === 0) {
      clearNode(els.overviewAuditLoopsStrip);
      els.overviewAuditLoopsStrip.classList.add("hidden");
      return;
    }

    const primary = activeLoops[0];
    const phaseInfo = formatAuditLoopPhaseInfo(primary);
    const typeLabel = formatAuditLoopTypeLabel(primary.loop_type);
    const countLabel = `${activeLoops.length} Active Audit ${
      activeLoops.length === 1 ? "Loop" : "Loops"
    }`;
    const detailText =
      activeLoops.length === 1
        ? `${primary.project} (${typeLabel} · R${Math.max(1, Number(primary.round) || 1)}/${Math.max(
            1,
            Number(primary.max_rounds) || 3
          )} · ${phaseInfo.text})`
        : activeLoops
            .map(
              (l) =>
                `${l.project} (${String(l.loop_type || "").toLowerCase() === "refactor" ? "Ref" : "Sec"})`
            )
            .join(" · ");

    const left = el("div", "alm-overview-left");
    const dot = el("span", "alm-live-dot is-live");
    dot.setAttribute("aria-hidden", "true");
    left.appendChild(dot);
    left.appendChild(el("span", "alm-overview-title", countLabel));
    left.appendChild(el("span", "alm-overview-detail mono", detailText));

    if (primary.started_at) {
      const elapsedEl = el(
        "span",
        "alm-overview-elapsed mono",
        formatCompactElapsed(computeElapsedSeconds(primary.started_at))
      );
      elapsedEl.setAttribute("data-crew-elapsed-run", primary.started_at);
      elapsedEl.setAttribute("data-crew-elapsed-prefix", "standalone");
      left.appendChild(elapsedEl);
    }

    const jumpBtn = el("button", "btn-ghost alm-overview-jump-btn", "View in Boss →");
    jumpBtn.type = "button";
    setCustomTooltip(jumpBtn, "Open the Autonomous Audit Loops Meta-View in the Boss tab");
    jumpBtn.addEventListener("click", () => {
      openBossAuditLoopsMetaView(getAuditLoopKey(primary));
    });

    replaceNodeChildren(els.overviewAuditLoopsStrip, left, jumpBtn);
    els.overviewAuditLoopsStrip.classList.remove("hidden");
  }

  function openBossAuditLoopsMetaView(targetLoopKey = null) {
    const meta = state.auditLoopsMeta;
    if (meta) {
      meta.userExpanded = true;
      saveStoredAuditLoopsExpanded(true);
      if (targetLoopKey) {
        meta.selectedKey = targetLoopKey;
      }
    }
    if (typeof setActiveTab === "function") {
      setActiveTab("boss", { pushHistory: true });
    }
    if (state.latestAuditLoops) {
      renderAuditLoopsMeta(state.latestAuditLoops);
    }
    if (els.bossAuditLoopsMeta && typeof els.bossAuditLoopsMeta.scrollIntoView === "function") {
      els.bossAuditLoopsMeta.scrollIntoView({
        behavior: typeof getScrollBehavior === "function" ? getScrollBehavior() : "smooth",
        block: "start",
      });
    }
  }

  async function handleStopAuditLoopFromMeta(loop) {
    if (!loop || !loop.project) {
      return;
    }
    const meta = state.auditLoopsMeta;
    const loopKey = getAuditLoopKey(loop);
    if (!meta || meta.stoppingKeys.has(loopKey)) {
      return;
    }

    meta.stoppingKeys.add(loopKey);
    meta.stopMutationSeq += 1;
    const mySeq = meta.stopMutationSeq;
    meta.inlineError = null;
    meta.inlineErrorKey = null;
    renderAuditLoopsMeta(state.latestAuditLoops);

    const endpoint =
      loop.loop_type === "refactor"
        ? `/api/projects/${encodeURIComponent(loop.project)}/refactor-audit/loop/stop`
        : `/api/projects/${encodeURIComponent(loop.project)}/security-audit/loop/stop`;

    try {
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      const body = await resp.json().catch(() => null);
      if (!resp.ok) {
        throw new Error(
          (body && body.detail) || `Failed to stop audit loop (HTTP ${resp.status})`
        );
      }

      const freshResp = await fetch("/api/audit-loops", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (freshResp.ok) {
        const freshPayload = await freshResp.json().catch(() => null);
        if (freshPayload && meta.stopMutationSeq === mySeq) {
          state.latestAuditLoops = freshPayload;
        }
      } else if (state.latestAuditLoops && Array.isArray(state.latestAuditLoops.loops)) {
        const updatedLoops = state.latestAuditLoops.loops.map((item) =>
          getAuditLoopKey(item) === loopKey
            ? { ...item, running: false, phase: "stopped", active_ticket_keys: [] }
            : item
        );
        state.latestAuditLoops = {
          ...state.latestAuditLoops,
          loops: updatedLoops,
          active_count: updatedLoops.filter((i) => i && i.running).length,
        };
      }
      if (typeof refreshDashboard === "function") {
        void refreshDashboard();
      }
    } catch (err) {
      meta.inlineError =
        err instanceof Error ? err.message : "Unable to stop autonomous audit loop.";
      meta.inlineErrorKey = loopKey;
    } finally {
      meta.stoppingKeys.delete(loopKey);
      renderAuditLoopsMeta(state.latestAuditLoops);
    }
  }

  function applyAuditLoopsSnapshot(payload, { fromPoll = false, seqBeforeFetch = null } = {}) {
    if (!payload || typeof payload !== "object") {
      return;
    }
    const meta = state.auditLoopsMeta;
    if (fromPoll && meta) {
      if (meta.stoppingKeys && meta.stoppingKeys.size > 0) {
        return;
      }
      if (seqBeforeFetch !== null && seqBeforeFetch !== meta.stopMutationSeq) {
        return;
      }
    }
    state.latestAuditLoops = payload;
    renderAuditLoopsMeta(payload);
    if (typeof syncOverviewWorkspaceQualityRows === "function") {
      syncOverviewWorkspaceQualityRows(payload);
    }
  }

  function clearAuditLoopsMetaBody() {
    if (els.bossAuditLoopsToggle && els.bossAuditLoopsToggle.parentNode) {
      const hdrRight = els.bossAuditLoopsToggle.parentNode;
      const existingFilter =
        typeof hdrRight.querySelector === "function"
          ? hdrRight.querySelector(".alm-filter-group")
          : null;
      if (existingFilter && typeof hdrRight.removeChild === "function") {
        hdrRight.removeChild(existingFilter);
      }
    }
    if (els.bossAuditLoopsBody) {
      els.bossAuditLoopsBody.classList.add("hidden");
    }
    if (els.bossAuditLoopsList) {
      clearNode(els.bossAuditLoopsList);
    }
    if (els.bossAuditLoopsSvgFrame) {
      clearNode(els.bossAuditLoopsSvgFrame);
    }
    if (els.bossAuditLoopsDetailBar) {
      clearNode(els.bossAuditLoopsDetailBar);
    }
    if (els.bossAuditLoopsAlert) {
      clearNode(els.bossAuditLoopsAlert);
      els.bossAuditLoopsAlert.classList.add("hidden");
    }
  }

  function renderAuditLoopsMeta(payload) {
    const data =
      payload && typeof payload === "object"
        ? payload
        : { loops: [], active_count: 0, total_count: 0 };
    const loops = Array.isArray(data.loops) ? data.loops.filter((i) => i && typeof i === "object") : [];
    const totalCount = loops.length;
    const activeCount = loops.filter((i) => Boolean(i.running)).length;

    renderOverviewAuditLoopsStrip({ loops, active_count: activeCount, total_count: totalCount });

    if (!els.bossAuditLoopsMeta) {
      if (typeof syncCrewElapsedTicker === "function") {
        syncCrewElapsedTicker();
      }
      return;
    }

    const meta = state.auditLoopsMeta;
    if (meta && meta.userExpanded === null && !meta._storageChecked) {
      meta._storageChecked = true;
      const stored = loadStoredAuditLoopsExpanded();
      if (stored !== null) {
        meta.userExpanded = stored;
      }
    }

    if (totalCount === 0) {
      meta.hadActive = false;
      meta.selectedKey = null;
      els.bossAuditLoopsMeta.classList.add("is-empty", "is-collapsed");
      els.bossAuditLoopsMeta.classList.remove("is-active");
      if (els.bossAuditLoopsDot) {
        els.bossAuditLoopsDot.classList.remove("is-live");
      }
      if (els.bossAuditLoopsSummary) {
        els.bossAuditLoopsSummary.textContent = "No active or recent audit loops";
      }
      if (els.bossAuditLoopsBadge) {
        els.bossAuditLoopsBadge.classList.add("hidden");
      }
      if (els.bossAuditLoopsToggle) {
        els.bossAuditLoopsToggle.classList.add("hidden");
        els.bossAuditLoopsToggle.setAttribute("aria-expanded", "false");
      }
      clearAuditLoopsMetaBody();
      if (typeof syncCrewElapsedTicker === "function") {
        syncCrewElapsedTicker();
      }
      return;
    }

    const hasActive = activeCount > 0;
    if (hasActive && !meta.hadActive && meta.userExpanded === null) {
      meta.userExpanded = true;
    }
    meta.hadActive = hasActive;

    const isExpanded = meta.userExpanded !== null ? Boolean(meta.userExpanded) : hasActive;

    els.bossAuditLoopsMeta.classList.remove("is-empty");
    els.bossAuditLoopsMeta.classList.toggle("is-active", hasActive);
    els.bossAuditLoopsMeta.classList.toggle("is-collapsed", !isExpanded);

    if (els.bossAuditLoopsDot) {
      els.bossAuditLoopsDot.classList.toggle("is-live", hasActive);
    }

    if (els.bossAuditLoopsSummary) {
      const first = loops[0];
      const trend = formatAuditLoopTrend(first.history);
      els.bossAuditLoopsSummary.textContent = hasActive
        ? `${first.project} · ${formatAuditLoopTypeLabel(first.loop_type)}${
            trend ? ` · ${trend}` : ""
          }`
        : `${totalCount} recent ${totalCount === 1 ? "loop" : "loops"}`;
    }

    if (els.bossAuditLoopsBadge) {
      els.bossAuditLoopsBadge.classList.remove("hidden");
      if (hasActive) {
        setBadge(els.bossAuditLoopsBadge, `${activeCount} Active`, "info");
      } else {
        setBadge(els.bossAuditLoopsBadge, `${totalCount} Recent`, "neutral");
      }
    }

    if (els.bossAuditLoopsToggle) {
      els.bossAuditLoopsToggle.classList.remove("hidden");
      els.bossAuditLoopsToggle.textContent = isExpanded ? "Hide" : "Show";
      els.bossAuditLoopsToggle.setAttribute("aria-expanded", String(isExpanded));
    }

    if (!isExpanded) {
      clearAuditLoopsMetaBody();
      if (typeof syncCrewElapsedTicker === "function") {
        syncCrewElapsedTicker();
      }
      return;
    }

    const activeLoops = loops.filter((i) => Boolean(i.running));
    const hasFinishedLoops = totalCount > activeCount;
    const showFilterSwitch = hasActive && hasFinishedLoops && totalCount >= 4;
    if (!meta.filterMode) {
      meta.filterMode = showFilterSwitch ? "active" : "all";
    }
    if (!showFilterSwitch) {
      meta.filterMode = "all";
    }
    const visibleLoops =
      meta.filterMode === "active" && activeLoops.length > 0 ? activeLoops : loops;

    // Update or inject compact Active / All filter pills in header right when useful
    if (els.bossAuditLoopsToggle && els.bossAuditLoopsToggle.parentNode) {
      const hdrRight = els.bossAuditLoopsToggle.parentNode;
      const existingFilter =
        typeof hdrRight.querySelector === "function"
          ? hdrRight.querySelector(".alm-filter-group")
          : null;
      if (showFilterSwitch && isExpanded) {
        const filterGroup = existingFilter || el("div", "alm-filter-group");
        filterGroup.setAttribute("role", "group");
        filterGroup.setAttribute("aria-label", "Filter audit loops");
        const activeBtn = el(
          "button",
          `alm-filter-btn${meta.filterMode === "active" ? " is-active" : ""}`,
          `Active (${activeCount})`
        );
        activeBtn.type = "button";
        activeBtn.setAttribute("aria-pressed", String(meta.filterMode === "active"));
        activeBtn.addEventListener("click", () => {
          meta.filterMode = "active";
          renderAuditLoopsMeta(state.latestAuditLoops);
        });
        const allBtn = el(
          "button",
          `alm-filter-btn${meta.filterMode === "all" ? " is-active" : ""}`,
          `All (${totalCount})`
        );
        allBtn.type = "button";
        allBtn.setAttribute("aria-pressed", String(meta.filterMode === "all"));
        allBtn.addEventListener("click", () => {
          meta.filterMode = "all";
          renderAuditLoopsMeta(state.latestAuditLoops);
        });
        replaceNodeChildren(filterGroup, activeBtn, allBtn);
        if (!existingFilter && typeof hdrRight.insertBefore === "function") {
          hdrRight.insertBefore(filterGroup, els.bossAuditLoopsToggle);
        }
      } else if (existingFilter && typeof hdrRight.removeChild === "function") {
        hdrRight.removeChild(existingFilter);
      }
    }

    let selectedLoop =
      visibleLoops.find((item) => getAuditLoopKey(item) === meta.selectedKey) || null;
    if (!selectedLoop) {
      selectedLoop = visibleLoops[0];
      meta.selectedKey = getAuditLoopKey(selectedLoop);
    }

    if (els.bossAuditLoopsBody) {
      els.bossAuditLoopsBody.classList.remove("hidden");
    }
    if (els.bossAuditLoopsList) {
      const cards = visibleLoops.map((item) =>
        buildAuditLoopSelectorCard(item, getAuditLoopKey(item) === meta.selectedKey)
      );
      replaceNodeChildren(els.bossAuditLoopsList, ...cards);
    }
    if (els.bossAuditLoopsSvgFrame) {
      replaceNodeChildren(els.bossAuditLoopsSvgFrame, buildAuditLoopMetaSvg(selectedLoop));
    }
    renderAuditLoopDetailBar(selectedLoop);
    renderAuditLoopAlert(selectedLoop);

    if (typeof syncCrewElapsedTicker === "function") {
      syncCrewElapsedTicker();
    }
  }

  let auditLoopsMetaEventsBound = false;

  function bindAuditLoopsMetaEvents() {
    if (auditLoopsMetaEventsBound) {
      return;
    }
    auditLoopsMetaEventsBound = true;
    if (els.bossAuditLoopsToggle) {
      els.bossAuditLoopsToggle.addEventListener("click", () => {
        const meta = state.auditLoopsMeta;
        const loops =
          state.latestAuditLoops && Array.isArray(state.latestAuditLoops.loops)
            ? state.latestAuditLoops.loops
            : [];
        if (loops.length === 0) {
          return;
        }
        const currentlyExpanded =
          meta.userExpanded !== null
            ? Boolean(meta.userExpanded)
            : loops.some((i) => i && i.running);
        meta.userExpanded = !currentlyExpanded;
        saveStoredAuditLoopsExpanded(meta.userExpanded);
        renderAuditLoopsMeta(state.latestAuditLoops);
      });
    }
  }
