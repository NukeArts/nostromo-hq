(() => {
  "use strict";

  const state = {
    refreshTimerId: null,
    isRefreshing: false,
    intervalSeconds: 15,
    autoRefreshEnabled: true,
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
      row.appendChild(el("td", "mono", run.project));

      const roleCell = el("td");
      roleCell.appendChild(el("span", "badge badge-info", run.role));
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
        els.workloadsList.appendChild(item);
      }
    }

    if (hasContainers) {
      els.workloadsList.appendChild(el("h3", "workload-group-title", "Podman Containers"));
      for (const container of workloads.containers) {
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
        els.workloadsList.appendChild(item);
      }
    }
  }

  function updateOverallHealth(dashboard) {
    const statuses = [
      dashboard.metrics.status,
      dashboard.workspaces.status,
      dashboard.telemetry.status,
      dashboard.workloads.status,
    ];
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

  function bindEvents() {
    els.refreshBtn.addEventListener("click", () => {
      void refreshDashboard();
    });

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

  bindEvents();
  applyAutoRefreshSchedule();
  void refreshDashboard();
})();
