  function renderAgentView(agent, options) {
    const container = els.agentContainers[agent.role];
    if (!container) {
      return;
    }

    const resetPreviewScroll = Boolean(options && options.resetPreviewScroll);
    if (state.latestAgentByRole) {
      state.latestAgentByRole[agent.role] = agent;
    }

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
            if (!target) {
              return;
            }
            if (typeof target.replaceChildren === "function") {
              target.replaceChildren(...nodes);
            } else {
              clearNode(target);
              for (const child of nodes) {
                if (child !== null && child !== undefined) {
                  const tag =
                    typeof child.tagName === "string" ? child.tagName.toUpperCase() : "";
                  if (
                    (child.nodeType === 11 ||
                      tag === "FRAGMENT" ||
                      tag === "#FRAGMENT" ||
                      tag === "#FRAG") &&
                    Array.isArray(child.children)
                  ) {
                    for (const kid of child.children.slice()) {
                      target.appendChild(kid);
                    }
                  } else {
                    target.appendChild(child);
                  }
                }
              }
            }
          };

    const findDirectChildByClass = (parent, className) => {
      if (!parent) {
        return null;
      }
      const list = parent.children || parent.childNodes || [];
      for (let i = 0; i < list.length; i += 1) {
        const child = list[i];
        if (child && child.classList && child.classList.contains(className)) {
          return child;
        }
      }
      return null;
    };

    const computePreviewFp = (artifact, mode) => {
      if (typeof buildArtifactPreviewFingerprint === "function") {
        return buildArtifactPreviewFingerprint(artifact, mode);
      }
      if (!artifact) {
        return "empty";
      }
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
    };

    const existingSummaryPanel = findDirectChildByClass(container, "agent-summary-panel");
    const existingSubviewBar = findDirectChildByClass(container, "agent-subview-bar");
    const existingArtifactPanel = findDirectChildByClass(container, "agent-artifact-panel");
    const existingActivityPanel = findDirectChildByClass(container, "agent-activity-panel");
    const hasLiveScaffold = Boolean(
      existingSummaryPanel &&
        existingSubviewBar &&
        existingArtifactPanel &&
        existingActivityPanel &&
        container._agentScaffold
    );

    const existingArtifactHeader = existingArtifactPanel
      ? findDirectChildByClass(existingArtifactPanel, "panel-header")
      : null;
    const existingArtifactBody = existingArtifactPanel
      ? findDirectChildByClass(existingArtifactPanel, "panel-body")
      : null;

    let existingPreview = existingArtifactBody
      ? findDirectChildByClass(existingArtifactBody, "artifact-preview")
      : null;
    if (!existingPreview && typeof container.querySelector === "function") {
      existingPreview = container.querySelector(".artifact-preview");
    }

    let prevPreviewState = null;
    if (existingPreview) {
      prevPreviewState = {
        project:
          typeof existingPreview.getAttribute === "function"
            ? existingPreview.getAttribute("data-artifact-project") || ""
            : "",
        mode:
          typeof existingPreview.getAttribute === "function"
            ? existingPreview.getAttribute("data-preview-mode") || ""
            : "",
        scrollTop:
          typeof existingPreview.scrollTop === "number" &&
          Number.isFinite(existingPreview.scrollTop)
            ? existingPreview.scrollTop
            : 0,
        scrollLeft:
          typeof existingPreview.scrollLeft === "number" &&
          Number.isFinite(existingPreview.scrollLeft)
            ? existingPreview.scrollLeft
            : 0,
      };
    }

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
        prevActivityTableScrollTop =
          typeof existingTableScroll.scrollTop === "number" &&
          Number.isFinite(existingTableScroll.scrollTop)
            ? existingTableScroll.scrollTop
            : 0;
        prevActivityTableScrollLeft =
          typeof existingTableScroll.scrollLeft === "number" &&
          Number.isFinite(existingTableScroll.scrollLeft)
            ? existingTableScroll.scrollLeft
            : 0;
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
        prevActivityWorkloadsScrollLeft =
          typeof existingWorkloadsList.scrollLeft === "number" &&
          Number.isFinite(existingWorkloadsList.scrollLeft)
            ? existingWorkloadsList.scrollLeft
            : 0;
      }
    }

    if (state.workloadLatestAgentPayloads) {
      state.workloadLatestAgentPayloads[agent.role] = agent;
    }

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
    const activeView = getAgentActiveView(agent.role);
    const isReportView = activeView === "report";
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
    const reportTabId = `agent-${roleKey}-tab-report`;
    const historyTabId = `agent-${roleKey}-tab-history`;
    const reportPanelId = `agent-${roleKey}-panel-report`;
    const historyPanelId = `agent-${roleKey}-panel-history`;

    // Window 1: Agent Summary & Latest Activity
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

    const activeCrews = Array.isArray(agent.active_crews)
      ? agent.active_crews.filter(
          (item) =>
            item &&
            typeof item === "object" &&
            typeof item.ticket_key === "string" &&
            item.ticket_key.trim().length > 0
        )
      : [];

    const headerBadges = el("div", "workspace-badges agent-summary-status");
    if (agent.is_running) {
      if (activeCrews.length >= 2) {
        const liveContextEl = el("span", "agent-live-context mono");
        const crewSegments = activeCrews
          .map((crew) => {
            let stageToken = "";
            const stageUpper =
              typeof crew.stage === "string" ? crew.stage.trim().toUpperCase() : "";
            if (crew.cycle !== null && crew.cycle !== undefined) {
              stageToken = `C${crew.cycle}`;
            } else if (stageUpper === "RESEARCH") {
              stageToken = "Research";
            } else if (stageUpper === "BOSS-PLAN") {
              stageToken = "Plan";
            } else if (stageUpper === "BOSS-SHIP") {
              stageToken = "Ship";
            } else if (stageUpper === "UI-DESIGNER") {
              stageToken = "Design";
            } else if (crew.stage) {
              stageToken = String(crew.stage).trim();
            }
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
      if (badgeMeta.title) {
        setCustomTooltip(liveBadge, badgeMeta.title);
      }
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
    summaryHeader.appendChild(headerBadges);

    const summaryBody = el("div", "panel-body agent-summary-body");

    const workloadCountLabel =
      activeCount > 0 ? `${activeCount} active workload${activeCount === 1 ? "" : "s"}` : "";
    let successRateSub = "No active workloads";
    if (agent.is_running) {
      if (activeCrews.length >= 2) {
        const crewsLabel = `${activeCrews.length} active crews`;
        successRateSub = workloadCountLabel
          ? `${crewsLabel} · ${workloadCountLabel}`
          : crewsLabel;
      } else if (agent.active_stage && workloadCountLabel) {
        successRateSub = `${agent.active_stage} · ${workloadCountLabel}`;
      } else if (workloadCountLabel) {
        successRateSub = workloadCountLabel;
      } else if (agent.active_stage) {
        successRateSub = `Active · ${agent.active_stage}`;
      } else {
        successRateSub = "Active";
      }
    } else if (workloadCountLabel) {
      successRateSub = workloadCountLabel;
    }

    const projectCounts = Object.create(null);
    let lastPassRun = null;
    let lastFailRun = null;
    for (const runItem of historyRuns) {
      if (runItem && runItem.project) {
        projectCounts[runItem.project] = (projectCounts[runItem.project] || 0) + 1;
      }
      const stLower = String((runItem && runItem.status) || "").trim().toLowerCase();
      if (!lastPassRun && (stLower === "ok" || stLower === "pass")) {
        lastPassRun = runItem;
      }
      if (!lastFailRun && (stLower === "fail" || stLower === "error" || stLower === "failed")) {
        lastFailRun = runItem;
      }
    }
    const topProjectsSummary = Object.entries(projectCounts)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([proj, cnt]) => `${proj} (${cnt})`)
      .join(", ");
    const latestRunTs = resolvedLatestRun && resolvedLatestRun.ts ? formatTimestamp(resolvedLatestRun.ts) : "";
    const totalRunsTipParts = [];
    if (topProjectsSummary) {
      totalRunsTipParts.push(`By project: ${topProjectsSummary}`);
    }
    if (latestRunTs) {
      totalRunsTipParts.push(`Latest run: ${latestRunTs}`);
    }
    if (agent.other_count > 0) {
      totalRunsTipParts.push(`Other statuses: ${agent.other_count}`);
    }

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
        sub: successRateSub,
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
    summaryBody.appendChild(kpiStrip);

    if (activeCrews.length > 0 && typeof buildAgentRunningStrip === "function") {
      summaryBody.appendChild(buildAgentRunningStrip(agent, activeCrews));
    }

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
    summaryBody.appendChild(latestBox);
    if (typeof document.createDocumentFragment === "function") {
      const summaryFrag = document.createDocumentFragment();
      summaryFrag.appendChild(summaryHeader);
      summaryFrag.appendChild(summaryBody);
      swapChildren(summaryPanel, summaryFrag);
    } else {
      swapChildren(summaryPanel, summaryHeader, summaryBody);
    }

    // @include js/agent-view/01-scaffold.js
    // @include js/agent-view/02-artifacts.js
    // @include js/agent-view/03-history.js
