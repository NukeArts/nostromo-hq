  function _attachBossFrictionClampToggle(displayText, ticketRun, detail, appendActionControl) {
    if (!shouldClampText(displayText, BOSS_FRICTION_CLAMP_CHARS, BOSS_FRICTION_CLAMP_LINES)) {
      els.bossCrewFrictionText.className = "crew-friction-text";
      return;
    }
    const ticketKey =
      (ticketRun && ticketRun.ticket_key) ||
      (detail && detail.ticket_key) ||
      (detail && detail.id !== undefined && detail.id !== null ? String(detail.id) : "unknown");
    const expandKey = `boss-friction:${ticketKey}:${shortHash(displayText)}`;
    let isExpanded = state.expandedNotes.has(expandKey);

    const toggleBtn = el("button", "btn-text-toggle");
    toggleBtn.type = "button";
    toggleBtn.setAttribute("aria-controls", "boss-crew-friction-text");

    const applyClampState = () => {
      els.bossCrewFrictionText.className = isExpanded
        ? "crew-friction-text"
        : "crew-friction-text is-clamped-2";
      toggleBtn.textContent = isExpanded ? "Show less" : "Show more";
      toggleBtn.setAttribute("aria-expanded", String(isExpanded));
    };

    toggleBtn.addEventListener("click", () => {
      isExpanded = !isExpanded;
      setNoteExpanded(expandKey, isExpanded);
      applyClampState();
    });
    applyClampState();
    appendActionControl(toggleBtn);
  }

  function _resolveBossFrictionDisplay(ticketRun, detail, isFailed) {
    const isMergeConflictStage =
      isFailed && String(ticketRun.current_stage || "").trim().toUpperCase() === "MERGE-CONFLICT";
    const failureReason =
      isFailed && typeof ticketRun.failure_reason === "string"
        ? ticketRun.failure_reason.trim()
        : "";
    const frictionSummary =
      typeof ticketRun.friction_summary === "string" ? ticketRun.friction_summary.trim() : "";

    let displayText = "";
    if (isFailed && failureReason) {
      displayText = failureReason;
    } else if (isMergeConflictStage) {
      const commentFallback = extractMergeConflictFallbackFromContext(detail);
      if (commentFallback) displayText = commentFallback;
      else if (frictionSummary && !OPAQUE_MERGE_CONFLICT_SUMMARY_RE.test(frictionSummary)) {
        displayText = frictionSummary;
      } else {
        displayText = MERGE_CONFLICT_DEFAULT_FALLBACK;
      }
    } else {
      displayText = frictionSummary;
    }

    const isMergeConflict =
      isMergeConflictStage ||
      (isFailed && Boolean(failureReason) && /\bmerge\s+conflict\b/i.test(failureReason));
    const labelText = isMergeConflict
      ? "✕ Merge Conflict"
      : isFailed
        ? frictionSummary.startsWith("Escalated")
          ? "✕ Escalated"
          : "✕ Aborted"
        : "⚠ Fix Loop";
    return { displayText, labelText };
  }

  function _renderBossFrictionFailureCta(opts) {
    const {
      ctaSlot, ticketRun, detail, isFailed, detailStatus,
      detailTicketIdKey, runFingerprint, dismissedRuns, hideBanner,
    } = opts;
    if (!ctaSlot) return;
    clearNode(ctaSlot);
    if (!isFailed || detailStatus === "done") {
      ctaSlot.classList.add("hidden");
      return;
    }
    const isResearch =
      typeof isResearchProject === "function" &&
      isResearchProject((detail && detail.project) || (ticketRun && ticketRun.project) || "");
    const rerunLabel = isResearch ? "Rerun Research" : "Rerun Crew";
    const isLaunching = Boolean(
      detailTicketIdKey && state && state.bossLaunchingTicketIds &&
      state.bossLaunchingTicketIds.has(detailTicketIdKey)
    );
    const isReopening = Boolean(
      detailTicketIdKey && state && state.bossReopeningTicketIds &&
      state.bossReopeningTicketIds.has(detailTicketIdKey)
    );
    const liveRuns = typeof getLiveCrewRuns === "function" ? getLiveCrewRuns() : [];
    const maxSlots = typeof getMaxConcurrentCrews === "function" ? getMaxConcurrentCrews() : 2;
    const isAllSlotsBusy = !isLaunching && liveRuns.length >= maxSlots;
    const allBusyTip =
      isAllSlotsBusy && typeof formatAllCrewSlotsBusyTooltip === "function"
        ? formatAllCrewSlotsBusyTooltip(liveRuns, maxSlots)
        : "";

    const rerunBtn = el("button", "crew-friction-rerun-btn", rerunLabel);
    rerunBtn.type = "button";
    rerunBtn.id = "boss-crew-friction-rerun-btn";
    rerunBtn.disabled = Boolean(isLaunching || isAllSlotsBusy || isReopening);
    if (isLaunching) rerunBtn.setAttribute("aria-busy", "true");
    if (typeof setCustomTooltip === "function") {
      if (isAllSlotsBusy && allBusyTip) {
        setCustomTooltip(
          rerunBtn,
          allBusyTip,
          `${rerunLabel} — disabled because all crew slots are busy`
        );
      } else {
        setCustomTooltip(rerunBtn, "");
      }
    }
    rerunBtn.addEventListener("click", () => {
      if (typeof handleStartCrewClick === "function") void handleStartCrewClick();
    });

    const dismissBtn = el("button", "crew-friction-dismiss-btn", "Dismiss");
    dismissBtn.type = "button";
    dismissBtn.id = "boss-crew-friction-dismiss-btn";
    dismissBtn.setAttribute("aria-label", "Dismiss failure banner for this run");
    dismissBtn.addEventListener("click", () => {
      if (detailTicketIdKey && runFingerprint && dismissedRuns) {
        dismissedRuns[detailTicketIdKey] = runFingerprint;
      }
      if (typeof hideDarkTooltip === "function") hideDarkTooltip();
      hideBanner();
      if (
        els.bossStartCrewBtn &&
        !els.bossStartCrewBtn.disabled &&
        typeof els.bossStartCrewBtn.focus === "function"
      ) {
        els.bossStartCrewBtn.focus();
      }
    });

    ctaSlot.appendChild(rerunBtn);
    ctaSlot.appendChild(dismissBtn);
    ctaSlot.classList.remove("hidden");
  }

  function _renderBossFixLoopSpotlightBanner(
    ticketRun,
    detail,
    actionsSlot,
    ctaSlot,
    appendActionControl,
    hideBanner
  ) {
    if (ticketRun.current_cycle < 2) {
      hideBanner();
      return;
    }
    const spotlight = buildBossFixLoopSpotlight(ticketRun, detail);
    if (!spotlight) {
      hideBanner();
      return;
    }
    els.bossCrewFriction.className = "crew-friction is-warn is-fix-loop-spotlight";
    els.bossCrewFriction.setAttribute("role", "status");
    els.bossCrewFrictionLabel.textContent = spotlight.label;
    clearNode(els.bossCrewFrictionText);
    els.bossCrewFrictionText.appendChild(renderBossFrictionTokens(spotlight.summary));
    if (actionsSlot) clearNode(actionsSlot);
    else clearFallbackFrictionToggles();
    if (ctaSlot) {
      clearNode(ctaSlot);
      ctaSlot.classList.add("hidden");
    }
    _attachBossFrictionClampToggle(spotlight.summary, ticketRun, detail, appendActionControl);
    for (const target of spotlight.jumpTargets) {
      const jumpBtn = el("button", "crew-friction-jump-btn", target.label);
      jumpBtn.type = "button";
      jumpBtn.setAttribute("aria-label", target.ariaLabel);
      jumpBtn.setAttribute("data-jump-gate", target.gate);
      jumpBtn.addEventListener("click", () => jumpToBossTimelineEntry(detail, target.entryMeta));
      appendActionControl(jumpBtn);
    }
  }

  function renderBossCrewFriction(ticketRun, detail = null) {
    if (!els.bossCrewFriction || !els.bossCrewFrictionLabel || !els.bossCrewFrictionText) return;
    const actionsSlot =
      els.bossCrewFrictionActions || document.getElementById("boss-crew-friction-actions");
    const ctaSlot =
      els.bossCrewFrictionCta || document.getElementById("boss-crew-friction-cta");

    const hideBanner = () => {
      els.bossCrewFriction.className = "crew-friction hidden";
      els.bossCrewFriction.setAttribute("role", "status");
      els.bossCrewFrictionLabel.textContent = "";
      clearNode(els.bossCrewFrictionText);
      els.bossCrewFrictionText.className = "crew-friction-text";
      if (actionsSlot) clearNode(actionsSlot);
      else clearFallbackFrictionToggles();
      if (ctaSlot) {
        clearNode(ctaSlot);
        ctaSlot.classList.add("hidden");
      }
    };
    const appendActionControl = (node) => {
      if (actionsSlot) actionsSlot.appendChild(node);
      else els.bossCrewFriction.appendChild(node);
    };

    if (!ticketRun) {
      hideBanner();
      return;
    }

    const isFailed = ticketRun.status === "failed";
    const detailStatus = String((detail && detail.status) || "").trim().toLowerCase();
    if (!isFailed) {
      if (detailStatus === "done" || ticketRun.status === "succeeded") {
        hideBanner();
        return;
      }
      if (ticketRun.status === "running" && Number.isInteger(ticketRun.current_cycle)) {
        _renderBossFixLoopSpotlightBanner(
          ticketRun, detail, actionsSlot, ctaSlot, appendActionControl, hideBanner
        );
        return;
      }
    }

    const detailTicketIdKey =
      detail && detail.id !== null && detail.id !== undefined ? String(detail.id) : "";
    const runFingerprint =
      isFailed && typeof buildCrewRunFingerprint === "function"
        ? buildCrewRunFingerprint(ticketRun)
        : "";
    const dismissedRuns =
      state && state.bossDismissedFrictionRuns ? state.bossDismissedFrictionRuns : null;
    if (
      isFailed &&
      detailTicketIdKey &&
      runFingerprint &&
      dismissedRuns &&
      dismissedRuns[detailTicketIdKey] === runFingerprint
    ) {
      hideBanner();
      return;
    }

    const { displayText, labelText } = _resolveBossFrictionDisplay(ticketRun, detail, isFailed);
    if (!displayText) {
      hideBanner();
      return;
    }

    els.bossCrewFriction.className = `crew-friction ${isFailed ? "is-danger" : "is-warn"}`;
    els.bossCrewFriction.setAttribute("role", isFailed ? "alert" : "status");
    els.bossCrewFrictionLabel.textContent = labelText;
    clearNode(els.bossCrewFrictionText);
    els.bossCrewFrictionText.appendChild(renderBossFrictionTokens(displayText));
    if (actionsSlot) clearNode(actionsSlot);
    else clearFallbackFrictionToggles();

    _attachBossFrictionClampToggle(displayText, ticketRun, detail, appendActionControl);
    _renderBossFrictionFailureCta({
      ctaSlot, ticketRun, detail, isFailed, detailStatus,
      detailTicketIdKey, runFingerprint, dismissedRuns, hideBanner,
    });
  }

  function syncBossCrewNotice(detail) {
    if (!els.bossCrewNotice) {
      return;
    }
    if (!detail || detail.id === null || detail.id === undefined) {
      setNotice(els.bossCrewNotice, null);
      els.bossCrewNotice.setAttribute("role", "status");
      return;
    }
    if (
      state.selectedBossTicketId !== null &&
      String(detail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    pruneStaleLaunchNoticesForTicket(detail);
    const noticeEntry = state.bossCrewNotices[String(detail.id)];
    if (noticeEntry && noticeEntry.message) {
      const variant = noticeEntry.variant || (noticeEntry.isDanger ? "danger" : "warn");
      setNotice(els.bossCrewNotice, noticeEntry.message, variant);
      els.bossCrewNotice.setAttribute("role", variant === "danger" ? "alert" : "status");
    } else {
      setNotice(els.bossCrewNotice, null);
      els.bossCrewNotice.setAttribute("role", "status");
    }
  }

  function renderBossComposerPreview() {
    if (!els.bossDialoguePreview) {
      return;
    }
    clearNode(els.bossDialoguePreview);
    const draft = els.bossDialogueInput ? els.bossDialogueInput.value : "";
    els.bossDialoguePreview.appendChild(
      renderMarkdownToFragment(draft, "Nothing to preview yet.")
    );
  }

  function setBossComposerMode(mode) {
    const resolved = mode === "preview" ? "preview" : "write";
    state.bossComposerMode = resolved;
    const isPreview = resolved === "preview";

    if (els.bossDialogueModeWrite) {
      els.bossDialogueModeWrite.classList.toggle("is-active", !isPreview);
      els.bossDialogueModeWrite.setAttribute("aria-pressed", String(!isPreview));
    }
    if (els.bossDialogueModePreview) {
      els.bossDialogueModePreview.classList.toggle("is-active", isPreview);
      els.bossDialogueModePreview.setAttribute("aria-pressed", String(isPreview));
    }
    if (els.bossDialogueInput) {
      els.bossDialogueInput.classList.toggle("hidden", isPreview);
    }
    if (els.bossDialoguePreview) {
      els.bossDialoguePreview.classList.toggle("hidden", !isPreview);
      if (isPreview) {
        renderBossComposerPreview();
      }
    }
  }

  function setBossStartCrewButtonVariant(isCompletedQuiet) {
    if (!els.bossStartCrewBtn) {
      return;
    }
    if (isCompletedQuiet) {
      els.bossStartCrewBtn.classList.remove("btn-primary");
      els.bossStartCrewBtn.classList.add("btn-secondary");
    } else {
      els.bossStartCrewBtn.classList.add("btn-primary");
      els.bossStartCrewBtn.classList.remove("btn-secondary");
    }
  }

  function renderBossCrewMeta(run) {
    if (!els.bossCrewMeta) {
      return;
    }
    if (!run) {
      els.bossCrewMeta.textContent = "";
      els.bossCrewMeta.classList.add("hidden");
      setCustomTooltip(els.bossCrewMeta, "");
      return;
    }
    const metaText = formatCrewOriginPortMeta(run);
    if (!metaText) {
      els.bossCrewMeta.textContent = "";
      els.bossCrewMeta.classList.add("hidden");
      setCustomTooltip(els.bossCrewMeta, "");
      return;
    }
    els.bossCrewMeta.textContent = metaText;
    els.bossCrewMeta.classList.remove("hidden");
    setCustomTooltip(els.bossCrewMeta, formatCrewWorktreeTooltip(run), `Crew metadata: ${metaText}`);
  }

  function formatAllCrewSlotsBusyTooltip(liveRuns, maxSlots) {
    const runs = Array.isArray(liveRuns) ? liveRuns : [];
    const lines = runs.map(
      (run, idx) => `${run.crew_id || `Crew ${idx + 1}`}: ${run.ticket_key} (${run.project})`
    );
    if (lines.length === 0) {
      return `All ${maxSlots} crew slots are currently busy.`;
    }
    return `All ${maxSlots} crew slots are busy:\n${lines.join("\n")}`;
  }

  function openBossRerunDoneConfirm() {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const ticketIdKey = String(detail.id);
    const isDone = String(detail.status || "").trim().toLowerCase() === "done";
    if (!isDone) {
      return;
    }
    if (
      state.bossLaunchingTicketIds.has(ticketIdKey) ||
      state.bossReopeningTicketIds.has(ticketIdKey)
    ) {
      return;
    }
    const currentRun = getEffectiveTicketRun(detail);
    if (currentRun && currentRun.status === "running") {
      return;
    }
    if (getLiveCrewRuns().length >= getMaxConcurrentCrews()) {
      return;
    }
    state.bossRerunDoneConfirmTicketId = ticketIdKey;
    hideDarkTooltip();
    renderBossCrewControls(detail);
    if (
      els.bossRerunDoneCancelBtn &&
      typeof els.bossRerunDoneCancelBtn.focus === "function"
    ) {
      els.bossRerunDoneCancelBtn.focus();
    }
  }

  function closeBossRerunDoneConfirm({ restoreFocus = false } = {}) {
    if (state.bossRerunDoneConfirmTicketId === null) {
      return;
    }
    state.bossRerunDoneConfirmTicketId = null;
    hideDarkTooltip();
    if (
      state.selectedBossTicketDetail &&
      String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
    ) {
      renderBossCrewControls(state.selectedBossTicketDetail);
    } else if (els.bossRerunDoneConfirm) {
      els.bossRerunDoneConfirm.classList.add("hidden");
    }
    if (
      restoreFocus &&
      els.bossRerunDoneBtn &&
      !els.bossRerunDoneBtn.classList.contains("hidden") &&
      !els.bossRerunDoneBtn.disabled &&
      typeof els.bossRerunDoneBtn.focus === "function"
    ) {
      els.bossRerunDoneBtn.focus();
    }
  }

  function renderBossRerunDoneControls(
    detail,
    {
      isDone = false,
      isThisRunning = false,
      isLaunching = false,
      isReopening = false,
      isAllSlotsBusy = false,
      allBusyTip = "",
    } = {}
  ) {
    const wrap = els.bossRerunDoneWrap;
    const triggerBtn = els.bossRerunDoneBtn;
    const confirmBox = els.bossRerunDoneConfirm;
    const confirmBtn = els.bossRerunDoneConfirmBtn;
    const cancelBtn = els.bossRerunDoneCancelBtn;

    const ticketIdKey =
      detail && detail.id !== null && detail.id !== undefined ? String(detail.id) : null;
    const shouldShow = Boolean(detail && isDone && !isThisRunning && !isLaunching);

    if (!shouldShow) {
      if (ticketIdKey !== null && state.bossRerunDoneConfirmTicketId === ticketIdKey) {
        state.bossRerunDoneConfirmTicketId = null;
      }
      if (wrap) {
        wrap.classList.add("hidden");
      }
      if (confirmBox) {
        confirmBox.classList.add("hidden");
      }
      if (triggerBtn) {
        triggerBtn.classList.remove("hidden");
        triggerBtn.disabled = true;
        triggerBtn.removeAttribute("aria-label");
        setCustomTooltip(triggerBtn, "");
      }
      if (confirmBtn) {
        confirmBtn.disabled = true;
        confirmBtn.removeAttribute("aria-label");
        setCustomTooltip(confirmBtn, "");
      }
      if (cancelBtn) {
        cancelBtn.disabled = true;
      }
      return;
    }

    if (!wrap) {
      return;
    }

    wrap.classList.remove("hidden");
    const isConfirmOpen =
      ticketIdKey !== null && state.bossRerunDoneConfirmTicketId === ticketIdKey;
    const isBlocked = Boolean(isAllSlotsBusy || isReopening || isLaunching);

    if (isConfirmOpen && confirmBox) {
      if (triggerBtn) {
        triggerBtn.classList.add("hidden");
        triggerBtn.disabled = true;
        triggerBtn.removeAttribute("aria-label");
        setCustomTooltip(triggerBtn, "");
      }
      confirmBox.classList.remove("hidden");
      if (confirmBtn) {
        confirmBtn.disabled = isBlocked;
        if (isAllSlotsBusy && allBusyTip) {
          setCustomTooltip(
            confirmBtn,
            allBusyTip,
            "Confirm Rerun — disabled because all crew slots are busy"
          );
        } else {
          confirmBtn.removeAttribute("aria-label");
          setCustomTooltip(confirmBtn, "");
        }
      }
      if (cancelBtn) {
        cancelBtn.disabled = Boolean(isReopening || isLaunching);
      }
    } else {
      if (confirmBox) {
        confirmBox.classList.add("hidden");
      }
      if (confirmBtn) {
        confirmBtn.disabled = true;
        confirmBtn.removeAttribute("aria-label");
        setCustomTooltip(confirmBtn, "");
      }
      if (cancelBtn) {
        cancelBtn.disabled = false;
      }
      if (triggerBtn) {
        triggerBtn.classList.remove("hidden");
        triggerBtn.disabled = isBlocked;
        if (isAllSlotsBusy && allBusyTip) {
          setCustomTooltip(
            triggerBtn,
            allBusyTip,
            "Rerun — disabled because all crew slots are busy"
          );
        } else {
          triggerBtn.removeAttribute("aria-label");
          setCustomTooltip(triggerBtn, "");
        }
      }
    }
  }

  function renderBossReopenButton(
    detail,
    { isThisRunning = false, isReopening = false, isLaunching = false } = {}
  ) {
    if (!els.bossReopenTicketBtn) {
      return;
    }
    if (!detail || !isTicketStatusReopenable(detail.status)) {
      els.bossReopenTicketBtn.classList.add("hidden");
      els.bossReopenTicketBtn.disabled = true;
      els.bossReopenTicketBtn.textContent = "Reopen Ticket";
      els.bossReopenTicketBtn.setAttribute("aria-busy", "false");
      els.bossReopenTicketBtn.removeAttribute("aria-label");
      setCustomTooltip(els.bossReopenTicketBtn, "");
      return;
    }

    els.bossReopenTicketBtn.classList.remove("hidden");
    if (isReopening) {
      els.bossReopenTicketBtn.disabled = true;
      els.bossReopenTicketBtn.textContent = "Reopening…";
      els.bossReopenTicketBtn.setAttribute("aria-busy", "true");
      els.bossReopenTicketBtn.removeAttribute("aria-label");
      setCustomTooltip(els.bossReopenTicketBtn, "");
      return;
    }

    els.bossReopenTicketBtn.textContent = "Reopen Ticket";
    els.bossReopenTicketBtn.setAttribute("aria-busy", "false");
    if (isThisRunning || isLaunching) {
      els.bossReopenTicketBtn.disabled = true;
      setCustomTooltip(
        els.bossReopenTicketBtn,
        isLaunching
          ? "Cannot reopen while launching a crew run for this ticket."
          : "Cannot reopen while a crew run is active for this ticket.",
        isLaunching
          ? "Reopen Ticket — disabled while launching a crew run for this ticket"
          : "Reopen Ticket — disabled while a crew run is active for this ticket"
      );
      return;
    }

    els.bossReopenTicketBtn.disabled = false;
    els.bossReopenTicketBtn.removeAttribute("aria-label");
    setCustomTooltip(els.bossReopenTicketBtn, "");
  }

  function setBossCrewSkipToggleVisibility(visible) {
    const toggleEl =
      els.bossCrewSkipToggle ||
      (els.bossCrewSkipUi && typeof els.bossCrewSkipUi.closest === "function"
        ? els.bossCrewSkipUi.closest(".boss-crew-skip-toggle")
        : null);
    if (!toggleEl) {
      return;
    }
    if (visible) {
      toggleEl.classList.remove("hidden");
      toggleEl.hidden = false;
    } else {
      toggleEl.classList.add("hidden");
      toggleEl.hidden = true;
    }
  }

  function formatCompactElapsed(totalSeconds) {
    const secs = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    if (secs < 60) {
      return `${secs}s`;
    }
    const mins = Math.floor(secs / 60);
    const remSecs = secs % 60;
    if (mins < 60) {
      return `${mins}m ${String(remSecs).padStart(2, "0")}s`;
    }
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    return `${hours}h ${String(remMins).padStart(2, "0")}m`;
  }

  function computeElapsedSeconds(startIso, endIso = null) {
    if (!startIso) return null;
    const startMs = Date.parse(startIso);
    if (!Number.isFinite(startMs)) return null;
    const endMs = endIso ? Date.parse(endIso) : Date.now();
    if (!Number.isFinite(endMs)) return null;
    return Math.max(0, Math.floor((endMs - startMs) / 1000));
  }

  function computeAverageTicketShipSeconds() {
    const runs =
      state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    const durations = [];
    for (const run of runs) {
      if (!run || run.status !== "succeeded") continue;
      if (typeof run.total_duration_sec === "number" && run.total_duration_sec > 0) {
        durations.push(run.total_duration_sec);
      } else if (run.started_at && run.finished_at) {
        const diff = computeElapsedSeconds(run.started_at, run.finished_at);
        if (diff !== null && diff > 0) durations.push(diff);
      }
    }
    if (durations.length === 0) return null;
    return Math.round(durations.reduce((a, b) => a + b, 0) / durations.length);
  }

  function findStageTimingSeconds(run, nodeKind, cycleNum) {
    if (!run || !Array.isArray(run.stage_timings) || run.stage_timings.length === 0) {
      return null;
    }
    const kind = String(nodeKind || "").toLowerCase();
    for (const entry of run.stage_timings) {
      if (!entry || !entry.stage) continue;
      const st = String(entry.stage).toUpperCase();
      let matched = false;
      if (kind === "spec" && (st === "BOSS-PLAN" || st === "RESEARCH")) matched = true;
      else if (kind === "design" && st === "UI-DESIGNER") matched = true;
      else if (kind === "dev" && cycleNum && st === `DEV-C${cycleNum}`) matched = true;
      else if (kind === "qa" && cycleNum && st.includes(`QA-C${cycleNum}`)) matched = true;
      else if (kind === "ui" && cycleNum && st.includes(`UI-GRADER-C${cycleNum}`)) matched = true;
      else if (kind === "ship" && st === "BOSS-SHIP") matched = true;
      if (matched) {
        if (typeof entry.duration_sec === "number" && entry.duration_sec >= 0) {
          return entry.duration_sec;
        }
        if (entry.started_at) {
          return computeElapsedSeconds(entry.started_at, entry.finished_at || null);
        }
      }
    }
    return null;
  }

  function findStageTimingStartedAt(run, nodeKind, cycleNum) {
    if (!run || !Array.isArray(run.stage_timings) || run.stage_timings.length === 0) {
      return null;
    }
    const kind = String(nodeKind || "").toLowerCase();
    for (const entry of run.stage_timings) {
      if (!entry || !entry.stage) continue;
      const st = String(entry.stage).toUpperCase();
      let matched = false;
      if (kind === "spec" && (st === "BOSS-PLAN" || st === "RESEARCH")) matched = true;
      else if (kind === "design" && st === "UI-DESIGNER") matched = true;
      else if (kind === "dev" && cycleNum && st === `DEV-C${cycleNum}`) matched = true;
      else if (kind === "qa" && cycleNum && st.includes(`QA-C${cycleNum}`)) matched = true;
      else if (kind === "ui" && cycleNum && st.includes(`UI-GRADER-C${cycleNum}`)) matched = true;
      else if (kind === "ship" && st === "BOSS-SHIP") matched = true;
      if (matched && !entry.finished_at && entry.started_at) {
        return String(entry.started_at);
      }
    }
    return null;
  }

  function formatCrewSlotElapsedLabel(stageStartIso, runStartIso) {
    const stageSec = computeElapsedSeconds(stageStartIso || runStartIso);
    const totalSec = computeElapsedSeconds(runStartIso);
    if (stageSec === null && totalSec === null) return "";
    if (stageSec !== null && totalSec !== null && Math.abs(totalSec - stageSec) >= 5) {
      return `${formatCompactElapsed(stageSec)} (Total ${formatCompactElapsed(totalSec)})`;
    }
    return formatCompactElapsed(totalSec !== null ? totalSec : stageSec);
  }

