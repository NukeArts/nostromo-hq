  /* Live Token Usage · Model × Effort Strip on HQ Overview (TKT-0339) */

  const OME_WINDOW_STORAGE_KEY = "nostromo_hq_ome_window_v1";
  const OME_VALID_WINDOWS = new Set(["1h", "6h", "24h"]);
  const OME_EFFORT_ORDER = { xhigh: 0, high: 1, medium: 2, low: 3, minimal: 4, default: 5 };

  const omeUi = {
    window: "24h",
    loading: false,
    error: null,
    dataByWindow: {},
    requestSeq: 0,
    lastFingerprint: "",
  };

  function _getOmeDom() {
    return {
      section: document.getElementById("overview-model-effort"),
      summary: document.getElementById("ome-summary"),
      windowSwitch: document.getElementById("ome-window-switch"),
      openQuotasBtn: document.getElementById("ome-open-quotas-btn"),
      notice: document.getElementById("ome-notice"),
      cards: document.getElementById("ome-cards"),
    };
  }

  function formatEffortLabel(effort) {
    const map = { minimal: "Min", low: "Low", medium: "Med", high: "High", xhigh: "XHigh" };
    return map[String(effort || "default").toLowerCase()] || "Default";
  }

  function effortToneClass(effort) {
    const key = String(effort || "default").toLowerCase();
    if (key === "minimal" || key === "low") return "is-effort-low";
    if (key === "medium") return "is-effort-medium";
    if (key === "high" || key === "xhigh") return "is-effort-high";
    return "is-effort-default";
  }

  function _loadSavedOmeWindow() {
    try {
      const saved = typeof localStorage !== "undefined" ? localStorage.getItem(OME_WINDOW_STORAGE_KEY) : null;
      return OME_VALID_WINDOWS.has(saved) ? saved : "24h";
    } catch (_err) {
      return "24h";
    }
  }

  function _saveOmeWindow(win) {
    try {
      if (typeof localStorage !== "undefined") localStorage.setItem(OME_WINDOW_STORAGE_KEY, win);
    } catch (_err) { /* ignore storage errors */ }
  }

  function _syncOmeWindowButtons(dom) {
    if (!dom.windowSwitch || typeof dom.windowSwitch.querySelectorAll !== "function") return;
    for (const btn of dom.windowSwitch.querySelectorAll("[data-ome-window]")) {
      const active = btn.getAttribute("data-ome-window") === omeUi.window;
      if (btn.classList) btn.classList.toggle("is-active", active);
      if (typeof btn.setAttribute === "function") btn.setAttribute("aria-pressed", String(active));
    }
  }

  function groupModelEffortCards(entries) {
    const list = Array.isArray(entries) ? entries : [];
    const byModel = new Map();
    for (const item of list) {
      if (!item || typeof item !== "object") continue;
      const baseModel = String(item.base_model || "unknown").trim() || "unknown";
      const pool = String(item.pool || "other");
      const effort = String(item.effort || "default").toLowerCase();
      const inTok = Number(item.input_tokens) || 0;
      const cacheTok = Number(item.cache_read_tokens) || 0;
      const outTok = Number(item.output_tokens) || 0;
      const totalTok = Number(item.total_tokens) || inTok + cacheTok + outTok;
      const turns = Number(item.turns) || 0;

      let group = byModel.get(baseModel);
      if (!group) {
        group = {
          base_model: baseModel, pool, total_tokens: 0, input_tokens: 0,
          cache_read_tokens: 0, output_tokens: 0, turns: 0, efforts: [],
        };
        byModel.set(baseModel, group);
      }
      group.total_tokens += totalTok;
      group.input_tokens += inTok;
      group.cache_read_tokens += cacheTok;
      group.output_tokens += outTok;
      group.turns += turns;
      group.efforts.push({
        effort, total_tokens: totalTok, input_tokens: inTok,
        cache_read_tokens: cacheTok, output_tokens: outTok, turns,
        cache_hit_pct: Number(item.cache_hit_pct) || 0,
      });
    }

    const cards = Array.from(byModel.values());
    for (const card of cards) {
      card.efforts.sort(
        (a, b) => b.total_tokens - a.total_tokens || (OME_EFFORT_ORDER[a.effort] ?? 9) - (OME_EFFORT_ORDER[b.effort] ?? 9)
      );
      const promptTok = card.input_tokens + card.cache_read_tokens;
      card.cache_hit_pct = promptTok > 0 ? (card.cache_read_tokens / promptTok) * 100 : 0;
    }
    cards.sort(
      (a, b) => b.total_tokens - a.total_tokens || b.turns - a.turns || a.base_model.localeCompare(b.base_model)
    );
    return cards;
  }

  function _buildOmeCardTooltip(card) {
    const poolLabel = typeof formatPoolLabel === "function" ? formatPoolLabel(card.pool) : card.pool;
    const fmtTok = (v) => (typeof formatCompactTokens === "function" ? formatCompactTokens(v) : String(v));
    const fmtInt = (v) => (typeof formatExactInteger === "function" ? formatExactInteger(v) : String(v));
    const lines = [
      `${card.base_model} (${poolLabel})`,
      `Total: ${fmtTok(card.total_tokens)} tok · ${card.cache_hit_pct.toFixed(1)}% cache`,
      `In ${fmtTok(card.input_tokens)} · Cache ${fmtTok(card.cache_read_tokens)} · Out ${fmtTok(card.output_tokens)} · ${fmtInt(card.turns)} turns`,
    ];
    if (card.efforts.length > 0) {
      const parts = card.efforts.map((e) => `${formatEffortLabel(e.effort)} ${fmtTok(e.total_tokens)} (${fmtInt(e.turns)}t)`);
      lines.push(`Effort: ${parts.join(" · ")}`);
    }
    lines.push("Click to inspect in Usage & Quotas");
    return lines.join("\n");
  }

  function _buildOmeFingerprint(win, payload, errorMsg) {
    if (!payload) return `empty|${win}|${omeUi.loading ? 1 : 0}|${errorMsg || ""}`;
    const totals = payload.totals || {};
    const rows = Array.isArray(payload.model_effort) ? payload.model_effort : [];
    const rowSig = rows.map((r) => `${r.base_model}:${r.effort}:${r.total_tokens}:${r.turns}`).join(",");
    return `${win}|${totals.total_tokens || 0}|${totals.cache_hit_pct || 0}|${rowSig}|${errorMsg || ""}`;
  }

  function renderOverviewModelEffort() {
    const dom = _getOmeDom();
    if (!dom.section || !dom.cards || typeof dom.cards.appendChild !== "function") return;
    _syncOmeWindowButtons(dom);

    const payload = omeUi.dataByWindow[omeUi.window] || null;
    if (dom.notice) {
      dom.notice.textContent = omeUi.error || "";
      dom.notice.classList.toggle("hidden", !omeUi.error);
    }

    const fp = _buildOmeFingerprint(omeUi.window, payload, omeUi.error);
    if (fp === omeUi.lastFingerprint) return;
    omeUi.lastFingerprint = fp;

    const fmtTok = (v) => (typeof formatCompactTokens === "function" ? formatCompactTokens(v) : String(v));
    if (!payload) {
      if (dom.summary) dom.summary.textContent = omeUi.loading ? "Loading…" : "—";
      clearNode(dom.cards);
      if (omeUi.loading) {
        const skel = el("div", "ome-skeleton-row");
        skel.setAttribute("aria-hidden", "true");
        for (let i = 0; i < 3; i += 1) skel.appendChild(el("span", "ome-skeleton-card"));
        dom.cards.appendChild(skel);
      } else {
        dom.cards.appendChild(el("div", "ome-empty-line", `No model turns in last ${omeUi.window}`));
      }
      return;
    }

    const totals = payload.totals && typeof payload.totals === "object" ? payload.totals : null;
    if (dom.summary) {
      if (totals && Number(totals.total_tokens) > 0) {
        dom.summary.textContent = `${fmtTok(totals.total_tokens)} tok · ${Math.round(Number(totals.cache_hit_pct) || 0)}% cache`;
      } else {
        dom.summary.textContent = `0 tok · ${omeUi.window}`;
      }
    }

    clearNode(dom.cards);
    const cards = groupModelEffortCards(payload.model_effort);
    if (cards.length === 0) {
      dom.cards.appendChild(el("div", "ome-empty-line", `No model turns in last ${omeUi.window}`));
      return;
    }

    for (const card of cards) {
      const btn = el("button", "ome-card");
      btn.type = "button";
      btn.setAttribute("data-ome-model", card.base_model);
      btn.setAttribute("aria-label", `${card.base_model}, ${fmtTok(card.total_tokens)} tokens, open Usage and Quotas`);
      setCustomTooltip(btn, _buildOmeCardTooltip(card));

      const top = el("div", "ome-card-top");
      const ident = el("span", "ome-card-ident");
      const dot = el("span", `ome-provider-dot is-pool-${card.pool}`);
      dot.setAttribute("aria-hidden", "true");
      ident.appendChild(dot);
      ident.appendChild(el("span", "ome-model-name mono", card.base_model));
      top.appendChild(ident);
      top.appendChild(el("span", "ome-model-total mono", fmtTok(card.total_tokens)));
      btn.appendChild(top);

      const chips = el("div", "ome-efforts");
      for (const eff of card.efforts.slice(0, 4)) {
        const chip = el("span", `ome-effort-chip mono ${effortToneClass(eff.effort)}`);
        chip.appendChild(el("span", "ome-effort-key", formatEffortLabel(eff.effort)));
        chip.appendChild(el("span", "ome-effort-val", fmtTok(eff.total_tokens)));
        chips.appendChild(chip);
      }
      btn.appendChild(chips);
      btn.addEventListener("click", () => {
        if (typeof openUsageQuotasModal === "function") {
          openUsageQuotasModal({ triggerEl: btn, windowName: omeUi.window });
        }
      });
      dom.cards.appendChild(btn);
    }
  }

  async function fetchOverviewModelEffort({ windowName = null, silent = false } = {}) {
    const dom = _getOmeDom();
    if (!dom.section || typeof fetch !== "function") return null;

    const targetWin = OME_VALID_WINDOWS.has(windowName) ? windowName : omeUi.window;
    omeUi.window = targetWin;
    if (!omeUi.dataByWindow[targetWin] && typeof getCachedUsageQuotas === "function") {
      const cached = getCachedUsageQuotas(targetWin);
      if (cached && Array.isArray(cached.model_effort)) omeUi.dataByWindow[targetWin] = cached;
    }

    const seq = ++omeUi.requestSeq;
    if (!silent) {
      omeUi.loading = true;
      omeUi.error = null;
      renderOverviewModelEffort();
    }

    try {
      const resp = await fetch(`/api/usage-quotas?window=${encodeURIComponent(targetWin)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!resp.ok) throw new Error(`Token usage unavailable (HTTP ${resp.status})`);
      const payload = await resp.json();
      if (seq !== omeUi.requestSeq) return null;
      if (payload && typeof payload === "object") {
        omeUi.dataByWindow[targetWin] = payload;
        if (typeof saveCachedUsageQuotas === "function") saveCachedUsageQuotas(targetWin, payload);
      }
      omeUi.loading = false;
      omeUi.error = null;
      renderOverviewModelEffort();
      return payload;
    } catch (err) {
      if (seq !== omeUi.requestSeq) return null;
      omeUi.loading = false;
      omeUi.error = err instanceof Error ? err.message : "Unable to load live token usage.";
      renderOverviewModelEffort();
      return null;
    }
  }

  function bindOverviewModelEffortEvents() {
    const dom = _getOmeDom();
    if (!dom.section) return;
    omeUi.window = _loadSavedOmeWindow();
    if (typeof getCachedUsageQuotas === "function") {
      const cached = getCachedUsageQuotas(omeUi.window);
      if (cached && Array.isArray(cached.model_effort)) omeUi.dataByWindow[omeUi.window] = cached;
    }
    _syncOmeWindowButtons(dom);

    if (dom.windowSwitch && typeof dom.windowSwitch.querySelectorAll === "function") {
      for (const btn of dom.windowSwitch.querySelectorAll("[data-ome-window]")) {
        btn.addEventListener("click", () => {
          const w = btn.getAttribute("data-ome-window");
          if (OME_VALID_WINDOWS.has(w)) {
            omeUi.window = w;
            _saveOmeWindow(w);
            omeUi.lastFingerprint = "";
            void fetchOverviewModelEffort({ windowName: w, silent: false });
          }
        });
      }
    }

    if (dom.openQuotasBtn) {
      dom.openQuotasBtn.addEventListener("click", () => {
        if (typeof openUsageQuotasModal === "function") {
          openUsageQuotasModal({ triggerEl: dom.openQuotasBtn, windowName: omeUi.window });
        }
      });
    }

    renderOverviewModelEffort();
    if (
      typeof window !== "undefined" &&
      window.location &&
      /^https?:$/i.test(String(window.location.protocol || ""))
    ) {
      void fetchOverviewModelEffort({ windowName: omeUi.window, silent: false });
    }
  }
