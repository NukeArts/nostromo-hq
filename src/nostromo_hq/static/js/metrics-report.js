  async function fetchMetricsReport(windowKey = null) {
    const win = windowKey || state.metricsReportWindow || "24h";
    state.metricsReportWindow = win;
    syncMetricsReportWindowButtons(win);
    setNotice(els.metricsReportError, null);
    try {
      const [reportResp, historyResp] = await Promise.all([
        fetch(`/api/metrics/report?window=${encodeURIComponent(win)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        }),
        fetch(`/api/metrics/history?window=${encodeURIComponent(win)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        }),
      ]);
      if (!reportResp.ok) {
        throw new Error(`Failed to load report (HTTP ${reportResp.status})`);
      }
      const data = await reportResp.json();
      const historyData = historyResp && historyResp.ok ? await historyResp.json() : null;
      renderMetricsReport(data, historyData);
    } catch (err) {
      setNotice(
        els.metricsReportError,
        err && err.message ? err.message : "Could not load historical metrics report.",
        true
      );
    }
  }

  function closeMetricsReportModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!els.metricsReportBackdrop) return;
    const prevTrigger = state.metricsReportTriggerEl;
    state.metricsReportModalOpen = false;
    state.metricsReportTriggerEl = null;
    els.metricsReportBackdrop.classList.add("hidden");
    els.metricsReportBackdrop.setAttribute("aria-hidden", "true");
    setNotice(els.metricsReportError, null);
    if (state.metricsReportHistoryPushed) {
      state.metricsReportHistoryPushed = false;
      if (
        !fromPopstate &&
        typeof window !== "undefined" &&
        window.history &&
        window.history.state &&
        typeof window.history.state === "object" &&
        window.history.state.__hqMetricsReportModal &&
        typeof window.history.back === "function"
      ) {
        state.ignoringOverlayPopstate = true;
        try {
          window.history.back();
        } catch (_backErr) {
          state.ignoringOverlayPopstate = false;
        }
      }
    }
    if (
      restoreFocus &&
      prevTrigger &&
      prevTrigger.isConnected !== false &&
      typeof prevTrigger.focus === "function"
    ) {
      prevTrigger.focus();
    }
  }

  function openMetricsReportModal(triggerEl = null) {
    if (!els.metricsReportBackdrop) return;
    hideDarkTooltip();
    state.metricsReportModalOpen = true;
    state.metricsReportTriggerEl = triggerEl || document.activeElement || els.metricsReportBtn || null;
    if (
      !state.metricsReportHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqMetricsReportModal: true }, "");
        state.metricsReportHistoryPushed = true;
      } catch (_histErr) {
        state.metricsReportHistoryPushed = false;
      }
    }
    els.metricsReportBackdrop.classList.remove("hidden");
    els.metricsReportBackdrop.setAttribute("aria-hidden", "false");
    if (els.metricsReportModal && typeof els.metricsReportModal.focus === "function") {
      els.metricsReportModal.focus();
    }
    void fetchMetricsReport(state.metricsHistoryWindow || state.metricsReportWindow || "24h");
  }

  function renderHeaderPowerProfile(powerProfile = state.powerProfile) {
    const sw = els.headerPowerProfileSwitch;
    if (!sw || typeof sw.querySelectorAll !== "function") return;
    const activeProfile = (powerProfile && powerProfile.profile) || "balanced";
    const desc = (powerProfile && powerProfile.description) || "";
    if (desc) {
      setCustomTooltip(sw, `Fan / Power Mode · ${desc}`);
    }
    const buttons = sw.querySelectorAll(".power-profile-btn");
    for (const btn of buttons) {
      const id = btn.getAttribute("data-power-profile");
      const isActive = id === activeProfile;
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-pressed", String(isActive));
    }
  }

  async function setPowerProfile(profileName) {
    const sw = els.headerPowerProfileSwitch;
    const headerBtns =
      sw && typeof sw.querySelectorAll === "function"
        ? Array.from(sw.querySelectorAll(".power-profile-btn"))
        : [];
    headerBtns.forEach((btn) => {
      btn.disabled = true;
    });
    try {
      const resp = await fetch("/api/power-profile", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ profile: profileName }),
      });
      if (!resp.ok) return;
      const updated = await resp.json();
      if (updated && updated.profile) {
        state.powerProfile = updated;
        renderHeaderPowerProfile(updated);
        if (state.latestMetrics) {
          renderMetrics(state.latestMetrics);
        }
      }
    } catch {
      // Ignore transient network errors
    } finally {
      headerBtns.forEach((btn) => {
        btn.disabled = false;
      });
    }
  }

  function renderMetrics(metrics) {
    state.latestMetrics = metrics;
    const statusInfo = collectorStatusMeta(metrics.status);
    setBadge(els.metricsStatusBadge, statusInfo.label, statusInfo.variant);
    els.metricsSource.textContent = metrics.source ? "host-pulse" : "host-pulse (unavailable)";
    setNotice(els.metricsNotice, metrics.error, metrics.status === "unavailable");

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

    if (!metrics.cpu || !metrics.memory || !metrics.disk || !metrics.cgroup) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("span", "badge badge-danger", "Unavailable"));
      empty.appendChild(
        el("span", "empty-state-title", "Host & cgroup metrics could not be collected.")
      );
      swapChildren(els.metricsBody, empty);
      return;
    }

    const grid = el("div", "metrics-grid");

    // CPU Card
    const cpu = metrics.cpu;
    const load1m = sanitizeCpuLoadSample(cpu.load_1m);
    const load5m = sanitizeCpuLoadSample(cpu.load_5m);
    const load15m = sanitizeCpuLoadSample(cpu.load_15m);
    const coreCountLabel = formatCoreCount(cpu.cpu_count);
    const cpuUtilPct = computeCpuUtilizationPercent(cpu.load_1m, cpu.cpu_count);
    state.cpuLoadHistory = recordCpuLoadHistory(state.cpuLoadHistory, cpu);

    const cpuCard = el("article", "metric-card metric-card-cpu");
    const cpuHeader = el("div", "metric-card-header");
    cpuHeader.appendChild(el("h3", "metric-card-title", "CPU Load (1m / 5m / 15m)"));
    cpuHeader.appendChild(el("span", "badge badge-info", coreCountLabel));
    cpuCard.appendChild(cpuHeader);
    cpuCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${load1m.toFixed(2)} / ${load5m.toFixed(2)} / ${load15m.toFixed(2)}`
      )
    );
    cpuCard.appendChild(
      createProgressBar(
        cpuUtilPct,
        `CPU 1-minute load utilization (${cpuUtilPct.toFixed(1)}% of ${coreCountLabel})`,
        cpuProgressLevel
      )
    );
    const cpuDetails = el("div", "metric-detail-list");
    const cpuCueRow = createDetailRow(
      "Utilization (1m)",
      `${cpuUtilPct.toFixed(1)}% of ${coreCountLabel}`
    );
    cpuCueRow.classList.add("cpu-load-cue-row");
    cpuDetails.appendChild(cpuCueRow);
    cpuDetails.appendChild(
      createDetailRow(
        "Tasks (running / total)",
        `${cpu.running_tasks} / ${cpu.total_tasks}`
      )
    );
    cpuCard.appendChild(cpuDetails);
    const histPoints =
      state.metricsHistory && Array.isArray(state.metricsHistory.points)
        ? state.metricsHistory.points
          .map((p) => (p.load_1m_max !== null && p.load_1m_max !== undefined ? p.load_1m_max : p.load_1m))
          .filter((v) => typeof v === "number" && Number.isFinite(v))
        : [];
    const sparkSamples = histPoints.length >= 2 ? histPoints : state.cpuLoadHistory;
    const sparkBlock = createCpuSparkline(sparkSamples, cpuUtilPct, cpu.cpu_count);
    if (
      state.metricsHistory &&
      state.metricsHistory.sample_count > 0 &&
      typeof sparkBlock.querySelector === "function"
    ) {
      const capLabel = sparkBlock.querySelector(".cpu-sparkline-caption-label");
      if (capLabel) {
        capLabel.textContent = `${state.metricsHistory.window} trend (${state.metricsHistory.sample_count})`;
      }
    }
    cpuCard.appendChild(sparkBlock);
    const perCoreList =
      metrics.hardware && Array.isArray(metrics.hardware.per_core_cpu)
        ? metrics.hardware.per_core_cpu
        : [];
    if (perCoreList.length > 0) {
      const coreWrap = el("div", "per-core-wrap");
      const coreGrid = el("div", "per-core-grid");
      for (const item of perCoreList) {
        const col = el("div", "per-core-col");
        col.tabIndex = 0;
        const userP = Math.max(0, Math.min(100, Number(item.user_pct || 0)));
        const sysP = Math.max(0, Math.min(100 - userP, Number(item.system_pct || 0)));
        const ioP = Math.max(0, Math.min(100 - userP - sysP, Number(item.iowait_pct || 0)));
        const totalP = Math.max(0, Math.min(100, Number(item.total_pct || 0)));
        setCustomTooltip(
          col,
          `Core ${item.core} · ${totalP.toFixed(0)}% — Apps ${userP.toFixed(0)}% · Kernel ${sysP.toFixed(0)}% · I/O ${ioP.toFixed(0)}%`
        );
        col.appendChild(el("span", "per-core-label mono", `C${item.core}`));
        const bar = el("div", "per-core-bar");
        const sUser = el("span", "per-core-seg-user");
        if (sUser.style) sUser.style.width = `${userP.toFixed(1)}%`;
        const sSys = el("span", "per-core-seg-sys");
        if (sSys.style) sSys.style.width = `${sysP.toFixed(1)}%`;
        const sIo = el("span", "per-core-seg-io");
        if (sIo.style) sIo.style.width = `${ioP.toFixed(1)}%`;
        bar.appendChild(sUser);
        bar.appendChild(sSys);
        bar.appendChild(sIo);
        col.appendChild(bar);
        col.appendChild(el("span", "per-core-pct mono", `${Math.round(totalP)}%`));
        coreGrid.appendChild(col);
      }
      coreWrap.appendChild(coreGrid);
      const legend = el("div", "per-core-legend");
      const addLegend = (cls, text) => {
        const it = el("span", "per-core-legend-item");
        it.appendChild(el("span", `per-core-dot ${cls}`));
        it.appendChild(el("span", "", text));
        legend.appendChild(it);
      };
      addLegend("is-user", "Apps");
      addLegend("is-sys", "Kernel");
      addLegend("is-io", "I/O");
      coreWrap.appendChild(legend);
      cpuCard.appendChild(coreWrap);
    }
    grid.appendChild(cpuCard);

    // Memory Card (DOM index 1; visually Row 2 Left via CSS order: 3)
    const memCard = el("article", "metric-card metric-card-memory");
    const memHeader = el("div", "metric-card-header");
    memHeader.appendChild(el("h3", "metric-card-title", "Host Memory"));
    memHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.memory.used_percent))
    );
    memCard.appendChild(memHeader);
    memCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.memory.used_bytes)} / ${formatBytes(metrics.memory.total_bytes)}`
      )
    );
    memCard.appendChild(createProgressBar(metrics.memory.used_percent, "Host memory used percent"));
    const memDetails = el("div", "metric-detail-list");
    memDetails.appendChild(
      createDetailRow("Available", formatBytes(metrics.memory.available_bytes))
    );
    memDetails.appendChild(createDetailRow("Free", formatBytes(metrics.memory.free_bytes)));
    memCard.appendChild(memDetails);
    grid.appendChild(memCard);

    // Disk Card (DOM index 2; visually Row 2 Right via CSS order: 4)
    const diskCard = el("article", "metric-card metric-card-disk");
    const diskHeader = el("div", "metric-card-header");
    diskHeader.appendChild(el("h3", "metric-card-title", `Disk (${metrics.disk.mount})`));
    diskHeader.appendChild(
      el("span", "badge badge-info", formatPercent(metrics.disk.used_percent))
    );
    diskCard.appendChild(diskHeader);
    diskCard.appendChild(
      el(
        "div",
        "metric-primary mono",
        `${formatBytes(metrics.disk.used_bytes)} / ${formatBytes(metrics.disk.total_bytes)}`
      )
    );
    diskCard.appendChild(createProgressBar(metrics.disk.used_percent, "Root disk used percent"));
    const diskDetails = el("div", "metric-detail-list");
    diskDetails.appendChild(createDetailRow("Free", formatBytes(metrics.disk.free_bytes)));
    diskCard.appendChild(diskDetails);
    grid.appendChild(diskCard);

    // Agent Resource Budget (DOM index 3; visually Row 1 Right beside CPU Load via CSS order: 2)
    const cg = metrics.cgroup;
    const cgCard = el("article", "metric-card metric-card-budget");
    const cgHeader = el("div", "metric-card-header");
    const cgTitle = el("h3", "metric-card-title", "Agent Resource Budget");
    if (cg.path) {
      setCustomTooltip(cgTitle, `Cgroup path: ${cg.path}`);
    }
    cgHeader.appendChild(cgTitle);
    cgHeader.appendChild(
      el(
        "span",
        `badge ${cg.available ? "badge-ok" : "badge-warn"}`,
        cg.available ? "Active" : "Unavailable"
      )
    );
    cgCard.appendChild(cgHeader);

    if (cg.available) {
      const memMaxText = cg.memory_max_bytes !== null ? formatBytes(cg.memory_max_bytes) : "Unlimited";
      const hasSplit =
        typeof cg.memory_working_bytes === "number" && typeof cg.memory_cache_bytes === "number";
      const primaryBytes = hasSplit ? cg.memory_working_bytes : cg.memory_current_bytes;
      const workingPct =
        hasSplit && typeof cg.memory_working_percent === "number"
          ? cg.memory_working_percent
          : cg.memory_used_percent;
      cgCard.appendChild(
        el("div", "metric-primary mono", `${formatBytes(primaryBytes)} / ${memMaxText}`)
      );
      if (hasSplit && cg.memory_max_bytes && cg.memory_max_bytes > 0) {
        const track = el("div", "progress-track progress-track-stacked");
        track.setAttribute("role", "progressbar");
        track.setAttribute("aria-label", "Agent working memory and reclaimable cache");
        const appPct = Math.max(0, Math.min(100, Number(workingPct || 0)));
        const cachePct = Math.max(
          0,
          Math.min(100 - appPct, (cg.memory_cache_bytes / cg.memory_max_bytes) * 100)
        );
        const appFill = el("div", `progress-fill ${progressLevel(appPct)}`);
        if (appFill.style) appFill.style.width = `${appPct.toFixed(1)}%`;
        const cacheFill = el("div", "progress-fill-cache");
        if (cacheFill.style) cacheFill.style.width = `${cachePct.toFixed(1)}%`;
        track.appendChild(appFill);
        track.appendChild(cacheFill);
        cgCard.appendChild(track);
      } else if (cg.memory_used_percent !== null) {
        cgCard.appendChild(createProgressBar(cg.memory_used_percent, "Agent memory used percent"));
      }
      const cgDetails = el("div", "metric-detail-list");
      if (hasSplit) {
        cgDetails.appendChild(
          createDetailRow(
            "Apps / Cache",
            `${formatBytes(cg.memory_working_bytes)} apps · ${formatBytes(cg.memory_cache_bytes)} cache`
          )
        );
      }
      cgDetails.appendChild(
        createDetailRow(
          "Memory Caps",
          `Soft ${cg.memory_high_bytes !== null ? formatBytes(cg.memory_high_bytes) : "Unlim"} · Hard ${memMaxText}`
        )
      );
      const totalHostCores = cpu && cpu.cpu_count ? cpu.cpu_count : null;
      const cpuCapText =
        cg.cpu_max_cores !== null
          ? totalHostCores
            ? `${cg.cpu_max_cores.toFixed(1)} of ${totalHostCores} cores`
            : `${cg.cpu_max_cores.toFixed(1)}c`
          : "Unlimited";
      cgDetails.appendChild(
        createDetailRow(
          "CPU & Processes",
          `${cpuCapText} · ${cg.pids_current ?? "N/A"} / ${cg.pids_max ?? "Unlim"} procs`
        )
      );
      cgCard.appendChild(cgDetails);
    } else {
      cgCard.appendChild(
        el("div", "metric-detail-list", "Agent resource limits are not available on this host.")
      );
    }

    const activeProfile =
      (state.powerProfile && state.powerProfile.profile) || "balanced";
    const profileDesc =
      (state.powerProfile && state.powerProfile.description) ||
      "Balanced (2 crews · 4 cores · thermal guard 75°C)";
    const powerBlock = el("div", "power-profile-block");
    const powerRow = el("div", "power-profile-row");
    const powerLabel = el("span", "power-profile-label", "Fan / Power Mode");
    setCustomTooltip(
      powerLabel,
      "Throttle CPU cores & parallel crews to keep this mini PC cool and quiet"
    );
    powerRow.appendChild(powerLabel);
    const powerSwitch = el("div", "power-profile-switch");
    powerSwitch.setAttribute("role", "group");
    powerSwitch.setAttribute("aria-label", "Mini-PC fan and power throttle profile");
    const profileDefs = [
      { id: "quiet", label: "Quiet", tip: "1 crew max · 2 cores · quiet fan" },
      { id: "balanced", label: "Balanced", tip: "2 crews · 4 cores · 75°C thermal guard" },
      { id: "full", label: "Full", tip: "2 crews · all 6 cores uncapped" },
    ];
    for (const pDef of profileDefs) {
      const pBtn = el(
        "button",
        `power-profile-btn${activeProfile === pDef.id ? " is-active" : ""}`,
        pDef.label
      );
      pBtn.type = "button";
      pBtn.setAttribute("data-power-profile", pDef.id);
      pBtn.setAttribute("aria-pressed", String(activeProfile === pDef.id));
      setCustomTooltip(pBtn, pDef.tip);
      if (typeof pBtn.addEventListener === "function") {
        pBtn.addEventListener("click", () => {
          void setPowerProfile(pDef.id);
        });
      }
      powerSwitch.appendChild(pBtn);
    }
    powerRow.appendChild(powerSwitch);
    powerBlock.appendChild(powerRow);
    powerBlock.appendChild(el("div", "power-profile-desc mono", profileDesc));
    cgCard.appendChild(powerBlock);
    grid.appendChild(cgCard);

    // Optional Hardware Thermals & System Pressure Cards (TKT-0056)
    const hw = metrics.hardware || null;
    if (hw) {
      const hasTemps =
        hw.cpu_temp_c !== null && hw.cpu_temp_c !== undefined ||
        hw.nvme_temp_c !== null && hw.nvme_temp_c !== undefined ||
        hw.chipset_temp_c !== null && hw.chipset_temp_c !== undefined;
      if (hasTemps) {
        const tempCard = el("article", "metric-card metric-card-thermals");
        const tempHeader = el("div", "metric-card-header");
        tempHeader.appendChild(el("h3", "metric-card-title", "Thermals"));
        const maxTemp = Math.max(
          Number(hw.cpu_temp_c || 0),
          Number(hw.nvme_temp_c || 0),
          Number(hw.chipset_temp_c || 0)
        );
        const tempBadgeVariant = maxTemp >= 80 ? "badge-danger" : maxTemp >= 65 ? "badge-warn" : "badge-ok";
        tempHeader.appendChild(
          el("span", `badge ${tempBadgeVariant}`, maxTemp >= 80 ? "Hot" : maxTemp >= 65 ? "Warm" : "Cool")
        );
        tempCard.appendChild(tempHeader);

        const rows = el("div", "thermal-rows");
        const addThermal = (label, val, warmThresh, hotThresh) => {
          if (val === null || val === undefined) return;
          const num = Number(val);
          const row = el("div", "thermal-row");
          row.appendChild(el("span", "detail-label", label));
          const barWrap = el("div", "thermal-bar-wrap");
          const tone = num >= hotThresh ? "is-hot" : num >= warmThresh ? "is-warm" : "is-cool";
          const fill = el("div", `thermal-bar-fill ${tone}`);
          if (fill.style) fill.style.width = `${Math.max(5, Math.min(100, num)).toFixed(0)}%`;
          barWrap.appendChild(fill);
          row.appendChild(barWrap);
          row.appendChild(el("span", "detail-value mono", `${num.toFixed(1)}°C`));
          rows.appendChild(row);
        };
        addThermal("CPU Package", hw.cpu_temp_c, 65, 80);
        addThermal("NVMe SSD", hw.nvme_temp_c, 55, 70);
        addThermal("Chipset", hw.chipset_temp_c, 65, 80);
        tempCard.appendChild(rows);
        if (
          state.metricsHistory &&
          state.metricsHistory.peak_cpu_temp_c !== null &&
          state.metricsHistory.peak_cpu_temp_c !== undefined
        ) {
          tempCard.appendChild(
            el(
              "div",
              "metrics-history-peak-note mono",
              `${state.metricsHistory.window} peak CPU: ${Number(state.metricsHistory.peak_cpu_temp_c).toFixed(1)}°C`
            )
          );
        }
        grid.appendChild(tempCard);
      }

      const hasPressureOrNet = Boolean(
        hw.psi_cpu || hw.psi_memory || hw.psi_io || hw.swap_total_mib !== null || hw.nic
      );
      if (hasPressureOrNet) {
        const psCard = el("article", "metric-card metric-card-pressure");
        const psHeader = el("div", "metric-card-header");
        psHeader.appendChild(el("h3", "metric-card-title", "Bottlenecks, Swap & Net"));
        const maxPsi = Math.max(
          hw.psi_cpu ? Number(hw.psi_cpu.avg10 || 0) : 0,
          hw.psi_memory ? Number(hw.psi_memory.avg10 || 0) : 0,
          hw.psi_io ? Number(hw.psi_io.avg10 || 0) : 0
        );
        psHeader.appendChild(
          el("span", `badge ${maxPsi > 10 ? "badge-warn" : "badge-ok"}`, maxPsi > 10 ? "Busy" : "Calm")
        );
        psCard.appendChild(psHeader);

        if (hw.psi_cpu || hw.psi_memory || hw.psi_io) {
          const psiRow = el("div", "psi-row");
          const addPsi = (label, plainResource, metric) => {
            const val = metric ? Number(metric.avg10 || 0) : 0;
            const chip = el("div", `psi-chip${val > 10 ? " is-alert" : ""}`);
            chip.tabIndex = 0;
            if (metric) {
              setCustomTooltip(
                chip,
                `${label}: % of time programs had to wait in line for ${plainResource} (10s: ${val.toFixed(1)}% · 60s: ${Number(metric.avg60 || 0).toFixed(1)}%)`
              );
            }
            chip.appendChild(el("span", "psi-chip-label", label));
            chip.appendChild(el("span", "psi-chip-val mono", metric ? `${val.toFixed(1)}%` : "—"));
            psiRow.appendChild(chip);
          };
          addPsi("CPU Queue", "CPU cores", hw.psi_cpu);
          addPsi("RAM Queue", "memory", hw.psi_memory);
          addPsi("Disk Queue", "NVMe disk I/O", hw.psi_io);
          psCard.appendChild(psiRow);
        }

        const psDetails = el("div", "metric-detail-list");
        if (hw.swap_total_mib !== null && hw.swap_total_mib !== undefined) {
          const usedMib = Number(hw.swap_used_mib || 0);
          const totalMib = Number(hw.swap_total_mib || 0);
          const swapLabel = `${formatRssMib(usedMib)} / ${formatRssMib(totalMib)}`;
          psDetails.appendChild(createDetailRow("Swap", swapLabel));
        }
        if (hw.nic) {
          const fmtRate = (kbps) => {
            if (kbps === null || kbps === undefined) return "—";
            const v = Number(kbps);
            return v >= 1024 ? `${(v / 1024).toFixed(2)} MB/s` : `${v.toFixed(1)} KB/s`;
          };
          psDetails.appendChild(
            createDetailRow(
              `LAN (${hw.nic.interface})`,
              `↓ ${fmtRate(hw.nic.rx_kbps)} · ↑ ${fmtRate(hw.nic.tx_kbps)}`
            )
          );
        }
        psCard.appendChild(psDetails);
        grid.appendChild(psCard);
      }
    }

    swapChildren(els.metricsBody, grid);
  }

  function normalizeDirtyFiles(project) {
    if (!project || !Array.isArray(project.dirty_files)) {
      return [];
    }
    const entries = [];
    for (const entry of project.dirty_files) {
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const rawPath =
        entry.path === null || entry.path === undefined ? "" : String(entry.path);
      if (!rawPath) {
        continue;
      }
      const rawStatus =
        entry.status === null || entry.status === undefined
          ? "?"
          : String(entry.status).trim() || "?";
      entries.push({ status: rawStatus, path: rawPath });
    }
    return entries;
  }

  function dirtyStatusToneClass(status) {
    const code = String(status || "").trim().toUpperCase();
    if (!code || code === "??") {
      return "is-untracked";
    }
    if (code.includes("R") || code.includes("C")) {
      return "is-renamed";
    }
    if (code.includes("M") || code.includes("U") || code.includes("T")) {
      return "is-modified";
    }
    if (code.includes("D")) {
      return "is-deleted";
    }
    if (code.includes("A")) {
      return "is-added";
    }
    return "is-untracked";
  }

  function buildDirtyPillTooltip(dirtyCount, dirtyFiles, isExpanded) {
    const lines = [];
    if (dirtyFiles.length > 0) {
      const preview = dirtyFiles.slice(0, TOOLTIP_MAX_DIRTY_FILES);
      for (const entry of preview) {
        lines.push(`${entry.status} ${entry.path}`);
      }
      const remaining = Math.max(0, dirtyCount - preview.length);
      if (remaining > 0) {
        lines.push(`… +${remaining} more`);
      }
    } else {
      lines.push(`Dirty files (${dirtyCount})`);
    }
    lines.push(isExpanded ? "Click to hide" : "Click to inspect");
    return lines.join("\n");
  }

  function buildDirtyPillAriaLabel(dirtyCount, isExpanded) {
    return `Dirty (${dirtyCount}) — ${isExpanded ? "hide" : "inspect"} dirty files`;
  }

  function renderUnifiedDiffLines(container, rawDiffText) {
    if (!container) return;
    if (typeof clearNode === "function") {
      clearNode(container);
    } else {
      container.textContent = "";
    }
    const text =
      typeof rawDiffText === "string" && rawDiffText.trim()
        ? rawDiffText
        : "Working tree is clean.";
    const lines = text.split(/\r?\n/);
    const frag =
      typeof document.createDocumentFragment === "function"
        ? document.createDocumentFragment()
        : container;
    for (const line of lines) {
      let tone = "is-ctx";
      if (
        line.startsWith("diff --git") ||
        line.startsWith("index ") ||
        line.startsWith("--- ") ||
        line.startsWith("+++ ") ||
        line.startsWith("new file mode") ||
        line.startsWith("deleted file mode") ||
        line.startsWith("rename ") ||
        line.startsWith("Binary files ")
      ) {
        tone = "is-meta";
      } else if (line.startsWith("@@")) {
        tone = "is-hunk";
      } else if (line.startsWith("+")) {
        tone = "is-add";
      } else if (line.startsWith("-")) {
        tone = "is-del";
      }
      const lineEl = el("span", `workspace-dirty-diff-line ${tone}`, line || " ");
      frag.appendChild(lineEl);
    }
    if (frag !== container) {
      container.appendChild(frag);
    }
  }

