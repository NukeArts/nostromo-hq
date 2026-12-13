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
    const queuedCount = Number(poolState.queued_count || 0);
    const startTime = String(poolState.start_time || "22:00");
    const endTime = String(poolState.end_time || "07:00");
    const label = String(poolState.status_label || (activeNow ? "Active" : "Armed"));

    if (els.overnightPoolStatusBadge) {
      const variant = activeNow ? "ok" : enabled ? "info" : "neutral";
      setBadge(els.overnightPoolStatusBadge, label, variant);
      const tip = activeNow
        ? `Overnight Pool is running now (window ${startTime}–${endTime}).`
        : enabled
          ? `Overnight Pool tickets wait until ${startTime}–${endTime} local time (or click Start Pool).`
          : "Overnight Pool schedule is off; overnight tickets will wait until started or re-armed.";
      setCustomTooltip(els.overnightPoolStatusBadge, tip);
    }

    if (els.overnightPoolCount) {
      els.overnightPoolCount.textContent = `${queuedCount} queued`;
      setCustomTooltip(
        els.overnightPoolCount,
        queuedCount > 0
          ? `${queuedCount} open ticket(s) waiting in the Overnight Pool`
          : "No open tickets currently in the Overnight Pool"
      );
    }

    if (
      els.overnightStartInput &&
      document.activeElement !== els.overnightStartInput &&
      els.overnightStartInput.value !== startTime
    ) {
      els.overnightStartInput.value = startTime;
    }
    if (
      els.overnightEndInput &&
      document.activeElement !== els.overnightEndInput &&
      els.overnightEndInput.value !== endTime
    ) {
      els.overnightEndInput.value = endTime;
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
    if (!els.overnightPoolBar) return;
    try {
      const data = await fetchJson("/api/autopilot/overnight");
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

  function syncModalBodyScrollLock() {
    if (
      typeof document === "undefined" ||
      !document.body ||
      !document.body.classList ||
      typeof document.querySelectorAll !== "function"
    ) {
      return;
    }
    const backdrops = document.querySelectorAll(
      ".project-modal-backdrop, .boss-dialogue-modal-backdrop"
    );
    let anyOpen = false;
    for (const node of backdrops) {
      if (node && node.classList && !node.classList.contains("hidden") && !node.hidden) {
        anyOpen = true;
        break;
      }
    }
    document.body.classList.toggle("is-modal-open", anyOpen);
  }

  function initModalScrollLock() {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
      return;
    }
    const backdrops = document.querySelectorAll(
      ".project-modal-backdrop, .boss-dialogue-modal-backdrop"
    );
    if (!backdrops || backdrops.length === 0) return;

    syncModalBodyScrollLock();

    if (typeof MutationObserver === "function") {
      const observer = new MutationObserver(() => {
        syncModalBodyScrollLock();
      });
      for (const backdrop of backdrops) {
        observer.observe(backdrop, {
          attributes: true,
          attributeFilter: ["class", "hidden"],
        });
      }
    }

    // Prevent wheel scroll on modal backdrops or non-scrolling headers from bleeding to the page behind.
    for (const backdrop of backdrops) {
      if (typeof backdrop.addEventListener !== "function") continue;
      backdrop.addEventListener(
        "wheel",
        (event) => {
          const target = event.target instanceof Element ? event.target : null;
          if (!target) return;
          const scrollArea = target.closest(
            ".project-modal-body, .metrics-report-modal-body, .boss-dialogue-modal-body, .audit-report-body, .design-studio-body, .project-doc-content"
          );
          if (!scrollArea) {
            event.preventDefault();
            return;
          }
          const deltaY = Number(event.deltaY || 0);
          const atTop = scrollArea.scrollTop <= 0;
          const atBottom =
            scrollArea.scrollTop + scrollArea.clientHeight >= scrollArea.scrollHeight - 1;
          if ((deltaY < 0 && atTop) || (deltaY > 0 && atBottom)) {
            event.preventDefault();
          }
        },
        { passive: false }
      );
    }
  }

  function bindOvernightPoolEvents() {
    if (els.overnightSaveWindowBtn) {
      els.overnightSaveWindowBtn.addEventListener("click", () => {
        const startVal = els.overnightStartInput ? els.overnightStartInput.value.trim() : "22:00";
        const endVal = els.overnightEndInput ? els.overnightEndInput.value.trim() : "07:00";
        void updateOvernightPool({ start_time: startVal, end_time: endVal });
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
    initModalScrollLock();
  }

  bindOvernightPoolEvents();
