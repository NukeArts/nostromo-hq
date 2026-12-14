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
