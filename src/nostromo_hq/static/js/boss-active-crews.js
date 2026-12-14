  function ensureBossActiveCrewsStructure() {
    if (!els.bossActiveCrews) {
      return false;
    }
    const hasAttachedGrid = Boolean(
      els.bossActiveCrewsGrid && els.bossActiveCrewsGrid.parentNode === els.bossActiveCrews
    );
    if (hasAttachedGrid) {
      return true;
    }
    if (els.bossActiveCrews.children && els.bossActiveCrews.children.length > 0 && els.bossActiveCrewsGrid) {
      return true;
    }

    // Populate persistent structure once for minimal DOM test harnesses where #boss-active-crews starts empty.
    const header = el("div", "boss-active-crews-header");
    const left = el("div", "boss-active-crews-header-left active-crews-header-left");

    const dot = els.bossActiveCrewsDot || el("span", "boss-active-crews-dot");
    dot.id = "boss-active-crews-dot";
    dot.className = "boss-active-crews-dot";
    dot.setAttribute("aria-hidden", "true");
    els.bossActiveCrewsDot = dot;
    left.appendChild(dot);

    const title = el("h2", "boss-active-crews-title", "Active Crews");
    title.id = "boss-active-crews-title";
    left.appendChild(title);

    const summary = els.bossActiveCrewsSummary || el("span", "panel-meta mono");
    summary.id = "boss-active-crews-summary";
    summary.className = "panel-meta mono";
    els.bossActiveCrewsSummary = summary;
    left.appendChild(summary);

    const badge = els.bossActiveCrewsBadge || el("span", "badge badge-neutral");
    badge.id = "boss-active-crews-badge";
    badge.className = "badge badge-neutral";
    els.bossActiveCrewsBadge = badge;
    left.appendChild(badge);

    header.appendChild(left);
    if (els.bossAutopilotControls && !els.bossAutopilotControls.parentNode) {
      header.appendChild(els.bossAutopilotControls);
    }
    els.bossActiveCrews.appendChild(header);

    const notice = els.bossActiveCrewsNotice || el("div", "alert-banner boss-active-crews-alert hidden");
    notice.id = "boss-active-crews-notice";
    notice.className = "alert-banner boss-active-crews-alert hidden";
    notice.setAttribute("role", "status");
    els.bossActiveCrewsNotice = notice;
    els.bossActiveCrews.appendChild(notice);

    const grid = els.bossActiveCrewsGrid || el("div", "boss-active-crews-grid hidden");
    grid.id = "boss-active-crews-grid";
    grid.className = "boss-active-crews-grid hidden";
    els.bossActiveCrewsGrid = grid;
    els.bossActiveCrews.appendChild(grid);

    return true;
  }

  function renderBossActiveCrews(crewPayload) {
    if (!ensureBossActiveCrewsStructure()) {
      return;
    }
    const payload = crewPayload || state.latestCrew;
    const maxSlots = getMaxConcurrentCrews();
    const liveRuns = getLiveCrewRuns();

    if (liveRuns.length === 0) {
      els.bossActiveCrews.classList.add("is-idle");
      if (els.bossActiveCrewsDot) {
        els.bossActiveCrewsDot.classList.remove("hidden");
      }
      if (els.bossActiveCrewsSummary) {
        els.bossActiveCrewsSummary.textContent = `0/${maxSlots} slots running`;
      }
      if (els.bossActiveCrewsBadge) {
        els.bossActiveCrewsBadge.textContent = "Ready";
        els.bossActiveCrewsBadge.className = "badge badge-neutral";
      }
      if (els.bossActiveCrewsGrid) {
        if (typeof replaceNodeChildren === "function") {
          replaceNodeChildren(els.bossActiveCrewsGrid);
        } else {
          clearNode(els.bossActiveCrewsGrid);
        }
        els.bossActiveCrewsGrid.classList.add("hidden");
      }
    } else {
      els.bossActiveCrews.classList.remove("is-idle");
      if (els.bossActiveCrewsDot) {
        els.bossActiveCrewsDot.classList.add("hidden");
      }
      if (els.bossActiveCrewsSummary) {
        els.bossActiveCrewsSummary.textContent = `${liveRuns.length}/${maxSlots} running`;
      }
      if (els.bossActiveCrewsBadge) {
        if (liveRuns.length >= maxSlots) {
          els.bossActiveCrewsBadge.textContent = `${liveRuns.length}/${maxSlots} busy`;
          els.bossActiveCrewsBadge.className = "badge badge-warn";
        } else {
          const openSlots = maxSlots - liveRuns.length;
          els.bossActiveCrewsBadge.textContent = `${openSlots} ${openSlots === 1 ? "slot" : "slots"} open`;
          els.bossActiveCrewsBadge.className = "panel-meta mono";
        }
      }

      if (els.bossActiveCrewsGrid) {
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
        const bossGridFrag =
          typeof document.createDocumentFragment === "function"
            ? document.createDocumentFragment()
            : null;
        const bossGridCards = [];
        const addBossCard = (card) => {
          if (bossGridFrag) {
            bossGridFrag.appendChild(card);
          } else {
            bossGridCards.push(card);
          }
        };
        const slotCount = Math.max(1, maxSlots);
        if (liveRuns.length < slotCount) {
          const pinnedSlots = new Array(slotCount).fill(null);
          const unpinned = [];
          for (const run of liveRuns) {
            const slotNum = crewSlotSortKey(run.crew_id);
            if (slotNum >= 1 && slotNum <= slotCount && !pinnedSlots[slotNum - 1]) {
              pinnedSlots[slotNum - 1] = run;
            } else {
              unpinned.push(run);
            }
          }
          for (const run of unpinned) {
            const openIdx = pinnedSlots.findIndex((item) => item === null);
            if (openIdx !== -1) {
              pinnedSlots[openIdx] = run;
            }
          }
          pinnedSlots.forEach((run, idx) => {
            const slotLabel = `Crew ${idx + 1}`;
            if (run) {
              addBossCard(buildActiveCrewSlotCard(run, slotLabel));
            } else {
              addBossCard(buildOpenCrewSlotCard(slotLabel));
            }
          });
        } else {
          liveRuns.forEach((run, idx) => {
            addBossCard(buildActiveCrewSlotCard(run, `Crew ${idx + 1}`));
          });
        }
        els.bossActiveCrewsGrid.classList.remove("hidden");
        if (bossGridFrag) {
          swapChildren(els.bossActiveCrewsGrid, bossGridFrag);
        } else {
          swapChildren(els.bossActiveCrewsGrid, ...bossGridCards);
        }
      }
    }

    renderActiveCrewsNotices(payload);
  }

  function renderCrewRuns(crewPayload) {
    if (!crewPayload) {
      return;
    }
    state.latestCrew = crewPayload;
    clearReopenedSuppressionForRunningCrews(crewPayload);
    pruneAllStaleLaunchNotices();
    renderOverviewActiveCrews(crewPayload);
    renderOverviewTabCrewPill(crewPayload);
    renderBossActiveCrews(crewPayload);
    if (state.latestTickets) {
      renderBossTicketList(state.latestTickets);
    }
    if (
      state.selectedBossTicketDetail &&
      String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)
    ) {
      renderBossCrewControls(state.selectedBossTicketDetail);
    }
    syncCrewElapsedTicker();
  }

  const IGNORED_TICKET_STATUS_KEYS = new Set([
    "__proto__",
    "prototype",
    "constructor",
    "tostring",
    "valueof",
    "hasownproperty",
    "isprototypeof",
    "propertyisenumerable",
    "tolocalestring",
  ]);

  const CANONICAL_SUMMARY_LABEL_TO_KEY = Object.assign(Object.create(null), {
    open: "open",
    "in progress": "in_progress",
    "in review": "in_review",
    blocked: "blocked",
    done: "done",
  });

  function isIgnoredTicketStatusKey(rawKey) {
    if (rawKey === null || rawKey === undefined) {
      return true;
    }
    const trimmed = String(rawKey).trim();
    if (!trimmed) {
      return true;
    }
    const lower = trimmed.toLowerCase();
    return (
      IGNORED_TICKET_STATUS_KEYS.has(lower) ||
      Object.prototype.hasOwnProperty.call(Object.prototype, trimmed) ||
      Object.prototype.hasOwnProperty.call(Object.prototype, lower)
    );
  }

  function sanitizeSummaryCount(value) {
    if (value === null || value === undefined || typeof value === "boolean") {
      return 0;
    }
    if (typeof value === "string" && value.trim() === "") {
      return 0;
    }
    if (typeof value === "object" || typeof value === "symbol") {
      return 0;
    }
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return 0;
    }
    return Math.max(0, Math.trunc(numeric));
  }

  function parseOptionalSummaryTotal(value) {
    if (value === null || value === undefined || typeof value === "boolean") {
      return null;
    }
    if (typeof value === "string" && value.trim() === "") {
      return null;
    }
    if (typeof value === "object" || typeof value === "symbol") {
      return null;
    }
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return null;
    }
    return Math.max(0, Math.trunc(numeric));
  }

  function humanizeSummaryStatusKey(statusKey) {
    return String(statusKey || "")
      .trim()
      .toLowerCase()
      .replace(/[_\-\s]+/g, " ")
      .trim();
  }

  function formatBossTicketsSummary(ticketsPayload) {
    const payload =
      ticketsPayload !== null &&
        ticketsPayload !== undefined &&
        typeof ticketsPayload === "object"
        ? ticketsPayload
        : null;
    const hasByStatusObject =
      payload !== null &&
      payload.by_status !== null &&
      typeof payload.by_status === "object" &&
      !Array.isArray(payload.by_status);
    const rawByStatus = hasByStatusObject
      ? payload.by_status
      : payload !== null && Array.isArray(payload.tickets)
        ? recomputeTicketsByStatus(payload.tickets)
        : Object.create(null);

    const canonicalCounts = Object.assign(Object.create(null), {
      open: 0,
      in_progress: 0,
      in_review: 0,
      blocked: 0,
      done: 0,
    });
    const unknownBuckets = new Map();
    let unnamedCount = 0;

    for (const rawKey of Object.keys(rawByStatus)) {
      if (isIgnoredTicketStatusKey(rawKey)) {
        continue;
      }
      const count = sanitizeSummaryCount(rawByStatus[rawKey]);
      const normalizedKey = String(rawKey).trim().toLowerCase();
      if (Object.prototype.hasOwnProperty.call(canonicalCounts, normalizedKey)) {
        canonicalCounts[normalizedKey] += count;
        continue;
      }
      if (count <= 0) {
        continue;
      }
      const humanizedLabel = humanizeSummaryStatusKey(normalizedKey);
      if (!humanizedLabel) {
        unnamedCount += count;
        continue;
      }
      const mappedCanonical = CANONICAL_SUMMARY_LABEL_TO_KEY[humanizedLabel];
      if (mappedCanonical) {
        canonicalCounts[mappedCanonical] += count;
        continue;
      }
      const existing = unknownBuckets.get(normalizedKey);
      if (existing) {
        existing.count += count;
      } else {
        unknownBuckets.set(normalizedKey, {
          key: normalizedKey,
          label: humanizedLabel,
          count,
        });
      }
    }

    let bucketSum =
      canonicalCounts.open +
      canonicalCounts.in_progress +
      canonicalCounts.in_review +
      canonicalCounts.blocked +
      canonicalCounts.done +
      unnamedCount;
    for (const entry of unknownBuckets.values()) {
      bucketSum += entry.count;
    }

    const reportedTotal =
      payload !== null ? parseOptionalSummaryTotal(payload.total) : null;
    let effectiveTotal = bucketSum;
    let unaccounted = unnamedCount;
    if (reportedTotal !== null && reportedTotal > bucketSum) {
      unaccounted += reportedTotal - bucketSum;
      effectiveTotal = reportedTotal;
    }

    const sortedUnknowns = Array.from(unknownBuckets.values()).sort((a, b) =>
      a.key < b.key ? -1 : a.key > b.key ? 1 : 0
    );

    if (unaccounted > 0) {
      const existingOther = sortedUnknowns.find((entry) => entry.label === "other");
      if (existingOther) {
        existingOther.count += unaccounted;
        unaccounted = 0;
      }
    }

    const segments = [
      `${effectiveTotal} ${effectiveTotal === 1 ? "ticket" : "tickets"}`,
      `${canonicalCounts.open} open`,
    ];

    if (canonicalCounts.in_progress > 0) {
      segments.push(`${canonicalCounts.in_progress} in progress`);
    }
    if (canonicalCounts.in_review > 0) {
      segments.push(`${canonicalCounts.in_review} in review`);
    }
    if (canonicalCounts.blocked > 0) {
      segments.push(`${canonicalCounts.blocked} blocked`);
    }
    for (const entry of sortedUnknowns) {
      if (entry.count > 0) {
        segments.push(`${entry.count} ${entry.label}`);
      }
    }
    if (unaccounted > 0) {
      segments.push(`${unaccounted} other`);
    }
    segments.push(`${canonicalCounts.done} done`);

    return segments.join(" · ");
  }

  function recomputeTicketsByStatus(tickets) {
    const byStatus = Object.create(null);
    for (const statusKey of CANONICAL_TICKET_STATUSES) {
      byStatus[statusKey] = 0;
    }
    for (const ticket of tickets) {
      const statusKey = String((ticket && ticket.status) || "").trim().toLowerCase();
      if (!statusKey || isIgnoredTicketStatusKey(statusKey)) {
        continue;
      }
      byStatus[statusKey] = (byStatus[statusKey] || 0) + 1;
    }
    return byStatus;
  }

  function applyUpdatedTicketToOverview(updatedDetail) {
    if (!state.latestTickets || !Array.isArray(state.latestTickets.tickets) || !updatedDetail) {
      return;
    }
    state.bossTicketsOverviewSeq += 1;
    const targetId = String(updatedDetail.id);
    const updatedTickets = state.latestTickets.tickets.map((ticket) => {
      if (String(ticket.id) !== targetId) {
        return ticket;
      }
      return {
        ...ticket,
        status: updatedDetail.status,
        updated_at: updatedDetail.updated_at || ticket.updated_at,
        branch: updatedDetail.branch !== undefined ? updatedDetail.branch : ticket.branch,
        commit_hash:
          updatedDetail.commit_hash !== undefined ? updatedDetail.commit_hash : ticket.commit_hash,
      };
    });
    const byStatus = recomputeTicketsByStatus(updatedTickets);
    state.latestTickets = {
      ...state.latestTickets,
      total: updatedTickets.length,
      by_status: byStatus,
      tickets: updatedTickets,
    };
    if (els.bossTicketsSummary) {
      const nextSummary = formatBossTicketsSummary(state.latestTickets);
      if (els.bossTicketsSummary.textContent !== nextSummary) {
        els.bossTicketsSummary.textContent = nextSummary;
      }
    }
    renderBossTicketList(state.latestTickets);
    if (state.latestTelemetry) {
      renderOverviewTelemetryKpis(state.latestTelemetry);
    }
  }

  async function refreshTicketsOverviewOnly() {
    state.bossTicketsOverviewSeq += 1;
    const overviewSeq = state.bossTicketsOverviewSeq;
    try {
      const response = await fetch("/api/tickets", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        return;
      }
      const ticketsPayload = await response.json();
      if (overviewSeq !== state.bossTicketsOverviewSeq) {
        return;
      }
      if (!ticketsPayload || ticketsPayload.status !== "ok") {
        return;
      }
      state.latestTickets = ticketsPayload;
      if (els.bossTicketsStatusBadge) {
        const statusInfo = collectorStatusMeta(ticketsPayload.status);
        setBadge(els.bossTicketsStatusBadge, statusInfo.label, statusInfo.variant);
      }
      if (els.bossTicketsSummary) {
        const nextSummary = formatBossTicketsSummary(ticketsPayload);
        if (els.bossTicketsSummary.textContent !== nextSummary) {
          els.bossTicketsSummary.textContent = nextSummary;
        }
      }
      renderBossTicketList(ticketsPayload);
      pruneAllStaleLaunchNotices();
      if (state.latestTelemetry) {
        renderOverviewTelemetryKpis(state.latestTelemetry);
      }
    } catch {
      // Keep the already-applied local reopen state if background sync fails.
    }
  }

  async function handleReopenTicketClick() {
    if (
      !state.selectedBossTicketDetail ||
      String(state.selectedBossTicketDetail.id) !== String(state.selectedBossTicketId)
    ) {
      return;
    }
    const detail = state.selectedBossTicketDetail;
    const ticketIdKey = String(detail.id);
    const ticketKey = detail.ticket_key || `#${ticketIdKey}`;
    if (!isTicketStatusReopenable(detail.status)) {
      return;
    }
    if (
      state.bossReopeningTicketIds.has(ticketIdKey) ||
      state.bossLaunchingTicketIds.has(ticketIdKey)
    ) {
      return;
    }
    const currentRun = getEffectiveTicketRun(detail);
    if (currentRun && currentRun.status === "running") {
      return;
    }

    const priorRawRun = findLatestCrewRunForTicket(detail);
    const priorTerminalFingerprint =
      priorRawRun && priorRawRun.status !== "running"
        ? buildCrewRunFingerprint(priorRawRun)
        : null;

    const startedWithReopenFocus = Boolean(
      els.bossReopenTicketBtn && document.activeElement === els.bossReopenTicketBtn
    );

    if (state.bossRerunDoneConfirmTicketId === ticketIdKey) {
      state.bossRerunDoneConfirmTicketId = null;
    }
    delete state.bossDismissedFrictionRuns[ticketIdKey];
    state.bossReopeningTicketIds.add(ticketIdKey);
    clearBossCrewNotice(ticketIdKey);
    renderBossCrewControls(detail);

    try {
      const response = await fetch(
        `/api/tickets/${encodeURIComponent(ticketIdKey)}/status`,
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify({ status: "open" }),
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
            : `Failed to reopen ticket (HTTP ${response.status})`;
        throw new Error(errMsg);
      }

      const updatedDetail =
        body && typeof body === "object"
          ? body
          : { ...detail, status: "open" };

      applyReopenedTicketState(
        detail,
        updatedDetail,
        priorTerminalFingerprint,
        startedWithReopenFocus
      );
    } catch (err) {
      state.bossReopeningTicketIds.delete(ticketIdKey);
      const message = err instanceof Error ? err.message : "Failed to reopen ticket";
      setBossCrewNotice(ticketIdKey, {
        message,
        isDanger: true,
        variant: "danger",
        isLaunchNotice: false,
        isTransientReopenNotice: false,
        ticketKey,
      });
      if (
        state.selectedBossTicketDetail &&
        String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId) &&
        String(state.selectedBossTicketDetail.id) === ticketIdKey
      ) {
        renderBossCrewControls(state.selectedBossTicketDetail);
      }
    }
  }

  function applyReopenedTicketState(
    detail,
    updatedDetail,
    priorTerminalFingerprint,
    startedWithReopenFocus
  ) {
    const ticketIdKey = String(detail.id);
    const ticketKey = detail.ticket_key || `#${ticketIdKey}`;
    state.bossReopeningTicketIds.delete(ticketIdKey);

    const latestRawRun = findLatestCrewRunForTicket(updatedDetail);
    const latestTerminalFingerprint =
      latestRawRun && latestRawRun.status !== "running"
        ? buildCrewRunFingerprint(latestRawRun)
        : priorTerminalFingerprint;
    if (latestTerminalFingerprint) {
      state.bossReopenedSuppressedRuns[ticketIdKey] = {
        fingerprint: latestTerminalFingerprint,
        reopenedUpdatedAtMs: parseIsoTimestampMs(updatedDetail.updated_at),
      };
    }

    clearBossCrewNotice(ticketIdKey);
    applyUpdatedTicketToOverview(updatedDetail);
    pruneAllStaleLaunchNotices();

    if (String(state.selectedBossTicketId) === ticketIdKey) {
      const activeEl = document.activeElement;
      const focusUnclaimedOrOnReopen =
        !activeEl || activeEl === document.body || activeEl === els.bossReopenTicketBtn;
      const shouldMoveFocus =
        activeEl === els.bossReopenTicketBtn ||
        (startedWithReopenFocus && focusUnclaimedOrOnReopen);
      state.bossTicketRequestSeq += 1;
      state.selectedBossTicketDetail = updatedDetail;
      const resolvedKey = updatedDetail.ticket_key || ticketKey;
      const isResearch = isResearchProject(updatedDetail.project || detail.project);
      setBossCrewNotice(
        ticketIdKey,
        {
          message: isResearch
            ? `Reopened ${resolvedKey} to Open — ready for autopilot or Start Research.`
            : `Reopened ${resolvedKey} to Open — ready for autopilot or Start Crew.`,
          isDanger: false,
          variant: "ok",
          isLaunchNotice: false,
          isTransientReopenNotice: true,
          ticketKey: resolvedKey,
        },
        { autoDismissMs: BOSS_REOPEN_NOTICE_TTL_MS }
      );
      renderBossTicketDetail(updatedDetail);
      if (shouldMoveFocus) {
        restoreFocusAfterTicketReopen(isResearch);
      }
    }

    if (state.latestCrew) {
      renderBossActiveCrews(state.latestCrew);
    }
    void refreshTicketsOverviewOnly();
  }

  function restoreFocusAfterTicketReopen(isResearch) {
    let focusTarget = null;
    if (els.bossStartCrewBtn && !els.bossStartCrewBtn.disabled) {
      focusTarget = els.bossStartCrewBtn;
    } else if (!isResearch && els.bossCrewSkipUi) {
      focusTarget = els.bossCrewSkipUi;
    } else if (els.bossTicketTitle) {
      if (
        typeof els.bossTicketTitle.setAttribute === "function" &&
        (typeof els.bossTicketTitle.hasAttribute !== "function" ||
          !els.bossTicketTitle.hasAttribute("tabindex"))
      ) {
        els.bossTicketTitle.setAttribute("tabindex", "-1");
      }
      focusTarget = els.bossTicketTitle;
    }
    if (focusTarget && typeof focusTarget.focus === "function") {
      focusTarget.focus();
    }
  }

