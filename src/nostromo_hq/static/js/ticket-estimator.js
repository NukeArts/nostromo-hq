  /* TKT-0107: Boss ticket effort pills & Effort & Scheduling Advisor bar */

  function normalizeTicketEstimate(raw) {
    if (!raw || typeof raw !== "object") {
      return null;
    }
    const minVal = Number(raw.est_minutes_min);
    const maxVal = Number(raw.est_minutes_max);
    const hasValidRange =
      Number.isFinite(minVal) && minVal >= 1 && Number.isFinite(maxVal) && maxVal >= minVal;
    const rawLabel = typeof raw.est_label === "string" ? raw.est_label.trim() : "";
    if (!rawLabel && !hasValidRange) {
      return null;
    }
    const estMin = hasValidRange ? Math.round(minVal) : null;
    const estMax = hasValidRange ? Math.round(maxVal) : null;
    const estLabel =
      rawLabel ||
      (estMin !== null && estMax !== null
        ? `~${Math.round((estMin + estMax) / 2)}m`
        : "");
    if (!estLabel) {
      return null;
    }
    const sampleCountRaw = Number(raw.sample_count);
    const sampleCount =
      Number.isFinite(sampleCountRaw) && sampleCountRaw >= 0 ? Math.floor(sampleCountRaw) : 0;
    const calibrationSource =
      String(raw.calibration_source || "").trim().toLowerCase() === "telemetry" && sampleCount > 0
        ? "telemetry"
        : "default";
    const recommendOvernight = Boolean(raw.recommend_overnight);
    return {
      complexity: String(raw.complexity || "medium").trim().toLowerCase(),
      estMin,
      estMax,
      estLabel,
      humanBenefit: String(raw.human_benefit || "medium").trim().toLowerCase(),
      recommendOvernight,
      recommendationLabel:
        typeof raw.recommendation_label === "string" && raw.recommendation_label.trim()
          ? raw.recommendation_label.trim()
          : recommendOvernight
            ? "Overnight"
            : "Daytime",
      recommendationReason:
        typeof raw.recommendation_reason === "string" ? raw.recommendation_reason.trim() : "",
      calibrationSource,
      sampleCount,
    };
  }

  function formatEstimateTitleCase(value) {
    const cleaned = String(value || "")
      .trim()
      .replace(/[_-]+/g, " ");
    if (!cleaned) {
      return "Medium";
    }
    return cleaned.replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
  }

  function formatEstimateTimeRange(est) {
    if (est.estMin !== null && est.estMax !== null && est.estMin !== est.estMax) {
      return `${est.estLabel} (${est.estMin}–${est.estMax}m)`;
    }
    return est.estLabel;
  }

  function formatEstimateCalibrationLabel(est) {
    if (est.calibrationSource === "telemetry" && est.sampleCount > 0) {
      return `Telemetry · n=${est.sampleCount}`;
    }
    return "Default baseline";
  }

  function formatEstimateTooltip(est, { isOvernight = false } = {}) {
    const lines = [
      `Complexity: ${formatEstimateTitleCase(est.complexity)}`,
      `Est. Time: ${formatEstimateTimeRange(est)}`,
      `Human Benefit: ${formatEstimateTitleCase(est.humanBenefit)}`,
      `Recommendation: ${
        isOvernight
          ? "In Overnight Pool"
          : formatEstimateTitleCase(est.recommendationLabel)
      }`,
    ];
    if (est.recommendationReason) {
      lines.push(`Rationale: ${est.recommendationReason}`);
    }
    lines.push(`Calibration: ${formatEstimateCalibrationLabel(est)}`);
    return lines.join("\n");
  }

  const ADVISOR_ELIGIBLE_STATUSES = new Set(["open", "blocked"]);

  function isEstimateEligibleTicket(ticket) {
    if (!ticket || typeof ticket !== "object") {
      return false;
    }
    return String(ticket.status || "").trim().toLowerCase() !== "done";
  }

  function isAdvisorEligibleTicket(ticket) {
    if (!ticket || typeof ticket !== "object") {
      return false;
    }
    const status = String(ticket.status || "").trim().toLowerCase();
    return ADVISOR_ELIGIBLE_STATUSES.has(status);
  }

  function buildBossTicketEstimatePill(ticket) {
    if (!isEstimateEligibleTicket(ticket)) {
      return null;
    }
    const est = normalizeTicketEstimate(ticket.estimate);
    if (!est) {
      return null;
    }
    const isOvernight = Boolean(ticket.overnight);
    const activeRun =
      typeof findLatestCrewRunForTicket === "function"
        ? findLatestCrewRunForTicket(ticket)
        : null;
    const isRunning = Boolean(activeRun && activeRun.status === "running");
    const showNightlyHint = est.recommendOvernight && !isOvernight && !isRunning;
    const labelText = showNightlyHint ? `${est.estLabel} · 🌙 Nightly?` : est.estLabel;

    const pill = el(
      "span",
      `boss-ticket-estimate-pill mono${showNightlyHint ? " is-nightly-rec" : ""}`,
      labelText
    );
    const tipText = formatEstimateTooltip(est, { isOvernight });
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(pill, tipText);
    } else if (typeof pill.setAttribute === "function") {
      pill.setAttribute("data-tooltip", tipText);
    }
    return pill;
  }

  function syncBossTicketListFromDetail(detail) {
    if (
      !detail ||
      detail.id === undefined ||
      detail.id === null ||
      !state.latestTickets ||
      !Array.isArray(state.latestTickets.tickets)
    ) {
      return;
    }
    const targetId = String(detail.id);
    let changed = false;
    for (const item of state.latestTickets.tickets) {
      if (!item || String(item.id) !== targetId) {
        continue;
      }
      const nextOvernight = Boolean(detail.overnight);
      if (Boolean(item.overnight) !== nextOvernight) {
        item.overnight = nextOvernight;
        changed = true;
      }
      if (detail.estimate && !item.estimate) {
        item.estimate = detail.estimate;
        changed = true;
      }
      break;
    }
    if (changed && typeof renderBossTicketList === "function") {
      renderBossTicketList(state.latestTickets);
    }
  }

  function getBossEffortAdvisorElement() {
    if (els.bossEffortAdvisor) {
      return els.bossEffortAdvisor;
    }
    if (typeof document !== "undefined" && typeof document.getElementById === "function") {
      const node = document.getElementById("boss-effort-advisor");
      if (node) {
        els.bossEffortAdvisor = node;
        return node;
      }
    }
    return null;
  }

  function createAdvisorMetricChip(label, value, extraClass = "") {
    const chip = el("span", `boss-effort-advisor-metric${extraClass ? ` ${extraClass}` : ""}`);
    chip.appendChild(el("span", "boss-effort-advisor-metric-label", `${label}:`));
    chip.appendChild(el("span", "boss-effort-advisor-metric-value mono", value));
    return chip;
  }

  async function handleBossAdvisorMoveOvernightClick() {
    const detail = state.selectedBossTicketDetail;
    if (!detail || detail.id === undefined || detail.id === null) {
      return;
    }
    if (Boolean(detail.overnight)) {
      return;
    }
    const ticketIdKey = String(detail.id);
    if (!state.bossOvernightTicketIds) {
      state.bossOvernightTicketIds = new Set();
    }
    if (state.bossOvernightTicketIds.has(ticketIdKey)) {
      return;
    }

    const endpoint = `/api/tickets/${encodeURIComponent(detail.ticket_key || detail.id)}/overnight`;
    state.bossOvernightTicketIds.add(ticketIdKey);
    if (typeof renderBossOvernightButton === "function") {
      renderBossOvernightButton(detail);
    }
    renderBossEffortAdvisor(detail);

    try {
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) {
        const errPayload = await resp.json().catch(() => null);
        throw new Error(
          (errPayload && errPayload.detail) ||
            `Failed to move ticket to Overnight Pool (HTTP ${resp.status})`
        );
      }
      const updated = await resp.json();
      if (updated && !updated.estimate && detail.estimate) {
        updated.estimate = detail.estimate;
      }
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        state.selectedBossTicketDetail = updated;
        syncBossTicketListFromDetail(updated);
        if (typeof renderBossTicketDetail === "function") {
          renderBossTicketDetail(updated);
        } else {
          renderBossEffortAdvisor(updated);
        }
      }
      if (typeof refreshAll === "function") {
        void refreshAll({ quiet: true });
      } else if (typeof fetchOvernightPool === "function") {
        void fetchOvernightPool();
      }
    } catch (err) {
      if (typeof setNotice === "function" && els.bossDialogueError) {
        setNotice(
          els.bossDialogueError,
          err && err.message ? err.message : "Could not move ticket to Overnight Pool",
          true
        );
      }
    } finally {
      state.bossOvernightTicketIds.delete(ticketIdKey);
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        if (typeof renderBossOvernightButton === "function") {
          renderBossOvernightButton(state.selectedBossTicketDetail);
        }
        renderBossEffortAdvisor(state.selectedBossTicketDetail);
      }
    }
  }

  function buildAdvisorMetricsRow(est) {
    const metricsRow = el("div", "boss-effort-advisor-metrics");
    metricsRow.appendChild(
      el("span", "boss-effort-advisor-title", "Effort & Scheduling Advisor")
    );
    metricsRow.appendChild(
      createAdvisorMetricChip(
        "Complexity",
        formatEstimateTitleCase(est.complexity),
        est.complexity === "high" ? "is-level-high" : ""
      )
    );
    metricsRow.appendChild(
      createAdvisorMetricChip("Est. Time", formatEstimateTimeRange(est))
    );
    metricsRow.appendChild(
      createAdvisorMetricChip(
        "Human Benefit",
        formatEstimateTitleCase(est.humanBenefit),
        est.humanBenefit === "high" ? "is-benefit-high" : ""
      )
    );

    const recLabel = est.recommendOvernight
      ? `🌙 ${formatEstimateTitleCase(est.recommendationLabel)}`
      : formatEstimateTitleCase(est.recommendationLabel);
    metricsRow.appendChild(
      el(
        "span",
        `boss-effort-advisor-rec${est.recommendOvernight ? " is-nightly-rec" : ""}`,
        recLabel
      )
    );

    const calText = formatEstimateCalibrationLabel(est);
    const calEl = el("span", "boss-effort-advisor-calibration mono", calText);
    calEl.setAttribute("tabindex", "0");
    const calTooltip =
      est.calibrationSource === "telemetry"
        ? `Calibrated from ${est.sampleCount} local crew/telemetry baseline samples`
        : "Using deterministic type defaults (insufficient local telemetry samples)";
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(calEl, calTooltip, `Calibration: ${calText}`);
    } else if (typeof calEl.setAttribute === "function") {
      calEl.setAttribute("data-tooltip", calTooltip);
    }
    metricsRow.appendChild(calEl);
    return metricsRow;
  }

  function buildAdvisorOvernightActions(detail, est, { isRunning, isLaunching, isBusy }) {
    if (Boolean(detail.overnight)) {
      const actions = el("div", "boss-effort-advisor-actions");
      const statusChip = el(
        "span",
        "boss-effort-advisor-status-chip mono",
        "🌙 In Overnight Pool"
      );
      statusChip.id = "boss-effort-advisor-status";
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          statusChip,
          "Queued in the Autopilot Overnight Pool — use Remove Overnight above to move back"
        );
      }
      actions.appendChild(statusChip);
      return actions;
    }
    if (!est.recommendOvernight || isRunning || isLaunching) {
      return null;
    }
    const actions = el("div", "boss-effort-advisor-actions");
    const moveBtn = el(
      "button",
      "btn-secondary boss-effort-advisor-btn",
      isBusy ? "Moving…" : "Move to Overnight"
    );
    moveBtn.type = "button";
    moveBtn.id = "boss-effort-advisor-overnight-btn";
    moveBtn.disabled = isBusy;
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(
        moveBtn,
        "Move this ticket to the Autopilot Overnight Pool"
      );
    }
    moveBtn.addEventListener("click", () => {
      void handleBossAdvisorMoveOvernightClick();
    });
    actions.appendChild(moveBtn);
    return actions;
  }

  function renderBossEffortAdvisor(detail) {
    const container = getBossEffortAdvisorElement();
    if (!container) {
      return;
    }

    if (!isAdvisorEligibleTicket(detail)) {
      replaceNodeChildren(container);
      container.classList.add("hidden");
      container.classList.remove("is-nightly-rec");
      return;
    }

    const est = normalizeTicketEstimate(detail.estimate);
    if (!est) {
      replaceNodeChildren(container);
      container.classList.add("hidden");
      container.classList.remove("is-nightly-rec");
      return;
    }

    syncBossTicketListFromDetail(detail);

    const ticketIdKey = String(detail.id);
    const isOvernight = Boolean(detail.overnight);
    const ticketRun =
      typeof getEffectiveTicketRun === "function" ? getEffectiveTicketRun(detail) : null;
    const isRunning = Boolean(ticketRun && ticketRun.status === "running");
    const isLaunching = Boolean(
      state.bossLaunchingTicketIds && state.bossLaunchingTicketIds.has(ticketIdKey)
    );
    const isBusy = Boolean(
      state.bossOvernightTicketIds && state.bossOvernightTicketIds.has(ticketIdKey)
    );

    container.classList.remove("hidden");
    container.classList.toggle("is-nightly-rec", est.recommendOvernight && !isOvernight);

    const body = el("div", "boss-effort-advisor-body");
    body.appendChild(buildAdvisorMetricsRow(est));
    if (est.recommendationReason) {
      body.appendChild(el("p", "boss-effort-advisor-reason", est.recommendationReason));
    }

    const children = [body];
    const actions = buildAdvisorOvernightActions(detail, est, {
      isRunning,
      isLaunching,
      isBusy,
    });
    if (actions) {
      children.push(actions);
    }
    replaceNodeChildren(container, ...children);
  }

  let isSyncingEffortAdvisor = false;

  function bindBossEffortAdvisorEvents() {
    const overnightBtn = els.bossOvernightTicketBtn;
    if (!overnightBtn) {
      return;
    }
    const syncFromControls = () => {
      if (isSyncingEffortAdvisor || !state.selectedBossTicketDetail) {
        return;
      }
      isSyncingEffortAdvisor = true;
      try {
        renderBossEffortAdvisor(state.selectedBossTicketDetail);
      } finally {
        isSyncingEffortAdvisor = false;
      }
    };
    if (typeof overnightBtn.addEventListener === "function") {
      overnightBtn.addEventListener("click", syncFromControls);
    }
    if (typeof MutationObserver === "function") {
      try {
        const observer = new MutationObserver(syncFromControls);
        observer.observe(overnightBtn, {
          attributes: true,
          attributeFilter: ["disabled", "class", "aria-pressed"],
        });
      } catch {
        // Ignore in lightweight DOM mocks where observe expects real Nodes.
      }
    }
  }

  bindBossEffortAdvisorEvents();
