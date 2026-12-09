(() => {
  "use strict";

  const AGENT_ROLES = ["boss", "dev", "qa", "ui-grader"];
  const VALID_TABS = new Set(["overview", ...AGENT_ROLES]);

  const state = {
    refreshTimerId: null,
    isRefreshing: false,
    intervalSeconds: 15,
    autoRefreshEnabled: true,
    activeTab: "overview",
    selectedArtifactProject: {},
    artifactPreviewMode: {},
    latestAgents: null,
    latestTickets: null,
    latestCrew: null,
    bossTicketStatusFilter: "",
    selectedBossTicketId: null,
    selectedBossTicketDetail: null,
    bossDialogueMode: "chat",
    filters: {
      project: "",
      role: "",
      status: "",
    },
  };

  const els = {
    overallHealthBadge: document.getElementById("overall-health-badge"),
    lastUpdated: document.getElementById("last-updated"),
    autoRefreshToggle: document.getElementById("auto-refresh-toggle"),
    refreshInterval: document.getElementById("refresh-interval"),
    refreshBtn: document.getElementById("refresh-btn"),
    globalErrorBanner: document.getElementById("global-error-banner"),

    tabButtons: Array.from(document.querySelectorAll(".tab-btn[data-tab]")),
    tabPanels: {
      overview: document.getElementById("panel-tab-overview"),
      boss: document.getElementById("panel-tab-boss"),
      dev: document.getElementById("panel-tab-dev"),
      qa: document.getElementById("panel-tab-qa"),
      "ui-grader": document.getElementById("panel-tab-ui-grader"),
    },
    agentContainers: {
      boss: document.getElementById("boss-agent-core"),
      dev: document.getElementById("panel-tab-dev"),
      qa: document.getElementById("panel-tab-qa"),
      "ui-grader": document.getElementById("panel-tab-ui-grader"),
    },
    tabStatusBadges: {
      boss: document.getElementById("tab-status-boss"),
      dev: document.getElementById("tab-status-dev"),
      qa: document.getElementById("tab-status-qa"),
      "ui-grader": document.getElementById("tab-status-ui-grader"),
    },

    bossTicketsSummary: document.getElementById("boss-tickets-summary"),
    bossTicketsStatusBadge: document.getElementById("boss-tickets-status-badge"),
    bossTicketsNotice: document.getElementById("boss-tickets-notice"),
    bossTicketsStatusBar: document.getElementById("boss-tickets-status-bar"),
    bossTicketList: document.getElementById("boss-ticket-list"),
    bossDialogueEmpty: document.getElementById("boss-dialogue-empty"),
    bossDialogueDetail: document.getElementById("boss-dialogue-detail"),
    bossTicketKey: document.getElementById("boss-ticket-key"),
    bossTicketProject: document.getElementById("boss-ticket-project"),
    bossTicketType: document.getElementById("boss-ticket-type"),
    bossTicketStatus: document.getElementById("boss-ticket-status"),
    bossTicketTitle: document.getElementById("boss-ticket-title"),
    bossTicketBranchRow: document.getElementById("boss-ticket-branch-row"),
    bossStartCrewBtn: document.getElementById("boss-start-crew-btn"),
    bossCrewSkipUi: document.getElementById("boss-crew-skip-ui"),
    bossCrewStatusBadge: document.getElementById("boss-crew-status-badge"),
    bossCrewNotice: document.getElementById("boss-crew-notice"),
    bossCrewLogBox: document.getElementById("boss-crew-log-box"),
    bossCrewLogMeta: document.getElementById("boss-crew-log-meta"),
    bossCrewLogTail: document.getElementById("boss-crew-log-tail"),
    bossTicketDescription: document.getElementById("boss-ticket-description"),
    bossDialogueModeChat: document.getElementById("boss-dialogue-mode-chat"),
    bossDialogueModeAll: document.getElementById("boss-dialogue-mode-all"),
    bossDialogueCount: document.getElementById("boss-dialogue-count"),
    bossDialogueThread: document.getElementById("boss-dialogue-thread"),
    bossDialogueError: document.getElementById("boss-dialogue-error"),
    bossDialogueForm: document.getElementById("boss-dialogue-form"),
    bossDialogueRole: document.getElementById("boss-dialogue-role"),
    bossAskReasoningBtn: document.getElementById("boss-ask-reasoning-btn"),
    bossDialogueInput: document.getElementById("boss-dialogue-input"),
    bossDialogueSubmitBtn: document.getElementById("boss-dialogue-submit-btn"),

    metricsSource: document.getElementById("metrics-source"),
    metricsStatusBadge: document.getElementById("metrics-status-badge"),
    metricsNotice: document.getElementById("metrics-notice"),
    metricsBody: document.getElementById("metrics-body"),

    workspacesSummary: document.getElementById("workspaces-summary"),
    workspacesStatusBadge: document.getElementById("workspaces-status-badge"),
    workspacesNotice: document.getElementById("workspaces-notice"),
    workspacesBody: document.getElementById("workspaces-body"),

    telemetrySummary: document.getElementById("telemetry-summary"),
    telemetryStatusBadge: document.getElementById("telemetry-status-badge"),
    telemetryNotice: document.getElementById("telemetry-notice"),
    kpiTotalRuns: document.getElementById("kpi-total-runs"),
    kpiOkPass: document.getElementById("kpi-ok-pass"),
    kpiOkPassDetail: document.getElementById("kpi-ok-pass-detail"),
    kpiFailRuns: document.getElementById("kpi-fail-runs"),
    kpiPassRate: document.getElementById("kpi-pass-rate"),
    kpiSuccessRate: document.getElementById("kpi-success-rate"),
    filterProject: document.getElementById("filter-project"),
    filterRole: document.getElementById("filter-role"),
    filterStatus: document.getElementById("filter-status"),
    filterResetBtn: document.getElementById("filter-reset-btn"),
    telemetryTableBody: document.getElementById("telemetry-table-body"),

    workloadsUser: document.getElementById("workloads-user"),
    workloadsStatusBadge: document.getElementById("workloads-status-badge"),
    workloadsNotice: document.getElementById("workloads-notice"),
    countPytest: document.getElementById("count-pytest"),
    countChromium: document.getElementById("count-chromium"),
    countPodman: document.getElementById("count-podman"),
    workloadsList: document.getElementById("workloads-list"),

    footerGitCommit: document.getElementById("footer-git-commit"),
    footerHostUptime: document.getElementById("footer-host-uptime"),
  };

  function el(tag, className, textContent) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (textContent !== undefined && textContent !== null) {
      node.textContent = String(textContent);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function setBadge(node, label, variant) {
    node.textContent = label;
    node.className = `badge badge-${variant}`;
  }

  function collectorStatusMeta(status) {
    if (status === "ok") {
      return { label: "OK", variant: "ok" };
    }
    if (status === "degraded") {
      return { label: "Degraded", variant: "warn" };
    }
    return { label: "Unavailable", variant: "danger" };
  }

  function setNotice(node, message, isDanger = false) {
    if (!message) {
      node.textContent = "";
      node.className = "alert-banner hidden";
      return;
    }
    node.textContent = message;
    node.className = isDanger ? "alert-banner alert-danger" : "alert-banner";
  }

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) {
      return "N/A";
    }
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let value = Number(bytes);
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    const decimals = idx >= 3 ? 2 : idx >= 1 ? 1 : 0;
    return `${value.toFixed(decimals)} ${units[idx]}`;
  }

  function formatPercent(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
      return "N/A";
    }
    return `${Number(value).toFixed(1)}%`;
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (days > 0) {
      return `${days}d ${hours}h`;
    }
    if (hours > 0) {
      return `${hours}h ${minutes}m`;
    }
    if (minutes > 0) {
      return `${minutes}m ${secs}s`;
    }
    return `${secs}s`;
  }

  function formatUptime(seconds) {
    if (
      seconds === null ||
      seconds === undefined ||
      typeof seconds === "boolean" ||
      seconds === ""
    ) {
      return "N/A";
    }
    const numeric = Number(seconds);
    if (!Number.isFinite(numeric) || numeric < 0) {
      return "N/A";
    }
    return formatDuration(numeric);
  }

  function renderFooter(dashboard) {
    if (els.footerGitCommit) {
      const commit =
        typeof dashboard?.git_commit === "string" && dashboard.git_commit.trim()
          ? dashboard.git_commit.trim()
          : "N/A";
      els.footerGitCommit.textContent = commit;
    }

    if (els.footerHostUptime) {
      const metrics = dashboard?.metrics;
      const uptimeSeconds = metrics ? metrics.uptime_seconds : null;
      const uptimeSource =
        metrics && typeof metrics.uptime_source === "string" && metrics.uptime_source.trim()
          ? metrics.uptime_source.trim()
          : null;

      els.footerHostUptime.textContent = formatUptime(uptimeSeconds);
      if (uptimeSource) {
        els.footerHostUptime.setAttribute("title", `Source: ${uptimeSource}`);
      } else {
        els.footerHostUptime.removeAttribute("title");
      }
    }
  }

  function formatTimestamp(isoString) {
    if (!isoString) {
      return "—";
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return isoString;
    }
    return parsed.toLocaleString(undefined, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function progressLevel(percent) {
    if (percent >= 90) {
      return "level-danger";
    }
    if (percent >= 75) {
      return "level-warn";
    }
    return "";
  }

  function createProgressBar(percent, label) {
    const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
    const track = el("div", "progress-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", label);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.round(clamped)));

    const fill = el("div", `progress-fill ${progressLevel(clamped)}`.trim());
    fill.style.width = `${clamped}%`;
    track.appendChild(fill);
    return track;
  }

  function createDetailRow(label, value) {
    const row = el("div", "metric-detail-row");
    row.appendChild(el("span", "", label));
    row.appendChild(el("span", "mono", value));
    return row;
  }

  function renderMetrics(metrics) {
    const statusInfo = collectorStatusMeta(metrics.status);
    setBadge(els.metricsStatusBadge, statusInfo.label, statusInfo.variant);
    els.metricsSource.textContent = metrics.source ? "host-pulse" : "host-pulse (unavailable)";
    setNotice(els.metricsNotice, metrics.error, metrics.status === "unavailable");

    clearNode(els.metricsBody);

    if (!metrics.cpu || !metrics.memory || !metrics.disk || !metrics.cgroup) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-danger", "Unavailable"));
      empty.appendChild(
        el("span", "empty-state-title", "Host & cgroup metrics could not be collected.")
      );
      els.metricsBody.appendChild(empty);
      return;
    }

    const grid = el("div", "metrics-grid");

    // CPU Card
    const cpuCard = el("article", "metric-card");
    const cpuHeader = el("div", "metric-card-header");
    cpuHeader.appendChild(el("h3", "metric-card-title", "CPU Load"));
    cpuHeader.appendChild(el("span", "badge badge-info", `${metrics.cpu.cpu_count} cores`));
    cpuCard.appendChild(cpuHeader);
    cpuCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${metrics.cpu.load_1m.toFixed(2)} / ${metrics.cpu.load_5m.toFixed(2)} / ${metrics.cpu.load_15m.toFixed(2)}`
      )
    );
    const cpuDetails = el("div", "metric-detail-list");
    cpuDetails.appendChild(createDetailRow("Intervals", "1m / 5m / 15m"));
    cpuDetails.appendChild(
      createDetailRow(
        "Tasks (running / total)",
        `${metrics.cpu.running_tasks} / ${metrics.cpu.total_tasks}`
      )
    );
    cpuCard.appendChild(cpuDetails);
    grid.appendChild(cpuCard);

    // Memory Card
    const memCard = el("article", "metric-card");
    const memHeader = el("div", "metric-card-header");
    memHeader.appendChild(el("h3", "metric-card-title", "Host Memory"));
    memHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.memory.used_percent))
    );
    memCard.appendChild(memHeader);
    memCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.memory.used_bytes)} / ${formatBytes(metrics.memory.total_bytes)}`
      )
    );
    memCard.appendChild(createProgressBar(metrics.memory.used_percent, "Host memory used percent"));
    const memDetails = el("div", "metric-detail-list");
    memDetails.appendChild(
      createDetailRow("Available", formatBytes(metrics.memory.available_bytes))
    );
    memDetails.appendChild(createDetailRow("Free", formatBytes(metrics.memory.free_bytes)));
    memCard.appendChild(memDetails);
    grid.appendChild(memCard);

    // Disk Card
    const diskCard = el("article", "metric-card");
    const diskHeader = el("div", "metric-card-header");
    diskHeader.appendChild(el("h3", "metric-card-title", `Disk (${metrics.disk.mount})`));
    diskHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.disk.used_percent))
    );
    diskCard.appendChild(diskHeader);
    diskCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.disk.used_bytes)} / ${formatBytes(metrics.disk.total_bytes)}`
      )
    );
    diskCard.appendChild(createProgressBar(metrics.disk.used_percent, "Root disk used percent"));
    const diskDetails = el("div", "metric-detail-list");
    diskDetails.appendChild(createDetailRow("Free", formatBytes(metrics.disk.free_bytes)));
    diskDetails.appendChild(createDetailRow("Mount", metrics.disk.mount));
    diskCard.appendChild(diskDetails);
    grid.appendChild(diskCard);

    // Cgroup Card
    const cg = metrics.cgroup;
    const cgCard = el("article", "metric-card");
    const cgHeader = el("div", "metric-card-header");
    cgHeader.appendChild(el("h3", "metric-card-title", "Cgroup v2 Limits"));
    cgHeader.appendChild(
      el(
        "span",
        `badge ${cg.available ? "badge-ok" : "badge-warn"}`,
        cg.available ? "Active" : "Unavailable"
      )
    );
    cgCard.appendChild(cgHeader);

    if (cg.available) {
      const memMaxText = cg.memory_max_bytes !== null ? formatBytes(cg.memory_max_bytes) : "Unlimited";
      cgCard.appendChild(
        el("div", "metric-primary mono", `${formatBytes(cg.memory_current_bytes)} / ${memMaxText}`)
      );
      if (cg.memory_used_percent !== null) {
        cgCard.appendChild(createProgressBar(cg.memory_used_percent, "Cgroup memory used percent"));
      }
      const cgDetails = el("div", "metric-detail-list");
      cgDetails.appendChild(
        createDetailRow(
          "Memory Used / High",
          `${formatPercent(cg.memory_used_percent)} / ${cg.memory_high_bytes !== null ? formatBytes(cg.memory_high_bytes) : "Unlimited"}`
        )
      );
      cgDetails.appendChild(
        createDetailRow(
          "CPU Quota",
          cg.cpu_max_cores !== null ? `${cg.cpu_max_cores.toFixed(1)} cores` : "Unlimited"
        )
      );
      cgDetails.appendChild(
        createDetailRow(
          "PIDs",
          `${cg.pids_current ?? "N/A"} / ${cg.pids_max ?? "Unlimited"}`
        )
      );
      if (cg.path) {
        cgDetails.appendChild(createDetailRow("Path", cg.path));
      }
      cgCard.appendChild(cgDetails);
    } else {
      cgCard.appendChild(
        el("div", "metric-detail-list", "Cgroup v2 limits are not available on this host.")
      );
    }
    grid.appendChild(cgCard);

    els.metricsBody.appendChild(grid);
  }

  function renderWorkspaces(workspaces) {
    const statusInfo = collectorStatusMeta(workspaces.status);
    setBadge(els.workspacesStatusBadge, statusInfo.label, statusInfo.variant);
    els.workspacesSummary.textContent = `${workspaces.total_projects} projects · ${workspaces.dirty_projects} dirty`;
    setNotice(els.workspacesNotice, workspaces.error, workspaces.status === "unavailable");

    clearNode(els.workspacesBody);

    if (!workspaces.projects || workspaces.projects.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el("span", "empty-state-title", "No workspace project directories found.")
      );
      els.workspacesBody.appendChild(empty);
      return;
    }

    const list = el("div", "workspace-list");
    for (const project of workspaces.projects) {
      const card = el("article", "workspace-card");

      const top = el("div", "workspace-top");
      top.appendChild(el("div", "workspace-name mono", project.name));

      const badges = el("div", "workspace-badges");
      if (project.is_git_repo) {
        badges.appendChild(
          el("span", "badge badge-info mono", project.branch ? project.branch : "HEAD unborn")
        );
        if (project.dirty) {
          badges.appendChild(
            el("span", "badge badge-warn", `Dirty (${project.dirty_files_count})`)
          );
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
        commitEl.appendChild(
          el("span", "commit-sha mono", project.last_commit.sha.slice(0, 7))
        );
        commitEl.appendChild(el("strong", "", project.last_commit.subject));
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

      const boardRow = el("div", "board-files-row");
      boardRow.appendChild(el("span", "board-label", ".agent-board:"));
      if (project.agent_board_files && project.agent_board_files.length > 0) {
        for (const filePath of project.agent_board_files) {
          boardRow.appendChild(el("span", "file-chip", filePath));
        }
      } else {
        boardRow.appendChild(el("span", "panel-meta", "None"));
      }
      card.appendChild(boardRow);

      list.appendChild(card);
    }

    els.workspacesBody.appendChild(list);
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

  function renderTelemetry(telemetry) {
    const statusInfo = collectorStatusMeta(telemetry.status);
    setBadge(els.telemetryStatusBadge, statusInfo.label, statusInfo.variant);
    els.telemetrySummary.textContent = `Showing ${telemetry.runs.length} of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`;
    setNotice(els.telemetryNotice, telemetry.error, telemetry.status === "unavailable");

    els.kpiTotalRuns.textContent = String(telemetry.total_runs);
    els.kpiOkPass.textContent = String(telemetry.ok_count + telemetry.pass_count);
    els.kpiOkPassDetail.textContent = `OK: ${telemetry.ok_count} · Pass: ${telemetry.pass_count}`;
    els.kpiFailRuns.textContent = String(telemetry.fail_count);
    els.kpiPassRate.textContent =
      telemetry.pass_rate_percent !== null ? formatPercent(telemetry.pass_rate_percent) : "N/A";
    els.kpiSuccessRate.textContent =
      telemetry.success_rate_percent !== null
        ? `Success: ${formatPercent(telemetry.success_rate_percent)}`
        : "No graded runs";

    syncSelectOptions(
      els.filterProject,
      telemetry.available_projects || [],
      "All projects",
      state.filters.project
    );
    syncSelectOptions(
      els.filterRole,
      telemetry.available_roles || [],
      "All roles",
      state.filters.role
    );
    syncSelectOptions(
      els.filterStatus,
      telemetry.available_statuses || [],
      "All statuses",
      state.filters.status
    );

    clearNode(els.telemetryTableBody);

    if (!telemetry.runs || telemetry.runs.length === 0) {
      const row = el("tr");
      const hasFilters = Boolean(state.filters.project || state.filters.role || state.filters.status);
      const cell = el(
        "td",
        "table-empty",
        hasFilters
          ? "No telemetry runs match the selected filters."
          : "No agent telemetry runs recorded yet."
      );
      cell.colSpan = 5;
      row.appendChild(cell);
      els.telemetryTableBody.appendChild(row);
      return;
    }

    for (const run of telemetry.runs) {
      const row = el("tr");
      row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
      row.appendChild(el("td", "cell-project mono", run.project));

      const roleCell = el("td");
      const normalizedRole = String(run.role || "").trim().toLowerCase();
      if (AGENT_ROLES.includes(normalizedRole)) {
        const roleBtn = el("button", "badge badge-info badge-link", run.role);
        roleBtn.type = "button";
        roleBtn.title = `Open ${run.role} tab`;
        roleBtn.addEventListener("click", () => {
          setActiveTab(normalizedRole, { focusTab: true });
        });
        roleCell.appendChild(roleBtn);
      } else {
        roleCell.appendChild(el("span", "badge badge-info", run.role));
      }
      row.appendChild(roleCell);

      const statusCell = el("td");
      statusCell.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(run.status)}`,
          String(run.status).toUpperCase()
        )
      );
      row.appendChild(statusCell);

      row.appendChild(el("td", "cell-notes", run.notes || "—"));
      els.telemetryTableBody.appendChild(row);
    }
  }

  function createWorkloadProcessItem(proc) {
    const item = el("article", "workload-item");
    const header = el("div", "workload-item-header");

    const left = el("div", "workspace-badges");
    left.appendChild(
      el("span", "badge badge-ok", proc.category === "pytest" ? "pytest" : "chromium")
    );
    left.appendChild(el("span", "badge badge-neutral mono", `PID ${proc.pid}`));
    header.appendChild(left);

    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        `Up ${formatDuration(proc.elapsed_seconds)} · CPU ${proc.cpu_percent.toFixed(1)}% · Mem ${proc.mem_percent.toFixed(1)}%`
      )
    );
    item.appendChild(header);
    item.appendChild(el("p", "workload-command mono", proc.command));
    return item;
  }

  function createWorkloadContainerItem(container) {
    const item = el("article", "workload-item");
    const header = el("div", "workload-item-header");

    const left = el("div", "workspace-badges");
    const displayName =
      container.names && container.names.length > 0
        ? container.names.join(", ")
        : container.id.slice(0, 12);
    left.appendChild(el("span", "badge badge-ok", container.state || "running"));
    left.appendChild(el("span", "badge badge-info mono", displayName));
    header.appendChild(left);

    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        `${container.id.slice(0, 12)} · ${container.status || "Active"}`
      )
    );
    item.appendChild(header);

    const detail = container.created
      ? `${container.image} · Created: ${container.created}`
      : container.image;
    item.appendChild(el("p", "workload-command mono", detail));
    return item;
  }

  function renderWorkloads(workloads) {
    const statusInfo = collectorStatusMeta(workloads.status);
    setBadge(els.workloadsStatusBadge, statusInfo.label, statusInfo.variant);
    els.workloadsUser.textContent = `user: ${workloads.user}`;
    setNotice(els.workloadsNotice, workloads.error, workloads.status === "unavailable");

    els.countPytest.textContent = String(workloads.pytest_count);
    els.countChromium.textContent = String(workloads.chromium_count);
    els.countPodman.textContent = String(workloads.podman_count);

    clearNode(els.workloadsList);

    const hasProcesses = workloads.processes && workloads.processes.length > 0;
    const hasContainers = workloads.containers && workloads.containers.length > 0;

    if (!hasProcesses && !hasContainers) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Idle"));
      empty.appendChild(el("span", "empty-state-title", "No active workloads"));
      els.workloadsList.appendChild(empty);
      return;
    }

    if (hasProcesses) {
      els.workloadsList.appendChild(el("h3", "workload-group-title", "Active Processes"));
      for (const proc of workloads.processes) {
        els.workloadsList.appendChild(createWorkloadProcessItem(proc));
      }
    }

    if (hasContainers) {
      els.workloadsList.appendChild(el("h3", "workload-group-title", "Podman Containers"));
      for (const container of workloads.containers) {
        els.workloadsList.appendChild(createWorkloadContainerItem(container));
      }
    }
  }

  function agentStatusBadgeMeta(agent) {
    if (agent.is_running) {
      return { label: "Running", variant: "info" };
    }
    if (agent.latest_status) {
      return {
        label: String(agent.latest_status).toUpperCase(),
        variant: runStatusBadgeVariant(agent.latest_status),
      };
    }
    return { label: "Idle", variant: "neutral" };
  }

  const MAX_MD_BLOCK_DEPTH = 10;
  const MAX_MD_INLINE_DEPTH = 4;
  const MD_CLOSING_PUNCT_RE = /^[.,;:!?)}\]]/;
  const MD_FENCE_OPEN_RE = /^\s{0,3}(\x60{3,})([^\x60]*)$/;
  const MD_FENCE_CLOSE_RE = /^\s{0,3}(\x60{3,})\s*$/;
  const MD_HEADING_RE = /^\s{0,3}(#{1,6})(?:\s+(.*)|\s*)$/;
  const MD_HR_RE = /^\s{0,3}(?:(\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$/;
  const MD_BLOCKQUOTE_RE = /^\s{0,3}> ?(.*)$/;
  const MD_UL_ITEM_RE = /^([ \t]*)([-*+])\s+(.*)$/;
  const MD_OL_ITEM_RE = /^([ \t]*)(\d+)\.\s+(.*)$/;
  const MD_TASK_ITEM_RE = /^\[([ xX])\](?:\s+(.*)|)$/;
  const MD_TABLE_SEP_CELL_RE = /^:?-{1,}:?$/;

  function normalizeMarkdownInput(markdownText) {
    if (markdownText === null || markdownText === undefined) {
      return "";
    }
    return String(markdownText).replace(/\r\n?/g, "\n");
  }

  function getArtifactPreviewMode(role) {
    return state.artifactPreviewMode[role] === "raw" ? "raw" : "rendered";
  }

  function measureMarkdownIndent(indentStr) {
    let width = 0;
    for (let i = 0; i < indentStr.length; i += 1) {
      width += indentStr[i] === "\t" ? 2 : 1;
    }
    return width;
  }

  function parseMarkdownListItem(line) {
    const ulMatch = MD_UL_ITEM_RE.exec(line);
    if (ulMatch) {
      return {
        type: "ul",
        indent: measureMarkdownIndent(ulMatch[1]),
        start: 1,
        content: ulMatch[3],
      };
    }
    const olMatch = MD_OL_ITEM_RE.exec(line);
    if (olMatch) {
      const parsedStart = Number.parseInt(olMatch[2], 10);
      return {
        type: "ol",
        indent: measureMarkdownIndent(olMatch[1]),
        start: Number.isFinite(parsedStart) ? parsedStart : 1,
        content: olMatch[3],
      };
    }
    return null;
  }

  function splitMarkdownTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) {
      trimmed = trimmed.slice(1);
    }
    if (trimmed.endsWith("|")) {
      let slashCount = 0;
      for (let k = trimmed.length - 2; k >= 0 && trimmed[k] === "\\"; k -= 1) {
        slashCount += 1;
      }
      if (slashCount % 2 === 0) {
        trimmed = trimmed.slice(0, -1);
      }
    }

    const cells = [];
    let current = "";
    let i = 0;
    while (i < trimmed.length) {
      const ch = trimmed[i];
      if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
        current += "|";
        i += 2;
      } else if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "\\") {
        let end = i;
        while (end < trimmed.length && trimmed[end] === "\\") {
          end += 1;
        }
        const runLen = end - i;
        if (end < trimmed.length && trimmed[end] === "|") {
          current += "\\".repeat(Math.floor(runLen / 2));
          if (runLen % 2 === 1) {
            current += "|";
            i = end + 1;
          } else {
            i = end;
          }
        } else {
          current += trimmed.slice(i, end);
          i = end;
        }
      } else if (ch === "|") {
        cells.push(current.trim());
        current = "";
        i += 1;
      } else {
        current += ch;
        i += 1;
      }
    }
    cells.push(current.trim());
    return cells;
  }

  function parseMarkdownTableAlignments(separatorLine) {
    if (!separatorLine || !separatorLine.includes("|")) {
      return null;
    }
    const rawCells = splitMarkdownTableRow(separatorLine);
    if (rawCells.length === 0) {
      return null;
    }
    const alignments = [];
    for (const cell of rawCells) {
      if (!MD_TABLE_SEP_CELL_RE.test(cell)) {
        return null;
      }
      const leftColon = cell.startsWith(":");
      const rightColon = cell.endsWith(":");
      if (leftColon && rightColon) {
        alignments.push("center");
      } else if (rightColon) {
        alignments.push("right");
      } else if (leftColon) {
        alignments.push("left");
      } else {
        alignments.push(null);
      }
    }
    return alignments;
  }

  function isMarkdownTableStart(lines, idx) {
    if (idx + 1 >= lines.length) {
      return false;
    }
    const headerLine = lines[idx];
    if (!headerLine || !headerLine.includes("|")) {
      return false;
    }
    return parseMarkdownTableAlignments(lines[idx + 1]) !== null;
  }

  function isMarkdownBlockBoundary(lines, idx) {
    const line = lines[idx];
    if (!line || !line.trim()) {
      return true;
    }
    if (
      MD_FENCE_OPEN_RE.test(line) ||
      MD_HEADING_RE.test(line) ||
      MD_HR_RE.test(line) ||
      MD_BLOCKQUOTE_RE.test(line) ||
      parseMarkdownListItem(line) !== null ||
      isMarkdownTableStart(lines, idx)
    ) {
      return true;
    }
    return false;
  }

  function indexBacktickRuns(text) {
    const runsByLen = new Map();
    let i = 0;
    while (i < text.length) {
      if (text[i] === "`") {
        let end = i + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const len = end - i;
        let list = runsByLen.get(len);
        if (!list) {
          list = [];
          runsByLen.set(len, list);
        }
        list.push(i);
        i = end;
      } else {
        i += 1;
      }
    }
    return runsByLen;
  }

  function findNextBacktickRun(runsByLen, tickLen, minPos) {
    const positions = runsByLen.get(tickLen);
    if (!positions || positions.length === 0) {
      return -1;
    }
    let lo = 0;
    let hi = positions.length - 1;
    let ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (positions[mid] >= minPos) {
        ans = positions[mid];
        hi = mid - 1;
      } else {
        lo = mid + 1;
      }
    }
    return ans;
  }

  function findClosingBold(text, searchStart, runsByLen) {
    let pos = searchStart;
    let unmatchedSingleStar = false;

    while (pos < text.length) {
      if (text[pos] === "`") {
        let end = pos + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const tickLen = end - pos;
        const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
        if (closeTick !== -1) {
          pos = closeTick + tickLen;
          continue;
        }
        pos = end;
        continue;
      }

      if (text[pos] === "*") {
        let runEnd = pos + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - pos;
        if (runLen === 1) {
          const nextChar = pos + 1 < text.length ? text[pos + 1] : "";
          const prevChar = pos > searchStart ? text[pos - 1] : "";
          if (!unmatchedSingleStar && nextChar && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar)) {
            unmatchedSingleStar = true;
          } else if (unmatchedSingleStar && prevChar && !/\s/.test(prevChar)) {
            unmatchedSingleStar = false;
          }
          pos = runEnd;
          continue;
        }
        if (runLen >= 2 && runLen <= 3 && pos > searchStart && !/\s/.test(text[pos - 1])) {
          if (runLen === 3 && unmatchedSingleStar) {
            return pos + 1;
          }
          return pos;
        }
        pos = runEnd;
        continue;
      }

      pos += 1;
    }

    return -1;
  }

  function findClosingItalic(text, searchStart, runsByLen) {
    let pos = searchStart;
    while (pos < text.length) {
      if (text[pos] === "`") {
        let end = pos + 1;
        while (end < text.length && text[end] === "`") {
          end += 1;
        }
        const tickLen = end - pos;
        const closeTick = findNextBacktickRun(runsByLen, tickLen, end);
        if (closeTick !== -1) {
          pos = closeTick + tickLen;
          continue;
        }
        pos = end;
        continue;
      }

      if (text[pos] === "*") {
        let runEnd = pos + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - pos;
        if (runLen === 1) {
          if (pos > searchStart && !/\s/.test(text[pos - 1])) {
            return pos;
          }
          pos = runEnd;
          continue;
        }
        if (runLen === 2) {
          const nextChar = runEnd < text.length ? text[runEnd] : "";
          if (nextChar && !/\s/.test(nextChar) && nextChar !== "*") {
            const boldClose = findClosingBold(text, runEnd, runsByLen);
            if (boldClose !== -1) {
              pos = boldClose + 2;
              continue;
            }
          }
        }
        pos = runEnd;
        continue;
      }

      pos += 1;
    }

    return -1;
  }

  function renderInlineMarkdown(text, depth = 0) {
    const fragment = document.createDocumentFragment();
    if (!text) {
      return fragment;
    }
    if (depth >= MAX_MD_INLINE_DEPTH) {
      fragment.appendChild(document.createTextNode(text));
      return fragment;
    }

    const runsByLen = text.includes("`") ? indexBacktickRuns(text) : new Map();
    let boldUnavailable = false;
    let italicUnavailable = false;
    let plainBuf = "";
    let i = 0;

    const flushPlain = () => {
      if (plainBuf) {
        fragment.appendChild(document.createTextNode(plainBuf));
        plainBuf = "";
      }
    };

    while (i < text.length) {
      const ch = text[i];

      if (ch === "`") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "`") {
          runEnd += 1;
        }
        const tickLen = runEnd - i;
        const closePos = findNextBacktickRun(runsByLen, tickLen, runEnd);
        if (closePos !== -1) {
          let codeText = text.slice(runEnd, closePos);
          if (
            codeText.length >= 2 &&
            codeText.startsWith(" ") &&
            codeText.endsWith(" ") &&
            codeText.trim().length > 0
          ) {
            codeText = codeText.slice(1, -1);
          }
          flushPlain();
          fragment.appendChild(el("code", "md-inline-code", codeText));
          i = closePos + tickLen;
          continue;
        }
        plainBuf += text.slice(i, runEnd);
        i = runEnd;
        continue;
      }

      if (ch === "*") {
        let runEnd = i + 1;
        while (runEnd < text.length && text[runEnd] === "*") {
          runEnd += 1;
        }
        const runLen = runEnd - i;

        if (runLen >= 4) {
          plainBuf += text.slice(i, runEnd);
          i = runEnd;
          continue;
        }

        if (runLen >= 2 && !boldUnavailable) {
          const afterOpen = i + 2;
          const nextChar = afterOpen < text.length ? text[afterOpen] : "";
          const canOpenBold =
            runLen === 2
              ? Boolean(nextChar) && !/\s/.test(nextChar)
              : afterOpen + 1 < text.length && !/\s/.test(text[afterOpen + 1]);
          if (canOpenBold) {
            const closePos = findClosingBold(text, afterOpen, runsByLen);
            if (closePos !== -1 && closePos > afterOpen) {
              flushPlain();
              const strong = el("strong");
              strong.appendChild(renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1));
              fragment.appendChild(strong);
              i = closePos + 2;
              continue;
            }
            boldUnavailable = true;
          }
        }

        if (runLen === 1 && !italicUnavailable) {
          const afterOpen = i + 1;
          const nextChar = afterOpen < text.length ? text[afterOpen] : "";
          const canOpenItalic =
            Boolean(nextChar) && !/\s/.test(nextChar) && !MD_CLOSING_PUNCT_RE.test(nextChar);
          if (canOpenItalic) {
            const closePos = findClosingItalic(text, afterOpen, runsByLen);
            if (closePos !== -1 && closePos > afterOpen) {
              flushPlain();
              const em = el("em");
              em.appendChild(renderInlineMarkdown(text.slice(afterOpen, closePos), depth + 1));
              fragment.appendChild(em);
              i = closePos + 1;
              continue;
            }
            italicUnavailable = true;
          }
        }

        plainBuf += text.slice(i, runEnd);
        i = runEnd;
        continue;
      }

      plainBuf += ch;
      i += 1;
    }

    flushPlain();
    return fragment;
  }

  function buildMarkdownTable(lines, startIndex) {
    const headerCells = splitMarkdownTableRow(lines[startIndex]);
    const alignments = parseMarkdownTableAlignments(lines[startIndex + 1]) || [];
    const bodyRows = [];

    let idx = startIndex + 2;
    while (idx < lines.length) {
      const line = lines[idx];
      if (
        !line.trim() ||
        !line.includes("|") ||
        MD_FENCE_OPEN_RE.test(line) ||
        MD_HEADING_RE.test(line) ||
        MD_HR_RE.test(line) ||
        MD_BLOCKQUOTE_RE.test(line) ||
        parseMarkdownListItem(line) !== null
      ) {
        break;
      }
      bodyRows.push(splitMarkdownTableRow(line));
      idx += 1;
    }

    let colCount = Math.max(headerCells.length, alignments.length);
    for (const row of bodyRows) {
      if (row.length > colCount) {
        colCount = row.length;
      }
    }

    const wrap = el("div", "md-table-wrap");
    const table = el("table", "md-table");

    const thead = el("thead");
    const headRow = el("tr");
    for (let c = 0; c < colCount; c += 1) {
      const align = alignments[c] || null;
      const th = el("th", align ? `md-align-${align}` : "");
      th.scope = "col";
      if (align) {
        th.style.textAlign = align;
      }
      th.appendChild(renderInlineMarkdown(c < headerCells.length ? headerCells[c] : ""));
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of bodyRows) {
      const tr = el("tr");
      for (let c = 0; c < colCount; c += 1) {
        const align = alignments[c] || null;
        const td = el("td", align ? `md-align-${align}` : "");
        if (align) {
          td.style.textAlign = align;
        }
        td.appendChild(renderInlineMarkdown(c < row.length ? row[c] : ""));
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);

    return { element: wrap, nextIndex: idx };
  }

  function buildMarkdownList(lines, startIndex, baseIndent, depth) {
    const firstItem = parseMarkdownListItem(lines[startIndex]);
    const listType = firstItem.type;
    const listEl = el(listType, listType === "ul" ? "md-list md-ul" : "md-list md-ol");
    if (listType === "ol" && firstItem.start !== 1) {
      listEl.start = firstItem.start;
    }

    let idx = startIndex;
    let lastLi = null;
    let lastLabelTarget = null;

    while (idx < lines.length) {
      if (!lines[idx].trim()) {
        let lookahead = idx + 1;
        while (lookahead < lines.length && !lines[lookahead].trim()) {
          lookahead += 1;
        }
        if (lookahead >= lines.length) {
          idx = lookahead;
          break;
        }
        const nextItem = parseMarkdownListItem(lines[lookahead]);
        if (
          nextItem &&
          (nextItem.indent > baseIndent ||
            (nextItem.indent === baseIndent && nextItem.type === listType))
        ) {
          idx = lookahead;
          continue;
        }
        break;
      }

      const item = parseMarkdownListItem(lines[idx]);
      if (!item) {
        break;
      }
      if (item.indent < baseIndent) {
        break;
      }
      if (item.indent > baseIndent) {
        if (lastLi && depth < MAX_MD_BLOCK_DEPTH) {
          const nested = buildMarkdownList(lines, idx, item.indent, depth + 1);
          lastLi.appendChild(nested.element);
          idx = nested.nextIndex;
          continue;
        }
        break;
      }
      if (item.type !== listType) {
        break;
      }

      const li = el("li");
      let labelTarget = li;
      if (listType === "ul") {
        const taskMatch = MD_TASK_ITEM_RE.exec(item.content);
        if (taskMatch) {
          const isChecked = taskMatch[1].toLowerCase() === "x";
          li.className = "md-task-item";
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.className = "md-task-checkbox";
          checkbox.disabled = true;
          checkbox.checked = isChecked;
          checkbox.tabIndex = -1;
          checkbox.setAttribute("aria-label", isChecked ? "Completed task" : "Incomplete task");
          li.appendChild(checkbox);

          const labelSpan = el("span", "md-task-label");
          labelSpan.appendChild(renderInlineMarkdown(taskMatch[2] || ""));
          li.appendChild(labelSpan);
          labelTarget = labelSpan;
        } else {
          li.appendChild(renderInlineMarkdown(item.content));
        }
      } else {
        li.appendChild(renderInlineMarkdown(item.content));
      }

      listEl.appendChild(li);
      lastLi = li;
      lastLabelTarget = labelTarget;
      idx += 1;

      while (idx < lines.length) {
        const contLine = lines[idx];
        if (!contLine.trim()) {
          break;
        }
        if (
          parseMarkdownListItem(contLine) !== null ||
          MD_FENCE_OPEN_RE.test(contLine) ||
          MD_HEADING_RE.test(contLine) ||
          MD_HR_RE.test(contLine) ||
          MD_BLOCKQUOTE_RE.test(contLine) ||
          isMarkdownTableStart(lines, idx)
        ) {
          break;
        }
        const leadingMatch = /^([ \t]*)/.exec(contLine);
        const contIndent = leadingMatch ? measureMarkdownIndent(leadingMatch[1]) : 0;
        if (contIndent > baseIndent) {
          lastLabelTarget.appendChild(document.createTextNode(" "));
          lastLabelTarget.appendChild(renderInlineMarkdown(contLine.trim()));
          idx += 1;
        } else {
          break;
        }
      }
    }

    return { element: listEl, nextIndex: idx };
  }

  function parseMarkdownBlocks(lines, depth = 0) {
    const fragment = document.createDocumentFragment();
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (!line.trim()) {
        i += 1;
        continue;
      }

      const fenceMatch = MD_FENCE_OPEN_RE.exec(line);
      if (fenceMatch) {
        const fenceLen = fenceMatch[1].length;
        const langToken = fenceMatch[2].trim().split(/\s+/)[0] || "";
        const codeLines = [];
        i += 1;
        while (i < lines.length) {
          const closeMatch = MD_FENCE_CLOSE_RE.exec(lines[i]);
          if (closeMatch && closeMatch[1].length >= fenceLen) {
            i += 1;
            break;
          }
          codeLines.push(lines[i]);
          i += 1;
        }
        const pre = el("pre", "md-code-block");
        const code = el("code");
        if (langToken) {
          pre.setAttribute("data-lang", langToken);
          code.setAttribute("data-lang", langToken);
        }
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        fragment.appendChild(pre);
        continue;
      }

      const headingMatch = MD_HEADING_RE.exec(line);
      if (headingMatch) {
        const level = Math.min(6, Math.max(1, headingMatch[1].length));
        const rawHeading = (headingMatch[2] || "").replace(/\s+#+\s*$/, "").trim();
        const headingEl = el(`h${level}`, `md-h${level}`);
        headingEl.appendChild(renderInlineMarkdown(rawHeading));
        fragment.appendChild(headingEl);
        i += 1;
        continue;
      }

      if (MD_HR_RE.test(line)) {
        fragment.appendChild(el("hr", "md-hr"));
        i += 1;
        continue;
      }

      if (MD_BLOCKQUOTE_RE.test(line)) {
        const quoteLines = [];
        while (i < lines.length) {
          const quoteMatch = MD_BLOCKQUOTE_RE.exec(lines[i]);
          if (!quoteMatch) {
            break;
          }
          quoteLines.push(quoteMatch[1]);
          i += 1;
        }
        const blockquote = el("blockquote", "md-blockquote");
        if (depth < MAX_MD_BLOCK_DEPTH) {
          blockquote.appendChild(parseMarkdownBlocks(quoteLines, depth + 1));
        } else {
          const fallbackP = el("p");
          fallbackP.appendChild(renderInlineMarkdown(quoteLines.join(" ")));
          blockquote.appendChild(fallbackP);
        }
        fragment.appendChild(blockquote);
        continue;
      }

      if (isMarkdownTableStart(lines, i)) {
        const parsedTable = buildMarkdownTable(lines, i);
        fragment.appendChild(parsedTable.element);
        i = parsedTable.nextIndex;
        continue;
      }

      const listItem = parseMarkdownListItem(line);
      if (listItem) {
        const parsedList = buildMarkdownList(lines, i, listItem.indent, depth);
        fragment.appendChild(parsedList.element);
        i = parsedList.nextIndex;
        continue;
      }

      const paragraphLines = [line.trim()];
      i += 1;
      while (i < lines.length && !isMarkdownBlockBoundary(lines, i)) {
        paragraphLines.push(lines[i].trim());
        i += 1;
      }
      const p = el("p");
      p.appendChild(renderInlineMarkdown(paragraphLines.join(" ")));
      fragment.appendChild(p);
    }

    return fragment;
  }

  function renderMarkdownToFragment(markdownText) {
    const normalized = normalizeMarkdownInput(markdownText);
    if (!normalized.trim()) {
      const emptyFrag = document.createDocumentFragment();
      emptyFrag.appendChild(el("p", "md-empty", "(Empty file)"));
      return emptyFrag;
    }
    const lines = normalized.split("\n");
    return parseMarkdownBlocks(lines, 0);
  }

  function createArtifactPreviewElement(artifact, mode) {
    const normalizedMode = mode === "raw" ? "raw" : "rendered";
    const normalizedText = normalizeMarkdownInput(artifact ? artifact.preview : "");
    if (normalizedMode === "raw") {
      const pre = el(
        "pre",
        "artifact-preview artifact-preview-raw mono",
        normalizedText.trim() ? normalizedText : "(Empty file)"
      );
      pre.setAttribute("data-preview-mode", "raw");
      return pre;
    }
    const rendered = el("div", "artifact-preview artifact-preview-rendered md-preview");
    rendered.setAttribute("data-preview-mode", "rendered");
    rendered.appendChild(renderMarkdownToFragment(normalizedText));
    return rendered;
  }

  function renderAgentView(agent) {
    const container = els.agentContainers[agent.role];
    if (!container) {
      return;
    }

    const tabBadge = els.tabStatusBadges[agent.role];
    const badgeMeta = agentStatusBadgeMeta(agent);
    if (tabBadge) {
      tabBadge.textContent = badgeMeta.label;
      tabBadge.className = `badge badge-${badgeMeta.variant} tab-badge`;
    }

    clearNode(container);

    // Window 1: Agent Summary & Latest Activity
    const summaryPanel = el("section", "panel agent-summary-panel");
    const summaryHeader = el("div", "panel-header");
    const titleWrap = el("div", "panel-title-wrap");
    titleWrap.appendChild(el("h2", "panel-title", `${agent.label} Agent`));
    titleWrap.appendChild(el("span", "panel-meta", agent.description));
    summaryHeader.appendChild(titleWrap);

    const headerBadges = el("div", "workspace-badges");
    headerBadges.appendChild(el("span", "badge badge-neutral mono", agent.artifact_filename));
    if (agent.is_running) {
      headerBadges.appendChild(el("span", "badge badge-info", "Running"));
    }
    if (agent.latest_status) {
      headerBadges.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(agent.latest_status)}`,
          String(agent.latest_status).toUpperCase()
        )
      );
    } else if (!agent.is_running) {
      headerBadges.appendChild(el("span", "badge badge-neutral", "Idle"));
    }
    summaryHeader.appendChild(headerBadges);
    summaryPanel.appendChild(summaryHeader);

    const summaryBody = el("div", "panel-body agent-summary-body");

    const kpiStrip = el("div", "kpi-strip");
    const activeCount =
      (agent.active_processes ? agent.active_processes.length : 0) +
      (agent.active_containers ? agent.active_containers.length : 0);

    const kpis = [
      {
        label: "Total Runs",
        value: String(agent.total_runs),
        sub: "Recorded telemetry runs",
      },
      {
        label: "OK / Pass",
        value: String(agent.ok_count + agent.pass_count),
        sub: `OK: ${agent.ok_count} · Pass: ${agent.pass_count}`,
      },
      {
        label: "Fail",
        value: String(agent.fail_count),
        sub: "Failed / error runs",
      },
      {
        label: "Success Rate",
        value:
          agent.success_rate_percent !== null ? formatPercent(agent.success_rate_percent) : "N/A",
        sub:
          activeCount > 0
            ? `${activeCount} active workload${activeCount === 1 ? "" : "s"}`
            : "No active workloads",
      },
    ];

    for (const kpi of kpis) {
      const card = el("div", "kpi-card");
      card.appendChild(el("span", "kpi-label", kpi.label));
      card.appendChild(el("span", "kpi-value mono", kpi.value));
      card.appendChild(el("span", "kpi-sub", kpi.sub));
      kpiStrip.appendChild(card);
    }
    summaryBody.appendChild(kpiStrip);

    const latestBox = el("div", "agent-latest-box");
    const latestHeader = el("div", "agent-latest-header");
    latestHeader.appendChild(el("span", "agent-latest-title", "Latest Activity"));

    if (agent.latest_run) {
      const latestMeta = el("div", "workspace-badges");
      latestMeta.appendChild(
        el("span", "panel-meta mono", formatTimestamp(agent.latest_run.ts))
      );
      latestMeta.appendChild(el("span", "badge badge-neutral mono", agent.latest_run.project));
      latestMeta.appendChild(
        el(
          "span",
          `badge badge-${runStatusBadgeVariant(agent.latest_run.status)}`,
          String(agent.latest_run.status).toUpperCase()
        )
      );
      latestHeader.appendChild(latestMeta);
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        el("p", "agent-latest-notes", agent.latest_run.notes || "No notes recorded for this run.")
      );
    } else {
      latestBox.appendChild(latestHeader);
      latestBox.appendChild(
        el("p", "agent-latest-notes", `No ${agent.label} runs recorded in runs.jsonl yet.`)
      );
    }
    summaryBody.appendChild(latestBox);
    summaryPanel.appendChild(summaryBody);
    container.appendChild(summaryPanel);

    // Window 2 (Left): Matching Live Workloads & Run History
    const activityPanel = el("section", "panel agent-activity-panel");
    const activityHeader = el("div", "panel-header");
    const activityTitleWrap = el("div", "panel-title-wrap");
    activityTitleWrap.appendChild(el("h3", "panel-title", "Process & Run History"));
    activityTitleWrap.appendChild(
      el("span", "panel-meta mono", `${agent.runs.length} of ${agent.total_runs} runs`)
    );
    activityHeader.appendChild(activityTitleWrap);
    activityHeader.appendChild(
      el(
        "span",
        `badge ${agent.is_running ? "badge-info" : "badge-neutral"}`,
        agent.is_running ? `${activeCount} Active` : "Idle"
      )
    );
    activityPanel.appendChild(activityHeader);

    const activityBody = el("div", "panel-body agent-section-stack");

    // Live Workloads subsection
    const workloadsSub = el("div", "agent-subsection");
    const workloadsSubHeader = el("div", "agent-subsection-header");
    workloadsSubHeader.appendChild(el("h4", "agent-subsection-title", "Live Workloads"));
    const expectedText =
      agent.workload_categories && agent.workload_categories.length > 0
        ? `Monitors: ${agent.workload_categories.join(", ")}`
        : "Orchestrator role";
    workloadsSubHeader.appendChild(el("span", "panel-meta mono", expectedText));
    workloadsSub.appendChild(workloadsSubHeader);

    const hasAgentProcesses = agent.active_processes && agent.active_processes.length > 0;
    const hasAgentContainers = agent.active_containers && agent.active_containers.length > 0;

    if (!hasAgentProcesses && !hasAgentContainers) {
      const idleBox = el("div", "empty-state");
      idleBox.appendChild(el("span", "badge badge-neutral", "Idle"));
      idleBox.appendChild(
        el(
          "span",
          "empty-state-title",
          agent.workload_categories && agent.workload_categories.length > 0
            ? `No active ${agent.workload_categories.join(" / ")} workloads`
            : "Orchestration runs are tracked via telemetry and SPEC.md"
        )
      );
      workloadsSub.appendChild(idleBox);
    } else {
      const list = el("div", "workloads-list");
      for (const proc of agent.active_processes || []) {
        list.appendChild(createWorkloadProcessItem(proc));
      }
      for (const cont of agent.active_containers || []) {
        list.appendChild(createWorkloadContainerItem(cont));
      }
      workloadsSub.appendChild(list);
    }
    activityBody.appendChild(workloadsSub);

    // Run History subsection
    const historySub = el("div", "agent-subsection");
    const historySubHeader = el("div", "agent-subsection-header");
    historySubHeader.appendChild(el("h4", "agent-subsection-title", "Recent Runs"));
    historySubHeader.appendChild(el("span", "panel-meta mono", `role=${agent.role}`));
    historySub.appendChild(historySubHeader);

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
    if (!agent.runs || agent.runs.length === 0) {
      const emptyRow = el("tr");
      const emptyCell = el("td", "table-empty", `No ${agent.label} runs recorded yet.`);
      emptyCell.colSpan = 4;
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
    } else {
      for (const run of agent.runs) {
        const row = el("tr");
        row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
        row.appendChild(el("td", "cell-project mono", run.project));

        const statusCell = el("td");
        statusCell.appendChild(
          el(
            "span",
            `badge badge-${runStatusBadgeVariant(run.status)}`,
            String(run.status).toUpperCase()
          )
        );
        row.appendChild(statusCell);
        row.appendChild(el("td", "cell-notes", run.notes || "—"));
        tbody.appendChild(row);
      }
    }
    table.appendChild(tbody);
    tableScroll.appendChild(table);
    historySub.appendChild(tableScroll);
    activityBody.appendChild(historySub);

    activityPanel.appendChild(activityBody);
    container.appendChild(activityPanel);

    // Window 3 (Right): .agent-board Document Preview
    const artifactPanel = el("section", "panel agent-artifact-panel");
    const artifactHeader = el("div", "panel-header");
    const artifactTitleWrap = el("div", "panel-title-wrap");
    artifactTitleWrap.appendChild(el("h3", "panel-title", `${agent.artifact_filename} Preview`));
    const artifacts = agent.artifacts || [];
    artifactTitleWrap.appendChild(
      el(
        "span",
        "panel-meta mono",
        `${artifacts.length} project${artifacts.length === 1 ? "" : "s"}`
      )
    );
    artifactHeader.appendChild(artifactTitleWrap);

    let activeArtifact = null;
    if (artifacts.length > 0) {
      const preferredProject = state.selectedArtifactProject[agent.role];
      activeArtifact =
        artifacts.find((item) => item.project === preferredProject) || artifacts[0];
      state.selectedArtifactProject[agent.role] = activeArtifact.project;
    }

    const artifactHeaderActions = el("div", "artifact-header-actions");
    const currentPreviewMode = getArtifactPreviewMode(agent.role);
    let renderedModeBtn = null;
    let rawModeBtn = null;

    if (activeArtifact && !activeArtifact.error) {
      const modeToggle = el("div", "artifact-mode-toggle");
      modeToggle.setAttribute("role", "group");
      modeToggle.setAttribute("aria-label", `${agent.artifact_filename} preview display mode`);

      renderedModeBtn = el(
        "button",
        `artifact-mode-btn${currentPreviewMode === "rendered" ? " is-active" : ""}`,
        "Rendered"
      );
      renderedModeBtn.type = "button";
      renderedModeBtn.setAttribute("data-preview-mode", "rendered");
      renderedModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "rendered"));

      rawModeBtn = el(
        "button",
        `artifact-mode-btn${currentPreviewMode === "raw" ? " is-active" : ""}`,
        "Raw"
      );
      rawModeBtn.type = "button";
      rawModeBtn.setAttribute("data-preview-mode", "raw");
      rawModeBtn.setAttribute("aria-pressed", String(currentPreviewMode === "raw"));

      modeToggle.appendChild(renderedModeBtn);
      modeToggle.appendChild(rawModeBtn);
      artifactHeaderActions.appendChild(modeToggle);
    }

    artifactHeaderActions.appendChild(
      el(
        "span",
        `badge ${artifacts.length > 0 ? "badge-ok" : "badge-neutral"}`,
        artifacts.length > 0 ? "Available" : "None"
      )
    );
    artifactHeader.appendChild(artifactHeaderActions);
    artifactPanel.appendChild(artifactHeader);

    const artifactBody = el("div", "panel-body");

    if (artifacts.length === 0) {
      const emptyDoc = el("div", "empty-state");
      emptyDoc.appendChild(el("span", "badge badge-neutral", "No Document"));
      emptyDoc.appendChild(
        el(
          "span",
          "empty-state-title",
          `No workspace project currently has .agent-board/${agent.artifact_filename}`
        )
      );
      artifactBody.appendChild(emptyDoc);
    } else {
      if (artifacts.length > 1) {
        const projectTabs = el("div", "artifact-project-tabs");
        projectTabs.setAttribute("role", "group");
        projectTabs.setAttribute("aria-label", `Select project for ${agent.artifact_filename}`);
        for (const item of artifacts) {
          const btn = el(
            "button",
            `artifact-project-btn${item.project === activeArtifact.project ? " is-active" : ""}`,
            item.project
          );
          btn.type = "button";
          btn.setAttribute("aria-pressed", String(item.project === activeArtifact.project));
          btn.addEventListener("click", () => {
            state.selectedArtifactProject[agent.role] = item.project;
            renderAgentView(agent);
          });
          projectTabs.appendChild(btn);
        }
        artifactBody.appendChild(projectTabs);
      }

      const metaBar = el("div", "artifact-meta-bar");
      const metaLeft = el("div", "workspace-badges");
      metaLeft.appendChild(el("span", "badge badge-info mono", activeArtifact.project));
      metaLeft.appendChild(el("span", "mono", activeArtifact.relative_path));
      if (activeArtifact.truncated) {
        metaLeft.appendChild(el("span", "badge badge-warn", "Truncated preview"));
      }
      metaBar.appendChild(metaLeft);

      const metaDetails = [];
      if (activeArtifact.updated_at) {
        metaDetails.push(`Updated ${formatTimestamp(activeArtifact.updated_at)}`);
      }
      if (!activeArtifact.error) {
        metaDetails.push(
          `${activeArtifact.line_count} lines · ${formatBytes(activeArtifact.size_bytes)}`
        );
      }
      metaBar.appendChild(el("span", "mono", metaDetails.join(" · ")));
      artifactBody.appendChild(metaBar);

      if (activeArtifact.related_files && activeArtifact.related_files.length > 0) {
        const screenshotsRow = el("div", "board-files-row");
        screenshotsRow.style.marginBottom = "10px";
        screenshotsRow.appendChild(el("span", "board-label", "Screenshots:"));
        for (const filePath of activeArtifact.related_files) {
          screenshotsRow.appendChild(el("span", "file-chip", filePath));
        }
        artifactBody.appendChild(screenshotsRow);
      }

      if (activeArtifact.error) {
        artifactBody.appendChild(el("div", "alert-banner alert-danger", activeArtifact.error));
      } else {
        let previewNode = createArtifactPreviewElement(activeArtifact, currentPreviewMode);
        artifactBody.appendChild(previewNode);

        const applyPreviewMode = (nextMode) => {
          const resolvedMode = nextMode === "raw" ? "raw" : "rendered";
          state.artifactPreviewMode[agent.role] = resolvedMode;
          const isRendered = resolvedMode === "rendered";
          if (renderedModeBtn) {
            renderedModeBtn.classList.toggle("is-active", isRendered);
            renderedModeBtn.setAttribute("aria-pressed", String(isRendered));
          }
          if (rawModeBtn) {
            rawModeBtn.classList.toggle("is-active", !isRendered);
            rawModeBtn.setAttribute("aria-pressed", String(!isRendered));
          }
          if (previewNode.getAttribute("data-preview-mode") !== resolvedMode) {
            const nextPreview = createArtifactPreviewElement(activeArtifact, resolvedMode);
            previewNode.replaceWith(nextPreview);
            previewNode = nextPreview;
          }
        };

        if (renderedModeBtn) {
          renderedModeBtn.addEventListener("click", () => {
            applyPreviewMode("rendered");
          });
        }
        if (rawModeBtn) {
          rawModeBtn.addEventListener("click", () => {
            applyPreviewMode("raw");
          });
        }
      }
    }

    artifactPanel.appendChild(artifactBody);
    container.appendChild(artifactPanel);
  }

  function renderAgents(agentsPayload) {
    if (!agentsPayload || !Array.isArray(agentsPayload.agents)) {
      return;
    }
    state.latestAgents = agentsPayload;
    for (const agent of agentsPayload.agents) {
      renderAgentView(agent);
    }
  }

  function ticketStatusVariant(status) {
    const s = String(status || "").trim().toLowerCase();
    if (s === "done") return "ok";
    if (s === "blocked") return "danger";
    if (s === "in_progress" || s === "in_review") return "warn";
    if (s === "open") return "info";
    return "neutral";
  }

  function findLatestCrewRunForTicket(ticketId) {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    return runs.find((run) => run.ticket_id === ticketId) || null;
  }

  function findActiveCrewRunForProject(project) {
    const runs = state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
    return runs.find((run) => run.status === "running" && run.project === project) || null;
  }

  function renderBossCrewControls(detail) {
    if (!els.bossStartCrewBtn || !els.bossCrewStatusBadge) {
      return;
    }
    if (!detail) {
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Start Crew";
      setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
      if (els.bossCrewLogBox) {
        els.bossCrewLogBox.classList.add("hidden");
      }
      return;
    }

    const ticketRun = findLatestCrewRunForTicket(detail.id);
    const activeProjectRun = findActiveCrewRunForProject(detail.project);
    const isThisRunning = Boolean(ticketRun && ticketRun.status === "running");
    const isOtherRunning = Boolean(activeProjectRun && activeProjectRun.ticket_id !== detail.id);
    const isDone = detail.status === "done";

    if (isThisRunning) {
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Crew Running…";
      setBadge(
        els.bossCrewStatusBadge,
        `Running${ticketRun.pid ? ` · PID ${ticketRun.pid}` : ""}`,
        "info"
      );
    } else if (isOtherRunning) {
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Project Busy";
      setBadge(
        els.bossCrewStatusBadge,
        `Busy on ${activeProjectRun.ticket_key}`,
        "warn"
      );
    } else if (isDone) {
      els.bossStartCrewBtn.disabled = true;
      els.bossStartCrewBtn.textContent = "Completed";
      if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(els.bossCrewStatusBadge, "Shipped (exit 0)", "ok");
      } else {
        setBadge(els.bossCrewStatusBadge, "Ticket Done", "ok");
      }
    } else {
      els.bossStartCrewBtn.disabled = false;
      els.bossStartCrewBtn.textContent = "Start Crew";
      if (ticketRun && ticketRun.status === "failed") {
        setBadge(
          els.bossCrewStatusBadge,
          `Last run failed (exit ${ticketRun.exit_code ?? "?"})`,
          "danger"
        );
      } else if (ticketRun && ticketRun.status === "succeeded") {
        setBadge(els.bossCrewStatusBadge, "Last run succeeded", "ok");
      } else {
        setBadge(els.bossCrewStatusBadge, "Ready", "neutral");
      }
    }

    if (els.bossCrewLogBox && els.bossCrewLogTail && els.bossCrewLogMeta) {
      const displayRun = ticketRun || activeProjectRun;
      if (displayRun) {
        els.bossCrewLogBox.classList.remove("hidden");
        const metaParts = [
          displayRun.ticket_key,
          displayRun.status.toUpperCase(),
          displayRun.pid ? `PID ${displayRun.pid}` : null,
          `Started ${formatTimestamp(displayRun.started_at)}`,
        ].filter(Boolean);
        els.bossCrewLogMeta.textContent = metaParts.join(" · ");
        els.bossCrewLogTail.textContent =
          displayRun.log_tail && displayRun.log_tail.trim()
            ? displayRun.log_tail
            : "Crew launched — waiting for log output…";
        els.bossCrewLogTail.scrollTop = els.bossCrewLogTail.scrollHeight;
      } else {
        els.bossCrewLogBox.classList.add("hidden");
      }
    }
  }

  function renderCrewRuns(crewPayload) {
    if (!crewPayload) {
      return;
    }
    state.latestCrew = crewPayload;
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    if (state.selectedBossTicketDetail) {
      renderBossCrewControls(state.selectedBossTicketDetail);
    }
  }

  async function handleStartCrewClick() {
    if (!state.selectedBossTicketDetail) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    setNotice(els.bossCrewNotice, null);
    els.bossStartCrewBtn.disabled = true;
    els.bossStartCrewBtn.textContent = "Starting…";

    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(String(detail.id))}/start-crew`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({
            skip_ui: Boolean(els.bossCrewSkipUi && els.bossCrewSkipUi.checked),
          }),
        }
      );
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        const errMsg =
          body && typeof body.detail === "string"
            ? body.detail
            : `Failed to start crew (HTTP ${response.status})`;
        throw new Error(errMsg);
      }

      const existingRuns =
        state.latestCrew && Array.isArray(state.latestCrew.runs) ? state.latestCrew.runs : [];
      state.latestCrew = {
        status: "ok",
        error: null,
        active_projects: Array.from(
          new Set([...(state.latestCrew?.active_projects || []), body.project])
        ).sort(),
        runs: [body, ...existingRuns],
      };

      setNotice(
        els.bossCrewNotice,
        `Launched nostromo-crew for ${body.ticket_key} (PID ${body.pid ?? "?"}). Output refreshes automatically.`
      );
      if (state.latestTickets) {
        renderBossTicketList(state.latestTickets);
      }
      renderBossCrewControls(detail);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to start agent crew";
      setNotice(els.bossCrewNotice, message, true);
      renderBossCrewControls(detail);
    }
  }

  function renderBossTicketDetail(detail) {
    if (!els.bossDialogueDetail || !els.bossDialogueEmpty) {
      return;
    }
    if (!detail) {
      els.bossDialogueDetail.classList.add("hidden");
      els.bossDialogueEmpty.classList.remove("hidden");
      renderBossCrewControls(null);
      return;
    }

    els.bossDialogueEmpty.classList.add("hidden");
    els.bossDialogueDetail.classList.remove("hidden");
    setNotice(els.bossDialogueError, null);
    renderBossCrewControls(detail);

    els.bossTicketKey.textContent = detail.ticket_key;
    els.bossTicketProject.textContent = detail.project;
    els.bossTicketType.textContent = detail.type;
    setBadge(els.bossTicketStatus, detail.status, ticketStatusVariant(detail.status));
    els.bossTicketTitle.textContent = detail.title;

    clearNode(els.bossTicketBranchRow);
    if (detail.branch) {
      els.bossTicketBranchRow.appendChild(el("span", "file-chip", `branch: ${detail.branch}`));
    }
    if (detail.commit_hash) {
      els.bossTicketBranchRow.appendChild(el("span", "file-chip", `commit: ${detail.commit_hash}`));
    }
    els.bossTicketDescription.textContent =
      detail.description && detail.description.trim()
        ? detail.description
        : "No initial description provided by the ticket author.";

    const allEntries = Array.isArray(detail.context) ? detail.context : [];
    const dialogueEntries = allEntries.filter(
      (entry) => entry.kind === "comment" && (entry.role === "boss" || entry.role === "user")
    );
    const visibleEntries =
      state.bossDialogueMode === "chat" ? dialogueEntries : allEntries;

    if (els.bossDialogueModeChat) {
      const isChat = state.bossDialogueMode === "chat";
      els.bossDialogueModeChat.classList.toggle("is-active", isChat);
      els.bossDialogueModeChat.setAttribute("aria-pressed", String(isChat));
    }
    if (els.bossDialogueModeAll) {
      const isAll = state.bossDialogueMode === "all";
      els.bossDialogueModeAll.classList.toggle("is-active", isAll);
      els.bossDialogueModeAll.setAttribute("aria-pressed", String(isAll));
    }

    els.bossDialogueCount.textContent =
      state.bossDialogueMode === "chat"
        ? `${dialogueEntries.length} dialogue (${allEntries.length} total)`
        : `${allEntries.length} timeline entries`;

    clearNode(els.bossDialogueThread);
    if (visibleEntries.length === 0) {
      const emptyLi = el("li", "empty-state");
      emptyLi.appendChild(
        el(
          "span",
          "empty-state-title",
          state.bossDialogueMode === "chat"
            ? "No Boss ↔ Author dialogue yet — ask the author about the reasoning below."
            : "No timeline entries recorded yet."
        )
      );
      els.bossDialogueThread.appendChild(emptyLi);
      return;
    }

    for (const entry of visibleEntries) {
      const roleClass =
        entry.role === "boss" ? "is-boss" : entry.role === "user" ? "is-user" : "";
      const li = el("li", `boss-dialogue-msg ${roleClass}`.trim());

      const hdr = el("div", "boss-dialogue-msg-header");
      const badges = el("div", "workspace-badges");
      const roleVariant =
        entry.role === "boss" ? "info" : entry.role === "user" ? "ok" : "neutral";
      const roleLabel = entry.role === "user" ? "author (user)" : entry.role;
      badges.appendChild(el("span", `badge badge-${roleVariant}`, roleLabel));
      badges.appendChild(el("span", "badge badge-neutral", entry.kind));
      if (entry.artifact_path) {
        badges.appendChild(el("span", "file-chip", entry.artifact_path));
      }
      hdr.appendChild(badges);
      hdr.appendChild(el("span", "panel-meta mono", formatTimestamp(entry.created_at)));

      li.appendChild(hdr);
      li.appendChild(el("p", "boss-dialogue-msg-body", entry.content));
      els.bossDialogueThread.appendChild(li);
    }
  }

  async function selectBossTicket(ticketId) {
    state.selectedBossTicketId = ticketId;
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    setNotice(els.bossDialogueError, null);
    try {
      const response = await fetch(`/api/tickets/${encodeURIComponent(String(ticketId))}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Failed to load ticket ${ticketId} (HTTP ${response.status})`);
      }
      const detail = await response.json();
      state.selectedBossTicketDetail = detail;
      renderBossTicketDetail(detail);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to load ticket details";
      setNotice(els.bossDialogueError, message, true);
    }
  }

  function renderBossTicketList(ticketsPayload) {
    if (!els.bossTicketList || !els.bossTicketsStatusBar) {
      return;
    }
    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    const byStatus = ticketsPayload.by_status || {};

    clearNode(els.bossTicketsStatusBar);
    const statusChoices = [
      { key: "", label: `All (${ticketsPayload.total || 0})` },
      { key: "open", label: `open (${byStatus.open || 0})` },
      { key: "in_progress", label: `in_progress (${byStatus.in_progress || 0})` },
      { key: "in_review", label: `in_review (${byStatus.in_review || 0})` },
      { key: "blocked", label: `blocked (${byStatus.blocked || 0})` },
      { key: "done", label: `done (${byStatus.done || 0})` },
    ];
    for (const item of statusChoices) {
      const isSelected = state.bossTicketStatusFilter === item.key;
      const btn = el(
        "button",
        `artifact-project-btn${isSelected ? " is-active" : ""}`,
        item.label
      );
      btn.type = "button";
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.addEventListener("click", () => {
        state.bossTicketStatusFilter = item.key;
        renderBossTicketList(ticketsPayload);
      });
      els.bossTicketsStatusBar.appendChild(btn);
    }

    const filtered = state.bossTicketStatusFilter
      ? allTickets.filter((t) => t.status === state.bossTicketStatusFilter)
      : allTickets;

    clearNode(els.bossTicketList);
    if (filtered.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-neutral", "Empty"));
      empty.appendChild(
        el(
          "span",
          "empty-state-title",
          ticketsPayload.status === "unavailable"
            ? "Ticket service is currently offline."
            : "No tickets match this status filter."
        )
      );
      els.bossTicketList.appendChild(empty);
      return;
    }

    for (const ticket of filtered) {
      const isSelected = state.selectedBossTicketId === ticket.id;
      const card = el("button", `boss-ticket-card${isSelected ? " is-selected" : ""}`);
      card.type = "button";
      card.setAttribute("role", "listitem");

      const top = el("div", "boss-ticket-card-top");
      const leftBadges = el("div", "workspace-badges");
      leftBadges.appendChild(el("span", "badge badge-info mono", ticket.ticket_key));
      leftBadges.appendChild(el("span", "badge badge-neutral mono", ticket.project));
      leftBadges.appendChild(el("span", "badge badge-neutral", ticket.type));
      top.appendChild(leftBadges);
      const rightBadges = el("div", "workspace-badges");
      const activeRun = findLatestCrewRunForTicket(ticket.id);
      if (activeRun && activeRun.status === "running") {
        rightBadges.appendChild(el("span", "badge badge-info", "Crew Running"));
      }
      rightBadges.appendChild(
        el("span", `badge badge-${ticketStatusVariant(ticket.status)}`, ticket.status)
      );
      top.appendChild(rightBadges);

      card.appendChild(top);
      card.appendChild(el("p", "boss-ticket-card-title", ticket.title));
      if (ticket.branch) {
        card.appendChild(el("span", "boss-ticket-card-branch mono", ticket.branch));
      }
      card.addEventListener("click", () => {
        void selectBossTicket(ticket.id);
      });
      els.bossTicketList.appendChild(card);
    }
  }

  function renderBossTicketsOverview(ticketsPayload) {
    if (!ticketsPayload || !els.bossTicketsStatusBadge) {
      return;
    }
    state.latestTickets = ticketsPayload;
    const statusInfo = collectorStatusMeta(ticketsPayload.status);
    setBadge(els.bossTicketsStatusBadge, statusInfo.label, statusInfo.variant);
    const byStatus = ticketsPayload.by_status || {};
    els.bossTicketsSummary.textContent = `${ticketsPayload.total} tickets · ${byStatus.open || 0} open · ${byStatus.in_progress || 0} in progress · ${byStatus.done || 0} done`;
    setNotice(
      els.bossTicketsNotice,
      ticketsPayload.error,
      ticketsPayload.status === "unavailable"
    );

    renderBossTicketList(ticketsPayload);

    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    if (allTickets.length === 0) {
      state.selectedBossTicketId = null;
      state.selectedBossTicketDetail = null;
      renderBossTicketDetail(null);
      return;
    }

    const stillExists = allTickets.some((t) => t.id === state.selectedBossTicketId);
    if (!stillExists) {
      const preferred = allTickets.find((t) => t.status === "open") || allTickets[0];
      void selectBossTicket(preferred.id);
    } else if (state.activeTab === "boss" && state.selectedBossTicketId !== null) {
      void selectBossTicket(state.selectedBossTicketId);
    }
  }

  async function handleBossDialogueSubmit(event) {
    event.preventDefault();
    if (!state.selectedBossTicketDetail) {
      return;
    }
    setNotice(els.bossDialogueError, null);
    const content = els.bossDialogueInput.value;
    if (!content.trim()) {
      setNotice(els.bossDialogueError, "Dialogue message cannot be empty.", true);
      els.bossDialogueInput.focus();
      return;
    }
    const role = els.bossDialogueRole.value === "user" ? "user" : "boss";
    els.bossDialogueSubmitBtn.disabled = true;
    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(String(state.selectedBossTicketDetail.id))}/dialogue`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({ role, content }),
        }
      );
      if (!response.ok) {
        throw new Error(`Failed to send dialogue message (HTTP ${response.status})`);
      }
      const entry = await response.json();
      els.bossDialogueInput.value = "";
      state.selectedBossTicketDetail = {
        ...state.selectedBossTicketDetail,
        updated_at: entry.created_at,
        context: [...(state.selectedBossTicketDetail.context || []), entry],
      };
      renderBossTicketDetail(state.selectedBossTicketDetail);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to post dialogue message";
      setNotice(els.bossDialogueError, message, true);
    } finally {
      els.bossDialogueSubmitBtn.disabled = false;
    }
  }

  function setActiveTab(tabId, { focusTab = false, updateHash = true } = {}) {
    const resolved = VALID_TABS.has(tabId) ? tabId : "overview";
    state.activeTab = resolved;

    for (const btn of els.tabButtons) {
      const isSelected = btn.dataset.tab === resolved;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-selected", String(isSelected));
      btn.tabIndex = isSelected ? 0 : -1;
      if (isSelected && focusTab) {
        btn.focus();
      }
    }

    for (const [id, panel] of Object.entries(els.tabPanels)) {
      if (!panel) {
        continue;
      }
      const isVisible = id === resolved;
      panel.classList.toggle("hidden", !isVisible);
      panel.hidden = !isVisible;
    }

    if (updateHash && window.location.hash !== `#${resolved}`) {
      window.history.replaceState(null, "", `#${resolved}`);
    }
  }

  function resolveInitialTabFromHash() {
    const rawHash = window.location.hash.replace(/^#/, "").trim().toLowerCase();
    return VALID_TABS.has(rawHash) ? rawHash : "overview";
  }

  function updateOverallHealth(dashboard) {
    const statuses = [
      dashboard.metrics.status,
      dashboard.workspaces.status,
      dashboard.telemetry.status,
      dashboard.workloads.status,
    ];
    if (dashboard.agents && dashboard.agents.status) {
      statuses.push(dashboard.agents.status);
    }
    if (statuses.every((s) => s === "ok")) {
      setBadge(els.overallHealthBadge, "Healthy", "ok");
    } else if (statuses.every((s) => s === "unavailable")) {
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
    } else {
      setBadge(els.overallHealthBadge, "Degraded", "warn");
    }
  }

  function buildTelemetryQuery() {
    const params = new URLSearchParams();
    if (state.filters.project) {
      params.set("project", state.filters.project);
    }
    if (state.filters.role) {
      params.set("role", state.filters.role);
    }
    if (state.filters.status) {
      params.set("status", state.filters.status);
    }
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }

  async function refreshDashboard() {
    if (state.isRefreshing) {
      return;
    }
    state.isRefreshing = true;
    els.refreshBtn.disabled = true;
    els.refreshBtn.textContent = "Refreshing…";

    try {
      const response = await fetch(`/api/dashboard${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Dashboard request failed with HTTP ${response.status}`);
      }
      const data = await response.json();

      setNotice(els.globalErrorBanner, null);
      els.lastUpdated.textContent = formatTimestamp(data.generated_at);
      els.lastUpdated.setAttribute("datetime", data.generated_at || "");

      updateOverallHealth(data);
      renderMetrics(data.metrics);
      renderWorkspaces(data.workspaces);
      renderTelemetry(data.telemetry);
      renderWorkloads(data.workloads);
      renderAgents(data.agents);
      renderCrewRuns(data.crew);
      renderBossTicketsOverview(data.tickets);
      renderFooter(data);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to refresh dashboard data";
      setNotice(els.globalErrorBanner, message, true);
      setBadge(els.overallHealthBadge, "Unavailable", "danger");
      if (els.footerGitCommit && els.footerGitCommit.textContent === "—") {
        els.footerGitCommit.textContent = "N/A";
      }
      if (els.footerHostUptime && els.footerHostUptime.textContent === "—") {
        els.footerHostUptime.textContent = "N/A";
      }
    } finally {
      state.isRefreshing = false;
      els.refreshBtn.disabled = false;
      els.refreshBtn.textContent = "Refresh";
    }
  }

  async function refreshTelemetryOnly() {
    try {
      const response = await fetch(`/api/telemetry${buildTelemetryQuery()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(`Telemetry filter request failed with HTTP ${response.status}`);
      }
      const telemetry = await response.json();
      setNotice(els.globalErrorBanner, null);
      renderTelemetry(telemetry);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to filter telemetry";
      setNotice(els.globalErrorBanner, message, true);
    }
  }

  function stopAutoRefresh() {
    if (state.refreshTimerId !== null) {
      window.clearInterval(state.refreshTimerId);
      state.refreshTimerId = null;
    }
  }

  function applyAutoRefreshSchedule() {
    stopAutoRefresh();
    if (state.autoRefreshEnabled && state.intervalSeconds > 0) {
      state.refreshTimerId = window.setInterval(() => {
        void refreshDashboard();
      }, state.intervalSeconds * 1000);
    }
  }

  function isEditableElement(node) {
    if (!node || typeof node !== "object") {
      return false;
    }
    const element = node.nodeType === 1 ? node : node.parentElement;
    if (!element || element.nodeType !== 1) {
      return false;
    }
    const tagName = typeof element.tagName === "string" ? element.tagName.toUpperCase() : "";
    if (tagName === "INPUT" || tagName === "SELECT" || tagName === "TEXTAREA") {
      return true;
    }
    if (typeof element.closest === "function" && element.closest("input, select, textarea")) {
      return true;
    }
    return element.isContentEditable === true;
  }

  function handleGlobalKeydown(event) {
    if (
      !event ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      event.repeat ||
      event.ctrlKey ||
      event.metaKey ||
      event.altKey
    ) {
      return;
    }
    if (typeof event.key !== "string" || event.key.toLowerCase() !== "r") {
      return;
    }
    if (isEditableElement(event.target) || isEditableElement(document.activeElement)) {
      return;
    }
    if (!els.refreshBtn || els.refreshBtn.disabled || state.isRefreshing) {
      return;
    }
    event.preventDefault();
    els.refreshBtn.click();
  }

  function bindEvents() {
    els.tabButtons.forEach((btn, idx) => {
      btn.addEventListener("click", () => {
        setActiveTab(btn.dataset.tab || "overview");
      });

      btn.addEventListener("keydown", (event) => {
        const total = els.tabButtons.length;
        let nextIdx = null;
        if (event.key === "ArrowRight") {
          nextIdx = (idx + 1) % total;
        } else if (event.key === "ArrowLeft") {
          nextIdx = (idx - 1 + total) % total;
        } else if (event.key === "Home") {
          nextIdx = 0;
        } else if (event.key === "End") {
          nextIdx = total - 1;
        }
        if (nextIdx !== null) {
          event.preventDefault();
          const targetTab = els.tabButtons[nextIdx];
          setActiveTab(targetTab.dataset.tab || "overview", { focusTab: true });
        }
      });
    });

    window.addEventListener("hashchange", () => {
      setActiveTab(resolveInitialTabFromHash(), { updateHash: false });
    });

    if (els.bossDialogueModeChat) {
      els.bossDialogueModeChat.addEventListener("click", () => {
        state.bossDialogueMode = "chat";
        if (state.selectedBossTicketDetail) {
          renderBossTicketDetail(state.selectedBossTicketDetail);
        }
      });
    }
    if (els.bossDialogueModeAll) {
      els.bossDialogueModeAll.addEventListener("click", () => {
        state.bossDialogueMode = "all";
        if (state.selectedBossTicketDetail) {
          renderBossTicketDetail(state.selectedBossTicketDetail);
        }
      });
    }
    if (els.bossAskReasoningBtn) {
      els.bossAskReasoningBtn.addEventListener("click", () => {
        if (els.bossDialogueRole) {
          els.bossDialogueRole.value = "boss";
        }
        const key = state.selectedBossTicketDetail
          ? state.selectedBossTicketDetail.ticket_key
          : "this ticket";
        els.bossDialogueInput.value = `Reasoning check for ${key}: What motivated this ticket, and what outcome do you expect?`;
        els.bossDialogueInput.focus();
      });
    }
    if (els.bossStartCrewBtn) {
      els.bossStartCrewBtn.addEventListener("click", () => {
        void handleStartCrewClick();
      });
    }
    if (els.bossDialogueForm) {
      els.bossDialogueForm.addEventListener("submit", (event) => {
        void handleBossDialogueSubmit(event);
      });
    }

    els.refreshBtn.addEventListener("click", () => {
      void refreshDashboard();
    });

    document.addEventListener("keydown", handleGlobalKeydown);

    els.autoRefreshToggle.addEventListener("change", () => {
      state.autoRefreshEnabled = els.autoRefreshToggle.checked;
      if (state.autoRefreshEnabled) {
        if (state.intervalSeconds <= 0) {
          state.intervalSeconds = 15;
        }
        els.refreshInterval.value = String(state.intervalSeconds);
      } else {
        els.refreshInterval.value = "0";
      }
      applyAutoRefreshSchedule();
    });

    els.refreshInterval.addEventListener("change", () => {
      const seconds = Number(els.refreshInterval.value) || 0;
      state.intervalSeconds = seconds;
      state.autoRefreshEnabled = seconds > 0;
      els.autoRefreshToggle.checked = state.autoRefreshEnabled;
      applyAutoRefreshSchedule();
    });

    const onFilterChange = () => {
      state.filters.project = els.filterProject.value;
      state.filters.role = els.filterRole.value;
      state.filters.status = els.filterStatus.value;
      void refreshTelemetryOnly();
    };

    els.filterProject.addEventListener("change", onFilterChange);
    els.filterRole.addEventListener("change", onFilterChange);
    els.filterStatus.addEventListener("change", onFilterChange);

    els.filterResetBtn.addEventListener("click", () => {
      state.filters.project = "";
      state.filters.role = "";
      state.filters.status = "";
      els.filterProject.value = "";
      els.filterRole.value = "";
      els.filterStatus.value = "";
      void refreshTelemetryOnly();
    });
  }

  setActiveTab(resolveInitialTabFromHash(), { updateHash: false });
  bindEvents();
  applyAutoRefreshSchedule();
  void refreshDashboard();
})();
