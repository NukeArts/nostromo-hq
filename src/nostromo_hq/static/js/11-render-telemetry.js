  function renderTelemetry(telemetry) {
    state.latestTelemetry = telemetry;
    const statusInfo = collectorStatusMeta(telemetry.status);
    setBadge(els.telemetryStatusBadge, statusInfo.label, statusInfo.variant);
    const runs = Array.isArray(telemetry.runs) ? telemetry.runs : [];
    const isExpanded = Boolean(state.overviewTelemetryExpanded);
    const visibleRuns = isExpanded ? runs : runs.slice(0, DEFAULT_OVERVIEW_TELEMETRY_LIMIT);

    els.telemetrySummary.textContent =
      runs.length === 0
        ? `0 of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`
        : `Showing ${visibleRuns.length} of ${telemetry.filtered_runs} matching (${telemetry.total_runs} total)`;
    setNotice(els.telemetryNotice, telemetry.error, telemetry.status === "unavailable");

    renderOverviewTelemetryKpis(telemetry);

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
    if (els.filterCrew) {
      syncSelectOptions(
        els.filterCrew,
        telemetry.available_crews || [],
        "All crews",
        state.filters.crew
      );
    }
    syncSelectOptions(
      els.filterStatus,
      telemetry.available_statuses || [],
      "All statuses",
      state.filters.status
    );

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

    if (els.telemetryDisclosureBar && runs.length <= DEFAULT_OVERVIEW_TELEMETRY_LIMIT) {
      swapChildren(els.telemetryDisclosureBar);
      els.telemetryDisclosureBar.classList.add("hidden");
    }

    if (runs.length === 0) {
      const row = el("tr");
      const hasFilters = Boolean(
        state.filters.project || state.filters.role || state.filters.crew || state.filters.status
      );
      const cell = el(
        "td",
        "table-empty",
        hasFilters
          ? "No telemetry runs match the selected filters."
          : "No agent telemetry runs recorded yet."
      );
      cell.colSpan = 5;
      row.appendChild(cell);
      swapChildren(els.telemetryTableBody, row);
      return;
    }

    const rowsFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const rowsList = [];
    const seenSignatures = new Map();
    for (const run of visibleRuns) {
      const row = el("tr");
      row.appendChild(el("td", "cell-ts mono", formatTimestamp(run.ts)));
      row.appendChild(el("td", "cell-project mono", run.project));

      const roleCell = el("td", "cell-role");
      const normalizedRole = String(run.role || "").trim().toLowerCase();
      if (AGENT_ROLES.includes(normalizedRole)) {
        const roleBtn = el("button", "badge badge-info badge-link", run.role);
        roleBtn.type = "button";
        const roleTooltip = `Open ${run.role} tab`;
        setCustomTooltip(roleBtn, roleTooltip, roleTooltip);
        roleBtn.addEventListener("click", () => {
          setActiveTab(normalizedRole, { focusTab: true });
        });
        roleCell.appendChild(roleBtn);
      } else {
        roleCell.appendChild(el("span", "badge badge-info", run.role));
      }
      const crewLabel = typeof run.crew === "string" ? run.crew.trim() : "";
      if (crewLabel) {
        const crewTag = el("span", "run-crew-tag mono", crewLabel);
        crewTag.setAttribute("data-crew-label", "true");
        roleCell.appendChild(crewTag);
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

      const dupIdx = nextDuplicateIndex(seenSignatures, buildRunSignature(run));
      const notesCell = el("td", "cell-notes");
      notesCell.appendChild(
        createClampableNote({
          text: run.notes,
          fallback: "—",
          clampLines: NOTE_CLAMP_2_LINES,
          maxChars: NOTE_CLAMP_2_CHARS,
          key: buildRunNoteKey("overview", run, dupIdx),
          noteIdPrefix: "ov-note",
          activityRow: true,
          project: run.project || "",
        })
      );
      row.appendChild(notesCell);
      if (rowsFrag) {
        rowsFrag.appendChild(row);
      } else {
        rowsList.push(row);
      }
    }
    if (rowsFrag) {
      swapChildren(els.telemetryTableBody, rowsFrag);
    } else {
      swapChildren(els.telemetryTableBody, ...rowsList);
    }

    if (els.telemetryDisclosureBar) {
      if (runs.length > DEFAULT_OVERVIEW_TELEMETRY_LIMIT) {
        const discFrag =
          typeof document.createDocumentFragment === "function"
            ? document.createDocumentFragment()
            : null;
        const discMeta = el(
          "span",
          "panel-meta mono",
          `Showing ${visibleRuns.length} of ${runs.length} matching runs`
        );
        const toggleBtn = el(
          "button",
          "btn-secondary btn-disclosure",
          isExpanded ? "Show fewer" : `Show all ${runs.length} runs`
        );
        toggleBtn.type = "button";
        toggleBtn.setAttribute("aria-expanded", String(isExpanded));
        toggleBtn.addEventListener("click", () => {
          state.overviewTelemetryExpanded = !state.overviewTelemetryExpanded;
          if (state.latestTelemetry) {
            renderTelemetry(state.latestTelemetry);
          }
        });
        if (discFrag) {
          discFrag.appendChild(discMeta);
          discFrag.appendChild(toggleBtn);
          swapChildren(els.telemetryDisclosureBar, discFrag);
        } else {
          swapChildren(els.telemetryDisclosureBar, discMeta, toggleBtn);
        }
        els.telemetryDisclosureBar.classList.remove("hidden");
      } else {
        swapChildren(els.telemetryDisclosureBar);
        els.telemetryDisclosureBar.classList.add("hidden");
      }
    }
  }

  function truncateWorkloadTooltip(text, maxChars) {
    const limit =
      typeof maxChars === "number" && Number.isFinite(maxChars)
        ? maxChars
        : typeof WORKLOAD_TOOLTIP_MAX_CHARS === "number"
          ? WORKLOAD_TOOLTIP_MAX_CHARS
          : 160;
    const cleaned = String(text === null || text === undefined ? "" : text)
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= limit) {
      return cleaned;
    }
    return `${cleaned.slice(0, Math.max(1, limit - 1))}…`;
  }

  function buildWorkloadIdentityKey(kind, data) {
    if (kind === "container") {
      const rawId = data && data.id !== undefined && data.id !== null ? String(data.id) : "";
      const names =
        data && Array.isArray(data.names) ? data.names.map((name) => String(name)).join(",") : "";
      const image = data && data.image !== undefined && data.image !== null ? String(data.image) : "";
      const created =
        data && data.created !== undefined && data.created !== null ? String(data.created) : "";
      const ident = rawId || names || "unknown";
      return `ctr:${ident}:${shortHash(`${image}|${created}`)}`;
    }
    const pid = data && data.pid !== undefined && data.pid !== null ? String(data.pid) : "0";
    const category =
      data && data.category !== undefined && data.category !== null ? String(data.category) : "proc";
    const command =
      data && data.command !== undefined && data.command !== null ? String(data.command) : "";
    return `proc:${pid}:${category}:${shortHash(command)}`;
  }

  function cloneWorkloadData(kind, data) {
    if (!data || typeof data !== "object") {
      return {};
    }
    if (kind === "container") {
      return {
        id: data.id !== undefined && data.id !== null ? String(data.id) : "",
        names: Array.isArray(data.names) ? data.names.map((name) => String(name)) : [],
        image: data.image !== undefined && data.image !== null ? String(data.image) : "",
        status: data.status !== undefined && data.status !== null ? String(data.status) : "",
        state: data.state !== undefined && data.state !== null ? String(data.state) : "",
        created: data.created !== undefined && data.created !== null ? String(data.created) : "",
      };
    }
    return {
      pid: Number(data.pid || 0),
      category: data.category !== undefined && data.category !== null ? String(data.category) : "pytest",
      command: data.command !== undefined && data.command !== null ? String(data.command) : "",
      elapsed_seconds: Number(data.elapsed_seconds || 0),
      cpu_percent: Number(data.cpu_percent || 0),
      mem_percent: Number(data.mem_percent || 0),
    };
  }

  function cloneWorkloadEntries(entries) {
    if (!Array.isArray(entries)) {
      return [];
    }
    return entries.map((entry) => ({
      key: entry.key,
      kind: entry.kind,
      data: cloneWorkloadData(entry.kind, entry.data),
      status: entry.status,
      firstSeenAt: entry.firstSeenAt,
      lastSeenAt: entry.lastSeenAt,
      exitedAt: entry.exitedAt,
      seq: entry.seq,
    }));
  }

  function formatWorkloadExitAge(exitedAtMs, nowMs = null) {
    const start = Number(exitedAtMs);
    const now = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    if (!Number.isFinite(start) || !Number.isFinite(now)) {
      return "Exited · 0s ago";
    }
    const seconds = Math.max(0, Math.floor((now - start) / 1000));
    return `Exited · ${seconds}s ago`;
  }

  function ensureWorkloadStateMaps() {
    if (!state.workloadsExpanded) {
      state.workloadsExpanded = Object.create(null);
    }
    if (!state.workloadBuffers) {
      state.workloadBuffers = Object.create(null);
    }
    if (!state.workloadFrozen) {
      state.workloadFrozen = Object.create(null);
    }
    if (!state.workloadFrozenSnapshot) {
      state.workloadFrozenSnapshot = Object.create(null);
    }
    if (!state.workloadScrollTop) {
      state.workloadScrollTop = Object.create(null);
    }
    if (!state.workloadLatestAgentPayloads) {
      state.workloadLatestAgentPayloads = Object.create(null);
    }
  }

  function pruneWorkloadExpandedKeys(scopeKey) {
    ensureWorkloadStateMaps();
    const prefix = `${scopeKey}:`;
    const activeKeys = new Set();
    const bufEntries = Array.isArray(state.workloadBuffers[scopeKey])
      ? state.workloadBuffers[scopeKey]
      : [];
    for (const entry of bufEntries) {
      if (entry && entry.key) {
        activeKeys.add(`${prefix}${entry.key}`);
      }
    }
    const frozenSnap = state.workloadFrozenSnapshot[scopeKey];
    if (frozenSnap && Array.isArray(frozenSnap.entries)) {
      for (const entry of frozenSnap.entries) {
        if (entry && entry.key) {
          activeKeys.add(`${prefix}${entry.key}`);
        }
      }
    }
    for (const key of Object.keys(state.workloadsExpanded)) {
      if (key.startsWith(prefix) && !activeKeys.has(key)) {
        delete state.workloadsExpanded[key];
      }
    }
  }

  function pruneExpiredWorkloadEntries(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const retentionMs = typeof WORKLOAD_RETENTION_MS === "number" ? WORKLOAD_RETENTION_MS : 60000;
    const scopeKey = String(scope || "overview");
    const entries = state.workloadBuffers[scopeKey];
    if (!Array.isArray(entries) || entries.length === 0) {
      return false;
    }
    const next = entries.filter((entry) => {
      if (!entry || entry.status !== "exited") {
        return true;
      }
      if (typeof entry.exitedAt !== "number" || !Number.isFinite(entry.exitedAt)) {
        return false;
      }
      return resolvedNow - entry.exitedAt < retentionMs;
    });
    if (next.length !== entries.length) {
      state.workloadBuffers[scopeKey] = next;
      pruneWorkloadExpandedKeys(scopeKey);
      return true;
    }
    return false;
  }

  function syncWorkloadBuffer(scope, incomingItems, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const retentionMs = typeof WORKLOAD_RETENTION_MS === "number" ? WORKLOAD_RETENTION_MS : 60000;
    const maxItems = typeof WORKLOAD_RING_BUFFER_MAX === "number" ? WORKLOAD_RING_BUFFER_MAX : 20;
    const scopeKey = String(scope || "overview");
    const prevEntries = Array.isArray(state.workloadBuffers[scopeKey])
      ? state.workloadBuffers[scopeKey]
      : [];
    const prevMap = new Map();
    for (const entry of prevEntries) {
      if (entry && entry.key) {
        prevMap.set(entry.key, entry);
      }
    }

    const liveKeys = new Set();
    const dupCounts = new Map();
    const liveEntries = [];
    const items = Array.isArray(incomingItems) ? incomingItems : [];

    for (const item of items) {
      if (!item || !item.data) {
        continue;
      }
      const kind = item.kind === "container" ? "container" : "process";
      const baseKey = buildWorkloadIdentityKey(kind, item.data);
      const dupIdx = dupCounts.get(baseKey) || 0;
      dupCounts.set(baseKey, dupIdx + 1);
      const key = dupIdx === 0 ? baseKey : `${baseKey}#${dupIdx}`;
      liveKeys.add(key);

      const existing = prevMap.get(key);
      let nextSeq;
      if (existing && existing.status === "live") {
        nextSeq = existing.seq;
      } else {
        state.workloadBufferSeq = (state.workloadBufferSeq || 0) + 1;
        nextSeq = state.workloadBufferSeq;
      }
      liveEntries.push({
        key,
        kind,
        data: cloneWorkloadData(kind, item.data),
        status: "live",
        firstSeenAt: existing ? existing.firstSeenAt : resolvedNow,
        lastSeenAt: resolvedNow,
        exitedAt: null,
        seq: nextSeq,
      });
    }

    const exitedEntries = [];
    for (const prev of prevEntries) {
      if (!prev || !prev.key || liveKeys.has(prev.key)) {
        continue;
      }
      const exitedAt =
        prev.status === "exited" && typeof prev.exitedAt === "number" ? prev.exitedAt : resolvedNow;
      if (resolvedNow - exitedAt >= retentionMs) {
        continue;
      }
      exitedEntries.push({
        key: prev.key,
        kind: prev.kind,
        data: cloneWorkloadData(prev.kind, prev.data),
        status: "exited",
        firstSeenAt: prev.firstSeenAt,
        lastSeenAt: prev.lastSeenAt,
        exitedAt,
        seq: prev.seq,
      });
    }

    exitedEntries.sort((a, b) => {
      if (b.exitedAt !== a.exitedAt) {
        return b.exitedAt - a.exitedAt;
      }
      if (b.lastSeenAt !== a.lastSeenAt) {
        return b.lastSeenAt - a.lastSeenAt;
      }
      return b.seq - a.seq;
    });

    const capped = [...liveEntries, ...exitedEntries].slice(0, maxItems);
    state.workloadBuffers[scopeKey] = capped;
    pruneWorkloadExpandedKeys(scopeKey);
    return capped;
  }

  function hasExitedWorkloadEntries(entries) {
    return Array.isArray(entries) && entries.some((entry) => entry && entry.status === "exited");
  }

  function getDisplayedWorkloadSnapshot(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const scopeKey = String(scope || "overview");
    if (state.workloadFrozen[scopeKey]) {
      const snap = state.workloadFrozenSnapshot[scopeKey];
      return {
        isFrozen: true,
        nowMs: snap && typeof snap.frozenAt === "number" ? snap.frozenAt : resolvedNow,
        entries: snap && Array.isArray(snap.entries) ? snap.entries : [],
      };
    }
    pruneExpiredWorkloadEntries(scopeKey, resolvedNow);
    return {
      isFrozen: false,
      nowMs: resolvedNow,
      entries: Array.isArray(state.workloadBuffers[scopeKey])
        ? state.workloadBuffers[scopeKey]
        : [],
    };
  }

  function stopWorkloadAgeTicker() {
    if (state.workloadAgeTimerId !== null) {
      if (typeof window.clearInterval === "function") {
        window.clearInterval(state.workloadAgeTimerId);
      }
      state.workloadAgeTimerId = null;
    }
  }

  function isWorkloadScopeVisible(scopeKey) {
    if (scopeKey === "overview") {
      return state.activeTab === "overview";
    }
    if (state.activeTab !== scopeKey) {
      return false;
    }
    if (typeof getAgentActiveView === "function") {
      return getAgentActiveView(scopeKey) === "history";
    }
    return Boolean(state.agentActiveView && state.agentActiveView[scopeKey] === "history");
  }

  function hasAnyLiveExitedScope() {
    ensureWorkloadStateMaps();
    for (const scopeKey of Object.keys(state.workloadBuffers)) {
      if (state.workloadFrozen[scopeKey] || !isWorkloadScopeVisible(scopeKey)) {
        continue;
      }
      if (hasExitedWorkloadEntries(state.workloadBuffers[scopeKey])) {
        return true;
      }
    }
    return false;
  }

  function updateMountedAgentWorkloadViewport(role, options = null) {
    const container = els.agentContainers[role];
    if (!container || typeof container.querySelector !== "function") {
      return;
    }
    const listEl = container.querySelector(".agent-workloads-list");
    const freezeBtn = container.querySelector(".workload-freeze-btn");
    const clearBtn = container.querySelector(".workload-clear-btn");
    if (!listEl) {
      return;
    }
    const forceRender = Boolean(options && options.force);
    const idleMsg =
      typeof listEl.getAttribute === "function"
        ? listEl.getAttribute("data-idle-message") || "Idle — no active workloads"
        : "Idle — no active workloads";
    const snap = getDisplayedWorkloadSnapshot(role, Date.now());
    const hasMountedChildren = Boolean(
      (listEl.children && listEl.children.length > 0) ||
      (listEl.childNodes && listEl.childNodes.length > 0)
    );
    if (snap.isFrozen && !forceRender && hasMountedChildren) {
      syncWorkloadControlButtons(
        freezeBtn,
        clearBtn,
        listEl,
        true,
        hasExitedWorkloadEntries(snap.entries)
      );
      if (
        state.workloadScrollTop &&
        typeof state.workloadScrollTop[role] === "number" &&
        Number.isFinite(state.workloadScrollTop[role]) &&
        state.workloadScrollTop[role] > 0 &&
        listEl.scrollTop !== state.workloadScrollTop[role]
      ) {
        listEl.scrollTop = state.workloadScrollTop[role];
      }
      return;
    }
    renderWorkloadEntriesIntoViewport(listEl, snap.entries, {
      scope: role,
      isFrozen: snap.isFrozen,
      nowMs: snap.nowMs,
      idleMessage: idleMsg,
    });
    syncWorkloadControlButtons(
      freezeBtn,
      clearBtn,
      listEl,
      snap.isFrozen,
      hasExitedWorkloadEntries(snap.entries)
    );
  }

  function tickWorkloadExitedAges() {
    const nowMs = Date.now();
    for (const scopeKey of Object.keys(state.workloadBuffers)) {
      if (state.workloadFrozen[scopeKey]) {
        continue;
      }
      const removed = pruneExpiredWorkloadEntries(scopeKey, nowMs);
      if (removed) {
        if (scopeKey === "overview") {
          renderOverviewWorkloadsViewport(nowMs);
        } else {
          updateMountedAgentWorkloadViewport(scopeKey);
        }
      }
    }

    if (typeof document.querySelectorAll === "function") {
      const badges = document.querySelectorAll(
        '.workloads-list:not([data-workload-frozen="true"]) [data-workload-exited-at]'
      );
      for (const badge of badges) {
        const rawExitedAt = badge.getAttribute("data-workload-exited-at");
        const exitedAtMs = Number(rawExitedAt);
        if (Number.isFinite(exitedAtMs)) {
          const nextText = formatWorkloadExitAge(exitedAtMs, nowMs);
          if (badge.textContent !== nextText) {
            badge.textContent = nextText;
          }
        }
      }
    }

    if (!hasAnyLiveExitedScope()) {
      stopWorkloadAgeTicker();
    }
  }

  function syncWorkloadAgeTicker() {
    if (!hasAnyLiveExitedScope()) {
      stopWorkloadAgeTicker();
      return;
    }
    if (state.workloadAgeTimerId === null && typeof window.setInterval === "function") {
      state.workloadAgeTimerId = window.setInterval(tickWorkloadExitedAges, 1000);
    }
  }

  function syncWorkloadControlButtons(freezeBtn, clearBtn, listEl, isFrozen, hasExited) {
    if (freezeBtn) {
      freezeBtn.textContent = isFrozen ? "Resume" : "Freeze";
      freezeBtn.setAttribute("aria-pressed", String(isFrozen));
      freezeBtn.classList.toggle("is-frozen", isFrozen);
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          freezeBtn,
          isFrozen ? "Resume live workload updates" : "Freeze workload list to inspect commands"
        );
      }
    }
    if (clearBtn) {
      clearBtn.disabled = !hasExited;
      clearBtn.setAttribute("aria-disabled", String(!hasExited));
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          clearBtn,
          hasExited ? "Clear recently exited workloads" : "No recently exited workloads to clear"
        );
      }
    }
    if (listEl) {
      listEl.classList.toggle("is-frozen", isFrozen);
      listEl.setAttribute("data-workload-frozen", String(isFrozen));
    }
  }

  function toggleWorkloadFreeze(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const scopeKey = String(scope || "overview");
    const currentlyFrozen = Boolean(state.workloadFrozen[scopeKey]);
    if (!currentlyFrozen) {
      pruneExpiredWorkloadEntries(scopeKey, resolvedNow);
      state.workloadFrozen[scopeKey] = true;
      state.workloadFrozenSnapshot[scopeKey] = {
        frozenAt: resolvedNow,
        entries: cloneWorkloadEntries(state.workloadBuffers[scopeKey] || []),
      };
    } else {
      state.workloadFrozen[scopeKey] = false;
      delete state.workloadFrozenSnapshot[scopeKey];
      pruneExpiredWorkloadEntries(scopeKey, resolvedNow);
    }

    if (scopeKey === "overview") {
      renderOverviewWorkloadsViewport(resolvedNow);
    } else {
      updateMountedAgentWorkloadViewport(scopeKey, { force: true });
    }
    syncWorkloadAgeTicker();
  }

  function clearRecentWorkloads(scope, nowMs = null) {
    ensureWorkloadStateMaps();
    const resolvedNow = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
    const scopeKey = String(scope || "overview");
    if (Array.isArray(state.workloadBuffers[scopeKey])) {
      state.workloadBuffers[scopeKey] = state.workloadBuffers[scopeKey].filter(
        (entry) => entry && entry.status !== "exited"
      );
    }
    const frozenSnap = state.workloadFrozenSnapshot[scopeKey];
    if (frozenSnap && Array.isArray(frozenSnap.entries)) {
      frozenSnap.entries = frozenSnap.entries.filter(
        (entry) => entry && entry.status !== "exited"
      );
    }
    pruneWorkloadExpandedKeys(scopeKey);

    if (scopeKey === "overview") {
      renderOverviewWorkloadsViewport(resolvedNow);
    } else {
      updateMountedAgentWorkloadViewport(scopeKey, { force: true });
    }
    syncWorkloadAgeTicker();
  }

  function createWorkloadCommandBox(text, options = null) {
    ensureWorkloadStateMaps();
    const commandStr = String(text || "");
    const fullCommand =
      options && options.fullCommand && String(options.fullCommand).trim()
        ? String(options.fullCommand).trim()
        : commandStr;
    const scope = options && options.scope ? String(options.scope) : "overview";
    const itemKey = options && options.key ? String(options.key) : "";
    const expandKey = itemKey ? `${scope}:${itemKey}` : "";
    const isExpanded = Boolean(expandKey && state.workloadsExpanded[expandKey]);

    const box = el(
      "button",
      `workload-command workload-command-btn mono${isExpanded ? " is-expanded" : ""}`
    );
    box.type = "button";
    box.setAttribute("aria-expanded", String(isExpanded));
    if (itemKey) {
      box.setAttribute("data-workload-key", itemKey);
    }
    const tipText = isExpanded ? "Click to collapse command" : "Click to expand full command";
    if (typeof setCustomTooltip === "function") {
      setCustomTooltip(box, tipText);
    }

    const textNode = el("span", "workload-command-text", commandStr);
    if (isExpanded && fullCommand !== commandStr) {
      textNode.textContent = fullCommand;
    }
    box.appendChild(textNode);
    const cue = el("span", "workload-command-cue", isExpanded ? "Collapse" : "Expand");
    cue.setAttribute("aria-hidden", "true");
    box.appendChild(cue);

    box.addEventListener("click", () => {
      const currentlyExpanded = box.classList.contains("is-expanded");
      const nextExpanded = !currentlyExpanded;
      if (expandKey) {
        if (nextExpanded) {
          state.workloadsExpanded[expandKey] = true;
        } else {
          delete state.workloadsExpanded[expandKey];
        }
      }
      box.classList.toggle("is-expanded", nextExpanded);
      box.setAttribute("aria-expanded", String(nextExpanded));
      textNode.textContent = nextExpanded ? fullCommand : commandStr;
      cue.textContent = nextExpanded ? "Collapse" : "Expand";
      if (typeof setCustomTooltip === "function") {
        setCustomTooltip(
          box,
          nextExpanded ? "Click to collapse command" : "Click to expand full command"
        );
      }
    });
    return box;
  }

