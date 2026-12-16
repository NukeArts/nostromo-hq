  function navigateToBoardArtifact(
    artifactToken,
    { project = "", scrollToPreview = true } = {}
  ) {
    const target = resolveBoardArtifactTarget(artifactToken);
    if (!target) {
      return;
    }
    hideDarkTooltip();
    if (state.bossDialogueModalOpen) {
      closeBossDialogueModal({ restoreFocus: false, preserveNavigation: true });
    }
    if (state.uberAgent && state.uberAgent.open) {
      if (
        typeof isMobileUberViewport === "function" &&
        isMobileUberViewport() &&
        typeof closeUberAgentDrawer === "function"
      ) {
        closeUberAgentDrawer({ restoreFocus: false, preserveNavigation: true });
      } else {
        state.uberAgent.navigatedWhileOpen = true;
      }
    }
    const targetRole = target.role;
    setActiveTab(targetRole, { updateHash: true });
    if (state.agentActiveView) {
      state.agentActiveView[targetRole] = "report";
    }
    const trimmedProject = typeof project === "string" ? project.trim() : "";
    if (trimmedProject) {
      state.selectedArtifactProject[targetRole] = trimmedProject;
    }
    if (targetRole === "boss") {
      state.bossAgentCoreExpanded = true;
      if (els.bossAgentDetails) {
        els.bossAgentDetails.open = true;
      }
    }
    const agentObj =
      state.latestAgents && Array.isArray(state.latestAgents.agents)
        ? state.latestAgents.agents.find((item) => item && item.role === targetRole)
        : null;
    if (agentObj) {
      renderAgentView(agentObj);
    }
    if (scrollToPreview) {
      const agentContainer = els.agentContainers ? els.agentContainers[targetRole] : null;
      const artifactPanel =
        agentContainer && typeof agentContainer.querySelector === "function"
          ? agentContainer.querySelector(".agent-artifact-panel")
          : null;
      const scrollTarget =
        artifactPanel ||
        (targetRole === "boss" ? els.bossAgentDetails : null) ||
        agentContainer ||
        (els.tabPanels ? els.tabPanels[targetRole] : null);
      if (scrollTarget && typeof scrollTarget.scrollIntoView === "function") {
        scrollTarget.scrollIntoView({
          behavior: getScrollBehavior(),
          block: "start",
        });
      }
    }
  }

  function navigateToBossProjectFilter(projectName, statusFilter = "") {
    const trimmedProject = String(projectName || "").trim();
    const trimmedStatus = String(statusFilter || "").trim();
    closeProjectOverviewModal({ restoreFocus: false });
    hideDarkTooltip();
    state.bossTicketProjectFilter = trimmedProject;
    state.bossTicketStatusFilter = trimmedStatus;
    state.bossTicketsExpanded = false;
    setActiveTab("boss", { updateHash: true });
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
      const allTickets = Array.isArray(state.latestTickets.tickets)
        ? state.latestTickets.tickets
        : [];
      const matching = allTickets.filter((t) => {
        if (!t) {
          return false;
        }
        if (trimmedProject && t.project !== trimmedProject) {
          return false;
        }
        if (trimmedStatus && t.status !== trimmedStatus) {
          return false;
        }
        return true;
      });
      const currentMatches = matching.some(
        (t) => String(t.id) === String(state.selectedBossTicketId)
      );
      if (!currentMatches && matching.length > 0) {
        void selectBossTicket(matching[0].id, {
          openMobileDetail: false,
          scrollToDetail: false,
          ticketKey: matching[0].ticket_key || "",
        });
      }
    }
  }

  function _renderBossTicketsStatusBar(
    ticketsPayload,
    projectFilter,
    baseTickets,
    totalCount,
    byStatus
  ) {
    const statusBarFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const statusBarNodes = [];
    const appendStatusNode = (node) => {
      if (statusBarFrag) statusBarFrag.appendChild(node);
      else statusBarNodes.push(node);
    };
    if (projectFilter) {
      const projectChip = el("button", "boss-project-filter-chip");
      projectChip.type = "button";
      projectChip.setAttribute("data-project-filter", projectFilter);
      const clearTip = `Clear project filter (${projectFilter})`;
      setCustomTooltip(projectChip, clearTip, clearTip);
      projectChip.appendChild(
        el("span", "boss-project-filter-label mono", `Project: ${projectFilter}`)
      );
      const clearIcon = el("span", "boss-project-filter-clear", "×");
      clearIcon.setAttribute("aria-hidden", "true");
      projectChip.appendChild(clearIcon);
      projectChip.addEventListener("click", () => {
        hideDarkTooltip();
        state.bossTicketProjectFilter = "";
        renderBossTicketList(ticketsPayload);
      });
      appendStatusNode(projectChip);
    }

    const overnightCount = baseTickets.filter(
      (t) => t && Boolean(t.overnight) && String(t.status || "").toLowerCase() !== "done"
    ).length;
    const statusChoices = [
      { key: "", label: `All (${totalCount})` },
      { key: "open", label: `${formatTicketStatusLabel("open")} (${byStatus.open || 0})` },
      {
        key: "in_progress",
        label: `${formatTicketStatusLabel("in_progress")} (${byStatus.in_progress || 0})`,
      },
      {
        key: "in_review",
        label: `${formatTicketStatusLabel("in_review")} (${byStatus.in_review || 0})`,
      },
      { key: "blocked", label: `${formatTicketStatusLabel("blocked")} (${byStatus.blocked || 0})` },
      { key: "done", label: `${formatTicketStatusLabel("done")} (${byStatus.done || 0})` },
    ];
    if (overnightCount > 0 || state.bossTicketStatusFilter === "overnight") {
      statusChoices.push({ key: "overnight", label: `🌙 Overnight (${overnightCount})` });
    }
    for (const item of statusChoices) {
      const isSelected = state.bossTicketStatusFilter === item.key;
      const btn = el(
        "button",
        `artifact-project-btn${isSelected ? " is-active" : ""}`,
        item.label
      );
      btn.type = "button";
      btn.setAttribute("data-status", item.key);
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.addEventListener("click", () => {
        state.bossTicketStatusFilter = item.key;
        renderBossTicketList(ticketsPayload);
      });
      appendStatusNode(btn);
    }
    if (statusBarFrag) replaceNodeChildren(els.bossTicketsStatusBar, statusBarFrag);
    else replaceNodeChildren(els.bossTicketsStatusBar, ...statusBarNodes);
  }

  function buildBossTicketCard(ticket) {
    const isSelected = state.selectedBossTicketId === ticket.id;
    const card = el("button", `boss-ticket-card${isSelected ? " is-selected" : ""}`);
    card.type = "button";
    card.setAttribute("role", "listitem");

    const top = el("div", "boss-ticket-card-top");
    const leftMeta = el("div", "boss-dialogue-meta-group");
    leftMeta.appendChild(el("span", "badge badge-info mono", ticket.ticket_key));
    leftMeta.appendChild(
      el(
        "span",
        "boss-ticket-card-meta mono",
        `${ticket.project} · ${formatTicketTypeLabel(ticket.type)}`
      )
    );
    top.appendChild(leftMeta);

    const rightBadges = el("div", "workspace-badges boss-ticket-card-badges");
    const isNotDone = String(ticket.status || "").toLowerCase() !== "done";
    const activeRun = findLatestCrewRunForTicket(ticket);
    const isRunning = Boolean(activeRun && activeRun.status === "running");

    // Enforce <= 3 metadata badges per card: key + at most 1 live/queue/estimate chip + status
    if (isRunning) {
      const runtime =
        typeof resolveLiveRunPrimaryRuntime === "function"
          ? resolveLiveRunPrimaryRuntime(activeRun)
          : null;
      const llmInfo =
        runtime && typeof formatCompactLlmInfo === "function"
          ? formatCompactLlmInfo(runtime.model, runtime.effort, runtime.engine)
          : null;
      if (llmInfo) {
        const llmChip = el("span", "boss-ticket-llm-chip is-live-running mono");
        llmChip.setAttribute("data-provider", llmInfo.provider);
        const dot = el("span", `llm-prov-dot is-${llmInfo.provider}`);
        dot.setAttribute("aria-hidden", "true");
        llmChip.appendChild(dot);
        llmChip.appendChild(el("span", "boss-ticket-llm-text", llmInfo.label));
        setCustomTooltip(llmChip, formatCrewRunLiveTooltip(activeRun), llmInfo.label);
        rightBadges.appendChild(llmChip);
      } else {
        const badgeText = formatTicketCardCrewBadgeLabel(activeRun);
        const livePill = el("span", "badge badge-info is-live-running", badgeText);
        setCustomTooltip(livePill, formatCrewRunLiveTooltip(activeRun), badgeText);
        rightBadges.appendChild(livePill);
      }
    } else if (Number(ticket.priority || 0) > 0 && isNotDone) {
      const prioBadge = el("span", "boss-ticket-priority-tag mono", "Bumped ↑");
      setCustomTooltip(prioBadge, "Prioritized #1 in Autopilot queue");
      rightBadges.appendChild(prioBadge);
    } else if (Boolean(ticket.overnight) && isNotDone) {
      const nightBadge = el("span", "boss-ticket-overnight-tag mono", "🌙 Overnight");
      setCustomTooltip(nightBadge, "Queued in Autopilot Overnight Pool");
      rightBadges.appendChild(nightBadge);
    } else if (typeof buildBossTicketEstimatePill === "function") {
      const estimatePill = buildBossTicketEstimatePill(ticket);
      if (estimatePill) rightBadges.appendChild(estimatePill);
    }
    rightBadges.appendChild(
      el(
        "span",
        `badge badge-${ticketStatusVariant(ticket.status)}`,
        formatTicketStatusLabel(ticket.status)
      )
    );
    top.appendChild(rightBadges);

    card.appendChild(top);
    card.appendChild(el("p", "boss-ticket-card-title", ticket.title));
    card.addEventListener("click", () => {
      void selectBossTicket(ticket.id, {
        openMobileDetail: true,
        scrollToDetail: true,
        ticketKey: ticket.ticket_key || "",
      });
    });
    return card;
  }

  function _renderBossTicketListDisclosure(filtered, visibleTickets, ticketsExpanded) {
    if (!els.bossTicketListDisclosure) return;
    if (filtered.length <= DEFAULT_BOSS_TICKETS_LIMIT) {
      replaceNodeChildren(els.bossTicketListDisclosure);
      els.bossTicketListDisclosure.classList.add("hidden");
      return;
    }
    const metaEl = el(
      "span",
      "panel-meta mono",
      `Showing ${visibleTickets.length} of ${filtered.length} tickets`
    );
    const toggleBtn = el(
      "button",
      "btn-secondary btn-disclosure",
      ticketsExpanded ? "Show fewer" : `Show all ${filtered.length} tickets`
    );
    toggleBtn.type = "button";
    toggleBtn.setAttribute("aria-expanded", String(ticketsExpanded));
    toggleBtn.addEventListener("click", () => {
      state.bossTicketsExpanded = !state.bossTicketsExpanded;
      if (state.latestTickets) renderBossTicketList(state.latestTickets);
    });
    if (typeof document.createDocumentFragment === "function") {
      const discFrag = document.createDocumentFragment();
      discFrag.appendChild(metaEl);
      discFrag.appendChild(toggleBtn);
      replaceNodeChildren(els.bossTicketListDisclosure, discFrag);
    } else {
      replaceNodeChildren(els.bossTicketListDisclosure, metaEl, toggleBtn);
    }
    els.bossTicketListDisclosure.classList.remove("hidden");
  }

  function renderBossTicketList(ticketsPayload) {
    if (!els.bossTicketList || !els.bossTicketsStatusBar) return;

    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    const projectFilter = String(state.bossTicketProjectFilter || "").trim();
    const baseTickets = projectFilter
      ? allTickets.filter((t) => t && t.project === projectFilter)
      : allTickets;

    let totalCount = ticketsPayload.total || 0;
    let byStatus = ticketsPayload.by_status || {};
    if (projectFilter) {
      totalCount = baseTickets.length;
      const scopedCounts = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
      for (const ticket of baseTickets) {
        if (ticket && Object.prototype.hasOwnProperty.call(scopedCounts, ticket.status)) {
          scopedCounts[ticket.status] += 1;
        }
      }
      byStatus = scopedCounts;
    }

    _renderBossTicketsStatusBar(
      ticketsPayload,
      projectFilter,
      baseTickets,
      totalCount,
      byStatus
    );

    const statusFiltered =
      state.bossTicketStatusFilter === "overnight"
        ? allTickets.filter(
            (t) => t && Boolean(t.overnight) && String(t.status || "").toLowerCase() !== "done"
          )
        : state.bossTicketStatusFilter
          ? allTickets.filter((t) => t.status === state.bossTicketStatusFilter)
          : allTickets;
    const filtered = projectFilter
      ? statusFiltered.filter((t) => t && t.project === projectFilter)
      : statusFiltered;

    const prevListScrollTop =
      typeof els.bossTicketList.scrollTop === "number" &&
      Number.isFinite(els.bossTicketList.scrollTop)
        ? els.bossTicketList.scrollTop
        : 0;
    const prevListScrollLeft =
      typeof els.bossTicketList.scrollLeft === "number" &&
      Number.isFinite(els.bossTicketList.scrollLeft)
        ? els.bossTicketList.scrollLeft
        : 0;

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
      replaceNodeChildren(els.bossTicketList, empty);
      if (els.bossTicketListDisclosure) {
        replaceNodeChildren(els.bossTicketListDisclosure);
        els.bossTicketListDisclosure.classList.add("hidden");
      }
      return;
    }

    const ticketsExpanded = Boolean(state.bossTicketsExpanded);
    const visibleTickets = ticketsExpanded
      ? filtered
      : filtered.slice(0, DEFAULT_BOSS_TICKETS_LIMIT);

    const listFrag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : null;
    const listCards = [];
    for (const ticket of visibleTickets) {
      const card = buildBossTicketCard(ticket);
      if (listFrag) listFrag.appendChild(card);
      else listCards.push(card);
    }
    if (listFrag) replaceNodeChildren(els.bossTicketList, listFrag);
    else replaceNodeChildren(els.bossTicketList, ...listCards);

    if (prevListScrollTop > 0) els.bossTicketList.scrollTop = prevListScrollTop;
    if (prevListScrollLeft > 0) els.bossTicketList.scrollLeft = prevListScrollLeft;

    _renderBossTicketListDisclosure(filtered, visibleTickets, ticketsExpanded);
  }

  function renderBossTicketsOverview(ticketsPayload) {
    if (!ticketsPayload || !els.bossTicketsStatusBadge) {
      return;
    }
    state.bossTicketsOverviewSeq += 1;
    state.latestTickets = ticketsPayload;
    const statusInfo = collectorStatusMeta(ticketsPayload.status);
    setBadge(els.bossTicketsStatusBadge, statusInfo.label, statusInfo.variant);
    if (els.bossTicketsSummary) {
      const nextSummary = formatBossTicketsSummary(ticketsPayload);
      if (els.bossTicketsSummary.textContent !== nextSummary) {
        els.bossTicketsSummary.textContent = nextSummary;
      }
    }
    state.bossDetailFetchError = null;
    setNotice(
      els.bossTicketsNotice,
      ticketsPayload.error,
      ticketsPayload.status === "unavailable"
    );

    renderBossTicketList(ticketsPayload);
    if (!state.isRefreshing && state.latestWorkspaces) {
      renderWorkspaces(state.latestWorkspaces);
    }
    pruneAllStaleLaunchNotices();
    if (state.latestTelemetry) {
      renderOverviewTelemetryKpis(state.latestTelemetry);
    }
    if (state.latestCrew) {
      renderOverviewActiveCrews(state.latestCrew);
      renderBossActiveCrews(state.latestCrew);
    }

    const pendingDeepLinkKey = state.pendingDeepLinkTicketKey;
    if (pendingDeepLinkKey) {
      state.pendingDeepLinkTicketKey = null;
      void navigateToTicketKey(pendingDeepLinkKey, {
        updateHash: true,
        scrollToDetail: true,
        pushHistory: false,
      });
      return;
    }

    const allTickets = Array.isArray(ticketsPayload.tickets) ? ticketsPayload.tickets : [];
    if (allTickets.length === 0) {
      state.bossTicketRequestSeq += 1;
      state.selectedBossTicketId = null;
      state.selectedBossTicketDetail = null;
      renderBossTicketDetail(null);
      if (state.bossMobileView === "detail") {
        setBossMobileView("list");
      }
      return;
    }

    const hadSelectedTicket =
      state.selectedBossTicketId !== null && state.selectedBossTicketId !== undefined;
    const stillExists = allTickets.some(
      (t) => String(t.id) === String(state.selectedBossTicketId)
    );
    if (!stillExists) {
      if (hadSelectedTicket && state.bossMobileView === "detail") {
        setBossMobileView("list");
      }
      const preferred = allTickets.find((t) => t.status === "open") || allTickets[0];
      void selectBossTicket(preferred.id, {
        openMobileDetail: false,
        scrollToDetail: false,
        ticketKey: preferred.ticket_key || "",
      });
    } else if (state.activeTab === "boss" && state.selectedBossTicketId !== null) {
      void selectBossTicket(state.selectedBossTicketId, {
        openMobileDetail: false,
        scrollToDetail: false,
      });
    }
  }

  async function handleBossDialogueSubmit(event) {
    event.preventDefault();
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    setNotice(els.bossDialogueError, null);
    const content = els.bossDialogueInput.value;
    if (!content.trim()) {
      setNotice(els.bossDialogueError, "Dialogue message cannot be empty.", true);
      setBossComposerMode("write");
      els.bossDialogueInput.focus();
      return;
    }
    const targetTicketId = String(state.selectedBossTicketDetail.id);
    const role =
      els.bossDialogueRole && els.bossDialogueRole.value === "boss" ? "boss" : "user";
    els.bossDialogueSubmitBtn.disabled = true;
    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(targetTicketId)}/dialogue`,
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
      if (
        !state.selectedBossTicketDetail ||
        String(state.selectedBossTicketDetail.id) !== targetTicketId
      ) {
        return;
      }
      els.bossDialogueInput.value = "";
      setBossComposerMode("write");
      state.selectedBossTicketDetail = {
        ...state.selectedBossTicketDetail,
        updated_at: entry.created_at,
        context: [...(state.selectedBossTicketDetail.context || []), entry],
      };
      state.bossDialoguePendingScrollBehavior = { type: "anchor-bottom" };
      renderBossTicketDetail(state.selectedBossTicketDetail);
    } catch (err) {
      if (String(state.selectedBossTicketId) !== targetTicketId) {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to post dialogue message";
      setNotice(els.bossDialogueError, message, true);
    } finally {
      els.bossDialogueSubmitBtn.disabled = false;
    }
  }

  const BOSS_TICKET_HASH_RE = /^boss\/(tkt-\d+)\/?$/i;

  function parseHashRoute(rawHashValue = window.location.hash) {
    const raw = String(rawHashValue || "")
      .replace(/^#/, "")
      .trim();
    const lower = raw.toLowerCase();
    if (VALID_TABS.has(lower)) {
      return { tab: lower, ticketKey: null };
    }
    const ticketMatch = BOSS_TICKET_HASH_RE.exec(raw);
    if (ticketMatch) {
      return { tab: "boss", ticketKey: ticketMatch[1].toUpperCase() };
    }
    return { tab: "overview", ticketKey: null };
  }

  function syncUrlHash(nextHash, { push = false } = {}) {
    if (
      typeof window !== "undefined" &&
      window.location &&
      window.history &&
      window.location.hash !== nextHash
    ) {
      if (state.uberAgent && state.uberAgent.open) {
        state.uberAgent.navigatedWhileOpen = true;
      }
      if (
        push &&
        !(state.uberAgent && state.uberAgent.open) &&
        typeof window.history.pushState === "function"
      ) {
        try {
          const prevState =
            window.history.state && typeof window.history.state === "object"
              ? window.history.state
              : {};
          window.history.pushState({ ...prevState, __hqTab: nextHash }, "", nextHash);
          return;
        } catch (_pushErr) {
          // fallback to replaceState
        }
      }
      if (typeof window.history.replaceState === "function") {
        window.history.replaceState(null, "", nextHash);
      }
    }
  }

