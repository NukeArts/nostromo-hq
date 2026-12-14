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

