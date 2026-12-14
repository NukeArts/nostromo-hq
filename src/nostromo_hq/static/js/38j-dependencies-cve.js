  const CVE_SEVERITY_ORDER = {
    critical: 0,
    high: 1,
    medium: 2,
    low: 3,
    unknown: 4,
  };

  const CVE_HTTPS_URL_RE =
    /^https:\/\/[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?::\d{1,5})?(?:\/[^\s<>"'`\\]*)?$/i;

  const cveUi = {
    data: null,
    loading: false,
    scanning: false,
    severityFilter: "all",
    creatingFindingIds: new Set(),
    creatingAll: false,
    remediatingDriftKeys: new Set(),
    driftTicketResults: Object.create(null),
    visitedOpen: false,
    feedbackText: "",
    feedbackIsError: false,
    pollTimer: null,
    elapsedTimer: null,
    requestSeq: 0,
  };

  function getCveDom() {
    return {
      scanBtn: document.getElementById("deps-cve-scan-btn"),
      kpiAdvisories: document.getElementById("deps-kpi-advisories"),
      kpiAdvisoriesVal: document.getElementById("deps-kpi-advisories-val"),
      kpiAdvisoriesSub: document.getElementById("deps-kpi-advisories-sub"),
      statusBar: document.getElementById("deps-cve-status-bar"),
      stateBadge: document.getElementById("deps-cve-state-badge"),
      statusMeta: document.getElementById("deps-cve-status-meta"),
      budgetPill: document.getElementById("deps-cve-budget-pill"),
      schedulePill: document.getElementById("deps-cve-schedule-pill"),
      overnightToggle: document.getElementById("deps-cve-overnight-toggle"),
      visitedToggle: document.getElementById("deps-cve-visited-toggle"),
      surfingStrip: document.getElementById("deps-cve-surfing-strip"),
      surfingActivity: document.getElementById("deps-cve-surfing-activity"),
      surfingUrl: document.getElementById("deps-cve-surfing-url"),
      visitedList: document.getElementById("deps-cve-visited-list"),
      createAllBtn: document.getElementById("deps-cve-create-all-btn"),
      feedbackBanner: document.getElementById("deps-cve-feedback"),
      severityFilters: document.getElementById("deps-cve-severity-filters"),
    };
  }

  function sanitizeCveHttpsUrl(rawUrl) {
    if (typeof rawUrl !== "string") {
      return null;
    }
    const trimmed = rawUrl.trim();
    if (!trimmed || trimmed.length > 1024) {
      return null;
    }
    if (!CVE_HTTPS_URL_RE.test(trimmed)) {
      return null;
    }
    const afterScheme = trimmed.slice(8);
    const slashIdx = afterScheme.indexOf("/");
    const authority = slashIdx >= 0 ? afterScheme.slice(0, slashIdx) : afterScheme;
    if (!authority || authority.includes("@")) {
      return null;
    }
    return trimmed;
  }

  function formatCveBytes(bytes) {
    const num = Number(bytes) || 0;
    if (num >= 1024 * 1024) {
      return `${(num / (1024 * 1024)).toFixed(1)} MiB`;
    }
    if (num >= 1024) {
      return `${(num / 1024).toFixed(1)} KiB`;
    }
    return `${Math.max(0, Math.round(num))} B`;
  }

  function formatCveElapsed(startedAtIso, fallbackSeconds) {
    if (startedAtIso) {
      const parsed = Date.parse(startedAtIso);
      if (!Number.isNaN(parsed)) {
        const secs = Math.max(0, Math.floor((Date.now() - parsed) / 1000));
        return `${secs}s`;
      }
    }
    const fb = Math.max(0, Math.floor(Number(fallbackSeconds) || 0));
    return `${fb}s`;
  }

  function formatCveShortTimestamp(isoStr) {
    if (!isoStr || typeof isoStr !== "string") {
      return "Not scanned yet";
    }
    const tIdx = isoStr.indexOf("T");
    if (tIdx > 0) {
      return `${isoStr.slice(0, tIdx)} ${isoStr.slice(tIdx + 1, tIdx + 9)}`;
    }
    return isoStr.slice(0, 19);
  }

  function getCveFindingsList() {
    if (!cveUi.data || !Array.isArray(cveUi.data.findings)) {
      return [];
    }
    return cveUi.data.findings;
  }

  function getPackageCveFindings(ecosystem, normalizedName) {
    const findings = getCveFindingsList();
    if (findings.length === 0) {
      return [];
    }
    const targetEco = String(ecosystem || "").toLowerCase();
    const targetName = String(normalizedName || "").toLowerCase();
    return findings.filter(
      (f) =>
        f &&
        String(f.ecosystem || "").toLowerCase() === targetEco &&
        String(f.normalized_name || "").toLowerCase() === targetName
    );
  }

  function getHighestCveSeverity(findings) {
    if (!Array.isArray(findings) || findings.length === 0) {
      return null;
    }
    let best = "unknown";
    let bestRank = 99;
    for (const f of findings) {
      const sev = String((f && f.severity) || "unknown").toLowerCase();
      const rank = Object.prototype.hasOwnProperty.call(CVE_SEVERITY_ORDER, sev)
        ? CVE_SEVERITY_ORDER[sev]
        : 99;
      if (rank < bestRank) {
        bestRank = rank;
        best = sev;
      }
    }
    return best;
  }

  function getScopedCveFindings() {
    const findings = getCveFindingsList();
    const proj = depsUi.projectFilter || "";
    const eco = depsUi.ecosystemFilter || "all";
    const q = (depsUi.searchQuery || "").trim().toLowerCase();
    return findings.filter((f) => {
      if (!f) return false;
      if (proj && (!Array.isArray(f.projects) || !f.projects.includes(proj))) {
        return false;
      }
      if (eco !== "all" && f.ecosystem !== eco) {
        return false;
      }
      if (q) {
        const hay = [
          f.id || "",
          f.package || "",
          f.normalized_name || "",
          f.ecosystem || "",
          f.severity || "",
          f.summary || "",
          f.fixed_version || "",
          ...(Array.isArray(f.aliases) ? f.aliases : []),
          ...(Array.isArray(f.projects) ? f.projects : []),
          ...(Array.isArray(f.installed_versions) ? f.installed_versions : []),
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) {
          return false;
        }
      }
      return true;
    });
  }

  function stopCveTimers() {
    if (cveUi.pollTimer !== null && typeof clearInterval === "function") {
      clearInterval(cveUi.pollTimer);
      cveUi.pollTimer = null;
    }
    if (cveUi.elapsedTimer !== null && typeof clearInterval === "function") {
      clearInterval(cveUi.elapsedTimer);
      cveUi.elapsedTimer = null;
    }
  }

  function syncCvePollingTimers() {
    const isRunning = Boolean(
      cveUi.scanning || (cveUi.data && (cveUi.data.running || cveUi.data.status === "running"))
    );
    if (!isRunning || !depsUi.open) {
      stopCveTimers();
      return;
    }
    if (cveUi.pollTimer === null && typeof setInterval === "function") {
      cveUi.pollTimer = setInterval(() => {
        if (!depsUi.open) {
          stopCveTimers();
          return;
        }
        void fetchCveStatus({ silent: true });
      }, 1200);
    }
    if (cveUi.elapsedTimer === null && typeof setInterval === "function") {
      cveUi.elapsedTimer = setInterval(() => {
        if (!depsUi.open) {
          stopCveTimers();
          return;
        }
        if (typeof renderCveStatusBar === "function") {
          renderCveStatusBar();
        }
      }, 1000);
    }
  }

  async function fetchCveStatus({ silent = false } = {}) {
    const seq = ++cveUi.requestSeq;
    if (!silent) {
      cveUi.loading = true;
    }
    try {
      const resp = await fetch("/api/dependencies/cve-status", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp || !resp.ok) {
        cveUi.loading = false;
        return null;
      }
      const data = await resp.json();
      if (seq !== cveUi.requestSeq) {
        return null;
      }
      if (!data || !Array.isArray(data.findings)) {
        cveUi.loading = false;
        return null;
      }
      const wasRunning = Boolean(cveUi.scanning);
      cveUi.data = data;
      cveUi.scanning = Boolean(data.running || data.status === "running");
      cveUi.loading = false;
      syncCvePollingTimers();

      if (depsUi.data && depsUi.data.summary && data.severity_counts) {
        depsUi.data.summary.advisory_count = Number(data.severity_counts.total) || 0;
        if (typeof updateOverviewLibrariesButton === "function") {
          updateOverviewLibrariesButton();
        }
      }
      if (wasRunning && !cveUi.scanning && data.status === "ok") {
        const total = data.severity_counts ? Number(data.severity_counts.total) || 0 : 0;
        cveUi.feedbackIsError = false;
        cveUi.feedbackText =
          total > 0
            ? `CVE scan complete: ${total} advisory ${total === 1 ? "match" : "matches"} across ${data.packages_scanned || 0} packages.`
            : `CVE scan complete: 0 advisories across ${data.packages_scanned || 0} packages.`;
      }
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
      return data;
    } catch (_err) {
      if (seq === cveUi.requestSeq) {
        cveUi.loading = false;
      }
      return null;
    }
  }

  async function triggerCveScan({ forceRefresh = false } = {}) {
    if (cveUi.scanning) {
      return null;
    }
    cveUi.scanning = true;
    cveUi.feedbackText = "";
    cveUi.feedbackIsError = false;
    if (typeof renderCveStatusBar === "function") {
      renderCveStatusBar();
    }
    try {
      const resp = await fetch("/api/dependencies/cve-scan", {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          trigger: "manual",
          project: depsUi.projectFilter || null,
          force_refresh: Boolean(forceRefresh),
        }),
      });
      if (resp && resp.status === 409) {
        await fetchCveStatus({ silent: true });
        return null;
      }
      if (!resp || !resp.ok) {
        const errBody = resp ? await resp.json().catch(() => null) : null;
        throw new Error(
          (errBody && errBody.detail) || `CVE scan failed (HTTP ${resp ? resp.status : "?"})`
        );
      }
      const data = await resp.json();
      if (data && Array.isArray(data.findings)) {
        cveUi.data = data;
        cveUi.scanning = Boolean(data.running || data.status === "running");
      } else {
        cveUi.scanning = false;
      }
      syncCvePollingTimers();
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
      return data;
    } catch (err) {
      cveUi.scanning = false;
      cveUi.feedbackIsError = true;
      cveUi.feedbackText = err instanceof Error ? err.message : "Failed to start CVE scan.";
      stopCveTimers();
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
      return null;
    }
  }

  async function createCveUpgradeTickets(findingIds) {
    const ids = Array.isArray(findingIds) ? findingIds.filter(Boolean) : [];
    const isBulk = ids.length === 0;
    if (isBulk) {
      cveUi.creatingAll = true;
    } else {
      for (const id of ids) {
        cveUi.creatingFindingIds.add(id);
      }
    }
    cveUi.feedbackText = "";
    cveUi.feedbackIsError = false;
    if (depsUi.open && typeof renderDependenciesModal === "function") {
      renderDependenciesModal();
    }

    try {
      const overnight = Boolean(
        cveUi.data && cveUi.data.schedule && cveUi.data.schedule.overnight_enabled
      );
      const resp = await fetch("/api/dependencies/cve-ticket", {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          finding_ids: ids,
          project: depsUi.projectFilter || null,
          overnight,
        }),
      });
      if (!resp || !resp.ok) {
        const errBody = resp ? await resp.json().catch(() => null) : null;
        throw new Error(
          (errBody && errBody.detail) || `Ticket creation failed (HTTP ${resp ? resp.status : "?"})`
        );
      }
      const result = await resp.json();
      const items = result && Array.isArray(result.items) ? result.items : [];
      const ticketMap = Object.create(null);
      for (const it of items) {
        if (it && it.finding_id && it.ticket_id) {
          ticketMap[it.finding_id] = it.ticket_id;
        }
      }
      for (const f of getCveFindingsList()) {
        if (f && ticketMap[f.id]) {
          f.ticket_id = ticketMap[f.id];
        }
      }
      const created = Number(result && result.created_count) || 0;
      const reused = Number(result && result.reused_count) || 0;
      const errs = Number(result && result.error_count) || 0;
      cveUi.feedbackIsError = errs > 0 && created === 0 && reused === 0;
      const parts = [];
      if (created > 0) parts.push(`Created ${created} CVE ${created === 1 ? "ticket" : "tickets"}`);
      if (reused > 0) parts.push(`Reused ${reused} existing`);
      if (errs > 0) parts.push(`${errs} failed`);
      cveUi.feedbackText = parts.length > 0 ? parts.join(" · ") : "No CVE tickets created.";
    } catch (err) {
      cveUi.feedbackIsError = true;
      cveUi.feedbackText =
        err instanceof Error ? err.message : "Failed to create CVE remediation ticket(s).";
    } finally {
      if (isBulk) {
        cveUi.creatingAll = false;
      } else {
        for (const id of ids) {
          cveUi.creatingFindingIds.delete(id);
        }
      }
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
    }
  }

  async function remediatePackageDrift(pkg) {
    if (!pkg || !pkg.ecosystem || !pkg.name) {
      return null;
    }
    const driftKey = `${pkg.ecosystem}:${pkg.normalized_name || pkg.name}`;
    if (cveUi.remediatingDriftKeys.has(driftKey)) {
      return null;
    }
    cveUi.remediatingDriftKeys.add(driftKey);
    cveUi.feedbackText = "";
    cveUi.feedbackIsError = false;
    if (depsUi.open && typeof renderDependenciesModal === "function") {
      renderDependenciesModal();
    }

    try {
      const overnight = Boolean(
        cveUi.data && cveUi.data.schedule && cveUi.data.schedule.overnight_enabled
      );
      const projects = depsUi.projectFilter ? [depsUi.projectFilter] : [];
      const resp = await fetch("/api/dependencies/remediate-drift", {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          package: pkg.name,
          ecosystem: pkg.ecosystem,
          target_version: null,
          projects,
          overnight,
        }),
      });
      if (!resp || !resp.ok) {
        const errBody = resp ? await resp.json().catch(() => null) : null;
        throw new Error(
          (errBody && errBody.detail) || `Drift remediation failed (HTTP ${resp ? resp.status : "?"})`
        );
      }
      const result = await resp.json();
      const items = result && Array.isArray(result.items) ? result.items : [];
      const ticketIds = items.map((it) => it && it.ticket_id).filter(Boolean);
      cveUi.driftTicketResults[driftKey] = {
        targetVersion: result.target_version || "",
        ticketIds,
        createdCount: Number(result.created_count) || 0,
        reusedCount: Number(result.reused_count) || 0,
      };
      const created = Number(result.created_count) || 0;
      const reused = Number(result.reused_count) || 0;
      const errs = Number(result.error_count) || 0;
      cveUi.feedbackIsError = errs > 0 && created === 0 && reused === 0;
      const idText = ticketIds.length > 0 ? ` (${ticketIds.join(", ")})` : "";
      if (created > 0) {
        cveUi.feedbackText = `Drift alignment ticket created for ${pkg.name} → ${result.target_version || ""}${idText}`;
      } else if (reused > 0) {
        cveUi.feedbackText = `Reused existing drift ticket for ${pkg.name}${idText}`;
      } else {
        cveUi.feedbackText = `No lagging projects needed drift alignment for ${pkg.name}.`;
      }
      return result;
    } catch (err) {
      cveUi.feedbackIsError = true;
      cveUi.feedbackText =
        err instanceof Error ? err.message : "Failed to create version-drift alignment ticket.";
      return null;
    } finally {
      cveUi.remediatingDriftKeys.delete(driftKey);
      if (depsUi.open && typeof renderDependenciesModal === "function") {
        renderDependenciesModal();
      }
    }
  }

  async function toggleCveOvernightPreference() {
    const current = Boolean(
      cveUi.data && cveUi.data.schedule && cveUi.data.schedule.overnight_enabled
    );
    try {
      const resp = await fetch("/api/dependencies/cve-schedule", {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ overnight_enabled: !current }),
      });
      if (!resp || !resp.ok) {
        return;
      }
      const schedule = await resp.json();
      if (!cveUi.data) {
        cveUi.data = { status: "idle", findings: [], severity_counts: { total: 0 } };
      }
      cveUi.data.schedule = schedule;
      if (typeof renderCveStatusBar === "function") {
        renderCveStatusBar();
      }
    } catch (_err) {
      // Non-fatal UI toggle failure
    }
  }

  function bindDependenciesCveEvents() {
    const dom = getCveDom();
    if (dom.scanBtn) {
      dom.scanBtn.addEventListener("click", () => {
        void triggerCveScan({ forceRefresh: false });
      });
    }
    if (dom.kpiAdvisories) {
      dom.kpiAdvisories.addEventListener("click", () => {
        depsUi.viewMode = "advisories";
        if (typeof renderDependenciesModal === "function") {
          renderDependenciesModal();
        }
      });
    }
    if (dom.createAllBtn) {
      dom.createAllBtn.addEventListener("click", () => {
        const scoped = getScopedCveFindings();
        const ids = scoped.map((f) => f.id).filter(Boolean);
        void createCveUpgradeTickets(ids);
      });
    }
    if (dom.overnightToggle) {
      dom.overnightToggle.addEventListener("click", () => {
        void toggleCveOvernightPreference();
      });
    }
    if (dom.visitedToggle) {
      dom.visitedToggle.addEventListener("click", () => {
        cveUi.visitedOpen = !cveUi.visitedOpen;
        if (typeof renderCveStatusBar === "function") {
          renderCveStatusBar();
        }
      });
    }
    if (dom.severityFilters && typeof dom.severityFilters.querySelectorAll === "function") {
      for (const btn of dom.severityFilters.querySelectorAll("[data-cve-sev]")) {
        btn.addEventListener("click", () => {
          cveUi.severityFilter = btn.getAttribute("data-cve-sev") || "all";
          if (typeof renderDependenciesModal === "function") {
            renderDependenciesModal();
          }
        });
      }
    }
  }
