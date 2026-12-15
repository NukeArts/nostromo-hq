  /* Model Timeline & Benchmarks tab inside the Usage & Quotas modal */

  const uqTimelineUi = {
    activeTab: "quotas",
    requestSeq: 0,
    cacheByWindow: {},
  };

  function _getUqTimelineDom() {
    return {
      tabQuotas: document.getElementById("uq-tab-quotas"),
      tabTimeline: document.getElementById("uq-tab-timeline"),
      panelQuotas: document.getElementById("uq-panel-quotas"),
      panelTimeline: document.getElementById("uq-panel-timeline"),
      inspector: document.getElementById("uq-timeline-inspector"),
      chartsHost: document.getElementById("uq-timeline-charts-host"),
      jumpHealthBtn: document.getElementById("uq-open-health-report-btn"),
    };
  }

  function _formatUqInspectorTimestamp(iso) {
    if (!iso || typeof iso !== "string") return "—";
    const parsed = new Date(iso);
    if (Number.isNaN(parsed.getTime())) return iso;
    const p2 = (v) => String(v).padStart(2, "0");
    return `${p2(parsed.getMonth() + 1)}-${p2(parsed.getDate())} ${p2(parsed.getHours())}:${p2(parsed.getMinutes())}`;
  }

  function _renderUqTimelineInspector(inspectorEl, point, llmBucket) {
    if (!inspectorEl) return;
    if (!point) {
      inspectorEl.textContent =
        "Hover or drag across any column to inspect exact model, token, and host readings";
      inspectorEl.classList.remove("is-active");
      return;
    }
    const chips = [_formatUqInspectorTimestamp(point.ts)];
    if (typeof formatLlmInspectorChips === "function" && llmBucket) {
      for (const chip of formatLlmInspectorChips(llmBucket)) {
        chips.push(chip);
      }
    }
    if (point.cpu_temp_c !== null && point.cpu_temp_c !== undefined) {
      chips.push(`Temp ${Number(point.cpu_temp_c).toFixed(1)}°C`);
    }
    if (point.load_1m !== null && point.load_1m !== undefined) {
      chips.push(`Load ${Number(point.load_1m).toFixed(2)}`);
    }
    inspectorEl.textContent = chips.join("  ·  ");
    inspectorEl.classList.add("is-active");
  }

  function _renderUqTimelineContent(windowKey, bundle) {
    const dom = _getUqTimelineDom();
    if (!dom.chartsHost) return;
    clearNode(dom.chartsHost);
    _renderUqTimelineInspector(dom.inspector, null, null);

    if (!bundle || bundle.loading) {
      dom.chartsHost.appendChild(el("div", "empty-state", "Loading model timeline & benchmarks…"));
      return;
    }

    const historyPoints =
      bundle.historyData && Array.isArray(bundle.historyData.points)
        ? bundle.historyData.points.filter((p) => p && typeof p.ts === "string")
        : [];
    const resolutionSec = bundle.historyData ? bundle.historyData.resolution_sec : null;
    const chartControllers = [];
    let alignedBuckets = [];

    const setHoverIndex = (idx) => {
      for (const ctrl of chartControllers) {
        if (ctrl && typeof ctrl.setHover === "function") {
          ctrl.setHover(idx);
        }
      }
      if (idx === null || idx === undefined || idx < 0 || idx >= historyPoints.length) {
        _renderUqTimelineInspector(dom.inspector, null, null);
        return;
      }
      _renderUqTimelineInspector(dom.inspector, historyPoints[idx], alignedBuckets[idx] || null);
    };

    if (typeof buildMetricsLlmChartsSection === "function" && historyPoints.length >= 2) {
      const llmSection = buildMetricsLlmChartsSection({
        historyPoints,
        historyResolutionSec: resolutionSec,
        windowKey,
        llmPayload: bundle.llmData,
        llmError: bundle.llmError,
        setHoverIndex,
        chartControllers,
        sectionId: "uq-metrics-llm-section",
      });
      alignedBuckets = llmSection.alignedBuckets || [];
      dom.chartsHost.appendChild(llmSection.container);
    } else if (bundle.llmError) {
      dom.chartsHost.appendChild(
        el("div", "empty-state", "Could not load model timeline data for this timeframe.")
      );
    } else {
      dom.chartsHost.appendChild(
        el("div", "empty-state", "Not enough samples recorded yet for this timeframe.")
      );
    }

    if (typeof buildMetricsModelBenchmarkSection === "function") {
      if (bundle.benchData || bundle.benchError) {
        dom.chartsHost.appendChild(
          buildMetricsModelBenchmarkSection({
            windowKey,
            benchmarkPayload: bundle.benchData,
            benchmarkError: bundle.benchError,
            sectionId: "uq-metrics-benchmark-section",
            isWindowStale: () => usageQuotasUi.window !== windowKey,
          })
        );
      }
    }
  }

  async function fetchUsageQuotasTimeline(windowKey = null) {
    const win = windowKey || usageQuotasUi.window || "24h";
    const benchRole = state.metricsBenchmarkRole || "all";
    const reqSeq = (uqTimelineUi.requestSeq += 1);
    const cached = uqTimelineUi.cacheByWindow[win];
    if (cached) {
      _renderUqTimelineContent(win, cached);
    } else {
      _renderUqTimelineContent(win, { loading: true });
    }

    try {
      const [historyResp, llmResp, benchResp] = await Promise.all([
        fetch(`/api/metrics/history?window=${encodeURIComponent(win)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        }).catch(() => null),
        fetch(`/api/metrics/llm-correlation?window=${encodeURIComponent(win)}`, {
          headers: { Accept: "application/json" },
          cache: "no-store",
        }).catch(() => null),
        fetch(
          `/api/metrics/model-benchmark?window=${encodeURIComponent(win)}&role=${encodeURIComponent(benchRole)}`,
          {
            headers: { Accept: "application/json" },
            cache: "no-store",
          }
        ).catch(() => null),
      ]);
      if (reqSeq !== uqTimelineUi.requestSeq) return;

      const [historyData, llmData, benchData] = await Promise.all([
        historyResp && historyResp.ok ? historyResp.json().catch(() => null) : null,
        llmResp && llmResp.ok ? llmResp.json().catch(() => null) : null,
        benchResp && benchResp.ok ? benchResp.json().catch(() => null) : null,
      ]);
      if (reqSeq !== uqTimelineUi.requestSeq) return;

      const bundle = {
        loading: false,
        historyData,
        llmData,
        llmError: llmData === null,
        benchData,
        benchError: benchData === null,
      };
      uqTimelineUi.cacheByWindow[win] = bundle;
      if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline") {
        _renderUqTimelineContent(win, bundle);
      }
    } catch (_err) {
      if (reqSeq !== uqTimelineUi.requestSeq) return;
      if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline") {
        _renderUqTimelineContent(win, {
          loading: false,
          historyData: null,
          llmData: null,
          llmError: true,
          benchData: null,
          benchError: true,
        });
      }
    }
  }

  function setUsageQuotasTab(tabName) {
    const nextTab = tabName === "timeline" ? "timeline" : "quotas";
    uqTimelineUi.activeTab = nextTab;
    const dom = _getUqTimelineDom();
    const isTimeline = nextTab === "timeline";

    if (dom.tabQuotas) {
      dom.tabQuotas.classList.toggle("is-active", !isTimeline);
      dom.tabQuotas.setAttribute("aria-pressed", String(!isTimeline));
    }
    if (dom.tabTimeline) {
      dom.tabTimeline.classList.toggle("is-active", isTimeline);
      dom.tabTimeline.setAttribute("aria-pressed", String(isTimeline));
    }
    if (dom.panelQuotas) {
      dom.panelQuotas.classList.toggle("hidden", isTimeline);
      dom.panelQuotas.setAttribute("aria-hidden", String(isTimeline));
    }
    if (dom.panelTimeline) {
      dom.panelTimeline.classList.toggle("hidden", !isTimeline);
      dom.panelTimeline.setAttribute("aria-hidden", String(!isTimeline));
    }

    if (isTimeline && usageQuotasUi.open) {
      void fetchUsageQuotasTimeline(usageQuotasUi.window);
    }
  }

  function syncUsageQuotasTimelineOnWindowChange(windowKey) {
    if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline") {
      void fetchUsageQuotasTimeline(windowKey);
    }
  }

  function bindUsageQuotasTimelineEvents() {
    const dom = _getUqTimelineDom();
    if (dom.tabQuotas) {
      dom.tabQuotas.addEventListener("click", () => setUsageQuotasTab("quotas"));
    }
    if (dom.tabTimeline) {
      dom.tabTimeline.addEventListener("click", () => setUsageQuotasTab("timeline"));
    }
    if (dom.jumpHealthBtn) {
      dom.jumpHealthBtn.addEventListener("click", () => {
        const win = usageQuotasUi.window || "24h";
        state.metricsReportWindow = win;
        closeUsageQuotasModal({ restoreFocus: false });
        if (typeof openMetricsReportModal === "function") {
          openMetricsReportModal(dom.jumpHealthBtn);
        }
      });
    }
  }
