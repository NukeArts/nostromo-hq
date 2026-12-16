  /* Shared SVG & control helpers for LLM activity and active-models charts (TKT-0344). */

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

  function _computeLlmChartGeometry(historyPoints, alignedBuckets, metricMode, chartHeight, padTop) {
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
      for (const series of seriesList) {
        const val = getSeriesValue(bucket, series, metricMode);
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
        rect.setAttribute("class", `metrics-llm-bar ${getBarClass(series)}`);
        svg.appendChild(rect);
        curTop = y;
      }
    }
  }

  function _appendLlmRightAxisAndGuard(svg, { overlayMode, rMin, rMax, plotW, plotH, yRightFor }) {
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

  function _buildLlmActivityHeader({
    overlayMode,
    quota,
    overlayLabel,
    metricMode,
    onToggleMetric,
    onToggleOverlay,
  }) {
    const header = el("div", "metrics-llm-header");
    const metaGroup = el("div", "metrics-llm-header-meta");
    metaGroup.appendChild(el("span", "metrics-chart-title", "LLM Activity vs. Local Spikes"));

    const legend = el("div", "metrics-llm-legend");
    for (const prov of LLM_PROVIDER_SERIES) {
      if (prov.optional) continue;
      const item = el("span", "metrics-llm-legend-item");
      item.appendChild(el("span", `metrics-llm-swatch ${prov.cls}`));
      if (quota) item.appendChild(el("span", `metrics-llm-line-key ${prov.cls}`));
      item.appendChild(el("span", "", prov.label));
      legend.appendChild(item);
    }
    const overlayItem = el("span", "metrics-llm-legend-item");
    if (!quota) {
      overlayItem.appendChild(
        el("span", `metrics-llm-line-key ${overlayMode === "temp" ? "is-temp" : "is-cpu"}`)
      );
      overlayItem.appendChild(el("span", "", overlayLabel));
    } else {
      const periodName = quota.field === "weekly" ? "Weekly" : "5h";
      overlayItem.appendChild(
        el("span", "", `Bars: ${metricMode === "turns" ? "Turns" : "Tokens"} · Lines: Remaining ${periodName} Quota %`)
      );
    }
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
        ariaLabel: "Right axis overlay metric",
        dataAttr: "data-llm-overlay",
        options: [
          ["cpu", "CPU %"],
          ["temp", "Temp °C"],
          ["quota-5h", "Quota 5h"],
          ["quota-weekly", "Quota Wk"],
        ],
        activeMode: overlayMode,
        onSelect: onToggleOverlay,
      })
    );
    header.appendChild(controls);
    return header;
  }

  function _resolveLlmRightAxisScale(historyPoints, overlayMode, quota, plotH) {
    const overlayVals = quota
      ? []
      : historyPoints.map((pt) =>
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

  function _wireLlmCrosshair(svg, geometry, setHoverIndex, registerController, addHoverOverlay) {
    const { n, padT, plotW, plotH, xFor } = geometry;
    const crosshair = document.createElementNS(SVG_NS, "line");
    crosshair.setAttribute("y1", String(padT));
    crosshair.setAttribute("y2", String(padT + plotH));
    crosshair.setAttribute("class", "metrics-chart-crosshair hidden");
    svg.appendChild(crosshair);

    const setOverlayHover = typeof addHoverOverlay === "function" ? addHoverOverlay() : null;
    _wireLlmPointerOverlay(svg, n, plotW, plotH, padT, setHoverIndex);

    registerController({
      setCrosshair(idx) {
        if (idx === null || idx < 0 || idx >= n) {
          crosshair.classList.add("hidden");
          if (setOverlayHover) setOverlayHover(null);
          return;
        }
        const cx = xFor(idx);
        crosshair.setAttribute("x1", cx.toFixed(1));
        crosshair.setAttribute("x2", cx.toFixed(1));
        crosshair.classList.remove("hidden");
        if (setOverlayHover) setOverlayHover(idx);
      },
    });
  }

  function _createLlmChartSvg(chartHeight, ariaLabel) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "metrics-llm-svg");
    svg.setAttribute("viewBox", `0 0 ${LLM_CHART_W} ${chartHeight}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", ariaLabel);
    return svg;
  }

  function _appendLlmOverlayCurve(svg, overlayVals, overlayMode, xFor, yRightFor) {
    const coords = overlayVals.map((val, i) => (val === null ? null : [xFor(i), yRightFor(val)]));
    const pathD = _buildSmoothOverlayPath(coords);
    if (!pathD) return;
    const linePath = document.createElementNS(SVG_NS, "path");
    linePath.setAttribute("d", pathD);
    linePath.setAttribute(
      "class",
      `metrics-llm-overlay-line ${overlayMode === "temp" ? "is-temp" : "is-cpu"}`
    );
    svg.appendChild(linePath);
  }

  function _buildLlmModelColorMap(modelsSummary) {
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
    return modelColorClass;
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
        el("span", "metrics-llm-model-stat", `· ${Number(m.share_pct || 0).toFixed(1)}% · ${m.turns}t`)
      );
      const tipText = [
        `${m.model} (${_formatLlmProviderName(m.provider)})`,
        `Share: ${Number(m.share_pct || 0).toFixed(1)}% · Turns: ${m.turns}`,
        `Total: ${_formatLlmCompactCount(m.total_tokens)} tok · Output: ${_formatLlmCompactCount(m.output_tokens)} tok`,
      ].join("\n");
      setCustomTooltip(chip, tipText, `${m.model}, ${Number(m.share_pct || 0).toFixed(1)} percent, ${m.turns} turns`);
      chips.appendChild(chip);
    }
    return chips;
  }
