  function swapAgentViewChildren(target, ...nodes) {
    if (typeof replaceNodeChildren === "function") {
      replaceNodeChildren(target, ...nodes);
      return;
    }
    if (!target) return;
    if (typeof target.replaceChildren === "function") {
      target.replaceChildren(...nodes);
      return;
    }
    clearNode(target);
    for (const child of nodes) {
      if (child === null || child === undefined) continue;
      const tag = typeof child.tagName === "string" ? child.tagName.toUpperCase() : "";
      if (
        (child.nodeType === 11 || tag === "FRAGMENT" || tag === "#FRAGMENT" || tag === "#FRAG") &&
        Array.isArray(child.children)
      ) {
        for (const kid of child.children.slice()) target.appendChild(kid);
      } else {
        target.appendChild(child);
      }
    }
  }

  function findAgentViewChildByClass(parent, className) {
    if (!parent) return null;
    const list = parent.children || parent.childNodes || [];
    for (let i = 0; i < list.length; i += 1) {
      const child = list[i];
      if (child && child.classList && child.classList.contains(className)) return child;
    }
    return null;
  }

  function computeAgentPreviewFingerprint(artifact, mode) {
    if (typeof buildArtifactPreviewFingerprint === "function") {
      return buildArtifactPreviewFingerprint(artifact, mode);
    }
    if (!artifact) return "empty";
    return [
      artifact.project || "",
      mode === "raw" ? "raw" : "rendered",
      artifact.updated_at || "",
      artifact.error || "",
      artifact.truncated ? "1" : "0",
      artifact.relative_path || "",
      artifact.line_count ?? "",
      artifact.size_bytes ?? "",
      artifact.preview || "",
    ].join("\u0000");
  }

  function captureAgentViewScrollState(
    container,
    agent,
    existingActivityPanel,
    existingArtifactBody
  ) {
    const readScroll = (node, prop) =>
      node && typeof node[prop] === "number" && Number.isFinite(node[prop]) ? node[prop] : 0;
    const readAttr = (node, attr) =>
      node && typeof node.getAttribute === "function" ? node.getAttribute(attr) || "" : "";

    let existingPreview = existingArtifactBody
      ? findAgentViewChildByClass(existingArtifactBody, "artifact-preview")
      : null;
    if (!existingPreview && typeof container.querySelector === "function") {
      existingPreview = container.querySelector(".artifact-preview");
    }

    const prevPreviewState = existingPreview
      ? {
          project: readAttr(existingPreview, "data-artifact-project"),
          mode: readAttr(existingPreview, "data-preview-mode"),
          scrollTop: readScroll(existingPreview, "scrollTop"),
          scrollLeft: readScroll(existingPreview, "scrollLeft"),
        }
      : null;

    let prevActivityTableScrollTop = 0;
    let prevActivityTableScrollLeft = 0;
    let prevActivityWorkloadsScrollTop =
      state.workloadScrollTop &&
      typeof state.workloadScrollTop[agent.role] === "number" &&
      Number.isFinite(state.workloadScrollTop[agent.role])
        ? state.workloadScrollTop[agent.role]
        : 0;
    let prevActivityWorkloadsScrollLeft = 0;
    if (existingActivityPanel && typeof existingActivityPanel.querySelector === "function") {
      const existingTableScroll = existingActivityPanel.querySelector(".table-scroll");
      if (existingTableScroll) {
        prevActivityTableScrollTop = readScroll(existingTableScroll, "scrollTop");
        prevActivityTableScrollLeft = readScroll(existingTableScroll, "scrollLeft");
      }
      const existingWorkloadsList =
        existingActivityPanel.querySelector(".agent-workloads-list") ||
        existingActivityPanel.querySelector(".workloads-list");
      if (existingWorkloadsList) {
        const agentTabPanel = els.tabPanels && els.tabPanels[agent.role];
        const isAgentTabVisible =
          state.activeTab === agent.role && (!agentTabPanel || !agentTabPanel.hidden);
        const wasActivityVisible = isAgentTabVisible && !existingActivityPanel.hidden;
        if (
          typeof existingWorkloadsList.scrollTop === "number" &&
          Number.isFinite(existingWorkloadsList.scrollTop) &&
          (wasActivityVisible || existingWorkloadsList.scrollTop > 0)
        ) {
          prevActivityWorkloadsScrollTop = existingWorkloadsList.scrollTop;
          if (state.workloadScrollTop) {
            state.workloadScrollTop[agent.role] = prevActivityWorkloadsScrollTop;
          }
        }
        prevActivityWorkloadsScrollLeft = readScroll(existingWorkloadsList, "scrollLeft");
      }
    }

    return {
      prevPreviewState,
      prevActivityTableScrollTop,
      prevActivityTableScrollLeft,
      prevActivityWorkloadsScrollTop,
      prevActivityWorkloadsScrollLeft,
    };
  }

  function buildAgentSummaryStatusBadges(
    agent,
    activeCrews,
    activeCount,
    badgeMeta,
    resolvedIdleStatus
  ) {
    const headerBadges = el("div", "workspace-badges agent-summary-status");
    const stageTokenMap = {
      RESEARCH: "Research",
      "BOSS-PLAN": "Plan",
      "BOSS-SHIP": "Ship",
      "UI-DESIGNER": "Design",
    };
    if (agent.is_running) {
      if (activeCrews.length >= 2) {
        const liveContextEl = el("span", "agent-live-context mono");
        const crewSegments = activeCrews
          .map((crew) => {
            const stageUpper =
              typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
            const stageToken =
              crew.cycle !== null && crew.cycle !== undefined
                ? `C${crew.cycle}`
                : stageTokenMap[stageUpper] || (crew.stage ? String(crew.stage).trim() : "");
            return [
              crew.crew_id && String(crew.crew_id).trim(),
              String(crew.ticket_key).trim(),
              stageToken,
            ]
              .filter(Boolean)
              .join(" · ");
          })
          .filter(Boolean);
        if (activeCount > 0) {
          crewSegments.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
        }
        crewSegments.forEach((seg, idx) => {
          if (idx > 0) {
            const sep = el("span", "agent-live-context-sep", "|");
            sep.setAttribute("aria-hidden", "true");
            liveContextEl.appendChild(sep);
          }
          liveContextEl.appendChild(el("span", "agent-live-context-item", seg));
        });
        if (crewSegments.length > 0) {
          if (typeof setCustomTooltip === "function") {
            const fullCrewCtx = crewSegments.join(" | ");
            setCustomTooltip(
              liveContextEl,
              fullCrewCtx.length > 160 ? `${fullCrewCtx.slice(0, 159)}…` : fullCrewCtx
            );
          }
          headerBadges.appendChild(liveContextEl);
        }
      } else {
        const liveContextText = formatAgentLiveContext(agent, activeCount);
        if (liveContextText) {
          const liveContextEl = el("span", "agent-live-context mono", liveContextText);
          if (typeof setCustomTooltip === "function") {
            setCustomTooltip(
              liveContextEl,
              liveContextText.length > 160 ? `${liveContextText.slice(0, 159)}…` : liveContextText
            );
          }
          headerBadges.appendChild(liveContextEl);
        }
      }
      const liveBadge = el("span", "badge badge-info is-live-running", badgeMeta.label);
      if (badgeMeta.title) setCustomTooltip(liveBadge, badgeMeta.title);
      headerBadges.appendChild(liveBadge);
    } else if (resolvedIdleStatus) {
      headerBadges.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(resolvedIdleStatus)}`,
          String(resolvedIdleStatus).toUpperCase()
        )
      );
    } else {
      headerBadges.appendChild(el("span", "badge badge-neutral", "Idle"));
    }
    return headerBadges;
  }

  function _resolveSuccessRateSublabel(agent, activeCrews, activeCount) {
    const workloadCountLabel =
      activeCount > 0 ? `${activeCount} active workload${activeCount === 1 ? "" : "s"}` : "";
    if (!agent.is_running) return workloadCountLabel || "No active workloads";
    if (activeCrews.length >= 2) {
      const crewsLabel = `${activeCrews.length} active crews`;
      return workloadCountLabel ? `${crewsLabel} · ${workloadCountLabel}` : crewsLabel;
    }
    if (agent.active_stage && workloadCountLabel) {
      return `${agent.active_stage} · ${workloadCountLabel}`;
    }
    if (workloadCountLabel) return workloadCountLabel;
    if (agent.active_stage) return `Active · ${agent.active_stage}`;
    return "Active";
  }

  function buildAgentSummaryMetrics(agent, historyRuns, resolvedLatestRun, activeCrews, activeCount) {
    const projectCounts = Object.create(null);
    let lastPassRun = null;
    let lastFailRun = null;
    for (const runItem of historyRuns) {
      if (runItem && runItem.project) {
        projectCounts[runItem.project] = (projectCounts[runItem.project] || 0) + 1;
      }
      const stLower = String((runItem && runItem.status) || "").trim().toLowerCase();
      if (!lastPassRun && (stLower === "ok" || stLower === "pass")) lastPassRun = runItem;
      if (!lastFailRun && (stLower === "fail" || stLower === "error" || stLower === "failed")) {
        lastFailRun = runItem;
      }
    }
    const topProjectsSummary = Object.entries(projectCounts)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([proj, cnt]) => `${proj} (${cnt})`)
      .join(", ");
    const latestRunTs =
      resolvedLatestRun && resolvedLatestRun.ts ? formatTimestamp(resolvedLatestRun.ts) : "";
    const totalRunsTipParts = [];
    if (topProjectsSummary) totalRunsTipParts.push(`By project: ${topProjectsSummary}`);
    if (latestRunTs) totalRunsTipParts.push(`Latest run: ${latestRunTs}`);
    if (agent.other_count > 0) totalRunsTipParts.push(`Other statuses: ${agent.other_count}`);

    const okPassTotal = agent.ok_count + agent.pass_count;
    const okPassTipParts = [`OK: ${agent.ok_count} · Pass: ${agent.pass_count}`];
    if (lastPassRun) {
      okPassTipParts.push(
        `Last pass: ${lastPassRun.project || "—"} · ${formatTimestamp(lastPassRun.ts)}`
      );
    }

    const failTipParts = [];
    if (agent.fail_count > 0 && lastFailRun) {
      failTipParts.push(
        `Last fail: ${lastFailRun.project || "—"} · ${formatTimestamp(lastFailRun.ts)}`
      );
      if (lastFailRun.notes) {
        const cleanNote = String(lastFailRun.notes).replace(/\s+/g, " ").trim();
        failTipParts.push(cleanNote.length > 90 ? `${cleanNote.slice(0, 89)}…` : cleanNote);
      }
    } else if (agent.fail_count === 0) {
      failTipParts.push("No failed or error runs recorded");
    }

    const successTipParts = [
      agent.total_runs > 0
        ? `${okPassTotal}/${agent.total_runs} passed (${agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A"})`
        : "No telemetry runs recorded yet",
    ];
    if (activeCrews.length > 0) {
      successTipParts.push(
        `Live: ${activeCrews.map((c) => `${c.crew_id || "Crew"} · ${c.ticket_key}`).join(", ")}`
      );
    } else if (activeCount > 0) {
      successTipParts.push(`${activeCount} active workload${activeCount === 1 ? "" : "s"}`);
    }

    const kpiStrip = el("div", "kpi-strip");
    const kpis = [
      {
        label: "Total Runs",
        value: String(agent.total_runs),
        sub: "Recorded telemetry runs",
        tooltip: totalRunsTipParts.join("\n") || `${agent.total_runs} recorded telemetry runs`,
      },
      {
        label: "OK / Pass",
        value: String(okPassTotal),
        sub: `OK: ${agent.ok_count} · Pass: ${agent.pass_count}`,
        tooltip: okPassTipParts.join("\n"),
      },
      {
        label: "Fail",
        value: String(agent.fail_count),
        sub: "Failed / error runs",
        tooltip: failTipParts.join("\n") || `${agent.fail_count} failed / error runs`,
      },
      {
        label: "Success Rate",
        value:
          agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A",
        sub: _resolveSuccessRateSublabel(agent, activeCrews, activeCount),
        tooltip: successTipParts.join("\n"),
      },
    ];

    for (const kpi of kpis) {
      const card = el("div", "kpi-card");
      card.tabIndex = 0;
      if (kpi.tooltip && typeof setCustomTooltip === "function") {
        setCustomTooltip(card, kpi.tooltip, `${kpi.label}: ${kpi.value}`);
      }
      card.appendChild(el("span", "kpi-label", kpi.label));
      card.appendChild(el("span", "kpi-value mono", kpi.value));
      card.appendChild(el("span", "kpi-sub", kpi.sub));
      kpiStrip.appendChild(card);
    }
    return kpiStrip;
  }

  function buildAgentLatestActivityBox(agent, resolvedLatestRun, isReportView) {
    const latestBox = el("div", `agent-latest-box${isReportView ? "" : " hidden"}`);
    latestBox.hidden = !isReportView;
    const latestHeader = el("div", "agent-latest-header");
    latestHeader.appendChild(el("span", "agent-latest-title", "Latest Activity"));

    if (resolvedLatestRun) {
      const latestCrewLabel =
        typeof resolvedLatestRun.crew === "string" ? resolvedLatestRun.crew.trim() : "";
      const latestMetaText = [
        formatTimestamp(resolvedLatestRun.ts),
        resolvedLatestRun.project,
        latestCrewLabel,
        String(resolvedLatestRun.status || "").toUpperCase(),
      ]
        .filter(Boolean)
        .join(" · ");
      latestHeader.appendChild(el("span", "panel-meta mono", latestMetaText));
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        createClampableNote({
          text: resolvedLatestRun.notes,
          fallback: "No notes recorded for this run.",
          clampLines: NOTE_CLAMP_1_LINES,
          maxChars: NOTE_CLAMP_1_CHARS,
          key: buildRunNoteKey(`agent-latest:${agent.role}`, resolvedLatestRun, 0),
          textClass: "agent-latest-notes note-text",
          noteIdPrefix: `ag-latest-${agent.role}`,
          project: resolvedLatestRun.project || "",
        })
      );
    } else {
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        el(
          "p",
          "agent-latest-notes note-text is-fallback",
          `No ${agent.label} runs recorded in runs.jsonl yet.`
        )
      );
    }
    return latestBox;
  }

  function renderAgentSummaryPanel(ctx) {
    const {
      agent, hasLiveScaffold, existingSummaryPanel, badgeMeta, historyRuns,
      resolvedLatestRun, resolvedIdleStatus, isReportView, activeCount, activeCrews,
    } = ctx;

    const summaryPanel = hasLiveScaffold
      ? existingSummaryPanel
      : el("section", "panel agent-summary-panel");
    const summaryHeader = el("div", "panel-header");
    const titleWrap = el("div", "panel-title-wrap");
    titleWrap.appendChild(el("h2", "panel-title", `${agent.label} Agent`));
    titleWrap.appendChild(
      el(
        "span",
        "panel-meta mono",
        agent.description
          ? `${agent.artifact_filename} · ${agent.description}`
          : agent.artifact_filename
      )
    );
    summaryHeader.appendChild(titleWrap);
    summaryHeader.appendChild(
      buildAgentSummaryStatusBadges(agent, activeCrews, activeCount, badgeMeta, resolvedIdleStatus)
    );

    const summaryBody = el("div", "panel-body agent-summary-body");
    summaryBody.appendChild(
      buildAgentSummaryMetrics(agent, historyRuns, resolvedLatestRun, activeCrews, activeCount)
    );
    if (activeCrews.length > 0 && typeof buildAgentRunningStrip === "function") {
      summaryBody.appendChild(buildAgentRunningStrip(agent, activeCrews));
    }
    const latestBox = buildAgentLatestActivityBox(agent, resolvedLatestRun, isReportView);
    summaryBody.appendChild(latestBox);

    if (typeof document.createDocumentFragment === "function") {
      const summaryFrag = document.createDocumentFragment();
      summaryFrag.appendChild(summaryHeader);
      summaryFrag.appendChild(summaryBody);
      swapAgentViewChildren(summaryPanel, summaryFrag);
    } else {
      swapAgentViewChildren(summaryPanel, summaryHeader, summaryBody);
    }
    return { summaryPanel, latestBox };
  }

  function renderAgentView(agent, options) {
    const container = els.agentContainers[agent.role];
    if (!container) return;

    const resetPreviewScroll = Boolean(options && options.resetPreviewScroll);
    if (state.latestAgentByRole) state.latestAgentByRole[agent.role] = agent;
    if (state.workloadLatestAgentPayloads) state.workloadLatestAgentPayloads[agent.role] = agent;

    const existingSummaryPanel = findAgentViewChildByClass(container, "agent-summary-panel");
    const existingSubviewBar = findAgentViewChildByClass(container, "agent-subview-bar");
    const existingArtifactPanel = findAgentViewChildByClass(container, "agent-artifact-panel");
    const existingActivityPanel = findAgentViewChildByClass(container, "agent-activity-panel");
    const hasLiveScaffold = Boolean(
      existingSummaryPanel &&
        existingSubviewBar &&
        existingArtifactPanel &&
        existingActivityPanel &&
        container._agentScaffold
    );

    const existingArtifactHeader = existingArtifactPanel
      ? findAgentViewChildByClass(existingArtifactPanel, "panel-header")
      : null;
    const existingArtifactBody = existingArtifactPanel
      ? findAgentViewChildByClass(existingArtifactPanel, "panel-body")
      : null;

    const prevScroll = captureAgentViewScrollState(
      container,
      agent,
      existingActivityPanel,
      existingArtifactBody
    );

    const tabBadge = els.tabStatusBadges[agent.role];
    const badgeMeta = agentStatusBadgeMeta(agent);
    if (tabBadge) {
      tabBadge.textContent = badgeMeta.label;
      tabBadge.className = `badge badge-${badgeMeta.variant} tab-badge${badgeMeta.isLive ? " is-live-running" : ""}`;
      setCustomTooltip(tabBadge, badgeMeta.title || null);
    }

    if (agent.role === "boss" && els.bossAgentDetailsMeta) {
      const ratePart =
        agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A";
      els.bossAgentDetailsMeta.textContent = `${agent.total_runs} runs · ${ratePart} · ${agent.artifact_filename}`;
    }

    const allRuns = Array.isArray(agent.runs) ? agent.runs.filter(Boolean) : [];
    const historyRuns =
      allRuns.length > 0
        ? allRuns
        : agent.latest_run && typeof agent.latest_run === "object"
          ? [agent.latest_run]
          : [];
    const resolvedLatestRun =
      agent.latest_run && typeof agent.latest_run === "object"
        ? agent.latest_run
        : historyRuns[0] || null;
    const resolvedIdleStatus =
      agent.latest_status || (historyRuns[0] ? historyRuns[0].status : null);
    const isReportView = getAgentActiveView(agent.role) === "report";
    const activeProcesses = Array.isArray(agent.active_processes) ? agent.active_processes : [];
    const activeContainers = Array.isArray(agent.active_containers) ? agent.active_containers : [];
    const activeWorkloads = [
      ...activeProcesses.map((proc) => ({ kind: "process", data: proc })),
      ...activeContainers.map((containerItem) => ({ kind: "container", data: containerItem })),
    ];
    const activeCount = activeWorkloads.length;
    const runCount = Number.isFinite(agent.total_runs) ? agent.total_runs : historyRuns.length;
    const reportLabel = getAgentReportLabel(agent);
    const roleKey = String(agent.role || "agent");
    const activeCrews = Array.isArray(agent.active_crews)
      ? agent.active_crews.filter(
          (item) =>
            item &&
            typeof item === "object" &&
            typeof item.ticket_key === "string" &&
            item.ticket_key.trim().length > 0
        )
      : [];

    const { summaryPanel, latestBox } = renderAgentSummaryPanel({
      agent, hasLiveScaffold, existingSummaryPanel, badgeMeta, historyRuns,
      resolvedLatestRun, resolvedIdleStatus, isReportView, activeCount, activeCrews,
    });

    const scaffoldRefs = ensureAgentViewScaffold(container, agent, {
      hasLiveScaffold, existingSubviewBar, existingArtifactPanel, existingArtifactHeader,
      existingArtifactBody, existingActivityPanel, latestBox, isReportView, reportLabel,
      runCount,
      reportTabId: `agent-${roleKey}-tab-report`,
      historyTabId: `agent-${roleKey}-tab-history`,
      reportPanelId: `agent-${roleKey}-panel-report`,
      historyPanelId: `agent-${roleKey}-panel-history`,
    });

    const artifactResult = renderAgentArtifactsPanel({
      agent, hasLiveScaffold, resetPreviewScroll,
      scaffold: scaffoldRefs.scaffold,
      artifactHeader: scaffoldRefs.artifactHeader,
      artifactBody: scaffoldRefs.artifactBody,
      swapChildren: swapAgentViewChildren,
      findDirectChildByClass: findAgentViewChildByClass,
      computePreviewFp: computeAgentPreviewFingerprint,
    });

    renderAgentActivityAndHistory({
      ...scaffoldRefs,
      ...artifactResult,
      container, agent, hasLiveScaffold, summaryPanel, historyRuns, runCount,
      activeWorkloads, activeCount, activeCrews, resetPreviewScroll, prevScroll,
      swapChildren: swapAgentViewChildren,
    });
  }
