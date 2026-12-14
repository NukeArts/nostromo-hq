  function buildActiveCrewSlotCard(run, fallbackSlotName, { context = "boss" } = {}) {
    const isOverview = context === "overview";
    const slotLabel = (run.crew_id && run.crew_id.trim()) || fallbackSlotName;
    const originLabel = formatCrewSourceLabel(run.source);
    const stageLabel = formatCrewLiveActorLabel(run);
    const envLabel = formatCrewEnvLabel(run);
    const matchedTicket = findTicketInListForRun(run);
    const displayTitle =
      (run.title && run.title.trim()) ||
      (matchedTicket && matchedTicket.title) ||
      run.ticket_key;
    const isSelected = !isOverview && isCrewRunSelected(run);

    const cardClass = isOverview
      ? "crew-slot-card overview-crew-slot-card"
      : `crew-slot-card${isSelected ? " is-selected" : ""}`;
    const card = el("button", cardClass);
    card.type = "button";
    card.setAttribute("data-ticket-key", run.ticket_key || "");
    card.setAttribute("data-crew-slot", slotLabel);
    if (!isOverview) {
      card.setAttribute("aria-pressed", String(isSelected));
    }
    const baseAria = `${slotLabel}: ${run.ticket_key} (${run.project}), ${stageLabel}, ${originLabel}`;
    const cardAria = isOverview ? `${baseAria} — open in Boss tab` : baseAria;
    const baseTooltip = formatCrewRunLiveTooltip(run);
    let cardTooltip = baseTooltip;
    if (isOverview) {
      const tipLines = [];
      if (displayTitle && displayTitle !== run.ticket_key) {
        tipLines.push(`${run.ticket_key || "—"}: ${displayTitle}`);
      }
      if (baseTooltip) {
        tipLines.push(baseTooltip);
      }
      if (run.started_at) {
        tipLines.push(`Started: ${formatTimestamp(run.started_at)}`);
      }
      cardTooltip = tipLines.join("\n");
    }
    setCustomTooltip(card, cardTooltip, cardAria);

    const top = el("div", "crew-slot-top");
    const ident = el("div", "crew-slot-ident");
    ident.appendChild(el("span", "badge badge-info is-live-running", slotLabel));
    const ticketKeySpan = el("span", "crew-slot-key mono", run.ticket_key || "—");
    ident.appendChild(ticketKeySpan);
    ident.appendChild(el("span", "crew-slot-project mono", run.project || "—"));
    top.appendChild(ident);
    const originEl = el("span", "badge crew-slot-origin mono", `Via ${originLabel}`);
    const originTip =
      originLabel === "Autopilot"
        ? "Started automatically by Autopilot"
        : originLabel === "Boss UI"
          ? "Started manually from the Boss UI"
          : `Started via ${originLabel}`;
    setCustomTooltip(originEl, originTip);
    top.appendChild(originEl);
    card.appendChild(top);

    card.appendChild(el("p", "crew-slot-title", displayTitle));

    const foot = el("div", "crew-slot-foot");
    foot.appendChild(el("span", "crew-slot-stage", stageLabel));
    const elapsedText = formatCrewSlotElapsedLabel(run.stage_started_at, run.started_at);
    if (elapsedText) {
      const elapsedSpan = el("span", "crew-slot-elapsed mono", elapsedText);
      if (run.started_at) {
        elapsedSpan.setAttribute("data-crew-elapsed-run", run.started_at);
      }
      if (run.stage_started_at) {
        elapsedSpan.setAttribute("data-crew-elapsed-stage", run.stage_started_at);
      }
      foot.appendChild(elapsedSpan);
    }
    const runtimeLabel =
      typeof formatCrewRuntimeBadge === "function" ? formatCrewRuntimeBadge(run) : "";
    if (runtimeLabel) {
      const engKey = run.active_engine ? String(run.active_engine).trim().toLowerCase() : "";
      const rtClass =
        engKey === "codex"
          ? "crew-slot-runtime is-engine-codex mono"
          : "crew-slot-runtime mono";
      foot.appendChild(el("span", rtClass, runtimeLabel));
    }
    const envEl = el("span", "crew-slot-env mono", envLabel);
    setCustomTooltip(envEl, formatCrewWorktreeTooltip(run));
    foot.appendChild(envEl);
    card.appendChild(foot);

    card.addEventListener("click", () => {
      if (isOverview) {
        setActiveTab("boss");
      }
      void selectBossTicketByRun(run, { openMobileDetail: true, scrollToDetail: true });
    });
    return card;
  }

  function buildOpenCrewSlotCard(slotLabel) {
    const openCard = el("div", "crew-slot-card-idle");
    openCard.setAttribute("aria-label", `${slotLabel}: Open slot, ready for Boss UI or Autopilot`);
    openCard.appendChild(el("span", "crew-slot-idle-head", `${slotLabel} · Open Slot`));
    openCard.appendChild(
      el("span", "crew-slot-idle-sub", "Ready for Boss UI or Autopilot")
    );
    return openCard;
  }

  function buildOverviewIdleCrewSlotCard(slotLabel) {
    const idleCard = el("div", "overview-crew-slot-idle");
    idleCard.setAttribute("data-crew-slot", slotLabel);
    idleCard.setAttribute("aria-label", `${slotLabel}: Idle — ready for next ticket`);
    const dot = el("span", "overview-crew-slot-idle-dot");
    dot.setAttribute("aria-hidden", "true");
    idleCard.appendChild(dot);
    idleCard.appendChild(
      el("span", "overview-crew-slot-idle-text", `${slotLabel} · Idle — ready for next ticket`)
    );
    return idleCard;
  }

  function getStandaloneAgentRuns(crewPayload) {
    const payload = crewPayload !== undefined ? crewPayload : state.latestCrew;
    return payload && Array.isArray(payload.standalone_runs) ? payload.standalone_runs : [];
  }

  function renderOverviewTabCrewPill(crewPayload) {
    if (!els.tabStatusOverview) {
      return;
    }
    const maxSlots = getMaxConcurrentCrews();
    const liveRuns = getLiveCrewRuns();
    const standaloneRuns = getStandaloneAgentRuns(crewPayload);
    if (liveRuns.length === 0 && standaloneRuns.length === 0) {
      els.tabStatusOverview.textContent = "";
      els.tabStatusOverview.className = "badge badge-info tab-badge is-live-running hidden";
      els.tabStatusOverview.setAttribute("aria-hidden", "true");
      setCustomTooltip(els.tabStatusOverview, null);
      return;
    }
    if (liveRuns.length > 0 && standaloneRuns.length > 0) {
      els.tabStatusOverview.textContent = `${liveRuns.length}/${maxSlots} +${standaloneRuns.length}`;
    } else if (liveRuns.length > 0) {
      els.tabStatusOverview.textContent = `${liveRuns.length}/${maxSlots}`;
    } else {
      els.tabStatusOverview.textContent = `${standaloneRuns.length} Agent`;
    }
    els.tabStatusOverview.className = "badge badge-info tab-badge is-live-running";
    els.tabStatusOverview.setAttribute("aria-hidden", "false");
    const tipLines = liveRuns.map((run, idx) => {
      const slot = (run.crew_id && run.crew_id.trim()) || `Crew ${idx + 1}`;
      const stage = formatCrewLiveActorLabel(run);
      return [slot, run.ticket_key, stage].filter(Boolean).join(" · ");
    });
    for (const sRun of standaloneRuns) {
      tipLines.push(
        ["Standalone", sRun.agent_label || sRun.agent_type, sRun.project]
          .filter(Boolean)
          .join(" · ")
      );
    }
    setCustomTooltip(
      els.tabStatusOverview,
      tipLines.join("\n"),
      `${liveRuns.length} of ${maxSlots} active crews, ${standaloneRuns.length} standalone`
    );
  }

  function renderActiveCrewsNotices(crewPayload) {
    const payload = crewPayload !== undefined ? crewPayload : state.latestCrew;
    const hasCrewError = Boolean(
      payload && (payload.error || (payload.status && payload.status !== "ok"))
    );
    const crewMessage = hasCrewError
      ? payload.error || "Crew status collector is degraded."
      : null;
    const crewUnavailable = Boolean(payload && payload.status === "unavailable");
    const autopilotMessage =
      typeof state.autopilotError === "string" && state.autopilotError.trim()
        ? state.autopilotError.trim()
        : null;

    let combinedMessage = null;
    let isDanger = false;
    if (crewMessage && autopilotMessage) {
      combinedMessage = `${crewMessage} · Autopilot: ${autopilotMessage}`;
      isDanger = true;
    } else if (autopilotMessage) {
      combinedMessage = autopilotMessage;
      isDanger = true;
    } else if (crewMessage) {
      combinedMessage = crewMessage;
      isDanger = crewUnavailable;
    }

    const targets = [
      { node: els.overviewActiveCrewsNotice, extraClass: "overview-active-crews-alert" },
      { node: els.bossActiveCrewsNotice, extraClass: "boss-active-crews-alert" },
    ];
    for (const { node, extraClass } of targets) {
      if (!node) {
        continue;
      }
      setNotice(node, combinedMessage, isDanger);
      node.classList.add(extraClass);
      node.setAttribute("role", autopilotMessage ? "alert" : "status");
    }
  }

  function clearAutopilotTriggeredTimer() {
    if (state.autopilotTriggeredTimerId !== null) {
      window.clearTimeout(state.autopilotTriggeredTimerId);
      state.autopilotTriggeredTimerId = null;
    }
    state.autopilotTriggeredFeedback = false;
  }

  function formatAutopilotTimeHHMM(isoString) {
    if (!isoString || typeof isoString !== "string") {
      return null;
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return null;
    }
    const hh = String(parsed.getHours()).padStart(2, "0");
    const mm = String(parsed.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  function buildAutopilotMetaTooltip(status) {
    if (!status) {
      return "Checking Autopilot status…";
    }
    const isPaused = Boolean(status.paused || !status.enabled);
    const isSweeping = Boolean(status.sweep_running);
    let stateLine = "State: Active";
    if (isPaused && isSweeping) {
      stateLine = "State: Paused (finishing active sweep)";
    } else if (isPaused) {
      stateLine = "State: Paused";
    } else if (isSweeping) {
      stateLine = "State: Sweeping";
    }

    const nextLine = status.next_run_at
      ? `Next sweep: ${formatTimestamp(status.next_run_at)}`
      : status.timer_active
        ? "Next sweep: Not scheduled"
        : "Next sweep: Timer inactive";
    const lastLine = status.last_run_at
      ? `Last sweep: ${formatTimestamp(status.last_run_at)}`
      : "Last sweep: None recorded";
    const timerLine = `Timer unit: ${status.timer_active ? "active" : "inactive"}`;
    const noteLine = "Pausing suppresses future sweeps without stopping running crews.";

    return [stateLine, nextLine, lastLine, timerLine, noteLine].join("\n");
  }

  function getAutopilotClusters() {
    return [
      {
        scope: "overview",
        controls: els.overviewAutopilotControls,
        toggleWrap: els.overviewAutopilotToggleWrap,
        dot: els.overviewAutopilotDot,
        label: els.overviewAutopilotLabel,
        switchEl: els.overviewAutopilotSwitch,
        meta: els.overviewAutopilotMeta,
        sweepWrap: els.overviewAutopilotSweepWrap,
        sweepBtn: els.overviewAutopilotSweepBtn,
      },
      {
        scope: "boss",
        controls: els.bossAutopilotControls,
        toggleWrap: els.bossAutopilotToggleWrap,
        dot: els.bossAutopilotDot,
        label: els.bossAutopilotLabel,
        switchEl: els.bossAutopilotSwitch,
        meta: els.bossAutopilotMeta,
        sweepWrap: els.bossAutopilotSweepWrap,
        sweepBtn: els.bossAutopilotSweepBtn,
      },
    ];
  }

  function computeAutopilotViewModel(status) {
    if (!status) {
      return {
        stateKey: "loading",
        switchChecked: false,
        switchDisabled: true,
        isBusy: false,
        dotClass: "is-paused",
        labelText: "Autopilot · Checking…",
        metaText: "Checking…",
        metaTooltip: "Checking Autopilot schedule…",
        toggleTooltip: "Pausing suppresses future sweeps without stopping running crews",
        sweepDisabled: true,
        sweepText: "Sweep Now",
        sweepTooltip: "Checking Autopilot status…",
      };
    }

    const isPaused = Boolean(status.paused || !status.enabled);
    const isSweeping = Boolean(status.sweep_running);
    const nextHHMM = formatAutopilotTimeHHMM(status.next_run_at);
    const metaTooltip = buildAutopilotMetaTooltip(status);

    let stateKey = "active";
    let switchChecked = !isPaused;
    let switchDisabled = false;
    let dotClass = "is-active";
    let labelText = "Autopilot · Active";
    let metaText = nextHHMM
      ? `Next ${nextHHMM}`
      : status.timer_active
        ? "Timer active"
        : "Timer off";
    let toggleTooltip = "Pause future Autopilot sweeps (running crews continue)";
    let sweepDisabled = false;
    let sweepText = "Sweep Now";
    let sweepTooltip = "Trigger an immediate Autopilot sweep";

    if (state.autopilotBusy && state.autopilotBusyAction === "toggle") {
      switchChecked =
        state.autopilotPendingEnabled !== null
          ? Boolean(state.autopilotPendingEnabled)
          : Boolean(status.enabled);
      switchDisabled = true;
      stateKey = isPaused ? "paused" : isSweeping ? "sweeping" : "active";
      dotClass = isPaused ? "is-paused" : isSweeping ? "is-sweeping" : "is-active";
      labelText = isPaused
        ? "Autopilot · Paused"
        : isSweeping
          ? "Autopilot · Sweeping"
          : "Autopilot · Active";
      metaText = "Updating…";
      toggleTooltip = "Updating Autopilot state…";
      sweepDisabled = true;
      sweepText = "Sweep Now";
      sweepTooltip = "Updating Autopilot state…";
    } else if (state.autopilotBusy && state.autopilotBusyAction === "trigger") {
      switchChecked = Boolean(status.enabled);
      switchDisabled = true;
      stateKey = "triggering";
      dotClass = "is-sweeping";
      labelText = "Autopilot · Active";
      metaText = "Triggering…";
      toggleTooltip = "Triggering Autopilot sweep…";
      sweepDisabled = true;
      sweepText = "Triggering…";
      sweepTooltip = "Triggering Autopilot sweep…";
    } else if (isPaused) {
      stateKey = "paused";
      switchChecked = false;
      dotClass = "is-paused";
      labelText = "Autopilot · Paused";
      metaText = isSweeping ? "Finishing sweep…" : "Sweeps paused";
      toggleTooltip = "Resume scheduled Autopilot sweeps";
      sweepDisabled = true;
      sweepText = "Sweep Now";
      sweepTooltip = isSweeping
        ? "Autopilot is paused while the active sweep finishes"
        : "Resume Autopilot to trigger a sweep";
    } else if (isSweeping) {
      stateKey = "sweeping";
      switchChecked = true;
      dotClass = "is-sweeping";
      labelText = "Autopilot · Sweeping";
      metaText = nextHHMM ? `Next ${nextHHMM}` : "In progress";
      toggleTooltip = "Pause future Autopilot sweeps (current sweep will finish)";
      sweepDisabled = true;
      sweepText = "Sweep Now";
      sweepTooltip = "Sweep already in progress";
    } else if (state.autopilotTriggeredFeedback) {
      stateKey = "active";
      switchChecked = true;
      dotClass = "is-sweeping";
      labelText = "Autopilot · Active";
      metaText = "Triggered";
      sweepDisabled = false;
      sweepText = "Sweep Now";
      sweepTooltip = "Trigger an immediate Autopilot sweep";
    }

    return {
      stateKey,
      switchChecked,
      switchDisabled,
      isBusy: Boolean(state.autopilotBusy),
      dotClass,
      labelText,
      metaText,
      metaTooltip,
      toggleTooltip,
      sweepDisabled,
      sweepText,
      sweepTooltip,
    };
  }

  function renderAutopilotControls(autopilotPayload) {
    const status = autopilotPayload !== undefined ? autopilotPayload : state.latestAutopilot;
    const vm = computeAutopilotViewModel(status);

    for (const cluster of getAutopilotClusters()) {
      if (cluster.controls) {
        if (cluster.controls.dataset) {
          cluster.controls.dataset.autopilotState = vm.stateKey;
        }
        cluster.controls.setAttribute("data-autopilot-state", vm.stateKey);
      }
      if (cluster.toggleWrap) {
        cluster.toggleWrap.classList.toggle("is-paused", !vm.switchChecked);
        cluster.toggleWrap.classList.toggle("is-busy", vm.isBusy);
        cluster.toggleWrap.setAttribute("aria-busy", vm.isBusy ? "true" : "false");
        setCustomTooltip(cluster.toggleWrap, vm.toggleTooltip);
      }
      if (cluster.dot) {
        cluster.dot.className = `autopilot-dot ${vm.dotClass}`;
      }
      if (cluster.label) {
        cluster.label.textContent = vm.labelText;
      }
      if (cluster.switchEl) {
        cluster.switchEl.checked = vm.switchChecked;
        cluster.switchEl.disabled = vm.switchDisabled;
        cluster.switchEl.setAttribute("aria-checked", vm.switchChecked ? "true" : "false");
        cluster.switchEl.setAttribute(
          "aria-label",
          vm.switchChecked ? "Pause Autopilot sweeps" : "Resume Autopilot sweeps"
        );
      }
      if (cluster.meta) {
        cluster.meta.textContent = vm.metaText;
        setCustomTooltip(cluster.meta, vm.metaTooltip);
      }
      if (cluster.sweepBtn) {
        cluster.sweepBtn.textContent = vm.sweepText;
        cluster.sweepBtn.disabled = vm.sweepDisabled;
        cluster.sweepBtn.setAttribute("aria-disabled", vm.sweepDisabled ? "true" : "false");
        if (vm.sweepDisabled) {
          setCustomTooltip(cluster.sweepBtn, null);
        } else {
          setCustomTooltip(cluster.sweepBtn, vm.sweepTooltip);
        }
      }
      if (cluster.sweepWrap) {
        cluster.sweepWrap.classList.toggle("is-disabled", vm.sweepDisabled);
        if (vm.sweepDisabled) {
          setCustomTooltip(cluster.sweepWrap, vm.sweepTooltip);
        } else {
          setCustomTooltip(cluster.sweepWrap, null);
        }
      }
    }
  }

  async function extractApiErrorMessage(response, fallbackMessage) {
    try {
      const payload = await response.json();
      if (payload && typeof payload.detail === "string" && payload.detail.trim()) {
        return payload.detail.trim();
      }
    } catch {
      // Ignore non-JSON error body
    }
    return `${fallbackMessage} (HTTP ${response.status})`;
  }

  async function handleAutopilotToggle(desiredEnabled) {
    if (state.autopilotBusy || !state.latestAutopilot) {
      renderAutopilotControls(state.latestAutopilot);
      return;
    }
    const targetEnabled = Boolean(desiredEnabled);
    clearAutopilotTriggeredTimer();
    state.autopilotMutationSeq += 1;
    state.autopilotBusy = true;
    state.autopilotBusyAction = "toggle";
    state.autopilotPendingEnabled = targetEnabled;
    state.autopilotError = null;
    renderAutopilotControls(state.latestAutopilot);
    renderActiveCrewsNotices();

    try {
      const response = await fetch("/api/autopilot", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ enabled: targetEnabled }),
      });
      if (!response.ok) {
        const errDetail = await extractApiErrorMessage(
          response,
          targetEnabled ? "Failed to resume Autopilot" : "Failed to pause Autopilot"
        );
        throw new Error(errDetail);
      }
      const updated = await response.json();
      state.latestAutopilot = updated;
      state.autopilotError = null;
    } catch (err) {
      state.autopilotError =
        err instanceof Error ? err.message : "Failed to update Autopilot state";
    } finally {
      state.autopilotMutationSeq += 1;
      state.autopilotBusy = false;
      state.autopilotBusyAction = null;
      state.autopilotPendingEnabled = null;
      renderAutopilotControls(state.latestAutopilot);
      renderActiveCrewsNotices();
    }
  }

  async function handleAutopilotTrigger() {
    if (
      state.autopilotBusy ||
      !state.latestAutopilot ||
      state.latestAutopilot.paused ||
      !state.latestAutopilot.enabled ||
      state.latestAutopilot.sweep_running
    ) {
      return;
    }

    clearAutopilotTriggeredTimer();
    state.autopilotMutationSeq += 1;
    state.autopilotBusy = true;
    state.autopilotBusyAction = "trigger";
    state.autopilotError = null;
    renderAutopilotControls(state.latestAutopilot);
    renderActiveCrewsNotices();

    try {
      const response = await fetch("/api/autopilot/trigger", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        const errDetail = await extractApiErrorMessage(
          response,
          "Failed to trigger Autopilot sweep"
        );
        throw new Error(errDetail);
      }
      const updated = await response.json();
      state.latestAutopilot = updated;
      state.autopilotError = null;
      if (!updated.sweep_running && updated.enabled && !updated.paused) {
        state.autopilotTriggeredFeedback = true;
        state.autopilotTriggeredTimerId = window.setTimeout(() => {
          state.autopilotTriggeredTimerId = null;
          state.autopilotTriggeredFeedback = false;
          renderAutopilotControls(state.latestAutopilot);
        }, 4000);
      }
    } catch (err) {
      state.autopilotError =
        err instanceof Error ? err.message : "Failed to trigger Autopilot sweep";
    } finally {
      state.autopilotMutationSeq += 1;
      state.autopilotBusy = false;
      state.autopilotBusyAction = null;
      renderAutopilotControls(state.latestAutopilot);
      renderActiveCrewsNotices();
    }
  }

  function renderOverviewActiveCrews(crewPayload) {
    if (!els.overviewActiveCrews || !els.overviewActiveCrewsGrid) {
      return;
    }
    const payload = crewPayload || state.latestCrew;
    const maxSlots = getMaxConcurrentCrews();
    const liveRuns = getLiveCrewRuns();

    const standaloneRuns = getStandaloneAgentRuns(payload);
    if (els.overviewActiveCrewsBadge) {
      if (liveRuns.length === 0 && standaloneRuns.length === 0) {
        els.overviewActiveCrewsBadge.textContent = "Idle";
        els.overviewActiveCrewsBadge.className = "badge badge-neutral";
      } else if (liveRuns.length === 0) {
        els.overviewActiveCrewsBadge.textContent =
          standaloneRuns.length === 1
            ? "1 Standalone"
            : `${standaloneRuns.length} Standalone`;
        els.overviewActiveCrewsBadge.className = "badge badge-info is-live-running";
      } else if (standaloneRuns.length > 0) {
        els.overviewActiveCrewsBadge.textContent = `${liveRuns.length} / ${maxSlots} · +${standaloneRuns.length} Standalone`;
        els.overviewActiveCrewsBadge.className = "badge badge-info is-live-running";
      } else {
        els.overviewActiveCrewsBadge.textContent = `${liveRuns.length} / ${maxSlots} Active`;
        els.overviewActiveCrewsBadge.className = "badge badge-info is-live-running";
      }
    }

    if (els.overviewStandaloneAgents) {
      // Audit loops are consolidated into the compact violet #overview-audit-loops-strip
      // (with direct "View in Boss →" jump) instead of duplicating giant full-width rows.
      const hasConsolidatedLoopStrip = Boolean(els.overviewAuditLoopsStrip);
      const visibleStandaloneRuns = hasConsolidatedLoopStrip
        ? standaloneRuns.filter((sRun) => {
            const rid = String((sRun && sRun.run_id) || "");
            return (
              !rid.startsWith("security-harden-loop:") &&
              !rid.startsWith("refactor-audit-loop:")
            );
          })
        : standaloneRuns;

      if (visibleStandaloneRuns.length === 0) {
        els.overviewStandaloneAgents.classList.add("hidden");
        clearNode(els.overviewStandaloneAgents);
      } else {
        const sNodes = visibleStandaloneRuns.map((sRun) => {
          const card = el("div", "overview-standalone-card");
          const left = el("div", "overview-standalone-left");
          left.appendChild(el("span", "badge badge-info is-live-running", "Standalone"));
          left.appendChild(
            el("span", "overview-standalone-title", sRun.agent_label || "Standalone Agent")
          );
          if (sRun.project) {
            left.appendChild(el("span", "overview-standalone-project mono", sRun.project));
          }
          const metaBits = [];
          if (sRun.summary) metaBits.push(sRun.summary);
          if (sRun.pid) metaBits.push(`PID ${sRun.pid}`);
          if (metaBits.length > 0) {
            left.appendChild(el("span", "overview-standalone-meta mono", metaBits.join(" · ")));
          }
          if (sRun.started_at) {
            const elapsedSec = Math.max(
              0,
              Math.floor((Date.now() - Date.parse(sRun.started_at)) / 1000)
            );
            if (Number.isFinite(elapsedSec)) {
              const mins = Math.floor(elapsedSec / 60);
              const secs = elapsedSec % 60;
              const elapsedSpan = el(
                "span",
                "overview-standalone-meta overview-standalone-elapsed mono",
                mins > 0 ? `${mins}m ${secs}s` : `${secs}s`
              );
              elapsedSpan.setAttribute("data-crew-elapsed-run", sRun.started_at);
              elapsedSpan.setAttribute("data-crew-elapsed-prefix", "standalone");
              left.appendChild(elapsedSpan);
            }
          }
          card.appendChild(left);

          const right = el("div", "overview-standalone-right");
          if (sRun.project && sRun.project !== "workspace") {
            const jumpBtn = el("button", "btn-ghost sec-finding-btn", "View in Boss →");
            jumpBtn.type = "button";
            jumpBtn.addEventListener("click", () => {
              if (typeof openBossAuditLoopsMetaView === "function") {
                const lType =
                  String(sRun.agent_type || "").includes("refactor") ? "refactor" : "security";
                openBossAuditLoopsMetaView(`${sRun.project}::${lType}`);
              } else if (typeof setActiveTab === "function") {
                setActiveTab("boss", { pushHistory: true });
              }
            });
            right.appendChild(jumpBtn);
          }
          card.appendChild(right);
          return card;
        });
        els.overviewStandaloneAgents.classList.remove("hidden");
        replaceNodeChildren(els.overviewStandaloneAgents, ...sNodes);
      }
    }

    renderActiveCrewsNotices(payload);

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) return;
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            clearNode(target);
            for (const child of nodes) {
              if (child !== null && child !== undefined) target.appendChild(child);
            }
          }
        };
    const gridFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const gridCards = [];
    const appendCard = (card) => {
      if (gridFrag) {
        gridFrag.appendChild(card);
      } else {
        gridCards.push(card);
      }
    };

    const slotCount = Math.max(1, maxSlots);
    if (liveRuns.length > slotCount) {
      liveRuns.forEach((run, idx) => {
        appendCard(buildActiveCrewSlotCard(run, `Crew ${idx + 1}`, { context: "overview" }));
      });
      if (gridFrag) {
        swapChildren(els.overviewActiveCrewsGrid, gridFrag);
      } else {
        swapChildren(els.overviewActiveCrewsGrid, ...gridCards);
      }
      return;
    }

    const pinnedSlots = new Array(slotCount).fill(null);
    const unpinnedRuns = [];
    for (const run of liveRuns) {
      const slotNum = crewSlotSortKey(run.crew_id);
      if (slotNum >= 1 && slotNum <= slotCount && !pinnedSlots[slotNum - 1]) {
        pinnedSlots[slotNum - 1] = run;
      } else {
        unpinnedRuns.push(run);
      }
    }
    for (const run of unpinnedRuns) {
      const openIdx = pinnedSlots.findIndex((item) => item === null);
      if (openIdx !== -1) {
        pinnedSlots[openIdx] = run;
      }
    }

    pinnedSlots.forEach((run, idx) => {
      const slotLabel = `Crew ${idx + 1}`;
      if (run) {
        appendCard(buildActiveCrewSlotCard(run, slotLabel, { context: "overview" }));
      } else {
        appendCard(buildOverviewIdleCrewSlotCard(slotLabel));
      }
    });
    if (gridFrag) {
      swapChildren(els.overviewActiveCrewsGrid, gridFrag);
    } else {
      swapChildren(els.overviewActiveCrewsGrid, ...gridCards);
    }
  }

