  function buildAgentActivityHeader(agent, historyRuns, runCount, activeCount, activeCrews) {
    const activityTitleWrap = el("div", "panel-title-wrap");
    activityTitleWrap.appendChild(el("h3", "panel-title", "Process & Run History"));
    activityTitleWrap.appendChild(
      el("span", "panel-meta mono", `${historyRuns.length} of ${runCount} runs`)
    );
    let activityStatusNode;
    if (agent.is_running && activeCount > 0) {
      activityStatusNode = el("span", "badge badge-info", `${activeCount} Active`);
    } else if (agent.is_running && activeCrews.length >= 2) {
      activityStatusNode = el("span", "panel-meta mono", `${activeCrews.length} active crews`);
    } else if (agent.is_running) {
      activityStatusNode = el(
        "span",
        "panel-meta mono",
        agent.active_stage ? `Active · ${agent.active_stage}` : "Active"
      );
    } else {
      activityStatusNode = el("span", "panel-meta mono", "Idle");
    }
    return { activityTitleWrap, activityStatusNode };
  }

  function formatAgentWorkloadsIdleMessage(agent, activeCrews) {
    const artifactRef = agent.artifact_filename || "artifact";
    if (agent.is_running && activeCrews.length >= 2) {
      const multiCtx = activeCrews
        .map((crew) =>
          [
            crew.crew_id && String(crew.crew_id).trim(),
            String(crew.ticket_key).trim(),
            crew.stage && String(crew.stage).trim(),
          ]
            .filter(Boolean)
            .join(" · ")
        )
        .filter(Boolean)
        .join(" | ");
      return `Active in ${activeCrews.length} crews (${multiCtx}) — no child workloads running`;
    }
    const soleCrew = activeCrews.length === 1 ? activeCrews[0] : null;
    const activeCtx = soleCrew
      ? [
          soleCrew.crew_id && String(soleCrew.crew_id).trim(),
          String(soleCrew.ticket_key).trim(),
          soleCrew.stage || agent.active_stage,
        ]
          .filter(Boolean)
          .join(" · ")
      : [agent.active_ticket_key, agent.active_stage].filter(Boolean).join(" · ");
    if (agent.is_running && activeCtx) {
      return `Active in crew (${activeCtx}) — no child workloads running`;
    }
    if (agent.workload_categories && agent.workload_categories.length > 0) {
      return `Idle — no active ${agent.workload_categories.join(" / ")} workloads`;
    }
    if (agent.role === "ui-designer") {
      return `Idle — design runs tracked via telemetry and ${artifactRef}`;
    }
    if (agent.role === "boss") {
      return `Idle — orchestration runs tracked via telemetry and ${artifactRef}`;
    }
    return `Idle — runs tracked via telemetry and ${artifactRef}`;
  }

  function syncAgentWorkloadsSection(opts) {
    const {
      agent, activeWorkloads, activeCrews, workloadsSubMeta,
      agentFreezeBtn, agentClearBtn, agentWlList, scaffold, swapChildren,
    } = opts;
    const expectedText =
      agent.workload_categories && agent.workload_categories.length > 0
        ? `Monitors: ${agent.workload_categories.join(", ")}`
        : agent.role === "ui-designer"
          ? "Design role"
          : agent.role === "boss"
            ? "Orchestrator role"
            : `${agent.label || "Agent"} role`;
    if (workloadsSubMeta && workloadsSubMeta.textContent !== expectedText) {
      workloadsSubMeta.textContent = expectedText;
    }

    const idleMsg = formatAgentWorkloadsIdleMessage(agent, activeCrews);
    agentWlList.setAttribute("data-idle-message", idleMsg);
    const isAgentWorkloadsFrozen = Boolean(state.workloadFrozen && state.workloadFrozen[agent.role]);
    const preserveFrozenWorkloadsDom = Boolean(
      isAgentWorkloadsFrozen && scaffold && scaffold.workloadsInitialized
    );

    if (
      typeof syncWorkloadBuffer === "function" &&
      typeof getDisplayedWorkloadSnapshot === "function" &&
      typeof renderWorkloadEntriesIntoViewport === "function" &&
      typeof syncWorkloadControlButtons === "function"
    ) {
      const nowMs = Date.now();
      syncWorkloadBuffer(agent.role, activeWorkloads, nowMs);
      const wlSnap = getDisplayedWorkloadSnapshot(agent.role, nowMs);
      if (!preserveFrozenWorkloadsDom) {
        renderWorkloadEntriesIntoViewport(agentWlList, wlSnap.entries, {
          scope: agent.role, isFrozen: wlSnap.isFrozen, nowMs: wlSnap.nowMs, idleMessage: idleMsg,
        });
      }
      syncWorkloadControlButtons(
        agentFreezeBtn,
        agentClearBtn,
        agentWlList,
        wlSnap.isFrozen,
        typeof hasExitedWorkloadEntries === "function"
          ? hasExitedWorkloadEntries(wlSnap.entries)
          : false
      );
      if (scaffold) scaffold.workloadsInitialized = true;
      if (typeof syncWorkloadAgeTicker === "function") syncWorkloadAgeTicker();
    } else if (!preserveFrozenWorkloadsDom) {
      if (activeWorkloads.length === 0) {
        swapChildren(agentWlList, el("div", "workload-idle-strip", idleMsg));
      } else {
        const wlNodes = activeWorkloads.map((item) =>
          item.kind === "process"
            ? createWorkloadProcessItem(item.data)
            : createWorkloadContainerItem(item.data)
        );
        swapChildren(agentWlList, ...wlNodes);
      }
      if (scaffold) scaffold.workloadsInitialized = true;
    }
    return { preserveFrozenWorkloadsDom };
  }

  function _buildAgentHistoryRow(agent, run, rowIdx, seenSignatures) {
    const isLatestRow = rowIdx === 0;
    const row = el("tr", isLatestRow ? "run-row-latest" : "");
    if (isLatestRow) {
      row.setAttribute("data-latest-run", "true");
      const tsCell = el("td", "cell-ts mono");
      tsCell.appendChild(document.createTextNode(formatTimestamp(run.ts)));
      tsCell.appendChild(el("span", "run-latest-tag mono", "Latest"));
      row.appendChild(tsCell);
    } else {
      row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
    }
    const crewLabel = typeof run.crew === "string" ? run.crew.trim() : "";
    if (crewLabel) {
      const projectCell = el("td", "cell-project mono");
      projectCell.appendChild(document.createTextNode(run.project || "—"));
      const crewTag = el("span", "run-crew-tag mono", crewLabel);
      crewTag.setAttribute("data-crew-label", "true");
      projectCell.appendChild(crewTag);
      row.appendChild(projectCell);
    } else {
      row.appendChild(el("td", "cell-project mono", run.project || "—"));
    }

    const statusCell = el("td");
    statusCell.appendChild(
      el(
        "span",
        `badge badge-${runStatusBadgeVariant(run.status)}`,
        run.status ? String(run.status).toUpperCase() : "—"
      )
    );
    row.appendChild(statusCell);

    const dupIdx = nextDuplicateIndex(seenSignatures, buildRunSignature(run));
    const notesCell = el("td", "cell-notes");
    notesCell.appendChild(
      createClampableNote({
        text: run.notes,
        fallback: "—",
        clampLines: NOTE_CLAMP_2_LINES,
        maxChars: NOTE_CLAMP_2_CHARS,
        key: buildRunNoteKey(`agent-run:${agent.role}`, run, dupIdx),
        noteIdPrefix: `ag-run-${agent.role}`,
        activityRow: true,
        project: run.project || "",
      })
    );
    row.appendChild(notesCell);
    return row;
  }

  function buildAgentHistoryTable(agent, historyRuns, visibleHistoryRuns) {
    const tableScroll = el("div", "table-scroll");
    const table = el("table", "data-table");
    table.setAttribute("aria-label", `${agent.label} run history`);

    const thead = el("thead");
    const headRow = el("tr");
    for (const heading of ["Timestamp", "Project", "Status", "Notes"]) {
      const th = el("th", "", heading);
      th.scope = "col";
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    if (historyRuns.length === 0) {
      const emptyRow = el("tr");
      const emptyCell = el("td", "table-empty", `No ${agent.label} runs recorded yet.`);
      emptyCell.colSpan = 4;
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
    } else {
      const seenSignatures = new Map();
      for (let rowIdx = 0; rowIdx < visibleHistoryRuns.length; rowIdx += 1) {
        tbody.appendChild(
          _buildAgentHistoryRow(agent, visibleHistoryRuns[rowIdx], rowIdx, seenSignatures)
        );
      }
    }
    table.appendChild(tbody);
    tableScroll.appendChild(table);
    return tableScroll;
  }

  function restoreAgentViewScrollPositions(opts) {
    const {
      activePreviewNode, previewWasReusedInPlace, resetPreviewScroll, prevPreviewState,
      activeArtifact, currentPreviewMode, tableScroll, prevActivityTableScrollTop,
      prevActivityTableScrollLeft, agentWlList, preserveFrozenWorkloadsDom,
      prevActivityWorkloadsScrollTop, prevActivityWorkloadsScrollLeft,
    } = opts;
    if (activePreviewNode && !previewWasReusedInPlace) {
      if (
        !resetPreviewScroll &&
        prevPreviewState &&
        activeArtifact &&
        prevPreviewState.project === (activeArtifact.project || "") &&
        prevPreviewState.mode === currentPreviewMode
      ) {
        if (prevPreviewState.scrollTop > 0) activePreviewNode.scrollTop = prevPreviewState.scrollTop;
        if (prevPreviewState.scrollLeft > 0) {
          activePreviewNode.scrollLeft = prevPreviewState.scrollLeft;
        }
      } else {
        activePreviewNode.scrollTop = 0;
        activePreviewNode.scrollLeft = 0;
      }
    }
    if (prevActivityTableScrollTop > 0) tableScroll.scrollTop = prevActivityTableScrollTop;
    if (prevActivityTableScrollLeft > 0) tableScroll.scrollLeft = prevActivityTableScrollLeft;
    if (agentWlList && !preserveFrozenWorkloadsDom) {
      if (prevActivityWorkloadsScrollTop > 0) agentWlList.scrollTop = prevActivityWorkloadsScrollTop;
      if (prevActivityWorkloadsScrollLeft > 0) {
        agentWlList.scrollLeft = prevActivityWorkloadsScrollLeft;
      }
    }
  }

  function renderAgentActivityAndHistory(ctx) {
    const {
      container, agent, hasLiveScaffold, summaryPanel, subviewBar, artifactPanel, activityPanel,
      activityHeader, workloadsSubMeta, agentFreezeBtn, agentClearBtn, agentWlList, historySub,
      scaffold, historyRuns, runCount, activeWorkloads, activeCount, activeCrews, activeArtifact,
      currentPreviewMode, activePreviewNode, previewWasReusedInPlace, resetPreviewScroll,
    } = ctx;
    const prevScroll = ctx.prevScroll || {};
    const swapChildren =
      ctx.swapChildren ||
      (typeof swapAgentViewChildren === "function" ? swapAgentViewChildren : replaceNodeChildren);

    const { activityTitleWrap, activityStatusNode } = buildAgentActivityHeader(
      agent, historyRuns, runCount, activeCount, activeCrews
    );
    if (typeof document.createDocumentFragment === "function") {
      const activityHeaderFrag = document.createDocumentFragment();
      activityHeaderFrag.appendChild(activityTitleWrap);
      activityHeaderFrag.appendChild(activityStatusNode);
      swapChildren(activityHeader, activityHeaderFrag);
    } else {
      swapChildren(activityHeader, activityTitleWrap, activityStatusNode);
    }

    const { preserveFrozenWorkloadsDom } = syncAgentWorkloadsSection({
      agent, activeWorkloads, activeCrews, workloadsSubMeta,
      agentFreezeBtn, agentClearBtn, agentWlList, scaffold, swapChildren,
    });

    const runsExpanded = Boolean(state.agentRunsExpanded[agent.role]);
    const visibleHistoryRuns = runsExpanded
      ? historyRuns
      : historyRuns.slice(0, DEFAULT_AGENT_RUNS_LIMIT);

    const historySubHeader = el("div", "agent-subsection-header");
    historySubHeader.appendChild(el("h4", "agent-subsection-title", "Run History"));
    historySubHeader.appendChild(
      el(
        "span",
        "panel-meta mono",
        `Showing ${visibleHistoryRuns.length} of ${historyRuns.length} runs · role=${agent.role}`
      )
    );
    const tableScroll = buildAgentHistoryTable(agent, historyRuns, visibleHistoryRuns);

    let runsDisclosure = null;
    if (historyRuns.length > DEFAULT_AGENT_RUNS_LIMIT) {
      runsDisclosure = el("div", "table-disclosure-bar");
      runsDisclosure.appendChild(
        el("span", "panel-meta mono", `Showing ${visibleHistoryRuns.length} of ${historyRuns.length} runs`)
      );
      const runsToggleBtn = el(
        "button",
        "btn-secondary btn-disclosure",
        runsExpanded ? "Show fewer" : `Show all ${historyRuns.length} runs`
      );
      runsToggleBtn.type = "button";
      runsToggleBtn.setAttribute("aria-expanded", String(runsExpanded));
      runsToggleBtn.addEventListener("click", () => {
        state.agentRunsExpanded[agent.role] = !state.agentRunsExpanded[agent.role];
        const latestAgent = (state.latestAgentByRole && state.latestAgentByRole[agent.role]) || agent;
        renderAgentView(latestAgent);
      });
      runsDisclosure.appendChild(runsToggleBtn);
    }

    if (typeof document.createDocumentFragment === "function") {
      const historyFrag = document.createDocumentFragment();
      historyFrag.appendChild(historySubHeader);
      historyFrag.appendChild(tableScroll);
      if (runsDisclosure) historyFrag.appendChild(runsDisclosure);
      swapChildren(historySub, historyFrag);
    } else if (runsDisclosure) {
      swapChildren(historySub, historySubHeader, tableScroll, runsDisclosure);
    } else {
      swapChildren(historySub, historySubHeader, tableScroll);
    }

    if (!hasLiveScaffold) {
      if (typeof document.createDocumentFragment === "function") {
        const rootFrag = document.createDocumentFragment();
        rootFrag.appendChild(summaryPanel);
        rootFrag.appendChild(subviewBar);
        rootFrag.appendChild(artifactPanel);
        rootFrag.appendChild(activityPanel);
        swapChildren(container, rootFrag);
      } else {
        swapChildren(container, summaryPanel, subviewBar, artifactPanel, activityPanel);
      }
    }

    restoreAgentViewScrollPositions({
      activePreviewNode, previewWasReusedInPlace, resetPreviewScroll, activeArtifact,
      currentPreviewMode, tableScroll, agentWlList, preserveFrozenWorkloadsDom,
      prevPreviewState: ctx.prevPreviewState ?? prevScroll.prevPreviewState ?? null,
      prevActivityTableScrollTop: ctx.prevActivityTableScrollTop ?? prevScroll.prevActivityTableScrollTop ?? 0,
      prevActivityTableScrollLeft: ctx.prevActivityTableScrollLeft ?? prevScroll.prevActivityTableScrollLeft ?? 0,
      prevActivityWorkloadsScrollTop: ctx.prevActivityWorkloadsScrollTop ?? prevScroll.prevActivityWorkloadsScrollTop ?? 0,
      prevActivityWorkloadsScrollLeft: ctx.prevActivityWorkloadsScrollLeft ?? prevScroll.prevActivityWorkloadsScrollLeft ?? 0,
    });

    if (typeof syncAgentElapsedTicker === "function") syncAgentElapsedTicker();
  }
