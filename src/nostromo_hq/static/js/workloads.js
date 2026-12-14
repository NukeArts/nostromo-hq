  function createWorkloadStateBadge(isExited, exitedAt, nowMs) {
    if (isExited) {
      const badge = el(
        "span",
        "badge workload-state-badge is-exited",
        formatWorkloadExitAge(exitedAt, nowMs)
      );
      if (typeof exitedAt === "number" && Number.isFinite(exitedAt)) {
        badge.setAttribute("data-workload-exited-at", String(exitedAt));
      }
      return badge;
    }
    const badge = el("span", "badge workload-state-badge is-live");
    const dot = el("span", "workload-live-dot");
    dot.setAttribute("aria-hidden", "true");
    badge.appendChild(dot);
    badge.appendChild(document.createTextNode("Live"));
    return badge;
  }

  function createWorkloadProcessItem(proc, meta = null) {
    const isExited = Boolean(meta && meta.status === "exited");
    const scope = meta && meta.scope ? String(meta.scope) : "overview";
    const key = meta && meta.key ? String(meta.key) : buildWorkloadIdentityKey("process", proc);
    const nowMs = meta && typeof meta.nowMs === "number" ? meta.nowMs : Date.now();
    const exitedAt = meta && typeof meta.exitedAt === "number" ? meta.exitedAt : nowMs;

    const item = el("article", `workload-item ${isExited ? "is-exited" : "is-live"}`);
    item.setAttribute("data-workload-status", isExited ? "exited" : "live");
    item.setAttribute("data-workload-key", key);

    const header = el("div", "workload-item-header");
    const left = el("div", "workload-item-meta");
    const categoryLabel = proc.category === "pytest" ? "pytest" : "chromium";
    left.appendChild(
      el(
        "span",
        `badge ${isExited ? "badge-neutral" : "badge-info"} workload-category-badge`,
        categoryLabel
      )
    );
    left.appendChild(createWorkloadStateBadge(isExited, exitedAt, nowMs));
    const procCountSuffix =
      Number(proc.process_count || 1) > 1 ? ` · ${proc.process_count} procs` : "";
    left.appendChild(el("span", "workload-item-ident mono", `PID ${proc.pid}${procCountSuffix}`));
    header.appendChild(left);

    const cpuVal = Number(proc.cpu_percent || 0);
    const memVal = Number(proc.mem_percent || 0);
    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        `Up ${formatDuration(proc.elapsed_seconds)} · CPU ${cpuVal.toFixed(1)}% · Mem ${memVal.toFixed(1)}%`
      )
    );
    item.appendChild(header);
    item.appendChild(
      createWorkloadCommandBox(proc.display_label || proc.command, {
        scope,
        key,
        fullCommand: proc.command,
      })
    );
    return item;
  }

  function createWorkloadContainerItem(container, meta = null) {
    const isExited = Boolean(meta && meta.status === "exited");
    const scope = meta && meta.scope ? String(meta.scope) : "overview";
    const key = meta && meta.key ? String(meta.key) : buildWorkloadIdentityKey("container", container);
    const nowMs = meta && typeof meta.nowMs === "number" ? meta.nowMs : Date.now();
    const exitedAt = meta && typeof meta.exitedAt === "number" ? meta.exitedAt : nowMs;

    const item = el("article", `workload-item ${isExited ? "is-exited" : "is-live"}`);
    item.setAttribute("data-workload-status", isExited ? "exited" : "live");
    item.setAttribute("data-workload-key", key);

    const header = el("div", "workload-item-header");
    const left = el("div", "workload-item-meta");
    left.appendChild(
      el(
        "span",
        `badge ${isExited ? "badge-neutral" : "badge-info"} workload-category-badge`,
        "podman"
      )
    );
    left.appendChild(createWorkloadStateBadge(isExited, exitedAt, nowMs));

    const shortId = String(container.id || "").slice(0, 12);
    const hasNames = Array.isArray(container.names) && container.names.length > 0;
    const displayName = hasNames ? container.names.join(", ") : shortId;
    const identText = hasNames && shortId ? `${displayName} · ${shortId}` : displayName;
    const identNode = el("span", "workload-item-ident mono", identText || "container");
    if (displayName && typeof setCustomTooltip === "function") {
      const tipLimit = typeof WORKLOAD_TOOLTIP_MAX_CHARS === "number" ? WORKLOAD_TOOLTIP_MAX_CHARS : 160;
      setCustomTooltip(identNode, truncateWorkloadTooltip(displayName, tipLimit));
    }
    left.appendChild(identNode);
    header.appendChild(left);

    header.appendChild(
      el(
        "span",
        "workload-item-stats mono",
        container.status || container.state || "Active"
      )
    );
    item.appendChild(header);

    const detail = container.created
      ? `${container.image} · Created: ${container.created}`
      : container.image;
    item.appendChild(createWorkloadCommandBox(detail, { scope, key }));
    return item;
  }

  function renderWorkloadEntriesIntoViewport(listEl, entries, options) {
    ensureWorkloadStateMaps();
    if (!listEl) {
      return;
    }
    const scope = options && options.scope ? String(options.scope) : "overview";
    const nowMs = options && typeof options.nowMs === "number" ? options.nowMs : Date.now();
    const idleMessage =
      options && options.idleMessage ? String(options.idleMessage) : "Idle — no active workloads";

    const currentScrollTop =
      typeof listEl.scrollTop === "number" && Number.isFinite(listEl.scrollTop)
        ? listEl.scrollTop
        : 0;
    const savedScrollTop =
      currentScrollTop > 0
        ? currentScrollTop
        : typeof state.workloadScrollTop[scope] === "number" &&
          Number.isFinite(state.workloadScrollTop[scope])
          ? state.workloadScrollTop[scope]
          : 0;

    if (!Array.isArray(entries) || entries.length === 0) {
      replaceNodeChildren(listEl, el("div", "workload-idle-strip", idleMessage));
      listEl.scrollTop = 0;
      state.workloadScrollTop[scope] = 0;
      return;
    }

    if (typeof document.createDocumentFragment === "function") {
      const frag = document.createDocumentFragment();
      for (const entry of entries) {
        const meta = {
          scope,
          key: entry.key,
          status: entry.status,
          exitedAt: entry.exitedAt,
          nowMs,
        };
        if (entry.kind === "container") {
          frag.appendChild(createWorkloadContainerItem(entry.data, meta));
        } else {
          frag.appendChild(createWorkloadProcessItem(entry.data, meta));
        }
      }
      replaceNodeChildren(listEl, frag);
    } else {
      const nodes = [];
      for (const entry of entries) {
        const meta = {
          scope,
          key: entry.key,
          status: entry.status,
          exitedAt: entry.exitedAt,
          nowMs,
        };
        if (entry.kind === "container") {
          nodes.push(createWorkloadContainerItem(entry.data, meta));
        } else {
          nodes.push(createWorkloadProcessItem(entry.data, meta));
        }
      }
      replaceNodeChildren(listEl, ...nodes);
    }

    listEl.scrollTop = savedScrollTop;
    state.workloadScrollTop[scope] = savedScrollTop;
  }

  function formatRssMib(rssMib) {
    const val = Number(rssMib || 0);
    if (!Number.isFinite(val) || val <= 0) {
      return "0 MiB";
    }
    if (val >= 1024) {
      return `${(val / 1024).toFixed(2)} GiB`;
    }
    return `${Math.round(val)} MiB`;
  }

  function createAgentResourceRow(res, hostTotalMib) {
    const isService = res.role === "services";
    const isStandalone = typeof res.role === "string" && res.role.startsWith("standalone:");
    const row = el(
      "div",
      `workload-resource-row${isService ? " is-services" : ""}${isStandalone ? " is-standalone" : ""}`
    );
    row.setAttribute("data-resource-group", res.group_key || "");

    const main = el("div", "workload-resource-main");
    const ident = el("div", "workload-resource-ident");

    if (isStandalone) {
      ident.appendChild(el("span", "badge badge-info is-live-running", "Standalone"));
    } else if (res.crew_id) {
      ident.appendChild(el("span", "badge badge-info is-live-running", res.crew_id));
    } else if (isService) {
      ident.appendChild(el("span", "badge badge-neutral", "Hub"));
    }

    if (res.ticket_key) {
      const ticketBtn = el("button", "workload-resource-ticket", res.ticket_key);
      ticketBtn.type = "button";
      setCustomTooltip(ticketBtn, `Inspect ${res.ticket_key} in Boss tab`);
      ticketBtn.addEventListener("click", () => {
        setActiveTab("boss");
        if (typeof navigateToTicketKey === "function") {
          void navigateToTicketKey(res.ticket_key);
        }
      });
      ident.appendChild(ticketBtn);
    } else if (isStandalone && res.project) {
      const projBtn = el("button", "workload-resource-ticket", res.project);
      projBtn.type = "button";
      setCustomTooltip(projBtn, `Open ${res.project} project details`);
      projBtn.addEventListener("click", () => {
        if (typeof openProjectOverviewModal === "function") {
          openProjectOverviewModal(res.project, projBtn);
        }
      });
      ident.appendChild(projBtn);
    }

    const labelText = res.ticket_key
      ? [res.project, res.stage].filter(Boolean).join(" · ") || res.label
      : isStandalone
        ? res.stage || res.label
        : res.label;
    ident.appendChild(el("span", "workload-resource-label", labelText || "Agent"));

    const childTags = Array.isArray(res.child_tags) ? res.child_tags : [];
    for (const tag of childTags) {
      ident.appendChild(el("span", "workload-resource-tag mono", tag));
    }
    main.appendChild(ident);

    const stats = el("div", "workload-resource-stats mono");
    const cpuVal = Number(res.cpu_percent || 0);
    const rssVal = Number(res.rss_mib || 0);
    const ramPct =
      hostTotalMib && hostTotalMib > 0
        ? Math.min(100, Math.max(2, (rssVal / hostTotalMib) * 100))
        : Math.min(100, Math.max(2, Number(res.mem_percent || 0)));

    stats.appendChild(el("span", "", `CPU ${cpuVal.toFixed(1)}%`));
    const ramBar = el("span", "workload-resource-ram-bar");
    ramBar.setAttribute("aria-hidden", "true");
    const ramFill = el("span", "workload-resource-ram-fill");
    if (ramFill.style) {
      ramFill.style.width = `${ramPct.toFixed(1)}%`;
    }
    ramBar.appendChild(ramFill);
    stats.appendChild(ramBar);
    stats.appendChild(el("span", "", formatRssMib(rssVal)));
    stats.appendChild(
      el("span", "", `${Number(res.process_count || 0)} proc${res.process_count === 1 ? "" : "s"}`)
    );
    main.appendChild(stats);
    row.appendChild(main);

    if (res.reasoning_ticker) {
      const ticker = el("div", "workload-reasoning-ticker");
      if (res.current_action) {
        ticker.appendChild(el("span", "workload-reasoning-action mono", res.current_action));
      }
      const tickerText = el("span", "workload-reasoning-text", res.reasoning_ticker);
      setCustomTooltip(tickerText, res.reasoning_ticker);
      ticker.appendChild(tickerText);
      row.appendChild(ticker);
    }

    return row;
  }

  function syncWorkloadsViewButtons(cmdCount) {
    const mode = state.workloadsViewMode === "commands" ? "commands" : "resources";
    if (els.workloadsViewResources) {
      els.workloadsViewResources.classList.toggle("is-active", mode === "resources");
      els.workloadsViewResources.setAttribute("aria-pressed", String(mode === "resources"));
    }
    if (els.workloadsViewCommands) {
      els.workloadsViewCommands.classList.toggle("is-active", mode === "commands");
      els.workloadsViewCommands.setAttribute("aria-pressed", String(mode === "commands"));
      els.workloadsViewCommands.textContent =
        cmdCount > 0 ? `Commands (${cmdCount})` : "Commands";
    }
  }

  function setWorkloadsViewMode(mode) {
    state.workloadsViewMode = mode === "commands" ? "commands" : "resources";
    renderOverviewWorkloadsViewport();
  }

  function rankWorkloadEntriesForOverview(entries) {
    const list = Array.isArray(entries) ? entries : [];
    const live = (e) => e.status !== "exited";
    const cpu = (e) => Number((e.data && e.data.cpu_percent) || 0);
    const mem = (e) => Number((e.data && e.data.mem_percent) || 0);
    const sorted = list.slice().sort((a, b) => cpu(b) - cpu(a) || mem(b) - mem(a));
    return overviewInspectOrderRunningFirst(sorted, live);
  }

  function rankAgentResourcesForOverview(rows) {
    return (Array.isArray(rows) ? rows : [])
      .slice()
      .sort(
        (a, b) =>
          Number(b.cpu_percent || 0) - Number(a.cpu_percent || 0) ||
          Number(b.rss_mib || 0) - Number(a.rss_mib || 0)
      );
  }

  function workloadEntryInspectItem(entry, snap) {
    const data = entry.data || {};
    const search =
      entry.kind === "container"
        ? [data.id, (data.names || []).join(" "), data.image, data.status, "podman"]
        : [data.pid, data.category, data.command, data.display_label];
    return {
      search: search.filter((x) => x !== undefined && x !== null).join(" "),
      build: () => {
        const meta = {
          scope: "overview-inspect",
          key: entry.key,
          status: entry.status,
          exitedAt: entry.exitedAt,
          nowMs: snap.nowMs,
        };
        return entry.kind === "container"
          ? createWorkloadContainerItem(entry.data, meta)
          : createWorkloadProcessItem(entry.data, meta);
      },
    };
  }

  function resourceRowInspectItem(res, hostTotalMib) {
    const search = [res.label, res.crew_id, res.ticket_key, res.project, res.stage].filter(
      (x) => x !== undefined && x !== null
    );
    return {
      search: search.join(" "),
      build: () => createAgentResourceRow(res, hostTotalMib),
    };
  }

  function renderOverviewWorkloadsViewport(nowMs = null) {
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const snap = getDisplayedWorkloadSnapshot("overview", resolvedNow);
    const workloads = state.latestWorkloads;
    const agentResources =
      workloads && Array.isArray(workloads.agent_resources) ? workloads.agent_resources : [];
    const hostTotalMib =
      workloads && typeof workloads.host_memory_total_mib === "number"
        ? workloads.host_memory_total_mib
        : null;
    const liveRuns = typeof getLiveCrewRuns === "function" ? getLiveCrewRuns() : [];

    syncWorkloadsViewButtons(snap.entries.length);

    const useResourcesView =
      state.workloadsViewMode !== "commands" &&
      (agentResources.length > 0 || (liveRuns.length > 0 && snap.entries.length === 0));

    if (els.workloadsList && els.workloadsList.classList) {
      els.workloadsList.classList.toggle("is-resources-mode", useResourcesView);
    }

    if (useResourcesView) {
      if (els.workloadsPanel) {
        els.workloadsPanel.classList.toggle("is-idle", false);
      }
      if (agentResources.length > 0) {
        const ranked = rankAgentResourcesForOverview(agentResources);
        const inline = ranked
          .slice(0, OVERVIEW_INSPECT_INLINE_LIMIT)
          .map((res) => createAgentResourceRow(res, hostTotalMib));
        replaceNodeChildren(
          els.workloadsList,
          ...inline,
          createOverviewInspectFooter(ranked.length)
        );
        syncOverviewInspect(
          "workloads",
          ranked.map((res) => resourceRowInspectItem(res, hostTotalMib))
        );
      } else {
        const fallbackRows = liveRuns.map((run, idx) => ({
              group_key: `crew:${run.ticket_key || idx}`,
              label: `${run.crew_id || `Crew ${idx + 1}`} · ${run.ticket_key || "—"}`,
              crew_id: run.crew_id || `Crew ${idx + 1}`,
              ticket_key: run.ticket_key,
              project: run.project,
              stage: run.current_stage,
              cpu_percent: 0,
              rss_mib: 0,
              mem_percent: 0,
              process_count: 1,
              child_tags: [],
        }));
        const fallbackNodes = fallbackRows.slice(0, OVERVIEW_INSPECT_INLINE_LIMIT).map((row) =>
          createAgentResourceRow(row, hostTotalMib)
        );
        replaceNodeChildren(
          els.workloadsList,
          ...fallbackNodes,
          createOverviewInspectFooter(fallbackRows.length)
        );
        syncOverviewInspect(
          "workloads",
          fallbackRows.map((row) => resourceRowInspectItem(row, hostTotalMib))
        );
      }
      syncWorkloadControlButtons(
        els.workloadsFreezeBtn,
        els.workloadsClearBtn,
        els.workloadsList,
        snap.isFrozen,
        hasExitedWorkloadEntries(snap.entries)
      );
      return;
    }

    const isIdle = snap.entries.length === 0 && liveRuns.length === 0;
    if (els.workloadsPanel) {
      els.workloadsPanel.classList.toggle("is-idle", isIdle);
    }
    const idleMsg =
      liveRuns.length > 0
        ? `${liveRuns.length} crew${liveRuns.length === 1 ? "" : "s"} active — no pytest/chromium/podman child commands right now`
        : "Idle — no active workloads";
    const rankedEntries = rankWorkloadEntriesForOverview(snap.entries);
    renderWorkloadEntriesIntoViewport(
      els.workloadsList,
      rankedEntries.slice(0, OVERVIEW_INSPECT_INLINE_LIMIT),
      {
        scope: "overview",
        isFrozen: snap.isFrozen,
        nowMs: snap.nowMs,
        idleMessage: idleMsg,
      }
    );
    if (rankedEntries.length > 0) {
      els.workloadsList.appendChild(createOverviewInspectFooter(rankedEntries.length));
    }
    syncOverviewInspect(
      "workloads",
      rankedEntries.map((entry) => workloadEntryInspectItem(entry, snap))
    );
    syncWorkloadControlButtons(
      els.workloadsFreezeBtn,
      els.workloadsClearBtn,
      els.workloadsList,
      snap.isFrozen,
      hasExitedWorkloadEntries(snap.entries)
    );
  }

  function renderWorkloads(workloads, nowOverride = null) {
    const nowMs =
      typeof nowOverride === "number" && Number.isFinite(nowOverride) ? nowOverride : Date.now();
    state.latestWorkloads = workloads;
    const statusInfo = collectorStatusMeta(workloads.status);
    setBadge(els.workloadsStatusBadge, statusInfo.label, statusInfo.variant);
    els.workloadsUser.textContent = `user: ${workloads.user}`;
    setNotice(els.workloadsNotice, workloads.error, workloads.status === "unavailable");

    els.countPytest.textContent = String(workloads.pytest_count);
    els.countChromium.textContent = String(workloads.chromium_count);
    els.countPodman.textContent = String(workloads.podman_count);

    const processes = Array.isArray(workloads.processes) ? workloads.processes : [];
    const containers = Array.isArray(workloads.containers) ? workloads.containers : [];
    const activeItems = [
      ...processes.map((proc) => ({ kind: "process", data: proc })),
      ...containers.map((container) => ({ kind: "container", data: container })),
    ];

    syncWorkloadBuffer("overview", activeItems, nowMs);

    if (state.workloadFrozen.overview) {
      const snap = getDisplayedWorkloadSnapshot("overview", nowMs);
      syncWorkloadControlButtons(
        els.workloadsFreezeBtn,
        els.workloadsClearBtn,
        els.workloadsList,
        true,
        hasExitedWorkloadEntries(snap.entries)
      );
      syncWorkloadAgeTicker();
      return;
    }

    renderOverviewWorkloadsViewport(nowMs);
    syncWorkloadAgeTicker();
  }
