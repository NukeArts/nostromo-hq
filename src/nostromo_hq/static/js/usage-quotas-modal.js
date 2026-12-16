  const USAGE_QUOTAS_STORAGE_KEY = "nostromo_hq_usage_quotas_v1";
  const usageQuotasUi = {
    open: false,
    loading: false,
    refreshingQuota: false,
    window: "24h",
    effortFilter: "all",
    error: null,
    data: null,
    cacheByWindow: {},
    requestSeq: 0,
    triggerEl: null,
  };

  function isValidUsageWindow(w) {
    return w === "1h" || w === "6h" || w === "24h" || w === "7d";
  }

  function getCachedUsageQuotas(win) {
    if (usageQuotasUi.cacheByWindow[win]) return usageQuotasUi.cacheByWindow[win];
    try {
      const raw = typeof localStorage !== "undefined" && localStorage.getItem(USAGE_QUOTAS_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      if (parsed && typeof parsed === "object" && parsed[win]) {
        return (usageQuotasUi.cacheByWindow[win] = parsed[win]);
      }
    } catch (_err) { /* ignore storage errors */ }
    return null;
  }

  function saveCachedUsageQuotas(win, payload) {
    usageQuotasUi.cacheByWindow[win] = payload;
    try {
      if (typeof localStorage === "undefined") return;
      const parsed = JSON.parse(localStorage.getItem(USAGE_QUOTAS_STORAGE_KEY) || "{}");
      const next = parsed && typeof parsed === "object" ? parsed : {};
      next[win] = payload;
      localStorage.setItem(USAGE_QUOTAS_STORAGE_KEY, JSON.stringify(next));
    } catch (_err) { /* ignore quota/storage errors */ }
  }

  function getUsageQuotasDom() {
    return {
      openBtn: document.getElementById("overview-usage-quotas-btn"),
      backdrop: document.getElementById("usage-quotas-backdrop"),
      modal: document.getElementById("usage-quotas-modal"),
      closeBtn: document.getElementById("uq-modal-close"),
      metaEl: document.getElementById("uq-modal-meta"),
      windowSwitch: document.getElementById("uq-window-switch"),
      refreshQuotaBtn: document.getElementById("uq-refresh-quota-btn"),
      errorBanner: document.getElementById("uq-modal-error"),
      quotaStatusMeta: document.getElementById("uq-quota-status-meta"),
      quotaGrid: document.getElementById("uq-quota-grid"),
      kpiTokensVal: document.getElementById("uq-kpi-tokens-val"),
      kpiTokensSub: document.getElementById("uq-kpi-tokens-sub"),
      kpiCacheVal: document.getElementById("uq-kpi-cache-val"),
      kpiCacheSub: document.getElementById("uq-kpi-cache-sub"),
      kpiPoolVal: document.getElementById("uq-kpi-pool-val"),
      kpiPoolSub: document.getElementById("uq-kpi-pool-sub"),
      kpiTurnsVal: document.getElementById("uq-kpi-turns-val"),
      kpiTurnsSub: document.getElementById("uq-kpi-turns-sub"),
      crewsMeta: document.getElementById("uq-crews-meta"),
      crewsBody: document.getElementById("uq-crews-body"),
      effortFilter: document.getElementById("uq-effort-filter"),
      modelsMeta: document.getElementById("uq-models-meta"),
      modelsBody: document.getElementById("uq-models-body"),
      ticketsMeta: document.getElementById("uq-tickets-meta"),
      ticketsBody: document.getElementById("uq-tickets-body"),
    };
  }

  function formatCompactTokens(value) {
    const n = Number(value);
    if (!Number.isFinite(n) || n <= 0) return "0";
    if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
    return String(Math.round(n));
  }

  function formatExactInteger(value) {
    const n = Number(value);
    return !Number.isFinite(n) || n <= 0 ? "0" : Math.round(n).toLocaleString("en-US");
  }

  function formatUsageShortTimestamp(rawIso) {
    if (!rawIso || typeof rawIso !== "string") return "—";
    const parsed = new Date(rawIso.trim());
    if (!Number.isNaN(parsed.getTime())) {
      const p2 = (v) => String(v).padStart(2, "0");
      return `${p2(parsed.getHours())}:${p2(parsed.getMinutes())}:${p2(parsed.getSeconds())}`;
    }
    return typeof formatTimestamp === "function" ? formatTimestamp(rawIso) : rawIso.trim();
  }

  function formatQuotaResetLabel(rawReset) {
    const trimmed = typeof rawReset === "string" ? rawReset.trim() : "";
    if (!trimmed) return "Full headroom";
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(trimmed)) {
      const parsed = new Date(trimmed);
      if (!Number.isNaN(parsed.getTime())) {
        const p2 = (v) => String(v).padStart(2, "0");
        return `Resets ${p2(parsed.getMonth() + 1)}-${p2(parsed.getDate())} ${p2(parsed.getHours())}:${p2(parsed.getMinutes())}`;
      }
    }
    return `Resets ${trimmed}`;
  }

  function formatPoolLabel(pool) {
    const map = { gemini: "Gemini", claude: "Claude", openai: "OpenAI Codex", mixed: "Mixed", other: "Other" };
    return map[pool] || "Idle";
  }

  function formatPoolShortLabel(pool) {
    return pool === "openai" ? "Codex" : formatPoolLabel(pool);
  }

  function poolBadgeClass(poolKey) {
    return poolKey === "openai"
      ? "uq-pool-badge is-pool-openai uq-pool-openai"
      : `uq-pool-badge is-pool-${poolKey}`;
  }

  function syncUsageWindowButtons() {
    const dom = getUsageQuotasDom();
    if (!dom.windowSwitch || typeof dom.windowSwitch.querySelectorAll !== "function") return;
    for (const btn of dom.windowSwitch.querySelectorAll("[data-uq-window]")) {
      const active = btn.getAttribute("data-uq-window") === usageQuotasUi.window;
      if (btn.classList) btn.classList.toggle("is-active", active);
      if (typeof btn.setAttribute === "function") btn.setAttribute("aria-pressed", String(active));
    }
  }

  function renderUsageQuotaCards(dom, quota) {
    if (!dom.quotaGrid) {
      return;
    }
    clearNode(dom.quotaGrid);

    if (!quota) {
      if (dom.quotaStatusMeta) {
        dom.quotaStatusMeta.textContent = usageQuotasUi.loading ? "Querying live quotas…" : "—";
      }
      dom.quotaGrid.appendChild(el("div", "uq-empty-card", "Loading live account quotas…"));
      return;
    }

    if (dom.quotaStatusMeta) {
      if (quota.status === "ok") {
        const tag = quota.cached ? "cached (60s TTL)" : "live";
        dom.quotaStatusMeta.textContent = quota.fetched_at
          ? `${tag} · ${formatUsageShortTimestamp(quota.fetched_at)}`
          : tag;
      } else {
        dom.quotaStatusMeta.textContent = quota.status === "error" ? "error" : "unavailable";
      }
    }

    const buckets = Array.isArray(quota.buckets) ? quota.buckets : [];
    if (quota.status !== "ok" || buckets.length === 0) {
      const fallbackMsg =
        quota.error || "Live account quotas unavailable (no agy or Codex quota buckets found).";
      dom.quotaGrid.appendChild(el("div", "uq-empty-card is-warn", fallbackMsg));
      return;
    }

    for (const bucket of buckets) {
      const sev =
        bucket.severity === "danger" || bucket.severity === "warn" ? bucket.severity : "ok";
      const rem = Math.max(0, Math.min(100, Number(bucket.remaining_pct) || 0));
      const used = Math.max(0, Math.min(100, Number(bucket.used_pct) || 0));

      const card = el("div", `uq-quota-card is-sev-${sev}`);

      const top = el("div", "uq-quota-card-top");
      const ident = el("div", "uq-quota-ident");
      ident.appendChild(el("span", "uq-quota-group", String(bucket.provider_group || "Model Pool")));
      ident.appendChild(el("span", "uq-quota-window", String(bucket.window_label || "Quota Limit")));
      top.appendChild(ident);
      top.appendChild(el("span", "uq-quota-pct mono", `${rem}%`));
      card.appendChild(top);

      const track = el("div", "uq-bar-track");
      track.setAttribute("role", "progressbar");
      track.setAttribute("aria-valuenow", String(rem));
      track.setAttribute("aria-valuemin", "0");
      track.setAttribute("aria-valuemax", "100");
      track.setAttribute(
        "aria-label",
        `${bucket.provider_group || "Quota"} ${bucket.window_label || ""} ${rem}% remaining`
      );
      const fill = el("div", `uq-bar-fill is-sev-${sev}`);
      fill.style.width = `${rem}%`;
      track.appendChild(fill);
      card.appendChild(track);

      const foot = el("div", "uq-quota-foot mono");
      foot.appendChild(el("span", "", `${used}% used`));
      foot.appendChild(el("span", "", formatQuotaResetLabel(bucket.resets_at)));
      card.appendChild(foot);

      dom.quotaGrid.appendChild(card);
    }
  }

  function renderUsageKpiStrip(dom, data) {
    const totals = data && data.totals ? data.totals : null;
    const pools = data && Array.isArray(data.pools) ? data.pools : [];

    if (!totals) {
      if (dom.kpiTokensVal) dom.kpiTokensVal.textContent = "—";
      if (dom.kpiTokensSub) dom.kpiTokensSub.textContent = "Input · Cache · Output";
      if (dom.kpiCacheVal) dom.kpiCacheVal.textContent = "—";
      if (dom.kpiCacheSub) dom.kpiCacheSub.textContent = "Prompt cache read ratio";
      if (dom.kpiPoolVal) dom.kpiPoolVal.textContent = "—";
      if (dom.kpiPoolSub) dom.kpiPoolSub.textContent = "Gemini · Claude · Codex";
      if (dom.kpiTurnsVal) dom.kpiTurnsVal.textContent = "—";
      if (dom.kpiTurnsSub) dom.kpiTurnsSub.textContent = "Across sessions in window";
      return;
    }

    const totalTok = Number(totals.total_tokens) || 0;
    const inTok = Number(totals.input_tokens) || 0;
    const cacheTok = Number(totals.cache_read_tokens) || 0;
    const outTok = Number(totals.output_tokens) || 0;
    const cacheHit = Number(totals.cache_hit_pct) || 0;
    const turns = Number(totals.turns) || 0;
    const sessions = Number(totals.sessions) || 0;

    if (dom.kpiTokensVal) {
      dom.kpiTokensVal.textContent = formatCompactTokens(totalTok);
      setCustomTooltip(dom.kpiTokensVal, `${formatExactInteger(totalTok)} total tokens`);
    }
    if (dom.kpiTokensSub) {
      dom.kpiTokensSub.textContent = `In ${formatCompactTokens(inTok)} · Cache ${formatCompactTokens(cacheTok)} · Out ${formatCompactTokens(outTok)}`;
    }
    if (dom.kpiCacheVal) {
      dom.kpiCacheVal.textContent = `${cacheHit.toFixed(1)}%`;
    }
    if (dom.kpiCacheSub) {
      dom.kpiCacheSub.textContent = `${formatCompactTokens(cacheTok)} cached of ${formatCompactTokens(inTok + cacheTok)} prompt`;
    }

    const activePools = pools.filter(
      (p) => p && ((Number(p.total_tokens) || 0) > 0 || (Number(p.share_pct) || 0) > 0)
    );
    if (dom.kpiPoolVal) {
      dom.kpiPoolVal.textContent =
        totalTok > 0 && activePools.length > 0
          ? activePools.map((p) => `${Math.round(Number(p.share_pct) || 0)}%`).join(" / ")
          : "0%";
    }
    if (dom.kpiPoolSub) {
      if (totalTok > 0 && activePools.length > 0) {
        dom.kpiPoolSub.textContent = activePools
          .map((p) => `${formatPoolShortLabel(p.pool)} ${Math.round(Number(p.share_pct) || 0)}%`)
          .join(" · ");
        setCustomTooltip(
          dom.kpiPoolSub,
          activePools
            .map((p) => `${formatPoolLabel(p.pool)} ${(Number(p.share_pct) || 0).toFixed(1)}%`)
            .join(" · ")
        );
      } else {
        dom.kpiPoolSub.textContent = "Gemini · Claude · Codex";
        setCustomTooltip(dom.kpiPoolSub, null);
      }
    }

    if (dom.kpiTurnsVal) {
      dom.kpiTurnsVal.textContent = formatExactInteger(turns);
    }
    if (dom.kpiTurnsSub) {
      dom.kpiTurnsSub.textContent = `${formatExactInteger(sessions)} session${sessions === 1 ? "" : "s"} in ${usageQuotasUi.window}`;
    }
  }

  function makeShareCell(sharePct, poolClass = "") {
    const pct = Math.max(0, Math.min(100, Number(sharePct) || 0));
    const wrap = el("span", "uq-share-cell");
    const track = el("span", "uq-share-track");
    const fill = el("span", `uq-share-fill${poolClass ? ` ${poolClass}` : ""}`);
    fill.style.width = `${pct}%`;
    track.appendChild(fill);
    wrap.appendChild(track);
    wrap.appendChild(el("span", "uq-share-label mono", `${pct.toFixed(1)}%`));
    return wrap;
  }

  function renderUsageCrewsTable(dom, crews) {
    if (!dom.crewsBody) return;
    clearNode(dom.crewsBody);
    const list = Array.isArray(crews) ? crews : [];
    const activeCount = list.filter((c) => c && c.active).length;
    if (dom.crewsMeta) dom.crewsMeta.textContent = `${list.length} lane${list.length === 1 ? "" : "s"} · ${activeCount} live`;
    if (list.length === 0) {
      dom.crewsBody.appendChild(el("div", "empty-state", "No crew slots reported."));
      return;
    }

    const table = el("table", "uq-table");
    table.setAttribute("aria-label", "Per-crew token breakdown");
    const thead = el("thead");
    const headRow = el("tr");
    const cols = [
      ["Slot", false], ["Status", false], ["Pool", false], ["Tickets", true],
      ["Turns", true], ["Input", true], ["Cache", true], ["Output", true],
      ["Total", true], ["Share", true],
    ];
    for (const [label, num] of cols) {
      const th = el("th", num ? "is-num" : "", label);
      th.setAttribute("scope", "col");
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of list) {
      const isIdle = !row.active && (Number(row.total_tokens) || 0) === 0;
      const tr = el("tr", isIdle ? "is-idle-row" : "");

      const slotTd = el("td");
      const slotWrap = el("span", "uq-slot-cell");
      const isIde = row.crew_id === "IDE / Other";
      const pillCls = row.active ? "uq-slot-pill is-active" : isIde ? "uq-slot-pill is-ide" : "uq-slot-pill";
      slotWrap.appendChild(el("span", pillCls, String(row.crew_id || "Crew")));
      slotTd.appendChild(slotWrap);
      tr.appendChild(slotTd);

      const statusTd = el("td");
      if (row.active) {
        const liveText = row.active_ticket_key ? `Live · ${row.active_ticket_key}` : "Live";
        statusTd.appendChild(el("span", "uq-status-badge is-live mono", liveText));
      } else {
        statusTd.appendChild(el("span", "uq-status-badge", isIde ? "Interactive" : "Idle"));
      }
      tr.appendChild(statusTd);

      const poolTd = el("td");
      const poolKey = String(row.primary_pool || "idle");
      const poolBadge = el("span", poolBadgeClass(poolKey), formatPoolLabel(poolKey));
      if (typeof attachCrewPoolTooltip === "function") attachCrewPoolTooltip(poolBadge, row, poolKey);
      poolTd.appendChild(poolBadge);
      tr.appendChild(poolTd);

      tr.appendChild(el("td", "is-num mono", formatExactInteger(row.tickets_count)));
      tr.appendChild(el("td", "is-num mono", formatExactInteger(row.turns)));
      tr.appendChild(el("td", "is-num mono", formatCompactTokens(row.input_tokens)));
      tr.appendChild(el("td", "is-num mono", formatCompactTokens(row.cache_read_tokens)));
      tr.appendChild(el("td", "is-num mono", formatCompactTokens(row.output_tokens)));

      const totalTd = el("td", "is-num mono uq-total-strong", formatCompactTokens(row.total_tokens));
      setCustomTooltip(totalTd, `${formatExactInteger(row.total_tokens)} tokens (${Number(row.cache_hit_pct || 0).toFixed(1)}% cache hit)`);
      tr.appendChild(totalTd);

      const shareTd = el("td", "is-num");
      shareTd.appendChild(makeShareCell(row.share_pct, `is-pool-${poolKey}`));
      tr.appendChild(shareTd);

      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    dom.crewsBody.appendChild(table);
  }

  function syncUsageEffortFilterButtons() {
    const dom = getUsageQuotasDom();
    if (!dom.effortFilter || typeof dom.effortFilter.querySelectorAll !== "function") return;
    for (const btn of dom.effortFilter.querySelectorAll("[data-uq-effort]")) {
      const active = btn.getAttribute("data-uq-effort") === usageQuotasUi.effortFilter;
      if (btn.classList) btn.classList.toggle("is-active", active);
      if (typeof btn.setAttribute === "function") btn.setAttribute("aria-pressed", String(active));
    }
  }

  function _matchesEffortFilter(effort, filterKey) {
    if (filterKey === "all") return true;
    const e = String(effort || "default").toLowerCase();
    if (filterKey === "low") return e === "low" || e === "minimal";
    if (filterKey === "medium") return e === "medium";
    if (filterKey === "high") return e === "high" || e === "xhigh";
    return true;
  }

  function _normalizeModelsEffortRows(data) {
    if (data && Array.isArray(data.model_effort) && data.model_effort.length > 0) return data.model_effort;
    return (data && Array.isArray(data.models) ? data.models : []).map((row) => {
      const inTok = Number(row.input_tokens) || 0;
      const cacheTok = Number(row.cache_read_tokens) || 0;
      return {
        base_model: row.model || "unknown",
        pool: row.pool || "other",
        effort: "default",
        turns: Number(row.turns) || 0,
        input_tokens: inTok,
        cache_read_tokens: cacheTok,
        output_tokens: Number(row.output_tokens) || 0,
        total_tokens: Number(row.total_tokens) || 0,
        cache_hit_pct: inTok + cacheTok > 0 ? (cacheTok / (inTok + cacheTok)) * 100 : 0,
        share_pct: Number(row.share_pct) || 0,
      };
    });
  }

  function renderUsageModelsTable(dom, dataOrRows) {
    if (!dom.modelsBody) return;
    clearNode(dom.modelsBody);
    syncUsageEffortFilterButtons();

    const allRows = Array.isArray(dataOrRows) ? dataOrRows : _normalizeModelsEffortRows(dataOrRows);
    const filterKey = usageQuotasUi.effortFilter || "all";
    const list = allRows.filter((row) => row && _matchesEffortFilter(row.effort, filterKey));
    if (dom.modelsMeta) {
      const totalLabel = `${list.length} row${list.length === 1 ? "" : "s"}`;
      dom.modelsMeta.textContent = filterKey === "all" ? totalLabel : `${totalLabel} of ${allRows.length}`;
    }
    if (list.length === 0) {
      const filterDesc = filterKey === "all" ? "" : `${filterKey === "medium" ? "Med" : filterKey[0].toUpperCase() + filterKey.slice(1)} effort `;
      dom.modelsBody.appendChild(el("div", "empty-state", `No ${filterDesc}model turns recorded in the last ${usageQuotasUi.window}.`));
      return;
    }

    const fmtEff = (e) => (typeof formatEffortLabel === "function" ? formatEffortLabel(e) : String(e || "Default"));
    const effTone = (e) => (typeof effortToneClass === "function" ? effortToneClass(e) : "is-effort-default");
    const table = el("table", "uq-table");
    table.setAttribute("aria-label", "Per-model and effort token consumption");
    const thead = el("thead");
    const headRow = el("tr");
    for (const [label, num] of [["Base Model", false], ["Effort", false], ["Total Tokens", true], ["Output", true], ["Cache %", true], ["Turns", true], ["Share %", true]]) {
      const th = el("th", num ? "is-num" : "", label);
      th.setAttribute("scope", "col");
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of list) {
      const tr = el("tr");
      const poolKey = String(row.pool || "other");
      const baseModel = String(row.base_model || row.model || "unknown");

      const modelTd = el("td");
      const ident = el("span", "uq-model-ident");
      const dot = el("span", `ome-provider-dot is-pool-${poolKey}`);
      dot.setAttribute("aria-hidden", "true");
      ident.appendChild(dot);
      ident.appendChild(el("span", "sr-only", formatPoolLabel(poolKey)));
      const nameSpan = el("span", "uq-model-name mono", baseModel);
      setCustomTooltip(nameSpan, `${baseModel} · ${formatPoolLabel(poolKey)}`);
      ident.appendChild(nameSpan);
      modelTd.appendChild(ident);
      tr.appendChild(modelTd);

      const effKey = String(row.effort || "default").toLowerCase();
      const effortTd = el("td");
      effortTd.appendChild(el("span", `uq-effort-badge mono ${effTone(effKey)}`, fmtEff(effKey)));
      tr.appendChild(effortTd);

      const totTd = el("td", "is-num mono uq-total-strong", formatCompactTokens(row.total_tokens));
      setCustomTooltip(totTd, `In ${formatCompactTokens(row.input_tokens)} · Cache ${formatCompactTokens(row.cache_read_tokens)} · Out ${formatCompactTokens(row.output_tokens)}`);
      tr.appendChild(totTd);
      tr.appendChild(el("td", "is-num mono", formatCompactTokens(row.output_tokens)));
      const cachePct = Number(row.cache_hit_pct);
      tr.appendChild(el("td", "is-num mono", Number.isFinite(cachePct) ? `${cachePct.toFixed(1)}%` : "—"));
      tr.appendChild(el("td", "is-num mono", formatExactInteger(row.turns)));
      const shareTd = el("td", "is-num");
      shareTd.appendChild(makeShareCell(row.share_pct, `is-pool-${poolKey}`));
      tr.appendChild(shareTd);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    dom.modelsBody.appendChild(table);
  }

  function renderUsageTicketsTable(dom, tickets) {
    if (!dom.ticketsBody) return;
    clearNode(dom.ticketsBody);
    const list = Array.isArray(tickets) ? tickets : [];
    if (dom.ticketsMeta) dom.ticketsMeta.textContent = `Top ${list.length}`;
    if (list.length === 0) {
      dom.ticketsBody.appendChild(el("div", "empty-state", `No ticket-attributed runs in the last ${usageQuotasUi.window}.`));
      return;
    }

    const table = el("table", "uq-table");
    table.setAttribute("aria-label", "Top tickets by token count");
    const thead = el("thead");
    const headRow = el("tr");
    for (const [label, num] of [
      ["Ticket", false], ["Project", false], ["Crew", false], ["Turns", true], ["Total", true],
    ]) {
      const th = el("th", num ? "is-num" : "", label);
      th.setAttribute("scope", "col");
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of list) {
      const tr = el("tr");
      const ticketTd = el("td");
      const tktKey = String(row.ticket_key || "");
      const jumpBtn = el("button", "uq-ticket-link", tktKey);
      jumpBtn.type = "button";
      jumpBtn.setAttribute("aria-label", `Inspect ${tktKey} in Boss tab`);
      jumpBtn.addEventListener("click", () => {
        closeUsageQuotasModal({ restoreFocus: false });
        if (typeof navigateToTicketKey === "function") {
          void navigateToTicketKey(tktKey, { updateHash: true, pushHistory: true });
        }
      });
      ticketTd.appendChild(jumpBtn);
      tr.appendChild(ticketTd);

      tr.appendChild(el("td", "mono uq-muted-text", String(row.project || "—")));
      tr.appendChild(el("td", "mono", String(row.crew_id || "IDE")));
      tr.appendChild(el("td", "is-num mono", formatExactInteger(row.turns)));
      const totTd = el("td", "is-num mono uq-total-strong", formatCompactTokens(row.total_tokens));
      setCustomTooltip(
        totTd,
        `In ${formatCompactTokens(row.input_tokens)} · Cache ${formatCompactTokens(row.cache_read_tokens)} · Out ${formatCompactTokens(row.output_tokens)}`
      );
      tr.appendChild(totTd);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    dom.ticketsBody.appendChild(table);
  }

  function renderUsageQuotasModal() {
    const dom = getUsageQuotasDom();
    syncUsageWindowButtons();

    if (dom.refreshQuotaBtn) {
      dom.refreshQuotaBtn.disabled = Boolean(usageQuotasUi.loading || usageQuotasUi.refreshingQuota);
      dom.refreshQuotaBtn.textContent = usageQuotasUi.refreshingQuota
        ? "Refreshing…"
        : "Refresh Quota";
    }

    if (dom.errorBanner) {
      if (usageQuotasUi.error) {
        dom.errorBanner.textContent = usageQuotasUi.error;
        dom.errorBanner.classList.remove("hidden");
      } else {
        dom.errorBanner.textContent = "";
        dom.errorBanner.classList.add("hidden");
      }
    }

    const data = usageQuotasUi.data;
    if (dom.metaEl) {
      if (usageQuotasUi.loading && !data) {
        dom.metaEl.textContent = `Loading ${usageQuotasUi.window}…`;
      } else if (data && data.generated_at) {
        const suffix = usageQuotasUi.loading ? " · Refreshing…" : "";
        dom.metaEl.textContent = `${data.window || usageQuotasUi.window} window · updated ${formatUsageShortTimestamp(data.generated_at)}${suffix}`;
      } else {
        dom.metaEl.textContent = `${usageQuotasUi.window} window`;
      }
    }

    renderUsageQuotaCards(dom, data ? data.quota : null);
    renderUsageKpiStrip(dom, data);
    if (data) {
      renderUsageCrewsTable(dom, data.crews);
      renderUsageModelsTable(dom, data);
      renderUsageTicketsTable(dom, data.top_tickets);
    }
  }

  function _renderIfOpen() {
    if (!usageQuotasUi.open) return;
    if (!usageQuotasUi.data) {
      const initialCached = getCachedUsageQuotas(usageQuotasUi.window);
      if (initialCached) usageQuotasUi.data = initialCached;
    }
    renderUsageQuotasModal();
  }

  async function fetchUsageQuotas({ windowName = null, refreshQuota = false } = {}) {
    const targetWindow = isValidUsageWindow(windowName) ? windowName : usageQuotasUi.window;
    usageQuotasUi.window = targetWindow;
    const cached = getCachedUsageQuotas(targetWindow);
    if (cached && (!usageQuotasUi.data || usageQuotasUi.data.window !== targetWindow)) {
      usageQuotasUi.data = cached;
    }
    const seq = ++usageQuotasUi.requestSeq;
    usageQuotasUi.loading = true;
    usageQuotasUi.refreshingQuota = Boolean(refreshQuota);
    usageQuotasUi.error = null;
    _renderIfOpen();

    const params = new URLSearchParams();
    params.set("window", targetWindow);
    if (refreshQuota) params.set("refresh_quota", "true");

    try {
      const resp = await fetch(`/api/usage-quotas?${params.toString()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) {
        const errBody = await resp.json().catch(() => null);
        throw new Error((errBody && errBody.detail) || `Usage & Quotas request failed (HTTP ${resp.status})`);
      }
      const payload = await resp.json();
      if (seq !== usageQuotasUi.requestSeq) return null;
      usageQuotasUi.data = payload;
      saveCachedUsageQuotas(targetWindow, payload);
      usageQuotasUi.loading = false;
      usageQuotasUi.refreshingQuota = false;
      usageQuotasUi.error = null;
      _renderIfOpen();
      return payload;
    } catch (err) {
      if (seq !== usageQuotasUi.requestSeq) return null;
      usageQuotasUi.loading = false;
      usageQuotasUi.refreshingQuota = false;
      usageQuotasUi.error = err instanceof Error ? err.message : "Unable to load usage and quotas telemetry.";
      _renderIfOpen();
      return null;
    }
  }

  function openUsageQuotasModal({ triggerEl = null, windowName = null } = {}) {
    const dom = getUsageQuotasDom();
    if (!dom.backdrop || !dom.modal) return;
    if (isValidUsageWindow(windowName)) {
      usageQuotasUi.window = windowName;
      const syncedCached = getCachedUsageQuotas(windowName);
      if (syncedCached) usageQuotasUi.data = syncedCached;
    }
    hideDarkTooltip();
    usageQuotasUi.open = true;
    state.usageQuotasModalOpen = true;
    usageQuotasUi.triggerEl = triggerEl || document.activeElement || null;

    if (
      !state.usageQuotasHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.pushState === "function"
    ) {
      try {
        const prevState =
          window.history.state && typeof window.history.state === "object"
            ? window.history.state
            : {};
        window.history.pushState({ ...prevState, __hqUsageQuotasModal: true }, "");
        state.usageQuotasHistoryPushed = true;
      } catch (_histErr) {
        state.usageQuotasHistoryPushed = false;
      }
    }

    dom.backdrop.classList.remove("hidden");
    dom.backdrop.setAttribute("aria-hidden", "false");
    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }

    const initialCached = getCachedUsageQuotas(usageQuotasUi.window);
    if (initialCached && !usageQuotasUi.data) {
      usageQuotasUi.data = initialCached;
    }
    renderUsageQuotasModal();
    if (typeof dom.modal.focus === "function") {
      dom.modal.focus();
    }
    if (typeof syncUsageQuotasTimelineOnWindowChange === "function") syncUsageQuotasTimelineOnWindowChange(usageQuotasUi.window);
    void fetchUsageQuotas({ windowName: usageQuotasUi.window, refreshQuota: false });
  }

  function closeUsageQuotasModal({ restoreFocus = true, fromPopstate = false } = {}) {
    if (!usageQuotasUi.open && !state.usageQuotasModalOpen) {
      return;
    }
    const dom = getUsageQuotasDom();
    usageQuotasUi.open = false;
    state.usageQuotasModalOpen = false;
    hideDarkTooltip();

    if (dom.backdrop) {
      dom.backdrop.classList.add("hidden");
      dom.backdrop.setAttribute("aria-hidden", "true");
    }

    if (typeof syncModalBodyScrollLock === "function") {
      syncModalBodyScrollLock();
    }

    if (
      !fromPopstate &&
      state.usageQuotasHistoryPushed &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.back === "function"
    ) {
      state.usageQuotasHistoryPushed = false;
      state.ignoringOverlayPopstate = true;
      try {
        window.history.back();
      } catch (_histErr) {
        state.ignoringOverlayPopstate = false;
      }
    } else if (fromPopstate) {
      state.usageQuotasHistoryPushed = false;
    }

    const trigger = usageQuotasUi.triggerEl;
    usageQuotasUi.triggerEl = null;
    if (
      restoreFocus &&
      trigger &&
      trigger.isConnected !== false &&
      typeof trigger.focus === "function"
    ) {
      trigger.focus();
    }
  }

  function bindUsageQuotasEvents() {
    const dom = getUsageQuotasDom();
    const bossOpenBtn = document.getElementById("boss-usage-quotas-btn");
    const headerOpenBtn = document.getElementById("header-usage-quotas-btn");
    for (const btn of [dom.openBtn, bossOpenBtn, headerOpenBtn]) {
      if (btn) btn.addEventListener("click", () => openUsageQuotasModal({ triggerEl: btn }));
    }
    if (dom.closeBtn) dom.closeBtn.addEventListener("click", () => closeUsageQuotasModal({ restoreFocus: true }));
    if (dom.backdrop) {
      dom.backdrop.addEventListener("click", (event) => {
        if (event && event.target === dom.backdrop) {
          if (typeof lastModalWindowInteractAt === "number" && Date.now() - lastModalWindowInteractAt < 250) return;
          closeUsageQuotasModal({ restoreFocus: true });
        }
      });
    }
    if (dom.refreshQuotaBtn) {
      dom.refreshQuotaBtn.addEventListener("click", () => {
        void fetchUsageQuotas({ windowName: usageQuotasUi.window, refreshQuota: true });
      });
    }
    if (dom.windowSwitch && typeof dom.windowSwitch.querySelectorAll === "function") {
      const winBtns = dom.windowSwitch.querySelectorAll("[data-uq-window]");
      for (const btn of winBtns) {
        btn.addEventListener("click", () => {
          const w = btn.getAttribute("data-uq-window");
          if (isValidUsageWindow(w)) {
            void fetchUsageQuotas({ windowName: w, refreshQuota: false });
            if (typeof syncUsageQuotasTimelineOnWindowChange === "function") syncUsageQuotasTimelineOnWindowChange(w);
          }
        });
      }
    }
    if (dom.effortFilter && typeof dom.effortFilter.querySelectorAll === "function") {
      for (const btn of dom.effortFilter.querySelectorAll("[data-uq-effort]")) {
        btn.addEventListener("click", () => {
          const nextEffort = btn.getAttribute("data-uq-effort") || "all";
          usageQuotasUi.effortFilter = nextEffort;
          syncUsageEffortFilterButtons();
          if (usageQuotasUi.data) {
            renderUsageModelsTable(getUsageQuotasDom(), usageQuotasUi.data);
          }
        });
      }
    }
    if (typeof bindUsageQuotasTimelineEvents === "function") bindUsageQuotasTimelineEvents();
    if (typeof setTimeout === "function") {
      setTimeout(() => {
        if (!usageQuotasUi.open && !usageQuotasUi.data && !usageQuotasUi.loading) {
          void fetchUsageQuotas({ windowName: "24h", refreshQuota: false });
        }
      }, 1500);
    }
  }
