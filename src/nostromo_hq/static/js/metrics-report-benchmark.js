  /* Per-Model Performance Scorecard & Comparison for Health History Report (TKT-0307) */

  const BENCHMARK_ROLES = [
    { key: "all", label: "All" },
    { key: "dev", label: "Dev" },
    { key: "qa", label: "QA" },
    { key: "ui", label: "UI" },
  ];

  function _benchmarkRoleLabel(roleKey) {
    const match = BENCHMARK_ROLES.find((r) => r.key === roleKey);
    return match ? match.label : "All";
  }

  function _benchmarkProviderLabel(provider) {
    if (provider === "gemini") return "Gemini";
    if (provider === "openai") return "OpenAI Codex";
    if (provider === "claude") return "Claude";
    return "Other";
  }

  function _benchmarkFormatDuration(sec) {
    if (sec === null || sec === undefined) return "—";
    const num = Number(sec);
    if (!Number.isFinite(num) || num < 0) return "—";
    const totalSec = Math.round(num);
    if (totalSec < 60) return `${totalSec}s`;
    const mins = Math.floor(totalSec / 60);
    const remSec = totalSec % 60;
    if (mins < 60) return remSec > 0 ? `${mins}m ${remSec}s` : `${mins}m`;
    const hrs = Math.floor(mins / 60);
    const remMins = mins % 60;
    return remMins > 0 ? `${hrs}h ${remMins}m` : `${hrs}h`;
  }

  function _benchmarkFormatCompactTokens(val) {
    const num = Number(val || 0);
    if (!Number.isFinite(num) || num <= 0) return "0";
    if (num >= 1e9) return `${(num / 1e9).toFixed(1)}B`;
    if (num >= 1e6) return `${(num / 1e6).toFixed(1)}M`;
    if (num >= 1e3) return `${(num / 1e3).toFixed(num >= 1e4 ? 0 : 1)}K`;
    return String(Math.round(num));
  }

  function _benchmarkPctTone(pct) {
    if (pct >= 80) return "is-ok";
    if (pct >= 50) return "is-warn";
    return "is-danger";
  }

  function _benchmarkFormatTokensCell(entry) {
    const turns = Number(entry && entry.turns ? entry.turns : 0);
    if (!Number.isFinite(turns) || turns <= 0) return "—";
    const avgPerTurn = _benchmarkFormatCompactTokens(entry.avg_tokens_per_turn);
    const cachePct = Number(entry.cache_hit_pct);
    if (Number.isFinite(cachePct) && cachePct > 0) {
      return `${avgPerTurn} · ${Math.round(cachePct)}% cache`;
    }
    return avgPerTurn;
  }

  function _benchmarkFormatHostCell(entry) {
    const hasCpu =
      entry && entry.avg_cpu_pct !== null && entry.avg_cpu_pct !== undefined &&
      Number.isFinite(Number(entry.avg_cpu_pct));
    const hasTemp =
      entry && entry.peak_temp_c !== null && entry.peak_temp_c !== undefined &&
      Number.isFinite(Number(entry.peak_temp_c));
    if (!hasCpu && !hasTemp) return "—";
    const parts = [];
    if (hasCpu) parts.push(`${Math.round(Number(entry.avg_cpu_pct))}%`);
    if (hasTemp) parts.push(`${Number(entry.peak_temp_c).toFixed(0)}°C`);
    return parts.join(" · ");
  }

  function _benchmarkBuildTooltip(entry) {
    const providerLabel = _benchmarkProviderLabel(entry.provider);
    const lines = [`${entry.model} (${providerLabel})`];
    const runs = Number(entry.stage_runs || 0);
    const tickets = Number(entry.distinct_tickets || 0);
    const fpTickets = Number(entry.first_pass_tickets || 0);
    if (tickets > 0) {
      lines.push(`Runs: ${runs} · First-pass tickets: ${fpTickets}/${tickets}`);
    } else {
      lines.push(`Runs: ${runs}`);
    }
    const turns = Number(entry.turns || 0);
    if (turns > 0) {
      lines.push(
        `Tokens: ${_benchmarkFormatCompactTokens(entry.total_tokens)} across ${turns} turns (${Number(entry.cache_hit_pct || 0).toFixed(1)}% cache hit)`
      );
    } else {
      lines.push("Tokens: No matching transcript/Codex turns in window");
    }
    if (entry.top_performer && !entry.low_sample) {
      const scoreText =
        entry.composite_score !== null && entry.composite_score !== undefined
          ? ` (score ${Number(entry.composite_score).toFixed(1)})`
          : "";
      lines.push(`Top Performer: highest composite of first-pass, success & speed${scoreText}`);
    } else if (entry.low_sample || runs < 3) {
      lines.push("Low sample (n < 3): excluded from Top Performer ranking until 3+ runs");
    }
    return lines.join("\n");
  }

  function _benchmarkCreateGuardBadge(entry) {
    const runs = Number(entry.stage_runs || 0);
    if (entry.top_performer && !entry.low_sample && runs >= 3) {
      return el("span", "metrics-bench-badge is-top", "Top Performer");
    }
    if (entry.low_sample || runs < 3) {
      return el("span", "metrics-bench-badge is-low", "Low sample");
    }
    return null;
  }

  function _benchmarkCreatePctBlock(pctVal, { compact = false } = {}) {
    const wrap = el("div", compact ? "metrics-bench-mobile-pct" : "metrics-bench-pct-cell");
    if (pctVal === null || pctVal === undefined || !Number.isFinite(Number(pctVal))) {
      wrap.appendChild(el("span", "metrics-bench-pct-val is-muted", "—"));
      return wrap;
    }
    const clamped = Math.max(0, Math.min(100, Number(pctVal)));
    wrap.appendChild(el("span", "metrics-bench-pct-val", `${clamped.toFixed(0)}%`));
    const bar = el("div", "metrics-bench-bar");
    const fill = el("span", `metrics-bench-bar-fill ${_benchmarkPctTone(clamped)}`);
    if (fill.style) fill.style.width = `${Math.max(4, clamped).toFixed(1)}%`;
    bar.appendChild(fill);
    wrap.appendChild(bar);
    return wrap;
  }

  function _benchmarkBuildDesktopTable(entries) {
    const wrap = el("div", "metrics-bench-table-wrap");
    const table = el("table", "metrics-bench-table");
    const thead = el("thead");
    const headRow = el("tr");
    const cols = [
      { label: "Model", num: false },
      { label: "Runs", num: true },
      { label: "Success", num: true },
      { label: "First-Pass", num: true },
      { label: "Median", num: true },
      { label: "Tokens / Turn", num: true },
      { label: "Host CPU · Temp", num: true },
    ];
    for (const col of cols) {
      headRow.appendChild(el("th", col.num ? "is-num" : "", col.label));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const entry of entries) {
      const tr = el("tr");
      tr.tabIndex = 0;
      setCustomTooltip(tr, _benchmarkBuildTooltip(entry));

      const modelTd = el("td");
      const modelCell = el("div", "metrics-bench-model-cell");
      const provCls =
        entry.provider === "openai"
          ? "is-openai"
          : entry.provider === "claude"
            ? "is-claude"
            : "is-gemini";
      modelCell.appendChild(el("span", `metrics-bench-swatch ${provCls}`));
      modelCell.appendChild(el("span", "metrics-bench-model-name", entry.model || "unknown"));
      const badge = _benchmarkCreateGuardBadge(entry);
      if (badge) modelCell.appendChild(badge);
      modelTd.appendChild(modelCell);
      tr.appendChild(modelTd);

      const runsTd = el("td", "is-num mono", String(entry.stage_runs || 0));
      tr.appendChild(runsTd);

      const succTd = el("td", "is-num");
      succTd.appendChild(_benchmarkCreatePctBlock(entry.stage_success_pct));
      tr.appendChild(succTd);

      const fpTd = el("td", "is-num");
      fpTd.appendChild(_benchmarkCreatePctBlock(entry.first_pass_pct));
      tr.appendChild(fpTd);

      tr.appendChild(
        el("td", "is-num metrics-bench-muted mono", _benchmarkFormatDuration(entry.median_duration_sec))
      );

      const tokText = _benchmarkFormatTokensCell(entry);
      tr.appendChild(
        el(
          "td",
          `is-num metrics-bench-muted mono${tokText === "—" ? " is-dim" : ""}`,
          tokText
        )
      );

      const hostText = _benchmarkFormatHostCell(entry);
      tr.appendChild(
        el(
          "td",
          `is-num metrics-bench-muted mono${hostText === "—" ? " is-dim" : ""}`,
          hostText
        )
      );

      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function _benchmarkBuildMobileCards(entries) {
    const list = el("div", "metrics-bench-cards");
    for (const entry of entries) {
      const card = el("article", "metrics-bench-mobile-card");
      card.tabIndex = 0;
      setCustomTooltip(card, _benchmarkBuildTooltip(entry));

      const head = el("div", "metrics-bench-mobile-head");
      const modelCell = el("div", "metrics-bench-model-cell");
      const provCls =
        entry.provider === "openai"
          ? "is-openai"
          : entry.provider === "claude"
            ? "is-claude"
            : "is-gemini";
      modelCell.appendChild(el("span", `metrics-bench-swatch ${provCls}`));
      modelCell.appendChild(el("span", "metrics-bench-model-name", entry.model || "unknown"));
      head.appendChild(modelCell);
      const badge = _benchmarkCreateGuardBadge(entry);
      if (badge) head.appendChild(badge);
      card.appendChild(head);

      const grid = el("div", "metrics-bench-mobile-grid");

      const addBarMetric = (label, pctVal) => {
        const box = el("div", "metrics-bench-mobile-metric");
        box.appendChild(el("span", "metrics-bench-mobile-label", label));
        box.appendChild(_benchmarkCreatePctBlock(pctVal, { compact: true }));
        grid.appendChild(box);
      };
      const addTextMetric = (label, textVal) => {
        const box = el("div", "metrics-bench-mobile-metric");
        box.appendChild(el("span", "metrics-bench-mobile-label", label));
        box.appendChild(el("span", "metrics-bench-mobile-val mono", textVal));
        grid.appendChild(box);
      };

      addBarMetric("Success", entry.stage_success_pct);
      addBarMetric("First-Pass", entry.first_pass_pct);
      addTextMetric("Runs · Median", `${entry.stage_runs || 0} · ${_benchmarkFormatDuration(entry.median_duration_sec)}`);
      addTextMetric("Tokens / Turn", _benchmarkFormatTokensCell(entry));
      addTextMetric("Host CPU · Temp", _benchmarkFormatHostCell(entry));

      card.appendChild(grid);
      list.appendChild(card);
    }
    return list;
  }

  function _benchmarkRenderBody(bodyEl, subEl, payload, hasError, windowKey, roleKey) {
    clearNode(bodyEl);
    const roleLabel = _benchmarkRoleLabel(roleKey);
    if (hasError && !payload) {
      if (subEl) subEl.textContent = `${roleLabel} · ${windowKey}`;
      bodyEl.appendChild(
        el(
          "div",
          "metrics-bench-notice",
          "Model performance scorecard could not be loaded for this window."
        )
      );
      return;
    }
    const entries = payload && Array.isArray(payload.models) ? payload.models : [];
    const totalRuns = payload ? Number(payload.attributed_stage_runs || 0) : 0;
    if (subEl) {
      subEl.textContent =
        entries.length > 0
          ? `${entries.length} ${entries.length === 1 ? "model" : "models"} · ${totalRuns} stage ${totalRuns === 1 ? "run" : "runs"}`
          : `${roleLabel} · ${windowKey}`;
    }
    if (entries.length === 0) {
      bodyEl.appendChild(
        el(
          "div",
          "metrics-bench-notice",
          `No completed model runs recorded for ${roleLabel} in the last ${windowKey}.`
        )
      );
      return;
    }
    bodyEl.appendChild(_benchmarkBuildDesktopTable(entries));
    bodyEl.appendChild(_benchmarkBuildMobileCards(entries));
  }

  function buildMetricsModelBenchmarkSection({
    windowKey,
    benchmarkPayload = null,
    benchmarkError = false,
    sectionId = "metrics-benchmark-section",
    isWindowStale = null,
  }) {
    const activeRole = state.metricsBenchmarkRole || "all";
    const section = el("section", "metrics-bench-section");
    if (sectionId) section.id = sectionId;
    section.setAttribute("aria-label", "Model Performance Scorecard");
    const checkStaleWindow =
      typeof isWindowStale === "function"
        ? isWindowStale
        : () => Boolean(state.metricsReportWindow && state.metricsReportWindow !== windowKey);

    const card = el("div", "metrics-bench-card");
    const header = el("div", "metrics-bench-header");

    const headerMeta = el("div", "metrics-bench-header-meta");
    headerMeta.appendChild(el("h4", "metrics-bench-title", "Model Performance Scorecard"));
    const subEl = el("span", "metrics-bench-sub");
    headerMeta.appendChild(subEl);
    header.appendChild(headerMeta);

    const roleSwitch = el("div", "metrics-bench-role-switch");
    roleSwitch.setAttribute("role", "group");
    roleSwitch.setAttribute("aria-label", "Filter scorecard by role");

    const bodyEl = el("div", "metrics-bench-body");
    const roleButtons = [];

    const syncRoleButtons = (selectedKey) => {
      for (const btn of roleButtons) {
        const isActive = btn.getAttribute("data-benchmark-role") === selectedKey;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      }
    };

    const handleRoleSelect = async (nextRole) => {
      if (state.metricsBenchmarkRole === nextRole) return;
      state.metricsBenchmarkRole = nextRole;
      syncRoleButtons(nextRole);

      const reqSeq = (state.metricsBenchmarkRequestSeq =
        (state.metricsBenchmarkRequestSeq || 0) + 1);
      const currentHeight =
        typeof bodyEl.offsetHeight === "number" && bodyEl.offsetHeight > 0
          ? bodyEl.offsetHeight
          : 0;
      if (currentHeight > 0 && bodyEl.style) {
        bodyEl.style.minHeight = `${currentHeight}px`;
      }
      bodyEl.classList.add("is-loading");

      try {
        const resp = await fetch(
          `/api/metrics/model-benchmark?window=${encodeURIComponent(windowKey)}&role=${encodeURIComponent(nextRole)}`,
          {
            headers: { Accept: "application/json" },
            cache: "no-store",
          }
        );
        if (reqSeq !== state.metricsBenchmarkRequestSeq || checkStaleWindow()) {
          return;
        }
        if (!resp.ok) {
          _benchmarkRenderBody(bodyEl, subEl, null, true, windowKey, nextRole);
        } else {
          const data = await resp.json();
          if (reqSeq !== state.metricsBenchmarkRequestSeq || checkStaleWindow()) {
            return;
          }
          _benchmarkRenderBody(bodyEl, subEl, data, false, windowKey, nextRole);
        }
      } catch (_err) {
        if (reqSeq !== state.metricsBenchmarkRequestSeq || checkStaleWindow()) {
          return;
        }
        _benchmarkRenderBody(bodyEl, subEl, null, true, windowKey, nextRole);
      } finally {
        if (reqSeq === state.metricsBenchmarkRequestSeq) {
          bodyEl.classList.remove("is-loading");
          if (bodyEl.style) bodyEl.style.minHeight = "";
        }
      }
    };

    for (const roleCfg of BENCHMARK_ROLES) {
      const btn = el(
        "button",
        `metrics-bench-role-btn${roleCfg.key === activeRole ? " is-active" : ""}`,
        roleCfg.label
      );
      btn.type = "button";
      btn.setAttribute("data-benchmark-role", roleCfg.key);
      btn.setAttribute("aria-pressed", String(roleCfg.key === activeRole));
      btn.addEventListener("click", () => {
        void handleRoleSelect(roleCfg.key);
      });
      roleButtons.push(btn);
      roleSwitch.appendChild(btn);
    }

    header.appendChild(roleSwitch);
    card.appendChild(header);

    _benchmarkRenderBody(bodyEl, subEl, benchmarkPayload, benchmarkError, windowKey, activeRole);
    card.appendChild(bodyEl);
    section.appendChild(card);
    return section;
  }

  function appendMetricsModelBenchmark(parent, windowKey, benchmarkPayload = null, benchmarkError = false) {
    if (!parent || (!benchmarkPayload && !benchmarkError)) return;
    parent.appendChild(
      buildMetricsModelBenchmarkSection({ windowKey, benchmarkPayload, benchmarkError })
    );
  }
