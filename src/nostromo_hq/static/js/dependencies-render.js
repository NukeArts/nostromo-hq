  const DEPS_ECOSYSTEM_LABELS = {
    all: "All",
    pypi: "PyPI",
    npm: "npm",
    go: "Go",
    crates: "crates.io",
    maven: "Maven",
    containers: "Containers",
    cdn: "CDN",
  };

  function formatDepsEcosystemLabel(eco) {
    const key = String(eco || "").toLowerCase();
    return DEPS_ECOSYSTEM_LABELS[key] || key || "Other";
  }

  function hasActiveDepsFilters() {
    return Boolean(
      (depsUi.searchQuery || "").trim() ||
        depsUi.projectFilter ||
        (depsUi.ecosystemFilter && depsUi.ecosystemFilter !== "all") ||
        depsUi.directOnly ||
        depsUi.driftOnly
    );
  }

  function matchesDepsSearch(pkg, q) {
    if (!q) {
      return true;
    }
    const parts = [
      pkg.name || "",
      pkg.normalized_name || "",
      pkg.ecosystem || "",
      formatDepsEcosystemLabel(pkg.ecosystem),
      pkg.source || "",
      ...(Array.isArray(pkg.versions) ? pkg.versions : []),
      ...(Array.isArray(pkg.projects) ? pkg.projects : []),
      ...(Array.isArray(pkg.manifests) ? pkg.manifests : []),
    ];
    return parts.join(" ").toLowerCase().includes(q);
  }

  function getScopedDepsPackages() {
    const data = depsUi.data;
    const rawPackages = data && Array.isArray(data.packages) ? data.packages : [];
    const projFilter = depsUi.projectFilter || "";
    const scoped = [];

    for (const pkg of rawPackages) {
      if (projFilter) {
        const occs = Array.isArray(pkg.project_versions)
          ? pkg.project_versions.filter((o) => o && o.project === projFilter)
          : [];
        if (occs.length === 0) {
          continue;
        }
        const scopedVersions = Array.from(
          new Set(occs.map((o) => o.version).filter(Boolean))
        ).sort();
        const scopedManifests = Array.from(
          new Set(occs.map((o) => o.manifest).filter(Boolean))
        ).sort();
        const scopedDirect = occs.some((o) => Boolean(o.is_direct));
        scoped.push({
          ...pkg,
          versions: scopedVersions.length > 0 ? scopedVersions : pkg.versions,
          projects: [projFilter],
          project_versions: occs,
          manifests: scopedManifests.length > 0 ? scopedManifests : pkg.manifests,
          is_direct: scopedDirect,
        });
      } else {
        scoped.push(pkg);
      }
    }
    return scoped;
  }

  function getFilteredDepsPackages(scopedPackages) {
    const q = (depsUi.searchQuery || "").trim().toLowerCase();
    const eco = depsUi.ecosystemFilter || "all";
    const out = [];
    for (const pkg of scopedPackages) {
      if (eco !== "all" && pkg.ecosystem !== eco) {
        continue;
      }
      if (depsUi.driftOnly && !pkg.has_version_drift) {
        continue;
      }
      let candidate = pkg;
      if (depsUi.directOnly) {
        const rawOccs = Array.isArray(pkg.project_versions) ? pkg.project_versions : [];
        if (rawOccs.length > 0) {
          const directOccs = rawOccs.filter((o) => o && Boolean(o.is_direct));
          if (directOccs.length === 0) {
            continue;
          }
          if (directOccs.length !== rawOccs.length) {
            const directVersions = Array.from(
              new Set(directOccs.map((o) => o.version).filter(Boolean))
            ).sort();
            const directProjects = Array.from(
              new Set(directOccs.map((o) => o.project).filter(Boolean))
            ).sort();
            const directManifests = Array.from(
              new Set(directOccs.map((o) => o.manifest).filter(Boolean))
            ).sort();
            candidate = {
              ...pkg,
              versions: directVersions.length > 0 ? directVersions : pkg.versions,
              projects: directProjects,
              project_versions: directOccs,
              manifests: directManifests.length > 0 ? directManifests : pkg.manifests,
              is_direct: true,
            };
          }
        } else if (!pkg.is_direct) {
          continue;
        }
      }
      if (!matchesDepsSearch(candidate, q)) {
        continue;
      }
      out.push(candidate);
    }
    return out;
  }

  function renderDependenciesKpis(dom, scopedPackages) {
    const summary = depsUi.data && depsUi.data.summary ? depsUi.data.summary : null;

    if (depsUi.loading && !depsUi.data) {
      const setSkel = (node) => {
        if (!node) return;
        replaceNodeChildren(node, el("span", "deps-skeleton-value"));
      };
      setSkel(dom.kpiUniqueVal);
      setSkel(dom.kpiProjectsVal);
      setSkel(dom.kpiDriftVal);
      if (dom.kpiUniqueSub) dom.kpiUniqueSub.textContent = "Scanning manifests…";
      if (dom.kpiProjectsSub) dom.kpiProjectsSub.textContent = "Workspace projects";
      if (dom.kpiDriftSub) dom.kpiDriftSub.textContent = "Checking versions…";
      return;
    }

    const uniqueCount = depsUi.projectFilter
      ? scopedPackages.length
      : summary
        ? Number(summary.unique_packages) || 0
        : 0;
    const directCount = depsUi.projectFilter
      ? scopedPackages.filter((p) => p.is_direct).length
      : summary
        ? Number(summary.total_direct) || 0
        : 0;
    const transitiveCount = Math.max(0, uniqueCount - directCount);
    const projectsScanned = summary ? Number(summary.projects_scanned) || 0 : 0;
    const driftCount = depsUi.projectFilter
      ? scopedPackages.filter((p) => p.has_version_drift).length
      : summary
        ? Number(summary.version_drift_count) || 0
        : 0;
    const advisoryCount = summary ? Number(summary.advisory_count) || 0 : 0;

    if (dom.kpiUniqueVal) dom.kpiUniqueVal.textContent = String(uniqueCount);
    if (dom.kpiUniqueSub) {
      dom.kpiUniqueSub.textContent = `${directCount} direct · ${transitiveCount} transitive`;
    }
    if (dom.kpiProjectsVal) dom.kpiProjectsVal.textContent = String(projectsScanned);
    if (dom.kpiProjectsSub) {
      dom.kpiProjectsSub.textContent = depsUi.projectFilter
        ? `Filtered: ${depsUi.projectFilter}`
        : "Active workspace";
    }
    if (dom.kpiDriftVal) dom.kpiDriftVal.textContent = String(driftCount);
    if (dom.kpiDriftSub) {
      dom.kpiDriftSub.textContent =
        driftCount > 0 ? "Multiple pinned versions" : "All versions aligned";
    }
    if (dom.kpiAdvisoriesVal) dom.kpiAdvisoriesVal.textContent = String(advisoryCount);

    if (dom.kpiUnique) {
      const cleanFleet = depsUi.viewMode === "fleet" && !hasActiveDepsFilters();
      dom.kpiUnique.classList.toggle("is-active", cleanFleet);
      dom.kpiUnique.setAttribute("aria-pressed", cleanFleet ? "true" : "false");
    }
    if (dom.kpiProjects) {
      const byProj = depsUi.viewMode === "projects";
      dom.kpiProjects.classList.toggle("is-active", byProj);
      dom.kpiProjects.setAttribute("aria-pressed", byProj ? "true" : "false");
    }
    if (dom.kpiDrift) {
      const driftActive = depsUi.viewMode !== "advisories" && depsUi.driftOnly;
      dom.kpiDrift.classList.toggle("is-drift-alert", driftCount > 0);
      dom.kpiDrift.classList.toggle("is-active", driftActive);
      dom.kpiDrift.setAttribute("aria-pressed", driftActive ? "true" : "false");
    }
  }

  function renderDependenciesControls(dom, scopedPackages, filteredPackages) {
    const totalUnique =
      depsUi.data && depsUi.data.summary ? Number(depsUi.data.summary.unique_packages) || 0 : 0;
    if (dom.countMeta) {
      if (depsUi.loading && !depsUi.data) {
        dom.countMeta.textContent = "Scanning…";
      } else {
        dom.countMeta.textContent = `${filteredPackages.length} shown · ${totalUnique} unique`;
      }
    }

    if (dom.viewSwitch && typeof dom.viewSwitch.querySelectorAll === "function") {
      for (const btn of dom.viewSwitch.querySelectorAll("[data-deps-view]")) {
        const isActive = btn.getAttribute("data-deps-view") === depsUi.viewMode;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", isActive ? "true" : "false");
      }
    }

    if (dom.projectSelect) {
      const projects = depsUi.data && Array.isArray(depsUi.data.projects) ? depsUi.data.projects : [];
      const optionNodes = [el("option", "", `All Projects (${projects.length})`)];
      optionNodes[0].value = "";
      for (const p of projects) {
        const opt = el("option", "", `${p.project} (${p.total_packages})`);
        opt.value = p.project;
        optionNodes.push(opt);
      }
      if (depsUi.projectFilter && !projects.some((p) => p.project === depsUi.projectFilter)) {
        const fallbackOpt = el("option", "", depsUi.projectFilter);
        fallbackOpt.value = depsUi.projectFilter;
        optionNodes.push(fallbackOpt);
      }
      replaceNodeChildren(dom.projectSelect, ...optionNodes);
      dom.projectSelect.value = depsUi.projectFilter || "";
    }

    if (dom.directToggle) {
      dom.directToggle.classList.toggle("is-active", depsUi.directOnly);
      dom.directToggle.setAttribute("aria-pressed", depsUi.directOnly ? "true" : "false");
    }
    if (dom.driftToggle) {
      dom.driftToggle.classList.toggle("is-drift-active", depsUi.driftOnly);
      dom.driftToggle.classList.toggle("is-active", depsUi.driftOnly);
      dom.driftToggle.setAttribute("aria-pressed", depsUi.driftOnly ? "true" : "false");
    }
    if (dom.resetBtn) {
      dom.resetBtn.classList.toggle("hidden", !hasActiveDepsFilters());
    }

    if (dom.ecoFilters && typeof dom.ecoFilters.querySelectorAll === "function") {
      const countsByEco = Object.create(null);
      for (const pkg of scopedPackages) {
        countsByEco[pkg.ecosystem] = (countsByEco[pkg.ecosystem] || 0) + 1;
      }
      for (const btn of dom.ecoFilters.querySelectorAll("[data-deps-eco]")) {
        const ecoKey = btn.getAttribute("data-deps-eco") || "all";
        const label = formatDepsEcosystemLabel(ecoKey);
        const count = ecoKey === "all" ? scopedPackages.length : countsByEco[ecoKey] || 0;
        btn.textContent = depsUi.data ? `${label} · ${count}` : label;
        const isActive = depsUi.ecosystemFilter === ecoKey;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", isActive ? "true" : "false");
      }
    }
  }

  function buildPackageRowNode(pkg, { rowKey, hideProjectCount = false } = {}) {
    const isExpanded = depsUi.expandedPackages.has(rowKey);
    const card = el("div", isExpanded ? "deps-row-card is-expanded" : "deps-row-card");
    card.setAttribute("data-deps-pkg", `${pkg.ecosystem}:${pkg.normalized_name}`);

    const trigger = el("button", "deps-row-trigger");
    trigger.type = "button";
    trigger.setAttribute("aria-expanded", isExpanded ? "true" : "false");

    const main = el("div", "deps-row-main");
    main.appendChild(el("span", "deps-row-chevron", isExpanded ? "▾" : "▸"));
    const nameEl = el("span", "deps-pkg-name", pkg.name || pkg.normalized_name || "unknown");
    main.appendChild(nameEl);
    main.appendChild(el("span", "deps-eco-badge", formatDepsEcosystemLabel(pkg.ecosystem)));
    trigger.appendChild(main);

    const meta = el("div", "deps-row-meta");
    const versions = Array.isArray(pkg.versions) ? pkg.versions : [];
    const verSummary =
      versions.length <= 2
        ? versions.join(" / ") || "unpinned"
        : `${versions[0]} +${versions.length - 1} more`;
    meta.appendChild(el("span", "deps-version-summary mono", verSummary));

    if (!hideProjectCount) {
      const projCount = Array.isArray(pkg.projects) ? pkg.projects.length : 0;
      meta.appendChild(
        el("span", "deps-projects-count mono", `${projCount} ${projCount === 1 ? "project" : "projects"}`)
      );
    }

    if (pkg.has_version_drift) {
      meta.appendChild(el("span", "deps-status-badge is-drift", "Drift"));
    } else if (pkg.is_direct) {
      meta.appendChild(el("span", "deps-status-badge is-direct", "Direct"));
    } else {
      meta.appendChild(el("span", "deps-scope-muted", "Transitive"));
    }

    if (typeof getPackageCveFindings === "function" && typeof getHighestCveSeverity === "function") {
      const pkgCves = getPackageCveFindings(pkg.ecosystem, pkg.normalized_name);
      if (pkgCves.length > 0) {
        const topSev = getHighestCveSeverity(pkgCves) || "unknown";
        meta.appendChild(
          el(
            "span",
            `deps-cve-sev-badge is-${topSev}`,
            pkgCves.length > 1 ? `${topSev.toUpperCase()} · ${pkgCves.length}` : topSev.toUpperCase()
          )
        );
      }
    }

    trigger.appendChild(meta);
    trigger.addEventListener("click", () => {
      if (depsUi.expandedPackages.has(rowKey)) {
        depsUi.expandedPackages.delete(rowKey);
      } else {
        depsUi.expandedPackages.add(rowKey);
      }
      renderDependenciesModal();
    });
    card.appendChild(trigger);

    if (isExpanded) {
      const detail = el("div", "deps-row-detail");
      const metaStrip = el("div", "deps-detail-meta-strip mono");
      metaStrip.appendChild(el("span", "", `Normalized: ${pkg.normalized_name || pkg.name}`));
      if (pkg.source) {
        metaStrip.appendChild(el("span", "", `Source: ${pkg.source}`));
      }
      if (Array.isArray(pkg.manifests) && pkg.manifests.length > 0) {
        metaStrip.appendChild(el("span", "", `Manifests: ${pkg.manifests.join(", ")}`));
      }
      detail.appendChild(metaStrip);

      if (pkg.has_version_drift) {
        const driftNote = el("div", "deps-detail-drift-callout deps-drift-callout-row");
        driftNote.appendChild(
          el(
            "span",
            "deps-drift-callout-text",
            `Version drift detected: ${versions.join(", ")} across scanned projects.`
          )
        );
        if (typeof buildDriftRemediateAction === "function") {
          const driftBtn = buildDriftRemediateAction(pkg);
          if (driftBtn) {
            driftNote.appendChild(driftBtn);
          }
        }
        detail.appendChild(driftNote);
      }

      if (typeof buildPackageDetailCveBlock === "function") {
        const cveBlock = buildPackageDetailCveBlock(pkg);
        if (cveBlock) {
          detail.appendChild(cveBlock);
        }
      }

      const occs = Array.isArray(pkg.project_versions) ? pkg.project_versions : [];
      if (occs.length > 0) {
        const tableWrap = el("div", "deps-detail-table-wrap");
        const table = el("table", "deps-detail-table");
        const thead = document.createElement("thead");
        const headTr = document.createElement("tr");
        for (const col of ["Project", "Version", "Scope", "Manifest", "Source"]) {
          headTr.appendChild(el("th", "", col));
        }
        thead.appendChild(headTr);
        table.appendChild(thead);

        const tbody = document.createElement("tbody");
        for (const occ of occs) {
          const tr = document.createElement("tr");
          const projTd = el("td", "mono");
          projTd.setAttribute("data-label", "Project");
          if (occ.project) {
            const projBtn = el("button", "deps-project-link-btn mono", `${occ.project} ↗`);
            projBtn.type = "button";
            projBtn.setAttribute("data-project-nav", occ.project);
            setCustomTooltip(
              projBtn,
              `Open ${occ.project} project overview`,
              `Open project ${occ.project}`
            );
            projBtn.addEventListener("click", (event) => {
              if (event && typeof event.stopPropagation === "function") {
                event.stopPropagation();
              }
              if (typeof navigateFromDependenciesToProject === "function") {
                navigateFromDependenciesToProject(occ.project);
              }
            });
            projTd.appendChild(projBtn);
          } else {
            projTd.textContent = "—";
          }
          tr.appendChild(projTd);

          const verTd = document.createElement("td");
          verTd.setAttribute("data-label", "Version");
          verTd.appendChild(
            el(
              "span",
              pkg.has_version_drift ? "deps-ver-tag is-drift mono" : "deps-ver-tag mono",
              occ.version || "unpinned"
            )
          );
          tr.appendChild(verTd);

          const scopeTd = el("td", "", occ.is_direct ? "Direct" : "Transitive");
          scopeTd.setAttribute("data-label", "Scope");
          tr.appendChild(scopeTd);

          const manifestTd = el("td", "mono", occ.manifest || "—");
          manifestTd.setAttribute("data-label", "Manifest");
          tr.appendChild(manifestTd);

          const sourceTd = el("td", "mono", occ.source || pkg.source || "—");
          sourceTd.setAttribute("data-label", "Source");
          tr.appendChild(sourceTd);
          tbody.appendChild(tr);
        }
        table.appendChild(tbody);
        tableWrap.appendChild(table);
        detail.appendChild(tableWrap);
      }

      card.appendChild(detail);
    }

    return card;
  }

  function buildEmptyDepsState() {
    const box = el("div", "deps-empty-state");
    if (hasActiveDepsFilters()) {
      box.appendChild(el("div", "", "No external libraries match the current filters."));
      const resetBtn = el("button", "btn-secondary deps-reset-btn", "Reset Filters");
      resetBtn.type = "button";
      resetBtn.addEventListener("click", () => {
        resetDependenciesFilters({ preserveView: true });
      });
      box.appendChild(resetBtn);
    } else {
      box.appendChild(
        el("div", "", "No external library manifests were discovered in active workspace projects.")
      );
    }
    return box;
  }

  function renderDependenciesByProject(dom, filteredPackages) {
    const allProjects =
      depsUi.data && Array.isArray(depsUi.data.projects) ? depsUi.data.projects : [];
    const targetProjects = depsUi.projectFilter
      ? allProjects.filter((p) => p.project === depsUi.projectFilter)
      : allProjects;

    // Group filtered packages by project
    const pkgByProject = Object.create(null);
    for (const pkg of filteredPackages) {
      const occs = Array.isArray(pkg.project_versions) ? pkg.project_versions : [];
      for (const occ of occs) {
        if (!occ || !occ.project) continue;
        if (depsUi.directOnly && !occ.is_direct) continue;
        if (!pkgByProject[occ.project]) {
          pkgByProject[occ.project] = [];
        }
        pkgByProject[occ.project].push({
          ...pkg,
          versions: [occ.version],
          projects: [occ.project],
          project_versions: [occ],
          manifests: [occ.manifest],
          is_direct: Boolean(occ.is_direct),
          source: occ.source || pkg.source,
        });
      }
    }

    const groups = [];
    for (const proj of targetProjects) {
      const rows = pkgByProject[proj.project] || [];
      if (hasActiveDepsFilters() && rows.length === 0) {
        continue;
      }
      const isExpanded =
        depsUi.expandedProjects.has(proj.project) ||
        Boolean(depsUi.projectFilter && depsUi.projectFilter === proj.project);

      const group = el("section", "deps-project-group");
      const header = el("div", "deps-project-header");

      const toggleBtn = el("button", "deps-project-toggle-btn");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");

      const left = el("div", "deps-project-header-left");
      left.appendChild(el("span", "deps-row-chevron", isExpanded ? "▾" : "▸"));
      left.appendChild(el("span", "deps-project-name mono", proj.project));
      toggleBtn.appendChild(left);

      const ecoSummary = Object.entries(proj.ecosystems || {})
        .filter(([, count]) => count > 0)
        .map(([eco, count]) => `${formatDepsEcosystemLabel(eco)} ${count}`)
        .join(" · ");
      const statsText = ecoSummary
        ? `${rows.length} shown · ${ecoSummary}`
        : `${rows.length} libraries`;
      toggleBtn.appendChild(el("span", "deps-project-stats mono", statsText));

      toggleBtn.addEventListener("click", () => {
        if (depsUi.expandedProjects.has(proj.project)) {
          depsUi.expandedProjects.delete(proj.project);
        } else {
          depsUi.expandedProjects.add(proj.project);
        }
        renderDependenciesModal();
      });
      header.appendChild(toggleBtn);

      const openBtn = el("button", "btn-secondary deps-project-open-btn", "Open Project ↗");
      openBtn.type = "button";
      openBtn.setAttribute("data-project-nav", proj.project);
      setCustomTooltip(
        openBtn,
        `Open ${proj.project} project overview`,
        `Open project ${proj.project}`
      );
      openBtn.addEventListener("click", (event) => {
        if (event && typeof event.stopPropagation === "function") {
          event.stopPropagation();
        }
        if (typeof navigateFromDependenciesToProject === "function") {
          navigateFromDependenciesToProject(proj.project);
        }
      });
      header.appendChild(openBtn);
      group.appendChild(header);

      if (isExpanded) {
        const rowsWrap = el("div", "deps-project-rows");
        if (rows.length === 0) {
          rowsWrap.appendChild(
            el("div", "deps-scope-muted", "No external dependencies detected in this project.")
          );
        } else {
          for (let i = 0; i < rows.length; i += 1) {
            const item = rows[i];
            const key = `proj:${proj.project}:${item.ecosystem}:${item.normalized_name}:${item.versions[0]}:${i}`;
            rowsWrap.appendChild(
              buildPackageRowNode(item, { rowKey: key, hideProjectCount: true })
            );
          }
        }
        group.appendChild(rowsWrap);
      }
      groups.push(group);
    }

    if (groups.length === 0) {
      replaceNodeChildren(dom.listBody, buildEmptyDepsState());
    } else {
      replaceNodeChildren(dom.listBody, ...groups);
    }
  }

  function renderDependenciesModal() {
    const dom = getDepsDom();
    if (!dom.listBody) {
      return;
    }

    if (dom.errorBanner) {
      if (depsUi.error) {
        dom.errorBanner.classList.remove("hidden");
        const msgSpan = el("span", "", depsUi.error);
        const retryBtn = el("button", "btn-secondary deps-reset-btn", "Retry");
        retryBtn.type = "button";
        retryBtn.addEventListener("click", () => {
          void fetchDependenciesInventory({ silent: false });
        });
        replaceNodeChildren(dom.errorBanner, msgSpan, retryBtn);
      } else {
        dom.errorBanner.classList.add("hidden");
        clearNode(dom.errorBanner);
      }
    }

    const scopedPackages = getScopedDepsPackages();
    const filteredPackages = getFilteredDepsPackages(scopedPackages);

    renderDependenciesKpis(dom, scopedPackages);
    renderDependenciesControls(dom, scopedPackages, filteredPackages);
    if (typeof renderCveStatusBar === "function") {
      renderCveStatusBar();
    }

    if (depsUi.viewMode === "advisories" && typeof renderDependenciesAdvisoriesView === "function") {
      renderDependenciesAdvisoriesView(dom, filteredPackages);
      return;
    }

    if (depsUi.loading && !depsUi.data) {
      replaceNodeChildren(
        dom.listBody,
        el("div", "empty-state", "Scanning workspace manifests & lockfiles…")
      );
      return;
    }

    if (depsUi.viewMode === "projects") {
      renderDependenciesByProject(dom, filteredPackages);
      return;
    }

    if (filteredPackages.length === 0) {
      replaceNodeChildren(dom.listBody, buildEmptyDepsState());
      return;
    }

    const nodes = filteredPackages.map((pkg) =>
      buildPackageRowNode(pkg, {
        rowKey: `fleet:${pkg.ecosystem}:${pkg.normalized_name}`,
        hideProjectCount: false,
      })
    );
    replaceNodeChildren(dom.listBody, ...nodes);
  }
