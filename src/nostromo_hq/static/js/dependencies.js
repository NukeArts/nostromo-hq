  const DEPS_PREFETCH_TTL_MS = 5 * 60 * 1000;

  const depsUi = {
    open: false,
    loading: false,
    error: null,
    data: null,
    lastFetchedAt: 0,
    requestSeq: 0,
    viewMode: "fleet", // "fleet" | "projects"
    searchQuery: "",
    projectFilter: "",
    ecosystemFilter: "all",
    directOnly: false,
    driftOnly: false,
    expandedPackages: new Set(),
    expandedProjects: new Set(),
    triggerEl: null,
  };

  function getDepsDom() {
    return {
      overviewBtn: document.getElementById("workspace-libraries-btn"),
      projectBtn: document.getElementById("project-modal-libraries-btn"),
      backdrop: document.getElementById("dependencies-backdrop"),
      modal: document.getElementById("dependencies-modal"),
      closeBtn: document.getElementById("deps-modal-close"),
      countMeta: document.getElementById("deps-modal-count-meta"),
      errorBanner: document.getElementById("deps-modal-error"),
      exportCdxBtn: document.getElementById("deps-export-cyclonedx-btn"),
      exportCsvBtn: document.getElementById("deps-export-csv-btn"),
      kpiUnique: document.getElementById("deps-kpi-unique"),
      kpiUniqueVal: document.getElementById("deps-kpi-unique-val"),
      kpiUniqueSub: document.getElementById("deps-kpi-unique-sub"),
      kpiProjects: document.getElementById("deps-kpi-projects"),
      kpiProjectsVal: document.getElementById("deps-kpi-projects-val"),
      kpiProjectsSub: document.getElementById("deps-kpi-projects-sub"),
      kpiDrift: document.getElementById("deps-kpi-drift"),
      kpiDriftVal: document.getElementById("deps-kpi-drift-val"),
      kpiDriftSub: document.getElementById("deps-kpi-drift-sub"),
      kpiAdvisoriesVal: document.getElementById("deps-kpi-advisories-val"),
      searchInput: document.getElementById("deps-search-input"),
      viewSwitch: document.getElementById("deps-view-switch"),
      projectSelect: document.getElementById("deps-project-select"),
      directToggle: document.getElementById("deps-direct-toggle"),
      driftToggle: document.getElementById("deps-drift-toggle"),
      resetBtn: document.getElementById("deps-reset-filters-btn"),
      ecoFilters: document.getElementById("deps-ecosystem-filters"),
      listBody: document.getElementById("deps-list-body"),
    };
  }

  function updateOverviewLibrariesButton() {
    const dom = getDepsDom();
    if (!dom.overviewBtn) {
      return;
    }
    const summary = depsUi.data && depsUi.data.summary ? depsUi.data.summary : null;
    if (summary && typeof summary.unique_packages === "number") {
      dom.overviewBtn.textContent = `Libraries · ${summary.unique_packages}`;
      const adv = Number(summary.advisory_count) || 0;
      dom.overviewBtn.classList.toggle("has-advisories", adv > 0);
      setCustomTooltip(
        dom.overviewBtn,
        `${summary.unique_packages} unique external libraries across ${summary.projects_scanned} projects (${summary.version_drift_count} drift)`,
        `Open External Libraries inventory (${summary.unique_packages} unique)`
      );
    } else {
      dom.overviewBtn.textContent = "Libraries";
      dom.overviewBtn.classList.remove("has-advisories");
    }
  }

  function buildDependenciesExportUrl(format) {
    const fmt = format === "csv" ? "csv" : "cyclonedx";
    const params = new URLSearchParams();
    params.set("format", fmt);
    if (depsUi.projectFilter) {
      params.set("project", depsUi.projectFilter);
    }
    if (depsUi.ecosystemFilter && depsUi.ecosystemFilter !== "all") {
      params.set("ecosystem", depsUi.ecosystemFilter);
    }
    if (depsUi.directOnly) {
      params.set("direct_only", "true");
    }
    if (depsUi.driftOnly) {
      params.set("drift_only", "true");
    }
    const q = (depsUi.searchQuery || "").trim();
    if (q) {
      params.set("q", q);
    }
    return `/api/dependencies/export?${params.toString()}`;
  }

  function triggerDependenciesExport(format) {
    const url = buildDependenciesExportUrl(format);
    if (typeof window !== "undefined") {
      if (typeof window.open === "function") {
        window.open(url, "_blank", "noopener,noreferrer");
        return url;
      }
      if (window.location && typeof window.location.assign === "function") {
        window.location.assign(url);
      }
    }
    return url;
  }

  async function fetchDependenciesInventory({ silent = false } = {}) {
    const seq = ++depsUi.requestSeq;
    if (!silent) {
      depsUi.loading = true;
      depsUi.error = null;
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
    }
    try {
      const resp = await fetch("/api/dependencies", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        const errBody = await resp.json().catch(() => null);
        throw new Error(
          (errBody && errBody.detail) || `Dependencies request failed (HTTP ${resp.status})`
        );
      }
      const data = await resp.json();
      if (seq !== depsUi.requestSeq) {
        return null;
      }
      depsUi.data = data;
      depsUi.lastFetchedAt = Date.now();
      depsUi.error = data && data.status === "unavailable" ? data.error || "Unavailable" : null;
      depsUi.loading = false;
      updateOverviewLibrariesButton();
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
      return data;
    } catch (err) {
      if (seq !== depsUi.requestSeq) {
        return null;
      }
      depsUi.loading = false;
      if (!silent) {
        depsUi.error =
          err instanceof Error ? err.message : "Unable to load external libraries inventory.";
        if (depsUi.open && typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      }
      return null;
    }
  }

  function maybePrefetchDependenciesCount() {
    const dom = getDepsDom();
    if (!dom.overviewBtn || depsUi.loading) {
      return;
    }
    const age = Date.now() - depsUi.lastFetchedAt;
    if (depsUi.data && age < DEPS_PREFETCH_TTL_MS) {
      updateOverviewLibrariesButton();
      return;
    }
    void fetchDependenciesInventory({ silent: true });
  }

  function resetDependenciesFilters({ preserveView = false } = {}) {
    depsUi.searchQuery = "";
    depsUi.projectFilter = "";
    depsUi.ecosystemFilter = "all";
    depsUi.directOnly = false;
    depsUi.driftOnly = false;
    if (!preserveView) {
      depsUi.viewMode = "fleet";
    }
    const dom = getDepsDom();
    if (dom.searchInput) {
      dom.searchInput.value = "";
    }
    if (dom.projectSelect) {
      dom.projectSelect.value = "";
    }
    if (typeof renderDependenciesModal === "function") {
      renderDependenciesModal();
    }
  }

  function openDependenciesModal({ project = "", triggerEl = null } = {}) {
    const dom = getDepsDom();
    if (!dom.backdrop || !dom.modal) {
      return;
    }
    hideDarkTooltip();
    const cleanedProject = String(project || "").trim();
    depsUi.open = true;
    state.dependenciesModalOpen = true;
    depsUi.triggerEl = triggerEl || document.activeElement || null;
    depsUi.searchQuery = "";
    depsUi.ecosystemFilter = "all";
    depsUi.directOnly = false;
    depsUi.driftOnly = false;
    depsUi.projectFilter = cleanedProject;
    depsUi.viewMode = "fleet";
    depsUi.expandedPackages.clear();
    depsUi.expandedProjects.clear();
    if (cleanedProject) {
      depsUi.expandedProjects.add(cleanedProject);
    }

    if (dom.searchInput) {
      dom.searchInput.value = "";
    }

    if (
      !state.dependenciesHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqDependenciesModal: true }, "");
        state.dependenciesHistoryPushed = true;
      } catch (_histErr) {
        state.dependenciesHistoryPushed = false;
      }
    }

    dom.backdrop.classList.remove("hidden");
    dom.backdrop.setAttribute("aria-hidden", "false");
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }

    if (typeof renderDependenciesModal === "function") {
      renderDependenciesModal();
    }
    if (dom.searchInput && typeof dom.searchInput.focus === "function") {
      dom.searchInput.focus();
    } else if (typeof dom.modal.focus === "function") {
      dom.modal.focus();
    }

    void fetchDependenciesInventory({ silent: false });
    if (typeof fetchCveStatus === "function") {
      void fetchCveStatus({ silent: true });
    }
  }

  function closeDependenciesModal({
    restoreFocus = true,
    fromPopstate = false,
    skipHistoryBack = false,
  } = {}) {
    if (!depsUi.open && !state.dependenciesModalOpen) {
      return;
    }
    const dom = getDepsDom();
    depsUi.open = false;
    state.dependenciesModalOpen = false;
    if (typeof stopCveTimers === "function") {
      stopCveTimers();
    }
    hideDarkTooltip();

    if (dom.backdrop) {
      dom.backdrop.classList.add("hidden");
      dom.backdrop.setAttribute("aria-hidden", "true");
    }

    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }

    if (state.dependenciesHistoryPushed) {
      state.dependenciesHistoryPushed = false;
      if (!fromPopstate && typeof window !== "undefined" && window.history) {
        if (!skipHistoryBack && typeof window.history.back === "function") {
          state.ignoringOverlayPopstate = true;
          try {
            window.history.back();
          } catch (_histErr) {
            state.ignoringOverlayPopstate = false;
          }
        } else if (
          skipHistoryBack &&
          typeof window.history.replaceState === "function" &&
          window.history.state &&
          typeof window.history.state === "object" &&
          window.history.state.__hqDependenciesModal
        ) {
          const cleaned = { ...window.history.state };
          delete cleaned.__hqDependenciesModal;
          try {
            window.history.replaceState(
              Object.keys(cleaned).length > 0 ? cleaned : null,
              ""
            );
          } catch (_replaceErr) {
            // ignore history replace errors
          }
        }
      }
    }

    const trigger = depsUi.triggerEl;
    depsUi.triggerEl = null;
    if (
      restoreFocus &&
      trigger &&
      trigger.isConnected !== false &&
      typeof trigger.focus === "function"
    ) {
      trigger.focus();
    }
  }

  function navigateFromDependenciesToProject(projectName) {
    const target = String(projectName || "").trim();
    if (!target) {
      return false;
    }
    closeDependenciesModal({ restoreFocus: false, skipHistoryBack: true });
    if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
      closeProjectOverviewModal({ restoreFocus: false, skipHistoryBack: true });
    }
    if (typeof openProjectOverviewModal === "function") {
      openProjectOverviewModal(target, null);
      if (typeof syncModalBodyScrollLock === "function") {
        syncModalBodyScrollLock();
      }
      return true;
    }
    return false;
  }

  function navigateFromDependenciesToTicket(rawTicketKey) {
    const key = String(rawTicketKey || "").trim().toUpperCase();
    if (!key) {
      return false;
    }
    closeDependenciesModal({ restoreFocus: false, skipHistoryBack: true });
    if (state.projectModalOpen && typeof closeProjectOverviewModal === "function") {
      closeProjectOverviewModal({ restoreFocus: false, skipHistoryBack: true });
    }
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }
    if (typeof navigateToTicketKey === "function") {
      void navigateToTicketKey(key, { updateHash: true, pushHistory: true });
      return true;
    }
    if (typeof openTicketInTracker === "function") {
      openTicketInTracker(key);
      return true;
    }
    return false;
  }

  function bindDependenciesEvents() {
    const dom = getDepsDom();
    if (dom.overviewBtn) {
      dom.overviewBtn.addEventListener("click", () => {
        openDependenciesModal({ project: "", triggerEl: dom.overviewBtn });
      });
    }
    if (dom.projectBtn) {
      dom.projectBtn.addEventListener("click", () => {
        const proj = state.projectModalProject || "";
        openDependenciesModal({ project: proj, triggerEl: dom.projectBtn });
      });
    }
    if (dom.closeBtn) {
      dom.closeBtn.addEventListener("click", () => {
        closeDependenciesModal({ restoreFocus: true });
      });
    }
    if (dom.backdrop) {
      dom.backdrop.addEventListener("click", (event) => {
        if (event && event.target === dom.backdrop) {
          if (typeof lastModalWindowInteractAt === "number" && Date.now() - lastModalWindowInteractAt < 250) {
            return;
          }
          closeDependenciesModal({ restoreFocus: true });
        }
      });
    }
    if (dom.exportCdxBtn) {
      dom.exportCdxBtn.addEventListener("click", () => {
        triggerDependenciesExport("cyclonedx");
      });
    }
    if (dom.exportCsvBtn) {
      dom.exportCsvBtn.addEventListener("click", () => {
        triggerDependenciesExport("csv");
      });
    }
    if (dom.kpiUnique) {
      dom.kpiUnique.addEventListener("click", () => {
        resetDependenciesFilters({ preserveView: false });
      });
    }
    if (dom.kpiProjects) {
      dom.kpiProjects.addEventListener("click", () => {
        depsUi.viewMode = "projects";
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.kpiDrift) {
      dom.kpiDrift.addEventListener("click", () => {
        if (depsUi.viewMode === "advisories") {
          depsUi.viewMode = "fleet";
          depsUi.driftOnly = true;
        } else {
          depsUi.driftOnly = !depsUi.driftOnly;
        }
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.searchInput) {
      dom.searchInput.addEventListener("input", () => {
        depsUi.searchQuery = dom.searchInput.value || "";
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.viewSwitch && typeof dom.viewSwitch.querySelectorAll === "function") {
      const viewBtns = dom.viewSwitch.querySelectorAll("[data-deps-view]");
      for (const btn of viewBtns) {
        btn.addEventListener("click", () => {
          const mode = btn.getAttribute("data-deps-view");
          if (mode === "fleet" || mode === "projects" || mode === "advisories") {
            depsUi.viewMode = mode;
            if (typeof renderDependenciesModal === "function") {
              renderDependenciesModal();
            }
          }
        });
      }
    }
    if (dom.projectSelect) {
      dom.projectSelect.addEventListener("change", () => {
        depsUi.projectFilter = dom.projectSelect.value || "";
        if (depsUi.projectFilter) {
          depsUi.expandedProjects.add(depsUi.projectFilter);
        }
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.directToggle) {
      dom.directToggle.addEventListener("click", () => {
        if (depsUi.viewMode === "advisories") {
          depsUi.viewMode = "fleet";
          depsUi.directOnly = true;
        } else {
          depsUi.directOnly = !depsUi.directOnly;
        }
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.driftToggle) {
      dom.driftToggle.addEventListener("click", () => {
        if (depsUi.viewMode === "advisories") {
          depsUi.viewMode = "fleet";
          depsUi.driftOnly = true;
        } else {
          depsUi.driftOnly = !depsUi.driftOnly;
        }
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.resetBtn) {
      dom.resetBtn.addEventListener("click", () => {
        resetDependenciesFilters({ preserveView: true });
      });
    }
    if (dom.ecoFilters && typeof dom.ecoFilters.querySelectorAll === "function") {
      const ecoBtns = dom.ecoFilters.querySelectorAll("[data-deps-eco]");
      for (const btn of ecoBtns) {
        btn.addEventListener("click", () => {
          const eco = btn.getAttribute("data-deps-eco") || "all";
          depsUi.ecosystemFilter = eco;
          if (typeof renderDependenciesModal === "function") {
            renderDependenciesModal();
          }
        });
      }
    }
    if (typeof bindDependenciesCveEvents === "function") {
      bindDependenciesCveEvents();
    }
  }
