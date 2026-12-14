  function formatSeveritySummaryChip(counts) {
    if (!counts || typeof counts !== "object") {
      return "Report ready";
    }
    const parts = [];
    if (counts.critical > 0) parts.push(`${counts.critical} Crit`);
    if (counts.high > 0) parts.push(`${counts.high} High`);
    if (counts.medium > 0) parts.push(`${counts.medium} Med`);
    if (counts.low > 0) parts.push(`${counts.low} Low`);
    return parts.length > 0 ? parts.join(" · ") : "0 findings";
  }

  function formatAuditTicketStatus(status) {
    const raw = String(status || "").trim();
    if (!raw) {
      return "";
    }
    if (typeof formatTicketStatusLabel === "function") {
      return formatTicketStatusLabel(raw);
    }
    return raw
      .toLowerCase()
      .split(/[_\-\s]+/)
      .filter(Boolean)
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
      .join(" ");
  }

  function renderAuditMarkdown(container, mdText, fallbackText) {
    if (!container) return;
    if (typeof renderSecAuditMarkdown === "function") {
      renderSecAuditMarkdown(container, mdText, fallbackText);
      return;
    }
    container.className = "md-prose";
    container.textContent = mdText || fallbackText || "Empty content.";
  }

  function _collectLiveCrewRunMap() {
    const liveRunMap = Object.create(null);
    if (typeof getLiveCrewRuns === "function") {
      for (const run of getLiveCrewRuns()) {
        if (run && run.ticket_key) {
          liveRunMap[String(run.ticket_key).toUpperCase()] = run.crew_id || "Crew";
        }
      }
    }
    return liveRunMap;
  }

  function _buildFindingCardActions(finding, liveRunMap, ctx) {
    const { prefix, config, ui, navigateToBossTicket, dispatchFix } = ctx;
    const actions = el("div", `${prefix}-finding-actions`);
    const existingKey = finding.existing_ticket_id;
    const existingStatus = String(finding.existing_ticket_status || "").toLowerCase();
    const runningSlot = existingKey
      ? liveRunMap[String(existingKey).toUpperCase()] ||
        ui.justStartedSlots[String(existingKey).toUpperCase()] ||
        null
      : null;

    if (existingKey) {
      const statusLabel = formatAuditTicketStatus(existingStatus);
      const tktBtn = el(
        "button",
        "workload-resource-ticket",
        `${existingKey}${runningSlot ? ` · ${runningSlot}` : statusLabel ? ` · ${statusLabel}` : ""} ↗`
      );
      tktBtn.type = "button";
      setCustomTooltip(tktBtn, `Inspect ${existingKey} in Boss tab`);
      tktBtn.addEventListener("click", () => navigateToBossTicket(existingKey));
      actions.appendChild(tktBtn);
    } else {
      const createBtn = el("button", `btn-secondary ${prefix}-finding-btn`, "Create Ticket");
      createBtn.type = "button";
      createBtn.disabled = ui.busyAction;
      setCustomTooltip(
        createBtn,
        config.createTicketTooltip || "Create a ticket for this finding in nostromo-tickets"
      );
      createBtn.addEventListener("click", () => {
        void dispatchFix({ findingIds: [finding.id], startCrew: false });
      });
      actions.appendChild(createBtn);
    }

    if (runningSlot) {
      actions.appendChild(
        el("span", "badge badge-info is-live-running", `Running (${runningSlot})`)
      );
    } else if (!existingKey || (existingStatus !== "done" && existingStatus !== "in_progress")) {
      const actionBtn = el(
        "button",
        `${config.fixNowBtnClass || "btn-secondary"} ${prefix}-finding-btn`,
        existingKey ? "Start Crew" : "Fix Now"
      );
      actionBtn.type = "button";
      actionBtn.disabled = ui.busyAction;
      const startTip = config.startCrewTooltip
        ? config.startCrewTooltip(existingKey)
        : `Launch a Crew to fix ${existingKey}`;
      setCustomTooltip(
        actionBtn,
        existingKey ? startTip : config.fixNowTooltip || "Create ticket and launch a Crew"
      );
      actionBtn.addEventListener("click", () => {
        void dispatchFix({ findingIds: [finding.id], startCrew: true });
      });
      actions.appendChild(actionBtn);
    }
    return actions;
  }

  function _buildFindingCardMeta(finding, prefix) {
    if (!finding.location && !finding.category) return null;
    const meta = el("div", `${prefix}-finding-meta`);
    if (finding.location) {
      const cleanLoc = String(finding.location).replace(/`/g, "").trim();
      const shortLoc = cleanLoc.length > 130 ? `${cleanLoc.slice(0, 129).trimEnd()}…` : cleanLoc;
      const locSpan = el("span", `${prefix}-finding-location mono`, shortLoc);
      if (cleanLoc.length > 130) setCustomTooltip(locSpan, cleanLoc);
      meta.appendChild(locSpan);
    }
    if (finding.category) {
      meta.appendChild(el("span", "", String(finding.category).replace(/`/g, "").trim()));
    }
    return meta;
  }

  function _renderFindingCard(finding, liveRunMap, ctx) {
    const { prefix, config, renderMarkdown } = ctx;
    const sev = String(finding.severity || "info").toLowerCase();
    const card = el("article", `${prefix}-finding-card is-sev-${sev}`);
    const head = el("div", `${prefix}-finding-head`);
    const titleWrap = el("div", `${prefix}-finding-title-wrap`);
    titleWrap.appendChild(el("span", `${prefix}-finding-sev is-${sev}`, sev.toUpperCase()));
    titleWrap.appendChild(el("h3", `${prefix}-finding-title`, finding.title || "Finding"));
    head.appendChild(titleWrap);
    head.appendChild(_buildFindingCardActions(finding, liveRunMap, ctx));
    card.appendChild(head);

    const meta = _buildFindingCardMeta(finding, prefix);
    if (meta) card.appendChild(meta);

    const details = document.createElement("details");
    details.className = `${prefix}-finding-details`;
    const summary = document.createElement("summary");
    summary.textContent = config.detailsSummaryLabel || "Root Cause, Impact & Remediation";
    details.appendChild(summary);
    const proseWrap = el("div", `${prefix}-finding-prose`);
    const prose = el("div", "md-prose");
    renderMarkdown(prose, finding.body_markdown || "", "No details provided.");
    proseWrap.appendChild(prose);
    details.appendChild(proseWrap);
    card.appendChild(details);
    return card;
  }

  function _applyAuditStatus(ctx, data) {
    if (!data) return;
    const { config, ui, getEl, stopStatusPoll, refreshStatus } = ctx;
    ui.running = Boolean(data.running);
    if (typeof config.onStatus === "function") config.onStatus(data);
    const total =
      data.severity_counts && typeof data.severity_counts.total === "number"
        ? data.severity_counts.total
        : 0;
    const chipEl = getEl("chip");
    if (chipEl) {
      chipEl.className = "ds-mode-chip";
      if (data.running) {
        chipEl.classList.add("is-custom");
        chipEl.textContent = config.runningChipLabel || "Running…";
      } else if (data.last_exit_code && data.last_exit_code !== 0) {
        chipEl.textContent = "Last run failed";
      } else if (data.report_exists) {
        chipEl.classList.add("is-pragmatic");
        chipEl.textContent =
          total === 0 && config.cleanChipLabel
            ? config.cleanChipLabel
            : formatSeveritySummaryChip(data.severity_counts);
      } else {
        chipEl.textContent = "Not run";
      }
    }
    const runBtn = getEl("runBtn");
    if (runBtn) {
      runBtn.disabled = Boolean(data.running);
      runBtn.textContent = data.running
        ? config.runBtnRunningLabel || "Running…"
        : config.runBtnLabel || "Run Audit";
    }
    const viewBtn = getEl("viewBtn");
    if (viewBtn) {
      viewBtn.classList.toggle("hidden", !data.report_exists);
      const viewBase = config.viewBtnLabel || "View Report";
      viewBtn.textContent = total > 0 ? `${viewBase} (${total})` : viewBase;
    }
    if (data.running) {
      if (ui.pollTimer === null) {
        ui.pollTimer = window.setInterval(() => {
          if (state.projectModalOpen && state.projectModalProject) {
            void refreshStatus(state.projectModalProject, { resetReport: false });
          } else {
            stopStatusPoll();
          }
        }, 4000);
      }
    } else {
      stopStatusPoll();
    }
  }

  async function _triggerAuditRun(ctx) {
    const { apiSlug, config, ui, getEl, applyStatus } = ctx;
    const projectName = state.projectModalProject;
    if (!projectName || ui.running) return;
    const runBtn = getEl("runBtn");
    const runBtnLabel = config.runBtnLabel || "Run Audit";
    if (runBtn) {
      runBtn.disabled = true;
      runBtn.textContent = "Starting…";
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/${apiSlug}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_tickets: ui.fileTickets,
          ...(typeof config.extraStartBody === "function" ? config.extraStartBody() : {}),
        }),
      });
      const data = await resp.json().catch(() => null);
      if (!state.projectModalOpen || state.projectModalProject !== projectName) {
        if (resp.ok && typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
        return;
      }
      if (resp.ok && data) {
        applyStatus(data);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      } else {
        const chipEl = getEl("chip");
        if (chipEl) {
          chipEl.textContent =
            (data && data.detail) || config.startFailFallback || "Unable to start audit";
        }
        if (runBtn) {
          runBtn.disabled = false;
          runBtn.textContent = runBtnLabel;
        }
      }
    } catch (_err) {
      if (state.projectModalOpen && state.projectModalProject === projectName && runBtn) {
        runBtn.disabled = false;
        runBtn.textContent = runBtnLabel;
      }
    }
  }

  function _summarizeAuditFixResponse(data, ui) {
    const items = Array.isArray(data.items) ? data.items : [];
    const keys = items.map((item) => item.ticket_key).filter(Boolean);
    const parts = [];
    if (data.created_count > 0) {
      parts.push(`Created ${data.created_count} ticket${data.created_count === 1 ? "" : "s"}`);
    }
    if (data.reused_count > 0) {
      parts.push(
        `Linked ${data.reused_count} existing ticket${data.reused_count === 1 ? "" : "s"}`
      );
    }
    if (data.started_count > 0) {
      const startedSlots = items
        .filter((i) => i.crew_started)
        .map((i) => {
          if (i.ticket_key) {
            ui.justStartedSlots[String(i.ticket_key).toUpperCase()] = i.crew_slot || "Crew";
          }
          return `${i.crew_slot || "Crew"} on ${i.ticket_key}`;
        });
      parts.push(`Started ${startedSlots.join(", ")}`);
    }
    if (data.queued_count > 0) {
      parts.push(
        data.started_count > 0
          ? `${data.queued_count} queued for Autopilot next`
          : `${data.queued_count} bumped & queued for Autopilot (both crew slots already busy)`
      );
    }
    return { message: parts.length > 0 ? `${parts.join(" · ")}.` : "Action completed.", keys };
  }

  async function _dispatchAuditFix(
    ctx,
    { findingIds = [], allHighPlus = false, scope = null, startCrew = false }
  ) {
    const { apiSlug, config, ui, setFeedback, renderModalBody, fetchReportData } = ctx;
    const projectName = ui.project;
    if (!projectName || ui.busyAction) return;
    ui.busyAction = true;
    setFeedback(
      startCrew
        ? config.fixStartCopy || "Creating ticket(s) and starting Crew…"
        : config.fixTicketOnlyCopy || "Creating ticket(s) in nostromo-tickets…",
      "warn"
    );
    renderModalBody();
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/${apiSlug}/fix`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          finding_ids: findingIds,
          all_high_plus: allHighPlus,
          scope,
          start_crew: startCrew,
        }),
      });
      const data = await resp.json().catch(() => null);
      if (!ui.modalOpen || ui.project !== projectName) {
        if (resp.ok && typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
        return;
      }
      if (!resp.ok || !data) {
        setFeedback(
          (data && data.detail) ||
            `${config.fixFailFallback || "Failed to create fix ticket"} (HTTP ${resp.status}).`,
          "danger"
        );
      } else {
        const { message, keys } = _summarizeAuditFixResponse(data, ui);
        setFeedback(message, "ok", keys);
        await fetchReportData(projectName);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      if (ui.modalOpen && ui.project === projectName) {
        setFeedback(
          err instanceof Error
            ? err.message
            : config.fixNetworkErr || "Network error while dispatching fix.",
          "danger"
        );
      }
    } finally {
      ui.busyAction = false;
      if (ui.modalOpen) renderModalBody();
    }
  }

  function _syncAuditScopeControls(ctx, counts, findingsLength) {
    const { prefix, config, ui, getEl } = ctx;
    const highPlusCount = Number(counts.critical || 0) + Number(counts.high || 0);
    const scopeCounts = {
      high_plus: highPlusCount,
      medium_plus: highPlusCount + Number(counts.medium || 0),
      all: Number(counts.total || findingsLength),
    };
    const scopeLabels = { high_plus: "High+", medium_plus: "Med+", all: "All" };
    const activeScope = scopeLabels[ui.bulkScope] ? ui.bulkScope : "high_plus";
    const activeScopeCount = scopeCounts[activeScope] || 0;

    const scopeSwitch = getEl("scopeSwitch");
    if (scopeSwitch && typeof scopeSwitch.querySelectorAll === "function") {
      for (const btn of scopeSwitch.querySelectorAll(`[data-${prefix}-scope]`)) {
        const key = btn.getAttribute(`data-${prefix}-scope`);
        const isActive = key === activeScope;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
        if (key && scopeLabels[key] !== undefined) {
          btn.textContent = `${scopeLabels[key]} (${scopeCounts[key] || 0})`;
        }
      }
    }

    const ticketsBtn = getEl("ticketsBtn");
    if (ticketsBtn) {
      ticketsBtn.disabled = ui.busyAction || activeScopeCount === 0;
      ticketsBtn.textContent =
        activeScopeCount > 0 ? `Create Tickets (${activeScopeCount})` : "No Findings";
    }
    const fixBtn = getEl("fixBtn");
    if (fixBtn) {
      fixBtn.disabled = ui.busyAction || activeScopeCount === 0;
      fixBtn.textContent =
        activeScopeCount > 0
          ? `Fix ${scopeLabels[activeScope]} (${activeScopeCount})`
          : config.emptyFixBtnLabel || `Fix ${scopeLabels[activeScope]}`;
    }
  }

  function _renderAuditSeverityFilters(ctx, counts, findingsLength) {
    const { prefix, ui, getEl, renderModalBody } = ctx;
    const sevFiltersEl = getEl("severityFilters");
    if (!sevFiltersEl) return;
    const filterSpecs = [
      { key: "all", label: `All (${counts.total || findingsLength})` },
      { key: "critical", label: `Critical (${counts.critical || 0})` },
      { key: "high", label: `High (${counts.high || 0})` },
      { key: "medium", label: `Medium (${counts.medium || 0})` },
      { key: "low", label: `Low (${counts.low || 0})` },
    ];
    if ((counts.info || 0) > 0) filterSpecs.push({ key: "info", label: `Info (${counts.info})` });
    const fNodes = filterSpecs.map((spec) => {
      const isActive = ui.severityFilter === spec.key;
      const btn = el(
        "button",
        `${prefix}-audit-filter-btn${isActive ? " is-active" : ""}`,
        spec.label
      );
      btn.type = "button";
      btn.setAttribute("aria-pressed", String(isActive));
      btn.addEventListener("click", () => {
        ui.severityFilter = spec.key;
        ui.viewMode = "findings";
        renderModalBody();
      });
      return btn;
    });
    replaceNodeChildren(sevFiltersEl, ...fNodes);
  }

  function _renderAuditModalBody(ctx) {
    const { prefix, reportFilename, config, ui, getEl, renderMarkdown, syncViewButtons, applyFontSize } =
      ctx;
    const bodyEl = getEl("body");
    if (!bodyEl) return;
    syncViewButtons();
    applyFontSize();

    const data = ui.reportData;
    if (!data) {
      replaceNodeChildren(
        bodyEl,
        el("div", "empty-state", config.loadingReportCopy || "Loading audit report…")
      );
      return;
    }

    const findings = Array.isArray(data.findings) ? data.findings : [];
    const counts = data.severity_counts || {
      critical: 0,
      high: 0,
      medium: 0,
      low: 0,
      info: 0,
      total: findings.length,
    };
    _syncAuditScopeControls(ctx, counts, findings.length);
    _renderAuditSeverityFilters(ctx, counts, findings.length);

    if (ui.viewMode === "full") {
      const fullWrap = el("div", `${prefix}-audit-full-report`);
      const prose = el("div", "md-prose");
      renderMarkdown(prose, data.content || "", config.emptyReportCopy || "Audit report is empty.");
      fullWrap.appendChild(prose);
      replaceNodeChildren(bodyEl, fullWrap);
      return;
    }

    const filtered =
      ui.severityFilter === "all"
        ? findings
        : findings.filter((f) => f.severity === ui.severityFilter);
    if (filtered.length === 0) {
      replaceNodeChildren(
        bodyEl,
        el(
          "div",
          "empty-state",
          findings.length === 0
            ? `No structured findings parsed — switch to Full Report to inspect ${reportFilename}.`
            : `No ${ui.severityFilter} severity findings in this report.`
        )
      );
      return;
    }

    const liveRunMap = _collectLiveCrewRunMap();
    const listEl = el("div", `${prefix}-audit-findings-list`);
    for (const finding of filtered) {
      listEl.appendChild(_renderFindingCard(finding, liveRunMap, ctx));
    }
    replaceNodeChildren(bodyEl, listEl);
  }

  async function _openAuditReportModal(ctx, projectOverride = null, triggerEl = null) {
    const { reportFilename, config, ui, getEl, setFeedback, renderModalBody, fetchReportData } = ctx;
    const projectName = projectOverride || state.projectModalProject;
    const backdropEl = getEl("backdrop");
    const modalEl = getEl("modal");
    if (!projectName || !backdropEl || !modalEl) return;
    if (typeof hideDarkTooltip === "function") hideDarkTooltip();
    ui.project = projectName;
    ui.modalOpen = true;
    ui.viewMode = "findings";
    ui.severityFilter = "all";
    ui.reportData = null;
    ui.lastTriggerEl = triggerEl || getEl("viewBtn") || null;
    setFeedback("");
    const badgeEl = getEl("projectBadge");
    if (badgeEl) badgeEl.textContent = projectName;
    const updatedEl = getEl("updatedMeta");
    if (updatedEl) updatedEl.textContent = "Loading…";
    backdropEl.classList.remove("hidden");
    backdropEl.setAttribute("aria-hidden", "false");
    if (typeof syncModalBodyScrollLock === "function") syncModalBodyScrollLock();
    if (typeof config.loadLoop === "function") config.loadLoop(projectName);
    renderModalBody();
    if (typeof modalEl.focus === "function") modalEl.focus();
    const openSeq = ui.reportFetchSeq + 1;
    try {
      await fetchReportData(projectName);
      if (ui.modalOpen && ui.project === projectName) renderModalBody();
    } catch (err) {
      if (!ui.modalOpen || ui.project !== projectName || ui.reportFetchSeq !== openSeq) return;
      setFeedback(
        err instanceof Error ? err.message : config.loadReportErrCopy || "Failed to load report.",
        "danger"
      );
      const bodyEl = getEl("body");
      if (bodyEl) {
        replaceNodeChildren(bodyEl, el("div", "empty-state", `Unable to load ${reportFilename}.`));
      }
    }
  }

  function _bindAuditModalEvents(ctx) {
    const {
      prefix,
      ui,
      getEl,
      triggerAudit,
      openReport,
      closeModal,
      applyFontSize,
      renderModalBody,
      dispatchFix,
    } = ctx;
    const ticketsToggle = getEl("ticketsToggle");
    if (ticketsToggle) {
      ticketsToggle.addEventListener("click", () => {
        ui.fileTickets = !ui.fileTickets;
        ticketsToggle.classList.toggle("is-active", ui.fileTickets);
        ticketsToggle.setAttribute("aria-pressed", ui.fileTickets ? "true" : "false");
        ticketsToggle.textContent = ui.fileTickets ? "Report + Tickets" : "Report only";
      });
    }
    const runBtn = getEl("runBtn");
    if (runBtn) runBtn.addEventListener("click", () => void triggerAudit());
    const viewBtn = getEl("viewBtn");
    if (viewBtn) {
      viewBtn.addEventListener("click", () => void openReport(state.projectModalProject, viewBtn));
    }
    const closeBtn = getEl("closeBtn");
    if (closeBtn) closeBtn.addEventListener("click", () => closeModal({ restoreFocus: true }));
    const backdropEl = getEl("backdrop");
    if (backdropEl) {
      backdropEl.addEventListener("click", (event) => {
        if (event && event.target === backdropEl && Date.now() - lastModalWindowInteractAt >= 250) {
          closeModal({ restoreFocus: true });
        }
      });
    }
    const fontBtn = getEl("fontBtn");
    if (fontBtn) {
      fontBtn.addEventListener("click", () => {
        ui.fontStep = (ui.fontStep + 1) % 3;
        applyFontSize();
      });
    }
    const viewSwitch = getEl("viewSwitch");
    if (viewSwitch && typeof viewSwitch.querySelectorAll === "function") {
      for (const btn of viewSwitch.querySelectorAll(`[data-${prefix}-view]`)) {
        btn.addEventListener("click", () => {
          const mode = btn.getAttribute(`data-${prefix}-view`);
          if (mode === "findings" || mode === "full") {
            ui.viewMode = mode;
            renderModalBody();
          }
        });
      }
    }
    const scopeSwitch = getEl("scopeSwitch");
    if (scopeSwitch && typeof scopeSwitch.querySelectorAll === "function") {
      for (const btn of scopeSwitch.querySelectorAll(`[data-${prefix}-scope]`)) {
        btn.addEventListener("click", () => {
          const nextScope = btn.getAttribute(`data-${prefix}-scope`);
          if (nextScope === "high_plus" || nextScope === "medium_plus" || nextScope === "all") {
            ui.bulkScope = nextScope;
            renderModalBody();
          }
        });
      }
    }
    const ticketsBtn = getEl("ticketsBtn");
    if (ticketsBtn) {
      ticketsBtn.addEventListener("click", () => {
        void dispatchFix({ scope: ui.bulkScope, startCrew: false });
      });
    }
    const fixBtn = getEl("fixBtn");
    if (fixBtn) {
      fixBtn.addEventListener("click", () => {
        void dispatchFix({ scope: ui.bulkScope, startCrew: true });
      });
    }
  }

  function _setAuditFeedback(ctx, message, variant = "ok", ticketKeys = []) {
    const { prefix, getEl, navigateToBossTicket } = ctx;
    const feedbackEl = getEl("feedback");
    if (!feedbackEl) return;
    if (!message) {
      feedbackEl.className = "alert-banner hidden";
      clearNode(feedbackEl);
      return;
    }
    feedbackEl.className =
      variant === "danger"
        ? "alert-banner alert-danger"
        : variant === "warn"
          ? "alert-banner alert-warn"
          : "alert-banner alert-ok";
    clearNode(feedbackEl);
    feedbackEl.appendChild(el("span", "", message));
    if (Array.isArray(ticketKeys) && ticketKeys.length > 0) {
      const linksWrap = el("span", `${prefix}-audit-feedback-links`);
      for (const key of ticketKeys) {
        const btn = el("button", "workload-resource-ticket", `${key} ↗`);
        btn.type = "button";
        setCustomTooltip(btn, `Inspect ${key} in Boss tab`);
        btn.addEventListener("click", () => navigateToBossTicket(key));
        linksWrap.appendChild(btn);
      }
      feedbackEl.appendChild(linksWrap);
    }
  }

  async function _fetchAuditReportData(ctx, projectName) {
    const { apiSlug, reportFilename, config, ui, getEl } = ctx;
    const reqSeq = (ui.reportFetchSeq += 1);
    const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/${apiSlug}/report`, {
      cache: "no-store",
    });
    if (!resp.ok) {
      const errData = await resp.json().catch(() => null);
      throw new Error(
        (errData && errData.detail) ||
          `${config.reportLoadFailCopy || "Unable to load audit report"} (${resp.status})`
      );
    }
    const data = await resp.json();
    if (reqSeq !== ui.reportFetchSeq || !ui.modalOpen || ui.project !== projectName) {
      return null;
    }
    ui.reportData = data;
    const badgeEl = getEl("projectBadge");
    if (badgeEl) badgeEl.textContent = data.project || projectName;
    const updatedEl = getEl("updatedMeta");
    if (updatedEl) {
      updatedEl.textContent = data.updated_at
        ? `Updated ${data.updated_at.replace("T", " ").slice(0, 19)} UTC`
        : reportFilename;
    }
    return data;
  }

  function createAuditModalController(config) {
    const ui = {
      pollTimer: null,
      fileTickets: false,
      running: false,
      modalOpen: false,
      project: "",
      reportData: null,
      viewMode: "findings",
      severityFilter: "all",
      bulkScope: "high_plus",
      fontStep: 0,
      busyAction: false,
      reportFetchSeq: 0,
      justStartedSlots: Object.create(null),
      lastTriggerEl: null,
    };
    const getEl = (key) => {
      const ref = config.dom[key];
      return typeof ref === "function" ? ref() : els[ref];
    };
    const ctx = {
      config,
      prefix: config.prefix,
      apiSlug: config.apiSlug,
      reportFilename: config.reportFilename,
      renderMarkdown:
        typeof config.renderMarkdown === "function" ? config.renderMarkdown : renderAuditMarkdown,
      ui,
      getEl,
    };
    ctx.stopStatusPoll = () => {
      if (ui.pollTimer !== null) {
        window.clearInterval(ui.pollTimer);
        ui.pollTimer = null;
      }
    };
    ctx.applyStatus = (data) => _applyAuditStatus(ctx, data);
    ctx.refreshStatus = async (projectName, { resetReport = false } = {}) => {
      if (resetReport) ui.reportData = null;
      try {
        const resp = await fetch(
          `/api/projects/${encodeURIComponent(projectName)}/${ctx.apiSlug}`,
          { cache: "no-store" }
        );
        if (!resp.ok) return;
        const data = await resp.json();
        if (state.projectModalOpen && state.projectModalProject === projectName) {
          ctx.applyStatus(data);
        }
      } catch (_err) {
        // ignore transient poll failure
      }
    };
    ctx.triggerAudit = () => _triggerAuditRun(ctx);
    ctx.closeModal = ({ restoreFocus = true } = {}) => {
      ui.modalOpen = false;
      ui.reportFetchSeq += 1;
      if (typeof hideDarkTooltip === "function") hideDarkTooltip();
      if (typeof config.teardownLoop === "function") config.teardownLoop();
      const backdropEl = getEl("backdrop");
      if (backdropEl) {
        backdropEl.classList.add("hidden");
        backdropEl.setAttribute("aria-hidden", "true");
      }
      if (typeof syncModalBodyScrollLock === "function") syncModalBodyScrollLock();
      if (
        restoreFocus &&
        ui.lastTriggerEl &&
        ui.lastTriggerEl.isConnected !== false &&
        typeof ui.lastTriggerEl.focus === "function"
      ) {
        ui.lastTriggerEl.focus();
      }
    };
    ctx.navigateToBossTicket = (ticketKey) => {
      ctx.closeModal({ restoreFocus: false });
      if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
        closeProjectOverviewModal({ restoreFocus: false });
      }
      if (typeof setActiveTab === "function") setActiveTab("boss");
      if (typeof navigateToTicketKey === "function") void navigateToTicketKey(ticketKey);
    };
    ctx.setFeedback = (msg, variant = "ok", keys = []) => _setAuditFeedback(ctx, msg, variant, keys);
    ctx.applyFontSize = () => {
      const bodyEl = getEl("body");
      if (!bodyEl) return;
      bodyEl.classList.toggle("is-font-lg", ui.fontStep === 1);
      bodyEl.classList.toggle("is-font-xl", ui.fontStep === 2);
      const fontBtn = getEl("fontBtn");
      if (fontBtn) fontBtn.textContent = ["A+", "A++", "A"][ui.fontStep] || "A+";
    };
    ctx.syncViewButtons = () => {
      const viewSwitch = getEl("viewSwitch");
      if (!viewSwitch || typeof viewSwitch.querySelectorAll !== "function") return;
      for (const btn of viewSwitch.querySelectorAll(`[data-${ctx.prefix}-view]`)) {
        const isActive = btn.getAttribute(`data-${ctx.prefix}-view`) === ui.viewMode;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      }
    };
    ctx.renderModalBody = () => _renderAuditModalBody(ctx);
    ctx.fetchReportData = (projectName) => _fetchAuditReportData(ctx, projectName);
    ctx.dispatchFix = (opts) => _dispatchAuditFix(ctx, opts);
    ctx.openReport = (proj = null, trig = null) => _openAuditReportModal(ctx, proj, trig);
    ctx.bindEvents = () => _bindAuditModalEvents(ctx);

    return {
      ui,
      stopStatusPoll: ctx.stopStatusPoll,
      applyStatus: ctx.applyStatus,
      refreshStatus: ctx.refreshStatus,
      triggerAudit: ctx.triggerAudit,
      setFeedback: ctx.setFeedback,
      applyFontSize: ctx.applyFontSize,
      syncViewButtons: ctx.syncViewButtons,
      dispatchFix: ctx.dispatchFix,
      renderModalBody: ctx.renderModalBody,
      fetchReportData: ctx.fetchReportData,
      openReport: ctx.openReport,
      closeModal: ctx.closeModal,
      bindEvents: ctx.bindEvents,
    };
  }
