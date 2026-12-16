  /* Correlated LLM Usage & Active Models Graphs for Health History Report (TKT-0306) */

  const LLM_CHART_W = 640;
  const LLM_ACTIVITY_H = 165;
  const LLM_MODELS_H = 135;
  const LLM_PAD_L = 44;
  const LLM_PAD_R = 42;
  const LLM_PAD_T = 12;
  const LLM_PAD_B = 22;

  const LLM_PROVIDER_SERIES = [
    { key: "gemini", label: "Gemini", cls: "is-gemini" },
    { key: "openai", label: "OpenAI Codex", cls: "is-openai" },
    { key: "claude", label: "Claude", cls: "is-claude" },
    { key: "other", label: "Other", cls: "is-other", optional: true },
  ];

  function _formatLlmCompactCount(num) {
    const val = Number(num || 0);
    if (!Number.isFinite(val) || val <= 0) return "0";
    if (val >= 1e9) return `${(val / 1e9).toFixed(1)}B`;
    if (val >= 1e6) return `${(val / 1e6).toFixed(1)}M`;
    if (val >= 1e3) return `${(val / 1e3).toFixed(val >= 1e4 ? 0 : 1)}K`;
    return String(Math.round(val));
  }

  function _formatLlmProviderName(providerKey) {
    if (providerKey === "gemini") return "Gemini";
    if (providerKey === "openai") return "OpenAI Codex";
    if (providerKey === "claude") return "Claude";
    return "Other";
  }

  function _resolveLlmCpuPct(point) {
    if (!point || point.load_1m === null || point.load_1m === undefined) {
      return null;
    }
    const cores =
      state.latestMetrics &&
      state.latestMetrics.cpu &&
      Number.isFinite(Number(state.latestMetrics.cpu.cpu_count)) &&
      Number(state.latestMetrics.cpu.cpu_count) > 0
        ? Number(state.latestMetrics.cpu.cpu_count)
        : 6;
    return computeCpuUtilizationPercent(point.load_1m, cores);
  }

  function _resolveLlmTempC(point) {
    if (!point || point.cpu_temp_c === null || point.cpu_temp_c === undefined) {
      return null;
    }
    const v = Number(point.cpu_temp_c);
    return Number.isFinite(v) ? v : null;
  }

  function _emptyLlmBucket(ts) {
    return {
      ts,
      turns: 0,
      total_tokens: 0,
      output_tokens: 0,
      by_provider: {
        gemini: { turns: 0, total_tokens: 0, output_tokens: 0 },
        claude: { turns: 0, total_tokens: 0, output_tokens: 0 },
        openai: { turns: 0, total_tokens: 0, output_tokens: 0 },
      },
      by_model: {},
    };
  }

  function alignLlmBucketsToHistory(historyPoints, llmPayload, historyResolutionSec) {
    if (!Array.isArray(historyPoints) || historyPoints.length === 0) {
      return [];
    }
    if (!Array.isArray(llmPayload?.buckets) ||
        (historyResolutionSec != null && historyResolutionSec !== llmPayload.resolution_sec)) {
      return historyPoints.map((pt) => _emptyLlmBucket(pt.ts));
    }
    const bucketKey = (point) => point.bucket_start_ts == null
      ? `ts:${point.ts}`
      : `bucket:${point.bucket_start_ts}`;
    const bucketsByKey = new Map(
      llmPayload.buckets.filter((bucket) => Number.isFinite(bucket?.ts))
        .map((bucket) => [bucketKey(bucket), bucket])
    );
    return historyPoints.map((pt) => {
      const bucket = bucketsByKey.get(bucketKey(pt));
      return bucket ? { ...bucket, ts: pt.ts } : _emptyLlmBucket(pt.ts);
    });
  }

  function _buildSmoothOverlayPath(coords) {
    const segments = [];
    let current = [];
    for (const pt of coords) {
      if (!pt) {
        if (current.length > 0) {
          segments.push(current);
          current = [];
        }
      } else {
        current.push(pt);
      }
    }
    if (current.length > 0) {
      segments.push(current);
    }

    const parts = [];
    for (const seg of segments) {
      if (seg.length === 1) {
        const [x, y] = seg[0];
        parts.push(`M${(x - 0.5).toFixed(1)},${y.toFixed(1)} L${(x + 0.5).toFixed(1)},${y.toFixed(1)}`);
        continue;
      }
      parts.push(`M${seg[0][0].toFixed(1)},${seg[0][1].toFixed(1)}`);
      if (seg.length === 2) {
        parts.push(`L${seg[1][0].toFixed(1)},${seg[1][1].toFixed(1)}`);
        continue;
      }
      for (let i = 1; i < seg.length - 1; i += 1) {
        const xc = (seg[i][0] + seg[i + 1][0]) / 2;
        const yc = (seg[i][1] + seg[i + 1][1]) / 2;
        parts.push(
          `Q${seg[i][0].toFixed(1)},${seg[i][1].toFixed(1)} ${xc.toFixed(1)},${yc.toFixed(1)}`
        );
      }
      const last = seg[seg.length - 1];
      parts.push(`L${last[0].toFixed(1)},${last[1].toFixed(1)}`);
    }
    return parts.join(" ");
  }

  function _llmBucketMetricValue(stats, metricMode) {
    if (!stats) return 0;
    const raw = metricMode === "turns" ? stats.turns : stats.total_tokens;
    const num = Number(raw || 0);
    return Number.isFinite(num) && num > 0 ? num : 0;
  }

  function _appendLlmXAxisTicks(svg, historyPoints, windowKey, xFor, H) {
    const n = historyPoints.length;
    if (n === 0) return;
    const midIdx = Math.floor((n - 1) / 2);
    const ticks =
      n === 1
        ? [{ idx: 0, anchor: "middle" }]
        : [
            { idx: 0, anchor: "start" },
            { idx: midIdx, anchor: "middle" },
            { idx: n - 1, anchor: "end" },
          ];
    for (const tk of ticks) {
      const t = document.createElementNS(SVG_NS, "text");
      t.setAttribute("x", xFor(tk.idx).toFixed(1));
      t.setAttribute("y", String(H - 5));
      t.setAttribute("text-anchor", tk.anchor);
      t.setAttribute("class", "metrics-chart-axis-text");
      t.textContent = formatChartAxisTime(historyPoints[tk.idx].ts, windowKey);
      svg.appendChild(t);
    }
  }

  function _appendLlmGridAndLeftAxis(svg, leftMax, metricMode, plotW, plotH, padT) {
    const safeMax = leftMax > 0 ? leftMax : metricMode === "turns" ? 4 : 1000;
    for (let step = 0; step <= 2; step += 1) {
      const frac = step / 2;
      const y = padT + plotH - frac * plotH;
      const gl = document.createElementNS(SVG_NS, "line");
      gl.setAttribute("x1", String(LLM_PAD_L));
      gl.setAttribute("x2", String(LLM_PAD_L + plotW));
      gl.setAttribute("y1", y.toFixed(1));
      gl.setAttribute("y2", y.toFixed(1));
      gl.setAttribute("class", "metrics-chart-gridline");
      svg.appendChild(gl);

      const labelVal = safeMax * frac;
      const txt = document.createElementNS(SVG_NS, "text");
      txt.setAttribute("x", String(LLM_PAD_L - 5));
      txt.setAttribute("y", (y + 3).toFixed(1));
      txt.setAttribute("text-anchor", "end");
      txt.setAttribute("class", "metrics-chart-axis-text");
      txt.textContent =
        metricMode === "turns"
          ? String(Math.round(labelVal))
          : _formatLlmCompactCount(labelVal);
      svg.appendChild(txt);
    }
    return safeMax;
  }

  function _wireLlmPointerOverlay(svg, n, plotW, plotH, padT, setHoverIndex) {
    const overlay = document.createElementNS(SVG_NS, "rect");
    overlay.setAttribute("x", String(LLM_PAD_L));
    overlay.setAttribute("y", String(padT));
    overlay.setAttribute("width", String(plotW));
    overlay.setAttribute("height", String(plotH));
    overlay.setAttribute("class", "metrics-chart-overlay");
    svg.appendChild(overlay);

    const resolveIdx = (evt) => {
      if (!evt || typeof svg.getBoundingClientRect !== "function" || n <= 0) return null;
      const rect = svg.getBoundingClientRect();
      if (!rect || rect.width <= 0) return null;
      const relX = ((evt.clientX - rect.left) / rect.width) * LLM_CHART_W;
      const ratio = Math.min(Math.max((relX - LLM_PAD_L) / plotW, 0), 0.999999);
      return Math.max(0, Math.min(n - 1, Math.floor(ratio * n)));
    };

    if (typeof overlay.addEventListener === "function") {
      overlay.addEventListener("pointermove", (evt) => setHoverIndex(resolveIdx(evt)));
      overlay.addEventListener("pointerdown", (evt) => setHoverIndex(resolveIdx(evt)));
      overlay.addEventListener("pointerleave", () => setHoverIndex(null));
    }
  }

  function _buildLlmSegmentedSwitch({ ariaLabel, dataAttr, options, activeMode, onSelect }) {
    const group = el("div", "metrics-llm-switch");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", ariaLabel);
    for (const [mode, label] of options) {
      const btn = el(
        "button",
        `metrics-llm-switch-btn${activeMode === mode ? " is-active" : ""}`,
        label
      );
      btn.type = "button";
      btn.setAttribute(dataAttr, mode);
      btn.setAttribute("aria-pressed", String(activeMode === mode));
      if (typeof btn.addEventListener === "function") {
        btn.addEventListener("click", () => onSelect(mode));
      }
      group.appendChild(btn);
    }
    return group;
  }

  function _computeLlmChartGeometry(
    historyPoints,
    alignedBuckets,
    metricMode,
    chartHeight,
    padTop
  ) {
    const n = historyPoints.length;
    const plotW = LLM_CHART_W - LLM_PAD_L - LLM_PAD_R;
    const plotH = chartHeight - padTop - LLM_PAD_B;
    const slotW = plotW / Math.max(1, n);
    const barW = Math.max(2.5, Math.min(18, slotW * 0.72));
    const xFor = (i) => LLM_PAD_L + (i + 0.5) * slotW;

    let maxBarVal = 0;
    for (const b of alignedBuckets) {
      const v = _llmBucketMetricValue(b, metricMode);
      if (v > maxBarVal) maxBarVal = v;
    }

    return { n, padT: padTop, plotW, plotH, slotW, barW, xFor, maxBarVal };
  }

  function _appendLlmStackedBars(
    svg,
    { alignedBuckets, seriesList, getSeriesValue, getBarClass, geometry, leftMax, metricMode }
  ) {
    if (geometry.maxBarVal <= 0) return;
    const { n, padT, plotH, barW, xFor } = geometry;
    const baseBottom = padT + plotH;
    for (let i = 0; i < n; i += 1) {
      const bucket = alignedBuckets[i];
      let curTop = baseBottom;
      for (const item of seriesList) {
        const val = getSeriesValue(bucket, item, metricMode);
        if (val <= 0) continue;
        const h = Math.max(1.5, (val / leftMax) * plotH);
        const y = Math.max(padT, curTop - h);
        const rectH = Math.max(0.5, curTop - y);
        const rect = document.createElementNS(SVG_NS, "rect");
        rect.setAttribute("x", (xFor(i) - barW / 2).toFixed(1));
        rect.setAttribute("y", y.toFixed(1));
        rect.setAttribute("width", barW.toFixed(1));
        rect.setAttribute("height", rectH.toFixed(1));
        rect.setAttribute("rx", "1");
        rect.setAttribute("class", `metrics-llm-bar ${getBarClass(item)}`);
        svg.appendChild(rect);
        curTop = y;
      }
    }
  }

  function _appendLlmRightAxisAndGuard(
    svg,
    { overlayMode, rMin, rMax, plotW, plotH, yRightFor }
  ) {
    // Right Y-axis ticks (CPU % or Temp °C)
    for (let step = 0; step <= 2; step += 1) {
      const frac = step / 2;
      const y = LLM_PAD_T + plotH - frac * plotH;
      const rVal = rMin + (rMax - rMin) * frac;
      const txt = document.createElementNS(SVG_NS, "text");
      txt.setAttribute("x", String(LLM_PAD_L + plotW + 5));
      txt.setAttribute("y", (y + 3).toFixed(1));
      txt.setAttribute("text-anchor", "start");
      txt.setAttribute("class", "metrics-chart-axis-text");
      txt.textContent = overlayMode === "temp" ? `${rVal.toFixed(0)}°` : `${rVal.toFixed(0)}%`;
      svg.appendChild(txt);
    }

    // 75°C thermal guard reference line in Temp mode
    if (overlayMode === "temp" && 75 >= rMin && 75 <= rMax) {
      const ry = yRightFor(75);
      const rl = document.createElementNS(SVG_NS, "line");
      rl.setAttribute("x1", String(LLM_PAD_L));
      rl.setAttribute("x2", String(LLM_PAD_L + plotW));
      rl.setAttribute("y1", ry.toFixed(1));
      rl.setAttribute("y2", ry.toFixed(1));
      rl.setAttribute("class", "metrics-chart-refline is-danger");
      svg.appendChild(rl);

      const rt = document.createElementNS(SVG_NS, "text");
      rt.setAttribute("x", String(LLM_PAD_L + plotW - 3));
      rt.setAttribute("y", (ry - 3).toFixed(1));
      rt.setAttribute("text-anchor", "end");
      rt.setAttribute("class", "metrics-chart-ref-label is-danger");
      rt.textContent = "75°C guard";
      svg.appendChild(rt);
    }
  }

  function _buildLlmModelChips(modelsSummary, modelColorClass) {
    const chips = el("div", "metrics-llm-model-chips");
    for (const m of modelsSummary) {
      const chip = el("div", "metrics-llm-model-chip mono");
      chip.tabIndex = 0;
      const colorCls = modelColorClass.get(m.model) || "is-model-other";
      chip.appendChild(el("span", `metrics-llm-swatch ${colorCls}`));
      chip.appendChild(el("span", "metrics-llm-model-name", m.model));
      chip.appendChild(
        el(
          "span",
          "metrics-llm-model-stat",
          `· ${Number(m.share_pct || 0).toFixed(1)}% · ${m.turns}t`
        )
      );
      const tipText = [
        `${m.model} (${_formatLlmProviderName(m.provider)})`,
        `Share: ${Number(m.share_pct || 0).toFixed(1)}% · Turns: ${m.turns}`,
        `Total: ${_formatLlmCompactCount(m.total_tokens)} tok · Output: ${_formatLlmCompactCount(m.output_tokens)} tok`,
      ].join("\n");
      setCustomTooltip(
        chip,
        tipText,
        `${m.model}, ${Number(m.share_pct || 0).toFixed(1)} percent, ${m.turns} turns`
      );
      chips.appendChild(chip);
    }
    return chips;
  }

  function _buildLlmActivityHeader(metricMode, overlayMode, onToggleMetric, onToggleOverlay) {
    const header = el("div", "metrics-llm-header");
    const metaGroup = el("div", "metrics-llm-header-meta");
    metaGroup.appendChild(el("span", "metrics-chart-title", "LLM Activity vs. Local Spikes"));

    const legend = el("div", "metrics-llm-legend");
    for (const prov of LLM_PROVIDER_SERIES) {
      if (prov.optional) continue;
      const item = el("span", "metrics-llm-legend-item");
      item.appendChild(el("span", `metrics-llm-swatch ${prov.cls}`));
      item.appendChild(el("span", "", prov.label));
      legend.appendChild(item);
    }
    const overlayItem = el("span", "metrics-llm-legend-item");
    overlayItem.appendChild(
      el("span", `metrics-llm-line-key ${overlayMode === "temp" ? "is-temp" : "is-cpu"}`)
    );
    overlayItem.appendChild(el("span", "", overlayMode === "temp" ? "CPU Temp °C" : "CPU %"));
    legend.appendChild(overlayItem);
    metaGroup.appendChild(legend);
    header.appendChild(metaGroup);

    const controls = el("div", "metrics-llm-controls");
    controls.appendChild(
      _buildLlmSegmentedSwitch({
        ariaLabel: "LLM bar metric",
        dataAttr: "data-llm-metric",
        options: [
          ["tokens", "Tokens"],
          ["turns", "Turns"],
        ],
        activeMode: metricMode,
        onSelect: onToggleMetric,
      })
    );
    controls.appendChild(
      _buildLlmSegmentedSwitch({
        ariaLabel: "Host spike overlay metric",
        dataAttr: "data-llm-overlay",
        options: [
          ["cpu", "CPU %"],
          ["temp", "Temp °C"],
        ],
        activeMode: overlayMode,
        onSelect: onToggleOverlay,
      })
    );
    header.appendChild(controls);
    return header;
  }

  function _computeLlmOverlayScale(historyPoints, overlayMode, plotH) {
    const overlayVals = historyPoints.map((pt) =>
      overlayMode === "temp" ? _resolveLlmTempC(pt) : _resolveLlmCpuPct(pt)
    );
    const finiteOverlay = overlayVals.filter((v) => v !== null);
    let rMin = overlayMode === "temp" ? 30 : 0;
    let rMax = overlayMode === "temp" ? 85 : 100;
    if (overlayMode === "temp" && finiteOverlay.length > 0) {
      rMin = Math.min(30, Math.floor(Math.min(...finiteOverlay) - 5));
      rMax = Math.max(85, Math.ceil(Math.max(...finiteOverlay) + 5));
    }
    const yRightFor = (val) => {
      const clamped = Math.min(Math.max(val, rMin), rMax);
      return LLM_PAD_T + plotH - ((clamped - rMin) / Math.max(1, rMax - rMin)) * plotH;
    };
    return { overlayVals, rMin, rMax, yRightFor };
  }

  function _wireLlmCrosshairAndPointer(
    svg,
    { geometry, setHoverIndex, registerController, hoverDotConfig = null }
  ) {
    const { n, padT, plotW, plotH, xFor } = geometry;
    const crosshair = document.createElementNS(SVG_NS, "line");
    crosshair.setAttribute("y1", String(padT));
    crosshair.setAttribute("y2", String(padT + plotH));
    crosshair.setAttribute("class", "metrics-chart-crosshair hidden");
    svg.appendChild(crosshair);

    let hoverDot = null;
    if (hoverDotConfig) {
      hoverDot = document.createElementNS(SVG_NS, "circle");
      hoverDot.setAttribute("r", "3.5");
      hoverDot.setAttribute("class", `metrics-llm-hover-dot ${hoverDotConfig.overlayCls} hidden`);
      svg.appendChild(hoverDot);
    }

    _wireLlmPointerOverlay(svg, n, plotW, plotH, padT, setHoverIndex);
    registerController({
      setCrosshair(idx) {
        if (idx === null || idx < 0 || idx >= n) {
          crosshair.classList.add("hidden");
          if (hoverDot) hoverDot.classList.add("hidden");
          return;
        }
        const cx = xFor(idx);
        crosshair.setAttribute("x1", cx.toFixed(1));
        crosshair.setAttribute("x2", cx.toFixed(1));
        crosshair.classList.remove("hidden");
        if (hoverDot) {
          const v = hoverDotConfig.overlayVals[idx];
          if (v !== null && Number.isFinite(v)) {
            hoverDot.setAttribute("cx", cx.toFixed(1));
            hoverDot.setAttribute("cy", hoverDotConfig.yRightFor(v).toFixed(1));
            hoverDot.classList.remove("hidden");
          } else {
            hoverDot.classList.add("hidden");
          }
        }
      },
    });
  }

  function _buildLlmActivityChartCard({
    historyPoints,
    alignedBuckets,
    windowKey,
    metricMode,
    overlayMode,
    totalTurns,
    onToggleMetric,
    onToggleOverlay,
    setHoverIndex,
    registerController,
  }) {
    const card = el("div", "metrics-llm-card");
    card.id = "metrics-llm-activity-card";
    card.appendChild(
      _buildLlmActivityHeader(metricMode, overlayMode, onToggleMetric, onToggleOverlay)
    );

    const geometry = _computeLlmChartGeometry(
      historyPoints,
      alignedBuckets,
      metricMode,
      LLM_ACTIVITY_H,
      LLM_PAD_T
    );
    const { plotW, plotH, xFor, maxBarVal } = geometry;
    const { overlayVals, rMin, rMax, yRightFor } = _computeLlmOverlayScale(
      historyPoints,
      overlayMode,
      plotH
    );

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "metrics-llm-svg");
    svg.setAttribute("viewBox", `0 0 ${LLM_CHART_W} ${LLM_ACTIVITY_H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute(
      "aria-label",
      `LLM ${metricMode} vs local ${overlayMode === "temp" ? "CPU temperature" : "CPU utilization"} over ${windowKey}`
    );

    const leftMax = _appendLlmGridAndLeftAxis(svg, maxBarVal, metricMode, plotW, plotH, LLM_PAD_T);
    _appendLlmRightAxisAndGuard(svg, { overlayMode, rMin, rMax, plotW, plotH, yRightFor });
    _appendLlmStackedBars(svg, {
      alignedBuckets,
      seriesList: LLM_PROVIDER_SERIES,
      getSeriesValue: (bucket, prov, mode) =>
        _llmBucketMetricValue(bucket && bucket.by_provider && bucket.by_provider[prov.key], mode),
      getBarClass: (prov) => prov.cls,
      geometry,
      leftMax,
      metricMode,
    });

    const overlayCls = overlayMode === "temp" ? "is-temp" : "is-cpu";
    const coords = overlayVals.map((val, i) => (val === null ? null : [xFor(i), yRightFor(val)]));
    const pathD = _buildSmoothOverlayPath(coords);
    if (pathD) {
      const linePath = document.createElementNS(SVG_NS, "path");
      linePath.setAttribute("d", pathD);
      linePath.setAttribute("class", `metrics-llm-overlay-line ${overlayCls}`);
      svg.appendChild(linePath);
    }

    _appendLlmXAxisTicks(svg, historyPoints, windowKey, xFor, LLM_ACTIVITY_H);
    _wireLlmCrosshairAndPointer(svg, {
      geometry,
      setHoverIndex,
      registerController,
      hoverDotConfig: { overlayCls, overlayVals, yRightFor },
    });

    card.appendChild(svg);
    if (totalTurns === 0) {
      card.appendChild(el("div", "metrics-llm-empty-note", "No Cloud LLM activity in this window"));
    }
    return card;
  }

  function _buildLlmModelsTimelineCard({
    historyPoints,
    alignedBuckets,
    modelsSummary,
    windowKey,
    metricMode,
    totalTurns,
    totalTokens,
    setHoverIndex,
    registerController,
  }) {
    const card = el("div", "metrics-llm-card");
    card.id = "metrics-llm-models-card";

    const header = el("div", "metrics-llm-header");
    header.appendChild(el("span", "metrics-chart-title", "Active Models Timeline"));
    header.appendChild(
      el(
        "span",
        "metrics-llm-summary-meta mono",
        totalTurns > 0
          ? `${totalTurns} ${totalTurns === 1 ? "turn" : "turns"} · ${_formatLlmCompactCount(totalTokens)} tok`
          : "0 turns"
      )
    );
    card.appendChild(header);

    if (totalTurns === 0 || !Array.isArray(modelsSummary) || modelsSummary.length === 0) {
      card.appendChild(
        el("div", "metrics-llm-empty-note", "No active models recorded in this window.")
      );
      return card;
    }

    const modelColorClass = new Map();
    let paletteIdx = 1;
    for (const m of modelsSummary) {
      if (m.is_other || m.model === "Other") {
        modelColorClass.set(m.model, "is-model-other");
      } else {
        modelColorClass.set(m.model, `is-model-${Math.min(5, paletteIdx)}`);
        paletteIdx += 1;
      }
    }

    const padT = 10;
    const geometry = _computeLlmChartGeometry(
      historyPoints,
      alignedBuckets,
      metricMode,
      LLM_MODELS_H,
      padT
    );
    const { plotW, plotH, xFor, maxBarVal } = geometry;

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "metrics-llm-svg");
    svg.setAttribute("viewBox", `0 0 ${LLM_CHART_W} ${LLM_MODELS_H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `Active models timeline over ${windowKey}`);

    const leftMax = _appendLlmGridAndLeftAxis(svg, maxBarVal, metricMode, plotW, plotH, padT);
    _appendLlmStackedBars(svg, {
      alignedBuckets,
      seriesList: modelsSummary.map((m) => m.model),
      getSeriesValue: (bucket, mName, mode) =>
        _llmBucketMetricValue(bucket && bucket.by_model && bucket.by_model[mName], mode),
      getBarClass: (mName) => modelColorClass.get(mName) || "is-model-other",
      geometry,
      leftMax,
      metricMode,
    });

    _appendLlmXAxisTicks(svg, historyPoints, windowKey, xFor, LLM_MODELS_H);
    _wireLlmCrosshairAndPointer(svg, { geometry, setHoverIndex, registerController });

    card.appendChild(svg);
    card.appendChild(_buildLlmModelChips(modelsSummary, modelColorClass));
    return card;
  }

  function formatLlmInspectorChips(llmBucket) {
    if (!llmBucket) return [];
    const turns = Number(llmBucket.turns || 0);
    if (turns <= 0) {
      return ["LLM idle"];
    }
    const chips = [`LLM ${turns}t · ${_formatLlmCompactCount(llmBucket.total_tokens)} tok`];
    const byModel = llmBucket.by_model || {};
    const activeModels = Object.entries(byModel)
      .filter(([, stats]) => stats && Number(stats.turns || 0) > 0)
      .sort(
        (a, b) =>
          Number(b[1].total_tokens || 0) - Number(a[1].total_tokens || 0) ||
          Number(b[1].turns || 0) - Number(a[1].turns || 0)
      )
      .map(([name]) => (name.length > 22 ? `${name.slice(0, 20)}…` : name));
    if (activeModels.length > 0) {
      const preview =
        activeModels.length > 2
          ? `${activeModels.slice(0, 2).join(", ")} +${activeModels.length - 2}`
          : activeModels.join(", ");
      chips.push(`Models ${preview}`);
    }
    return chips;
  }

  function buildMetricsLlmChartsSection({
    historyPoints,
    historyResolutionSec,
    windowKey,
    llmPayload,
    llmError,
    setHoverIndex,
    chartControllers,
    sectionId = "metrics-llm-section",
  }) {
    const container = el("div", "metrics-llm-section");
    if (sectionId) container.id = sectionId;

    if (llmError && !llmPayload) {
      container.appendChild(
        el(
          "div",
          "metrics-llm-notice",
          "Cloud LLM correlation data could not be loaded for this window. Host metrics remain available below."
        )
      );
      return { container, alignedBuckets: [] };
    }

    const alignedBuckets = alignLlmBucketsToHistory(historyPoints, llmPayload, historyResolutionSec);
    const modelsSummary =
      llmPayload && Array.isArray(llmPayload.models) ? llmPayload.models : [];
    const totalTurns = llmPayload ? Number(llmPayload.total_turns || 0) : 0;
    const totalTokens = llmPayload ? Number(llmPayload.total_tokens || 0) : 0;

    let llmControllers = [];
    const registerLlmController = (ctrl) => {
      llmControllers.push(ctrl);
      chartControllers.push(ctrl);
    };

    const renderInner = () => {
      // Remove previous LLM controllers from shared chartControllers before re-rendering
      if (llmControllers.length > 0) {
        for (const prev of llmControllers) {
          const pos = chartControllers.indexOf(prev);
          if (pos !== -1) chartControllers.splice(pos, 1);
        }
        llmControllers = [];
      }
      clearNode(container);

      const metricMode = state.metricsLlmMetricMode === "turns" ? "turns" : "tokens";
      const overlayMode = state.metricsLlmOverlayMode === "temp" ? "temp" : "cpu";

      const onToggleMetric = (nextMode) => {
        if (state.metricsLlmMetricMode === nextMode) return;
        state.metricsLlmMetricMode = nextMode;
        renderInner();
      };
      const onToggleOverlay = (nextMode) => {
        if (state.metricsLlmOverlayMode === nextMode) return;
        state.metricsLlmOverlayMode = nextMode;
        renderInner();
      };

      container.appendChild(
        _buildLlmActivityChartCard({
          historyPoints,
          alignedBuckets,
          windowKey,
          metricMode,
          overlayMode,
          totalTurns,
          onToggleMetric,
          onToggleOverlay,
          setHoverIndex,
          registerController: registerLlmController,
        })
      );
      container.appendChild(
        _buildLlmModelsTimelineCard({
          historyPoints,
          alignedBuckets,
          modelsSummary,
          windowKey,
          metricMode,
          totalTurns,
          totalTokens,
          setHoverIndex,
          registerController: registerLlmController,
        })
      );
    };

    renderInner();
    return { container, alignedBuckets };
  }
