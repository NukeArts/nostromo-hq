  /* Model Timeline & Benchmarks tab inside the Usage & Quotas modal (lazy-loaded + cached) */

  function buildCrewPoolTooltip(row, poolKey) {
    const pools = Object.entries((row && row.pool_tokens) || {})
      .map(([k, v]) => [String(k), Number(v) || 0])
      .filter(([, v]) => v > 0)
      .sort((a, b) => b[1] - a[1]);
    const models = Array.isArray(row && row.models_used) ? row.models_used.filter(Boolean) : [];
    if (!pools.length && !models.length) return "";
    const total = Number(row && row.total_tokens) || pools.reduce((s, [, v]) => s + v, 0);
    const head = pools.length > 1
      ? `Mixed pool split: ${pools.map(([k, v]) => `${formatPoolShortLabel(k)} ${total > 0 ? Math.round((v / total) * 100) : 0}% (${formatCompactTokens(v)})`).join(" · ")}`
      : pools.length === 1
        ? `${formatPoolLabel(pools[0][0])} · ${formatCompactTokens(pools[0][1])} tokens`
        : `${formatPoolLabel(poolKey)} pool`;
    return models.length
      ? `${head}\nModels: ${models.slice(0, 5).join(", ")}${models.length > 5 ? ` +${models.length - 5} more` : ""}`
      : head;
  }

  function attachCrewPoolTooltip(poolBadge, row, poolKey) {
    const tip = buildCrewPoolTooltip(row, poolKey);
    if (!tip) return;
    setCustomTooltip(poolBadge, tip);
    poolBadge.setAttribute("tabindex", "0");
    poolBadge.setAttribute("aria-label", `${formatPoolLabel(poolKey)} pool — ${tip.replace(/\n/g, ". ")}`);
  }

  const UQ_TIMELINE_STORAGE_KEY = "nostromo_hq_uq_timeline_v1";
  const UQ_TIMELINE_FRESH_TTL_MS = 60_000;

  const uqTimelineUi = {
    activeTab: "quotas",
    requestSeq: 0,
    cacheByWindow: {},
    inFlightByWindow: {},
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

  function _loadCachedUqTimeline(win) {
    if (uqTimelineUi.cacheByWindow[win]) return uqTimelineUi.cacheByWindow[win];
    try {
      if (typeof localStorage === "undefined") return null;
      const raw = localStorage.getItem(UQ_TIMELINE_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      if (parsed && typeof parsed === "object" && parsed[win]) {
        return (uqTimelineUi.cacheByWindow[win] = parsed[win]);
      }
    } catch (_err) {
      /* ignore storage errors */
    }
    return null;
  }

  function _saveCachedUqTimeline(win, bundle) {
    uqTimelineUi.cacheByWindow[win] = bundle;
    try {
      if (typeof localStorage === "undefined") return;
      const parsed = JSON.parse(localStorage.getItem(UQ_TIMELINE_STORAGE_KEY) || "{}");
      const next = parsed && typeof parsed === "object" ? parsed : {};
      next[win] = bundle;
      localStorage.setItem(UQ_TIMELINE_STORAGE_KEY, JSON.stringify(next));
    } catch (_err) {
      /* ignore quota/storage errors */
    }
  }

  function _isValidHistoryPoint(point) {
    if (!point || typeof point !== "object") return false;
    if (typeof point.ts === "number") return Number.isFinite(point.ts);
    return typeof point.ts === "string" && point.ts.length > 0;
  }

  function _formatUqInspectorTimestamp(rawTs) {
    if (rawTs === null || rawTs === undefined) return "—";
    let parsed = null;
    if (typeof rawTs === "number" && Number.isFinite(rawTs)) {
      const ms = rawTs < 1e12 ? rawTs * 1000 : rawTs;
      parsed = new Date(ms);
    } else if (typeof rawTs === "string") {
      parsed = new Date(rawTs);
    }
    if (!parsed || Number.isNaN(parsed.getTime())) return String(rawTs);
    const p2 = (v) => String(v).padStart(2, "0");
    return `${p2(parsed.getMonth() + 1)}-${p2(parsed.getDate())} ${p2(parsed.getHours())}:${p2(parsed.getMinutes())}`;
  }

  function _renderUqTimelineInspector(inspectorEl, point, llmBucket) {
    if (!inspectorEl) return;
    if (!point) {
      inspectorEl.textContent =
        "Hover or drag across any column to inspect exact model, token, and host readings";
      inspectorEl.classList.remove("is-active", "has-quota-readings");
      return;
    }
    const quotaChips = typeof formatLlmQuotaChips === "function"
      ? formatLlmQuotaChips(llmBucket, state.metricsLlmOverlayMode)
      : [];
    inspectorEl.classList.toggle("has-quota-readings", quotaChips.length > 0);
    inspectorEl.textContent = "";
    inspectorEl.appendChild(el("span", "metrics-inspector-ts", _formatUqInspectorTimestamp(point.ts)));
    for (const txt of quotaChips) {
      const qTone = txt.startsWith("Gemini") ? "is-tone-gemini" : txt.startsWith("Codex") ? "is-tone-openai" : txt.startsWith("Claude") ? "is-tone-claude" : "";
      inspectorEl.appendChild(el("span", `metrics-inspector-chip is-llm${qTone ? ` has-tone ${qTone}` : ""}`, txt));
    }
    if (typeof formatLlmInspectorChips === "function" && llmBucket) {
      for (const chip of formatLlmInspectorChips(llmBucket, "cpu")) {
        inspectorEl.appendChild(el("span", "metrics-inspector-chip is-llm", chip));
      }
    }
    if (point.cpu_temp_c !== null && point.cpu_temp_c !== undefined) {
      inspectorEl.appendChild(el("span", "metrics-inspector-chip has-tone is-tone-temp", `Temp ${Number(point.cpu_temp_c).toFixed(1)}°C`));
    }
    if (point.load_1m !== null && point.load_1m !== undefined) {
      inspectorEl.appendChild(el("span", "metrics-inspector-chip has-tone is-tone-blue", `Load ${Number(point.load_1m).toFixed(2)}`));
    }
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
        ? bundle.historyData.points.filter(_isValidHistoryPoint)
        : [];
    const resolutionSec = bundle.historyData ? bundle.historyData.resolution_sec : null;
    const chartControllers = [];
    let alignedBuckets = [];

    const setHoverIndex = (idx) => {
      for (const ctrl of chartControllers) {
        ctrl.setCrosshair(idx);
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

  async function fetchUsageQuotasTimeline(windowKey = null, { forceRefresh = false } = {}) {
    const win = windowKey || usageQuotasUi.window || "24h";
    const benchRole = state.metricsBenchmarkRole || "all";
    const nowMs = Date.now();
    const cached = _loadCachedUqTimeline(win);
    const cacheRoleMatch = cached && (cached.benchRole || "all") === benchRole;
    const isFresh =
      !forceRefresh &&
      cacheRoleMatch &&
      typeof cached.fetchedAt === "number" &&
      nowMs - cached.fetchedAt < UQ_TIMELINE_FRESH_TTL_MS;

    if (cached) {
      _renderUqTimelineContent(win, cached);
      if (isFresh) return cached;
    } else {
      _renderUqTimelineContent(win, { loading: true });
    }

    if (uqTimelineUi.inFlightByWindow[win] && !forceRefresh) {
      return uqTimelineUi.inFlightByWindow[win];
    }

    const reqSeq = (uqTimelineUi.requestSeq += 1);
    const refreshParam = forceRefresh ? "&refresh=true" : "";
    const promise = (async () => {
      try {
        const [historyResp, llmResp, benchResp] = await Promise.all([
          fetch(`/api/metrics/history?window=${encodeURIComponent(win)}`, {
            headers: { Accept: "application/json" },
            cache: "no-store",
          }).catch(() => null),
          fetch(`/api/metrics/llm-correlation?window=${encodeURIComponent(win)}${refreshParam}`, {
            headers: { Accept: "application/json" },
            cache: "no-store",
          }).catch(() => null),
          fetch(
            `/api/metrics/model-benchmark?window=${encodeURIComponent(win)}&role=${encodeURIComponent(benchRole)}${refreshParam}`,
            {
              headers: { Accept: "application/json" },
              cache: "no-store",
            }
          ).catch(() => null),
        ]);
        if (reqSeq !== uqTimelineUi.requestSeq) return null;

        const [history, llm, benchData] = await Promise.all([
          historyResp && historyResp.ok ? historyResp.json().catch(() => null) : null,
          llmResp && llmResp.ok ? llmResp.json().catch(() => null) : null,
          benchResp && benchResp.ok ? benchResp.json().catch(() => null) : null,
        ]);
        if (reqSeq !== uqTimelineUi.requestSeq) return null;
        const [historyData, llmData] = await reconcileLlmReportHistory(win, history, llm);
        if (reqSeq !== uqTimelineUi.requestSeq) return null;

        const bundle = {
          loading: false,
          fetchedAt: Date.now(),
          benchRole,
          historyData,
          llmData,
          llmError: llmData === null,
          benchData,
          benchError: benchData === null,
        };
        if (historyData || llmData || benchData) {
          _saveCachedUqTimeline(win, bundle);
        }
        if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline") {
          _renderUqTimelineContent(win, bundle);
        }
        return bundle;
      } catch (_err) {
        if (reqSeq !== uqTimelineUi.requestSeq) return null;
        if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline" && !cached) {
          _renderUqTimelineContent(win, {
            loading: false,
            historyData: null,
            llmData: null,
            llmError: true,
            benchData: null,
            benchError: true,
          });
        }
        return null;
      } finally {
        delete uqTimelineUi.inFlightByWindow[win];
      }
    })();

    uqTimelineUi.inFlightByWindow[win] = promise;
    return promise;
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

  function syncUsageQuotasTimelineOnWindowChange(windowKey, opts = {}) {
    if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline") {
      void fetchUsageQuotasTimeline(windowKey, opts);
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
        closeUsageQuotasModal({ restoreFocus: false });
        if (typeof openMetricsReportModal === "function") {
          openMetricsReportModal(dom.jumpHealthBtn, win);
        }
      });
    }
    const refreshBtn = document.getElementById("uq-refresh-quota-btn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", () => {
        if (usageQuotasUi.open && uqTimelineUi.activeTab === "timeline") {
          void fetchUsageQuotasTimeline(usageQuotasUi.window, { forceRefresh: true });
        }
      });
    }
  }
