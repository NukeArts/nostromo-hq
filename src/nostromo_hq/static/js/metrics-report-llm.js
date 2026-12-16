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

  async function reconcileLlmReportHistory(windowKey, historyData, llmData) {
    const gridsDiffer = (history, llm) =>
      history?.resolution_sec != null && llm?.resolution_sec != null &&
      history.resolution_sec !== llm.resolution_sec;
    if (!gridsDiffer(historyData, llmData)) return [historyData, llmData];

    // A health sample may land between the two parallel requests.
    const read = async (endpoint) => {
      try {
        const response = await fetch(`/api/metrics/${endpoint}?window=${encodeURIComponent(windowKey)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        });
        return response.ok ? await response.json() : null;
      } catch (_err) {
        return null;
      }
    };
    const [history, llm] = await Promise.all([read("history"), read("llm-correlation")]);
    return history && llm && !gridsDiffer(history, llm) ? [history, llm] : [historyData, null];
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

  function _buildLlmActivityChartCard({
    historyPoints,
    alignedBuckets,
    historyResolutionSec,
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
    const quota = _llmQuotaMode(overlayMode);
    if (quota) card.classList.add("is-quota-overlay");
    const overlayLabel = quota ? `${quota.label} %` : overlayMode === "temp" ? "CPU Temp °C" : "CPU %";

    card.appendChild(
      _buildLlmActivityHeader({
        overlayMode,
        quota,
        overlayLabel,
        metricMode,
        onToggleMetric,
        onToggleOverlay,
      })
    );

    const geometry = _computeLlmChartGeometry(
      historyPoints,
      alignedBuckets,
      metricMode,
      LLM_ACTIVITY_H,
      LLM_PAD_T
    );
    const { plotW, plotH, xFor, maxBarVal } = geometry;
    const { overlayVals, rMin, rMax, yRightFor } = _resolveLlmRightAxisScale(
      historyPoints,
      overlayMode,
      quota,
      plotH
    );

    const svg = _createLlmChartSvg(
      LLM_ACTIVITY_H,
      `LLM ${metricMode} and ${overlayLabel} over ${windowKey}`
    );

    const leftMax = _appendLlmGridAndLeftAxis(svg, maxBarVal, metricMode, plotW, plotH, LLM_PAD_T);
    _appendLlmRightAxisAndGuard(svg, { overlayMode, rMin, rMax, plotW, plotH, yRightFor });
    _appendLlmStackedBars(svg, {
      alignedBuckets,
      seriesList: LLM_PROVIDER_SERIES,
      getSeriesValue: (bucket, prov, mode) =>
        _llmBucketMetricValue(bucket?.by_provider?.[prov.key], mode),
      getBarClass: (prov) => prov.cls,
      geometry,
      leftMax,
      metricMode,
    });

    const hasGapBefore = (idx) =>
      idx > 0 &&
      historyResolutionSec > 0 &&
      historyPoints[idx].bucket_start_ts - historyPoints[idx - 1].bucket_start_ts >
        historyResolutionSec;
    const quotaTimestamps = historyPoints.map((pt) => pt.bucket_start_ts);
    const quotaOverlay = quota
      ? buildLlmQuotaOverlay(
          svg,
          alignedBuckets,
          quota,
          xFor,
          yRightFor,
          hasGapBefore,
          quotaTimestamps
        )
      : null;

    _appendLlmOverlayCurve(svg, overlayVals, overlayMode, xFor, yRightFor);
    _appendLlmXAxisTicks(svg, historyPoints, windowKey, xFor, LLM_ACTIVITY_H);
    _wireLlmCrosshair(svg, geometry, setHoverIndex, registerController, () =>
      quotaOverlay
        ? quotaOverlay.addHoverDots()
        : _addLlmHostHoverDot(svg, overlayMode, overlayVals, xFor, yRightFor)
    );

    card.appendChild(svg);
    if (quotaOverlay && !quotaOverlay.hasData) {
      const period = quota.field === "weekly" ? "weekly" : "5h";
      card.appendChild(
        el("div", "metrics-llm-empty-note", `No ${period} quota snapshots recorded in this window yet`)
      );
    } else if (totalTurns === 0) {
      card.appendChild(el("div", "metrics-llm-empty-note", "No Cloud LLM activity in this window"));
    }
    return card;
  }

  function _addLlmHostHoverDot(svg, mode, values, xFor, yFor) {
    const dot = document.createElementNS(SVG_NS, "circle");
    dot.setAttribute("r", "3.5");
    dot.setAttribute("class", `metrics-llm-hover-dot ${mode === "temp" ? "is-temp" : "is-cpu"} hidden`);
    svg.appendChild(dot);
    return (idx) => {
      const value = values[idx];
      if (Number.isFinite(value)) {
        dot.setAttribute("cx", xFor(idx).toFixed(1));
        dot.setAttribute("cy", yFor(value).toFixed(1));
        dot.classList.remove("hidden");
      } else {
        dot.classList.add("hidden");
      }
    };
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

    const modelColorClass = _buildLlmModelColorMap(modelsSummary);
    const geometry = _computeLlmChartGeometry(
      historyPoints,
      alignedBuckets,
      metricMode,
      LLM_MODELS_H,
      10
    );
    const { padT, plotW, plotH, xFor, maxBarVal } = geometry;
    const svg = _createLlmChartSvg(LLM_MODELS_H, `Active models timeline over ${windowKey}`);

    const leftMax = _appendLlmGridAndLeftAxis(svg, maxBarVal, metricMode, plotW, plotH, padT);
    _appendLlmStackedBars(svg, {
      alignedBuckets,
      seriesList: modelsSummary.map((m) => m.model),
      getSeriesValue: (bucket, mName, mode) =>
        _llmBucketMetricValue(bucket?.by_model?.[mName], mode),
      getBarClass: (mName) => modelColorClass.get(mName) || "is-model-other",
      geometry,
      leftMax,
      metricMode,
    });
    _appendLlmXAxisTicks(svg, historyPoints, windowKey, xFor, LLM_MODELS_H);
    _wireLlmCrosshair(svg, geometry, setHoverIndex, registerController);

    card.appendChild(svg);
    card.appendChild(_buildLlmModelChips(modelsSummary, modelColorClass));
    return card;
  }

  function formatLlmInspectorChips(llmBucket, overlayMode = state.metricsLlmOverlayMode) {
    if (!llmBucket) return [];
    const quotaChips = formatLlmQuotaChips(llmBucket, overlayMode);
    const turns = Number(llmBucket.turns || 0);
    if (turns <= 0) {
      return [...quotaChips, "LLM idle"];
    }
    const chips = [...quotaChips, `LLM ${turns}t · ${_formatLlmCompactCount(llmBucket.total_tokens)} tok`];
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
      const overlayMode = state.metricsLlmOverlayMode || "cpu";

      const onToggleMetric = (nextMode) => {
        if (state.metricsLlmMetricMode === nextMode) return;
        state.metricsLlmMetricMode = nextMode;
        renderInner();
      };
      const onToggleOverlay = (nextMode) => {
        if (state.metricsLlmOverlayMode === nextMode) return;
        state.metricsLlmOverlayMode = nextMode;
        renderInner();
        setHoverIndex(null);
        container.querySelector?.(`[data-llm-overlay="${nextMode}"]`)?.focus();
      };

      container.appendChild(
        _buildLlmActivityChartCard({
          historyPoints,
          alignedBuckets,
          historyResolutionSec,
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
