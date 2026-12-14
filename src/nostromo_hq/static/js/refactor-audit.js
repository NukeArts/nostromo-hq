  const refAuditUi = {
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
    justStartedSlots: Object.create(null),
    lastTriggerEl: null,
  };

  function stopProjectRefactorAuditPoll() {
    if (refAuditUi.pollTimer !== null) {
      window.clearInterval(refAuditUi.pollTimer);
      refAuditUi.pollTimer = null;
    }
  }

  function applyRefactorAuditStatus(data) {
    if (!data) {
      return;
    }
    refAuditUi.running = Boolean(data.running);
    if (els.projectModalRefChip) {
      els.projectModalRefChip.className = "ds-mode-chip";
      if (data.running) {
        els.projectModalRefChip.classList.add("is-custom");
        els.projectModalRefChip.textContent = "Running…";
      } else if (data.last_exit_code && data.last_exit_code !== 0) {
        els.projectModalRefChip.textContent = "Last run failed";
      } else if (data.report_exists) {
        const total =
          data.severity_counts && typeof data.severity_counts.total === "number"
            ? data.severity_counts.total
            : 0;
        els.projectModalRefChip.classList.add("is-pragmatic");
        els.projectModalRefChip.textContent =
          total === 0
            ? "Clean"
            : typeof formatSeveritySummaryChip === "function"
              ? formatSeveritySummaryChip(data.severity_counts)
              : `${total} findings`;
      } else {
        els.projectModalRefChip.textContent = "Not run";
      }
    }
    if (els.projectModalRefRunBtn) {
      els.projectModalRefRunBtn.disabled = Boolean(data.running);
      els.projectModalRefRunBtn.textContent = data.running ? "Running…" : "Run Refactor Audit";
    }
    if (els.projectModalRefViewBtn) {
      els.projectModalRefViewBtn.classList.toggle("hidden", !data.report_exists);
      const total =
        data.severity_counts && typeof data.severity_counts.total === "number"
          ? data.severity_counts.total
          : 0;
      els.projectModalRefViewBtn.textContent =
        total > 0 ? `View Report (${total})` : "View Report";
    }
    if (data.running) {
      if (refAuditUi.pollTimer === null) {
        refAuditUi.pollTimer = window.setInterval(() => {
          if (state.projectModalOpen && state.projectModalProject) {
            void refreshProjectRefactorAudit(state.projectModalProject, { resetReport: false });
          } else {
            stopProjectRefactorAuditPoll();
          }
        }, 4000);
      }
    } else {
      stopProjectRefactorAuditPoll();
    }
  }

  async function refreshProjectRefactorAudit(projectName, { resetReport = false } = {}) {
    if (resetReport) {
      refAuditUi.reportData = null;
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/refactor-audit`, {
        cache: "no-store",
      });
      if (!resp.ok) {
        return;
      }
      const data = await resp.json();
      if (state.projectModalOpen && state.projectModalProject === projectName) {
        applyRefactorAuditStatus(data);
      }
    } catch (_err) {
      // ignore transient poll failure
    }
  }

  async function triggerProjectRefactorAudit() {
    const projectName = state.projectModalProject;
    if (!projectName || refAuditUi.running) {
      return;
    }
    if (els.projectModalRefRunBtn) {
      els.projectModalRefRunBtn.disabled = true;
      els.projectModalRefRunBtn.textContent = "Starting…";
    }
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectName)}/refactor-audit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_tickets: refAuditUi.fileTickets }),
      });
      const data = await resp.json().catch(() => null);
      if (!state.projectModalOpen || state.projectModalProject !== projectName) {
        if (resp.ok && typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
        return;
      }
      if (resp.ok && data) {
        applyRefactorAuditStatus(data);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      } else {
        if (els.projectModalRefChip) {
          els.projectModalRefChip.textContent =
            (data && data.detail) || "Unable to start refactor audit";
        }
        if (els.projectModalRefRunBtn) {
          els.projectModalRefRunBtn.disabled = false;
          els.projectModalRefRunBtn.textContent = "Run Refactor Audit";
        }
      }
    } catch (_err) {
      if (
        state.projectModalOpen &&
        state.projectModalProject === projectName &&
        els.projectModalRefRunBtn
      ) {
        els.projectModalRefRunBtn.disabled = false;
        els.projectModalRefRunBtn.textContent = "Run Refactor Audit";
      }
    }
  }

  function formatRefTicketStatus(status) {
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

  function renderRefAuditMarkdown(container, mdText, fallbackText) {
    if (typeof renderSecAuditMarkdown === "function") {
      renderSecAuditMarkdown(container, mdText, fallbackText);
    }
  }

  function setRefAuditFeedback(message, variant = "ok", ticketKeys = []) {
    if (!els.refAuditFeedback) return;
    if (!message) {
      els.refAuditFeedback.className = "alert-banner hidden";
      clearNode(els.refAuditFeedback);
      return;
    }
    const cls =
      variant === "danger"
        ? "alert-banner alert-danger"
        : variant === "warn"
          ? "alert-banner alert-warn"
          : "alert-banner alert-ok";
    els.refAuditFeedback.className = cls;
    clearNode(els.refAuditFeedback);
    els.refAuditFeedback.appendChild(el("span", "", message));
    if (Array.isArray(ticketKeys) && ticketKeys.length > 0) {
      const linksWrap = el("span", "ref-audit-feedback-links");
      for (const key of ticketKeys) {
        const btn = el("button", "workload-resource-ticket", `${key} ↗`);
        btn.type = "button";
        setCustomTooltip(btn, `Inspect ${key} in Boss tab`);
        btn.addEventListener("click", () => {
          closeRefactorAuditModal({ restoreFocus: false });
          if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
            closeProjectOverviewModal({ restoreFocus: false });
          }
          setActiveTab("boss");
          if (typeof navigateToTicketKey === "function") {
            void navigateToTicketKey(key);
          }
        });
        linksWrap.appendChild(btn);
      }
      els.refAuditFeedback.appendChild(linksWrap);
    }
  }

  function applyRefAuditFontSize() {
    if (!els.refAuditBody) return;
    els.refAuditBody.classList.toggle("is-font-lg", refAuditUi.fontStep === 1);
    els.refAuditBody.classList.toggle("is-font-xl", refAuditUi.fontStep === 2);
    if (els.refAuditFontBtn) {
      const labels = ["A+", "A++", "A"];
      els.refAuditFontBtn.textContent = labels[refAuditUi.fontStep] || "A+";
    }
  }

  function syncRefAuditViewButtons() {
    if (els.refAuditViewSwitch && typeof els.refAuditViewSwitch.querySelectorAll === "function") {
      const btns = els.refAuditViewSwitch.querySelectorAll("[data-ref-view]");
      for (const btn of btns) {
        const isActive = btn.getAttribute("data-ref-view") === refAuditUi.viewMode;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      }
    }
  }

  async function dispatchRefactorAuditFix({
    findingIds = [],
    allHighPlus = false,
    scope = null,
    startCrew = false,
  }) {
    const projectName = refAuditUi.project;
    if (!projectName || refAuditUi.busyAction) {
      return;
    }
    refAuditUi.busyAction = true;
    setRefAuditFeedback(
      startCrew
        ? "Creating refactoring ticket(s) and starting Crew…"
        : "Creating refactoring ticket(s) in nostromo-tickets…",
      "warn"
    );
    renderRefactorAuditModalBody();
    try {
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectName)}/refactor-audit/fix`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            finding_ids: findingIds,
            all_high_plus: allHighPlus,
            scope,
            start_crew: startCrew,
          }),
        }
      );
      const data = await resp.json().catch(() => null);
      if (!refAuditUi.modalOpen || refAuditUi.project !== projectName) {
        if (resp.ok && typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
        return;
      }
      if (!resp.ok || !data) {
        setRefAuditFeedback(
          (data && data.detail) || `Failed to create refactor ticket (HTTP ${resp.status}).`,
          "danger"
        );
      } else {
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
                refAuditUi.justStartedSlots[String(i.ticket_key).toUpperCase()] =
                  i.crew_slot || "Crew";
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
        setRefAuditFeedback(
          parts.length > 0 ? `${parts.join(" · ")}.` : "Action completed.",
          "ok",
          keys
        );
        await fetchRefactorAuditReportData(projectName);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      if (refAuditUi.modalOpen && refAuditUi.project === projectName) {
        setRefAuditFeedback(
          err instanceof Error ? err.message : "Network error while dispatching refactor fix.",
          "danger"
        );
      }
    } finally {
      refAuditUi.busyAction = false;
      if (refAuditUi.modalOpen) {
        renderRefactorAuditModalBody();
      }
    }
  }

  function renderRefactorAuditModalBody() {
    if (!els.refAuditBody) return;
    syncRefAuditViewButtons();
    applyRefAuditFontSize();

    const data = refAuditUi.reportData;
    if (!data) {
      replaceNodeChildren(
        els.refAuditBody,
        el("div", "empty-state", "Loading refactor audit report…")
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

    const highPlusCount = Number(counts.critical || 0) + Number(counts.high || 0);
    const medPlusCount = highPlusCount + Number(counts.medium || 0);
    const allCount = Number(counts.total || findings.length);
    const scopeCounts = {
      high_plus: highPlusCount,
      medium_plus: medPlusCount,
      all: allCount,
    };
    const scopeLabels = {
      high_plus: "High+",
      medium_plus: "Med+",
      all: "All",
    };
    const activeScope = scopeLabels[refAuditUi.bulkScope] ? refAuditUi.bulkScope : "high_plus";
    const activeScopeCount = scopeCounts[activeScope] || 0;

    if (els.refAuditScopeSwitch && typeof els.refAuditScopeSwitch.querySelectorAll === "function") {
      const sBtns = els.refAuditScopeSwitch.querySelectorAll("[data-ref-scope]");
      for (const btn of sBtns) {
        const key = btn.getAttribute("data-ref-scope");
        const isActive = key === activeScope;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
        if (key && scopeLabels[key] !== undefined) {
          btn.textContent = `${scopeLabels[key]} (${scopeCounts[key] || 0})`;
        }
      }
    }

    if (els.refAuditTicketsBtn) {
      els.refAuditTicketsBtn.disabled = refAuditUi.busyAction || activeScopeCount === 0;
      els.refAuditTicketsBtn.textContent =
        activeScopeCount > 0 ? `Create Tickets (${activeScopeCount})` : "No Findings";
    }
    if (els.refAuditFixBtn) {
      els.refAuditFixBtn.disabled = refAuditUi.busyAction || activeScopeCount === 0;
      els.refAuditFixBtn.textContent =
        activeScopeCount > 0
          ? `Fix ${scopeLabels[activeScope]} (${activeScopeCount})`
          : `Fix ${scopeLabels[activeScope]}`;
    }

    if (els.refAuditSeverityFilters) {
      const filterSpecs = [
        { key: "all", label: `All (${counts.total || findings.length})` },
        { key: "critical", label: `Critical (${counts.critical || 0})` },
        { key: "high", label: `High (${counts.high || 0})` },
        { key: "medium", label: `Medium (${counts.medium || 0})` },
        { key: "low", label: `Low (${counts.low || 0})` },
      ];
      if ((counts.info || 0) > 0) {
        filterSpecs.push({ key: "info", label: `Info (${counts.info})` });
      }
      const fNodes = filterSpecs.map((spec) => {
        const isActive = refAuditUi.severityFilter === spec.key;
        const btn = el(
          "button",
          `ref-audit-filter-btn${isActive ? " is-active" : ""}`,
          spec.label
        );
        btn.type = "button";
        btn.setAttribute("aria-pressed", String(isActive));
        btn.addEventListener("click", () => {
          refAuditUi.severityFilter = spec.key;
          refAuditUi.viewMode = "findings";
          renderRefactorAuditModalBody();
        });
        return btn;
      });
      replaceNodeChildren(els.refAuditSeverityFilters, ...fNodes);
    }

    if (refAuditUi.viewMode === "full") {
      const fullWrap = el("div", "ref-audit-full-report");
      const prose = el("div", "md-prose");
      renderRefAuditMarkdown(prose, data.content || "", "Refactor audit report is empty.");
      fullWrap.appendChild(prose);
      replaceNodeChildren(els.refAuditBody, fullWrap);
      return;
    }

    const filtered =
      refAuditUi.severityFilter === "all"
        ? findings
        : findings.filter((f) => f.severity === refAuditUi.severityFilter);

    if (filtered.length === 0) {
      replaceNodeChildren(
        els.refAuditBody,
        el(
          "div",
          "empty-state",
          findings.length === 0
            ? "No structured findings parsed — switch to Full Report to inspect REFACTOR_AUDIT.md."
            : `No ${refAuditUi.severityFilter} severity findings in this report.`
        )
      );
      return;
    }

    const liveRunMap = Object.create(null);
    if (typeof getLiveCrewRuns === "function") {
      for (const run of getLiveCrewRuns()) {
        if (run && run.ticket_key) {
          liveRunMap[String(run.ticket_key).toUpperCase()] = run.crew_id || "Crew";
        }
      }
    }

    const listEl = el("div", "ref-audit-findings-list");
    for (const finding of filtered) {
      const sev = String(finding.severity || "info").toLowerCase();
      const card = el("article", `ref-finding-card is-sev-${sev}`);

      const head = el("div", "ref-finding-head");
      const titleWrap = el("div", "ref-finding-title-wrap");
      titleWrap.appendChild(el("span", `ref-finding-sev is-${sev}`, sev.toUpperCase()));
      titleWrap.appendChild(el("h3", "ref-finding-title", finding.title || "Finding"));
      head.appendChild(titleWrap);

      const actions = el("div", "ref-finding-actions");
      const existingKey = finding.existing_ticket_id;
      const existingStatus = String(finding.existing_ticket_status || "").toLowerCase();
      const runningSlot = existingKey
        ? liveRunMap[String(existingKey).toUpperCase()] ||
          refAuditUi.justStartedSlots[String(existingKey).toUpperCase()] ||
          null
        : null;

      if (existingKey) {
        const statusLabel = formatRefTicketStatus(existingStatus);
        const tktBtn = el(
          "button",
          "workload-resource-ticket",
          `${existingKey}${runningSlot ? ` · ${runningSlot}` : statusLabel ? ` · ${statusLabel}` : ""} ↗`
        );
        tktBtn.type = "button";
        setCustomTooltip(tktBtn, `Inspect ${existingKey} in Boss tab`);
        tktBtn.addEventListener("click", () => {
          closeRefactorAuditModal({ restoreFocus: false });
          if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
            closeProjectOverviewModal({ restoreFocus: false });
          }
          setActiveTab("boss");
          if (typeof navigateToTicketKey === "function") {
            void navigateToTicketKey(existingKey);
          }
        });
        actions.appendChild(tktBtn);
      } else {
        const createBtn = el("button", "btn-secondary ref-finding-btn", "Create Ticket");
        createBtn.type = "button";
        createBtn.disabled = refAuditUi.busyAction;
        setCustomTooltip(createBtn, "Create a refactoring task ticket for this finding");
        createBtn.addEventListener("click", () => {
          void dispatchRefactorAuditFix({ findingIds: [finding.id], startCrew: false });
        });
        actions.appendChild(createBtn);
      }

      if (runningSlot) {
        actions.appendChild(
          el("span", "badge badge-info is-live-running", `Running (${runningSlot})`)
        );
      } else if (!existingKey || (existingStatus !== "done" && existingStatus !== "in_progress")) {
        const fixBtn = el(
          "button",
          "btn-secondary ref-finding-btn",
          existingKey ? "Start Crew" : "Fix Now"
        );
        fixBtn.type = "button";
        fixBtn.disabled = refAuditUi.busyAction;
        setCustomTooltip(
          fixBtn,
          existingKey
            ? `Bump ${existingKey} and launch a Crew to refactor it`
            : "Create task ticket, bump to #1, and launch a Crew to refactor this finding"
        );
        fixBtn.addEventListener("click", () => {
          void dispatchRefactorAuditFix({ findingIds: [finding.id], startCrew: true });
        });
        actions.appendChild(fixBtn);
      }

      head.appendChild(actions);
      card.appendChild(head);

      if (finding.location || finding.category) {
        const meta = el("div", "ref-finding-meta");
        if (finding.location) {
          const cleanLoc = String(finding.location).replace(/`/g, "").trim();
          const shortLoc =
            cleanLoc.length > 130 ? `${cleanLoc.slice(0, 129).trimEnd()}…` : cleanLoc;
          const locSpan = el("span", "ref-finding-location mono", shortLoc);
          if (cleanLoc.length > 130) {
            setCustomTooltip(locSpan, cleanLoc);
          }
          meta.appendChild(locSpan);
        }
        if (finding.category) {
          const cleanCat = String(finding.category).replace(/`/g, "").trim();
          meta.appendChild(el("span", "", cleanCat));
        }
        card.appendChild(meta);
      }

      const details = document.createElement("details");
      details.className = "ref-finding-details";
      const summary = document.createElement("summary");
      summary.textContent = "Root Cause, Impact & Remediation";
      details.appendChild(summary);

      const proseWrap = el("div", "ref-finding-prose");
      const prose = el("div", "md-prose");
      renderRefAuditMarkdown(prose, finding.body_markdown || "", "No details provided.");
      proseWrap.appendChild(prose);
      details.appendChild(proseWrap);
      card.appendChild(details);

      listEl.appendChild(card);
    }

    replaceNodeChildren(els.refAuditBody, listEl);
  }

  async function fetchRefactorAuditReportData(projectName) {
    const resp = await fetch(
      `/api/projects/${encodeURIComponent(projectName)}/refactor-audit/report`,
      { cache: "no-store" }
    );
    if (!resp.ok) {
      const errData = await resp.json().catch(() => null);
      throw new Error(
        (errData && errData.detail) || `Unable to load refactor report (${resp.status})`
      );
    }
    const data = await resp.json();
    if (!refAuditUi.modalOpen || refAuditUi.project !== projectName) {
      return null;
    }
    refAuditUi.reportData = data;
    if (els.refAuditProjectBadge) {
      els.refAuditProjectBadge.textContent = data.project || projectName;
    }
    if (els.refAuditUpdatedMeta) {
      els.refAuditUpdatedMeta.textContent = data.updated_at
        ? `Updated ${data.updated_at.replace("T", " ").slice(0, 19)} UTC`
        : "REFACTOR_AUDIT.md";
    }
    return data;
  }

  async function openProjectRefactorAuditReport(projectOverride = null, triggerEl = null) {
    const projectName = projectOverride || state.projectModalProject;
    if (!projectName || !els.refAuditBackdrop || !els.refAuditModal) {
      return;
    }
    hideDarkTooltip();
    refAuditUi.project = projectName;
    refAuditUi.modalOpen = true;
    refAuditUi.viewMode = "findings";
    refAuditUi.severityFilter = "all";
    refAuditUi.reportData = null;
    refAuditUi.lastTriggerEl = triggerEl || els.projectModalRefViewBtn || null;
    setRefAuditFeedback("");
    if (els.refAuditProjectBadge) {
      els.refAuditProjectBadge.textContent = projectName;
    }
    if (els.refAuditUpdatedMeta) {
      els.refAuditUpdatedMeta.textContent = "Loading…";
    }
    els.refAuditBackdrop.classList.remove("hidden");
    els.refAuditBackdrop.setAttribute("aria-hidden", "false");
    if (typeof syncModalBodyLock === "function") {
      syncModalBodyLock();
    }
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }
    if (typeof loadProjectRefactorAuditLoop === "function") {
      loadProjectRefactorAuditLoop(projectName);
    }
    renderRefactorAuditModalBody();
    if (typeof els.refAuditModal.focus === "function") {
      els.refAuditModal.focus();
    }
    try {
      await fetchRefactorAuditReportData(projectName);
      if (refAuditUi.modalOpen && refAuditUi.project === projectName) {
        renderRefactorAuditModalBody();
      }
    } catch (err) {
      if (!refAuditUi.modalOpen || refAuditUi.project !== projectName) {
        return;
      }
      setRefAuditFeedback(
        err instanceof Error ? err.message : "Failed to load refactor audit report.",
        "danger"
      );
      if (els.refAuditBody) {
        replaceNodeChildren(
          els.refAuditBody,
          el("div", "empty-state", "Unable to load REFACTOR_AUDIT.md.")
        );
      }
    }
  }

  function closeRefactorAuditModal({ restoreFocus = true } = {}) {
    refAuditUi.modalOpen = false;
    hideDarkTooltip();
    if (typeof teardownRefactorAuditLoopIfClosed === "function") {
      teardownRefactorAuditLoopIfClosed();
    }
    if (els.refAuditBackdrop) {
      els.refAuditBackdrop.classList.add("hidden");
      els.refAuditBackdrop.setAttribute("aria-hidden", "true");
    }
    if (typeof syncModalBodyLock === "function") {
      syncModalBodyLock();
    }
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }
    if (
      restoreFocus &&
      refAuditUi.lastTriggerEl &&
      refAuditUi.lastTriggerEl.isConnected !== false &&
      typeof refAuditUi.lastTriggerEl.focus === "function"
    ) {
      refAuditUi.lastTriggerEl.focus();
    }
  }

  function bindRefactorAuditEvents() {
    if (els.projectModalRefTicketsToggle) {
      els.projectModalRefTicketsToggle.addEventListener("click", () => {
        refAuditUi.fileTickets = !refAuditUi.fileTickets;
        els.projectModalRefTicketsToggle.classList.toggle("is-active", refAuditUi.fileTickets);
        els.projectModalRefTicketsToggle.setAttribute(
          "aria-pressed",
          refAuditUi.fileTickets ? "true" : "false"
        );
        els.projectModalRefTicketsToggle.textContent = refAuditUi.fileTickets
          ? "Report + Tickets"
          : "Report only";
      });
    }
    if (els.projectModalRefRunBtn) {
      els.projectModalRefRunBtn.addEventListener("click", () => {
        void triggerProjectRefactorAudit();
      });
    }
    if (els.projectModalRefViewBtn) {
      els.projectModalRefViewBtn.addEventListener("click", () => {
        void openProjectRefactorAuditReport(state.projectModalProject, els.projectModalRefViewBtn);
      });
    }
    if (els.refAuditClose) {
      els.refAuditClose.addEventListener("click", () => {
        closeRefactorAuditModal({ restoreFocus: true });
      });
    }
    if (els.refAuditBackdrop) {
      els.refAuditBackdrop.addEventListener("click", (event) => {
        if (event && event.target === els.refAuditBackdrop) {
          if (Date.now() - lastModalWindowInteractAt < 250) {
            return;
          }
          closeRefactorAuditModal({ restoreFocus: true });
        }
      });
    }
    if (els.refAuditFontBtn) {
      els.refAuditFontBtn.addEventListener("click", () => {
        refAuditUi.fontStep = (refAuditUi.fontStep + 1) % 3;
        applyRefAuditFontSize();
      });
    }
    if (els.refAuditViewSwitch && typeof els.refAuditViewSwitch.querySelectorAll === "function") {
      const vBtns = els.refAuditViewSwitch.querySelectorAll("[data-ref-view]");
      for (const btn of vBtns) {
        btn.addEventListener("click", () => {
          const mode = btn.getAttribute("data-ref-view");
          if (mode === "findings" || mode === "full") {
            refAuditUi.viewMode = mode;
            renderRefactorAuditModalBody();
          }
        });
      }
    }
    if (els.refAuditScopeSwitch && typeof els.refAuditScopeSwitch.querySelectorAll === "function") {
      const sBtns = els.refAuditScopeSwitch.querySelectorAll("[data-ref-scope]");
      for (const btn of sBtns) {
        btn.addEventListener("click", () => {
          const nextScope = btn.getAttribute("data-ref-scope");
          if (nextScope === "high_plus" || nextScope === "medium_plus" || nextScope === "all") {
            refAuditUi.bulkScope = nextScope;
            renderRefactorAuditModalBody();
          }
        });
      }
    }
    if (els.refAuditTicketsBtn) {
      els.refAuditTicketsBtn.addEventListener("click", () => {
        void dispatchRefactorAuditFix({ scope: refAuditUi.bulkScope, startCrew: false });
      });
    }
    if (els.refAuditFixBtn) {
      els.refAuditFixBtn.addEventListener("click", () => {
        void dispatchRefactorAuditFix({ scope: refAuditUi.bulkScope, startCrew: true });
      });
    }
  }
