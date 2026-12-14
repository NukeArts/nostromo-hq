  const overnightDraft = {
    open: false,
    startTime: "01:00",
    endTime: "10:00",
    lastActivityPingMs: 0,
    settingsRevision: 0,
  };

  function parseHhmmToMinutes(raw, fallbackMinutes) {
    const m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(String(raw || "").trim());
    if (!m) return fallbackMinutes;
    return Number(m[1]) * 60 + Number(m[2]);
  }

  function minutesToHhmm(totalMinutes) {
    const wrapped = ((Math.round(totalMinutes) % 1440) + 1440) % 1440;
    const h = Math.floor(wrapped / 60);
    const m = wrapped % 60;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  }

  function formatWindowDuration(startMin, endMin) {
    let diff = endMin - startMin;
    if (diff <= 0) diff += 1440;
    const hours = Math.floor(diff / 60);
    const mins = diff % 60;
    return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`;
  }

  function renderOvernightWindowPopover() {
    const startMin = parseHhmmToMinutes(overnightDraft.startTime, 1 * 60);
    const endMin = parseHhmmToMinutes(overnightDraft.endTime, 10 * 60);
    if (els.overnightStartDisplay) {
      els.overnightStartDisplay.textContent = overnightDraft.startTime;
    }
    if (els.overnightEndDisplay) {
      els.overnightEndDisplay.textContent = overnightDraft.endTime;
    }
    if (els.overnightPopoverDuration) {
      els.overnightPopoverDuration.textContent = formatWindowDuration(startMin, endMin);
    }
    if (els.overnightVisualSegA && els.overnightVisualSegB) {
      if (startMin === endMin) {
        els.overnightVisualSegA.style.left = "0%";
        els.overnightVisualSegA.style.width = "100%";
        els.overnightVisualSegB.classList.add("hidden");
      } else if (startMin < endMin) {
        els.overnightVisualSegA.style.left = `${(startMin / 1440) * 100}%`;
        els.overnightVisualSegA.style.width = `${((endMin - startMin) / 1440) * 100}%`;
        els.overnightVisualSegB.classList.add("hidden");
      } else {
        els.overnightVisualSegA.style.left = `${(startMin / 1440) * 100}%`;
        els.overnightVisualSegA.style.width = `${((1440 - startMin) / 1440) * 100}%`;
        els.overnightVisualSegB.style.left = "0%";
        els.overnightVisualSegB.style.width = `${(endMin / 1440) * 100}%`;
        els.overnightVisualSegB.classList.remove("hidden");
      }
    }
    if (els.overnightWindowPopover && typeof els.overnightWindowPopover.querySelectorAll === "function") {
      const currentKey = `${overnightDraft.startTime}-${overnightDraft.endTime}`;
      for (const btn of els.overnightWindowPopover.querySelectorAll("[data-overnight-preset]")) {
        btn.classList.toggle("is-selected", btn.getAttribute("data-overnight-preset") === currentKey);
      }
    }
  }

  function setOvernightPopoverOpen(open) {
    overnightDraft.open = Boolean(open);
    if (overnightDraft.open) {
      if (state.overnightPool) {
        overnightDraft.startTime = String(state.overnightPool.start_time || "01:00");
        overnightDraft.endTime = String(state.overnightPool.end_time || "10:00");
      }
      renderOvernightWindowPopover();
    }
    if (els.overnightWindowPopover) {
      const popover = els.overnightWindowPopover;
      popover.classList.toggle("hidden", !overnightDraft.open);
      popover.classList.remove("opens-up");
      if (overnightDraft.open) {
        const bounds = popover.getBoundingClientRect();
        const triggerTop = els.overnightWindowTrigger.getBoundingClientRect().top;
        if (bounds.bottom > window.innerHeight - 12 && triggerTop > window.innerHeight - bounds.top) {
          popover.classList.add("opens-up");
        }
      }
    }
    if (els.overnightWindowTrigger) {
      els.overnightWindowTrigger.setAttribute("aria-expanded", String(overnightDraft.open));
    }
  }

  function closeOvernightPopoverIfOpen() {
    if (!overnightDraft.open) return false;
    setOvernightPopoverOpen(false);
    els.overnightWindowTrigger?.focus();
    return true;
  }

  function stepOvernightDraft(field, deltaMinutes) {
    const key = field === "end" ? "endTime" : "startTime";
    const curMin = parseHhmmToMinutes(overnightDraft[key], field === "end" ? 10 * 60 : 1 * 60);
    overnightDraft[key] = minutesToHhmm(curMin + deltaMinutes);
    renderOvernightWindowPopover();
  }

  function pingOvernightUserActivity() {
    if (!els.overnightPoolBar) return;
    const nowMs = Date.now();
    if (nowMs - overnightDraft.lastActivityPingMs < 60000) return;
    overnightDraft.lastActivityPingMs = nowMs;
    if (typeof fetch !== "function") return;
    const revision = overnightDraft.settingsRevision;
    const updating = state.overnightPoolBusy;
    fetch("/api/autopilot/overnight/activity", {
      method: "POST",
      headers: { Accept: "application/json" },
    })
      .then((resp) => (resp && resp.ok ? resp.json() : null))
      .then((updated) => {
        if (updated && typeof updated === "object" && !updating && revision === overnightDraft.settingsRevision) {
          state.overnightPool = updated;
          renderOvernightPoolBar(updated);
        }
      })
      .catch(() => {});
  }

  function renderOvernightPoolBar(poolState) {
    if (!els.overnightPoolBar) return;
    if (!poolState) {
      if (els.overnightPoolStatusBadge) {
        setBadge(els.overnightPoolStatusBadge, "Unavailable", "neutral");
      }
      return;
    }

    const activeNow = Boolean(poolState.active_now);
    const enabled = Boolean(poolState.enabled);
    const deferredByActivity = Boolean(poolState.deferred_by_activity);
    const deferOnActivity = poolState.defer_on_activity !== false;
    const queueLow = poolState.queue_low_to_overnight_pool === true;
    const lowTip = `Include LOW Refactor and Security is ${queueLow ? "on" : "off"}.`;
    const deferMins = Number(poolState.activity_defer_minutes || 15);
    const queuedCount = Number(poolState.queued_count || 0);
    const startTime = String(poolState.start_time || "01:00");
    const endTime = String(poolState.end_time || "10:00");
    const label = String(poolState.status_label || (activeNow ? "Active" : "Armed"));

    if (els.overnightPoolStatusBadge) {
      const variant = activeNow ? "ok" : deferredByActivity ? "warn" : enabled ? "info" : "neutral";
      setBadge(els.overnightPoolStatusBadge, label, variant);
      const tip = activeNow
        ? `Overnight Pool is running now (window ${startTime}–${endTime}).`
        : deferredByActivity
          ? `Inside window (${startTime}–${endTime}), but deferred +${deferMins}m after your latest Superboss / HQ activity.`
          : enabled
            ? `Overnight Pool tickets wait until ${startTime}–${endTime} local time${deferOnActivity ? ` (+${deferMins}m after user activity)` : ""}.`
            : "Overnight Pool schedule is off; overnight tickets will wait until started or re-armed.";
      setCustomTooltip(els.overnightPoolStatusBadge, `${tip}\n${lowTip}`);
    }

    if (els.overnightActivityDeferBtn) {
      els.overnightActivityDeferBtn.disabled = Boolean(state.overnightPoolBusy);
      els.overnightActivityDeferBtn.setAttribute("aria-pressed", String(deferOnActivity));
      els.overnightActivityDeferBtn.classList.toggle("is-active-pool", deferOnActivity);
      els.overnightActivityDeferBtn.classList.toggle("is-schedule-off", !deferOnActivity);
      els.overnightActivityDeferBtn.textContent = deferOnActivity
        ? `+${deferMins}m · On`
        : `+${deferMins}m · Off`;
    }

    if (els.overnightQueueLowBtn) {
      els.overnightQueueLowBtn.disabled = Boolean(state.overnightPoolBusy);
      els.overnightQueueLowBtn.setAttribute("aria-pressed", String(queueLow));
      els.overnightQueueLowBtn.classList.toggle("is-active-pool", queueLow);
      els.overnightQueueLowBtn.classList.toggle("is-schedule-off", !queueLow);
      els.overnightQueueLowBtn.textContent = queueLow ? "On" : "Off";
    }

    if (els.overnightPoolCount) {
      els.overnightPoolCount.textContent = `${queuedCount} queued`;
      els.overnightPoolCount.classList.toggle("has-queued", queuedCount > 0);
      setCustomTooltip(
        els.overnightPoolCount,
        queuedCount > 0
          ? `${queuedCount} open ticket(s) waiting in the Overnight Pool — click to view in Boss`
          : "No open tickets currently in the Overnight Pool"
      );
    }

    if (els.overnightWindowLabel) {
      els.overnightWindowLabel.textContent = `${startTime} – ${endTime}`;
    }
    setCustomTooltip(els.overnightWindowTrigger, `Configure Overnight Pool settings.\n${lowTip}`);
    if (!overnightDraft.open) {
      overnightDraft.startTime = startTime;
      overnightDraft.endTime = endTime;
    }

    if (els.overnightScheduleBtn) {
      els.overnightScheduleBtn.disabled = Boolean(state.overnightPoolBusy);
      els.overnightScheduleBtn.setAttribute("aria-pressed", String(enabled));
      els.overnightScheduleBtn.classList.toggle("is-schedule-off", !enabled);
      els.overnightScheduleBtn.textContent = enabled ? "Schedule: On" : "Schedule: Off";
      setCustomTooltip(
        els.overnightScheduleBtn,
        enabled
          ? `Nightly window (${startTime}–${endTime}) is armed — click to turn off`
          : "Nightly window schedule is off — click to arm"
      );
    }

    if (els.overnightRunToggleBtn) {
      els.overnightRunToggleBtn.disabled = Boolean(state.overnightPoolBusy);
      els.overnightRunToggleBtn.setAttribute("aria-pressed", String(activeNow));
      els.overnightRunToggleBtn.classList.toggle("is-active-pool", activeNow);
      els.overnightRunToggleBtn.textContent = activeNow ? "Stop Pool" : "Start Pool";
      setCustomTooltip(
        els.overnightRunToggleBtn,
        activeNow
          ? "Stop the Overnight Pool now (holds remaining overnight tickets)"
          : "Start running Overnight Pool tickets immediately"
      );
    }

    if (els.overnightSaveWindowBtn) {
      els.overnightSaveWindowBtn.disabled = Boolean(state.overnightPoolBusy);
    }
  }

  async function fetchOvernightPool() {
    if (!els.overnightPoolBar || state.overnightPoolBusy || typeof fetch !== "function") return;
    const revision = overnightDraft.settingsRevision;
    try {
      const resp = await fetch("/api/autopilot/overnight", {
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const data = await resp.json();
      if (revision !== overnightDraft.settingsRevision) return;
      state.overnightPool = data;
      renderOvernightPoolBar(data);
    } catch {
      if (!state.overnightPool) {
        renderOvernightPoolBar(null);
      }
    }
  }

  async function updateOvernightPool(patch, { triggerSweep = false } = {}) {
    if (state.overnightPoolBusy) return;
    state.overnightPoolBusy = true;
    overnightDraft.settingsRevision += 1;
    renderOvernightPoolBar(state.overnightPool);
    try {
      const resp = await fetch("/api/autopilot/overnight", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(patch),
      });
      if (!resp.ok) {
        const errPayload = await resp.json().catch(() => null);
        throw new Error(
          (errPayload && errPayload.detail) || `Overnight Pool update failed (HTTP ${resp.status})`
        );
      }
      const updated = await resp.json();
      state.overnightPool = updated;
      renderOvernightPoolBar(updated);
      if (triggerSweep && state.latestAutopilot && state.latestAutopilot.enabled) {
        fetch("/api/autopilot/trigger", {
          method: "POST",
          headers: { Accept: "application/json" },
        }).catch(() => {});
      }
    } catch (err) {
      setNotice(
        els.overviewActiveCrewsNotice,
        err && err.message ? err.message : "Could not update Overnight Pool",
        true
      );
    } finally {
      state.overnightPoolBusy = false;
      renderOvernightPoolBar(state.overnightPool);
    }
  }

  function renderBossOvernightButton(
    detail,
    { isThisRunning = false, isDone = false, isLaunching = false } = {}
  ) {
    if (!els.bossOvernightTicketBtn) return;
    if (!detail || isDone || isThisRunning || isLaunching) {
      els.bossOvernightTicketBtn.classList.add("hidden");
      els.bossOvernightTicketBtn.classList.remove("is-overnight");
      els.bossOvernightTicketBtn.disabled = true;
      setCustomTooltip(els.bossOvernightTicketBtn, "");
      return;
    }
    const ticketIdKey = String(detail.id);
    const isBusy = state.bossOvernightTicketIds.has(ticketIdKey);
    const isOvernight = Boolean(detail.overnight);
    els.bossOvernightTicketBtn.classList.remove("hidden");
    els.bossOvernightTicketBtn.classList.toggle("is-overnight", isOvernight);
    els.bossOvernightTicketBtn.setAttribute("aria-pressed", String(isOvernight));
    els.bossOvernightTicketBtn.disabled = isBusy;
    if (isBusy) {
      els.bossOvernightTicketBtn.textContent = isOvernight ? "Removing…" : "Moving…";
    } else if (isOvernight) {
      els.bossOvernightTicketBtn.textContent = "🌙 Remove Overnight";
      setCustomTooltip(
        els.bossOvernightTicketBtn,
        "Ticket is in the Autopilot Overnight Pool — click to move back to normal queue"
      );
    } else {
      els.bossOvernightTicketBtn.textContent = "🌙 Overnight";
      setCustomTooltip(
        els.bossOvernightTicketBtn,
        "Move this ticket to the Autopilot Overnight Pool"
      );
    }
  }

  async function handleBossOvernightTicketClick() {
    const detail = state.selectedBossTicketDetail;
    if (!detail || !detail.id) return;
    const ticketIdKey = String(detail.id);
    if (state.bossOvernightTicketIds.has(ticketIdKey)) return;
    const isOvernight = Boolean(detail.overnight);
    const endpoint = isOvernight
      ? `/api/tickets/${encodeURIComponent(detail.ticket_key || detail.id)}/overnight/remove`
      : `/api/tickets/${encodeURIComponent(detail.ticket_key || detail.id)}/overnight`;
    state.bossOvernightTicketIds.add(ticketIdKey);
    renderBossOvernightButton(detail);
    try {
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) {
        const errPayload = await resp.json().catch(() => null);
        throw new Error(
          (errPayload && errPayload.detail) || `Failed to update overnight pool (HTTP ${resp.status})`
        );
      }
      const updated = await resp.json();
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        state.selectedBossTicketDetail = updated;
        renderBossTicketDetail(updated);
      }
      if (typeof refreshAll === "function") {
        void refreshAll({ quiet: true });
      } else {
        void fetchOvernightPool();
      }
    } catch (err) {
      setNotice(
        els.bossDialogueError,
        err && err.message ? err.message : "Could not update Overnight Pool status",
        true
      );
    } finally {
      state.bossOvernightTicketIds.delete(ticketIdKey);
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        renderBossOvernightButton(state.selectedBossTicketDetail);
      }
    }
  }

  function bindOvernightPoolEvents() {
    if (els.overnightPoolCount) {
      els.overnightPoolCount.addEventListener("click", () => {
        state.bossTicketStatusFilter = "overnight";
        if (typeof setActiveTab === "function") {
          setActiveTab("boss");
        }
        if (state.latestTickets && typeof renderBossTicketList === "function") {
          renderBossTicketList(state.latestTickets);
        }
      });
    }
    if (els.overnightWindowTrigger) {
      els.overnightWindowTrigger.addEventListener("click", (event) => {
        event.stopPropagation();
        setOvernightPopoverOpen(!overnightDraft.open);
      });
    }
    if (els.overnightStartDec) {
      els.overnightStartDec.addEventListener("click", () => stepOvernightDraft("start", -30));
    }
    if (els.overnightStartInc) {
      els.overnightStartInc.addEventListener("click", () => stepOvernightDraft("start", 30));
    }
    if (els.overnightEndDec) {
      els.overnightEndDec.addEventListener("click", () => stepOvernightDraft("end", -30));
    }
    if (els.overnightEndInc) {
      els.overnightEndInc.addEventListener("click", () => stepOvernightDraft("end", 30));
    }
    if (els.overnightWindowPopover && typeof els.overnightWindowPopover.querySelectorAll === "function") {
      for (const presetBtn of els.overnightWindowPopover.querySelectorAll("[data-overnight-preset]")) {
        presetBtn.addEventListener("click", () => {
          const val = String(presetBtn.getAttribute("data-overnight-preset") || "");
          const parts = val.split("-");
          if (parts.length === 2) {
            overnightDraft.startTime = parts[0];
            overnightDraft.endTime = parts[1];
            renderOvernightWindowPopover();
          }
        });
      }
    }
    if (els.overnightCancelWindowBtn) {
      els.overnightCancelWindowBtn.addEventListener("click", () => setOvernightPopoverOpen(false));
    }
    if (els.overnightSaveWindowBtn) {
      els.overnightSaveWindowBtn.addEventListener("click", () => {
        setOvernightPopoverOpen(false);
        void updateOvernightPool({
          start_time: overnightDraft.startTime,
          end_time: overnightDraft.endTime,
        });
      });
    }
    if (els.overnightActivityDeferBtn) {
      els.overnightActivityDeferBtn.addEventListener("click", () => {
        const cur = state.overnightPool ? state.overnightPool.defer_on_activity !== false : true;
        void updateOvernightPool({ defer_on_activity: !cur });
      });
    }
    if (els.overnightQueueLowBtn) {
      els.overnightQueueLowBtn.addEventListener("click", () => {
        const queueLow = state.overnightPool?.queue_low_to_overnight_pool === true;
        void updateOvernightPool({ queue_low_to_overnight_pool: !queueLow });
      });
    }
    if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
      document.addEventListener("click", (event) => {
        pingOvernightUserActivity();
        if (!overnightDraft.open) return;
        const target = event.target instanceof Element ? event.target : null;
        if (target && target.closest(".overnight-window-picker-wrap")) return;
        setOvernightPopoverOpen(false);
      });
    }
    if (els.overnightScheduleBtn) {
      els.overnightScheduleBtn.addEventListener("click", () => {
        const currentEnabled = state.overnightPool ? Boolean(state.overnightPool.enabled) : true;
        void updateOvernightPool({ enabled: !currentEnabled });
      });
    }
    if (els.overnightRunToggleBtn) {
      els.overnightRunToggleBtn.addEventListener("click", () => {
        const isActive = state.overnightPool ? Boolean(state.overnightPool.active_now) : false;
        void updateOvernightPool(
          { action: isActive ? "stop" : "start" },
          { triggerSweep: !isActive }
        );
      });
    }
    if (els.bossOvernightTicketBtn) {
      els.bossOvernightTicketBtn.addEventListener("click", () => {
        void handleBossOvernightTicketClick();
      });
    }
  }

  bindOvernightPoolEvents();
