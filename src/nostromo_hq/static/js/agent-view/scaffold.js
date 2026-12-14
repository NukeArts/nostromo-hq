  function ensureAgentViewScaffold(container, agent, summaryMeta) {
    const meta = summaryMeta || {};
    const hasLiveScaffold = Boolean(meta.hasLiveScaffold);
    const existingSubviewBar = meta.existingSubviewBar || null;
    const existingArtifactPanel = meta.existingArtifactPanel || null;
    const existingArtifactHeader = meta.existingArtifactHeader || null;
    const existingArtifactBody = meta.existingArtifactBody || null;
    const existingActivityPanel = meta.existingActivityPanel || null;
    const latestBox = meta.latestBox || null;
    const isReportView = Boolean(meta.isReportView);
    const reportLabel = meta.reportLabel || "";
    const runCount = meta.runCount ?? 0;
    const roleKey = String((agent && agent.role) || "agent");
    const reportTabId = meta.reportTabId || `agent-${roleKey}-tab-report`;
    const historyTabId = meta.historyTabId || `agent-${roleKey}-tab-history`;
    const reportPanelId = meta.reportPanelId || `agent-${roleKey}-panel-report`;
    const historyPanelId = meta.historyPanelId || `agent-${roleKey}-panel-history`;

    // Inline segmented view switcher: primary document first, Run History on demand
    let subviewBar;
    let reportViewBtn;
    let historyViewBtn;
    let artifactPanel;
    let artifactHeader;
    let artifactBody;
    let activityPanel;
    let activityHeader;
    let activityBody;
    let workloadsSub;
    let workloadsSubMeta;
    let agentFreezeBtn;
    let agentClearBtn;
    let agentWlList;
    let historySub;
    let scaffold;

    if (hasLiveScaffold) {
      scaffold = container._agentScaffold;
      subviewBar = existingSubviewBar;
      reportViewBtn = scaffold.reportViewBtn;
      historyViewBtn = scaffold.historyViewBtn;
      artifactPanel = existingArtifactPanel;
      artifactHeader = existingArtifactHeader || el("div", "panel-header");
      artifactBody = existingArtifactBody || el("div", "panel-body");
      activityPanel = existingActivityPanel;
      activityHeader = scaffold.activityHeader;
      activityBody = scaffold.activityBody;
      workloadsSub = scaffold.workloadsSub;
      workloadsSubMeta = scaffold.workloadsSubMeta;
      agentFreezeBtn = scaffold.agentFreezeBtn;
      agentClearBtn = scaffold.agentClearBtn;
      agentWlList = scaffold.agentWlList;
      historySub = scaffold.historySub;

      scaffold.latestBox = latestBox;
      reportViewBtn.textContent = reportLabel;
      reportViewBtn.classList.toggle("is-active", isReportView);
      reportViewBtn.setAttribute("aria-selected", String(isReportView));
      reportViewBtn.tabIndex = isReportView ? 0 : -1;

      historyViewBtn.textContent = `Run History (${runCount})`;
      historyViewBtn.classList.toggle("is-active", !isReportView);
      historyViewBtn.setAttribute("aria-selected", String(!isReportView));
      historyViewBtn.tabIndex = !isReportView ? 0 : -1;

      artifactPanel.className = `panel agent-artifact-panel${isReportView ? "" : " hidden"}`;
      artifactPanel.hidden = !isReportView;
      activityPanel.className = `panel agent-activity-panel${!isReportView ? "" : " hidden"}`;
      activityPanel.hidden = isReportView;
      if (
        agent.role === "ui-designer" &&
        subviewBar &&
        typeof syncUiDesignerStudioLauncher === "function"
      ) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    } else {
      subviewBar = el("div", "agent-subview-bar");
      const viewSwitcher = el("div", "agent-view-switcher");
      viewSwitcher.setAttribute("role", "tablist");
      viewSwitcher.setAttribute("aria-label", `${agent.label} agent views`);

      reportViewBtn = el(
        "button",
        `agent-view-switch-btn${isReportView ? " is-active" : ""}`,
        reportLabel
      );
      reportViewBtn.type = "button";
      reportViewBtn.id = reportTabId;
      reportViewBtn.setAttribute("role", "tab");
      reportViewBtn.setAttribute("data-agent-view", "report");
      reportViewBtn.setAttribute("aria-selected", String(isReportView));
      reportViewBtn.setAttribute("aria-controls", reportPanelId);
      reportViewBtn.tabIndex = isReportView ? 0 : -1;

      historyViewBtn = el(
        "button",
        `agent-view-switch-btn${!isReportView ? " is-active" : ""}`,
        `Run History (${runCount})`
      );
      historyViewBtn.type = "button";
      historyViewBtn.id = historyTabId;
      historyViewBtn.setAttribute("role", "tab");
      historyViewBtn.setAttribute("data-agent-view", "history");
      historyViewBtn.setAttribute("aria-selected", String(!isReportView));
      historyViewBtn.setAttribute("aria-controls", historyPanelId);
      historyViewBtn.tabIndex = !isReportView ? 0 : -1;

      viewSwitcher.appendChild(reportViewBtn);
      viewSwitcher.appendChild(historyViewBtn);
      subviewBar.appendChild(viewSwitcher);
      if (agent.role === "ui-designer" && typeof syncUiDesignerStudioLauncher === "function") {
        syncUiDesignerStudioLauncher(subviewBar);
      }

      // Primary View (Default): Full-Width .agent-board Document Preview
      artifactPanel = el(
        "section",
        `panel agent-artifact-panel${isReportView ? "" : " hidden"}`
      );
      artifactPanel.id = reportPanelId;
      artifactPanel.setAttribute("role", "tabpanel");
      artifactPanel.setAttribute("aria-labelledby", reportTabId);
      artifactPanel.hidden = !isReportView;
      artifactHeader = el("div", "panel-header");
      artifactBody = el("div", "panel-body");
      artifactPanel.appendChild(artifactHeader);
      artifactPanel.appendChild(artifactBody);

      // Secondary View (On-Demand): Full-Width Live Workloads & Run History
      activityPanel = el(
        "section",
        `panel agent-activity-panel${!isReportView ? "" : " hidden"}`
      );
      activityPanel.id = historyPanelId;
      activityPanel.setAttribute("role", "tabpanel");
      activityPanel.setAttribute("aria-labelledby", historyTabId);
      activityPanel.hidden = isReportView;

      activityHeader = el("div", "panel-header");
      activityBody = el("div", "panel-body agent-section-stack");

      // Persistent Live Workloads subsection (stays mounted across polls so Freeze preserves DOM/focus/selection)
      workloadsSub = el("div", "agent-subsection agent-workloads-subsection");
      const workloadsSubHeader = el("div", "agent-subsection-header agent-workloads-header");
      const workloadsSubHeaderLeft = el("div", "agent-workloads-header-left");
      workloadsSubHeaderLeft.appendChild(el("h4", "agent-subsection-title", "Live Workloads"));
      workloadsSubMeta = el("span", "panel-meta mono", "");
      workloadsSubHeaderLeft.appendChild(workloadsSubMeta);
      workloadsSubHeader.appendChild(workloadsSubHeaderLeft);

      const agentWlControls = el("div", "workload-controls");
      agentWlControls.setAttribute("role", "group");
      agentWlControls.setAttribute(
        "aria-label",
        `${agent.label || agent.role} workload viewport controls`
      );

      agentFreezeBtn = el("button", "workload-ctrl-btn workload-freeze-btn", "Freeze");
      agentFreezeBtn.type = "button";
      agentFreezeBtn.setAttribute("aria-pressed", "false");
      agentFreezeBtn.setAttribute("data-workload-scope", agent.role);
      agentFreezeBtn.addEventListener("click", () => {
        if (typeof toggleWorkloadFreeze === "function") {
          toggleWorkloadFreeze(agent.role);
        }
      });

      agentClearBtn = el("button", "workload-ctrl-btn workload-clear-btn", "Clear recent");
      agentClearBtn.type = "button";
      agentClearBtn.disabled = true;
      agentClearBtn.setAttribute("aria-disabled", "true");
      agentClearBtn.setAttribute("data-workload-scope", agent.role);
      agentClearBtn.addEventListener("click", () => {
        if (typeof clearRecentWorkloads === "function") {
          clearRecentWorkloads(agent.role);
        }
      });

      agentWlControls.appendChild(agentFreezeBtn);
      agentWlControls.appendChild(agentClearBtn);
      workloadsSubHeader.appendChild(agentWlControls);
      workloadsSub.appendChild(workloadsSubHeader);

      agentWlList = el("div", "workloads-list agent-workloads-list");
      agentWlList.setAttribute("role", "region");
      agentWlList.setAttribute("aria-label", `${agent.label || agent.role} live and recent workloads`);
      agentWlList.setAttribute("data-workload-scope", agent.role);
      agentWlList.addEventListener("scroll", () => {
        if (
          state.workloadScrollTop &&
          typeof agentWlList.scrollTop === "number" &&
          Number.isFinite(agentWlList.scrollTop) &&
          (isWorkloadScopeVisible(agent.role) || agentWlList.scrollTop > 0)
        ) {
          state.workloadScrollTop[agent.role] = agentWlList.scrollTop;
        }
      });
      workloadsSub.appendChild(agentWlList);

      historySub = el("div", "agent-subsection");
      activityBody.appendChild(workloadsSub);
      activityBody.appendChild(historySub);
      activityPanel.appendChild(activityHeader);
      activityPanel.appendChild(activityBody);

      scaffold = {
        latestBox,
        reportViewBtn,
        historyViewBtn,
        artifactPanel,
        artifactHeader,
        artifactBody,
        activityPanel,
        activityHeader,
        activityBody,
        workloadsSub,
        workloadsSubMeta,
        agentFreezeBtn,
        agentClearBtn,
        agentWlList,
        historySub,
        workloadsInitialized: false,
        latestArtifact: null,
        artifactsCount: 0,
      };
      container._agentScaffold = scaffold;

      const applyAgentView = (nextView, viewOptions = {}) => {
        const resolvedView = nextView === "history" ? "history" : "report";
        if (state.agentActiveView) {
          state.agentActiveView[agent.role] = resolvedView;
        }
        const showReport = resolvedView === "report";

        scaffold.reportViewBtn.classList.toggle("is-active", showReport);
        scaffold.reportViewBtn.setAttribute("aria-selected", String(showReport));
        scaffold.reportViewBtn.tabIndex = showReport ? 0 : -1;

        scaffold.historyViewBtn.classList.toggle("is-active", !showReport);
        scaffold.historyViewBtn.setAttribute("aria-selected", String(!showReport));
        scaffold.historyViewBtn.tabIndex = !showReport ? 0 : -1;

        if (scaffold.latestBox) {
          scaffold.latestBox.classList.toggle("hidden", !showReport);
          scaffold.latestBox.hidden = !showReport;
        }

        scaffold.artifactPanel.classList.toggle("hidden", !showReport);
        scaffold.artifactPanel.hidden = !showReport;

        if (
          showReport &&
          !scaffold.activityPanel.hidden &&
          scaffold.agentWlList &&
          state.workloadScrollTop &&
          typeof scaffold.agentWlList.scrollTop === "number" &&
          Number.isFinite(scaffold.agentWlList.scrollTop) &&
          scaffold.agentWlList.scrollTop > 0
        ) {
          state.workloadScrollTop[agent.role] = scaffold.agentWlList.scrollTop;
        }
        scaffold.activityPanel.classList.toggle("hidden", showReport);
        scaffold.activityPanel.hidden = showReport;
        if (!showReport) {
          if (typeof updateMountedAgentWorkloadViewport === "function") {
            updateMountedAgentWorkloadViewport(agent.role);
          }
          const mountedWlList =
            typeof scaffold.activityPanel.querySelector === "function"
              ? scaffold.activityPanel.querySelector(".agent-workloads-list")
              : null;
          if (mountedWlList && state.workloadScrollTop && state.workloadScrollTop[agent.role] > 0) {
            mountedWlList.scrollTop = state.workloadScrollTop[agent.role];
          }
        }
        if (typeof syncWorkloadAgeTicker === "function") {
          syncWorkloadAgeTicker();
        }

        if (viewOptions.focusTab) {
          const targetBtn = showReport ? scaffold.reportViewBtn : scaffold.historyViewBtn;
          if (typeof targetBtn.focus === "function") {
            targetBtn.focus();
          }
        }
      };

      reportViewBtn.addEventListener("click", () => {
        applyAgentView("report");
      });
      historyViewBtn.addEventListener("click", () => {
        applyAgentView("history");
      });

      const switchButtons = [
        { btn: reportViewBtn, view: "report" },
        { btn: historyViewBtn, view: "history" },
      ];
      switchButtons.forEach((entry, idx) => {
        entry.btn.addEventListener("keydown", (event) => {
          if (!event) {
            return;
          }
          let nextIdx = null;
          if (event.key === "ArrowRight") {
            nextIdx = (idx + 1) % switchButtons.length;
          } else if (event.key === "ArrowLeft") {
            nextIdx = (idx - 1 + switchButtons.length) % switchButtons.length;
          } else if (event.key === "Home") {
            nextIdx = 0;
          } else if (event.key === "End") {
            nextIdx = switchButtons.length - 1;
          }
          if (nextIdx !== null) {
            if (typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            applyAgentView(switchButtons[nextIdx].view, { focusTab: true });
          }
        });
      });
    }

    return {
      scaffold,
      subviewBar,
      artifactPanel,
      artifactHeader,
      artifactBody,
      activityPanel,
      activityHeader,
      activityBody,
      workloadsSub,
      workloadsSubMeta,
      agentFreezeBtn,
      agentClearBtn,
      agentWlList,
      historySub,
    };
  }
