  async function dispatchSecurityAuditFix({
    findingIds = [],
    allHighPlus = false,
    scope = null,
    startCrew = false,
  }) {
    const projectName = secAuditUi.project;
    if (!projectName || secAuditUi.busyAction) {
      return;
    }
    secAuditUi.busyAction = true;
    setSecAuditFeedback(
      startCrew
        ? "Creating remediation ticket(s) and starting Crew…"
        : "Creating remediation ticket(s) in nostromo-tickets…",
      "warn"
    );
    renderSecurityAuditModalBody();
    try {
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectName)}/security-audit/fix`,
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
      if (!resp.ok || !data) {
        setSecAuditFeedback(
          (data && data.detail) || `Failed to create fix ticket (HTTP ${resp.status}).`,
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
          parts.push(`Linked ${data.reused_count} existing ticket${data.reused_count === 1 ? "" : "s"}`);
        }
        if (data.started_count > 0) {
          const startedSlots = items
            .filter((i) => i.crew_started)
            .map((i) => {
              if (i.ticket_key) {
                secAuditUi.justStartedSlots[String(i.ticket_key).toUpperCase()] =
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
        setSecAuditFeedback(
          parts.length > 0 ? `${parts.join(" · ")}.` : "Action completed.",
          "ok",
          keys
        );
        await fetchSecurityAuditReportData(projectName);
        if (typeof refreshDashboard === "function") {
          void refreshDashboard({ silent: true });
        }
      }
    } catch (err) {
      setSecAuditFeedback(
        err instanceof Error ? err.message : "Network error while dispatching fix.",
        "danger"
      );
    } finally {
      secAuditUi.busyAction = false;
      renderSecurityAuditModalBody();
    }
  }

  function renderSecurityAuditModalBody() {
    if (!els.secAuditBody) return;
    syncSecAuditViewButtons();
    applySecAuditFontSize();

    const data = secAuditUi.reportData;
    if (!data) {
      replaceNodeChildren(els.secAuditBody, el("div", "empty-state", "Loading security audit report…"));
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
    const activeScope = scopeLabels[secAuditUi.bulkScope] ? secAuditUi.bulkScope : "high_plus";
    const activeScopeCount = scopeCounts[activeScope] || 0;

    if (els.secAuditScopeSwitch && typeof els.secAuditScopeSwitch.querySelectorAll === "function") {
      const sBtns = els.secAuditScopeSwitch.querySelectorAll("[data-sec-scope]");
      for (const btn of sBtns) {
        const key = btn.getAttribute("data-sec-scope");
        const isActive = key === activeScope;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
        if (key && scopeLabels[key] !== undefined) {
          btn.textContent = `${scopeLabels[key]} (${scopeCounts[key] || 0})`;
        }
      }
    }

    if (els.secAuditTicketsHighBtn) {
      els.secAuditTicketsHighBtn.disabled = secAuditUi.busyAction || activeScopeCount === 0;
      els.secAuditTicketsHighBtn.textContent =
        activeScopeCount > 0 ? `Create Tickets (${activeScopeCount})` : "No Findings";
    }
    if (els.secAuditFixHighBtn) {
      els.secAuditFixHighBtn.disabled = secAuditUi.busyAction || activeScopeCount === 0;
      els.secAuditFixHighBtn.textContent =
        activeScopeCount > 0 ? `Fix ${scopeLabels[activeScope]} (${activeScopeCount})` : "Fix All";
    }

    if (els.secAuditSeverityFilters) {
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
        const isActive = secAuditUi.severityFilter === spec.key;
        const btn = el(
          "button",
          `sec-audit-filter-btn${isActive ? " is-active" : ""}`,
          spec.label
        );
        btn.type = "button";
        btn.setAttribute("aria-pressed", String(isActive));
        btn.addEventListener("click", () => {
          secAuditUi.severityFilter = spec.key;
          secAuditUi.viewMode = "findings";
          renderSecurityAuditModalBody();
        });
        return btn;
      });
      replaceNodeChildren(els.secAuditSeverityFilters, ...fNodes);
    }

    if (secAuditUi.viewMode === "full") {
      const fullWrap = el("div", "sec-audit-full-report");
      const prose = el("div", "md-prose");
      renderSecAuditMarkdown(prose, data.content || "", "Security audit report is empty.");
      fullWrap.appendChild(prose);
      replaceNodeChildren(els.secAuditBody, fullWrap);
      return;
    }

    const filtered =
      secAuditUi.severityFilter === "all"
        ? findings
        : findings.filter((f) => f.severity === secAuditUi.severityFilter);

    if (filtered.length === 0) {
      replaceNodeChildren(
        els.secAuditBody,
        el(
          "div",
          "empty-state",
          findings.length === 0
            ? "No structured findings parsed — switch to Full Report to inspect SECURITY_AUDIT.md."
            : `No ${secAuditUi.severityFilter} severity findings in this report.`
        )
      );
      return;
    }

    const listEl = el("div", "sec-audit-findings-list");
    for (const finding of filtered) {
      const sev = String(finding.severity || "info").toLowerCase();
      const card = el("article", `sec-finding-card is-sev-${sev}`);

      const head = el("div", "sec-finding-head");
      const titleWrap = el("div", "sec-finding-title-wrap");
      titleWrap.appendChild(el("span", `sec-finding-sev is-${sev}`, sev.toUpperCase()));
      titleWrap.appendChild(el("h3", "sec-finding-title", finding.title || "Finding"));
      head.appendChild(titleWrap);

      const actions = el("div", "sec-finding-actions");
      const existingKey = finding.existing_ticket_id;
      const existingStatus = String(finding.existing_ticket_status || "").toLowerCase();
      const liveRunMap = Object.create(null);
      if (typeof getLiveCrewRuns === "function") {
        for (const run of getLiveCrewRuns()) {
          if (run && run.ticket_key) {
            liveRunMap[String(run.ticket_key).toUpperCase()] = run.crew_id || "Crew";
          }
        }
      }
      const runningSlot = existingKey
        ? liveRunMap[String(existingKey).toUpperCase()] ||
        secAuditUi.justStartedSlots[String(existingKey).toUpperCase()] ||
        null
        : null;

      if (existingKey) {
        const tktBtn = el(
          "button",
          "workload-resource-ticket",
          `${existingKey}${runningSlot ? ` · ${runningSlot}` : existingStatus ? ` · ${existingStatus}` : ""} ↗`
        );
        tktBtn.type = "button";
        setCustomTooltip(tktBtn, `Inspect ${existingKey} in Boss tab`);
        tktBtn.addEventListener("click", () => {
          closeSecurityAuditModal({ restoreFocus: false });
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
        const createBtn = el("button", "btn-secondary sec-finding-btn", "Create Ticket");
        createBtn.type = "button";
        createBtn.disabled = secAuditUi.busyAction;
        setCustomTooltip(createBtn, "Create a bugfix ticket for this finding in nostromo-tickets");
        createBtn.addEventListener("click", () => {
          void dispatchSecurityAuditFix({ findingIds: [finding.id], startCrew: false });
        });
        actions.appendChild(createBtn);
      }

      if (runningSlot) {
        actions.appendChild(el("span", "badge badge-info is-live-running", `Running (${runningSlot})`));
      } else if (!existingKey || (existingStatus !== "done" && existingStatus !== "in_progress")) {
        const fixBtn = el(
          "button",
          "btn-accent sec-finding-btn",
          existingKey ? "Start Crew" : "Fix Now"
        );
        fixBtn.type = "button";
        fixBtn.disabled = secAuditUi.busyAction;
        setCustomTooltip(
          fixBtn,
          existingKey
            ? `Bump ${existingKey} and launch a Crew to fix it`
            : "Create ticket, bump to #1, and launch a Crew to fix this finding"
        );
        fixBtn.addEventListener("click", () => {
          void dispatchSecurityAuditFix({ findingIds: [finding.id], startCrew: true });
        });
        actions.appendChild(fixBtn);
      }

      head.appendChild(actions);
      card.appendChild(head);

      if (finding.location || finding.category) {
        const meta = el("div", "sec-finding-meta");
        if (finding.location) {
          const cleanLoc = String(finding.location).replace(/`/g, "").trim();
          const shortLoc = cleanLoc.length > 130 ? `${cleanLoc.slice(0, 129).trimEnd()}…` : cleanLoc;
          const locSpan = el("span", "sec-finding-location mono", shortLoc);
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
      details.className = "sec-finding-details";
      const summary = document.createElement("summary");
      summary.textContent = "Root Cause, Impact & Remediation Code";
      details.appendChild(summary);

      const proseWrap = el("div", "sec-finding-prose");
      const prose = el("div", "md-prose");
      renderSecAuditMarkdown(prose, finding.body_markdown || "", "No details provided.");
      proseWrap.appendChild(prose);
      details.appendChild(proseWrap);
      card.appendChild(details);

      listEl.appendChild(card);
    }

    replaceNodeChildren(els.secAuditBody, listEl);
  }

  async function fetchSecurityAuditReportData(projectName) {
    const resp = await fetch(
      `/api/projects/${encodeURIComponent(projectName)}/security-audit/report`,
      { cache: "no-store" }
    );
    if (!resp.ok) {
      const errData = await resp.json().catch(() => null);
      throw new Error((errData && errData.detail) || `Unable to load audit report (${resp.status})`);
    }
    const data = await resp.json();
    secAuditUi.reportData = data;
    if (els.secAuditProjectBadge) {
      els.secAuditProjectBadge.textContent = data.project || projectName;
    }
    if (els.secAuditUpdatedMeta) {
      els.secAuditUpdatedMeta.textContent = data.updated_at
        ? `Updated ${data.updated_at.replace("T", " ").slice(0, 19)} UTC`
        : "SECURITY_AUDIT.md";
    }
    return data;
  }

  async function openProjectSecurityAuditReport(projectOverride = null, triggerEl = null) {
    const projectName = projectOverride || state.projectModalProject;
    if (!projectName || !els.secAuditBackdrop || !els.secAuditModal) {
      return;
    }
    secAuditUi.project = projectName;
    secAuditUi.modalOpen = true;
    secAuditUi.viewMode = "findings";
    secAuditUi.severityFilter = "all";
    secAuditUi.reportData = null;
    secAuditUi.lastTriggerEl = triggerEl || els.projectModalSecViewBtn || null;
    setSecAuditFeedback("");
    if (els.secAuditProjectBadge) {
      els.secAuditProjectBadge.textContent = projectName;
    }
    if (els.secAuditUpdatedMeta) {
      els.secAuditUpdatedMeta.textContent = "Loading…";
    }
    els.secAuditBackdrop.classList.remove("hidden");
    els.secAuditBackdrop.setAttribute("aria-hidden", "false");
    if (typeof loadProjectSecurityAuditLoop === "function") {
      loadProjectSecurityAuditLoop(projectName);
    }
    renderSecurityAuditModalBody();
    if (typeof els.secAuditModal.focus === "function") {
      els.secAuditModal.focus();
    }
    try {
      await fetchSecurityAuditReportData(projectName);
      if (secAuditUi.modalOpen && secAuditUi.project === projectName) {
        renderSecurityAuditModalBody();
      }
    } catch (err) {
      setSecAuditFeedback(
        err instanceof Error ? err.message : "Failed to load security audit report.",
        "danger"
      );
      if (els.secAuditBody) {
        replaceNodeChildren(
          els.secAuditBody,
          el("div", "empty-state", "Unable to load SECURITY_AUDIT.md.")
        );
      }
    }
  }

  function closeSecurityAuditModal({ restoreFocus = true } = {}) {
    secAuditUi.modalOpen = false;
    if (typeof teardownSecurityAuditLoopIfClosed === "function") {
      teardownSecurityAuditLoopIfClosed();
    }
    if (els.secAuditBackdrop) {
      els.secAuditBackdrop.classList.add("hidden");
      els.secAuditBackdrop.setAttribute("aria-hidden", "true");
    }
    if (restoreFocus && secAuditUi.lastTriggerEl && typeof secAuditUi.lastTriggerEl.focus === "function") {
      secAuditUi.lastTriggerEl.focus();
    }
  }

