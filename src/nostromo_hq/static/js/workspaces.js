  function renderWorkspaces(workspaces) {
    state.latestWorkspaces = workspaces;
    const statusInfo = collectorStatusMeta(workspaces.status);
    setBadge(els.workspacesStatusBadge, statusInfo.label, statusInfo.variant);
    els.workspacesSummary.textContent = `${workspaces.total_projects} projects · ${workspaces.dirty_projects} dirty`;
    if (els.archivedProjectsBtn && typeof workspaces.archived_count === "number") {
      els.archivedProjectsBtn.textContent = `Archived (${workspaces.archived_count})`;
    }
    if (typeof maybePrefetchDependenciesCount === "function") {
      maybePrefetchDependenciesCount();
    }
    setNotice(els.workspacesNotice, workspaces.error, workspaces.status === "unavailable");

    const swapChildren =
      typeof replaceNodeChildren === "function"
        ? replaceNodeChildren
        : (target, ...nodes) => {
          if (!target) return;
          if (typeof target.replaceChildren === "function") {
            target.replaceChildren(...nodes);
          } else {
            clearNode(target);
            for (const child of nodes) {
              if (child !== null && child !== undefined) target.appendChild(child);
            }
          }
        };

    if (!workspaces.projects || workspaces.projects.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el("span", "empty-state-title", "No workspace project directories found.")
      );
      swapChildren(els.workspacesBody, empty);
      return;
    }

    const list = el("div", "workspace-list");
    for (let projectIndex = 0; projectIndex < workspaces.projects.length; projectIndex += 1) {
      const project = workspaces.projects[projectIndex];
      const projectKey = String(project.name || "");
      const rawDirtyCount = Number(project.dirty_files_count);
      const dirtyCount =
        Number.isFinite(rawDirtyCount) && rawDirtyCount > 0 ? Math.floor(rawDirtyCount) : 0;
      const isInteractiveDirty = Boolean(project.is_git_repo && project.dirty && dirtyCount > 0);
      if (!isInteractiveDirty && projectKey && state.workspaceDirtyExpanded[projectKey]) {
        delete state.workspaceDirtyExpanded[projectKey];
      }

      const card = el("article", "workspace-card is-interactive");
      card.setAttribute("role", "button");
      card.setAttribute("tabindex", "0");
      card.setAttribute("data-project", projectKey);
      card.setAttribute("aria-label", `Inspect ${projectKey} project overview`);
      card.addEventListener("click", () => {
        openProjectOverviewModal(projectKey, card);
      });
      card.addEventListener("keydown", (event) => {
        if (!event || event.target !== card) {
          return;
        }
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openProjectOverviewModal(projectKey, card);
        }
      });

      const top = el("div", "workspace-top");
      const nameWrap = el("div", "workspace-name-wrap");
      nameWrap.appendChild(el("div", "workspace-name mono", project.name));
      const cue = el("span", "workspace-card-cue", "›");
      cue.setAttribute("aria-hidden", "true");
      nameWrap.appendChild(cue);
      top.appendChild(nameWrap);

      const badges = el("div", "workspace-badges");
      let dirtyPanel = null;
      if (project.is_git_repo) {
        const branchLabel = project.branch ? project.branch : "HEAD unborn";
        const branchBadge = el("span", "badge badge-info mono", branchLabel);
        if (project.branch) {
          setCustomTooltip(branchBadge, project.branch);
        }
        badges.appendChild(branchBadge);
        if (isInteractiveDirty) {
          const dirtyFiles = normalizeDirtyFiles(project);
          const panelId = `workspace-dirty-panel-${projectIndex}`;
          const isExpanded = Boolean(projectKey && state.workspaceDirtyExpanded[projectKey]);
          const dirtyBtn = el(
            "button",
            isExpanded
              ? "badge badge-warn dirty-pill-btn is-expanded"
              : "badge badge-warn dirty-pill-btn"
          );
          dirtyBtn.type = "button";
          dirtyBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
          dirtyBtn.setAttribute("aria-controls", panelId);
          dirtyBtn.appendChild(el("span", "dirty-pill-label", `Dirty (${dirtyCount})`));
          const chevron = el("span", "dirty-pill-chevron", isExpanded ? "▾" : "▸");
          chevron.setAttribute("aria-hidden", "true");
          dirtyBtn.appendChild(chevron);
          setCustomTooltip(
            dirtyBtn,
            buildDirtyPillTooltip(dirtyCount, dirtyFiles, isExpanded),
            buildDirtyPillAriaLabel(dirtyCount, isExpanded)
          );
          dirtyPanel = buildWorkspaceDirtyPanel(
            panelId,
            dirtyCount,
            dirtyFiles,
            isExpanded,
            project.name
          );
          dirtyPanel.addEventListener("click", (event) => {
            if (event && typeof event.stopPropagation === "function") {
              event.stopPropagation();
            }
          });
          dirtyBtn.addEventListener("click", (event) => {
            if (event && typeof event.stopPropagation === "function") {
              event.stopPropagation();
            }
            const nextExpanded = dirtyBtn.getAttribute("aria-expanded") !== "true";
            if (projectKey) {
              if (nextExpanded) {
                state.workspaceDirtyExpanded[projectKey] = true;
              } else {
                delete state.workspaceDirtyExpanded[projectKey];
              }
            }
            dirtyBtn.setAttribute("aria-expanded", nextExpanded ? "true" : "false");
            dirtyBtn.classList.toggle("is-expanded", nextExpanded);
            chevron.textContent = nextExpanded ? "▾" : "▸";
            dirtyPanel.classList.toggle("hidden", !nextExpanded);
            hideDarkTooltip();
            setCustomTooltip(
              dirtyBtn,
              buildDirtyPillTooltip(dirtyCount, dirtyFiles, nextExpanded),
              buildDirtyPillAriaLabel(dirtyCount, nextExpanded)
            );
          });
          badges.appendChild(dirtyBtn);
        } else if (project.dirty) {
          badges.appendChild(el("span", "badge badge-warn", `Dirty (${dirtyCount})`));
        } else {
          badges.appendChild(el("span", "badge badge-ok", "Clean"));
        }
      } else {
        badges.appendChild(el("span", "badge badge-neutral", "Non-Git"));
      }
      top.appendChild(badges);
      card.appendChild(top);

      const commitEl = el("div", "workspace-commit");
      if (project.last_commit) {
        const subjectLine = el("div", "commit-subject-line");
        subjectLine.appendChild(
          el("span", "commit-sha mono", project.last_commit.sha.slice(0, 7))
        );
        const subjectSpan = el("span", "commit-subject-text", project.last_commit.subject);
        setCustomTooltip(subjectSpan, project.last_commit.subject);
        subjectLine.appendChild(subjectSpan);
        commitEl.appendChild(subjectLine);
        commitEl.appendChild(
          el(
            "span",
            "commit-meta mono",
            `${formatTimestamp(project.last_commit.timestamp)} · ${project.last_commit.author}`
          )
        );
      } else if (project.is_git_repo) {
        commitEl.textContent = "No commits yet in this repository.";
      } else {
        commitEl.textContent = "Not initialized as a Git repository.";
      }
      card.appendChild(commitEl);

      const ticketStatsRow = buildWorkspaceTicketStatsRow(projectKey, state.latestTickets);
      if (ticketStatsRow) {
        card.appendChild(ticketStatsRow);
      }

      if (typeof buildWorkspaceQualityRow === "function") {
        card.appendChild(buildWorkspaceQualityRow(projectKey, state.latestAuditLoops));
      }

      const boardFiles = Array.isArray(project.agent_board_files)
        ? project.agent_board_files
        : [];
      const boardRow = el("div", "board-files-row");
      if (boardFiles.length >= 3) {
        const details = el("details", "board-files-disclosure");
        if (state.workspaceBoardExpanded[project.name]) {
          details.open = true;
        }
        details.addEventListener("toggle", () => {
          state.workspaceBoardExpanded[project.name] = details.open;
        });
        const summary = el("summary", "board-files-summary");
        summary.addEventListener("click", (event) => {
          if (event && typeof event.stopPropagation === "function") {
            event.stopPropagation();
          }
        });
        summary.appendChild(el("span", "board-label", ".agent-board:"));
        summary.appendChild(el("span", "mono", summarizeBoardFiles(boardFiles)));
        details.appendChild(summary);
        const docsPanel = el("div", "board-files-list board-docs-panel");
        appendWorkspaceBoardChips(docsPanel, boardFiles, projectKey);
        details.appendChild(docsPanel);
        boardRow.appendChild(details);
      } else {
        boardRow.appendChild(el("span", "board-label", ".agent-board:"));
        if (boardFiles.length > 0) {
          const inlineDocs = el("div", "board-docs-inline");
          appendWorkspaceBoardChips(inlineDocs, boardFiles, projectKey);
          boardRow.appendChild(inlineDocs);
        } else {
          boardRow.appendChild(el("span", "panel-meta", "None"));
        }
      }
      const bottomRow = el("div", "workspace-bottom-row");
      bottomRow.appendChild(boardRow);

      const designStrip = el("div", "workspace-design-strip");
      const designChip = el("span", "ds-mode-chip");
      applyDesignModeChip(
        designChip,
        project.design_mode || "pragmatic",
        project.design_default_theme || "dark"
      );
      designStrip.appendChild(designChip);
      const studioBtn = el("button", "btn-ghost workspace-design-btn", "Design Studio");
      studioBtn.type = "button";
      studioBtn.setAttribute("data-ds-launch-project", projectKey);
      setCustomTooltip(
        studioBtn,
        `Configure design mode & BRAND.md for ${projectKey}`,
        `Open Design Studio for ${projectKey}`
      );
      studioBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        openDesignStudioModal(projectKey, studioBtn);
      });
      designStrip.appendChild(studioBtn);
      bottomRow.appendChild(designStrip);
      card.appendChild(bottomRow);

      if (dirtyPanel) {
        card.appendChild(dirtyPanel);
      }

      list.appendChild(card);
    }

    swapChildren(els.workspacesBody, list);

    const uiDesignerPanel = document.getElementById("panel-tab-ui-designer");
    if (
      uiDesignerPanel &&
      typeof findDesignDirectChildByClass === "function" &&
      typeof syncUiDesignerStudioLauncher === "function"
    ) {
      const subviewBar = findDesignDirectChildByClass(uiDesignerPanel, "agent-subview-bar");
      if (subviewBar) {
        syncUiDesignerStudioLauncher(subviewBar);
      }
    }
  }

  function syncSelectOptions(selectEl, values, defaultLabel, currentValue) {
    clearNode(selectEl);
    const defaultOption = el("option", "", defaultLabel);
    defaultOption.value = "";
    selectEl.appendChild(defaultOption);

    const seen = new Set();
    for (const value of values) {
      if (!value || seen.has(value)) {
        continue;
      }
      seen.add(value);
      const opt = el("option", "", value);
      opt.value = value;
      selectEl.appendChild(opt);
    }

    if (currentValue && !seen.has(currentValue)) {
      const extra = el("option", "", currentValue);
      extra.value = currentValue;
      selectEl.appendChild(extra);
    }

    selectEl.value = currentValue;
  }

  function runStatusBadgeVariant(status) {
    const normalized = String(status || "").trim().toLowerCase();
    if (normalized === "ok" || normalized === "pass") {
      return "ok";
    }
    if (normalized === "fail" || normalized === "error") {
      return "danger";
    }
    return "neutral";
  }

  function parseStrictIsoTimestampMs(value) {
    if (typeof value !== "string") {
      return null;
    }
    const cleaned = value.trim();
    if (!cleaned || !/^\d{4}-\d{2}-\d{2}/.test(cleaned)) {
      return null;
    }
    const normalized =
      /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(cleaned) &&
        !/[zZ]|[+-]\d{2}:?\d{2}$/.test(cleaned)
        ? `${cleaned.replace(/\s+/, "T")}Z`
        : cleaned;
    const ms = Date.parse(normalized);
    return Number.isFinite(ms) ? ms : null;
  }

  function getReferenceNowMs() {
    const generatedMs = parseStrictIsoTimestampMs(state.latestDashboardGeneratedAt);
    return generatedMs !== null ? generatedMs : Date.now();
  }

  function isWithin24hWindow(timestampMs, referenceNowMs) {
    if (timestampMs === null || !Number.isFinite(timestampMs)) {
      return false;
    }
    return (
      timestampMs >= referenceNowMs - TELEMETRY_WINDOW_24H_MS &&
      timestampMs <= referenceNowMs + TELEMETRY_FUTURE_SKEW_MS
    );
  }

  function formatRelativePastTime(isoString, referenceNowMs) {
    const tsMs = parseStrictIsoTimestampMs(isoString);
    if (tsMs === null) {
      return "—";
    }
    const deltaSeconds = Math.floor((referenceNowMs - tsMs) / 1000);
    if (deltaSeconds < 60) {
      return "just now";
    }
    const minutes = Math.floor(deltaSeconds / 60);
    if (minutes < 60) {
      return `${minutes}m ago`;
    }
    const hours = Math.floor(minutes / 60);
    if (hours < 24) {
      return `${hours}h ago`;
    }
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
  }

  function setKpiSubSegments(node, segments) {
    if (!node) {
      return;
    }
    clearNode(node);
    if (typeof document.createTextNode !== "function" || typeof node.appendChild !== "function") {
      node.textContent = segments.join(" · ");
      return;
    }
    segments.forEach((segment, index) => {
      if (index > 0) {
        node.appendChild(document.createTextNode(" · "));
      }
      node.appendChild(el("span", "kpi-sub-chunk", segment));
    });
  }

  function resolveOverviewTelemetryMetrics(telemetry, referenceNowMs) {
    const data = telemetry && typeof telemetry === "object" ? telemetry : {};
    const runs = Array.isArray(data.runs) ? data.runs : [];
    const hasProp = (key) => Object.prototype.hasOwnProperty.call(data, key);

    let fallback = null;
    const ensureFallback = () => {
      if (fallback) {
        return fallback;
      }
      let runs24h = 0;
      let fails24h = 0;
      let qaPass = 0;
      let qaFail = 0;
      let uiPass = 0;
      let uiFail = 0;
      let cleanStreak = 0;
      let seenFail = false;
      let lastFailTs = null;
      let lastFailRole = null;
      const devByTicket = new Map();

      for (const run of runs) {
        const role = String(run?.role || "").trim().toLowerCase();
        const status = String(run?.status || "").trim().toLowerCase();
        const isFail = status === "fail" || status === "error";

        if (!seenFail) {
          if (isFail) {
            seenFail = true;
            lastFailTs = typeof run?.ts === "string" ? run.ts : "";
            lastFailRole = typeof run?.role === "string" ? run.role : null;
          } else {
            cleanStreak += 1;
          }
        }

        const runMs = parseStrictIsoTimestampMs(run?.ts);
        if (isWithin24hWindow(runMs, referenceNowMs)) {
          runs24h += 1;
          if (isFail) {
            fails24h += 1;
          }
        }

        if (role === "dev") {
          const match = TELEMETRY_TICKET_KEY_RE.exec(String(run?.notes || ""));
          if (match) {
            const key = match[0].toUpperCase();
            devByTicket.set(key, (devByTicket.get(key) || 0) + 1);
          }
        } else if (role === "qa") {
          if (status === "pass") {
            qaPass += 1;
          } else if (isFail) {
            qaFail += 1;
          }
        } else if (role === "ui-grader") {
          if (status === "pass") {
            uiPass += 1;
          } else if (isFail) {
            uiFail += 1;
          }
        }
      }

      let avgCycles = null;
      if (devByTicket.size > 0) {
        let totalDev = 0;
        for (const count of devByTicket.values()) {
          totalDev += count;
        }
        avgCycles = Math.round((totalDev / devByTicket.size) * 10) / 10;
      }

      const qaTotal = qaPass + qaFail;
      const uiTotal = uiPass + uiFail;
      const gatePass = qaPass + uiPass;
      const gateFail = qaFail + uiFail;
      const gateTotal = gatePass + gateFail;

      fallback = {
        runs24h,
        avgCycles,
        qaPassCount: qaPass,
        qaFailCount: qaFail,
        qaPassRatePercent: qaTotal > 0 ? Math.round((qaPass / qaTotal) * 1000) / 10 : null,
        uiPassCount: uiPass,
        uiFailCount: uiFail,
        uiPassRatePercent: uiTotal > 0 ? Math.round((uiPass / uiTotal) * 1000) / 10 : null,
        gatePassCount: gatePass,
        gateFailCount: gateFail,
        gatePassRatePercent: gateTotal > 0 ? Math.round((gatePass / gateTotal) * 1000) / 10 : null,
        fails24h,
        cleanStreak,
        lastFailTs,
        lastFailRole,
      };
      return fallback;
    };

    const readNonNegInt = (key, fallbackKey) => {
      if (hasProp(key) && typeof data[key] === "number" && Number.isFinite(data[key])) {
        return Math.max(0, Math.floor(data[key]));
      }
      return ensureFallback()[fallbackKey];
    };

    const readOptionalNumber = (key, fallbackKey) => {
      if (hasProp(key)) {
        return typeof data[key] === "number" && Number.isFinite(data[key]) ? data[key] : null;
      }
      return ensureFallback()[fallbackKey];
    };

    const readOptionalString = (key, fallbackKey) => {
      if (hasProp(key)) {
        return typeof data[key] === "string" ? data[key] : null;
      }
      return ensureFallback()[fallbackKey];
    };

    const qaPassCount = readNonNegInt("qa_pass_count", "qaPassCount");
    const qaFailCount = readNonNegInt("qa_fail_count", "qaFailCount");
    const uiPassCount = readNonNegInt("ui_pass_count", "uiPassCount");
    const uiFailCount = readNonNegInt("ui_fail_count", "uiFailCount");
    const gatePassCount = hasProp("gate_pass_count")
      ? readNonNegInt("gate_pass_count", "gatePassCount")
      : qaPassCount + uiPassCount;
    const gateFailCount = hasProp("gate_fail_count")
      ? readNonNegInt("gate_fail_count", "gateFailCount")
      : qaFailCount + uiFailCount;

    const qaTotal = qaPassCount + qaFailCount;
    const uiTotal = uiPassCount + uiFailCount;
    const gateTotal = gatePassCount + gateFailCount;

    const qaPassRatePercent = hasProp("qa_pass_rate_percent")
      ? readOptionalNumber("qa_pass_rate_percent", "qaPassRatePercent")
      : qaTotal > 0
        ? Math.round((qaPassCount / qaTotal) * 1000) / 10
        : null;
    const uiPassRatePercent = hasProp("ui_pass_rate_percent")
      ? readOptionalNumber("ui_pass_rate_percent", "uiPassRatePercent")
      : uiTotal > 0
        ? Math.round((uiPassCount / uiTotal) * 1000) / 10
        : null;
    const gatePassRatePercent = hasProp("gate_pass_rate_percent")
      ? readOptionalNumber("gate_pass_rate_percent", "gatePassRatePercent")
      : gateTotal > 0
        ? Math.round((gatePassCount / gateTotal) * 1000) / 10
        : null;

    return {
      runs24h: readNonNegInt("runs_24h", "runs24h"),
      avgCycles: readOptionalNumber("avg_cycles", "avgCycles"),
      qaPassCount,
      qaFailCount,
      qaPassRatePercent,
      uiPassCount,
      uiFailCount,
      uiPassRatePercent,
      gatePassCount,
      gateFailCount,
      gatePassRatePercent,
      fails24h: readNonNegInt("fails_24h", "fails24h"),
      cleanStreak: readNonNegInt("clean_streak", "cleanStreak"),
      lastFailTs: readOptionalString("last_fail_ts", "lastFailTs"),
      lastFailRole: readOptionalString("last_fail_role", "lastFailRole"),
    };
  }

  function renderOverviewTelemetryKpis(telemetry) {
    const referenceNowMs = getReferenceNowMs();
    const metrics = resolveOverviewTelemetryMetrics(telemetry, referenceNowMs);
    const tickets = state.latestTickets;
    const ticketsAvailable = Boolean(tickets && tickets.status !== "unavailable");

    // Card 1: Tickets Shipped
    if (ticketsAvailable) {
      const byStatus =
        tickets.by_status && typeof tickets.by_status === "object" ? tickets.by_status : {};
      const doneCount = Number(byStatus.done) || 0;
      const openCount = Number(byStatus.open) || 0;
      const activeCount = (Number(byStatus.in_progress) || 0) + (Number(byStatus.in_review) || 0);
      const blockedCount = Number(byStatus.blocked) || 0;
      if (els.kpiShippedValue) {
        els.kpiShippedValue.textContent = `${doneCount} Done`;
      }
      setKpiSubSegments(els.kpiShippedSub, [
        `${openCount} open`,
        `${activeCount} active`,
        `${blockedCount} blocked`,
      ]);
    } else {
      if (els.kpiShippedValue) {
        els.kpiShippedValue.textContent = "—";
      }
      if (els.kpiShippedSub) {
        clearNode(els.kpiShippedSub);
        els.kpiShippedSub.textContent = "Tickets unavailable";
      }
    }

    // Card 2: 24h Velocity
    if (els.kpiVelocityValue) {
      if (ticketsAvailable) {
        const ticketList = Array.isArray(tickets.tickets) ? tickets.tickets : [];
        let shipped24h = 0;
        for (const ticket of ticketList) {
          if (String(ticket?.status || "").trim().toLowerCase() !== "done") {
            continue;
          }
          const updatedMs = parseStrictIsoTimestampMs(ticket?.updated_at);
          if (isWithin24hWindow(updatedMs, referenceNowMs)) {
            shipped24h += 1;
          }
        }
        els.kpiVelocityValue.textContent = `${shipped24h} shipped`;
      } else {
        els.kpiVelocityValue.textContent = "—";
      }
    }
    const avgCyclesText =
      typeof metrics.avgCycles === "number" && Number.isFinite(metrics.avgCycles)
        ? metrics.avgCycles.toFixed(1)
        : "—";
    const avgShipSec = computeAverageTicketShipSeconds();
    const velocitySegments = [
      `${metrics.runs24h} agent steps`,
      `${avgCyclesText} avg cycles`,
    ];
    if (avgShipSec !== null) {
      velocitySegments.push(`avg ${formatCompactElapsed(avgShipSec)}`);
    }
    setKpiSubSegments(els.kpiVelocitySub, velocitySegments);

    // Card 3: Gate Pass Rate (QA vs UI)
    const qaTotal = metrics.qaPassCount + metrics.qaFailCount;
    const uiTotal = metrics.uiPassCount + metrics.uiFailCount;
    const gateTotal = metrics.gatePassCount + metrics.gateFailCount;
    if (els.kpiGatesValue) {
      els.kpiGatesValue.textContent =
        gateTotal > 0 &&
          typeof metrics.gatePassRatePercent === "number" &&
          Number.isFinite(metrics.gatePassRatePercent)
          ? formatPercent(metrics.gatePassRatePercent)
          : "—";
    }
    const qaPart =
      qaTotal > 0 &&
        typeof metrics.qaPassRatePercent === "number" &&
        Number.isFinite(metrics.qaPassRatePercent)
        ? `QA ${Math.round(metrics.qaPassRatePercent)}% (${metrics.qaPassCount}/${qaTotal})`
        : "QA — (0/0)";
    const uiPart =
      uiTotal > 0 &&
        typeof metrics.uiPassRatePercent === "number" &&
        Number.isFinite(metrics.uiPassRatePercent)
        ? `UI ${Math.round(metrics.uiPassRatePercent)}% (${metrics.uiPassCount}/${uiTotal})`
        : "UI — (0/0)";
    setKpiSubSegments(els.kpiGatesSub, [qaPart, uiPart]);

    // Card 4: Pipeline Friction
    if (els.kpiCardFriction && els.kpiCardFriction.classList) {
      els.kpiCardFriction.classList.remove(
        "is-friction-clean",
        "is-friction-warn",
        "is-friction-danger"
      );
      if (metrics.fails24h === 0) {
        els.kpiCardFriction.classList.add("is-friction-clean");
      } else if (metrics.cleanStreak === 0 || metrics.fails24h >= 3) {
        els.kpiCardFriction.classList.add("is-friction-danger");
      } else {
        els.kpiCardFriction.classList.add("is-friction-warn");
      }
    }
    if (els.kpiFrictionValue) {
      if (metrics.fails24h === 0) {
        els.kpiFrictionValue.textContent = `Clean · ${metrics.cleanStreak} streak`;
      } else {
        const failWord = metrics.fails24h === 1 ? "fail" : "fails";
        els.kpiFrictionValue.textContent = `${metrics.fails24h} ${failWord} (24h)`;
      }
    }
    if (els.kpiFrictionSub) {
      clearNode(els.kpiFrictionSub);
      const hasFailRecord =
        Boolean(metrics.lastFailTs) ||
        (metrics.lastFailTs === "" && Boolean(metrics.lastFailRole));
      if (hasFailRecord) {
        const relTime = formatRelativePastTime(metrics.lastFailTs, referenceNowMs);
        const roleLabel = formatActorRoleLabel(metrics.lastFailRole);
        els.kpiFrictionSub.textContent = `Last fail: ${relTime} (${roleLabel})`;
      } else {
        els.kpiFrictionSub.textContent = "No failures recorded";
      }
    }
  }

