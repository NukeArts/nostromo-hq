  /* ========================================================================
     Autonomous Audit Loops Meta-View — Rendering & Event Binding
     ======================================================================== */

  function clearAuditLoopsMetaBody() {
    if (els.bossAuditLoopsToggle && els.bossAuditLoopsToggle.parentNode) {
      const hdrRight = els.bossAuditLoopsToggle.parentNode;
      const existingFilter =
        typeof hdrRight.querySelector === "function"
          ? hdrRight.querySelector(".alm-filter-group")
          : null;
      if (existingFilter && typeof hdrRight.removeChild === "function") {
        hdrRight.removeChild(existingFilter);
      }
    }
    if (els.bossAuditLoopsBody) {
      els.bossAuditLoopsBody.classList.add("hidden");
    }
    if (els.bossAuditLoopsList) {
      clearNode(els.bossAuditLoopsList);
    }
    if (els.bossAuditLoopsSvgFrame) {
      clearNode(els.bossAuditLoopsSvgFrame);
    }
    if (els.bossAuditLoopsDetailBar) {
      clearNode(els.bossAuditLoopsDetailBar);
    }
    if (els.bossAuditLoopsAlert) {
      clearNode(els.bossAuditLoopsAlert);
      els.bossAuditLoopsAlert.classList.add("hidden");
    }
  }

  function renderAuditLoopsEmptyState(meta) {
    meta.hadActive = false;
    meta.selectedKey = null;
    els.bossAuditLoopsMeta.classList.add("is-empty", "is-collapsed");
    els.bossAuditLoopsMeta.classList.remove("is-active");
    if (els.bossAuditLoopsDot) {
      els.bossAuditLoopsDot.classList.remove("is-live");
    }
    if (els.bossAuditLoopsSummary) {
      els.bossAuditLoopsSummary.textContent = "No active or recent audit loops";
    }
    if (els.bossAuditLoopsBadge) {
      els.bossAuditLoopsBadge.classList.add("hidden");
    }
    if (els.bossAuditLoopsToggle) {
      els.bossAuditLoopsToggle.classList.add("hidden");
      els.bossAuditLoopsToggle.setAttribute("aria-expanded", "false");
    }
    clearAuditLoopsMetaBody();
    if (typeof syncCrewElapsedTicker === "function") {
      syncCrewElapsedTicker();
    }
  }

  function syncAuditLoopsFilterSwitch(meta, activeCount, totalCount, showFilterSwitch, isExpanded) {
    if (!els.bossAuditLoopsToggle || !els.bossAuditLoopsToggle.parentNode) {
      return;
    }
    const hdrRight = els.bossAuditLoopsToggle.parentNode;
    const existingFilter =
      typeof hdrRight.querySelector === "function"
        ? hdrRight.querySelector(".alm-filter-group")
        : null;
    if (showFilterSwitch && isExpanded) {
      const filterGroup = existingFilter || el("div", "alm-filter-group");
      filterGroup.setAttribute("role", "group");
      filterGroup.setAttribute("aria-label", "Filter audit loops");
      const activeBtn = el(
        "button",
        `alm-filter-btn${meta.filterMode === "active" ? " is-active" : ""}`,
        `Active (${activeCount})`
      );
      activeBtn.type = "button";
      activeBtn.setAttribute("aria-pressed", String(meta.filterMode === "active"));
      activeBtn.addEventListener("click", () => {
        meta.filterMode = "active";
        renderAuditLoopsMeta(state.latestAuditLoops);
      });
      const allBtn = el(
        "button",
        `alm-filter-btn${meta.filterMode === "all" ? " is-active" : ""}`,
        `All (${totalCount})`
      );
      allBtn.type = "button";
      allBtn.setAttribute("aria-pressed", String(meta.filterMode === "all"));
      allBtn.addEventListener("click", () => {
        meta.filterMode = "all";
        renderAuditLoopsMeta(state.latestAuditLoops);
      });
      replaceNodeChildren(filterGroup, activeBtn, allBtn);
      if (!existingFilter && typeof hdrRight.insertBefore === "function") {
        hdrRight.insertBefore(filterGroup, els.bossAuditLoopsToggle);
      }
    } else if (existingFilter && typeof hdrRight.removeChild === "function") {
      hdrRight.removeChild(existingFilter);
    }
  }

  function renderAuditLoopsMetaHeader(loops, activeCount, totalCount, hasActive, isExpanded) {
    els.bossAuditLoopsMeta.classList.remove("is-empty");
    els.bossAuditLoopsMeta.classList.toggle("is-active", hasActive);
    els.bossAuditLoopsMeta.classList.toggle("is-collapsed", !isExpanded);

    if (els.bossAuditLoopsDot) {
      els.bossAuditLoopsDot.classList.toggle("is-live", hasActive);
    }

    if (els.bossAuditLoopsSummary) {
      const first = loops[0];
      const trend = formatAuditLoopTrend(first.history);
      els.bossAuditLoopsSummary.textContent = hasActive
        ? `${first.project} · ${formatAuditLoopTypeLabel(first.loop_type)}${
            trend ? ` · ${trend}` : ""
          }`
        : `${totalCount} recent ${totalCount === 1 ? "loop" : "loops"}`;
    }

    if (els.bossAuditLoopsBadge) {
      els.bossAuditLoopsBadge.classList.remove("hidden");
      if (hasActive) {
        setBadge(els.bossAuditLoopsBadge, `${activeCount} Active`, "info");
      } else {
        setBadge(els.bossAuditLoopsBadge, `${totalCount} Recent`, "neutral");
      }
    }

    if (els.bossAuditLoopsToggle) {
      els.bossAuditLoopsToggle.classList.remove("hidden");
      els.bossAuditLoopsToggle.textContent = isExpanded ? "Hide" : "Show";
      els.bossAuditLoopsToggle.setAttribute("aria-expanded", String(isExpanded));
    }
  }

  function renderAuditLoopsMeta(payload) {
    const data =
      payload && typeof payload === "object"
        ? payload
        : { loops: [], active_count: 0, total_count: 0 };
    const loops = Array.isArray(data.loops)
      ? data.loops.filter((i) => i && typeof i === "object")
      : [];
    const totalCount = loops.length;
    const activeCount = loops.filter((i) => Boolean(i.running)).length;

    renderOverviewAuditLoopsStrip({ loops, active_count: activeCount, total_count: totalCount });

    if (!els.bossAuditLoopsMeta) {
      if (typeof syncCrewElapsedTicker === "function") {
        syncCrewElapsedTicker();
      }
      return;
    }

    const meta = state.auditLoopsMeta;
    if (meta && meta.userExpanded === null && !meta._storageChecked) {
      meta._storageChecked = true;
      const stored = loadStoredAuditLoopsExpanded();
      if (stored !== null) {
        meta.userExpanded = stored;
      }
    }

    if (totalCount === 0) {
      renderAuditLoopsEmptyState(meta);
      return;
    }

    const hasActive = activeCount > 0;
    if (hasActive && !meta.hadActive && meta.userExpanded === null) {
      meta.userExpanded = true;
    }
    meta.hadActive = hasActive;

    const isExpanded = meta.userExpanded !== null ? Boolean(meta.userExpanded) : hasActive;

    renderAuditLoopsMetaHeader(loops, activeCount, totalCount, hasActive, isExpanded);

    if (!isExpanded) {
      clearAuditLoopsMetaBody();
      if (typeof syncCrewElapsedTicker === "function") {
        syncCrewElapsedTicker();
      }
      return;
    }

    const activeLoops = loops.filter((i) => Boolean(i.running));
    const hasFinishedLoops = totalCount > activeCount;
    const showFilterSwitch = hasActive && hasFinishedLoops && totalCount >= 4;
    if (!meta.filterMode) {
      meta.filterMode = showFilterSwitch ? "active" : "all";
    }
    if (!showFilterSwitch) {
      meta.filterMode = "all";
    }
    const visibleLoops =
      meta.filterMode === "active" && activeLoops.length > 0 ? activeLoops : loops;

    syncAuditLoopsFilterSwitch(meta, activeCount, totalCount, showFilterSwitch, isExpanded);

    let selectedLoop =
      visibleLoops.find((item) => getAuditLoopKey(item) === meta.selectedKey) || null;
    if (!selectedLoop) {
      selectedLoop = visibleLoops[0];
      meta.selectedKey = getAuditLoopKey(selectedLoop);
    }

    if (els.bossAuditLoopsBody) {
      els.bossAuditLoopsBody.classList.remove("hidden");
    }
    if (els.bossAuditLoopsList) {
      const cards = visibleLoops.map((item) =>
        buildAuditLoopSelectorCard(item, getAuditLoopKey(item) === meta.selectedKey)
      );
      replaceNodeChildren(els.bossAuditLoopsList, ...cards);
    }
    if (els.bossAuditLoopsSvgFrame) {
      replaceNodeChildren(els.bossAuditLoopsSvgFrame, buildAuditLoopMetaSvg(selectedLoop));
    }
    renderAuditLoopDetailBar(selectedLoop);
    renderAuditLoopAlert(selectedLoop);

    if (typeof syncCrewElapsedTicker === "function") {
      syncCrewElapsedTicker();
    }
  }

  let auditLoopsMetaEventsBound = false;

  function bindAuditLoopsMetaEvents() {
    if (auditLoopsMetaEventsBound) {
      return;
    }
    auditLoopsMetaEventsBound = true;
    if (els.bossAuditLoopsToggle) {
      els.bossAuditLoopsToggle.addEventListener("click", () => {
        const meta = state.auditLoopsMeta;
        const loops =
          state.latestAuditLoops && Array.isArray(state.latestAuditLoops.loops)
            ? state.latestAuditLoops.loops
            : [];
        if (loops.length === 0) {
          return;
        }
        const currentlyExpanded =
          meta.userExpanded !== null
            ? Boolean(meta.userExpanded)
            : loops.some((i) => i && i.running);
        meta.userExpanded = !currentlyExpanded;
        saveStoredAuditLoopsExpanded(meta.userExpanded);
        renderAuditLoopsMeta(state.latestAuditLoops);
      });
    }
  }
