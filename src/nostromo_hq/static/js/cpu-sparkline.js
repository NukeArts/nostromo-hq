  function sanitizeCpuLoadSample(value) {
    if (value === null || value === undefined || value === "") {
      return 0;
    }
    const num = Number(value);
    if (!Number.isFinite(num) || num < 0) {
      return 0;
    }
    return num;
  }

  function computeCpuUtilizationPercent(load1m, cpuCount) {
    if (
      load1m === null ||
      load1m === undefined ||
      load1m === "" ||
      cpuCount === null ||
      cpuCount === undefined ||
      cpuCount === ""
    ) {
      return 0;
    }
    const load = Number(load1m);
    const cores = Number(cpuCount);
    if (!Number.isFinite(load) || !Number.isFinite(cores) || cores <= 0 || load <= 0) {
      return 0;
    }
    const raw = (load / cores) * 100;
    if (!Number.isFinite(raw)) {
      return 0;
    }
    return Math.max(0, Math.min(100, raw));
  }

  function formatCoreCount(cpuCount) {
    const count = Number(cpuCount);
    const safeCount = Number.isFinite(count) && count > 0 ? Math.floor(count) : 0;
    return `${safeCount} ${safeCount === 1 ? "core" : "cores"}`;
  }

  function recordCpuLoadHistory(history, cpu) {
    const next = Array.isArray(history)
      ? history.filter((v) => typeof v === "number" && Number.isFinite(v) && v >= 0)
      : [];
    if (!cpu || typeof cpu !== "object") {
      return next.slice(-MAX_CPU_SPARKLINE_POINTS);
    }
    if (next.length === 0) {
      const load15 = sanitizeCpuLoadSample(cpu.load_15m);
      const load5 = sanitizeCpuLoadSample(cpu.load_5m);
      const load1 = sanitizeCpuLoadSample(cpu.load_1m);
      next.push(load15, load5, load1);
    } else if (
      cpu.load_1m !== null &&
      cpu.load_1m !== undefined &&
      cpu.load_1m !== "" &&
      Number.isFinite(Number(cpu.load_1m))
    ) {
      next.push(sanitizeCpuLoadSample(cpu.load_1m));
    }
    if (next.length > MAX_CPU_SPARKLINE_POINTS) {
      return next.slice(next.length - MAX_CPU_SPARKLINE_POINTS);
    }
    return next;
  }

  function buildCpuSparklineGeometry(samples) {
    const rawList = Array.isArray(samples) && samples.length > 0 ? samples : [0];
    const clean = rawList.map((v) => sanitizeCpuLoadSample(v));
    let peak = 0;
    let minVal = clean[0];
    for (let i = 0; i < clean.length; i += 1) {
      if (clean[i] > peak) {
        peak = clean[i];
      }
      if (clean[i] < minVal) {
        minVal = clean[i];
      }
    }
    const latest = clean[clean.length - 1];
    const plotSeries = clean.length === 1 ? [clean[0], clean[0]] : clean;
    const isAllZero = peak === 0;
    const isFlatNonZero = !isAllZero && minVal === peak;
    const yMax = isAllZero ? 0.01 : isFlatNonZero ? peak * 1.25 : Math.max(peak, 0.01);
    const ySpan = CPU_SPARKLINE_BOTTOM_Y - CPU_SPARKLINE_TOP_PAD;

    const points = plotSeries.map((val, idx) => {
      const x = (idx / (plotSeries.length - 1)) * CPU_SPARKLINE_WIDTH;
      let y;
      if (isAllZero) {
        y = 24.5;
      } else {
        const ratio = Math.max(0, Math.min(1, val / yMax));
        y = CPU_SPARKLINE_BOTTOM_Y - ratio * ySpan;
      }
      return {
        x: Number(x.toFixed(2)),
        y: Number(y.toFixed(2)),
      };
    });

    const lineSegments = points.map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(2)} ${pt.y.toFixed(2)}`);
    const linePath = lineSegments.join(" ");
    const firstPt = points[0];
    const lastPt = points[points.length - 1];
    const areaPath = `${linePath} L ${lastPt.x.toFixed(2)} ${CPU_SPARKLINE_HEIGHT.toFixed(2)} L ${firstPt.x.toFixed(2)} ${CPU_SPARKLINE_HEIGHT.toFixed(2)} Z`;

    return {
      points,
      linePath,
      areaPath,
      peak,
      latest,
      yMax,
      sampleCount: clean.length,
    };
  }

  function createCpuSparkline(samples, utilPct, cpuCount) {
    const geom = buildCpuSparklineGeometry(samples);
    const levelClass = cpuProgressLevel(utilPct);
    const coreText = formatCoreCount(cpuCount);
    const latestText = geom.latest.toFixed(2);
    const peakText = geom.peak.toFixed(2);
    const scaleMaxText = geom.yMax.toFixed(2);

    const tooltipText = `CPU 1m load trend (${geom.sampleCount}/${MAX_CPU_SPARKLINE_POINTS} samples) · Latest ${latestText} · Peak ${peakText} · Scale 0–${scaleMaxText}`;
    const sparklineAria = `CPU 1-minute load trend across ${geom.sampleCount} samples: latest ${latestText}, peak ${peakText}, ${utilPct.toFixed(1)}% of ${coreText}`;

    const block = el("div", "cpu-sparkline-block");
    const frame = el("div", `cpu-sparkline-frame ${levelClass}`.trim());
    frame.setAttribute("tabindex", "0");
    setCustomTooltip(frame, tooltipText, sparklineAria);

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", `cpu-sparkline-svg ${levelClass}`.trim());
    svg.setAttribute("viewBox", `0 0 ${CPU_SPARKLINE_WIDTH} ${CPU_SPARKLINE_HEIGHT}`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", sparklineAria);
    svg.setAttribute("focusable", "false");

    const area = document.createElementNS(SVG_NS, "path");
    area.setAttribute("class", "cpu-sparkline-area");
    area.setAttribute("d", geom.areaPath);
    svg.appendChild(area);

    const line = document.createElementNS(SVG_NS, "path");
    line.setAttribute("class", "cpu-sparkline-line");
    line.setAttribute("d", geom.linePath);
    line.setAttribute("fill", "none");
    line.setAttribute("stroke-width", "1.75");
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("stroke-linejoin", "round");
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.appendChild(line);

    frame.appendChild(svg);
    block.appendChild(frame);

    const caption = el("div", "cpu-sparkline-caption");
    caption.appendChild(el("span", "cpu-sparkline-caption-label", "Load trend"));
    caption.appendChild(el("span", "cpu-sparkline-caption-peak mono", `Peak ${peakText}`));
    block.appendChild(caption);

    return block;
  }

  function createProgressBar(percent, label, levelResolver = progressLevel) {
    const numeric = Number(percent);
    const clamped = Number.isFinite(numeric) ? Math.max(0, Math.min(100, numeric)) : 0;
    const track = el("div", "progress-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", label);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.round(clamped)));

    const resolveLevel = typeof levelResolver === "function" ? levelResolver : progressLevel;
    const fill = el("div", `progress-fill ${resolveLevel(clamped)}`.trim());
    fill.style.width = `${clamped}%`;
    track.appendChild(fill);
    return track;
  }

  function createDetailRow(label, value) {
    const row = el("div", "metric-detail-row");
    row.appendChild(el("span", "", label));
    row.appendChild(el("span", "mono", value));
    return row;
  }

  function loadSavedMetricsWindow() {
    const allowed = new Set(["15m", "1h", "6h", "24h", "7d"]);
    try {
      const saved =
        typeof window !== "undefined" && window.localStorage
          ? window.localStorage.getItem("nostromo_hq_metrics_window")
          : null;
      if (saved && allowed.has(saved)) {
        return saved;
      }
    } catch {
      // Ignore storage failures
    }
    return "1h";
  }

  function syncMetricsWindowButtons(activeWindow) {
    if (!els.metricsWindowSwitch || typeof els.metricsWindowSwitch.querySelectorAll !== "function") {
      return;
    }
    const btns = els.metricsWindowSwitch.querySelectorAll("[data-metrics-window]");
    for (const btn of btns) {
      const w = btn.getAttribute("data-metrics-window");
      const isAct = w === activeWindow;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-pressed", String(isAct));
    }
  }

  async function fetchMetricsHistory(windowKey = null) {
    const win = windowKey || state.metricsHistoryWindow || "1h";
    state.metricsHistoryWindow = win;
    syncMetricsWindowButtons(win);
    try {
      const resp = await fetch(`/api/metrics/history?window=${encodeURIComponent(win)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) return;
      const payload = await resp.json();
      if (payload && payload.window === state.metricsHistoryWindow) {
        state.metricsHistory = payload;
        if (state.latestMetrics) {
          renderMetrics(state.latestMetrics);
        }
      }
    } catch {
      // Degrade silently to in-memory sparkline
    }
  }

  function syncMetricsReportWindowButtons(activeWindow) {
    if (
      !els.metricsReportWindowSwitch ||
      typeof els.metricsReportWindowSwitch.querySelectorAll !== "function"
    ) {
      return;
    }
    const btns = els.metricsReportWindowSwitch.querySelectorAll("[data-report-window]");
    for (const btn of btns) {
      const w = btn.getAttribute("data-report-window");
      const isAct = w === activeWindow;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-pressed", String(isAct));
    }
  }

  function formatChartAxisTime(epochSec, windowKey) {
    if (!Number.isFinite(epochSec)) return "—";
    const d = new Date(epochSec * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    if (windowKey === "7d") {
      return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatChartFullTime(epochSec) {
    if (!Number.isFinite(epochSec)) return "—";
    const d = new Date(epochSec * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function _fmtMetricsInspectorVal(v, digits = 1, suffix = "") {
    return v === null || v === undefined || !Number.isFinite(Number(v))
      ? "—"
      : `${Number(v).toFixed(digits)}${suffix}`;
  }

  function _computeMetricsChartYBounds(cfg, validPoints) {
    let rawMin = cfg.minY !== undefined ? cfg.minY : Infinity;
    let rawMax = cfg.maxY !== undefined ? cfg.maxY : -Infinity;
    for (const s of cfg.series) {
      for (const p of validPoints) {
        const val = p[s.key];
        if (typeof val === "number" && Number.isFinite(val)) {
          if (cfg.minY === undefined && val < rawMin) rawMin = val;
          if (cfg.maxY === undefined && val > rawMax) rawMax = val;
        }
      }
    }
    if (cfg.refLine && typeof cfg.refLine.value === "number") {
      if (cfg.maxY === undefined && cfg.refLine.value > rawMax) rawMax = cfg.refLine.value;
      if (cfg.minY === undefined && cfg.refLine.value < rawMin) rawMin = cfg.refLine.value;
    }
    if (!Number.isFinite(rawMin)) rawMin = 0;
    if (!Number.isFinite(rawMax)) rawMax = 1;
    if (cfg.minCeiling !== undefined && rawMax < cfg.minCeiling) rawMax = cfg.minCeiling;
    if (rawMax <= rawMin) rawMax = rawMin + 1;
    const yRange = rawMax - rawMin;
    return {
      yMin: cfg.minY !== undefined ? cfg.minY : Math.max(0, rawMin - yRange * 0.08),
      yMax: cfg.maxY !== undefined ? cfg.maxY : rawMax + yRange * 0.12,
    };
  }

  function _appendMetricsChartAxesAndRef(svg, cfg, layout, yMin, yMax, yFor) {
    const { W, padL, padR } = layout;
    for (const tick of [yMax, (yMax + yMin) / 2, yMin]) {
      const y = yFor(tick);
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", String(padL));
      line.setAttribute("x2", String(W - padR));
      line.setAttribute("y1", y.toFixed(1));
      line.setAttribute("y2", y.toFixed(1));
      line.setAttribute("class", "metrics-chart-gridline");
      svg.appendChild(line);

      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("x", String(padL - 6));
      label.setAttribute("y", (y + 3.5).toFixed(1));
      label.setAttribute("text-anchor", "end");
      label.setAttribute("class", "metrics-chart-axis-text");
      label.textContent = cfg.formatY ? cfg.formatY(tick) : `${tick.toFixed(0)}`;
      svg.appendChild(label);
    }

    if (cfg.refLine && cfg.refLine.value >= yMin && cfg.refLine.value <= yMax) {
      const ry = yFor(cfg.refLine.value);
      const rLine = document.createElementNS(SVG_NS, "line");
      rLine.setAttribute("x1", String(padL));
      rLine.setAttribute("x2", String(W - padR));
      rLine.setAttribute("y1", ry.toFixed(1));
      rLine.setAttribute("y2", ry.toFixed(1));
      rLine.setAttribute("class", `metrics-chart-refline ${cfg.refLine.colorClass || ""}`);
      svg.appendChild(rLine);
      if (cfg.refLine.label) {
        const rLbl = document.createElementNS(SVG_NS, "text");
        rLbl.setAttribute("x", String(W - padR - 2));
        rLbl.setAttribute("y", (ry - 3).toFixed(1));
        rLbl.setAttribute("text-anchor", "end");
        rLbl.setAttribute("class", `metrics-chart-ref-label ${cfg.refLine.colorClass || ""}`);
        rLbl.textContent = cfg.refLine.label;
        svg.appendChild(rLbl);
      }
    }
  }

  function _appendMetricsChartSeries(svg, cfg, validPoints, xFor, yFor, padT, plotH) {
    const hoverDots = [];
    for (const s of cfg.series) {
      const coords = [];
      for (let i = 0; i < validPoints.length; i += 1) {
        const v = validPoints[i][s.key];
        if (typeof v === "number" && Number.isFinite(v)) {
          coords.push({ i, x: xFor(i), y: yFor(v) });
        }
      }
      if (coords.length >= 2) {
        if (s.area) {
          const areaD = [
            `M ${coords[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)}`,
            ...coords.map((c) => `L ${c.x.toFixed(1)} ${c.y.toFixed(1)}`),
            `L ${coords[coords.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)}`,
            "Z",
          ].join(" ");
          const areaPath = document.createElementNS(SVG_NS, "path");
          areaPath.setAttribute("d", areaD);
          areaPath.setAttribute("class", `metrics-chart-area ${s.colorClass}`);
          svg.appendChild(areaPath);
        }
        const lineD = coords
          .map((c, idx) => `${idx === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
          .join(" ");
        const linePath = document.createElementNS(SVG_NS, "path");
        linePath.setAttribute("d", lineD);
        linePath.setAttribute(
          "class",
          `metrics-chart-line ${s.colorClass}${s.dashed ? " is-dashed" : ""}`
        );
        svg.appendChild(linePath);
      }
      const dot = document.createElementNS(SVG_NS, "circle");
      dot.setAttribute("r", "3.8");
      dot.setAttribute("class", `metrics-chart-hover-dot ${s.colorClass} hidden`);
      svg.appendChild(dot);
      hoverDots.push({ series: s, dot });
    }
    return hoverDots;
  }

  function buildMetricsReportChartCard(cfg, validPoints, windowKey, setHoverIndex, chartControllers) {
    const card = el("div", `metrics-chart-card${cfg.wide ? " metrics-chart-card-wide" : ""}`);
    const header = el("div", "metrics-chart-header");
    header.appendChild(el("span", "metrics-chart-title", cfg.title));
    const legend = el("div", "metrics-chart-legend");
    for (const s of cfg.series) {
      const item = el("span", "metrics-chart-legend-item");
      const dot = el("span", `metrics-chart-dot ${s.colorClass}`);
      if (s.dashed) dot.classList.add("is-dashed");
      item.appendChild(dot);
      item.appendChild(el("span", "", s.label));
      legend.appendChild(item);
    }
    header.appendChild(legend);
    card.appendChild(header);

    const W = cfg.wide ? 880 : 440;
    const H = cfg.wide ? 128 : 148;
    const padL = 42;
    const padR = 12;
    const padT = 10;
    const padB = 22;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const { yMin, yMax } = _computeMetricsChartYBounds(cfg, validPoints);

    const xFor = (i) =>
      validPoints.length <= 1
        ? padL + plotW / 2
        : padL + (i / (validPoints.length - 1)) * plotW;
    const yFor = (val) => {
      const clamped = Math.min(Math.max(val, yMin), yMax);
      return padT + plotH - ((clamped - yMin) / (yMax - yMin)) * plotH;
    };

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "metrics-chart-svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `${cfg.title} over ${windowKey}`);

    _appendMetricsChartAxesAndRef(svg, cfg, { W, padL, padR }, yMin, yMax, yFor);
    const hoverDots = _appendMetricsChartSeries(svg, cfg, validPoints, xFor, yFor, padT, plotH);

    const midIdx = Math.floor((validPoints.length - 1) / 2);
    for (const xl of [
      { idx: 0, anchor: "start" },
      { idx: midIdx, anchor: "middle" },
      { idx: validPoints.length - 1, anchor: "end" },
    ]) {
      const t = document.createElementNS(SVG_NS, "text");
      t.setAttribute("x", xFor(xl.idx).toFixed(1));
      t.setAttribute("y", String(H - 5));
      t.setAttribute("text-anchor", xl.anchor);
      t.setAttribute("class", "metrics-chart-axis-text");
      t.textContent = formatChartAxisTime(validPoints[xl.idx].ts, windowKey);
      svg.appendChild(t);
    }

    const crosshair = document.createElementNS(SVG_NS, "line");
    crosshair.setAttribute("y1", String(padT));
    crosshair.setAttribute("y2", String(padT + plotH));
    crosshair.setAttribute("class", "metrics-chart-crosshair hidden");
    svg.appendChild(crosshair);

    const overlay = document.createElementNS(SVG_NS, "rect");
    overlay.setAttribute("x", String(padL));
    overlay.setAttribute("y", String(padT));
    overlay.setAttribute("width", String(plotW));
    overlay.setAttribute("height", String(plotH));
    overlay.setAttribute("class", "metrics-chart-overlay");
    svg.appendChild(overlay);

    const resolveIndexFromEvent = (evt) => {
      if (!evt || typeof svg.getBoundingClientRect !== "function") return null;
      const rect = svg.getBoundingClientRect();
      if (!rect || rect.width <= 0) return null;
      const relX = ((evt.clientX - rect.left) / rect.width) * W;
      const ratio = Math.min(Math.max((relX - padL) / plotW, 0), 1);
      return Math.round(ratio * (validPoints.length - 1));
    };

    if (typeof overlay.addEventListener === "function") {
      overlay.addEventListener("pointermove", (evt) => setHoverIndex(resolveIndexFromEvent(evt)));
      overlay.addEventListener("pointerdown", (evt) => setHoverIndex(resolveIndexFromEvent(evt)));
      overlay.addEventListener("pointerleave", () => setHoverIndex(null));
    }

    chartControllers.push({
      setCrosshair(idx) {
        if (idx === null) {
          crosshair.classList.add("hidden");
          for (const hd of hoverDots) hd.dot.classList.add("hidden");
          return;
        }
        const cx = xFor(idx);
        crosshair.setAttribute("x1", cx.toFixed(1));
        crosshair.setAttribute("x2", cx.toFixed(1));
        crosshair.classList.remove("hidden");
        const pt = validPoints[idx];
        for (const hd of hoverDots) {
          const v = pt[hd.series.key];
          if (typeof v === "number" && Number.isFinite(v)) {
            hd.dot.setAttribute("cx", cx.toFixed(1));
            hd.dot.setAttribute("cy", yFor(v).toFixed(1));
            hd.dot.classList.remove("hidden");
          } else {
            hd.dot.classList.add("hidden");
          }
        }
      },
    });

    card.appendChild(svg);
    return card;
  }

  const METRICS_REPORT_CHART_CONFIGS = [
    {
      title: "CPU Load (1m)",
      minY: 0,
      minCeiling: 4.5,
      formatY: (v) => v.toFixed(1),
      refLine: { value: 4.0, label: "4-core cap", colorClass: "is-muted" },
      series: [
        { key: "load_1m", label: "Avg Load", colorClass: "is-blue", area: true },
        { key: "load_1m_max", label: "Peak", colorClass: "is-amber", dashed: true },
      ],
    },
    {
      title: "Thermals (°C)",
      minY: 30,
      minCeiling: 85,
      formatY: (v) => `${v.toFixed(0)}°`,
      refLine: { value: 75, label: "75°C guard", colorClass: "is-danger" },
      series: [
        { key: "cpu_temp_c", label: "CPU Temp", colorClass: "is-amber", area: true },
        { key: "cpu_temp_max_c", label: "CPU Peak", colorClass: "is-danger", dashed: true },
        { key: "nvme_temp_c", label: "NVMe SSD", colorClass: "is-green" },
      ],
    },
    {
      title: "Memory Usage (%)",
      minY: 0,
      maxY: 100,
      formatY: (v) => `${v.toFixed(0)}%`,
      series: [
        { key: "host_mem_pct", label: "Host RAM", colorClass: "is-blue", area: true },
        { key: "cgroup_mem_pct", label: "Agent Budget", colorClass: "is-purple" },
      ],
    },
    {
      title: "Bottleneck Queues (%)",
      minY: 0,
      minCeiling: 25,
      formatY: (v) => `${v.toFixed(0)}%`,
      series: [
        { key: "psi_cpu", label: "CPU Queue", colorClass: "is-amber", area: true },
        { key: "psi_io", label: "Disk Queue", colorClass: "is-purple" },
        { key: "psi_mem", label: "RAM Queue", colorClass: "is-danger" },
      ],
    },
    {
      title: "LAN Throughput (KB/s)",
      wide: true,
      minY: 0,
      minCeiling: 50,
      formatY: (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}M` : `${v.toFixed(0)}K`),
      series: [
        { key: "net_tx_kbps", label: "↑ Upload", colorClass: "is-green", area: true },
        { key: "net_rx_kbps", label: "↓ Download", colorClass: "is-blue" },
      ],
    },
  ];

  function _populateMetricsReportInspector(inspector, pt, llmBucket) {
    inspector.classList.add("is-active");
    clearNode(inspector);
    inspector.appendChild(el("span", "metrics-inspector-ts", formatChartFullTime(pt.ts)));
    const cores =
      state.latestMetrics && state.latestMetrics.cpu && Number(state.latestMetrics.cpu.cpu_count) > 0
        ? Number(state.latestMetrics.cpu.cpu_count)
        : 6;
    const cpuPct =
      pt.load_1m !== null && pt.load_1m !== undefined
        ? computeCpuUtilizationPercent(pt.load_1m, cores)
        : null;
    for (const [value, txt, tone] of [
      [cpuPct, `CPU ${cpuPct !== null ? `${cpuPct.toFixed(0)}%` : "—"}`, "has-tone is-tone-cpu"],
      [pt.cpu_temp_c, `Temp ${_fmtMetricsInspectorVal(pt.cpu_temp_c, 1, "°C")}`, "has-tone is-tone-temp"],
      [pt.host_mem_pct, `RAM ${_fmtMetricsInspectorVal(pt.host_mem_pct, 1, "%")}`, "has-tone is-tone-blue"],
    ]) {
      inspector.appendChild(el("span", `metrics-inspector-chip ${tone}${value == null ? " is-detail" : ""}`, txt));
    }
    const quotaChips = llmBucket ? formatLlmQuotaChips(llmBucket, state.metricsLlmOverlayMode) : [];
    inspector.classList.toggle("has-quota-readings", quotaChips.length > 0);
    for (const txt of quotaChips) {
      const qTone = txt.startsWith("Gemini") ? "is-tone-gemini" : txt.startsWith("Codex") ? "is-tone-openai" : txt.startsWith("Claude") ? "is-tone-claude" : "";
      inspector.appendChild(el("span", `metrics-inspector-chip is-llm${qTone ? ` has-tone ${qTone}` : ""}`, txt));
    }
    if (llmBucket && typeof formatLlmInspectorChips === "function") {
      const [activity, models] = formatLlmInspectorChips(llmBucket, "cpu");
      if (activity) inspector.appendChild(el("span", "metrics-inspector-chip is-llm", activity));
      if (models) inspector.appendChild(el("span", "metrics-inspector-chip is-llm is-detail", models));
    }
    for (const [txt, tone] of [
      [`Load ${_fmtMetricsInspectorVal(pt.load_1m, 2)}${pt.load_1m_max != null ? ` (pk ${_fmtMetricsInspectorVal(pt.load_1m_max, 2)})` : ""}`, "has-tone is-tone-blue"],
      [`NVMe ${_fmtMetricsInspectorVal(pt.nvme_temp_c, 1, "°C")}`, "has-tone is-tone-green"],
      [`Budget ${_fmtMetricsInspectorVal(pt.cgroup_mem_pct, 1, "%")}`, "has-tone is-tone-purple"],
      [`CPU Q ${_fmtMetricsInspectorVal(pt.psi_cpu, 1, "%")}`, "has-tone is-tone-amber"],
      [`LAN ↓${_fmtMetricsInspectorVal(pt.net_rx_kbps, 1)} / ↑${_fmtMetricsInspectorVal(pt.net_tx_kbps, 1)} KB/s`, "has-tone is-tone-green"],
    ]) {
      inspector.appendChild(el("span", `metrics-inspector-chip is-detail ${tone}`, txt));
    }
  }

  function buildMetricsReportChartsSection(
    points, windowKey, llmPayload = null, llmError = false, historyResolutionSec = null, bench = null
  ) {
    const validPoints = Array.isArray(points)
      ? points.filter((p) => p && typeof p.ts === "number" && Number.isFinite(p.ts))
      : [];
    if (validPoints.length < 2 || typeof document.createElementNS !== "function") {
      return null;
    }

    const section = el("div", "metrics-charts-section");
    const inspector = el("div", "metrics-chart-inspector mono");
    inspector.setAttribute("aria-live", "polite");
    const defaultInspectorHint =
      "Hover or drag across any graph to inspect exact host & LLM readings at any timestamp";
    inspector.textContent = defaultInspectorHint;
    section.appendChild(inspector);

    const grid = el("div", "metrics-charts-grid");
    const chartControllers = [];
    let alignedLlmBuckets = [];

    const setHoverIndex = (idx) => {
      if (idx === null || idx < 0 || idx >= validPoints.length) {
        inspector.textContent = defaultInspectorHint;
        inspector.classList.remove("is-active", "has-quota-readings");
        for (const ctrl of chartControllers) ctrl.setCrosshair(null);
        return;
      }
      _populateMetricsReportInspector(inspector, validPoints[idx], alignedLlmBuckets[idx] || null);
      for (const ctrl of chartControllers) ctrl.setCrosshair(idx);
    };

    if (typeof buildMetricsLlmChartsSection === "function" && (llmPayload || llmError)) {
      const llmBuilt = buildMetricsLlmChartsSection({
        historyPoints: validPoints,
        historyResolutionSec,
        windowKey,
        llmPayload,
        llmError,
        setHoverIndex,
        chartControllers,
      });
      if (llmBuilt && llmBuilt.container) {
        alignedLlmBuckets = llmBuilt.alignedBuckets || [];
        section.appendChild(llmBuilt.container);
      }
    }
    if (typeof appendMetricsModelBenchmark === "function" && bench) {
      appendMetricsModelBenchmark(section, windowKey, bench.payload, bench.error);
    }

    for (const cfg of METRICS_REPORT_CHART_CONFIGS) {
      grid.appendChild(
        buildMetricsReportChartCard(cfg, validPoints, windowKey, setHoverIndex, chartControllers)
      );
    }

    section.appendChild(grid);
    return section;
  }

  function renderMetricsReport(
    report, historyPayload = null, llmPayload = null, llmError = false, benchmarkPayload = null, benchmarkError = false
  ) {
    if (!els.metricsReportBody) return;
    clearNode(els.metricsReportBody);
    if (els.metricsReportMeta) {
      els.metricsReportMeta.textContent = `${report.window} · ${report.sample_count || 0} samples`;
    }
    if (!report || !report.sample_count) {
      els.metricsReportBody.appendChild(
        el(
          "div",
          "empty-state",
          "No historical metrics recorded for this timeframe yet. Samples are captured every 30 seconds."
        )
      );
      return;
    }

    const fmtNum = (val, digits = 1, suffix = "") =>
      val === null || val === undefined ? "—" : `${Number(val).toFixed(digits)}${suffix}`;

    const kpis = el("div", "metrics-report-kpis");
    const addKpi = (label, value, sub) => {
      const box = el("div", "metrics-report-kpi");
      box.appendChild(el("span", "metrics-report-kpi-label", label));
      box.appendChild(el("span", "metrics-report-kpi-val mono", value));
      box.appendChild(el("span", "metrics-report-kpi-sub mono", sub));
      kpis.appendChild(box);
    };

    const loadStat = report.load_1m || {};
    const memStat = report.host_mem_pct || {};
    const tempStat = report.cpu_temp_c || {};
    const nvmeStat = report.nvme_temp_c || {};
    const swapStat = report.swap_used_mib || {};

    addKpi(
      "CPU Load (1m)",
      `avg ${fmtNum(loadStat.avg, 2)}`,
      `min ${fmtNum(loadStat.min, 2)} · peak ${fmtNum(loadStat.max, 2)}`
    );
    addKpi(
      "Host Memory",
      `avg ${fmtNum(memStat.avg, 1, "%")}`,
      `min ${fmtNum(memStat.min, 1, "%")} · peak ${fmtNum(memStat.max, 1, "%")}`
    );
    addKpi(
      "CPU Temp",
      `avg ${fmtNum(tempStat.avg, 1, "°C")}`,
      `peak ${fmtNum(tempStat.max, 1, "°C")} · ${report.hot_samples_count || 0} samples ≥75°C`
    );
    addKpi(
      "NVMe SSD Temp",
      `avg ${fmtNum(nvmeStat.avg, 1, "°C")}`,
      `min ${fmtNum(nvmeStat.min, 1, "°C")} · peak ${fmtNum(nvmeStat.max, 1, "°C")}`
    );
    addKpi(
      "Peak Bottleneck Queue",
      `CPU ${fmtNum(report.psi_cpu_max, 1, "%")}`,
      `RAM ${fmtNum(report.psi_mem_max, 1, "%")} · Disk ${fmtNum(report.psi_io_max, 1, "%")}`
    );
    addKpi(
      "Swap & Coverage",
      `peak ${fmtNum(swapStat.max, 0, " MiB")}`,
      `${report.first_sample_at ? formatTimestamp(report.first_sample_at) : "—"} → ${report.last_sample_at ? formatTimestamp(report.last_sample_at) : "—"}`
    );
    els.metricsReportBody.appendChild(kpis);

    const historyPoints =
      historyPayload && Array.isArray(historyPayload.points) ? historyPayload.points : [];
    const benchOpt = { payload: benchmarkPayload, error: benchmarkError };
    const chartsSection = buildMetricsReportChartsSection(
      historyPoints, report.window || "24h", llmPayload, llmError, historyPayload?.resolution_sec, benchOpt
    );
    if (chartsSection) {
      els.metricsReportBody.appendChild(chartsSection);
    } else if (typeof appendMetricsModelBenchmark === "function") {
      appendMetricsModelBenchmark(els.metricsReportBody, report.window || "24h", benchmarkPayload, benchmarkError);
    }

    const buckets = Array.isArray(report.buckets) ? report.buckets : [];
    if (buckets.length > 0) {
      const wrap = el("div", "metrics-report-table-wrap");
      const table = el("table", "metrics-report-table mono");
      const thead = el("thead");
      const headRow = el("tr");
      for (const col of [
        "Period",
        "Samples",
        "Load Avg / Peak",
        "RAM Avg / Peak",
        "CPU Temp Avg / Peak",
        "NVMe Peak",
        "CPU Queue Peak",
        "LAN ↓ / ↑ KB/s",
      ]) {
        headRow.appendChild(el("th", "", col));
      }
      thead.appendChild(headRow);
      table.appendChild(thead);

      const tbody = el("tbody");
      for (const b of buckets) {
        const tr = el("tr");
        tr.appendChild(el("td", "", b.period_label || "—"));
        tr.appendChild(el("td", "", String(b.sample_count || 0)));
        tr.appendChild(el("td", "", `${fmtNum(b.load_1m_avg, 2)} / ${fmtNum(b.load_1m_max, 2)}`));
        tr.appendChild(
          el("td", "", `${fmtNum(b.host_mem_avg, 1, "%")} / ${fmtNum(b.host_mem_max, 1, "%")}`)
        );
        tr.appendChild(
          el("td", "", `${fmtNum(b.cpu_temp_avg, 1, "°C")} / ${fmtNum(b.cpu_temp_max, 1, "°C")}`)
        );
        tr.appendChild(el("td", "", fmtNum(b.nvme_temp_max, 1, "°C")));
        tr.appendChild(el("td", "", fmtNum(b.psi_cpu_max, 1, "%")));
        tr.appendChild(el("td", "", `${fmtNum(b.net_rx_avg, 1)} / ${fmtNum(b.net_tx_avg, 1)}`));
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      els.metricsReportBody.appendChild(wrap);
    }
  }

