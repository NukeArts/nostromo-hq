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
        const nodes = agentResources.map((res) => createAgentResourceRow(res, hostTotalMib));
        replaceNodeChildren(els.workloadsList, ...nodes);
      } else {
        const fallbackNodes = liveRuns.map((run, idx) =>
          createAgentResourceRow(
            {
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
            },
            hostTotalMib
          )
        );
        replaceNodeChildren(els.workloadsList, ...fallbackNodes);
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
    renderWorkloadEntriesIntoViewport(els.workloadsList, snap.entries, {
      scope: "overview",
      isFrozen: snap.isFrozen,
      nowMs: snap.nowMs,
      idleMessage: idleMsg,
    });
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

  function truncateContainerTooltip(text, maxChars = CONTAINER_TOOLTIP_MAX_CHARS) {
    const cleaned = String(text === null || text === undefined ? "" : text)
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= maxChars) {
      return cleaned;
    }
    return `${cleaned.slice(0, Math.max(1, maxChars - 1)).trimEnd()}…`;
  }

  function containerStateMeta(rawState) {
    const normalized = String(rawState === null || rawState === undefined ? "" : rawState)
      .trim()
      .toLowerCase();
    if (normalized === "running") {
      return { label: "Running", variant: "ok" };
    }
    if (normalized === "paused") {
      return { label: "Paused", variant: "warn" };
    }
    if (normalized === "restarting") {
      return { label: "Restarting", variant: "warn" };
    }
    if (normalized === "dead") {
      return { label: "Dead", variant: "danger" };
    }
    if (normalized === "exited" || normalized === "stopped") {
      return { label: "Exited", variant: "neutral" };
    }
    if (normalized === "created" || normalized === "configured") {
      return { label: "Created", variant: "neutral" };
    }
    if (!normalized) {
      return { label: "Unknown", variant: "neutral" };
    }
    const readable = normalized
      .replace(/[_-]+/g, " ")
      .replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
    return { label: readable, variant: "neutral" };
  }

  function normalizeContainersSnapshot(raw) {
    if (!raw || typeof raw !== "object") {
      return {
        available: false,
        error: "Rootless Podman status unavailable",
        running_count: 0,
        total_count: 0,
        containers: [],
      };
    }

    const available = Boolean(raw.available);
    const error = raw.error ? String(raw.error).trim() : null;
    const rawList = Array.isArray(raw.containers) ? raw.containers : [];
    const normalizedList = [];

    for (const item of rawList) {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        continue;
      }
      const id = String(item.id || "").trim();
      const name = String(item.name || "").trim() || (id ? id.slice(0, 12) : "unnamed");
      const image = String(item.image || "").trim();
      const state = String(item.state || "").trim().toLowerCase();
      const statusText = String(item.status_text || "").trim();
      const createdAt = String(item.created_at || "").trim();
      const ports = Array.isArray(item.ports)
        ? item.ports.map((p) => String(p === null || p === undefined ? "" : p).trim()).filter(Boolean)
        : [];
      normalizedList.push({
        id,
        name,
        image,
        state,
        status_text: statusText,
        ports,
        created_at: createdAt,
      });
    }

    normalizedList.sort((a, b) => {
      const aRun = a.state === "running" ? 0 : 1;
      const bRun = b.state === "running" ? 0 : 1;
      if (aRun !== bRun) {
        return aRun - bRun;
      }
      const nameCmp = a.name.toLowerCase().localeCompare(b.name.toLowerCase());
      if (nameCmp !== 0) {
        return nameCmp;
      }
      return a.id.localeCompare(b.id);
    });

    const containers = available ? normalizedList : [];
    const totalCount = containers.length;
    const runningCount = containers.filter((c) => c.state === "running").length;

    return {
      available,
      error,
      running_count: runningCount,
      total_count: totalCount,
      containers,
    };
  }

  function applyCompactContainerTooltip(node, rawText) {
    const tipText = truncateContainerTooltip(rawText, CONTAINER_TOOLTIP_MAX_CHARS);
    if (!tipText) {
      return;
    }
    node.setAttribute("tabindex", "0");
    node.setAttribute("data-tooltip-compact", "true");
    setCustomTooltip(node, tipText);
  }

  function createContainerRow(container) {
    const row = el("div", "container-row");
    row.setAttribute("role", "listitem");

    const nameCell = el("span", "container-cell container-name mono", container.name);
    const shortId = container.id ? container.id.slice(0, 12) : "";
    const nameTip =
      shortId && shortId !== container.name
        ? `${container.name} (${shortId})`
        : container.name;
    applyCompactContainerTooltip(nameCell, nameTip);
    row.appendChild(nameCell);

    const stateMeta = containerStateMeta(container.state);
    const stateCell = el("span", "container-cell container-state-cell");
    stateCell.appendChild(
      el("span", `badge badge-${stateMeta.variant} container-state-pill`, stateMeta.label)
    );
    row.appendChild(stateCell);

    const metaGroup = el("div", "container-meta-group");

    const imageDisplay = container.image || "—";
    const imageCell = el(
      "span",
      `container-cell container-image mono${imageDisplay === "—" ? " container-placeholder" : ""}`,
      imageDisplay
    );
    if (container.image) {
      applyCompactContainerTooltip(imageCell, container.image);
    }
    metaGroup.appendChild(imageCell);

    const portsCell = el("span", "container-cell container-ports mono");
    if (container.ports.length === 0) {
      portsCell.appendChild(el("span", "container-placeholder", "—"));
    } else {
      const visiblePorts = container.ports.slice(0, CONTAINER_VISIBLE_PORTS_LIMIT).join(", ");
      portsCell.appendChild(el("span", "container-ports-text", visiblePorts));
      if (container.ports.length > CONTAINER_VISIBLE_PORTS_LIMIT) {
        portsCell.appendChild(
          el("span", "container-ports-more", `+${container.ports.length - CONTAINER_VISIBLE_PORTS_LIMIT}`)
        );
      }
      applyCompactContainerTooltip(portsCell, container.ports.join(", "));
    }
    metaGroup.appendChild(portsCell);

    const statusDisplay = container.status_text || "—";
    const statusCell = el(
      "span",
      `container-cell container-status mono${statusDisplay === "—" ? " container-placeholder" : ""}`,
      statusDisplay
    );
    if (container.status_text) {
      const statusTip = container.created_at
        ? `${container.status_text} · Created ${container.created_at}`
        : container.status_text;
      applyCompactContainerTooltip(statusCell, statusTip);
    }
    metaGroup.appendChild(statusCell);

    row.appendChild(metaGroup);
    return row;
  }

  function renderLocalServices(rawSnapshot) {
    const bodyNode = els.localServicesBody;
    const badgeNode = els.localServicesStatusBadge;
    if (!bodyNode) {
      return;
    }
    const snapshot = rawSnapshot && typeof rawSnapshot === "object" ? rawSnapshot : null;
    if (!snapshot || snapshot.available === false) {
      if (badgeNode) {
        setBadge(badgeNode, "Unavailable", "warn");
      }
      replaceNodeChildren(
        bodyNode,
        el(
          "div",
          "containers-strip containers-strip-idle",
          (snapshot && snapshot.error) || "Local systemd service status unavailable"
        )
      );
      return;
    }

    const list = Array.isArray(snapshot.services) ? snapshot.services : [];
    const running = Number(snapshot.running_count || 0);
    if (badgeNode) {
      if (list.length === 0) {
        setBadge(badgeNode, "None", "neutral");
      } else if (running === list.length) {
        setBadge(badgeNode, `${running} Running`, "ok");
      } else {
        setBadge(badgeNode, `${running} / ${list.length} Running`, running > 0 ? "info" : "neutral");
      }
    }

    if (list.length === 0) {
      replaceNodeChildren(
        bodyNode,
        el("div", "containers-strip containers-strip-idle", "No local systemd user services installed")
      );
      return;
    }

    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const proto = loc && loc.protocol === "https:" ? "https:" : "http:";
    const host = (loc && loc.hostname) || "localhost";

    const rows = list.map((svc) => {
      const row = el("div", "local-service-row");
      const left = el("div", "local-service-left");
      const stateStr = String(svc.active_state || "unknown").toLowerCase();
      const badgeVariant =
        stateStr === "active"
          ? "ok"
          : stateStr === "failed"
            ? "danger"
            : stateStr === "activating"
              ? "warn"
              : "neutral";
      const stateLabel =
        stateStr === "active"
          ? "Running"
          : stateStr.charAt(0).toUpperCase() + stateStr.slice(1);
      left.appendChild(el("span", `badge badge-${badgeVariant}`, stateLabel));
      left.appendChild(el("span", "local-service-name mono", svc.name || svc.unit || "service"));
      if (svc.description) {
        left.appendChild(el("span", "local-service-desc", svc.description));
      }
      row.appendChild(left);

      const right = el("div", "local-service-right mono");
      if (typeof svc.memory_mib === "number" && Number.isFinite(svc.memory_mib)) {
        right.appendChild(el("span", "", formatRssMib(svc.memory_mib)));
      }
      if (typeof svc.pid === "number" && svc.pid > 0) {
        right.appendChild(el("span", "", `PID ${svc.pid}`));
      }
      if (typeof svc.port === "number" && svc.port > 0 && stateStr === "active") {
        const openBtn = el("button", "local-service-open-link", `Open :${svc.port} ↗`);
        openBtn.type = "button";
        const targetUrl = `${proto}//${host}:${svc.port}/`;
        openBtn.addEventListener("click", () => {
          window.open(targetUrl, "_blank", "noopener,noreferrer");
        });
        setCustomTooltip(openBtn, `Open ${svc.name} on ${host}:${svc.port}`);
        right.appendChild(openBtn);
      }
      row.appendChild(right);
      return row;
    });

    replaceNodeChildren(bodyNode, ...rows);
  }

  async function fetchLocalServices() {
    if (!els.localServicesBody) {
      return;
    }
    try {
      const resp = await fetch("/api/services", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        renderLocalServices({ available: false, error: `Services check returned HTTP ${resp.status}` });
        return;
      }
      const data = await resp.json();
      renderLocalServices(data);
    } catch (_err) {
      renderLocalServices({ available: false, error: "Could not reach /api/services" });
    }
  }

